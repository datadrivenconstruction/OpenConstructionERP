//! The location tree of a project. The path of a location is built from the codes above it.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, moment, projects,
    stored::{Id, Record, Stored, failed, plain},
};
use serde::Serialize;
use sqlx::FromRow;

const READ: &str = "locations.read";

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let by_id =
        Access::NoProject { permission: Some(READ), reason: "the handler checks the project the record belongs to" };
    Module::new("locations")
        .shipped("list_presets", "/api/v1/locations/presets", Access::Permission(READ))
        .get("list_locations", "/api/v1/locations/", of_project, State::On, locations)
        .get("get_location", "/api/v1/locations/{location_id}", by_id, State::On, location)
}

#[derive(Serialize, FromRow)]
struct Location {
    id: Id,
    project_id: Id,
    parent_id: Option<Id>,
    kind: String,
    code: String,
    name: String,
    description: String,
    sort_order: i32,
    sheet_document_id: Option<String>,
    sheet_page: Option<i32>,
    #[serde(skip_serializing)]
    polygon_text: Option<String>,
    #[sqlx(skip)]
    polygon: Option<Vec<Vec<f64>>>,
    bim_storey: Option<String>,
    bim_group_id: Option<Id>,
    bim_element_ids: Stored<Vec<String>>,
    takt_location_id: Option<Id>,
    area_sqm: Option<String>,
    metadata: Stored<Record>,
    #[sqlx(skip)]
    path: String,
    created_at: String,
    updated_at: String,
}

const LOCATIONS: &str = concat!(
    "SELECT s.id, s.project_id, s.parent_id, s.kind, s.code, s.name, s.description, s.sort_order, ",
    "s.sheet_document_id, s.sheet_page, NULLIF(s.polygon::text, 'null') AS polygon_text, s.bim_storey, ",
    "s.bim_group_id, s.bim_element_ids::text AS bim_element_ids, s.takt_location_id, ",
    "s.area_sqm::text AS area_sqm, s.metadata::text AS metadata, ",
    moment!("s.created_at"),
    " AS created_at, ",
    moment!("s.updated_at"),
    " AS updated_at FROM oe_locations_location s WHERE s.project_id = $1 ORDER BY s.sort_order, s.code"
);

/// The codes from the root down, as `location_paths` of the Python service joins them.
fn paths(rows: &[Location]) -> Vec<String> {
    let by_id: HashMap<&str, &Location> = rows.iter().map(|row| (row.id.0.as_str(), row)).collect();
    rows.iter()
        .map(|row| {
            let (mut parts, mut seen) = (Vec::new(), HashSet::new());
            let mut current = Some(row);
            while let Some(at) = current.filter(|at| seen.insert(at.id.0.as_str())) {
                parts.push(at.code.as_str());
                current = at.parent_id.as_ref().and_then(|parent| by_id.get(parent.0.as_str()).copied());
            }
            parts.reverse();
            parts.join(" / ")
        })
        .collect()
}

async fn tree(ctx: &Ctx, project: &str) -> Result<Vec<Location>, Stop> {
    let mut rows: Vec<Location> = sqlx::query_as(LOCATIONS).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    for row in &mut rows {
        let Some(text) = &row.polygon_text else { continue };
        let points: Vec<Vec<f64>> =
            serde_json::from_str(text).map_err(|_| Stop::Forward("a stored shape Python reads its own way"))?;
        if !points.iter().flatten().all(|&value| plain(value)) {
            return Err(Stop::Forward("a number the two sides write differently"));
        }
        row.polygon = Some(points);
    }
    let paths = paths(&rows);
    for (row, path) in rows.iter_mut().zip(paths) {
        row.path = if path.is_empty() { row.code.clone() } else { path };
    }
    Ok(rows)
}

async fn locations(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&tree(&ctx, ctx.project()?).await?)
}

async fn location(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("location_id")?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_locations_location WHERE id = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await?;
    let project = project.ok_or(Stop::Forward("Python words this refusal"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let found = tree(&ctx, &project).await?.into_iter().find(|row| row.id.0 == id);
    Reply::json(&found.ok_or(Stop::Forward("the location is gone"))?)
}
