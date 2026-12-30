//! A draft change order is removed, its lines and approvals with it. Python keeps no history of this
//! and publishes no event.

use http::StatusCode;
use oe_core::{Change, Ctx, Events, History, Principal, Refusal, Reply, Rule, Stop, Written, projects};

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("order_id")?;
    let (project, status): (String, String) =
        sqlx::query_as("SELECT project_id, status FROM oe_changeorders_order WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?
            .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Change order not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status != "draft" {
        return Err(Refusal::new(StatusCode::BAD_REQUEST, "Only draft change orders can be deleted").into());
    }
    sqlx::query("DELETE FROM oe_changeorders_order WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("Python writes none for this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("and publishes no event")))
}
