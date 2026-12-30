//! BCF: topics with their comments, and the OpenCDE reads of the caller, the projects and comments.
//!
//! Viewpoints pass through camera models, so a topic that has one is answered by Python. So are the
//! OpenCDE topic reads with their headers and filters, the snapshots and the exports.

use http::StatusCode;
use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State, Stop, moment, projects,
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Value, json};

#[must_use]
pub fn module() -> Module {
    let permission = Some("bcf.read");
    let anyone = Access::Permission("bcf.read");
    let by_project = Access::NoProject { permission, reason: "the handler lets only the owner and administrators in" };
    let project = Access::Project { permission, rule: Rule::Shared };
    let checked = Access::NoProject { permission, reason: "the handler checks the project of the path" };
    Module::new("bcf")
        .get("topics", "/api/v1/bcf/projects/{project_id}/topics/", project, State::On, topics)
        .reading(|ctx| page(ctx).map(drop))
        .get("topic", "/api/v1/bcf/projects/{project_id}/topics/{topic_id}", checked, State::On, topic)
        .get("current_user", "/api/v1/bcf/3.0/current-user", anyone, State::On, current_user)
        .get("projects", "/api/v1/bcf/3.0/projects", anyone, State::On, owned_projects)
        .get("project", "/api/v1/bcf/3.0/projects/{project_id}", by_project, State::On, project)
        .get("extensions", "/api/v1/bcf/3.0/projects/{project_id}/extensions", by_project, State::On, extensions)
        .get(
            "comments",
            "/api/v1/bcf/3.0/projects/{project_id}/topics/{topic_guid}/comments",
            by_project,
            State::On,
            comments,
        )
}

#[derive(Serialize)]
struct CurrentUser<'a> {
    id: &'a str,
    name: String,
}

async fn current_user(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<(Option<String>, Option<String>)> =
        sqlx::query_as("SELECT full_name, email FROM oe_users_user WHERE id = $1")
            .bind(&user.id)
            .fetch_optional(&ctx.pool)
            .await?;
    let (full_name, email) = row.unwrap_or_default();
    let filled = |value: Option<String>| value.filter(|value| !value.is_empty());
    let name = filled(full_name).or_else(|| filled(email)).unwrap_or_else(|| user.id.clone());
    Reply::json(&CurrentUser { id: &user.id, name })
}

fn creates_topics(role: &str) -> Vec<&'static str> {
    match role {
        "admin" | "manager" | "editor" => vec!["update", "createTopic"],
        "estimator" => vec!["createTopic"],
        _ => Vec::new(),
    }
}

fn answer(id: &str, name: &str, role: &str) -> Value {
    json!({"project_id": id, "name": name, "authorization": {"project_actions": creates_topics(role)}})
}

async fn owned_projects(ctx: Ctx, user: Principal) -> Outcome {
    let rows: Vec<(String, String)> = sqlx::query_as(
        "SELECT id, coalesce(name, '') FROM oe_projects_project \
         WHERE status != 'archived' AND ($1 OR owner_id = $2)",
    )
    .bind(user.role == "admin")
    .bind(&user.id)
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&rows.iter().map(|(id, name)| answer(id, name, &user.role)).collect::<Vec<_>>())
}

/// The project of the path, for its owner and for administrators only.
async fn owned<'a>(ctx: &'a Ctx, user: &Principal) -> Result<(&'a str, String), Stop> {
    let id = ctx.id("project_id")?;
    let row: Option<(Option<String>, String)> =
        sqlx::query_as("SELECT owner_id, coalesce(name, '') FROM oe_projects_project WHERE id = $1")
            .bind(id)
            .fetch_optional(&ctx.pool)
            .await?;
    let Some((owner, name)) = row else {
        return Err(Refusal::new(StatusCode::NOT_FOUND, &format!("Project {id} not found")).into());
    };
    if user.role != "admin" && owner.as_deref() != Some(user.id.as_str()) {
        return Err(Refusal::new(StatusCode::FORBIDDEN, "Access denied: you do not own this project").into());
    }
    Ok((id, name))
}

async fn project(ctx: Ctx, user: Principal) -> Outcome {
    let (id, name) = owned(&ctx, &user).await?;
    Reply::json(&answer(id, &name, &user.role))
}

async fn extensions(ctx: Ctx, user: Principal) -> Outcome {
    owned(&ctx, &user).await?;
    Reply::json(&json!({
        "topic_type": ["Clash", "Issue", "Comment", "Request for Information", "Remark"],
        "topic_status": ["Open", "In Progress", "Closed"],
        "topic_label": [],
        "snippet_type": [],
        "priority": ["Minor", "Normal", "Major", "Critical"],
        "user_id_type": ["mailto"],
        "stage": ["Design", "Construction", "Handover"],
        "project_actions": ["update", "createTopic"],
        "topic_actions": [
            "update",
            "updateBimSnippet",
            "updateRelatedTopics",
            "updateDocumentReferences",
            "updateFiles",
            "createComment",
            "createViewpoint",
        ],
        "comment_actions": ["update"],
    }))
}

/// A GUID the way the path is cleaned: lower case, no braces around it.
fn normalized(guid: &str) -> String {
    py_strip(guid).to_lowercase().trim_matches(['{', '}']).to_owned()
}

#[derive(sqlx::FromRow)]
struct Comment {
    guid: String,
    date: Option<String>,
    author: Option<String>,
    modified_date: Option<String>,
    modified_author: Option<String>,
    comment_text: String,
    viewpoint_guid: Option<String>,
    reply: Option<String>,
    reply_kind: Option<String>,
}

#[derive(Serialize)]
struct Answer {
    guid: String,
    date: Option<String>,
    author: Option<String>,
    modified_date: Option<String>,
    modified_author: Option<String>,
    comment: String,
    topic_guid: String,
    viewpoint_guid: Option<String>,
    reply_to_comment_guid: Option<String>,
    authorization: Value,
}

async fn comments(ctx: Ctx, user: Principal) -> Outcome {
    let guid = normalized(ctx.id("topic_guid")?);
    let (project, _) = owned(&ctx, &user).await?;
    let topic: Option<(String, String)> =
        sqlx::query_as("SELECT id, guid FROM oe_bcf_topic WHERE project_id = $1 AND guid = $2")
            .bind(project)
            .bind(&guid)
            .fetch_optional(&ctx.pool)
            .await?;
    let Some((topic, topic_guid)) = topic else {
        return Err(Refusal::new(StatusCode::NOT_FOUND, &format!("Topic {guid} not found")).into());
    };
    let rows: Vec<Comment> = sqlx::query_as(concat!(
        "SELECT guid, ",
        moment!("date"),
        " AS date, author, ",
        moment!("modified_date"),
        " AS modified_date, modified_author, comment_text, viewpoint_guid, ",
        "metadata ->> 'reply_to_comment_guid' AS reply, ",
        "json_typeof(metadata -> 'reply_to_comment_guid') AS reply_kind ",
        "FROM oe_bcf_comment WHERE topic_id = $1 ORDER BY oe_bcf_comment.date NULLS FIRST"
    ))
    .bind(topic)
    .fetch_all(&ctx.pool)
    .await?;
    let actions: &[&str] = if matches!(user.role.as_str(), "admin" | "manager" | "editor") { &["update"] } else { &[] };
    let items = rows
        .into_iter()
        .map(|row| {
            if row.reply_kind.is_some_and(|kind| kind != "string" && kind != "null") {
                return Err(Stop::Forward("a reply reference that is no text"));
            }
            let filled = |value: Option<String>| value.filter(|value| !value.is_empty()).map(|v| normalized(&v));
            Ok(Answer {
                guid: normalized(&row.guid),
                date: row.date,
                author: row.author,
                modified_date: row.modified_date,
                modified_author: row.modified_author,
                comment: row.comment_text,
                topic_guid: normalized(&topic_guid),
                viewpoint_guid: filled(row.viewpoint_guid),
                reply_to_comment_guid: filled(row.reply),
                authorization: json!({"comment_actions": actions}),
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&json!({"items": items}))
}

/// Most topics one answer lists, also the number listed when nothing is asked.
const MAX_TOPICS: i64 = 1000;

fn page(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), MAX_TOPICS, MAX_TOPICS)
}

/// One topic per row, as the JSON Python answers with. The flag says whether it has viewpoints.
const TOPIC: &str = concat!(
    "SELECT json_build_object('guid', t.guid, 'project_id', t.project_id, 'bim_model_id', t.bim_model_id, ",
    "'title', t.title, 'description', t.description, 'topic_type', t.topic_type, ",
    "'topic_status', t.topic_status, 'priority', t.priority, 'stage', t.stage, 'index', t.topic_index, ",
    "'assigned_to', t.assigned_to, 'due_date', ",
    moment!("t.due_date"),
    ", 'labels', coalesce(t.labels, '[]'), 'reference_links', coalesce(t.reference_links, '[]'), ",
    "'creation_author', t.creation_author, 'creation_date', ",
    moment!("t.creation_date"),
    ", 'modified_author', t.modified_author, 'modified_date', ",
    moment!("t.modified_date"),
    ", 'federation_context', CASE WHEN json_typeof(t.metadata -> 'federation_context') = 'object' ",
    "THEN t.metadata -> 'federation_context' END, ",
    "'comments', coalesce((SELECT json_agg(json_build_object('guid', c.guid, 'comment', c.comment_text, ",
    "'author', c.author, 'date', ",
    moment!("c.date"),
    ", 'modified_author', c.modified_author, 'modified_date', ",
    moment!("c.modified_date"),
    ", 'viewpoint_guid', c.viewpoint_guid) ORDER BY c.date) FROM oe_bcf_comment c WHERE c.topic_id = t.id), '[]'), ",
    "'viewpoints', '[]'::json)::text, ",
    "EXISTS (SELECT 1 FROM oe_bcf_viewpoint v WHERE v.topic_id = t.id) ",
    "FROM oe_bcf_topic t WHERE t.project_id = $1 "
);

fn plain((body, viewpoints): (String, bool)) -> Result<Value, Stop> {
    if viewpoints {
        return Err(Stop::Forward("a viewpoint passes through the camera models"));
    }
    serde_json::from_str(&body).map_err(|_| Stop::Forward("a topic Rust cannot write"))
}

async fn topics(ctx: Ctx, _user: Principal) -> Outcome {
    let page = page(&ctx)?;
    let rows: Vec<(String, bool)> =
        sqlx::query_as(sqlx::AssertSqlSafe(format!("{TOPIC} ORDER BY t.created_at DESC OFFSET $2 LIMIT $3")))
            .bind(ctx.project()?)
            .bind(page.offset)
            .bind(page.limit)
            .fetch_all(&ctx.pool)
            .await?;
    Reply::json(&rows.into_iter().map(plain).collect::<Result<Vec<_>, _>>()?)
}

async fn topic(ctx: Ctx, user: Principal) -> Outcome {
    projects::check(&ctx.pool, ctx.project()?, &user, Rule::Shared).await?;
    let row: Option<(String, bool)> = sqlx::query_as(sqlx::AssertSqlSafe(format!("{TOPIC} AND t.id = $2")))
        .bind(ctx.project()?)
        .bind(ctx.id("topic_id")?)
        .fetch_optional(&ctx.pool)
        .await?;
    // Python also finds a topic by its GUID and words the refusal in the reader's language.
    let Some(row) = row else {
        return Err(Stop::Forward("no topic of this project has that id"));
    };
    Reply::json(&plain(row)?)
}
