//! Deleting an inspection that is not completed. No history is kept of it and nobody is told.

use http::StatusCode;
use oe_core::{Change, Ctx, Events, History, Principal, Refusal, Reply, Rule, Stop, Written, projects};

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("inspection_id")?;
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_inspections_inspection WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, status) = found.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Inspection not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status == "completed" {
        let detail = "Cannot delete a completed inspection: it is the quality record and is kept.";
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    sqlx::query("DELETE FROM oe_inspections_inspection WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(
        Reply::nothing(),
        History::Silent("inspections keep no history of a deletion"),
        Events::Silent("nor is one published"),
    ))
}
