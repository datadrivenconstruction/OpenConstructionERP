//! The OpenCDE face of the platform: who is signed in, and the BCF projects, topics, comments and
//! viewpoints. The public discovery answers stay in Python.

mod views;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, moment,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("bcf.read"), rule: Rule::Shared };
    let creating = Access::Project { permission: Some("bcf.create"), rule: Rule::Shared };
    Module::new("opencde_api")
        .get(
            "current_user",
            "/api/v1/opencde-api/foundation/1.1/current-user/",
            Access::SignedIn,
            State::On,
            current_user,
        )
        .get(
            "projects",
            "/api/v1/opencde-api/bcf/3.0/projects/",
            Access::Permission("bcf.read"),
            State::On,
            views::projects,
        )
        .get(
            "viewpoints",
            "/api/v1/opencde-api/bcf/3.0/projects/{project_id}/topics/{topic_guid}/viewpoints/",
            of_project,
            State::On,
            views::viewpoints,
        )
        .get("project", "/api/v1/opencde-api/bcf/3.0/projects/{project_id}", of_project, State::On, project)
        .get("topics", "/api/v1/opencde-api/bcf/3.0/projects/{project_id}/topics/", of_project, State::On, topics)
        .get(
            "topic",
            "/api/v1/opencde-api/bcf/3.0/projects/{project_id}/topics/{topic_guid}",
            of_project,
            State::On,
            topic,
        )
        .get(
            "comments",
            "/api/v1/opencde-api/bcf/3.0/projects/{project_id}/topics/{topic_guid}/comments/",
            of_project,
            State::On,
            comments,
        )
        .write_body(
            "bcf_create_topic",
            Method::POST,
            "/api/v1/opencde-api/bcf/3.0/projects/{project_id}/topics/",
            creating,
            State::On,
            write::create_topic,
        )
        .write_body(
            "bcf_update_topic",
            Method::PUT,
            "/api/v1/opencde-api/bcf/3.0/projects/{project_id}/topics/{topic_guid}",
            Access::Project { permission: Some("bcf.update"), rule: Rule::Shared },
            State::On,
            write::update_topic,
        )
        .write_body(
            "bcf_create_comment",
            Method::POST,
            "/api/v1/opencde-api/bcf/3.0/projects/{project_id}/topics/{topic_guid}/comments/",
            creating,
            State::On,
            write::create_comment,
        )
        .write_body(
            "bcf_create_viewpoint",
            Method::POST,
            "/api/v1/opencde-api/bcf/3.0/projects/{project_id}/topics/{topic_guid}/viewpoints/",
            creating,
            State::On,
            write::create_viewpoint,
        )
}

#[derive(Serialize, FromRow)]
struct User {
    id: Id,
    name: String,
    email: String,
}

#[derive(Serialize, FromRow)]
pub(crate) struct Project {
    project_id: Id,
    name: String,
}

#[derive(FromRow)]
struct Comment {
    id: Id,
    author_id: Id,
    text: String,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Topic {
    guid: String,
    topic_type: String,
    topic_status: String,
    title: String,
    description: String,
    priority: String,
    creation_date: String,
    creation_author: String,
    modified_date: String,
    modified_author: String,
    assigned_to: String,
    labels: Vec<String>,
    reference_links: [(); 0],
}

#[derive(Serialize)]
struct Remark {
    guid: String,
    date: String,
    author: String,
    comment: String,
    topic_guid: String,
    modified_date: String,
    modified_author: String,
    viewpoint_guid: Option<String>,
}

macro_rules! comment_rows {
    ($rest:expr) => {
        concat!(
            "SELECT c.id, c.author_id, c.text, c.metadata::text AS metadata, ",
            moment!("c.created_at"),
            " AS created_at, ",
            moment!("c.updated_at"),
            " AS updated_at FROM oe_collaboration_comment c WHERE ",
            $rest
        )
    };
}

mod write;

const TOPICS: &str = comment_rows!(
    "c.entity_type = 'bcf_topic' AND c.entity_id = $1 AND c.parent_comment_id IS NULL \
     AND NOT c.is_deleted ORDER BY c.created_at DESC"
);
const TOPIC: &str =
    comment_rows!("c.id = $2 AND c.entity_type = 'bcf_topic' AND c.entity_id = $1 AND NOT c.is_deleted");
const REPLIES: &str = comment_rows!("c.parent_comment_id = $1 AND NOT c.is_deleted ORDER BY c.created_at");

pub(crate) fn unread() -> Stop {
    Stop::Forward("a stored value Python reads itself")
}

/// A text of the metadata; anything that is not one is left to Python.
fn word(metadata: &Record, key: &str, absent: &str) -> Result<String, Stop> {
    match metadata.get(key) {
        None => Ok(absent.to_owned()),
        Some(Value::String(text)) => Ok(text.clone()),
        Some(_) => Err(unread()),
    }
}

impl Comment {
    fn topic(self) -> Result<Topic, Stop> {
        let meta = &self.metadata.0;
        let modifier = match meta.get("bcf_modified_author") {
            None | Some(Value::Null) => None,
            Some(Value::String(text)) => Some(text.clone()).filter(|text| !text.is_empty()),
            Some(_) => return Err(unread()),
        };
        let labels = match meta.get("bcf_labels") {
            None => Vec::new(),
            Some(labels) => serde_json::from_value(labels.clone()).map_err(|_| unread())?,
        };
        Ok(Topic {
            topic_type: word(meta, "bcf_topic_type", "")?,
            topic_status: word(meta, "bcf_topic_status", "Open")?,
            description: word(meta, "bcf_description", "")?,
            priority: word(meta, "bcf_priority", "")?,
            assigned_to: word(meta, "bcf_assigned_to", "")?,
            labels,
            guid: self.id.0,
            title: self.text,
            creation_date: self.created_at,
            modified_author: modifier.unwrap_or_else(|| self.author_id.0.clone()),
            creation_author: self.author_id.0,
            modified_date: self.updated_at,
            reference_links: [],
        })
    }

    fn remark(self, topic_guid: &str) -> Result<Remark, Stop> {
        let viewpoint_guid = match self.metadata.0.get("bcf_viewpoint_guid") {
            None | Some(Value::Null) => None,
            Some(Value::String(text)) => Some(text.clone()),
            Some(_) => return Err(unread()),
        };
        Ok(Remark {
            guid: self.id.0,
            date: self.created_at,
            modified_author: self.author_id.0.clone(),
            author: self.author_id.0,
            comment: self.text,
            topic_guid: topic_guid.to_owned(),
            modified_date: self.updated_at,
            viewpoint_guid,
        })
    }
}

async fn current_user(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<User> = sqlx::query_as(
        "SELECT id, COALESCE(NULLIF(full_name, ''), email) AS name, email FROM oe_users_user WHERE id = $1",
    )
    .bind(&user.id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&row.ok_or_else(unread)?)
}

async fn project(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<Project> = sqlx::query_as("SELECT id AS project_id, name FROM oe_projects_project WHERE id = $1")
        .bind(ctx.project()?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&row.ok_or_else(unread)?)
}

async fn topics(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Comment> = sqlx::query_as(TOPICS).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows.into_iter().map(Comment::topic).collect::<Result<Vec<_>, _>>()?)
}

async fn topic(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<Comment> = sqlx::query_as(TOPIC)
        .bind(ctx.project()?)
        .bind(ctx.id("topic_guid")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    // An unknown topic is refused in Python's words.
    Reply::json(&row.ok_or_else(unread)?.topic()?)
}

async fn comments(ctx: Ctx, _: Principal) -> Outcome {
    let topic_guid = ctx.id("topic_guid")?;
    // The topic of this list is looked for whether it is deleted or not.
    let known: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_collaboration_comment \
         WHERE id = $2 AND entity_type = 'bcf_topic' AND entity_id = $1)",
    )
    .bind(ctx.project()?)
    .bind(topic_guid)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    if !known {
        return Err(Stop::Forward("Python words this refusal"));
    }
    let rows: Vec<Comment> = sqlx::query_as(REPLIES).bind(topic_guid).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows.into_iter().map(|row| row.remark(topic_guid)).collect::<Result<Vec<_>, _>>()?)
}
