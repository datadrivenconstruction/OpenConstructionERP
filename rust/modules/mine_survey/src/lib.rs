//! The mine units and survey periods of a project with their entry counts, and the plain records of
//! a unit. Computing, confirming, imports of files and claims
//! stay with Python.

mod depth;
mod period;
mod plan;
mod reads;
mod rules;
mod write;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask,
    stored::{Id, failed},
};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let read = Access::Project { permission: Some("survey.read"), rule: Rule::Shared };
    let module = Module::new("mine_survey")
        .get("list_units", "/api/v1/mine-survey/projects/{project_id}/units", read, State::On, list_units)
        .get("list_periods", "/api/v1/mine-survey/projects/{project_id}/periods", read, State::On, list_periods);
    depth::declare(plan::routes(reads::routes(period::declare(write::routes(module)))))
}

#[derive(Serialize)]
pub(crate) struct Page<T> {
    pub(crate) items: Vec<T>,
    pub(crate) total: usize,
    pub(crate) offset: usize,
    pub(crate) limit: usize,
}

/// Python reads every row and slices; so does this.
fn sliced<T: Serialize>(ctx: &Ctx, rows: Vec<T>) -> Outcome {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(ctx, "limit", 1, 5000)?.unwrap_or(1000);
    let offset = usize::try_from(offset).map_err(|_| Stop::Forward("an offset beyond counting"))?;
    let limit = usize::try_from(limit).map_err(|_| Stop::Forward("a limit beyond counting"))?;
    let total = rows.len();
    Reply::json(&Page { items: rows.into_iter().skip(offset).take(limit).collect(), total, offset, limit })
}

#[derive(sqlx::FromRow, Serialize)]
pub(crate) struct Unit {
    id: Id,
    project_id: Id,
    code: String,
    name: String,
    unit_type: String,
    underground: bool,
    density_t_m3: Option<f64>,
    pub(crate) entry_count: i64,
    design_ch_from_m: Option<f64>,
    design_ch_to_m: Option<f64>,
    design_area_m2: Option<f64>,
}

/// Units as the API shows them, those of which `$clause` is true.
macro_rules! units {
    ($clause:literal) => {
        concat!(
            "SELECT u.id, u.project_id, u.code, u.name, u.unit_type, u.unit_type IN ('stope', 'drive') AS underground, ",
            "u.density_t_m3::float8 AS density_t_m3, (SELECT count(*) FROM oe_mine_period_entry e ",
            "WHERE e.unit_id = u.id AND e.project_id = u.project_id) AS entry_count, ",
            "u.design_ch_from_m::float8 AS design_ch_from_m, u.design_ch_to_m::float8 AS design_ch_to_m, ",
            "u.design_area_m2::float8 AS design_area_m2 FROM oe_mine_unit u WHERE ",
            $clause
        )
    };
}
pub(crate) use units;

async fn list_units(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Unit> = sqlx::query_as(units!("u.project_id::text = $1 ORDER BY u.code"))
        .bind(ctx.project()?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    sliced(&ctx, rows)
}

#[derive(sqlx::FromRow, Serialize)]
pub(crate) struct Period {
    id: Id,
    project_id: Id,
    label: String,
    period_start: String,
    period_end: String,
    band_lo_pct: Option<f64>,
    band_hi_pct: Option<f64>,
    truck_tolerance_pct: Option<f64>,
    profile_label: String,
    note: String,
    pub(crate) entry_count: i64,
    overbreak_tol_pct: Option<f64>,
}

/// The same for periods.
macro_rules! periods {
    ($clause:literal) => {
        concat!(
            "SELECT p.id, p.project_id, p.label, p.period_start::text AS period_start, ",
            "p.period_end::text AS period_end, ",
            "p.band_lo_pct::float8 AS band_lo_pct, p.band_hi_pct::float8 AS band_hi_pct, ",
            "p.truck_tolerance_pct::float8 AS truck_tolerance_pct, p.profile_label, p.note, ",
            "(SELECT count(*) FROM oe_mine_period_entry e WHERE e.period_id = p.id AND e.project_id = p.project_id) ",
            "AS entry_count, p.overbreak_tol_pct::float8 AS overbreak_tol_pct FROM oe_mine_period p WHERE ",
            $clause
        )
    };
}
pub(crate) use periods;

async fn list_periods(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Period> = sqlx::query_as(periods!("p.project_id::text = $1 ORDER BY p.period_start DESC"))
        .bind(ctx.project()?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    sliced(&ctx, rows)
}
