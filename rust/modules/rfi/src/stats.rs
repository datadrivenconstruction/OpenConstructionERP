//! The totals of a register, counted over its newest requests.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, json::one_decimal};
use serde::Serialize;
use serde_json::{Map, Value};
use time::OffsetDateTime;

use crate::{DEFAULT_TYPE, answered, overdue};

#[derive(sqlx::FromRow)]
struct Row {
    status: String,
    request_type: String,
    response_due_date: Option<String>,
    responded_at: Option<String>,
    cost_impact: bool,
    schedule_impact: bool,
    created_at: OffsetDateTime,
}

#[derive(Debug, Default, PartialEq, Serialize)]
struct OfType {
    total: u32,
    open: u32,
    overdue: u32,
    answered: u32,
    closed: u32,
}

#[derive(Serialize)]
struct Stats {
    total: usize,
    by_status: Map<String, Value>,
    by_type: Map<String, Value>,
    open: u32,
    overdue: u32,
    avg_days_to_response: Option<f64>,
    cost_impact_count: usize,
    schedule_impact_count: usize,
}

/// The names in both tables stand in the order they are first met, as in Python.
const ROWS: &str = "\
    SELECT status, request_type, response_due_date, responded_at, cost_impact, schedule_impact, created_at \
      FROM oe_rfi_rfi WHERE project_id = $1 ORDER BY created_at DESC LIMIT 10000";

/// `sum()` in Python, which carries the rounding error of every step along.
fn sum(values: &[f64]) -> f64 {
    let (mut total, mut lost) = (0.0_f64, 0.0_f64);
    for value in values {
        let next = total + value;
        lost += if total.abs() >= value.abs() { (total - next) + value } else { (value - next) + total };
        total = next;
    }
    total + lost
}

/// The entry of a name, added when it is new.
fn entry<'a, T: Default>(found: &'a mut Vec<(String, T)>, name: &str) -> &'a mut T {
    let at = found.iter().position(|(known, _)| known == name).unwrap_or_else(|| {
        found.push((name.to_owned(), T::default()));
        found.len() - 1
    });
    &mut found[at].1
}

fn table<T: Serialize>(found: Vec<(String, T)>) -> Result<Map<String, Value>, Stop> {
    let one = |(name, value)| Ok((name, serde_json::to_value(value).map_err(|_| Stop::Forward("a total"))?));
    found.into_iter().map(one).collect()
}

#[allow(clippy::cast_precision_loss)] // Python divides the same whole numbers as fractions.
fn count(rows: &[Row], now: OffsetDateTime) -> Result<Stats, Stop> {
    let mut by_status: Vec<(String, u32)> = Vec::new();
    let mut by_type: Vec<(String, OfType)> = Vec::new();
    let mut waited = Vec::new();
    for row in rows {
        *entry(&mut by_status, &row.status) += 1;
        let code = if row.request_type.is_empty() { DEFAULT_TYPE } else { &row.request_type };
        let kind = entry(&mut by_type, code);
        kind.total += 1;
        match row.status.as_str() {
            "answered" => kind.answered += 1,
            "closed" => kind.closed += 1,
            "draft" | "open" => kind.open += 1,
            _ => {}
        }
        kind.overdue += u32::from(overdue(&row.status, row.response_due_date.as_deref(), now)?);
        if let Some(at) = answered(&row.status, row.responded_at.as_deref())? {
            let seconds = (at - row.created_at).whole_microseconds() as f64 / 1e6;
            waited.push((seconds / 86400.0).max(0.0));
        }
    }
    let of_all = |part: fn(&OfType) -> u32| by_type.iter().map(|(_, kind)| part(kind)).sum();
    Ok(Stats {
        total: rows.len(),
        open: of_all(|kind| kind.open),
        overdue: of_all(|kind| kind.overdue),
        by_status: table(by_status)?,
        by_type: table(by_type)?,
        avg_days_to_response: (!waited.is_empty()).then(|| one_decimal(sum(&waited) / waited.len() as f64)),
        cost_impact_count: rows.iter().filter(|row| row.cost_impact).count(),
        schedule_impact_count: rows.iter().filter(|row| row.schedule_impact).count(),
    })
}

pub async fn stats(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Row> = sqlx::query_as(ROWS).bind(ctx.project()?).fetch_all(&ctx.pool).await?;
    Reply::json(&count(&rows, OffsetDateTime::now_utc())?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn adds_as_python_does() {
        assert_eq!(sum(&[0.1; 10]), 1.0);
        assert_eq!(sum(&[1e16, 1.0, -1e16]), 1.0);
        assert_eq!(sum(&[]), 0.0);
    }

    #[test]
    fn counts() {
        let created_at = OffsetDateTime::UNIX_EPOCH;
        let row = |status: &str, kind: &str, due: Option<&str>, at: Option<&str>| Row {
            status: status.into(),
            request_type: kind.into(),
            response_due_date: due.map(Into::into),
            responded_at: at.map(Into::into),
            cost_impact: status == "open",
            schedule_impact: false,
            created_at,
        };
        let rows = [
            row("open", "TQ", Some("1970-01-05"), None),
            row("answered", "", Some("1970-01-05"), Some("1970-01-02T12:00:00+00:00")),
            row("closed", "TQ", None, Some("1970-01-02")),
            row("closed", "TQ", None, Some("1969-01-02")),
            row("void", "TQ", None, Some("1970-01-02")),
        ];
        let stats = count(&rows, created_at + time::Duration::days(9)).unwrap();
        let text = serde_json::to_string(&stats).unwrap();
        assert_eq!(
            text,
            r#"{"total":5,"by_status":{"open":1,"answered":1,"closed":2,"void":1},"by_type":{"TQ":{"total":4,"open":1,"overdue":1,"answered":0,"closed":2},"RFI":{"total":1,"open":0,"overdue":0,"answered":1,"closed":0}},"open":1,"overdue":1,"avg_days_to_response":0.8,"cost_impact_count":1,"schedule_impact_count":0}"#
        );
        assert_eq!(count(&[], created_at).unwrap().avg_days_to_response, None);
    }
}
