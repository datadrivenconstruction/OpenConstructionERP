//! Rates, materials, the limits of a project and the removal of an invoice. No history is kept of them and nobody is told.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Money, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{amount, decimal, id, list, one_of, text, whole},
    json::dumps,
    new_id,
    num::Num,
    projects,
    stored::{Id, Stored, failed},
};
use serde_json::{Value, json};

use crate::{
    findings::CANDIDATES,
    registers::{GENERIC, Kept, Material, Rate, Settings},
};

const BASES: [&str; 4] = ["t", "m3", "load", "hour"];
const UNITS: [&str; 3] = ["t", "m3", "load"];
const HAULS: [&str; 6] = ["earthworks", "aggregates", "concrete", "asphalt", "waste", "other"];

fn done(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("rates, materials and settings keep no history"),
        Events::Silent("nor do they publish an event"),
    )
}

/// The same amount, with the digits it was sent with.
fn money(number: Option<Num>) -> Result<Option<Money>, Stop> {
    number
        .map(|number| rust_decimal::Decimal::from_str_exact(&number.to_string()).map(Money))
        .transpose()
        .map_err(|_| Stop::Forward("an amount beyond the range"))
}

/// A `finite_decimal` with `ge=0`.
fn not_negative(digits: u32, places: u32) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        amount(value).filter(|number| !number.is_negative())?;
        decimal(digits, places)(value)
    }
}

/// A percentage from 0 to `most`.
fn percent(fields: &Fields, name: &str, default: i64, most: i64) -> Result<i32, Stop> {
    let value = fields.get(name, whole(0, most))?.or(default)?;
    i32::try_from(value).map_err(|_| Stop::Forward("a percentage out of range"))
}

pub struct NewRate {
    haulier_name: String,
    material_code: String,
    rate_basis: String,
    rate: Num,
    currency: String,
    po_id: Option<String>,
}

impl Input for NewRate {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            haulier_name: fields.get("haulier_name", text(0, 255))?.required()?,
            material_code: fields.get("material_code", text(0, 60))?.or(String::new())?,
            rate_basis: fields.get("rate_basis", one_of(&BASES))?.or("t".into())?,
            rate: fields.get("rate", not_negative(18, 4))?.required()?,
            currency: fields.get("currency", text(0, 10))?.or(String::new())?,
            po_id: fields.get("po_id", id)?.optional(),
        })
    }
}

pub async fn add_rate(ctx: Ctx, _: Principal, new: NewRate, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_haul_tickets_rate (id, created_at, updated_at, project_id, haulier_name, material_code, \
         rate_basis, rate, currency, po_id) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric, $7, $8 FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(project)
    .bind(&new.haulier_name)
    .bind(&new.material_code)
    .bind(&new.rate_basis)
    .bind(new.rate.to_string())
    .bind(&new.currency)
    .bind(&new.po_id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&Rate {
        haulier_name: new.haulier_name,
        material_code: new.material_code,
        rate_basis: new.rate_basis,
        rate: money(Some(new.rate))?.ok_or(Stop::Forward("a rate without an amount"))?,
        currency: new.currency,
        po_id: new.po_id.map(Id),
        id: Id(row),
    })?
    .created();
    Ok(done(change, reply))
}

pub async fn delete_rate(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let (project, rate) = (ctx.project()?, ctx.id("rate_id")?);
    let found: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_haul_tickets_rate WHERE id = $1 AND project_id = $2 FOR UPDATE")
            .bind(rate)
            .bind(project)
            .fetch_optional(change.db())
            .await?;
    if found.is_none() {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Rate not found").into());
    }
    sqlx::query("DELETE FROM oe_haul_tickets_rate WHERE id = $1").bind(rate).execute(change.db()).await?;
    Ok(done(change, Reply::empty()))
}

pub async fn delete_ticket(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let ticket = ctx.id("ticket_id")?;
    let (project, status): (String, String) =
        sqlx::query_as("SELECT project_id, status FROM oe_haul_tickets_ticket WHERE id = $1 FOR UPDATE")
            .bind(ticket)
            .fetch_optional(change.db())
            .await?
            .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Ticket not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status == "invoiced" {
        return Err(Refusal::new(StatusCode::CONFLICT, "An invoiced ticket cannot be deleted.").into());
    }
    sqlx::query("DELETE FROM oe_haul_tickets_ticket WHERE id = $1").bind(ticket).execute(change.db()).await?;
    let history = History::Silent("tickets keep no history");
    Ok(change.done(Reply::empty(), history, Events::Silent("and their removal publishes no event")))
}

pub async fn delete_invoice(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let invoice = ctx.id("invoice_id")?;
    let (project, status): (String, String) =
        sqlx::query_as("SELECT project_id, status FROM oe_haul_tickets_invoice WHERE id = $1 FOR UPDATE")
            .bind(invoice)
            .fetch_optional(change.db())
            .await?
            .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Invoice not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status == "accepted" {
        return Err(Refusal::new(StatusCode::CONFLICT, "An accepted invoice cannot be deleted.").into());
    }
    sqlx::query("DELETE FROM oe_haul_tickets_invoice WHERE id = $1").bind(invoice).execute(change.db()).await?;
    let history = History::Silent("invoices keep no history");
    Ok(change.done(Reply::empty(), history, Events::Silent("and their removal publishes no event")))
}

pub struct NewMaterial {
    code: String,
    name: String,
    unit: String,
    haul_type: String,
    density_t_m3: Option<Num>,
    waste_code: String,
}

impl Input for NewMaterial {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let density = |value: &Value| {
            amount(value).filter(|number| !number.is_negative() && !number.is_zero())?;
            decimal(8, 3)(value)
        };
        Ok(Self {
            code: fields.get("code", text(1, 60))?.required()?,
            name: fields.get("name", text(0, 255))?.or(String::new())?,
            unit: fields.get("unit", one_of(&UNITS))?.or("t".into())?,
            haul_type: fields.get("haul_type", one_of(&HAULS))?.or("other".into())?,
            density_t_m3: fields.get("density_t_m3", density)?.optional(),
            waste_code: fields.get("waste_code", text(0, 40))?.or(String::new())?,
        })
    }
}

pub async fn add_material(ctx: Ctx, _: Principal, new: NewMaterial, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_haul_tickets_material (id, created_at, updated_at, project_id, code, name, unit, \
         haul_type, density_t_m3, waste_code) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::numeric, $8 FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(project)
    .bind(&new.code)
    .bind(&new.name)
    .bind(&new.unit)
    .bind(&new.haul_type)
    .bind(new.density_t_m3.map(|density| density.to_string()))
    .bind(&new.waste_code)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&Material {
        code: new.code,
        name: new.name,
        unit: new.unit,
        haul_type: new.haul_type,
        density_t_m3: money(new.density_t_m3)?,
        waste_code: new.waste_code,
        id: Some(Id(row)),
        builtin: false,
    })?
    .created();
    Ok(done(change, reply))
}

pub struct Limits {
    mandatory_fields: Vec<String>,
    max_gross_t: Option<Num>,
    capacity_tolerance_pct: i32,
    price_tolerance_pct: i32,
    haul_variance_pct: i32,
    waste_catalogue: String,
    currency: String,
}

impl Input for Limits {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            mandatory_fields: fields.get("mandatory_fields", list(0, 30, text(0, usize::MAX)))?.or(Vec::new())?,
            max_gross_t: fields.get("max_gross_t", not_negative(10, 2))?.optional(),
            capacity_tolerance_pct: percent(fields, "capacity_tolerance_pct", 10, 100)?,
            price_tolerance_pct: percent(fields, "price_tolerance_pct", 1, 50)?,
            haul_variance_pct: percent(fields, "haul_variance_pct", 10, 100)?,
            waste_catalogue: fields.get("waste_catalogue", text(0, 40))?.or(String::new())?,
            currency: fields.get("currency", text(0, 10))?.or(String::new())?,
        })
    }
}

/// Python adds the row with the defaults of the model and then changes it.
async fn added(change: &mut Change, project: &str) -> Result<(String, Kept), Stop> {
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_haul_tickets_settings (id, created_at, updated_at, project_id, mandatory_fields, \
         capacity_tolerance_pct, price_tolerance_pct, waste_catalogue, currency) \
         SELECT $1, t, t, $2, '[]'::json, 10, 1, '', '' FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(project)
    .execute(change.db())
    .await?;
    let defaults = Kept {
        mandatory_fields: Stored(Some(Vec::new())),
        max_gross_t: None,
        capacity_tolerance_pct: 10,
        price_tolerance_pct: 1,
        haul_variance_pct: None,
        waste_catalogue: String::new(),
        currency: String::new(),
    };
    Ok((row, defaults))
}

pub async fn put_settings(ctx: Ctx, _: Principal, new: Limits, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let unknown: Vec<&str> =
        new.mandatory_fields.iter().map(String::as_str).filter(|name| !CANDIDATES.contains(name)).collect();
    if !unknown.is_empty() {
        let detail = format!("Unknown fields: {}", unknown.join(", "));
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    }
    let kept: Option<(String, Kept)> = {
        let row: Option<String> =
            sqlx::query_scalar("SELECT id FROM oe_haul_tickets_settings WHERE project_id = $1 FOR UPDATE")
                .bind(project)
                .fetch_optional(change.db())
                .await?;
        match row {
            None => None,
            Some(row) => {
                let kept = sqlx::query_as(
                    "SELECT mandatory_fields::text AS mandatory_fields, max_gross_t, capacity_tolerance_pct, \
                     price_tolerance_pct, haul_variance_pct, waste_catalogue, currency \
                     FROM oe_haul_tickets_settings WHERE id = $1",
                )
                .bind(&row)
                .fetch_one(change.db())
                .await
                .map_err(failed)?;
                Some((row, kept))
            }
        }
    };
    let max_gross_t = money(new.max_gross_t)?;
    let gross = new.max_gross_t.map(|most| most.to_string());
    let mandatory = dumps(&json!(new.mandatory_fields));
    let (row, old) = match kept {
        Some(kept) => kept,
        None => added(&mut change, project).await?,
    };
    // Only what is another value is written, as SQLAlchemy does it.
    let mut update = Update::new("oe_haul_tickets_settings");
    if old.mandatory_fields.0.as_ref() != Some(&new.mandatory_fields) {
        update.put("mandatory_fields", mandatory, "::text::json");
    }
    if old.max_gross_t != max_gross_t {
        update.put("max_gross_t", gross, "::text::numeric");
    }
    update.set("capacity_tolerance_pct", &old.capacity_tolerance_pct, new.capacity_tolerance_pct);
    update.set("price_tolerance_pct", &old.price_tolerance_pct, new.price_tolerance_pct);
    update.set("haul_variance_pct", &old.haul_variance_pct, Some(new.haul_variance_pct));
    update.set("waste_catalogue", &old.waste_catalogue, new.waste_catalogue.clone());
    update.set("currency", &old.currency, new.currency.clone());
    update.run(&row, change.db()).await?;
    let reply = Reply::json(&Settings {
        mandatory_fields: new.mandatory_fields,
        max_gross_t,
        capacity_tolerance_pct: new.capacity_tolerance_pct,
        price_tolerance_pct: new.price_tolerance_pct,
        haul_variance_pct: new.haul_variance_pct,
        waste_catalogue: new.waste_catalogue,
        currency: new.currency,
        candidates: CANDIDATES,
        waste_catalogues: [GENERIC],
    })?;
    Ok(done(change, reply))
}
