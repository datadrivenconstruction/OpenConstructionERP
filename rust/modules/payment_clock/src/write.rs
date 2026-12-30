//! A clock is closed: the application goes, its notices and register entries with it. Python keeps
//! no history of this and publishes no event.

use http::StatusCode;
use oe_core::{Change, Ctx, Events, History, Principal, Refusal, Reply, Rule, Stop, Written, projects};

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("application_id")?;
    let (project, regime): (String, bool) = sqlx::query_as(
        "SELECT a.project_id, EXISTS (SELECT 1 FROM oe_payment_clock_regime r WHERE r.id = a.regime_id) \
         FROM oe_payment_clock_application a WHERE a.id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?
    .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Payment application not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if !regime {
        return Err(Stop::Forward("an application without its regime"));
    }
    sqlx::query("DELETE FROM oe_payment_clock_application WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("Python writes none for this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("and publishes no event")))
}
