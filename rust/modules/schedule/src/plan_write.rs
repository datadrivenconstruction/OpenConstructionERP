//! Baselines and progress updates: written, changed and removed. Neither leaves a history row or an event.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Fields, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{amount, flag, id, record, stripped, whole},
    json, new_id,
    num::Num,
    projects,
    stored::failed,
    text,
};
use serde_json::{Map, Value};

use crate::{
    BASELINE, ONE_PROGRESS, SILENT,
    generated::{BaselineResponse, ProgressUpdateResponse, baseline_response, progress_update_response},
};

const BASELINE_TABLE: &str = "oe_schedule_baseline";
const PROGRESS_TABLE: &str = "oe_schedule_progress";

fn refused(status: StatusCode, detail: &str) -> Stop {
    Refusal::new(status, detail).into()
}

/// `dict[str, Any]` under `str_strip_whitespace`, which also strips the keys.
fn plain_record(value: &Value) -> Option<Map<String, Value>> {
    record(value).filter(|fields| fields.keys().all(|key| key == key.trim() && key == oe_core::text::py_strip(key)))
}

pub struct NewBaseline {
    schedule_id: Option<String>,
    project_id: String,
    name: String,
    baseline_date: String,
    snapshot_data: Map<String, Value>,
    is_active: bool,
    metadata: Map<String, Value>,
}

impl Input for NewBaseline {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Accepted and not used, but a text that is no id is refused.
        fields.get("created_by", id)?;
        Ok(Self {
            schedule_id: fields.get("schedule_id", id)?.optional(),
            project_id: fields.get("project_id", id)?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            baseline_date: fields.get("baseline_date", stripped(0, 20))?.required()?,
            snapshot_data: fields.get("snapshot_data", plain_record)?.required()?,
            is_active: fields.get("is_active", flag)?.or(true)?,
            metadata: fields.get("metadata", plain_record)?.or(Map::new())?,
        })
    }
}

pub async fn create_baseline(_: Ctx, user: Principal, new: NewBaseline, mut change: Change) -> Result<Written, Stop> {
    if let Some(schedule) = &new.schedule_id {
        let found: Option<String> =
            sqlx::query_scalar("SELECT id FROM oe_schedule_schedule WHERE id = $1 AND project_id = $2")
                .bind(schedule)
                .bind(&new.project_id)
                .fetch_optional(change.db())
                .await?;
        if found.is_none() {
            return Err(refused(StatusCode::NOT_FOUND, "Schedule not found"));
        }
    }
    let row: BaselineResponse = sqlx::query_as(concat!(
        "INSERT INTO oe_schedule_baseline AS t (id, created_at, updated_at, schedule_id, project_id, name, \
         baseline_date, snapshot_data, is_active, created_by, metadata) \
         SELECT $1, c, c, $2, $3, $4, $5, $6::text::json, $7, $8, $9::text::json FROM clock_timestamp() c RETURNING ",
        baseline_response!()
    ))
    .bind(new_id())
    .bind(&new.schedule_id)
    .bind(&new.project_id)
    .bind(&new.name)
    .bind(&new.baseline_date)
    .bind(json::dumps(&Value::Object(new.snapshot_data.clone())))
    .bind(new.is_active)
    .bind(&user.id)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.ordered_as(&new.snapshot_data)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub struct BaselinePatch {
    is_active: Option<Option<bool>>,
}

impl Input for BaselinePatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { is_active: fields.get("is_active", flag)?.sent() })
    }
}

/// Lock the baseline of the path and let the user pass to its project. Returns its id.
async fn baseline<'a>(ctx: &'a Ctx, user: &Principal, change: &mut Change) -> Result<&'a str, Stop> {
    let id = ctx.id("baseline_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_schedule_baseline WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or(Stop::Forward("no such baseline, which Python says in the user's language"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(id)
}

pub async fn update_baseline(
    ctx: Ctx,
    user: Principal,
    patch: BaselinePatch,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = baseline(&ctx, &user, &mut change).await?;
    // Python runs an UPDATE whenever the flag is sent, so `updated_at` moves even with the same value.
    if let Some(is_active) = patch.is_active {
        let is_active = is_active.ok_or(Stop::Forward("a null for a column that takes none"))?;
        let mut update = Update::new(BASELINE_TABLE);
        update.put("is_active", is_active, "");
        update.run(id, change.db()).await?;
    }
    let row: BaselineResponse = sqlx::query_as(BASELINE).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn delete_baseline(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = baseline(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_schedule_baseline WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

/// `_iso_day`, only for the spelling it gives back.
fn iso_day(value: &Value) -> Option<String> {
    stripped(0, 20)(value).filter(|day| text::day(day).is_some())
}

fn percent(value: &Value) -> Option<Num> {
    amount(value)
        .filter(|number| !number.is_negative() && number.compare(Num::HUNDRED).is_ok_and(std::cmp::Ordering::is_le))
}

/// `progress_pct_text`: two places, half to even, without the zeros at the end.
fn percent_text(number: Num) -> Result<String, Stop> {
    let text = number.round_even(2)?.to_string();
    Ok(if text.contains('.') { text.trim_end_matches('0').trim_end_matches('.').to_owned() } else { text })
}

/// The fields both writers of a progress update share.
pub struct Progress {
    progress_pct: Option<Option<Num>>,
    actual_start: Option<Option<String>>,
    actual_finish: Option<Option<String>>,
    remaining_duration: Option<Option<i64>>,
    notes: Option<Option<String>>,
    status: Option<Option<String>>,
    metadata: Option<Option<Map<String, Value>>>,
}

impl Input for Progress {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let status = |value: &Value| {
            stripped(0, 20)(value).filter(|status| ["draft", "submitted", "approved"].contains(&status.as_str()))
        };
        let progress = Self {
            progress_pct: fields.get("progress_pct", percent)?.sent(),
            actual_start: fields.get("actual_start", iso_day)?.sent(),
            actual_finish: fields.get("actual_finish", iso_day)?.sent(),
            remaining_duration: fields.get("remaining_duration", whole(0, 365_000))?.sent(),
            notes: fields.get("notes", stripped(0, 5000))?.sent(),
            status: fields.get("status", status)?.sent(),
            metadata: fields.get("metadata", plain_record)?.sent(),
        };
        if let (Some(Some(start)), Some(Some(finish))) = (&progress.actual_start, &progress.actual_finish)
            && finish < start
        {
            return Err(Stop::Forward("a finish before the start, which Python refuses"));
        }
        Ok(progress)
    }
}

pub struct NewProgress {
    project_id: String,
    activity_id: Option<String>,
    update_date: String,
    progress: Progress,
}

impl Input for NewProgress {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project_id: fields.get("project_id", id)?.required()?,
            activity_id: fields.get("activity_id", id)?.optional(),
            update_date: fields.get("update_date", iso_day)?.required()?,
            progress: Progress::read(ctx, fields)?,
        })
    }
}

/// The permission an approval needs on top of the one of the route. Without it Python refuses.
fn may_approve(ctx: &Ctx, user: &Principal) -> Result<(), Stop> {
    if ctx.holds(user, "schedule.progress.approve")? {
        Ok(())
    } else {
        Err(Stop::Forward("an approval without the permission, which Python refuses"))
    }
}

pub async fn create_progress_update(
    ctx: Ctx,
    user: Principal,
    new: NewProgress,
    mut change: Change,
) -> Result<Written, Stop> {
    // Python allows one day past its own date; UTC today is never later than that.
    let past: bool = sqlx::query_scalar("SELECT $1::text::date <= (now() AT TIME ZONE 'utc')::date")
        .bind(&new.update_date)
        .fetch_one(change.db())
        .await?;
    if !past {
        return Err(Stop::Forward("a day ahead, which Python judges"));
    }
    let progress = new.progress;
    let status = match progress.status {
        None => "draft".to_owned(),
        Some(status) => status.ok_or(Stop::Forward("a progress update without a status"))?,
    };
    let approved = status == "approved";
    if approved {
        may_approve(&ctx, &user)?;
    }
    projects::check(&ctx.pool, &new.project_id, &user, Rule::Shared).await?;
    if let Some(activity) = &new.activity_id {
        let found: Option<String> = sqlx::query_scalar(
            "SELECT a.id FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON s.id = a.schedule_id \
             WHERE a.id = $1 AND s.project_id = $2",
        )
        .bind(activity)
        .bind(&new.project_id)
        .fetch_optional(change.db())
        .await?;
        if found.is_none() {
            return Err(refused(StatusCode::NOT_FOUND, "Activity not found"));
        }
    }
    let metadata = match progress.metadata {
        None => Map::new(),
        Some(metadata) => metadata.ok_or(Stop::Forward("a null for the metadata"))?,
    };
    let row: ProgressUpdateResponse = sqlx::query_as(concat!(
        "INSERT INTO oe_schedule_progress AS t (id, created_at, updated_at, project_id, activity_id, update_date, \
         progress_pct, actual_start, actual_finish, remaining_duration, notes, status, submitted_by, approved_by, \
         metadata) \
         SELECT $1, c, c, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13::text::json FROM clock_timestamp() c \
         RETURNING ",
        progress_update_response!()
    ))
    .bind(new_id())
    .bind(&new.project_id)
    .bind(&new.activity_id)
    .bind(&new.update_date)
    .bind(progress.progress_pct.flatten().map(percent_text).transpose()?)
    .bind(progress.actual_start.flatten())
    .bind(progress.actual_finish.flatten())
    .bind(progress.remaining_duration.flatten().map(|days| days.to_string()))
    .bind(progress.notes.flatten())
    .bind(&status)
    .bind(&user.id)
    .bind(approved.then_some(user.id.as_str()))
    .bind(json::dumps(&Value::Object(metadata)))
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

/// `activity_id` and `project_id` of a record never change; naming one is an error.
pub struct ProgressPatch(Progress);

impl Input for ProgressPatch {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        for name in ["activity_id", "project_id"] {
            if fields.get(name, |_| Some(()))? != oe_core::Field::Absent {
                return Err(Stop::Forward("a record cannot be moved, which Python says"));
            }
        }
        Ok(Self(Progress::read(ctx, fields)?))
    }
}

#[derive(sqlx::FromRow)]
struct Held {
    project_id: String,
    status: String,
    actual_start: Option<String>,
    actual_finish: Option<String>,
}

/// The progress update of the path, locked, if the user may open its project.
async fn held<'a>(ctx: &'a Ctx, user: &Principal, change: &mut Change) -> Result<(&'a str, Held), Stop> {
    let id = ctx.id("update_id")?;
    let held: Option<Held> = sqlx::query_as(
        "SELECT project_id, status, actual_start, actual_finish FROM oe_schedule_progress WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let held = held.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Progress update not found"))?;
    projects::check(&ctx.pool, &held.project_id, user, Rule::Shared).await?;
    Ok((id, held))
}

pub async fn update_progress_update(
    ctx: Ctx,
    user: Principal,
    patch: ProgressPatch,
    mut change: Change,
) -> Result<Written, Stop> {
    let (id, held) = held(&ctx, &user, &mut change).await?;
    let new = patch.0;
    let more_than_notes = new.progress_pct.is_some()
        || new.actual_start.is_some()
        || new.actual_finish.is_some()
        || new.remaining_duration.is_some()
        || new.status.is_some()
        || new.metadata.is_some();
    if held.status == "approved" && more_than_notes {
        return Err(refused(StatusCode::CONFLICT, "An approved progress update is read-only"));
    }
    // An UPDATE names every field that is sent, changed or not.
    let mut update = Update::new(PROGRESS_TABLE);
    if let Some(status) = new.status {
        let status = status.ok_or(Stop::Forward("a progress update without a status"))?;
        if status == "approved" && held.status != "approved" {
            may_approve(&ctx, &user)?;
            update.put("approved_by", user.id.clone(), "");
        }
        update.put("status", status, "");
    }
    let start = new.actual_start.as_ref().map_or(held.actual_start.as_ref(), Option::as_ref);
    let finish = new.actual_finish.as_ref().map_or(held.actual_finish.as_ref(), Option::as_ref);
    if let (Some(start), Some(finish)) = (start, finish)
        && !start.is_empty()
        && !finish.is_empty()
        && finish < start
    {
        let detail = "actual_finish must not be before actual_start";
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, detail));
    }
    if let Some(percent) = new.progress_pct {
        update.put("progress_pct", percent.map(percent_text).transpose()?, "");
    }
    if let Some(start) = new.actual_start {
        update.put("actual_start", start, "");
    }
    if let Some(finish) = new.actual_finish {
        update.put("actual_finish", finish, "");
    }
    if let Some(days) = new.remaining_duration {
        update.put("remaining_duration", days.map(|days| days.to_string()), "");
    }
    if let Some(notes) = new.notes {
        update.put("notes", notes, "");
    }
    if let Some(metadata) = new.metadata {
        let metadata = metadata.ok_or(Stop::Forward("a null for the metadata"))?;
        update.put("metadata", json::dumps(&Value::Object(metadata)), "::text::json");
    }
    update.run(id, change.db()).await?;
    let row: ProgressUpdateResponse =
        sqlx::query_as(ONE_PROGRESS).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn delete_progress_update(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, _) = held(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_schedule_progress WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

pub async fn delete_layout(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("layout_id")?;
    let layout: Option<(String, Option<String>)> =
        sqlx::query_as("SELECT owner_id, project_id FROM oe_schedule_layout WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    // Only the owner writes a layout; anybody else is told that there is none.
    let (_, project) = layout
        .filter(|(owner, _)| *owner == user.id)
        .ok_or_else(|| refused(StatusCode::NOT_FOUND, "Layout not found"))?;
    if let Some(project) = project {
        projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    }
    sqlx::query("DELETE FROM oe_schedule_layout WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}
