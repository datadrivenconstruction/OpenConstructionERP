//! Site sensors: the concrete mixes, their calibration points and the formwork strips as stored,
//! the devices with their limits, the readings of a device and the maturity of a pour. The alerts and
//! the summary go to Python when a silent sensor has to be reported first. The writes are in `write.rs`.

mod devices;
mod limits;
mod maturity;
mod readings;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop,
    page::PageQuery,
    projects,
    stored::{Fraction, Id, failed},
};
use serde::Serialize;
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let read = "site_sensors.read";
    let of_project = Access::Project { permission: Some(read), rule: Rule::Shared };
    let by_record = Access::NoProject { permission: Some(read), reason: "the handler checks the project of the mix" };
    let by_device =
        Access::NoProject { permission: Some(read), reason: "the handler checks the project of the device" };
    let module = Module::new("site_sensors")
        .get("list_devices", "/api/v1/site-sensors/devices/", of_project, State::On, devices::list)
        .get("sensor_context", "/api/v1/site-sensors/context/", of_project, State::On, devices::context)
        .get("list_mixes", "/api/v1/site-sensors/mixes/", of_project, State::On, mixes)
        .get("get_calibration", "/api/v1/site-sensors/mixes/{mix_id}/calibration", by_record, State::On, calibration)
        .get("list_strips", "/api/v1/site-sensors/strips/", of_project, State::On, strips)
        .get("strip_bim_status", "/api/v1/site-sensors/strips/bim-status/", of_project, State::On, struck)
        .get("get_maturity", "/api/v1/site-sensors/devices/{device_id}/maturity", by_device, State::On, maturity::read)
        .get("get_readings", "/api/v1/site-sensors/devices/{device_id}/readings", by_device, State::On, readings::read)
        .get(
            "reading_audit",
            "/api/v1/site-sensors/devices/{device_id}/readings/audit",
            by_device,
            State::On,
            readings::audit,
        );
    alerts::routes(record::routes(write::routes(module)))
}

macro_rules! mix_sql {
    ($tail:literal) => {
        concat!(
            "SELECT id, project_id, code, name, datum_temp_c::text AS datum_temp_c, method, \
             activation_energy_kj_mol::text AS activation_energy_kj_mol, \
             reference_temp_c::text AS reference_temp_c, curve_a::text AS curve_a, curve_b::text AS curve_b, \
             strip_strength_mpa::text AS strip_strength_mpa, notes, fit_r2, calibrated_min, calibrated_max \
             FROM oe_site_sensors_mix ",
            $tail
        )
    };
}

#[derive(FromRow, Serialize)]
struct Mix {
    id: Id,
    project_id: Option<Id>,
    code: String,
    name: String,
    datum_temp_c: String,
    method: String,
    activation_energy_kj_mol: String,
    reference_temp_c: String,
    curve_a: String,
    curve_b: String,
    strip_strength_mpa: Option<String>,
    notes: Option<String>,
    fit_r2: Option<Fraction>,
    calibrated_min: Option<Fraction>,
    calibrated_max: Option<Fraction>,
}

/// A time as Python's own `isoformat` writes it, "+00:00" rather than "Z".
macro_rules! iso {
    ($column:literal) => {
        concat!("replace(", oe_core::moment!($column), ", 'Z', '+00:00')")
    };
}
pub(crate) use iso;

macro_rules! strip_sql {
    ($tail:literal) => {
        concat!(
            "SELECT s.id, s.project_id, s.device_id, s.element, s.schedule_activity_id, \
             s.target_strength_mpa::text AS target_strength_mpa, ",
            oe_core::moment!("s.planned_at"),
            " AS planned_at, ",
            oe_core::moment!("s.released_at"),
            " AS released_at, ",
            oe_core::moment!("s.struck_at"),
            " AS struck_at, s.strength_at_strike_mpa::text AS strength_at_strike_mpa, s.strike_reason, s.struck_by, \
             s.status, s.bim_model_id, s.bim_element_id FROM oe_site_sensors_strip s ",
            $tail
        )
    };
}
pub(crate) use strip_sql;

mod alerts;
mod record;
mod write;

#[derive(Serialize)]
struct Paged<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

/// A page cut from the whole list, as Python slices it.
fn page<T: Serialize>(rows: Vec<T>, page: PageQuery) -> Outcome {
    let total = i64::try_from(rows.len()).unwrap_or(i64::MAX);
    let skip = usize::try_from(page.offset).unwrap_or(usize::MAX);
    let take = usize::try_from(page.limit).unwrap_or(0);
    let items = rows.into_iter().skip(skip).take(take).collect();
    Reply::json(&Paged { items, total, offset: page.offset, limit: page.limit })
}

async fn mixes(ctx: Ctx, _: Principal) -> Outcome {
    let cut = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?;
    let rows: Vec<Mix> = sqlx::query_as(mix_sql!("WHERE project_id = $1 OR project_id IS NULL ORDER BY code"))
        .bind(ctx.project()?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    page(rows, cut)
}

#[derive(FromRow, Serialize)]
struct Point {
    id: Id,
    maturity_index: Fraction,
    strength_mpa: String,
    age_hours: Option<Fraction>,
    note: String,
}

#[derive(Serialize)]
struct Calibration {
    mix: Mix,
    points: Vec<Point>,
}

async fn calibration(ctx: Ctx, user: Principal) -> Outcome {
    let mix: Option<Mix> = sqlx::query_as(mix_sql!("WHERE id = $1"))
        .bind(ctx.id("mix_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let mix = mix.ok_or(Stop::Forward("Python translates this refusal"))?;
    // A mix of no project is every reader's.
    if let Some(project) = &mix.project_id {
        projects::check(&ctx.pool, &project.0, &user, Rule::Shared).await?;
    }
    let points: Vec<Point> = sqlx::query_as(
        "SELECT id, maturity_index, strength_mpa::text AS strength_mpa, age_hours, note \
         FROM oe_site_sensors_calibration WHERE mix_id = $1 ORDER BY maturity_index",
    )
    .bind(&mix.id.0)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Calibration { mix, points })
}

#[derive(FromRow, Serialize)]
struct Strip {
    id: Id,
    project_id: Id,
    device_id: Id,
    element: String,
    schedule_activity_id: Option<Id>,
    target_strength_mpa: String,
    planned_at: Option<String>,
    released_at: Option<String>,
    struck_at: Option<String>,
    strength_at_strike_mpa: Option<String>,
    strike_reason: Option<String>,
    struck_by: Option<Id>,
    status: String,
    bim_model_id: Option<Id>,
    bim_element_id: Option<Id>,
}

async fn strips(ctx: Ctx, _: Principal) -> Outcome {
    let cut = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?;
    let sql = strip_sql!("WHERE s.project_id = $1 ORDER BY s.created_at");
    let rows: Vec<Strip> = sqlx::query_as(sql).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    page(rows, cut)
}

/// The status of the strips drawn on a model, the latest strip of an element winning.
async fn struck(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<(String, String)> = sqlx::query_as(
        "SELECT bim_element_id::text, status FROM oe_site_sensors_strip \
         WHERE project_id = $1 AND bim_element_id IS NOT NULL ORDER BY created_at",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let out: serde_json::Map<String, serde_json::Value> =
        rows.into_iter().map(|(element, status)| (element, status.into())).collect();
    Reply::json(&out)
}
