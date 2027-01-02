//! Writing, changing and removing declarations, factors, inventories, targets and reports, and
//! removing the entries of an inventory. Python keeps no history of these.
//!
//! A change answers with the record as it was read, under the values as they were sent: Python
//! does not read the row again, so a sent number keeps its own digits.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Field, Fields, History, Input, Money, Principal, Refusal, Reply, Rule, Stop, Update,
    Written,
    body::{decimal, id, list, one_of, record, stripped, text, whole},
    json, new_id,
    num::Num,
    projects,
    stored::{Id, Record, Stored, failed},
    text::day,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, postgres::PgRow};

mod entries;
pub use entries::*;

use crate::{
    FACTOR, INVENTORY,
    generated::{CarbonInventoryResponse, CarbonTargetResponse, MaterialCarbonFactorResponse, carbon_target_response},
    records::{EPDRecordResponse, SustainabilityReportResponse, epd_record_response, sustainability_report_response},
    summaries::{Sums, TOTALS, totals_body},
};

const EPD_ROW: &str = concat!("SELECT ", epd_record_response!(), "FROM oe_carbon_epd_record t WHERE t.id = $1");
const TARGET_ROW: &str = concat!("SELECT ", carbon_target_response!(), "FROM oe_carbon_target t WHERE t.id = $1");
const REPORT_ROW: &str =
    concat!("SELECT ", sustainability_report_response!(), "FROM oe_carbon_report t WHERE t.id = $1");

/// The declaration of the path, if this tenant sees it. The tenant of a token is its user.
const EPD_SEEN: &str = "SELECT tenant_id FROM oe_carbon_epd_record \
     WHERE id = $1 AND ((tenant_id IS NULL AND source <> 'custom') OR tenant_id = $2) FOR UPDATE";

const INVENTORY_HELD: &str = "SELECT project_id FROM oe_carbon_inventory WHERE id = $1 FOR UPDATE";
const TARGET_HELD: &str = "SELECT project_id FROM oe_carbon_target WHERE id = $1 FOR UPDATE";
const REPORT_HELD: &str = "SELECT project_id FROM oe_carbon_report WHERE id = $1 FOR UPDATE";
const EMBODIED_HELD: &str = "SELECT i.project_id FROM oe_carbon_embodied_entry e \
     JOIN oe_carbon_inventory i ON i.id = e.inventory_id WHERE e.id = $1 FOR UPDATE OF e";
const SCOPE1_HELD: &str = "SELECT i.project_id FROM oe_carbon_scope1_entry e \
     JOIN oe_carbon_inventory i ON i.id = e.inventory_id WHERE e.id = $1 FOR UPDATE OF e";
const OPERATIONAL_HELD: &str = "SELECT i.project_id FROM oe_carbon_operational_entry e \
     JOIN oe_carbon_inventory i ON i.id = e.inventory_id WHERE e.id = $1 FOR UPDATE OF e";
const LIFE_CYCLE_HELD: &str = "SELECT i.project_id FROM oe_carbon_lcc_entry e \
     JOIN oe_carbon_inventory i ON i.id = e.inventory_id WHERE e.id = $1 FOR UPDATE OF e";

const SOURCES: [&str; 5] = ["oekobaudat", "ice", "ec3", "epd_international", "custom"];
const CONFIDENCES: [&str; 3] = ["high", "medium", "low"];
const SCOPES: [&str; 3] = ["cradle_to_gate", "cradle_to_grave", "operational"];
const INVENTORY_STATUSES: [&str; 4] = ["draft", "baseline", "current", "archived"];
const TARGET_TYPES: [&str; 3] = ["intensity_per_m2", "intensity_per_unit", "absolute"];
const TARGET_STATUSES: [&str; 4] = ["active", "met", "missed", "abandoned"];
const FRAMEWORKS: [&str; 4] = ["ghg_protocol", "gri", "issb", "custom"];

fn refused(status: StatusCode, detail: &'static str) -> Stop {
    Refusal::new(status, detail).into()
}

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("carbon keeps no history"), Events::Silent("and publishes no event"))
}

// The fields.

fn word(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    one_of(allowed)
}

fn number(value: &Value) -> Option<Num> {
    decimal(18, 6)(value)
}

fn date(value: &Value) -> Option<String> {
    let text = value.as_str()?;
    day(text).map(|_| text.to_owned())
}

fn anything(value: &Value) -> Option<String> {
    text(0, usize::MAX)(value)
}

fn year(value: &Value) -> Option<i32> {
    whole(1990, 2100)(value).and_then(|year| i32::try_from(year).ok())
}

/// `dict[str, Any]` of a schema with `str_strip_whitespace`, which strips the keys too.
fn stripped_record(value: &Value) -> Option<Record> {
    record(value).filter(|fields| fields.keys().all(|key| key.trim() == key))
}

/// A change of a column that cannot be empty. Python lets a `null` through to the database.
fn filled<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field.sent() {
        Some(None) => Err(Stop::Forward("a null the column does not take")),
        sent => Ok(sent.flatten()),
    }
}

fn amounted(number: Num) -> Result<Money, Stop> {
    number.to_string().parse().map(Money).map_err(|_| Stop::Forward("an amount with more digits than are kept here"))
}

// The rows.

async fn stored<T>(change: &mut Change, sql: &'static str, id: &str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    sqlx::query_as(sql).bind(id).fetch_one(change.db()).await.map_err(failed)
}

/// The record in the path, locked, if the user may open its project.
async fn held(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    param: &'static str,
    sql: &'static str,
    missing: &'static str,
) -> Result<String, Stop> {
    let id = ctx.id(param)?.to_owned();
    let project: Option<Id> = sqlx::query_scalar(sql).bind(&id).fetch_optional(change.db()).await.map_err(failed)?;
    let project = project.ok_or_else(|| refused(StatusCode::NOT_FOUND, missing))?;
    projects::check(&ctx.pool, &project.0, user, Rule::Shared).await?;
    Ok(id)
}

async fn remove(change: &mut Change, sql: &'static str, id: &str) -> Result<(), Stop> {
    sqlx::query(sql).bind(id).execute(change.db()).await?;
    Ok(())
}

/// Show the row under the new values and write them.
async fn answered<T: Serialize>(
    mut change: Change,
    update: Update,
    mut row: T,
    id: &str,
    updated_at: fn(&mut T) -> &mut String,
) -> Result<Written, Stop> {
    if let Some(at) = update.run(id, change.db()).await? {
        *updated_at(&mut row) = at;
    }
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

fn created<T: Serialize>(change: Change, row: &T) -> Result<Written, Stop> {
    let reply = Reply::json(row)?.created();
    Ok(done(change, reply))
}

fn keep(update: &mut Update, column: &'static str, sent: Option<String>, shown: &mut String, cast: &'static str) {
    if let Some(value) = sent {
        shown.clone_from(&value);
        update.put(column, value, cast);
    }
}

fn keep_or_clear(
    update: &mut Update,
    column: &'static str,
    sent: Option<Option<String>>,
    shown: &mut Option<String>,
    cast: &'static str,
) {
    if let Some(value) = sent {
        shown.clone_from(&value);
        update.put(column, value, cast);
    }
}

fn keep_id(update: &mut Update, column: &'static str, sent: Option<Option<String>>, shown: &mut Option<Id>) {
    if let Some(value) = sent {
        *shown = value.clone().map(Id);
        update.put(column, value, "");
    }
}

fn keep_whole(update: &mut Update, column: &'static str, sent: Option<i32>, shown: &mut i32) {
    if let Some(value) = sent {
        *shown = value;
        update.put(column, value, "");
    }
}

fn keep_amount(update: &mut Update, column: &'static str, sent: Option<Num>, shown: &mut Money) -> Result<(), Stop> {
    if let Some(value) = sent {
        *shown = amounted(value)?;
        update.put(column, value.to_string(), "::text::numeric");
    }
    Ok(())
}

fn keep_amount_or_clear(
    update: &mut Update,
    column: &'static str,
    sent: Option<Option<Num>>,
    shown: &mut Option<Money>,
) -> Result<(), Stop> {
    if let Some(value) = sent {
        *shown = value.map(amounted).transpose()?;
        update.put(column, value.map(|number| number.to_string()), "::text::numeric");
    }
    Ok(())
}

/// The stored metadata with the sent keys on top.
fn keep_meta(update: &mut Update, sent: Option<Record>, shown: &mut Stored<Record>) {
    if let Some(sent) = sent {
        shown.0.extend(sent);
        update.put("metadata", json::dumps(&Value::Object(shown.0.clone())), "::text::json");
    }
}

fn dumped(fields: &Record) -> String {
    json::dumps(&Value::Object(fields.clone()))
}

// Declarations.

pub struct NewEpd {
    supplier: Option<String>,
    format: Option<String>,
    epd_id: String,
    source: String,
    class: String,
    product: String,
    manufacturer: Option<String>,
    region: String,
    unit: String,
    a1a3: Num,
    a4: Option<Num>,
    a5: Option<Num>,
    b: Option<Num>,
    c: Option<Num>,
    d: Option<Num>,
    valid: Option<String>,
    url: Option<String>,
    metadata: Record,
}

impl Input for NewEpd {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            supplier: fields.get("supplier_catalog_item_id", id)?.optional(),
            format: fields.get("epd_format", stripped(0, 16))?.optional(),
            epd_id: fields.get("epd_id", stripped(1, 120))?.required()?,
            source: fields.get("source", word(&SOURCES))?.or("custom".into())?,
            class: fields.get("material_class", stripped(1, 80))?.required()?,
            product: fields.get("product_name", stripped(1, 500))?.required()?,
            manufacturer: fields.get("manufacturer", stripped(0, 255))?.optional(),
            region: fields.get("region", stripped(0, 8))?.or(String::new())?,
            unit: fields.get("declared_unit", stripped(0, 20))?.or("kg".into())?,
            a1a3: fields.get("gwp_a1a3", number)?.or(Num::ZERO)?,
            a4: fields.get("gwp_a4", number)?.optional(),
            a5: fields.get("gwp_a5", number)?.optional(),
            b: fields.get("gwp_b_total", number)?.optional(),
            c: fields.get("gwp_c_total", number)?.optional(),
            d: fields.get("gwp_d_credits", number)?.optional(),
            valid: fields.get("validity_until", date)?.optional(),
            url: fields.get("document_url", stripped(0, 1024))?.optional(),
            metadata: fields.get("metadata", stripped_record)?.or(Record::new())?,
        })
    }
}

pub async fn create_epd(_: Ctx, user: Principal, new: NewEpd, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    let tenant = (new.source == "custom").then(|| user.id.clone());
    let text_of = |number: Option<Num>| number.map(|number| number.to_string());
    // The key of the table decides who is first. Python words the refusal of the other.
    let added = sqlx::query(
        "INSERT INTO oe_carbon_epd_record (id, created_at, updated_at, supplier_catalog_item_id, epd_format, \
         epd_id, source, material_class, product_name, manufacturer, region, declared_unit, gwp_a1a3, gwp_a4, \
         gwp_a5, gwp_b_total, gwp_c_total, gwp_d_credits, validity_until, document_url, tenant_id, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::text::numeric, $12::text::numeric, \
         $13::text::numeric, $14::text::numeric, $15::text::numeric, $16::text::numeric, $17::text::date, $18, $19, \
         $20::text::json FROM clock_timestamp() t ON CONFLICT (epd_id) DO NOTHING",
    )
    .bind(&id)
    .bind(&new.supplier)
    .bind(&new.format)
    .bind(&new.epd_id)
    .bind(&new.source)
    .bind(&new.class)
    .bind(&new.product)
    .bind(&new.manufacturer)
    .bind(&new.region)
    .bind(&new.unit)
    .bind(new.a1a3.to_string())
    .bind(text_of(new.a4))
    .bind(text_of(new.a5))
    .bind(text_of(new.b))
    .bind(text_of(new.c))
    .bind(text_of(new.d))
    .bind(&new.valid)
    .bind(&new.url)
    .bind(tenant)
    .bind(dumped(&new.metadata))
    .execute(change.db())
    .await?
    .rows_affected();
    if added == 0 {
        return Err(Stop::Forward("a declaration id that is taken"));
    }
    let mut row: EPDRecordResponse = stored(&mut change, EPD_ROW, &id).await?;
    row.gwp_a1a3 = amounted(new.a1a3)?;
    row.gwp_a4 = new.a4.map(amounted).transpose()?;
    row.gwp_a5 = new.a5.map(amounted).transpose()?;
    row.gwp_b_total = new.b.map(amounted).transpose()?;
    row.gwp_c_total = new.c.map(amounted).transpose()?;
    row.gwp_d_credits = new.d.map(amounted).transpose()?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

pub struct EpdChange {
    supplier: Option<Option<String>>,
    format: Option<Option<String>>,
    source: Option<String>,
    class: Option<String>,
    product: Option<String>,
    manufacturer: Option<Option<String>>,
    region: Option<String>,
    unit: Option<String>,
    a1a3: Option<Num>,
    a4: Option<Option<Num>>,
    a5: Option<Option<Num>>,
    b: Option<Option<Num>>,
    c: Option<Option<Num>>,
    d: Option<Option<Num>>,
    valid: Option<Option<String>>,
    url: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for EpdChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            supplier: fields.get("supplier_catalog_item_id", id)?.sent(),
            format: fields.get("epd_format", stripped(0, 16))?.sent(),
            source: filled(fields.get("source", word(&SOURCES))?)?,
            class: filled(fields.get("material_class", stripped(0, 80))?)?,
            product: filled(fields.get("product_name", stripped(0, 500))?)?,
            manufacturer: fields.get("manufacturer", stripped(0, 255))?.sent(),
            region: filled(fields.get("region", stripped(0, 8))?)?,
            unit: filled(fields.get("declared_unit", stripped(0, 20))?)?,
            a1a3: filled(fields.get("gwp_a1a3", number)?)?,
            a4: fields.get("gwp_a4", number)?.sent(),
            a5: fields.get("gwp_a5", number)?.sent(),
            b: fields.get("gwp_b_total", number)?.sent(),
            c: fields.get("gwp_c_total", number)?.sent(),
            d: fields.get("gwp_d_credits", number)?.sent(),
            valid: fields.get("validity_until", date)?.sent(),
            url: fields.get("document_url", stripped(0, 1024))?.sent(),
            metadata: filled(fields.get("metadata", stripped_record)?)?,
        })
    }
}

/// Whether the declaration of the path is one this tenant sees, and whose it is. It stays locked.
async fn seen(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, Option<String>), Stop> {
    let id = ctx.id("epd_id")?.to_owned();
    let found: Option<Option<String>> =
        sqlx::query_scalar(EPD_SEEN).bind(&id).bind(&user.id).fetch_optional(change.db()).await.map_err(failed)?;
    let tenant = found.ok_or_else(|| refused(StatusCode::NOT_FOUND, "EPD not found"))?;
    Ok((id, tenant))
}

pub async fn update_epd(ctx: Ctx, user: Principal, sent: EpdChange, mut change: Change) -> Result<Written, Stop> {
    let (id, tenant) = seen(&ctx, &user, &mut change).await?;
    // Made one's own kind of record by someone it does not belong to, it is gone from their sight.
    if sent.source.as_deref() == Some("custom") && tenant.as_deref() != Some(user.id.as_str()) {
        return Err(Stop::Forward("a change that hides the record"));
    }
    let mut row: EPDRecordResponse = stored(&mut change, EPD_ROW, &id).await?;
    let mut update = Update::new("oe_carbon_epd_record");
    keep_id(&mut update, "supplier_catalog_item_id", sent.supplier, &mut row.supplier_catalog_item_id);
    keep_or_clear(&mut update, "epd_format", sent.format, &mut row.epd_format, "");
    keep(&mut update, "source", sent.source, &mut row.source, "");
    keep(&mut update, "material_class", sent.class, &mut row.material_class, "");
    keep(&mut update, "product_name", sent.product, &mut row.product_name, "");
    keep_or_clear(&mut update, "manufacturer", sent.manufacturer, &mut row.manufacturer, "");
    keep(&mut update, "region", sent.region, &mut row.region, "");
    keep(&mut update, "declared_unit", sent.unit, &mut row.declared_unit, "");
    keep_amount(&mut update, "gwp_a1a3", sent.a1a3, &mut row.gwp_a1a3)?;
    keep_amount_or_clear(&mut update, "gwp_a4", sent.a4, &mut row.gwp_a4)?;
    keep_amount_or_clear(&mut update, "gwp_a5", sent.a5, &mut row.gwp_a5)?;
    keep_amount_or_clear(&mut update, "gwp_b_total", sent.b, &mut row.gwp_b_total)?;
    keep_amount_or_clear(&mut update, "gwp_c_total", sent.c, &mut row.gwp_c_total)?;
    keep_amount_or_clear(&mut update, "gwp_d_credits", sent.d, &mut row.gwp_d_credits)?;
    keep_or_clear(&mut update, "validity_until", sent.valid, &mut row.validity_until, "::text::date");
    keep_or_clear(&mut update, "document_url", sent.url, &mut row.document_url, "");
    keep_meta(&mut update, sent.metadata, &mut row.metadata);
    answered(change, update, row, &id, |row| &mut row.updated_at).await
}

pub async fn delete_epd(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, _) = seen(&ctx, &user, &mut change).await?;
    remove(&mut change, "DELETE FROM oe_carbon_epd_record WHERE id = $1", &id).await?;
    Ok(done(change, Reply::nothing()))
}

// Material factors, a register without an owner.

pub struct NewFactor {
    set: Option<String>,
    set_year: Option<i32>,
    cost_item: Option<String>,
    epd: Option<String>,
    manual: Option<Num>,
    unit: String,
    region: String,
    reviewed: Option<String>,
    confidence: String,
    notes: Option<String>,
    metadata: Record,
}

impl Input for NewFactor {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            set: fields.get("factor_set", text(0, 80))?.optional(),
            set_year: fields.get("factor_set_year", year)?.optional(),
            cost_item: fields.get("cost_item_id", id)?.optional(),
            epd: fields.get("epd_id", id)?.optional(),
            manual: fields.get("manual_override_factor", number)?.optional(),
            unit: fields.get("unit_for_factor", text(0, 20))?.or("kg".into())?,
            region: fields.get("region", text(0, 8))?.or(String::new())?,
            reviewed: fields.get("last_reviewed_at", date)?.optional(),
            confidence: fields.get("confidence", word(&CONFIDENCES))?.or("medium".into())?,
            notes: fields.get("notes", anything)?.optional(),
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        })
    }
}

pub async fn create_factor(_: Ctx, _: Principal, new: NewFactor, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_carbon_material_factor (id, created_at, updated_at, factor_set, factor_set_year, \
         cost_item_id, epd_id, manual_override_factor, unit_for_factor, region, last_reviewed_at, confidence, notes, \
         metadata) SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric, $7, $8, $9::text::date, $10, $11, \
         $12::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.set)
    .bind(new.set_year)
    .bind(&new.cost_item)
    .bind(&new.epd)
    .bind(new.manual.map(|number| number.to_string()))
    .bind(&new.unit)
    .bind(&new.region)
    .bind(&new.reviewed)
    .bind(&new.confidence)
    .bind(&new.notes)
    .bind(dumped(&new.metadata))
    .execute(change.db())
    .await?;
    let mut row: MaterialCarbonFactorResponse = stored(&mut change, FACTOR, &id).await?;
    row.manual_override_factor = new.manual.map(amounted).transpose()?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

pub struct FactorChange {
    set: Option<Option<String>>,
    set_year: Option<Option<i32>>,
    cost_item: Option<Option<String>>,
    epd: Option<Option<String>>,
    manual: Option<Option<Num>>,
    unit: Option<String>,
    region: Option<String>,
    reviewed: Option<Option<String>>,
    confidence: Option<String>,
    notes: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for FactorChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            set: fields.get("factor_set", text(0, 80))?.sent(),
            set_year: fields.get("factor_set_year", year)?.sent(),
            cost_item: fields.get("cost_item_id", id)?.sent(),
            epd: fields.get("epd_id", id)?.sent(),
            manual: fields.get("manual_override_factor", number)?.sent(),
            unit: filled(fields.get("unit_for_factor", text(0, 20))?)?,
            region: filled(fields.get("region", text(0, 8))?)?,
            reviewed: fields.get("last_reviewed_at", date)?.sent(),
            confidence: filled(fields.get("confidence", word(&CONFIDENCES))?)?,
            notes: fields.get("notes", anything)?.sent(),
            metadata: filled(fields.get("metadata", record)?)?,
        })
    }
}

/// The factor of the path, locked.
async fn factor(ctx: &Ctx, change: &mut Change) -> Result<String, Stop> {
    let id = ctx.id("factor_id")?.to_owned();
    let found: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_carbon_material_factor WHERE id = $1 FOR UPDATE")
        .bind(&id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    found.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Material factor not found"))?;
    Ok(id)
}

pub async fn update_factor(ctx: Ctx, _: Principal, sent: FactorChange, mut change: Change) -> Result<Written, Stop> {
    let id = factor(&ctx, &mut change).await?;
    let mut row: MaterialCarbonFactorResponse = stored(&mut change, FACTOR, &id).await?;
    let mut update = Update::new("oe_carbon_material_factor");
    keep_or_clear(&mut update, "factor_set", sent.set, &mut row.factor_set, "");
    if let Some(value) = sent.set_year {
        row.factor_set_year = value;
        update.put("factor_set_year", value, "");
    }
    keep_id(&mut update, "cost_item_id", sent.cost_item, &mut row.cost_item_id);
    keep_id(&mut update, "epd_id", sent.epd, &mut row.epd_id);
    keep_amount_or_clear(&mut update, "manual_override_factor", sent.manual, &mut row.manual_override_factor)?;
    keep(&mut update, "unit_for_factor", sent.unit, &mut row.unit_for_factor, "");
    keep(&mut update, "region", sent.region, &mut row.region, "");
    keep_or_clear(&mut update, "last_reviewed_at", sent.reviewed, &mut row.last_reviewed_at, "::text::date");
    keep(&mut update, "confidence", sent.confidence, &mut row.confidence, "");
    keep_or_clear(&mut update, "notes", sent.notes, &mut row.notes, "");
    keep_meta(&mut update, sent.metadata, &mut row.metadata);
    answered(change, update, row, &id, |row| &mut row.updated_at).await
}

pub async fn delete_factor(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = factor(&ctx, &mut change).await?;
    remove(&mut change, "DELETE FROM oe_carbon_material_factor WHERE id = $1", &id).await?;
    Ok(done(change, Reply::nothing()))
}

// Inventories.

pub struct NewInventory {
    project: String,
    name: String,
    scope: String,
    as_of: Option<String>,
    status: String,
    notes: Option<String>,
    metadata: Record,
}

impl Input for NewInventory {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("name", stripped(0, 255))?.or("Baseline inventory".into())?,
            scope: fields.get("scope", word(&SCOPES))?.or("cradle_to_gate".into())?,
            as_of: fields.get("as_of_date", date)?.optional(),
            status: fields.get("status", word(&INVENTORY_STATUSES))?.or("draft".into())?,
            notes: fields.get("notes", stripped(0, usize::MAX))?.optional(),
            metadata: fields.get("metadata", stripped_record)?.or(Record::new())?,
        })
    }
}

pub async fn create_inventory(_: Ctx, user: Principal, new: NewInventory, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_carbon_inventory (id, created_at, updated_at, project_id, name, scope, as_of_date, status, \
         totals, notes, created_by, metadata) SELECT $1, t, t, $2, $3, $4, $5::text::date, $6, '{}'::json, $7, $8, \
         $9::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.name)
    .bind(&new.scope)
    .bind(&new.as_of)
    .bind(&new.status)
    .bind(&new.notes)
    .bind(&user.id)
    .bind(dumped(&new.metadata))
    .execute(change.db())
    .await?;
    let row: CarbonInventoryResponse = stored(&mut change, INVENTORY, &id).await?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

pub struct InventoryChange {
    name: Option<String>,
    scope: Option<String>,
    as_of: Option<Option<String>>,
    status: Option<String>,
    notes: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for InventoryChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", text(0, 255))?)?,
            scope: filled(fields.get("scope", word(&SCOPES))?)?,
            as_of: fields.get("as_of_date", date)?.sent(),
            status: filled(fields.get("status", word(&INVENTORY_STATUSES))?)?,
            notes: fields.get("notes", anything)?.sent(),
            metadata: filled(fields.get("metadata", record)?)?,
        })
    }
}

/// The inventory of the path, locked, if the user may open its project and it is not archived.
async fn open_inventory(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    archived: &'static str,
) -> Result<CarbonInventoryResponse, Stop> {
    let id = held(ctx, user, change, "inventory_id", INVENTORY_HELD, "Inventory not found").await?;
    let row: CarbonInventoryResponse = stored(change, INVENTORY, &id).await?;
    if row.status == "archived" {
        return Err(refused(StatusCode::CONFLICT, archived));
    }
    Ok(row)
}

/// Freeze the totals of an inventory as its baseline or its current state.
pub async fn finalize_inventory(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let status = ctx.query("status_value").unwrap_or("baseline");
    if !["baseline", "current"].contains(&status) {
        return Err(Stop::Forward("Python words the refused query"));
    }
    let row = open_inventory(&ctx, &user, &mut change, "Cannot finalize an archived inventory").await?;
    let sums: Sums = sqlx::query_as(TOTALS).bind(&row.id.0).fetch_one(change.db()).await.map_err(failed)?;
    if sums.odd {
        return Err(Stop::Forward("a stage in a spelling Python reads"));
    }
    let totals = serde_json::to_value(totals_body(&row.id.0, &sums))
        .map_err(|_| Stop::Forward("totals that do not write out"))?;
    sqlx::query(
        "UPDATE oe_carbon_inventory SET status = $2, totals = $3::text::json, updated_at = clock_timestamp() \
         WHERE id = $1",
    )
    .bind(&row.id.0)
    .bind(status)
    .bind(json::dumps(&totals))
    .execute(change.db())
    .await?;
    let events = Events::Send(vec![Event {
        name: "carbon.inventory.finalized",
        source_module: "carbon",
        object: format!("carbon_inventory:{}", row.id.0),
        data: serde_json::json!({
            "project_id": row.project_id.0, "inventory_id": row.id.0, "status": status, "totals": totals,
        }),
    }]);
    let row: CarbonInventoryResponse = stored(&mut change, INVENTORY, &row.id.0).await?;
    Ok(change.done(Reply::json(&row)?.ordered_as(&totals)?, History::Silent("carbon keeps no history"), events))
}

pub async fn update_inventory(
    ctx: Ctx,
    user: Principal,
    sent: InventoryChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let mut row = open_inventory(&ctx, &user, &mut change, "Cannot update an archived inventory").await?;
    let id = row.id.0.clone();
    let mut update = Update::new("oe_carbon_inventory");
    keep(&mut update, "name", sent.name, &mut row.name, "");
    keep(&mut update, "scope", sent.scope, &mut row.scope, "");
    keep_or_clear(&mut update, "as_of_date", sent.as_of, &mut row.as_of_date, "::text::date");
    keep(&mut update, "status", sent.status, &mut row.status, "");
    keep_or_clear(&mut update, "notes", sent.notes, &mut row.notes, "");
    keep_meta(&mut update, sent.metadata, &mut row.metadata);
    answered(change, update, row, &id, |row| &mut row.updated_at).await
}

pub async fn delete_inventory(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    const KEPT: &str = "Cannot delete an archived inventory: it is the record behind the targets and reports that \
                        used it, so it is kept.";
    let row = open_inventory(&ctx, &user, &mut change, KEPT).await?;
    // The entries go with it and reports lose their link, both by the keys of the tables.
    remove(&mut change, "DELETE FROM oe_carbon_inventory WHERE id = $1", &row.id.0).await?;
    Ok(done(change, Reply::nothing()))
}

// Targets.

pub struct NewTarget {
    project: String,
    name: String,
    kind: String,
    baseline: Num,
    target: Num,
    baseline_year: i32,
    target_year: i32,
    scope_set: Vec<String>,
    status: String,
    notes: Option<String>,
    metadata: Record,
}

impl Input for NewTarget {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("name", stripped(0, 255))?.or(String::new())?,
            kind: fields.get("target_type", word(&TARGET_TYPES))?.or("absolute".into())?,
            baseline: fields.get("baseline_value", number)?.or(Num::ZERO)?,
            target: fields.get("target_value", number)?.or(Num::ZERO)?,
            baseline_year: fields.get("baseline_year", year)?.or(2020)?,
            target_year: fields.get("target_year", year)?.or(2030)?,
            scope_set: fields.get("scope_set", list(0, 1000, stripped(0, usize::MAX)))?.or(Vec::new())?,
            status: fields.get("status", word(&TARGET_STATUSES))?.or("active".into())?,
            notes: fields.get("notes", stripped(0, usize::MAX))?.optional(),
            metadata: fields.get("metadata", stripped_record)?.or(Record::new())?,
        })
    }
}

fn texts(items: &[String]) -> String {
    json::dumps(&Value::Array(items.iter().cloned().map(Value::String).collect()))
}

pub async fn create_target(_: Ctx, user: Principal, new: NewTarget, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_carbon_target (id, created_at, updated_at, project_id, name, target_type, baseline_value, \
         target_value, baseline_year, target_year, scope_set, status, notes, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6::text::numeric, $7, $8, $9::text::json, $10, $11, $12, \
         $13::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.name)
    .bind(&new.kind)
    .bind(new.baseline.to_string())
    .bind(new.target.to_string())
    .bind(new.baseline_year)
    .bind(new.target_year)
    .bind(texts(&new.scope_set))
    .bind(&new.status)
    .bind(&new.notes)
    .bind(&user.id)
    .bind(dumped(&new.metadata))
    .execute(change.db())
    .await?;
    let mut row: CarbonTargetResponse = stored(&mut change, TARGET_ROW, &id).await?;
    row.baseline_value = amounted(new.baseline)?;
    row.target_value = amounted(new.target)?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

pub struct TargetChange {
    name: Option<String>,
    kind: Option<String>,
    baseline: Option<Num>,
    target: Option<Num>,
    baseline_year: Option<i32>,
    target_year: Option<i32>,
    scope_set: Option<Vec<String>>,
    status: Option<String>,
    notes: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for TargetChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", text(0, 255))?)?,
            kind: filled(fields.get("target_type", word(&TARGET_TYPES))?)?,
            baseline: filled(fields.get("baseline_value", number)?)?,
            target: filled(fields.get("target_value", number)?)?,
            baseline_year: filled(fields.get("baseline_year", year)?)?,
            target_year: filled(fields.get("target_year", year)?)?,
            scope_set: filled(fields.get("scope_set", list(0, 1000, anything))?)?,
            status: filled(fields.get("status", word(&TARGET_STATUSES))?)?,
            notes: fields.get("notes", anything)?.sent(),
            metadata: filled(fields.get("metadata", record)?)?,
        })
    }
}

pub async fn update_target(ctx: Ctx, user: Principal, sent: TargetChange, mut change: Change) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "target_id", TARGET_HELD, "Target not found").await?;
    let mut row: CarbonTargetResponse = stored(&mut change, TARGET_ROW, &id).await?;
    let mut update = Update::new("oe_carbon_target");
    keep(&mut update, "name", sent.name, &mut row.name, "");
    keep(&mut update, "target_type", sent.kind, &mut row.target_type, "");
    keep_amount(&mut update, "baseline_value", sent.baseline, &mut row.baseline_value)?;
    keep_amount(&mut update, "target_value", sent.target, &mut row.target_value)?;
    keep_whole(&mut update, "baseline_year", sent.baseline_year, &mut row.baseline_year);
    keep_whole(&mut update, "target_year", sent.target_year, &mut row.target_year);
    if let Some(value) = sent.scope_set {
        update.put("scope_set", texts(&value), "::text::json");
        row.scope_set = Stored(value);
    }
    keep(&mut update, "status", sent.status, &mut row.status, "");
    keep_or_clear(&mut update, "notes", sent.notes, &mut row.notes, "");
    keep_meta(&mut update, sent.metadata, &mut row.metadata);
    // Python means to publish a change of status here, but compares the record with itself.
    answered(change, update, row, &id, |row| &mut row.updated_at).await
}

pub async fn delete_target(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "target_id", TARGET_HELD, "Target not found").await?;
    remove(&mut change, "DELETE FROM oe_carbon_target WHERE id = $1", &id).await?;
    Ok(done(change, Reply::nothing()))
}

// Sustainability reports.

pub struct NewReport {
    project: String,
    inventory: Option<String>,
    start: String,
    end: String,
    framework: String,
    totals: Record,
    narrative: Option<String>,
    metadata: Record,
}

impl Input for NewReport {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            inventory: fields.get("inventory_id", id)?.optional(),
            start: fields.get("period_start", date)?.required()?,
            end: fields.get("period_end", date)?.required()?,
            framework: fields.get("framework", word(&FRAMEWORKS))?.or("ghg_protocol".into())?,
            totals: fields.get("totals", record)?.or(Record::new())?,
            narrative: fields.get("narrative", anything)?.optional(),
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        })
    }
}

pub async fn create_report(_: Ctx, user: Principal, new: NewReport, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_carbon_report (id, created_at, updated_at, project_id, inventory_id, period_start, \
         period_end, framework, totals, narrative, generated_at, generated_by, metadata) \
         SELECT $1, t, t, $2, $3, $4::text::date, $5::text::date, $6, $7::text::json, $8, \
         (t AT TIME ZONE 'UTC')::date, $9, $10::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.inventory)
    .bind(&new.start)
    .bind(&new.end)
    .bind(&new.framework)
    .bind(dumped(&new.totals))
    .bind(&new.narrative)
    .bind(&user.id)
    .bind(dumped(&new.metadata))
    .execute(change.db())
    .await?;
    let row: SustainabilityReportResponse = stored(&mut change, REPORT_ROW, &id).await?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.ordered_as(&new.totals)?.created();
    Ok(done(change, reply))
}

pub struct ReportChange {
    inventory: Option<Option<String>>,
    start: Option<String>,
    end: Option<String>,
    framework: Option<String>,
    totals: Option<Record>,
    narrative: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for ReportChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            inventory: fields.get("inventory_id", id)?.sent(),
            start: filled(fields.get("period_start", date)?)?,
            end: filled(fields.get("period_end", date)?)?,
            framework: filled(fields.get("framework", word(&FRAMEWORKS))?)?,
            totals: filled(fields.get("totals", record)?)?,
            narrative: fields.get("narrative", anything)?.sent(),
            metadata: filled(fields.get("metadata", record)?)?,
        })
    }
}

pub async fn update_report(ctx: Ctx, user: Principal, sent: ReportChange, mut change: Change) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "report_id", REPORT_HELD, "Report not found").await?;
    let mut row: SustainabilityReportResponse = stored(&mut change, REPORT_ROW, &id).await?;
    let mut update = Update::new("oe_carbon_report");
    keep_id(&mut update, "inventory_id", sent.inventory, &mut row.inventory_id);
    keep(&mut update, "period_start", sent.start, &mut row.period_start, "::text::date");
    keep(&mut update, "period_end", sent.end, &mut row.period_end, "::text::date");
    keep(&mut update, "framework", sent.framework, &mut row.framework, "");
    if let Some(value) = sent.totals {
        update.put("totals", dumped(&value), "::text::json");
        row.totals = Stored(value);
    }
    keep_or_clear(&mut update, "narrative", sent.narrative, &mut row.narrative, "");
    keep_meta(&mut update, sent.metadata, &mut row.metadata);
    answered(change, update, row, &id, |row| &mut row.updated_at).await
}

pub async fn delete_report(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "report_id", REPORT_HELD, "Report not found").await?;
    remove(&mut change, "DELETE FROM oe_carbon_report WHERE id = $1", &id).await?;
    Ok(done(change, Reply::nothing()))
}

// The entries of an inventory. Python removes them from an archived one too.

async fn delete_entry(
    ctx: Ctx,
    user: Principal,
    mut change: Change,
    lock: &'static str,
    missing: &'static str,
    sql: &'static str,
) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "entry_id", lock, missing).await?;
    remove(&mut change, sql, &id).await?;
    Ok(done(change, Reply::nothing()))
}

pub async fn delete_embodied(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let sql = "DELETE FROM oe_carbon_embodied_entry WHERE id = $1";
    delete_entry(ctx, user, change, EMBODIED_HELD, "Embodied entry not found", sql).await
}

pub async fn delete_scope1(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let sql = "DELETE FROM oe_carbon_scope1_entry WHERE id = $1";
    delete_entry(ctx, user, change, SCOPE1_HELD, "Scope-1 entry not found", sql).await
}

pub async fn delete_operational_carbon(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let sql = "DELETE FROM oe_carbon_operational_entry WHERE id = $1";
    delete_entry(ctx, user, change, OPERATIONAL_HELD, "Operational-carbon entry not found", sql).await
}

pub async fn delete_life_cycle_cost(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let sql = "DELETE FROM oe_carbon_lcc_entry WHERE id = $1";
    delete_entry(ctx, user, change, LIFE_CYCLE_HELD, "Life-cycle cost entry not found", sql).await
}

// The company's own activities: a person sees theirs, an administrator all.

pub async fn delete_activity(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("activity_id")?.to_owned();
    let found: Option<i32> = sqlx::query_scalar(
        "SELECT 1 FROM oe_carbon_company_activity WHERE id = $1 AND ($2 OR created_by = $3) FOR UPDATE",
    )
    .bind(&id)
    .bind(user.is_admin())
    .bind(&user.id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    found.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Activity not found"))?;
    remove(&mut change, "DELETE FROM oe_carbon_company_activity WHERE id = $1", &id).await?;
    Ok(done(change, Reply::empty()))
}
