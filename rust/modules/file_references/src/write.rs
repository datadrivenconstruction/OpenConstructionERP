//! Removing a link and marking a naming finding as read.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, History, Module, Principal, Refusal, Reply, Rule, State, Stop, Written, ask, moment,
    projects,
    stored::{Id, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;

const SILENT: (History, Events) =
    (History::Silent("file references have no history"), Events::Silent("and publish no event"));

pub fn declare(module: Module) -> Module {
    let write = Access::NoProject {
        permission: Some("file_references.write"),
        reason: "the handler checks the project of the query or of the finding",
    };
    module
        .write(
            "delete_reference_route",
            Method::DELETE,
            "/api/v1/file-references/{reference_id}/",
            write,
            State::On,
            delete_reference,
        )
        .write(
            "acknowledge_violation_route",
            Method::POST,
            "/api/v1/file-references/violations/{violation_id}/acknowledge/",
            write,
            State::On,
            acknowledge,
        )
}

async fn delete_reference(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ask::required(ask::id(&ctx, "project_id")?)?;
    let reference = ctx.id("reference_id")?;
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    // Narrowed to the checked project: a link of another one is not found.
    let removed: Option<String> =
        sqlx::query_scalar("DELETE FROM oe_file_reference WHERE id = $1 AND project_id = $2 RETURNING id")
            .bind(reference)
            .bind(project)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    if removed.is_none() {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Reference not found").into());
    }
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

#[derive(Serialize, FromRow)]
struct Violation {
    id: Id,
    project_id: Id,
    rule_set: String,
    file_kind: String,
    file_id: String,
    filename: String,
    violation_codes: Stored<Vec<String>>,
    summary: Option<String>,
    acknowledged_at: Option<String>,
    acknowledged_by_id: Option<Id>,
    created_at: String,
    updated_at: String,
}

const VIOLATION: &str = concat!(
    "SELECT t.id, t.project_id, t.rule_set, t.file_kind, t.file_id, t.filename, \
     t.violation_codes::text AS violation_codes, t.summary, ",
    moment!("t.acknowledged_at"),
    " AS acknowledged_at, t.acknowledged_by_id, ",
    moment!("t.created_at"),
    " AS created_at, ",
    moment!("t.updated_at"),
    " AS updated_at FROM oe_file_naming_violation t WHERE t.id = $1 FOR UPDATE"
);

async fn acknowledge(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("violation_id")?;
    let found: Option<Violation> =
        sqlx::query_as(VIOLATION).bind(id).fetch_optional(change.db()).await.map_err(failed)?;
    let mut found = found.ok_or_else(|| Stop::from(Refusal::new(StatusCode::NOT_FOUND, "Violation not found")))?;
    projects::check(&ctx.pool, &found.project_id.0, &user, Rule::Shared).await?;
    if found.acknowledged_at.is_none() {
        sqlx::query(
            "UPDATE oe_file_naming_violation SET acknowledged_at = clock_timestamp(), acknowledged_by_id = $2, \
             updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(id)
        .bind(&user.id)
        .execute(change.db())
        .await?;
        found = sqlx::query_as(VIOLATION).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    }
    Ok(change.done(Reply::json(&found)?, SILENT.0, SILENT.1))
}
