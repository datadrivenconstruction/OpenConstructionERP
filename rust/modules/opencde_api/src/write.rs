//! Raising and editing a BCF topic and commenting on it. Both are rows of the collaboration comments;
//! Python keeps no history of them and publishes nothing.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Stop, Written,
    body::{list, text},
    json::{self, dumps},
    moment, new_id,
    stored::failed,
};
use serde_json::{Map, Value, json};

use super::{Comment, TOPIC};
use crate::views::{Camera, TOPIC_OF_PROJECT, Viewpoint, camera};

const ADD: &str = "\
    INSERT INTO oe_collaboration_comment (id, created_at, updated_at, entity_type, entity_id, author_id, text, \
           comment_type, parent_comment_id, is_deleted, metadata) \
    SELECT $1, t, t, 'bcf_topic', $2, $3, $4, 'comment', $5, false, $6::text::json FROM clock_timestamp() t";

const ONE: &str = comment_rows!("c.id = $1");

fn done(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("Python keeps no history of BCF topics"),
        Events::Silent("Python publishes nothing"),
    )
}

async fn added(
    change: &mut Change,
    project: &str,
    author: &str,
    words: &str,
    parent: Option<&str>,
    metadata: Value,
) -> Result<Comment, Stop> {
    let id = new_id();
    sqlx::query(ADD)
        .bind(&id)
        .bind(project)
        .bind(author)
        .bind(words)
        .bind(parent)
        .bind(dumps(&metadata))
        .execute(change.db())
        .await
        .map_err(failed)?;
    sqlx::query_as(ONE).bind(&id).fetch_one(change.db()).await.map_err(failed)
}

/// The fields a new topic and an edit share.
struct Words {
    title: Option<String>,
    description: Option<String>,
    topic_type: Option<String>,
    topic_status: Option<String>,
    priority: Option<String>,
    assigned_to: Option<String>,
    labels: Option<Vec<String>>,
}

fn any() -> impl Fn(&Value) -> Option<String> {
    text(0, usize::MAX)
}

pub(crate) struct New(Words);

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let empty = |name| fields.get(name, any())?.or(String::new()).map(Some);
        Ok(Self(Words {
            title: Some(fields.get("title", text(1, 500))?.required()?),
            description: empty("description")?,
            topic_type: empty("topic_type")?,
            topic_status: Some(fields.get("topic_status", any())?.or("Open".to_owned())?),
            priority: empty("priority")?,
            assigned_to: empty("assigned_to")?,
            labels: Some(fields.get("labels", list(0, usize::MAX, any()))?.or(Vec::new())?),
        }))
    }
}

pub(crate) struct Edit(Words);

impl Input for Edit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let sent = |name| fields.get(name, any()).map(|field| field.optional());
        Ok(Self(Words {
            title: fields.get("title", text(1, 500))?.optional(),
            description: sent("description")?,
            topic_type: sent("topic_type")?,
            topic_status: sent("topic_status")?,
            priority: sent("priority")?,
            assigned_to: sent("assigned_to")?,
            labels: fields.get("labels", list(0, usize::MAX, any()))?.optional(),
        }))
    }
}

pub(crate) async fn create_topic(
    ctx: Ctx,
    user: Principal,
    New(new): New,
    mut change: Change,
) -> Result<Written, Stop> {
    // Python takes the description and does not store it.
    let status = new.topic_status.filter(|status| !status.is_empty()).unwrap_or_else(|| "Open".to_owned());
    let metadata = json!({
        "bcf_topic_type": new.topic_type,
        "bcf_topic_status": status,
        "bcf_priority": new.priority,
        "bcf_assigned_to": new.assigned_to,
        "bcf_labels": new.labels,
    });
    let title = new.title.ok_or(Stop::Forward("a topic without a title"))?;
    let row = added(&mut change, ctx.project()?, &user.id, &title, None, metadata).await?;
    let reply = Reply::json(&row.topic()?)?.created();
    Ok(done(change, reply))
}

pub(crate) async fn update_topic(
    ctx: Ctx,
    user: Principal,
    Edit(edit): Edit,
    mut change: Change,
) -> Result<Written, Stop> {
    const HELD: &str = "\
        SELECT text, metadata::text FROM oe_collaboration_comment \
         WHERE id = $2 AND entity_type = 'bcf_topic' AND entity_id = $1 AND NOT is_deleted FOR UPDATE";
    const STORE: &str = "\
        UPDATE oe_collaboration_comment SET text = $2, metadata = $3::text::json, \
               updated_at = clock_timestamp() WHERE id = $1";
    let topic = ctx.id("topic_guid")?;
    let project = ctx.project()?;
    let held: Option<(String, Option<String>)> =
        sqlx::query_as(HELD).bind(project).bind(topic).fetch_optional(change.db()).await.map_err(failed)?;
    let (words, held) = held.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Topic not found"))?;
    let mut metadata = match held.as_deref() {
        None | Some("null") => Map::new(),
        Some(stored) => json::record(stored)?,
    };
    let sent = [
        ("bcf_topic_type", edit.topic_type.map(Value::from)),
        ("bcf_topic_status", edit.topic_status.map(Value::from)),
        ("bcf_priority", edit.priority.map(Value::from)),
        ("bcf_assigned_to", edit.assigned_to.map(Value::from)),
        ("bcf_labels", edit.labels.map(Value::from)),
        ("bcf_description", edit.description.map(Value::from)),
        ("bcf_modified_author", Some(Value::from(user.id.as_str()))),
    ];
    let before = metadata.clone();
    for (key, value) in sent {
        if let Some(value) = value {
            metadata.insert(key.to_owned(), value);
        }
    }
    // SQLAlchemy writes nothing, and stamps nothing, for values equal to the stored ones.
    let title = edit.title.unwrap_or_else(|| words.clone());
    if title != words || metadata != before {
        sqlx::query(STORE)
            .bind(topic)
            .bind(title)
            .bind(dumps(&Value::Object(metadata)))
            .execute(change.db())
            .await
            .map_err(failed)?;
    }
    let row: Comment = sqlx::query_as(TOPIC).bind(project).bind(topic).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row.topic()?)?;
    Ok(done(change, reply))
}

pub(crate) struct Said {
    comment: String,
    viewpoint: Option<String>,
}

impl Input for Said {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            comment: fields.get("comment", text(1, 10000))?.required()?,
            viewpoint: fields.get("viewpoint_guid", any())?.optional(),
        })
    }
}

pub(crate) async fn create_comment(ctx: Ctx, user: Principal, said: Said, mut change: Change) -> Result<Written, Stop> {
    let topic = ctx.id("topic_guid")?;
    let project = ctx.project()?;
    // A topic that is deleted still takes comments in Python.
    let known: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_collaboration_comment \
         WHERE id = $2 AND entity_type = 'bcf_topic' AND entity_id = $1)",
    )
    .bind(project)
    .bind(topic)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    if !known {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Topic not found").into());
    }
    let metadata = match said.viewpoint.filter(|viewpoint| !viewpoint.is_empty()) {
        Some(viewpoint) => json!({ "bcf_viewpoint_guid": viewpoint }),
        None => json!({}),
    };
    let row = added(&mut change, project, &user.id, &said.comment, Some(topic), metadata).await?;
    let reply = Reply::json(&row.remark(topic)?)?.created();
    Ok(done(change, reply))
}

pub(crate) struct Cameras {
    orthogonal: Option<Camera>,
    perspective: Option<Camera>,
}

impl Input for Cameras {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Map::new();
        for key in ["orthogonal_camera", "perspective_camera"] {
            if let Some(value) = fields.get(key, |value| Some(value.clone()))?.optional() {
                sent.insert(key.to_owned(), value);
            }
        }
        Ok(Self {
            orthogonal: camera(&sent, "orthogonal_camera", false)?,
            perspective: camera(&sent, "perspective_camera", true)?,
        })
    }
}

pub(crate) async fn create_viewpoint(
    ctx: Ctx,
    user: Principal,
    new: Cameras,
    mut change: Change,
) -> Result<Written, Stop> {
    let topic = ctx.id("topic_guid")?;
    let known: bool = sqlx::query_scalar(TOPIC_OF_PROJECT)
        .bind(ctx.project()?)
        .bind(topic)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    if !known {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Topic not found").into());
    }
    let index: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_collaboration_viewpoint WHERE entity_type = 'bcf_topic' AND entity_id = $1",
    )
    .bind(topic)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let mut data = Map::new();
    for (key, sent) in [("orthogonal_camera", &new.orthogonal), ("perspective_camera", &new.perspective)] {
        if let Some(sent) = sent {
            data.insert(key.to_owned(), serde_json::to_value(sent).map_err(|_| Stop::Forward("a camera"))?);
        }
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_collaboration_viewpoint (id, created_at, updated_at, entity_type, entity_id, viewpoint_type, \
         data, created_by, comment_id, metadata) \
         SELECT $1, t, t, 'bcf_topic', $2, 'bim_section', $3::text::json, $4, $2, '{}' FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(topic)
    .bind(dumps(&Value::Object(data)))
    .bind(&user.id)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&Viewpoint {
        guid: id,
        index: usize::try_from(index).map_err(|_| Stop::Forward("a count out of range"))?,
        orthogonal_camera: new.orthogonal,
        perspective_camera: new.perspective,
        snapshot: None,
    })?
    .created();
    Ok(done(change, reply))
}
