//! What changes the fleet. The module keeps no history, and none of these publishes an event.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written, ask,
    body::{decimal, flag, id, one_of, stripped, whole},
    json::dumps,
    new_id,
    num::Num,
    projects,
    stored::{Stored, failed, plain},
    text::{self, py_strip},
};
use serde_json::{Map, Value, json};
use sqlx::QueryBuilder;
use time::Duration;

use crate::{
    Kind, MACHINE, Machine, ORDERS, RENTAL, Rental, SCHEDULE, Schedule, WorkOrder, certificates, certified,
    inspections::{self, Inspection},
    kinds,
    logs::{self, Damage, Fuel},
};

const CREATE: &str = "equipment.create";
const UPDATE: &str = "equipment.update";
const DELETE: &str = "equipment.delete";

/// The changes and removals of single rows.
fn row_routes(module: Module) -> Module {
    let of = |permission| Access::NoProject { permission: Some(permission), reason: "a machine belongs to no project" };
    let approve = of("equipment.approve_inspection");
    let kind = "/api/v1/equipment/types/{type_id}";
    let schedule = "/api/v1/equipment/maintenance-schedules/{schedule_id}";
    let order = "/api/v1/equipment/maintenance-work-orders/{work_order_id}";
    let inspection = "/api/v1/equipment/inspections/{inspection_id}";
    let log = "/api/v1/equipment/fuel-logs/{log_id}";
    let damage = "/api/v1/equipment/damage-reports/{report_id}";
    module
        .write_body("update_type", Method::PATCH, kind, of(UPDATE), State::On, update_type)
        .write_body("update_schedule", Method::PATCH, schedule, of(UPDATE), State::On, update_schedule)
        .write("delete_schedule", Method::DELETE, schedule, of(DELETE), State::On, delete_schedule)
        .write_body("update_work_order", Method::PATCH, order, of(UPDATE), State::On, update_order)
        .write("delete_work_order", Method::DELETE, order, of(DELETE), State::On, delete_order)
        .write_body("update_inspection", Method::PATCH, inspection, approve, State::On, update_inspection)
        .write("delete_inspection", Method::DELETE, inspection, of(DELETE), State::On, delete_inspection)
        .write_body("update_fuel_log", Method::PATCH, log, of(UPDATE), State::On, update_fuel)
        .write("delete_fuel_log", Method::DELETE, log, of(DELETE), State::On, delete_fuel)
        .write_body("update_damage_report", Method::PATCH, damage, of(UPDATE), State::On, update_damage)
        .write("delete_damage_report", Method::DELETE, damage, of(UPDATE), State::On, delete_damage)
}

pub(crate) fn routes(module: Module) -> Module {
    let module = row_routes(module);
    let make = Access::Permission(CREATE);
    let of = |permission| Access::NoProject { permission: Some(permission), reason: "a machine belongs to no project" };
    let rental = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the rental",
    };
    let prune = Access::NoProject { permission: Some(UPDATE), reason: "the handler checks a project that is named" };
    let complete = of("equipment.complete_maintenance");
    module
        .write_body("create_type", Method::POST, "/api/v1/equipment/types/", make, State::On, create_type)
        .write("delete_type", Method::DELETE, "/api/v1/equipment/types/{type_id}", of(DELETE), State::On, delete_type)
        .write_body("create_equipment", Method::POST, "/api/v1/equipment/equipment/", make, State::On, create_machine)
        .write_body(
            "update_equipment",
            Method::PATCH,
            "/api/v1/equipment/equipment/{equipment_id}",
            of(UPDATE),
            State::On,
            update_machine,
        )
        .write(
            "delete_equipment",
            Method::DELETE,
            "/api/v1/equipment/equipment/{equipment_id}",
            of(DELETE),
            State::On,
            delete_machine,
        )
        .write_body(
            "update_rental",
            Method::PATCH,
            "/api/v1/equipment/rentals/{rental_id}",
            rental("equipment.assign"),
            State::On,
            update_rental,
        )
        .write(
            "delete_rental",
            Method::DELETE,
            "/api/v1/equipment/rentals/{rental_id}",
            rental(DELETE),
            State::On,
            delete_rental,
        )
        .write_body("create_inspection", Method::POST, "/api/v1/equipment/inspections/", make, State::On, inspect)
        .write_body(
            "create_work_order",
            Method::POST,
            "/api/v1/equipment/maintenance-work-orders/",
            make,
            State::On,
            create_order,
        )
        .write(
            "complete_work_order",
            Method::POST,
            "/api/v1/equipment/maintenance-work-orders/{work_order_id}/complete",
            complete,
            State::On,
            complete_order,
        )
        .write_body(
            "create_schedule",
            Method::POST,
            "/api/v1/equipment/maintenance-schedules/",
            make,
            State::On,
            create_schedule,
        )
        .write(
            "prune_raw",
            Method::POST,
            "/api/v1/equipment/telematics/maintenance/prune/",
            prune,
            State::On,
            prune_raw,
        )
}

pub(crate) const SILENT: (History, Events) =
    (History::Silent("the fleet keeps no history"), Events::Silent("nor does this change publish an event"));

pub(crate) fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub(crate) fn missing(what: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, what).into()
}

pub(crate) fn conflict(detail: String) -> Stop {
    Refusal::new(StatusCode::CONFLICT, detail).into()
}

/// `str | None` without a length, in a schema that strips.
fn free(value: &Value) -> Option<String> {
    stripped(0, usize::MAX)(value)
}

/// `str` with the pattern of a day. Python does not ask whether the day exists.
pub(crate) fn iso(value: &Value) -> Option<String> {
    let shaped = |text: &String| {
        text.bytes().enumerate().all(|(at, b)| if at == 4 || at == 7 { b == b'-' } else { b.is_ascii_digit() })
    };
    stripped(10, 10)(value).filter(shaped)
}

fn money(value: &Value) -> Option<Num> {
    decimal(18, 4)(value)
}

pub(crate) fn not_below_zero(value: &Value) -> Option<Num> {
    money(value).filter(|amount| !amount.is_negative())
}

fn within(limit: f64) -> impl Fn(&Value) -> Option<f64> {
    move |value| value.as_f64().filter(|number| number.abs() <= limit && plain(*number))
}

fn days(value: &Value) -> Option<i64> {
    whole(1, i64::from(i32::MAX))(value)
}

fn year(value: &Value) -> Option<i64> {
    whole(1900, 2100)(value)
}

fn life(value: &Value) -> Option<i64> {
    whole(1, 100)(value)
}

const OWNERSHIP: [&str; 3] = ["owned", "rented", "leased"];
const STATUS: [&str; 4] = ["active", "under_maintenance", "decommissioned", "reserved"];
const DEPRECIATION: [&str; 4] = ["linear", "straight_line", "declining_balance", "double_declining"];

/// A value of a column that a change writes.
pub(crate) enum Cell {
    Text(Option<String>),
    Number(Option<Num>),
    Whole(Option<i64>),
    Float(Option<f64>),
    Flag(Option<bool>),
    Json(String),
}

/// The columns of a change with `exclude_unset`. Python writes every one that was sent, also with
/// the value it has.
#[derive(Default)]
pub(crate) struct Sets(Vec<(&'static str, Cell)>);

impl Sets {
    /// `null` says whether the column takes one; where it does not, Python fails in its own way.
    pub(crate) fn add<'a, T>(
        &mut self,
        fields: &Fields<'a>,
        name: &'static str,
        read: impl FnOnce(&'a Value) -> Option<T>,
        cell: fn(Option<T>) -> Cell,
        null: bool,
    ) -> Result<(), Stop> {
        match fields.get(name, read)?.sent() {
            Some(None) if !null => return Err(Stop::Forward("a null for a column that takes none")),
            Some(value) => self.0.push((name, cell(value))),
            None => {}
        }
        Ok(())
    }

    pub(crate) async fn run(self, table: &'static str, id: &str, change: &mut Change) -> Result<(), Stop> {
        let mut update = Update::new(table);
        for (column, cell) in self.0 {
            match cell {
                Cell::Text(value) => update.put(column, value, ""),
                Cell::Number(value) => update.put(column, value.map(|number| number.to_string()), "::text::numeric"),
                Cell::Whole(value) => update.put(column, value, ""),
                Cell::Float(value) => update.put(column, value, ""),
                Cell::Flag(value) => update.put(column, value, ""),
                Cell::Json(value) => update.put(column, value, "::text::json"),
            }
        }
        update.run(id, change.db()).await?;
        Ok(())
    }
}

/// The row in the path, locked until the change is done.
pub(crate) async fn locked(change: &mut Change, sql: &'static str, id: &str, what: &str) -> Result<String, Stop> {
    let found: Option<String> = sqlx::query_scalar(sql).bind(id).fetch_optional(change.db()).await?;
    found.ok_or_else(|| missing(what))
}

pub struct NewKind {
    code: String,
    name: String,
    category: String,
    hours: Option<Num>,
    km: Option<Num>,
    days: Option<i64>,
    description: Option<String>,
}

impl Input for NewKind {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", stripped(1, 50))?.required()?,
            name: fields.get("name", stripped(1, 200))?.required()?,
            category: fields.get("category", stripped(0, 50))?.or_else("other")?,
            hours: fields.get("default_service_interval_hours", money)?.optional(),
            km: fields.get("default_service_interval_km", money)?.optional(),
            days: fields.get("default_inspection_interval_days", days)?.optional(),
            description: fields.get("description", free)?.optional(),
        })
    }
}

trait OrElse {
    fn or_else(self, default: &str) -> Result<String, Stop>;
}

impl OrElse for oe_core::Field<String> {
    fn or_else(self, default: &str) -> Result<String, Stop> {
        self.or(default.to_owned())
    }
}

fn shown(number: Option<Num>) -> Option<String> {
    number.map(|number| number.to_string())
}

async fn create_type(_: Ctx, _: Principal, new: NewKind, mut change: Change) -> Result<Written, Stop> {
    let taken: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_equipment_type WHERE code = $1)")
        .bind(&new.code)
        .fetch_one(change.db())
        .await?;
    if taken {
        return Err(conflict(format!("Equipment type with code '{}' already exists", new.code)));
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_equipment_type (id, created_at, updated_at, code, name, category, \
         default_service_interval_hours, default_service_interval_km, default_inspection_interval_days, description) \
         SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6::text::numeric, $7, $8 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.code)
    .bind(&new.name)
    .bind(&new.category)
    .bind(shown(new.hours))
    .bind(shown(new.km))
    .bind(new.days)
    .bind(&new.description)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&json!({
        "id": id,
        "code": new.code,
        "name": new.name,
        "category": new.category,
        "default_service_interval_hours": new.hours,
        "default_service_interval_km": new.km,
        "default_inspection_interval_days": new.days,
        "description": new.description,
    }))?;
    done(change, reply.created())
}

async fn delete_type(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let kind: Option<Kind> = sqlx::query_as(kinds!("WHERE id = $1 FOR UPDATE"))
        .bind(ctx.id("type_id")?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let kind = kind.ok_or_else(|| missing("Equipment type not found"))?;
    let used: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_equipment_equipment WHERE type_code = $1")
        .bind(&kind.code)
        .fetch_one(change.db())
        .await?;
    if used > 0 {
        let detail = format!("Cannot delete type '{}': {used} equipment unit(s) still reference it", kind.code);
        return Err(conflict(detail));
    }
    sqlx::query("DELETE FROM oe_equipment_type WHERE id = $1").bind(&kind.id.0).execute(change.db()).await?;
    done(change, Reply::nothing())
}

/// The certificates as they were sent, cleaned as the schema cleans them.
fn cleaned(sent: &Value) -> Option<Vec<String>> {
    let items = sent.as_array().filter(|items| items.len() <= 50)?;
    let record = Map::from_iter([("required_certificates".to_owned(), Value::Array(items.clone()))]);
    certificates(&record).ok()
}

pub struct NewMachine {
    code: String,
    name: String,
    type_code: String,
    manufacturer: Option<String>,
    model: Option<String>,
    serial: Option<String>,
    year: Option<i64>,
    ownership: String,
    status: String,
    location_lat: Option<f64>,
    location_lng: Option<f64>,
    hour_meter: Num,
    odometer_km: Num,
    purchase_date: Option<String>,
    purchase_value: Option<Num>,
    depreciation_method: String,
    useful_life_years: Option<i64>,
    residual_value: Option<Num>,
    currency: String,
    notes: Option<String>,
    cost_code: String,
    emission_class: Option<String>,
    holding_cost_per_month: Option<Num>,
    market_hire_rate_per_day: Option<Num>,
    required_certificates: Vec<String>,
    rate_item_id: Option<String>,
}

impl Input for NewMachine {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let short = |name| fields.get(name, stripped(0, 255)).map(oe_core::Field::optional);
        Ok(Self {
            code: fields.get("code", stripped(1, 50))?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            type_code: fields.get("type_code", stripped(0, 50))?.or_else("other")?,
            manufacturer: short("manufacturer")?,
            model: short("model")?,
            serial: short("serial")?,
            year: fields.get("year", year)?.optional(),
            ownership: fields.get("ownership", one_of(&OWNERSHIP))?.or_else("owned")?,
            status: fields.get("status", one_of(&STATUS))?.or_else("active")?,
            location_lat: fields.get("location_lat", within(90.0))?.optional(),
            location_lng: fields.get("location_lng", within(180.0))?.optional(),
            hour_meter: fields.get("hour_meter", money)?.or(Num::ZERO)?,
            odometer_km: fields.get("odometer_km", money)?.or(Num::ZERO)?,
            purchase_date: fields.get("purchase_date", iso)?.optional(),
            purchase_value: fields.get("purchase_value", money)?.optional(),
            depreciation_method: fields.get("depreciation_method", one_of(&DEPRECIATION))?.or_else("linear")?,
            useful_life_years: fields.get("useful_life_years", life)?.optional(),
            residual_value: fields.get("residual_value", money)?.optional(),
            currency: fields.get("currency", stripped(0, 3))?.or_else("")?,
            notes: fields.get("notes", free)?.optional(),
            cost_code: fields.get("cost_code", stripped(0, 100))?.or_else("")?,
            emission_class: fields.get("emission_class", stripped(0, 30))?.optional(),
            holding_cost_per_month: fields.get("holding_cost_per_month", not_below_zero)?.optional(),
            market_hire_rate_per_day: fields.get("market_hire_rate_per_day", not_below_zero)?.optional(),
            required_certificates: fields.get("required_certificates", cleaned)?.optional().unwrap_or_default(),
            rate_item_id: fields.get("rate_item_id", id)?.optional(),
        })
    }
}

fn metadata_of(certificates: &[String]) -> Map<String, Value> {
    let mut metadata = Map::new();
    if !certificates.is_empty() {
        metadata.insert("required_certificates".to_owned(), json!(certificates));
    }
    metadata
}

async fn create_machine(_: Ctx, _: Principal, new: NewMachine, mut change: Change) -> Result<Written, Stop> {
    let taken: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_equipment_equipment WHERE code = $1)")
        .bind(&new.code)
        .fetch_one(change.db())
        .await?;
    if taken {
        return Err(conflict(format!("Equipment with code '{}' already exists", new.code)));
    }
    let id = new_id();
    let metadata = metadata_of(&new.required_certificates);
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_equipment_equipment (id, created_at, updated_at, code, name, type_code, manufacturer, model, \
         serial, year, ownership, status, location_lat, location_lng, hour_meter, odometer_km, purchase_date, \
         purchase_value, depreciation_method, useful_life_years, residual_value, currency, notes, cost_code, \
         emission_class, holding_cost_per_month, market_hire_rate_per_day, rate_item_id, metadata) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, \
         $14::text::numeric, $15::text::numeric, $16, $17::text::numeric, $18, $19, $20::text::numeric, $21, $22, \
         $23, $24, $25::text::numeric, $26::text::numeric, $27, $28::text::json)",
    )
    .bind(&id)
    .bind(&now)
    .bind(&new.code)
    .bind(&new.name)
    .bind(&new.type_code)
    .bind(&new.manufacturer)
    .bind(&new.model)
    .bind(&new.serial)
    .bind(new.year)
    .bind(&new.ownership)
    .bind(&new.status)
    .bind(new.location_lat)
    .bind(new.location_lng)
    .bind(new.hour_meter.to_string())
    .bind(new.odometer_km.to_string())
    .bind(&new.purchase_date)
    .bind(shown(new.purchase_value))
    .bind(&new.depreciation_method)
    .bind(new.useful_life_years)
    .bind(shown(new.residual_value))
    .bind(&new.currency)
    .bind(&new.notes)
    .bind(&new.cost_code)
    .bind(&new.emission_class)
    .bind(shown(new.holding_cost_per_month))
    .bind(shown(new.market_hire_rate_per_day))
    .bind(&new.rate_item_id)
    .bind(dumps(&Value::Object(metadata.clone())))
    .execute(change.db())
    .await?;
    // The answer cleans the stored names once more, which a name cut at its end can feel.
    let required = certificates(&metadata)?;
    // Two halves: one call of `json!` is too deep for this many fields.
    let mut answer = json!({
        "id": id,
        "code": new.code,
        "name": new.name,
        "type_code": new.type_code,
        "manufacturer": new.manufacturer,
        "model": new.model,
        "serial": new.serial,
        "year": new.year,
        "ownership": new.ownership,
        "status": new.status,
        "location_lat": new.location_lat,
        "location_lng": new.location_lng,
        "hour_meter": new.hour_meter,
        "odometer_km": new.odometer_km,
    });
    let rest = json!({
        "last_telemetry_at": null,
        "purchase_date": new.purchase_date,
        "purchase_value": new.purchase_value,
        "depreciation_method": new.depreciation_method,
        "useful_life_years": new.useful_life_years,
        "residual_value": new.residual_value,
        "currency": new.currency,
        "notes": new.notes,
        "cost_code": new.cost_code,
        "emission_class": new.emission_class,
        "holding_cost_per_month": new.holding_cost_per_month,
        "market_hire_rate_per_day": new.market_hire_rate_per_day,
        "rate_item_id": new.rate_item_id,
        "metadata": metadata,
        "created_at": now,
        "updated_at": now,
        "required_certificates": required,
    });
    if let (Value::Object(answer), Value::Object(rest)) = (&mut answer, rest) {
        answer.extend(rest);
    }
    let reply = Reply::json(&answer)?;
    done(change, reply.created())
}

pub struct MachineSets {
    sets: Sets,
    certificates: Option<Vec<String>>,
}

impl Input for MachineSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.add(fields, "name", stripped(0, 255), Cell::Text, false)?;
        sets.add(fields, "type_code", stripped(0, 50), Cell::Text, false)?;
        for name in ["manufacturer", "model", "serial"] {
            sets.add(fields, name, stripped(0, 255), Cell::Text, true)?;
        }
        sets.add(fields, "year", year, Cell::Whole, true)?;
        sets.add(fields, "ownership", one_of(&OWNERSHIP), Cell::Text, false)?;
        sets.add(fields, "status", one_of(&STATUS), Cell::Text, false)?;
        sets.add(fields, "location_lat", within(90.0), Cell::Float, true)?;
        sets.add(fields, "location_lng", within(180.0), Cell::Float, true)?;
        sets.add(fields, "hour_meter", money, Cell::Number, false)?;
        sets.add(fields, "odometer_km", money, Cell::Number, false)?;
        sets.add(fields, "purchase_date", iso, Cell::Text, true)?;
        sets.add(fields, "purchase_value", money, Cell::Number, true)?;
        sets.add(fields, "depreciation_method", one_of(&DEPRECIATION), Cell::Text, false)?;
        sets.add(fields, "useful_life_years", life, Cell::Whole, true)?;
        sets.add(fields, "residual_value", money, Cell::Number, true)?;
        sets.add(fields, "currency", stripped(0, 3), Cell::Text, false)?;
        sets.add(fields, "notes", free, Cell::Text, true)?;
        sets.add(fields, "cost_code", stripped(0, 100), Cell::Text, false)?;
        sets.add(fields, "emission_class", stripped(0, 30), Cell::Text, true)?;
        sets.add(fields, "holding_cost_per_month", not_below_zero, Cell::Number, true)?;
        sets.add(fields, "market_hire_rate_per_day", not_below_zero, Cell::Number, true)?;
        sets.add(fields, "rate_item_id", id, Cell::Text, true)?;
        let certificates = fields.get("required_certificates", cleaned)?.sent().map(Option::unwrap_or_default);
        Ok(Self { sets, certificates })
    }
}

const MACHINE_LOCK: &str = "SELECT id FROM oe_equipment_equipment WHERE id = $1 FOR UPDATE";
const NO_MACHINE: &str = "Equipment not found";

async fn update_machine(ctx: Ctx, _: Principal, new: MachineSets, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&mut change, MACHINE_LOCK, ctx.id("equipment_id")?, NO_MACHINE).await?;
    let MachineSets { mut sets, certificates } = new;
    if let Some(certificates) = certificates {
        let stored: Stored<Map<String, Value>> =
            sqlx::query_scalar("SELECT metadata::text FROM oe_equipment_equipment WHERE id = $1")
                .bind(&id)
                .fetch_one(change.db())
                .await
                .map_err(failed)?;
        let mut metadata = stored.0;
        if certificates.is_empty() {
            metadata.shift_remove("required_certificates");
        } else {
            metadata.insert("required_certificates".to_owned(), json!(certificates));
        }
        sets.0.push(("metadata", Cell::Json(dumps(&Value::Object(metadata)))));
    }
    sets.run("oe_equipment_equipment", &id, &mut change).await?;
    let machine: Machine = sqlx::query_as(MACHINE).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&certified(machine)?)?;
    done(change, reply)
}

async fn delete_machine(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&mut change, MACHINE_LOCK, ctx.id("equipment_id")?, NO_MACHINE).await?;
    sqlx::query("DELETE FROM oe_equipment_equipment WHERE id = $1").bind(&id).execute(change.db()).await?;
    done(change, Reply::nothing())
}

pub struct RentalSets(Sets);

impl Input for RentalSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.add(fields, "end_date", iso, Cell::Text, true)?;
        sets.add(fields, "internal_rate_per_day", money, Cell::Number, false)?;
        sets.add(fields, "internal_rate_per_hour", money, Cell::Number, false)?;
        sets.add(fields, "currency", stripped(0, 3), Cell::Text, false)?;
        sets.add(fields, "status", one_of(&["active", "returned"]), Cell::Text, false)?;
        Ok(Self(sets))
    }
}

/// The rental in the path, if the user may open its project.
async fn rental_of(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<String, Stop> {
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT id, project_id FROM oe_equipment_rental WHERE id = $1 FOR UPDATE")
            .bind(ctx.id("rental_id")?)
            .fetch_optional(change.db())
            .await?;
    let (id, project) = found.ok_or_else(|| missing("Rental not found"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(id)
}

async fn update_rental(ctx: Ctx, user: Principal, new: RentalSets, mut change: Change) -> Result<Written, Stop> {
    let id = rental_of(&ctx, &user, &mut change).await?;
    new.0.run("oe_equipment_rental", &id, &mut change).await?;
    let rental: Rental = sqlx::query_as(RENTAL).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&rental)?;
    done(change, reply)
}

async fn delete_rental(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = rental_of(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_equipment_rental WHERE id = $1").bind(&id).execute(change.db()).await?;
    done(change, Reply::nothing())
}

async fn machine_is_there(change: &mut Change, id: &str) -> Result<(), Stop> {
    let there: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_equipment_equipment WHERE id = $1)")
        .bind(id)
        .fetch_one(change.db())
        .await?;
    if there { Ok(()) } else { Err(missing(NO_MACHINE)) }
}

pub struct NewInspection {
    equipment: String,
    kind: String,
    inspected_at: String,
    valid_until: String,
    inspector: Option<String>,
    result: String,
    notes: Option<String>,
    certificate: Option<String>,
}

pub(crate) const INSPECTIONS: [&str; 5] = ["annual", "quarterly", "pre_use", "monthly", "weekly"];
pub(crate) const RESULTS: [&str; 3] = ["pass", "fail", "conditional"];

impl Input for NewInspection {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            equipment: fields.get("equipment_id", id)?.required()?,
            kind: fields.get("inspection_type", one_of(&INSPECTIONS))?.required()?,
            inspected_at: fields.get("inspected_at", iso)?.required()?,
            valid_until: fields.get("valid_until", iso)?.required()?,
            inspector: fields.get("inspector_name", stripped(0, 255))?.optional(),
            result: fields.get("result", one_of(&RESULTS))?.or_else("pass")?,
            notes: fields.get("notes", free)?.optional(),
            certificate: fields.get("certificate_url", stripped(0, 1000))?.optional(),
        })
    }
}

async fn inspect(_: Ctx, _: Principal, new: NewInspection, mut change: Change) -> Result<Written, Stop> {
    machine_is_there(&mut change, &new.equipment).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_equipment_inspection (id, created_at, updated_at, equipment_id, inspection_type, inspected_at, \
         valid_until, inspector_name, result, notes, certificate_url) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.equipment)
    .bind(&new.kind)
    .bind(&new.inspected_at)
    .bind(&new.valid_until)
    .bind(&new.inspector)
    .bind(&new.result)
    .bind(&new.notes)
    .bind(&new.certificate)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&json!({
        "id": id,
        "equipment_id": new.equipment,
        "inspection_type": new.kind,
        "inspected_at": new.inspected_at,
        "valid_until": new.valid_until,
        "inspector_name": new.inspector,
        "result": new.result,
        "notes": new.notes,
        "certificate_url": new.certificate,
        "approved_by": null,
    }))?;
    done(change, reply.created())
}

pub struct NewOrder {
    equipment: String,
    schedule: Option<String>,
    scheduled_for: Option<String>,
    status: String,
    technician: Option<String>,
    summary: Option<String>,
    cost: Num,
    currency: String,
}

pub(crate) const ORDER_STATUS: [&str; 4] = ["scheduled", "in_progress", "completed", "cancelled"];

impl Input for NewOrder {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            equipment: fields.get("equipment_id", id)?.required()?,
            schedule: fields.get("schedule_id", id)?.optional(),
            scheduled_for: fields.get("scheduled_for", iso)?.optional(),
            status: fields.get("status", one_of(&ORDER_STATUS))?.or_else("scheduled")?,
            technician: fields.get("technician_id", stripped(0, 36))?.optional(),
            summary: fields.get("work_summary", free)?.optional(),
            cost: fields.get("cost", money)?.or(Num::ZERO)?,
            currency: fields.get("currency", stripped(0, 3))?.or_else("")?,
        })
    }
}

async fn create_order(_: Ctx, _: Principal, new: NewOrder, mut change: Change) -> Result<Written, Stop> {
    machine_is_there(&mut change, &new.equipment).await?;
    let id = new_id();
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_equipment_work_order (id, created_at, updated_at, equipment_id, schedule_id, scheduled_for, \
         status, technician_id, work_summary, cost, currency, metadata) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8, $9::text::numeric, $10, \
         '{}'::json)",
    )
    .bind(&id)
    .bind(&now)
    .bind(&new.equipment)
    .bind(&new.schedule)
    .bind(&new.scheduled_for)
    .bind(&new.status)
    .bind(&new.technician)
    .bind(&new.summary)
    .bind(new.cost.to_string())
    .bind(&new.currency)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&json!({
        "id": id,
        "equipment_id": new.equipment,
        "schedule_id": new.schedule,
        "scheduled_for": new.scheduled_for,
        "completed_at": null,
        "status": new.status,
        "technician_id": new.technician,
        "work_summary": new.summary,
        "cost": new.cost,
        "currency": new.currency,
        "metadata": {},
        "created_at": now,
        "updated_at": now,
    }))?;
    done(change, reply.created())
}

/// The meter and the day of the next service, as `compute_next_due`. `day` is the last completion.
fn next_due(
    trigger: &str,
    threshold: Num,
    day: Option<&str>,
    last: Option<Num>,
    hours: Num,
    km: Num,
) -> Result<(Option<Num>, Option<String>), Stop> {
    let threshold = if threshold.is_zero() { Num::ZERO } else { threshold };
    Ok(match trigger {
        "hours" => (Some(last.unwrap_or(hours).plus(threshold)?), None),
        "km" => (Some(last.unwrap_or(km).plus(threshold)?), None),
        "date" => {
            // Without a day Python takes its own today, which depends on its time zone.
            let day = day.and_then(text::day).ok_or(Stop::Forward("a next service counted from today"))?;
            let text = threshold.to_string();
            let whole = text.split('.').next().unwrap_or_default().parse::<i32>();
            let days = whole.map_err(|_| Stop::Forward("a number of days that is none"))?;
            let next = day.checked_add(Duration::days(days.into())).filter(|next| (1..=9999).contains(&next.year()));
            (None, Some(next.ok_or(Stop::Forward("a day beyond the calendar"))?.to_string()))
        }
        _ => (None, None),
    })
}

fn number(text: Option<&str>) -> Result<Option<Num>, Stop> {
    text.map_or(Ok(None), Num::read)
}

#[derive(sqlx::FromRow)]
struct Due {
    trigger_type: String,
    threshold: String,
    last_completed_at: Option<String>,
    last_meter: Option<String>,
}

async fn complete_order(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("work_order_id")?;
    let order: Option<(String, Option<String>, String)> = sqlx::query_as(
        "SELECT equipment_id, schedule_id, status FROM oe_equipment_work_order WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let (equipment, schedule, status) = order.ok_or_else(|| missing("Work order not found"))?;
    if status == "completed" {
        return Err(conflict("Work order is already completed".into()));
    }
    if status != "scheduled" && status != "in_progress" {
        return Err(conflict(format!("Cannot complete a work order in '{status}' state")));
    }
    // Without a day it is today on the Python server.
    let day = ctx.query("completed_at").filter(|day| text::day(day).is_some() && py_strip(day) == *day);
    let day = day.ok_or(Stop::Forward("a completion on a day that is not given"))?.to_owned();
    sqlx::query(
        "UPDATE oe_equipment_work_order SET status = 'completed', completed_at = $2, updated_at = clock_timestamp() \
         WHERE id = $1",
    )
    .bind(id)
    .bind(&day)
    .execute(change.db())
    .await?;
    if let Some(schedule) = schedule {
        roll_forward(&mut change, &schedule, &equipment, &day).await?;
    }
    let mut query = QueryBuilder::new(ORDERS);
    query.push(" AND o.id = ").push_bind(id);
    let order: WorkOrder = query.build_query_as().fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&order)?;
    done(change, reply)
}

async fn roll_forward(change: &mut Change, schedule: &str, equipment: &str, day: &str) -> Result<(), Stop> {
    let due: Option<Due> = sqlx::query_as(
        "SELECT trigger_type, trigger_threshold::text AS threshold, last_completed_at, \
         last_completed_meter::text AS last_meter FROM oe_equipment_maintenance_schedule WHERE id = $1 FOR UPDATE",
    )
    .bind(schedule)
    .fetch_optional(change.db())
    .await?;
    let meters: Option<(String, String)> =
        sqlx::query_as("SELECT hour_meter::text, odometer_km::text FROM oe_equipment_equipment WHERE id = $1")
            .bind(equipment)
            .fetch_optional(change.db())
            .await?;
    let (Some(due), Some((hours, km))) = (due, meters) else { return Ok(()) };
    let read = |text: &str| -> Result<Num, Stop> { Num::read(text)?.ok_or(Stop::Forward("a meter that is no number")) };
    let (hours, km) = (read(&hours)?, read(&km)?);
    let threshold = read(&due.threshold)?;
    let before = number(due.last_meter.as_deref())?;
    let meter = match due.trigger_type.as_str() {
        "hours" => Some(hours),
        "km" => Some(km),
        _ => before,
    };
    let (next_meter, next_day) = next_due(&due.trigger_type, threshold, Some(day), meter, hours, km)?;
    // Python writes the row twice: the flush of what has changed, then the statement with all four.
    let same = match (before, meter) {
        (Some(before), Some(meter)) => before.compare(meter)?.is_eq(),
        (before, meter) => before.is_none() && meter.is_none(),
    };
    let mut first = Update::new("oe_equipment_maintenance_schedule");
    if due.last_completed_at.as_deref() != Some(day) {
        first.put("last_completed_at", day.to_owned(), "");
    }
    if !same {
        first.put("last_completed_meter", shown(meter), "::text::numeric");
    }
    first.run(schedule, change.db()).await?;
    let mut sets = Sets::default();
    sets.0.push(("last_completed_at", Cell::Text(Some(day.to_owned()))));
    sets.0.push(("last_completed_meter", Cell::Number(meter)));
    sets.0.push(("next_due_meter", Cell::Number(next_meter)));
    sets.0.push(("next_due_date", Cell::Text(next_day)));
    sets.run("oe_equipment_maintenance_schedule", schedule, change).await
}

pub struct NewSchedule {
    equipment: String,
    trigger: String,
    threshold: Num,
    description: String,
    last_completed_at: Option<String>,
    last_completed_meter: Option<Num>,
    next_due_meter: Option<Num>,
    next_due_date: Option<String>,
    active: bool,
}

pub(crate) const TRIGGERS: [&str; 3] = ["hours", "km", "date"];

impl Input for NewSchedule {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            equipment: fields.get("equipment_id", id)?.required()?,
            trigger: fields.get("trigger_type", one_of(&TRIGGERS))?.required()?,
            threshold: fields.get("trigger_threshold", money)?.or(Num::ZERO)?,
            description: fields.get("description", stripped(0, 500))?.or_else("")?,
            last_completed_at: fields.get("last_completed_at", iso)?.optional(),
            last_completed_meter: fields.get("last_completed_meter", money)?.optional(),
            next_due_meter: fields.get("next_due_meter", money)?.optional(),
            next_due_date: fields.get("next_due_date", iso)?.optional(),
            active: fields.get("active", flag)?.or(true)?,
        })
    }
}

async fn create_schedule(_: Ctx, _: Principal, mut new: NewSchedule, mut change: Change) -> Result<Written, Stop> {
    let meters: Option<(String, String)> =
        sqlx::query_as("SELECT hour_meter::text, odometer_km::text FROM oe_equipment_equipment WHERE id = $1")
            .bind(&new.equipment)
            .fetch_optional(change.db())
            .await?;
    let (hours, km) = meters.ok_or_else(|| missing(NO_MACHINE))?;
    if new.next_due_date.is_none() && new.next_due_meter.is_none() {
        let read =
            |text: &str| -> Result<Num, Stop> { Num::read(text)?.ok_or(Stop::Forward("a meter that is no number")) };
        (new.next_due_meter, new.next_due_date) = next_due(
            &new.trigger,
            new.threshold,
            new.last_completed_at.as_deref(),
            new.last_completed_meter,
            read(&hours)?,
            read(&km)?,
        )?;
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_equipment_maintenance_schedule (id, created_at, updated_at, equipment_id, trigger_type, \
         trigger_threshold, description, last_completed_at, last_completed_meter, next_due_meter, next_due_date, \
         active) SELECT $1, t, t, $2, $3, $4::text::numeric, $5, $6, $7::text::numeric, $8::text::numeric, $9, $10 \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.equipment)
    .bind(&new.trigger)
    .bind(new.threshold.to_string())
    .bind(&new.description)
    .bind(&new.last_completed_at)
    .bind(shown(new.last_completed_meter))
    .bind(shown(new.next_due_meter))
    .bind(&new.next_due_date)
    .bind(new.active)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&json!({
        "id": id,
        "equipment_id": new.equipment,
        "trigger_type": new.trigger,
        "trigger_threshold": new.threshold,
        "description": new.description,
        "last_completed_at": new.last_completed_at,
        "last_completed_meter": new.last_completed_meter,
        "next_due_meter": new.next_due_meter,
        "next_due_date": new.next_due_date,
        "active": new.active,
    }))?;
    done(change, reply.created())
}

/// Raw readings only; the daily figures stay.
const PRUNE: &str = "\
    DELETE FROM oe_equipment_telemetry \
     WHERE recorded_at < clock_timestamp() - make_interval(days => $1::int) \
       AND ($2::text IS NULL \
            OR equipment_id IN (SELECT equipment_id FROM oe_equipment_rental WHERE project_id = $2))";

async fn prune_raw(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ask::id(&ctx, "project_id")?;
    let keep = ask::whole(&ctx, "keep_days", 7, 3650)?.unwrap_or(90);
    if let Some(project) = project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let removed = sqlx::query(PRUNE).bind(keep).bind(project).execute(change.db()).await?.rows_affected();
    let reply = Reply::json(&json!({ "removed": removed }))?;
    done(change, reply)
}

pub struct KindSets(Sets);

impl Input for KindSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.add(fields, "name", stripped(0, 200), Cell::Text, false)?;
        sets.add(fields, "category", stripped(0, 50), Cell::Text, false)?;
        sets.add(fields, "default_service_interval_hours", money, Cell::Number, true)?;
        sets.add(fields, "default_service_interval_km", money, Cell::Number, true)?;
        sets.add(fields, "default_inspection_interval_days", days, Cell::Whole, true)?;
        sets.add(fields, "description", free, Cell::Text, true)?;
        Ok(Self(sets))
    }
}

async fn update_type(ctx: Ctx, _: Principal, new: KindSets, mut change: Change) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT id FROM oe_equipment_type WHERE id = $1 FOR UPDATE";
    let id = locked(&mut change, LOCK, ctx.id("type_id")?, "Equipment type not found").await?;
    new.0.run("oe_equipment_type", &id, &mut change).await?;
    let kind: Kind = sqlx::query_as(kinds!("WHERE id = $1")).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&kind)?;
    done(change, reply)
}

pub struct ScheduleSets(Sets);

impl Input for ScheduleSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.add(fields, "trigger_type", one_of(&TRIGGERS), Cell::Text, false)?;
        sets.add(fields, "trigger_threshold", money, Cell::Number, false)?;
        sets.add(fields, "description", stripped(0, 500), Cell::Text, false)?;
        sets.add(fields, "last_completed_at", iso, Cell::Text, true)?;
        sets.add(fields, "last_completed_meter", money, Cell::Number, true)?;
        sets.add(fields, "next_due_meter", money, Cell::Number, true)?;
        sets.add(fields, "next_due_date", iso, Cell::Text, true)?;
        sets.add(fields, "active", flag, Cell::Flag, false)?;
        Ok(Self(sets))
    }
}

async fn update_schedule(ctx: Ctx, _: Principal, new: ScheduleSets, mut change: Change) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT id FROM oe_equipment_maintenance_schedule WHERE id = $1 FOR UPDATE";
    let id = locked(&mut change, LOCK, ctx.id("schedule_id")?, "Maintenance schedule not found").await?;
    new.0.run("oe_equipment_maintenance_schedule", &id, &mut change).await?;
    let row: Schedule = sqlx::query_as(SCHEDULE).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?;
    done(change, reply)
}

pub struct OrderSets(Sets);

impl Input for OrderSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.add(fields, "scheduled_for", iso, Cell::Text, true)?;
        sets.add(fields, "completed_at", iso, Cell::Text, true)?;
        sets.add(fields, "status", one_of(&ORDER_STATUS), Cell::Text, false)?;
        sets.add(fields, "technician_id", stripped(0, 36), Cell::Text, true)?;
        sets.add(fields, "work_summary", free, Cell::Text, true)?;
        sets.add(fields, "cost", money, Cell::Number, false)?;
        sets.add(fields, "currency", stripped(0, 3), Cell::Text, false)?;
        Ok(Self(sets))
    }
}

async fn update_order(ctx: Ctx, _: Principal, new: OrderSets, mut change: Change) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT id FROM oe_equipment_work_order WHERE id = $1 FOR UPDATE";
    let id = locked(&mut change, LOCK, ctx.id("work_order_id")?, "Work order not found").await?;
    new.0.run("oe_equipment_work_order", &id, &mut change).await?;
    let mut query = QueryBuilder::new(ORDERS);
    query.push(" AND o.id = ").push_bind(&id);
    let order: WorkOrder = query.build_query_as().fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&order)?;
    done(change, reply)
}

pub struct InspectionSets(Sets);

impl Input for InspectionSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.add(fields, "inspection_type", one_of(&INSPECTIONS), Cell::Text, false)?;
        sets.add(fields, "inspected_at", iso, Cell::Text, false)?;
        sets.add(fields, "valid_until", iso, Cell::Text, false)?;
        sets.add(fields, "inspector_name", stripped(0, 255), Cell::Text, true)?;
        sets.add(fields, "result", one_of(&RESULTS), Cell::Text, false)?;
        sets.add(fields, "notes", free, Cell::Text, true)?;
        sets.add(fields, "certificate_url", stripped(0, 1000), Cell::Text, true)?;
        sets.add(fields, "approved_by", stripped(0, 36), Cell::Text, true)?;
        Ok(Self(sets))
    }
}

async fn update_inspection(ctx: Ctx, _: Principal, new: InspectionSets, mut change: Change) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT id FROM oe_equipment_inspection WHERE id = $1 FOR UPDATE";
    let id = locked(&mut change, LOCK, ctx.id("inspection_id")?, "Inspection not found").await?;
    new.0.run("oe_equipment_inspection", &id, &mut change).await?;
    let row: Inspection = sqlx::query_as(inspections::ONE).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?;
    done(change, reply)
}

pub struct FuelSets(Sets);

impl Input for FuelSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.add(fields, "logged_at", iso, Cell::Text, false)?;
        sets.add(fields, "fuel_liters", money, Cell::Number, false)?;
        sets.add(fields, "hour_meter_at_fill", money, Cell::Number, true)?;
        sets.add(fields, "odometer_km_at_fill", money, Cell::Number, true)?;
        sets.add(fields, "cost", money, Cell::Number, false)?;
        sets.add(fields, "currency", stripped(0, 3), Cell::Text, false)?;
        sets.add(fields, "supplier", stripped(0, 255), Cell::Text, true)?;
        sets.add(fields, "fuel_type", stripped(0, 40), Cell::Text, true)?;
        Ok(Self(sets))
    }
}

async fn update_fuel(ctx: Ctx, _: Principal, new: FuelSets, mut change: Change) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT id FROM oe_equipment_fuel_log WHERE id = $1 FOR UPDATE";
    let id = locked(&mut change, LOCK, ctx.id("log_id")?, "Fuel log not found").await?;
    new.0.run("oe_equipment_fuel_log", &id, &mut change).await?;
    let row: Fuel = sqlx::query_as(logs::ONE_FUEL).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?;
    done(change, reply)
}

fn photos(value: &Value) -> Option<Vec<String>> {
    let text = |item: &Value| free(item).filter(|kept| item.as_str() == Some(kept));
    value.as_array()?.iter().map(text).collect()
}

pub struct DamageSets(Sets);

impl Input for DamageSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.add(fields, "severity", one_of(&["minor", "major", "critical"]), Cell::Text, false)?;
        sets.add(fields, "description", stripped(0, 10_000), Cell::Text, false)?;
        sets.add(fields, "photos", photos, |sent| Cell::Json(dumps(&json!(sent.unwrap_or_default()))), false)?;
        sets.add(fields, "repair_cost_estimate", money, Cell::Number, true)?;
        sets.add(fields, "currency", stripped(0, 3), Cell::Text, false)?;
        sets.add(fields, "status", one_of(&["reported", "under_repair", "repaired"]), Cell::Text, false)?;
        Ok(Self(sets))
    }
}

const DAMAGE_LOCK: &str = "SELECT id FROM oe_equipment_damage_report WHERE id = $1 FOR UPDATE";
const NO_DAMAGE: &str = "Damage report not found";

async fn update_damage(ctx: Ctx, _: Principal, new: DamageSets, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&mut change, DAMAGE_LOCK, ctx.id("report_id")?, NO_DAMAGE).await?;
    new.0.run("oe_equipment_damage_report", &id, &mut change).await?;
    let row: Damage = sqlx::query_as(logs::ONE_DAMAGE).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?;
    done(change, reply)
}

async fn delete_damage(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&mut change, DAMAGE_LOCK, ctx.id("report_id")?, NO_DAMAGE).await?;
    sqlx::query("DELETE FROM oe_equipment_damage_report WHERE id = $1").bind(&id).execute(change.db()).await?;
    done(change, Reply::nothing())
}

/// Python removes a row that is there and says nothing about one that is not.
async fn remove(ctx: &Ctx, name: &str, sql: &'static str, mut change: Change) -> Result<Written, Stop> {
    sqlx::query(sql).bind(ctx.id(name)?).execute(change.db()).await?;
    done(change, Reply::nothing())
}

async fn delete_schedule(ctx: Ctx, _: Principal, change: Change) -> Result<Written, Stop> {
    remove(&ctx, "schedule_id", "DELETE FROM oe_equipment_maintenance_schedule WHERE id = $1", change).await
}

async fn delete_order(ctx: Ctx, _: Principal, change: Change) -> Result<Written, Stop> {
    remove(&ctx, "work_order_id", "DELETE FROM oe_equipment_work_order WHERE id = $1", change).await
}

async fn delete_inspection(ctx: Ctx, _: Principal, change: Change) -> Result<Written, Stop> {
    remove(&ctx, "inspection_id", "DELETE FROM oe_equipment_inspection WHERE id = $1", change).await
}

async fn delete_fuel(ctx: Ctx, _: Principal, change: Change) -> Result<Written, Stop> {
    remove(&ctx, "log_id", "DELETE FROM oe_equipment_fuel_log WHERE id = $1", change).await
}

#[cfg(test)]
mod tests {
    use super::*;

    fn of(trigger: &str, threshold: &str, day: Option<&str>, last: Option<&str>) -> (Option<String>, Option<String>) {
        let read = |text: &str| Num::read(text).unwrap().unwrap();
        let next = next_due(trigger, read(threshold), day, last.map(read), read("10.5000"), read("7.0000"));
        let (meter, day) = next.ok().unwrap();
        (shown(meter), day)
    }

    #[test]
    fn the_next_service() {
        assert_eq!(of("hours", "250", None, None).0.as_deref(), Some("260.5000"));
        assert_eq!(of("km", "0.0000", None, Some("3")).0.as_deref(), Some("3"));
        assert_eq!(of("date", "30.9000", Some("2026-12-20"), None).1.as_deref(), Some("2027-01-19"));
        assert_eq!(of("other", "1", None, None), (None, None));
    }
}
