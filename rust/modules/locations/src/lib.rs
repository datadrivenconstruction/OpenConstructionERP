//! The location tree of a project. The path of a location is built from the codes above it.

mod policy;
mod reads;
mod write;

use std::collections::{HashMap, HashSet};

use http::Method;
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
    let named = |permission| Access::ProjectInBody { permission: Some(permission), rule: Rule::Shared };
    let remove = Access::NoProject {
        permission: Some("locations.delete"),
        reason: "the handler checks the project the record belongs to",
    };
    // Creating and changing a location run the validation rules, which stay in Python.
    Module::new("locations")
        .get("get_settings", "/api/v1/locations/settings", of_project, State::On, reads::settings)
        .get("location_at_point", "/api/v1/locations/at-point", of_project, State::On, reads::at_point)
        .get("element_map", "/api/v1/locations/element-map", of_project, State::On, reads::element_map)
        .shipped("list_presets", "/api/v1/locations/presets", Access::Permission(READ))
        .get("list_locations", "/api/v1/locations/", of_project, State::On, locations)
        .get("get_location", "/api/v1/locations/{location_id}", by_id, State::On, location)
        .get("location_references", "/api/v1/locations/{location_id}/references", by_id, State::On, references)
        .write_body(
            "update_settings",
            Method::PUT,
            "/api/v1/locations/settings",
            Access::Project { permission: Some("locations.settings"), rule: Rule::Shared },
            State::On,
            policy::update,
        )
        .write_body("resolve", Method::POST, "/api/v1/locations/resolve", named(READ), State::On, write::resolve)
        .write_body(
            "import_takt",
            Method::POST,
            "/api/v1/locations/import/takt",
            named("locations.import"),
            State::On,
            write::import_takt,
        )
        .write(
            "delete_location",
            Method::DELETE,
            "/api/v1/locations/{location_id}",
            remove,
            State::On,
            write::delete_location,
        )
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

macro_rules! locations {
    ($tail:literal) => {
        concat!(
            "SELECT s.id, s.project_id, s.parent_id, s.kind, s.code, s.name, s.description, s.sort_order, ",
            "s.sheet_document_id, s.sheet_page, NULLIF(s.polygon::text, 'null') AS polygon_text, s.bim_storey, ",
            "s.bim_group_id, s.bim_element_ids::text AS bim_element_ids, s.takt_location_id, ",
            "s.area_sqm::text AS area_sqm, s.metadata::text AS metadata, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM oe_locations_location s WHERE ",
            $tail
        )
    };
}

const LOCATIONS: &str = locations!("s.project_id = $1 ORDER BY s.sort_order, s.code");
/// The locations with the ids `$1`, in the order of the ids.
const NAMED: &str = locations!("s.id = ANY($1) ORDER BY array_position($1, s.id::text)");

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

/// Read the shapes, which are stored as text.
fn shaped(mut rows: Vec<Location>) -> Result<Vec<Location>, Stop> {
    for row in &mut rows {
        let Some(text) = &row.polygon_text else { continue };
        let points: Vec<Vec<f64>> =
            serde_json::from_str(text).map_err(|_| Stop::Forward("a stored shape Python reads its own way"))?;
        if !points.iter().flatten().all(|&value| plain(value)) {
            return Err(Stop::Forward("a number the two sides write differently"));
        }
        row.polygon = Some(points);
    }
    Ok(rows)
}

async fn tree(ctx: &Ctx, project: &str) -> Result<Vec<Location>, Stop> {
    let mut rows = shaped(sqlx::query_as(LOCATIONS).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?)?;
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

/// The tables that point at a location, under the names the answer gives them.
const REFERENCING: [(&str, &str); 8] = [
    ("ncr", "SELECT count(*) FROM oe_ncr_ncr WHERE location_id::text = ANY($1)"),
    ("punch_item", "SELECT count(*) FROM oe_punchlist_item WHERE location_id::text = ANY($1)"),
    ("rfi", "SELECT count(*) FROM oe_rfi_rfi WHERE location_id::text = ANY($1)"),
    ("inspection", "SELECT count(*) FROM oe_inspections_inspection WHERE location_id::text = ANY($1)"),
    ("as_built", "SELECT count(*) FROM oe_cc_asbuilt_record WHERE location_id::text = ANY($1)"),
    ("progress_entry", "SELECT count(*) FROM oe_progress_entry WHERE location_id::text = ANY($1)"),
    ("progress_plan", "SELECT count(*) FROM oe_progress_plan WHERE location_id::text = ANY($1)"),
    ("photo", "SELECT count(*) FROM oe_documents_photo WHERE location_id::text = ANY($1)"),
];

#[derive(Serialize)]
struct Reference {
    target_kind: &'static str,
    count: i64,
}

/// What points at the location or at anything below it.
async fn references(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("location_id")?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_locations_location WHERE id = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await?;
    let project = project.ok_or(Stop::Forward("Python words this refusal"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let below: Vec<(String, Option<String>)> =
        sqlx::query_as("SELECT id, parent_id FROM oe_locations_location WHERE project_id = $1")
            .bind(&project)
            .fetch_all(&ctx.pool)
            .await?;
    let mut children: HashMap<&str, Vec<&str>> = HashMap::new();
    for (child, parent) in &below {
        if let Some(parent) = parent {
            children.entry(parent).or_default().push(child);
        }
    }
    let (mut ids, mut seen, mut stack) = (Vec::new(), HashSet::new(), vec![id]);
    while let Some(at) = stack.pop() {
        if seen.insert(at) {
            ids.push(at.to_owned());
            stack.extend(children.get(at).into_iter().flatten().copied());
        }
    }
    let mut found = Vec::new();
    for (target_kind, counting) in REFERENCING {
        let count: i64 = sqlx::query_scalar(counting).bind(&ids).fetch_one(&ctx.pool).await?;
        if count > 0 {
            found.push(Reference { target_kind, count });
        }
    }
    Reply::json(&found)
}
