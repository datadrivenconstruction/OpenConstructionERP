//! Survey register: points, point sets, traverses, the thresholds and control checks, and what the
//! plan editor reads. What needs a coordinate library stays in Python: the plan
//! and the geodesy of a project are answered here only without a coordinate system.
//!
//! Python turns every stored decimal into a float, so the columns are read as `float8` here. Where
//! Python orders by a column that is not unique, the order ends in the id.

mod control;
mod detail;
mod geodesy;
mod plan;
mod reference;
mod traverse;
mod write;

use http::Method;
use oe_core::{
    Access, Ctx, Db, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, ask, moment,
    stored::{Fraction, Id, failed},
    text::py_strip,
};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let permission = Some("survey.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let of_point = Access::NoProject { permission, reason: "the handler checks the project of the point" };
    let module = Module::new("survey_core")
        .shipped("calc_demo", "/api/v1/survey-core/calc/demo", Access::Permission("survey.read"))
        .shipped(
            "demo_field_book",
            "/api/v1/survey-core/calc/field-book/demo/riverside",
            Access::Permission("survey.read"),
        )
        .get("list_points", "/api/v1/survey-core/projects/{project_id}/points", of_project, State::On, list_points)
        .reading(|ctx| Asked::read(ctx).map(drop))
        .get("list_sets", "/api/v1/survey-core/projects/{project_id}/point-sets", of_project, State::On, list_sets)
        .reading(|ctx| sets_page(ctx).map(drop))
        .get(
            "list_traverses",
            "/api/v1/survey-core/projects/{project_id}/traverses",
            of_project,
            State::On,
            traverse::list,
        )
        .reading(|ctx| sets_page(ctx).map(drop))
        .get(
            "get_profile",
            "/api/v1/survey-core/projects/{project_id}/profile",
            of_project,
            State::On,
            of_project_profile,
        )
        .get(
            "get_default_profile",
            "/api/v1/survey-core/profile",
            Access::Permission("survey.read"),
            State::On,
            default_profile,
        )
        .get("list_control", "/api/v1/survey-core/projects/{project_id}/control", of_project, State::On, control::list)
        .get(
            "plan_points",
            "/api/v1/survey-core/projects/{project_id}/plan-points",
            of_project,
            State::On,
            plan::points,
        )
        .get("sketch", "/api/v1/survey-core/projects/{project_id}/sketch", of_project, State::On, plan::sketch)
        .get("get_point", "/api/v1/survey-core/points/{point_id}", of_point, State::On, detail::point)
        .get(
            "traverse_links",
            "/api/v1/survey-core/projects/{project_id}/survey-links/traverse/{target_id}",
            of_project,
            State::On,
            detail::traverse_links,
        )
        .get(
            "point_set_links",
            "/api/v1/survey-core/projects/{project_id}/survey-links/point_set/{target_id}",
            of_project,
            State::On,
            detail::point_set_links,
        )
        .get("codes", "/api/v1/survey-core/projects/{project_id}/codes", of_project, State::On, reference::codes)
        .get(
            "plan_settings",
            "/api/v1/survey-core/projects/{project_id}/plan-settings",
            of_project,
            State::On,
            reference::settings,
        )
        .get("list_edits", "/api/v1/survey-core/projects/{project_id}/edits", of_project, State::On, plan::edits)
        .reading(|ctx| plan::EditsAsked::read(ctx).map(drop))
        .get("plan", "/api/v1/survey-core/projects/{project_id}/plan", of_project, State::On, geodesy::plan)
        .get(
            "get_geodesy",
            "/api/v1/survey-core/projects/{project_id}/geodesy",
            of_project,
            State::On,
            geodesy::settings,
        )
        .get(
            "scale_factor",
            "/api/v1/survey-core/projects/{project_id}/scale-factor",
            of_project,
            State::On,
            geodesy::scale_factor,
        )
        .reading(geodesy::spot);
    writes(module)
}

/// Setting the profile of one project stays in Python: it asks for two permissions before it looks at
/// the project.
fn writes(module: Module) -> Module {
    let permission = Some("survey.write");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let of_record = Access::NoProject { permission, reason: "the handler checks the project of the record" };
    module
        .write(
            "confirm_crs",
            Method::POST,
            "/api/v1/survey-core/projects/{project_id}/crs/confirm",
            // Reading is enough to be asked; the handler asks for the right to confirm.
            Access::Project { permission: Some("survey.read"), rule: Rule::Shared },
            State::On,
            write::confirm_crs,
        )
        .write_body(
            "create_traverse",
            Method::POST,
            "/api/v1/survey-core/projects/{project_id}/traverses",
            of_project,
            State::On,
            traverse::level_run,
        )
        .write_body(
            "add_control_check",
            Method::POST,
            "/api/v1/survey-core/projects/{project_id}/control/checks",
            of_project,
            State::On,
            write::add_control_check,
        )
        .write(
            "delete_control_check",
            Method::DELETE,
            "/api/v1/survey-core/projects/{project_id}/control/checks/{check_id}",
            of_project,
            State::On,
            write::delete_control_check,
        )
        .write(
            "delete_traverse",
            Method::DELETE,
            "/api/v1/survey-core/traverses/{traverse_id}",
            of_record,
            State::On,
            write::delete_traverse,
        )
        .write(
            "delete_set",
            Method::DELETE,
            "/api/v1/survey-core/point-sets/{set_id}",
            of_record,
            State::On,
            write::delete_set,
        )
        .write_body(
            "put_profile",
            Method::PUT,
            "/api/v1/survey-core/projects/{project_id}/profile",
            Access::Project { permission: Some("survey.write"), rule: Rule::Shared },
            State::On,
            write::put_project_profile,
        )
        .write_body(
            "put_default_profile",
            Method::PUT,
            "/api/v1/survey-core/profile",
            Access::Permission("survey.write"),
            State::On,
            write::put_default_profile,
        )
        .write_body(
            "update_point",
            Method::PATCH,
            "/api/v1/survey-core/points/{point_id}",
            of_record,
            State::On,
            write::update_point,
        )
        .write(
            "delete_point",
            Method::DELETE,
            "/api/v1/survey-core/points/{point_id}",
            of_record,
            State::On,
            write::delete_point,
        )
        .write_body(
            "bulk_points",
            Method::POST,
            "/api/v1/survey-core/projects/{project_id}/points/bulk",
            of_project,
            State::On,
            write::bulk_points,
        )
        .write_body(
            "put_codes",
            Method::PUT,
            "/api/v1/survey-core/projects/{project_id}/codes",
            of_project,
            State::On,
            write::put_codes,
        )
        .write_body(
            "put_plan_settings",
            Method::PUT,
            "/api/v1/survey-core/projects/{project_id}/plan-settings",
            of_project,
            State::On,
            reference::put_settings,
        )
        .get(
            "view_transform",
            "/api/v1/survey-core/projects/{project_id}/view-transform",
            Access::Project { permission: Some("survey.read"), rule: Rule::Shared },
            State::On,
            reference::view_transform,
        )
        .write_body(
            "save_computed_points",
            Method::POST,
            "/api/v1/survey-core/projects/{project_id}/computed-points",
            of_project,
            State::On,
            write::save_computed_points,
        )
        .write_body(
            "parse_field_book",
            Method::POST,
            "/api/v1/survey-core/calc/field-book/parse",
            Access::Permission("survey.read"),
            State::On,
            write::parse_field_book,
        )
        .write_body(
            "solve_local_grid",
            Method::POST,
            "/api/v1/survey-core/local-grid/solve",
            Access::Permission("survey.read"),
            State::On,
            write::solve_local_grid,
        )
}

/// The columns of a [`Point`].
const POINT: &str = "SELECT id, point_set_id, point_id, e::float8 AS e, n::float8 AS n, z::float8 AS z, code, kind, \
                     sigma::float8 AS sigma, description, method FROM oe_survey_point";

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Point {
    pub(crate) id: Id,
    point_set_id: Id,
    point_id: String,
    pub(crate) e: Fraction,
    pub(crate) n: Fraction,
    pub(crate) z: Option<Fraction>,
    code: String,
    kind: String,
    sigma: Option<Fraction>,
    description: String,
    method: String,
}

struct Asked<'a> {
    kind: &'a str,
    set_id: Option<&'a str>,
    code: &'a str,
    search: Option<String>,
    limit: i64,
    offset: i64,
}

impl<'a> Asked<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let kinds = ["", "control", "benchmark", "topo", "stake", "asbuilt"];
        let word = py_strip(ask::text(ctx, "q", 0, 100)?.unwrap_or_default());
        let escaped = word.replace('\\', "\\\\").replace('%', "\\%").replace('_', "\\_");
        Ok(Self {
            kind: ask::one_of(ctx, "kind", &kinds)?.unwrap_or_default(),
            set_id: ask::id(ctx, "set_id")?,
            code: py_strip(ask::text(ctx, "code", 0, 64)?.unwrap_or_default()),
            search: (!word.is_empty()).then(|| format!("%{escaped}%")),
            limit: ask::whole(ctx, "limit", 1, 1000)?.unwrap_or(200),
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
        })
    }
}

const FILTERED: &str = " WHERE project_id = $1 AND ($2 = '' OR kind = $2) AND ($3::text IS NULL OR point_set_id = $3) \
                        AND ($4 = '' OR code = $4) \
                        AND ($5::text IS NULL OR point_id ILIKE $5 OR description ILIKE $5)";

#[derive(Serialize)]
struct Points {
    items: Vec<Point>,
    total: i64,
}

async fn list_points(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let asked = Asked::read(&ctx)?;
    let count = format!("SELECT count(*) FROM oe_survey_point{FILTERED}");
    let total: i64 = sqlx::query_scalar(sqlx::AssertSqlSafe(count))
        .bind(project)
        .bind(asked.kind)
        .bind(asked.set_id)
        .bind(asked.code)
        .bind(&asked.search)
        .fetch_one(&ctx.pool)
        .await?;
    let page = format!("{POINT}{FILTERED} ORDER BY point_id, id LIMIT $6 OFFSET $7");
    let items: Vec<Point> = sqlx::query_as(sqlx::AssertSqlSafe(page))
        .bind(project)
        .bind(asked.kind)
        .bind(asked.set_id)
        .bind(asked.code)
        .bind(&asked.search)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Points { items, total })
}

/// The page of the point sets and of the traverses.
pub(crate) fn sets_page(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 1000, 5000)
}

#[derive(Serialize)]
pub(crate) struct Sliced<T> {
    pub(crate) items: Vec<T>,
    pub(crate) total: i64,
    pub(crate) offset: i64,
    pub(crate) limit: i64,
}

#[derive(Serialize, sqlx::FromRow)]
struct PointSet {
    id: Id,
    project_id: Id,
    name: String,
    source_filename: String,
    file_format: String,
    column_preset: String,
    instrument: String,
    surveyed_by: String,
    survey_date: Option<String>,
    source_epsg: Option<i32>,
    stored_epsg: Option<i32>,
    transformed: bool,
    duplicate_policy: String,
    rows_read: i32,
    point_count: i32,
    note: String,
    #[serde(rename = "created_at")]
    created: String,
}

const SETS: &str = concat!(
    "SELECT t.id, t.project_id, t.name, t.source_filename, t.file_format, t.column_preset, t.instrument, \
     t.surveyed_by, to_char(t.survey_date, 'YYYY-MM-DD') AS survey_date, t.source_epsg, t.stored_epsg, \
     t.transformed, t.duplicate_policy, t.rows_read, t.point_count, t.note, ",
    moment!("t.created_at"),
    " AS created FROM oe_survey_point_set t WHERE t.project_id = $1 ORDER BY t.created_at DESC, t.id \
     LIMIT $2 OFFSET $3"
);

async fn list_sets(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let page = sets_page(&ctx)?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_survey_point_set WHERE project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;
    let items: Vec<PointSet> = sqlx::query_as(SETS)
        .bind(project)
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Sliced { items, total, offset: page.offset, limit: page.limit })
}

/// The thresholds in force, as `SurveyProfileOut` writes them.
#[derive(Default, Serialize)]
pub(crate) struct Profile {
    pub(crate) label: String,
    traverse_min_ratio: Option<i32>,
    level_k_mm: Option<Fraction>,
    pub(crate) control_tol_mm: Option<Fraction>,
    coverage_min_pct: Option<Fraction>,
    angular_k_sec: Option<Fraction>,
    scope: &'static str,
    source: String,
}

#[derive(sqlx::FromRow)]
struct ProfileRow {
    label: String,
    traverse_min_ratio: Option<i32>,
    level_k_mm: Option<Fraction>,
    control_tol_mm: Option<Fraction>,
    coverage_min_pct: Option<Fraction>,
    angular_k_sec: Option<Fraction>,
    source: String,
}

const PROFILE: &str = "SELECT label, traverse_min_ratio, level_k_mm::float8 AS level_k_mm, \
                       control_tol_mm::float8 AS control_tol_mm, coverage_min_pct::float8 AS coverage_min_pct, \
                       angular_k_sec::float8 AS angular_k_sec, source FROM oe_survey_profile";

/// The project's own row, else the workspace default, else none.
pub(crate) async fn profile(pool: &Db, project: Option<&str>) -> Result<Profile, Stop> {
    let mut found: Option<(ProfileRow, &'static str)> = None;
    if let Some(project) = project {
        let own = format!("{PROFILE} WHERE project_id = $1 ORDER BY created_at, id LIMIT 1");
        let row: Option<ProfileRow> =
            sqlx::query_as(sqlx::AssertSqlSafe(own)).bind(project).fetch_optional(pool).await.map_err(failed)?;
        found = row.map(|row| (row, "project"));
    }
    if found.is_none() {
        let workspace = format!("{PROFILE} WHERE project_id IS NULL ORDER BY created_at, id LIMIT 1");
        let row: Option<ProfileRow> =
            sqlx::query_as(sqlx::AssertSqlSafe(workspace)).fetch_optional(pool).await.map_err(failed)?;
        found = row.map(|row| (row, "workspace"));
    }
    let Some((row, scope)) = found else {
        return Ok(Profile { scope: "none", source: "user".to_owned(), ..Profile::default() });
    };
    // Python checks a stored row against the limits of the input and fails on one outside them.
    let above = |value: Option<Fraction>, most: f64| value.is_none_or(|v| v.0 > 0.0 && v.0 <= most);
    let fits = row.label.chars().count() <= 255
        && row.traverse_min_ratio.is_none_or(|ratio| (100..=10_000_000).contains(&ratio))
        && above(row.level_k_mm, 1000.0)
        && above(row.control_tol_mm, 10_000.0)
        && row.coverage_min_pct.is_none_or(|v| (0.0..=100.0).contains(&v.0))
        && above(row.angular_k_sec, 3600.0);
    if !fits {
        return Err(Stop::Forward("a profile that Python refuses"));
    }
    Ok(Profile {
        label: row.label,
        traverse_min_ratio: row.traverse_min_ratio,
        level_k_mm: row.level_k_mm,
        control_tol_mm: row.control_tol_mm,
        coverage_min_pct: row.coverage_min_pct,
        angular_k_sec: row.angular_k_sec,
        scope,
        source: row.source,
    })
}

async fn of_project_profile(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&profile(&ctx.pool, Some(ctx.project()?)).await?)
}

async fn default_profile(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&profile(&ctx.pool, None).await?)
}
