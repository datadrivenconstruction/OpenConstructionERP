//! The list of saved pipelines. Opening one stays in Python: only its author, an administrator and
//! the owner of its project may, which the standard role cases cannot express.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask,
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
    Module::new("pipelines")
        .get("list", "/api/v1/pipelines/", own, State::On, list)
        .reading(|ctx| ask::id(ctx, "project_id").map(drop))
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
