//! The hours of a batch beside the hours of the field reports, the site diary and the approved timesheets.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    json::truthy,
    num::Num,
    stored::{Id, Stored, failed},
    text::day,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

/// Who worked, by the resource or else by the trade, and on which day.
type Key = (String, Option<String>);

#[derive(FromRow)]
pub struct Logged {
    pub kind: String,
    pub day: Option<String>,
    pub hours: Option<String>,
    pub overtime: Option<String>,
    pub metadata: Stored<Option<Value>>,
}

#[derive(FromRow)]
struct Paid {
    resource_id: Option<Id>,
    worker: String,
    work_date: Option<String>,
    hours: String,
}

#[derive(FromRow)]
struct Sheet {
    resource_id: String,
    day: String,
    hours: Option<String>,
}

#[derive(Serialize)]
struct Row {
    worker_key: String,
    work_date: Option<String>,
    resource_id: Option<Id>,
    batch_hours: String,
    source_hours: String,
    delta_hours: String,
    matched: bool,
}

#[derive(Serialize)]
struct Agreement {
    batch_id: Id,
    project_id: Id,
    batch_total_hours: String,
    source_total_hours: String,
    delta_total_hours: String,
    balanced: bool,
    rows: Vec<Row>,
}

/// A number of hours that is not negative, zero for anything else.
pub fn hours(text: Option<&str>) -> Result<Num, Stop> {
    let Some(text) = text else { return Ok(Num::ZERO) };
    Ok(Num::read(text)?.filter(|value| !value.is_negative()).unwrap_or(Num::ZERO))
}

/// A bound for a column of days. Python also reads other spellings of a day.
pub fn bound(text: Option<&str>) -> Result<Option<&str>, Stop> {
    let Some(text) = text.filter(|text| !text.is_empty()) else { return Ok(None) };
    let first = text.get(..10).filter(|first| day(first).is_some());
    first.map(Some).ok_or(Stop::Forward("a period that is no plain day"))
}

/// The resource a record names in its extra data.
pub fn resource(metadata: Option<&Value>) -> Result<Option<String>, Stop> {
    match metadata.and_then(|fields| fields.get("resource_id")).filter(|value| truthy(value)) {
        None => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(Stop::Forward("a resource that is no text")),
    }
}

pub const REPORTS: &str = "\
    SELECT w.worker_type AS kind, r.report_date::text AS day, w.hours_worked AS hours, w.overtime_hours AS overtime, \
           w.metadata::text AS metadata \
      FROM oe_fieldreports_workforce w JOIN oe_fieldreports_report r ON r.id = w.field_report_id \
     WHERE r.project_id = $1 AND ($2::text IS NULL OR r.report_date >= $2::date) \
       AND ($3::text IS NULL OR r.report_date <= $3::date)";

pub const DIARY: &str = "\
    SELECT a.activity_type AS kind, d.entry_date AS day, a.hours::text AS hours, NULL::text AS overtime, \
           a.metadata::text AS metadata \
      FROM oe_field_diary_activity a JOIN oe_field_diary_entry d ON d.id = a.entry_id \
     WHERE d.project_id = $1 AND a.activity_type IN ('work', 'inspection') \
       AND ($2::text IS NULL OR d.entry_date >= $2) AND ($3::text IS NULL OR d.entry_date <= $3)";

const SHEETS: &str = "\
    SELECT l.resource_id, s.date::text AS day, l.hours::text AS hours \
      FROM oe_field_time_line l JOIN oe_field_time_timesheet s ON s.id = l.timesheet_id \
     WHERE s.project_id = $1 AND s.status = 'approved' AND s.reverses_id IS NULL AND l.resource_id IS NOT NULL \
       AND ($2::text IS NULL OR s.date >= $2::date) AND ($3::text IS NULL OR s.date <= $3::date)";

/// The hours on site by worker and day. A timesheet takes the place of the other records of that person and day.
async fn on_site(ctx: &Ctx, project: &str, from: Option<&str>, until: Option<&str>) -> Result<HashMap<Key, Num>, Stop> {
    let (first, last) = (bound(from)?, bound(until)?);
    let mut logged: Vec<Logged> =
        sqlx::query_as(REPORTS).bind(project).bind(first).bind(last).fetch_all(&ctx.pool).await.map_err(failed)?;
    let diary: Vec<Logged> = sqlx::query_as(DIARY)
        .bind(project)
        .bind(from.filter(|text| !text.is_empty()))
        .bind(until.filter(|text| !text.is_empty()))
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let sheets: Vec<Sheet> =
        sqlx::query_as(SHEETS).bind(project).bind(first).bind(last).fetch_all(&ctx.pool).await.map_err(failed)?;
    logged.extend(diary);

    let mut found: HashMap<Key, Num> = HashMap::new();
    let mut covered: HashSet<Key> = HashSet::new();
    for sheet in sheets {
        let worked = hours(sheet.hours.as_deref())?;
        if worked.is_positive() {
            let key = (sheet.resource_id, Some(sheet.day));
            covered.insert(key.clone());
            add(&mut found, key, worked)?;
        }
    }
    for log in logged {
        let worked = hours(log.hours.as_deref())?.plus(hours(log.overtime.as_deref())?)?;
        if !worked.is_positive() {
            continue;
        }
        let named = resource(log.metadata.0.as_ref())?;
        let known = named.is_some();
        let trade = if log.kind.is_empty() { "labour".to_owned() } else { log.kind };
        let key = (named.unwrap_or(trade), log.day);
        if !(known && covered.contains(&key)) {
            add(&mut found, key, worked)?;
        }
    }
    Ok(found)
}

fn add(found: &mut HashMap<Key, Num>, key: Key, worked: Num) -> Result<(), Stop> {
    let sum = found.entry(key).or_insert(Num::ZERO);
    *sum = sum.plus(worked)?;
    Ok(())
}

pub async fn reconcile_batch(ctx: Ctx, user: Principal) -> Outcome {
    let batch = crate::opened(&ctx, &user).await?;
    let site = on_site(&ctx, &batch.project_id.0, batch.period_start.as_deref(), batch.period_end.as_deref()).await?;
    let entries: Vec<Paid> = sqlx::query_as(
        "SELECT resource_id, worker, work_date, hours FROM oe_payroll_entry WHERE batch_id = $1 \
         ORDER BY work_date, worker",
    )
    .bind(&batch.id.0)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut paid: HashMap<Key, (Num, Option<Id>, String)> = HashMap::new();
    for entry in entries {
        let worker = entry.resource_id.as_ref().map_or(&entry.worker, |id| &id.0).clone();
        let before = paid.get(&(worker.clone(), entry.work_date.clone())).map_or(Num::ZERO, |known| known.0);
        let sum = before.plus(hours(Some(&entry.hours))?)?;
        paid.insert((worker, entry.work_date), (sum, entry.resource_id, entry.worker));
    }
    let mut keys: Vec<Key> = paid.keys().chain(site.keys().filter(|key| !paid.contains_key(*key))).cloned().collect();
    keys.sort_by(|a, b| place(a).cmp(&place(b)));
    if keys.windows(2).any(|pair| place(&pair[0]) == place(&pair[1])) {
        return Err(Stop::Forward("rows without an order"));
    }
    let (mut batch_total, mut source_total) = (Num::ZERO, Num::ZERO);
    let mut rows = Vec::with_capacity(keys.len());
    for key in keys {
        let source = site.get(&key).copied().unwrap_or(Num::ZERO);
        let (own, resource_id, worker_key) = paid.remove(&key).unwrap_or((Num::ZERO, None, key.0));
        let delta = own.minus(source)?.round_even(2)?;
        batch_total = batch_total.plus(own)?;
        source_total = source_total.plus(source)?;
        rows.push(Row {
            worker_key,
            work_date: key.1,
            resource_id,
            batch_hours: own.round_even(2)?.to_string(),
            source_hours: source.round_even(2)?.to_string(),
            delta_hours: delta.to_string(),
            matched: delta.is_zero(),
        });
    }
    let delta = batch_total.minus(source_total)?.round_even(2)?;
    Reply::json(&Agreement {
        batch_id: batch.id,
        project_id: batch.project_id,
        batch_total_hours: batch_total.round_even(2)?.to_string(),
        source_total_hours: source_total.round_even(2)?.to_string(),
        delta_total_hours: delta.to_string(),
        balanced: delta.is_zero(),
        rows,
    })
}

/// The order of the rows: the day, then the worker.
fn place(key: &Key) -> (&str, &str) {
    (key.1.as_deref().unwrap_or(""), &key.0)
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn bounds() {
        assert_eq!(bound(Some("2026-03-01T00:00")).unwrap(), Some("2026-03-01"));
        assert_eq!(bound(Some("")).unwrap(), None);
        assert!(bound(Some("20260301")).is_err());
    }

    #[test]
    fn hours_and_resources() {
        for (text, read) in [(Some("7.50"), "7.50"), (Some("-1"), "0"), (Some("x"), "0"), (None, "0")] {
            assert_eq!(hours(text).unwrap().to_string(), read);
        }
        assert_eq!(resource(Some(&json!({"resource_id": "a"}))).unwrap().as_deref(), Some("a"));
        assert_eq!(resource(Some(&json!([]))).unwrap(), None);
        assert!(resource(Some(&json!({"resource_id": 5}))).is_err());
    }
}
