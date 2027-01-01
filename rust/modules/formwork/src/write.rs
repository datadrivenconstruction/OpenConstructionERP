//! Changes of the catalogue, the assignments and their pours, with the prices they carry. Python
//! keeps no history of these and publishes no event.

use std::cmp::Ordering;

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written,
    body::{day, decimal, id, stripped, whole},
    new_id,
    num::{Num, Plain},
    projects,
    stored::failed,
};
use serde::Serialize;
use serde_json::Value;

const SYSTEM_TYPES: [&str; 10] =
    ["wall", "slab", "column", "beam", "foundation", "climbing", "table", "tunnel", "props", "custom"];
const MATERIALS: [&str; 6] = ["plywood", "steel", "aluminium", "composite", "timber", "other"];
const RATE_BASES: [&str; 3] = ["purchase", "hire_per_use", "subcontract"];

pub fn declare(module: Module) -> Module {
    let catalogue = Access::Permission("formwork.manage_catalogue");
    let change = Access::NoProject {
        permission: Some("formwork.update"),
        reason: "the handler checks the project of the record",
    };
    let add = Access::NoProject {
        permission: Some("formwork.create"),
        reason: "the handler checks the project of the record",
    };
    let remove = Access::NoProject {
        permission: Some("formwork.delete"),
        reason: "the handler checks the project of the record",
    };
    let assign = Access::ProjectInBody { permission: Some("formwork.create"), rule: Rule::Shared };
    let of_project = Access::Project { permission: Some("formwork.update"), rule: Rule::Shared };
    module
        .write_body("create_system", Method::POST, "/api/v1/formwork/systems/", catalogue, State::On, create_system)
        .write_body(
            "update_system",
            Method::PATCH,
            "/api/v1/formwork/systems/{system_id}",
            Access::NoProject {
                permission: Some("formwork.manage_catalogue"),
                reason: "the catalogue belongs to no project",
            },
            State::On,
            update_system,
        )
        .write(
            "reprice_system",
            Method::POST,
            "/api/v1/formwork/systems/{system_id}/reprice",
            Access::NoProject {
                permission: Some("formwork.manage_catalogue"),
                reason: "the catalogue belongs to no project",
            },
            State::On,
            reprice_system,
        )
        .write(
            "delete_system",
            Method::DELETE,
            "/api/v1/formwork/systems/{system_id}",
            Access::NoProject {
                permission: Some("formwork.manage_catalogue"),
                reason: "the catalogue belongs to no project",
            },
            State::On,
            delete_system,
        )
        .write_body(
            "compare_systems",
            Method::POST,
            "/api/v1/formwork/systems/compare",
            Access::SignedIn,
            State::On,
            compare_systems,
        )
        .write_body(
            "create_assignment",
            Method::POST,
            "/api/v1/formwork/assignments/",
            assign,
            State::On,
            create_assignment,
        )
        .write_body(
            "update_assignment",
            Method::PATCH,
            "/api/v1/formwork/assignments/{assignment_id}",
            change,
            State::On,
            update_assignment,
        )
        .write(
            "delete_assignment",
            Method::DELETE,
            "/api/v1/formwork/assignments/{assignment_id}",
            remove,
            State::On,
            delete_assignment,
        )
        .write_body(
            "add_schedule_line",
            Method::POST,
            "/api/v1/formwork/assignments/{assignment_id}/schedule-lines/",
            add,
            State::On,
            add_schedule_line,
        )
        .write_body(
            "update_schedule_line",
            Method::PATCH,
            "/api/v1/formwork/schedule-lines/{line_id}",
            change,
            State::On,
            update_schedule_line,
        )
        .write(
            "delete_schedule_line",
            Method::DELETE,
            "/api/v1/formwork/schedule-lines/{line_id}",
            remove,
            State::On,
            delete_schedule_line,
        )
        .write("reprice_project", Method::POST, "/api/v1/formwork/reprice", of_project, State::On, reprice_project)
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("Python writes no history for formwork");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

fn refused(status: StatusCode, detail: &str) -> Stop {
    Refusal::new(status, detail).into()
}

fn missing(what: &str) -> Stop {
    refused(StatusCode::NOT_FOUND, what)
}

fn too_many_reuses(count: i64, most: i32) -> Stop {
    let detail = format!("reuse_count {count} exceeds the system reuses_max {most}");
    refused(StatusCode::UNPROCESSABLE_ENTITY, &detail)
}

/// `_patch_fields`: a null sent for a column that takes none, named in the order of the schema.
fn not_null<T>(name: &str, field: &Option<Option<T>>) -> Result<(), Stop> {
    if matches!(field, Some(None)) {
        let detail = format!("field '{name}' cannot be set to null");
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, &detail));
    }
    Ok(())
}

fn small(number: i64) -> Result<i32, Stop> {
    i32::try_from(number).map_err(|_| Stop::Forward("a large number"))
}

/// A stored `NUMERIC`, selected as text.
fn num(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored amount that is none"))
}

fn shown(number: Num) -> String {
    Plain(number).to_string()
}

fn of_these<'a>(allowed: &'a [&'a str]) -> impl Fn(&Value) -> Option<String> + 'a {
    move |value| stripped(0, 100)(value).filter(|text| allowed.contains(&text.as_str()))
}

fn date(value: &Value) -> Option<String> {
    day(value)?;
    value.as_str().map(str::to_owned)
}

fn up_to(value: &Value, digits: u32, most: u128) -> Option<Num> {
    decimal(digits, 2)(value)
        .filter(|number| !number.is_negative())
        .filter(|number| number.compare(Num::new(most, 0)).is_ok_and(Ordering::is_le))
}

/// `Decimal18_2` with `ge=0`
fn money(value: &Value) -> Option<Num> {
    decimal(18, 2)(value).filter(|number| !number.is_negative())
}

/// `Decimal6_2` with `ge=0, le=100`
fn percent(value: &Value) -> Option<Num> {
    up_to(value, 6, 100)
}

/// `Decimal6_2` with `ge=0, le=365`
fn days(value: &Value) -> Option<Num> {
    up_to(value, 6, 365)
}

fn free_text(value: &Value) -> Option<String> {
    stripped(0, usize::MAX)(value)
}

// ── Prices ──

/// What a system contributes to the price of an assignment.
struct Rate {
    unit_rate: Num,
    erect: Num,
    basis: String,
    most: i32,
}

struct Cost {
    unit: Num,
    material: Num,
    labour: Num,
    total: Num,
}

/// `compute_cost`
fn cost(rate: &Rate, area: Num, waste: Num, reuses: i32) -> Result<Cost, Stop> {
    let per_use = ["hire_per_use", "subcontract"].contains(&rate.basis.as_str());
    let divisor = if per_use { Num::ONE } else { Num::new(u128::from(reuses.max(1).unsigned_abs()), 0) };
    let factor = Num::ONE.plus(waste.over(Num::HUNDRED)?)?;
    let material = rate.unit_rate.times(factor)?.over(divisor)?.round(2)?;
    let labour = rate.erect.round(2)?;
    let unit = material.plus(labour)?.round(2)?;
    let total = area.times(unit)?.round(2)?;
    Ok(Cost { unit, material, labour, total })
}

#[derive(sqlx::FromRow)]
struct RateRow {
    unit_rate: String,
    erect_strike_rate: String,
    rate_basis: String,
    reuses_max: i32,
}

impl RateRow {
    fn rate(self) -> Result<Rate, Stop> {
        Ok(Rate {
            unit_rate: num(&self.unit_rate)?,
            erect: num(&self.erect_strike_rate)?,
            basis: self.rate_basis,
            most: self.reuses_max,
        })
    }
}

/// The system of an assignment, held until the price is stored.
async fn rate_of(change: &mut Change, system: &str) -> Result<Rate, Stop> {
    let row: Option<RateRow> = sqlx::query_as(
        "SELECT unit_rate::text AS unit_rate, erect_strike_rate::text AS erect_strike_rate, rate_basis, reuses_max \
         FROM oe_formwork_system WHERE id = $1 FOR SHARE",
    )
    .bind(system)
    .fetch_optional(change.db())
    .await?;
    row.ok_or_else(|| missing("Formwork system not found"))?.rate()
}

// ── Catalogue ──

/// `FormworkSystemResponse`
#[derive(sqlx::FromRow, Serialize)]
struct System {
    id: String,
    name: String,
    system_type: String,
    supplier: Option<String>,
    material: String,
    reuses_max: i32,
    unit_rate: String,
    erect_strike_rate: String,
    strip_time_days: i32,
    rate_basis: String,
    typical_reuses: Option<i32>,
    cycle_days: String,
    currency: String,
    notes: Option<String>,
    tenant_id: Option<String>,
    created_at: String,
    updated_at: String,
}

macro_rules! system {
    () => {
        concat!(
            "id, name, system_type, supplier, material, reuses_max, unit_rate::text AS unit_rate, ",
            "erect_strike_rate::text AS erect_strike_rate, strip_time_days, rate_basis, typical_reuses, ",
            "cycle_days::text AS cycle_days, currency, notes, tenant_id, ",
            oe_core::moment!("created_at"),
            " AS created_at, ",
            oe_core::moment!("updated_at"),
            " AS updated_at"
        )
    };
}

async fn system_row(change: &mut Change, row: &str) -> Result<System, Stop> {
    sqlx::query_as(concat!("SELECT ", system!(), " FROM oe_formwork_system WHERE id = $1 FOR UPDATE"))
        .bind(row)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(|| missing("Formwork system not found"))
}

pub struct NewSystem {
    name: String,
    system_type: String,
    supplier: Option<String>,
    material: String,
    reuses_max: i64,
    unit_rate: Num,
    erect: Num,
    strip_days: i64,
    basis: String,
    typical: Option<i64>,
    cycle: Num,
    currency: String,
    notes: Option<String>,
    tenant: Option<String>,
}

impl Input for NewSystem {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            system_type: fields.get("system_type", of_these(&SYSTEM_TYPES))?.or("wall".to_owned())?,
            supplier: fields.get("supplier", stripped(0, 255))?.optional(),
            material: fields.get("material", of_these(&MATERIALS))?.or("plywood".to_owned())?,
            reuses_max: fields.get("reuses_max", whole(1, 10_000))?.or(30)?,
            unit_rate: fields.get("unit_rate", money)?.or(Num::ZERO)?,
            erect: fields.get("erect_strike_rate", money)?.or(Num::ZERO)?,
            strip_days: fields.get("strip_time_days", whole(0, 365))?.or(1)?,
            basis: fields.get("rate_basis", of_these(&RATE_BASES))?.or("purchase".to_owned())?,
            typical: fields.get("typical_reuses", whole(1, 10_000))?.optional(),
            cycle: fields.get("cycle_days", days)?.or(Num::ZERO)?,
            currency: fields.get("currency", stripped(0, 3))?.or(String::new())?,
            notes: fields.get("notes", free_text)?.optional(),
            tenant: fields.get("tenant_id", id)?.optional(),
        })
    }
}

async fn create_system(_: Ctx, _: Principal, new: NewSystem, mut change: Change) -> Result<Written, Stop> {
    let mut system: System = sqlx::query_as(concat!(
        "INSERT INTO oe_formwork_system (id, created_at, updated_at, name, system_type, supplier, material, ",
        "reuses_max, unit_rate, erect_strike_rate, strip_time_days, rate_basis, typical_reuses, cycle_days, ",
        "currency, notes, tenant_id) ",
        "SELECT $1, t, t, $2, $3, $4, $5, $6::int, $7::text::numeric, $8::text::numeric, $9::int, $10, $11::int, ",
        "$12::text::numeric, $13, $14, $15 FROM clock_timestamp() t RETURNING ",
        system!()
    ))
    .bind(new_id())
    .bind(&new.name)
    .bind(&new.system_type)
    .bind(&new.supplier)
    .bind(&new.material)
    .bind(new.reuses_max)
    .bind(shown(new.unit_rate))
    .bind(shown(new.erect))
    .bind(new.strip_days)
    .bind(&new.basis)
    .bind(new.typical)
    .bind(shown(new.cycle))
    .bind(&new.currency)
    .bind(&new.notes)
    .bind(&new.tenant)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    // Python answers with the amounts as they were sent, not as the columns keep them.
    system.unit_rate = shown(new.unit_rate);
    system.erect_strike_rate = shown(new.erect);
    system.cycle_days = shown(new.cycle);
    let reply = Reply::json(&system)?.created();
    done(change, reply)
}

pub struct SystemChange {
    name: Option<Option<String>>,
    system_type: Option<Option<String>>,
    supplier: Option<Option<String>>,
    material: Option<Option<String>>,
    reuses_max: Option<Option<i64>>,
    unit_rate: Option<Option<Num>>,
    erect: Option<Option<Num>>,
    strip_days: Option<Option<i64>>,
    basis: Option<Option<String>>,
    typical: Option<Option<i64>>,
    cycle: Option<Option<Num>>,
    currency: Option<Option<String>>,
    notes: Option<Option<String>>,
}

impl Input for SystemChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.sent(),
            system_type: fields.get("system_type", of_these(&SYSTEM_TYPES))?.sent(),
            supplier: fields.get("supplier", stripped(0, 255))?.sent(),
            material: fields.get("material", of_these(&MATERIALS))?.sent(),
            reuses_max: fields.get("reuses_max", whole(1, 10_000))?.sent(),
            unit_rate: fields.get("unit_rate", money)?.sent(),
            erect: fields.get("erect_strike_rate", money)?.sent(),
            strip_days: fields.get("strip_time_days", whole(0, 365))?.sent(),
            basis: fields.get("rate_basis", of_these(&RATE_BASES))?.sent(),
            typical: fields.get("typical_reuses", whole(1, 10_000))?.sent(),
            cycle: fields.get("cycle_days", days)?.sent(),
            currency: fields.get("currency", stripped(0, 3))?.sent(),
            notes: fields.get("notes", free_text)?.sent(),
        })
    }
}

#[derive(Serialize)]
struct Updated {
    system: System,
    reprice: Repriced,
}

async fn update_system(ctx: Ctx, _: Principal, new: SystemChange, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("system_id")?.to_owned();
    let mut system = system_row(&mut change, &row).await?;
    not_null("name", &new.name)?;
    not_null("system_type", &new.system_type)?;
    not_null("material", &new.material)?;
    not_null("reuses_max", &new.reuses_max)?;
    not_null("unit_rate", &new.unit_rate)?;
    not_null("erect_strike_rate", &new.erect)?;
    not_null("strip_time_days", &new.strip_days)?;
    not_null("rate_basis", &new.basis)?;
    not_null("cycle_days", &new.cycle)?;
    not_null("currency", &new.currency)?;
    // One statement with every field sent, which moves `updated_at` even if nothing differs.
    let mut update = Update::new("oe_formwork_system");
    for (column, field, stored) in [
        ("name", new.name, &mut system.name),
        ("system_type", new.system_type, &mut system.system_type),
        ("material", new.material, &mut system.material),
        ("rate_basis", new.basis, &mut system.rate_basis),
        ("currency", new.currency, &mut system.currency),
    ] {
        if let Some(Some(value)) = field {
            update.put(column, value.clone(), "");
            *stored = value;
        }
    }
    for (column, field, stored) in
        [("supplier", new.supplier, &mut system.supplier), ("notes", new.notes, &mut system.notes)]
    {
        if let Some(value) = field {
            update.put(column, value.clone(), "");
            *stored = value;
        }
    }
    for (column, field, stored) in [
        ("unit_rate", new.unit_rate, &mut system.unit_rate),
        ("erect_strike_rate", new.erect, &mut system.erect_strike_rate),
        ("cycle_days", new.cycle, &mut system.cycle_days),
    ] {
        if let Some(Some(value)) = field {
            update.put(column, shown(value), "::text::numeric");
            *stored = shown(value);
        }
    }
    for (column, field, stored) in [
        ("reuses_max", new.reuses_max, &mut system.reuses_max),
        ("strip_time_days", new.strip_days, &mut system.strip_time_days),
    ] {
        if let Some(Some(value)) = field {
            let value = small(value)?;
            update.put(column, value, "");
            *stored = value;
        }
    }
    if let Some(value) = new.typical {
        let value = value.map(small).transpose()?;
        update.put("typical_reuses", value, "");
        system.typical_reuses = value;
    }
    // Read again: a number answers with the places of its column.
    if update.run(&row, change.db()).await?.is_some() {
        system = system_row(&mut change, &row).await?;
    }
    let rate = Rate {
        unit_rate: num(&system.unit_rate)?,
        erect: num(&system.erect_strike_rate)?,
        basis: system.rate_basis.clone(),
        most: system.reuses_max,
    };
    let reprice = reprice_for(&mut change, &row, &rate).await?;
    let reply = Reply::json(&Updated { system, reprice })?;
    done(change, reply)
}

async fn delete_system(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("system_id")?.to_owned();
    system_row(&mut change, &row).await?;
    let (assignments, in_projects): (i64, i64) = sqlx::query_as(
        "SELECT count(id), count(DISTINCT project_id) FROM oe_formwork_assignment WHERE formwork_system_id = $1",
    )
    .bind(&row)
    .fetch_one(change.db())
    .await?;
    if assignments > 0 {
        let detail = format!(
            "Formwork system is used by {assignments} assignment(s) across {in_projects} project(s) and cannot be \
             deleted"
        );
        return Err(refused(StatusCode::CONFLICT, &detail));
    }
    sqlx::query("DELETE FROM oe_formwork_system WHERE id = $1").bind(&row).execute(change.db()).await?;
    done(change, Reply::nothing())
}

// ── Repricing ──

/// `FormworkRepriceResult`
#[derive(Serialize)]
struct Repriced {
    examined: usize,
    repriced: usize,
    unchanged: usize,
    delta_total: String,
}

#[derive(sqlx::FromRow)]
struct Priced {
    id: String,
    system: String,
    reuse_count: i32,
    area_m2: String,
    waste_pct: String,
    computed_unit_cost: String,
    material_unit_cost: String,
    labour_unit_cost: String,
    computed_total: String,
}

macro_rules! priced {
    () => {
        "SELECT id, formwork_system_id AS system, reuse_count, area_m2::text AS area_m2, waste_pct::text AS waste_pct, \
         computed_unit_cost::text AS computed_unit_cost, material_unit_cost::text AS material_unit_cost, \
         labour_unit_cost::text AS labour_unit_cost, computed_total::text AS computed_total \
         FROM oe_formwork_assignment "
    };
}

#[derive(Default)]
struct Tally {
    repriced: usize,
    unchanged: usize,
    delta: Num,
}

impl Tally {
    fn result(self, examined: usize) -> Result<Repriced, Stop> {
        let delta_total = shown(self.delta.round(2)?);
        Ok(Repriced { examined, repriced: self.repriced, unchanged: self.unchanged, delta_total })
    }
}

/// Put the columns that differ by value, as the ORM does at its flush.
fn put_amounts(update: &mut Update, amounts: [(&'static str, &str, Num); 4]) -> Result<(), Stop> {
    for (column, old, new) in amounts {
        if num(old)?.compare(new)?.is_ne() {
            update.put(column, shown(new), "::text::numeric");
        }
    }
    Ok(())
}

async fn price_again(change: &mut Change, row: &Priced, rate: &Rate, tally: &mut Tally) -> Result<(), Stop> {
    let before = num(&row.computed_total)?;
    let reuses = row.reuse_count.min(rate.most);
    let cost = cost(rate, num(&row.area_m2)?, num(&row.waste_pct)?, reuses)?;
    let mut update = Update::new("oe_formwork_assignment");
    update.set("reuse_count", &row.reuse_count, reuses);
    put_amounts(
        &mut update,
        [
            ("computed_unit_cost", &row.computed_unit_cost, cost.unit),
            ("material_unit_cost", &row.material_unit_cost, cost.material),
            ("labour_unit_cost", &row.labour_unit_cost, cost.labour),
            ("computed_total", &row.computed_total, cost.total),
        ],
    )?;
    update.run(&row.id, change.db()).await?;
    if cost.total.compare(before)?.is_eq() {
        tally.unchanged += 1;
    } else {
        tally.repriced += 1;
        tally.delta = tally.delta.plus(cost.total.minus(before)?)?;
    }
    Ok(())
}

/// Every assignment of one system, in whichever project it is.
async fn reprice_for(change: &mut Change, system: &str, rate: &Rate) -> Result<Repriced, Stop> {
    let rows: Vec<Priced> = sqlx::query_as(concat!(priced!(), "WHERE formwork_system_id = $1 FOR UPDATE"))
        .bind(system)
        .fetch_all(change.db())
        .await
        .map_err(failed)?;
    let mut tally = Tally::default();
    for row in &rows {
        price_again(change, row, rate, &mut tally).await?;
    }
    tally.result(rows.len())
}

async fn reprice_system(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("system_id")?.to_owned();
    system_row(&mut change, &row).await?;
    let rate = rate_of(&mut change, &row).await?;
    let result = reprice_for(&mut change, &row, &rate).await?;
    let reply = Reply::json(&result)?;
    done(change, reply)
}

async fn reprice_project(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let rows: Vec<Priced> = sqlx::query_as(concat!(priced!(), "WHERE project_id = $1 ORDER BY created_at FOR UPDATE"))
        .bind(ctx.project()?)
        .fetch_all(change.db())
        .await
        .map_err(failed)?;
    let mut tally = Tally::default();
    for row in &rows {
        let rate = rate_of(&mut change, &row.system).await?;
        price_again(&mut change, row, &rate, &mut tally).await?;
    }
    let result = tally.result(rows.len())?;
    let reply = Reply::json(&result)?;
    done(change, reply)
}

// ── Comparison ──

pub struct Compare {
    area: Num,
    reuses: i64,
    waste: Num,
    system_type: Option<String>,
}

impl Input for Compare {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            area: fields.get("area_m2", money)?.required()?,
            reuses: fields.get("reuse_count", whole(1, 10_000))?.or(1)?,
            waste: fields.get("waste_pct", percent)?.or(Num::new(500, 2))?,
            system_type: fields.get("system_type", of_these(&SYSTEM_TYPES))?.optional(),
        })
    }
}

#[derive(sqlx::FromRow)]
struct Offered {
    id: String,
    name: String,
    system_type: String,
    material: String,
    rate_basis: String,
    currency: String,
    reuses_max: i32,
    typical_reuses: Option<i32>,
    cycle_days: String,
    strip_time_days: i32,
    unit_rate: String,
    erect_strike_rate: String,
}

#[derive(Serialize)]
struct Candidate {
    system_id: String,
    name: String,
    system_type: String,
    material: String,
    rate_basis: String,
    currency: String,
    reuses_max: i32,
    typical_reuses: Option<i32>,
    cycle_days: String,
    strip_time_days: i32,
    unit_cost: String,
    material_unit_cost: String,
    labour_unit_cost: String,
    total: String,
    single_use_total: String,
    reuse_saving: String,
    exceeds_reuses_max: bool,
    above_typical_reuses: bool,
}

#[derive(Serialize)]
struct Comparison {
    area_m2: String,
    reuse_count: i64,
    waste_pct: String,
    system_type: Option<String>,
    candidates: Vec<Candidate>,
    cheapest_system_id: Option<String>,
    cheapest_buildable_system_id: Option<String>,
}

async fn compare_systems(_: Ctx, _: Principal, new: Compare, mut change: Change) -> Result<Written, Stop> {
    let offered: Vec<Offered> = sqlx::query_as(
        "SELECT id, name, system_type, material, rate_basis, currency, reuses_max, typical_reuses, \
         cycle_days::text AS cycle_days, strip_time_days, unit_rate::text AS unit_rate, \
         erect_strike_rate::text AS erect_strike_rate FROM oe_formwork_system \
         WHERE ($1::text IS NULL OR system_type = $1) ORDER BY name LIMIT 500",
    )
    .bind(&new.system_type)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let reuses = small(new.reuses)?;
    let mut priced = Vec::with_capacity(offered.len());
    for system in offered {
        let rate = Rate {
            unit_rate: num(&system.unit_rate)?,
            erect: num(&system.erect_strike_rate)?,
            basis: system.rate_basis.clone(),
            most: system.reuses_max,
        };
        let each = cost(&rate, new.area, new.waste, reuses)?;
        let once = cost(&rate, new.area, new.waste, 1)?.total;
        // `Decimal(system.cycle_days or 0)`: a stored zero loses its decimals.
        let cycle = num(&system.cycle_days)?;
        let cycle = if cycle.is_zero() { Num::ZERO } else { cycle };
        let candidate = Candidate {
            system_id: system.id,
            name: system.name,
            system_type: system.system_type,
            material: system.material,
            rate_basis: system.rate_basis,
            currency: system.currency,
            reuses_max: system.reuses_max,
            typical_reuses: system.typical_reuses,
            cycle_days: shown(cycle),
            strip_time_days: system.strip_time_days,
            unit_cost: shown(each.unit),
            material_unit_cost: shown(each.material),
            labour_unit_cost: shown(each.labour),
            total: shown(each.total),
            single_use_total: shown(once),
            reuse_saving: shown(once.minus(each.total)?.round(2)?),
            exceeds_reuses_max: reuses > system.reuses_max,
            above_typical_reuses: system.typical_reuses.is_some_and(|typical| reuses > typical),
        };
        priced.push((each.total, candidate));
    }
    // Cheapest first, then by name. The sort is stable, as Python's.
    let mut unsure = None;
    priced.sort_by(|(a, left), (b, right)| {
        let totals = a.compare(*b).unwrap_or_else(|stop| {
            unsure = Some(stop);
            Ordering::Equal
        });
        totals.then_with(|| left.name.cmp(&right.name))
    });
    if let Some(stop) = unsure {
        return Err(stop);
    }
    let candidates: Vec<Candidate> = priced.into_iter().map(|(_, candidate)| candidate).collect();
    let cheapest = candidates.first().map(|candidate| candidate.system_id.clone());
    let buildable = candidates.iter().find(|candidate| !candidate.exceeds_reuses_max);
    let buildable = buildable.map(|candidate| candidate.system_id.clone());
    let reply = Reply::json(&Comparison {
        area_m2: shown(new.area),
        reuse_count: new.reuses,
        waste_pct: shown(new.waste),
        system_type: new.system_type,
        candidates,
        cheapest_system_id: cheapest,
        cheapest_buildable_system_id: buildable,
    })?;
    done(change, reply)
}

// ── Assignments ──

/// `FormworkAssignmentResponse`
#[derive(sqlx::FromRow, Serialize)]
struct Assignment {
    id: String,
    project_id: String,
    boq_position_id: Option<String>,
    formwork_system_id: String,
    area_m2: String,
    reuse_count: i32,
    waste_pct: String,
    computed_unit_cost: String,
    material_unit_cost: String,
    labour_unit_cost: String,
    computed_total: String,
    notes: Option<String>,
    tenant_id: Option<String>,
    created_at: String,
    updated_at: String,
}

macro_rules! assignment {
    () => {
        concat!(
            "id, project_id, boq_position_id, formwork_system_id, area_m2::text AS area_m2, reuse_count, ",
            "waste_pct::text AS waste_pct, computed_unit_cost::text AS computed_unit_cost, ",
            "material_unit_cost::text AS material_unit_cost, labour_unit_cost::text AS labour_unit_cost, ",
            "computed_total::text AS computed_total, notes, tenant_id, ",
            oe_core::moment!("created_at"),
            " AS created_at, ",
            oe_core::moment!("updated_at"),
            " AS updated_at"
        )
    };
}

/// The assignment of the path, locked, once the user may open its project.
async fn open_assignment(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Assignment, Stop> {
    let row = ctx.id("assignment_id")?;
    let found: Assignment =
        sqlx::query_as(concat!("SELECT ", assignment!(), " FROM oe_formwork_assignment WHERE id = $1 FOR UPDATE"))
            .bind(row)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?
            .ok_or_else(|| missing("Formwork assignment not found"))?;
    projects::check(&ctx.pool, &found.project_id, user, Rule::Shared).await?;
    Ok(found)
}

pub struct NewAssignment {
    project: String,
    position: Option<String>,
    system: String,
    area: Num,
    reuses: i64,
    waste: Num,
    notes: Option<String>,
    tenant: Option<String>,
}

impl Input for NewAssignment {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            position: fields.get("boq_position_id", id)?.optional(),
            system: fields.get("formwork_system_id", id)?.required()?,
            area: fields.get("area_m2", money)?.or(Num::ZERO)?,
            reuses: fields.get("reuse_count", whole(1, 10_000))?.or(1)?,
            waste: fields.get("waste_pct", percent)?.or(Num::new(500, 2))?,
            notes: fields.get("notes", free_text)?.optional(),
            tenant: fields.get("tenant_id", id)?.optional(),
        })
    }
}

async fn create_assignment(_: Ctx, _: Principal, new: NewAssignment, mut change: Change) -> Result<Written, Stop> {
    let rate = rate_of(&mut change, &new.system).await?;
    if new.reuses > i64::from(rate.most) {
        return Err(too_many_reuses(new.reuses, rate.most));
    }
    let reuses = small(new.reuses)?;
    let cost = cost(&rate, new.area, new.waste, reuses)?;
    let mut row: Assignment = sqlx::query_as(concat!(
        "INSERT INTO oe_formwork_assignment (id, created_at, updated_at, project_id, boq_position_id, ",
        "formwork_system_id, area_m2, reuse_count, waste_pct, computed_unit_cost, material_unit_cost, ",
        "labour_unit_cost, computed_total, notes, tenant_id) ",
        "SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6, $7::text::numeric, $8::text::numeric, ",
        "$9::text::numeric, $10::text::numeric, $11::text::numeric, $12, $13 FROM clock_timestamp() t RETURNING ",
        assignment!()
    ))
    .bind(new_id())
    .bind(&new.project)
    .bind(&new.position)
    .bind(&new.system)
    .bind(shown(new.area))
    .bind(reuses)
    .bind(shown(new.waste))
    .bind(shown(cost.unit))
    .bind(shown(cost.material))
    .bind(shown(cost.labour))
    .bind(shown(cost.total))
    .bind(&new.notes)
    .bind(&new.tenant)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    row.area_m2 = shown(new.area);
    row.waste_pct = shown(new.waste);
    let reply = Reply::json(&row)?.created();
    done(change, reply)
}

pub struct AssignmentChange {
    position: Option<Option<String>>,
    system: Option<Option<String>>,
    area: Option<Option<Num>>,
    reuses: Option<Option<i64>>,
    waste: Option<Option<Num>>,
    notes: Option<Option<String>>,
}

impl Input for AssignmentChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            position: fields.get("boq_position_id", id)?.sent(),
            system: fields.get("formwork_system_id", id)?.sent(),
            area: fields.get("area_m2", money)?.sent(),
            reuses: fields.get("reuse_count", whole(1, 10_000))?.sent(),
            waste: fields.get("waste_pct", percent)?.sent(),
            notes: fields.get("notes", free_text)?.sent(),
        })
    }
}

async fn update_assignment(
    ctx: Ctx,
    user: Principal,
    new: AssignmentChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let mut row = open_assignment(&ctx, &user, &mut change).await?;
    not_null("formwork_system_id", &new.system)?;
    not_null("area_m2", &new.area)?;
    not_null("reuse_count", &new.reuses)?;
    not_null("waste_pct", &new.waste)?;
    let mut update = Update::new("oe_formwork_assignment");
    if let Some(position) = new.position {
        update.set("boq_position_id", &row.boq_position_id, position.clone());
        row.boq_position_id = position;
    }
    if let Some(notes) = new.notes {
        update.set("notes", &row.notes, notes.clone());
        row.notes = notes;
    }
    if let Some(Some(system)) = new.system {
        update.set("formwork_system_id", &row.formwork_system_id, system.clone());
        row.formwork_system_id = system;
    }
    for (column, field, stored) in
        [("area_m2", new.area, &mut row.area_m2), ("waste_pct", new.waste, &mut row.waste_pct)]
    {
        if let Some(Some(value)) = field {
            if num(stored)?.compare(value)?.is_ne() {
                update.put(column, shown(value), "::text::numeric");
            }
            *stored = shown(value);
        }
    }
    if let Some(Some(count)) = new.reuses {
        let count = small(count)?;
        update.set("reuse_count", &row.reuse_count, count);
        row.reuse_count = count;
    }
    // An unknown system breaks the foreign key in Python before it is looked up.
    let rate = rate_of(&mut change, &row.formwork_system_id)
        .await
        .map_err(|_| Stop::Forward("an assignment to an unknown system"))?;
    if row.reuse_count > rate.most {
        return Err(too_many_reuses(i64::from(row.reuse_count), rate.most));
    }
    let cost = cost(&rate, num(&row.area_m2)?, num(&row.waste_pct)?, row.reuse_count)?;
    put_amounts(
        &mut update,
        [
            ("computed_unit_cost", &row.computed_unit_cost, cost.unit),
            ("material_unit_cost", &row.material_unit_cost, cost.material),
            ("labour_unit_cost", &row.labour_unit_cost, cost.labour),
            ("computed_total", &row.computed_total, cost.total),
        ],
    )?;
    row.computed_unit_cost = shown(cost.unit);
    row.material_unit_cost = shown(cost.material);
    row.labour_unit_cost = shown(cost.labour);
    row.computed_total = shown(cost.total);
    if let Some(at) = update.run(&row.id, change.db()).await? {
        row.updated_at = at;
    }
    let reply = Reply::json(&row)?;
    done(change, reply)
}

async fn delete_assignment(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = open_assignment(&ctx, &user, &mut change).await?;
    // The pours go with it, by the key of their table.
    sqlx::query("DELETE FROM oe_formwork_assignment WHERE id = $1").bind(&row.id).execute(change.db()).await?;
    done(change, Reply::nothing())
}

// ── Pours ──

/// `FormworkScheduleLineResponse`
#[derive(sqlx::FromRow, Serialize)]
struct Line {
    id: String,
    project_id: String,
    assignment_id: String,
    pour_no: i32,
    pour_date: Option<String>,
    level_label: String,
    area_m2: String,
    notes: Option<String>,
    created_at: String,
    updated_at: String,
}

macro_rules! line {
    () => {
        concat!(
            "id, project_id, assignment_id, pour_no, pour_date::text AS pour_date, level_label, ",
            "area_m2::text AS area_m2, notes, ",
            oe_core::moment!("created_at"),
            " AS created_at, ",
            oe_core::moment!("updated_at"),
            " AS updated_at"
        )
    };
}

/// The pour of the path, locked, once the user may open the project of its assignment.
async fn open_line(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Line, Stop> {
    let gone = || missing("Formwork schedule line not found");
    let found: Line =
        sqlx::query_as(concat!("SELECT ", line!(), " FROM oe_formwork_schedule_line WHERE id = $1 FOR UPDATE"))
            .bind(ctx.id("line_id")?)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?
            .ok_or_else(gone)?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_formwork_assignment WHERE id = $1")
        .bind(&found.assignment_id)
        .fetch_optional(change.db())
        .await?;
    projects::check(&ctx.pool, &project.ok_or_else(gone)?, user, Rule::Shared).await?;
    Ok(found)
}

pub struct NewLine {
    pour: i64,
    date: Option<String>,
    label: String,
    area: Num,
    notes: Option<String>,
}

impl Input for NewLine {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            pour: fields.get("pour_no", whole(1, 10_000))?.or(1)?,
            date: fields.get("pour_date", date)?.optional(),
            label: fields.get("level_label", stripped(0, 120))?.or(String::new())?,
            area: fields.get("area_m2", money)?.or(Num::ZERO)?,
            notes: fields.get("notes", free_text)?.optional(),
        })
    }
}

async fn add_schedule_line(ctx: Ctx, user: Principal, new: NewLine, mut change: Change) -> Result<Written, Stop> {
    let parent = open_assignment(&ctx, &user, &mut change).await?;
    let mut row: Line = sqlx::query_as(concat!(
        "INSERT INTO oe_formwork_schedule_line (id, created_at, updated_at, project_id, assignment_id, pour_no, ",
        "pour_date, level_label, area_m2, notes) ",
        "SELECT $1, t, t, $2, $3, $4, $5::text::date, $6, $7::text::numeric, $8 FROM clock_timestamp() t RETURNING ",
        line!()
    ))
    .bind(new_id())
    .bind(&parent.project_id)
    .bind(&parent.id)
    .bind(small(new.pour)?)
    .bind(&new.date)
    .bind(&new.label)
    .bind(shown(new.area))
    .bind(&new.notes)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    row.area_m2 = shown(new.area);
    let reply = Reply::json(&row)?.created();
    done(change, reply)
}

pub struct LineChange {
    pour: Option<Option<i64>>,
    date: Option<Option<String>>,
    label: Option<Option<String>>,
    area: Option<Option<Num>>,
    notes: Option<Option<String>>,
}

impl Input for LineChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            pour: fields.get("pour_no", whole(1, 10_000))?.sent(),
            date: fields.get("pour_date", date)?.sent(),
            label: fields.get("level_label", stripped(0, 120))?.sent(),
            area: fields.get("area_m2", money)?.sent(),
            notes: fields.get("notes", free_text)?.sent(),
        })
    }
}

async fn update_schedule_line(ctx: Ctx, user: Principal, new: LineChange, mut change: Change) -> Result<Written, Stop> {
    let mut row = open_line(&ctx, &user, &mut change).await?;
    not_null("pour_no", &new.pour)?;
    not_null("level_label", &new.label)?;
    not_null("area_m2", &new.area)?;
    let mut update = Update::new("oe_formwork_schedule_line");
    if let Some(Some(pour)) = new.pour {
        let pour = small(pour)?;
        update.set("pour_no", &row.pour_no, pour);
        row.pour_no = pour;
    }
    if let Some(date) = new.date {
        if date != row.pour_date {
            update.put("pour_date", date.clone(), "::text::date");
        }
        row.pour_date = date;
    }
    if let Some(Some(label)) = new.label {
        update.set("level_label", &row.level_label, label.clone());
        row.level_label = label;
    }
    if let Some(Some(area)) = new.area {
        if num(&row.area_m2)?.compare(area)?.is_ne() {
            update.put("area_m2", shown(area), "::text::numeric");
        }
        row.area_m2 = shown(area);
    }
    if let Some(notes) = new.notes {
        update.set("notes", &row.notes, notes.clone());
        row.notes = notes;
    }
    if let Some(at) = update.run(&row.id, change.db()).await? {
        row.updated_at = at;
    }
    let reply = Reply::json(&row)?;
    done(change, reply)
}

async fn delete_schedule_line(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = open_line(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_formwork_schedule_line WHERE id = $1").bind(&row.id).execute(change.db()).await?;
    done(change, Reply::nothing())
}
