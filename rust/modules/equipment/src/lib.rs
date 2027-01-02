//! The fleet: machines, their telemetry, maintenance, inspections, rentals and logs. Only a rental
//! belongs to a project; everything else is open to whoever may read the fleet. Utilisation, the
//! cost board and the telematics checks stay with Python: they add hire money across currencies or
//! run the validation engine.

mod catalogues;
mod dashboards;
mod devices;
mod inspections;
mod items;
mod logs;
mod predictive;
mod rates;
mod rentals;
mod telemetry;
mod work;
mod write;

use std::collections::HashSet;

use http::StatusCode;
use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State, Stop, ask, moment,
    money::Money,
    stored::{Fraction, Id, Record, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{Postgres, QueryBuilder};

const READ: &str = "equipment.read";

#[must_use]
pub fn module() -> Module {
    let fleet = Access::Permission(READ);
    let machine = Access::NoProject { permission: Some(READ), reason: "a machine belongs to no project" };
    let of_project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let reads = Module::new("equipment")
        .get("types", "/api/v1/equipment/types/", fleet, State::On, types)
        .get("list", "/api/v1/equipment/equipment/", fleet, State::On, list)
        .get("detail", "/api/v1/equipment/equipment/{equipment_id}", machine, State::On, detail)
        .get("telemetry", "/api/v1/equipment/equipment/{equipment_id}/telemetry", machine, State::On, telemetry)
        .get("schedules", "/api/v1/equipment/maintenance-schedules/", fleet, State::On, schedules)
        .get("work_orders", "/api/v1/equipment/maintenance-work-orders/", fleet, State::On, work_orders)
        .get("inspections", "/api/v1/equipment/inspections/", fleet, State::On, inspections::list)
        .get("expiring", "/api/v1/equipment/inspections/expiring", fleet, State::On, inspections::expiring)
        .get("rentals", "/api/v1/equipment/rentals/", of_project, State::On, rentals)
        .reading(|ctx| RentalFilter::read(ctx).map(drop))
        .get("fuel_logs", "/api/v1/equipment/fuel-logs/", fleet, State::On, logs::fuel)
        .get("fuel_efficiency", "/api/v1/equipment/fuel-logs/efficiency", fleet, State::On, logs::efficiency)
        .get("parts_logs", "/api/v1/equipment/parts-logs/", fleet, State::On, logs::parts)
        .get("damage_reports", "/api/v1/equipment/damage-reports/", fleet, State::On, logs::damage)
        .get("list_catalogues", "/api/v1/equipment/rate-catalogues/", fleet, State::On, catalogues::list)
        .reading(|ctx| catalogues::page(ctx).map(drop))
        .get("list_profiles", "/api/v1/equipment/rate-catalogues/profiles/", fleet, State::On, catalogues::profiles)
        .reading(|ctx| catalogues::page(ctx).map(drop))
        .get(
            "rental_defaults",
            "/api/v1/equipment/rate-catalogues/rental-defaults/",
            fleet,
            State::On,
            catalogues::rental_defaults,
        )
        .reading(|ctx| ask::required(ask::id(ctx, "equipment_id")?).map(drop))
        .get(
            "get_catalogue",
            "/api/v1/equipment/rate-catalogues/{catalogue_id}/",
            machine,
            State::On,
            catalogues::detail,
        )
        .get(
            "list_devices",
            "/api/v1/equipment/telematics/devices/",
            Access::NoProject { permission: Some(READ), reason: "the handler checks a named project" },
            State::On,
            devices::list,
        )
        .reading(|ctx| devices::Asked::read(ctx).map(drop));
    telemetry::routes(rentals::routes(predictive::routes(dashboards::routes(items::routes(work::routes(
        write::routes(rates::routes(reads)),
    ))))))
}

/// Python writes the offset before the limit in this module.
#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

fn page(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 500)
}

#[derive(Serialize, sqlx::FromRow)]
struct Kind {
    id: Id,
    code: String,
    name: String,
    category: String,
    default_service_interval_hours: Option<Money>,
    default_service_interval_km: Option<Money>,
    default_inspection_interval_days: Option<i32>,
    description: Option<String>,
}

macro_rules! kinds {
    ($rest:literal) => {
        concat!(
            "SELECT id, code, name, category, default_service_interval_hours, default_service_interval_km, ",
            "default_inspection_interval_days, description FROM oe_equipment_type ",
            $rest
        )
    };
}
pub(crate) use kinds;

/// The whole list, without pages; the limit states its length.
async fn types(ctx: Ctx, _: Principal) -> Outcome {
    let items: Vec<Kind> = sqlx::query_as(kinds!("ORDER BY code")).fetch_all(&ctx.pool).await.map_err(failed)?;
    let total = i64::try_from(items.len()).unwrap_or(i64::MAX);
    Reply::json(&Page { items, total, offset: 0, limit: total })
}

#[derive(Serialize, sqlx::FromRow)]
struct Machine {
    id: Id,
    code: String,
    name: String,
    type_code: String,
    manufacturer: Option<String>,
    model: Option<String>,
    serial: Option<String>,
    year: Option<i32>,
    ownership: String,
    status: String,
    location_lat: Option<Fraction>,
    location_lng: Option<Fraction>,
    hour_meter: Money,
    odometer_km: Money,
    last_telemetry_at: Option<String>,
    purchase_date: Option<String>,
    purchase_value: Option<Money>,
    depreciation_method: String,
    useful_life_years: Option<i32>,
    residual_value: Option<Money>,
    currency: String,
    notes: Option<String>,
    cost_code: String,
    emission_class: Option<String>,
    holding_cost_per_month: Option<Money>,
    market_hire_rate_per_day: Option<Money>,
    rate_item_id: Option<Id>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    required_certificates: Vec<String>,
}

macro_rules! machines {
    ($rest:expr) => {
        concat!(
            "SELECT e.id, e.code, e.name, e.type_code, e.manufacturer, e.model, e.serial, e.year, e.ownership, ",
            "e.status, e.location_lat, e.location_lng, e.hour_meter, e.odometer_km, ",
            moment!("e.last_telemetry_at"),
            " AS last_telemetry_at, e.purchase_date, e.purchase_value, e.depreciation_method, e.useful_life_years, ",
            "e.residual_value, e.currency, e.notes, e.cost_code, e.emission_class, e.holding_cost_per_month, ",
            "e.market_hire_rate_per_day, e.rate_item_id, e.metadata::text AS metadata, ",
            moment!("e.created_at"),
            " AS created_at, ",
            moment!("e.updated_at"),
            " AS updated_at FROM oe_equipment_equipment e WHERE ",
            $rest
        )
    };
}

macro_rules! fleet {
    () => {
        "($1::text IS NULL OR e.status = $1) AND ($2::text IS NULL OR e.type_code = $2) \
         AND ($3::text IS NULL OR e.ownership = $3)"
    };
}

const FLEET_COUNT: &str = concat!("SELECT count(*) FROM oe_equipment_equipment e WHERE ", fleet!());
const FLEET: &str = machines!(concat!(fleet!(), " ORDER BY e.code LIMIT $4 OFFSET $5"));
const MACHINE: &str = machines!("e.id = $1");

/// The certificates an operator needs: trimmed, cut to 128 characters, each once whatever its case.
fn certificates(metadata: &Record) -> Result<Vec<String>, Stop> {
    let Some(Value::Array(values)) = metadata.get("required_certificates") else { return Ok(Vec::new()) };
    let mut seen = HashSet::new();
    let mut names = Vec::new();
    for value in values {
        let Value::String(text) = value else { return Err(Stop::Forward("a certificate that is no text")) };
        let name: String = py_strip(text).chars().take(128).collect();
        if !name.is_empty() && seen.insert(name.to_lowercase()) {
            names.push(name);
        }
    }
    Ok(names)
}

fn certified(mut machine: Machine) -> Result<Machine, Stop> {
    machine.required_certificates = certificates(&machine.metadata.0)?;
    Ok(machine)
}

async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let page = page(&ctx)?;
    let mut count = sqlx::query_scalar(FLEET_COUNT);
    let mut rows = sqlx::query_as(FLEET);
    for name in ["status", "type", "ownership"] {
        count = count.bind(ctx.query(name));
        rows = rows.bind(ctx.query(name));
    }
    let total = count.fetch_one(&ctx.pool).await?;
    let rows: Vec<Machine> = rows.bind(page.limit).bind(page.offset).fetch_all(&ctx.pool).await.map_err(failed)?;
    let items = rows.into_iter().map(certified).collect::<Result<_, _>>()?;
    Reply::json(&Page { items, total, offset: page.offset, limit: page.limit })
}

async fn detail(ctx: Ctx, _: Principal) -> Outcome {
    let id = ctx.id("equipment_id")?;
    let row: Option<Machine> = sqlx::query_as(MACHINE).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Equipment not found"))?;
    Reply::json(&certified(row)?)
}

#[derive(Serialize, sqlx::FromRow)]
struct Reading {
    id: Id,
    equipment_id: Id,
    #[sqlx(rename = "recorded")]
    recorded_at: String,
    fuel_level: Option<Money>,
    hour_meter: Option<Money>,
    odometer_km: Option<Money>,
    lat: Option<Fraction>,
    lng: Option<Fraction>,
    engine_status: Option<String>,
    idle_hours: Option<Money>,
    fuel_used_l: Option<Money>,
    fault_codes: Stored<Vec<String>>,
    source: String,
    raw_payload: Stored<Record>,
}

const READINGS: &str = concat!(
    "SELECT id, equipment_id, ",
    moment!("recorded_at"),
    " AS recorded, fuel_level, hour_meter, odometer_km, lat, lng, engine_status, idle_hours, fuel_used_l, ",
    "fault_codes::text AS fault_codes, source, raw_payload::text AS raw_payload ",
    "FROM oe_equipment_telemetry WHERE equipment_id = $1 ORDER BY recorded_at DESC LIMIT $2",
);

/// An unknown machine has no readings; it is not an error.
async fn telemetry(ctx: Ctx, _: Principal) -> Outcome {
    let id = ctx.id("equipment_id")?;
    if ctx.query("since").is_some() {
        return Err(Stop::Forward("a moment in the query"));
    }
    let limit = ask::whole(&ctx, "limit", 1, 5000)?.unwrap_or(500);
    let rows: Vec<Reading> =
        sqlx::query_as(READINGS).bind(id).bind(limit).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

#[derive(Serialize, sqlx::FromRow)]
struct Schedule {
    id: Id,
    equipment_id: Id,
    trigger_type: String,
    trigger_threshold: Money,
    description: String,
    last_completed_at: Option<String>,
    last_completed_meter: Option<Money>,
    next_due_meter: Option<Money>,
    next_due_date: Option<String>,
    active: bool,
}

macro_rules! schedules {
    ($rest:literal) => {
        concat!(
            "SELECT id, equipment_id, trigger_type, trigger_threshold, description, last_completed_at, ",
            "last_completed_meter, next_due_meter, next_due_date, active ",
            "FROM oe_equipment_maintenance_schedule WHERE ",
            $rest
        )
    };
}

pub(crate) const SCHEDULE: &str = schedules!("id = $1");

/// All of one machine, or the active ones of the fleet. Python names no order, so neither does this.
async fn schedules(ctx: Ctx, _: Principal) -> Outcome {
    let rows = match ask::id(&ctx, "equipment_id")? {
        Some(id) => sqlx::query_as(schedules!("equipment_id = $1")).bind(id).fetch_all(&ctx.pool).await,
        None => sqlx::query_as(schedules!("active IS true")).fetch_all(&ctx.pool).await,
    };
    let rows: Vec<Schedule> = rows.map_err(failed)?;
    Reply::json(&rows)
}

#[derive(Serialize, sqlx::FromRow)]
struct WorkOrder {
    id: Id,
    equipment_id: Id,
    schedule_id: Option<Id>,
    scheduled_for: Option<String>,
    completed_at: Option<String>,
    status: String,
    technician_id: Option<String>,
    work_summary: Option<String>,
    cost: Money,
    currency: String,
    metadata: Stored<Record>,
    #[sqlx(rename = "created")]
    created_at: String,
    updated_at: String,
}

const ORDER_COUNT: &str = "\
    SELECT count(*) FROM oe_equipment_work_order \
     WHERE ($1::text IS NULL OR equipment_id = $1) AND ($2::text IS NULL OR status = $2)";
const ORDERS: &str = concat!(
    "SELECT o.id, o.equipment_id, o.schedule_id, o.scheduled_for, o.completed_at, o.status, o.technician_id, ",
    "o.work_summary, o.cost, o.currency, o.metadata::text AS metadata, ",
    moment!("o.created_at"),
    " AS created, ",
    moment!("o.updated_at"),
    " AS updated_at FROM oe_equipment_work_order o WHERE true",
);

/// Complete a query with only the conditions that are asked for, as Python does: the plan decides the
/// order of ties, and a condition that may be empty can lead to another plan.
fn filtered(
    mut query: QueryBuilder<Postgres>,
    machine: Option<&str>,
    status: Option<&str>,
    order: &'static str,
    page: &PageQuery,
) -> QueryBuilder<Postgres> {
    if let Some(machine) = machine {
        query.push(" AND equipment_id = ").push_bind(machine);
    }
    if let Some(status) = status {
        query.push(" AND status = ").push_bind(status);
    }
    query.push(" ORDER BY ").push(order).push(" DESC LIMIT ").push_bind(page.limit);
    query.push(" OFFSET ").push_bind(page.offset);
    query
}

async fn work_orders(ctx: Ctx, _: Principal) -> Outcome {
    let (machine, status) = (ask::id(&ctx, "equipment_id")?, ctx.query("status"));
    let page = page(&ctx)?;
    let total = sqlx::query_scalar(ORDER_COUNT).bind(machine).bind(status).fetch_one(&ctx.pool).await?;
    let mut rows = filtered(QueryBuilder::new(ORDERS), machine, status, "o.created_at", &page);
    let items: Vec<WorkOrder> = rows.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Page { items, total, offset: page.offset, limit: page.limit })
}

#[derive(Serialize, sqlx::FromRow)]
struct Rental {
    id: Id,
    equipment_id: Id,
    project_id: Id,
    start_date: String,
    end_date: Option<String>,
    internal_rate_per_day: Money,
    internal_rate_per_hour: Money,
    currency: String,
    status: String,
    billing_calculated_at: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! rentals {
    () => {
        concat!(
            "SELECT r.id, r.equipment_id, r.project_id, r.start_date, r.end_date, r.internal_rate_per_day, ",
            "r.internal_rate_per_hour, r.currency, r.status, r.billing_calculated_at, r.metadata::text AS metadata, ",
            moment!("r.created_at"),
            " AS created_at, ",
            moment!("r.updated_at"),
            " AS updated_at FROM oe_equipment_rental r WHERE "
        )
    };
}

const RENTAL: &str = concat!(rentals!(), "r.id = $1");
const RENTALS: &str = concat!(rentals!(), "r.project_id = ");

struct RentalFilter<'a> {
    machine: Option<&'a str>,
    status: Option<&'a str>,
    page: PageQuery,
}

impl<'a> RentalFilter<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self { machine: ask::id(ctx, "equipment_id")?, status: ctx.query("status"), page: page(ctx)? })
    }
}

/// The rentals of one project. Those of every project a user may open are left to Python.
async fn rentals(ctx: Ctx, _: Principal) -> Outcome {
    let RentalFilter { machine, status, page } = RentalFilter::read(&ctx)?;
    let mut query = QueryBuilder::new(RENTALS);
    query.push_bind(ctx.project()?);
    let mut query = filtered(query, machine, status, "r.start_date", &page);
    let rows: Vec<Rental> = query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn of(value: Value) -> Option<Vec<String>> {
        let Value::Object(fields) = json!({ "required_certificates": value }) else { unreachable!() };
        certificates(&fields).ok()
    }

    #[test]
    fn certificates_are_cleaned() {
        assert_eq!(of(json!([" Crane A ", "crane a", "", "Lift"])).unwrap(), ["Crane A", "Lift"]);
        assert_eq!(of(json!(["ü".repeat(200)])).unwrap()[0].chars().count(), 128);
        assert_eq!(of(json!("Crane")).unwrap(), [""; 0]);
        assert_eq!(of(json!(null)).unwrap(), [""; 0]);
        assert!(of(json!([5])).is_none());
    }
}
