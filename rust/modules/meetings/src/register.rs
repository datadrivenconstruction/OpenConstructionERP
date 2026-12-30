//! Removal of a meeting and of a tracked action, and where issued minutes are filed. None of the
//! three keeps a history or publishes an event.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Written,
    body::{flag, stripped},
    json::dumps,
    projects,
    stored::{self, failed},
};
use serde::Serialize;
use serde_json::{Map, Value};

const SETTINGS: &str = "meetings_minutes";

pub fn declare(module: Module) -> Module {
    let delete = Access::NoProject {
        permission: Some("meetings.delete"),
        reason: "the handler checks the project of the meeting",
    };
    let update = Access::NoProject {
        permission: Some("meetings.update"),
        reason: "the handler checks the project of the action",
    };
    let of_project = Access::Project { permission: Some("meetings.update"), rule: Rule::Shared };
    let settings = "/api/v1/meetings/minutes-settings/";
    module
        .write("delete_meeting", Method::DELETE, "/api/v1/meetings/{meeting_id}", delete, State::On, delete_meeting)
        .write(
            "delete_meeting_action",
            Method::DELETE,
            "/api/v1/meetings/actions/{action_id}",
            update,
            State::On,
            delete_action,
        )
        .write_body("put_minutes_settings", Method::PUT, settings, of_project, State::On, put_settings)
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("Python writes no history for these changes");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

fn refused(status: StatusCode, detail: &str) -> Stop {
    Refusal::new(status, detail).into()
}

/// What was decided stays: a completed meeting and one whose minutes went out are not removed.
async fn delete_meeting(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("meeting_id")?;
    let meeting: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_meetings_meeting WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let (project, status) = meeting.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Meeting not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status == "completed" {
        let detail = "Cannot delete a completed meeting: it is the record of what was decided and is kept.";
        return Err(refused(StatusCode::CONFLICT, detail));
    }
    let minutes: Option<String> = sqlx::query_scalar(
        "SELECT status FROM oe_meetings_minutes WHERE meeting_id = $1 ORDER BY revision_number DESC LIMIT 1",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    if minutes.as_deref() == Some("issued") {
        let remedy = match status.as_str() {
            "draft" | "scheduled" | "in_progress" => " Cancel the meeting instead.",
            _ => "",
        };
        let detail = format!("Cannot delete a meeting whose minutes were issued: they are kept as the record.{remedy}");
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    sqlx::query("UPDATE oe_tasks_task SET meeting_id = NULL, updated_at = clock_timestamp() WHERE meeting_id = $1")
        .bind(id)
        .execute(change.db())
        .await
        .map_err(failed)?;
    // Attendance, actions, minutes and recordings go with it by their foreign keys.
    sqlx::query("DELETE FROM oe_meetings_meeting WHERE id = $1").bind(id).execute(change.db()).await.map_err(failed)?;
    done(change, Reply::nothing())
}

async fn delete_action(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("action_id")?;
    let action: Option<(String, String)> = sqlx::query_as(
        "SELECT project_id, COALESCE(metadata::text, '{}') FROM oe_meetings_action_item WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let (project, metadata) = action.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Action item not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let metadata: Value = serde_json::from_str(&metadata).map_err(|_| Stop::Forward("metadata that is not read"))?;
    let task = match metadata.get("task_id") {
        None | Some(Value::Null) => None,
        Some(Value::String(task)) => Some(task.as_str()).filter(|task| !task.is_empty()),
        Some(_) => return Err(Stop::Forward("a task link that Python reads its own way")),
    };
    if let Some(task) = task {
        // Another spelling of an id still finds the task in Python.
        if !oe_core::text::is_id(task) {
            return Err(Stop::Forward("a task link in another spelling"));
        }
        let open: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_tasks_task WHERE id = $1 AND status <> 'completed')")
                .bind(task)
                .fetch_one(change.db())
                .await
                .map_err(failed)?;
        // Removing the task publishes an event.
        if open {
            return Err(Stop::Forward("the open task of the action goes with it"));
        }
    }
    sqlx::query("DELETE FROM oe_meetings_action_item WHERE id = $1")
        .bind(id)
        .execute(change.db())
        .await
        .map_err(failed)?;
    done(change, Reply::nothing())
}

#[derive(Serialize)]
struct Settings {
    folder_template: String,
    distribute_on_issue: bool,
    create_transmittal: bool,
}

impl Input for Settings {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            folder_template: fields.get("folder_template", stripped(1, 500))?.or("Meetings/{series}".to_owned())?,
            distribute_on_issue: fields.get("distribute_on_issue", flag)?.or(true)?,
            create_transmittal: fields.get("create_transmittal", flag)?.or(false)?,
        })
    }
}

/// The settings live in the metadata of the project, which is written only when they differ.
async fn put_settings(ctx: Ctx, _: Principal, new: Settings, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let text: Option<String> =
        sqlx::query_scalar("SELECT COALESCE(metadata::text, '{}') FROM oe_projects_project WHERE id = $1 FOR UPDATE")
            .bind(project)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let text = text.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Project not found"))?;
    let mut metadata: Map<String, Value> = serde_json::from_str::<Value>(&text)
        .ok()
        .filter(stored::alike)
        .and_then(|value| value.as_object().cloned())
        .ok_or(Stop::Forward("stored metadata that Python may read otherwise"))?;
    let settings = serde_json::to_value(&new).map_err(|_| Stop::Forward("settings that are not written"))?;
    if metadata.get(SETTINGS) != Some(&settings) {
        metadata.insert(SETTINGS.to_owned(), settings);
        sqlx::query(
            "UPDATE oe_projects_project SET metadata = $2::text::json, updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(project)
        .bind(dumps(&Value::Object(metadata)))
        .execute(change.db())
        .await
        .map_err(failed)?;
    }
    let reply = Reply::json(&new)?;
    done(change, reply)
}
