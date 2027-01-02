//! Plant rate catalogues: saved import layouts, new tables and the demo ones.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Refusal, Reply, State, Stop, Update, Written,
    body::{amount, flag, id, one_of, stripped},
    json::dumps,
    new_id,
    num::Num,
    stored::{Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::write::{done, iso, locked, missing};

pub(crate) fn routes(module: Module) -> Module {
    let make = Access::Permission("equipment.create");
    let keep = Access::Permission("equipment.update");
    let named =
        Access::NoProject { permission: Some("equipment.update"), reason: "a saved layout belongs to no project" };
    let catalogues = "/api/v1/equipment/rate-catalogues/";
    let profiles = "/api/v1/equipment/rate-catalogues/profiles/";
    let profile = "/api/v1/equipment/rate-catalogues/profiles/{name}";
    let demo = "/api/v1/equipment/rate-catalogues/demo/";
    let one = "/api/v1/equipment/rate-catalogues/{catalogue_id}/";
    let item = "/api/v1/equipment/rate-catalogues/items/{item_id}";
    let preview = "/api/v1/equipment/rate-catalogues/charge-preview/";
    let read = Access::Permission("equipment.read");
    let of_table =
        || Access::NoProject { permission: Some("equipment.update"), reason: "a rate table belongs to no project" };
    module
        .write_body("save_profile", Method::POST, profiles, keep, State::On, save_profile)
        .write("delete_profile", Method::DELETE, profile, named, State::On, delete_profile)
        .write_body("create_catalogue", Method::POST, catalogues, make, State::On, create_catalogue)
        .write("load_demo", Method::POST, demo, make, State::On, load_demo)
        .write_body("update_catalogue", Method::PATCH, one, of_table(), State::On, update_catalogue)
        .write("delete_catalogue", Method::DELETE, one, of_table(), State::On, delete_catalogue)
        .write("delete_item", Method::DELETE, item, of_table(), State::On, delete_item)
        .write_body("charge_preview", Method::POST, preview, read, State::On, charge_preview)
}

/// A text the schema strips to itself.
fn kept(value: &Value) -> Option<String> {
    value.as_str().filter(|text| text.trim() == *text && py_strip(text) == *text).map(str::to_owned)
}

fn mapping(value: &Value) -> Option<Map<String, Value>> {
    let map = value.as_object()?;
    let sure = map.iter().all(|(key, value)| py_strip(key) == key && key.trim() == key && kept(value).is_some());
    sure.then(|| map.clone())
}

fn percents(value: &Value) -> Option<Vec<String>> {
    value.as_array()?.iter().map(kept).collect()
}

pub struct Profile {
    name: String,
    layout: String,
    mapping: Map<String, Value>,
    comma: bool,
    percents: Vec<String>,
}

impl Input for Profile {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 200))?.required()?,
            layout: fields.get("layout_key", stripped(0, 50))?.or("own".to_owned())?,
            mapping: fields.get("mapping", mapping)?.or(Map::new())?,
            comma: fields.get("decimal_comma", flag)?.or(false)?,
            percents: fields.get("percent_fields", percents)?.or(vec!["interest".into(), "repair".into()])?,
        })
    }
}

#[derive(sqlx::FromRow)]
struct Saved {
    id: String,
    layout_key: String,
    mapping: Stored<Map<String, Value>>,
    decimal_comma: bool,
    percent_fields: Stored<Vec<String>>,
}

async fn save_profile(_: Ctx, _: Principal, new: Profile, mut change: Change) -> Result<Written, Stop> {
    let saved: Option<Saved> = sqlx::query_as(
        "SELECT id, layout_key, mapping::text AS mapping, decimal_comma, percent_fields::text AS percent_fields \
         FROM oe_equipment_rate_profile WHERE name = $1 FOR UPDATE",
    )
    .bind(&new.name)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let mapping = Value::Object(new.mapping.clone());
    let id = if let Some(saved) = saved {
        // Python writes the columns that differ, and nothing when none does.
        let mut update = Update::new("oe_equipment_rate_profile");
        if saved.layout_key != new.layout {
            update.put("layout_key", new.layout.clone(), "");
        }
        if Value::Object(saved.mapping.0) != mapping {
            update.put("mapping", dumps(&mapping), "::text::json");
        }
        if saved.decimal_comma != new.comma {
            update.put("decimal_comma", new.comma, "");
        }
        if saved.percent_fields.0 != new.percents {
            update.put("percent_fields", dumps(&json!(new.percents)), "::text::json");
        }
        update.run(&saved.id, change.db()).await?;
        saved.id
    } else {
        let id = new_id();
        sqlx::query(
            "INSERT INTO oe_equipment_rate_profile (id, created_at, updated_at, name, layout_key, mapping, \
             decimal_comma, percent_fields) \
             SELECT $1, t, t, $2, $3, $4::text::json, $5, $6::text::json FROM clock_timestamp() t",
        )
        .bind(&id)
        .bind(&new.name)
        .bind(&new.layout)
        .bind(dumps(&mapping))
        .bind(new.comma)
        .bind(dumps(&json!(new.percents)))
        .execute(change.db())
        .await?;
        id
    };
    let reply = Reply::json(&json!({
        "name": new.name,
        "layout_key": new.layout,
        "mapping": mapping,
        "decimal_comma": new.comma,
        "percent_fields": new.percents,
        "id": id,
    }))?;
    done(change, reply.created())
}

async fn delete_profile(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let name = ctx.word("name")?;
    sqlx::query("DELETE FROM oe_equipment_rate_profile WHERE name = $1").bind(name).execute(change.db()).await?;
    done(change, Reply::nothing())
}

/// One version of a rate table, as the API shows it.
#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Catalogue {
    pub(crate) id: String,
    pub(crate) family_id: String,
    pub(crate) name: String,
    pub(crate) source_label: String,
    pub(crate) licence_note: String,
    pub(crate) currency: String,
    pub(crate) valid_from: String,
    pub(crate) interest_convention: String,
    pub(crate) is_synthetic: bool,
    pub(crate) working_days_per_month: Option<String>,
    pub(crate) standby_factor: Option<String>,
    pub(crate) breakdown_factor: Option<String>,
    pub(crate) tolerance_pct: Option<String>,
    pub(crate) superseded: bool,
    pub(crate) superseded_on: Option<String>,
    pub(crate) machines: i64,
    pub(crate) used_by_assets: i64,
    pub(crate) created_at: String,
    pub(crate) updated_at: String,
}

const CATALOGUE: &str = concat!(
    "SELECT c.id, c.family_id, c.name, c.source_label, c.licence_note, c.currency, c.valid_from, ",
    "c.interest_convention, c.is_synthetic, c.working_days_per_month::text AS working_days_per_month, ",
    "c.standby_factor::text AS standby_factor, c.breakdown_factor::text AS breakdown_factor, ",
    "c.tolerance_pct::text AS tolerance_pct, ",
    "n.valid_from IS NOT NULL AS superseded, n.valid_from AS superseded_on, ",
    "(SELECT count(*) FROM oe_equipment_rate_item i WHERE i.catalogue_id = c.id) AS machines, ",
    "(SELECT count(*) FROM oe_equipment_equipment e JOIN oe_equipment_rate_item i ON i.id = e.rate_item_id ",
    "WHERE i.catalogue_id = c.id) AS used_by_assets, ",
    oe_core::moment!("c.created_at"),
    " AS created_at, ",
    oe_core::moment!("c.updated_at"),
    " AS updated_at FROM oe_equipment_rate_catalogue c ",
    "CROSS JOIN LATERAL (SELECT min(o.valid_from) AS valid_from FROM oe_equipment_rate_catalogue o ",
    "WHERE o.family_id = c.family_id AND o.valid_from > c.valid_from) n WHERE c.id = $1"
);

pub struct NewCatalogue {
    name: String,
    source_label: String,
    licence_note: String,
    currency: String,
    valid_from: String,
    convention: String,
    working_days: Option<Num>,
    standby: Option<Num>,
    breakdown: Option<Num>,
    tolerance: Option<Num>,
    synthetic: bool,
}

pub(crate) const CONVENTIONS: [&str; 2] = ["average_value", "average_annual_investment"];

fn from_zero(value: &Value) -> Option<Num> {
    amount(value).filter(|amount| !amount.is_negative())
}

/// `gt=0, le=31`
fn days_of_a_month(value: &Value) -> Option<Num> {
    from_zero(value).filter(|days| !days.is_zero() && days.compare(Num::new(31, 0)).is_ok_and(|order| order.is_le()))
}

impl Input for NewCatalogue {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 200))?.required()?,
            source_label: fields.get("source_label", stripped(0, 200))?.or(String::new())?,
            licence_note: fields.get("licence_note", stripped(0, 4000))?.or(String::new())?,
            currency: fields.get("currency", stripped(0, 3))?.or(String::new())?,
            valid_from: fields.get("valid_from", iso)?.required()?,
            convention: fields.get("interest_convention", one_of(&CONVENTIONS))?.or("average_value".to_owned())?,
            working_days: fields.get("working_days_per_month", days_of_a_month)?.optional(),
            standby: fields.get("standby_factor", from_zero)?.optional(),
            breakdown: fields.get("breakdown_factor", from_zero)?.optional(),
            tolerance: fields.get("tolerance_pct", from_zero)?.optional(),
            synthetic: fields.get("is_synthetic", flag)?.or(false)?,
        })
    }
}

/// The new row and the answer, which shows the numbers as they were given, not as they are kept.
async fn add(change: &mut Change, new: NewCatalogue, machines: i64) -> Result<Catalogue, Stop> {
    let shown = |number: Option<Num>| number.map(|number| number.to_string());
    let now = change.now().await?;
    let row = Catalogue {
        id: new_id(),
        family_id: new_id(),
        name: new.name,
        source_label: new.source_label,
        licence_note: new.licence_note,
        currency: new.currency,
        valid_from: new.valid_from,
        interest_convention: new.convention,
        is_synthetic: new.synthetic,
        working_days_per_month: shown(new.working_days),
        standby_factor: shown(new.standby),
        breakdown_factor: shown(new.breakdown),
        tolerance_pct: shown(new.tolerance),
        superseded: false,
        superseded_on: None,
        machines,
        used_by_assets: 0,
        created_at: now.clone(),
        updated_at: now,
    };
    sqlx::query(
        "INSERT INTO oe_equipment_rate_catalogue (id, created_at, updated_at, family_id, name, source_label, \
         licence_note, currency, valid_from, interest_convention, is_synthetic, working_days_per_month, \
         standby_factor, breakdown_factor, tolerance_pct) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8, $9, $10, \
         $11::text::numeric, $12::text::numeric, $13::text::numeric, $14::text::numeric)",
    )
    .bind(&row.id)
    .bind(&row.created_at)
    .bind(&row.family_id)
    .bind(&row.name)
    .bind(&row.source_label)
    .bind(&row.licence_note)
    .bind(&row.currency)
    .bind(&row.valid_from)
    .bind(&row.interest_convention)
    .bind(row.is_synthetic)
    .bind(&row.working_days_per_month)
    .bind(&row.standby_factor)
    .bind(&row.breakdown_factor)
    .bind(&row.tolerance_pct)
    .execute(change.db())
    .await?;
    Ok(row)
}

async fn create_catalogue(_: Ctx, _: Principal, new: NewCatalogue, mut change: Change) -> Result<Written, Stop> {
    let row = add(&mut change, new, 0).await?;
    let reply = Reply::json(&row)?;
    done(change, reply.created())
}

/// Code, name, category, size, value, residual, life, months, interest, repair, hours.
type Demo = [&'static str; 11];

const EUR: [Demo; 5] = [
    ["D-EX20", "Demo excavator 20 t", "Earthwork", "20 t", "180000", "18000", "6", "10", "0.06", "0.60", "170"],
    ["D-LD", "Demo wheel loader", "Earthwork", "12 t", "150000", "15000", "6", "10", "0.06", "0.55", "170"],
    ["D-TC", "Demo tower crane", "Lifting", "8 t", "320000", "40000", "10", "11", "0.06", "0.70", "180"],
    ["D-DU6", "Demo dumper 6 t", "Transport", "6 t", "42000", "4000", "6", "10", "0.06", "0.50", "160"],
    ["D-CP", "Demo compactor", "Compaction", "9 t", "60000", "6000", "8", "9", "0.06", "0.45", "150"],
];

const USD: [Demo; 5] = [
    ["D-WL", "Demo wheel loader", "Earthwork", "3 m3", "250000", "50000", "5", "12", "0.08", "0.50", "150"],
    ["D-EX20", "Demo excavator 20 t", "Earthwork", "20 t", "190000", "20000", "6", "10", "0.08", "0.60", "170"],
    ["D-TC", "Demo tower crane", "Lifting", "8 t", "340000", "45000", "10", "11", "0.08", "0.70", "180"],
    ["D-DU6", "Demo dumper 6 t", "Transport", "6 t", "45000", "4500", "6", "10", "0.08", "0.50", "160"],
    ["D-CP", "Demo compactor", "Compaction", "9 t", "64000", "6400", "8", "9", "0.08", "0.45", "150"],
];

async fn load_demo(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let currency = ctx.query("currency").unwrap_or("EUR");
    if !currency.is_ascii() {
        return Err(Stop::Forward("a currency Python may read otherwise"));
    }
    let currency = currency.to_ascii_uppercase();
    let (convention, rows) = match currency.as_str() {
        "EUR" => ("average_value", EUR),
        "USD" => ("average_annual_investment", USD),
        _ => {
            let detail = "Demo machines exist for EUR, USD";
            return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
        }
    };
    let name = format!("Demo fleet rates ({currency})");
    let there: Vec<String> =
        sqlx::query_scalar("SELECT id FROM oe_equipment_rate_catalogue WHERE name = $1 AND is_synthetic LIMIT 2")
            .bind(&name)
            .fetch_all(change.db())
            .await?;
    let row = match there.as_slice() {
        [] => demo(&mut change, name, currency, convention, rows).await?,
        [id] => sqlx::query_as(CATALOGUE).bind(id).fetch_one(change.db()).await.map_err(failed)?,
        _ => return Err(Stop::Forward("two demo tables of one currency")),
    };
    let reply = Reply::json(&row)?;
    done(change, reply.created())
}

async fn demo(
    change: &mut Change,
    name: String,
    currency: String,
    convention: &str,
    rows: [Demo; 5],
) -> Result<Catalogue, Stop> {
    let new = NewCatalogue {
        name,
        source_label: "Synthetic demo values".into(),
        licence_note: "Invented numbers for the demo. Replace with your own table before pricing real work.".into(),
        currency,
        valid_from: "2026-01-01".into(),
        convention: convention.into(),
        working_days: Some(Num::new(20, 0)),
        standby: Some(Num::new(5, 1)),
        breakdown: Some(Num::ZERO),
        tolerance: Some(Num::new(10, 0)),
        synthetic: true,
    };
    let catalogue = add(change, new, 5).await?;
    for item in rows {
        let mut query = sqlx::query(
            "INSERT INTO oe_equipment_rate_item (id, created_at, updated_at, catalogue_id, code, name, category, \
             size_key, value, residual, life_years, months_per_year, interest, repair, hours_per_month) \
             SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::numeric, $8::text::numeric, $9::text::numeric, \
             $10::text::numeric, $11::text::numeric, $12::text::numeric, $13::text::numeric \
             FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(&catalogue.id);
        for value in item {
            query = query.bind(value);
        }
        query.execute(change.db()).await?;
    }
    Ok(catalogue)
}

pub(crate) const NO_TABLE: &str = "Rate catalogue not found";
pub(crate) const TABLE_LOCK: &str = "SELECT id FROM oe_equipment_rate_catalogue WHERE id = $1 FOR UPDATE";

/// A version with a newer one in its family is read-only.
pub(crate) fn superseded() -> Stop {
    Refusal::new(StatusCode::CONFLICT, "A superseded catalogue version is read-only").into()
}

pub(crate) async fn table(change: &mut Change, id: &str) -> Result<Catalogue, Stop> {
    sqlx::query_as(CATALOGUE).bind(id).fetch_one(change.db()).await.map_err(failed)
}

pub struct CatalogueSets {
    texts: [(&'static str, Option<String>); 5],
    numbers: [(&'static str, Option<Option<Num>>); 4],
}

impl Input for CatalogueSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let text = |name: &'static str, least, most| -> Result<(&'static str, Option<String>), Stop> {
            match fields.get(name, stripped(least, most))?.sent() {
                Some(None) => Err(Stop::Forward("a null for a column that takes none")),
                value => Ok((name, value.flatten())),
            }
        };
        let convention = match fields.get("interest_convention", one_of(&CONVENTIONS))?.sent() {
            Some(None) => return Err(Stop::Forward("a null for a column that takes none")),
            value => ("interest_convention", value.flatten()),
        };
        Ok(Self {
            texts: [
                text("name", 1, 200)?,
                text("source_label", 0, 200)?,
                text("licence_note", 0, 4000)?,
                text("currency", 0, 3)?,
                convention,
            ],
            numbers: [
                ("working_days_per_month", fields.get("working_days_per_month", days_of_a_month)?.sent()),
                ("standby_factor", fields.get("standby_factor", from_zero)?.sent()),
                ("breakdown_factor", fields.get("breakdown_factor", from_zero)?.sent()),
                ("tolerance_pct", fields.get("tolerance_pct", from_zero)?.sent()),
            ],
        })
    }
}

/// Python writes the columns whose value differs, and answers with what was sent.
async fn update_catalogue(ctx: Ctx, _: Principal, new: CatalogueSets, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&mut change, TABLE_LOCK, ctx.id("catalogue_id")?, NO_TABLE).await?;
    let mut row = table(&mut change, &id).await?;
    if row.superseded {
        return Err(superseded());
    }
    let mut update = Update::new("oe_equipment_rate_catalogue");
    for (column, value) in new.texts {
        let Some(value) = value else { continue };
        let old = match column {
            "name" => &row.name,
            "source_label" => &row.source_label,
            "licence_note" => &row.licence_note,
            "currency" => &row.currency,
            _ => &row.interest_convention,
        };
        if *old != value {
            update.put(column, value, "");
        }
    }
    for (column, value) in new.numbers {
        let Some(value) = value else { continue };
        let old = match column {
            "working_days_per_month" => &row.working_days_per_month,
            "standby_factor" => &row.standby_factor,
            "breakdown_factor" => &row.breakdown_factor,
            _ => &row.tolerance_pct,
        };
        let same = match (stored(old.as_deref())?, value) {
            (Some(before), Some(after)) => before.compare(after)?.is_eq(),
            (before, after) => before.is_none() && after.is_none(),
        };
        let value = value.map(|number| number.to_string());
        if !same {
            update.put(column, value, "::text::numeric");
        }
    }
    // Read again: the database gives a number the scale of its column.
    if update.run(&id, change.db()).await?.is_some() {
        row = table(&mut change, &id).await?;
    }
    let reply = Reply::json(&row)?;
    done(change, reply)
}

async fn delete_catalogue(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&mut change, TABLE_LOCK, ctx.id("catalogue_id")?, NO_TABLE).await?;
    if table(&mut change, &id).await?.used_by_assets > 0 {
        let detail = "Assets still use machines of this catalogue";
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    sqlx::query("DELETE FROM oe_equipment_rate_item WHERE catalogue_id = $1").bind(&id).execute(change.db()).await?;
    sqlx::query("DELETE FROM oe_equipment_rate_catalogue WHERE id = $1").bind(&id).execute(change.db()).await?;
    done(change, Reply::nothing())
}

async fn delete_item(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT id, catalogue_id FROM oe_equipment_rate_item WHERE id = $1 FOR UPDATE")
            .bind(ctx.id("item_id")?)
            .fetch_optional(change.db())
            .await?;
    let (id, catalogue) = found.ok_or_else(|| missing("Machine not found"))?;
    if table(&mut change, &catalogue).await?.superseded {
        return Err(superseded());
    }
    sqlx::query("DELETE FROM oe_equipment_rate_item WHERE id = $1").bind(&id).execute(change.db()).await?;
    done(change, Reply::nothing())
}

fn stored(text: Option<&str>) -> Result<Option<Num>, Stop> {
    text.map_or(Ok(None), Num::read)
}

pub struct Hours {
    equipment: String,
    operational: Num,
    standby: Num,
    breakdown: Num,
}

impl Input for Hours {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            equipment: fields.get("equipment_id", id)?.required()?,
            operational: fields.get("operational_hours", from_zero)?.or(Num::ZERO)?,
            standby: fields.get("standby_hours", from_zero)?.or(Num::ZERO)?,
            breakdown: fields.get("breakdown_hours", from_zero)?.or(Num::ZERO)?,
        })
    }
}

/// What a machine of a rate table is charged by.
#[derive(sqlx::FromRow)]
struct Priced {
    value: String,
    residual: String,
    life_years: String,
    months_per_year: String,
    interest: String,
    repair: String,
    hours_per_month: Option<String>,
    override_monthly_rate: Option<String>,
    operating_cost_per_hour: Option<String>,
    interest_convention: String,
    currency: String,
    standby_factor: Option<String>,
    breakdown_factor: Option<String>,
}

const PRICED: &str = "\
    SELECT i.value::text AS value, i.residual::text AS residual, i.life_years::text AS life_years, \
           i.months_per_year::text AS months_per_year, i.interest::text AS interest, i.repair::text AS repair, \
           i.hours_per_month::text AS hours_per_month, i.override_monthly_rate::text AS override_monthly_rate, \
           i.operating_cost_per_hour::text AS operating_cost_per_hour, c.interest_convention, c.currency, \
           c.standby_factor::text AS standby_factor, c.breakdown_factor::text AS breakdown_factor \
      FROM oe_equipment_rate_item i JOIN oe_equipment_rate_catalogue c ON c.id = i.catalogue_id \
     WHERE i.id = $1";

fn read(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored number that is none"))
}

/// The hourly rate of `breakdown_for`, rounded to cents. `None` where the inputs cannot be used.
fn hourly(item: &Priced) -> Result<Option<Num>, Stop> {
    let hours = stored(item.hours_per_month.as_deref())?.filter(|hours| !hours.is_negative() && !hours.is_zero());
    let Some(hours) = hours else { return Ok(None) };
    if let Some(manual) = stored(item.override_monthly_rate.as_deref())? {
        return Ok(Some(manual.over(hours)?.round(2)?));
    }
    let (value, residual) = (read(&item.value)?, read(&item.residual)?);
    let (life, months) = (read(&item.life_years)?, read(&item.months_per_year)?);
    let (one, two) = (Num::ONE, Num::new(2, 0));
    let usable = !life.is_negative()
        && !life.is_zero()
        && months.compare(one)?.is_ge()
        && months.compare(Num::new(12, 0))?.is_le();
    if !usable {
        return Ok(None);
    }
    let base = match item.interest_convention.as_str() {
        "average_annual_investment" => {
            value.minus(residual)?.times(life.plus(one)?)?.over(two.times(life)?)?.plus(residual)?
        }
        "average_value" => value.plus(residual)?.over(two)?,
        _ => return Ok(None),
    };
    let running = life.times(months)?;
    let depreciation = value.minus(residual)?.over(running)?;
    let interest = base.times(read(&item.interest)?)?.over(months)?;
    let repair = value.times(read(&item.repair)?)?.over(running)?;
    let monthly = depreciation.plus(interest)?.plus(repair)?;
    Ok(Some(monthly.over(hours)?.round(2)?))
}

/// A read, although it is sent as a `POST`.
async fn charge_preview(_: Ctx, _: Principal, new: Hours, mut change: Change) -> Result<Written, Stop> {
    let machine: Option<(String, Option<String>)> =
        sqlx::query_as("SELECT currency, rate_item_id FROM oe_equipment_equipment WHERE id = $1")
            .bind(&new.equipment)
            .fetch_optional(change.db())
            .await?;
    let (mut currency, item) = machine.ok_or_else(|| missing("Equipment not found"))?;
    let item: Option<Priced> = match item {
        Some(id) => sqlx::query_as(PRICED).bind(id).fetch_optional(change.db()).await.map_err(failed)?,
        None => None,
    };
    let mut rate = None;
    let [mut operational, mut standby, mut breakdown, mut operating, mut total] = [Num::ZERO; 5];
    let mut billed = false;
    if let Some(item) = &item {
        if !item.currency.is_empty() {
            currency.clone_from(&item.currency);
        }
        rate = hourly(item)?;
    }
    if let (Some(item), Some(rate)) = (&item, rate) {
        let at = |hours: Num, factor: Option<&str>| -> Result<Num, Stop> {
            match stored(factor)? {
                Some(factor) => hours.times(rate)?.times(factor)?.round(2),
                None => Ok(Num::ZERO),
            }
        };
        operational = new.operational.times(rate)?.round(2)?;
        standby = at(new.standby, item.standby_factor.as_deref())?;
        breakdown = at(new.breakdown, item.breakdown_factor.as_deref())?;
        if let Some(cost) = stored(item.operating_cost_per_hour.as_deref())? {
            operating = new.operational.times(cost)?.round(2)?;
        }
        total = operational.plus(standby)?.plus(breakdown)?.plus(operating)?;
        billed = item.standby_factor.is_some() || item.breakdown_factor.is_some();
    }
    let reply = Reply::json(&json!({
        "currency": currency,
        "hourly_rate": rate,
        "operational": operational,
        "standby": standby,
        "breakdown": breakdown,
        "operating_cost": operating,
        "total": total,
        "standby_billed": billed,
    }))?;
    done(change, reply)
}
