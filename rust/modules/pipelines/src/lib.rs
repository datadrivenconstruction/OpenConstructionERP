//! Saved pipelines, each with its graph, and their runs with what every node gave.
//!
//! A pipeline and its runs are open to its author, administrators and the owner of its project.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, History, Module, Outcome, Principal, Reply, State, Stop, Written, ask,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;

/// A timestamp as `datetime.isoformat()` writes it.
macro_rules! iso {
    ($column:literal) => {
        concat!(
            "replace(to_char(",
            $column,
            r#" AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"+00:00"'), '.000000+', '+')"#
        )
    };
}

#[derive(sqlx::FromRow)]
struct Saved {
    id: Id,
    name: String,
    description: Option<String>,
    is_published: bool,
    graph: Stored<Record>,
    updated_at: Option<String>,
}

#[derive(Serialize)]
struct Summary {
    id: Id,
    name: String,
    description: Option<String>,
    is_published: bool,
    node_count: usize,
    updated_at: Option<String>,
}

#[must_use]
pub fn module() -> Module {
    let own = Access::NoProject {
        permission: Some("pipelines.read"),
        reason: "the list holds only the pipelines of the user",
    };
    let one = Access::NoProject {
        permission: Some("pipelines.read"),
        reason: "the handler lets in the author, the owner of the project and administrators",
    };
    let remove = Access::NoProject {
        permission: Some("pipelines.write"),
        reason: "the handler lets in the author, the owner of the project and administrators",
    };
    Module::new("pipelines")
        .write("delete_pipeline", Method::DELETE, "/api/v1/pipelines/{pipeline_id}", remove, State::On, delete)
        .get("list", "/api/v1/pipelines/", own, State::On, list)
        .reading(|ctx| ask::id(ctx, "project_id").map(drop))
        .get("get_pipeline", "/api/v1/pipelines/{pipeline_id}", one, State::On, get_pipeline)
        .get("list_runs", "/api/v1/pipelines/{pipeline_id}/runs/", one, State::On, list_runs)
        .get("get_run", "/api/v1/pipelines/runs/{run_id}", one, State::On, get_run)
}

/// The length of the node list in a graph.
fn node_count(graph: &Record) -> Result<usize, Stop> {
    match graph.get("nodes") {
        None | Some(Value::Null) => Ok(0),
        Some(Value::Array(nodes)) => Ok(nodes.len()),
        Some(_) => Err(Stop::Forward("a graph of another shape")),
    }
}

async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?;
    let author = (!user.is_admin()).then_some(user.id.as_str());
    let rows: Vec<Saved> = sqlx::query_as(concat!(
        "SELECT t.id, t.name, t.description, t.is_published, t.graph::text AS graph, ",
        iso!("t.updated_at"),
        " AS updated_at FROM oe_pipeline t \
         WHERE ($1::text IS NULL OR t.project_id = $1) AND ($2::text IS NULL OR t.created_by = $2) \
         ORDER BY t.updated_at DESC, t.id DESC"
    ))
    .bind(project)
    .bind(author)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let items = rows
        .into_iter()
        .map(|row| {
            Ok(Summary {
                node_count: node_count(&row.graph.0)?,
                id: row.id,
                name: row.name,
                description: row.description,
                is_published: row.is_published,
                updated_at: row.updated_at,
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&items)
}

/// What decides who may open a pipeline.
#[derive(sqlx::FromRow)]
struct Kept {
    author: Option<String>,
    owner: Option<String>,
}

impl Kept {
    /// Python words both refusals: no such pipeline, and not yours.
    fn open_to(found: Option<&Self>, user: &Principal) -> Result<(), Stop> {
        let kept = found.ok_or(Stop::Forward("no such pipeline"))?;
        let mine = |id: &Option<String>| id.as_deref() == Some(user.id.as_str());
        if user.is_admin() || mine(&kept.author) || mine(&kept.owner) {
            return Ok(());
        }
        Err(Stop::Forward("a pipeline of someone else"))
    }
}

#[derive(Serialize, sqlx::FromRow)]
struct Detail {
    id: Id,
    name: String,
    description: Option<String>,
    project_id: Option<Id>,
    is_published: bool,
    graph: Stored<Record>,
    policy: Stored<Record>,
    version: i32,
    updated_at: Option<String>,
    #[serde(skip)]
    #[sqlx(flatten)]
    kept: Kept,
}

async fn get_pipeline(ctx: Ctx, user: Principal) -> Outcome {
    let found: Option<Detail> = sqlx::query_as(concat!(
        "SELECT t.id, t.name, t.description, t.project_id, t.is_published, t.graph::text AS graph, \
         t.policy::text AS policy, t.version, t.created_by AS author, p.owner_id AS owner, ",
        iso!("t.updated_at"),
        " AS updated_at FROM oe_pipeline t LEFT JOIN oe_projects_project p ON p.id = t.project_id WHERE t.id = $1"
    ))
    .bind(ctx.id("pipeline_id")?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    Kept::open_to(found.as_ref().map(|row| &row.kept), &user)?;
    Reply::json(&found)
}

#[derive(Serialize, sqlx::FromRow)]
struct Run {
    id: Id,
    status: String,
    trigger: Stored<Record>,
    started_at: Option<String>,
    finished_at: Option<String>,
    progress_percent: i32,
}

async fn list_runs(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("pipeline_id")?;
    let kept: Option<Kept> = sqlx::query_as(
        "SELECT t.created_by AS author, p.owner_id AS owner FROM oe_pipeline t \
         LEFT JOIN oe_projects_project p ON p.id = t.project_id WHERE t.id = $1",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    Kept::open_to(kept.as_ref(), &user)?;
    let runs: Vec<Run> = sqlx::query_as(concat!(
        "SELECT r.id, coalesce(j.status, 'pending') AS status, r.trigger::text AS trigger, \
         coalesce(j.progress_percent, 0) AS progress_percent, ",
        iso!("j.started_at"),
        " AS started_at, ",
        iso!("j.completed_at"),
        " AS finished_at FROM oe_pipeline_run r LEFT JOIN oe_job_run j ON j.id = r.job_run_id \
         WHERE r.pipeline_id = $1 ORDER BY r.created_at DESC, r.id DESC"
    ))
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&runs)
}

#[derive(sqlx::FromRow)]
struct RunRow {
    id: Id,
    pipeline_id: Id,
    status: String,
    progress_percent: i32,
    started_at: Option<String>,
    finished_at: Option<String>,
    error: Option<String>,
    #[sqlx(flatten)]
    kept: Kept,
}

#[derive(Serialize, sqlx::FromRow)]
struct Node {
    node_id: String,
    node_type: String,
    status: String,
    output: Stored<Record>,
    error: Option<String>,
    took_ms: Option<i32>,
    started_at: Option<String>,
    finished_at: Option<String>,
}

#[derive(Serialize)]
struct RunDetail {
    id: Id,
    pipeline_id: Id,
    status: String,
    progress_percent: i32,
    started_at: Option<String>,
    finished_at: Option<String>,
    error: Option<Value>,
    nodes: Vec<Node>,
}

/// The message of a failed job: `None`, or a text, which is all the answer takes.
fn message(error: Option<&str>) -> Result<Option<Value>, Stop> {
    const ODD: Stop = Stop::Forward("a job error of another shape");
    match error.map(serde_json::from_str::<Value>).transpose().map_err(|_| ODD)? {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Object(mut fields)) => match fields.remove("message") {
            None | Some(Value::Null) => Ok(None),
            Some(text @ Value::String(_)) => Ok(Some(text)),
            Some(_) => Err(ODD),
        },
        Some(_) => Err(ODD),
    }
}

async fn get_run(ctx: Ctx, user: Principal) -> Outcome {
    let run: Option<RunRow> = sqlx::query_as(concat!(
        "SELECT r.id, r.pipeline_id, coalesce(j.status, 'pending') AS status, \
         coalesce(j.progress_percent, 0) AS progress_percent, j.error_jsonb::text AS error, \
         t.created_by AS author, p.owner_id AS owner, ",
        iso!("j.started_at"),
        " AS started_at, ",
        iso!("j.completed_at"),
        " AS finished_at FROM oe_pipeline_run r JOIN oe_pipeline t ON t.id = r.pipeline_id \
         LEFT JOIN oe_projects_project p ON p.id = t.project_id \
         LEFT JOIN oe_job_run j ON j.id = r.job_run_id WHERE r.id = $1"
    ))
    .bind(ctx.id("run_id")?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    Kept::open_to(run.as_ref().map(|row| &row.kept), &user)?;
    let run = run.ok_or(Stop::Forward("no such run"))?;
    let nodes: Vec<Node> = sqlx::query_as(concat!(
        "SELECT n.node_id, n.node_type, n.status, n.output::text AS output, n.error, n.took_ms, ",
        iso!("n.started_at"),
        " AS started_at, ",
        iso!("n.finished_at"),
        " AS finished_at FROM oe_pipeline_node_state n WHERE n.run_id = $1 ORDER BY n.started_at ASC NULLS LAST"
    ))
    .bind(&run.id.0)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&RunDetail {
        id: run.id,
        pipeline_id: run.pipeline_id,
        status: run.status,
        progress_percent: run.progress_percent,
        started_at: run.started_at,
        finished_at: run.finished_at,
        error: message(run.error.as_deref())?,
        nodes,
    })
}

/// The runs and their node states go with the row, by the foreign keys.
async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("pipeline_id")?;
    let kept: Option<Kept> = sqlx::query_as(
        "SELECT t.created_by AS author, p.owner_id AS owner FROM oe_pipeline t \
         LEFT JOIN oe_projects_project p ON p.id = t.project_id WHERE t.id = $1 FOR UPDATE OF t",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    Kept::open_to(kept.as_ref(), &user)?;
    sqlx::query("DELETE FROM oe_pipeline WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("Python keeps no history of this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("nor does it publish an event")))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn job_messages() {
        for none in [None, Some("null"), Some("{}"), Some(r#"{"message": null}"#)] {
            assert_eq!(message(none).unwrap(), None);
        }
        assert_eq!(message(Some(r#"{"message": "Größe", "type": "x"}"#)).unwrap(), Some(Value::from("Größe")));
        for odd in ["[]", "5", r#"{"message": 5}"#] {
            assert!(message(Some(odd)).is_err(), "{odd}");
        }
    }
}
