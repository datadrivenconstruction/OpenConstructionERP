//! Handover close-out: the package with its checklist, the dossier settings, where a dossier can be
//! sent and the archive of a package that was built. Whatever shows a document stays in Python, which
//! knows the caller's folders, as do the dossiers and the checks, whose messages are translated.

mod files;
mod write;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, json, projects,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let read = "closeout.read";
    let of_project = Access::Project { permission: Some(read), rule: Rule::Shared };
    let by_record =
        Access::NoProject { permission: Some(read), reason: "the handler checks the project of the package" };
    let reads = Module::new("closeout")
        .get(
            "get_dossier_config",
            "/api/v1/closeout/packages/{package_id}/dossier/config",
            by_record,
            State::On,
            config,
        )
        .download(
            "download_package",
            "/api/v1/closeout/packages/{package_id}/download",
            by_record,
            State::On,
            files::package,
        )
        .get(
            "list_dossier_targets",
            "/api/v1/closeout/projects/{project_id}/dossier-targets",
            of_project,
            State::On,
            targets,
        );
    write::declare(reads)
}

const CATEGORIES: [&str; 6] = ["as_built", "om_manual", "warranty", "commissioning", "punch_closure", "acceptance"];

#[derive(Serialize)]
struct Config {
    required_categories: Vec<String>,
    require_punch_resolved: bool,
    require_punch_photos: bool,
    require_commissioning_complete: bool,
    require_signed_acceptance: bool,
    require_verified_evidence: bool,
    share_expires_in_days: i64,
}

/// A slot category key as Python's pattern reads it.
fn category(key: &str) -> bool {
    let mut bytes = key.bytes();
    key.len() <= 40
        && bytes.next().is_some_and(|first| first.is_ascii_lowercase())
        && bytes.all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
}

/// The stored checklist over the defaults, junk dropped.
fn normalised(metadata: &Map<String, Value>) -> Result<Config, Stop> {
    let empty = Map::new();
    let raw = match metadata.get("dossier") {
        Some(Value::Object(raw)) => raw,
        _ => &empty,
    };
    let required = match raw.get("required_categories") {
        Some(Value::Array(listed)) => {
            let mut seen: Vec<String> = Vec::new();
            for entry in listed {
                let text = entry.as_str().ok_or(Stop::Forward("a category that is no text"))?;
                let key = text.trim().to_lowercase();
                if category(&key) && !seen.contains(&key) {
                    seen.push(key);
                }
            }
            seen
        }
        _ => CATEGORIES.iter().map(ToString::to_string).collect(),
    };
    let flag = |name: &str, default: bool| raw.get(name).map_or(default, json::truthy);
    let days = match raw.get("share_expires_in_days") {
        None | Some(Value::Null) => 30,
        Some(value) => value.as_i64().ok_or(Stop::Forward("days that are no whole number"))?.clamp(1, 365),
    };
    Ok(Config {
        required_categories: required,
        require_punch_resolved: flag("require_punch_resolved", true),
        require_punch_photos: flag("require_punch_photos", true),
        require_commissioning_complete: flag("require_commissioning_complete", true),
        require_signed_acceptance: flag("require_signed_acceptance", true),
        require_verified_evidence: flag("require_verified_evidence", false),
        share_expires_in_days: days,
    })
}

async fn config(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, metadata::text FROM oe_closeout_package WHERE id = $1")
            .bind(ctx.id("package_id")?)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let (project, metadata) = row.ok_or(Stop::Forward("Python translates this refusal"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    Reply::json(&normalised(&json::record(&metadata)?)?)
}

#[derive(FromRow, Serialize)]
struct Target {
    id: Id,
    channel: String,
    name: String,
    kind: Option<String>,
}

#[derive(Serialize)]
struct Targets {
    items: Vec<Target>,
    total: usize,
    offset: u8,
    limit: usize,
}

/// The active webhooks, then the chat connectors: the project's, and the caller's own for all.
async fn targets(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let mut items: Vec<Target> = Vec::new();
    for sql in [
        "SELECT id, 'webhook' AS channel, name, NULL::text AS kind FROM oe_integrations_webhook \
         WHERE is_active IS TRUE AND (project_id = $1 OR (project_id IS NULL AND user_id = $2))",
        "SELECT id, 'connector' AS channel, name, integration_type AS kind FROM oe_integrations_config \
         WHERE is_active IS TRUE AND integration_type IN ('slack', 'teams', 'telegram', 'discord', 'whatsapp') \
         AND (project_id = $1 OR (project_id IS NULL AND user_id = $2))",
    ] {
        let rows: Vec<Target> =
            sqlx::query_as(sql).bind(project).bind(user.id.as_str()).fetch_all(&ctx.pool).await.map_err(failed)?;
        items.extend(rows);
    }
    let total = items.len();
    Reply::json(&Targets { items, total, offset: 0, limit: total })
}
