//! Closing a node of the work breakdown with everything below it, or opening it again.

use oe_core::{
    Activity, Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written, body::flag, json,
    stored::failed,
};
use serde::Serialize;
use serde_json::{Map, Value};

const REFUSED: Stop = Stop::Forward("Python refuses in its own words");

/// `WbsClose`, which forbids fields it does not know.
pub(crate) struct Closing(bool);

impl Input for Closing {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["closed"])?;
        Ok(Self(fields.get("closed", flag)?.or(true)?))
    }
}

#[derive(sqlx::FromRow)]
struct Node {
    parent_id: Option<String>,
    code: String,
    name: String,
    level: i32,
    sort_order: i32,
    metadata: Option<String>,
}

#[derive(Serialize)]
struct Shown {
    id: String,
    parent_id: Option<String>,
    code: String,
    name: String,
    level: i32,
    sort_order: i32,
    kind: Value,
    discipline: Value,
    closed: bool,
    duplicate_code: bool,
    references: Map<String, Value>,
}

fn record(stored: Option<&str>) -> Result<Map<String, Value>, Stop> {
    match stored.and_then(|text| serde_json::from_str::<Value>(text).ok()) {
        Some(Value::Object(map)) => Ok(map),
        None | Some(Value::Null) => Ok(Map::new()),
        Some(_) => Err(Stop::Forward("a stored value of another shape")),
    }
}

async fn node(change: &mut Change, project: &str, id: &str) -> Result<Node, Stop> {
    let found: Option<Node> = sqlx::query_as(
        "SELECT parent_id, code, name, level, sort_order, metadata::text AS metadata FROM oe_projects_wbs \
         WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(id)
    .bind(project)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    found.ok_or(REFUSED)
}

pub(crate) async fn close_node(
    ctx: Ctx,
    _user: Principal,
    input: Closing,
    mut change: Change,
) -> Result<Written, Stop> {
    let (project, id, closed) = (ctx.id("project_id")?, ctx.id("node_id")?, input.0);
    sqlx::query("SELECT id FROM oe_projects_project WHERE id = $1 FOR UPDATE")
        .bind(project)
        .execute(change.db())
        .await
        .map_err(failed)?;
    let row = node(&mut change, project, id).await?;
    let targets: Vec<(String, Option<String>)> = if closed {
        sqlx::query_as(
            "WITH RECURSIVE below AS (SELECT id FROM oe_projects_wbs WHERE id = $1 UNION \
             SELECT w.id FROM oe_projects_wbs w JOIN below b ON w.parent_id = b.id WHERE w.project_id = $2) \
             SELECT w.id, w.metadata::text FROM oe_projects_wbs w JOIN below b ON b.id = w.id",
        )
        .bind(id)
        .bind(project)
        .fetch_all(change.db())
        .await
        .map_err(failed)?
    } else {
        if let Some(parent) = &row.parent_id {
            let above = node(&mut change, project, parent).await?;
            // Python reads the flag by its truth, and refuses under a closed parent.
            if !matches!(
                record(above.metadata.as_deref())?.get("closed"),
                None | Some(Value::Bool(false) | Value::Null)
            ) {
                return Err(REFUSED);
            }
        }
        vec![(id.to_string(), row.metadata.clone())]
    };
    for (target, stored) in targets {
        let mut metadata = record(stored.as_deref())?;
        if metadata.get("closed") == Some(&Value::Bool(closed)) {
            continue;
        }
        metadata.insert("closed".to_string(), Value::Bool(closed));
        sqlx::query(
            "UPDATE oe_projects_wbs SET metadata = $2::text::json, updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(target)
        .bind(json::dumps(&Value::Object(metadata)))
        .execute(change.db())
        .await
        .map_err(failed)?;
    }
    let mut metadata = record(row.metadata.as_deref())?;
    let shown = Shown {
        id: id.to_string(),
        parent_id: row.parent_id,
        code: row.code,
        name: row.name,
        level: row.level,
        sort_order: row.sort_order,
        kind: metadata.remove("kind").unwrap_or_default(),
        discipline: metadata.remove("discipline").unwrap_or_default(),
        closed,
        duplicate_code: false,
        references: Map::new(),
    };
    let history = History::Rows(vec![Activity {
        entity_type: "projects_wbs",
        entity_id: id.to_string(),
        action: if closed { "closed" } else { "reopened" },
        module: None,
        metadata: Map::new(),
    }]);
    Ok(change.done(Reply::json(&shown)?, history, Events::Silent("Python publishes none")))
}
