//! What buyers may choose: option groups, options, the choices of one buyer, and the catalogue of
//! house types a project offers from.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Money, Principal, Reply, State, Stop, Update, Written,
    body::{amount, decimal, flag, id, list, stripped},
    json, new_id,
    num::Num,
    stored::{Id, Record, failed},
    text::py_strip,
};
use serde_json::Value;

use crate::{
    allowed,
    common::*,
    named, of,
    offers::Item,
    record,
    records::*,
    registers::{CATALOGUE_ENTRY, GROUP, OPTION, SELECTION},
};

const GROUP_TYPES: [&str; 7] = ["kitchen", "bathroom", "flooring", "extras", "exterior", "technology", "other"];
const SELECTION_STATUSES: [&str; 4] = ["draft", "submitted", "locked", "cancelled"];
const ITEM: &str = concat!(
    "SELECT t.id, t.selection_id, t.option_id, t.quantity, t.unit_price_snapshot, t.total_price, t.currency, \
     t.included_in_production, t.metadata::text AS metadata, ",
    oe_core::moment!("t.created_at"),
    " AS created_at, ",
    oe_core::moment!("t.updated_at"),
    " AS updated_at FROM oe_property_dev_buyer_selection_item t WHERE t.id = $1"
);

pub fn declare(module: Module) -> Module {
    let (create, update) = ("property_dev.create", "property_dev.update");
    let owned = "property_dev.owner_scoped_delete";
    module
        .write_body(
            "create_option_group",
            Method::POST,
            "/api/v1/property-dev/option-groups/",
            Access::Permission(create),
            State::On,
            create_group,
        )
        .write_body(
            "update_option_group",
            Method::PATCH,
            "/api/v1/property-dev/option-groups/{g_id}",
            record(update),
            State::On,
            update_group,
        )
        .write(
            "delete_option_group",
            Method::DELETE,
            "/api/v1/property-dev/option-groups/{g_id}",
            record(owned),
            State::On,
            delete_group,
        )
        .write_body(
            "create_option",
            Method::POST,
            "/api/v1/property-dev/options/",
            Access::Permission(create),
            State::On,
            create_option,
        )
        .write_body(
            "update_option",
            Method::PATCH,
            "/api/v1/property-dev/options/{o_id}",
            record(update),
            State::On,
            update_option,
        )
        .write(
            "delete_option",
            Method::DELETE,
            "/api/v1/property-dev/options/{o_id}",
            record(owned),
            State::On,
            delete_option,
        )
        .write_body(
            "create_house_type_catalogue_entry",
            Method::POST,
            "/api/v1/property-dev/house-type-catalogue/",
            named(create),
            State::On,
            create_entry,
        )
        .write_body(
            "update_house_type_catalogue_entry",
            Method::PATCH,
            "/api/v1/property-dev/house-type-catalogue/{entry_id}",
            record(update),
            State::On,
            update_entry,
        )
        .write(
            "delete_house_type_catalogue_entry",
            Method::DELETE,
            "/api/v1/property-dev/house-type-catalogue/{entry_id}",
            record("property_dev.delete"),
            State::On,
            delete_entry,
        )
        .write_body(
            "create_selection",
            Method::POST,
            "/api/v1/property-dev/selections/",
            Access::Permission(create),
            State::On,
            create_selection,
        )
        .write_body(
            "update_selection",
            Method::PATCH,
            "/api/v1/property-dev/selections/{s_id}",
            record(update),
            State::On,
            update_selection,
        )
        .write(
            "delete_selection",
            Method::DELETE,
            "/api/v1/property-dev/selections/{s_id}",
            record(owned),
            State::On,
            delete_selection,
        )
        .write_body(
            "add_selection_item",
            Method::POST,
            "/api/v1/property-dev/selections/{s_id}/items",
            record(update),
            State::On,
            add_item,
        )
        .write(
            "remove_selection_item",
            Method::DELETE,
            "/api/v1/property-dev/selections/{s_id}/items/{item_id}",
            record(update),
            State::On,
            remove_item,
        )
        .write(
            "submit_selection",
            Method::POST,
            "/api/v1/property-dev/selections/{s_id}/submit",
            record(update),
            State::On,
            submit_selection,
        )
}

/// A JSON column that is a record, as Python stores it.
fn object(fields: Record) -> String {
    dumped(fields)
}

// Option groups.

struct NewGroup {
    development: String,
    code: String,
    name: String,
    kind: String,
    order: i32,
    multiple: bool,
    most: Option<i32>,
    freeze: i32,
    metadata: Record,
}

impl Input for NewGroup {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            development: fields.get("development_id", id)?.required()?,
            code: fields.get("code", stripped(1, 50))?.required()?,
            name: fields.get("name", words(255))?.or(String::new())?,
            kind: fields.get("group_type", choice(&GROUP_TYPES))?.or("extras".into())?,
            order: fields.get("display_order", count(0, i32::MAX))?.or(0)?,
            multiple: fields.get("allow_multiple", flag)?.or(false)?,
            most: fields.get("max_count", count(1, i32::MAX))?.optional(),
            freeze: fields.get("freeze_offset_days_before_handover", count(0, i32::MAX))?.or(60)?,
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

async fn create_group(ctx: Ctx, user: Principal, new: NewGroup, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::DEVELOPMENT, &new.development).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_buyer_option_group (id, created_at, updated_at, development_id, code, name, \
         group_type, display_order, allow_multiple, max_count, freeze_offset_days_before_handover, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.development)
    .bind(&new.code)
    .bind(&new.name)
    .bind(&new.kind)
    .bind(new.order)
    .bind(new.multiple)
    .bind(new.most)
    .bind(new.freeze)
    .bind(object(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let row: BuyerOptionGroupResponse = stored(&mut change, GROUP, &id).await?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

struct GroupChange {
    name: Option<String>,
    kind: Option<String>,
    order: Option<i32>,
    multiple: Option<bool>,
    most: Option<Option<i32>>,
    freeze: Option<i32>,
    metadata: Option<Record>,
}

impl Input for GroupChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", words(255))?)?,
            kind: filled(fields.get("group_type", choice(&GROUP_TYPES))?)?,
            order: filled(fields.get("display_order", count(0, i32::MAX))?)?,
            multiple: filled(fields.get("allow_multiple", flag)?)?,
            most: fields.get("max_count", count(1, i32::MAX))?.sent(),
            freeze: filled(fields.get("freeze_offset_days_before_handover", count(0, i32::MAX))?)?,
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

async fn update_group(ctx: Ctx, user: Principal, sent: GroupChange, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "g_id", of::OPTION_GROUP).await?;
    hold(&mut change, lock!("oe_property_dev_buyer_option_group"), id).await?;
    let before: BuyerOptionGroupResponse = stored(&mut change, GROUP, id).await?;
    let mut update = Update::new("oe_property_dev_buyer_option_group");
    put(&mut update, "name", sent.name, "");
    put(&mut update, "group_type", sent.kind, "");
    put(&mut update, "display_order", sent.order, "");
    put(&mut update, "allow_multiple", sent.multiple, "");
    put(&mut update, "max_count", sent.most, "");
    put(&mut update, "freeze_offset_days_before_handover", sent.freeze, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<BuyerOptionGroupResponse>(change, update, GROUP, id).await
}

async fn delete_group(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "g_id", of::OPTION_GROUP).await?;
    let lock = lock!("oe_property_dev_buyer_option_group");
    remove(change, lock, "DELETE FROM oe_property_dev_buyer_option_group WHERE id = $1", id).await
}

// Options.

struct NewOption {
    group: String,
    code: String,
    name: String,
    sku: Option<String>,
    price: Num,
    currency: String,
    days: i32,
    supplier: Option<String>,
    thumbnail: Option<String>,
    active: bool,
    rules: Record,
    metadata: Record,
}

impl Input for NewOption {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            group: fields.get("group_id", id)?.required()?,
            code: fields.get("code", stripped(1, 80))?.required()?,
            name: fields.get("name", words(255))?.or(String::new())?,
            sku: fields.get("sku", words(120))?.optional(),
            price: fields.get("price_delta", decimal(18, 2))?.or(Num::ZERO)?,
            currency: fields.get("currency", words(8))?.or(String::new())?,
            days: fields.get("lead_time_days", count(0, i32::MAX))?.or(0)?,
            supplier: fields.get("supplier_name", words(255))?.optional(),
            thumbnail: fields.get("thumbnail_url", words(1024))?.optional(),
            active: fields.get("is_active", flag)?.or(true)?,
            rules: fields.get("compatibility_rules", meta)?.or(Record::new())?,
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

async fn create_option(ctx: Ctx, user: Principal, new: NewOption, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::OPTION_GROUP, &new.group).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_buyer_option (id, created_at, updated_at, group_id, code, name, sku, \
         price_delta, currency, lead_time_days, supplier_name, thumbnail_url, is_active, compatibility_rules, \
         metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric, $7, $8, $9, $10, $11, $12::text::json, \
         $13::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.group)
    .bind(&new.code)
    .bind(&new.name)
    .bind(&new.sku)
    .bind(new.price.to_string())
    .bind(&new.currency)
    .bind(new.days)
    .bind(&new.supplier)
    .bind(&new.thumbnail)
    .bind(new.active)
    .bind(object(new.rules))
    .bind(object(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let mut row: BuyerOptionResponse = stored(&mut change, OPTION, &id).await?;
    row.price_delta = amounted(new.price)?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

struct OptionChange {
    name: Option<String>,
    sku: Option<Option<String>>,
    price: Option<Num>,
    currency: Option<String>,
    days: Option<i32>,
    supplier: Option<Option<String>>,
    thumbnail: Option<Option<String>>,
    active: Option<bool>,
    rules: Option<Record>,
    metadata: Option<Record>,
}

impl Input for OptionChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", words(255))?)?,
            sku: fields.get("sku", words(120))?.sent(),
            price: filled(fields.get("price_delta", decimal(18, 2))?)?,
            currency: filled(fields.get("currency", words(8))?)?,
            days: filled(fields.get("lead_time_days", count(0, i32::MAX))?)?,
            supplier: fields.get("supplier_name", words(255))?.sent(),
            thumbnail: fields.get("thumbnail_url", words(1024))?.sent(),
            active: filled(fields.get("is_active", flag)?)?,
            rules: filled(fields.get("compatibility_rules", meta)?)?,
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

async fn update_option(ctx: Ctx, user: Principal, sent: OptionChange, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "o_id", of::OPTION).await?;
    hold(&mut change, lock!("oe_property_dev_buyer_option"), id).await?;
    let before: BuyerOptionResponse = stored(&mut change, OPTION, id).await?;
    let mut update = Update::new("oe_property_dev_buyer_option");
    put(&mut update, "name", sent.name, "");
    put(&mut update, "sku", sent.sku, "");
    put(&mut update, "price_delta", text_of(sent.price), "::text::numeric");
    put(&mut update, "currency", sent.currency, "");
    put(&mut update, "lead_time_days", sent.days, "");
    put(&mut update, "supplier_name", sent.supplier, "");
    put(&mut update, "thumbnail_url", sent.thumbnail, "");
    put(&mut update, "is_active", sent.active, "");
    put(&mut update, "compatibility_rules", sent.rules.map(object), "::text::json");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<BuyerOptionResponse>(change, update, OPTION, id).await
}

async fn delete_option(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "o_id", of::OPTION).await?;
    let lock = lock!("oe_property_dev_buyer_option");
    remove(change, lock, "DELETE FROM oe_property_dev_buyer_option WHERE id = $1", id).await
}

// The catalogue of house types.

/// `str | None` with `min_length` 2, 3 and a pattern of capitals.
pub(crate) fn code_of(letters: usize) -> impl Fn(&Value) -> Option<String> {
    move |value| stripped(letters, letters)(value).filter(|text| text.bytes().all(|byte| byte.is_ascii_uppercase()))
}

/// A text that Python writes in small letters. Beyond ASCII the two may differ.
fn small(most: usize) -> impl Fn(&Value) -> Option<String> {
    move |value| stripped(0, most)(value).filter(|text| text.is_ascii())
}

/// `^[A-Z0-9_]+$`
fn entry_code(value: &Value) -> Option<String> {
    let fits = |byte: u8| byte.is_ascii_uppercase() || byte.is_ascii_digit() || byte == b'_';
    stripped(1, 40)(value).filter(|text| text.bytes().all(fits))
}

/// The tags without blanks and repeats, in their order.
fn tags(value: &Value) -> Option<Vec<String>> {
    let sent = list(0, 40, stripped(0, usize::MAX))(value)?;
    let mut clean: Vec<String> = Vec::new();
    for tag in sent {
        if !tag.is_empty() && !clean.contains(&tag) {
            clean.push(tag);
        }
    }
    Some(clean)
}

fn tags_text(tags: Vec<String>) -> String {
    json::dumps(&Value::Array(tags.into_iter().map(Value::String).collect()))
}

/// `value.strip() or None`
fn or_none(value: Option<String>) -> Option<String> {
    value.filter(|text| !text.is_empty())
}

fn under_the_least(least: Option<Num>, most: Option<Num>) -> Result<bool, Stop> {
    let Some((least, most)) = least.zip(most) else { return Ok(false) };
    Ok(most.compare(least).map_err(|_| REFUSED)?.is_lt())
}

struct NewEntry {
    project: String,
    country: Option<String>,
    region: Option<String>,
    code: String,
    name: String,
    description: Option<String>,
    area: Option<Num>,
    floors: Option<i32>,
    bedrooms: Option<i32>,
    bathrooms: Option<i32>,
    parking: Option<i32>,
    least: Option<Num>,
    most: Option<Num>,
    currency: Option<String>,
    construction: Option<String>,
    energy: Option<String>,
    channel: Option<String>,
    image: Option<String>,
    tags: Vec<String>,
}

impl Input for NewEntry {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let new = Self {
            project: fields.get("project_id", id)?.required()?,
            country: fields.get("country_code", code_of(2))?.optional(),
            region: or_none(fields.get("region_label", words(80))?.optional()),
            code: fields.get("code", entry_code)?.required()?,
            name: fields.get("name", stripped(1, 120))?.required()?,
            description: fields.get("description", words(usize::MAX))?.optional(),
            area: fields.get("area_typical_m2", price(10, 2))?.optional(),
            floors: fields.get("floors_typical", count(0, 200))?.optional(),
            bedrooms: fields.get("typical_bedrooms", count(0, 50))?.optional(),
            bathrooms: fields.get("typical_bathrooms", count(0, 50))?.optional(),
            parking: fields.get("parking_spots", count(0, 10))?.optional(),
            least: fields.get("typical_price_min", price(14, 2))?.optional(),
            most: fields.get("typical_price_max", price(14, 2))?.optional(),
            currency: fields.get("currency", code_of(3))?.optional(),
            construction: or_none(fields.get("construction_type", small(20))?.optional())
                .map(|text| text.to_ascii_lowercase()),
            energy: or_none(fields.get("energy_class", words(10))?.optional()),
            channel: or_none(fields.get("sales_channel", small(20))?.optional()).map(|text| text.to_ascii_lowercase()),
            image: fields.get("image_url", words(512))?.optional(),
            tags: fields.get("tags", tags)?.or(Vec::new())?,
        };
        if under_the_least(new.least, new.most)? {
            return Err(REFUSED);
        }
        Ok(new)
    }
}

async fn create_entry(ctx: Ctx, user: Principal, new: NewEntry, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::PROJECT, &new.project).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_house_type_catalogue (id, created_at, updated_at, project_id, country_code, \
         region_label, code, name, description, area_typical_m2, floors_typical, typical_bedrooms, \
         typical_bathrooms, parking_spots, typical_price_min, typical_price_max, currency, construction_type, \
         energy_class, sales_channel, image_url, tags, is_preset, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8::text::numeric, $9, $10, $11, $12, $13::text::numeric, \
         $14::text::numeric, $15, $16, $17, $18, $19, $20::text::json, FALSE, $21 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.country)
    .bind(&new.region)
    .bind(&new.code)
    .bind(&new.name)
    .bind(&new.description)
    .bind(text_of(new.area))
    .bind(new.floors)
    .bind(new.bedrooms)
    .bind(new.bathrooms)
    .bind(new.parking)
    .bind(text_of(new.least))
    .bind(text_of(new.most))
    .bind(&new.currency)
    .bind(&new.construction)
    .bind(&new.energy)
    .bind(&new.channel)
    .bind(&new.image)
    .bind(tags_text(new.tags))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let mut row: PropertyDevHouseTypeResponse = stored(&mut change, CATALOGUE_ENTRY, &id).await?;
    row.area_typical_m2 = shown(new.area)?;
    row.typical_price_min = shown(new.least)?;
    row.typical_price_max = shown(new.most)?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

/// An entry of a project the user may reach, which is not a preset. Presets and entries of no
/// project are Python's.
async fn own_entry(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<String, Stop> {
    let id = ctx.id("entry_id")?.to_owned();
    let project: Option<Option<Id>> = sqlx::query_scalar(
        "SELECT project_id FROM oe_property_dev_house_type_catalogue WHERE id = $1 AND NOT is_preset FOR UPDATE",
    )
    .bind(&id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    allowed(ctx, user, of::PROJECT, &project.flatten().ok_or(REFUSED)?.0).await?;
    Ok(id)
}

struct EntryChange {
    name: Option<String>,
    description: Option<Option<String>>,
    area: Option<Option<Num>>,
    floors: Option<Option<i32>>,
    country: Option<Option<String>>,
    region: Option<Option<String>>,
    bedrooms: Option<Option<i32>>,
    bathrooms: Option<Option<i32>>,
    parking: Option<Option<i32>>,
    least: Option<Option<Num>>,
    most: Option<Option<Num>>,
    currency: Option<Option<String>>,
    construction: Option<Option<String>>,
    energy: Option<Option<String>>,
    channel: Option<Option<String>>,
    image: Option<Option<String>>,
    tags: Option<Vec<String>>,
}

impl Input for EntryChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let lower = |sent: Option<Option<String>>| sent.map(|value| value.map(|text| text.to_ascii_lowercase()));
        Ok(Self {
            name: filled(fields.get("name", stripped(1, 120))?)?,
            description: fields.get("description", words(usize::MAX))?.sent(),
            area: fields.get("area_typical_m2", price(10, 2))?.sent(),
            floors: fields.get("floors_typical", count(0, 200))?.sent(),
            country: fields.get("country_code", code_of(2))?.sent(),
            region: fields.get("region_label", words(80))?.sent(),
            bedrooms: fields.get("typical_bedrooms", count(0, 50))?.sent(),
            bathrooms: fields.get("typical_bathrooms", count(0, 50))?.sent(),
            parking: fields.get("parking_spots", count(0, 10))?.sent(),
            least: fields.get("typical_price_min", price(14, 2))?.sent(),
            most: fields.get("typical_price_max", price(14, 2))?.sent(),
            currency: fields.get("currency", code_of(3))?.sent(),
            construction: lower(fields.get("construction_type", small(20))?.sent()),
            energy: fields.get("energy_class", words(10))?.sent(),
            channel: lower(fields.get("sales_channel", small(20))?.sent()),
            image: fields.get("image_url", words(512))?.sent(),
            // A null is refused by the column.
            tags: filled(fields.get("tags", tags)?)?,
        })
    }
}

/// Set a column when a value was sent and it is another one, as a change of a loaded record does.
macro_rules! keep {
    ($update:ident, $column:literal, $old:expr, $new:expr) => {
        if let Some(new) = $new {
            $update.set($column, &$old, new);
        }
    };
}

/// The same for an amount, which compares by value.
fn set_amount(
    update: &mut Update,
    column: &'static str,
    old: Option<Money>,
    new: Option<Option<Num>>,
) -> Result<(), Stop> {
    if let Some(new) = new
        && new.map(amounted).transpose()?.map(|money| money.0) != old.map(|money| money.0)
    {
        update.put(column, text_of(new), "::text::numeric");
    }
    Ok(())
}

async fn update_entry(ctx: Ctx, user: Principal, sent: EntryChange, mut change: Change) -> Result<Written, Stop> {
    let id = own_entry(&ctx, &user, &mut change).await?;
    let before: PropertyDevHouseTypeResponse = stored(&mut change, CATALOGUE_ENTRY, &id).await?;
    let stored_amount = |money: Option<Money>| {
        money.map(|money| amount(&Value::String(money.0.to_string())).ok_or(REFUSED)).transpose()
    };
    let least = match sent.least {
        Some(sent) => sent,
        None => stored_amount(before.typical_price_min)?,
    };
    let most = match sent.most {
        Some(sent) => sent,
        None => stored_amount(before.typical_price_max)?,
    };
    if under_the_least(least, most)? {
        return Err(REFUSED);
    }
    let mut update = Update::new("oe_property_dev_house_type_catalogue");
    keep!(update, "name", before.name, sent.name);
    keep!(update, "description", before.description, sent.description);
    set_amount(&mut update, "area_typical_m2", before.area_typical_m2, sent.area)?;
    keep!(update, "floors_typical", before.floors_typical, sent.floors);
    keep!(update, "country_code", before.country_code, sent.country);
    keep!(update, "region_label", before.region_label, sent.region);
    keep!(update, "typical_bedrooms", before.typical_bedrooms, sent.bedrooms);
    keep!(update, "typical_bathrooms", before.typical_bathrooms, sent.bathrooms);
    keep!(update, "parking_spots", before.parking_spots, sent.parking);
    set_amount(&mut update, "typical_price_min", before.typical_price_min, sent.least)?;
    set_amount(&mut update, "typical_price_max", before.typical_price_max, sent.most)?;
    keep!(update, "currency", before.currency, sent.currency);
    keep!(update, "construction_type", before.construction_type, sent.construction);
    keep!(update, "energy_class", before.energy_class, sent.energy);
    keep!(update, "sales_channel", before.sales_channel, sent.channel);
    keep!(update, "image_url", before.image_url, sent.image);
    if let Some(tags) = sent.tags.filter(|tags| *tags != before.tags.0) {
        update.put("tags", tags_text(tags), "::text::json");
    }
    changed::<PropertyDevHouseTypeResponse>(change, update, CATALOGUE_ENTRY, &id).await
}

async fn delete_entry(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = own_entry(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_property_dev_house_type_catalogue WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

// The choices of a buyer.

/// `_currency_code`
fn currency_code(raw: Option<&str>) -> String {
    py_strip(raw.unwrap_or_default()).to_uppercase()
}

/// The currencies of the development `$1` and of its project.
const HOUSE_CURRENCY: &str = "SELECT d.currency, p.currency FROM oe_property_dev_development d \
     LEFT JOIN oe_projects_project p ON p.id = d.project_id WHERE d.id = $1";

async fn development_currency(change: &mut Change, development: &str) -> Result<String, Stop> {
    let found: Option<(Option<String>, Option<String>)> =
        sqlx::query_as(HOUSE_CURRENCY).bind(development).fetch_optional(change.db()).await?;
    let Some((own, project)) = found else { return Ok(String::new()) };
    let own = currency_code(own.as_deref());
    Ok(if own.is_empty() { currency_code(project.as_deref()) } else { own })
}

struct NewSelection {
    buyer: String,
    status: String,
    notes: Option<String>,
    metadata: Record,
}

impl Input for NewSelection {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            buyer: fields.get("buyer_id", id)?.required()?,
            status: fields.get("status", choice(&SELECTION_STATUSES))?.or("draft".into())?,
            notes: fields.get("notes", words(usize::MAX))?.optional(),
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

async fn create_selection(ctx: Ctx, user: Principal, new: NewSelection, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::BUYER, &new.buyer).await?;
    let (own, plot, development): (Option<String>, Option<String>, Id) = sqlx::query_as(
        "SELECT b.currency, l.currency, b.development_id FROM oe_property_dev_buyer b \
         LEFT JOIN oe_property_dev_plot l ON l.id = b.plot_id WHERE b.id = $1",
    )
    .bind(&new.buyer)
    .fetch_one(change.db())
    .await?;
    let mut currency = currency_code(own.as_deref());
    if currency.is_empty() {
        currency = currency_code(plot.as_deref());
    }
    if currency.is_empty() {
        currency = development_currency(&mut change, &development.0).await?;
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_buyer_selection (id, created_at, updated_at, buyer_id, status, \
         total_options_value, currency, notes, metadata) \
         SELECT $1, t, t, $2, $3, 0, $4, $5, $6::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.buyer)
    .bind(&new.status)
    .bind(&currency)
    .bind(&new.notes)
    .bind(object(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let mut row: BuyerSelectionResponse = stored(&mut change, SELECTION, &id).await?;
    row.total_options_value = amounted(Num::ZERO)?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

/// The selection in the path, locked, as it is stored.
async fn locked_selection<'a>(
    ctx: &'a Ctx,
    user: &Principal,
    change: &mut Change,
) -> Result<(&'a str, BuyerSelectionResponse), Stop> {
    let id = mine_at(ctx, user, "s_id", of::SELECTION).await?;
    hold(change, lock!("oe_property_dev_buyer_selection"), id).await?;
    Ok((id, stored(change, SELECTION, id).await?))
}

/// `_SELECTION_TRANSITIONS`.
fn may_become(current: &str, next: &str) -> bool {
    let allowed: &[&str] = match current {
        "draft" => &["submitted", "cancelled"],
        "submitted" => &["locked", "draft", "cancelled"],
        "locked" => &["cancelled"],
        _ => &[],
    };
    current == next || allowed.contains(&next)
}

fn closed(status: &str) -> bool {
    status == "locked" || status == "cancelled"
}

struct SelectionChange {
    status: Option<String>,
    notes: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for SelectionChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            status: filled(fields.get("status", choice(&SELECTION_STATUSES))?)?,
            notes: fields.get("notes", words(usize::MAX))?.sent(),
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

async fn update_selection(
    ctx: Ctx,
    user: Principal,
    sent: SelectionChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let (id, before) = locked_selection(&ctx, &user, &mut change).await?;
    let locks = sent.status.as_deref() == Some("locked") && before.status != "locked";
    let others = sent.notes.is_some() || sent.metadata.is_some();
    if locks
        || (closed(&before.status) && others)
        || sent.status.as_deref().is_some_and(|next| !may_become(&before.status, next))
    {
        return Err(REFUSED);
    }
    let mut update = Update::new("oe_property_dev_buyer_selection");
    put(&mut update, "status", sent.status, "");
    put(&mut update, "notes", sent.notes, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<BuyerSelectionResponse>(change, update, SELECTION, id).await
}

async fn delete_selection(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, before) = locked_selection(&ctx, &user, &mut change).await?;
    if before.status == "locked" {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_property_dev_buyer_selection WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

async fn submit_selection(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, before) = locked_selection(&ctx, &user, &mut change).await?;
    if !may_become(&before.status, "submitted") {
        return Err(REFUSED);
    }
    let today: String = change.now().await?.chars().take(10).collect();
    let mut update = Update::new("oe_property_dev_buyer_selection");
    update.put("status", "submitted", "");
    update.put("submitted_at", today, "");
    changed::<BuyerSelectionResponse>(change, update, SELECTION, id).await
}

struct NewItem {
    option: String,
    quantity: i32,
    unit_price: Option<Num>,
    metadata: Record,
}

impl Input for NewItem {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            option: fields.get("option_id", id)?.required()?,
            quantity: fields.get("quantity", count(1, i32::MAX))?.or(1)?,
            unit_price: fields.get("unit_price_snapshot", price(18, 2))?.optional(),
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

/// The total of a selection is that of its lines: quantity times unit price.
async fn total_up(change: &mut Change, selection: &str) -> Result<(), Stop> {
    sqlx::query(
        "UPDATE oe_property_dev_buyer_selection SET total_options_value = COALESCE((SELECT \
         sum(quantity * unit_price_snapshot) FROM oe_property_dev_buyer_selection_item WHERE selection_id = $1), 0), \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(selection)
    .execute(change.db())
    .await?;
    Ok(())
}

async fn add_item(ctx: Ctx, user: Principal, sent: NewItem, mut change: Change) -> Result<Written, Stop> {
    let (selection, before) = locked_selection(&ctx, &user, &mut change).await?;
    if closed(&before.status) {
        return Err(REFUSED);
    }
    let option: Option<(bool, Option<String>, Money, Id)> = sqlx::query_as(
        "SELECT o.is_active, o.currency, o.price_delta, g.development_id FROM oe_property_dev_buyer_option o \
         JOIN oe_property_dev_buyer_option_group g ON g.id = o.group_id WHERE o.id = $1",
    )
    .bind(&sent.option)
    .fetch_optional(change.db())
    .await?;
    let Some((true, currency, delta, development)) = option else { return Err(REFUSED) };
    let mut of_option = currency_code(currency.as_deref());
    if of_option.is_empty() {
        of_option = development_currency(&mut change, &development.0).await?;
    }
    let of_selection = currency_code(Some(&before.currency));
    if !of_option.is_empty() && !of_selection.is_empty() && of_option != of_selection {
        return Err(REFUSED);
    }
    let line = if of_option.is_empty() { of_selection.clone() } else { of_option };
    let unit = match sent.unit_price {
        Some(unit) => unit,
        None => amount(&Value::String(delta.0.to_string())).ok_or(REFUSED)?,
    };
    let quantity = Num::new(u128::from(sent.quantity.unsigned_abs()), 0);
    let total = unit.times(quantity).map_err(|_| REFUSED)?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_buyer_selection_item (id, created_at, updated_at, selection_id, option_id, \
         quantity, unit_price_snapshot, total_price, currency, included_in_production, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6::text::numeric, $7, FALSE, $8::text::json \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(selection)
    .bind(&sent.option)
    .bind(sent.quantity)
    .bind(unit.to_string())
    .bind(total.to_string())
    .bind(&line)
    .bind(object(sent.metadata.clone()))
    .execute(change.db())
    .await?;
    if !line.is_empty() && of_selection.is_empty() {
        sqlx::query(
            "UPDATE oe_property_dev_buyer_selection SET currency = $2, updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(selection)
        .bind(&line)
        .execute(change.db())
        .await?;
    }
    total_up(&mut change, selection).await?;
    let mut row: Item = stored(&mut change, ITEM, &id).await?;
    row.unit_price_snapshot = amounted(unit)?;
    row.total_price = amounted(total)?;
    let reply = Reply::json(&row)?.ordered_as(&sent.metadata)?.created();
    Ok(done(change, reply))
}

async fn remove_item(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (selection, before) = locked_selection(&ctx, &user, &mut change).await?;
    let item = ctx.id("item_id")?;
    // Python checks the selection of the path and removes any item. One of another selection is left to it.
    let here: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_property_dev_buyer_selection_item WHERE id = $1 AND selection_id = $2)",
    )
    .bind(item)
    .bind(selection)
    .fetch_one(change.db())
    .await?;
    if !here || closed(&before.status) {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_property_dev_buyer_selection_item WHERE id = $1")
        .bind(item)
        .execute(change.db())
        .await?;
    total_up(&mut change, selection).await?;
    Ok(done(change, Reply::nothing()))
}
