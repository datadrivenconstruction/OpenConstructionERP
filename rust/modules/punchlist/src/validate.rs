//! The two photo rules of the punch list, `validate_punchlist`.

use std::sync::LazyLock;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    stored::{Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;

static TEXTS: LazyLock<Value> = LazyLock::new(|| {
    serde_json::from_str(include_str!(concat!(env!("OUT_DIR"), "/field_evidence.json"))).expect("valid JSON")
});

/// The text of a key in the language of the reader, then its base language, then English.
fn told(key: &str, language: &str) -> Result<&'static str, Stop> {
    let text = |language: &str| TEXTS.get(language)?.get(key)?.as_str();
    let base = language.split('-').next().unwrap_or(language);
    text(language).or_else(|| text(base)).or_else(|| text("en")).ok_or(Stop::Forward("a rule without a text"))
}

#[derive(sqlx::FromRow)]
struct Checked {
    id: String,
    title: String,
    status: String,
    photos: Stored<Vec<String>>,
    metadata: Stored<Record>,
}

#[derive(Serialize)]
struct Failed {
    rule_id: &'static str,
    severity: &'static str,
    message: String,
    element_ref: String,
    suggestion: &'static str,
}

#[derive(Serialize)]
struct Report {
    status: &'static str,
    checked: usize,
    results: Vec<Failed>,
}

/// The items that claim the work is done, with their photos.
fn closed(item: &Checked) -> bool {
    ["resolved", "verified", "closed"].contains(&item.status.to_lowercase().as_str())
}

pub(crate) async fn validate(ctx: Ctx, _: Principal) -> Outcome {
    let project = ask::required(ask::id(&ctx, "project_id")?)?;
    ctx.state.runs_as_shipped("punchlist")?;
    let items: Vec<Checked> = sqlx::query_as(
        "SELECT id, title, status, COALESCE(NULLIF(photos::text, 'null'), '[]') AS photos, \
         metadata::text AS metadata FROM oe_punchlist_item WHERE project_id = $1",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let title = |item: &Checked| if item.title.is_empty() { item.id.clone() } else { item.title.clone() };
    let (mut checked, mut results) = (0, Vec::new());
    for item in items.iter().filter(|item| closed(item)) {
        checked += 1;
        if item.photos.0.is_empty() {
            results.push(Failed {
                rule_id: "punchlist.closure_photo",
                severity: "warning",
                message: told("punch_no_photo", ctx.language)?.replace("{title}", &title(item)),
                element_ref: item.id.clone(),
                suggestion: told("punch_no_photo_fix", ctx.language)?,
            });
        }
    }
    let warned = !results.is_empty();
    for item in items.iter().filter(|item| closed(item) && !item.photos.0.is_empty()) {
        checked += 1;
        let records = item.metadata.0.get("photo_evidence").and_then(Value::as_object);
        let full = |photo: &&String| {
            records.and_then(|records| records.get(*photo)).and_then(|record| record.get("grade"))
                == Some(&Value::from("full"))
        };
        let weak = item.photos.0.iter().filter(|photo| !full(photo)).count();
        if weak > 0 {
            results.push(Failed {
                rule_id: "punchlist.photo_evidence_located",
                severity: "info",
                message: told("photo_weak", ctx.language)?
                    .replace("{count}", &weak.to_string())
                    .replace("{title}", &title(item)),
                element_ref: item.id.clone(),
                suggestion: told("photo_weak_fix", ctx.language)?,
            });
        }
    }
    Reply::json(&Report { status: if warned { "warnings" } else { "passed" }, checked, results })
}
