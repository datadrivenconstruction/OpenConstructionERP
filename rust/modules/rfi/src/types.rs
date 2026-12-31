//! The catalogue of request types of a project, with the number of requests of each.

use std::collections::HashMap;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    json::{record, texts},
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;

use crate::presets;

const DEFAULT_TYPE: &str = "RFI";
const DEFAULT_DAYS: i32 = 14;
const DEFAULT_DIGITS: i32 = 4;

/// `REQUIRED_FIELD_CHOICES` of `modules/rfi/request_types.py`.
const CHOICES: [&str; 7] = [
    "assigned_to",
    "response_due_date",
    "discipline",
    "priority",
    "linked_drawing_ids",
    "cost_impact_value",
    "schedule_impact_days",
];

#[derive(FromRow)]
struct Row {
    id: Id,
    code: String,
    name_i18n: String,
    description_i18n: String,
    number_prefix: String,
    number_digits: i32,
    default_response_days: Option<i32>,
    required_fields: String,
    default_route_id: Option<Id>,
    is_active: bool,
    sort_order: i32,
    preset_code: Option<String>,
}

#[derive(Serialize)]
struct Kind<'a> {
    id: Option<Id>,
    project_id: &'a str,
    code: String,
    name: String,
    name_i18n: Map<String, Value>,
    description_i18n: Map<String, Value>,
    number_prefix: String,
    number_digits: i32,
    default_response_days: Option<i32>,
    response_days: i32,
    required_fields: Vec<String>,
    default_route_id: Option<Id>,
    is_active: bool,
    is_builtin: bool,
    sort_order: i32,
    preset_code: Option<String>,
    request_count: i64,
}

#[derive(Serialize)]
struct Catalogue<'a> {
    items: Vec<Kind<'a>>,
    total: usize,
    required_field_choices: [&'static str; 7],
}

/// A stored object of names by language.
fn names(stored: &str) -> Result<Map<String, Value>, Stop> {
    let names = if stored == "null" { Map::new() } else { record(stored)? };
    if names.values().all(Value::is_string) { Ok(names) } else { Err(Stop::Forward("a name that is no text")) }
}

fn english(names: &Map<String, Value>, code: &str) -> String {
    names.get("en").and_then(Value::as_str).filter(|name| !name.is_empty()).unwrap_or(code).to_owned()
}

const KINDS: &str = "SELECT t.id, t.code, COALESCE(t.name_i18n::text, 'null') AS name_i18n, \
    COALESCE(t.description_i18n::text, 'null') AS description_i18n, t.number_prefix, t.number_digits, \
    t.default_response_days, COALESCE(t.required_fields::text, 'null') AS required_fields, t.default_route_id, \
    t.is_active, t.sort_order, t.preset_code FROM oe_rfi_request_type t WHERE t.project_id = $1 \
    ORDER BY t.sort_order, t.code";

pub async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let counted: Vec<(String, i64)> =
        sqlx::query_as("SELECT request_type, count(*) FROM oe_rfi_rfi WHERE project_id = $1 GROUP BY request_type")
            .bind(project)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    let counts: HashMap<String, i64> = counted.into_iter().collect();
    let count = |code: &str| counts.get(code).copied().unwrap_or(0);
    let rows: Vec<Row> = sqlx::query_as(KINDS).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut items = Vec::with_capacity(rows.len() + 1);
    if !rows.iter().any(|row| row.code == DEFAULT_TYPE) {
        let shipped = presets::default_type()?;
        let name_i18n = shipped.name_i18n.unwrap_or_default();
        items.push(Kind {
            id: None,
            project_id: project,
            code: DEFAULT_TYPE.to_owned(),
            name: english(&name_i18n, DEFAULT_TYPE),
            name_i18n,
            description_i18n: shipped.description_i18n.unwrap_or_default(),
            number_prefix: shipped.number_prefix.filter(|p| !p.is_empty()).unwrap_or_else(|| DEFAULT_TYPE.to_owned()),
            number_digits: shipped.number_digits.unwrap_or(DEFAULT_DIGITS),
            default_response_days: shipped.default_response_days,
            response_days: shipped.default_response_days.filter(|days| *days != 0).unwrap_or(DEFAULT_DAYS),
            required_fields: shipped.required_fields.unwrap_or_default(),
            default_route_id: None,
            is_active: true,
            is_builtin: true,
            sort_order: shipped.sort_order.unwrap_or(0),
            preset_code: None,
            request_count: count(DEFAULT_TYPE),
        });
    }
    for row in rows {
        let name_i18n = names(&row.name_i18n)?;
        items.push(Kind {
            request_count: count(&row.code),
            name: english(&name_i18n, &row.code),
            name_i18n,
            description_i18n: names(&row.description_i18n)?,
            number_digits: if row.number_digits == 0 { DEFAULT_DIGITS } else { row.number_digits },
            response_days: row.default_response_days.filter(|days| *days != 0).unwrap_or(DEFAULT_DAYS),
            required_fields: texts(&row.required_fields)?,
            id: Some(row.id),
            project_id: project,
            code: row.code,
            number_prefix: row.number_prefix,
            default_response_days: row.default_response_days,
            default_route_id: row.default_route_id,
            is_active: row.is_active,
            is_builtin: false,
            sort_order: row.sort_order,
            preset_code: row.preset_code,
        });
    }
    Reply::json(&Catalogue { total: items.len(), items, required_field_choices: CHOICES })
}
