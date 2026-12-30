//! BCF: topics with their comments, and the OpenCDE reads of the caller and their projects.
//!
//! Viewpoints pass through camera models, so a topic that has one is answered by Python. So are the
//! OpenCDE topic reads with their headers and filters, the snapshots and the exports.

mod comments;
mod left;

use http::Method;
use oe_core::{Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, moment};
use serde::Serialize;
use serde_json::{Value, json};

#[must_use]
pub fn module() -> Module {
    let permission = Some("bcf.read");
    let anyone = Access::Permission("bcf.read");
    let shared = Access::Project { permission, rule: Rule::Shared };
    let writes = |permission| Access::Project { permission: Some(permission), rule: Rule::Shared };
    let listed = "/api/v1/bcf/projects/{project_id}/topics/";
    let one = "/api/v1/bcf/projects/{project_id}/topics/{topic_id}";
    let module = Module::new("bcf")
        .write_body("create_topic", Method::POST, listed, writes("bcf.create"), State::On, left::create_topic)
        .write_body("update_topic", Method::PUT, one, writes("bcf.update"), State::On, left::update_topic)
        .write("delete_topic", Method::DELETE, one, writes("bcf.delete"), State::On, left::delete_topic)
        .get("topics", "/api/v1/bcf/projects/{project_id}/topics/", shared, State::On, topics)
        .reading(|ctx| page(ctx).map(drop))
        .get("topic", "/api/v1/bcf/projects/{project_id}/topics/{topic_id}", shared, State::On, topic)
        .get("current_user", "/api/v1/bcf/3.0/current-user", anyone, State::On, current_user)
        .get("projects", "/api/v1/bcf/3.0/projects", anyone, State::On, owned_projects);
    comments::declare(module)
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
    ", 'federation_context', CASE WHEN json_typeof((t.metadata -> 'federation_context')::json) = 'object' ",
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

async fn topic(ctx: Ctx, _user: Principal) -> Outcome {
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
