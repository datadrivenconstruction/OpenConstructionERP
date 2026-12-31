//! Integrations: the webhooks and connectors of the signed-in user and what was delivered to the webhooks.

mod write;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, moment,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let own = Access::NoProject { permission: Some("integrations.read"), reason: "only rows of the signed-in user" };
    let module = Module::new("integrations")
        .get("list_webhooks", "/api/v1/integrations/webhooks/", own, State::On, webhooks)
        .get("list_deliveries", "/api/v1/integrations/webhooks/{webhook_id}/deliveries/", own, State::On, deliveries)
        .get("list_configs", "/api/v1/integrations/configs/", own, State::On, configs);
    write::declare(module)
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
macro_rules! webhooks {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, t.user_id, t.project_id, t.name, t.url, \
             CASE WHEN t.secret <> '' THEN '***REDACTED***' END AS secret, t.events::text AS events, t.is_active, \
             t.last_triggered_at, t.last_status_code, t.failure_count, t.metadata::text AS metadata, ",
            moment!("t.created_at"),
            " AS created, ",
            moment!("t.updated_at"),
            " AS updated FROM oe_integrations_webhook t ",
            $tail
        )
    };
}
const WEBHOOKS: &str = webhooks!("WHERE t.user_id = $1 ORDER BY t.created_at DESC");
const WEBHOOK: &str = webhooks!("WHERE t.id = $1");

async fn webhooks(ctx: Ctx, user: Principal) -> Outcome {
    let rows: Vec<Webhook> = sqlx::query_as(WEBHOOKS).bind(&user.id).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

/// Keys of a connector's settings whose values never leave the server.
const SECRET_KEYS: [&str; 11] = [
    "webhook_url",
    "bot_token",
    "access_token",
    "api_key",
    "api_token",
    "secret",
    "client_secret",
    "smtp_password",
    "password",
    "phone_number_id",
    "auth_token",
];

#[derive(Serialize, FromRow)]
struct Config {
    id: Id,
    user_id: Id,
    project_id: Option<Id>,
    integration_type: String,
    name: String,
    config: Stored<Record>,
    events: Stored<Vec<String>>,
    is_active: bool,
    last_triggered_at: Option<String>,
    metadata: Stored<Record>,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(rename = "updated")]
    updated_at: String,
}

macro_rules! configs {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, t.user_id, t.project_id, t.integration_type, t.name, t.config::text AS config, \
             t.events::text AS events, t.is_active, t.last_triggered_at, t.metadata::text AS metadata, ",
            moment!("t.created_at"),
            " AS created, ",
            moment!("t.updated_at"),
            " AS updated FROM oe_integrations_config t ",
            $tail
        )
    };
}
const CONFIGS: &str =
    configs!("WHERE t.user_id = $1 AND ($2::text IS NULL OR t.integration_type = $2) ORDER BY t.created_at DESC");
const CONFIG: &str = configs!("WHERE t.id = $1");

/// Python's truth of a JSON value.
fn filled(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(value) => *value,
        Value::Number(value) => value.as_f64() != Some(0.0),
        Value::String(value) => !value.is_empty(),
        Value::Array(value) => !value.is_empty(),
        Value::Object(value) => !value.is_empty(),
    }
}

/// Put a marker where a secret of the connector's settings was.
fn redact(item: &mut Config) -> Result<(), Stop> {
    for (key, value) in &mut item.config.0 {
        // Python lowers more than ASCII before it compares.
        if !key.is_ascii() {
            return Err(Stop::Forward("a setting named outside ASCII"));
        }
        if SECRET_KEYS.contains(&key.to_ascii_lowercase().as_str()) {
            *value = if filled(value) { Value::from("***REDACTED***") } else { Value::Null };
        }
    }
    Ok(())
}

async fn configs(ctx: Ctx, user: Principal) -> Outcome {
    let kind = ctx.query("integration_type").filter(|kind| !kind.is_empty());
    let mut items: Vec<Config> =
        sqlx::query_as(CONFIGS).bind(&user.id).bind(kind).fetch_all(&ctx.pool).await.map_err(failed)?;
    for item in &mut items {
        redact(item)?;
    }
    let total = items.len();
    Reply::json(&json!({"items": items, "total": total}))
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

macro_rules! deliveries {
    ($tail:literal) => {
        concat!(
            "SELECT d.id, d.webhook_id, d.event_type, d.payload::text AS payload, d.status_code, d.response_body, ",
            "d.duration_ms, d.attempt, ",
            moment!("d.next_retry_at"),
            " AS next_retry_at, d.status, d.last_error, ",
            moment!("d.created_at"),
            " AS created FROM oe_integrations_delivery d ",
            $tail
        )
    };
}
const DELIVERIES: &str = deliveries!("WHERE d.webhook_id = $1 ORDER BY d.created_at DESC LIMIT 50");
const DELIVERY: &str = deliveries!("WHERE d.id = $1");

async fn deliveries(ctx: Ctx, user: Principal) -> Outcome {
    let webhook = ctx.id("webhook_id")?;
    let owner: Option<String> = sqlx::query_scalar("SELECT user_id::text FROM oe_integrations_webhook WHERE id = $1")
        .bind(webhook)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    if owner.as_deref() != Some(user.id.as_str()) {
        return Err(Stop::Forward("no webhook of this user, which Python says in the reader's language"));
    }
    let rows: Vec<Delivery> = sqlx::query_as(DELIVERIES).bind(webhook).fetch_all(&ctx.pool).await.map_err(failed)?;
    // Python refuses to answer a row whose status it does not know.
    if rows.iter().any(|row| !["pending", "delivered", "retrying", "dead"].contains(&row.status.as_str())) {
        return Err(Stop::Forward("a delivery status Python does not know"));
    }
    Reply::json(&rows)
}
