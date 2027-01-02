//! Booking, changing and confirming the entries of an inventory, and the company's own activities.

use super::*;
use oe_core::{ask, body::amount};

use crate::{
    generated::{
        EmbodiedCarbonEntryResponse, LifeCycleCostEntryResponse, OperationalCarbonEntryResponse, Scope1EntryResponse,
        Scope2EntryResponse, Scope3EntryResponse, embodied_carbon_entry_response, life_cycle_cost_entry_response,
        operational_carbon_entry_response, scope1_entry_response, scope2_entry_response, scope3_entry_response,
    },
    records::{ActivityOut, activity_out},
    units::converted,
};

const EMBODIED_ROW: &str =
    concat!("SELECT ", embodied_carbon_entry_response!(), "FROM oe_carbon_embodied_entry t WHERE t.id = $1");
const SCOPE1_ROW: &str = concat!("SELECT ", scope1_entry_response!(), "FROM oe_carbon_scope1_entry t WHERE t.id = $1");
const SCOPE2_ROW: &str = concat!("SELECT ", scope2_entry_response!(), "FROM oe_carbon_scope2_entry t WHERE t.id = $1");
const SCOPE3_ROW: &str = concat!("SELECT ", scope3_entry_response!(), "FROM oe_carbon_scope3_entry t WHERE t.id = $1");
const OPERATIONAL_ROW: &str =
    concat!("SELECT ", operational_carbon_entry_response!(), "FROM oe_carbon_operational_entry t WHERE t.id = $1");
const LIFE_CYCLE_ROW: &str =
    concat!("SELECT ", life_cycle_cost_entry_response!(), "FROM oe_carbon_lcc_entry t WHERE t.id = $1");
const ACTIVITY_ROW: &str = concat!("SELECT ", activity_out!(), "FROM oe_carbon_company_activity t WHERE t.id = $1");

const SCOPE2_HELD: &str = "SELECT i.project_id FROM oe_carbon_scope2_entry e \
     JOIN oe_carbon_inventory i ON i.id = e.inventory_id WHERE e.id = $1 FOR UPDATE OF e";
const SCOPE3_HELD: &str = "SELECT i.project_id FROM oe_carbon_scope3_entry e \
     JOIN oe_carbon_inventory i ON i.id = e.inventory_id WHERE e.id = $1 FOR UPDATE OF e";

const QUALITIES: [&str; 3] = ["measured", "calculated", "estimated"];
const STAGE_GROUPS: [&str; 6] = ["a1a3", "a4", "a5", "b", "c", "d"];
const ENTRY_SOURCES: [&str; 3] = ["manual", "auto_enriched", "boq_derived"];
const FUELS: [&str; 5] = ["diesel", "petrol", "lpg", "natural_gas", "other"];
const FUEL_SOURCES: [&str; 3] = ["equipment_telematics", "fuel_log", "manual"];
const ENERGIES: [&str; 3] = ["grid_electricity", "district_heating", "cooling"];
const METHODS: [&str; 2] = ["market", "location"];
const CATEGORIES: [&str; 5] = ["transport_upstream", "transport_downstream", "waste", "business_travel", "other"];

/// The inventory named in a path or a body, locked, if the user may open its project.
async fn may_book(ctx: &Ctx, user: &Principal, change: &mut Change, inventory: &str) -> Result<(), Stop> {
    let project: Option<Id> =
        sqlx::query_scalar(INVENTORY_HELD).bind(inventory).fetch_optional(change.db()).await.map_err(failed)?;
    let project = project.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Inventory not found"))?;
    projects::check(&ctx.pool, &project.0, user, Rule::Shared).await?;
    Ok(())
}

/// A total Python works out of two amounts. It words the refusal of a negative one itself.
fn product(left: Num, right: Num) -> Result<Num, Stop> {
    if left.is_negative() || right.is_negative() {
        return Err(Stop::Forward("Python words the refusal of a negative amount"));
    }
    left.times(right)
}

// Embodied carbon.

pub struct NewEmbodied {
    quality: String,
    element_ref: Option<String>,
    element: Option<String>,
    description: String,
    quantity: Num,
    unit: String,
    factor: Option<String>,
    factor_value: Num,
    carbon: Num,
    stage: String,
    source: String,
    confidence: Option<String>,
    metadata: Record,
}

fn new_embodied(fields: &Fields) -> Result<NewEmbodied, Stop> {
    // The path names the inventory; the body must hold one all the same.
    fields.get("inventory_id", id)?.required()?;
    Ok(NewEmbodied {
        quality: fields.get("data_quality", word(&QUALITIES))?.or("calculated".into())?,
        element_ref: fields.get("element_ref", text(0, 255))?.optional(),
        element: fields.get("element_id", id)?.optional(),
        description: fields.get("description", text(0, 10_000))?.or(String::new())?,
        quantity: fields.get("quantity", number)?.or(Num::ZERO)?,
        unit: fields.get("unit", text(0, 20))?.or("kg".into())?,
        factor: fields.get("factor_id", id)?.optional(),
        factor_value: fields.get("factor_value_used", number)?.or(Num::ZERO)?,
        carbon: fields.get("carbon_kg", number)?.or(Num::ZERO)?,
        stage: fields.get("stage", word(&STAGE_GROUPS))?.or("a1a3".into())?,
        source: fields.get("source", word(&ENTRY_SOURCES))?.or("manual".into())?,
        confidence: fields.get("match_confidence", word(&CONFIDENCES))?.optional(),
        metadata: fields.get("metadata", record)?.or(Record::new())?,
    })
}

impl Input for NewEmbodied {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        new_embodied(fields)
    }
}

async fn add_embodied(change: &mut Change, inventory: &str, new: &NewEmbodied, carbon: Num) -> Result<String, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_carbon_embodied_entry (id, created_at, updated_at, data_quality, inventory_id, element_ref, \
         element_id, description, quantity, unit, factor_id, factor_value_used, carbon_kg, stage, source, \
         match_confidence, metadata) SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::numeric, $8, $9, \
         $10::text::numeric, $11::text::numeric, $12, $13, $14, $15::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.quality)
    .bind(inventory)
    .bind(&new.element_ref)
    .bind(&new.element)
    .bind(&new.description)
    .bind(new.quantity.to_string())
    .bind(&new.unit)
    .bind(&new.factor)
    .bind(new.factor_value.to_string())
    .bind(carbon.to_string())
    .bind(&new.stage)
    .bind(&new.source)
    .bind(&new.confidence)
    .bind(dumped(&new.metadata))
    .execute(change.db())
    .await?;
    Ok(id)
}

pub async fn create_embodied(ctx: Ctx, user: Principal, new: NewEmbodied, mut change: Change) -> Result<Written, Stop> {
    let inventory = ctx.id("inventory_id")?.to_owned();
    may_book(&ctx, &user, &mut change, &inventory).await?;
    let carbon = if new.carbon.is_zero() && !new.quantity.is_zero() && !new.factor_value.is_zero() {
        new.quantity.times(new.factor_value)?
    } else {
        new.carbon
    };
    // The path wins over the inventory of the body.
    let id = add_embodied(&mut change, &inventory, &new, carbon).await?;
    let mut row: EmbodiedCarbonEntryResponse = stored(&mut change, EMBODIED_ROW, &id).await?;
    row.quantity = amounted(new.quantity)?;
    row.factor_value_used = amounted(new.factor_value)?;
    row.carbon_kg = amounted(carbon)?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

pub struct Bulk {
    entries: Vec<NewEmbodied>,
}

impl Input for Bulk {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let sent = fields.get("entries", list(0, usize::MAX, |value: &Value| Some(value.clone())))?.or(Vec::new())?;
        let entries = sent
            .iter()
            .map(|value| {
                let fields = Fields::of(value).ok_or(Stop::Forward("an entry that is no record"))?;
                new_embodied(&fields)
            })
            .collect::<Result<_, _>>()?;
        Ok(Self { entries })
    }
}

#[derive(Serialize)]
struct Booked {
    inventory_id: String,
    created: usize,
}

pub async fn bulk_create_embodied(ctx: Ctx, user: Principal, new: Bulk, mut change: Change) -> Result<Written, Stop> {
    let inventory = ctx.id("inventory_id")?.to_owned();
    may_book(&ctx, &user, &mut change, &inventory).await?;
    // The bulk route stores the carbon as it was sent, without working it out.
    for entry in &new.entries {
        add_embodied(&mut change, &inventory, entry, entry.carbon).await?;
    }
    created(change, &Booked { inventory_id: inventory, created: new.entries.len() })
}

pub struct EmbodiedChange {
    quality: Option<String>,
    element_ref: Option<Option<String>>,
    element: Option<Option<String>>,
    description: Option<String>,
    quantity: Option<Num>,
    unit: Option<String>,
    factor: Option<Option<String>>,
    factor_value: Option<Num>,
    carbon: Option<Num>,
    stage: Option<String>,
    source: Option<String>,
    confidence: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for EmbodiedChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            quality: filled(fields.get("data_quality", word(&QUALITIES))?)?,
            element_ref: fields.get("element_ref", text(0, 255))?.sent(),
            element: fields.get("element_id", id)?.sent(),
            description: filled(fields.get("description", text(0, 10_000))?)?,
            quantity: filled(fields.get("quantity", number)?)?,
            unit: filled(fields.get("unit", text(0, 20))?)?,
            factor: fields.get("factor_id", id)?.sent(),
            factor_value: filled(fields.get("factor_value_used", number)?)?,
            carbon: filled(fields.get("carbon_kg", number)?)?,
            stage: filled(fields.get("stage", word(&STAGE_GROUPS))?)?,
            source: filled(fields.get("source", word(&ENTRY_SOURCES))?)?,
            confidence: fields.get("match_confidence", word(&CONFIDENCES))?.sent(),
            metadata: filled(fields.get("metadata", record)?)?,
        })
    }
}

pub async fn update_embodied(
    ctx: Ctx,
    user: Principal,
    sent: EmbodiedChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "entry_id", EMBODIED_HELD, "Embodied entry not found").await?;
    let mut row: EmbodiedCarbonEntryResponse = stored(&mut change, EMBODIED_ROW, &id).await?;
    let mut update = Update::new("oe_carbon_embodied_entry");
    keep(&mut update, "data_quality", sent.quality, &mut row.data_quality, "");
    keep_or_clear(&mut update, "element_ref", sent.element_ref, &mut row.element_ref, "");
    keep_id(&mut update, "element_id", sent.element, &mut row.element_id);
    keep(&mut update, "description", sent.description, &mut row.description, "");
    keep_amount(&mut update, "quantity", sent.quantity, &mut row.quantity)?;
    keep(&mut update, "unit", sent.unit, &mut row.unit, "");
    keep_id(&mut update, "factor_id", sent.factor, &mut row.factor_id);
    keep_amount(&mut update, "factor_value_used", sent.factor_value, &mut row.factor_value_used)?;
    keep_amount(&mut update, "carbon_kg", sent.carbon, &mut row.carbon_kg)?;
    keep(&mut update, "stage", sent.stage, &mut row.stage, "");
    keep(&mut update, "source", sent.source, &mut row.source, "");
    keep_or_clear(&mut update, "match_confidence", sent.confidence, &mut row.match_confidence, "");
    keep_meta(&mut update, sent.metadata, &mut row.metadata);
    answered(change, update, row, &id, |row| &mut row.updated_at).await
}

// Scope 1.

pub struct NewScope1 {
    quality: String,
    inventory: String,
    start: String,
    end: String,
    fuel: String,
    litres: Num,
    factor: Num,
    total: Option<Num>,
    source: String,
    source_ref: Option<String>,
    notes: Option<String>,
    metadata: Record,
}

impl Input for NewScope1 {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            quality: fields.get("data_quality", word(&QUALITIES))?.or("calculated".into())?,
            inventory: fields.get("inventory_id", id)?.required()?,
            start: fields.get("period_start", date)?.required()?,
            end: fields.get("period_end", date)?.required()?,
            fuel: fields.get("fuel_type", word(&FUELS))?.or("diesel".into())?,
            litres: fields.get("litres_or_m3", number)?.or(Num::ZERO)?,
            factor: fields.get("emission_factor_kg_co2e_per_unit", number)?.or(Num::ZERO)?,
            total: fields.get("total_co2e_kg", number)?.optional(),
            source: fields.get("source", word(&FUEL_SOURCES))?.or("manual".into())?,
            source_ref: fields.get("source_ref", id)?.optional(),
            notes: fields.get("notes", anything)?.optional(),
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        })
    }
}

pub async fn create_scope1(ctx: Ctx, user: Principal, new: NewScope1, mut change: Change) -> Result<Written, Stop> {
    may_book(&ctx, &user, &mut change, &new.inventory).await?;
    let total = match new.total {
        Some(total) => total,
        None => product(new.litres, new.factor)?,
    };
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_carbon_scope1_entry (id, created_at, updated_at, data_quality, inventory_id, period_start, \
         period_end, fuel_type, litres_or_m3, emission_factor_kg_co2e_per_unit, total_co2e_kg, source, source_ref, \
         notes, metadata) SELECT $1, t, t, $2, $3, $4::text::date, $5::text::date, $6, $7::text::numeric, \
         $8::text::numeric, $9::text::numeric, $10, $11, $12, $13::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.quality)
    .bind(&new.inventory)
    .bind(&new.start)
    .bind(&new.end)
    .bind(&new.fuel)
    .bind(new.litres.to_string())
    .bind(new.factor.to_string())
    .bind(total.to_string())
    .bind(&new.source)
    .bind(&new.source_ref)
    .bind(&new.notes)
    .bind(dumped(&new.metadata))
    .execute(change.db())
    .await?;
    let mut row: Scope1EntryResponse = stored(&mut change, SCOPE1_ROW, &id).await?;
    row.litres_or_m3 = amounted(new.litres)?;
    row.emission_factor_kg_co2e_per_unit = amounted(new.factor)?;
    row.total_co2e_kg = amounted(total)?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

pub struct Scope1Change {
    quality: Option<String>,
    start: Option<String>,
    end: Option<String>,
    fuel: Option<String>,
    litres: Option<Num>,
    factor: Option<Num>,
    total: Option<Num>,
    source: Option<String>,
    source_ref: Option<Option<String>>,
    notes: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for Scope1Change {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            quality: filled(fields.get("data_quality", word(&QUALITIES))?)?,
            start: filled(fields.get("period_start", date)?)?,
            end: filled(fields.get("period_end", date)?)?,
            fuel: filled(fields.get("fuel_type", word(&FUELS))?)?,
            litres: filled(fields.get("litres_or_m3", number)?)?,
            factor: filled(fields.get("emission_factor_kg_co2e_per_unit", number)?)?,
            total: filled(fields.get("total_co2e_kg", number)?)?,
            source: filled(fields.get("source", word(&FUEL_SOURCES))?)?,
            source_ref: fields.get("source_ref", id)?.sent(),
            notes: fields.get("notes", anything)?.sent(),
            metadata: filled(fields.get("metadata", record)?)?,
        })
    }
}

pub async fn update_scope1(ctx: Ctx, user: Principal, sent: Scope1Change, mut change: Change) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "entry_id", SCOPE1_HELD, "Scope-1 entry not found").await?;
    let mut row: Scope1EntryResponse = stored(&mut change, SCOPE1_ROW, &id).await?;
    let mut update = Update::new("oe_carbon_scope1_entry");
    keep(&mut update, "data_quality", sent.quality, &mut row.data_quality, "");
    keep(&mut update, "period_start", sent.start, &mut row.period_start, "::text::date");
    keep(&mut update, "period_end", sent.end, &mut row.period_end, "::text::date");
    keep(&mut update, "fuel_type", sent.fuel, &mut row.fuel_type, "");
    keep_amount(&mut update, "litres_or_m3", sent.litres, &mut row.litres_or_m3)?;
    keep_amount(
        &mut update,
        "emission_factor_kg_co2e_per_unit",
        sent.factor,
        &mut row.emission_factor_kg_co2e_per_unit,
    )?;
    keep_amount(&mut update, "total_co2e_kg", sent.total, &mut row.total_co2e_kg)?;
    keep(&mut update, "source", sent.source, &mut row.source, "");
    keep_id(&mut update, "source_ref", sent.source_ref, &mut row.source_ref);
    keep_or_clear(&mut update, "notes", sent.notes, &mut row.notes, "");
    keep_meta(&mut update, sent.metadata, &mut row.metadata);
    answered(change, update, row, &id, |row| &mut row.updated_at).await
}

// Scope 2.

pub struct NewScope2 {
    quality: String,
    inventory: String,
    start: String,
    end: String,
    energy: String,
    kwh: Num,
    factor: Num,
    method: String,
    total: Option<Num>,
    supplier: Option<String>,
    notes: Option<String>,
    metadata: Record,
}

impl Input for NewScope2 {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            quality: fields.get("data_quality", word(&QUALITIES))?.or("calculated".into())?,
            inventory: fields.get("inventory_id", id)?.required()?,
            start: fields.get("period_start", date)?.required()?,
            end: fields.get("period_end", date)?.required()?,
            energy: fields.get("energy_type", word(&ENERGIES))?.or("grid_electricity".into())?,
            kwh: fields.get("kwh", number)?.or(Num::ZERO)?,
            factor: fields.get("emission_factor_kg_co2e_per_kwh", number)?.or(Num::ZERO)?,
            method: fields.get("market_or_location", word(&METHODS))?.or("location".into())?,
            total: fields.get("total_co2e_kg", number)?.optional(),
            supplier: fields.get("supplier_name", text(0, 255))?.optional(),
            notes: fields.get("notes", anything)?.optional(),
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        })
    }
}

pub async fn create_scope2(ctx: Ctx, user: Principal, new: NewScope2, mut change: Change) -> Result<Written, Stop> {
    may_book(&ctx, &user, &mut change, &new.inventory).await?;
    let total = match new.total {
        Some(total) => total,
        None => product(new.kwh, new.factor)?,
    };
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_carbon_scope2_entry (id, created_at, updated_at, data_quality, inventory_id, period_start, \
         period_end, energy_type, kwh, emission_factor_kg_co2e_per_kwh, market_or_location, total_co2e_kg, \
         supplier_name, notes, metadata) SELECT $1, t, t, $2, $3, $4::text::date, $5::text::date, $6, \
         $7::text::numeric, $8::text::numeric, $9, $10::text::numeric, $11, $12, $13::text::json \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.quality)
    .bind(&new.inventory)
    .bind(&new.start)
    .bind(&new.end)
    .bind(&new.energy)
    .bind(new.kwh.to_string())
    .bind(new.factor.to_string())
    .bind(&new.method)
    .bind(total.to_string())
    .bind(&new.supplier)
    .bind(&new.notes)
    .bind(dumped(&new.metadata))
    .execute(change.db())
    .await?;
    let mut row: Scope2EntryResponse = stored(&mut change, SCOPE2_ROW, &id).await?;
    row.kwh = amounted(new.kwh)?;
    row.emission_factor_kg_co2e_per_kwh = amounted(new.factor)?;
    row.total_co2e_kg = amounted(total)?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

pub struct Scope2Change {
    quality: Option<String>,
    start: Option<String>,
    end: Option<String>,
    energy: Option<String>,
    kwh: Option<Num>,
    factor: Option<Num>,
    method: Option<String>,
    total: Option<Num>,
    supplier: Option<Option<String>>,
    notes: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for Scope2Change {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            quality: filled(fields.get("data_quality", word(&QUALITIES))?)?,
            start: filled(fields.get("period_start", date)?)?,
            end: filled(fields.get("period_end", date)?)?,
            energy: filled(fields.get("energy_type", word(&ENERGIES))?)?,
            kwh: filled(fields.get("kwh", number)?)?,
            factor: filled(fields.get("emission_factor_kg_co2e_per_kwh", number)?)?,
            method: filled(fields.get("market_or_location", word(&METHODS))?)?,
            total: filled(fields.get("total_co2e_kg", number)?)?,
            supplier: fields.get("supplier_name", text(0, 255))?.sent(),
            notes: fields.get("notes", anything)?.sent(),
            metadata: filled(fields.get("metadata", record)?)?,
        })
    }
}

pub async fn update_scope2(ctx: Ctx, user: Principal, sent: Scope2Change, mut change: Change) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "entry_id", SCOPE2_HELD, "Scope-2 entry not found").await?;
    let mut row: Scope2EntryResponse = stored(&mut change, SCOPE2_ROW, &id).await?;
    let mut update = Update::new("oe_carbon_scope2_entry");
    keep(&mut update, "data_quality", sent.quality, &mut row.data_quality, "");
    keep(&mut update, "period_start", sent.start, &mut row.period_start, "::text::date");
    keep(&mut update, "period_end", sent.end, &mut row.period_end, "::text::date");
    keep(&mut update, "energy_type", sent.energy, &mut row.energy_type, "");
    keep_amount(&mut update, "kwh", sent.kwh, &mut row.kwh)?;
    keep_amount(&mut update, "emission_factor_kg_co2e_per_kwh", sent.factor, &mut row.emission_factor_kg_co2e_per_kwh)?;
    keep(&mut update, "market_or_location", sent.method, &mut row.market_or_location, "");
    keep_amount(&mut update, "total_co2e_kg", sent.total, &mut row.total_co2e_kg)?;
    keep_or_clear(&mut update, "supplier_name", sent.supplier, &mut row.supplier_name, "");
    keep_or_clear(&mut update, "notes", sent.notes, &mut row.notes, "");
    keep_meta(&mut update, sent.metadata, &mut row.metadata);
    answered(change, update, row, &id, |row| &mut row.updated_at).await
}

pub async fn delete_scope2(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let sql = "DELETE FROM oe_carbon_scope2_entry WHERE id = $1";
    delete_entry(ctx, user, change, SCOPE2_HELD, "Scope-2 entry not found", sql).await
}

// Scope 3.

pub struct NewScope3 {
    quality: String,
    inventory: String,
    start: String,
    end: String,
    category: String,
    description: String,
    activity: Num,
    unit: String,
    factor: Num,
    total: Option<Num>,
    metadata: Record,
}

impl Input for NewScope3 {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            quality: fields.get("data_quality", word(&QUALITIES))?.or("calculated".into())?,
            inventory: fields.get("inventory_id", id)?.required()?,
            start: fields.get("period_start", date)?.required()?,
            end: fields.get("period_end", date)?.required()?,
            category: fields.get("category", word(&CATEGORIES))?.or("transport_upstream".into())?,
            description: fields.get("description", text(0, 10_000))?.or(String::new())?,
            activity: fields.get("activity_data", number)?.or(Num::ZERO)?,
            unit: fields.get("activity_unit", text(0, 40))?.or("tkm".into())?,
            factor: fields.get("emission_factor", number)?.or(Num::ZERO)?,
            total: fields.get("total_co2e_kg", number)?.optional(),
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        })
    }
}

pub async fn create_scope3(ctx: Ctx, user: Principal, new: NewScope3, mut change: Change) -> Result<Written, Stop> {
    may_book(&ctx, &user, &mut change, &new.inventory).await?;
    let total = match new.total {
        Some(total) => total,
        None => new.activity.times(new.factor)?,
    };
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_carbon_scope3_entry (id, created_at, updated_at, data_quality, inventory_id, period_start, \
         period_end, category, description, activity_data, activity_unit, emission_factor, total_co2e_kg, metadata) \
         SELECT $1, t, t, $2, $3, $4::text::date, $5::text::date, $6, $7, $8::text::numeric, $9, \
         $10::text::numeric, $11::text::numeric, $12::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.quality)
    .bind(&new.inventory)
    .bind(&new.start)
    .bind(&new.end)
    .bind(&new.category)
    .bind(&new.description)
    .bind(new.activity.to_string())
    .bind(&new.unit)
    .bind(new.factor.to_string())
    .bind(total.to_string())
    .bind(dumped(&new.metadata))
    .execute(change.db())
    .await?;
    let mut row: Scope3EntryResponse = stored(&mut change, SCOPE3_ROW, &id).await?;
    row.activity_data = amounted(new.activity)?;
    row.emission_factor = amounted(new.factor)?;
    row.total_co2e_kg = amounted(total)?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

pub struct Scope3Change {
    quality: Option<String>,
    start: Option<String>,
    end: Option<String>,
    category: Option<String>,
    description: Option<String>,
    activity: Option<Num>,
    unit: Option<String>,
    factor: Option<Num>,
    total: Option<Num>,
    metadata: Option<Record>,
}

impl Input for Scope3Change {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            quality: filled(fields.get("data_quality", word(&QUALITIES))?)?,
            start: filled(fields.get("period_start", date)?)?,
            end: filled(fields.get("period_end", date)?)?,
            category: filled(fields.get("category", word(&CATEGORIES))?)?,
            description: filled(fields.get("description", text(0, 10_000))?)?,
            activity: filled(fields.get("activity_data", number)?)?,
            unit: filled(fields.get("activity_unit", text(0, 40))?)?,
            factor: filled(fields.get("emission_factor", number)?)?,
            total: filled(fields.get("total_co2e_kg", number)?)?,
            metadata: filled(fields.get("metadata", record)?)?,
        })
    }
}

pub async fn update_scope3(ctx: Ctx, user: Principal, sent: Scope3Change, mut change: Change) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "entry_id", SCOPE3_HELD, "Scope-3 entry not found").await?;
    let mut row: Scope3EntryResponse = stored(&mut change, SCOPE3_ROW, &id).await?;
    let mut update = Update::new("oe_carbon_scope3_entry");
    keep(&mut update, "data_quality", sent.quality, &mut row.data_quality, "");
    keep(&mut update, "period_start", sent.start, &mut row.period_start, "::text::date");
    keep(&mut update, "period_end", sent.end, &mut row.period_end, "::text::date");
    keep(&mut update, "category", sent.category, &mut row.category, "");
    keep(&mut update, "description", sent.description, &mut row.description, "");
    keep_amount(&mut update, "activity_data", sent.activity, &mut row.activity_data)?;
    keep(&mut update, "activity_unit", sent.unit, &mut row.activity_unit, "");
    keep_amount(&mut update, "emission_factor", sent.factor, &mut row.emission_factor)?;
    keep_amount(&mut update, "total_co2e_kg", sent.total, &mut row.total_co2e_kg)?;
    keep_meta(&mut update, sent.metadata, &mut row.metadata);
    answered(change, update, row, &id, |row| &mut row.updated_at).await
}

pub async fn delete_scope3(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let sql = "DELETE FROM oe_carbon_scope3_entry WHERE id = $1";
    delete_entry(ctx, user, change, SCOPE3_HELD, "Scope-3 entry not found", sql).await
}

// Confirmation of what was suggested.

pub async fn confirm_operational_carbon(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let missing = "Operational-carbon entry not found";
    let id = held(&ctx, &user, &mut change, "entry_id", OPERATIONAL_HELD, missing).await?;
    let mut update = Update::new("oe_carbon_operational_entry");
    update.put("status", "confirmed", "");
    update.run(&id, change.db()).await?;
    let row: OperationalCarbonEntryResponse = stored(&mut change, OPERATIONAL_ROW, &id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

pub async fn confirm_life_cycle_cost(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let missing = "Life-cycle cost entry not found";
    let id = held(&ctx, &user, &mut change, "entry_id", LIFE_CYCLE_HELD, missing).await?;
    let mut update = Update::new("oe_carbon_lcc_entry");
    update.put("status", "confirmed", "");
    update.run(&id, change.db()).await?;
    let row: LifeCycleCostEntryResponse = stored(&mut change, LIFE_CYCLE_ROW, &id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

// The company's own activities.

/// `Decimal = Field(ge=0)`: any number of digits, as it was sent.
fn not_negative(value: &Value) -> Option<Num> {
    amount(value).filter(|number| !number.is_negative())
}

fn share(value: &Value) -> Option<Num> {
    not_negative(value).filter(|number| number.compare(Num::HUNDRED).is_ok_and(std::cmp::Ordering::is_le))
}

/// `^(20\d{2}-(0[1-9]|1[0-2]))?$`, what it does not take goes to Python.
fn period(value: &Value) -> Option<String> {
    let text = value.as_str()?;
    let shaped = |b: &[u8]| {
        b.len() == 7
            && b.starts_with(b"20")
            && b[2].is_ascii_digit()
            && b[3].is_ascii_digit()
            && b[4] == b'-'
            && ((b[5] == b'0' && (b'1'..=b'9').contains(&b[6])) || (b[5] == b'1' && (b'0'..=b'2').contains(&b[6])))
    };
    (text.is_empty() || shaped(text.as_bytes())).then(|| text.to_owned())
}

pub struct NewActivity {
    year: i32,
    scope: i32,
    category3: Option<i32>,
    category: String,
    description: String,
    amount: Num,
    unit: String,
    factor: Num,
    factor_source: String,
    energy: Num,
    renewable: Num,
    market: Option<Num>,
    quality: String,
    project: Option<String>,
    carrier: String,
    period: String,
}

impl Input for NewActivity {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let small = |least, most| move |value: &Value| whole(least, most)(value).and_then(|n| i32::try_from(n).ok());
        Ok(Self {
            year: fields.get("reporting_year", year)?.required()?,
            scope: fields.get("scope", small(1, 3))?.required()?,
            category3: fields.get("scope3_category", small(1, 15))?.optional(),
            category: fields.get("category", text(0, 40))?.or("office".into())?,
            description: fields.get("description", text(0, 2000))?.or(String::new())?,
            amount: fields.get("activity_amount", not_negative)?.required()?,
            unit: fields.get("activity_unit", text(0, 20))?.or("kWh".into())?,
            factor: fields.get("emission_factor", not_negative)?.required()?,
            factor_source: fields.get("factor_source", text(0, 255))?.or(String::new())?,
            energy: fields.get("energy_kwh", not_negative)?.or(Num::ZERO)?,
            renewable: fields.get("renewable_share_pct", share)?.or(Num::ZERO)?,
            market: fields.get("market_based_co2e_kg", not_negative)?.optional(),
            quality: fields.get("data_quality", word(&QUALITIES))?.or("calculated".into())?,
            project: fields.get("project_id", id)?.optional(),
            carrier: fields.get("carrier", text(0, 24))?.or(String::new())?,
            period: fields.get("period", period)?.or(String::new())?,
        })
    }
}

pub async fn create_activity(ctx: Ctx, user: Principal, new: NewActivity, mut change: Change) -> Result<Written, Stop> {
    if let Some(project) = &new.project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    if !new.carrier.is_empty() {
        // Python holds the list of carriers and words the refusal of any other.
        return Err(Stop::Forward("an activity of a named energy carrier"));
    }
    let row = add_activity(&mut change, &new, &user.id, "manual").await?;
    created(change, &row)
}

/// A confirmed activity as Python stores it, and the row as it answers it.
async fn add_activity(change: &mut Change, new: &NewActivity, by: &str, module: &str) -> Result<ActivityOut, Stop> {
    let co2e = new.amount.times(new.factor)?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_carbon_company_activity (id, created_at, updated_at, reporting_year, scope, \
         scope3_category, category, description, activity_amount, activity_unit, emission_factor, factor_source, \
         co2e_kg, energy_kwh, renewable_share_pct, market_based_co2e_kg, data_quality, source_module, project_id, \
         carrier, period, status, document_ref, created_by) SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::numeric, \
         $8, $9::text::numeric, $10, $11::text::numeric, $12::text::numeric, $13::text::numeric, \
         $14::text::numeric, $15, $19, $16, '', $17, 'confirmed', '', $18 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(new.year)
    .bind(new.scope)
    .bind(new.category3)
    .bind(&new.category)
    .bind(&new.description)
    .bind(new.amount.to_string())
    .bind(&new.unit)
    .bind(new.factor.to_string())
    .bind(&new.factor_source)
    .bind(co2e.to_string())
    .bind(new.energy.to_string())
    .bind(new.renewable.to_string())
    .bind(new.market.map(|number| number.to_string()))
    .bind(&new.quality)
    .bind(&new.project)
    .bind(&new.period)
    .bind(by)
    .bind(module)
    .execute(change.db())
    .await?;
    let mut row: ActivityOut = stored(change, ACTIVITY_ROW, &id).await?;
    row.activity_amount = amounted(new.amount)?;
    row.emission_factor = amounted(new.factor)?;
    row.energy_kwh = amounted(new.energy)?;
    row.renewable_share_pct = amounted(new.renewable)?;
    row.market_based_co2e_kg = new.market.map(amounted).transpose()?;
    row.co2e_kg = amounted(co2e)?;
    Ok(row)
}

// Lines of the transport and construction stages.

const SHARE: Num = Num::new(1000, 0);
const MODES: [(&str, Num); 6] = [
    ("road_truck", Num::new(107, 3)),
    ("road_van", Num::new(600, 3)),
    ("rail", Num::new(28, 3)),
    ("inland_barge", Num::new(31, 3)),
    ("sea_container", Num::new(16, 3)),
    ("air", Num::new(1130, 3)),
];
const FREIGHT_SOURCE: &str = "Generic freight defaults (well-to-wheel, 2023), needs expert review per country";
const TREATMENTS: [(&str, Num); 4] = [
    ("landfill_inert", Num::new(13, 4)),
    ("landfill_mixed", Num::new(450, 3)),
    ("recycling", Num::new(10, 3)),
    ("incineration", Num::new(900, 3)),
];

fn unsigned(value: &Value) -> Option<Num> {
    amount(value).filter(|amount| !amount.is_negative())
}

fn named(table: &[(&'static str, Num)], sent: &str) -> Option<(&'static str, Num)> {
    table.iter().copied().find(|(name, _)| *name == sent)
}

/// A line a stage route writes: a calculated amount with what it was calculated from.
struct Line {
    stage: &'static str,
    description: String,
    quantity: Num,
    unit: &'static str,
    factor_value: Num,
    carbon: Num,
    quality: String,
    metadata: Value,
}

async fn add_line(ctx: &Ctx, user: &Principal, mut change: Change, line: Line) -> Result<Written, Stop> {
    let inventory = ctx.id("inventory_id")?.to_owned();
    may_book(ctx, user, &mut change, &inventory).await?;
    let Value::Object(metadata) = line.metadata else { return Err(Stop::Forward("metadata that is no record")) };
    let new = NewEmbodied {
        quality: line.quality,
        element_ref: None,
        element: None,
        description: line.description,
        quantity: line.quantity,
        unit: line.unit.to_owned(),
        factor: None,
        factor_value: line.factor_value,
        carbon: line.carbon,
        stage: line.stage.to_owned(),
        source: "manual".to_owned(),
        confidence: None,
        metadata,
    };
    let id = add_embodied(&mut change, &inventory, &new, new.carbon).await?;
    let mut row: EmbodiedCarbonEntryResponse = stored(&mut change, EMBODIED_ROW, &id).await?;
    row.quantity = amounted(new.quantity)?;
    row.factor_value_used = amounted(new.factor_value)?;
    row.carbon_kg = amounted(new.carbon)?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

pub struct Transport {
    mass: Num,
    distance: Num,
    mode: &'static str,
    mode_factor: Num,
    factor: Option<Num>,
    supplier: Option<String>,
    description: String,
    quality: String,
}

impl Input for Transport {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mode = fields.get("mode", text(0, 20))?.or("road_truck".into())?;
        let (mode, mode_factor) = named(&MODES, &mode).ok_or(Stop::Forward("Python words the refused mode"))?;
        Ok(Self {
            mass: fields.get("mass_kg", unsigned)?.required()?,
            distance: fields.get("distance_km", unsigned)?.required()?,
            mode,
            mode_factor,
            factor: fields.get("factor_per_tkm", unsigned)?.optional(),
            supplier: fields.get("supplier", text(0, 255))?.optional(),
            description: fields.get("description", text(0, 500))?.or(String::new())?,
            quality: fields.get("data_quality", word(&QUALITIES))?.or("calculated".into())?,
        })
    }
}

pub async fn add_transport(ctx: Ctx, user: Principal, sent: Transport, change: Change) -> Result<Written, Stop> {
    let factor = sent.factor.unwrap_or(sent.mode_factor);
    let tonne_km = sent.mass.over(SHARE)?.times(sent.distance)?;
    let description = if sent.description.is_empty() {
        format!("Transport {} {} km", sent.mode, sent.distance)
    } else {
        sent.description
    };
    let metadata = serde_json::json!({
        "kind": "transport",
        "mode": sent.mode,
        "mass_kg": sent.mass.to_string(),
        "distance_km": sent.distance.to_string(),
        "supplier": sent.supplier,
        "factor_source": if sent.factor.is_some() { "user" } else { FREIGHT_SOURCE },
    });
    let line = Line {
        stage: "a4",
        description,
        quantity: tonne_km,
        unit: "tkm",
        factor_value: factor,
        carbon: tonne_km.times(factor)?,
        quality: sent.quality,
        metadata,
    };
    add_line(&ctx, &user, change, line).await
}

pub struct Waste {
    carbon: Num,
    mass: Num,
    rate: Num,
    treatment: &'static str,
    treatment_factor: Num,
    description: String,
    quality: String,
}

impl Input for Waste {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let treatment = fields.get("treatment", text(0, 30))?.or("landfill_mixed".into())?;
        let (treatment, treatment_factor) =
            named(&TREATMENTS, &treatment).ok_or(Stop::Forward("Python words the refused treatment"))?;
        let share = |value: &Value| unsigned(value).filter(|n| n.compare(Num::HUNDRED).is_ok_and(|o| o.is_le()));
        Ok(Self {
            carbon: fields.get("material_carbon_kg", unsigned)?.required()?,
            mass: fields.get("material_mass_kg", unsigned)?.required()?,
            rate: fields.get("waste_rate_pct", share)?.required()?,
            treatment,
            treatment_factor,
            description: fields.get("description", text(0, 500))?.or(String::new())?,
            quality: fields.get("data_quality", word(&QUALITIES))?.or("estimated".into())?,
        })
    }
}

pub async fn add_waste(ctx: Ctx, user: Principal, sent: Waste, change: Change) -> Result<Written, Stop> {
    let share = sent.rate.over(Num::HUNDRED)?;
    let carbon = share.times(sent.carbon)?.plus(share.times(sent.mass)?.times(sent.treatment_factor)?)?;
    let description =
        if sent.description.is_empty() { format!("Construction waste ({})", sent.treatment) } else { sent.description };
    let metadata = serde_json::json!({
        "kind": "waste", "treatment": sent.treatment, "waste_rate_pct": sent.rate.to_string(),
    });
    let line = Line {
        stage: "a5",
        description,
        quantity: sent.mass.times(sent.rate)?.over(Num::HUNDRED)?,
        unit: "kg",
        factor_value: sent.treatment_factor,
        carbon,
        quality: sent.quality,
        metadata,
    };
    add_line(&ctx, &user, change, line).await
}

// Fuel and power on site, and the fuel the company's machines burnt.

/// Fuel, kgCO2e per unit and kWh per unit.
const BURNT: [(&str, Num, Num); 5] = [
    ("diesel", Num::new(266, 2), Num::new(100, 1)),
    ("petrol", Num::new(231, 2), Num::new(91, 1)),
    ("lpg", Num::new(156, 2), Num::new(66, 1)),
    ("natural_gas", Num::new(202, 2), Num::new(103, 1)),
    ("hvo", Num::new(35, 2), Num::new(94, 1)),
];
const COMBUSTION_SOURCE: &str = "Generic combustion defaults (2023), needs expert review per country";

/// The fuel by its name, diesel for a name without a factor.
fn burnt(name: &str) -> (&'static str, Num, Num) {
    BURNT.iter().copied().find(|(fuel, ..)| *fuel == name).unwrap_or(BURNT[0])
}

/// What the fuels weigh in kgCO2e.
fn fuel_carbon(litres: &[(String, Num)]) -> Result<Num, Stop> {
    let mut total = Num::ZERO;
    for (fuel, quantity) in litres {
        total = total.plus(quantity.times(burnt(fuel).1)?)?;
    }
    Ok(total)
}

fn written(litres: &[(String, Num)]) -> Value {
    Value::Object(litres.iter().map(|(fuel, quantity)| (fuel.clone(), quantity.to_string().into())).collect())
}

pub struct SiteEnergy {
    litres: Vec<(String, Num)>,
    power: Num,
    grid: Num,
    description: String,
    quality: String,
}

fn per_fuel(value: &Value) -> Option<Vec<(String, Num)>> {
    value.as_object()?.iter().map(|(fuel, quantity)| Some((fuel.clone(), unsigned(quantity)?))).collect()
}

impl Input for SiteEnergy {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            litres: fields.get("fuel_litres", per_fuel)?.or(Vec::new())?,
            power: fields.get("electricity_kwh", unsigned)?.or(Num::ZERO)?,
            // Without one Python looks up the grid of the project's country for the year it is.
            grid: fields
                .get("grid_factor", unsigned)?
                .optional()
                .ok_or(Stop::Forward("Python looks up the factor of the grid"))?,
            description: fields.get("description", text(0, 500))?.or(String::new())?,
            quality: fields.get("data_quality", word(&QUALITIES))?.or("measured".into())?,
        })
    }
}

pub async fn add_site_energy(ctx: Ctx, user: Principal, sent: SiteEnergy, change: Change) -> Result<Written, Stop> {
    let fuel = fuel_carbon(&sent.litres)?;
    let power = sent.power.times(sent.grid)?;
    let metadata = serde_json::json!({
        "kind": "site_energy",
        "fuel_litres": written(&sent.litres),
        "fuel_kg": fuel.to_string(),
        "electricity_kg": power.to_string(),
        "grid_factor_source": "user",
        "fuel_factor_source": COMBUSTION_SOURCE,
    });
    let line = Line {
        stage: "a5",
        description: if sent.description.is_empty() { "Site energy and fuel".to_owned() } else { sent.description },
        quantity: sent.power,
        unit: "kWh",
        factor_value: sent.grid,
        carbon: fuel.plus(power)?,
        quality: sent.quality,
        metadata,
    };
    add_line(&ctx, &user, change, line).await
}

/// `YYYY-MM-DD` of a day that exists. Other spellings of a date go to Python.
fn day(value: &Value) -> Option<String> {
    let text = value.as_str()?;
    let mut parts = text.split('-');
    let (year, month, day) = (parts.next()?, parts.next()?, parts.next()?);
    let digits = |part: &str, long: usize| part.len() == long && part.bytes().all(|b| b.is_ascii_digit());
    if parts.next().is_some() || !(digits(year, 4) && digits(month, 2) && digits(day, 2)) {
        return None;
    }
    let (year, month, day): (u32, u32, u32) = (year.parse().ok()?, month.parse().ok()?, day.parse().ok()?);
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    let last = match month {
        2 => 28 + u32::from(leap),
        4 | 6 | 9 | 11 => 30,
        1..=12 => 31,
        _ => return None,
    };
    (year > 0 && (1..=last).contains(&day)).then(|| text.to_owned())
}

pub struct EquipmentFuel {
    start: String,
    end: String,
}

impl Input for EquipmentFuel {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            start: fields.get("period_start", day)?.required()?,
            end: fields.get("period_end", day)?.required()?,
        })
    }
}

/// The logs of the machines that were rented to the project of the inventory.
const FILLS: &str = "SELECT f.id::text, coalesce(f.fuel_type, ''), coalesce(nullif(f.fuel_liters, 0), 0)::text \
     FROM oe_equipment_fuel_log f JOIN oe_equipment_rental r ON r.equipment_id = f.equipment_id \
     JOIN oe_carbon_inventory i ON i.project_id = r.project_id \
     WHERE i.id = $1 AND f.logged_at >= $2 AND f.logged_at <= $3 ORDER BY f.ctid, r.ctid";

/// The litres by fuel, in the order the fuels first appear.
fn add_fill(litres: &mut Vec<(String, Num)>, fuel: &str, quantity: &str) -> Result<(), Stop> {
    let name = if fuel.is_empty() { "diesel".to_owned() } else { fuel.to_lowercase() };
    let fuel = burnt(&name).0;
    let quantity = Num::read(quantity)?.ok_or(Stop::Forward("a fill without a number"))?;
    let at = litres.iter().position(|(held, _)| held == fuel).unwrap_or_else(|| {
        litres.push((fuel.to_owned(), Num::ZERO));
        litres.len() - 1
    });
    litres[at].1 = litres[at].1.plus(quantity)?;
    Ok(())
}

#[derive(serde::Serialize)]
struct Imported {
    created: bool,
    entry: Option<EmbodiedCarbonEntryResponse>,
}

pub async fn add_equipment_fuel(
    ctx: Ctx,
    user: Principal,
    sent: EquipmentFuel,
    mut change: Change,
) -> Result<Written, Stop> {
    let inventory = ctx.id("inventory_id")?.to_owned();
    may_book(&ctx, &user, &mut change, &inventory).await?;
    let fills: Vec<(String, String, String)> = sqlx::query_as(FILLS)
        .bind(&inventory)
        .bind(&sent.start)
        .bind(format!("{}T23:59:59", sent.end))
        .fetch_all(change.db())
        .await
        .map_err(failed)?;
    let (mut seen, mut litres) = (std::collections::BTreeSet::new(), Vec::new());
    for (id, fuel, quantity) in fills {
        if seen.insert(id) {
            add_fill(&mut litres, &fuel, &quantity)?;
        }
    }
    if litres.is_empty() {
        let reply = Reply::json(&Imported { created: false, entry: None })?;
        return Ok(done(change, reply));
    }
    let carbon = fuel_carbon(&litres)?;
    let metadata = serde_json::json!({
        "kind": "site_energy",
        "fuel_litres": written(&litres),
        "fuel_kg": carbon.to_string(),
        "electricity_kg": "0",
        "grid_factor_source": "user",
        "fuel_factor_source": COMBUSTION_SOURCE,
    });
    let Value::Object(record) = metadata else { return Err(Stop::Forward("metadata that is no record")) };
    let new = NewEmbodied {
        quality: "measured".to_owned(),
        element_ref: None,
        element: None,
        description: format!("Equipment fuel {} to {}", sent.start, sent.end),
        quantity: Num::ZERO,
        unit: "kWh".to_owned(),
        factor: None,
        factor_value: Num::ZERO,
        carbon,
        stage: "a5".to_owned(),
        source: "manual".to_owned(),
        confidence: None,
        metadata: record,
    };
    let id = add_embodied(&mut change, &inventory, &new, new.carbon).await?;
    // Python books the line first and names its fills afterwards.
    let mut named = new.metadata.clone();
    named.insert("source".to_owned(), "equipment_fuel_log".into());
    named.insert("fuel_log_ids".to_owned(), serde_json::json!(seen));
    sqlx::query("UPDATE oe_carbon_embodied_entry SET updated_at = clock_timestamp(), metadata = $2::text::json \
         WHERE id = $1")
        .bind(&id)
        .bind(dumped(&named))
        .execute(change.db())
        .await?;
    let mut row: EmbodiedCarbonEntryResponse = stored(&mut change, EMBODIED_ROW, &id).await?;
    row.quantity = amounted(new.quantity)?;
    row.factor_value_used = amounted(new.factor_value)?;
    row.carbon_kg = amounted(new.carbon)?;
    let reply = Reply::json(&Imported { created: true, entry: Some(row) })?.ordered_as(&named)?;
    Ok(done(change, reply))
}

const COMPANY_FILLS: &str = "SELECT coalesce(fuel_type, ''), coalesce(nullif(fuel_liters, 0), 0)::text \
     FROM oe_equipment_fuel_log WHERE logged_at LIKE $1 ORDER BY ctid";

pub async fn fleet_fuel(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let year = ask::required(ask::whole(&ctx, "year", 1990, 2100)?)?;
    let fills: Vec<(String, String)> =
        sqlx::query_as(COMPANY_FILLS).bind(format!("{year}-%")).fetch_all(change.db()).await.map_err(failed)?;
    let mut litres = Vec::new();
    for (fuel, quantity) in fills {
        add_fill(&mut litres, &fuel, &quantity)?;
    }
    let mut rows = Vec::new();
    for (fuel, quantity) in litres {
        let (_, factor, energy) = burnt(&fuel);
        let new = NewActivity {
            year: i32::try_from(year).map_err(|_| Stop::Forward("a year out of range"))?,
            scope: 1,
            category3: None,
            category: "fleet_fuel".to_owned(),
            description: format!("Fleet {fuel}"),
            amount: quantity,
            unit: "L".to_owned(),
            factor,
            factor_source: COMBUSTION_SOURCE.to_owned(),
            energy: quantity.times(energy)?,
            renewable: Num::ZERO,
            market: None,
            quality: "measured".to_owned(),
            project: None,
            carrier: String::new(),
            period: String::new(),
        };
        rows.push(add_activity(&mut change, &new, &user.id, "equipment").await?);
    }
    let reply = Reply::json(&rows)?.created();
    Ok(done(change, reply))
}

// Confirming a suggested reading, and booking a position of a bill.

/// The carriers with their scope, unit, kWh per unit and factor.
const CARRIERS: [(&str, i32, &str, Num, Num); 5] = [
    ("electricity", 2, "kWh", Num::new(1, 0), Num::new(380, 3)),
    ("district_heat", 2, "kWh", Num::new(1, 0), Num::new(180, 3)),
    ("natural_gas", 1, "kWh", Num::new(1, 0), Num::new(201, 3)),
    ("diesel", 1, "L", Num::new(100, 1), Num::new(266, 2)),
    ("heating_oil", 1, "L", Num::new(100, 1), Num::new(268, 2)),
];
const DEFAULTS_SOURCE: &str = "Generic combustion and grid defaults (2023), needs expert review per country";
const SUGGESTION: &str = "SELECT status, coalesce(created_by::text, ''), coalesce(carrier, ''), \
     activity_amount::text, coalesce(activity_unit, ''), coalesce(emission_factor, 0)::text \
     FROM oe_carbon_company_activity WHERE id = $1 FOR UPDATE";

pub struct Confirm {
    project: Option<String>,
    carrier: Option<String>,
    amount: Option<Num>,
    unit: Option<String>,
    period: Option<String>,
    factor: Option<Num>,
    source: String,
}

impl Input for Confirm {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.optional(),
            carrier: fields.get("carrier", text(0, 24))?.optional(),
            amount: fields.get("amount", unsigned)?.optional(),
            unit: fields.get("unit", text(0, 20))?.optional(),
            period: fields.get("period", period)?.optional(),
            factor: fields.get("emission_factor", unsigned)?.optional(),
            source: fields.get("factor_source", text(0, 255))?.or(String::new())?,
        })
    }
}

pub async fn confirm_activity(ctx: Ctx, user: Principal, sent: Confirm, mut change: Change) -> Result<Written, Stop> {
    if let Some(project) = &sent.project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let id = ctx.id("activity_id")?.to_owned();
    let row: Option<(String, String, String, String, String, String)> =
        sqlx::query_as(SUGGESTION).bind(&id).fetch_optional(change.db()).await.map_err(failed)?;
    let Some((status, owner, carried, amount, unit, factor)) = row else {
        return Err(Stop::Forward("Python words the missing activity"));
    };
    if !user.is_admin() && owner != user.id {
        return Err(Stop::Forward("Python words the missing activity"));
    }
    if status != "suggested" {
        return Err(Stop::Forward("Python refuses what is not suggested"));
    }
    let number = |text: &str| Num::read(text)?.ok_or(Stop::Forward("a reading without a number"));
    let filled = |value: Option<String>| value.filter(|value| !value.is_empty());
    let mut factor = number(&factor)?;
    let mut source = None;
    if let Some(sent_factor) = sent.factor {
        factor = sent_factor;
        source = Some(if sent.source.is_empty() { "Confirmed by user".to_owned() } else { sent.source });
    }
    let carrier = filled(sent.carrier).unwrap_or_else(|| carried.clone());
    let mut amount = match sent.amount {
        Some(amount) => amount,
        None => number(&amount)?,
    };
    let mut unit = filled(sent.unit).unwrap_or(unit);
    // The factor of the old carrier does not carry over.
    let reset = carrier != carried && sent.factor.is_none();
    if reset {
        factor = Num::ZERO;
    }
    let Some(&(_, scope, canon, per_unit, usual)) = CARRIERS.iter().find(|known| known.0 == carrier) else {
        return Err(Stop::Forward("Python words the unknown carrier"));
    };
    if amount.is_negative() {
        return Err(Stop::Forward("Python refuses a negative amount"));
    }
    if unit == "MWh" && canon == "kWh" {
        amount = amount.times(Num::new(1000, 0))?;
        "kWh".clone_into(&mut unit);
    }
    if carrier == "natural_gas" && unit == "m3" {
        amount = amount.times(Num::new(103, 1))?;
        "kWh".clone_into(&mut unit);
    }
    if unit != canon {
        return Err(Stop::Forward("Python words the unit that does not fit"));
    }
    let energy = amount.times(per_unit)?;
    let mut rated = sent.factor.is_some() || reset;
    if factor.is_zero() {
        factor = usual;
        source = Some(DEFAULTS_SOURCE.to_owned());
        rated = true;
    }
    let co2e = amount.times(factor)?;
    sqlx::query(
        "UPDATE oe_carbon_company_activity SET updated_at = clock_timestamp(), carrier = $2, scope = $3, \
         category = $2, activity_amount = $4::text::numeric, activity_unit = $5, energy_kwh = $6::text::numeric, \
         emission_factor = $7::text::numeric, factor_source = coalesce($8, factor_source), \
         co2e_kg = $9::text::numeric, status = 'confirmed', confirmed_by = $10, data_quality = 'measured', \
         project_id = coalesce($11, project_id), period = coalesce($12, period), \
         reporting_year = coalesce($13, reporting_year) WHERE id = $1",
    )
    .bind(&id)
    .bind(&carrier)
    .bind(scope)
    .bind(amount.to_string())
    .bind(&unit)
    .bind(energy.to_string())
    .bind(factor.to_string())
    .bind(source)
    .bind(co2e.to_string())
    .bind(&user.id)
    .bind(&sent.project)
    .bind(sent.period.as_deref().filter(|period| !period.is_empty()))
    .bind(sent.period.as_deref().and_then(|period| period.get(..4)?.parse::<i32>().ok()))
    .execute(change.db())
    .await?;
    let mut row: ActivityOut = stored(&mut change, ACTIVITY_ROW, &id).await?;
    row.activity_amount = amounted(amount)?;
    row.energy_kwh = amounted(energy)?;
    row.co2e_kg = amounted(co2e)?;
    if rated {
        row.emission_factor = amounted(factor)?;
    }
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

/// `str()` of a number as it came in the body.
fn as_written(value: &Value) -> Option<(Num, String)> {
    let number = amount(value)?;
    let text = match value {
        Value::String(text) => text.clone(),
        other => other.to_string(),
    };
    Some((number, text))
}

pub struct Assignment {
    position: String,
    factor: String,
    quantity: Num,
    unit: String,
    stage: Option<String>,
    density: Option<(Num, String)>,
}

fn words(value: &Value) -> Option<String> {
    value.as_str().map(str::to_owned)
}

impl Input for Assignment {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            position: fields.get("boq_position_id", id)?.required()?,
            factor: fields.get("material_factor_id", id)?.required()?,
            quantity: fields.get("quantity", amount)?.required()?,
            unit: fields.get("quantity_unit", words)?.required()?,
            stage: fields.get("stage", words)?.optional(),
            density: fields.get("density_kg_per_m3", as_written)?.optional(),
        })
    }
}

const FACTOR_OF: &str = "SELECT f.unit_for_factor, f.manual_override_factor::text, f.epd_id IS NOT NULL, d.id IS NOT NULL, \
     coalesce(nullif(d.gwp_a1a3, 0), 0)::text FROM oe_carbon_material_factor f \
     LEFT JOIN oe_carbon_epd_record d ON d.id = f.epd_id WHERE f.id = $1";

#[derive(serde::Serialize)]
struct Assigned<'a> {
    id: &'a str,
    inventory_id: &'a str,
    element_ref: &'a str,
    stage: &'a str,
    carbon_kg: &'a str,
}

pub async fn assign_boq_position(
    ctx: Ctx,
    user: Principal,
    sent: Assignment,
    mut change: Change,
) -> Result<Written, Stop> {
    if sent.unit.is_empty() {
        return Err(Stop::Forward("Python asks for the quantity and its unit"));
    }
    let inventory = ctx.id("inventory_id")?.to_owned();
    may_book(&ctx, &user, &mut change, &inventory).await?;
    let found: Option<(String, Option<String>, bool, bool, String)> =
        sqlx::query_as(FACTOR_OF).bind(&sent.factor).fetch_optional(change.db()).await.map_err(failed)?;
    let refused = || Stop::Forward("Python words the refused assignment");
    let (factor_unit, manual, linked, declared, weight) = found.ok_or_else(refused)?;
    let value = match manual {
        Some(value) => value,
        None if linked && declared => weight,
        None => return Err(refused()),
    };
    let value = Num::read(&value)?.ok_or_else(refused)?;
    let stage = sent.stage.filter(|stage| !stage.is_empty()).unwrap_or_else(|| "a1a3".to_owned());
    let stage = stage.trim().to_lowercase().replace(' ', "");
    if !crate::register::STAGES.contains(&stage.as_str()) || sent.quantity.is_negative() || value.is_negative() {
        return Err(refused());
    }
    let density = sent.density.as_ref().map(|(number, _)| *number);
    let carbon = converted(sent.quantity, &sent.unit, &factor_unit, density)?.ok_or_else(refused)?.times(value)?;
    let element_ref = format!("boq:{}", sent.position);
    let metadata = serde_json::json!({
        "boq_position_id": sent.position,
        "density_kg_per_m3": sent.density.map(|(_, text)| text),
    });
    let Value::Object(metadata) = metadata else { return Err(refused()) };
    let new = NewEmbodied {
        quality: "calculated".to_owned(),
        element_ref: Some(element_ref.clone()),
        element: None,
        description: format!("BOQ position {}", sent.position),
        quantity: sent.quantity,
        unit: sent.unit,
        factor: Some(sent.factor),
        factor_value: value,
        carbon,
        stage: stage.clone(),
        source: "boq_derived".to_owned(),
        confidence: None,
        metadata,
    };
    let id = add_embodied(&mut change, &inventory, &new, carbon).await?;
    let carbon = carbon.to_string();
    let reply = Reply::json(&Assigned {
        id: &id,
        inventory_id: &inventory,
        element_ref: &element_ref,
        stage: &stage,
        carbon_kg: &carbon,
    })?;
    let event = Event {
        name: "carbon.boq_position.assigned",
        source_module: "carbon",
        object: format!("carbon_inventory:{inventory}"),
        data: serde_json::json!({
            "inventory_id": inventory,
            "boq_position_id": sent.position,
            "embodied_entry_id": id,
            "stage": stage,
            "carbon_kg": carbon,
        }),
    };
    Ok(change.done(reply, History::Silent("carbon keeps no history"), Events::Send(vec![event])))
}
