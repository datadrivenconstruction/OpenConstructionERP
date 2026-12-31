//! The match settings of a project are changed and put back. Python writes an audit row for each,
//! publishes no event, and stores the default row under a savepoint when there is none, which is
//! left to it.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    body::flag, json::dumps, stored::plain, text::py_strip, write::Audit,
};
use serde_json::{Map, Value, json};

use crate::parts::{MATCH_SETTINGS, MatchSettings};

const SOURCES: [&str; 4] = ["bim", "pdf", "dwg", "photo"];
/// Python takes its defaults from these.
const DEFAULTS_FROM: [&str; 2] = ["MATCH_DEFAULT_TARGET_LANGUAGE", "MATCH_DEFAULT_AUTO_LINK_THRESHOLD"];

pub(crate) fn routes(module: Module) -> Module {
    let owner = Access::Project { permission: None, rule: Rule::Owner };
    let path = "/api/v1/projects/{project_id}/match-settings";
    module.write_body("patch_match_settings", Method::PATCH, path, owner, State::On, patch).write(
        "post_reset_match_settings",
        Method::POST,
        "/api/v1/projects/{project_id}/match-settings/reset",
        owner,
        State::On,
        reset,
    )
}

pub(crate) struct Patch {
    language: Option<String>,
    classifier: Option<String>,
    threshold: Option<f64>,
    enabled: Option<bool>,
    mode: Option<String>,
    sources: Option<Vec<String>>,
    catalogue: Option<Option<String>>,
}

fn lowered(value: &Value) -> Option<String> {
    let text = py_strip(value.as_str()?);
    text.is_ascii().then(|| text.to_ascii_lowercase())
}

fn language(value: &Value) -> Option<String> {
    lowered(value).filter(|code| code.len() == 2 && code.bytes().all(|b| b.is_ascii_alphabetic()))
}

fn classifier(value: &Value) -> Option<String> {
    lowered(value).filter(|name| ["none", "din276", "nrm", "masterformat"].contains(&name.as_str()))
}

fn mode(value: &Value) -> Option<String> {
    lowered(value).filter(|name| ["manual", "auto"].contains(&name.as_str()))
}

fn share(value: &Value) -> Option<f64> {
    value.as_f64().filter(|share| (0.0..=1.0).contains(share) && plain(*share))
}

fn sources(value: &Value) -> Option<Vec<String>> {
    let mut kept: Vec<String> = Vec::new();
    for entry in value.as_array()? {
        let token = lowered(entry)?;
        if token.is_empty() {
            continue;
        }
        if !SOURCES.contains(&token.as_str()) {
            return None;
        }
        if !kept.contains(&token) {
            kept.push(token);
        }
    }
    Some(kept)
}

fn catalogue(value: &Value) -> Option<String> {
    let text = py_strip(value.as_str()?);
    (text.chars().count() <= 32).then(|| text.to_owned())
}

/// A column that takes no null, which Python would fail on in its own way.
fn filled<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(Stop::Forward("a null for a column that takes none")),
        sent => Ok(sent.flatten()),
    }
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            language: filled(fields.get("target_language", language)?.sent())?,
            classifier: filled(fields.get("classifier", classifier)?.sent())?,
            threshold: filled(fields.get("auto_link_threshold", share)?.sent())?,
            enabled: filled(fields.get("auto_link_enabled", flag)?.sent())?,
            mode: filled(fields.get("mode", mode)?.sent())?,
            sources: filled(fields.get("sources_enabled", sources)?.sent())?,
            catalogue: fields.get("cost_database_id", catalogue)?.sent(),
        })
    }
}

async fn read(change: &mut Change, project: &str) -> Result<MatchSettings, Stop> {
    let row: Option<MatchSettings> = sqlx::query_as(MATCH_SETTINGS).bind(project).fetch_optional(change.db()).await?;
    let row = row.ok_or(Stop::Forward("the first change stores the default settings"))?;
    if !plain(row.auto_link_threshold) {
        return Err(Stop::Forward("a threshold Python writes with an exponent"));
    }
    Ok(row)
}

/// The row as it is now, held for the change.
async fn held(change: &mut Change, project: &str) -> Result<MatchSettings, Stop> {
    sqlx::query("SELECT 1 FROM oe_projects_match_settings WHERE project_id = $1 FOR UPDATE")
        .bind(project)
        .execute(change.db())
        .await?;
    read(change, project).await
}

fn snapshot(row: &MatchSettings) -> Value {
    json!({
        "target_language": row.target_language,
        "classifier": row.classifier,
        "auto_link_threshold": row.auto_link_threshold,
        "auto_link_enabled": row.auto_link_enabled,
        "mode": row.mode,
        "sources_enabled": row.sources_enabled.0,
        "cost_database_id": row.cost_database_id,
    })
}

async fn save(
    change: &mut Change,
    user: &Principal,
    project: &str,
    old: &MatchSettings,
    new: Patch,
    action: &'static str,
    fields: Option<Vec<&'static str>>,
) -> Result<MatchSettings, Stop> {
    let mut update = Update::new("oe_projects_match_settings");
    if let Some(value) = new.language {
        update.set("target_language", &old.target_language, value);
    }
    if let Some(value) = new.classifier {
        update.set("classifier", &old.classifier, value);
    }
    if let Some(value) = new.threshold {
        update.set("auto_link_threshold", &old.auto_link_threshold, value);
    }
    if let Some(value) = new.enabled {
        update.set("auto_link_enabled", &old.auto_link_enabled, value);
    }
    if let Some(value) = new.mode {
        update.set("mode", &old.mode, value);
    }
    if let Some(value) = new.sources.filter(|value| *value != old.sources_enabled.0) {
        update.put("sources_enabled", dumps(&json!(value)), "::text::json");
    }
    if let Some(value) = new.catalogue {
        update.set("cost_database_id", &old.cost_database_id, value);
    }
    update.run(&old.id.0, change.db()).await?;
    let row = read(change, project).await?;
    let mut details = Map::new();
    details.insert("before".to_owned(), snapshot(old));
    details.insert("after".to_owned(), snapshot(&row));
    if let Some(fields) = fields {
        details.insert("updated_fields".to_owned(), json!(fields));
    }
    change
        .audit(&Audit {
            action,
            entity_type: "project_match_settings",
            entity_id: Some(project.to_owned()),
            user_id: Some(user.id.clone()),
            ip_address: None,
            details,
        })
        .await?;
    Ok(row)
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("the audit rows are written by the handler");
    change.done(reply, history, Events::Silent("Python publishes no event"))
}

async fn patch(ctx: Ctx, user: Principal, new: Patch, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let old = held(&mut change, &project).await?;
    let fields: Vec<&'static str> = [
        ("target_language", new.language.is_some()),
        ("classifier", new.classifier.is_some()),
        ("auto_link_threshold", new.threshold.is_some()),
        ("auto_link_enabled", new.enabled.is_some()),
        ("mode", new.mode.is_some()),
        ("sources_enabled", new.sources.is_some()),
        ("cost_database_id", new.catalogue.is_some()),
    ]
    .into_iter()
    .filter_map(|(name, sent)| sent.then_some(name))
    .collect();
    let row = if fields.is_empty() {
        old
    } else {
        save(&mut change, &user, &project, &old, new, "update", Some(fields)).await?
    };
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

async fn reset(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    if DEFAULTS_FROM.iter().any(|name| std::env::var_os(name).is_some()) {
        return Err(Stop::Forward("defaults of this installation"));
    }
    let project = ctx.project()?.to_owned();
    let old = held(&mut change, &project).await?;
    let defaults = Patch {
        language: Some("en".to_owned()),
        classifier: Some("none".to_owned()),
        threshold: Some(0.85),
        enabled: Some(false),
        mode: Some("manual".to_owned()),
        sources: Some(SOURCES.map(str::to_owned).to_vec()),
        catalogue: Some(None),
    };
    let row = save(&mut change, &user, &project, &old, defaults, "reset", None).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}
