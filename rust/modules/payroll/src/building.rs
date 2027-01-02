//! A pay period on its way in: built from the approved timesheets of the project, and built again while it is open.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Rule, Stop, Update, Written,
    body::{day, text},
    json::{dumps, truthy},
    new_id,
    num::Num,
    projects,
    stored::{Id, Record, Stored, failed},
};
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{
    PERIOD_HELD, Period,
    pay::{Pay, Profile, Work, profile_for, totals_by_type},
    period::{changed, made},
};

const NO_HISTORY: History = History::Silent("the events of the period are its own table");
const NO_EVENTS: Events = Events::Silent("a period that is built is only written down in its own history");

/// Write down in the history of the period what was done to it.
async fn note(
    db: &mut PgConnection,
    period: &str,
    action: &str,
    reason: &str,
    actor: &str,
    details: Value,
) -> Result<(), Stop> {
    sqlx::query(
        "INSERT INTO oe_payroll_period_event (id, created_at, updated_at, period_id, action, reason, actor_id, \
         details) SELECT $1, t, t, $2, $3, $4, $5, $6::text::json FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(period)
    .bind(action)
    .bind(reason)
    .bind(actor)
    .bind(dumps(&details))
    .execute(db)
    .await?;
    Ok(())
}

#[derive(FromRow)]
struct Worked {
    id: String,
    resource_id: String,
    employer_kind: Option<String>,
    hours: String,
    cost_code: String,
    started: Option<i64>,
    ended: Option<i64>,
    date: String,
    week: String,
    weekday: i32,
    metadata: Stored<Value>,
    name: Option<String>,
    code: Option<String>,
    rate: Option<String>,
    person: Option<Stored<Value>>,
}

/// The approved labour of the project in the days of the period. A reversed sheet is no longer approved, and
/// the sheet that reverses it is left out as well.
const WORKED: &str = "\
    SELECT l.id, l.resource_id, l.employer_kind, l.hours::text AS hours, l.cost_code, \
           (EXTRACT(EPOCH FROM l.started_at) * 1000000)::bigint AS started, \
           (EXTRACT(EPOCH FROM l.ended_at) * 1000000)::bigint AS ended, \
           s.date::text AS date, to_char(s.date, 'IYYY-\"W\"IW') AS week, \
           EXTRACT(ISODOW FROM s.date)::int AS weekday, s.metadata::text AS metadata, \
           r.name, r.code, r.default_cost_rate::text AS rate, r.metadata::text AS person \
      FROM oe_field_time_timesheet s JOIN oe_field_time_line l ON l.timesheet_id = s.id \
      LEFT JOIN oe_resources_resource r ON r.id = l.resource_id \
     WHERE s.project_id = $1 AND s.status = 'approved' AND s.reverses_id IS NULL \
       AND s.date >= $2::text::date AND s.date <= $3::text::date AND l.resource_id IS NOT NULL";

fn figure(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored number of another form"))
}

/// `metadata.get("personnel_number") or code`.
fn personnel_number(line: &Worked) -> Result<String, Stop> {
    match line.person.as_ref().and_then(|person| person.0.get("personnel_number")).filter(|value| truthy(value)) {
        None => Ok(line.code.clone().unwrap_or_default()),
        Some(Value::String(number)) => Ok(number.clone()),
        Some(Value::Number(number)) if !number.is_f64() => Ok(number.to_string()),
        Some(_) => Err(Stop::Forward("a personnel number of another form")),
    }
}

fn work(line: &Worked) -> Result<Work, Stop> {
    Ok(Work {
        employee: line.resource_id.clone(),
        name: line.name.clone().unwrap_or_else(|| line.resource_id.clone()),
        date: line.date.clone(),
        week: line.week.clone(),
        weekday: line.weekday,
        hours: figure(&line.hours)?,
        rate: line.rate.as_deref().map_or(Ok(Num::ZERO), figure)?,
        cost_code: line.cost_code.clone(),
        started: line.started,
        ended: line.ended,
        approved: line.metadata.0.get("overtime_approved").is_some_and(truthy),
        source: line.id.clone(),
    })
}

/// What the work of the period comes to.
struct Settled {
    pay: Vec<Pay>,
    hours: Num,
    gross: Num,
    burden: Num,
    metadata: Record,
}

fn settled(period: &Period, profile: &Profile, work: &[Work]) -> Result<Settled, Stop> {
    let pay = profile.classify(work)?;
    let (mut hours, mut gross) = (Num::ZERO, Num::ZERO);
    for line in &pay {
        gross = gross.plus(line.amount)?;
        // The premium is paid for hours that are counted already.
        if line.kind != "night_premium" {
            hours = hours.plus(line.hours)?;
        }
    }
    let mut metadata = match &period.metadata.0 {
        Value::Object(fields) => fields.clone(),
        other if !truthy(other) => Map::new(),
        _ => return Err(Stop::Forward("a stored value of another shape")),
    };
    metadata.insert("max_hours_breaches".to_owned(), profile.breaches(work)?.into());
    metadata.insert("totals_by_type".to_owned(), totals_by_type(&pay)?.into());
    metadata.insert("flags".to_owned(), profile.flags.clone().into());
    Ok(Settled { hours, gross, burden: profile.burden(gross)?, metadata, pay })
}

/// `_rebuild_lines`: the lines of the period from the sheets as they are now.
async fn rebuilt(ctx: &Ctx, db: &mut PgConnection, period: &Period) -> Result<Settled, Stop> {
    let profile = profile_for(ctx, &period.rule_profile, &period.country)?;
    let mut lines: Vec<Worked> = sqlx::query_as(WORKED)
        .bind(&period.project_id.0)
        .bind(&period.period_start)
        .bind(&period.period_end)
        .fetch_all(&mut *db)
        .await
        .map_err(failed)?;
    lines.retain(|line| line.employer_kind.as_deref().is_none_or(|kind| kind.to_lowercase() != "subcontractor"));
    let work = lines.iter().map(work).collect::<Result<Vec<_>, _>>()?;
    if profile.pays_holidays() && !period.country.is_empty() && work.iter().any(|line| line.hours.is_positive()) {
        return Err(Stop::Forward("the public holidays of the country are known to Python"));
    }
    let settled = settled(period, &profile, &work)?;
    sqlx::query("DELETE FROM oe_payroll_period_line WHERE period_id = $1").bind(&period.id.0).execute(&mut *db).await?;
    for pay in &settled.pay {
        let person = lines.iter().find(|line| line.resource_id == pay.employee);
        sqlx::query(
            "INSERT INTO oe_payroll_period_line (id, period_id, employee_id, employee_number, employee_name, \
             work_date, cost_code, pay_type, hours, rate, multiplier, amount, overtime_approved, source_refs) \
             VALUES ($1, $2, $3, $4, $5, $6::text::date, $7, $8, $9::text::numeric, $10::text::numeric, \
             $11::text::numeric, $12::text::numeric, $13, $14::text::json)",
        )
        .bind(new_id())
        .bind(&period.id.0)
        .bind(&pay.employee)
        .bind(person.map(personnel_number).transpose()?.unwrap_or_default())
        .bind(&pay.name)
        .bind(&pay.date)
        .bind(&pay.cost_code)
        .bind(pay.kind)
        .bind(pay.hours.to_string())
        .bind(pay.rate.to_string())
        .bind(pay.multiplier.to_string())
        .bind(pay.amount.to_string())
        .bind(pay.approved)
        .bind(dumps(&json!(pay.sources)))
        .execute(&mut *db)
        .await?;
    }
    Ok(settled)
}

/// The figures of a period in its row.
async fn keep(db: &mut PgConnection, period: &Period, settled: &Settled) -> Result<(), Stop> {
    let mut update = Update::new("oe_payroll_period");
    for (column, old, new) in [
        ("total_hours", &period.total_hours, settled.hours),
        ("total_gross", &period.total_gross, settled.gross),
        ("total_burden", &period.total_burden, settled.burden),
    ] {
        if figure(old)?.compare(new)?.is_ne() {
            update.put(column, new.to_string(), "::text::numeric");
        }
    }
    let metadata = Value::Object(settled.metadata.clone());
    if period.metadata.0 != metadata {
        update.put("metadata", dumps(&metadata), "::text::json");
    }
    update.run(&period.id.0, db).await?;
    Ok(())
}

pub struct Span {
    first: String,
    last: String,
    label: String,
    profile: String,
}

impl Input for Span {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            first: fields.get("period_start", day)?.required()?.to_string(),
            last: fields.get("period_end", day)?.required()?.to_string(),
            label: fields.get("label", text(0, 120))?.or(String::new())?,
            profile: fields.get("rule_profile", text(0, 60))?.optional().unwrap_or_default(),
        })
    }
}

pub async fn create_period(ctx: Ctx, user: Principal, input: Span, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    if input.last < input.first {
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, "The period ends before it starts.").into());
    }
    let (country, currency): (Option<String>, String) =
        sqlx::query_as("SELECT country_code, currency FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    let country: String = country.unwrap_or_default().to_uppercase().chars().take(2).collect();
    let profile = profile_for(&ctx, &input.profile, &country)?;
    let label = if input.label.is_empty() { format!("{} to {}", input.first, input.last) } else { input.label.clone() };
    let mut period = Period {
        id: Id(new_id()),
        project_id: Id(project.to_owned()),
        label,
        period_start: input.first,
        period_end: input.last,
        country,
        rule_profile: profile.profile,
        status: "open".to_owned(),
        currency,
        total_hours: "0".to_owned(),
        total_gross: "0".to_owned(),
        total_burden: "0".to_owned(),
        metadata: Stored(json!({})),
        locked_at: None,
        exported_at: None,
        posted_ref: None,
    };
    sqlx::query(
        "INSERT INTO oe_payroll_period (id, created_at, updated_at, project_id, label, period_start, period_end, \
         country, rule_profile, status, currency, total_hours, total_gross, total_burden, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4::text::date, $5::text::date, $6, $7, 'open', $8, 0, 0, 0, $9, '{}'::json \
           FROM clock_timestamp() t",
    )
    .bind(&period.id.0)
    .bind(project)
    .bind(&period.label)
    .bind(&period.period_start)
    .bind(&period.period_end)
    .bind(&period.country)
    .bind(&period.rule_profile)
    .bind(&period.currency)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let settled = rebuilt(&ctx, change.db(), &period).await?;
    keep(change.db(), &period, &settled).await?;
    note(change.db(), &period.id.0, "built", "", &user.id, json!({})).await?;
    period.total_hours = settled.hours.to_string();
    period.total_gross = settled.gross.to_string();
    period.total_burden = settled.burden.to_string();
    period.metadata = Stored(Value::Object(settled.metadata));
    let reply = made(&ctx, change.db(), period).await?.created();
    Ok(change.done(reply, NO_HISTORY, NO_EVENTS))
}

pub async fn rebuild_period(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let period: Option<Period> =
        sqlx::query_as(PERIOD_HELD).bind(ctx.id("period_id")?).fetch_optional(change.db()).await.map_err(failed)?;
    let period = period.ok_or(Stop::Forward("no such period, which Python says"))?;
    projects::check(&ctx.pool, &period.project_id.0, &user, Rule::Shared).await?;
    if period.status != "open" {
        let detail = "Only an open period can be rebuilt. Reopen it first.";
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let settled = rebuilt(&ctx, change.db(), &period).await?;
    keep(change.db(), &period, &settled).await?;
    note(change.db(), &period.id.0, "rebuilt", "", &user.id, json!({})).await?;
    let reply = changed(&ctx, change.db(), &period.id.0).await?;
    Ok(change.done(reply, NO_HISTORY, NO_EVENTS))
}
