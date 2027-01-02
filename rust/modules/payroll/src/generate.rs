//! What the labour on site costs: as a live figure, and as a new batch with a payslip for each worker and day.

use std::collections::{HashMap, HashSet};

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Outcome, Principal, Refusal, Reply, Stop, Written, ask, body, new_id,
    num::Num,
    stored::{Stored, failed},
    text::{is_id, py_strip},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, PgConnection};

use crate::{
    agreement::{DIARY, Logged, REPORTS, bound, hours, resource},
    deductions::detail,
};

const UNORDERED: Stop = Stop::Forward("records of one worker and day that differ, which Python reads in no order");

/// Labour lines of the approved timesheets, with the name of the worker.
const SHEETS: &str = "\
    SELECT l.resource_id, s.date::text AS day, l.hours::text AS hours, r.name \
      FROM oe_field_time_line l JOIN oe_field_time_timesheet s ON s.id = l.timesheet_id \
      LEFT JOIN oe_resources_resource r ON r.id = l.resource_id \
     WHERE s.project_id = $1 AND s.status = 'approved' AND s.reverses_id IS NULL AND l.resource_id IS NOT NULL \
       AND ($2::text IS NULL OR s.date >= $2::date) AND ($3::text IS NULL OR s.date <= $3::date)";

#[derive(FromRow)]
struct Sheet {
    resource_id: String,
    day: String,
    hours: Option<String>,
    name: Option<String>,
}

/// One record of hours, with what it says of the pay.
struct Source {
    worker: String,
    day: Option<String>,
    hours: Num,
    resource: Option<String>,
    rate: Num,
    currency: String,
    from: &'static str,
}

/// The hours of a worker on a day.
struct Worked {
    worker: String,
    day: Option<String>,
    resource: Option<String>,
    rate: Num,
    currency: String,
    hours: Num,
    from: &'static str,
}

/// The currency of the project and the rate of each other one.
struct Money {
    base: String,
    rates: HashMap<String, String>,
}

fn currency(metadata: Option<&Value>) -> Result<String, Stop> {
    match metadata.and_then(|fields| fields.get("currency")) {
        None | Some(Value::Null) => Ok(String::new()),
        Some(Value::String(code)) => Ok(py_strip(code).to_uppercase()),
        Some(_) => Err(Stop::Forward("a currency that is no text")),
    }
}

fn rate(metadata: Option<&Value>) -> Result<Num, Stop> {
    match metadata.and_then(|fields| fields.get("cost_rate")) {
        None | Some(Value::Null) => Ok(Num::ZERO),
        Some(Value::String(text)) => hours(Some(text)),
        Some(Value::Number(number)) => hours(Some(&number.to_string())),
        Some(_) => Err(Stop::Forward("a pay rate that is no number")),
    }
}

/// `_collect_workforce_logs` and `_collect_diary_hours`, a record at a time.
fn logged(log: Logged, from: &'static str) -> Result<Option<Source>, Stop> {
    let worked = hours(log.hours.as_deref())?.plus(hours(log.overtime.as_deref())?)?;
    if !worked.is_positive() {
        return Ok(None);
    }
    let metadata = log.metadata.0.as_ref().filter(|metadata| metadata.is_object());
    let resource = resource(metadata)?;
    if resource.as_ref().is_some_and(|resource| !is_id(resource)) {
        return Err(Stop::Forward("a resource in another spelling"));
    }
    Ok(Some(Source {
        worker: if log.kind.is_empty() { "labour".to_owned() } else { log.kind },
        day: log.day,
        hours: worked,
        resource,
        rate: rate(metadata)?,
        currency: currency(metadata)?,
        from,
    }))
}

/// Every record of hours in the days asked for. A timesheet takes the place of the other records of that
/// person and day.
async fn sources(
    db: &mut PgConnection,
    project: &str,
    from: Option<&str>,
    until: Option<&str>,
) -> Result<Vec<Source>, Stop> {
    let (first, last) = (bound(from)?, bound(until)?);
    let reports: Vec<Logged> =
        sqlx::query_as(REPORTS).bind(project).bind(first).bind(last).fetch_all(&mut *db).await.map_err(failed)?;
    let diary: Vec<Logged> = sqlx::query_as(DIARY)
        .bind(project)
        .bind(from.filter(|text| !text.is_empty()))
        .bind(until.filter(|text| !text.is_empty()))
        .fetch_all(&mut *db)
        .await
        .map_err(failed)?;
    let sheets: Vec<Sheet> =
        sqlx::query_as(SHEETS).bind(project).bind(first).bind(last).fetch_all(&mut *db).await.map_err(failed)?;
    let mut signed = Vec::new();
    let mut covered = HashSet::new();
    for sheet in sheets {
        let worked = hours(sheet.hours.as_deref())?;
        if worked.is_positive() {
            covered.insert((sheet.resource_id.clone(), sheet.day.clone()));
            signed.push(Source {
                worker: sheet.name.filter(|name| !name.is_empty()).unwrap_or_else(|| "labour".to_owned()),
                day: Some(sheet.day),
                hours: worked,
                resource: Some(sheet.resource_id),
                rate: Num::ZERO,
                currency: String::new(),
                from: "field_timesheet",
            });
        }
    }
    let mut found = Vec::new();
    for (log, from) in
        reports.into_iter().map(|log| (log, "fieldreport")).chain(diary.into_iter().map(|log| (log, "field_diary")))
    {
        let Some(source) = logged(log, from)? else { continue };
        let key = source.resource.clone().zip(source.day.clone());
        if !key.is_some_and(|key| covered.contains(&key)) {
            found.push(source);
        }
    }
    found.append(&mut signed);
    Ok(found)
}

/// `_aggregate`: the records of one worker and day together. Python takes the rate, the currency and the name
/// of the first record it reads, so records of one kind have to agree in them.
fn together(sources: Vec<Source>, own: &HashMap<String, (Num, String)>) -> Result<Vec<Worked>, Stop> {
    let mut at: HashMap<(String, Option<String>), usize> = HashMap::new();
    let mut found: Vec<Worked> = Vec::new();
    for mut source in sources {
        if !source.rate.is_positive()
            && let Some(resource) = &source.resource
        {
            let (rate, currency) = own.get(resource).cloned().unwrap_or((Num::ZERO, String::new()));
            source.rate = rate;
            if source.currency.is_empty() {
                source.currency = currency;
            }
        }
        let key = (source.resource.clone().unwrap_or_else(|| source.worker.clone()), source.day.clone());
        let Some(row) = at.get(&key).copied() else {
            at.insert(key, found.len());
            found.push(Worked {
                worker: source.worker,
                day: source.day,
                resource: source.resource,
                rate: source.rate,
                currency: source.currency,
                hours: source.hours,
                from: source.from,
            });
            continue;
        };
        let worked = &mut found[row];
        if source.rate.is_positive() {
            if !worked.rate.is_positive() {
                worked.rate = source.rate;
            } else if worked.rate.compare(source.rate)?.is_ne() {
                return Err(UNORDERED);
            }
        }
        if worked.currency.is_empty() {
            worked.currency = source.currency;
        } else if !source.currency.is_empty() && worked.currency != source.currency {
            return Err(UNORDERED);
        }
        if worked.from == source.from && worked.worker != source.worker || worked.resource != source.resource {
            return Err(UNORDERED);
        }
        worked.hours = worked.hours.plus(source.hours)?;
    }
    Ok(found)
}

/// What a resource costs by the hour, for the records that do not say it.
async fn own_rates(db: &mut PgConnection, sources: &[Source]) -> Result<HashMap<String, (Num, String)>, Stop> {
    let ids: Vec<String> = sources
        .iter()
        .filter(|source| !source.rate.is_positive())
        .filter_map(|source| source.resource.clone())
        .collect();
    if ids.is_empty() {
        return Ok(HashMap::new());
    }
    let rows: Vec<(String, Option<String>, Option<String>)> =
        sqlx::query_as("SELECT id, default_cost_rate::text, currency FROM oe_resources_resource WHERE id = ANY($1)")
            .bind(&ids)
            .fetch_all(db)
            .await?;
    let rate = |(id, rate, currency): (String, Option<String>, Option<String>)| {
        Ok((id, (hours(rate.as_deref())?, py_strip(&currency.unwrap_or_default()).to_uppercase())))
    };
    rows.into_iter().map(rate).collect()
}

/// `_project_fx_context`.
async fn money(db: &mut PgConnection, project: &str) -> Result<Money, Stop> {
    let (currency, raw): (Option<String>, Stored<Value>) =
        sqlx::query_as("SELECT currency, COALESCE(fx_rates::text, 'null') FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_one(db)
            .await
            .map_err(failed)?;
    let said = |value: Option<&Value>| match value {
        Some(Value::String(said)) => Ok(py_strip(said).to_owned()),
        Some(Value::Number(number)) if number.as_f64() != Some(0.0) => Ok(number.to_string()),
        None | Some(Value::Null) => Ok(String::new()),
        _ => Err(Stop::Forward("a rate Python spells its own way")),
    };
    let mut rates = HashMap::new();
    for entry in raw.0.as_array().into_iter().flatten().filter_map(Value::as_object) {
        let (code, rate) = (said(entry.get("code"))?.to_uppercase(), said(entry.get("rate"))?);
        if !code.is_empty() && !rate.is_empty() {
            rates.insert(code, rate);
        }
    }
    Ok(Money { base: py_strip(&currency.unwrap_or_default()).to_uppercase(), rates })
}

impl Money {
    /// `_amount_in_base`: an amount without a rate stays as it is.
    fn cost(&self, worked: &Worked) -> Result<Num, Stop> {
        let amount = worked.hours.times(worked.rate)?;
        if worked.currency.is_empty() || self.base.is_empty() || worked.currency == self.base {
            return Ok(amount);
        }
        let Some(rate) = self.rates.get(&worked.currency) else { return Ok(amount) };
        match Num::read(rate)? {
            Some(rate) if rate.is_positive() => amount.times(rate),
            _ => Ok(amount),
        }
    }
}

async fn worked(
    db: &mut PgConnection,
    project: &str,
    from: Option<&str>,
    until: Option<&str>,
) -> Result<(Vec<Worked>, Money), Stop> {
    let sources = sources(db, project, from, until).await?;
    let own = own_rates(db, &sources).await?;
    let money = money(db, project).await?;
    Ok((together(sources, &own)?, money))
}

/// The hours and the cost of all of them.
fn totals(rows: &[Worked], money: &Money) -> Result<(Num, Num), Stop> {
    let (mut hours, mut cost) = (Num::ZERO, Num::ZERO);
    for row in rows {
        cost = cost.plus(money.cost(row)?)?;
        hours = hours.plus(row.hours)?;
    }
    Ok((hours.round_even(2)?, cost.round_even(2)?))
}

#[derive(Serialize)]
struct LabourCost<'a> {
    project_id: &'a str,
    currency: String,
    labour_cost: String,
    total_hours: String,
}

/// The days a figure is asked for.
pub fn span(ctx: &Ctx) -> Result<(Option<&str>, Option<&str>), Stop> {
    Ok((ask::text(ctx, "date_from", 0, 20)?, ask::text(ctx, "date_to", 0, 20)?))
}

pub async fn labour_cost(ctx: Ctx, _: Principal) -> Outcome {
    let (from, until) = span(&ctx)?;
    let project = ctx.project()?;
    let mut db = ctx.pool.acquire().await?;
    let (rows, money) = worked(&mut db, project, from, until).await?;
    let (hours, cost) = totals(&rows, &money)?;
    Reply::json(&LabourCost {
        project_id: project,
        currency: money.base,
        labour_cost: cost.to_string(),
        total_hours: hours.to_string(),
    })
}

pub struct Asked {
    from: Option<String>,
    until: Option<String>,
    label: Option<String>,
    notes: String,
}

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            from: fields.get("date_from", body::text(0, 20))?.optional(),
            until: fields.get("date_to", body::text(0, 20))?.optional(),
            label: fields.get("period_label", body::text(0, 120))?.optional(),
            notes: fields.get("notes", body::text(0, 2000))?.or(String::new())?,
        })
    }
}

fn first(text: &str, most: usize) -> String {
    text.chars().take(most).collect()
}

/// Who and when a payslip pays, `_day_key`.
fn payee(row: &Worked) -> (String, Option<String>) {
    (row.resource.clone().unwrap_or_else(|| row.worker.clone()), row.day.clone())
}

pub async fn generate_batch(ctx: Ctx, user: Principal, input: Asked, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let (mut rows, money) = worked(change.db(), project, input.from.as_deref(), input.until.as_deref()).await?;
    if rows.is_empty() {
        let detail = "No field labour found to generate a payroll batch";
        return Err(Refusal::new(StatusCode::NOT_FOUND, detail).into());
    }
    let paid: Vec<(Option<String>, String, Option<String>)> = sqlx::query_as(
        "SELECT e.resource_id, e.worker, e.work_date FROM oe_payroll_entry e \
           JOIN oe_payroll_batch b ON b.id = e.batch_id \
          WHERE b.project_id = $1 AND b.status IN ('approved', 'posted') AND e.work_date <> ''",
    )
    .bind(project)
    .fetch_all(change.db())
    .await?;
    let paid: HashSet<(String, Option<String>)> =
        paid.into_iter().map(|(resource, worker, day)| (resource.unwrap_or(worker), day)).collect();
    rows.retain(|row| !paid.contains(&payee(row)));
    if rows.is_empty() {
        let detail = "All field labour in this range is already paid by an approved payroll batch";
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    // The payslips are answered by day and worker, which has to tell them apart.
    let mut seen = HashSet::new();
    if !rows.iter().all(|row| seen.insert((row.day.clone(), row.worker.clone()))) {
        return Err(Stop::Forward("two workers of one name on a day, which Python answers in no order"));
    }

    let days = || rows.iter().filter_map(|row| row.day.as_ref()).filter(|day| !day.is_empty());
    let start = days().min().cloned().or(input.from);
    let end = days().max().cloned().or(input.until);
    let filled = |text: &Option<String>| text.clone().filter(|text| !text.is_empty());
    let label = filled(&input.label)
        .or_else(|| filled(&start).zip(filled(&end)).map(|(start, end)| format!("{start} - {end}")))
        .unwrap_or_else(|| "Field labour".to_owned());
    let (hours, cost) = totals(&rows, &money)?;
    let count = i32::try_from(rows.len()).map_err(|_| Stop::Forward("more payslips than a batch counts"))?;
    let batch = new_id();
    sqlx::query(
        "INSERT INTO oe_payroll_batch (id, created_at, updated_at, project_id, period_label, period_start, \
         period_end, status, currency, total_hours, total_amount, total_deductions, total_net, entry_count, notes, \
         created_by, metadata) SELECT $1, t, t, $2, $3, $4, $5, 'draft', $6, $7, $8, '0.00', $8, $9, $10, $11, \
         '{}'::json FROM clock_timestamp() t",
    )
    .bind(&batch)
    .bind(project)
    .bind(first(&label, 120))
    .bind(&start)
    .bind(&end)
    .bind(&money.base)
    .bind(hours.to_string())
    .bind(cost.to_string())
    .bind(count)
    .bind(&input.notes)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    for row in &rows {
        sqlx::query(
            "INSERT INTO oe_payroll_entry (id, created_at, updated_at, batch_id, resource_id, worker, work_date, \
             hours, rate, amount, net_amount, currency, source, metadata) \
             SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $8, $9, $10, '{}'::json FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(&batch)
        .bind(&row.resource)
        .bind(first(&row.worker, 255))
        .bind(&row.day)
        .bind(row.hours.round_even(2)?.to_string())
        .bind(row.rate.round_even(4)?.to_string())
        .bind(money.cost(row)?.round_even(2)?.to_string())
        .bind(&money.base)
        .bind(row.from)
        .execute(change.db())
        .await?;
    }
    let reply = Reply::json(&detail(&mut change, &batch).await?)?.created();
    let history = History::Silent("Python only logs that a batch was generated");
    Ok(change.done(reply, history, Events::Silent("Python tells nobody of a draft")))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn number(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    fn source(worker: &str, resource: Option<&str>, hours: &str, rate: &str, currency: &str) -> Source {
        Source {
            worker: worker.into(),
            day: Some("2026-03-02".into()),
            hours: number(hours),
            resource: resource.map(Into::into),
            rate: number(rate),
            currency: currency.into(),
            from: "fieldreport",
        }
    }

    #[test]
    fn the_same_worker_and_day_is_one_payslip() {
        let own = HashMap::from([("r".to_owned(), (number("20"), "USD".to_owned()))]);
        let sources = vec![
            source("carpenter", None, "8", "0", ""),
            source("carpenter", None, "1.5", "12.5", "USD"),
            source("Ada", Some("r"), "4", "0", ""),
        ];
        let rows = together(sources, &own).unwrap();
        let told: Vec<_> =
            rows.iter().map(|r| (r.hours.to_string(), r.rate.to_string(), r.currency.as_str())).collect();
        assert_eq!(told, [("9.5".into(), "12.5".into(), "USD"), ("4".into(), "20".into(), "USD")]);
        let money = Money { base: "EUR".into(), rates: HashMap::from([("USD".into(), "0.5".into())]) };
        let (hours, cost) = totals(&rows, &money).unwrap();
        assert_eq!((hours.to_string(), cost.to_string()), ("13.50".into(), "99.38".into()));
    }

    #[test]
    fn records_that_differ_have_no_order() {
        let two = |rate: &str, currency: &str| {
            vec![source("carpenter", None, "8", "10", "EUR"), source("carpenter", None, "1", rate, currency)]
        };
        assert!(together(two("10.00", "EUR"), &HashMap::new()).is_ok());
        assert!(together(two("11", "EUR"), &HashMap::new()).is_err());
        assert!(together(two("10", "USD"), &HashMap::new()).is_err());
    }
}
