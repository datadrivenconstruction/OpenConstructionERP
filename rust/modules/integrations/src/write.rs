//! What a user changes about their own webhooks and connectors, where no key and no address is sent.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{flag, list, record, stripped},
    json,
    stored::{Record, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, postgres::PgRow};

use crate::{CONFIG, Config, DELIVERY, Delivery, WEBHOOK, Webhook, redact};

const NOBODYS: Stop = Stop::Forward("not a row of this user, which Python says in the reader's language");

pub fn declare(module: Module) -> Module {
    let update = Access::NoProject {
        permission: Some("integrations.update"),
        reason: "the handler checks the owner of the record",
    };
    let delete = Access::NoProject {
        permission: Some("integrations.delete"),
        reason: "the handler checks the owner of the record",
    };
    module
        .write_body(
            "update_integration_config",
            Method::PATCH,
            "/api/v1/integrations/configs/{config_id}",
            update,
            State::On,
            update_config,
        )
        .write(
            "delete_integration_config",
            Method::DELETE,
            "/api/v1/integrations/configs/{config_id}",
            delete,
            State::On,
            delete_config,
        )
        .write_body(
            "update_webhook",
            Method::PATCH,
            "/api/v1/integrations/webhooks/{webhook_id}",
            update,
            State::On,
            update_webhook,
        )
        .write(
            "delete_webhook",
            Method::DELETE,
            "/api/v1/integrations/webhooks/{webhook_id}",
            delete,
            State::On,
            delete_webhook,
        )
        .write(
            "redeliver_webhook_delivery",
            Method::POST,
            "/api/v1/integrations/webhooks/deliveries/{delivery_id}/redeliver/",
            update,
            State::On,
            redeliver,
        )
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python keeps no history of these rows");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

/// The id in the path, of a row the user owns, locked. `sql` answers with the owner.
async fn own<'a>(
    ctx: &'a Ctx,
    user: &Principal,
    change: &mut Change,
    name: &str,
    sql: &'static str,
) -> Result<&'a str, Stop> {
    let id = ctx.id(name)?;
    let owner: Option<String> = sqlx::query_scalar(sql).bind(id).fetch_optional(change.db()).await?;
    if owner.as_deref() == Some(user.id.as_str()) { Ok(id) } else { Err(NOBODYS) }
}

const OWN_CONFIG: &str = "SELECT user_id::text FROM oe_integrations_config WHERE id = $1 FOR UPDATE";
const OWN_WEBHOOK: &str = "SELECT user_id::text FROM oe_integrations_webhook WHERE id = $1 FOR UPDATE";
const OWN_DELIVERY: &str = "SELECT w.user_id::text FROM oe_integrations_delivery d \
     JOIN oe_integrations_webhook w ON w.id = d.webhook_id WHERE d.id = $1 FOR UPDATE OF d";

async fn stored<T>(change: &mut Change, sql: &'static str, id: &str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    sqlx::query_as(sql).bind(id).fetch_one(change.db()).await.map_err(failed)
}

async fn answered<T>(change: &mut Change, sql: &'static str, id: &str) -> Result<Reply, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Serialize + Send + Unpin,
{
    let row: T = stored(change, sql, id).await?;
    Reply::json(&row)
}

/// A field the column takes no `null` for.
fn given<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(Stop::Forward("a null for a column without one")),
        sent => Ok(sent.flatten()),
    }
}

/// `dict[str, Any]` of a schema that strips texts, keys included.
fn settings(value: &Value) -> Option<Record> {
    record(value).filter(|fields| fields.keys().all(|key| key.trim() == key))
}

fn words(value: &Value) -> Option<String> {
    stripped(0, usize::MAX)(value)
}

/// The sent keys on top of the stored ones, when that is another value.
fn put_metadata(update: &mut Update, stored: &Record, sent: Option<Record>) {
    if let Some(sent) = sent {
        let mut merged = stored.clone();
        merged.extend(sent);
        let merged = Value::Object(merged);
        if !json::equal(&Value::Object(stored.clone()), &merged) {
            update.put("metadata", json::dumps(&merged), "::text::json");
        }
    }
}

struct ConfigChange {
    name: Option<String>,
    events: Option<Vec<String>>,
    active: Option<bool>,
    metadata: Option<Record>,
}

impl Input for ConfigChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("config", |_| Some(()))?.sent().is_some() {
            return Err(Stop::Forward("the settings of a connector hold its keys"));
        }
        Ok(Self {
            name: given(fields.get("name", stripped(1, 255))?.sent())?,
            events: given(fields.get("events", list(0, usize::MAX, words))?.sent())?,
            active: given(fields.get("is_active", flag)?.sent())?,
            metadata: given(fields.get("metadata", settings)?.sent())?,
        })
    }
}

async fn update_config(ctx: Ctx, user: Principal, sent: ConfigChange, mut change: Change) -> Result<Written, Stop> {
    let id = own(&ctx, &user, &mut change, "config_id", OWN_CONFIG).await?;
    let before: Config = stored(&mut change, CONFIG, id).await?;
    let mut update = Update::new("oe_integrations_config");
    if let Some(name) = sent.name {
        update.set("name", &before.name, name);
    }
    if let Some(active) = sent.active {
        update.set("is_active", &before.is_active, active);
    }
    if let Some(events) = sent.events
        && events != before.events.0
    {
        let events = Value::Array(events.into_iter().map(Value::String).collect());
        update.put("events", json::dumps(&events), "::text::json");
    }
    put_metadata(&mut update, &before.metadata.0, sent.metadata);
    update.run(id, change.db()).await?;
    let mut row: Config = stored(&mut change, CONFIG, id).await?;
    redact(&mut row)?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

struct WebhookChange {
    name: Option<String>,
    active: Option<bool>,
    metadata: Option<Record>,
}

impl Input for WebhookChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Python passes over a null, and checks an address, a key and event names by rules of its own.
        for name in ["url", "secret", "events"] {
            if fields.get(name, |_| Some(()))?.optional().is_some() {
                return Err(Stop::Forward("Python checks an address, a key and the event names"));
            }
        }
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.optional(),
            active: fields.get("is_active", flag)?.optional(),
            metadata: fields.get("metadata", settings)?.optional(),
        })
    }
}

async fn update_webhook(ctx: Ctx, user: Principal, sent: WebhookChange, mut change: Change) -> Result<Written, Stop> {
    let id = own(&ctx, &user, &mut change, "webhook_id", OWN_WEBHOOK).await?;
    let before: Webhook = stored(&mut change, WEBHOOK, id).await?;
    let mut update = Update::new("oe_integrations_webhook");
    if let Some(name) = sent.name {
        update.set("name", &before.name, name);
    }
    if let Some(active) = sent.active {
        // Switching a tripped endpoint back on starts it clean.
        if active && !before.is_active {
            update.set("failure_count", &before.failure_count, 0);
        }
        update.set("is_active", &before.is_active, active);
    }
    put_metadata(&mut update, &before.metadata.0, sent.metadata);
    update.run(id, change.db()).await?;
    let reply = answered::<Webhook>(&mut change, WEBHOOK, id).await?;
    Ok(done(change, reply))
}

async fn delete_config(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = own(&ctx, &user, &mut change, "config_id", OWN_CONFIG).await?;
    sqlx::query("DELETE FROM oe_integrations_config WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

async fn delete_webhook(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = own(&ctx, &user, &mut change, "webhook_id", OWN_WEBHOOK).await?;
    sqlx::query("DELETE FROM oe_integrations_webhook WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

async fn redeliver(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = own(&ctx, &user, &mut change, "delivery_id", OWN_DELIVERY).await?;
    sqlx::query(
        "UPDATE oe_integrations_delivery SET status = 'pending', attempt = 0, next_retry_at = clock_timestamp(), \
         last_error = '', updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .execute(change.db())
    .await?;
    let reply = answered::<Delivery>(&mut change, DELIVERY, id).await?;
    Ok(done(change, reply))
}
