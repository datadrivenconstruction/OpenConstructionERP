//! Credit lines, guarantees and linked documents that are removed. The register keeps its own history
//! in `oe_guarantees_event`, so nothing goes into the activity log, and none of these publishes.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, History, Principal, Refusal, Reply, Stop, Written, json, new_id,
    stored::{Id, failed},
};
use serde_json::json;

fn done(change: Change) -> Written {
    let history = History::Silent("Python logs no activity for guarantees");
    change.done(Reply::nothing(), history, Events::Silent("and publishes no event for a removal"))
}

pub(crate) fn missing(text: &'static str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, text).into()
}

/// The guarantees keep their history and stop counting against a line that is gone.
pub(crate) async fn delete_facility(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let facility = ctx.id("facility_id")?;
    let found: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_guarantees_facility WHERE id = $1 FOR UPDATE")
        .bind(facility)
        .fetch_optional(change.db())
        .await?;
    found.ok_or_else(|| missing("Credit line not found"))?;
    sqlx::query(
        "UPDATE oe_guarantees_guarantee SET facility_id = NULL, updated_at = clock_timestamp() \
         WHERE facility_id = $1",
    )
    .bind(facility)
    .execute(change.db())
    .await?;
    sqlx::query("DELETE FROM oe_guarantees_facility WHERE id = $1").bind(facility).execute(change.db()).await?;
    Ok(done(change))
}

/// The guarantee in the path, locked until the change is done: its status and its contract security.
pub(crate) async fn locked(ctx: &Ctx, change: &mut Change) -> Result<(String, Option<Id>), Stop> {
    sqlx::query_as(
        "SELECT status, contract_security_id FROM oe_guarantees_guarantee WHERE id = $1 AND project_id = $2 \
         FOR UPDATE",
    )
    .bind(ctx.id("guarantee_id")?)
    .bind(ctx.project()?)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?
    .ok_or_else(|| missing("Guarantee not found"))
}

/// The history and the linked documents go with the guarantee, by their foreign keys.
pub(crate) async fn delete_guarantee(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let (status, security) = locked(&ctx, &mut change).await?;
    if !matches!(status.as_str(), "draft" | "requested") {
        let text = "Only a draft or requested guarantee can be deleted; release it";
        return Err(Refusal::new(StatusCode::CONFLICT, text).into());
    }
    if let Some(security) = security {
        sqlx::query("DELETE FROM oe_contracts_security WHERE id = $1").bind(security.0).execute(change.db()).await?;
    }
    sqlx::query("DELETE FROM oe_guarantees_guarantee WHERE id = $1")
        .bind(ctx.id("guarantee_id")?)
        .execute(change.db())
        .await?;
    Ok(done(change))
}

/// The register notes who took the document away.
pub(crate) async fn unlink_document(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (guarantee, document) = (ctx.id("guarantee_id")?, ctx.id("document_id")?);
    locked(&ctx, &mut change).await?;
    let gone = sqlx::query(
        "DELETE FROM oe_guarantees_document WHERE id = (SELECT id FROM oe_guarantees_document \
         WHERE guarantee_id = $1 AND document_id = $2 LIMIT 1)",
    )
    .bind(guarantee)
    .bind(document)
    .execute(change.db())
    .await?;
    if gone.rows_affected() == 0 {
        return Err(missing("Document not linked"));
    }
    sqlx::query(
        "INSERT INTO oe_guarantees_event (id, created_at, updated_at, guarantee_id, action, changes, actor_id) \
         SELECT $1, t, t, $2, 'document_unlinked', $3::text::json, $4 FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(guarantee)
    .bind(json::dumps(&json!({"document_id": document})))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    Ok(done(change))
}
