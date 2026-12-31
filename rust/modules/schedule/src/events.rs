//! The changes of activities that other modules hear of. A refusal is left to Python, which words it.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Update, Written,
    ask,
    body::{flag, id, one_of},
    json,
    num::sure,
    stored::{Record, Stored, alike, failed, plain},
};
use serde_json::{Value, json};

use crate::{
    activity::{self, ActivityRow, activity, number},
    link_write::{schedule_project, sync_end_date},
    wbs::{self, Place, Row, foreign_digits, plan_move},
};

const ACTIVITIES: &str = "oe_schedule_activity";
const UNRECORDED: History = History::Silent("Python writes no history for this change");

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    module
        .write(
            "delete_activity",
            Method::DELETE,
            "/api/v1/schedule/activities/{activity_id}",
            of("schedule.delete"),
            State::On,
            delete_activity,
        )
        .write(
            "clear_activities",
            Method::DELETE,
            "/api/v1/schedule/schedules/{schedule_id}/activities/",
            of("schedule.delete"),
            State::On,
            clear_activities,
        )
        .write_body(
            "move_activity",
            Method::POST,
            "/api/v1/schedule/activities/{activity_id}/move/",
            of("schedule.update"),
            State::On,
            move_activity,
        )
        .write_body(
            "update_activity_progress",
            Method::PATCH,
            "/api/v1/schedule/activities/{activity_id}/progress/",
            of("schedule.update"),
            State::On,
            update_progress,
        )
}

/// The events of one programme are heard in the order of its changes.
pub(crate) fn event(name: &'static str, schedule: &str, data: Value) -> Event {
    Event { name, source_module: "oe_schedule", object: format!("schedule:{schedule}"), data }
}

/// The programme of the activity in the path, whose project is open to the user, and its project.
/// The programme is locked, so that two changes of one outline do not mix.
pub(crate) async fn opened(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    activity: &str,
) -> Result<(String, String), Stop> {
    let schedule: Option<String> = sqlx::query_scalar("SELECT schedule_id FROM oe_schedule_activity WHERE id = $1")
        .bind(activity)
        .fetch_optional(change.db())
        .await?;
    let schedule = schedule.ok_or(Stop::Forward("no such activity, which Python says"))?;
    let project = schedule_project(ctx, user, change, &schedule).await?;
    lock(change, &schedule).await?;
    // Another request may have removed it while this one waited.
    let there: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_schedule_activity WHERE id = $1")
        .bind(activity)
        .fetch_one(change.db())
        .await?;
    if there == 0 {
        return Err(Stop::Forward("no such activity, which Python says"));
    }
    Ok((schedule, project))
}

pub(crate) async fn lock(change: &mut Change, schedule: &str) -> Result<(), Stop> {
    sqlx::query("SELECT id FROM oe_schedule_schedule WHERE id = $1 FOR UPDATE")
        .bind(schedule)
        .execute(change.db())
        .await?;
    Ok(())
}

/// The activity as the answer shows it.
pub(crate) async fn answer(change: &mut Change, id: &str) -> Result<Reply, Stop> {
    let sql = format!("{}WHERE t.id = $1", activity::SELECT);
    let row: ActivityRow =
        sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&activity(row)?)
}

// ── Removal ──

const SUBTREE: &str = "WITH RECURSIVE tree (id) AS (\
     SELECT id FROM oe_schedule_activity WHERE id = $1 AND schedule_id = $2 \
     UNION SELECT a.id FROM oe_schedule_activity a JOIN tree ON a.parent_id = tree.id WHERE a.schedule_id = $2) \
     SELECT id FROM tree";

async fn delete_activity(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("activity_id")?;
    let cascade = ask::flag(&ctx, "cascade")?.unwrap_or(false);
    let (schedule, _) = opened(&ctx, &user, &mut change, id).await?;
    let doomed: Vec<String> = if cascade {
        sqlx::query_scalar(SUBTREE).bind(id).bind(&schedule).fetch_all(change.db()).await?
    } else {
        // What was under it moves up one level.
        sqlx::query(
            "UPDATE oe_schedule_activity SET updated_at = clock_timestamp(), \
             parent_id = (SELECT parent_id FROM oe_schedule_activity WHERE id = $1) WHERE parent_id = $1",
        )
        .bind(id)
        .execute(change.db())
        .await?;
        vec![id.to_owned()]
    };
    sqlx::query("DELETE FROM oe_schedule_activity WHERE id = ANY($1)").bind(&doomed).execute(change.db()).await?;
    forget(&mut change, &schedule, &doomed).await?;
    sync_end_date(&mut change, &schedule).await?;
    let data = json!({"activity_id": id, "schedule_id": schedule, "removed_count": doomed.len()});
    let mut events = vec![event("schedule.activity.deleted", &schedule, data)];
    if doomed.len() > 1 {
        let data = json!({"schedule_id": schedule, "count": doomed.len(), "root_activity_id": id});
        events.push(event("schedule.activities.cleared", &schedule, data));
    }
    Ok(change.done(Reply::nothing(), UNRECORDED, Events::Send(events)))
}

/// Take the removed activities out of the lists of predecessors that the others carry.
async fn forget(change: &mut Change, schedule: &str, doomed: &[String]) -> Result<(), Stop> {
    let rows: Vec<(String, Stored<Value>)> = sqlx::query_as(
        "SELECT id, dependencies::text FROM oe_schedule_activity \
         WHERE schedule_id = $1 AND dependencies::text NOT IN ('[]', 'null', '{}')",
    )
    .bind(schedule)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    for (id, listed) in rows {
        let links = listed.0.as_array().ok_or(Stop::Forward("links of another shape"))?;
        let goes = |link: &Value| {
            link.get("activity_id").and_then(Value::as_str).is_some_and(|id| doomed.iter().any(|gone| gone == id))
        };
        let kept: Vec<Value> = links.iter().filter(|link| !goes(link)).cloned().collect();
        if kept.len() == links.len() {
            continue;
        }
        let kept = Value::Array(kept);
        if !alike(&kept) {
            return Err(Stop::Forward("a number Python writes another way"));
        }
        let mut update = Update::new(ACTIVITIES);
        update.put("dependencies", json::dumps(&kept), "::text::json");
        update.run(&id, change.db()).await?;
    }
    Ok(())
}

async fn clear_activities(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let schedule = ctx.id("schedule_id")?;
    schedule_project(&ctx, &user, &mut change, schedule).await?;
    lock(&mut change, schedule).await?;
    let status: String = sqlx::query_scalar("SELECT status FROM oe_schedule_schedule WHERE id = $1")
        .bind(schedule)
        .fetch_one(change.db())
        .await?;
    if status != "draft" {
        return Err(Stop::Forward("a programme in use, which Python does not reset"));
    }
    let removed = sqlx::query("DELETE FROM oe_schedule_activity WHERE schedule_id = $1")
        .bind(schedule)
        .execute(change.db())
        .await?
        .rows_affected();
    let data = json!({"schedule_id": schedule, "count": removed});
    let events = vec![event("schedule.activities.cleared", schedule, data)];
    let reply = Reply::json(&json!({"schedule_id": schedule, "deleted": removed}))?;
    Ok(change.done(reply, UNRECORDED, Events::Send(events)))
}

// ── Move ──

struct Destination(Place);

impl Input for Destination {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["target_id", "position", "parent_id", "to_top_level"])?;
        let target = fields.get("target_id", id)?.optional();
        let position = fields.get("position", one_of(&["before", "after"]))?.optional();
        let parent = fields.get("parent_id", id)?.optional();
        let top = fields.get("to_top_level", flag)?.or(false)?;
        Ok(Self(match (target, position, parent, top) {
            (Some(target), Some(position), None, false) => Place::Beside { target, after: position == "after" },
            (None, None, Some(section), false) => Place::Under(section),
            (None, None, None, true) => Place::Top,
            _ => return Err(Stop::Forward("not exactly one destination, which Python refuses")),
        }))
    }
}

async fn move_activity(ctx: Ctx, user: Principal, to: Destination, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("activity_id")?;
    let (schedule, _) = opened(&ctx, &user, &mut change, id).await?;
    let rows: Vec<Row> = sqlx::query_as(wbs::OUTLINE).bind(&schedule).fetch_all(change.db()).await.map_err(failed)?;
    if foreign_digits(&rows) {
        return Err(Stop::Forward("digits of another script"));
    }
    let Some(plan) = plan_move(id, &rows, &to.0)? else {
        let reply = answer(&mut change, id).await?;
        return Ok(change.done(reply, UNRECORDED, Events::Silent("the activity stays where it is")));
    };
    let mut moved: Vec<&str> = plan.orders.keys().chain(plan.codes.keys()).map(String::as_str).collect();
    moved.push(id);
    moved.sort_unstable();
    moved.dedup();
    let orders: Vec<Option<i32>> = moved.iter().map(|id| plan.orders.get(*id).copied()).collect();
    let codes: Vec<Option<&str>> = moved.iter().map(|id| plan.codes.get(*id).map(String::as_str)).collect();
    sqlx::query(
        "UPDATE oe_schedule_activity a SET sort_order = COALESCE(m.at, a.sort_order), \
         wbs_code = COALESCE(m.code, a.wbs_code), \
         parent_id = CASE WHEN a.id = $4 THEN $5 ELSE a.parent_id END, updated_at = clock_timestamp() \
         FROM unnest($1::text[], $2::int4[], $3::text[]) AS m (id, at, code) WHERE a.id = m.id",
    )
    .bind(&moved)
    .bind(&orders)
    .bind(&codes)
    .bind(id)
    .bind(&plan.parent)
    .execute(change.db())
    .await?;
    let data = json!({"activity_id": id, "schedule_id": schedule, "fields": ["parent_id", "sort_order"]});
    let events = vec![event("schedule.activity.updated", &schedule, data)];
    let reply = answer(&mut change, id).await?;
    Ok(change.done(reply, UNRECORDED, Events::Send(events)))
}

// ── Progress ──

struct Progress(f64);

impl Input for Progress {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // A share that Python writes with an exponent is its own.
        let share = |value: &Value| {
            let share = value.as_number()?.as_f64()?;
            ((0.0..=100.0).contains(&share) && !share.is_sign_negative() && plain(share)).then_some(share)
        };
        Ok(Self(fields.get("progress_pct", share)?.required()?))
    }
}

fn status_at(share: f64) -> &'static str {
    if share >= 100.0 {
        "completed"
    } else if share > 0.0 {
        "in_progress"
    } else {
        "not_started"
    }
}

/// `is_completed`, `_str_to_float` included.
pub(crate) fn completed(status: &str, share: &str) -> Result<bool, Stop> {
    Ok(status == "completed" || number(share)? >= 100.0)
}

/// `_assert_predecessors_complete`. The refusal names the open ones, which Python does.
pub(crate) async fn predecessors_done(change: &mut Change, activity: &str) -> Result<(), Stop> {
    let before: Vec<(String, String)> = sqlx::query_as(
        "SELECT a.status, a.progress_pct FROM oe_schedule_activity a WHERE a.id IN \
         (SELECT r.predecessor_id FROM oe_schedule_relationship r WHERE r.successor_id = $1)",
    )
    .bind(activity)
    .fetch_all(change.db())
    .await?;
    for (status, share) in before {
        if !completed(&status, &share)? {
            return Err(Stop::Forward("an open predecessor, which Python names"));
        }
    }
    Ok(())
}

async fn set_progress(change: &mut Change, id: &str, share: f64, status: &'static str) -> Result<(), Stop> {
    let mut update = Update::new(ACTIVITIES);
    update.put("progress_pct", format!("{:?}", sure(share)?), "");
    update.put("status", status, "");
    update.run(id, change.db()).await?;
    Ok(())
}

async fn update_progress(ctx: Ctx, user: Principal, new: Progress, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("activity_id")?;
    let (schedule, project) = opened(&ctx, &user, &mut change, id).await?;
    let (status, share, parent): (String, String, Option<String>) = sqlx::query_as(
        "SELECT status, progress_pct, parent_id FROM oe_schedule_activity WHERE id = $1 FOR NO KEY UPDATE",
    )
    .bind(id)
    .fetch_one(change.db())
    .await?;
    let was_done = completed(&status, &share)?;
    let status = status_at(new.0);
    if status == "completed" && !was_done {
        predecessors_done(&mut change, id).await?;
    }
    set_progress(&mut change, id, new.0, status).await?;
    let data = json!({"activity_id": id, "progress_pct": new.0, "status": status});
    let mut events = vec![event("schedule.activity.progress_updated", &schedule, data)];
    roll_up(&mut change, parent).await?;
    events.extend(milestone(&mut change, id, &project, was_done, &user.id).await?);
    let reply = answer(&mut change, id).await?;
    Ok(change.done(reply, UNRECORDED, Events::Send(events)))
}

/// `_rollup_summary_progress`: every summary above has the mean of its children, weighed by duration.
pub(crate) async fn roll_up(change: &mut Change, mut above: Option<String>) -> Result<(), Stop> {
    for _ in 0..=20 {
        let Some(summary) = above else { return Ok(()) };
        let children: Vec<(String, i32)> =
            sqlx::query_as("SELECT progress_pct, duration_days FROM oe_schedule_activity WHERE parent_id = $1")
                .bind(&summary)
                .fetch_all(change.db())
                .await?;
        if children.is_empty() {
            return Ok(());
        }
        let (mut sum, mut total) = (0.0, 0.0);
        for (share, days) in &children {
            let weight = f64::from((*days).max(1));
            sum += number(share)? * weight;
            total += weight;
        }
        let share: f64 = sum / total;
        set_progress(change, &summary, json::one_decimal(share), status_at(share)).await?;
        above = sqlx::query_scalar("SELECT parent_id FROM oe_schedule_activity WHERE id = $1")
            .bind(&summary)
            .fetch_one(change.db())
            .await?;
    }
    Ok(())
}

const REACHED: &str = "milestone_reached_at";

/// `announce_if_milestone_reached`, after the change: the event that a milestone was reached or is
/// open again. The day it was announced is kept with the activity, so that it is said once.
pub(crate) async fn milestone(
    change: &mut Change,
    id: &str,
    project: &str,
    was_done: bool,
    actor: &str,
) -> Result<Option<Event>, Stop> {
    let (schedule, name, kind, status, share, metadata): (String, String, String, String, String, Stored<Record>) =
        sqlx::query_as(
            "SELECT schedule_id, name, activity_type, status, progress_pct, metadata::text \
             FROM oe_schedule_activity WHERE id = $1",
        )
        .bind(id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let done = completed(&status, &share)?;
    if !["milestone", "start_milestone", "finish_milestone"].contains(&kind.as_str()) || done == was_done {
        return Ok(None);
    }
    let mut metadata = metadata.0;
    let announced = metadata.get(REACHED).filter(|day| json::truthy(day)).cloned();
    let (event_name, reached) = match (done, announced) {
        (true, Some(_)) | (false, None) => return Ok(None),
        (true, None) => {
            let day: String = change.now().await?.chars().take(10).collect();
            metadata.insert(REACHED.to_owned(), json!(day));
            ("schedule.milestone.reached", json!(day))
        }
        (false, Some(day)) => {
            // `del` of a dict keeps the order of the others.
            metadata.shift_remove(REACHED);
            ("schedule.milestone.reopened", day)
        }
    };
    let known = |name: &str| metadata.get(name).filter(|value| json::truthy(value)).cloned().unwrap_or(Value::Null);
    let data = json!({
        "project_id": project,
        "schedule_id": schedule,
        "activity_id": id,
        "activity_name": name,
        "reached_at": reached,
        "actor_id": actor,
        "milestone_event": known("milestone_event"),
        "sales_contract_id": known("sales_contract_id"),
    });
    let metadata = Value::Object(metadata);
    if !alike(&metadata) {
        return Err(Stop::Forward("a number Python writes another way"));
    }
    let mut update = Update::new(ACTIVITIES);
    update.put("metadata", json::dumps(&metadata), "::text::json");
    update.run(id, change.db()).await?;
    Ok(Some(event(event_name, &schedule, data)))
}
