//! Integrations: the webhooks and connectors of the signed-in user.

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
    Module::new("integrations").get("list_webhooks", "/api/v1/integrations/webhooks/", own, State::On, webhooks).get(
        "list_configs",
        "/api/v1/integrations/configs/",
        own,
        State::On,
        configs,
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

const CONFIGS: &str = concat!(
    "SELECT t.id, t.user_id, t.project_id, t.integration_type, t.name, t.config::text AS config, \
     t.events::text AS events, t.is_active, t.last_triggered_at, t.metadata::text AS metadata, ",
    moment!("t.created_at"),
    " AS created, ",
    moment!("t.updated_at"),
    " AS updated FROM oe_integrations_config t WHERE t.user_id = $1 \
     AND ($2::text IS NULL OR t.integration_type = $2) ORDER BY t.created_at DESC"
);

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

async fn configs(ctx: Ctx, user: Principal) -> Outcome {
    let kind = ctx.query("integration_type").filter(|kind| !kind.is_empty());
    let mut items: Vec<Config> =
        sqlx::query_as(CONFIGS).bind(&user.id).bind(kind).fetch_all(&ctx.pool).await.map_err(failed)?;
    for item in &mut items {
        for (key, value) in &mut item.config.0 {
            // Python lowers more than ASCII before it compares.
            if !key.is_ascii() {
                return Err(Stop::Forward("a setting named outside ASCII"));
            }
            if SECRET_KEYS.contains(&key.to_ascii_lowercase().as_str()) {
                *value = if filled(value) { Value::from("***REDACTED***") } else { Value::Null };
            }
        }
    }
    let total = items.len();
    Reply::json(&json!({"items": items, "total": total}))
}
