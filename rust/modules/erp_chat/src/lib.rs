//! The assistant's chats of the signed-in user and their messages.
//!
//! Sending, streaming, actions and exports stay with Python, as does the token budget, which
//! names the provider a stored key leads to.

mod stats;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, moment,
    stored::{Id, Shape, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

mod write;

#[must_use]
pub fn module() -> Module {
    let own = Access::NoProject { permission: None, reason: "only the chats of the signed-in user are read" };
    write::declare(Module::new("erp_chat"))
        .get("list_sessions", "/api/v1/erp-chat/sessions/", Access::SignedIn, State::On, sessions)
        .get("get_messages", "/api/v1/erp-chat/sessions/{session_id}/messages/", own, State::On, messages)
        .get(
            "admin_stats",
            "/api/v1/erp-chat/admin/stats/",
            Access::Permission("erp_chat.admin"),
            State::On,
            stats::admin,
        )
        .reading(|ctx| stats::window(ctx).map(drop))
}

#[derive(Serialize, FromRow)]
struct Session {
    id: Id,
    user_id: Id,
    project_id: Option<Id>,
    title: String,
    document_kind: Option<String>,
    document_id: Option<String>,
    document_version: Option<String>,
    message_count: i64,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Sessions {
    items: Vec<Session>,
    total: i64,
}

/// What a tool was called with or gave back: one object, or a list of them.
#[derive(Serialize)]
#[serde(transparent)]
struct Calls(Value);

impl Shape for Calls {
    fn read(value: Value) -> Option<Self> {
        let fits = match &value {
            Value::Object(_) => true,
            Value::Array(items) => items.iter().all(Value::is_object),
            _ => false,
        };
        fits.then_some(Self(value))
    }
}

/// The data a result is drawn from: an object or a list.
#[derive(Serialize)]
#[serde(transparent)]
struct Drawn(Value);

impl Shape for Drawn {
    fn read(value: Value) -> Option<Self> {
        (value.is_object() || value.is_array()).then_some(Self(value))
    }
}

#[derive(Serialize, FromRow)]
struct Message {
    id: Id,
    session_id: Id,
    role: String,
    content: Option<String>,
    tool_calls: Option<Stored<Option<Calls>>>,
    tool_results: Option<Stored<Option<Calls>>>,
    renderer: Option<String>,
    renderer_data: Option<Stored<Option<Drawn>>>,
    tokens_used: i32,
    created_at: String,
}

/// A filter of at most `most` characters. What Python refuses, it words itself.
fn filter<'a>(ctx: &'a Ctx, name: &str, most: usize) -> Result<Option<&'a str>, Stop> {
    match ctx.query(name) {
        Some(value) if value.chars().count() > most || value.contains('\0') => {
            Err(Stop::Forward("a filter that Python or the database may refuse"))
        }
        value => Ok(value.filter(|value| !value.is_empty())),
    }
}

async fn sessions(ctx: Ctx, user: Principal) -> Outcome {
    let kind = filter(&ctx, "document_kind", 32)?;
    let document = filter(&ctx, "document_id", 64)?;
    // Python narrows only when both are given.
    let (kind, document) = match (kind, document) {
        (Some(kind), Some(document)) => (Some(kind), Some(document)),
        _ => (None, None),
    };
    let items: Vec<Session> = sqlx::query_as(concat!(
        "SELECT t.id, t.user_id, t.project_id, t.title, t.document_kind, t.document_id, t.document_version, \
         (SELECT count(*) FROM oe_erp_chat_message m WHERE m.session_id = t.id) AS message_count, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_erp_chat_session t WHERE t.user_id = $1 \
         AND ($2::text IS NULL OR (t.document_kind = $2 AND t.document_id = $3)) \
         ORDER BY t.updated_at DESC LIMIT 20"
    ))
    .bind(&user.id)
    .bind(kind)
    .bind(document)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_erp_chat_session t WHERE t.user_id = $1 \
         AND ($2::text IS NULL OR (t.document_kind = $2 AND t.document_id = $3))",
    )
    .bind(&user.id)
    .bind(kind)
    .bind(document)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Sessions { items, total })
}

async fn messages(ctx: Ctx, user: Principal) -> Outcome {
    let rows: Vec<Message> = sqlx::query_as(concat!(
        "SELECT t.id, t.session_id, t.role, t.content, t.tool_calls::text AS tool_calls, \
         t.tool_results::text AS tool_results, t.renderer, t.renderer_data::text AS renderer_data, \
         t.tokens_used, ",
        moment!("t.created_at"),
        " AS created_at FROM oe_erp_chat_message t JOIN oe_erp_chat_session s ON s.id = t.session_id \
         WHERE t.session_id = $1 AND s.user_id = $2 ORDER BY t.created_at"
    ))
    .bind(ctx.id("session_id")?)
    .bind(&user.id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}
