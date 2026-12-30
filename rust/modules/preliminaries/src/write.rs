//! A preliminaries item is removed. Python keeps no history of this and publishes no event.

use http::StatusCode;
use oe_core::{Change, Ctx, Events, History, Principal, Refusal, Reply, Rule, Stop, Written, projects};

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("item_id")?;
    let project: String = sqlx::query_scalar("SELECT project_id FROM oe_preliminaries_item WHERE id = $1 FOR UPDATE")
        .bind(id)
        .fetch_optional(change.db())
        .await?
        .ok_or_else(|| {
            Refusal::new(
                StatusCode::NOT_FOUND,
                "This preliminaries item does not exist or has been removed. Refresh the list and try again.",
            )
        })?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_preliminaries_item WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("Python writes none for this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("and publishes no event")))
}
