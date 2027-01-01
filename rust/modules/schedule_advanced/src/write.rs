//! What changes a programme and what hangs on it. Python keeps no history of these changes and
//! publishes no event.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{amount, day, decimal, flag, id, list, one_of, record, stripped, whole},
    json::dumps,
    new_id,
    num::Num,
    projects,
    stored::failed,
    text,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, postgres::PgRow};

use crate::{
    CALENDAR, COMMITMENT, CONSTRAINT, LOOK_AHEAD, MASTER, PHASE, RNC, WEEK,
    generated::{
        CommitmentResponse, ConstraintResponse, LookAheadResponse, MasterScheduleResponse, PhasePlanResponse,
        RNCResponse, WeeklyWorkPlanResponse,
    },
    patch::BASELINE_OF,
    records::{self, Calendar},
};

const MASTER_STATUS: [&str; 2] = ["active", "archived"];
const PHASE_STATUS: [&str; 4] = ["in_planning", "pulled", "active", "completed"];
const LOOK_AHEAD_STATUS: [&str; 3] = ["draft", "reviewed", "published"];
const CONSTRAINT_TYPE: [&str; 8] =
    ["info", "material", "labor", "equipment", "permit", "predecessor", "weather", "other"];
const CONSTRAINT_STATUS: [&str; 5] = ["open", "in_progress", "cleared", "escalated", "cannot_clear"];
const LINKED: [&str; 4] = ["rfi", "submittal", "purchase_order", "goods_receipt"];
const WEEK_STATUS: [&str; 4] = ["draft", "committed", "in_progress", "closed"];
const COMMITMENT_STATUS: [&str; 6] = ["planned", "committed", "in_progress", "completed", "at_risk", "missed"];
const REASON: [&str; 9] =
    ["manpower", "material", "equipment", "info", "weather", "predecessor", "changes", "quality", "other"];

// The project of a record, by the chain Python walks.
pub(crate) const MASTER_OF: &str = "SELECT m.project_id FROM oe_schedule_advanced_master_schedule m WHERE m.id = $1";
pub(crate) const PHASE_OF: &str = "SELECT m.project_id FROM oe_schedule_advanced_phase_plan c \
    JOIN oe_schedule_advanced_master_schedule m ON m.id = c.master_schedule_id WHERE c.id = $1";
pub(crate) const LOOK_AHEAD_OF: &str = "SELECT m.project_id FROM oe_schedule_advanced_look_ahead c \
    JOIN oe_schedule_advanced_master_schedule m ON m.id = c.master_schedule_id WHERE c.id = $1";
pub(crate) const CONSTRAINT_OF: &str = "SELECT m.project_id FROM oe_schedule_advanced_constraint k \
    JOIN oe_schedule_advanced_look_ahead c ON c.id = k.look_ahead_id \
    JOIN oe_schedule_advanced_master_schedule m ON m.id = c.master_schedule_id WHERE k.id = $1";
pub(crate) const WEEK_OF: &str = "SELECT m.project_id FROM oe_schedule_advanced_weekly_plan c \
    JOIN oe_schedule_advanced_master_schedule m ON m.id = c.master_schedule_id WHERE c.id = $1";
pub(crate) const COMMITMENT_OF: &str = "SELECT m.project_id FROM oe_schedule_advanced_commitment k \
    JOIN oe_schedule_advanced_weekly_plan c ON c.id = k.week_plan_id \
    JOIN oe_schedule_advanced_master_schedule m ON m.id = c.master_schedule_id WHERE k.id = $1";
pub(crate) const RNC_OF: &str = "SELECT m.project_id FROM oe_schedule_advanced_rnc r \
    JOIN oe_schedule_advanced_commitment k ON k.id = r.commitment_id \
    JOIN oe_schedule_advanced_weekly_plan c ON c.id = k.week_plan_id \
    JOIN oe_schedule_advanced_master_schedule m ON m.id = c.master_schedule_id WHERE r.id = $1";
pub(crate) const CALENDAR_OF: &str = "SELECT c.project_id FROM oe_schedule_advanced_calendar c WHERE c.id = $1";
pub(crate) const TAKT_OF: &str = "SELECT m.project_id FROM oe_schedule_advanced_takt_schedule c \
    JOIN oe_schedule_advanced_master_schedule m ON m.id = c.master_schedule_id WHERE c.id = $1";

pub(crate) fn done(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("lean planning keeps no history of this"),
        Events::Silent("and this change publishes no event"),
    )
}

pub(crate) fn missing(detail: &'static str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, detail).into()
}

/// Let the user pass if the record is there and its project is open to them.
pub(crate) async fn opened(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    of_project: &'static str,
    id: &str,
    absent: &'static str,
) -> Result<(), Stop> {
    let project: Option<String> =
        sqlx::query_scalar(of_project).bind(id).fetch_optional(change.db()).await.map_err(failed)?;
    projects::check(&ctx.pool, &project.ok_or_else(|| missing(absent))?, user, Rule::Shared).await
}

/// The record `id` as this change sees it.
pub(crate) async fn stored<T>(change: &mut Change, sql: &'static str, id: &str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    sqlx::query_as(sql).bind(id).fetch_one(change.db()).await.map_err(failed)
}

async fn created<T>(mut change: Change, sql: &'static str, id: &str) -> Result<Written, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Serialize + Send + Unpin,
{
    let row: T = stored(&mut change, sql, id).await?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

/// An answer whose numbers are still to be put in.
fn open_answer<T: Serialize>(row: &T) -> Result<Value, Stop> {
    serde_json::to_value(row).map_err(|_| Stop::Forward("an answer that is no JSON"))
}

/// `date`, kept as it was written.
pub(crate) fn date(value: &Value) -> Option<String> {
    day(value)?;
    value.as_str().map(str::to_owned)
}

/// `datetime`: Python answers with the zone it was sent in, so it takes every such value itself.
fn moment(_: &Value) -> Option<()> {
    None
}

/// A holiday in the one spelling Python stores. It reads the others itself.
pub(crate) fn holiday(value: &Value) -> Option<String> {
    let written = value.as_str()?;
    text::day(written).map(|_| written.to_owned())
}

/// A dictionary whose keys Python does not strip.
pub(crate) fn shifts(value: &Value) -> Option<Map<String, Value>> {
    record(value).filter(|shifts| shifts.keys().all(|key| key.trim() == key && text::py_strip(key) == key))
}

/// A share from 0 to 100 with two decimals.
pub(crate) fn percent(value: &Value) -> Option<Num> {
    let within = |number: &Num| !number.is_negative() && number.compare(Num::HUNDRED).is_ok_and(|o| o.is_le());
    amount(value).filter(within)?;
    decimal(5, 2)(value).filter(within)
}

fn free(fields: &Fields, name: &str) -> Result<String, Stop> {
    fields.get(name, stripped(0, usize::MAX))?.or(String::new())
}

// ── Master programmes ────────────────────────────────────────────────

pub struct NewMaster {
    project: String,
    name: String,
    baseline_date: Option<String>,
    planned_start: Option<String>,
    planned_finish: Option<String>,
    status: String,
    notes: String,
}

impl Input for NewMaster {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            baseline_date: fields.get("baseline_date", date)?.optional(),
            planned_start: fields.get("planned_start", date)?.optional(),
            planned_finish: fields.get("planned_finish", date)?.optional(),
            status: fields.get("status", one_of(&MASTER_STATUS))?.or("active".to_owned())?,
            notes: free(fields, "notes")?,
        })
    }
}

pub async fn create_master(_: Ctx, user: Principal, new: NewMaster, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_schedule_advanced_master_schedule (id, created_at, updated_at, project_id, name, \
         baseline_date, planned_start, planned_finish, status, notes, created_by) \
         SELECT $1, now, now, $2, $3, $4::text::date, $5::text::date, $6::text::date, $7, $8, $9 \
         FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.name)
    .bind(&new.baseline_date)
    .bind(&new.planned_start)
    .bind(&new.planned_finish)
    .bind(&new.status)
    .bind(&new.notes)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    created::<MasterScheduleResponse>(change, MASTER, &id).await
}

/// The fields that were sent. Those that are no dates have no `null`.
pub struct MasterChange {
    name: Option<String>,
    baseline_date: Option<Option<String>>,
    planned_start: Option<Option<String>>,
    planned_finish: Option<Option<String>>,
    status: Option<String>,
    notes: Option<String>,
}

/// A field the table does not take a `null` for: Python fails on it in its own way.
pub(crate) fn kept<T>(field: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match field {
        Some(None) => Err(Stop::Forward("a null the table refuses")),
        other => Ok(other.flatten()),
    }
}

impl Input for MasterChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: kept(fields.get("name", stripped(0, 255))?.sent())?,
            baseline_date: fields.get("baseline_date", date)?.sent(),
            planned_start: fields.get("planned_start", date)?.sent(),
            planned_finish: fields.get("planned_finish", date)?.sent(),
            status: kept(fields.get("status", one_of(&MASTER_STATUS))?.sent())?,
            notes: kept(fields.get("notes", stripped(0, usize::MAX))?.sent())?,
        })
    }
}

/// Python writes every field that was sent, whether it differs or not.
pub async fn update_master(ctx: Ctx, user: Principal, new: MasterChange, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("master_id")?;
    opened(&ctx, &user, &mut change, MASTER_OF, id, "MasterSchedule not found").await?;
    let mut update = Update::new("oe_schedule_advanced_master_schedule");
    if let Some(name) = new.name {
        update.put("name", name, "");
    }
    for (column, value) in [
        ("baseline_date", new.baseline_date),
        ("planned_start", new.planned_start),
        ("planned_finish", new.planned_finish),
    ] {
        if let Some(value) = value {
            update.put(column, value, "::text::date");
        }
    }
    if let Some(status) = new.status {
        update.put("status", status, "");
    }
    if let Some(notes) = new.notes {
        update.put("notes", notes, "");
    }
    update.run(id, change.db()).await?;
    let row: MasterScheduleResponse = stored(&mut change, MASTER, id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

// ── Phases, look-aheads, constraints, weeks ──────────────────────────

pub struct NewPhase {
    master: String,
    name: String,
    planned_start: Option<String>,
    planned_finish: Option<String>,
    milestone: Option<String>,
    status: String,
    facilitator: Option<String>,
    notes: String,
}

impl Input for NewPhase {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.get("pull_session_at", moment)?;
        Ok(Self {
            master: fields.get("master_schedule_id", id)?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            planned_start: fields.get("planned_start", date)?.optional(),
            planned_finish: fields.get("planned_finish", date)?.optional(),
            milestone: fields.get("milestone_target_id", id)?.optional(),
            status: fields.get("pulled_status", one_of(&PHASE_STATUS))?.or("in_planning".to_owned())?,
            facilitator: fields.get("facilitator_id", id)?.optional(),
            notes: free(fields, "notes")?,
        })
    }
}

pub async fn create_phase(ctx: Ctx, user: Principal, new: NewPhase, mut change: Change) -> Result<Written, Stop> {
    opened(&ctx, &user, &mut change, MASTER_OF, &new.master, "MasterSchedule not found").await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_schedule_advanced_phase_plan (id, created_at, updated_at, master_schedule_id, name, \
         planned_start, planned_finish, milestone_target_id, pulled_status, facilitator_id, notes) \
         SELECT $1, now, now, $2, $3, $4::text::date, $5::text::date, $6, $7, $8, $9 FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&new.master)
    .bind(&new.name)
    .bind(&new.planned_start)
    .bind(&new.planned_finish)
    .bind(&new.milestone)
    .bind(&new.status)
    .bind(&new.facilitator)
    .bind(&new.notes)
    .execute(change.db())
    .await?;
    created::<PhasePlanResponse>(change, PHASE, &id).await
}

pub async fn start_phase(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("phase_id")?;
    opened(&ctx, &user, &mut change, PHASE_OF, id, "PhasePlan not found").await?;
    // The lock makes the state the one the update starts from.
    let from: String =
        sqlx::query_scalar("SELECT pulled_status FROM oe_schedule_advanced_phase_plan WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?
            .ok_or_else(|| missing("PhasePlan not found"))?;
    if !matches!(from.as_str(), "pulled" | "active") {
        let detail = format!("Phase cannot transition to active from {from}");
        return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
    }
    let mut update = Update::new("oe_schedule_advanced_phase_plan");
    update.put("pulled_status", "active", "");
    update.run(id, change.db()).await?;
    let row: PhasePlanResponse = stored(&mut change, PHASE, id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

pub struct NewLookAhead {
    master: String,
    period_start: String,
    period_end: String,
    window_weeks: i32,
    status: String,
}

impl Input for NewLookAhead {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.get("generated_at", moment)?;
        let weeks = fields.get("window_weeks", whole(1, 24))?.or(6)?;
        Ok(Self {
            master: fields.get("master_schedule_id", id)?.required()?,
            period_start: fields.get("period_start", date)?.required()?,
            period_end: fields.get("period_end", date)?.required()?,
            window_weeks: i32::try_from(weeks).map_err(|_| Stop::Forward("a long window"))?,
            status: fields.get("status", one_of(&LOOK_AHEAD_STATUS))?.or("draft".to_owned())?,
        })
    }
}

pub async fn create_look_ahead(
    ctx: Ctx,
    user: Principal,
    new: NewLookAhead,
    mut change: Change,
) -> Result<Written, Stop> {
    opened(&ctx, &user, &mut change, MASTER_OF, &new.master, "MasterSchedule not found").await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_schedule_advanced_look_ahead (id, created_at, updated_at, master_schedule_id, period_start, \
         period_end, window_weeks, status) \
         SELECT $1, now, now, $2, $3::text::date, $4::text::date, $5, $6 FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&new.master)
    .bind(&new.period_start)
    .bind(&new.period_end)
    .bind(new.window_weeks)
    .bind(&new.status)
    .execute(change.db())
    .await?;
    created::<LookAheadResponse>(change, LOOK_AHEAD, &id).await
}

pub struct NewConstraint {
    look_ahead: Option<String>,
    task: String,
    kind: String,
    description: String,
    owner: Option<String>,
    target: Option<String>,
    status: String,
    linked_type: Option<String>,
    linked: Option<String>,
}

impl Input for NewConstraint {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            look_ahead: fields.get("look_ahead_id", id)?.optional(),
            task: fields.get("task_ref", id)?.required()?,
            kind: fields.get("constraint_type", one_of(&CONSTRAINT_TYPE))?.required()?,
            description: free(fields, "description")?,
            owner: fields.get("owner_user_id", id)?.optional(),
            target: fields.get("target_clear_date", date)?.optional(),
            status: fields.get("status", one_of(&CONSTRAINT_STATUS))?.or("open".to_owned())?,
            linked_type: fields.get("linked_type", one_of(&LINKED))?.optional(),
            linked: fields.get("linked_id", id)?.optional(),
        })
    }
}

pub async fn create_constraint(
    ctx: Ctx,
    user: Principal,
    new: NewConstraint,
    mut change: Change,
) -> Result<Written, Stop> {
    let Some(look_ahead) = new.look_ahead else {
        let detail = "look_ahead_id is required to create a constraint";
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    };
    opened(&ctx, &user, &mut change, LOOK_AHEAD_OF, &look_ahead, "LookAheadPlan not found").await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_schedule_advanced_constraint (id, created_at, updated_at, look_ahead_id, task_ref, \
         constraint_type, description, owner_user_id, target_clear_date, status, linked_type, linked_id) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7::text::date, $8, $9, $10 FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&look_ahead)
    .bind(&new.task)
    .bind(&new.kind)
    .bind(&new.description)
    .bind(&new.owner)
    .bind(&new.target)
    .bind(&new.status)
    .bind(&new.linked_type)
    .bind(&new.linked)
    .execute(change.db())
    .await?;
    created::<ConstraintResponse>(change, CONSTRAINT, &id).await
}

pub struct NewWeek {
    master: String,
    start: String,
    end: String,
    facilitator: Option<String>,
    status: String,
    notes: String,
}

impl Input for NewWeek {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            master: fields.get("master_schedule_id", id)?.required()?,
            start: fields.get("week_start_date", date)?.required()?,
            end: fields.get("week_end_date", date)?.required()?,
            facilitator: fields.get("facilitator_id", id)?.optional(),
            status: fields.get("status", one_of(&WEEK_STATUS))?.or("draft".to_owned())?,
            notes: free(fields, "notes")?,
        })
    }
}

pub async fn create_week(ctx: Ctx, user: Principal, new: NewWeek, mut change: Change) -> Result<Written, Stop> {
    opened(&ctx, &user, &mut change, MASTER_OF, &new.master, "MasterSchedule not found").await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_schedule_advanced_weekly_plan (id, created_at, updated_at, master_schedule_id, \
         week_start_date, week_end_date, facilitator_id, status, notes) \
         SELECT $1, now, now, $2, $3::text::date, $4::text::date, $5, $6, $7 FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&new.master)
    .bind(&new.start)
    .bind(&new.end)
    .bind(&new.facilitator)
    .bind(&new.status)
    .bind(&new.notes)
    .execute(change.db())
    .await?;
    created::<WeeklyWorkPlanResponse>(change, WEEK, &id).await
}

// ── Promises and reasons ─────────────────────────────────────────────

pub struct NewCommitment {
    week: String,
    task: String,
    crew: String,
    promised: Option<Num>,
    unit: String,
    planned_start: Option<String>,
    planned_finish: Option<String>,
    status: String,
    made_by: Option<String>,
    subcontractor: Option<String>,
    target: Option<Num>,
}

/// `Decimal = default`, which refuses a `null`.
fn number(fields: &Fields, name: &str, digits: u32, places: u32) -> Result<Option<Num>, Stop> {
    match fields.get(name, decimal(digits, places))? {
        oe_core::Field::Null => Err(Stop::Forward("a number that is null")),
        sent => Ok(sent.optional()),
    }
}

impl Input for NewCommitment {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.get("made_at", moment)?;
        Ok(Self {
            week: fields.get("week_plan_id", id)?.required()?,
            task: fields.get("task_ref", id)?.required()?,
            crew: fields.get("worker_or_crew", stripped(0, 255))?.or(String::new())?,
            promised: number(fields, "promised_qty", 15, 3)?,
            unit: fields.get("unit", stripped(0, 32))?.or(String::new())?,
            planned_start: fields.get("planned_start", date)?.optional(),
            planned_finish: fields.get("planned_finish", date)?.optional(),
            status: fields.get("status", one_of(&COMMITMENT_STATUS))?.or("planned".to_owned())?,
            made_by: fields.get("made_by_user_id", id)?.optional(),
            subcontractor: fields.get("subcontractor_id", id)?.optional(),
            target: fields.get("target_progress_pct", percent)?.optional(),
        })
    }
}

pub async fn create_commitment(
    ctx: Ctx,
    user: Principal,
    new: NewCommitment,
    mut change: Change,
) -> Result<Written, Stop> {
    opened(&ctx, &user, &mut change, WEEK_OF, &new.week, "WeeklyWorkPlan not found").await?;
    let id = new_id();
    // Python answers with the numbers it holds, not with those of the columns.
    let promised = new.promised.map_or_else(|| "0".to_owned(), |number| number.to_string());
    let target = new.target.map(|number| number.to_string());
    sqlx::query(
        "INSERT INTO oe_schedule_advanced_commitment (id, created_at, updated_at, week_plan_id, task_ref, \
         worker_or_crew, promised_qty, unit, planned_start, planned_finish, status, made_by_user_id, \
         subcontractor_id, target_progress_pct) \
         SELECT $1, now, now, $2, $3, $4, $5::text::numeric, $6, $7::text::date, $8::text::date, $9, $10, $11, \
         $12::text::numeric FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&new.week)
    .bind(&new.task)
    .bind(&new.crew)
    .bind(&promised)
    .bind(&new.unit)
    .bind(&new.planned_start)
    .bind(&new.planned_finish)
    .bind(&new.status)
    .bind(&new.made_by)
    .bind(&new.subcontractor)
    .bind(&target)
    .execute(change.db())
    .await?;
    let row: CommitmentResponse = stored(&mut change, COMMITMENT, &id).await?;
    let mut body = open_answer(&row)?;
    body["promised_qty"] = json!(promised);
    body["target_progress_pct"] = json!(target);
    let reply = Reply::json(&body)?.created();
    Ok(done(change, reply))
}

pub struct NewReason {
    commitment: String,
    category: String,
    description: String,
    root_cause: String,
}

impl Input for NewReason {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.get("recorded_at", moment)?;
        Ok(Self {
            commitment: fields.get("commitment_id", id)?.required()?,
            category: fields.get("category", one_of(&REASON))?.required()?,
            description: free(fields, "description")?,
            root_cause: free(fields, "root_cause_notes")?,
        })
    }
}

pub async fn create_rnc(ctx: Ctx, user: Principal, new: NewReason, mut change: Change) -> Result<Written, Stop> {
    opened(&ctx, &user, &mut change, COMMITMENT_OF, &new.commitment, "Commitment not found").await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_schedule_advanced_rnc (id, created_at, updated_at, commitment_id, category, description, \
         recorded_at, recorded_by, root_cause_notes) \
         SELECT $1, now, now, $2, $3, $4, now, $5, $6 FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&new.commitment)
    .bind(&new.category)
    .bind(&new.description)
    .bind(&user.id)
    .bind(&new.root_cause)
    .execute(change.db())
    .await?;
    created::<RNCResponse>(change, RNC, &id).await
}

// ── Calendars ────────────────────────────────────────────────────────

pub struct NewCalendar {
    project: String,
    name: String,
    work_days: Vec<i64>,
    hours: Option<Num>,
    holidays: Vec<String>,
    shifts: Map<String, Value>,
    default: bool,
}

impl Input for NewCalendar {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            work_days: fields.get("work_days", list(0, usize::MAX, whole(0, 6)))?.or(vec![0, 1, 2, 3, 4])?,
            hours: number(fields, "work_hours_per_day", 5, 2)?,
            holidays: fields.get("holidays", list(0, usize::MAX, holiday))?.or(Vec::new())?,
            shifts: fields.get("special_shifts", shifts)?.or(Map::new())?,
            default: fields.get("is_default", flag)?.or(false)?,
        })
    }
}

pub async fn create_calendar(_: Ctx, _: Principal, new: NewCalendar, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    let hours = new.hours.map_or_else(|| "8".to_owned(), |number| number.to_string());
    let shifts = Value::Object(new.shifts);
    sqlx::query(
        "INSERT INTO oe_schedule_advanced_calendar (id, created_at, updated_at, project_id, name, work_days, \
         work_hours_per_day, holidays, special_shifts, is_default) \
         SELECT $1, now, now, $2, $3, $4::text::json, $5::text::numeric, $6::text::json, $7::text::json, $8 \
         FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.name)
    .bind(dumps(&json!(new.work_days)))
    .bind(&hours)
    .bind(dumps(&json!(new.holidays)))
    .bind(dumps(&shifts))
    .bind(new.default)
    .execute(change.db())
    .await?;
    if new.default {
        sqlx::query(
            "UPDATE oe_schedule_advanced_calendar SET is_default = false, updated_at = clock_timestamp() \
             WHERE project_id = $1 AND is_default AND id <> $2",
        )
        .bind(&new.project)
        .bind(&id)
        .execute(change.db())
        .await?;
    }
    let row: records::Row = stored(&mut change, CALENDAR, &id).await?;
    let mut body = open_answer(&Calendar::new(row)?)?;
    body["work_hours_per_day"] = json!(hours);
    let reply = Reply::json(&body)?.ordered_as(&shifts)?.created();
    Ok(done(change, reply))
}

// ── Removals ─────────────────────────────────────────────────────────

/// Delete the record in the path. What hangs on it goes with it by the keys of the database.
async fn remove(
    ctx: &Ctx,
    user: &Principal,
    mut change: Change,
    (param, of_project, absent): (&'static str, &'static str, &'static str),
    sql: &'static str,
) -> Result<Written, Stop> {
    let id = ctx.id(param)?;
    opened(ctx, user, &mut change, of_project, id, absent).await?;
    // A second request waits here and finds nothing left to delete.
    if sqlx::query(sql).bind(id).execute(change.db()).await?.rows_affected() == 0 {
        return Err(missing(absent));
    }
    Ok(done(change, Reply::nothing()))
}

macro_rules! removal {
    ($name:ident, $param:literal, $of:ident, $absent:literal, $table:literal) => {
        pub async fn $name(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
            let sql = concat!("DELETE FROM oe_schedule_advanced_", $table, " WHERE id = $1");
            remove(&ctx, &user, change, ($param, $of, $absent), sql).await
        }
    };
}

removal!(delete_master, "master_id", MASTER_OF, "MasterSchedule not found", "master_schedule");
removal!(delete_phase, "phase_id", PHASE_OF, "PhasePlan not found", "phase_plan");
removal!(delete_look_ahead, "la_id", LOOK_AHEAD_OF, "LookAheadPlan not found", "look_ahead");
removal!(delete_constraint, "cid", CONSTRAINT_OF, "Constraint not found", "constraint");
removal!(delete_week, "wp_id", WEEK_OF, "WeeklyWorkPlan not found", "weekly_plan");
removal!(delete_commitment, "cid", COMMITMENT_OF, "Commitment not found", "commitment");
removal!(delete_rnc, "rid", RNC_OF, "RNC not found", "rnc");
removal!(delete_calendar, "cid", CALENDAR_OF, "Calendar not found", "calendar");
removal!(delete_takt, "takt_id", TAKT_OF, "TaktSchedule not found", "takt_schedule");
removal!(delete_baseline, "bid", BASELINE_OF, "Baseline not found", "baseline");

pub async fn delete_takt_activity(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let takt = ctx.id("takt_id")?;
    let id = ctx.id("activity_id")?;
    opened(&ctx, &user, &mut change, TAKT_OF, takt, "TaktSchedule not found").await?;
    let deleted = sqlx::query("DELETE FROM oe_schedule_advanced_takt_activity WHERE id = $1 AND takt_schedule_id = $2")
        .bind(id)
        .bind(takt)
        .execute(change.db())
        .await?;
    if deleted.rows_affected() == 0 {
        return Err(missing("TaktActivity not found"));
    }
    Ok(done(change, Reply::nothing()))
}
