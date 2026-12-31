//! What happened to a guest link. The links themselves carry the secret of the guest, and taking one
//! back notes the address of the caller, so both stay in Python.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop, ask, projects,
    stored::{Id, failed},
};
use serde::Serialize;

/// Python reads no more of the log than this, and counts what it read.
const READ: i64 = 500;

#[derive(sqlx::FromRow, Serialize)]
struct LinkEvent {
    id: Id,
    action: String,
    target_kind: Option<String>,
    target_id: Option<String>,
    guest_name: Option<String>,
    guest_email: Option<String>,
    created_at: String,
}

#[derive(Serialize)]
struct LinkEvents {
    items: Vec<LinkEvent>,
    total: i64,
    offset: i64,
    limit: i64,
}

pub async fn events(ctx: Ctx, user: Principal) -> Outcome {
    let link = ctx.id("link_id")?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, READ)?.unwrap_or(READ);
    let project: Option<String> = sqlx::query_scalar(
        "SELECT project_id::text FROM oe_documents_share_link \
         WHERE id::text = $1 AND scope = 'issue_set' AND project_id IS NOT NULL",
    )
    .bind(link)
    .fetch_optional(&ctx.pool)
    .await?;
    let project = project.ok_or(Stop::Forward("no such link"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let total: i64 =
        sqlx::query_scalar("SELECT least(count(*), $2) FROM oe_documents_share_link_event WHERE link_id::text = $1")
            .bind(link)
            .bind(READ)
            .fetch_one(&ctx.pool)
            .await?;
    let items: Vec<LinkEvent> = sqlx::query_as(concat!(
        "SELECT v.id, v.action, v.target_kind, v.target_id, v.guest_name, v.guest_email, ",
        oe_core::moment!("v.created_at"),
        " AS created_at FROM oe_documents_share_link_event v WHERE v.link_id::text = $1 ",
        "ORDER BY v.created_at DESC, v.id OFFSET $2 LIMIT $3"
    ))
    .bind(link)
    .bind(offset)
    .bind(limit.min(READ.saturating_sub(offset)).max(0))
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&LinkEvents { items, total, offset, limit })
}
