//! Changes of lean planning that Python announces on its event bus. Here the event goes to the outbox
//! in the transaction of the change.

use oe_core::{
    Activity, Change, Ctx, Entry, Event, Events, Fields, History, Input, Principal, Reply, Stop, Update, Written,
    body::{decimal, id, list, one_of, stripped},
    json::dumps,
    new_id,
    num::Num,
    stored::failed,
};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::{
    COMMITMENT, CONSTRAINT, PHASE, WEEK,
    generated::{CommitmentResponse, ConstraintResponse, PhasePlanResponse, WeeklyWorkPlanResponse},
    patch::{A_COMMITMENT, A_CONSTRAINT, A_PHASE, A_WEEK, Target, answer, locked, may_move, refused},
    takt,
    write::{MASTER_OF, TAKT_OF, WEEK_OF, opened, shifts, stored},
};

const REASON: [&str; 9] =
    ["manpower", "material", "equipment", "info", "weather", "predecessor", "changes", "quality", "other"];

fn announced(change: Change, reply: Reply, name: &'static str, object: String, data: Value) -> Written {
    let event = Event { name, source_module: "schedule_advanced", object, data };
    change.done(reply, History::Silent("lean planning keeps no history of this"), Events::Send(vec![event]))
}

/// Lock the record of the path for a user of its project. Returns its id and state.
async fn taken(ctx: &Ctx, user: &Principal, change: &mut Change, target: &Target) -> Result<(String, String), Stop> {
    let id = ctx.id(target.param)?.to_owned();
    opened(ctx, user, change, target.of_project, &id, target.absent).await?;
    let from = locked(change, target.lock, &id, target.absent).await?;
    Ok((id, from))
}

async fn project_of_week(change: &mut Change, week: &str) -> Result<Option<String>, Stop> {
    sqlx::query_scalar(WEEK_OF).bind(week).fetch_optional(change.db()).await.map_err(failed)
}

/// The week, the activity, the trade and the crew of a promise, for its events.
async fn promise(change: &mut Change, id: &str) -> Result<(String, String, Option<String>, Option<String>), Stop> {
    sqlx::query_as(
        "SELECT week_plan_id, task_ref, subcontractor_id, worker_or_crew \
         FROM oe_schedule_advanced_commitment WHERE id = $1",
    )
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)
}

pub(crate) async fn pull_phase(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, from) = taken(&ctx, &user, &mut change, &A_PHASE).await?;
    if from == "pulled" {
        return answer::<PhasePlanResponse>(change, PHASE, &id).await;
    }
    if !may_move(&ctx, "phase", &from, "pulled")? {
        return Err(refused(format!("Phase cannot be pulled from state {from}")));
    }
    let mut update = Update::new(A_PHASE.table);
    update.put("pulled_status", "pulled", "");
    update.put("pull_session_at", change.now().await?, "::text::timestamptz");
    update.run(&id, change.db()).await?;
    let master: String =
        sqlx::query_scalar("SELECT master_schedule_id FROM oe_schedule_advanced_phase_plan WHERE id = $1")
            .bind(&id)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    let row: PhasePlanResponse = stored(&mut change, PHASE, &id).await?;
    let data = json!({"phase_id": id, "master_schedule_id": master, "user_id": user.id});
    let reply = Reply::json(&row)?;
    Ok(announced(change, reply, "schedule_advanced.phase.pulled", format!("phase_plan:{id}"), data))
}

pub(crate) async fn clear_constraint(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, from) = taken(&ctx, &user, &mut change, &A_CONSTRAINT).await?;
    if from == "cleared" {
        return answer::<ConstraintResponse>(change, CONSTRAINT, &id).await;
    }
    if !may_move(&ctx, "constraint", &from, "cleared")? {
        return Err(refused(format!("Constraint cannot be cleared from state {from}")));
    }
    let mut update = Update::new(A_CONSTRAINT.table);
    update.put("status", "cleared", "");
    update.put("cleared_at", change.now().await?, "::text::timestamptz");
    update.put("cleared_by", user.id.clone(), "");
    update.run(&id, change.db()).await?;
    let (task, description, kind): (String, String, String) = sqlx::query_as(
        "SELECT task_ref, description, constraint_type FROM oe_schedule_advanced_constraint WHERE id = $1",
    )
    .bind(&id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let project: Option<String> =
        sqlx::query_scalar(A_CONSTRAINT.of_project).bind(&id).fetch_optional(change.db()).await.map_err(failed)?;
    let row: ConstraintResponse = stored(&mut change, CONSTRAINT, &id).await?;
    let data = json!({
        "constraint_id": id, "task_ref": task, "project_id": project, "description": description,
        "constraint_type": kind, "user_id": user.id,
    });
    let reply = Reply::json(&row)?;
    Ok(announced(change, reply, "schedule_advanced.constraint.cleared", format!("constraint:{id}"), data))
}

pub(crate) async fn commit_commitment(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, from) = taken(&ctx, &user, &mut change, &A_COMMITMENT).await?;
    if from == "committed" {
        return answer::<CommitmentResponse>(change, COMMITMENT, &id).await;
    }
    if !may_move(&ctx, "commitment", &from, "committed")? {
        return Err(refused(format!("Commitment cannot transition to committed from {from}")));
    }
    let (week, task, ..) = promise(&mut change, &id).await?;
    // The states that `OPEN_CONSTRAINT_STATES` of Python lists.
    let held: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_schedule_advanced_constraint \
         WHERE task_ref = $1 AND status IN ('open', 'in_progress', 'escalated', 'cannot_clear'))",
    )
    .bind(&task)
    .fetch_one(change.db())
    .await?;
    if held {
        return Err(Stop::Forward("a task with open constraints"));
    }
    let mut update = Update::new(A_COMMITMENT.table);
    update.put("status", "committed", "");
    update.put("made_at", change.now().await?, "::text::timestamptz");
    update.put("made_by_user_id", user.id.clone(), "");
    update.run(&id, change.db()).await?;
    let row: CommitmentResponse = stored(&mut change, COMMITMENT, &id).await?;
    let data = json!({"commitment_id": id, "week_plan_id": week, "task_ref": task, "user_id": user.id});
    let reply = Reply::json(&row)?;
    Ok(announced(change, reply, "schedule_advanced.commitment.made", format!("commitment:{id}"), data))
}

pub struct Done(Option<String>);

impl Input for Done {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Python takes a text that is no number for no quantity; such a text is left to it.
        let quantity = |value: &Value| value.as_str().and_then(|_| decimal(15, 3)(value)).map(|n| n.to_string());
        Ok(Self(fields.get("actual_qty", quantity)?.optional()))
    }
}

pub(crate) async fn complete_commitment(
    ctx: Ctx,
    user: Principal,
    new: Done,
    mut change: Change,
) -> Result<Written, Stop> {
    let (id, from) = taken(&ctx, &user, &mut change, &A_COMMITMENT).await?;
    if !may_move(&ctx, "commitment", &from, "completed")? {
        return Err(refused(format!("Commitment cannot be completed from {from}")));
    }
    let target: bool =
        sqlx::query_scalar("SELECT target_progress_pct IS NOT NULL FROM oe_schedule_advanced_commitment WHERE id = $1")
            .bind(&id)
            .fetch_one(change.db())
            .await?;
    if target {
        return Err(Stop::Forward("progress of the schedule activity"));
    }
    let mut update = Update::new(A_COMMITMENT.table);
    update.put("status", "completed", "");
    update.put("completed_at", change.now().await?, "::text::timestamptz");
    update.put("actual_qty", new.0, "::text::numeric");
    update.run(&id, change.db()).await?;
    let (week, task, trade, crew) = promise(&mut change, &id).await?;
    let project = project_of_week(&mut change, &week).await?;
    let row: CommitmentResponse = stored(&mut change, COMMITMENT, &id).await?;
    let data = json!({
        "commitment_id": id, "week_plan_id": week, "task_ref": task, "project_id": project,
        "subcontractor_id": trade, "worker_or_crew": crew, "schedule_progress_updated": false,
    });
    let reply = Reply::json(&row)?;
    Ok(announced(change, reply, "schedule_advanced.commitment.completed", format!("commitment:{id}"), data))
}

/// A moment that was sent: Python keeps the zone it came in, so such a body is left to it.
fn unread(_: &Value) -> Option<()> {
    None
}

pub struct Missed {
    category: String,
    description: String,
    root_cause: String,
}

impl Input for Missed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Python checks the id and then takes the one of the path.
        fields.get("commitment_id", id)?.required()?;
        fields.get("recorded_at", unread)?;
        Ok(Self {
            category: fields.get("category", one_of(&REASON))?.required()?,
            description: fields.get("description", stripped(0, usize::MAX))?.or(String::new())?,
            root_cause: fields.get("root_cause_notes", stripped(0, usize::MAX))?.or(String::new())?,
        })
    }
}

pub(crate) async fn miss_commitment(
    ctx: Ctx,
    user: Principal,
    new: Missed,
    mut change: Change,
) -> Result<Written, Stop> {
    let (id, from) = taken(&ctx, &user, &mut change, &A_COMMITMENT).await?;
    if from == "missed" {
        let recorded: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_schedule_advanced_rnc WHERE commitment_id = $1)")
                .bind(&id)
                .fetch_one(change.db())
                .await?;
        if recorded {
            return answer::<CommitmentResponse>(change, COMMITMENT, &id).await;
        }
    }
    if !may_move(&ctx, "commitment", &from, "missed")? {
        return Err(refused(format!("Commitment cannot be marked missed from {from}")));
    }
    let mut update = Update::new(A_COMMITMENT.table);
    update.put("status", "missed", "");
    update.run(&id, change.db()).await?;
    sqlx::query(
        "INSERT INTO oe_schedule_advanced_rnc (id, created_at, updated_at, commitment_id, category, description, \
         recorded_at, recorded_by, root_cause_notes) \
         SELECT $1, now, now, $2, $3, $4, now, $5, $6 FROM clock_timestamp() now",
    )
    .bind(new_id())
    .bind(&id)
    .bind(&new.category)
    .bind(&new.description)
    .bind(&user.id)
    .bind(&new.root_cause)
    .execute(change.db())
    .await?;
    let (week, task, trade, crew) = promise(&mut change, &id).await?;
    let project = project_of_week(&mut change, &week).await?;
    let row: CommitmentResponse = stored(&mut change, COMMITMENT, &id).await?;
    let data = json!({
        "commitment_id": id, "week_plan_id": week, "task_ref": task, "project_id": project,
        "subcontractor_id": trade, "worker_or_crew": crew, "category": new.category,
        "description": new.description,
    });
    let reply = Reply::json(&row)?;
    Ok(announced(change, reply, "schedule_advanced.commitment.missed", format!("commitment:{id}"), data))
}

/// Kept promises of those made, in percent with two places, as `compute_ppc` of Python.
fn ppc_of(promises: &[(String, String, String)]) -> Result<String, Stop> {
    let count = |states: &[&str]| promises.iter().filter(|(_, _, status)| states.contains(&status.as_str())).count();
    let made = count(&["committed", "in_progress", "completed", "missed", "at_risk"]);
    if made == 0 {
        return Ok("0".to_owned());
    }
    let share = Num::new(count(&["completed"]) as u128, 0).over(Num::new(made as u128, 0))?;
    Ok(share.times(Num::HUNDRED)?.round_even(2)?.to_string())
}

pub(crate) async fn close_week(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, from) = taken(&ctx, &user, &mut change, &A_WEEK).await?;
    if from == "closed" {
        return answer::<WeeklyWorkPlanResponse>(change, WEEK, &id).await;
    }
    if !may_move(&ctx, "weekly", &from, "closed")? {
        return Err(refused(format!("Weekly plan cannot be closed from {from}")));
    }
    let promises: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT id, task_ref, status FROM oe_schedule_advanced_commitment WHERE week_plan_id = $1 \
         ORDER BY created_at",
    )
    .bind(&id)
    .fetch_all(change.db())
    .await?;
    let ppc = ppc_of(&promises)?;
    let mut update = Update::new(A_WEEK.table);
    update.put("status", "closed", "");
    update.put("ppc_percent", ppc.clone(), "::text::numeric");
    update.run(&id, change.db()).await?;
    let (master, start): (String, String) = sqlx::query_as(
        "SELECT master_schedule_id, week_start_date::text FROM oe_schedule_advanced_weekly_plan WHERE id = $1",
    )
    .bind(&id)
    .fetch_one(change.db())
    .await?;
    let project = project_of_week(&mut change, &id).await?;
    let missed: Vec<Value> = promises
        .iter()
        .filter(|(_, _, status)| status == "missed")
        .map(|(key, task, status)| json!({"commitment_id": key, "task_ref": task, "status": status}))
        .collect();
    let mut metadata = Map::new();
    metadata.insert("ppc_percent".to_owned(), json!(ppc));
    metadata.insert("missed_count".to_owned(), json!(missed.len()));
    // Python writes this entry without an actor.
    let history = History::Full(Box::new(Entry {
        row: Activity {
            entity_type: "weekly_work_plan",
            entity_id: id.clone(),
            action: "status_changed",
            module: Some("schedule_advanced"),
            metadata,
        },
        from: Some(from.clone()),
        to: Some("closed".to_owned()),
        reason: Some("Weekly work plan closed".to_owned()),
        parent: None,
        before: Some(json!({"status": from})),
        after: Some(json!({"status": "closed", "ppc_percent": ppc})),
        actor: Some(String::new()),
    }));
    let row: WeeklyWorkPlanResponse = stored(&mut change, WEEK, &id).await?;
    let data = json!({
        "project_id": project, "week_start_date": start, "commitment_count": promises.len(), "week_plan_id": id,
        "master_schedule_id": master, "ppc_percent": ppc, "missed_commitments": missed,
    });
    let event = Event {
        name: "schedule_advanced.weekly_plan.closed",
        source_module: "schedule_advanced",
        object: format!("weekly_plan:{id}"),
        data,
    };
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, history, Events::Send(vec![event])))
}

pub struct Capture {
    master: String,
    name: String,
    snapshot: String,
}

impl Input for Capture {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.get("notes", stripped(0, usize::MAX))?;
        fields.get("status", one_of(&["active", "superseded", "archived"]))?;
        let taken = |value: &Value| match value {
            // Python stores nothing as an empty list, whichever way it was sent.
            Value::Object(rows) if rows.is_empty() => Some("[]".to_owned()),
            Value::Object(_) => shifts(value).map(|rows| dumps(&Value::Object(rows))),
            _ => list(0, usize::MAX, shifts)(value).map(|rows| dumps(&json!(rows))),
        };
        Ok(Self {
            master: fields.get("master_schedule_id", id)?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            snapshot: fields.get("snapshot", taken)?.or("[]".to_owned())?,
        })
    }
}

pub(crate) async fn capture_baseline(
    ctx: Ctx,
    user: Principal,
    new: Capture,
    mut change: Change,
) -> Result<Written, Stop> {
    opened(&ctx, &user, &mut change, MASTER_OF, &new.master, "MasterSchedule not found").await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_schedule_advanced_baseline (id, created_at, updated_at, master_schedule_id, name, \
         captured_at, captured_by, snapshot, status) \
         SELECT $1, now, now, $2, $3, now, $4, $5::text::json, 'active' FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&new.master)
    .bind(&new.name)
    .bind(&user.id)
    .bind(&new.snapshot)
    .execute(change.db())
    .await?;
    let row = takt::baseline_of(change.db(), &id).await?;
    let data = json!({
        "baseline_id": id, "master_schedule_id": new.master, "name": new.name, "user_id": user.id,
    });
    let sent: Value = serde_json::from_str(&new.snapshot).map_err(|_| Stop::Forward("a snapshot of another shape"))?;
    let reply = Reply::json(&row)?.ordered_as(&sent)?.created();
    Ok(announced(change, reply, "schedule_advanced.baseline.captured", format!("baseline:{id}"), data))
}

#[derive(sqlx::FromRow)]
struct Trade {
    id: String,
    name: String,
    sequence_order: i32,
    days: i32,
    buffer: i32,
    crew: i32,
    actual: Option<f64>,
}

#[derive(Serialize)]
struct Bar<'a> {
    activity_id: &'a str,
    location_id: &'a str,
    activity_name: &'a str,
    location_name: &'a str,
    sequence_order: i32,
    start_day: i64,
    end_day: i64,
    crew_size: i32,
    is_critical: bool,
    has_rhythm_break: bool,
}

#[derive(Serialize)]
struct Broken<'a> {
    activity_id: &'a str,
    location_id: &'a str,
    activity_name: &'a str,
    location_name: &'a str,
    violation_type: &'static str,
    deviation_days: f64,
    severity: &'static str,
    message: String,
}

#[derive(Serialize)]
struct Balance<'a> {
    takt_schedule_id: &'a str,
    total_makespan_days: i64,
    bars: Vec<Bar<'a>>,
    violations: Vec<Broken<'a>>,
    critical_path: Vec<&'a str>,
    total_locations: usize,
    total_activities: usize,
    average_cycle_days: f64,
}

/// `round(value, 2)` of Python.
fn cents(value: f64) -> f64 {
    format!("{value:.2}").parse().unwrap_or(value)
}

/// `str(value)` of a Python float of a few digits.
fn spelled(value: f64) -> String {
    if value.fract() == 0.0 { format!("{value:.1}") } else { value.to_string() }
}

/// The line of balance, as `compute_line_of_balance_geometry` of Python. The `GET` routes announce it
/// too, and a read has no outbox, so Python keeps those.
pub(crate) async fn line_of_balance(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("takt_id")?.to_owned();
    opened(&ctx, &user, &mut change, TAKT_OF, &id, "TaktSchedule not found").await?;
    let (master, tolerance): (String, i32) = sqlx::query_as(
        "SELECT master_schedule_id, takt_rhythm_tolerance_days FROM oe_schedule_advanced_takt_schedule WHERE id = $1",
    )
    .bind(&id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let locations: Vec<(String, String, i32)> = sqlx::query_as(
        "SELECT id, name, sequence_order FROM oe_schedule_advanced_takt_location WHERE takt_schedule_id = $1 \
         ORDER BY sequence_order, created_at",
    )
    .bind(&id)
    .fetch_all(change.db())
    .await?;
    let mut trades: Vec<Trade> = sqlx::query_as(
        "SELECT id, name, sequence_order, planned_cycle_duration_days AS days, buffer_days_before AS buffer, \
         crew_size AS crew, actual_cycle_duration_days::float8 AS actual \
         FROM oe_schedule_advanced_takt_activity WHERE takt_schedule_id = $1 ORDER BY sequence_order, created_at",
    )
    .bind(&id)
    .fetch_all(change.db())
    .await?;
    trades.sort_by(|a, b| (a.sequence_order, &a.name).cmp(&(b.sequence_order, &b.name)));
    let empty = locations.is_empty() || trades.is_empty();
    let days = |trade: &Trade| i64::from(trade.days.max(1));
    let takt_time = trades.iter().map(|t| days(t) + i64::from(t.buffer.max(0))).max().unwrap_or(0);
    // The first of the longest.
    let longest = trades.iter().rev().max_by_key(|t| days(t)).map(|t| t.id.as_str()).filter(|_| !empty);
    let (mut bars, mut violations) = (Vec::new(), Vec::new());
    let (mut makespan, mut cycle_sum) = (0, 0);
    for (at, (place, place_name, order)) in (0_i64..).zip(&locations) {
        let mut cursor = at * takt_time;
        for trade in &trades {
            let duration = days(trade);
            let start = cursor + i64::from(trade.buffer.max(0));
            let end = start + duration;
            cursor = end;
            cycle_sum += duration;
            let deviation = trade.actual.map_or(0.0, |actual| (actual - duration as f64).abs());
            let broken = deviation > f64::from(tolerance);
            if broken {
                let off = cents(deviation);
                violations.push(Broken {
                    activity_id: &trade.id,
                    location_id: place,
                    activity_name: &trade.name,
                    location_name: place_name,
                    violation_type: "rhythm_break",
                    deviation_days: off,
                    severity: if deviation > 2.0 * f64::from(tolerance) { "error" } else { "warning" },
                    message: format!(
                        "{} at {place_name}: observed cycle deviates {}d from the {duration}d plan \
                         (tolerance {tolerance}d).",
                        trade.name,
                        spelled(off)
                    ),
                });
            }
            bars.push(Bar {
                activity_id: &trade.id,
                location_id: place,
                activity_name: &trade.name,
                location_name: place_name,
                sequence_order: *order,
                start_day: start,
                end_day: end,
                crew_size: trade.crew.max(1),
                is_critical: longest == Some(trade.id.as_str()),
                has_rhythm_break: broken,
            });
            makespan = makespan.max(end);
        }
    }
    let average = if bars.is_empty() { 0.0 } else { cents(cycle_sum as f64 / bars.len() as f64) };
    let data = json!({
        "takt_schedule_id": id, "master_schedule_id": master, "makespan_days": makespan,
        "violation_count": violations.len(),
    });
    let reply = Reply::json(&Balance {
        takt_schedule_id: &id,
        total_makespan_days: makespan,
        bars,
        violations,
        critical_path: longest.into_iter().collect(),
        total_locations: locations.len(),
        total_activities: trades.len(),
        average_cycle_days: average,
    })?;
    let object = format!("takt_schedule:{id}");
    Ok(announced(change, reply, "schedule_advanced.takt.cycle_updated", object, data))
}
