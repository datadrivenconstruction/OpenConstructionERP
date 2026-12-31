//! Phases, blocks and units: added, changed, removed, reserved, and held back from sale.

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Update,
    Written,
    body::{id, list, stripped},
    json, new_id,
    num::Num,
    stored::{Id, Record},
};
use serde::Serialize;
use serde_json::{Value, json as object};

use crate::{allowed, common::*, of, record, records::*, registers::PLOT, registers::all};

const PHASE: &str = all!(phase_response, "oe_property_dev_phase", "WHERE t.id = $1");
const BLOCK: &str = all!(block_response, "oe_property_dev_block", "WHERE t.id = $1");

const PLOT_STATUSES: [&str; 8] =
    ["planned", "reserved", "under_construction", "ready", "sold", "handed_over", "held", "blocked"];
const PHASE_STATUSES: [&str; 3] = ["planned", "under_construction", "completed"];
const BLOCK_STATUSES: [&str; 3] = ["planned", "under_construction", "handed_over"];

/// What keeps a unit in the register: a contract past draft, money paid or waived, a deposit, a
/// handover that took place, or a warranty claim.
const HELD_PLOT: &str = "SELECT EXISTS (SELECT 1 FROM oe_property_dev_sales_contract \
     WHERE plot_id = $1 AND status <> 'draft') \
     OR EXISTS (SELECT 1 FROM oe_property_dev_instalment i \
     JOIN oe_property_dev_payment_schedule s ON s.id = i.schedule_id \
     JOIN oe_property_dev_sales_contract c ON c.id = s.sales_contract_id \
     WHERE c.plot_id = $1 AND (i.amount_paid > 0 OR i.status IN ('paid', 'waived'))) \
     OR EXISTS (SELECT 1 FROM oe_property_dev_reservation WHERE plot_id = $1 AND deposit_amount > 0) \
     OR EXISTS (SELECT 1 FROM oe_property_dev_handover \
     WHERE plot_id = $1 AND (completed_at IS NOT NULL OR keys_handed_over_at IS NOT NULL)) \
     OR EXISTS (SELECT 1 FROM oe_property_dev_warranty_claim WHERE plot_id = $1)";

pub fn declare(module: Module) -> Module {
    let (create, update, delete) = ("property_dev.create", "property_dev.update", "property_dev.delete");
    let owned = "property_dev.owner_scoped_delete";
    module
        .write_body(
            "create_phase",
            Method::POST,
            "/api/v1/property-dev/phases/",
            Access::Permission(create),
            State::On,
            create_phase,
        )
        .write_body(
            "update_phase",
            Method::PATCH,
            "/api/v1/property-dev/phases/{phase_id}",
            record(update),
            State::On,
            update_phase,
        )
        .write(
            "delete_phase",
            Method::DELETE,
            "/api/v1/property-dev/phases/{phase_id}",
            record(owned),
            State::On,
            delete_phase,
        )
        .write_body(
            "create_block",
            Method::POST,
            "/api/v1/property-dev/blocks/",
            Access::Permission(create),
            State::On,
            create_block,
        )
        .write_body(
            "update_block",
            Method::PATCH,
            "/api/v1/property-dev/blocks/{block_id}",
            record(update),
            State::On,
            update_block,
        )
        .write(
            "delete_block",
            Method::DELETE,
            "/api/v1/property-dev/blocks/{block_id}",
            record(owned),
            State::On,
            delete_block,
        )
        .write_body(
            "create_plot",
            Method::POST,
            "/api/v1/property-dev/plots/",
            Access::Permission(create),
            State::On,
            create_plot,
        )
        .write_body(
            "update_plot",
            Method::PATCH,
            "/api/v1/property-dev/plots/{plot_id}",
            record(update),
            State::On,
            update_plot,
        )
        .write(
            "delete_plot",
            Method::DELETE,
            "/api/v1/property-dev/plots/{plot_id}",
            record(owned),
            State::On,
            delete_plot,
        )
        .write_body(
            "reserve_plot",
            Method::POST,
            "/api/v1/property-dev/plots/{plot_id}/reserve",
            record("property_dev.reserve_plot"),
            State::On,
            reserve_plot,
        )
        .write_body(
            "inventory_map_bulk_hold",
            Method::POST,
            "/api/v1/property-dev/developments/{dev_id}/inventory-map/bulk-hold/",
            record(delete),
            State::On,
            bulk_hold,
        )
        .write_body(
            "inventory_map_bulk_release",
            Method::POST,
            "/api/v1/property-dev/developments/{dev_id}/inventory-map/bulk-release/",
            record(delete),
            State::On,
            bulk_release,
        )
}

/// `dict[str, Any] | None` of a column that takes no `null`.
fn merged(fields: &Fields) -> Result<Option<Record>, Stop> {
    filled(fields.get("metadata", meta)?)
}

// Phases.

struct NewPhase {
    development: String,
    code: String,
    name: String,
    sequence: i32,
    start: Option<String>,
    end: Option<String>,
    status: String,
    metadata: Record,
}

impl Input for NewPhase {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let new = Self {
            development: fields.get("development_id", id)?.required()?,
            code: fields.get("code", stripped(1, 50))?.required()?,
            name: fields.get("name", words(255))?.or(String::new())?,
            sequence: fields.get("sequence", count(0, i32::MAX))?.or(0)?,
            start: fields.get("planned_start", dated)?.optional(),
            end: fields.get("planned_end", dated)?.optional(),
            status: fields.get("status", choice(&PHASE_STATUSES))?.or("planned".into())?,
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        };
        if new.start.as_ref().zip(new.end.as_ref()).is_some_and(|(start, end)| start > end) {
            return Err(REFUSED);
        }
        Ok(new)
    }
}

async fn create_phase(ctx: Ctx, user: Principal, new: NewPhase, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::DEVELOPMENT, &new.development).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_phase (id, created_at, updated_at, development_id, code, name, sequence, \
         planned_start, planned_end, status, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.development)
    .bind(&new.code)
    .bind(&new.name)
    .bind(new.sequence)
    .bind(&new.start)
    .bind(&new.end)
    .bind(&new.status)
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let row: PhaseResponse = stored(&mut change, PHASE, &id).await?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

struct PhaseChange {
    name: Option<String>,
    sequence: Option<i32>,
    start: Option<Option<String>>,
    end: Option<Option<String>>,
    status: Option<String>,
    metadata: Option<Record>,
}

impl Input for PhaseChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", words(255))?)?,
            sequence: filled(fields.get("sequence", count(0, i32::MAX))?)?,
            start: fields.get("planned_start", dated)?.sent(),
            end: fields.get("planned_end", dated)?.sent(),
            status: filled(fields.get("status", choice(&PHASE_STATUSES))?)?,
            metadata: merged(fields)?,
        })
    }
}

async fn update_phase(ctx: Ctx, user: Principal, sent: PhaseChange, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "phase_id", of::PHASE).await?;
    hold(&mut change, lock!("oe_property_dev_phase"), id).await?;
    let before: PhaseResponse = stored(&mut change, PHASE, id).await?;
    let mut update = Update::new("oe_property_dev_phase");
    put(&mut update, "name", sent.name, "");
    put(&mut update, "sequence", sent.sequence, "");
    put(&mut update, "planned_start", sent.start, "");
    put(&mut update, "planned_end", sent.end, "");
    put(&mut update, "status", sent.status, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<PhaseResponse>(change, update, PHASE, id).await
}

async fn delete_phase(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "phase_id", of::PHASE).await?;
    remove(change, lock!("oe_property_dev_phase"), "DELETE FROM oe_property_dev_phase WHERE id = $1", id).await
}

// Blocks.

/// A JSON column that takes `null`, which Python stores as the JSON value.
fn object_or_null(value: Option<Record>) -> String {
    json::dumps(&value.map_or(Value::Null, Value::Object))
}

struct NewBlock {
    phase: String,
    code: String,
    name: String,
    levels: i32,
    units: i32,
    orientation: Option<String>,
    geo: Option<Record>,
    status: String,
    metadata: Record,
}

impl Input for NewBlock {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            phase: fields.get("phase_id", id)?.required()?,
            code: fields.get("code", stripped(1, 50))?.required()?,
            name: fields.get("name", words(255))?.or(String::new())?,
            levels: fields.get("levels_count", count(1, 400))?.or(1)?,
            units: fields.get("units_per_level", count(1, 200))?.or(1)?,
            orientation: fields.get("orientation", words(16))?.optional(),
            geo: fields.get("geo_coordinates", meta)?.optional(),
            status: fields.get("status", choice(&BLOCK_STATUSES))?.or("planned".into())?,
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

async fn create_block(ctx: Ctx, user: Principal, new: NewBlock, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::PHASE, &new.phase).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_block (id, created_at, updated_at, phase_id, code, name, levels_count, \
         units_per_level, orientation, geo_coordinates, status, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8::text::json, $9, $10::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.phase)
    .bind(&new.code)
    .bind(&new.name)
    .bind(new.levels)
    .bind(new.units)
    .bind(&new.orientation)
    .bind(object_or_null(new.geo))
    .bind(&new.status)
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let row: BlockResponse = stored(&mut change, BLOCK, &id).await?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

struct BlockChange {
    name: Option<String>,
    levels: Option<i32>,
    units: Option<i32>,
    orientation: Option<Option<String>>,
    geo: Option<Option<Record>>,
    status: Option<String>,
    metadata: Option<Record>,
}

impl Input for BlockChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", words(255))?)?,
            levels: filled(fields.get("levels_count", count(1, 400))?)?,
            units: filled(fields.get("units_per_level", count(1, 200))?)?,
            orientation: fields.get("orientation", words(16))?.sent(),
            geo: fields.get("geo_coordinates", meta)?.sent(),
            status: filled(fields.get("status", choice(&BLOCK_STATUSES))?)?,
            metadata: merged(fields)?,
        })
    }
}

async fn update_block(ctx: Ctx, user: Principal, sent: BlockChange, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "block_id", of::BLOCK).await?;
    hold(&mut change, lock!("oe_property_dev_block"), id).await?;
    let before: BlockResponse = stored(&mut change, BLOCK, id).await?;
    let mut update = Update::new("oe_property_dev_block");
    put(&mut update, "name", sent.name, "");
    put(&mut update, "levels_count", sent.levels, "");
    put(&mut update, "units_per_level", sent.units, "");
    put(&mut update, "orientation", sent.orientation, "");
    put(&mut update, "geo_coordinates", sent.geo.map(object_or_null), "::text::json");
    put(&mut update, "status", sent.status, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<BlockResponse>(change, update, BLOCK, id).await
}

async fn delete_block(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "block_id", of::BLOCK).await?;
    remove(change, lock!("oe_property_dev_block"), "DELETE FROM oe_property_dev_block WHERE id = $1", id).await
}

// Units.

/// The fields a new unit and a changed one share.
struct Unit {
    house_type: Option<Option<String>>,
    variant: Option<Option<String>>,
    label: Option<Option<String>>,
    block: Option<Option<String>>,
    level: Option<Option<i32>>,
    position: Option<Option<String>>,
    orientation: Option<Option<String>>,
    view: Option<Option<String>>,
    garden: Option<Option<Num>>,
    balcony: Option<Option<Num>>,
    storage: Option<Option<Num>>,
    sun: Option<Option<Num>>,
    deadline: Option<Option<String>>,
}

impl Unit {
    fn read(fields: &Fields) -> Result<Self, Stop> {
        let sun = |value: &Value| price(4, 2)(value).filter(|_| around(24, 4, 2)(value).is_some());
        Ok(Self {
            house_type: fields.get("house_type_id", id)?.sent(),
            variant: fields.get("house_type_variant_id", id)?.sent(),
            label: fields.get("house_type_label", words(120))?.sent(),
            block: fields.get("block_id", id)?.sent(),
            level: fields.get("level_in_block", count(-10, 200))?.sent(),
            position: fields.get("position_on_floor", words(40))?.sent(),
            orientation: fields.get("orientation", words(16))?.sent(),
            view: fields.get("view_type", words(40))?.sent(),
            garden: fields.get("garden_area_m2", price(18, 2))?.sent(),
            balcony: fields.get("balcony_area_m2", price(18, 2))?.sent(),
            storage: fields.get("storage_area_m2", price(18, 2))?.sent(),
            sun: fields.get("sun_exposure_hours", sun)?.sent(),
            deadline: fields.get("reservation_deadline", dated)?.sent(),
        })
    }
}

fn percent_done(value: &Value) -> Option<Num> {
    price(5, 2)(value).filter(|_| around(100, 5, 2)(value).is_some())
}

struct NewPlot {
    development: String,
    number: String,
    area: Num,
    bedrooms: i32,
    bathrooms: i32,
    parking: i32,
    price: Num,
    currency: String,
    status: String,
    done: Num,
    metadata: Record,
    unit: Unit,
}

impl Input for NewPlot {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            development: fields.get("development_id", id)?.required()?,
            number: fields.get("plot_number", stripped(1, 50))?.required()?,
            area: fields.get("area_m2", price(18, 2))?.or(Num::ZERO)?,
            bedrooms: fields.get("bedrooms", count(0, 20))?.or(0)?,
            bathrooms: fields.get("bathrooms", count(0, 20))?.or(0)?,
            parking: fields.get("parking_spaces", count(0, 20))?.or(0)?,
            price: fields.get("price_base", price(18, 2))?.or(Num::ZERO)?,
            currency: fields.get("currency", words(8))?.or(String::new())?,
            status: fields.get("status", choice(&PLOT_STATUSES))?.or("planned".into())?,
            done: fields.get("construction_status_percent", percent_done)?.or(Num::ZERO)?,
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
            unit: Unit::read(fields)?,
        })
    }
}

async fn create_plot(ctx: Ctx, user: Principal, new: NewPlot, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::DEVELOPMENT, &new.development).await?;
    let id = new_id();
    let unit = new.unit;
    let (garden, balcony) = (unit.garden.flatten(), unit.balcony.flatten());
    let (storage, sun) = (unit.storage.flatten(), unit.sun.flatten());
    sqlx::query(
        "INSERT INTO oe_property_dev_plot (id, created_at, updated_at, development_id, plot_number, house_type_id, \
         house_type_variant_id, house_type_label, block_id, level_in_block, position_on_floor, orientation, \
         view_type, area_m2, garden_area_m2, balcony_area_m2, storage_area_m2, bedrooms, bathrooms, \
         parking_spaces, sun_exposure_hours, price_base, computed_price, currency, status, reservation_deadline, \
         construction_status_percent, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12::text::numeric, $13::text::numeric, \
         $14::text::numeric, $15::text::numeric, $16, $17, $18, $19::text::numeric, $20::text::numeric, NULL, $21, \
         $22, $23, $24::text::numeric, $25::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.development)
    .bind(&new.number)
    .bind(unit.house_type.flatten())
    .bind(unit.variant.flatten())
    .bind(unit.label.flatten())
    .bind(unit.block.flatten())
    .bind(unit.level.flatten())
    .bind(unit.position.flatten())
    .bind(unit.orientation.flatten())
    .bind(unit.view.flatten())
    .bind(new.area.to_string())
    .bind(text_of(garden))
    .bind(text_of(balcony))
    .bind(text_of(storage))
    .bind(new.bedrooms)
    .bind(new.bathrooms)
    .bind(new.parking)
    .bind(text_of(sun))
    .bind(new.price.to_string())
    .bind(&new.currency)
    .bind(&new.status)
    .bind(unit.deadline.flatten())
    .bind(new.done.to_string())
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let mut row: PlotResponse = stored(&mut change, PLOT, &id).await?;
    row.area_m2 = amounted(new.area)?;
    row.garden_area_m2 = shown(garden)?;
    row.balcony_area_m2 = shown(balcony)?;
    row.storage_area_m2 = shown(storage)?;
    row.sun_exposure_hours = shown(sun)?;
    row.price_base = amounted(new.price)?;
    row.construction_status_percent = amounted(new.done)?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

struct PlotChange {
    area: Option<Num>,
    bedrooms: Option<i32>,
    bathrooms: Option<i32>,
    parking: Option<i32>,
    price: Option<Num>,
    computed: Option<Option<Num>>,
    currency: Option<String>,
    status: Option<String>,
    done: Option<Num>,
    metadata: Option<Record>,
    unit: Unit,
}

impl Input for PlotChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            area: filled(fields.get("area_m2", price(18, 2))?)?,
            bedrooms: filled(fields.get("bedrooms", count(0, 20))?)?,
            bathrooms: filled(fields.get("bathrooms", count(0, 20))?)?,
            parking: filled(fields.get("parking_spaces", count(0, 20))?)?,
            price: filled(fields.get("price_base", price(18, 2))?)?,
            computed: fields.get("computed_price", price(18, 2))?.sent(),
            currency: filled(fields.get("currency", words(8))?)?,
            status: filled(fields.get("status", choice(&PLOT_STATUSES))?)?,
            done: filled(fields.get("construction_status_percent", percent_done)?)?,
            metadata: merged(fields)?,
            unit: Unit::read(fields)?,
        })
    }
}

/// `_PLOT_TRANSITIONS`.
fn may_become(current: &str, next: &str) -> bool {
    let allowed: &[&str] = match current {
        "planned" => &["reserved", "under_construction", "ready", "held", "blocked"],
        "reserved" => &["planned", "under_construction", "ready", "sold"],
        "under_construction" => &["ready", "reserved"],
        "ready" => &["reserved", "sold", "under_construction", "held", "blocked"],
        "sold" => &["handed_over"],
        "held" | "blocked" => &["planned"],
        _ => &[],
    };
    current == next || allowed.contains(&next)
}

async fn update_plot(ctx: Ctx, user: Principal, sent: PlotChange, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "plot_id", of::PLOT).await?;
    hold(&mut change, lock!("oe_property_dev_plot"), id).await?;
    let before: PlotResponse = stored(&mut change, PLOT, id).await?;
    if sent.status.as_deref().is_some_and(|next| !may_become(&before.status, next)) {
        return Err(REFUSED);
    }
    let unit = sent.unit;
    let number = |value: Option<Option<Num>>| value.map(text_of);
    let mut update = Update::new("oe_property_dev_plot");
    put(&mut update, "house_type_id", unit.house_type, "");
    put(&mut update, "house_type_variant_id", unit.variant, "");
    put(&mut update, "house_type_label", unit.label, "");
    put(&mut update, "block_id", unit.block, "");
    put(&mut update, "level_in_block", unit.level, "");
    put(&mut update, "position_on_floor", unit.position, "");
    put(&mut update, "orientation", unit.orientation, "");
    put(&mut update, "view_type", unit.view, "");
    put(&mut update, "area_m2", text_of(sent.area), "::text::numeric");
    put(&mut update, "garden_area_m2", number(unit.garden), "::text::numeric");
    put(&mut update, "balcony_area_m2", number(unit.balcony), "::text::numeric");
    put(&mut update, "storage_area_m2", number(unit.storage), "::text::numeric");
    put(&mut update, "bedrooms", sent.bedrooms, "");
    put(&mut update, "bathrooms", sent.bathrooms, "");
    put(&mut update, "parking_spaces", sent.parking, "");
    put(&mut update, "sun_exposure_hours", number(unit.sun), "::text::numeric");
    put(&mut update, "price_base", text_of(sent.price), "::text::numeric");
    put(&mut update, "computed_price", number(sent.computed), "::text::numeric");
    put(&mut update, "currency", sent.currency, "");
    put(&mut update, "status", sent.status, "");
    put(&mut update, "reservation_deadline", unit.deadline, "");
    put(&mut update, "construction_status_percent", text_of(sent.done), "::text::numeric");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<PlotResponse>(change, update, PLOT, id).await
}

async fn delete_plot(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "plot_id", of::PLOT).await?;
    hold(&mut change, lock!("oe_property_dev_plot"), id).await?;
    if says(&mut change, HELD_PLOT, id).await? {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_property_dev_plot WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

struct Reservation {
    buyer: Option<String>,
    name: String,
    email: String,
    phone: Option<String>,
    language: String,
    deadline: Option<String>,
    metadata: Record,
}

impl Input for Reservation {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            buyer: fields.get("buyer_id", id)?.optional(),
            name: fields.get("full_name", words(255))?.or(String::new())?,
            email: fields.get("email", words(255))?.or(String::new())?,
            phone: fields.get("phone", words(40))?.optional(),
            language: fields.get("language", words(10))?.or("en".into())?,
            deadline: fields.get("reservation_deadline", dated)?.optional(),
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

#[derive(sqlx::FromRow)]
struct Wanted {
    development_id: Id,
    plot_id: Option<Id>,
    status: String,
}

async fn reserve_plot(ctx: Ctx, user: Principal, sent: Reservation, mut change: Change) -> Result<Written, Stop> {
    let plot = mine_at(&ctx, &user, "plot_id", of::PLOT).await?;
    // Not `FOR UPDATE`: a buyer being changed to name this unit is locked first and would deadlock.
    hold(&mut change, "SELECT 1 FROM oe_property_dev_plot WHERE id = $1 FOR NO KEY UPDATE", plot).await?;
    let before: PlotResponse = stored(&mut change, PLOT, plot).await?;
    if !["planned", "ready", "under_construction"].contains(&before.status.as_str()) {
        return Err(REFUSED);
    }
    let there: Vec<Id> = sqlx::query_scalar("SELECT id FROM oe_property_dev_buyer WHERE plot_id = $1 LIMIT 2")
        .bind(plot)
        .fetch_all(change.db())
        .await
        .map_err(oe_core::stored::failed)?;
    let free = match (there.as_slice(), &sent.buyer) {
        ([], _) => true,
        ([one], Some(buyer)) => one.0 == *buyer,
        _ => false,
    };
    if !free {
        return Err(REFUSED);
    }
    match &sent.buyer {
        Some(buyer) => {
            let wanted: Option<Wanted> = sqlx::query_as(
                "SELECT development_id, plot_id, status FROM oe_property_dev_buyer WHERE id = $1 FOR UPDATE",
            )
            .bind(buyer)
            .fetch_optional(change.db())
            .await
            .map_err(oe_core::stored::failed)?;
            let wanted = wanted.ok_or(REFUSED)?;
            if wanted.development_id.0 != before.development_id.0
                || !["lead", "reserved"].contains(&wanted.status.as_str())
            {
                return Err(REFUSED);
            }
            // The unit this buyer had before is free again.
            if let Some(old) = wanted.plot_id.filter(|old| old.0 != plot) {
                sqlx::query(
                    "UPDATE oe_property_dev_plot SET status = 'planned', reservation_deadline = NULL, \
                     updated_at = clock_timestamp() WHERE id = $1 AND status = 'reserved'",
                )
                .bind(old.0)
                .execute(change.db())
                .await?;
            }
            sqlx::query(
                "UPDATE oe_property_dev_buyer SET plot_id = $2, status = 'reserved', \
                 updated_at = clock_timestamp() WHERE id = $1",
            )
            .bind(buyer)
            .bind(plot)
            .execute(change.db())
            .await?;
        }
        None => {
            sqlx::query(
                "INSERT INTO oe_property_dev_buyer (id, created_at, updated_at, development_id, plot_id, full_name, \
                 email, phone, language, status, contract_value, currency, deposit_amount, deposit_forfeited, \
                 deposit_refunded, jurisdiction, cancelled_reason, metadata) \
                 SELECT $1, t, t, $2, $3, $4, $5, $6, $7, 'reserved', 0, '', 0, 0, 0, '', '', $8::text::json \
                 FROM clock_timestamp() t",
            )
            .bind(new_id())
            .bind(&before.development_id.0)
            .bind(plot)
            .bind(&sent.name)
            .bind(&sent.email)
            .bind(&sent.phone)
            .bind(&sent.language)
            .bind(dumped(sent.metadata))
            .execute(change.db())
            .await?;
        }
    }
    let mut update = Update::new("oe_property_dev_plot");
    update.put("status", "reserved", "");
    update.put("reservation_deadline", sent.deadline, "");
    changed::<PlotResponse>(change, update, PLOT, plot).await
}

// Holding units back from sale, and letting them go.

struct Holding {
    plots: Vec<String>,
    reason: String,
    until: Option<String>,
}

fn plot_ids(fields: &Fields) -> Result<Vec<String>, Stop> {
    let mut plots = fields.get("plot_ids", list(1, 500, id))?.required()?;
    let mut seen = std::collections::HashSet::new();
    plots.retain(|plot| seen.insert(plot.clone()));
    Ok(plots)
}

impl Input for Holding {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            plots: plot_ids(fields)?,
            reason: fields.get("hold_reason", words(500))?.or(String::new())?,
            until: fields.get("hold_until", dated)?.optional(),
        })
    }
}

struct Release(Vec<String>);

impl Input for Release {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        plot_ids(fields).map(Self)
    }
}

#[derive(Serialize)]
struct Bulk {
    updated_count: usize,
    skipped_count: usize,
    updated_plot_ids: Vec<String>,
    skipped: Vec<Value>,
}

#[derive(sqlx::FromRow)]
struct Held {
    status: String,
    metadata: String,
}

// Only units of the development are locked, and as an `UPDATE` does, so a buyer can still name one.
const HELD: &str = "SELECT status, metadata::text AS metadata FROM oe_property_dev_plot \
     WHERE id = $1 AND development_id = $2 FOR NO KEY UPDATE";

async fn unit(change: &mut Change, plot: &str, development: &str) -> Result<Option<Held>, Stop> {
    sqlx::query_as(HELD).bind(plot).bind(development).fetch_optional(change.db()).await.map_err(oe_core::stored::failed)
}

/// The metadata of a unit as a record, from the text of the column.
fn metadata_of(text: &str) -> Result<Record, Stop> {
    match serde_json::from_str(text) {
        Ok(Value::Object(fields)) => Ok(fields),
        Ok(Value::Null) => Ok(Record::new()),
        _ => Err(Stop::Forward("metadata that is no record")),
    }
}

async fn restate(change: &mut Change, plot: &str, status: &'static str, metadata: Record) -> Result<(), Stop> {
    let mut update = Update::new("oe_property_dev_plot");
    update.put("status", status, "");
    update.put("metadata", dumped(metadata), "::text::json");
    update.run(plot, change.db()).await?;
    Ok(())
}

/// The answer, and the one row of the development when a unit moved.
fn bulk(
    change: Change,
    development: &str,
    action: &'static str,
    reason: String,
    extra: Option<(&str, Value)>,
    updated: Vec<String>,
    skipped: Vec<Value>,
) -> Result<Written, Stop> {
    let history = if updated.is_empty() {
        History::Silent("Python logs nothing when no unit moved")
    } else {
        let mut metadata = Record::new();
        metadata.insert("plot_count".into(), updated.len().into());
        metadata.insert("plot_ids".into(), updated.clone().into());
        if let Some((key, value)) = extra {
            metadata.insert(key.into(), value);
        }
        History::Rows(vec![Activity {
            entity_type: "property_dev_development",
            entity_id: development.to_owned(),
            action,
            module: None,
            metadata,
        }])
        .because(reason)
    };
    let reply = Reply::json(&Bulk {
        updated_count: updated.len(),
        skipped_count: skipped.len(),
        updated_plot_ids: updated,
        skipped,
    })?;
    Ok(change.done(reply, history, Events::Silent("Python publishes no event")))
}

fn left(plot: &str, reason: &str) -> Value {
    object!({"plot_id": plot, "reason": reason})
}

async fn bulk_hold(ctx: Ctx, user: Principal, sent: Holding, mut change: Change) -> Result<Written, Stop> {
    let development = mine_at(&ctx, &user, "dev_id", of::DEVELOPMENT).await?;
    let at = change.now().await?.replace('Z', "+00:00");
    let (mut updated, mut skipped) = (Vec::new(), Vec::new());
    for plot in sent.plots {
        let found = unit(&mut change, &plot, development).await?;
        let Some(found) = found else {
            skipped.push(left(&plot, "not_in_development"));
            continue;
        };
        if found.status == "held" {
            skipped.push(left(&plot, "already_held"));
            continue;
        }
        if !["planned", "ready"].contains(&found.status.as_str()) {
            return Err(REFUSED);
        }
        let mut metadata = metadata_of(&found.metadata)?;
        metadata.insert(
            "hold".into(),
            object!({"reason": sent.reason, "until": sent.until, "held_by": user.id, "held_at": at}),
        );
        restate(&mut change, &plot, "held", metadata).await?;
        updated.push(plot);
    }
    let reason = if sent.reason.is_empty() { "bulk_hold".to_owned() } else { sent.reason };
    let until = Value::String(sent.until.unwrap_or_default());
    bulk(change, development, "inventory_map.bulk_hold", reason, Some(("hold_until", until)), updated, skipped)
}

async fn bulk_release(ctx: Ctx, user: Principal, sent: Release, mut change: Change) -> Result<Written, Stop> {
    let development = mine_at(&ctx, &user, "dev_id", of::DEVELOPMENT).await?;
    let (mut updated, mut skipped) = (Vec::new(), Vec::new());
    for plot in sent.0 {
        let found = unit(&mut change, &plot, development).await?;
        let Some(found) = found else {
            skipped.push(left(&plot, "not_in_development"));
            continue;
        };
        if found.status != "held" {
            skipped.push(left(&plot, "not_held"));
            continue;
        }
        let mut metadata = metadata_of(&found.metadata)?;
        metadata.shift_remove("hold");
        restate(&mut change, &plot, "planned", metadata).await?;
        updated.push(plot);
    }
    bulk(change, development, "inventory_map.bulk_release", "bulk_release".into(), None, updated, skipped)
}
