//! Changes of single records of lean planning and their moves from one state to another. Python
//! publishes no event for them and keeps history of one: a completed phase.

use std::collections::HashMap;

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Entry, Events, Fields, History, Input, Module, Principal, Refusal, Reply, State,
    Stop, Update, Written,
    body::{decimal, flag, id, list, moment, one_of, stripped, whole},
    json::dumps,
    stored::failed,
};
use serde_json::{Value, json};

use crate::{
    CALENDAR, COMMITMENT, CONSTRAINT, LOOK_AHEAD, PHASE, RNC, WEEK,
    generated::{
        CommitmentResponse, ConstraintResponse, LookAheadResponse, PhasePlanResponse, RNCResponse,
        WeeklyWorkPlanResponse,
    },
    records::{self, Calendar},
    takt,
    write::{
        CALENDAR_OF, COMMITMENT_OF, CONSTRAINT_OF, LOOK_AHEAD_OF, PHASE_OF, RNC_OF, TAKT_OF, WEEK_OF, date, done,
        holiday, kept, missing, opened, percent, shifts, stored,
    },
};

pub(crate) const BASELINE_OF: &str = "SELECT m.project_id FROM oe_schedule_advanced_baseline b \
    JOIN oe_schedule_advanced_master_schedule m ON m.id = b.master_schedule_id WHERE b.id = $1";

/// The fields that were sent: the column, its value as text and what turns the text into the value.
#[derive(Default)]
pub(crate) struct Sets(Vec<(&'static str, Option<String>, &'static str)>);

impl Sets {
    /// A column the table takes no `null` for: Python fails on one in its own way.
    pub(crate) fn value<'a, T: ToString>(
        &mut self,
        fields: &Fields<'a>,
        column: &'static str,
        read: impl FnOnce(&'a Value) -> Option<T>,
        cast: &'static str,
    ) -> Result<(), Stop> {
        if let Some(value) = kept(fields.get(column, read)?.sent())? {
            self.0.push((column, Some(value.to_string()), cast));
        }
        Ok(())
    }

    /// A column that may be emptied.
    pub(crate) fn nullable<'a, T: ToString>(
        &mut self,
        fields: &Fields<'a>,
        column: &'static str,
        read: impl FnOnce(&'a Value) -> Option<T>,
        cast: &'static str,
    ) -> Result<(), Stop> {
        if let Some(value) = fields.get(column, read)?.sent() {
            self.0.push((column, value.map(|value| value.to_string()), cast));
        }
        Ok(())
    }

    fn get(&self, column: &str) -> Option<&str> {
        self.0.iter().find(|(name, ..)| *name == column).and_then(|(_, value, _)| value.as_deref())
    }

    /// Write every field, whether it differs or not, as an `UPDATE` of Python's repository does.
    async fn write(self, change: &mut Change, table: &'static str, id: &str) -> Result<(), Stop> {
        let mut update = Update::new(table);
        for (column, value, cast) in self.0 {
            update.put(column, value, cast);
        }
        update.run(id, change.db()).await?;
        Ok(())
    }

    /// Write what differs, as SQLAlchemy does with a changed object. For texts, flags and whole
    /// numbers, which the database spells as they are sent.
    pub(crate) async fn save(mut self, change: &mut Change, table: &'static str, id: &str) -> Result<(), Stop> {
        let sql = format!("SELECT to_jsonb(t)::text FROM {table} t WHERE t.id = $1");
        let row: String = sqlx::query_scalar(sqlx::AssertSqlSafe(sql)).bind(id).fetch_one(change.db()).await?;
        let row: Value = serde_json::from_str(&row).map_err(|_| Stop::Forward("a row that is no JSON"))?;
        self.0.retain(|(column, value, _)| {
            let old = match &row[*column] {
                Value::Null => None,
                Value::String(text) => Some(text.clone()),
                other => Some(other.to_string()),
            };
            old != *value
        });
        self.write(change, table, id).await
    }
}

/// The states a record may move to, by the machine and the state it is in.
type Machines = HashMap<String, HashMap<String, Vec<String>>>;

pub(crate) fn may_move(ctx: &Ctx, machine: &str, from: &str, to: &str) -> Result<bool, Stop> {
    let machines = ctx.registry::<Machines>("tables/lps_transitions.json")?;
    let states = machines.get(machine).ok_or(Stop::Forward("a state machine the export does not have"))?;
    Ok(states.get(from).is_some_and(|next| next.iter().any(|state| state == to)))
}

pub(crate) fn refused(detail: String) -> Stop {
    Refusal::new(StatusCode::BAD_REQUEST, detail).into()
}

/// The state of the record, which stays locked until the change is committed.
pub(crate) async fn locked(
    change: &mut Change,
    sql: &'static str,
    id: &str,
    absent: &'static str,
) -> Result<String, Stop> {
    let found: Option<String> = sqlx::query_scalar(sql).bind(id).fetch_optional(change.db()).await.map_err(failed)?;
    found.ok_or_else(|| missing(absent))
}

/// What one `PATCH` works on.
pub(crate) struct Target {
    pub(crate) param: &'static str,
    pub(crate) of_project: &'static str,
    pub(crate) absent: &'static str,
    pub(crate) table: &'static str,
    pub(crate) lock: &'static str,
}

/// The machine of a record, the column that holds its state and the word of the refusal.
type Machine = Option<(&'static str, &'static str, &'static str)>;

macro_rules! target {
    ($name:ident, $param:literal, $of:ident, $absent:literal, $table:literal, $state:literal) => {
        pub(crate) const $name: Target = Target {
            param: $param,
            of_project: $of,
            absent: $absent,
            table: concat!("oe_schedule_advanced_", $table),
            lock: concat!("SELECT ", $state, " FROM oe_schedule_advanced_", $table, " WHERE id = $1 FOR NO KEY UPDATE"),
        };
    };
}

target!(A_PHASE, "phase_id", PHASE_OF, "PhasePlan not found", "phase_plan", "pulled_status");
target!(A_LOOK_AHEAD, "la_id", LOOK_AHEAD_OF, "LookAheadPlan not found", "look_ahead", "status");
target!(A_CONSTRAINT, "cid", CONSTRAINT_OF, "Constraint not found", "constraint", "status");
target!(A_WEEK, "wp_id", WEEK_OF, "WeeklyWorkPlan not found", "weekly_plan", "status");
target!(A_COMMITMENT, "cid", COMMITMENT_OF, "Commitment not found", "commitment", "status");
target!(A_REASON, "rid", RNC_OF, "RNC not found", "rnc", "category");
target!(A_BASELINE, "bid", BASELINE_OF, "Baseline not found", "baseline", "status");
target!(A_CALENDAR, "cid", CALENDAR_OF, "Calendar not found", "calendar", "name");
target!(A_TAKT, "takt_id", TAKT_OF, "TaktSchedule not found", "takt_schedule", "status");

/// Check the record and the move, then write. Returns the id of the record.
async fn apply(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    target: Target,
    machine: Machine,
    sets: Sets,
) -> Result<String, Stop> {
    let id = ctx.id(target.param)?.to_owned();
    opened(ctx, user, change, target.of_project, &id, target.absent).await?;
    let from = locked(change, target.lock, &id, target.absent).await?;
    if let Some((name, column, word)) = machine
        && let Some(to) = sets.get(column)
        && !may_move(ctx, name, &from, to)?
    {
        return Err(refused(format!("Illegal {word} transition {from} → {to}")));
    }
    sets.write(change, target.table, &id).await?;
    Ok(id)
}

pub(crate) async fn answer<T>(mut change: Change, sql: &'static str, id: &str) -> Result<Written, Stop>
where
    T: for<'r> sqlx::FromRow<'r, sqlx::postgres::PgRow> + serde::Serialize + Send + Unpin,
{
    let row: T = stored(&mut change, sql, id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

macro_rules! changes {
    ($name:ident, $handler:ident, $target:ident, $machine:expr, $response:ty, $select:ident,
     |$fields:ident, $sets:ident| $body:block) => {
        pub struct $name(Sets);

        impl Input for $name {
            fn read(_: &Ctx, $fields: &Fields) -> Result<Self, Stop> {
                let mut $sets = Sets::default();
                $body
                Ok(Self($sets))
            }
        }

        async fn $handler(ctx: Ctx, user: Principal, new: $name, mut change: Change) -> Result<Written, Stop> {
            let id = apply(&ctx, &user, &mut change, $target, $machine, new.0).await?;
            answer::<$response>(change, $select, &id).await
        }
    };
}

fn text(value: &Value) -> Option<String> {
    stripped(0, usize::MAX)(value)
}

fn name(value: &Value) -> Option<String> {
    stripped(0, 255)(value)
}

fn at(value: &Value) -> Option<String> {
    moment(value).map(|moment| moment.stored())
}

fn pattern(allowed: &'static str) -> impl Fn(&Value) -> Option<String> {
    move |value| one_of(&allowed.split('|').collect::<Vec<_>>())(value)
}

changes!(
    PhaseChange,
    update_phase,
    A_PHASE,
    Some(("phase", "pulled_status", "phase")),
    PhasePlanResponse,
    PHASE,
    |fields, sets| {
        sets.value(fields, "name", name, "")?;
        sets.nullable(fields, "planned_start", date, "::text::date")?;
        sets.nullable(fields, "planned_finish", date, "::text::date")?;
        sets.nullable(fields, "milestone_target_id", id, "")?;
        sets.value(fields, "pulled_status", pattern("in_planning|pulled|active|completed"), "")?;
        sets.nullable(fields, "pull_session_at", at, "::text::timestamptz")?;
        sets.nullable(fields, "facilitator_id", id, "")?;
        sets.value(fields, "notes", text, "")?;
    }
);

changes!(
    LookAheadChange,
    update_look_ahead,
    A_LOOK_AHEAD,
    Some(("look_ahead", "status", "look-ahead")),
    LookAheadResponse,
    LOOK_AHEAD,
    |fields, sets| {
        sets.value(fields, "period_start", date, "::text::date")?;
        sets.value(fields, "period_end", date, "::text::date")?;
        sets.value(fields, "window_weeks", whole(1, 24), "::text::int")?;
        sets.nullable(fields, "generated_at", at, "::text::timestamptz")?;
        sets.value(fields, "status", pattern("draft|reviewed|published"), "")?;
    }
);

changes!(
    ConstraintChange,
    update_constraint,
    A_CONSTRAINT,
    Some(("constraint", "status", "constraint")),
    ConstraintResponse,
    CONSTRAINT,
    |fields, sets| {
        sets.nullable(fields, "look_ahead_id", id, "")?;
        sets.value(
            fields,
            "constraint_type",
            pattern("info|material|labor|equipment|permit|predecessor|weather|other"),
            "",
        )?;
        sets.value(fields, "description", text, "")?;
        sets.nullable(fields, "owner_user_id", id, "")?;
        sets.nullable(fields, "target_clear_date", date, "::text::date")?;
        sets.nullable(fields, "cleared_at", at, "::text::timestamptz")?;
        sets.nullable(fields, "cleared_by", id, "")?;
        sets.value(fields, "status", pattern("open|in_progress|cleared|escalated|cannot_clear"), "")?;
        sets.nullable(fields, "linked_type", pattern("rfi|submittal|purchase_order|goods_receipt"), "")?;
        sets.nullable(fields, "linked_id", id, "")?;
    }
);

changes!(
    WeekChange,
    update_week,
    A_WEEK,
    Some(("weekly", "status", "weekly-plan")),
    WeeklyWorkPlanResponse,
    WEEK,
    |fields, sets| {
        sets.value(fields, "week_start_date", date, "::text::date")?;
        sets.value(fields, "week_end_date", date, "::text::date")?;
        sets.nullable(fields, "facilitator_id", id, "")?;
        sets.value(fields, "status", pattern("draft|committed|in_progress|closed"), "")?;
        sets.value(fields, "notes", text, "")?;
    }
);

changes!(
    CommitmentChange,
    update_commitment,
    A_COMMITMENT,
    Some(("commitment", "status", "commitment")),
    CommitmentResponse,
    COMMITMENT,
    |fields, sets| {
        sets.value(fields, "worker_or_crew", text, "")?;
        sets.value(fields, "promised_qty", decimal(15, 3), "::text::numeric")?;
        sets.value(fields, "unit", text, "")?;
        sets.nullable(fields, "planned_start", date, "::text::date")?;
        sets.nullable(fields, "planned_finish", date, "::text::date")?;
        sets.value(fields, "status", pattern("planned|committed|in_progress|completed|at_risk|missed"), "")?;
        sets.nullable(fields, "actual_qty", decimal(15, 3), "::text::numeric")?;
        sets.nullable(fields, "completed_at", at, "::text::timestamptz")?;
        sets.nullable(fields, "subcontractor_id", id, "")?;
        sets.nullable(fields, "target_progress_pct", percent, "::text::numeric")?;
    }
);

changes!(ReasonChange, update_reason, A_REASON, None, RNCResponse, RNC, |fields, sets| {
    sets.value(
        fields,
        "category",
        pattern("manpower|material|equipment|info|weather|predecessor|changes|quality|other"),
        "",
    )?;
    sets.value(fields, "description", text, "")?;
    sets.value(fields, "root_cause_notes", text, "")?;
});

pub struct BaselineChange(Sets);

impl Input for BaselineChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.value(fields, "name", name, "")?;
        sets.value(fields, "notes", text, "")?;
        sets.value(fields, "status", pattern("active|superseded|archived"), "")?;
        Ok(Self(sets))
    }
}

async fn update_baseline(ctx: Ctx, user: Principal, new: BaselineChange, mut change: Change) -> Result<Written, Stop> {
    let machine = Some(("baseline", "status", "baseline"));
    let id = apply(&ctx, &user, &mut change, A_BASELINE, machine, new.0).await?;
    let reply = Reply::json(&takt::baseline_of(change.db(), &id).await?)?;
    Ok(done(change, reply))
}

pub struct CalendarChange(Sets);

impl Input for CalendarChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.value(fields, "name", name, "")?;
        let days = |value: &Value| list(0, usize::MAX, whole(0, 6))(value).map(|days| dumps(&json!(days)));
        sets.value(fields, "work_days", days, "::text::json")?;
        sets.value(fields, "work_hours_per_day", decimal(5, 2), "::text::numeric")?;
        let holidays = |value: &Value| list(0, usize::MAX, holiday)(value).map(|days| dumps(&json!(days)));
        sets.value(fields, "holidays", holidays, "::text::json")?;
        let special = |value: &Value| shifts(value).map(|shifts| dumps(&Value::Object(shifts)));
        sets.value(fields, "special_shifts", special, "::text::json")?;
        sets.value(fields, "is_default", flag, "::text::boolean")?;
        Ok(Self(sets))
    }
}

/// A calendar that is the default after the change is the only one, whatever was sent.
async fn update_calendar(ctx: Ctx, user: Principal, new: CalendarChange, mut change: Change) -> Result<Written, Stop> {
    let id = apply(&ctx, &user, &mut change, A_CALENDAR, None, new.0).await?;
    let row: records::Row = stored(&mut change, CALENDAR, &id).await?;
    sqlx::query(
        "UPDATE oe_schedule_advanced_calendar o SET is_default = false, updated_at = clock_timestamp() \
         FROM oe_schedule_advanced_calendar k \
         WHERE k.id = $1 AND k.is_default AND o.project_id = k.project_id AND o.is_default AND o.id <> k.id",
    )
    .bind(&id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&Calendar::new(row)?)?;
    Ok(done(change, reply))
}

pub struct TaktPatch(Sets);

impl Input for TaktPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.value(fields, "name", name, "")?;
        sets.value(fields, "description", text, "")?;
        sets.value(fields, "target_cycle_days", whole(1, 365), "::text::int")?;
        sets.value(fields, "takt_rhythm_tolerance_days", whole(0, 60), "::text::int")?;
        sets.value(fields, "status", pattern("draft|active|completed|archived"), "")?;
        Ok(Self(sets))
    }
}

async fn update_takt(ctx: Ctx, user: Principal, new: TaktPatch, mut change: Change) -> Result<Written, Stop> {
    let id = apply(&ctx, &user, &mut change, A_TAKT, None, new.0).await?;
    let reply = Reply::json(&takt::schedule_of(change.db(), &id).await?)?;
    Ok(done(change, reply))
}

pub struct TradeChange(Sets);

impl Input for TradeChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.value(fields, "name", name, "")?;
        sets.value(fields, "activity_code", stripped(0, 50), "")?;
        sets.value(fields, "sequence_order", whole(1, i64::from(i32::MAX)), "::text::int")?;
        sets.value(fields, "planned_cycle_duration_days", whole(1, 365), "::text::int")?;
        sets.value(fields, "crew_size", whole(1, 10_000), "::text::int")?;
        let codes = |value: &Value| list(0, usize::MAX, text)(value).map(|codes| dumps(&json!(codes)));
        sets.value(fields, "crew_skill_codes", codes, "::text::json")?;
        sets.value(fields, "buffer_days_before", whole(0, 365), "::text::int")?;
        sets.nullable(fields, "actual_cycle_duration_days", decimal(6, 2), "::text::numeric")?;
        sets.value(fields, "status", pattern("planned|in_progress|completed"), "")?;
        Ok(Self(sets))
    }
}

async fn update_trade(ctx: Ctx, user: Principal, new: TradeChange, mut change: Change) -> Result<Written, Stop> {
    let takt = ctx.id("takt_id")?;
    let id = ctx.id("activity_id")?;
    opened(&ctx, &user, &mut change, TAKT_OF, takt, "TaktSchedule not found").await?;
    let of: String = locked(
        &mut change,
        "SELECT takt_schedule_id FROM oe_schedule_advanced_takt_activity WHERE id = $1 FOR NO KEY UPDATE",
        id,
        "TaktActivity not found",
    )
    .await?;
    if of != takt {
        return Err(missing("TaktActivity not found"));
    }
    new.0.write(&mut change, "oe_schedule_advanced_takt_activity", id).await?;
    let reply = Reply::json(&takt::trade_of(change.db(), id).await?)?;
    Ok(done(change, reply))
}

/// Move the record in the path to `to`, if its machine lets it.
#[allow(clippy::too_many_arguments)]
async fn moved(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    target: Target,
    machine: &str,
    to: &'static str,
    stamped: bool,
    refusal: &str,
) -> Result<String, Stop> {
    let id = ctx.id(target.param)?.to_owned();
    opened(ctx, user, change, target.of_project, &id, target.absent).await?;
    let from = locked(change, target.lock, &id, target.absent).await?;
    if !may_move(ctx, machine, &from, to)? {
        return Err(refused(format!("{refusal} {from}")));
    }
    let mut update = Update::new(target.table);
    update.put("status", to, "");
    if stamped {
        update.put("generated_at", change.now().await?, "::text::timestamptz");
    }
    update.run(&id, change.db()).await?;
    Ok(id)
}

async fn publish_look_ahead(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let refusal = "Look-ahead cannot be published from state";
    let id = moved(&ctx, &user, &mut change, A_LOOK_AHEAD, "look_ahead", "published", true, refusal).await?;
    answer::<LookAheadResponse>(change, LOOK_AHEAD, &id).await
}

async fn escalate_constraint(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let refusal = "Constraint cannot be escalated from";
    let id = moved(&ctx, &user, &mut change, A_CONSTRAINT, "constraint", "escalated", false, refusal).await?;
    answer::<ConstraintResponse>(change, CONSTRAINT, &id).await
}

async fn cannot_clear_constraint(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let refusal = "Constraint cannot transition to cannot_clear from";
    let id = moved(&ctx, &user, &mut change, A_CONSTRAINT, "constraint", "cannot_clear", false, refusal).await?;
    answer::<ConstraintResponse>(change, CONSTRAINT, &id).await
}

async fn complete_phase(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("phase_id")?.to_owned();
    opened(&ctx, &user, &mut change, PHASE_OF, &id, A_PHASE.absent).await?;
    let from = locked(&mut change, A_PHASE.lock, &id, A_PHASE.absent).await?;
    if !may_move(&ctx, "phase", &from, "completed")? {
        return Err(refused(format!("Phase cannot transition to completed from {from}")));
    }
    let mut update = Update::new(A_PHASE.table);
    update.put("pulled_status", "completed", "");
    update.run(&id, change.db()).await?;
    let row: PhasePlanResponse = stored(&mut change, PHASE, &id).await?;
    let reply = Reply::json(&row)?;
    let row = Activity {
        entity_type: "phase_plan",
        entity_id: id,
        action: "status_changed",
        module: Some("schedule_advanced"),
        metadata: serde_json::Map::new(),
    };
    let before = json!({"pulled_status": from.clone()});
    // Python names a parent but has no id for it: a phase carries no project.
    // Python writes this entry without an actor.
    let history = History::Full(Box::new(Entry {
        row,
        from: Some(from),
        to: Some("completed".to_owned()),
        reason: Some("Phase completed".to_owned()),
        parent: Some(("project", String::new())),
        before: Some(before),
        after: Some(json!({"pulled_status": "completed"})),
        actor: Some(String::new()),
    }));
    Ok(change.done(reply, history, Events::Silent("and completing a phase publishes no event")))
}

/// A week that is committed already is answered as it is.
async fn commit_week(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("wp_id")?;
    opened(&ctx, &user, &mut change, WEEK_OF, id, A_WEEK.absent).await?;
    if locked(&mut change, A_WEEK.lock, id, A_WEEK.absent).await? != "committed" {
        let refusal = "Weekly plan cannot be committed from";
        moved(&ctx, &user, &mut change, A_WEEK, "weekly", "committed", true, refusal).await?;
    }
    answer::<WeeklyWorkPlanResponse>(change, WEEK, id).await
}

pub(crate) fn declare(module: Module) -> Module {
    let of_record = "the handler checks the project of the record";
    let change = Access::NoProject { permission: Some("schedule_advanced.update"), reason: of_record };
    let commit = Access::NoProject { permission: Some("schedule_advanced.commit"), reason: of_record };
    module
        .write_body(
            "update_phase_plan",
            Method::PATCH,
            "/api/v1/schedule-advanced/phase-plans/{phase_id}",
            change,
            State::On,
            update_phase,
        )
        .write(
            "complete_phase",
            Method::POST,
            "/api/v1/schedule-advanced/phase-plans/{phase_id}/complete",
            change,
            State::On,
            complete_phase,
        )
        .write_body(
            "update_look_ahead",
            Method::PATCH,
            "/api/v1/schedule-advanced/look-aheads/{la_id}",
            change,
            State::On,
            update_look_ahead,
        )
        .write(
            "publish_look_ahead",
            Method::POST,
            "/api/v1/schedule-advanced/look-aheads/{la_id}/publish",
            change,
            State::On,
            publish_look_ahead,
        )
        .write_body(
            "update_constraint",
            Method::PATCH,
            "/api/v1/schedule-advanced/constraints/{cid}",
            change,
            State::On,
            update_constraint,
        )
        .write(
            "escalate_constraint_endpoint",
            Method::POST,
            "/api/v1/schedule-advanced/constraints/{cid}/escalate",
            change,
            State::On,
            escalate_constraint,
        )
        .write(
            "cannot_clear_constraint_endpoint",
            Method::POST,
            "/api/v1/schedule-advanced/constraints/{cid}/cannot-clear",
            change,
            State::On,
            cannot_clear_constraint,
        )
        .write_body(
            "update_weekly_work_plan",
            Method::PATCH,
            "/api/v1/schedule-advanced/weekly-work-plans/{wp_id}",
            change,
            State::On,
            update_week,
        )
        .write(
            "commit_weekly_plan_endpoint",
            Method::POST,
            "/api/v1/schedule-advanced/weekly-work-plans/{wp_id}/commit",
            commit,
            State::On,
            commit_week,
        )
        .write_body(
            "update_commitment",
            Method::PATCH,
            "/api/v1/schedule-advanced/commitments/{cid}",
            change,
            State::On,
            update_commitment,
        )
        .write_body(
            "update_rnc",
            Method::PATCH,
            "/api/v1/schedule-advanced/rncs/{rid}",
            change,
            State::On,
            update_reason,
        )
        .write_body(
            "update_baseline",
            Method::PATCH,
            "/api/v1/schedule-advanced/baselines/{bid}",
            change,
            State::On,
            update_baseline,
        )
        .write_body(
            "update_calendar",
            Method::PATCH,
            "/api/v1/schedule-advanced/calendars/{cid}",
            change,
            State::On,
            update_calendar,
        )
        .write_body(
            "update_takt_schedule",
            Method::PATCH,
            "/api/v1/schedule-advanced/takt-schedules/{takt_id}",
            change,
            State::On,
            update_takt,
        )
        .write_body(
            "update_takt_activity",
            Method::PATCH,
            "/api/v1/schedule-advanced/takt-schedules/{takt_id}/activities/{activity_id}",
            change,
            State::On,
            update_trade,
        )
}
