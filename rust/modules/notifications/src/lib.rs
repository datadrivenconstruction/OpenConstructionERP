//! Notifications: the bell, its list and its unread counter.

mod digest;
mod preferences;
mod text;

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, History, Module, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State,
    Stop, Written, json::record, moment,
};
use serde::Serialize;
use serde_json::{Map, Value, json};

#[must_use]
pub fn module() -> Module {
    Module::new("notifications")
        .get("unread_count", "/api/v1/notifications/unread-count/", Access::SignedIn, State::On, unread_count)
        .get("list", "/api/v1/notifications/", Access::SignedIn, State::On, list)
        .get("list_without_slash", "/api/v1/notifications", Access::SignedIn, State::On, list)
        .get("preferences", "/api/v1/notifications/preferences/", Access::SignedIn, State::On, preferences::list)
        .get("event_types", "/api/v1/notifications/event-types/", Access::SignedIn, State::On, preferences::event_types)
        .get("digest_settings", "/api/v1/notifications/digest/settings/", Access::SignedIn, State::On, digest::own)
        .get(
            "project_digest",
            "/api/v1/notifications/digest/projects/{project_id}/",
            Access::Project { permission: Some("projects.read"), rule: Rule::Shared },
            State::On,
            digest::of_project,
        )
        .write_body(
            "set_preference",
            Method::POST,
            "/api/v1/notifications/preferences/",
            Access::NoProject { permission: None, reason: "only a row of the signed-in user is changed" },
            State::On,
            preferences::set,
        )
        .write(
            "mark_read",
            Method::POST,
            "/api/v1/notifications/{notification_id}/read/",
            Access::NoProject { permission: None, reason: "only a row of the signed-in user is changed" },
            State::Off,
            mark_read,
        )
        .write(
            "mark_all_read",
            Method::POST,
            "/api/v1/notifications/read-all/",
            Access::NoProject { permission: None, reason: "only rows of the signed-in user are changed" },
            State::On,
            mark_all_read,
        )
        .write(
            "delete_notification",
            Method::DELETE,
            "/api/v1/notifications/{notification_id}",
            Access::NoProject { permission: None, reason: "only a row of the signed-in user is changed" },
            State::On,
            delete_notification,
        )
}

async fn mark_read(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("notification_id")?;
    let done = sqlx::query(
        "UPDATE oe_notifications_notification SET is_read = TRUE, read_at = t, updated_at = t \
         FROM clock_timestamp() t WHERE id = $1 AND user_id = $2 AND is_read IS FALSE",
    )
    .bind(id)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    if done.rows_affected() == 0 {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Notification not found or already read").into());
    }
    let event = Event {
        name: "notifications.notification.read",
        source_module: "oe_notifications",
        object: format!("notification:{id}"),
        data: json!({"notification_id": id, "user_id": user.id}),
    };
    let reply = Reply::json(&json!({"success": true}))?;
    Ok(change.done(reply, History::Silent("Python keeps no history of what was read"), Events::Send(vec![event])))
}

async fn mark_all_read(_ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let count = sqlx::query(
        "UPDATE oe_notifications_notification SET is_read = TRUE, read_at = t, updated_at = t \
         FROM clock_timestamp() t WHERE user_id = $1 AND is_read IS FALSE",
    )
    .bind(&user.id)
    .execute(change.db())
    .await?
    .rows_affected();
    // Python announces nothing when nothing was unread.
    let events = if count == 0 {
        Events::Silent("nothing was unread")
    } else {
        Events::Send(vec![Event {
            name: "notifications.notification.bulk_read",
            source_module: "oe_notifications",
            object: format!("user:{}", user.id),
            data: json!({"user_id": user.id, "count": count}),
        }])
    };
    let reply = Reply::json(&json!({"marked_read": count}))?;
    Ok(change.done(reply, History::Silent("Python keeps no history of what was read"), events))
}

async fn delete_notification(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("notification_id")?;
    let done = sqlx::query("DELETE FROM oe_notifications_notification WHERE id = $1 AND user_id = $2")
        .bind(id)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    if done.rows_affected() == 0 {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Notification not found").into());
    }
    let event = Event {
        name: "notifications.notification.deleted",
        source_module: "oe_notifications",
        object: format!("notification:{id}"),
        data: json!({"notification_id": id, "user_id": user.id}),
    };
    Ok(change.done(
        Reply::nothing(),
        History::Silent("Python keeps no history of notifications"),
        Events::Send(vec![event]),
    ))
}

#[derive(Serialize)]
struct UnreadCount {
    count: i64,
}

async fn unread_count(ctx: Ctx, user: Principal) -> Outcome {
    let count = sqlx::query_scalar(
        "SELECT count(*) FROM oe_notifications_notification WHERE user_id = $1 AND is_read IS FALSE",
    )
    .bind(&user.id)
    .fetch_one(&ctx.pool)
    .await?;
    Reply::json(&UnreadCount { count })
}

#[derive(sqlx::FromRow)]
struct Row {
    id: String,
    notification_type: String,
    entity_type: Option<String>,
    entity_id: Option<String>,
    title_key: String,
    body_key: Option<String>,
    body_context: String,
    action_url: Option<String>,
    is_read: bool,
    read_at: Option<String>,
    metadata: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Item<'a> {
    id: String,
    user_id: &'a str,
    notification_type: String,
    entity_type: Option<String>,
    entity_id: Option<String>,
    title_key: String,
    title_default: String,
    body_key: Option<String>,
    body_default: String,
    body_context: Map<String, Value>,
    action_url: Option<String>,
    icon_category: &'static str,
    is_read: bool,
    read_at: Option<String>,
    metadata: Map<String, Value>,
    created_at: String,
    updated_at: String,
}

impl<'a> Item<'a> {
    fn new(row: Row, user_id: &'a str, locale: &str) -> Result<Self, Stop> {
        let id = oe_core::text::id(row.id)?;
        let body_context = record(&row.body_context)?;
        let due = body_context.get("due_date_iso");
        if due.is_some_and(|due| !due.is_null() && due != "") {
            return Err(Stop::Forward("a due date is written in the reader's date format"));
        }
        let title_key = text::current_key(row.title_key, "title");
        let body_key = row.body_key.map(|key| text::current_key(key, "body"));
        Ok(Self {
            title_default: text::render(&title_key, &body_context, locale)?,
            body_default: text::render(body_key.as_deref().unwrap_or_default(), &body_context, locale)?,
            icon_category: text::icon(&row.notification_type)?,
            metadata: record(&row.metadata)?,
            id,
            user_id,
            notification_type: row.notification_type,
            entity_type: row.entity_type,
            entity_id: row.entity_id,
            title_key,
            body_key,
            body_context,
            action_url: row.action_url,
            is_read: row.is_read,
            read_at: row.read_at,
            created_at: row.created_at,
            updated_at: row.updated_at,
        })
    }
}

#[derive(Serialize)]
struct List<'a> {
    items: Vec<Item<'a>>,
    total: i64,
    unread_count: i64,
}

#[derive(sqlx::FromRow)]
struct Summary {
    locale: Option<String>,
    total: i64,
    unread: i64,
}

const SUMMARY: &str = "\
    SELECT (SELECT locale FROM oe_users_user WHERE id = $1) AS locale, \
           count(*) FILTER (WHERE $2::bool IS NULL OR is_read = $2) AS total, \
           count(*) FILTER (WHERE NOT is_read) AS unread \
      FROM oe_notifications_notification WHERE user_id = $1";

/// `n.created_at` in the order is the column and not the text of the same name.
const ROWS: &str = concat!(
    "SELECT n.id, n.notification_type, n.entity_type, n.entity_id, n.title_key, n.body_key, ",
    "n.body_context::text AS body_context, n.action_url, n.is_read, n.metadata::text AS metadata, ",
    moment!("read_at"),
    " AS read_at, ",
    moment!("created_at"),
    " AS created_at, ",
    moment!("updated_at"),
    " AS updated_at FROM oe_notifications_notification n WHERE n.user_id = $1 AND ($2::bool IS NULL OR n.is_read = $2) ",
    "ORDER BY n.created_at DESC LIMIT $3 OFFSET $4"
);

fn flag(value: Option<&str>) -> Result<Option<bool>, Stop> {
    match value {
        None => Ok(None),
        Some("true" | "1") => Ok(Some(true)),
        Some("false" | "0") => Ok(Some(false)),
        Some(_) => Err(Stop::Forward("another way to write a yes or no")),
    }
}

async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let is_read = flag(ctx.query("is_read"))?;
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?;
    let summary: Summary = sqlx::query_as(SUMMARY).bind(&user.id).bind(is_read).fetch_one(&ctx.pool).await?;
    let rows: Vec<Row> = sqlx::query_as(ROWS)
        .bind(&user.id)
        .bind(is_read)
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await?;
    let locale = summary.locale.as_deref().unwrap_or_default();
    let items = rows.into_iter().map(|row| Item::new(row, &user.id, locale)).collect::<Result<_, _>>()?;
    Reply::json(&List { items, total: summary.total, unread_count: summary.unread })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn row(title: &str, body: Option<&str>, context: &str, metadata: &str) -> Row {
        Row {
            id: "0b9d0c52-6f0b-4b38-8b1e-0d8a3f0d9a11".into(),
            notification_type: "rfi_assigned".into(),
            entity_type: None,
            entity_id: None,
            title_key: title.into(),
            body_key: body.map(Into::into),
            body_context: context.into(),
            action_url: None,
            is_read: false,
            read_at: None,
            metadata: metadata.into(),
            created_at: "c".into(),
            updated_at: "u".into(),
        }
    }

    #[test]
    fn an_early_row() {
        let old = "notifications.rfi.assigned";
        let item = Item::new(row(old, Some(old), r#"{"title": "Tür", "code": "R-1"}"#, "{}"), "me", "en").unwrap();
        assert_eq!((item.title_key.as_str(), item.icon_category), ("notifications.rfi.assigned.title", "warning"));
        assert_eq!(item.body_key.as_deref(), Some("notifications.rfi.assigned.body"));
        assert!(item.body_default.contains("R-1") && item.body_default.contains("Tür"), "{}", item.body_default);
        assert_eq!(serde_json::to_string(&item.body_context).unwrap(), r#"{"title":"Tür","code":"R-1"}"#);
    }

    #[test]
    fn a_row_without_a_body() {
        let item = Item::new(row("made.up", None, "{}", "{}"), "me", "").unwrap();
        assert_eq!((item.title_default.as_str(), item.body_default.as_str(), item.body_key), ("made.up", "", None));
    }

    #[test]
    fn rows_left_to_python() {
        for (context, metadata) in [
            (r#"{"due_date_iso": "2026-10-10"}"#, "{}"),
            (r#"{"amount": 1.5}"#, "{}"),
            ("[]", "{}"),
            ("null", "{}"),
            ("{}", "null"),
            ("{}", "[]"),
        ] {
            assert!(Item::new(row("t", None, context, metadata), "me", "en").is_err(), "{context} {metadata}");
        }
        assert!(Item::new(row("t", None, r#"{"due_date_iso": null}"#, "{}"), "me", "en").is_ok());
    }

    #[test]
    fn flags() {
        assert_eq!(flag(None).unwrap(), None);
        assert_eq!((flag(Some("true")).unwrap(), flag(Some("0")).unwrap()), (Some(true), Some(false)));
        for other in ["", "True", "yes", "2"] {
            assert!(flag(Some(other)).is_err(), "{other}");
        }
    }
}
