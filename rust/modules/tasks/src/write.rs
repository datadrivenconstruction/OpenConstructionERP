//! Deleting, moving and assigning several tasks at once. Nothing of it is kept in a history or published.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Stop, Written,
    body::{id, list, text},
};
use serde::Serialize;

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
