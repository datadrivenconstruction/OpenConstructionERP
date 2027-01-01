//! Blast patterns with their as-drilled check, the material polygons of a unit and the drive view.

use http::{HeaderValue, StatusCode, header};
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop,
    language::SUPPORTED,
    rules::{Fail, Finding, Found, RuleSet},
    stored::{Id, failed},
};
use serde::Serialize;

use crate::{Page, Unit, units, write::refuse};

pub(crate) fn routes(module: Module) -> Module {
    let of = |param, project| Access::Filed { permission: "survey.read", param, project };
    let pattern = of("pattern_id", "SELECT project_id FROM oe_mine_blast_pattern WHERE id::text = $1");
    let unit = of("unit_id", "SELECT project_id FROM oe_mine_unit WHERE id::text = $1");
    let shared = Access::Project { permission: Some("survey.read"), rule: oe_core::Rule::Shared };
    module
        .get("pattern_detail", "/api/v1/mine-survey/blast-patterns/{pattern_id}", pattern, State::On, detail)
        .get("stake_list", "/api/v1/mine-survey/blast-patterns/{pattern_id}/stake-list.csv", pattern, State::On, stake)
        .get("list_patterns", "/api/v1/mine-survey/projects/{project_id}/blast-patterns", shared, State::On, patterns)
        .get("list_materials", "/api/v1/mine-survey/units/{unit_id}/materials", unit, State::On, materials)
        .get("drive_detail", "/api/v1/mine-survey/units/{unit_id}/drive", unit, State::On, drive)
}

/// The language of the findings, `?locale=`.
fn locale(ctx: &Ctx) -> Result<&'static str, Stop> {
    let asked = ctx.query("locale").unwrap_or("en");
    SUPPORTED.iter().copied().find(|known| *known == asked).ok_or(Stop::Forward("Python picks the nearest language"))
}

/// `validators._num`.
fn num(value: f64) -> String {
    format!("{value:.2}").trim_end_matches('0').trim_end_matches('.').to_owned()
}

#[derive(Serialize)]
struct Told {
    rule_id: String,
    severity: oe_core::rules::Severity,
    message: String,
    suggestion: String,
    element_ref: String,
}

fn told(findings: Vec<Finding>) -> Vec<Told> {
    findings
        .into_iter()
        .map(|f| Told {
            rule_id: f.rule_id,
            severity: f.severity,
            message: f.message,
            suggestion: f.suggestion.unwrap_or_default(),
            element_ref: f.element_ref,
        })
        .collect()
}

// ── Blast patterns ───────────────────────────────────────────────────────────

#[derive(sqlx::FromRow, Serialize)]
struct Pattern {
    id: Id,
    project_id: Id,
    unit_id: Option<Id>,
    code: String,
    name: String,
    collar_tol_m: Option<f64>,
    depth_tol_m: Option<f64>,
    note: String,
    holes: i64,
    drilled: i64,
    failed: i64,
}

/// `calc.hole_check` of every hole, under the names `c` for the collar and `d` for the depth.
macro_rules! judged {
    () => {
        "oe_mine_blast_hole h JOIN oe_mine_blast_pattern p ON p.id = h.pattern_id, \
         LATERAL (SELECT round(sqrt((h.drilled_e - h.design_e) * (h.drilled_e - h.design_e) \
         + (h.drilled_n - h.design_n) * (h.drilled_n - h.design_n)), 3) AS off) c, \
         LATERAL (SELECT round(h.drilled_depth_m - h.design_depth_m, 3) AS off) d"
    };
}

/// Patterns with their counts, those of which `$clause` is true.
macro_rules! patterns {
    ($clause:literal) => {
        concat!(
            "SELECT q.id, q.project_id, q.unit_id, q.code, q.name, q.collar_tol_m::float8 AS collar_tol_m, ",
            "q.depth_tol_m::float8 AS depth_tol_m, q.note, n.holes, n.drilled, n.failed ",
            "FROM oe_mine_blast_pattern q, LATERAL (SELECT count(*) AS holes, ",
            "count(*) FILTER (WHERE h.drilled_e IS NOT NULL OR h.drilled_depth_m IS NOT NULL) AS drilled, ",
            "count(*) FILTER (WHERE c.off > p.collar_tol_m OR abs(d.off) > p.depth_tol_m) AS failed FROM ",
            judged!(),
            " WHERE h.pattern_id = q.id) n WHERE ",
            $clause
        )
    };
}

async fn patterns(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Pattern> = sqlx::query_as(patterns!("q.project_id::text = $1 ORDER BY q.code"))
        .bind(ctx.project()?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    #[derive(Serialize)]
    struct Listed {
        items: Vec<Pattern>,
        total: usize,
    }
    let total = rows.len();
    Reply::json(&Listed { items: rows, total })
}

#[derive(sqlx::FromRow, Serialize)]
struct Hole {
    id: Id,
    hole_id: String,
    design_e: f64,
    design_n: f64,
    design_z: Option<f64>,
    design_depth_m: Option<f64>,
    drilled_e: Option<f64>,
    drilled_n: Option<f64>,
    drilled_z: Option<f64>,
    drilled_depth_m: Option<f64>,
    collar_offset_m: Option<f64>,
    depth_diff_m: Option<f64>,
    collar_ok: Option<bool>,
    depth_ok: Option<bool>,
}

const HOLES: &str = concat!(
    "SELECT h.id, h.hole_id, h.design_e::float8 AS design_e, h.design_n::float8 AS design_n, \
     h.design_z::float8 AS design_z, h.design_depth_m::float8 AS design_depth_m, \
     h.drilled_e::float8 AS drilled_e, h.drilled_n::float8 AS drilled_n, h.drilled_z::float8 AS drilled_z, \
     h.drilled_depth_m::float8 AS drilled_depth_m, c.off::float8 AS collar_offset_m, \
     d.off::float8 AS depth_diff_m, c.off <= p.collar_tol_m AS collar_ok, \
     abs(d.off) <= p.depth_tol_m AS depth_ok FROM ",
    judged!(),
    " WHERE h.pattern_id::text = $1 ORDER BY h.hole_id"
);

/// The holes and the tolerances as their texts in the database.
struct Blast {
    holes: Vec<Hole>,
    collar_tol: String,
    depth_tol: String,
}

static BLAST: RuleSet<Blast> = RuleSet { name: "mine_blast", checks: &[("SRV-093", out_of_tolerance)] };

fn out_of_tolerance(blast: &Blast) -> Found {
    let mut out = Vec::new();
    for hole in &blast.holes {
        if hole.collar_ok == Some(false) {
            let offset = hole.collar_offset_m.map(|v| format!("{v:.3}")).unwrap_or_default();
            out.push(
                Fail::new("hole_collar", &hole.hole_id)
                    .with("id", &hole.hole_id)
                    .with("v", offset)
                    .with("t", &blast.collar_tol),
            );
        }
        if hole.depth_ok == Some(false) {
            let diff = hole.depth_diff_m.map(|v| format!("{v:+.3}")).unwrap_or_default();
            out.push(
                Fail::new("hole_depth", &hole.hole_id)
                    .with("id", &hole.hole_id)
                    .with("v", diff)
                    .with("t", &blast.depth_tol),
            );
        }
    }
    Ok(out)
}

async fn detail(ctx: Ctx, _: Principal) -> Outcome {
    let language = locale(&ctx)?;
    let id = ctx.id("pattern_id")?;
    let pattern: Option<Pattern> =
        sqlx::query_as(patterns!("q.id::text = $1")).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let pattern = pattern.ok_or(Stop::Forward("Python words this refusal"))?;
    let (collar_tol, depth_tol): (String, String) = sqlx::query_as(
        "SELECT COALESCE(collar_tol_m::text, ''), COALESCE(depth_tol_m::text, '') \
         FROM oe_mine_blast_pattern WHERE id::text = $1",
    )
    .bind(id)
    .fetch_one(&ctx.pool)
    .await?;
    let holes: Vec<Hole> = sqlx::query_as(HOLES).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let blast = Blast { holes, collar_tol, depth_tol };
    let findings = told(BLAST.findings(&ctx, &blast, language)?);
    #[derive(Serialize)]
    struct Detail {
        #[serde(flatten)]
        pattern: Pattern,
        items: Vec<Hole>,
        findings: Vec<Told>,
        problems: [String; 0],
    }
    Reply::json(&Detail { pattern, items: blast.holes, findings, problems: [] })
}

/// A field of `csv.writer` with `lineterminator="\n"`.
fn field(text: &str) -> Result<String, Stop> {
    if text.contains('\r') {
        return Err(Stop::Forward("a carriage return, which Python quotes by version"));
    }
    Ok(if text.contains([',', '"', '\n']) { format!("\"{}\"", text.replace('"', "\"\"")) } else { text.to_owned() })
}

#[derive(sqlx::FromRow)]
struct Collar {
    hole_id: String,
    n: String,
    e: String,
    z: Option<String>,
    depth: Option<String>,
    unsure: bool,
}

/// Python rounds a half to even and keeps the sign of a negative zero; both are left to it.
const COLLARS: &str = "SELECT hole_id, round(design_n, 3)::text AS n, round(design_e, 3)::text AS e, \
     round(design_z, 3)::text AS z, design_depth_m::text AS depth, \
     EXISTS (SELECT 1 FROM unnest(ARRAY[design_n, design_e, design_z]) AS v(x) \
     WHERE abs(x * 1000 - trunc(x * 1000)) = 0.5 OR (x < 0 AND round(x, 3) = 0)) AS unsure \
     FROM oe_mine_blast_hole WHERE pattern_id::text = $1 ORDER BY oe_mine_blast_hole.hole_id";

async fn stake(ctx: Ctx, _: Principal) -> Outcome {
    let id = ctx.id("pattern_id")?;
    let code: Option<String> = sqlx::query_scalar("SELECT code FROM oe_mine_blast_pattern WHERE id::text = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await?;
    let code = code.ok_or(Stop::Forward("Python words this refusal"))?;
    let plain = |c: char| c.is_ascii_alphanumeric() || matches!(c, '-' | '_');
    if !code.chars().all(plain) {
        return Err(Stop::Forward("a file name Python rewrites"));
    }
    let collars: Vec<Collar> = sqlx::query_as(COLLARS).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut body = String::new();
    for c in collars {
        if c.unsure {
            return Err(Stop::Forward("a coordinate Python rounds its own way"));
        }
        let depth = c.depth.map(|depth| format!("depth {depth}")).unwrap_or_default();
        let z = c.z.unwrap_or_default();
        body.push_str(&format!("{},{},{},{z},{depth}\n", field(&c.hole_id)?, c.n, c.e));
    }
    let name = format!("attachment; filename=\"{code}-collars.csv\"; filename*=UTF-8''{code}-collars.csv");
    let name = HeaderValue::from_str(&name).map_err(|_| Stop::Forward("a file name no header holds"))?;
    let headers = vec![
        (header::CONTENT_TYPE, HeaderValue::from_static("text/csv; charset=utf-8")),
        (header::CONTENT_DISPOSITION, name),
    ];
    Ok(Reply { status: StatusCode::OK, body: body.into_bytes(), typed: false, headers })
}

// ── Materials ────────────────────────────────────────────────────────────────

#[derive(sqlx::FromRow)]
struct Polygon {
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
    ring: Vec<[f64; 2]>,
    area_m2: f64,
    source: String,
    source_filename: String,
}

/// `volumes.polygon_area` to three places. An area next to a half goes to Python, whose sum of the
/// same products may fall on the other side.
fn area(ring: &[[f64; 2]]) -> Result<f64, Stop> {
    if ring.len() < 3 {
        return Ok(0.0);
    }
    let count = f64::from(u32::try_from(ring.len()).map_err(|_| Stop::Forward("a ring beyond counting"))?);
    let mean = |axis: usize| ring.iter().map(|p| p[axis]).sum::<f64>() / count;
    let (x, y) = (mean(0), mean(1));
    let twice: f64 = ring
        .iter()
        .zip(ring.iter().cycle().skip(1))
        .map(|(a, b)| (a[0] - x) * (b[1] - y) - (a[1] - y) * (b[0] - x))
        .sum();
    let area = 0.5 * twice.abs();
    if ((area * 1000.0).fract() - 0.5).abs() < 1e-4 {
        return Err(Stop::Forward("an area Python may round the other way"));
    }
    format!("{area:.3}").parse().map_err(|_| Stop::Forward("an area that is no number"))
}

async fn materials(ctx: Ctx, _: Principal) -> Outcome {
    let known: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_mine_unit WHERE id::text = $1)")
        .bind(ctx.id("unit_id")?)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    if !known {
        return Err(refuse(StatusCode::NOT_FOUND, "Unit not found"));
    }
    let rows: Vec<Polygon> = sqlx::query_as(
        "SELECT id, unit_id, material, name, density_t_m3::float8 AS density_t_m3, ring::text AS ring, source, \
         source_filename FROM oe_mine_material WHERE unit_id::text = $1 ORDER BY created_at",
    )
    .bind(ctx.id("unit_id")?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut items = Vec::new();
    for row in rows {
        let points: Vec<Vec<f64>> =
            serde_json::from_str(&row.ring).map_err(|_| Stop::Forward("a ring Python reads its own way"))?;
        let ring = points
            .iter()
            .map(|p| match p.as_slice() {
                [x, y, ..] => Ok([*x, *y]),
                _ => Err(Stop::Forward("a point without two numbers")),
            })
            .collect::<Result<Vec<_>, _>>()?;
        items.push(Material {
            id: row.id,
            unit_id: row.unit_id,
            material: row.material,
            name: row.name,
            density_t_m3: row.density_t_m3,
            area_m2: area(&ring)?,
            ring,
            source: row.source,
            source_filename: row.source_filename,
        });
    }
    let total = items.len();
    Reply::json(&Page { items, total, offset: 0, limit: total.max(1) })
}

// ── Drives ───────────────────────────────────────────────────────────────────

#[derive(sqlx::FromRow, Serialize)]
struct Face {
    id: Id,
    unit_id: Id,
    period_id: Option<Id>,
    chainage_m: f64,
    picked_on: Option<String>,
    note: String,
}

#[derive(sqlx::FromRow, Serialize)]
struct Profile {
    id: Id,
    unit_id: Id,
    period_id: Option<Id>,
    chainage_m: f64,
    actual_area_m2: f64,
    design_area_m2: Option<f64>,
    overbreak_pct: Option<f64>,
    inside_design: Option<bool>,
}

#[derive(sqlx::FromRow, Serialize)]
struct Summary {
    faces: i64,
    advance_m: Option<f64>,
    profiles: i64,
    design_area_m2: Option<f64>,
    mean_actual_m2: Option<f64>,
    overbreak_pct: Option<f64>,
    excess_m3: Option<f64>,
    excess_t: Option<f64>,
    under_count: i64,
}

/// The rows of one unit, `$2` narrowing them to a period.
macro_rules! of_unit {
    () => {
        "x.unit_id::text = $1 AND ($2::text IS NULL OR x.period_id::text = $2)"
    };
}

const FACES: &str = concat!(
    "SELECT x.id, x.unit_id, x.period_id, x.chainage_m::float8 AS chainage_m, x.picked_on::text AS picked_on, \
     x.note FROM oe_mine_drive_face x WHERE ",
    of_unit!(),
    " ORDER BY x.chainage_m"
);

const PROFILES: &str = concat!(
    "SELECT x.id, x.unit_id, x.period_id, x.chainage_m::float8 AS chainage_m, \
     x.actual_area_m2::float8 AS actual_area_m2, x.design_area_m2::float8 AS design_area_m2, \
     round((x.actual_area_m2 - t.design) * 100 / t.design, 2)::float8 AS overbreak_pct, \
     CASE WHEN u.design_ch_from_m IS NOT NULL AND u.design_ch_to_m IS NOT NULL THEN x.chainage_m \
     BETWEEN LEAST(u.design_ch_from_m, u.design_ch_to_m) AND GREATEST(u.design_ch_from_m, u.design_ch_to_m) END \
     AS inside_design \
     FROM oe_mine_drive_profile x JOIN oe_mine_unit u ON u.id = x.unit_id, \
     LATERAL (SELECT NULLIF(COALESCE(NULLIF(x.design_area_m2, 0), u.design_area_m2), 0) AS design) t WHERE ",
    of_unit!(),
    " ORDER BY x.chainage_m"
);

/// `drive_summary`: one division for each figure, so that a half stays a half.
const SUMMARY: &str = concat!(
    "WITH f AS (SELECT count(*) AS n, CASE WHEN count(*) > 1 THEN round(max(x.chainage_m) - min(x.chainage_m), 2) \
     END AS advance FROM oe_mine_drive_face x WHERE ",
    of_unit!(),
    "), p AS (SELECT count(*) AS n, sum(x.actual_area_m2) AS total, \
     max(x.chainage_m) - min(x.chainage_m) AS span FROM oe_mine_drive_profile x WHERE ",
    of_unit!(),
    "), r AS (SELECT u.design_area_m2 AS design, u.density_t_m3 AS density, \
     round(p.total / p.n, 3) AS mean, \
     round((p.total - p.n * u.design_area_m2) * 100 / (p.n * u.design_area_m2), 2) AS over, \
     round((p.total - p.n * u.design_area_m2) * COALESCE(f.advance, p.span) / p.n, 3) AS excess, \
     (SELECT count(*) FROM oe_mine_drive_profile x WHERE x.actual_area_m2 < u.design_area_m2 AND ",
    of_unit!(),
    ") AS under FROM oe_mine_unit u, f, p WHERE u.id::text = $1 AND p.n > 0 AND u.design_area_m2 > 0) \
     SELECT f.n AS faces, f.advance::float8 AS advance_m, p.n AS profiles, u.design_area_m2::float8 AS design_area_m2, \
     r.mean::float8 AS mean_actual_m2, r.over::float8 AS overbreak_pct, r.excess::float8 AS excess_m3, \
     round(r.excess * r.density, 2)::float8 AS excess_t, COALESCE(r.under, 0) AS under_count \
     FROM oe_mine_unit u CROSS JOIN f CROSS JOIN p LEFT JOIN r ON true WHERE u.id::text = $1"
);

/// The `drive` section the rules read; everything is empty for a surface unit.
#[derive(sqlx::FromRow, Default)]
struct Driven {
    unit: String,
    outside: Vec<f64>,
    tol_pct: Option<f64>,
    overbreak_pct: Option<f64>,
    under_count: i64,
}

const DRIVEN: &str = concat!(
    "SELECT u.name AS unit, ARRAY(SELECT x.chainage_m::float8 FROM oe_mine_drive_profile x WHERE ",
    of_unit!(),
    " AND x.chainage_m NOT BETWEEN LEAST(u.design_ch_from_m, u.design_ch_to_m) \
     AND GREATEST(u.design_ch_from_m, u.design_ch_to_m) AND u.design_ch_from_m IS NOT NULL \
     AND u.design_ch_to_m IS NOT NULL ORDER BY x.chainage_m) AS outside, t.tol::float8 AS tol_pct, \
     (SELECT round((sum(x.actual_area_m2) - count(*) * u.design_area_m2) * 100 / (count(*) * u.design_area_m2), 2)\
     ::float8 FROM oe_mine_drive_profile x WHERE u.design_area_m2 > 0 AND ",
    of_unit!(),
    ") AS overbreak_pct, (SELECT count(*) FROM oe_mine_drive_profile x WHERE t.tol IS NOT NULL \
     AND u.design_area_m2 > 0 AND (u.design_area_m2 - x.actual_area_m2) * 100 > t.tol * u.design_area_m2 AND ",
    of_unit!(),
    ") AS under_count FROM oe_mine_unit u LEFT JOIN LATERAL (SELECT overbreak_tol_pct AS tol \
     FROM oe_mine_period WHERE id::text = $2) t ON true \
     WHERE u.id::text = $1 AND u.unit_type IN ('stope', 'drive')"
);

static DRIVE: RuleSet<Driven> = RuleSet {
    name: "mine_survey",
    checks: &[
        ("MIN-001", of_an_entry),
        ("MIN-002", of_an_entry),
        ("SRV-090", of_an_entry),
        ("SRV-091", overbreak),
        ("SRV-092", off_chainage),
    ],
};

/// The drive view has no period line for these to judge.
fn of_an_entry(_: &Driven) -> Found {
    Ok(Vec::new())
}

fn overbreak(drive: &Driven) -> Found {
    let (Some(tol), Some(over)) = (drive.tol_pct, drive.overbreak_pct) else { return Ok(Vec::new()) };
    if over <= tol && drive.under_count == 0 {
        return Ok(Vec::new());
    }
    Ok(vec![
        Fail::new("overbreak", &drive.unit)
            .with("o", num(over.max(0.0)))
            .with("n", drive.under_count)
            .with("t", num(tol)),
    ])
}

fn off_chainage(drive: &Driven) -> Found {
    Ok(drive.outside.iter().map(|c| Fail::new("profile_outside", &drive.unit).with("c", num(*c))).collect())
}

async fn drive(ctx: Ctx, _: Principal) -> Outcome {
    let language = locale(&ctx)?;
    let id = ctx.id("unit_id")?;
    let period = ctx.query("period_id");
    if let Some(period) = period {
        // Python reads the tolerance of whatever period is named, so only one of this unit's
        // project is answered here.
        let own: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_mine_period p JOIN oe_mine_unit u ON u.project_id = p.project_id \
             WHERE p.id::text = $2 AND u.id::text = $1)",
        )
        .bind(id)
        .bind(period)
        .fetch_one(&ctx.pool)
        .await?;
        if !own {
            return Err(Stop::Forward("a period Python looks up"));
        }
    }
    let unit: Option<Unit> =
        sqlx::query_as(units!("u.id::text = $1")).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let mut unit = unit.ok_or(Stop::Forward("Python words this refusal"))?;
    // The drive view does not count the period lines.
    unit.entry_count = 0;
    let faces: Vec<Face> = sqlx::query_as(FACES).bind(id).bind(period).fetch_all(&ctx.pool).await.map_err(failed)?;
    let profiles: Vec<Profile> =
        sqlx::query_as(PROFILES).bind(id).bind(period).fetch_all(&ctx.pool).await.map_err(failed)?;
    let summary: Summary = sqlx::query_as(SUMMARY).bind(id).bind(period).fetch_one(&ctx.pool).await.map_err(failed)?;
    let driven: Option<Driven> =
        sqlx::query_as(DRIVEN).bind(id).bind(period).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let findings = told(DRIVE.findings(&ctx, &driven.unwrap_or_default(), language)?);
    #[derive(Serialize)]
    struct Detail {
        unit: Unit,
        faces: Vec<Face>,
        profiles: Vec<Profile>,
        summary: Summary,
        findings: Vec<Told>,
    }
    Reply::json(&Detail { unit, faces, profiles, summary, findings })
}
