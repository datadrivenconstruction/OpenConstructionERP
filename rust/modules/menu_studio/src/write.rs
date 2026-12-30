//! A company removes a template of its own. Python keeps no history of this and publishes no event.

use http::StatusCode;
use oe_core::{Change, Ctx, Events, History, Principal, Refusal, Reply, Stop, Written};

use crate::WORKSPACE;

pub async fn delete(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let gone = sqlx::query("DELETE FROM oe_menu_studio_template WHERE id = $1 AND tenant_id = $2")
        .bind(ctx.id("template_id")?)
        .bind(WORKSPACE)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Template not found").into());
    }
    let history = History::Silent("Python writes none for this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("and publishes no event")))
}
