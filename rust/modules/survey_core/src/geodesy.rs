//! The plan and the geodesy of a project without a coordinate system, or on a grid of its own.

use oe_core::{
    Ctx, Db, Outcome, Principal, Reply, Stop,
    json::Writer,
    room,
    stored::{Fraction, Id, Record, Stored, failed, plain},
};
use serde::Serialize;
use serde_json::Value;

const ODD: Stop = Stop::Forward("common points of another shape");
const LIBRARY: Stop = Stop::Forward("needs the coordinate library");
/// Python draws no more points than this.
const MOST: usize = 5000;
/// From here on the answer is read as a long one.
const MANY: usize = 1000;

/// The code of the coordinate system the points are kept in, if there is one.
async fn system(pool: &Db, project: &str) -> Result<Option<i32>, Stop> {
    let code: Option<Option<i32>> = sqlx::query_scalar(
        "SELECT CASE WHEN NOT is_local_grid THEN horizontal_epsg END FROM oe_survey_project_crs WHERE project_id = $1",
    )
    .bind(project)
    .fetch_optional(pool)
    .await?;
    Ok(code.flatten())
}

#[derive(sqlx::FromRow)]
struct Point {
    point_id: String,
    kind: String,
    e: Fraction,
    n: Fraction,
    z: Option<Fraction>,
}

#[derive(Serialize)]
struct Feature {
    #[serde(rename = "type")]
    kind: &'static str,
    geometry: Geometry,
    properties: Properties,
}

#[derive(Serialize)]
struct Geometry {
    #[serde(rename = "type")]
    kind: &'static str,
    coordinates: [Fraction; 2],
}

#[derive(Serialize)]
struct Properties {
    layer: &'static str,
    id: String,
    kind: String,
    e: Fraction,
    n: Fraction,
    z: Option<Fraction>,
}

#[derive(Serialize)]
struct Collection {
    #[serde(rename = "type")]
    kind: &'static str,
}

#[derive(Serialize)]
struct About {
    properties: Grid,
}

#[derive(Serialize)]
struct Grid {
    epsg: Option<i32>,
    local_grid: bool,
}

const POINTS: &str = "SELECT point_id, kind, e::float8 AS e, n::float8 AS n, z::float8 AS z FROM oe_survey_point \
                      WHERE project_id = $1 ORDER BY point_id LIMIT $2";

pub(crate) async fn plan(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let epsg = system(&ctx.pool, project).await?;
    if epsg.is_some_and(|epsg| epsg != 4326) {
        return Err(LIBRARY);
    }
    let points: Vec<Point> =
        sqlx::query_as(POINTS).bind(project).bind(MOST as i64 + 1).fetch_all(&ctx.pool).await.map_err(failed)?;
    if points.windows(2).any(|pair| pair[0].point_id == pair[1].point_id) {
        return Err(Stop::Forward("points in an order only the database knows"));
    }
    if points.len() > MANY {
        room::big().await?;
    }
    let mut answer = Writer::default();
    answer.fields(&Collection { kind: "FeatureCollection" })?;
    answer.open_list("features")?;
    // Four decimal places are stored, so there is nothing to round to eight.
    for Point { point_id, kind, e, n, z } in points.into_iter().take(MOST) {
        answer.entry(&Feature {
            kind: "Feature",
            geometry: Geometry { kind: "Point", coordinates: [e, n] },
            properties: Properties { layer: "points", id: point_id, kind, e, n, z },
        })?;
    }
    answer.close_list();
    answer.fields(&About { properties: Grid { epsg, local_grid: epsg.is_none() } })?;
    answer.finish()
}

/// The spot of a scale factor. Without a coordinate system it only has to be one.
pub(crate) fn spot(ctx: &Ctx) -> Result<(), Stop> {
    for (name, from, to) in [("e", f64::MIN, f64::MAX), ("n", f64::MIN, f64::MAX), ("h", -500.0, 9000.0)] {
        measure(ctx, name, from, to)?;
    }
    if measure(ctx, "d", 0.0, 100_000.0)? == Some(0.0) {
        return Err(Stop::Forward("Python words this refusal"));
    }
    Ok(())
}

fn measure(ctx: &Ctx, name: &str, from: f64, to: f64) -> Result<Option<f64>, Stop> {
    let Some(text) = ctx.query(name) else { return Ok(None) };
    let digits = text.strip_prefix('-').unwrap_or(text);
    let simple = digits.starts_with(|c: char| c.is_ascii_digit())
        && digits.ends_with(|c: char| c.is_ascii_digit())
        && digits.bytes().all(|b| b.is_ascii_digit() || b == b'.');
    let read = if simple { text.parse::<f64>().ok() } else { None };
    read.filter(|read| (from..=to).contains(read)).map(Some).ok_or(Stop::Forward("Python words this refusal"))
}

pub(crate) async fn scale_factor(ctx: Ctx, _: Principal) -> Outcome {
    match system(&ctx.pool, ctx.project()?).await? {
        None | Some(0) => Reply::json(&None::<()>),
        Some(_) => Err(LIBRARY),
    }
}

#[derive(Serialize)]
struct Common {
    point_id: String,
    x: f64,
    y: f64,
    e: f64,
    n: f64,
    #[serde(rename = "use")]
    used: bool,
}

/// A common point as it is stored, with every coordinate as a fraction.
fn common(stored: &Record) -> Option<Common> {
    let place = |name: &str| stored.get(name)?.as_f64().filter(|place| plain(*place));
    let point_id = stored.get("point_id")?.as_str().filter(|id| (1..=64).contains(&id.chars().count()))?;
    let used = stored.get("use").map_or(Some(true), Value::as_bool)?;
    Some(Common { point_id: point_id.to_owned(), x: place("x")?, y: place("y")?, e: place("e")?, n: place("n")?, used })
}

#[derive(Default, sqlx::FromRow)]
struct Kept {
    linear_unit: String,
    local_grid_epsg: Option<i32>,
    local_points: Stored<Vec<Record>>,
    apply_local_grid: bool,
    residual_tol_mm: Option<Fraction>,
    scale_tol_ppm: Option<Fraction>,
    csf_height_m: Option<Fraction>,
    reference_distance_m: Option<Fraction>,
}

#[derive(Serialize)]
struct Geodesy {
    linear_unit: String,
    local_grid_epsg: Option<i32>,
    local_points: Vec<Common>,
    apply_local_grid: bool,
    residual_tol_mm: Option<Fraction>,
    scale_tol_ppm: Option<Fraction>,
    csf_height_m: Option<Fraction>,
    reference_distance_m: Option<Fraction>,
    project_id: Id,
    effective_unit: String,
    solution: Option<()>,
    scale: Option<()>,
}

const SETTINGS: &str = "SELECT linear_unit, local_grid_epsg, local_points::text AS local_points, apply_local_grid, \
     residual_tol_mm::float8 AS residual_tol_mm, scale_tol_ppm::float8 AS scale_tol_ppm, \
     csf_height_m::float8 AS csf_height_m, reference_distance_m::float8 AS reference_distance_m \
     FROM oe_survey_geodesy WHERE project_id = $1";

pub(crate) async fn settings(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    if system(&ctx.pool, project).await?.is_some_and(|code| code != 0) {
        return Err(LIBRARY);
    }
    let kept: Option<Kept> = sqlx::query_as(SETTINGS).bind(project).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let kept = kept.unwrap_or_default();
    if !matches!(kept.linear_unit.as_str(), "" | "m" | "ft" | "ftUS") {
        return Err(Stop::Forward("a unit Python does not answer with"));
    }
    let points: Option<Vec<Common>> = kept.local_points.0.iter().map(common).collect();
    let local_points = points.ok_or(ODD)?;
    if local_points.iter().filter(|point| point.used).count() > 1 {
        return Err(Stop::Forward("Python fits the grid"));
    }
    let above_zero = [&kept.residual_tol_mm, &kept.scale_tol_ppm, &kept.reference_distance_m];
    if above_zero.into_iter().flatten().any(|limit| limit.0 <= 0.0) {
        return Err(Stop::Forward("a limit Python does not answer with"));
    }
    let effective_unit = if kept.linear_unit.is_empty() { "m".to_owned() } else { kept.linear_unit.clone() };
    Reply::json(&Geodesy {
        linear_unit: kept.linear_unit,
        local_grid_epsg: kept.local_grid_epsg,
        local_points,
        apply_local_grid: kept.apply_local_grid,
        residual_tol_mm: kept.residual_tol_mm,
        scale_tol_ppm: kept.scale_tol_ppm,
        csf_height_m: kept.csf_height_m,
        reference_distance_m: kept.reference_distance_m,
        project_id: Id(project.to_owned()),
        effective_unit,
        solution: None,
        scale: None,
    })
}
