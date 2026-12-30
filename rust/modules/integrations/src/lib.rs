//! Integrations: the webhooks of the signed-in user.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, moment,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let own = Access::NoProject { permission: Some("integrations.read"), reason: "only rows of the signed-in user" };
    Module::new("integrations").get("list_webhooks", "/api/v1/integrations/webhooks/", own, State::On, webhooks).get(
        "list_deliveries",
        "/api/v1/integrations/webhooks/{webhook_id}/deliveries/",
        own,
        State::On,
        deliveries,
    )
}

#[derive(Serialize, FromRow)]
struct Webhook {
    id: Id,
    user_id: Id,
    project_id: Option<Id>,
    name: String,
    url: String,
    secret: Option<String>,
    events: Stored<Vec<String>>,
    is_active: bool,
    last_triggered_at: Option<String>,
    last_status_code: Option<i32>,
    failure_count: i32,
    metadata: Stored<Record>,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(rename = "updated")]
    updated_at: String,
}

/// The signing secret never leaves the database; only whether there is one.
const WEBHOOKS: &str = concat!(
    "SELECT t.id, t.user_id, t.project_id, t.name, t.url, \
     CASE WHEN t.secret <> '' THEN '***REDACTED***' END AS secret, t.events::text AS events, t.is_active, \
     t.last_triggered_at, t.last_status_code, t.failure_count, t.metadata::text AS metadata, ",
    moment!("t.created_at"),
    " AS created, ",
    moment!("t.updated_at"),
    " AS updated FROM oe_integrations_webhook t WHERE t.user_id = $1 ORDER BY t.created_at DESC"
);

async fn webhooks(ctx: Ctx, user: Principal) -> Outcome {
    let rows: Vec<Webhook> = sqlx::query_as(WEBHOOKS).bind(&user.id).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}
