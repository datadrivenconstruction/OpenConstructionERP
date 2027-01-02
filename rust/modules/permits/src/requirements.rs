//! A requirement of the roadmap: taken out, or made to wait for others. Once the frame document
//! binds the roadmap each such change spends a change request, which is left to Python.

use std::collections::HashSet;

use oe_core::{
    Activity, Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::{id, list, one_of},
    governance, new_id,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::Page;

const REFUSED: Stop = Stop::Forward("a change of a requirement Python refuses");

/// `require_roadmap`, `get_requirement` and `_structural_guard` of a roadmap that nothing binds.
async fn open(ctx: &Ctx, change: &mut Change) -> Result<(), Stop> {
    let (project, requirement) = (ctx.project()?, ctx.id("requirement_id")?);
    let sql = "SELECT status FROM oe_permits_roadmap WHERE project_id = $1 FOR UPDATE";
    let status: Option<String> = sqlx::query_scalar(sql).bind(project).fetch_optional(change.db()).await?;
    let sql = "SELECT id::text FROM oe_permits_requirement WHERE project_id = $1 AND id = $2 FOR UPDATE";
    let found: Option<String> =
        sqlx::query_scalar(sql).bind(project).bind(requirement).fetch_optional(change.db()).await.map_err(failed)?;
    if status.is_none() || found.is_none() {
        return Err(REFUSED);
    }
    unframed(ctx, change, status.as_deref().unwrap_or_default()).await
}

/// `_structural_guard` of a roadmap in this status that nothing binds.
pub(crate) async fn unframed(ctx: &Ctx, change: &mut Change, status: &str) -> Result<(), Stop> {
    let project = ctx.project()?;
    let mut framed = status != "draft";
    if let Some(model) = governance::catalogue(ctx).await?
        && let Some(host) = model.host("permits")
    {
        let sql = "SELECT EXISTS (SELECT FROM oe_governance_document WHERE project_id = $1 AND doc_type = $2)";
        let listed: bool = sqlx::query_scalar(sql).bind(project).bind(&host.code).fetch_one(change.db()).await?;
        framed |= listed;
    }
    if framed { Err(Stop::Forward("a roadmap with a frame document")) } else { Ok(()) }
}

/// What the history keeps of a requirement.
pub(crate) fn row(requirement: &str, action: &'static str, metadata: Value) -> Activity {
    let metadata = if let Value::Object(metadata) = metadata { metadata } else { Map::new() };
    let entity_id = requirement.to_owned();
    Activity { entity_type: "permit_requirement", entity_id, action, module: Some("permits"), metadata }
}

fn noted(requirement: &str, action: &'static str, metadata: Value) -> History {
    History::Rows(vec![row(requirement, action, metadata)])
}

pub(crate) const QUIET: Events = Events::Silent("Python publishes none");

pub(crate) async fn delete(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    oe_core::ask::id(&ctx, "change_request_id")?;
    let (project, requirement) = (ctx.project()?, ctx.id("requirement_id")?);
    open(&ctx, &mut change).await?;
    let held: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT FROM oe_permits_application WHERE project_id = $1 AND requirement_id = $2 \
                           AND status NOT IN ('planned', 'withdrawn'))",
    )
    .bind(project)
    .bind(requirement)
    .fetch_one(change.db())
    .await?;
    if held {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_permits_requirement WHERE id = $1").bind(requirement).execute(change.db()).await?;
    let history = noted(requirement, "requirement_deleted", json!({"change_request_id": null}));
    Ok(change.done(Reply::empty(), history, QUIET))
}

pub(crate) struct Wait {
    target: String,
    on: String,
}

/// One entry of `dependencies`.
pub(crate) fn wait(value: &Value) -> Option<Wait> {
    let fields = Fields::of(value)?;
    fields.only_known(&["depends_on_id", "on"]).ok()?;
    let target = fields.get("depends_on_id", id).ok()?.required().ok()?;
    let on = fields.get("on", one_of(&["granted", "submitted"])).ok()?.or("granted".to_owned()).ok()?;
    Some(Wait { target, on })
}

pub(crate) async fn edge(
    db: &mut PgConnection,
    project: &str,
    requirement: &str,
    target: &str,
    on: &str,
) -> Result<(), Stop> {
    sqlx::query(
        "INSERT INTO oe_permits_requirement_dependency \
         (id, created_at, updated_at, project_id, requirement_id, depends_on_id, dep_type) \
         SELECT $1, t, t, $2, $3, $4, $5 FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(project)
    .bind(requirement)
    .bind(target)
    .bind(on)
    .execute(db)
    .await?;
    Ok(())
}

pub(crate) struct Asked(Vec<Wait>);

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["dependencies", "change_request_id"])?;
        // Only a roadmap that is bound looks at it.
        let _ = fields.get("change_request_id", id)?.optional();
        Ok(Self(fields.get("dependencies", list(0, usize::MAX, wait))?.required()?))
    }
}

/// Whether following the edges leads back to where one started.
fn circular(mut edges: Vec<(String, String)>) -> bool {
    loop {
        let waiting: HashSet<String> = edges.iter().map(|(from, _)| from.clone()).collect();
        let before = edges.len();
        edges.retain(|(_, to)| waiting.contains(to));
        if edges.len() == before {
            return before > 0;
        }
    }
}

#[derive(Serialize)]
struct Shown {
    id: Id,
    on: String,
}

/// The first half of `_write_dependencies`: every one is known, and named once.
pub(crate) async fn known(db: &mut PgConnection, project: &str, waits: &[Wait]) -> Result<(), Stop> {
    let sql = "SELECT id::text FROM oe_permits_requirement WHERE project_id = $1";
    let known: Vec<String> = sqlx::query_scalar(sql).bind(project).fetch_all(db).await?;
    let mut seen = HashSet::new();
    if waits.iter().all(|wait| known.contains(&wait.target) && seen.insert(wait.target.as_str())) {
        Ok(())
    } else {
        Err(REFUSED)
    }
}

/// The edges of a requirement just entered, which no other can wait for yet.
pub(crate) async fn first(db: &mut PgConnection, project: &str, new: &str, waits: &[Wait]) -> Result<(), Stop> {
    known(db, project, waits).await?;
    for wait in waits {
        edge(db, project, new, &wait.target, &wait.on).await?;
    }
    Ok(())
}

pub(crate) async fn depend(ctx: Ctx, _: Principal, asked: Asked, mut change: Change) -> Result<Written, Stop> {
    let (project, requirement) = (ctx.project()?, ctx.id("requirement_id")?);
    open(&ctx, &mut change).await?;
    known(change.db(), project, &asked.0).await?;
    let mut edges: Vec<(String, String)> = sqlx::query_as(
        "SELECT requirement_id::text, depends_on_id::text FROM oe_permits_requirement_dependency \
          WHERE project_id = $1 AND requirement_id <> $2",
    )
    .bind(project)
    .bind(requirement)
    .fetch_all(change.db())
    .await?;
    edges.extend(asked.0.iter().map(|wait| (requirement.to_owned(), wait.target.clone())));
    if circular(edges) {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_permits_requirement_dependency WHERE project_id = $1 AND requirement_id = $2")
        .bind(project)
        .bind(requirement)
        .execute(change.db())
        .await?;
    let mut items = Vec::with_capacity(asked.0.len());
    for wait in asked.0 {
        edge(change.db(), project, requirement, &wait.target, &wait.on).await?;
        items.push(Shown { id: Id(wait.target), on: wait.on });
    }
    let count = items.len();
    let reply = Reply::json(&Page { items, total: count, offset: 0, limit: count })?;
    let history = noted(requirement, "dependencies_set", json!({"count": count, "change_request_id": null}));
    Ok(change.done(reply, history, QUIET))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn circles() {
        let of = |edges: &[(&str, &str)]| {
            circular(edges.iter().map(|(from, to)| ((*from).to_owned(), (*to).to_owned())).collect())
        };
        assert!(!of(&[]));
        assert!(!of(&[("a", "b"), ("b", "c"), ("a", "c")]));
        assert!(of(&[("a", "a")]));
        assert!(of(&[("x", "a"), ("a", "b"), ("b", "c"), ("c", "a")]));
    }
}
