//! Changes of lean planning that Python announces on its event bus. Here the event goes to the outbox
//! in the transaction of the change.

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Event, Events, Fields, History, Input, Principal, Refusal, Reply, Stop, Update, Written,
    body::{decimal, id, list, one_of, stripped},
    json::dumps,
    new_id,
    num::Num,
    stored::failed,
};
use serde_json::{Map, Value, json};

use crate::{
    COMMITMENT, CONSTRAINT, PHASE, WEEK,
    generated::{CommitmentResponse, ConstraintResponse, PhasePlanResponse, WeeklyWorkPlanResponse},
    patch::{A_COMMITMENT, A_CONSTRAINT, A_PHASE, A_WEEK, Target, answer, locked, may_move, refused},
    takt,
    write::{MASTER_OF, WEEK_OF, opened, shifts, stored},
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
    let history = History::Moved {
        row: Activity {
            entity_type: "weekly_work_plan",
            entity_id: id.clone(),
            action: "status_changed",
            module: Some("schedule_advanced"),
            metadata,
        },
        from: from.clone(),
        to: "closed".to_owned(),
    }
    .because("Weekly work plan closed")
    .between(Some(json!({"status": from})), Some(json!({"status": "closed", "ppc_percent": ppc})));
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
    let reply = Reply::json(&row)?.created();
    Ok(announced(change, reply, "schedule_advanced.baseline.captured", format!("baseline:{id}"), data))
}
