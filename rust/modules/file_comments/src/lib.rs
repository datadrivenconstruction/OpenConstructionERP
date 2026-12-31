//! The mentions of a user: those nobody has read yet, and marking one as read.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, History, Module, Outcome, Principal, Refusal, Reply, State, Stop, Written, ask,
    stored::{Id, failed},
};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let read = Access::Permission("file_comments.read");
    Module::new("file_comments")
        .get("list_my_unread_mentions", "/api/v1/file-comments/mentions/me/", read, State::On, mentions)
        .write(
            "acknowledge_my_mention",
            Method::POST,
            "/api/v1/file-comments/mentions/{mention_id}/acknowledge/",
            Access::NoProject {
                permission: Some("file_comments.read"),
                reason: "a mention belongs to the user it names",
            },
            State::On,
            acknowledge,
        )
}

async fn acknowledge(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("mention_id")?;
    let unread: Option<bool> = sqlx::query_scalar(
        "SELECT notified_at IS NULL FROM oe_file_comment_mention WHERE id = $1 AND mentioned_user_id = $2 FOR UPDATE",
    )
    .bind(id)
    .bind(&user.id)
    .fetch_optional(change.db())
    .await?;
    let Some(unread) = unread else {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Mention not found").into());
    };
    if unread {
        sqlx::query(
            "UPDATE oe_file_comment_mention SET notified_at = clock_timestamp(), updated_at = clock_timestamp() \
             WHERE id = $1",
        )
        .bind(id)
        .execute(change.db())
        .await?;
    }
    let history = History::Silent("reading a mention is not logged");
    Ok(change.done(Reply::nothing(), history, Events::Silent("and publishes no event")))
}

#[derive(sqlx::FromRow, Serialize)]
struct Mention {
    mention_id: Id,
    comment_id: Id,
    project_id: Id,
    file_kind: String,
    file_id: String,
    author_id: Id,
    body_excerpt: String,
    created_at: String,
}

#[derive(Serialize)]
struct Mentions {
    items: Vec<Mention>,
    total: usize,
}

async fn mentions(ctx: Ctx, user: Principal) -> Outcome {
    let limit = ask::whole(&ctx, "limit", 1, 200)?.unwrap_or(50);
    let items: Vec<Mention> = sqlx::query_as(concat!(
        "SELECT m.id AS mention_id, c.id AS comment_id, c.project_id, c.file_kind, c.file_id, c.author_id, ",
        "CASE WHEN length(c.body) > 160 THEN left(c.body, 160) || '\u{2026}' ELSE c.body END AS body_excerpt, ",
        oe_core::moment!("m.created_at"),
        " AS created_at FROM oe_file_comment_mention m JOIN oe_file_comment c ON c.id = m.comment_id ",
        "WHERE m.mentioned_user_id::text = $1 AND m.notified_at IS NULL AND c.body <> '[deleted]' ",
        "ORDER BY m.created_at DESC LIMIT $2"
    ))
    .bind(&user.id)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Mentions { total: items.len(), items })
}
