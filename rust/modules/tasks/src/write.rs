//! Deleting, moving and assigning several tasks at once, of which nothing is kept in a history or
//! published, and replacing the model elements of one, which the audit log keeps.

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{id, list, stripped, text},
    json::dumps,
    new_id, projects,
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Value, json};

use super::{ONE, Row, Task, today};

fn done(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("Python keeps no history of these"),
        Events::Silent("nor does it publish an event for them"),
    )
}

pub struct Ids {
    ids: Vec<String>,
}

impl Input for Ids {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { ids: fields.get("ids", list(1, 2000, id))?.required()? })
    }
}

pub struct IdsAndStatus {
    ids: Vec<String>,
    status: String,
}

impl Input for IdsAndStatus {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { ids: Ids::read(ctx, fields)?.ids, status: fields.get("status", text(1, 50))?.required()? })
    }
}

pub struct IdsAndAssignee {
    ids: Vec<String>,
    assignee: String,
}

impl Input for IdsAndAssignee {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { ids: Ids::read(ctx, fields)?.ids, assignee: fields.get("assignee_id", text(1, 255))?.required()? })
    }
}

/// Those of the tasks in a project the user owns or is a team member of. They stay locked. Python also
/// hides the projects of other partner packs, which only it knows about.
async fn allowed(change: &mut Change, user: &Principal, ids: &[String]) -> Result<Vec<String>, Stop> {
    let rows: Vec<(String, bool, bool)> = sqlx::query_as(
        "SELECT k.id, p.metadata ->> 'partner_pack' IS NOT NULL, \
         k.is_private AND k.created_by IS DISTINCT FROM $2 FROM oe_tasks_task k \
         JOIN oe_projects_project p ON p.id = k.project_id \
         WHERE k.id = ANY($1) AND (p.owner_id = $2 OR p.id IN (SELECT t.project_id FROM oe_teams_team t \
         JOIN oe_teams_membership m ON m.team_id = t.id WHERE m.user_id = $2)) FOR UPDATE OF k",
    )
    .bind(ids)
    .bind(&user.id)
    .fetch_all(change.db())
    .await?;
    if rows.iter().any(|(_, packed, _)| *packed) {
        return Err(Stop::Forward("Python knows which partner pack is active"));
    }
    if rows.iter().any(|(_, _, private)| *private) {
        return Err(Stop::Forward("a private task of somebody else"));
    }
    Ok(rows.into_iter().map(|(id, _, _)| id).collect())
}

#[derive(Serialize)]
struct Deleted {
    requested: usize,
    deleted: u64,
}

pub async fn delete_many(_: Ctx, user: Principal, body: Ids, mut change: Change) -> Result<Written, Stop> {
    let ids = allowed(&mut change, &user, &body.ids).await?;
    let deleted = sqlx::query("DELETE FROM oe_tasks_task WHERE id = ANY($1)")
        .bind(&ids)
        .execute(change.db())
        .await?
        .rows_affected();
    let reply = Reply::json(&Deleted { requested: body.ids.len(), deleted })?;
    Ok(done(change, reply))
}

#[derive(Serialize)]
struct Moved {
    requested: usize,
    updated: u64,
    status: String,
}

pub async fn move_many(_: Ctx, user: Principal, body: IdsAndStatus, mut change: Change) -> Result<Written, Stop> {
    if !["draft", "open", "in_progress", "completed"].contains(&body.status.as_str()) {
        let detail = "Invalid status. Allowed: ['completed', 'draft', 'in_progress', 'open']";
        return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
    }
    let ids = allowed(&mut change, &user, &body.ids).await?;
    let updated =
        sqlx::query("UPDATE oe_tasks_task SET status = $2, updated_at = clock_timestamp() WHERE id = ANY($1)")
            .bind(&ids)
            .bind(&body.status)
            .execute(change.db())
            .await?
            .rows_affected();
    let reply = Reply::json(&Moved { requested: body.ids.len(), updated, status: body.status })?;
    Ok(done(change, reply))
}

#[derive(Serialize)]
struct Assigned {
    requested: usize,
    updated: u64,
    assignee_id: String,
}

pub async fn assign_many(_: Ctx, user: Principal, body: IdsAndAssignee, mut change: Change) -> Result<Written, Stop> {
    let ids = allowed(&mut change, &user, &body.ids).await?;
    let updated =
        sqlx::query("UPDATE oe_tasks_task SET responsible_id = $2, updated_at = clock_timestamp() WHERE id = ANY($1)")
            .bind(&ids)
            .bind(&body.assignee)
            .execute(change.db())
            .await?
            .rows_affected();
    let reply = Reply::json(&Assigned { requested: body.ids.len(), updated, assignee_id: body.assignee })?;
    Ok(done(change, reply))
}

pub struct Links {
    elements: Vec<String>,
}

impl Input for Links {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The schema puts no limit on the list or its texts.
        let elements = fields.get("bim_element_ids", list(0, usize::MAX, stripped(0, usize::MAX)))?;
        Ok(Self { elements: elements.or(Vec::new())? })
    }
}

/// Each element once, in the order first seen. An empty text is none.
fn once(sent: &[String]) -> Vec<&str> {
    let mut kept: Vec<&str> = Vec::new();
    let mut seen = std::collections::HashSet::new();
    for element in sent.iter().map(|element| py_strip(element)) {
        if !element.is_empty() && seen.insert(element) {
            kept.push(element);
        }
    }
    kept
}

pub async fn link_elements(ctx: Ctx, user: Principal, body: Links, mut change: Change) -> Result<Written, Stop> {
    let task = ctx.id("task_id")?;
    let found: Option<(String, bool, Option<String>)> =
        sqlx::query_as("SELECT project_id, is_private, created_by FROM oe_tasks_task WHERE id = $1 FOR UPDATE")
            .bind(task)
            .fetch_optional(change.db())
            .await?;
    let (project, ..) = found
        .filter(|(_, private, author)| !private || author.as_deref() == Some(user.id.as_str()))
        .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Task not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let elements = once(&body.elements);
    sqlx::query(
        "UPDATE oe_tasks_task SET bim_element_ids = $2::text::json, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(task)
    .bind(dumps(&json!(elements)))
    .execute(change.db())
    .await?;
    let row: Row = sqlx::query_as(ONE).bind(task).fetch_one(change.db()).await?;
    let title: String = row.title.chars().take(100).collect();
    let details = json!({ "title": title, "updated_fields": ["bim_element_ids"], "bim_element_count": elements.len() });
    let history = audited(&mut change, &user, task, details).await?;
    let reply = Reply::json(&Task::new(row, &today())?)?;
    Ok(change.done(reply, history, Events::Silent("Python publishes no event for the links")))
}

/// `audit_log`: an entry of the older log, and its copy in the activity log.
pub(crate) async fn audited(
    change: &mut Change,
    user: &Principal,
    task: &str,
    details: Value,
) -> Result<History, Stop> {
    sqlx::query(
        "INSERT INTO oe_core_audit_log (id, created_at, updated_at, action, entity_type, entity_id, user_id, details) \
         SELECT $1, t, t, 'update', 'task', $2, $3, $4::text::json FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(task)
    .bind(&user.id)
    .bind(dumps(&details))
    .execute(change.db())
    .await?;
    let Value::Object(metadata) = details else { return Err(Stop::Forward("details that are no record")) };
    Ok(History::Rows(vec![Activity {
        entity_type: "task",
        entity_id: task.to_owned(),
        action: "update",
        module: Some("audit_legacy_shim"),
        metadata,
    }]))
}
