//! Surfaces and volumes: the stored surfaces, the history of a calculation, the figures over a
//! project and the bill positions a quantity can go to. A calculation itself carries translated
//! findings and the plan view needs geodesy, so both stay in Python.

mod mesh;
mod rules;
mod volumes;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, moment,
    page::PageQuery,
    projects,
    stored::{Fraction, Id, alike, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

mod write;
mod write_more;

#[must_use]
pub fn module() -> Module {
    let read = "survey.read";
    let of_project = Access::Project { permission: Some(read), rule: Rule::Shared };
    let by_record =
        Access::NoProject { permission: Some(read), reason: "the handler checks the project of the record" };
    let module = write_more::routes(Module::new("surfaces_volumes"))
        .get(
            "list_surfaces",
            "/api/v1/surfaces-volumes/projects/{project_id}/surfaces",
            of_project,
            State::On,
            surfaces,
        )
        .get("summary", "/api/v1/surfaces-volumes/projects/{project_id}/summary", of_project, State::On, summary)
        .get(
            "boq_positions",
            "/api/v1/surfaces-volumes/projects/{project_id}/boq-positions",
            of_project,
            State::On,
            positions,
        )
        .get("history", "/api/v1/surfaces-volumes/volumes/{volume_id}/history", by_record, State::On, history)
        .get("mesh", "/api/v1/surfaces-volumes/surfaces/{surface_id}/mesh", by_record, State::On, mesh::mesh);
    write::routes(volumes::declare(module))
}

#[derive(Serialize)]
struct Paged<T> {
    items: Vec<T>,
    total: usize,
    offset: i64,
    limit: i64,
}

/// A page cut from the whole list, as Python slices it.
fn page<T: Serialize>(ctx: &Ctx, rows: Vec<T>) -> Outcome {
    let cut = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 1000, 5000)?;
    let total = rows.len();
    let skip = usize::try_from(cut.offset).unwrap_or(usize::MAX);
    let take = usize::try_from(cut.limit).unwrap_or(0);
    let items = rows.into_iter().skip(skip).take(take).collect();
    Reply::json(&Paged { items, total, offset: cut.offset, limit: cut.limit })
}

#[derive(FromRow, Serialize)]
struct Surface {
    id: Id,
    project_id: Id,
    code: String,
    name: String,
    source: String,
    point_set_id: Option<Id>,
    source_filename: String,
    epsg: Option<i32>,
    accuracy_tier: Option<String>,
    point_count: i32,
    triangle_count: i32,
    area_m2: Fraction,
    z_min: Option<Fraction>,
    z_max: Option<Fraction>,
    note: String,
    in_use: i64,
    created_at: String,
    breakline_count: i32,
    #[sqlx(skip)]
    findings: [(); 0],
}

async fn surfaces(ctx: Ctx, _: Principal) -> Outcome {
    let sql = concat!(
        "SELECT id, project_id, code, name, source, point_set_id, source_filename, epsg, accuracy_tier, \
         point_count, triangle_count, area_m2::float8 AS area_m2, z_min::float8 AS z_min, \
         z_max::float8 AS z_max, note, \
         (SELECT count(*) FROM oe_survey_volume v WHERE v.project_id = s.project_id AND v.base_surface_id = s.id) \
         + (SELECT count(*) FROM oe_survey_volume v \
            WHERE v.project_id = s.project_id AND v.compare_surface_id = s.id) AS in_use, ",
        moment!("s.created_at"),
        " AS created_at, CASE WHEN json_typeof(breaklines::json) = 'array' THEN json_array_length(breaklines::json) ELSE 0 END \
         AS breakline_count FROM oe_survey_surface s WHERE project_id = $1 ORDER BY s.code"
    );
    let rows: Vec<Surface> = sqlx::query_as(sql).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    page(&ctx, rows)
}

#[derive(FromRow)]
struct Volume {
    status: String,
    cut: f64,
    fill: f64,
    area: f64,
    covered: f64,
    coverage: f64,
    accuracy_tier: Option<String>,
    override_reason: String,
}

#[derive(Serialize)]
struct Summary {
    calculations: usize,
    confirmed: usize,
    cut_m3: f64,
    fill_m3: f64,
    net_m3: f64,
    coverage_pct: Option<f64>,
    surfaces: i64,
    findings: usize,
}

/// `sum` of floats as CPython 3.12 adds them, with Neumaier's compensation.
fn total(numbers: impl Iterator<Item = f64>) -> f64 {
    let (mut sum, mut lost) = (0.0_f64, 0.0_f64);
    for number in numbers {
        let next = sum + number;
        lost += if sum.abs() >= number.abs() { (sum - next) + number } else { (number - next) + sum };
        sum = next;
    }
    if lost != 0.0 && lost.is_finite() { sum + lost } else { sum }
}

/// Python's `round`, which rounds the exact binary value half to even.
fn round(number: f64, places: usize) -> Result<f64, Stop> {
    let rounded: f64 =
        format!("{number:.places$}").parse().map_err(|_| Stop::Forward("a number that does not round"))?;
    if rounded == 0.0 || oe_core::stored::plain(rounded.abs()) {
        Ok(rounded)
    } else {
        Err(Stop::Forward("a number Python writes with an exponent"))
    }
}

/// How many of the rules VOL-001 to VOL-003 a calculation fails; VOL-004 only informs.
fn failed_rules(volume: &Volume, floor: f64) -> usize {
    let overlap = volume.coverage < 1.0;
    let low = !overlap && volume.coverage < floor;
    let tier = volume.accuracy_tier.as_deref().unwrap_or("").trim().to_lowercase();
    let coarse = (tier == "coarse" || tier == "loa10") && volume.override_reason.trim().is_empty();
    usize::from(overlap) + usize::from(low) + usize::from(coarse)
}

async fn summary(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let volumes: Vec<Volume> = sqlx::query_as(
        "SELECT status, cut_m3::float8 AS cut, fill_m3::float8 AS fill, calc_area_m2::float8 AS area, \
         covered_area_m2::float8 AS covered, coverage_pct::float8 AS coverage, accuracy_tier, override_reason \
         FROM oe_survey_volume WHERE project_id = $1 ORDER BY code",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    // The project's own survey profile, else the workspace's.
    let profile: Option<Option<f64>> = sqlx::query_scalar(
        "SELECT coverage_min_pct::float8 FROM oe_survey_profile WHERE project_id = $1 OR project_id IS NULL \
         ORDER BY project_id NULLS LAST LIMIT 1",
    )
    .bind(project)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let floor = profile.flatten().unwrap_or(90.0);
    let surfaces: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_survey_surface WHERE project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let done: Vec<&Volume> = volumes.iter().filter(|volume| volume.status != "draft").collect();
    let confirmed = done.len();
    let basis = if done.is_empty() { volumes.iter().collect() } else { done };
    let cut = total(basis.iter().map(|volume| volume.cut));
    let fill = total(basis.iter().map(|volume| volume.fill));
    let area = total(basis.iter().map(|volume| volume.area));
    let covered = total(basis.iter().map(|volume| volume.covered));
    let coverage_pct = if area > 0.0 { Some(round(100.0 * covered / area, 2)?) } else { None };
    Reply::json(&Summary {
        calculations: volumes.len(),
        confirmed,
        cut_m3: round(cut, 3)?,
        fill_m3: round(fill, 3)?,
        net_m3: round(cut - fill, 3)?,
        coverage_pct,
        surfaces,
        findings: volumes.iter().map(|volume| failed_rules(volume, floor)).sum(),
    })
}

#[derive(FromRow, Serialize)]
struct Position {
    id: Id,
    boq_id: Id,
    boq_name: String,
    ordinal: String,
    description: String,
    unit: String,
    quantity: String,
}

async fn positions(ctx: Ctx, _: Principal) -> Outcome {
    let (text, unit) = (ctx.query("q").unwrap_or(""), ctx.query("unit").unwrap_or("m3"));
    if text.chars().count() > 100 || unit.chars().count() > 10 {
        return Err(Stop::Forward("Python refuses a longer search"));
    }
    let (text, unit) = (text.trim(), unit.trim().to_lowercase());
    let rows: Vec<Position> = sqlx::query_as(
        "SELECT p.id, p.boq_id, b.name AS boq_name, p.ordinal, p.description, p.unit, p.quantity::text AS quantity \
         FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id \
         WHERE b.project_id = $1 AND p.unit <> '' \
         AND ($2 = '' OR p.description ILIKE '%' || $2 || '%' OR p.ordinal ILIKE '%' || $2 || '%') \
         AND ($3 = '' OR lower(p.unit) IN ($3, replace($3, '3', '³'))) \
         ORDER BY b.name, p.sort_order LIMIT 20",
    )
    .bind(ctx.project()?)
    .bind(text)
    .bind(unit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    page(&ctx, rows)
}

#[derive(FromRow)]
struct EventRow {
    id: Id,
    action: String,
    target_type: String,
    target_id: String,
    quantity: Option<Fraction>,
    details: String,
    user_id: Option<Id>,
    user_name: String,
    created_at: String,
}

#[derive(Serialize)]
struct Event {
    id: Id,
    action: String,
    target_type: String,
    target_id: String,
    quantity: Option<Fraction>,
    details: Value,
    user_id: Option<Id>,
    user_name: String,
    created_at: String,
}

async fn history(ctx: Ctx, user: Principal) -> Outcome {
    let volume: Option<(String, String)> = sqlx::query_as("SELECT id, project_id FROM oe_survey_volume WHERE id = $1")
        .bind(ctx.id("volume_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let (volume, project) = volume.ok_or(Stop::Forward("Python translates this refusal"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let sql = concat!(
        "SELECT id, action, target_type, target_id, quantity::float8 AS quantity, details::text AS details, \
         user_id, user_name, ",
        moment!("e.created_at"),
        " AS created_at FROM oe_survey_volume_event e WHERE volume_id = $1 ORDER BY e.created_at, e.id"
    );
    let rows: Vec<EventRow> = sqlx::query_as(sql).bind(volume).fetch_all(&ctx.pool).await.map_err(failed)?;
    let items = rows
        .into_iter()
        .map(|row| {
            let details: Value =
                serde_json::from_str(&row.details).map_err(|_| Stop::Forward("stored details of another shape"))?;
            if !details.is_object() || !alike(&details) {
                return Err(Stop::Forward("stored details of another shape"));
            }
            Ok(Event {
                id: row.id,
                action: row.action,
                target_type: row.target_type,
                target_id: row.target_id,
                quantity: row.quantity,
                details,
                user_id: row.user_id,
                user_name: row.user_name,
                created_at: row.created_at,
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    page(&ctx, items)
}
