//! The counts of a project. The hours are fractions in Python too and are added in its order.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    json::one_decimal,
    stored::{Stored, failed, plain},
};
use serde::Serialize;
use serde_json::{Map, Value};

#[derive(Serialize)]
struct Summary {
    total: i64,
    by_status: Map<String, Value>,
    by_type: Map<String, Value>,
    total_workforce_hours: f64,
    total_delay_hours: f64,
}

const TOTAL: &str = "\
    SELECT count(*), COALESCE(sum(delay_hours), 0) FROM oe_fieldreports_report WHERE project_id = $1";
/// Two queries without an order: the groups come in the order of the database, as for Python.
const BY_STATUS: &str = "SELECT status, count(*) FROM oe_fieldreports_report WHERE project_id = $1 GROUP BY status";
const BY_TYPE: &str =
    "SELECT report_type, count(*) FROM oe_fieldreports_report WHERE project_id = $1 GROUP BY report_type";
const CREWS: &str = "\
    SELECT COALESCE(NULLIF(workforce::text, 'null'), '[]') FROM oe_fieldreports_report WHERE project_id = $1";

pub async fn answer(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let (total, delays): (i64, f64) = sqlx::query_as(TOTAL).bind(project).fetch_one(&ctx.pool).await?;
    let mut groups = [Map::new(), Map::new()];
    for (group, query) in groups.iter_mut().zip([BY_STATUS, BY_TYPE]) {
        let rows: Vec<(String, i64)> = sqlx::query_as(query).bind(project).fetch_all(&ctx.pool).await?;
        group.extend(rows.into_iter().map(|(name, count)| (name, Value::from(count))));
    }
    let [by_status, by_type] = groups;
    let crews: Vec<Stored<Vec<Value>>> =
        sqlx::query_scalar(CREWS).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut hours = 0.0;
    for entry in crews.iter().flat_map(|crew| &crew.0) {
        hours += worked(entry)?;
    }
    Reply::json(&Summary {
        total,
        by_status,
        by_type,
        total_workforce_hours: rounded(hours)?,
        total_delay_hours: rounded(delays)?,
    })
}

fn rounded(hours: f64) -> Result<f64, Stop> {
    let hours = one_decimal(hours);
    if plain(hours) { Ok(hours) } else { Err(Stop::Forward("hours Python writes with an exponent")) }
}

/// People times hours. An entry of another shape counts for nothing.
fn worked(entry: &Value) -> Result<f64, Stop> {
    let Value::Object(fields) = entry else { return Ok(0.0) };
    let Some(count) = number(fields.get("count"))? else { return Ok(0.0) };
    let Some(hours) = number(fields.get("hours"))? else { return Ok(0.0) };
    Ok(count * hours)
}

/// `float(value or 0)`, or nothing where Python cannot make a number of it.
fn number(value: Option<&Value>) -> Result<Option<f64>, Stop> {
    match value {
        None | Some(Value::Null) => Ok(Some(0.0)),
        Some(Value::Bool(value)) => Ok(Some(f64::from(u8::from(*value)))),
        Some(Value::Number(number)) => Ok(number.as_f64()),
        Some(Value::String(text)) if text.is_empty() => Ok(Some(0.0)),
        Some(Value::String(_)) => Err(Stop::Forward("a number that is stored as text")),
        Some(Value::Array(items)) => Ok(items.is_empty().then_some(0.0)),
        Some(Value::Object(fields)) => Ok(fields.is_empty().then_some(0.0)),
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn hours_of_an_entry() {
        for (entry, hours) in [
            (json!({"count": 3, "hours": 7.5}), 22.5),
            (json!({"count": 3}), 0.0),
            (json!({"count": null, "hours": 8}), 0.0),
            (json!({"count": true, "hours": 8}), 8.0),
            (json!({"count": 2, "hours": [8]}), 0.0),
            (json!({"count": {"a": 1}, "hours": "8"}), 0.0),
            (json!("crew"), 0.0),
        ] {
            assert_eq!(worked(&entry).unwrap(), hours, "{entry}");
        }
        assert!(worked(&json!({"count": 2, "hours": "8"})).is_err());
    }
}
