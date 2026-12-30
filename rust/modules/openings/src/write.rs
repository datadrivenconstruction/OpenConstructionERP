//! Deleting an opening that is still a draft. Every refusal is left to Python to word.

use oe_core::{Change, Ctx, Events, History, Principal, Reply, Rule, Stop, Written, projects};

pub async fn delete_opening(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("opening_id")?;
    let row: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_openings_request WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, status) = row.ok_or(Stop::Forward("no such opening"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status != "draft" {
        return Err(Stop::Forward("an opening that is past the draft"));
    }
    sqlx::query("DELETE FROM oe_openings_request WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::empty(), History::Silent("Python keeps none"), Events::Silent("and publishes no event")))
}
