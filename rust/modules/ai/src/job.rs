//! One estimate job, `_build_job_response`. The stored result of a model is free JSON: what Python
//! would convert rather than copy is left to Python, and so is a job that is not the caller's.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, moment,
    num::{Num, Plain},
    stored,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};

const ODD: Stop = Stop::Forward("a stored result Python converts");

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    user_id: Id,
    project_id: Option<Id>,
    input_type: String,
    input_text: Option<String>,
    input_filename: Option<String>,
    status: String,
    result: Option<String>,
    error_message: Option<String>,
    model_used: Option<String>,
    tokens_used: i32,
    duration_ms: i32,
    cost: f64,
    created: String,
    updated: String,
}

#[derive(Serialize)]
struct Item {
    ordinal: String,
    description: String,
    unit: String,
    quantity: f64,
    unit_rate: Plain,
    total: f64,
    classification: Map<String, Value>,
    category: String,
    confidence: Option<f64>,
}

#[derive(Serialize)]
struct Job {
    id: Id,
    user_id: Id,
    project_id: Option<Id>,
    input_type: String,
    input_text: Option<String>,
    input_filename: Option<String>,
    status: String,
    items: Vec<Item>,
    currency: String,
    error_message: Option<String>,
    model_used: Option<String>,
    tokens_used: i32,
    duration_ms: i32,
    cost_usd_estimate: Plain,
    grand_total: Plain,
    created_at: String,
    updated_at: String,
}

/// `str(item.get(name, usual))` of a text.
fn text(fields: &Map<String, Value>, name: &str, usual: &str) -> Result<String, Stop> {
    match fields.get(name) {
        None => Ok(usual.to_owned()),
        Some(Value::String(text)) => Ok(text.clone()),
        Some(_) => Err(ODD),
    }
}

/// `float(item.get(name, 0))` of a number.
fn number(fields: &Map<String, Value>, name: &str) -> Result<f64, Stop> {
    let value = match fields.get(name) {
        None => 0.0,
        Some(value) => value.as_f64().ok_or(ODD)?,
    };
    if stored::plain(value) { Ok(value) } else { Err(ODD) }
}

/// `Decimal(str(item.get("unit_rate", 0) or 0))`.
fn rate(fields: &Map<String, Value>) -> Result<Num, Stop> {
    match fields.get("unit_rate") {
        None | Some(Value::Null) => Ok(Num::ZERO),
        Some(Value::Number(value)) if value.as_f64() == Some(0.0) => Ok(Num::ZERO),
        // A float is written with its point, as `str` does.
        Some(Value::Number(value)) => Num::read(&value.to_string())?.ok_or(ODD),
        Some(_) => Err(ODD),
    }
}

fn item(fields: &Map<String, Value>) -> Result<Item, Stop> {
    let classification = match fields.get("classification") {
        None => Map::new(),
        Some(Value::Object(codes)) if codes.values().all(Value::is_string) => codes.clone(),
        Some(_) => return Err(ODD),
    };
    let confidence = match fields.get("confidence") {
        Some(Value::Bool(_)) => return Err(ODD),
        Some(Value::Number(_)) => Some(number(fields, "confidence")?),
        _ => None,
    };
    Ok(Item {
        ordinal: text(fields, "ordinal", "")?,
        description: text(fields, "description", "")?,
        unit: text(fields, "unit", "m2")?,
        quantity: number(fields, "quantity")?,
        unit_rate: Plain(rate(fields)?),
        total: number(fields, "total")?,
        classification,
        category: text(fields, "category", "General")?,
        confidence,
    })
}

/// The priced lines, the first currency any of them names and their sum.
fn lines(result: Option<&str>) -> Result<(Vec<Item>, String, Num), Stop> {
    let mut items = Vec::new();
    let mut currency = String::new();
    let mut sum = Num::ZERO;
    if let Some(text) = result
        && let Value::Array(listed) = serde_json::from_str::<Value>(text).map_err(|_| ODD)?
    {
        for fields in listed.iter().filter_map(Value::as_object) {
            let line = item(fields)?;
            sum = sum.plus(Num::of_float(line.total)?)?;
            items.push(line);
            if currency.is_empty()
                && let Some(Value::String(named)) = fields.get("currency")
            {
                py_strip(named).clone_into(&mut currency);
            }
        }
    }
    Ok((items, currency, sum.round_even(2)?))
}

pub async fn job(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Row> = sqlx::query_as(concat!(
        "SELECT j.id, j.user_id, j.project_id, j.input_type, j.input_text, j.input_filename, j.status, ",
        "j.result::text AS result, j.error_message, j.model_used, j.tokens_used, j.duration_ms, ",
        "j.cost_usd_estimate::float8 AS cost, ",
        moment!("j.created_at"),
        " AS created, ",
        moment!("j.updated_at"),
        " AS updated FROM oe_ai_estimate_job j WHERE j.id = $1 AND j.user_id = $2"
    ))
    .bind(ctx.id("job_id")?)
    .bind(&user.id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no job of this user, which Python says in the reader's language"))?;
    let (items, currency, grand_total) = lines(row.result.as_deref())?;
    // `Decimal(str(cost or 0.0))`: a zero of either sign reads as "0.0".
    let cost = if row.cost == 0.0 { 0.0 } else { row.cost };
    Reply::json(&Job {
        id: row.id,
        user_id: row.user_id,
        project_id: row.project_id,
        input_type: row.input_type,
        input_text: row.input_text,
        input_filename: row.input_filename,
        status: row.status,
        items,
        currency,
        error_message: row.error_message,
        model_used: row.model_used,
        tokens_used: row.tokens_used,
        duration_ms: row.duration_ms,
        cost_usd_estimate: Plain(Num::of_float(cost)?),
        grand_total: Plain(grand_total),
        created_at: row.created,
        updated_at: row.updated,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_result_is_summed_as_python_sums_it() {
        let stored = r#"[{"total": 10.005, "unit_rate": 12.0, "currency": " "}, 3, {"total": 2, "currency": " EUR "}]"#;
        let (items, currency, total) = lines(Some(stored)).unwrap();
        assert_eq!((items.len(), currency.as_str()), (2, "EUR"));
        assert_eq!(Plain(total).to_string(), "12.00");
        assert_eq!(items[0].unit_rate.to_string(), "12.0");
        assert_eq!(Plain(lines(None).unwrap().2).to_string(), "0.00");
        assert!(lines(Some(r#"[{"total": "3"}]"#)).is_err());
    }
}
