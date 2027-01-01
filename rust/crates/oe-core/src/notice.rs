//! A message in the notification centre: `NotificationService.create`.

use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::{Event, Stop, json::dumps, new_id};

/// What one user is told. The keys are texts of the interface, which the browser fills in.
#[derive(Debug, Clone)]
pub struct Notice<'a> {
    pub kind: &'a str,
    pub about: (&'a str, &'a str),
    pub title: &'a str,
    pub body: &'a str,
    pub words: Map<String, Value>,
    pub link: Option<String>,
}

/// Write the message and return the event Python publishes for it.
pub async fn tell(db: &mut PgConnection, user: &str, notice: Notice<'_>) -> Result<Event, Stop> {
    tell_with(db, user, notice, Map::new()).await
}

/// The same for a caller that passes `metadata`. The event does not carry it, as in Python.
pub async fn tell_with(
    db: &mut PgConnection,
    user: &str,
    notice: Notice<'_>,
    metadata: Map<String, Value>,
) -> Result<Event, Stop> {
    let id = new_id();
    let (entity_type, entity_id) = notice.about;
    let words = Value::Object(notice.words);
    sqlx::query(
        "INSERT INTO oe_notifications_notification (id, created_at, updated_at, user_id, notification_type, \
         entity_type, entity_id, title_key, body_key, body_context, action_url, is_read, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8::text::json, $9, false, $10::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(user)
    .bind(notice.kind)
    .bind(entity_type)
    .bind(entity_id)
    .bind(notice.title)
    .bind(notice.body)
    .bind(dumps(&words))
    .bind(&notice.link)
    .bind(dumps(&Value::Object(metadata)))
    .execute(db)
    .await?;
    let object = format!("notification:{id}");
    let data = json!({
        "notification_id": id,
        "user_id": user,
        "notification_type": notice.kind,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "title_key": notice.title,
        "body_key": notice.body,
        "body_context": words,
        "action_url": notice.link,
    });
    Ok(Event { name: "notifications.notification.created", source_module: "oe_notifications", object, data })
}
