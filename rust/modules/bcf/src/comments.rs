//! A comment on a topic is written, rewritten and removed. BCF keeps no history of it and tells
//! nobody. A topic or a comment that is not found is left to Python, which also reads other
//! spellings of an id.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Written,
    body::text, moment, new_id,
};
use serde::Serialize;

const COMMENTS: &str = "/api/v1/bcf/projects/{project_id}/topics/{topic_id}/comments/";
const COMMENT: &str = "/api/v1/bcf/projects/{project_id}/topics/{topic_id}/comments/{comment_id}";

pub fn declare(module: Module) -> Module {
    let of_project = |permission| Access::Project { permission: Some(permission), rule: Rule::Shared };
    module
        .write_body("add_comment", Method::POST, COMMENTS, of_project("bcf.create"), State::On, add)
        .write_body("update_comment", Method::PUT, COMMENT, of_project("bcf.update"), State::On, update)
        .write("delete_comment", Method::DELETE, COMMENT, of_project("bcf.delete"), State::On, delete)
}

struct NewComment {
    comment: String,
    viewpoint_guid: Option<String>,
}

impl Input for NewComment {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            comment: fields.get("comment", text(1, 20_000))?.required()?,
            viewpoint_guid: fields.get("viewpoint_guid", text(0, usize::MAX))?.optional()?,
        })
    }
}

struct NewText(String);

impl Input for NewText {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("comment", text(1, 20_000))?.required()?))
    }
}

#[derive(Serialize, sqlx::FromRow)]
struct Comment {
    guid: String,
    comment: String,
    author: Option<String>,
    date: Option<String>,
    modified_author: Option<String>,
    modified_date: Option<String>,
    viewpoint_guid: Option<String>,
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("BCF keeps no history of a comment");
    change.done(reply, history, Events::Silent("nor does it publish an event"))
}

/// The topic of this project with that id or GUID, locked.
async fn topic(ctx: &Ctx, change: &mut Change) -> Result<String, Stop> {
    let asked = ctx.word("topic_id")?;
    let found: Option<String> = sqlx::query_scalar(
        "SELECT id FROM oe_bcf_topic WHERE project_id = $1 AND (id = $2 OR guid = $2) \
         ORDER BY id = $2 DESC LIMIT 1 FOR UPDATE",
    )
    .bind(ctx.project()?)
    .bind(asked)
    .fetch_optional(change.db())
    .await?;
    found.ok_or(Stop::Forward("no topic found by that id or GUID"))
}

async fn add(ctx: Ctx, user: Principal, new: NewComment, mut change: Change) -> Result<Written, Stop> {
    let topic = topic(&ctx, &mut change).await?;
    // An empty GUID is stored as it came and not looked up.
    if let Some(viewpoint) = new.viewpoint_guid.as_deref().filter(|guid| !guid.is_empty()) {
        let known: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_bcf_viewpoint WHERE topic_id = $1 AND guid = $2)")
                .bind(&topic)
                .bind(viewpoint)
                .fetch_one(change.db())
                .await?;
        if !known {
            return Err(Stop::Forward("Python names the viewpoint that is not there"));
        }
    }
    let now = change.now().await?;
    let guid = new_id();
    sqlx::query(
        "INSERT INTO oe_bcf_comment (id, guid, topic_id, comment_text, author, date, modified_author, modified_date, \
         viewpoint_guid, created_by, metadata, created_at, updated_at) VALUES ($1, $2, $3, $4, $5, \
         $6::text::timestamptz, $5, $6::text::timestamptz, $7, $5, '{}', clock_timestamp(), clock_timestamp())",
    )
    .bind(new_id())
    .bind(&guid)
    .bind(&topic)
    .bind(&new.comment)
    .bind(&user.id)
    .bind(&now)
    .bind(&new.viewpoint_guid)
    .execute(change.db())
    .await?;
    sqlx::query(
        "UPDATE oe_bcf_topic SET modified_author = $2, modified_date = $3::text::timestamptz, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&topic)
    .bind(&user.id)
    .bind(&now)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&Comment {
        guid,
        comment: new.comment,
        author: Some(user.id.clone()),
        date: Some(now.clone()),
        modified_author: Some(user.id),
        modified_date: Some(now),
        viewpoint_guid: new.viewpoint_guid,
    })?;
    Ok(done(change, reply.created()))
}

async fn update(ctx: Ctx, user: Principal, new: NewText, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("comment_id")?;
    let topic = topic(&ctx, &mut change).await?;
    let row: Option<Comment> = sqlx::query_as(concat!(
        "UPDATE oe_bcf_comment SET comment_text = $3, modified_author = $4, modified_date = clock_timestamp(), ",
        "updated_at = clock_timestamp() WHERE id = $1 AND topic_id = $2 RETURNING guid, comment_text AS comment, ",
        "author, ",
        moment!("date"),
        " AS date, modified_author, ",
        moment!("modified_date"),
        " AS modified_date, viewpoint_guid"
    ))
    .bind(id)
    .bind(&topic)
    .bind(&new.0)
    .bind(&user.id)
    .fetch_optional(change.db())
    .await?;
    let row = row.ok_or(Stop::Forward("no such comment on this topic"))?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

async fn delete(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("comment_id")?;
    let topic = topic(&ctx, &mut change).await?;
    let gone = sqlx::query("DELETE FROM oe_bcf_comment WHERE id = $1 AND topic_id = $2")
        .bind(id)
        .bind(&topic)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Comment not found").into());
    }
    Ok(done(change, Reply::nothing()))
}
