//! Which events reach a user, and which events there are.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Outcome, Principal, Reply, Stop, Update, Written,
    body::{flag, stripped},
    moment, new_id,
    text::id,
};
use serde::{Deserialize, Serialize};

#[derive(sqlx::FromRow, Serialize)]
struct Preference {
    id: String,
    user_id: String,
    event_type: String,
    channel: String,
    enabled: bool,
    digest: String,
    created_at: String,
    updated_at: String,
}

macro_rules! columns {
    () => {
        concat!(
            "SELECT id, user_id, event_type, channel, enabled, digest, ",
            moment!("created_at"),
            " AS created_at, ",
            moment!("updated_at"),
            " AS updated_at FROM oe_notification_preference"
        )
    };
}

const ROWS: &str = concat!(columns!(), " WHERE user_id = $1");
const ONE: &str = concat!(columns!(), " WHERE id = $1");

pub async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let mut rows: Vec<Preference> = sqlx::query_as(ROWS).bind(&user.id).fetch_all(&ctx.pool).await?;
    for row in &mut rows {
        row.id = id(std::mem::take(&mut row.id))?;
    }
    Reply::json(&rows)
}

const CHANNELS: [&str; 9] = ["email", "inapp", "webhook", "telegram", "slack", "teams", "discord", "whatsapp", "none"];
const DIGESTS: [&str; 3] = ["realtime", "hourly", "daily"];

pub struct Choice {
    event_type: String,
    channel: String,
    enabled: bool,
    digest: String,
}

impl Input for Choice {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let one = |allowed: &'static [&'static str]| {
            move |value: &serde_json::Value| stripped(0, 80)(value).filter(|text| allowed.contains(&text.as_str()))
        };
        Ok(Self {
            event_type: fields.get("event_type", stripped(1, 80))?.required()?,
            channel: fields.get("channel", one(&CHANNELS))?.required()?,
            enabled: fields.get("enabled", flag)?.or(true)?,
            digest: fields.get("digest", one(&DIGESTS))?.or("realtime".into())?,
        })
    }
}

pub async fn set(_: Ctx, user: Principal, new: Choice, mut change: Change) -> Result<Written, Stop> {
    let found: Option<(String, bool, String)> = sqlx::query_as(
        "SELECT id, enabled, digest FROM oe_notification_preference \
          WHERE user_id = $1 AND event_type = $2 AND channel = $3 FOR UPDATE",
    )
    .bind(&user.id)
    .bind(&new.event_type)
    .bind(&new.channel)
    .fetch_optional(change.db())
    .await?;
    let row = match found {
        Some((row, enabled, digest)) => {
            let mut update = Update::new("oe_notification_preference");
            update.set("enabled", &enabled, new.enabled);
            update.set("digest", &digest, new.digest.clone());
            update.run(&row, change.db()).await?;
            row
        }
        None => {
            let row = new_id();
            sqlx::query(
                "INSERT INTO oe_notification_preference \
                        (id, created_at, updated_at, user_id, event_type, channel, enabled, digest) \
                 SELECT $1, t, t, $2, $3, $4, $5, $6 FROM clock_timestamp() t",
            )
            .bind(&row)
            .bind(&user.id)
            .bind(&new.event_type)
            .bind(&new.channel)
            .bind(new.enabled)
            .bind(&new.digest)
            .execute(change.db())
            .await?;
            row
        }
    };
    let mut kept: Preference = sqlx::query_as(ONE).bind(&row).fetch_one(change.db()).await?;
    kept.id = id(kept.id)?;
    let reply = Reply::json(&kept)?;
    Ok(change.done(
        reply,
        History::Silent("preferences keep no history"),
        Events::Silent("nor do they publish an event"),
    ))
}

/// `KNOWN_EVENT_TYPES` of the Python service. The comparison fails when the two differ.
const EVENT_TYPES: &str = include_str!("event_types.json");

#[derive(Deserialize, Serialize)]
struct EventType<'a> {
    event_type: &'a str,
    module: &'a str,
    description: &'a str,
}

pub async fn event_types(_: Ctx, _: Principal) -> Outcome {
    let all: Vec<EventType> =
        serde_json::from_str(EVENT_TYPES).map_err(|_| Stop::Forward("the event types are not readable"))?;
    Reply::json(&all)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_event_types_are_readable() {
        assert!(serde_json::from_str::<Vec<EventType>>(EVENT_TYPES).unwrap().len() > 50);
    }
}
