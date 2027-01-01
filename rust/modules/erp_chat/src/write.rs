//! Opening and removing a chat, and rating an answer. Nothing here calls a model.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop,
    Update, Written,
    body::{id, text},
    moment, new_id, projects,
    stored::failed,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

const NAME: &str = "oe_erp_chat";

pub fn declare(module: Module) -> Module {
    let own = Access::NoProject { permission: None, reason: "only the chats of the signed-in user are changed" };
    module
        .write_body("create_session", Method::POST, "/api/v1/erp-chat/sessions/", own, State::On, create_session)
        .write(
            "delete_session",
            Method::DELETE,
            "/api/v1/erp-chat/sessions/{session_id}/",
            own,
            State::On,
            delete_session,
        )
        .write_body(
            "submit_message_feedback",
            Method::POST,
            "/api/v1/erp-chat/messages/{message_id}/feedback/",
            own,
            State::On,
            submit_message_feedback,
        )
}

/// A chat without a document. One about a document is opened by Python, which knows the kinds.
struct Opening {
    project_id: Option<String>,
    title: String,
}

impl Input for Opening {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("document_kind", text(0, 32))?.optional().is_some() {
            return Err(Stop::Forward("a chat about a document"));
        }
        // Checked and then dropped, as Python does without a kind.
        fields.get("document_id", text(0, 64))?;
        fields.get("document_version", text(0, 32))?;
        Ok(Self {
            project_id: fields.get("project_id", id)?.optional().map(|id| id.to_lowercase()),
            title: fields.get("title", text(0, 255))?.or("New Chat".to_owned())?,
        })
    }
}

#[derive(Serialize)]
struct Session {
    id: String,
    user_id: String,
    project_id: Option<String>,
    title: String,
    document_kind: Option<String>,
    document_id: Option<String>,
    document_version: Option<String>,
    message_count: Option<i64>,
    created_at: String,
    updated_at: String,
}

const OPEN_SESSION: &str = concat!(
    "INSERT INTO oe_erp_chat_session AS t (id, user_id, project_id, title, metadata) \
     VALUES ($1, $2, $3, $4, '{}') RETURNING ",
    moment!("t.created_at"),
    ", ",
    moment!("t.updated_at")
);

async fn create_session(ctx: Ctx, user: Principal, new: Opening, mut change: Change) -> Result<Written, Stop> {
    if let Some(project) = &new.project_id {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let id = new_id();
    let (created_at, updated_at): (String, String) = sqlx::query_as(OPEN_SESSION)
        .bind(&id)
        .bind(&user.id)
        .bind(&new.project_id)
        .bind(&new.title)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let reply = Reply::json(&Session {
        id,
        user_id: user.id.clone(),
        project_id: new.project_id,
        title: new.title,
        document_kind: None,
        document_id: None,
        document_version: None,
        message_count: None,
        created_at,
        updated_at,
    })?
    .created();
    let history = History::Silent("chats have no history");
    Ok(change.done(reply, history, Events::Silent("and opening one publishes no event")))
}

async fn delete_session(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("session_id")?;
    let found: Option<Option<String>> =
        sqlx::query_scalar("SELECT project_id FROM oe_erp_chat_session WHERE id = $1 AND user_id = $2 FOR UPDATE")
            .bind(id)
            .bind(&user.id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let Some(project) = found else {
        let message = ctx.texts("locales")?.say("api_errors.chat_session_not_found", &[])?;
        return Err(Refusal::new(StatusCode::NOT_FOUND, message).into());
    };
    let messages: Vec<String> = sqlx::query_scalar("SELECT id FROM oe_erp_chat_message WHERE session_id = $1")
        .bind(id)
        .fetch_all(change.db())
        .await
        .map_err(failed)?;
    // Messages and their ratings go by the foreign keys.
    sqlx::query("DELETE FROM oe_erp_chat_session WHERE id = $1").bind(id).execute(change.db()).await?;
    let events = messages
        .iter()
        .map(|message| Event {
            name: "erp_chat.message.deleted",
            source_module: NAME,
            object: format!("erp_chat_message:{message}"),
            data: json!({"message_id": message, "session_id": id, "project_id": project}),
        })
        .collect();
    let history = History::Silent("chats have no history");
    Ok(change.done(Reply::nothing(), history, Events::Send(events)))
}

struct Verdict {
    rating: i32,
    comment: Option<String>,
}

/// `Literal[-1, 1]`
fn rating(value: &Value) -> Option<i32> {
    match value.as_i64()? {
        -1 => Some(-1),
        1 => Some(1),
        _ => None,
    }
}

impl Input for Verdict {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            rating: fields.get("rating", rating)?.required()?,
            comment: fields.get("comment", text(0, 2000))?.optional(),
        })
    }
}

#[derive(Serialize, FromRow)]
struct Feedback {
    id: String,
    message_id: String,
    user_id: Option<String>,
    rating: i32,
    comment: Option<String>,
    created_at: String,
    updated_at: String,
}

const RATED: &str = concat!(
    "SELECT t.id, t.message_id, t.user_id, t.rating, t.comment, ",
    moment!("t.created_at"),
    " AS created_at, ",
    moment!("t.updated_at"),
    " AS updated_at FROM oe_erp_chat_turn_feedback t WHERE t.message_id = $1 AND t.user_id = $2 FOR UPDATE"
);

async fn rated(change: &mut Change, message: &str, user: &str) -> Result<Option<Feedback>, Stop> {
    sqlx::query_as(RATED).bind(message).bind(user).fetch_optional(change.db()).await.map_err(failed)
}

async fn submit_message_feedback(ctx: Ctx, user: Principal, new: Verdict, mut change: Change) -> Result<Written, Stop> {
    let message = ctx.id("message_id")?;
    let role: Option<String> = sqlx::query_scalar(
        "SELECT m.role FROM oe_erp_chat_message m JOIN oe_erp_chat_session s ON s.id = m.session_id \
         WHERE m.id = $1 AND s.user_id = $2",
    )
    .bind(message)
    .bind(&user.id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let role = role.ok_or_else(|| Stop::from(Refusal::new(StatusCode::NOT_FOUND, "Chat message not found")))?;
    if role != "assistant" {
        let why = "Feedback can only be submitted on assistant messages";
        return Err(Refusal::new(StatusCode::BAD_REQUEST, why).into());
    }
    // One rating per message and person: the loser of two first ones at once changes that of the winner.
    let mut held = rated(&mut change, message, &user.id).await?;
    if held.is_none() {
        let added = sqlx::query(
            "INSERT INTO oe_erp_chat_turn_feedback (id, message_id, user_id, rating, comment) \
             VALUES ($1, $2, $3, $4, $5) ON CONFLICT (message_id, user_id) DO NOTHING",
        )
        .bind(new_id())
        .bind(message)
        .bind(&user.id)
        .bind(new.rating)
        .bind(&new.comment)
        .execute(change.db())
        .await?;
        if added.rows_affected() == 0 {
            held = rated(&mut change, message, &user.id).await?;
        }
    }
    if let Some(old) = held {
        let mut update = Update::new("oe_erp_chat_turn_feedback");
        update.set("rating", &old.rating, new.rating);
        update.set("comment", &old.comment, new.comment);
        update.run(&old.id, change.db()).await?;
    }
    let row = rated(&mut change, message, &user.id).await?.ok_or(Stop::Forward("a rating that is gone again"))?;
    let history = History::Silent("ratings have no history");
    Ok(change.done(Reply::json(&row)?.created(), history, Events::Silent("and publish no event")))
}
