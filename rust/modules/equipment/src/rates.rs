//! Plant rate catalogues: saved import layouts, new tables and the demo ones.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Refusal, Reply, State, Stop, Update, Written,
    body::{amount, flag, one_of, stripped},
    json::dumps,
    new_id,
    num::Num,
    stored::{Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::write::{done, iso};

pub(crate) fn routes(module: Module) -> Module {
    let make = Access::Permission("equipment.create");
    let keep = Access::Permission("equipment.update");
    let named =
        Access::NoProject { permission: Some("equipment.update"), reason: "a saved layout belongs to no project" };
    let catalogues = "/api/v1/equipment/rate-catalogues/";
    let profiles = "/api/v1/equipment/rate-catalogues/profiles/";
    let profile = "/api/v1/equipment/rate-catalogues/profiles/{name}";
    let demo = "/api/v1/equipment/rate-catalogues/demo/";
    module
        .write_body("save_profile", Method::POST, profiles, keep, State::On, save_profile)
        .write("delete_profile", Method::DELETE, profile, named, State::On, delete_profile)
        .write_body("create_catalogue", Method::POST, catalogues, make, State::On, create_catalogue)
        .write("load_demo", Method::POST, demo, make, State::On, load_demo)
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
    sqlx::query("DELETE FROM oe_equipment_rate_profile WHERE name = $1").bind(&name).execute(change.db()).await?;
    done(change, Reply::nothing())
}

/// One version of a rate table, as the API shows it.
#[derive(Serialize, sqlx::FromRow)]
struct Catalogue {
    id: String,
    family_id: String,
    name: String,
    source_label: String,
    licence_note: String,
    currency: String,
    valid_from: String,
    interest_convention: String,
    is_synthetic: bool,
    working_days_per_month: Option<String>,
    standby_factor: Option<String>,
    breakdown_factor: Option<String>,
    tolerance_pct: Option<String>,
    superseded: bool,
    superseded_on: Option<String>,
    machines: i64,
    used_by_assets: i64,
    created_at: String,
    updated_at: String,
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

const CONVENTIONS: [&str; 2] = ["average_value", "average_annual_investment"];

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
