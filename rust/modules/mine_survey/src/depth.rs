//! The materials of a unit and the blast patterns with their checked holes. Drives, files and the
//! stake list stay with Python.

use http::StatusCode;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask,
    num::sure,
    projects,
    stored::{Id, failed},
};
use serde::Serialize;

use crate::{
    period::{Finding, judged},
    rules,
    write::refuse,
};

pub(crate) fn declare(module: Module) -> Module {
    let read = Access::NoProject { permission: Some("survey.read"), reason: "the handler checks the project" };
    let project = Access::Project { permission: Some("survey.read"), rule: Rule::Shared };
    module
        .get("list_materials", "/api/v1/mine-survey/units/{unit_id}/materials", read, State::On, list_materials)
        .get(
            "list_patterns",
            "/api/v1/mine-survey/projects/{project_id}/blast-patterns",
            project,
            State::On,
            list_patterns,
        )
        .get("pattern_detail", "/api/v1/mine-survey/blast-patterns/{pattern_id}", read, State::On, pattern_detail)
}

#[derive(sqlx::FromRow)]
struct MaterialRow {
    id: Id,
    unit_id: Id,
    material: String,
    name: String,
    density_t_m3: Option<f64>,
    ring: String,
    source: String,
    source_filename: String,
}

#[derive(Serialize)]
struct Material {
    id: Id,
    unit_id: Id,
    material: String,
    name: String,
    density_t_m3: Option<f64>,
    ring: Vec<(f64, f64)>,
    area_m2: f64,
    source: String,
    source_filename: String,
}

#[derive(Serialize)]
struct Materials {
    items: Vec<Material>,
    total: usize,
    offset: usize,
    limit: usize,
}

/// `polygon_area` to three places. A value on the edge of a rounding is left to numpy.
fn area(ring: &[(f64, f64)]) -> Result<f64, Stop> {
    if ring.len() < 3 {
        return Ok(0.0);
    }
    let count = f64::from(u32::try_from(ring.len()).map_err(|_| Stop::Forward("a ring beyond counting"))?);
    let east = ring.iter().map(|point| point.0).sum::<f64>() / count;
    let north = ring.iter().map(|point| point.1).sum::<f64>() / count;
    let next = ring.iter().cycle().skip(1);
    let (mut forward, mut back) = (0.0, 0.0);
    for (point, after) in ring.iter().zip(next) {
        forward += (point.0 - east) * (after.1 - north);
        back += (point.1 - north) * (after.0 - east);
    }
    let area = 0.5 * f64::abs(forward - back);
    if ((area * 1000.0).fract() - 0.5).abs() < 1e-4 {
        return Err(Stop::Forward("an area on the edge of a rounding"));
    }
    sure(format!("{area:.3}").parse().map_err(|_| Stop::Forward("an area that is no number"))?)
}

async fn list_materials(ctx: Ctx, user: Principal) -> Outcome {
    let unit = ctx.id("unit_id")?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id::text FROM oe_mine_unit WHERE id::text = $1")
        .bind(unit)
        .fetch_optional(&ctx.pool)
        .await?;
    let project = project.ok_or_else(|| refuse(StatusCode::NOT_FOUND, "Unit not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let rows: Vec<MaterialRow> = sqlx::query_as(
        "SELECT id, unit_id, material, name, density_t_m3::float8 AS density_t_m3, ring::text AS ring, source, \
         source_filename FROM oe_mine_material WHERE unit_id::text = $1 ORDER BY created_at",
    )
    .bind(unit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut items = Vec::with_capacity(rows.len());
    for row in rows {
        let points: Vec<Vec<f64>> =
            serde_json::from_str(&row.ring).map_err(|_| Stop::Forward("a stored ring of another shape"))?;
        let mut ring = Vec::with_capacity(points.len());
        for point in points {
            let [east, north, ..] = point[..] else {
                return Err(Stop::Forward("a stored point of another shape"));
            };
            ring.push((sure(east)?, sure(north)?));
        }
        items.push(Material {
            area_m2: area(&ring)?,
            ring,
            id: row.id,
            unit_id: row.unit_id,
            material: row.material,
            name: row.name,
            density_t_m3: row.density_t_m3,
            source: row.source,
            source_filename: row.source_filename,
        });
    }
    let total = items.len();
    Reply::json(&Materials { items, total, offset: 0, limit: total.max(1) })
}

#[derive(sqlx::FromRow)]
struct PatternRow {
    id: Id,
    project_id: Id,
    unit_id: Option<Id>,
    code: String,
    name: String,
    collar_tol_m: Option<f64>,
    depth_tol_m: Option<f64>,
    collar_tol: Option<String>,
    depth_tol: Option<String>,
    note: String,
}

#[derive(Serialize)]
struct Pattern {
    id: Id,
    project_id: Id,
    unit_id: Option<Id>,
    code: String,
    name: String,
    collar_tol_m: Option<f64>,
    depth_tol_m: Option<f64>,
    note: String,
    holes: usize,
    drilled: usize,
    failed: usize,
}

#[derive(sqlx::FromRow, Serialize)]
pub(crate) struct Hole {
    id: Id,
    pub(crate) hole_id: String,
    design_e: f64,
    design_n: f64,
    design_z: Option<f64>,
    design_depth_m: Option<f64>,
    drilled_e: Option<f64>,
    drilled_n: Option<f64>,
    drilled_z: Option<f64>,
    drilled_depth_m: Option<f64>,
    pub(crate) collar_offset_m: Option<f64>,
    pub(crate) depth_diff_m: Option<f64>,
    pub(crate) collar_ok: Option<bool>,
    pub(crate) depth_ok: Option<bool>,
}

macro_rules! patterns {
    ($clause:literal) => {
        concat!(
            "SELECT id, project_id, unit_id, code, name, collar_tol_m::float8 AS collar_tol_m, ",
            "depth_tol_m::float8 AS depth_tol_m, collar_tol_m::text AS collar_tol, depth_tol_m::text AS depth_tol, ",
            "note FROM oe_mine_blast_pattern WHERE ",
            $clause
        )
    };
}

/// `hole_check`, counted in decimals by the database and rounded half up.
async fn holes(ctx: &Ctx, pattern: &str) -> Result<Vec<Hole>, Stop> {
    sqlx::query_as(
        "SELECT h.id, h.hole_id, h.design_e::float8 AS design_e, h.design_n::float8 AS design_n, \
         h.design_z::float8 AS design_z, h.design_depth_m::float8 AS design_depth_m, \
         h.drilled_e::float8 AS drilled_e, h.drilled_n::float8 AS drilled_n, h.drilled_z::float8 AS drilled_z, \
         h.drilled_depth_m::float8 AS drilled_depth_m, c.away::float8 AS collar_offset_m, \
         c.deeper::float8 AS depth_diff_m, c.away <= p.collar_tol_m AS collar_ok, \
         abs(c.deeper) <= p.depth_tol_m AS depth_ok \
         FROM oe_mine_blast_hole h JOIN oe_mine_blast_pattern p ON p.id = h.pattern_id \
         CROSS JOIN LATERAL (SELECT round(sqrt((h.drilled_e - h.design_e) * (h.drilled_e - h.design_e) \
         + (h.drilled_n - h.design_n) * (h.drilled_n - h.design_n)), 3) AS away, \
         round(h.drilled_depth_m - h.design_depth_m, 3) AS deeper) c \
         WHERE h.pattern_id::text = $1 ORDER BY h.hole_id",
    )
    .bind(pattern)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)
}

fn shown(row: PatternRow, holes: &[Hole]) -> Pattern {
    let drilled = holes.iter().filter(|hole| hole.drilled_e.is_some() || hole.drilled_depth_m.is_some()).count();
    let out = holes.iter().filter(|hole| hole.collar_ok == Some(false) || hole.depth_ok == Some(false)).count();
    Pattern {
        id: row.id,
        project_id: row.project_id,
        unit_id: row.unit_id,
        code: row.code,
        name: row.name,
        collar_tol_m: row.collar_tol_m,
        depth_tol_m: row.depth_tol_m,
        note: row.note,
        holes: holes.len(),
        drilled,
        failed: out,
    }
}

#[derive(Serialize)]
struct Patterns {
    items: Vec<Pattern>,
    total: usize,
}

async fn list_patterns(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<PatternRow> = sqlx::query_as(patterns!("project_id::text = $1 ORDER BY code"))
        .bind(ctx.project()?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut items = Vec::with_capacity(rows.len());
    for row in rows {
        let of = holes(&ctx, &row.id.0).await?;
        items.push(shown(row, &of));
    }
    let total = items.len();
    Reply::json(&Patterns { items, total })
}

#[derive(Serialize)]
struct Detail {
    #[serde(flatten)]
    pattern: Pattern,
    items: Vec<Hole>,
    findings: Vec<Finding>,
    problems: Vec<String>,
}

async fn pattern_detail(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("pattern_id")?;
    let locale = ask::text(&ctx, "locale", 0, 10)?.unwrap_or("en");
    let row: Option<PatternRow> =
        sqlx::query_as(patterns!("id::text = $1")).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or_else(|| refuse(StatusCode::NOT_FOUND, "Blast pattern not found"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    let items = holes(&ctx, id).await?;
    let subject = rules::Blast { holes: items, collar_tol: row.collar_tol.clone(), depth_tol: row.depth_tol.clone() };
    let findings = judged(&ctx, locale, &rules::BLAST, &subject)?;
    let items = subject.holes;
    Reply::json(&Detail { pattern: shown(row, &items), items, findings, problems: Vec::new() })
}
