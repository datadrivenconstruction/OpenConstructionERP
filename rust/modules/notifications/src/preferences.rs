//! Which events reach a user, and which events there are.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, moment, text::id};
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

const ROWS: &str = concat!(
    "SELECT id, user_id, event_type, channel, enabled, digest, ",
    moment!("created_at"),
    " AS created_at, ",
    moment!("updated_at"),
    " AS updated_at FROM oe_notification_preference WHERE user_id = $1"
);

pub async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let mut rows: Vec<Preference> = sqlx::query_as(ROWS).bind(&user.id).fetch_all(&ctx.pool).await?;
    for row in &mut rows {
        row.id = id(std::mem::take(&mut row.id))?;
    }
    Reply::json(&rows)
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
