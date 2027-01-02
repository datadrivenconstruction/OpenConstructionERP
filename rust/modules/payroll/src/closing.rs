//! A pay period on its way: locked, which settles its lines, opened again with a reason, and put on the budget.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Refusal, Rule, Stop, Update, Written,
    body::text,
    json::{dumps, truthy},
    new_id,
    notice::{Notice, tell},
    num::Num,
    projects,
    stored::{Record, Stored, failed},
    text::py_strip,
};
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{
    PERIOD_HELD, Period,
    labour::{Cost, Day, settle},
    pay::{Pay, Profile, Work, profile_for, totals_by_type},
    period::changed,
};

const TABLE: &str = "oe_payroll_period";
pub(crate) const NO_HISTORY: History = History::Silent("the events of the period are its own table");
const UNCHANGED: Events = Events::Silent("the period is there already, so Python changes and tells nothing");

fn told(name: &'static str, period: &str, data: Value) -> Event {
    Event { name, source_module: "oe_payroll", object: format!("payroll_period:{period}"), data }
}

/// What every event of a period tells of it.
fn payload(period: &Period) -> Map<String, Value> {
    let fields = [
        ("project_id", &period.project_id.0),
        ("period_id", &period.id.0),
        ("status", &period.status),
        ("gross", &period.total_gross),
        ("burden", &period.total_burden),
        ("currency", &period.currency),
    ];
    fields.into_iter().map(|(name, value)| (name.to_owned(), value.as_str().into())).collect()
}

/// The period for a change, once its project is known to be open to the caller.
pub(crate) async fn held(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Period, Stop> {
    let period: Option<Period> =
        sqlx::query_as(PERIOD_HELD).bind(ctx.id("period_id")?).fetch_optional(change.db()).await.map_err(failed)?;
    let period = period.ok_or(Stop::Forward("no such period, which Python says"))?;
    projects::check(&ctx.pool, &period.project_id.0, user, Rule::Shared).await?;
    Ok(period)
}

/// Write down in the history of the period what was done to it.
pub(crate) async fn note(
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

async fn answer(ctx: &Ctx, mut change: Change, period: &str, events: Events) -> Result<Written, Stop> {
    let reply = changed(ctx, change.db(), period).await?;
    Ok(change.done(reply, NO_HISTORY, events))
}

// ── Settled ───────────────────────────────────────────────────────────────────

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

pub(crate) fn figure(text: &str) -> Result<Num, Stop> {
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
pub(crate) struct Settled {
    pay: Vec<Pay>,
    pub(crate) hours: Num,
    pub(crate) gross: Num,
    pub(crate) burden: Num,
    pub(crate) metadata: Record,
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
pub(crate) async fn rebuilt(ctx: &Ctx, db: &mut PgConnection, period: &Period) -> Result<Settled, Stop> {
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

pub async fn lock_period(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let period = held(&ctx, &user, &mut change).await?;
    if period.status != "open" {
        return answer(&ctx, change, &period.id.0, UNCHANGED).await;
    }
    let Settled { hours, gross, burden, metadata, .. } = rebuilt(&ctx, change.db(), &period).await?;
    let now = change.now().await?;
    let mut update = Update::new(TABLE);
    update.put("total_hours", hours.to_string(), "::text::numeric");
    update.put("total_gross", gross.to_string(), "::text::numeric");
    update.put("total_burden", burden.to_string(), "::text::numeric");
    update.put("metadata", dumps(&Value::Object(metadata)), "::text::json");
    update.put("status", "locked", "");
    update.put("locked_at", now, "::text::timestamptz");
    update.put("locked_by", user.id.clone(), "");
    update.run(&period.id.0, change.db()).await?;
    note(change.db(), &period.id.0, "locked", "", &user.id, json!({})).await?;

    let period = Period {
        status: "locked".to_owned(),
        total_gross: gross.to_string(),
        total_burden: burden.to_string(),
        ..period
    };
    let mut events = vec![told("payroll.period.locked", &period.id.0, payload(&period).into())];
    let owner: Option<Option<String>> = sqlx::query_scalar("SELECT owner_id FROM oe_projects_project WHERE id = $1")
        .bind(&period.project_id.0)
        .fetch_optional(change.db())
        .await?;
    if let Some(owner) = owner.flatten() {
        let mut words = Map::new();
        words.insert("label".to_owned(), period.label.as_str().into());
        let notice = Notice {
            kind: "info",
            about: ("payroll_period", period.id.0.as_str()),
            title: "notification.payroll_period_locked_title",
            body: "notification.payroll_period_locked_body",
            words,
            link: Some(format!("/projects/{}/payroll", period.project_id.0)),
        };
        events.push(tell(change.db(), &owner, notice).await?);
    }
    answer(&ctx, change, &period.id.0, Events::Send(events)).await
}

// ── Opened again ─────────────────────────────────────────────────────────────

pub struct Reopening {
    reason: String,
}

impl Input for Reopening {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { reason: fields.get("reason", text(3, 2000))?.required()? })
    }
}

pub async fn reopen_period(ctx: Ctx, user: Principal, input: Reopening, mut change: Change) -> Result<Written, Stop> {
    let period = held(&ctx, &user, &mut change).await?;
    let reason = py_strip(&input.reason);
    if reason.is_empty() {
        let detail = "Say why the period is reopened.";
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    }
    if period.status == "open" {
        return answer(&ctx, change, &period.id.0, UNCHANGED).await;
    }
    let mut update = Update::new(TABLE);
    update.put("status", "open", "");
    update.put("locked_at", None::<String>, "::text::timestamptz");
    update.put("locked_by", None::<String>, "");
    update.run(&period.id.0, change.db()).await?;
    let details = json!({"prior_status": period.status});
    note(change.db(), &period.id.0, "reopened", reason, &user.id, details).await?;
    let period = Period { status: "open".to_owned(), ..period };
    let mut data = payload(&period);
    data.insert("reason".to_owned(), reason.into());
    let events = vec![told("payroll.period.reopened", &period.id.0, data.into())];
    answer(&ctx, change, &period.id.0, Events::Send(events)).await
}

// ── On the budget ────────────────────────────────────────────────────────────

/// The hours the period pays by the day. Premiums and allowances are for hours that are there already.
const PAID: &str = "\
    SELECT employee_id, work_date::text, hours::text FROM oe_payroll_period_line \
     WHERE period_id = $1 \
       AND pay_type IN ('regular', 'overtime', 'overtime_weekly', 'saturday', 'sunday', 'holiday') \
     ORDER BY employee_name, work_date, pay_type";

pub async fn post_period_costs(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let period = held(&ctx, &user, &mut change).await?;
    let id = &period.id.0;
    if period.status == "open" {
        let detail = "Lock the period before posting labour cost.";
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    // Two sums of zero are `Decimal("0")` in Python, without decimals.
    let sum = |text: &str| figure(text).map(|number| if number.is_zero() { Num::ZERO } else { number });
    let total = sum(&period.total_gross)?.plus(sum(&period.total_burden)?)?;
    let mut events = Vec::new();
    if total.is_positive() {
        if period.currency.is_empty() {
            let detail = "The project has no currency, so cost cannot post.";
            return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
        }
        let paid: Vec<(Option<String>, String, String)> = sqlx::query_as(PAID).bind(id).fetch_all(change.db()).await?;
        let day = |(worker, date, hours)| Day { worker, date, hours };
        let days: Vec<Day> = paid.into_iter().map(day).collect();
        let cost = Cost {
            project: &period.project_id.0,
            amount: total,
            currency: &period.currency,
            kind: "payroll_period",
            source: id,
            key: format!("payroll_period:{id}"),
            payer: &format!("period:{id}"),
        };
        settle(change.db(), cost, &days, &mut events).await?;
    }
    let mut update = Update::new(TABLE);
    update.set("posted_ref", &period.posted_ref, Some(format!("PAYROLL-PERIOD-{id}")));
    update.run(id, change.db()).await?;
    note(change.db(), id, "posted", "", &user.id, json!({"amount": total.to_string()})).await?;
    let mut data = payload(&period);
    data.insert("amount".to_owned(), total.to_string().into());
    events.push(told("payroll.period.posted", id, data.into()));
    answer(&ctx, change, id, Events::Send(events)).await
}
