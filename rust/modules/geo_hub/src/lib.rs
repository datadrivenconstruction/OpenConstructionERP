//! The map: anchors, tilesets, layers, overlays, viewpoints and the pins of the projects.
//!
//! Coordinates are exact decimals and leave with the digits of their column. What is not found
//! is left to Python, which words the refusal.

use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, Postgres, QueryBuilder, postgres::PgRow};

mod mapped;
mod pins;
mod surveys;
mod write;
mod write_more;

const READ: &str = "geo_hub.read";
const OWNED: &str = "the handler checks the project; an administrator also reads one that is not on file";

#[must_use]
pub fn module() -> Module {
    let owned = Access::NoProject { permission: Some(READ), reason: OWNED };
    let module = Module::new("geo_hub")
        .get("list_anchors", "/api/v1/geo-hub/anchors/", owned, State::On, list_anchors)
        .get("get_anchor", "/api/v1/geo-hub/anchors/{anchor_id}", owned, State::On, get_anchor)
        .get("list_tilesets", "/api/v1/geo-hub/tilesets/", owned, State::On, list_tilesets)
        .get("get_tileset", "/api/v1/geo-hub/tilesets/{tileset_id}", owned, State::On, get_tileset)
        .get("list_tile_jobs", "/api/v1/geo-hub/jobs/", owned, State::On, list_jobs)
        .get("get_tile_job", "/api/v1/geo-hub/jobs/{job_id}", owned, State::On, get_job)
        .get("list_imagery_layers", "/api/v1/geo-hub/imagery-layers/", owned, State::On, list_imagery)
        .get(
            "list_terrain_sources",
            "/api/v1/geo-hub/terrain-sources/",
            Access::Permission(READ),
            State::On,
            list_terrain,
        )
        .get("list_viewpoints", "/api/v1/geo-hub/viewpoints/", owned, State::On, list_viewpoints)
        .get("list_overlays", "/api/v1/geo-hub/overlays/", owned, State::On, list_overlays)
        .get("list_raster_overlays", "/api/v1/geo-hub/raster-overlays/", owned, State::On, list_rasters)
        .get("get_raster_overlay", "/api/v1/geo-hub/raster-overlays/{overlay_id}", owned, State::On, get_raster)
        .get("list_anchored_projects", "/api/v1/geo-hub/projects", owned, State::On, pins::list_anchored_projects)
        .get("get_map_config", "/api/v1/geo-hub/map-config/{project_id}", owned, State::On, mapped::config)
        .get("get_map_summary", "/api/v1/geo-hub/map-summary/{project_id}", owned, State::On, mapped::summary)
        .get("list_hse_pins", "/api/v1/geo-hub/projects/{project_id}/hse-pins", owned, State::On, mapped::incidents)
        .get(
            "list_punchlist_pins",
            "/api/v1/geo-hub/projects/{project_id}/punchlist-pins",
            owned,
            State::On,
            mapped::snags,
        )
        .get(
            "list_diary_photo_pins",
            "/api/v1/geo-hub/projects/{project_id}/diary-photo-pins",
            owned,
            State::On,
            mapped::photos,
        );
    surveys::routes(write_more::declare(write::routes(module)))
}

/// A record that belongs to a project.
trait Owned: Serialize + for<'r> FromRow<'r, PgRow> + Send + Unpin {
    fn project(&self) -> &str;
}

/// A record struct, its owner and `SELECT` of it from `t`. Every record ends in `metadata_`
/// (the name Python's schemas give it on the way out) and the two moments.
macro_rules! records {
    ($($name:ident, $select:ident, $table:literal, $columns:expr, { $($field:ident: $kind:ty,)* })*) => {$(
        #[derive(Debug, Serialize, FromRow)]
        struct $name {
            id: Id,
            $($field: $kind,)*
            metadata_: Stored<Record>,
            created_at: String,
            updated_at: String,
        }

        const $select: &str = concat!(
            "SELECT t.id, ",
            $columns,
            " t.metadata::text AS metadata_, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM ",
            $table,
            " t "
        );
    )*};
}

records! {
    Anchor, ANCHORS, "oe_geo_hub_anchor",
    "t.project_id, t.lat, t.lon, t.alt, t.epsg_code, t.region_code, t.address, t.accuracy_m,",
    {
        project_id: Id,
        lat: Money,
        lon: Money,
        alt: Money,
        epsg_code: i32,
        region_code: Option<String>,
        address: Option<String>,
        accuracy_m: Option<Money>,
    }

    Tileset, TILESETS, "oe_geo_hub_tileset",
    concat!(
        "t.project_id, t.source_kind, t.source_id, t.name, t.bucket, t.prefix, t.tileset_json_uri, \
         t.bounding_volume::text AS bounding_volume, t.geometric_error, t.tile_format, t.tile_count::bigint AS tile_count, \
         t.total_bytes::bigint AS total_bytes, t.status, ",
        moment!("t.generated_at"),
        " AS generated_at, t.generation_job_id,"
    ),
    {
        project_id: Id,
        source_kind: String,
        source_id: Id,
        name: String,
        bucket: String,
        prefix: String,
        tileset_json_uri: Option<String>,
        bounding_volume: Option<Stored<Option<Record>>>,
        geometric_error: Money,
        tile_format: String,
        tile_count: i64,
        total_bytes: i64,
        status: String,
        generated_at: Option<String>,
        generation_job_id: Option<Id>,
    }

    Job, JOBS, "oe_geo_hub_tile_job",
    concat!(
        "t.project_id, t.tileset_id, t.source_kind, t.source_id, t.requested_by, t.state, t.progress_pct, ",
        moment!("t.started_at"),
        " AS started_at, ",
        moment!("t.completed_at"),
        " AS completed_at, t.error_message, t.output_uri,"
    ),
    {
        project_id: Id,
        tileset_id: Option<Id>,
        source_kind: String,
        source_id: Id,
        requested_by: Option<Id>,
        state: String,
        progress_pct: i32,
        started_at: Option<String>,
        completed_at: Option<String>,
        error_message: Option<String>,
        output_uri: Option<String>,
    }

    Imagery, IMAGERY, "oe_geo_hub_imagery_layer",
    "t.project_id, t.name, t.provider, t.url_template, t.attribution, t.requires_api_key, \
     t.default_for_project, t.is_visible,",
    {
        project_id: Id,
        name: String,
        provider: String,
        url_template: String,
        attribution: String,
        requires_api_key: bool,
        default_for_project: bool,
        is_visible: bool,
    }

    Terrain, TERRAIN, "oe_geo_hub_terrain_source",
    "t.name, t.provider, t.endpoint, t.is_default,",
    {
        name: String,
        provider: String,
        endpoint: Option<String>,
        is_default: bool,
    }

    Viewpoint, VIEWPOINTS, "oe_geo_hub_viewpoint",
    "t.project_id, t.name, t.description, t.camera_lat, t.camera_lon, t.camera_alt, t.heading, t.pitch, \
     t.roll, t.created_by,",
    {
        project_id: Id,
        name: String,
        description: Option<String>,
        camera_lat: Money,
        camera_lon: Money,
        camera_alt: Money,
        heading: Money,
        pitch: Money,
        roll: Money,
        created_by: Option<Id>,
    }

    Overlay, OVERLAYS, "oe_geo_hub_overlay",
    "t.project_id, t.name, t.kind, t.geojson::text AS geojson, t.source_file, t.style::text AS style, \
     t.is_visible, t.source_event_id,",
    {
        project_id: Id,
        name: String,
        kind: String,
        geojson: Stored<Record>,
        source_file: Option<String>,
        style: Stored<Record>,
        is_visible: bool,
        source_event_id: Option<String>,
    }

    Raster, RASTERS, "oe_geo_hub_raster_overlay",
    "t.project_id, t.name, t.source_kind, t.source_blob_url, t.source_page, t.raster_blob_url, \
     t.raster_width_px, t.raster_height_px, t.corners_geojson::text AS corners_geojson, t.rotation_deg, \
     t.opacity, t.crop_polygon_geojson::text AS crop_polygon_geojson, t.z_order, t.visible, t.created_by,",
    {
        project_id: Id,
        name: String,
        source_kind: String,
        source_blob_url: Option<String>,
        source_page: i32,
        raster_blob_url: Option<String>,
        raster_width_px: i32,
        raster_height_px: i32,
        corners_geojson: Stored<Vec<Value>>,
        rotation_deg: Money,
        opacity: Money,
        crop_polygon_geojson: Option<Stored<Option<Record>>>,
        z_order: i32,
        visible: bool,
        created_by: Option<Id>,
    }
}

macro_rules! owned {
    ($($name:ident),*) => {$(
        impl Owned for $name {
            fn project(&self) -> &str {
                &self.project_id.0
            }
        }
    )*};
}

owned!(Anchor, Tileset, Job, Raster);

/// The rule of this module: an administrator passes, also for a project that is not on file.
/// Python words the refusal in the language of the reader.
async fn may_see(ctx: &Ctx, user: &Principal, project: &str) -> Result<(), Stop> {
    if user.is_admin() {
        return Ok(());
    }
    match projects::check(&ctx.pool, project, user, Rule::Shared).await {
        Err(Stop::Refuse(_)) => Err(Stop::Forward("Python words this refusal")),
        other => other,
    }
}

/// The `?project_id=` of a list, once the user may see it.
async fn asked_project<'a>(ctx: &'a Ctx, user: &Principal) -> Result<&'a str, Stop> {
    let project = ask::required(ask::id(ctx, "project_id")?)?;
    may_see(ctx, user, project).await?;
    Ok(project)
}

async fn all<T>(ctx: &Ctx, mut query: QueryBuilder<Postgres>) -> Outcome
where
    T: Serialize + for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    let rows: Vec<T> = query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

/// The rows of a project in the order of the Python repository, ties by id.
fn of_project(select: &str, project: &str) -> QueryBuilder<Postgres> {
    let mut query = QueryBuilder::new(select);
    query.push("WHERE t.project_id = ").push_bind(project.to_owned());
    query
}

async fn one<T: Owned>(ctx: &Ctx, user: &Principal, select: &str, parameter: &str, also: &str) -> Outcome {
    let mut query = QueryBuilder::<Postgres>::new(select);
    query.push("WHERE t.id = ").push_bind(ctx.id(parameter)?.to_owned()).push(also);
    let row: Option<T> = query.build_query_as().fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such record, which Python says in its own words"))?;
    may_see(ctx, user, row.project()).await?;
    Reply::json(&row)
}

/// `offset` and `limit`, 50 rows without one and 200 at most.
fn paging(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50);
    Ok((limit, offset))
}

/// A filter that Python leaves out when it is empty.
fn filled<'a>(ctx: &'a Ctx, name: &str) -> Result<Option<&'a str>, Stop> {
    match ctx.query(name).filter(|value| !value.is_empty()) {
        Some(value) if value.contains('\0') => Err(Stop::Forward("a text the database refuses")),
        other => Ok(other),
    }
}

async fn list_anchors(ctx: Ctx, user: Principal) -> Outcome {
    let project = asked_project(&ctx, &user).await?;
    let mut query = of_project(ANCHORS, project);
    query.push(" LIMIT 1");
    all::<Anchor>(&ctx, query).await
}

async fn get_anchor(ctx: Ctx, user: Principal) -> Outcome {
    one::<Anchor>(&ctx, &user, ANCHORS, "anchor_id", "").await
}

/// A page of what a project has, newest first, narrowed by one column.
async fn newest<T>(ctx: &Ctx, user: &Principal, select: &str, column: &str, parameter: &str) -> Outcome
where
    T: Serialize + for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    let (limit, offset) = paging(ctx)?;
    let narrowed = filled(ctx, parameter)?;
    let mut query = of_project(select, asked_project(ctx, user).await?);
    if let Some(value) = narrowed {
        query.push(column).push_bind(value.to_owned());
    }
    query.push(" ORDER BY t.created_at DESC, t.id LIMIT ").push_bind(limit).push(" OFFSET ").push_bind(offset);
    all::<T>(ctx, query).await
}

async fn list_tilesets(ctx: Ctx, user: Principal) -> Outcome {
    newest::<Tileset>(&ctx, &user, TILESETS, " AND t.status = ", "tileset_status").await
}

async fn get_tileset(ctx: Ctx, user: Principal) -> Outcome {
    one::<Tileset>(&ctx, &user, TILESETS, "tileset_id", "").await
}

async fn list_jobs(ctx: Ctx, user: Principal) -> Outcome {
    newest::<Job>(&ctx, &user, JOBS, " AND t.state = ", "state").await
}

async fn get_job(ctx: Ctx, user: Principal) -> Outcome {
    one::<Job>(&ctx, &user, JOBS, "job_id", "").await
}

async fn list_imagery(ctx: Ctx, user: Principal) -> Outcome {
    let mut query = of_project(IMAGERY, asked_project(&ctx, &user).await?);
    query.push(" ORDER BY t.default_for_project DESC, t.created_at, t.id LIMIT 100");
    all::<Imagery>(&ctx, query).await
}

async fn list_terrain(ctx: Ctx, _: Principal) -> Outcome {
    let mut query = QueryBuilder::new(TERRAIN);
    query.push("ORDER BY t.is_default DESC, t.name, t.id LIMIT 100");
    all::<Terrain>(&ctx, query).await
}

async fn list_viewpoints(ctx: Ctx, user: Principal) -> Outcome {
    let mut query = of_project(VIEWPOINTS, asked_project(&ctx, &user).await?);
    query.push(" ORDER BY t.created_at, t.id LIMIT 100");
    all::<Viewpoint>(&ctx, query).await
}

async fn list_overlays(ctx: Ctx, user: Principal) -> Outcome {
    let kind = filled(&ctx, "kind")?;
    let mut query = of_project(OVERLAYS, asked_project(&ctx, &user).await?);
    if let Some(kind) = kind {
        query.push(" AND t.kind = ").push_bind(kind.to_owned());
    }
    query.push(" ORDER BY t.created_at, t.id LIMIT 200");
    all::<Overlay>(&ctx, query).await
}

async fn list_rasters(ctx: Ctx, user: Principal) -> Outcome {
    let hidden_too = ask::flag(&ctx, "include_hidden")?.unwrap_or(true);
    let mut query = of_project(RASTERS, asked_project(&ctx, &user).await?);
    query.push(" AND t.deleted_at IS NULL");
    if !hidden_too {
        query.push(" AND t.visible");
    }
    query.push(" ORDER BY t.z_order, t.created_at, t.id LIMIT 200");
    all::<Raster>(&ctx, query).await
}

async fn get_raster(ctx: Ctx, user: Principal) -> Outcome {
    one::<Raster>(&ctx, &user, RASTERS, "overlay_id", " AND t.deleted_at IS NULL").await
}
