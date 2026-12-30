//! Recording or retracting that somebody has checked a credential. Python keeps no history of it.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Rule, Stop, Update, Written,
    body::{day, flag, stripped},
    json, projects,
    stored::failed,
};
use serde_json::{Map, Value};

use crate::CredentialResponse;

const REFUSED: Stop = Stop::Forward("Python refuses in its own words");

/// `CredentialVerifyRequest`.
pub(crate) struct Verification {
    verified: bool,
    at: Option<String>,
    note: Option<String>,
}

impl Input for Verification {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            verified: fields.get("verified", flag)?.or(true)?,
            at: fields.get("verified_at", day)?.optional().map(|day| day.to_string()),
            note: fields.get("note", stripped(0, 2000))?.optional().filter(|note| !note.is_empty()),
        })
    }
}

#[derive(sqlx::FromRow)]
struct Held {
    project_id: String,
    verified_at: Option<String>,
    verified_by: Option<String>,
    metadata: Option<String>,
    today: String,
}

pub(crate) async fn verify(
    ctx: Ctx,
    user: Principal,
    input: Verification,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("credential_id")?;
    let held: Option<Held> = sqlx::query_as(concat!(
        "SELECT project_id, verified_at::text AS verified_at, verified_by, metadata::text AS metadata, ",
        "(now() AT TIME ZONE 'UTC')::date::text AS today FROM oe_credentials_credential t WHERE t.id = $1 AND ",
        in_register!(),
        " FOR UPDATE"
    ))
    .bind(id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let held = held.ok_or(REFUSED)?;
    projects::check(&ctx.pool, &held.project_id, &user, Rule::Shared).await.map_err(|_| REFUSED)?;
    let (at, by) = if input.verified {
        let at = input.at.unwrap_or_else(|| held.today.clone());
        // Both are `YYYY-MM-DD`.
        if at > held.today {
            return Err(REFUSED);
        }
        (Some(at), Some(user.id.clone()))
    } else {
        (None, None)
    };
    let mut update = Update::new("oe_credentials_credential");
    if at != held.verified_at {
        update.put("verified_at", at, "::text::date");
    }
    update.set("verified_by", &held.verified_by, by);
    if let Some(note) = input.note {
        let stored = held.metadata.as_deref().and_then(|text| serde_json::from_str::<Value>(text).ok());
        let mut metadata: Map<String, Value> = match stored {
            Some(Value::Object(map)) => map,
            _ => Map::new(),
        };
        if metadata.get("verification_note").and_then(Value::as_str) != Some(note.as_str()) {
            metadata.insert("verification_note".to_string(), Value::from(note));
            update.put("metadata", json::dumps(&Value::Object(metadata)), "::text::json");
        }
    }
    update.run(id, change.db()).await?;
    let row: CredentialResponse = sqlx::query_as(concat!(credential!(), "WHERE t.id = $1"))
        .bind(id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let history = History::Silent("Python logs no activity for a check");
    Ok(change.done(Reply::json(&row)?, history, Events::Silent("and publishes no event")))
}
