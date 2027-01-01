//! Developments, their house types and the variants of those.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{decimal, id, stripped},
    new_id,
    num::Num,
    stored::Record,
};

use crate::{
    allowed,
    common::*,
    named, of, record,
    records::*,
    registers::{DEVELOPMENT, HOUSE_TYPE, VARIANT},
    write_choices::code_of,
};

const DEVELOPMENT_TYPES: [&str; 12] = [
    "residential",
    "mixed_use",
    "commercial",
    "industrial",
    "hospitality",
    "resort",
    "senior_living",
    "student_housing",
    "retail",
    "office",
    "logistics",
    "other",
];
const SALES_PHASES: [&str; 5] = ["planning", "launch", "sales", "handover", "closed"];
const DEVELOPMENT_STATUSES: [&str; 3] = ["active", "paused", "completed"];
const UNITS: [&str; 2] = ["metric", "imperial"];

pub fn declare(module: Module) -> Module {
    let (create, update) = ("property_dev.create", "property_dev.update");
    let owned = "property_dev.owner_scoped_delete";
    module
        .write_body(
            "create_development",
            Method::POST,
            "/api/v1/property-dev/developments/",
            named(create),
            State::On,
            create_development,
        )
        .write_body(
            "update_development",
            Method::PATCH,
            "/api/v1/property-dev/developments/{dev_id}",
            record(update),
            State::On,
            update_development,
        )
        .write_body(
            "create_house_type",
            Method::POST,
            "/api/v1/property-dev/house-types/",
            Access::Permission(create),
            State::On,
            create_house_type,
        )
        .write_body(
            "update_house_type",
            Method::PATCH,
            "/api/v1/property-dev/house-types/{ht_id}",
            record(update),
            State::On,
            update_house_type,
        )
        .write(
            "delete_house_type",
            Method::DELETE,
            "/api/v1/property-dev/house-types/{ht_id}",
            record(owned),
            State::On,
            delete_house_type,
        )
        .write_body(
            "create_variant",
            Method::POST,
            "/api/v1/property-dev/house-type-variants/",
            Access::Permission(create),
            State::On,
            create_variant,
        )
        .write_body(
            "update_variant",
            Method::PATCH,
            "/api/v1/property-dev/house-type-variants/{v_id}",
            record(update),
            State::On,
            update_variant,
        )
        .write(
            "delete_variant",
            Method::DELETE,
            "/api/v1/property-dev/house-type-variants/{v_id}",
            record(owned),
            State::On,
            delete_variant,
        )
}

// Developments.

/// The fields a development is created with, and changed with apart from project and code.
struct Sheet {
    name: Option<String>,
    description: Option<Option<String>>,
    kind: Option<String>,
    address: Option<Option<String>>,
    country: Option<Option<String>>,
    latitude: Option<Option<Num>>,
    longitude: Option<Option<Num>>,
    plots: Option<i32>,
    area: Option<Num>,
    floors: Option<i32>,
    phase: Option<String>,
    start: Option<Option<String>>,
    launch: Option<Option<String>>,
    completion: Option<Option<String>>,
    brief: Option<Option<String>>,
    status: Option<String>,
    units: Option<String>,
    target: Option<Num>,
    currency: Option<String>,
    developer: Option<Option<String>>,
    architect: Option<Option<String>>,
    contractor: Option<Option<String>>,
    cover: Option<Option<String>>,
    brochure: Option<Option<String>>,
    website: Option<Option<String>>,
    metadata: Option<Record>,
}

/// A null for a column that takes none is Python's, also where the schema has a default.
fn sheet(fields: &Fields) -> Result<Sheet, Stop> {
    Ok(Sheet {
        name: filled(fields.get("name", words(255))?)?,
        description: fields.get("description", words(usize::MAX))?.sent(),
        kind: filled(fields.get("dev_type", choice(&DEVELOPMENT_TYPES))?)?,
        address: fields.get("location_address", words(usize::MAX))?.sent(),
        country: fields.get("country_code", code_of(2))?.sent(),
        latitude: fields.get("latitude", around(90, 10, 7))?.sent(),
        longitude: fields.get("longitude", around(180, 10, 7))?.sent(),
        plots: filled(fields.get("total_plots", count(0, i32::MAX))?)?,
        area: filled(fields.get("total_area_m2", price(18, 2))?)?,
        floors: filled(fields.get("total_floors", count(0, i32::MAX))?)?,
        phase: filled(fields.get("sales_phase", choice(&SALES_PHASES))?)?,
        start: fields.get("start_date", dated)?.sent(),
        launch: fields.get("launch_date", dated)?.sent(),
        completion: fields.get("completion_date", dated)?.sent(),
        brief: fields.get("marketing_brief", words(usize::MAX))?.sent(),
        status: filled(fields.get("status", choice(&DEVELOPMENT_STATUSES))?)?,
        units: filled(fields.get("units", choice(&UNITS))?)?,
        target: filled(fields.get("sales_target_amount", price(18, 2))?)?,
        currency: filled(fields.get("currency", words(8))?)?,
        developer: fields.get("developer_name", words(255))?.sent(),
        architect: fields.get("architect_name", words(255))?.sent(),
        contractor: fields.get("general_contractor_name", words(255))?.sent(),
        cover: fields.get("cover_image_url", words(1024))?.sent(),
        brochure: fields.get("brochure_url", words(1024))?.sent(),
        website: fields.get("website_url", words(1024))?.sent(),
        metadata: filled(fields.get("metadata", meta)?)?,
    })
}

struct NewDevelopment {
    project: String,
    code: String,
    sheet: Sheet,
}

impl Input for NewDevelopment {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            code: fields.get("code", stripped(1, 50))?.required()?,
            sheet: sheet(fields)?,
        })
    }
}

async fn create_development(
    ctx: Ctx,
    user: Principal,
    new: NewDevelopment,
    mut change: Change,
) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::PROJECT, &new.project).await?;
    let NewDevelopment { project, code, sheet } = new;
    let (latitude, longitude) = (sheet.latitude.flatten(), sheet.longitude.flatten());
    let area = sheet.area.unwrap_or(Num::ZERO);
    let target = sheet.target.unwrap_or(Num::ZERO);
    let metadata = sheet.metadata.unwrap_or_default();
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_development (id, created_at, updated_at, project_id, code, name, description, \
         dev_type, location_address, country_code, latitude, longitude, total_plots, total_area_m2, total_floors, \
         sales_phase, start_date, launch_date, completion_date, marketing_brief, status, units, \
         sales_target_amount, currency, developer_name, architect_name, general_contractor_name, cover_image_url, \
         brochure_url, website_url, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::numeric, $10::text::numeric, $11, \
         $12::text::numeric, $13, $14, $15, $16, $17, $18, $19, $20, $21::text::numeric, $22, $23, $24, $25, $26, \
         $27, $28, $29::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&project)
    .bind(&code)
    .bind(sheet.name.unwrap_or_default())
    .bind(sheet.description.flatten())
    .bind(sheet.kind.unwrap_or_else(|| "residential".into()))
    .bind(sheet.address.flatten())
    .bind(sheet.country.flatten())
    .bind(text_of(latitude))
    .bind(text_of(longitude))
    .bind(sheet.plots.unwrap_or(0))
    .bind(area.to_string())
    .bind(sheet.floors.unwrap_or(0))
    .bind(sheet.phase.unwrap_or_else(|| "planning".into()))
    .bind(sheet.start.flatten())
    .bind(sheet.launch.flatten())
    .bind(sheet.completion.flatten())
    .bind(sheet.brief.flatten())
    .bind(sheet.status.unwrap_or_else(|| "active".into()))
    .bind(sheet.units.unwrap_or_else(|| "metric".into()))
    .bind(target.to_string())
    .bind(sheet.currency.unwrap_or_default())
    .bind(sheet.developer.flatten())
    .bind(sheet.architect.flatten())
    .bind(sheet.contractor.flatten())
    .bind(sheet.cover.flatten())
    .bind(sheet.brochure.flatten())
    .bind(sheet.website.flatten())
    .bind(dumped(metadata.clone()))
    .execute(change.db())
    .await?;
    let mut row: DevelopmentResponse = stored(&mut change, DEVELOPMENT, &id).await?;
    row.latitude = shown(latitude)?;
    row.longitude = shown(longitude)?;
    row.total_area_m2 = amounted(area)?;
    row.sales_target_amount = amounted(target)?;
    let reply = Reply::json(&row)?.ordered_as(&metadata)?.created();
    Ok(done(change, reply))
}

struct DevelopmentChange(Sheet);

impl Input for DevelopmentChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        sheet(fields).map(Self)
    }
}

async fn update_development(
    ctx: Ctx,
    user: Principal,
    DevelopmentChange(sent): DevelopmentChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "dev_id", of::DEVELOPMENT).await?;
    hold(&mut change, lock!("oe_property_dev_development"), id).await?;
    let before: DevelopmentResponse = stored(&mut change, DEVELOPMENT, id).await?;
    let mut update = Update::new("oe_property_dev_development");
    put(&mut update, "name", sent.name, "");
    put(&mut update, "description", sent.description, "");
    put(&mut update, "dev_type", sent.kind, "");
    put(&mut update, "location_address", sent.address, "");
    put(&mut update, "country_code", sent.country, "");
    put(&mut update, "latitude", sent.latitude.map(text_of), "::text::numeric");
    put(&mut update, "longitude", sent.longitude.map(text_of), "::text::numeric");
    put(&mut update, "total_plots", sent.plots, "");
    put(&mut update, "total_area_m2", text_of(sent.area), "::text::numeric");
    put(&mut update, "total_floors", sent.floors, "");
    put(&mut update, "sales_phase", sent.phase, "");
    put(&mut update, "start_date", sent.start, "");
    put(&mut update, "launch_date", sent.launch, "");
    put(&mut update, "completion_date", sent.completion, "");
    put(&mut update, "marketing_brief", sent.brief, "");
    put(&mut update, "status", sent.status, "");
    put(&mut update, "units", sent.units, "");
    put(&mut update, "sales_target_amount", text_of(sent.target), "::text::numeric");
    put(&mut update, "currency", sent.currency, "");
    put(&mut update, "developer_name", sent.developer, "");
    put(&mut update, "architect_name", sent.architect, "");
    put(&mut update, "general_contractor_name", sent.contractor, "");
    put(&mut update, "cover_image_url", sent.cover, "");
    put(&mut update, "brochure_url", sent.brochure, "");
    put(&mut update, "website_url", sent.website, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<DevelopmentResponse>(change, update, DEVELOPMENT, id).await
}

// House types.

struct Model {
    name: Option<String>,
    bedrooms: Option<i32>,
    bathrooms: Option<i32>,
    area: Option<Num>,
    footprint: Option<Num>,
    levels: Option<i32>,
    base: Option<Num>,
    currency: Option<String>,
    bim: Option<Option<String>>,
    thumbnail: Option<Option<String>>,
    description: Option<Option<String>>,
    metadata: Option<Record>,
}

fn model(fields: &Fields) -> Result<Model, Stop> {
    Ok(Model {
        name: filled(fields.get("name", words(255))?)?,
        bedrooms: filled(fields.get("bedrooms", count(0, i32::MAX))?)?,
        bathrooms: filled(fields.get("bathrooms", count(0, i32::MAX))?)?,
        area: filled(fields.get("total_area_m2", price(18, 2))?)?,
        footprint: filled(fields.get("footprint_m2", price(18, 2))?)?,
        levels: filled(fields.get("levels", count(1, i32::MAX))?)?,
        base: filled(fields.get("base_price", price(18, 2))?)?,
        currency: filled(fields.get("currency", words(8))?)?,
        bim: fields.get("bim_model_ref", words(120))?.sent(),
        thumbnail: fields.get("thumbnail_url", words(1024))?.sent(),
        description: fields.get("description", words(usize::MAX))?.sent(),
        metadata: filled(fields.get("metadata", meta)?)?,
    })
}

struct NewHouseType {
    development: String,
    code: String,
    model: Model,
}

impl Input for NewHouseType {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            development: fields.get("development_id", id)?.required()?,
            code: fields.get("code", stripped(1, 50))?.required()?,
            model: model(fields)?,
        })
    }
}

async fn create_house_type(ctx: Ctx, user: Principal, new: NewHouseType, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::DEVELOPMENT, &new.development).await?;
    let NewHouseType { development, code, model } = new;
    let area = model.area.unwrap_or(Num::ZERO);
    let footprint = model.footprint.unwrap_or(Num::ZERO);
    let base = model.base.unwrap_or(Num::ZERO);
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_house_type (id, created_at, updated_at, development_id, code, name, bedrooms, \
         bathrooms, total_area_m2, footprint_m2, levels, base_price, currency, bim_model_ref, thumbnail_url, \
         description, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::numeric, $8::text::numeric, $9, $10::text::numeric, $11, \
         $12, $13, $14, $15::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&development)
    .bind(&code)
    .bind(model.name.unwrap_or_default())
    .bind(model.bedrooms.unwrap_or(0))
    .bind(model.bathrooms.unwrap_or(0))
    .bind(area.to_string())
    .bind(footprint.to_string())
    .bind(model.levels.unwrap_or(1))
    .bind(base.to_string())
    .bind(model.currency.unwrap_or_default())
    .bind(model.bim.flatten())
    .bind(model.thumbnail.flatten())
    .bind(model.description.flatten())
    .bind(dumped(model.metadata.unwrap_or_default()))
    .execute(change.db())
    .await?;
    let mut row: HouseTypeResponse = stored(&mut change, HOUSE_TYPE, &id).await?;
    row.total_area_m2 = amounted(area)?;
    row.footprint_m2 = amounted(footprint)?;
    row.base_price = amounted(base)?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

struct HouseTypeChange(Model);

impl Input for HouseTypeChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        model(fields).map(Self)
    }
}

async fn update_house_type(
    ctx: Ctx,
    user: Principal,
    HouseTypeChange(sent): HouseTypeChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "ht_id", of::HOUSE_TYPE).await?;
    hold(&mut change, lock!("oe_property_dev_house_type"), id).await?;
    let before: HouseTypeResponse = stored(&mut change, HOUSE_TYPE, id).await?;
    let mut update = Update::new("oe_property_dev_house_type");
    put(&mut update, "name", sent.name, "");
    put(&mut update, "bedrooms", sent.bedrooms, "");
    put(&mut update, "bathrooms", sent.bathrooms, "");
    put(&mut update, "total_area_m2", text_of(sent.area), "::text::numeric");
    put(&mut update, "footprint_m2", text_of(sent.footprint), "::text::numeric");
    put(&mut update, "levels", sent.levels, "");
    put(&mut update, "base_price", text_of(sent.base), "::text::numeric");
    put(&mut update, "currency", sent.currency, "");
    put(&mut update, "bim_model_ref", sent.bim, "");
    put(&mut update, "thumbnail_url", sent.thumbnail, "");
    put(&mut update, "description", sent.description, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<HouseTypeResponse>(change, update, HOUSE_TYPE, id).await
}

async fn delete_house_type(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "ht_id", of::HOUSE_TYPE).await?;
    let lock = lock!("oe_property_dev_house_type");
    remove(change, lock, "DELETE FROM oe_property_dev_house_type WHERE id = $1", id).await
}

// Variants.

struct NewVariant {
    house_type: String,
    code: String,
    name: String,
    percent: Num,
    description: Option<String>,
    metadata: Record,
}

impl Input for NewVariant {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            house_type: fields.get("house_type_id", id)?.required()?,
            code: fields.get("code", stripped(1, 50))?.required()?,
            name: fields.get("name", words(255))?.or(String::new())?,
            percent: fields.get("modifier_pct", decimal(5, 2))?.or(Num::ZERO)?,
            description: fields.get("description", words(usize::MAX))?.optional(),
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

async fn create_variant(ctx: Ctx, user: Principal, new: NewVariant, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::HOUSE_TYPE, &new.house_type).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_house_type_variant (id, created_at, updated_at, house_type_id, code, name, \
         modifier_pct, description, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6, $7::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.house_type)
    .bind(&new.code)
    .bind(&new.name)
    .bind(new.percent.to_string())
    .bind(&new.description)
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let mut row: HouseTypeVariantResponse = stored(&mut change, VARIANT, &id).await?;
    row.modifier_pct = amounted(new.percent)?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

struct VariantChange {
    name: Option<String>,
    percent: Option<Num>,
    description: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for VariantChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", words(255))?)?,
            percent: filled(fields.get("modifier_pct", decimal(5, 2))?)?,
            description: fields.get("description", words(usize::MAX))?.sent(),
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

async fn update_variant(ctx: Ctx, user: Principal, sent: VariantChange, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "v_id", of::VARIANT).await?;
    hold(&mut change, lock!("oe_property_dev_house_type_variant"), id).await?;
    let before: HouseTypeVariantResponse = stored(&mut change, VARIANT, id).await?;
    let mut update = Update::new("oe_property_dev_house_type_variant");
    put(&mut update, "name", sent.name, "");
    put(&mut update, "modifier_pct", text_of(sent.percent), "::text::numeric");
    put(&mut update, "description", sent.description, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<HouseTypeVariantResponse>(change, update, VARIANT, id).await
}

async fn delete_variant(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "v_id", of::VARIANT).await?;
    let lock = lock!("oe_property_dev_house_type_variant");
    remove(change, lock, "DELETE FROM oe_property_dev_house_type_variant WHERE id = $1", id).await
}
