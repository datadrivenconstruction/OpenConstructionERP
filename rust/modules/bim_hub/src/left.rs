//! Removing the models a broken upload left in "processing" without a single element.

use oe_core::{
    Change, Ctx, Events, History, Principal, Reply, Rule, Stop, Written, ask, projects, stored::failed,
};
use serde_json::json;

const REFUSED: Stop = Stop::Forward("Python refuses in its own words");

pub(crate) async fn cleanup_stale(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ask::id(&ctx, "project_id")?.ok_or(REFUSED)?;
    let hours = ask::whole(&ctx, "max_age_hours", 0, 1_000_000)?.unwrap_or(1);
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await.map_err(|_| REFUSED)?;
    let deleted = sqlx::query(
        "DELETE FROM oe_bim_model WHERE project_id = $1 AND status = 'processing' AND element_count = 0 \
         AND created_at < now() - make_interval(hours => $2::int)",
    )
    .bind(&project)
    .bind(hours)
    .execute(change.db())
    .await
    .map_err(failed)?
    .rows_affected();
    let history = History::Silent("Python logs no activity for the cleanup");
    let reply = Reply::json(&json!({ "deleted": deleted }))?;
    Ok(change.done(reply, history, Events::Silent("and publishes no event")))
}
