//! What is drawn on a DWG drawing: annotations, pins, saved groups and the parsed versions. Uploading,
//! converting and the drawing list, whose status depends on the converter installed, are Python's.

use http::StatusCode;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Refusal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let read = Access::NoProject {
        permission: Some("dwg_takeoff.read"),
        reason: "the project is that of the drawing, checked once it is read",
    };
    Module::new("dwg_takeoff")
        .get("list_annotations", "/api/v1/dwg-takeoff/annotations/", read, State::On, annotations)
        .get("get_pins", "/api/v1/dwg-takeoff/pins/", read, State::On, pins)
        .get("list_entity_groups", "/api/v1/dwg-takeoff/groups/", read, State::On, groups)
        .get("list_drawing_versions", "/api/v1/dwg-takeoff/drawings/{drawing_id}/versions/", read, State::On, versions)
}

/// The drawing has to be there and in a project the caller may see.
async fn gate(ctx: &Ctx, user: &Principal, drawing: &str) -> Result<(), Stop> {
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id::text FROM oe_dwg_takeoff_drawing WHERE id = $1")
            .bind(drawing)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let Some(project) = project else {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Drawing not found").into());
    };
    projects::check(&ctx.pool, &project, user, Rule::Shared).await
}

#[derive(FromRow, Serialize)]
struct Annotation {
    id: Id,
    project_id: Id,
    drawing_id: Id,
    drawing_version_id: Option<Id>,
    annotation_type: String,
    geometry: Stored<Record>,
    text: Option<String>,
    color: String,
    line_width: i32,
    thickness: f64,
    layer_name: String,
    measurement_value: Option<f64>,
    measurement_unit: Option<String>,
    scale_override: Option<f64>,
    linked_boq_position_id: Option<String>,
    linked_task_id: Option<String>,
    linked_punch_item_id: Option<String>,
    created_by: String,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! annotation {
    ($tail:literal) => {
        concat!(
            "SELECT id::text AS id, project_id::text AS project_id, drawing_id::text AS drawing_id, \
             drawing_version_id::text AS drawing_version_id, annotation_type, geometry::text AS geometry, text, \
             color, line_width, thickness::float8 AS thickness, layer_name, \
             measurement_value::float8 AS measurement_value, measurement_unit, \
             scale_override::float8 AS scale_override, linked_boq_position_id, linked_task_id, \
             linked_punch_item_id, created_by, metadata::text AS metadata, ",
            moment!("created_at"),
            " AS created_at, ",
            moment!("updated_at"),
            " AS updated_at FROM oe_dwg_takeoff_annotation WHERE drawing_id = $1",
            $tail
        )
    };
}

/// The required `drawing_id` of the query, gated.
async fn asked<'a>(ctx: &'a Ctx, user: &Principal) -> Result<&'a str, Stop> {
    let drawing = ask::required(ask::id(ctx, "drawing_id")?)?;
    gate(ctx, user, drawing).await?;
    Ok(drawing)
}

fn window(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    let limit = ask::whole(ctx, "limit", 1, 500)?.unwrap_or(200);
    Ok((limit, ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0)))
}

async fn annotations(ctx: Ctx, user: Principal) -> Outcome {
    let (limit, offset) = window(&ctx)?;
    let drawing = asked(&ctx, &user).await?;
    let rows: Vec<Annotation> = sqlx::query_as(annotation!(
        " AND ($2::text IS NULL OR annotation_type = $2) \
          ORDER BY oe_dwg_takeoff_annotation.created_at DESC LIMIT $3 OFFSET $4"
    ))
    .bind(drawing)
    .bind(ctx.query("type"))
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

async fn pins(ctx: Ctx, user: Principal) -> Outcome {
    let drawing = asked(&ctx, &user).await?;
    let rows: Vec<Annotation> = sqlx::query_as(annotation!(
        " AND (linked_task_id IS NOT NULL OR linked_punch_item_id IS NOT NULL) \
          ORDER BY oe_dwg_takeoff_annotation.created_at DESC"
    ))
    .bind(drawing)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

#[derive(FromRow, Serialize)]
struct Group {
    id: Id,
    drawing_id: Id,
    entity_ids: Stored<Vec<String>>,
    name: String,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

async fn groups(ctx: Ctx, user: Principal) -> Outcome {
    let (limit, offset) = window(&ctx)?;
    let drawing = asked(&ctx, &user).await?;
    let rows: Vec<Group> = sqlx::query_as(concat!(
        "SELECT id::text AS id, drawing_id::text AS drawing_id, entity_ids::text AS entity_ids, name, \
         metadata::text AS metadata, ",
        moment!("created_at"),
        " AS created_at, ",
        moment!("updated_at"),
        " AS updated_at FROM oe_dwg_entity_group WHERE drawing_id = $1 \
          ORDER BY oe_dwg_entity_group.created_at DESC LIMIT $2 OFFSET $3"
    ))
    .bind(drawing)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

#[derive(FromRow)]
struct VersionRow {
    id: Id,
    drawing_id: Id,
    version_number: i32,
    layers: Option<Stored<Value>>,
    entities_key: Option<String>,
    entity_count: i32,
    extents: Stored<Record>,
    units: Option<String>,
    status: String,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Version {
    id: Id,
    drawing_id: Id,
    version_number: i32,
    layers: Vec<Value>,
    entities_key: Option<String>,
    entity_count: i32,
    extents: Stored<Record>,
    units: Option<String>,
    status: String,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

/// A list, or the older map by layer name, as a list of objects.
fn layers(held: Option<Stored<Value>>) -> Result<Vec<Value>, Stop> {
    let layers: Vec<Value> = match held.map(|stored| stored.0) {
        Some(Value::Array(layers)) => layers,
        Some(Value::Object(by_name)) => by_name.into_iter().map(|(_, layer)| layer).collect(),
        _ => Vec::new(),
    };
    if layers.iter().all(Value::is_object) { Ok(layers) } else { Err(Stop::Forward("a layer that is no object")) }
}

async fn versions(ctx: Ctx, user: Principal) -> Outcome {
    let drawing = ctx.id("drawing_id")?;
    gate(&ctx, &user, drawing).await?;
    let rows: Vec<VersionRow> = sqlx::query_as(concat!(
        "SELECT id::text AS id, drawing_id::text AS drawing_id, version_number, layers::text AS layers, \
         entities_key, entity_count, extents::text AS extents, units, status, metadata::text AS metadata, ",
        moment!("created_at"),
        " AS created_at, ",
        moment!("updated_at"),
        " AS updated_at FROM oe_dwg_takeoff_drawing_version WHERE drawing_id = $1 ORDER BY version_number DESC"
    ))
    .bind(drawing)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let out = rows
        .into_iter()
        .map(|row| {
            Ok(Version {
                id: row.id,
                drawing_id: row.drawing_id,
                version_number: row.version_number,
                layers: layers(row.layers)?,
                entities_key: row.entities_key,
                entity_count: row.entity_count,
                extents: row.extents,
                units: row.units,
                status: row.status,
                metadata: row.metadata,
                created_at: row.created_at,
                updated_at: row.updated_at,
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&out)
}
