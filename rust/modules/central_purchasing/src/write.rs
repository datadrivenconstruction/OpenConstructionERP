//! Taking a bundle back. The module keeps no history and tells nobody.

use http::StatusCode;
use oe_core::{Change, Ctx, Events, History, Principal, Refusal, Reply, Stop, Written};

use crate::catalog::{hidden, open};

const LOCKED: &str = "SELECT created_by, status FROM oe_central_purchasing_bundle WHERE id = $1 FOR UPDATE";

pub(crate) async fn delete_bundle(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let bundle = ctx.id("bundle_id")?;
    let row: Option<(Option<String>, String)> = sqlx::query_as(LOCKED).bind(bundle).fetch_optional(change.db()).await?;
    let (creator, status) = row.ok_or_else(hidden)?;
    open(&ctx, &user, bundle, creator.as_deref()).await?;
    if status == "awarded" {
        return Err(Refusal::new(StatusCode::CONFLICT, "An awarded bundle cannot be deleted").into());
    }
    // Projects, lines, shares and splits go with it by the cascades of the tables.
    sqlx::query("DELETE FROM oe_central_purchasing_bundle WHERE id = $1").bind(bundle).execute(change.db()).await?;
    Ok(change.done(
        Reply::nothing(),
        History::Silent("Python writes no history for a bundle"),
        Events::Silent("Python publishes nothing"),
    ))
}
