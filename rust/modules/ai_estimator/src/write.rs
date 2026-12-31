//! A person edits a work group, or picks another of its candidates by hand.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Rule, Stop, Update, Written,
    body::{record, text},
    json::dumps,
    moment, projects,
    stored::{Record, failed, plain},
    text::is_id,
};
use serde_json::{Map, Value, json};

use crate::{Group, detail, plain_decimal, words};

/// What Python words, or reads in its own way.
const PYTHON: Stop = Stop::Forward("an edit Python refuses or reads its own way");

/// `GroupStatus` without the two that assert a decision, which Python refuses here.
const STATUSES: [&str; 6] = ["unmatched", "suggested", "skipped", "tbd", "needs_human", "applied"];

pub struct Edit {
    description: Option<String>,
    chosen_unit: Option<String>,
    quantities: Option<String>,
    notes: Option<String>,
    candidate: Option<String>,
    status: Option<String>,
}

/// `dict[str, float]`, written as the column stores it.
fn quantities(value: &Value) -> Option<String> {
    let mut floats = Map::new();
    for (key, value) in record(value)? {
        let number = value.as_f64().filter(|n| plain(*n))?;
        floats.insert(key, json!(number));
    }
    Some(dumps(&Value::Object(floats)))
}

impl Input for Edit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let any = |most| text(0, most);
        let status = |value: &Value| value.as_str().filter(|s| STATUSES.contains(s)).map(str::to_owned);
        Ok(Self {
            description: fields.get("description", any(usize::MAX))?.optional(),
            chosen_unit: fields.get("chosen_unit", any(20))?.optional(),
            quantities: fields.get("quantities", quantities)?.optional(),
            notes: fields.get("notes", any(usize::MAX))?.optional(),
            candidate: fields.get("candidate_id", any(36))?.optional(),
            status: fields.get("status", status)?.optional(),
        })
    }
}

/// `format(_dec(component.get("unit_rate") or component.get("rate")), "f")`, for a text or a whole
/// number. A fraction is spelled by Python's `float`.
fn rate(component: &Record) -> Result<String, Stop> {
    let empty = |value: &&Value| match value {
        Value::Null => true,
        Value::String(text) => text.is_empty(),
        Value::Number(number) => number.as_i64() == Some(0),
        _ => false,
    };
    let chosen = ["unit_rate", "rate"].iter().filter_map(|key| component.get(*key)).find(|value| !empty(value));
    match chosen {
        None => Ok("0".to_owned()),
        Some(Value::String(text)) if plain_decimal(text) => Ok(text.clone()),
        Some(Value::Number(number)) if number.is_i64() => Ok(number.to_string()),
        Some(_) => Err(PYTHON),
    }
}

/// One row of `_resource_breakdown`.
fn resource(component: &Record) -> Result<Value, Stop> {
    let mut factor = None;
    for key in ["quantity", "factor"] {
        let value = match component.get(key) {
            None | Some(Value::Null) => continue,
            Some(value) => value.as_f64().ok_or(PYTHON)?,
        };
        if value > 0.0 {
            factor = Some(value);
            break;
        }
    }
    let grounded = factor.is_some();
    let factor = factor.unwrap_or(1.0);
    if !plain(factor) {
        return Err(PYTHON);
    }
    let mut name = words(component, "description")?;
    for key in ["name", "code"] {
        if name.is_empty() {
            name = words(component, key)?;
        }
    }
    let kind = words(component, "type")?;
    let mut row = Map::new();
    for (key, value) in [
        ("name", json!(name)),
        ("code", json!(words(component, "code")?)),
        ("unit", json!(words(component, "unit")?)),
        ("factor", json!(factor)),
        ("unit_rate", json!(rate(component)?)),
        ("type", json!(if kind.is_empty() { "other".to_owned() } else { kind })),
    ] {
        row.insert(key.to_owned(), value);
    }
    if !grounded {
        row.insert("factor_estimated".to_owned(), Value::Bool(true));
    }
    Ok(Value::Object(row))
}

/// The components of the cost item behind a candidate, as far as this person may see the item.
async fn breakdown(change: &mut Change, candidate: &str, user: &str) -> Result<String, Stop> {
    if !is_id(candidate) {
        // `uuid.UUID` also reads other spellings of an id.
        let hex = candidate.bytes().filter(u8::is_ascii_hexdigit).count();
        return if hex == 32 { Err(PYTHON) } else { Ok("[]".to_owned()) };
    }
    let found: Option<Option<String>> = sqlx::query_scalar(
        "SELECT c.components::text FROM oe_costs_item c WHERE c.id = $1 AND (c.catalog_id IS NULL \
         OR c.catalog_id IN (SELECT id FROM oe_costs_catalog WHERE created_by = $2) \
         OR EXISTS (SELECT 1 FROM oe_users_user u WHERE u.id = $2 AND u.role = 'admin'))",
    )
    .bind(candidate)
    .bind(user)
    .fetch_optional(change.db())
    .await?;
    let Some(Some(components)) = found else { return Ok("[]".to_owned()) };
    let rows = match serde_json::from_str::<Value>(&components).map_err(|_| PYTHON)? {
        Value::Array(items) => items.iter().filter_map(Value::as_object).map(resource).collect::<Result<_, _>>()?,
        _ => Vec::new(),
    };
    Ok(dumps(&Value::Array(rows)))
}

/// `value or None` of a candidate, for a text or nothing.
fn kept(candidate: &Record, key: &str) -> Result<Option<String>, Stop> {
    match candidate.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(PYTHON),
    }
}

async fn read(change: &mut Change, run: &str, group: &str) -> Result<Group, Stop> {
    sqlx::query_as(groups!("r.id = $1 AND r.run_id = $2"))
        .bind(group)
        .bind(run)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or(PYTHON)
}

/// Picks the candidate named: its rate, its real score and the resources of its cost item.
async fn choose(change: &mut Change, update: &mut Update, group: &Group, id: &str, user: &str) -> Result<(), Stop> {
    let mut found = None;
    for entry in &group.candidates.0 {
        let entry = entry.as_object().ok_or(PYTHON)?;
        if entry.get("candidate_id").and_then(Value::as_str) == Some(id) {
            found = Some(entry);
            break;
        }
    }
    let candidate = found.ok_or(PYTHON)?;
    let score = match candidate.get("score") {
        None | Some(Value::Null) => None,
        Some(value) => {
            let score = value.as_f64().ok_or(PYTHON)?;
            if !(0.0..=1.0).contains(&score) {
                None
            } else if (score * 1e4).round() / 1e4 == score {
                Some(score)
            } else {
                // `round(score, 4)` has its own way with a half.
                return Err(PYTHON);
            }
        }
    };
    let band = kept(candidate, "confidence_band")?.filter(|band| !band.is_empty()).unwrap_or_else(|| {
        let band = match score {
            None => "none",
            Some(score) if score >= 0.78 => "high",
            Some(score) if score >= 0.62 => "medium",
            Some(_) => "low",
        };
        band.to_owned()
    });
    let resources = breakdown(change, id, user).await?;
    update.put("candidate_id", id.to_owned(), "");
    update.put("chosen_code", kept(candidate, "code")?, "");
    update.put("unit_rate", kept(candidate, "unit_rate")?, "");
    update.put("currency", kept(candidate, "currency")?.filter(|c| !c.is_empty()), "");
    update.put("score", score, "");
    update.put("confidence", score, "");
    update.put("confidence_band", band, "");
    update.put("match_method", "manual".to_owned(), "");
    update.put("resources", resources, "::text::json");
    update.put("confirmed_by", user.to_owned(), "");
    Ok(())
}

pub async fn group(ctx: Ctx, user: Principal, edit: Edit, mut change: Change) -> Result<Written, Stop> {
    let (run, id) = (ctx.id("run_id")?, ctx.id("group_id")?);
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_ai_estimator_run WHERE id = $1")
            .bind(run)
            .fetch_optional(change.db())
            .await?;
    let (project, state) = found.ok_or(PYTHON)?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    sqlx::query("SELECT 1 FROM oe_ai_estimator_group WHERE id = $1 FOR UPDATE").bind(id).execute(change.db()).await?;
    let current = read(&mut change, run, id).await?;
    if state == "applied" || state == "cancelled" {
        return Err(PYTHON);
    }
    let mut update = Update::new("oe_ai_estimator_group");
    for (column, value) in [("description", edit.description), ("chosen_unit", edit.chosen_unit), ("notes", edit.notes)]
    {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    if let Some(quantities) = edit.quantities {
        update.put("quantities", quantities, "::text::json");
    }
    let chosen = edit.candidate.is_some();
    if let Some(candidate) = &edit.candidate {
        choose(&mut change, &mut update, &current, candidate, &user.id).await?;
    }
    // An explicit status wins over the override's own.
    if let Some(status) = edit.status.or_else(|| chosen.then(|| "overridden".to_owned())) {
        update.put("status", status, "");
    }
    update.run(id, change.db()).await?;
    if chosen {
        sqlx::query("UPDATE oe_ai_estimator_group SET confirmed_at = now() WHERE id = $1")
            .bind(id)
            .execute(change.db())
            .await?;
    }
    let reply = detail(read(&mut change, run, id).await?)?;
    Ok(change.done(reply, History::Silent("Python writes none"), Events::Silent("Python publishes none")))
}
