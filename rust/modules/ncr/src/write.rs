//! A report that is still open is removed. Python keeps no history of this and publishes no event.

use http::StatusCode;
use oe_core::{Change, Ctx, Events, History, Principal, Refusal, Reply, Rule, Stop, Written, projects};

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("ncr_id")?;
    let (project, status): (String, String) =
        sqlx::query_as("SELECT project_id, status FROM oe_ncr_ncr WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?
            .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "NCR not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status == "closed" || status == "void" {
        let remedy = if status == "closed" { "" } else { " Voiding already takes it out of the open register." };
        let detail = format!("Cannot delete a {status} NCR: it is kept as the quality record.{remedy}");
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    sqlx::query("DELETE FROM oe_ncr_ncr WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("Python writes none for this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("and publishes no event")))
}
