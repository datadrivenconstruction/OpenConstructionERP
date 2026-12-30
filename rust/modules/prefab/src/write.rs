//! Taking a unit away, with its production events. Python publishes nothing for it.

use http::StatusCode;
use oe_core::{Change, Ctx, Events, History, Principal, Refusal, Reply, Rule, Stop, Written, projects};

pub(crate) async fn delete_unit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let unit = ctx.id("unit_id")?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_prefab_unit WHERE id = $1 FOR UPDATE")
        .bind(unit)
        .fetch_optional(change.db())
        .await?;
    let project = project.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Prefab unit not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    // The events go with it by the cascade of their table.
    sqlx::query("DELETE FROM oe_prefab_unit WHERE id = $1").bind(unit).execute(change.db()).await?;
    Ok(change.done(
        Reply::nothing(),
        History::Silent("Python writes no history for a unit"),
        Events::Silent("Python publishes nothing"),
    ))
}
