//! Comments: deleting one (Python keeps the row and takes its text away) and marking a viewpoint.

mod viewpoint;

use http::{Method, StatusCode};
use oe_core::{Access, Change, Ctx, Events, History, Module, Principal, Refusal, Reply, State, Stop, Written};

#[must_use]
pub fn module() -> Module {
    let remove =
        Access::NoProject { permission: Some("collaboration.delete"), reason: "only its author may delete a comment" };
    let mark =
        Access::NoProject { permission: Some("collaboration.create"), reason: "the handler checks the record marked" };
    Module::new("collaboration")
        .write_body(
            "create_viewpoint",
            Method::POST,
            "/api/v1/collaboration/viewpoints/",
            mark,
            State::On,
            viewpoint::create,
        )
        .write(
            "delete_comment",
            Method::DELETE,
            "/api/v1/collaboration/comments/{comment_id}",
            remove,
            State::On,
            delete_comment,
        )
}

async fn delete_comment(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("comment_id")?;
    let found: Option<(String, bool)> =
        sqlx::query_as("SELECT author_id::text, is_deleted FROM oe_collaboration_comment WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let Some((author, deleted)) = found else {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Comment not found").into());
    };
    if author != user.id {
        return Err(Refusal::new(StatusCode::FORBIDDEN, "Only the author can delete this comment").into());
    }
    // Deleting a deleted comment changes nothing.
    if !deleted {
        sqlx::query(
            "UPDATE oe_collaboration_comment SET is_deleted = true, text = '[deleted]', updated_at = clock_timestamp() \
             WHERE id = $1",
        )
        .bind(id)
        .execute(change.db())
        .await?;
    }
    let history = History::Silent("comments have no history");
    Ok(change.done(Reply::nothing(), history, Events::Silent("and publish no event")))
}
