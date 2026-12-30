//! The records of one kind in a project that a register entry can be linked to.

use oe_core::{Ctx, Outcome, Principal, ask, text::py_strip};
use serde_json::{Value, json};

/// The form Python's `isoformat` gives a moment.
macro_rules! iso {
    ($column:literal) => {
        concat!(
            "replace(to_char(",
            $column,
            r#" AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"+00:00"'), '.000000+', '+')"#
        )
    };
}

/// Id, number, title, status, date and severity of the newest rows of one table.
macro_rules! rows {
    ($table:literal, $number:expr, $title:expr, $date:expr, $severity:expr) => {
        concat!(
            "SELECT id::text, ",
            $number,
            "::text, ",
            $title,
            "::text, status::text, ",
            $date,
            "::text, ",
            $severity,
            "::text FROM ",
            $table,
            " WHERE project_id = $1 ORDER BY created_at DESC LIMIT 500"
        )
    };
}

fn statement(kind: &str) -> Option<&'static str> {
    Some(match kind {
        "permit_condition" => rows!("oe_permits_condition", "number", "text", "due_date", "NULL"),
        "safety_incident" => rows!("oe_safety_incident", "incident_number", "title", "incident_date", "severity"),
        "safety_observation" => {
            rows!("oe_safety_observation", "observation_number", "description", "NULL", "severity")
        }
        "hse_ptw" => rows!("oe_hse_advanced_ptw", "permit_number", "description", iso!("work_end"), "NULL"),
        "hse_jsa" => rows!("oe_hse_advanced_jsa", "NULL", "task_description", "work_date", "NULL"),
        "hse_audit" => rows!("oe_hse_advanced_audit", "audit_type", "NULL", iso!("conducted_at"), "NULL"),
        "hse_capa" => rows!("oe_hse_advanced_capa", "NULL", "title", "target_date", "NULL"),
        "quality_inspection" => rows!("oe_inspections_inspection", "inspection_number", "NULL", "NULL", "NULL"),
        "cc_inspection" => rows!("oe_cc_inspection", "inspection_number", "NULL", "NULL", "NULL"),
        _ => return None,
    })
}

type Row = (String, Option<String>, Option<String>, Option<String>, Option<String>, Option<String>);

/// A shown value is cut to 160 characters.
fn shown(value: Option<String>) -> Option<String> {
    value.map(
        |text| {
            if text.chars().count() <= 160 { text } else { text.chars().take(157).chain("...".chars()).collect() }
        },
    )
}

pub(crate) async fn candidates(ctx: Ctx, _: Principal) -> Outcome {
    let kind = ask::required(ctx.query("kind"))?;
    let needle = py_strip(ctx.query("q").unwrap_or_default()).to_lowercase();
    let rows: Vec<Row> = match statement(kind) {
        Some(text) => sqlx::query_as(text).bind(ctx.project()?).fetch_all(&ctx.pool).await?,
        None => Vec::new(),
    };
    let found: Vec<Value> = rows
        .into_iter()
        .filter_map(|(id, number, title, status, date, severity)| {
            let (number, title, status) = (shown(number), shown(title), shown(status));
            let words: Vec<&str> = [&number, &title, &status]
                .into_iter()
                .filter_map(|word| word.as_deref())
                .filter(|w| !w.is_empty())
                .collect();
            if !needle.is_empty() && !words.join(" ").to_lowercase().contains(&needle) {
                return None;
            }
            Some(json!({"id": id, "kind": kind, "number": number, "title": title, "status": status,
                        "date": shown(date), "severity": shown(severity)}))
        })
        .take(50)
        .collect();
    crate::page(found, 0, None)
}
