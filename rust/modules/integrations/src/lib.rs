//! Integrations: the webhooks of the signed-in user and what was delivered to them.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, moment,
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

#[derive(Serialize, FromRow)]
struct Delivery {
    id: Id,
    webhook_id: Id,
    event_type: String,
    payload: Stored<Record>,
    status_code: Option<i32>,
    response_body: Option<String>,
    duration_ms: Option<i32>,
    attempt: i32,
    next_retry_at: Option<String>,
    status: String,
    last_error: String,
    #[sqlx(rename = "created")]
    created_at: String,
}

const DELIVERIES: &str = concat!(
    "SELECT t.id, t.webhook_id, t.event_type, t.payload::text AS payload, t.status_code, t.response_body, \
     t.duration_ms, t.attempt, ",
    moment!("t.next_retry_at"),
    " AS next_retry_at, t.status, t.last_error, ",
    moment!("t.created_at"),
    " AS created FROM oe_integrations_delivery t WHERE t.webhook_id = $1 ORDER BY t.created_at DESC LIMIT 50"
);

async fn deliveries(ctx: Ctx, user: Principal) -> Outcome {
    let webhook = ctx.id("webhook_id")?;
    let own: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_integrations_webhook WHERE id = $1 AND user_id = $2")
        .bind(webhook)
        .bind(&user.id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    own.ok_or(Stop::Forward("Python says what was not found"))?;
    let rows: Vec<Delivery> = sqlx::query_as(DELIVERIES).bind(webhook).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}
