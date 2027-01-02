//! Progress of an activity through the engine of its percent type (`progress_math.py`), its weighted
//! steps, its own calendar and the planned value of a programme at a day.

use std::collections::HashMap;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Reply, State, Stop, Update,
    Written, ask,
    body::{amount, flag, id, one_of, stripped, text, whole},
    new_id,
    num::Num,
    stored::failed,
    text::day,
};
use serde::Serialize;
use serde_json::{Value, json};

use crate::{
    activity::number,
    events::{event, opened},
    opened as opened_schedule,
    suspend::Calendar,
};

const ACTIVITIES: &str = "oe_schedule_activity";
const STEPS: &str = "oe_schedule_activity_step";
const UNRECORDED: History = History::Silent("Python writes no history for this change");
const REFUSED: Stop = Stop::Forward("a change that Python refuses or judges");
const TYPES: [&str; 3] = ["duration", "physical", "units"];

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    module
        .write_body(
            "set_typed_progress",
            Method::PATCH,
            "/api/v1/schedule/activities/{activity_id}/typed-progress/",
            of("schedule.update"),
            State::On,
            set_typed_progress,
        )
        .write_body(
            "create_step",
            Method::POST,
            "/api/v1/schedule/activities/{activity_id}/steps/",
            of("schedule.update"),
            State::On,
            create_step,
        )
        .write_body(
            "patch_step",
            Method::PATCH,
            "/api/v1/schedule/steps/{step_id}/",
            of("schedule.update"),
            State::On,
            patch_step,
        )
        .write(
            "delete_step",
            Method::DELETE,
            "/api/v1/schedule/steps/{step_id}/",
            of("schedule.update"),
            State::On,
            delete_step,
        )
        .write_body(
            "set_activity_calendar",
            Method::PUT,
            "/api/v1/schedule/activities/{activity_id}/calendar/",
            of("schedule.update"),
            State::On,
            set_calendar,
        )
        .get(
            "planned_value_preview",
            "/api/v1/schedule/schedules/{schedule_id}/planned-value/",
            of("schedule.read"),
            State::On,
            planned_value,
        )
        .reading(|ctx| as_of(ctx).map(drop))
        .write(
            "delete_link",
            Method::DELETE,
            "/api/v2/eac/schedule-links/{link_id}",
            of("schedule.update"),
            State::On,
            delete_link,
        )
}

// ── The engine ──

/// `clamp_pct`: between 0 and 100, with three decimals.
fn clamp(value: Num) -> Result<Num, Stop> {
    let value = if value.is_negative() {
        Num::ZERO
    } else if value.compare(Num::HUNDRED)?.is_gt() {
        Num::HUNDRED
    } else {
        value
    };
    value.round(3)
}

/// One weighted step: weight, percent, and whether it is a milestone.
type Step = (Num, Num, bool);

fn total_weight(steps: &[Step]) -> Result<Num, Stop> {
    steps.iter().try_fold(Num::ZERO, |sum, step| sum.plus(step.0))
}

/// `step_rollup`
fn rollup(steps: &[Step]) -> Result<Num, Stop> {
    let total = total_weight(steps)?;
    let mut rolled = if total.is_zero() {
        let sum = steps.iter().try_fold(Num::ZERO, |sum, step| sum.plus(step.1))?;
        sum.over(Num::new(steps.len() as u128, 0))?
    } else {
        let sum = steps.iter().try_fold(Num::ZERO, |sum, step| sum.plus(step.0.times(step.1)?))?;
        sum.over(total)?
    };
    let cap = Num::new(99_999, 3);
    let mut open = false;
    for step in steps {
        open |= step.2 && step.1.compare(Num::HUNDRED)?.is_lt();
    }
    if open && rolled.compare(cap)?.is_gt() {
        rolled = cap;
    }
    clamp(rolled)
}

/// `remaining_from_pct`: the open share of the working days, half up.
fn open_days(days: i64, percent: Num) -> Result<i64, Stop> {
    let share = Num::HUNDRED.minus(clamp(percent)?)?.over(Num::HUNDRED)?;
    let days = u128::try_from(days).map_err(|_| REFUSED)?;
    let open = Num::new(days, 0).times(share)?.round(0)?.to_string();
    open.parse().map_err(|_| REFUSED)
}

/// `status_from` of an activity that is not held.
fn status_of(percent: Num, complete_predecessors: bool) -> Result<&'static str, Stop> {
    Ok(if percent.compare(Num::HUNDRED)?.is_ge() {
        if complete_predecessors { "completed" } else { "in_progress" }
    } else if percent.is_positive() {
        "in_progress"
    } else {
        "not_started"
    })
}

/// `date.fromisoformat(str(text)[:10])`, as the text of that day.
fn head(text: &str) -> Result<String, Stop> {
    let head: String = text.chars().take(10).collect();
    day(&head).map(|_| head).ok_or(Stop::Forward("a day that Python reads or refuses"))
}

/// `evm_distortion_warnings`, without the one for cost that is not linear.
fn warnings(kind: &str, budgeted: Option<Num>, steps: &[Step], cost: Option<Num>) -> Result<Vec<&'static str>, Stop> {
    let mut found = Vec::new();
    if kind == "units" && !budgeted.is_some_and(Num::is_positive) {
        found.push("units_type_without_budgeted_units");
    }
    if kind == "physical" && steps.is_empty() && cost.is_some_and(Num::is_positive) {
        found.push("physical_manual_pct_is_subjective");
    }
    if !steps.is_empty() && total_weight(steps)?.is_zero() {
        found.push("all_steps_zero_weight");
    }
    Ok(found)
}

fn read_number(text: Option<&str>) -> Result<Option<Num>, Stop> {
    Ok(match text {
        Some(text) => Some(Num::read(text)?.ok_or(Stop::Forward("a stored number of another shape"))?),
        None => None,
    })
}

async fn calendar(db: &mut sqlx::PgConnection, id: Option<&str>) -> Result<Calendar, Stop> {
    let Some(id) = id else { return Calendar::read(None) };
    let stored =
        sqlx::query_as("SELECT work_days::text, holidays::text FROM oe_schedule_advanced_calendar WHERE id = $1")
            .bind(id)
            .fetch_optional(db)
            .await
            .map_err(failed)?;
    Calendar::read(stored)
}

// ── Typed progress ──

#[derive(Default)]
pub struct Typed {
    kind: Option<String>,
    percent: Option<f64>,
    installed: Option<Num>,
    budgeted: Option<Num>,
    remaining: Option<i64>,
    data_date: Option<String>,
}

fn quantity(value: &Value) -> Option<Num> {
    amount(value).filter(|number| !number.is_negative())
}

impl Input for Typed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "percent_complete_type",
            "percent",
            "installed_units",
            "budgeted_units",
            "remaining_duration",
            "data_date",
        ])?;
        let percent = |value: &Value| value.as_f64().filter(|number| (0.0..=100.0).contains(number));
        Ok(Self {
            kind: fields.get("percent_complete_type", one_of(&TYPES))?.optional(),
            percent: fields.get("percent", percent)?.optional(),
            installed: fields.get("installed_units", quantity)?.optional(),
            budgeted: fields.get("budgeted_units", quantity)?.optional(),
            remaining: fields.get("remaining_duration", whole(0, 100_000))?.optional(),
            data_date: fields.get("data_date", text(0, 40))?.optional(),
        })
    }
}

#[derive(sqlx::FromRow)]
struct Held {
    activity_type: Option<String>,
    status: String,
    progress_pct: String,
    percent_complete_type: Option<String>,
    start_date: String,
    end_date: String,
    calendar_id: Option<String>,
    budgeted_units: Option<String>,
    installed_units: Option<String>,
    cost_planned: Option<String>,
    data_date: Option<String>,
}

async fn held(change: &mut Change, id: &str) -> Result<Held, Stop> {
    Ok(sqlx::query_as(
        "SELECT a.activity_type, a.status, a.progress_pct, a.percent_complete_type, a.start_date, a.end_date, \
         a.calendar_id, a.budgeted_units::text AS budgeted_units, a.installed_units::text AS installed_units, \
         a.cost_planned::text AS cost_planned, s.data_date \
         FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON s.id = a.schedule_id WHERE a.id = $1",
    )
    .bind(id)
    .fetch_one(change.db())
    .await?)
}

async fn steps_of(change: &mut Change, activity: &str) -> Result<Vec<Step>, Stop> {
    let rows: Vec<(String, String, bool)> = sqlx::query_as(
        "SELECT weight::text, percent_complete::text, is_milestone FROM oe_schedule_activity_step \
         WHERE activity_id = $1 ORDER BY sort_order, created_at",
    )
    .bind(activity)
    .fetch_all(change.db())
    .await?;
    rows.into_iter()
        .map(|(weight, percent, milestone)| {
            let weight = read_number(Some(&weight))?.unwrap_or(Num::ZERO);
            Ok((weight, read_number(Some(&percent))?.unwrap_or(Num::ZERO), milestone))
        })
        .collect()
}

struct Resolved {
    kind: String,
    percent: Num,
    remaining: i64,
    finish: String,
    status: &'static str,
    warnings: Vec<&'static str>,
    event: Value,
}

/// `set_typed_progress` of `progress_service.py`.
async fn resolve(change: &mut Change, activity: &str, new: Typed) -> Result<Resolved, Stop> {
    let held = held(change, activity).await?;
    if held.activity_type.as_deref().is_some_and(|kind| kind.contains("milestone")) {
        return Err(Stop::Forward("a milestone, whose reaching Python announces"));
    }
    let stored_kind = held.percent_complete_type.as_deref().filter(|kind| !kind.is_empty());
    let kind = new.kind.as_deref().or(stored_kind).unwrap_or("duration");
    let kind = if TYPES.contains(&kind) { kind } else { "duration" }.to_owned();
    let calendar = calendar(change.db(), held.calendar_id.as_deref()).await?;
    let given = [new.data_date.as_deref(), held.data_date.as_deref()].into_iter().flatten().find(|day| !day.is_empty());
    let percent_in = Num::of_float(match new.percent {
        Some(percent) => percent,
        None => number(&held.progress_pct)?,
    })?;
    let budgeted = match new.budgeted {
        Some(budgeted) => Some(budgeted),
        None => read_number(held.budgeted_units.as_deref())?,
    };
    let installed = match new.installed {
        Some(installed) => Some(installed),
        None => read_number(held.installed_units.as_deref())?,
    };
    let steps = if kind == "physical" { steps_of(change, activity).await? } else { Vec::new() };
    let mut found = Vec::new();
    let (start, end) = (head(&held.start_date)?, head(&held.end_date)?);
    let days = calendar.between(&start, &end)?;
    let percent = match (kind.as_str(), budgeted.filter(|budgeted| budgeted.is_positive())) {
        ("units", Some(budgeted)) => clamp(Num::HUNDRED.times(installed.unwrap_or(Num::ZERO))?.over(budgeted)?)?,
        ("units", None) => {
            found.push("units_type_without_budgeted_units");
            clamp(percent_in)?
        }
        ("physical", _) if !steps.is_empty() => {
            if total_weight(&steps)?.is_zero() {
                found.push("all_steps_zero_weight");
            }
            rollup(&steps)?
        }
        _ => clamp(percent_in)?,
    };
    let remaining = match new.remaining {
        Some(remaining) if kind == "physical" => remaining,
        _ => open_days(days, percent)?,
    };
    if remaining > 100_000 {
        return Err(Stop::Forward("a count of days beyond what is walked here"));
    }
    let anchor = start.clone().max(head(given.unwrap_or(&held.start_date))?);
    let finish = calendar.after(&anchor, remaining)?;
    let status = status_of(percent, true)?;
    let was_completed = held.status == "completed" || number(&held.progress_pct)? >= 100.0;
    if status == "completed" && !was_completed {
        let open: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_schedule_relationship r \
             JOIN oe_schedule_activity a ON a.id = r.predecessor_id \
             WHERE r.successor_id = $1 AND a.status <> 'completed')",
        )
        .bind(activity)
        .fetch_one(change.db())
        .await?;
        if open {
            return Err(Stop::Forward("an open predecessor, which Python judges"));
        }
    }
    for warning in warnings(&kind, budgeted, &steps, read_number(held.cost_planned.as_deref())?)? {
        if !found.contains(&warning) {
            found.push(warning);
        }
    }
    let shown = percent.to_string();
    let mut update = Update::new(ACTIVITIES);
    update.put("progress_pct", shown.clone(), "");
    update.put("status", status, "");
    update.put("remaining_duration", i32::try_from(remaining).map_err(|_| REFUSED)?, "");
    update.put("percent_complete_type", kind.clone(), "");
    if let Some(budgeted) = new.budgeted {
        update.put("budgeted_units", budgeted.to_string(), "::text::numeric");
    }
    if let Some(installed) = new.installed {
        update.put("installed_units", installed.to_string(), "::text::numeric");
    }
    update.run(activity, change.db()).await?;
    let event = json!({
        "activity_id": activity,
        "progress_pct": percent.float()?,
        "status": status,
        "percent_complete_type": kind,
    });
    Ok(Resolved { kind, percent, remaining, finish, status, warnings: found, event })
}

async fn set_typed_progress(ctx: Ctx, user: Principal, new: Typed, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("activity_id")?;
    let (schedule, _) = opened(&ctx, &user, &mut change, id).await?;
    // Python answers a sent amount as it was sent, not with the decimals of its column.
    let (sent_installed, sent_budgeted) = (new.installed, new.budgeted);
    let done = resolve(&mut change, id, new).await?;
    #[derive(sqlx::FromRow)]
    struct Units {
        installed_units: Option<String>,
        budgeted_units: Option<String>,
        suspended_at: Option<String>,
        suspend_reason: Option<String>,
    }
    let units: Units = sqlx::query_as(
        "SELECT installed_units::text AS installed_units, budgeted_units::text AS budgeted_units, suspended_at, \
         suspend_reason FROM oe_schedule_activity WHERE id = $1",
    )
    .bind(id)
    .fetch_one(change.db())
    .await?;
    #[derive(Serialize)]
    struct Shown<'a> {
        activity_id: &'a str,
        percent_complete_type: String,
        percent_complete: f64,
        remaining_duration: i64,
        forecast_finish: String,
        status: &'static str,
        evm_warnings: Vec<&'static str>,
        installed_units: Option<String>,
        budgeted_units: Option<String>,
        suspended_at: Option<String>,
        suspend_reason: Option<String>,
    }
    let reply = Reply::json(&Shown {
        activity_id: id,
        percent_complete_type: done.kind,
        percent_complete: done.percent.float()?,
        remaining_duration: done.remaining,
        forecast_finish: done.finish,
        status: done.status,
        evm_warnings: done.warnings,
        installed_units: sent_installed.map(|sent| sent.to_string()).or(units.installed_units),
        budgeted_units: sent_budgeted.map(|sent| sent.to_string()).or(units.budgeted_units),
        suspended_at: units.suspended_at,
        suspend_reason: units.suspend_reason,
    })?;
    let events = vec![event("schedule.activity.progress_updated", &schedule, done.event)];
    Ok(change.done(reply, UNRECORDED, Events::Send(events)))
}

// ── Steps ──

#[derive(Serialize, sqlx::FromRow)]
struct ShownStep {
    id: String,
    activity_id: String,
    name: String,
    weight: f64,
    percent_complete: f64,
    sort_order: i32,
    is_milestone: bool,
}

async fn shown_step(change: &mut Change, id: &str) -> Result<ShownStep, Stop> {
    Ok(sqlx::query_as(
        "SELECT id, activity_id, name, weight::float8 AS weight, percent_complete::float8 AS percent_complete, \
         sort_order, is_milestone FROM oe_schedule_activity_step WHERE id = $1",
    )
    .bind(id)
    .fetch_one(change.db())
    .await?)
}

/// `_recompute_from_steps`: only the physical type follows its steps.
async fn recompute(change: &mut Change, schedule: &str, activity: &str) -> Result<Vec<oe_core::Event>, Stop> {
    if held(change, activity).await?.percent_complete_type.as_deref() != Some("physical") {
        return Ok(Vec::new());
    }
    let done = resolve(change, activity, Typed { kind: Some("physical".to_owned()), ..Typed::default() }).await?;
    Ok(vec![event("schedule.activity.progress_updated", schedule, done.event)])
}

/// A stored step amount has four decimals: anything finer is answered by Python as it was sent.
fn share(most: Option<Num>) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        quantity(value).filter(|number| {
            number.places() <= 4 && most.is_none_or(|most| number.compare(most).is_ok_and(std::cmp::Ordering::is_le))
        })
    }
}

struct NewStep {
    name: String,
    weight: Num,
    percent: Num,
    sort_order: i64,
    milestone: bool,
}

const STEP_FIELDS: [&str; 5] = ["name", "weight", "percent_complete", "sort_order", "is_milestone"];

impl Input for NewStep {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&STEP_FIELDS)?;
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            weight: fields.get("weight", share(None))?.or(Num::ONE)?,
            percent: fields.get("percent_complete", share(Some(Num::HUNDRED)))?.or(Num::ZERO)?,
            sort_order: fields.get("sort_order", whole(0, i32::MAX.into()))?.or(0)?,
            milestone: fields.get("is_milestone", flag)?.or(false)?,
        })
    }
}

async fn create_step(ctx: Ctx, user: Principal, new: NewStep, mut change: Change) -> Result<Written, Stop> {
    let activity = ctx.id("activity_id")?;
    let (schedule, _) = opened(&ctx, &user, &mut change, activity).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_schedule_activity_step (id, created_at, updated_at, activity_id, name, weight, \
         percent_complete, sort_order, is_milestone) \
         SELECT $1, c, c, $2, $3, $4::text::numeric, $5::text::numeric, $6, $7 FROM clock_timestamp() c",
    )
    .bind(&id)
    .bind(activity)
    .bind(&new.name)
    .bind(new.weight.to_string())
    .bind(new.percent.to_string())
    .bind(i32::try_from(new.sort_order).map_err(|_| REFUSED)?)
    .bind(new.milestone)
    .execute(change.db())
    .await?;
    let events = recompute(&mut change, &schedule, activity).await?;
    let reply = Reply::json(&shown_step(&mut change, &id).await?)?.created();
    Ok(change.done(reply, UNRECORDED, Events::Send(events)))
}

struct StepPatch {
    name: Option<String>,
    weight: Option<Num>,
    percent: Option<Num>,
    sort_order: Option<i64>,
    milestone: Option<bool>,
}

impl Input for StepPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&STEP_FIELDS)?;
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.optional(),
            weight: fields.get("weight", share(None))?.optional(),
            percent: fields.get("percent_complete", share(Some(Num::HUNDRED)))?.optional(),
            sort_order: fields.get("sort_order", whole(0, i32::MAX.into()))?.optional(),
            milestone: fields.get("is_milestone", flag)?.optional(),
        })
    }
}

/// The step of the path, its activity and programme, if the user may open the project.
async fn step<'a>(ctx: &'a Ctx, user: &Principal, change: &mut Change) -> Result<(&'a str, String, String), Stop> {
    let id = ctx.id("step_id")?;
    let activity: Option<String> =
        sqlx::query_scalar("SELECT activity_id FROM oe_schedule_activity_step WHERE id = $1")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let activity = activity.ok_or(Stop::Forward("no such step, which Python says"))?;
    let (schedule, _) = opened(ctx, user, change, &activity).await?;
    Ok((id, activity, schedule))
}

async fn patch_step(ctx: Ctx, user: Principal, new: StepPatch, mut change: Change) -> Result<Written, Stop> {
    let (id, activity, schedule) = step(&ctx, &user, &mut change).await?;
    let old: (String, String, String, i32, bool) = sqlx::query_as(
        "SELECT name, weight::text, percent_complete::text, sort_order, is_milestone \
         FROM oe_schedule_activity_step WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_one(change.db())
    .await?;
    let mut update = Update::new(STEPS);
    if let Some(name) = new.name {
        update.set("name", &old.0, name);
    }
    for (column, value, stored) in [("weight", new.weight, &old.1), ("percent_complete", new.percent, &old.2)] {
        if let Some(value) = value
            && !read_number(Some(stored))?
                .is_some_and(|stored| stored.compare(value).is_ok_and(std::cmp::Ordering::is_eq))
        {
            update.put(column, value.to_string(), "::text::numeric");
        }
    }
    if let Some(sort_order) = new.sort_order {
        update.set("sort_order", &old.3, i32::try_from(sort_order).map_err(|_| REFUSED)?);
    }
    if let Some(milestone) = new.milestone {
        update.set("is_milestone", &old.4, milestone);
    }
    update.run(id, change.db()).await?;
    let events = recompute(&mut change, &schedule, &activity).await?;
    let reply = Reply::json(&shown_step(&mut change, id).await?)?;
    Ok(change.done(reply, UNRECORDED, Events::Send(events)))
}

async fn delete_step(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, activity, schedule) = step(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_schedule_activity_step WHERE id = $1").bind(id).execute(change.db()).await?;
    let events = recompute(&mut change, &schedule, &activity).await?;
    Ok(change.done(Reply::empty(), UNRECORDED, Events::Send(events)))
}

// ── The calendar of one activity ──

struct NewCalendar(Option<String>);

impl Input for NewCalendar {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["calendar_id"])?;
        Ok(Self(fields.get("calendar_id", id)?.optional()))
    }
}

async fn set_calendar(ctx: Ctx, user: Principal, new: NewCalendar, mut change: Change) -> Result<Written, Stop> {
    let activity = ctx.id("activity_id")?;
    let (_, project) = opened(&ctx, &user, &mut change, activity).await?;
    let own: Option<(String, String)> = match &new.0 {
        Some(calendar) => Some(
            sqlx::query_as(
                "SELECT work_days::text, holidays::text FROM oe_schedule_advanced_calendar \
                 WHERE id = $1 AND project_id = $2",
            )
            .bind(calendar)
            .bind(&project)
            .fetch_optional(change.db())
            .await?
            .ok_or(Stop::Forward("a calendar that is not of the project, which Python says"))?,
        ),
        None => None,
    };
    let held = held(&mut change, activity).await?;
    let mut update = Update::new(ACTIVITIES);
    update.put("calendar_id", new.0, "");
    if held.activity_type.as_deref() != Some("milestone") && !held.start_date.is_empty() && !held.end_date.is_empty() {
        // Without a calendar the week of the region counts, with its holidays.
        let (Some(own), start, end) = (own, head(&held.start_date)?, head(&held.end_date)?) else {
            return Err(Stop::Forward("a duration counted on the week of the region, which Python holds"));
        };
        // Python counts the first day as well here.
        let calendar = Calendar::read(Some(own))?;
        let before = day(&start).and_then(time::Date::previous_day).ok_or(REFUSED)?.to_string();
        let days = if end < start { 0 } else { calendar.between(&before, &end)? };
        update.put("duration_days", i32::try_from(days).map_err(|_| REFUSED)?, "");
    }
    update.run(activity, change.db()).await?;
    let reply = crate::suspend::state(&mut change, activity).await?;
    Ok(change.done(reply, UNRECORDED, Events::Send(Vec::new())))
}

// ── Planned value ──

fn as_of(ctx: &Ctx) -> Result<&str, Stop> {
    ask::required(ask::text(ctx, "as_of", 0, 40)?)
}

/// Start, end, planned cost, percent and own calendar of an activity.
type Due = (String, String, Option<String>, String, Option<String>);

async fn planned_value(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("schedule_id")?;
    let asked = as_of(&ctx)?;
    opened_schedule(&ctx, &user, id).await?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    let rows: Vec<Due> = sqlx::query_as(
        "SELECT start_date, end_date, cost_planned::text, progress_pct, calendar_id FROM oe_schedule_activity \
         WHERE schedule_id = $1",
    )
    .bind(id)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let until = head(asked)?;
    let mut calendars: HashMap<Option<String>, Calendar> = HashMap::new();
    let (mut planned, mut earned, mut budget) = (Num::ZERO, Num::ZERO, Num::ZERO);
    for (start, end, cost, percent, own) in &rows {
        let cost = read_number(cost.as_deref())?.unwrap_or(Num::ZERO);
        budget = budget.plus(cost)?;
        let percent = clamp(Num::of_float(number(percent)?)?)?;
        earned = earned.plus(cost.times(percent.over(Num::HUNDRED)?)?)?;
        if start.is_empty() || end.is_empty() {
            continue;
        }
        if !calendars.contains_key(own) {
            let found = calendar(&mut db, own.as_deref()).await?;
            calendars.insert(own.clone(), found);
        }
        let Some(calendar) = calendars.get(own) else { continue };
        let (start, end) = (head(start)?, head(end)?);
        let total = calendar.between(&start, &end)?;
        if total <= 0 {
            continue;
        }
        let elapsed = calendar.between(&start, &until.clone().min(end))?;
        let elapsed = u128::try_from(elapsed).map_err(|_| REFUSED)?;
        let total = u128::try_from(total).map_err(|_| REFUSED)?;
        let fraction = Num::new(elapsed, 0).over(Num::new(total, 0))?;
        planned = planned.plus(cost.times(fraction)?)?;
    }
    #[derive(Serialize)]
    struct PlannedValue<'a> {
        schedule_id: &'a str,
        as_of: &'a str,
        planned_value: String,
        earned_value: String,
        budget_at_completion: String,
        activity_count: usize,
    }
    Reply::json(&PlannedValue {
        schedule_id: id,
        as_of: asked,
        planned_value: planned.round(2)?.to_string(),
        earned_value: earned.round(2)?.to_string(),
        budget_at_completion: budget.round(2)?.to_string(),
        activity_count: rows.len(),
    })
}

// ── A link to elements of a model ──

async fn delete_link(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("link_id")?;
    let activity: Option<String> = sqlx::query_scalar("SELECT task_id FROM oe_schedule_eac_link WHERE id = $1")
        .bind(id)
        .fetch_optional(change.db())
        .await?;
    let activity = activity.ok_or(Stop::Forward("no such link, which Python says"))?;
    opened(&ctx, &user, &mut change, &activity).await?;
    sqlx::query("DELETE FROM oe_schedule_eac_link WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), UNRECORDED, Events::Send(Vec::new())))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn n(text: &str) -> Num {
        Num::read(text).ok().flatten().unwrap_or(Num::ZERO)
    }

    fn rolled(steps: &[(&str, &str, bool)]) -> String {
        let steps: Vec<Step> = steps.iter().map(|s| (n(s.0), n(s.1), s.2)).collect();
        rollup(&steps).map(|value| value.to_string()).unwrap_or_default()
    }

    #[test]
    fn steps_by_weight() {
        assert_eq!(rolled(&[("2", "50", false), ("1", "0", false)]), "33.333");
        assert_eq!(rolled(&[("0", "40", false), ("0", "60", false)]), "50.000");
    }

    #[test]
    fn an_open_milestone_keeps_the_last_thousandth() {
        assert_eq!(rolled(&[("1", "100", false), ("0", "0", true)]), "99.999");
    }

    #[test]
    fn open_days_half_up() {
        assert_eq!(open_days(5, n("50")).ok(), Some(3));
        assert_eq!(open_days(10, n("100")).ok(), Some(0));
        assert_eq!(open_days(10, n("-5")).ok(), Some(10));
    }
}
