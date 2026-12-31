//! Making a monthly snapshot, the cash flow of a project, a control account and a cost line.

use std::collections::{BTreeMap, HashMap};

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Refusal, Reply, Stop, Written,
    body::{amount, flag, id, record, stripped},
    json::dumps,
    moment, new_id,
    num::{Num, float_of, sure},
    stored::{Record, Stored, failed},
    text,
};
use serde::Serialize;
use serde_json::{Value, json};

use crate::{
    Account, Line, reads,
    write::{account, finite, line, money, order},
    written,
};

fn told(change: Change, reply: Reply, name: &'static str, object: String, data: Value) -> Written {
    let event = Event { name, source_module: "oe_costmodel", object, data };
    change.done(reply, History::Silent("Python logs no activity for the cost model"), Events::Send(vec![event]))
}

fn refused(status: StatusCode, detail: String) -> Stop {
    Refusal::new(status, detail).into()
}

/// A field of the pydantic type `float`.
fn number(value: &Value) -> Option<f64> {
    amount(value).and_then(|number| number.float().ok())
}

/// `str(number)` of a float.
fn spelled(number: f64) -> Result<String, Stop> {
    Ok(format!("{:?}", sure(number)?))
}

/// `_index`: four places, half even, as a float.
fn index(numerator: Num, denominator: Num) -> Result<f64, Stop> {
    if denominator.is_zero() {
        return Ok(0.0);
    }
    numerator.over(denominator)?.round_even(4)?.float()
}

pub(crate) struct NewSnapshot {
    period: String,
    planned: Num,
    earned: Num,
    actual: Num,
    forecast: f64,
    spi: f64,
    cpi: f64,
    notes: String,
    metadata: Record,
}

impl Input for NewSnapshot {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The path sets the project, but Python still reads the one in the body.
        let _ = fields.get("project_id", id)?.optional();
        let period = fields.get("period", stripped(7, 10))?.required()?;
        let plain = |(at, byte): (usize, u8)| if at == 4 { byte == b'-' } else { byte.is_ascii_digit() };
        if period.len() != 7 || !period.bytes().enumerate().all(plain) {
            return Err(Stop::Forward("a period Python judges"));
        }
        let zero = Num::new(0, 0);
        Ok(Self {
            period,
            planned: fields.get("planned_cost", finite)?.or(zero)?,
            earned: fields.get("earned_value", finite)?.or(zero)?,
            actual: fields.get("actual_cost", finite)?.or(zero)?,
            forecast: fields.get("forecast_eac", number)?.or(0.0)?,
            spi: fields.get("spi", number)?.or(0.0)?,
            cpi: fields.get("cpi", number)?.or(0.0)?,
            notes: fields.get("notes", stripped(0, usize::MAX))?.or(String::new())?,
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        })
    }
}

pub(crate) async fn create_snapshot(
    ctx: Ctx,
    _: Principal,
    new: NewSnapshot,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let taken: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_costmodel_snapshot WHERE project_id = $1 AND period = $2)")
            .bind(&project)
            .bind(&new.period)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    if taken {
        let detail = format!(
            "Snapshot for period {} already exists for this project. Update the existing snapshot instead \
             (PATCH /5d/snapshots/{{snapshot_id}}).",
            new.period
        );
        return Err(refused(StatusCode::CONFLICT, detail));
    }
    let spi = if new.spi == 0.0 && new.planned.is_positive() { index(new.earned, new.planned)? } else { new.spi };
    let cpi = if new.cpi == 0.0 && new.actual.is_positive() { index(new.earned, new.actual)? } else { new.cpi };
    let made = new_id();
    sqlx::query(
        "INSERT INTO oe_costmodel_snapshot (id, created_at, updated_at, project_id, period, planned_cost, \
         earned_value, actual_cost, forecast_eac, spi, cpi, notes, metadata) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::text::json FROM clock_timestamp() now",
    )
    .bind(&made)
    .bind(&project)
    .bind(&new.period)
    .bind(new.planned.to_string())
    .bind(new.earned.to_string())
    .bind(new.actual.to_string())
    .bind(spelled(new.forecast)?)
    .bind(spelled(spi)?)
    .bind(spelled(cpi)?)
    .bind(&new.notes)
    .bind(dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await
    .map_err(failed)?;
    let mut row: reads::Kept = sqlx::query_as(concat!(
        "SELECT s.id, s.project_id, s.period, s.planned_cost, s.earned_value, s.actual_cost, s.forecast_eac, ",
        "s.spi, s.cpi, s.notes, s.metadata::text AS metadata_, ",
        moment!("s.created_at"),
        " AS created_at, ",
        moment!("s.updated_at"),
        " AS updated_at FROM oe_costmodel_snapshot s WHERE s.id = $1"
    ))
    .bind(&made)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    row.metadata_ = Stored::sent(Value::Object(new.metadata))?;
    let reply = Reply::json(&reads::shown(row)?)?.created();
    let data = json!({ "snapshot_id": made, "project_id": project, "period": new.period });
    Ok(told(change, reply, "costmodel.snapshot.created", format!("snapshot:{made}"), data))
}

// ── Cash flow ───────────────────────────────────────────────────────────

/// `_project_fx_context`: the base currency and the rate of each other code.
async fn fx(change: &mut Change, project: &str) -> Result<(String, HashMap<String, String>), Stop> {
    let found: Option<(Option<String>, String)> =
        sqlx::query_as("SELECT currency, COALESCE(fx_rates::text, 'null') FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let Some((currency, raw)) = found else { return Ok((String::new(), HashMap::new())) };
    let base = text::py_strip(&currency.unwrap_or_default()).to_uppercase();
    let raw: Value = serde_json::from_str(&raw).map_err(|_| Stop::Forward("rates Python reads its own way"))?;
    let mut rates = HashMap::new();
    let said = |value: Option<&Value>| match value {
        Some(Value::String(said)) => Ok(text::py_strip(said).to_owned()),
        Some(Value::Number(number)) if number.as_f64() != Some(0.0) => Ok(number.to_string()),
        None | Some(Value::Null) => Ok(String::new()),
        _ => Err(Stop::Forward("a rate Python spells its own way")),
    };
    for entry in raw.as_array().into_iter().flatten().filter_map(Value::as_object) {
        let code = said(entry.get("code"))?.to_uppercase();
        let rate = said(entry.get("rate"))?;
        if !code.is_empty() && !rate.is_empty() {
            rates.insert(code, rate);
        }
    }
    Ok((base, rates))
}

/// `_amount_in_base`.
fn in_base(raw: &str, currency: &str, base: &str, rates: &HashMap<String, String>) -> Result<Num, Stop> {
    let zero = Num::new(0, 0);
    let Some(amount) = Num::read(raw)? else { return Ok(zero) };
    if currency.is_empty() || base.is_empty() || currency == base {
        return Ok(amount);
    }
    let Some(rate) = rates.get(currency) else { return Ok(amount) };
    match Num::read(rate)? {
        Some(rate) if rate.is_positive() => amount.times(rate),
        _ => Ok(amount),
    }
}

/// `Decimal(cents) / 100`, which drops the zeros the division does not need.
fn of_cents(cents: i128) -> String {
    let sign = if cents < 0 { "-" } else { "" };
    let (whole, rest) = (cents.unsigned_abs() / 100, cents.unsigned_abs() % 100);
    match rest {
        0 => format!("{sign}{whole}"),
        rest if rest % 10 == 0 => format!("{sign}{whole}.{}", rest / 10),
        rest => format!("{sign}{whole}.{rest:02}"),
    }
}

/// `split_cents`: whole cents, the first parts taking the remainder.
fn split(amount: Num, parts: usize) -> Result<Vec<String>, Stop> {
    let cents = amount.times(Num::new(100, 0))?.round_even(0)?.to_string();
    let total: i128 = cents.parse().map_err(|_| Stop::Forward("an amount too large to split"))?;
    let count = i128::try_from(parts).map_err(|_| Stop::Forward("too many parts"))?;
    let (base, extra) = (total.abs() / count, total.abs() % count);
    let sign = if total < 0 { -1 } else { 1 };
    Ok((0..count).map(|at| of_cents(sign * (base + i128::from(at < extra)))).collect())
}

/// `_month_range`, for months written with plain digits.
fn months(start: &str, end: &str) -> Result<Vec<String>, Stop> {
    let part = |text: &str, from: usize, to: usize| {
        let part: String = text.chars().skip(from).take(to - from).collect();
        (!part.is_empty() && part.bytes().all(|byte| byte.is_ascii_digit()))
            .then(|| part.parse::<u32>().ok())
            .flatten()
            .ok_or(Stop::Forward("a period Python reads its own way"))
    };
    let (mut year, mut month) = (part(start, 0, 4)?, part(start, 5, 7)?);
    let last = (part(end, 0, 4)?, part(end, 5, 7)?);
    let mut found = Vec::new();
    while (year, month) <= last {
        found.push(format!("{year:04}-{month:02}"));
        month += 1;
        if month > 12 {
            month = 1;
            year += 1;
        }
        if found.len() > 120 {
            break;
        }
    }
    Ok(found)
}

fn head(text: &str, most: usize) -> String {
    text.chars().take(most).collect()
}

type Span = (String, String);

#[derive(sqlx::FromRow)]
struct Planned {
    id: String,
    position: Option<String>,
    activity: Option<String>,
    amount: String,
    start: Option<String>,
    end: Option<String>,
    currency: Option<String>,
}

/// The months of each activity and bill position, and of the first schedule.
struct Windows {
    activities: HashMap<String, Span>,
    positions: HashMap<String, Span>,
    project: Option<Span>,
}

async fn windows(change: &mut Change, project: &str) -> Result<Windows, Stop> {
    let mut found = Windows { activities: HashMap::new(), positions: HashMap::new(), project: None };
    let schedules: Vec<(String, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT id::text, start_date, end_date FROM oe_schedule_schedule WHERE project_id = $1 \
         ORDER BY created_at DESC LIMIT 50",
    )
    .bind(project)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let dated = |start: Option<String>, end: Option<String>| {
        let (start, end) = (start.filter(|day| !day.is_empty())?, end.filter(|day| !day.is_empty())?);
        Some((head(&start, 10), head(&end, 10)))
    };
    for (at, (schedule, start, end)) in schedules.into_iter().enumerate() {
        if at == 0 {
            found.project = dated(start, end);
        }
        let activities: Vec<(String, Option<String>, Option<String>, String)> = sqlx::query_as(
            r"SELECT t.id::text, t.start_date, t.end_date, COALESCE(t.boq_position_ids::text, 'null') FROM oe_schedule_activity t WHERE t.schedule_id = $1 ORDER BY t.sort_order, regexp_replace(regexp_replace(coalesce(t.wbs_code, ''), '(\d+)', '000000000000\1', 'g'), '\d*(\d{12})', '\1', 'g'), t.id LIMIT 10000",
        )
        .bind(&schedule)
        .fetch_all(change.db())
        .await
        .map_err(failed)?;
        for (activity, start, end, positions) in activities {
            let Some(span) = dated(start, end) else { continue };
            let odd = || Stop::Forward("positions of an activity Python reads its own way");
            match serde_json::from_str(&positions).map_err(|_| odd())? {
                Value::Null => {}
                Value::Array(ids) => {
                    for id in ids {
                        let Value::String(id) = id else { return Err(odd()) };
                        found.positions.entry(id).or_insert_with(|| span.clone());
                    }
                }
                _ => return Err(odd()),
            }
            found.activities.insert(activity, span);
        }
    }
    Ok(found)
}

#[derive(Serialize)]
struct Source {
    budget_line_id: String,
    boq_position_id: String,
    amount: String,
}

#[derive(Serialize)]
struct Flow {
    id: String,
    project_id: String,
    period: String,
    category: &'static str,
    planned_inflow: &'static str,
    planned_outflow: String,
    actual_inflow: &'static str,
    actual_outflow: &'static str,
    cumulative_planned: String,
    cumulative_actual: &'static str,
    metadata_: Stored<Record>,
    created_at: String,
    updated_at: String,
}

pub(crate) async fn generate_cash_flow(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let lines: Vec<Planned> = sqlx::query_as(
        "SELECT id::text AS id, boq_position_id::text AS position, activity_id::text AS activity, \
         planned_amount AS amount, period_start AS start, period_end AS end, currency \
         FROM oe_costmodel_budget_line WHERE project_id = $1 ORDER BY category, created_at LIMIT 10000",
    )
    .bind(&project)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    if lines.is_empty() {
        let detail = "No budget lines found for the project".to_owned();
        return Err(refused(StatusCode::NOT_FOUND, detail));
    }
    let (base, rates) = fx(&mut change, &project).await?;
    let whole = |line: &Planned| {
        line.start.as_deref().is_some_and(|day| !day.is_empty())
            && line.end.as_deref().is_some_and(|day| !day.is_empty())
    };
    let windows = if lines.iter().all(whole) {
        Windows { activities: HashMap::new(), positions: HashMap::new(), project: None }
    } else {
        windows(&mut change, &project).await?
    };

    let mut periods: BTreeMap<String, (Num, Vec<Source>)> = BTreeMap::new();
    for line in &lines {
        let currency = text::py_strip(line.currency.as_deref().unwrap_or_default()).to_uppercase();
        let amount = in_base(&line.amount, &currency, &base, &rates)?;
        if amount.is_zero() {
            continue;
        }
        let span = if whole(line) {
            line.start.clone().zip(line.end.clone())
        } else {
            let own = line.activity.as_ref().and_then(|activity| windows.activities.get(activity));
            let own = own.or_else(|| line.position.as_ref().and_then(|position| windows.positions.get(position)));
            own.or(windows.project.as_ref()).cloned().or_else(|| line.start.clone().zip(line.end.clone()))
        };
        let span = span.filter(|(start, end)| start.chars().count() >= 7 && end.chars().count() >= 7);
        let spread = match &span {
            Some((start, end)) => {
                let found = months(&head(start, 7), &head(end, 7))?;
                if found.is_empty() { vec![head(start, 7)] } else { found }
            }
            None => vec!["unsched".to_owned()],
        };
        let parts = split(amount, spread.len())?;
        for (period, part) in spread.into_iter().zip(parts) {
            let held = periods.entry(period).or_insert_with(|| (Num::new(0, 0), Vec::new()));
            held.0 = held.0.plus(Num::read(&part)?.ok_or(Stop::Forward("a part that is no number"))?)?;
            held.1.push(Source {
                budget_line_id: line.id.clone(),
                boq_position_id: line.position.clone().unwrap_or_default(),
                amount: part,
            });
        }
    }

    let shown = |amount: &str| -> Result<String, Stop> {
        let value = float_of(amount)?.ok_or(Stop::Forward("an amount that is no finite number"))?;
        spelled(value)
    };
    let mut cumulative = Num::new(0, 0);
    let mut entries = Vec::with_capacity(periods.len());
    for (period, (outflow, sources)) in periods {
        cumulative = cumulative.plus(outflow)?;
        let metadata = json!({ "sources": sources });
        let made = new_id();
        let (created_at, updated_at): (String, String) = sqlx::query_as(concat!(
            "INSERT INTO oe_costmodel_cash_flow (id, created_at, updated_at, project_id, period, category, ",
            "planned_inflow, planned_outflow, actual_inflow, actual_outflow, cumulative_planned, ",
            "cumulative_actual, metadata) ",
            "SELECT $1, now, now, $2, $3, 'total', '0', $4, '0', '0', $5, '0', $6::text::json ",
            "FROM clock_timestamp() now RETURNING ",
            moment!("created_at"),
            ", ",
            moment!("updated_at")
        ))
        .bind(&made)
        .bind(&project)
        .bind(&period)
        .bind(outflow.to_string())
        .bind(cumulative.to_string())
        .bind(dumps(&metadata))
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
        entries.push(Flow {
            id: made,
            project_id: project.clone(),
            period,
            category: "total",
            planned_inflow: "0.0",
            planned_outflow: shown(&outflow.to_string())?,
            actual_inflow: "0.0",
            actual_outflow: "0.0",
            cumulative_planned: shown(&cumulative.to_string())?,
            cumulative_actual: "0.0",
            metadata_: Stored::sent(metadata)?,
            created_at,
            updated_at,
        });
    }
    let reply = Reply::json(&entries)?.created();
    let data = json!({ "project_id": project, "entries_created": entries.len() });
    Ok(told(change, reply, "costmodel.cashflow.generated", format!("project:{project}"), data))
}

// ── Spine ───────────────────────────────────────────────────────────────

pub(crate) struct NewAccount {
    parent: Option<String>,
    code: String,
    name: String,
    title: String,
    standard: String,
    status: String,
    order: i32,
    own: Num,
    leaf: bool,
    metadata: Record,
}

impl Input for NewAccount {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let _ = fields.get("project_id", id)?.optional();
        Ok(Self {
            parent: fields.get("parent_id", id)?.optional(),
            code: fields.get("code", stripped(1, 80))?.required()?,
            name: fields.get("name", stripped(0, 255))?.or(String::new())?,
            title: fields.get("title", stripped(0, 255))?.or(String::new())?,
            standard: fields.get("classification_standard", stripped(0, 40))?.or(String::new())?,
            status: fields.get("status", stripped(0, 40))?.or("open".to_owned())?,
            order: fields.get("sort_order", order)?.or(0)?,
            own: fields.get("own_amount", money)?.or(Num::new(0, 0))?,
            leaf: fields.get("is_leaf_postable", flag)?.or(true)?,
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        })
    }
}

pub(crate) async fn create_account(
    ctx: Ctx,
    _: Principal,
    new: NewAccount,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let taken: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_costmodel_control_account WHERE project_id = $1 AND code = $2)",
    )
    .bind(&project)
    .bind(&new.code)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    if taken {
        let detail = format!("Control account code '{}' already exists in this project.", new.code);
        return Err(refused(StatusCode::CONFLICT, detail));
    }
    let mut level = 1;
    if let Some(parent) = &new.parent {
        let found: Option<i32> =
            sqlx::query_scalar("SELECT level FROM oe_costmodel_control_account WHERE id = $1 AND project_id = $2")
                .bind(parent)
                .bind(&project)
                .fetch_optional(change.db())
                .await
                .map_err(failed)?;
        let Some(above) = found else {
            let detail = "parent_id does not reference a control account in this project.".to_owned();
            return Err(refused(StatusCode::BAD_REQUEST, detail));
        };
        level = if above == 0 { 2 } else { above + 1 };
    }
    let name = [&new.name, &new.title, &new.code].into_iter().find(|name| !name.is_empty()).map(|name| head(name, 255));
    let made = new_id();
    sqlx::query(
        "INSERT INTO oe_costmodel_control_account (id, created_at, updated_at, project_id, parent_id, code, name, \
         title, level, own_amount, is_leaf_postable, classification_standard, status, sort_order, metadata) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7, $8::text::numeric, $9, $10, $11, $12, $13::text::json \
         FROM clock_timestamp() now",
    )
    .bind(&made)
    .bind(&project)
    .bind(&new.parent)
    .bind(&new.code)
    .bind(name.unwrap_or_default())
    .bind(&new.title)
    .bind(level)
    .bind(new.own.to_string())
    .bind(new.leaf)
    .bind(&new.standard)
    .bind(&new.status)
    .bind(new.order)
    .bind(dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await
    .map_err(failed)?;
    let mut held = account(&mut change, &made).await?;
    held.tail.metadata_ = Stored::sent(Value::Object(new.metadata))?;
    let reply =
        Reply::json(&Account { head: &held.head, own_amount: written(&new.own.to_string())?, tail: &held.tail })?
            .created();
    let data = json!({ "account_id": made, "project_id": project, "code": new.code });
    Ok(told(change, reply, "costmodel.spine.account_created", format!("control_account:{made}"), data))
}

pub(crate) struct NewCostLine {
    account: Option<String>,
    code: Option<String>,
    description: String,
    unit: Option<String>,
    source: String,
    position: Option<String>,
    boq: Option<String>,
    estimate: [Num; 3],
    currency: String,
    status: String,
    metadata: Record,
}

impl Input for NewCostLine {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let _ = fields.get("project_id", id)?.optional();
        let mut estimate = [Num::new(0, 0); 3];
        for (name, slot) in ["estimate_quantity", "estimate_unit_rate", "estimate_amount"].iter().zip(&mut estimate) {
            *slot = fields.get(name, finite)?.or(Num::new(0, 0))?;
        }
        Ok(Self {
            account: fields.get("control_account_id", id)?.optional(),
            code: fields.get("code", stripped(0, 80))?.optional(),
            description: fields.get("description", stripped(0, 2000))?.or(String::new())?,
            unit: fields.get("unit", stripped(0, 20))?.optional(),
            source: fields.get("source", stripped(0, 40))?.or("manual".to_owned())?,
            position: fields.get("boq_position_id", id)?.optional(),
            boq: fields.get("boq_id", id)?.optional(),
            estimate,
            currency: fields.get("currency", stripped(0, 10))?.or(String::new())?,
            status: fields.get("status", stripped(0, 40))?.or("active".to_owned())?,
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        })
    }
}

pub(crate) async fn create_line(ctx: Ctx, _: Principal, new: NewCostLine, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let code = new.code.filter(|code| !code.is_empty()).unwrap_or_else(|| {
        let random: String = new_id().chars().filter(char::is_ascii_hexdigit).take(8).collect();
        format!("CL-{}", random.to_uppercase())
    });
    let taken: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_costmodel_cost_line WHERE project_id = $1 AND code = $2)")
            .bind(&project)
            .bind(&code)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    if taken {
        let detail = format!("Cost line code '{code}' already exists in this project.");
        return Err(refused(StatusCode::CONFLICT, detail));
    }
    if let Some(account) = &new.account {
        let ours: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_costmodel_control_account WHERE id = $1 AND project_id = $2)",
        )
        .bind(account)
        .bind(&project)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
        if !ours {
            let detail = "control_account_id does not reference a control account in this project.".to_owned();
            return Err(refused(StatusCode::BAD_REQUEST, detail));
        }
    }
    let currency = if new.currency.is_empty() {
        let own: Option<Option<String>> = sqlx::query_scalar("SELECT currency FROM oe_projects_project WHERE id = $1")
            .bind(&project)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
        own.flatten().unwrap_or_default()
    } else {
        new.currency
    };
    let [quantity, rate, total] = new.estimate.map(|amount| amount.to_string());
    let made = new_id();
    sqlx::query(
        "INSERT INTO oe_costmodel_cost_line (id, created_at, updated_at, project_id, control_account_id, code, \
         description, unit, source, boq_position_id, boq_id, estimate_quantity, estimate_unit_rate, \
         estimate_amount, currency, status, metadata) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15::text::json \
         FROM clock_timestamp() now",
    )
    .bind(&made)
    .bind(&project)
    .bind(&new.account)
    .bind(&code)
    .bind(&new.description)
    .bind(&new.unit)
    .bind(&new.source)
    .bind(&new.position)
    .bind(&new.boq)
    .bind(&quantity)
    .bind(&rate)
    .bind(&total)
    .bind(&currency)
    .bind(&new.status)
    .bind(dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await
    .map_err(failed)?;
    let mut held = line(&mut change, &made).await?;
    held.tail.metadata_ = Stored::sent(Value::Object(new.metadata))?;
    let reply = Reply::json(&Line {
        head: held.head,
        estimate_quantity: written(&quantity)?,
        estimate_unit_rate: written(&rate)?,
        estimate_amount: written(&total)?,
        tail: held.tail,
    })?
    .created();
    let data = json!({ "cost_line_id": made, "project_id": project, "code": code });
    Ok(told(change, reply, "costmodel.spine.cost_line_created", format!("cost_line:{made}"), data))
}

// ── A company account in a project ──────────────────────────────────────

pub(crate) async fn use_company_account(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let wanted = ctx.id("account_id")?.to_owned();
    let company: Option<(String, String, bool)> =
        sqlx::query_as("SELECT code, title, is_active FROM oe_costmodel_company_account WHERE id = $1 FOR SHARE")
            .bind(&wanted)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    // Both refusals are translated by Python.
    let Some((code, title, true)) = company else {
        return Err(Stop::Forward("a company account Python refuses"));
    };
    // The body of `create_account` is stripped and measured again, which a stored code passes unchanged.
    if code != text::py_strip(&code) || code.is_empty() || title != text::py_strip(&title) {
        return Err(Stop::Forward("a company account Python strips"));
    }
    let existing: Option<(String, Option<String>)> = sqlx::query_as(
        "SELECT id::text, company_account_id::text FROM oe_costmodel_control_account \
         WHERE project_id = $1 AND code = $2 FOR NO KEY UPDATE",
    )
    .bind(&project)
    .bind(&code)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let (account_id, linked, fresh) = match existing {
        Some((id, linked)) => (id, linked, false),
        None => {
            let made = new_id();
            let name = if title.is_empty() { &code } else { &title };
            sqlx::query(
                "INSERT INTO oe_costmodel_control_account (id, created_at, updated_at, project_id, code, name, \
                 title, level, own_amount, is_leaf_postable, classification_standard, status, sort_order, metadata) \
                 SELECT $1, now, now, $2, $3, $4, $5, 1, 0, TRUE, '', 'open', 0, '{}'::json \
                 FROM clock_timestamp() now",
            )
            .bind(&made)
            .bind(&project)
            .bind(&code)
            .bind(head(name, 255))
            .bind(&title)
            .execute(change.db())
            .await
            .map_err(failed)?;
            (made, None, true)
        }
    };
    if linked.as_deref() != Some(wanted.as_str()) {
        sqlx::query(
            "UPDATE oe_costmodel_control_account SET company_account_id = $2, updated_at = clock_timestamp() \
             WHERE id = $1",
        )
        .bind(&account_id)
        .bind(&wanted)
        .execute(change.db())
        .await
        .map_err(failed)?;
    }
    let held = account(&mut change, &account_id).await?;
    let reply = Reply::json(&Account { head: &held.head, own_amount: written(&held.own)?, tail: &held.tail })?;
    if fresh {
        let data = json!({ "account_id": account_id, "project_id": project, "code": code });
        let object = format!("control_account:{account_id}");
        return Ok(told(change, reply, "costmodel.spine.account_created", object, data));
    }
    let history = History::Silent("Python logs no activity for the cost model");
    Ok(change.done(reply, history, Events::Silent("linking an account publishes nothing")))
}
