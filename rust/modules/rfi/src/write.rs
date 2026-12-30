//! Deleting a request type, and deleting or moving several requests at once. Nothing of it is kept in a
//! history or published.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{id, list, text},
    projects,
};
use serde::Serialize;

fn done(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("Python keeps no history of these"),
        Events::Silent("nor does it publish an event for them"),
    )
}

pub async fn delete_type(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let type_id = ctx.id("type_id")?;
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, code FROM oe_rfi_request_type WHERE id = $1 FOR UPDATE")
            .bind(type_id)
            .fetch_optional(change.db())
            .await?;
    let (project, code) = found.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Request type not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let used: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_rfi_rfi WHERE project_id = $1 AND request_type = $2")
        .bind(&project)
        .bind(&code)
        .fetch_one(change.db())
        .await?;
    if used > 0 {
        let detail = format!(
            "Request type '{code}' is used by {used} request(s); retire it (is_active = false) instead of deleting it."
        );
        return Err(Refusal::new(StatusCode::CONFLICT, &detail).into());
    }
    sqlx::query("DELETE FROM oe_rfi_request_type WHERE id = $1").bind(type_id).execute(change.db()).await?;
    Ok(done(change, Reply::empty()))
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

/// Those of the requests in a project the user owns or is a team member of; an admin has all. They stay
/// locked. Python also hides the projects of other partner packs, which only it knows about.
async fn allowed(change: &mut Change, user: &Principal, ids: &[String]) -> Result<Vec<String>, Stop> {
    let rows: Vec<(String, bool)> = sqlx::query_as(
        "SELECT r.id, p.metadata ->> 'partner_pack' IS NOT NULL FROM oe_rfi_rfi r \
         JOIN oe_projects_project p ON p.id = r.project_id \
         WHERE r.id = ANY($1) AND ($3 OR p.owner_id = $2 OR p.id IN (SELECT t.project_id FROM oe_teams_team t \
         JOIN oe_teams_membership m ON m.team_id = t.id WHERE m.user_id = $2)) FOR UPDATE OF r",
    )
    .bind(ids)
    .bind(&user.id)
    .bind(user.role.eq_ignore_ascii_case("admin"))
    .fetch_all(change.db())
    .await?;
    if rows.iter().any(|(_, packed)| *packed) {
        return Err(Stop::Forward("Python knows which partner pack is active"));
    }
    Ok(rows.into_iter().map(|(id, _)| id).collect())
}

#[derive(Serialize)]
struct Deleted {
    requested: usize,
    deleted: u64,
}

pub async fn delete_many(_: Ctx, user: Principal, body: Ids, mut change: Change) -> Result<Written, Stop> {
    let ids = allowed(&mut change, &user, &body.ids).await?;
    let deleted =
        sqlx::query("DELETE FROM oe_rfi_rfi WHERE id = ANY($1)").bind(&ids).execute(change.db()).await?.rows_affected();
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
    if !["draft", "open", "answered", "closed", "void"].contains(&body.status.as_str()) {
        let detail = "Invalid status. Allowed: ['answered', 'closed', 'draft', 'open', 'void']";
        return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
    }
    let ids = allowed(&mut change, &user, &body.ids).await?;
    let updated = sqlx::query("UPDATE oe_rfi_rfi SET status = $2, updated_at = clock_timestamp() WHERE id = ANY($1)")
        .bind(&ids)
        .bind(&body.status)
        .execute(change.db())
        .await?
        .rows_affected();
    let reply = Reply::json(&Moved { requested: body.ids.len(), updated, status: body.status })?;
    Ok(done(change, reply))
}
