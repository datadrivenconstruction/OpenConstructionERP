//! A programme renamed, archived, restored or removed, and the approval of one of its baselines.
//! What Python refuses is left to it, which words the refusal.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{one_of, record, stripped},
    json,
    stored::failed,
};
use serde_json::{Map, Value, json};

use crate::{
    BASELINE, SCHEDULE,
    events::{event, lock},
    generated::{BaselineResponse, ScheduleResponse},
    link_write::schedule_project,
};

const SCHEDULES: &str = "oe_schedule_schedule";
const ARCHIVE: &str = "_schedule_archive";
const UNRECORDED: History = History::Silent("Python writes no history for this change");
const REFUSED: Stop = Stop::Forward("a change that Python refuses or judges");

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    module
        .write_body(
            "update_schedule",
            Method::PATCH,
            "/api/v1/schedule/schedules/{schedule_id}",
            of("schedule.update"),
            State::On,
            update_schedule,
        )
        .write(
            "delete_schedule",
            Method::DELETE,
            "/api/v1/schedule/schedules/{schedule_id}",
            of("schedule.delete"),
            State::On,
            delete_schedule,
        )
        .write(
            "restore_schedule",
            Method::POST,
            "/api/v1/schedule/schedules/{schedule_id}/restore/",
            of("schedule.delete"),
            State::On,
            restore_schedule,
        )
        .write(
            "purge_schedule",
            Method::DELETE,
            "/api/v1/schedule/schedules/{schedule_id}/permanent/",
            of("schedule.purge"),
            State::On,
            purge_schedule,
        )
        .write(
            "approve_baseline",
            Method::POST,
            "/api/v1/schedule/schedules/{schedule_id}/baselines/{baseline_id}/approve",
            of("schedule.update"),
            State::On,
            approve_baseline,
        )
}

/// A change of the metadata of a programme: the fields that were sent, each `None` for a null.
#[derive(Default)]
pub struct Patch {
    name: Option<String>,
    kind: Option<String>,
    description: Option<String>,
    start: Option<Option<String>>,
    end: Option<Option<String>>,
    status: Option<String>,
    data_date: Option<Option<String>>,
    metadata: Option<Option<Map<String, Value>>>,
}

/// A column that takes no null.
fn held<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    sent.map(|value| value.ok_or(REFUSED)).transpose()
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let day = |value: &Value| stripped(10, 10)(value).filter(|text| oe_core::text::day(text).is_some());
        let status = |value: &Value| one_of(&["draft", "active", "completed", "frozen", "archived"])(value);
        let patch = Self {
            name: held(fields.get("name", stripped(1, 255))?.sent())?,
            kind: held(fields.get("schedule_type", stripped(0, 50))?.sent())?,
            description: held(fields.get("description", stripped(0, 5000))?.sent())?,
            start: fields.get("start_date", day)?.sent(),
            end: fields.get("end_date", day)?.sent(),
            status: held(fields.get("status", status)?.sent())?,
            data_date: fields.get("data_date", stripped(0, 20))?.sent(),
            metadata: fields.get("metadata", record)?.sent(),
        };
        if matches!((&patch.start, &patch.end), (Some(Some(start)), Some(Some(end))) if start > end) {
            return Err(REFUSED);
        }
        if patch.metadata.iter().flatten().any(|sent| sent.contains_key("calendar") || sent.contains_key(ARCHIVE)) {
            return Err(Stop::Forward("a calendar or an archive, which Python checks"));
        }
        Ok(patch)
    }
}

#[derive(sqlx::FromRow)]
struct Held {
    project_id: String,
    status: String,
    data_date: Option<String>,
    metadata: Option<String>,
}

/// The programme of the path, locked, if the user may open its project.
async fn programme<'a>(ctx: &'a Ctx, user: &Principal, change: &mut Change) -> Result<(&'a str, Held), Stop> {
    let id = ctx.id("schedule_id")?;
    schedule_project(ctx, user, change, id).await?;
    lock(change, id).await?;
    let held: Option<Held> = sqlx::query_as(
        "SELECT project_id, status, data_date, metadata::text AS metadata FROM oe_schedule_schedule WHERE id = $1",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    Ok((id, held.ok_or(Stop::Forward("no such schedule, which Python says"))?))
}

/// The moment as `datetime.now(UTC).isoformat()` writes it.
async fn stamp(change: &mut Change, format: &'static str) -> Result<String, Stop> {
    Ok(sqlx::query_scalar("SELECT to_char(clock_timestamp() AT TIME ZONE 'utc', $1) || '+00:00'")
        .bind(format)
        .fetch_one(change.db())
        .await?)
}

/// `update_schedule` of the service. Returns the event to send, if anything was written.
async fn write(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    id: &str,
    held: &Held,
    patch: Patch,
    restore: bool,
) -> Result<Done, Stop> {
    let mut metadata = match held.metadata.as_deref() {
        None | Some("null") => Map::new(),
        Some(text) => json::record(text)?,
    };
    let archive = metadata.get(ARCHIVE).and_then(Value::as_object).cloned().unwrap_or_default();
    let prior = archive.get("previous_status").and_then(Value::as_str);
    let prior = prior.filter(|status| ["draft", "active", "completed", "frozen"].contains(status));
    let (valid, before) = (prior.is_some(), prior.unwrap_or("draft").to_owned());
    let archived = held.status == "archived";
    let mut target = patch.status.clone();
    if (restore || target.as_deref() == Some("archived") || archived && target.is_some())
        && !ctx.holds(user, "schedule.delete")?
    {
        return Err(REFUSED);
    }
    if restore {
        if !archived {
            return Ok(Done::default());
        }
        target = Some(before.clone());
    }
    if archived && target.as_deref().is_some_and(|status| status != "archived" && status != before) {
        return Err(REFUSED);
    }
    if patch.data_date.as_ref().is_some_and(|sent| sent.as_ref().is_some_and(|day| !day.is_empty()))
        && patch.data_date.as_ref() != Some(&held.data_date)
    {
        return Err(Stop::Forward("a new data date, for which Python records the earned value"));
    }

    let mut update = Update::new(SCHEDULES);
    let mut names: Vec<&str> = Vec::new();
    for (column, value) in [("name", patch.name), ("schedule_type", patch.kind), ("description", patch.description)] {
        if let Some(value) = value {
            update.put(column, value, "");
            names.push(column);
        }
    }
    for (column, value) in [("start_date", patch.start), ("end_date", patch.end)] {
        if let Some(value) = value {
            update.put(column, value, "");
            names.push(column);
        }
    }
    if let Some(status) = &target {
        update.put("status", status.clone(), "");
        names.push("status");
    }
    if let Some(data_date) = patch.data_date {
        update.put("data_date", data_date, "");
        names.push("data_date");
    }

    let mut stored: Option<Map<String, Value>> = None;
    if let Some(sent) = patch.metadata {
        let mut merged = metadata.clone();
        if let Some(mut sent) = sent {
            sent.shift_remove("_approved_changes_handled");
            merged.extend(sent);
        }
        stored = Some(merged);
    }
    if target.as_deref() == Some("archived") && !archived {
        metadata = stored.take().unwrap_or(metadata);
        let at = stamp(change, "YYYY-MM-DD\"T\"HH24:MI:SS.US").await?;
        metadata.insert(
            ARCHIVE.to_owned(),
            json!({"previous_status": held.status, "archived_at": at, "archived_by": user.id}),
        );
        stored = Some(metadata);
    } else if archived && target.as_deref().is_some_and(|status| status != "archived") {
        metadata = stored.take().unwrap_or(metadata);
        let mut record = archive;
        record.insert("previous_status".to_owned(), json!(before));
        record.insert("restored_at".to_owned(), json!(stamp(change, "YYYY-MM-DD\"T\"HH24:MI:SS.US").await?));
        record.insert("restore_used_fallback".to_owned(), json!(!valid));
        metadata.insert(ARCHIVE.to_owned(), Value::Object(record));
        stored = Some(metadata);
    }
    if let Some(stored) = &stored {
        update.put("metadata", json::dumps(&Value::Object(stored.clone())), "::text::json");
        names.push("metadata_");
    }

    if names.is_empty() {
        return Ok(Done::default());
    }
    update.run(id, change.db()).await?;
    let data = json!({"schedule_id": id, "project_id": held.project_id, "fields": names});
    Ok(Done { events: vec![event("schedule.schedule.updated", id, data)], metadata: stored })
}

/// What a change of a programme publishes, and the metadata as it wrote it.
#[derive(Default)]
struct Done {
    events: Vec<oe_core::Event>,
    metadata: Option<Map<String, Value>>,
}

/// Python answers the metadata in the order it built it, not as the database keeps it.
async fn shown(change: &mut Change, id: &str, metadata: Option<Map<String, Value>>) -> Result<Reply, Stop> {
    let row: ScheduleResponse = sqlx::query_as(SCHEDULE).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let mut body = serde_json::to_value(&row).map_err(|_| Stop::Forward("a programme that does not serialize"))?;
    if let (Some(metadata), Some(fields)) = (metadata, body.as_object_mut()) {
        fields.insert("metadata_".to_owned(), Value::Object(metadata));
    }
    Reply::json(&body)
}

async fn update_schedule(ctx: Ctx, user: Principal, patch: Patch, mut change: Change) -> Result<Written, Stop> {
    let (id, held) = programme(&ctx, &user, &mut change).await?;
    let done = write(&ctx, &user, &mut change, id, &held, patch, false).await?;
    let reply = shown(&mut change, id, done.metadata).await?;
    Ok(change.done(reply, UNRECORDED, Events::Send(done.events)))
}

async fn delete_schedule(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, held) = programme(&ctx, &user, &mut change).await?;
    let patch = Patch { status: Some("archived".to_owned()), ..Patch::default() };
    let done = write(&ctx, &user, &mut change, id, &held, patch, false).await?;
    Ok(change.done(Reply::nothing(), UNRECORDED, Events::Send(done.events)))
}

async fn restore_schedule(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, held) = programme(&ctx, &user, &mut change).await?;
    let done = write(&ctx, &user, &mut change, id, &held, Patch::default(), true).await?;
    let reply = shown(&mut change, id, done.metadata).await?;
    Ok(change.done(reply, UNRECORDED, Events::Send(done.events)))
}

async fn purge_schedule(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, held) = programme(&ctx, &user, &mut change).await?;
    if !user.is_admin() {
        let (owner, baselines): (bool, i64) = sqlx::query_as(
            "SELECT EXISTS (SELECT 1 FROM oe_projects_project WHERE id = $1 AND owner_id::text = $2), \
             (SELECT count(*) FROM oe_schedule_baseline WHERE schedule_id = $3)",
        )
        .bind(&held.project_id)
        .bind(&user.id)
        .bind(id)
        .fetch_one(change.db())
        .await?;
        if !ctx.holds(&user, "schedule.delete")? || !owner || baselines > 0 {
            return Err(REFUSED);
        }
    }
    if held.status != "archived" {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_schedule_baseline WHERE schedule_id = $1").bind(id).execute(change.db()).await?;
    let activities: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_schedule_activity WHERE schedule_id = $1")
        .bind(id)
        .fetch_one(change.db())
        .await?;
    sqlx::query("DELETE FROM oe_schedule_schedule WHERE id = $1").bind(id).execute(change.db()).await?;
    let events = vec![
        event("schedule.activities.cleared", id, json!({"schedule_id": id, "count": activities})),
        event("schedule.schedule.deleted", id, json!({"schedule_id": id, "project_id": held.project_id})),
    ];
    Ok(change.done(Reply::nothing(), UNRECORDED, Events::Send(events)))
}

async fn approve_baseline(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let schedule = ctx.id("schedule_id")?;
    let id = ctx.id("baseline_id")?;
    schedule_project(&ctx, &user, &mut change, schedule).await?;

    lock(&mut change, schedule).await?;
    let metadata: Option<Option<String>> = sqlx::query_scalar(
        "SELECT metadata::text FROM oe_schedule_baseline WHERE id = $1 AND schedule_id = $2 FOR UPDATE",
    )
    .bind(id)
    .bind(schedule)
    .fetch_optional(change.db())
    .await?;
    let mut metadata = match metadata.ok_or(Stop::Forward("no such baseline, which Python says"))?.as_deref() {
        None | Some("null") => Map::new(),
        Some(text) => json::record(text)?,
    };
    sqlx::query(
        "UPDATE oe_schedule_baseline SET is_active = false, updated_at = clock_timestamp() \
         WHERE schedule_id = $1 AND id <> $2",
    )
    .bind(schedule)
    .bind(id)
    .execute(change.db())
    .await?;
    let at = stamp(&mut change, "YYYY-MM-DD\"T\"HH24:MI:SS").await?;
    metadata.insert("approval".to_owned(), json!({"approved_by": user.id, "approved_at": at}));
    let mut update = Update::new("oe_schedule_baseline");
    update.put("metadata", json::dumps(&Value::Object(metadata)), "::text::json");
    update.put("is_active", true, "");
    update.run(id, change.db()).await?;
    let row: BaselineResponse = sqlx::query_as(BASELINE).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, UNRECORDED, Events::Send(Vec::new())))
}
