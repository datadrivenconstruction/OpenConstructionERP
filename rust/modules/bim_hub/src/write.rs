//! Federations and their members, models, quantity maps and saved element groups.
//!
//! Every refusal of Python is worded in the language of the caller or comes from a check that is not
//! here, so it is forwarded. Python keeps no history of these changes and publishes no event.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    body::{flag, id, one_of, record, stripped},
    json::dumps,
    moment, new_id,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{Federation, FullFederation, Member, QuantityMap, may_open};

const REFUSED: Stop = Stop::Forward("a refusal that Python words");
const DISCIPLINES: [&str; 6] = ["arch", "struct", "mep", "landscape", "civil", "other"];
const PINS: [&str; 2] = ["pinned", "latest"];
/// The key of model metadata that only the apply of quantity rules writes.
const RECEIPTS: &str = "quantity_map_apply_receipts";

pub(crate) fn routes(module: Module) -> Module {
    let of_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    let create = of_record("bim.create");
    let edit = of_record("bim.update");
    let remove = of_record("bim.delete");
    macro_rules! path {
        ($tail:literal) => {
            concat!("/api/v1/bim-hub/", $tail)
        };
    }
    let one = path!("federations/{federation_id}");
    let joined = path!("federations/{federation_id}/models");
    let part = path!("federations/{federation_id}/models/{model_id}");
    let group = path!("element-groups/{group_id}");
    let maps = path!("quantity-maps/");
    let map = path!("quantity-maps/{map_id}");
    module
        .write_body("create_federation", Method::POST, path!("federations/"), create, State::On, create_federation)
        .write_body("update_federation", Method::PUT, one, edit, State::On, update_federation)
        .write("delete_federation", Method::DELETE, one, remove, State::On, delete_federation)
        .write_body("add_federation_member", Method::POST, joined, edit, State::On, add_member)
        .write_body("patch_federation_member", Method::PATCH, part, edit, State::On, patch_member)
        .write("remove_federation_member", Method::DELETE, part, edit, State::On, remove_member)
        .write("delete_element_group", Method::DELETE, group, remove, State::On, delete_group)
        .write_body("create_quantity_map", Method::POST, maps, create, State::On, create_map)
        .write_body("update_quantity_map", Method::PATCH, map, edit, State::On, update_map)
        .write_body("create_model", Method::POST, "/api/v1/bim-hub/", create, State::On, create_model)
        .write_body("update_model", Method::PATCH, path!("{model_id}"), edit, State::On, update_model)
}

fn done(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("Python logs no activity for this change"),
        Events::Silent("and publishes no event"),
    )
}

/// The project of a row, locked, after the caller was let into it.
async fn open_row(
    ctx: &Ctx,
    user: &Principal,
    db: &mut PgConnection,
    sql: &'static str,
    id: &str,
) -> Result<String, Stop> {
    let project: Option<String> = sqlx::query_scalar(sql).bind(id).fetch_optional(db).await?;
    let project = project.ok_or(REFUSED)?;
    may_open(ctx, user, &project).await?;
    Ok(project)
}

const A_FEDERATION: &str = "SELECT project_id::text FROM oe_bim_federation WHERE id = $1 FOR UPDATE";

/// A field of a column that takes no null.
fn kept<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(REFUSED),
        sent => Ok(sent.flatten()),
    }
}

// Federations.

/// `FederationOriginOffset`: three numbers, no other field.
fn offset(value: &Value) -> Option<Value> {
    let object = value.as_object()?;
    if !object.keys().all(|key| matches!(key.as_str(), "x" | "y" | "z")) {
        return None;
    }
    let axis = |name: &str| match object.get(name) {
        None => Some(0.0),
        // Python writes very small and very large numbers with another exponent.
        Some(value) => value.as_f64().filter(|at| *at == 0.0 || (1e-4..1e15).contains(&at.abs())),
    };
    Some(json!({"x": axis("x")?, "y": axis("y")?, "z": axis("z")?}))
}

struct FederationBody {
    project: Option<String>,
    name: Option<String>,
    description: Option<Option<String>>,
    offset: Option<Value>,
    units: Option<String>,
}

impl Input for FederationBody {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.optional(),
            name: kept(fields.get("name", stripped(1, 255))?.sent())?,
            description: fields.get("description", stripped(0, usize::MAX))?.sent(),
            offset: kept(fields.get("origin_offset", offset)?.sent())?,
            units: kept(fields.get("shared_units", stripped(1, 20))?.sent())?,
        })
    }
}

async fn name_free(db: &mut PgConnection, project: &str, name: &str, but: &str) -> Result<(), Stop> {
    let taken: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_bim_federation \
         WHERE project_id = $1 AND lower(trim(name)) = $2 AND id <> $3)",
    )
    .bind(project)
    .bind(name.trim().to_lowercase())
    .bind(but)
    .fetch_one(db)
    .await?;
    if taken { Err(REFUSED) } else { Ok(()) }
}

async fn federation(db: &mut PgConnection, id: &str) -> Result<Federation, Stop> {
    sqlx::query_as(federations!("WHERE t.id = $1")).bind(id).fetch_one(db).await.map_err(failed)
}

async fn create_federation(
    ctx: Ctx,
    user: Principal,
    new: FederationBody,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = new.project.ok_or(REFUSED)?;
    let name = new.name.ok_or(REFUSED)?;
    may_open(&ctx, &user, &project).await?;
    name_free(change.db(), &project, &name, "").await?;
    let id = new_id();
    let at = new.offset.unwrap_or_else(|| json!({"x": 0.0, "y": 0.0, "z": 0.0}));
    sqlx::query(
        "INSERT INTO oe_bim_federation (id, created_at, updated_at, project_id, name, description, origin_offset, \
         shared_units, version_number) SELECT $1, t, t, $2, $3, $4, $5::text::json, $6, 0 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&project)
    .bind(&name)
    .bind(new.description.flatten())
    .bind(dumps(&at))
    .bind(new.units.unwrap_or_else(|| "m".to_owned()))
    .execute(change.db())
    .await?;
    let reply = Reply::json(&federation(change.db(), &id).await?)?.created();
    Ok(done(change, reply))
}

async fn update_federation(
    ctx: Ctx,
    user: Principal,
    new: FederationBody,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("federation_id")?;
    let project = open_row(&ctx, &user, change.db(), A_FEDERATION, id).await?;
    let mut update = Update::new("oe_bim_federation");
    if let Some(name) = new.name {
        name_free(change.db(), &project, &name, id).await?;
        update.put("name", name, "");
    }
    if let Some(description) = new.description {
        update.put("description", description, "");
    }
    if let Some(at) = new.offset {
        update.put("origin_offset", dumps(&at), "::text::json");
    }
    if let Some(units) = new.units {
        update.put("shared_units", units, "");
    }
    update.run(id, change.db()).await?;
    let held = federation(change.db(), id).await?;
    let members = members(change.db(), id).await?;
    let reply = Reply::json(&FullFederation { federation: held, members })?;
    Ok(done(change, reply))
}

async fn delete_federation(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("federation_id")?;
    open_row(&ctx, &user, change.db(), A_FEDERATION, id).await?;
    sqlx::query("DELETE FROM oe_bim_federation WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

// Members.

macro_rules! members {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, t.federation_id, t.bim_model_id, t.discipline, t.color_hint, t.visible, t.z_order, \
             t.opacity, t.pin_mode, t.cde_container_id, t.cde_revision_id, t.cde_revision_code, \
             t.update_notice::text AS update_notice, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_bim_federation_model t ",
            $tail
        )
    };
}

async fn members(db: &mut PgConnection, federation: &str) -> Result<Vec<Member>, Stop> {
    sqlx::query_as(members!("WHERE t.federation_id = $1 ORDER BY t.z_order, t.created_at, t.id"))
        .bind(federation)
        .fetch_all(db)
        .await
        .map_err(failed)
}

async fn member(db: &mut PgConnection, id: &str) -> Result<Member, Stop> {
    sqlx::query_as(members!("WHERE t.id = $1")).bind(id).fetch_one(db).await.map_err(failed)
}

/// Whether a document of the project names the model as its source: then the CDE link is Python's.
async fn filed(db: &mut PgConnection, project: &str, model: &str) -> Result<bool, Stop> {
    Ok(sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_documents_document \
         WHERE project_id = $1 AND metadata::jsonb ->> 'source_id' = $2)",
    )
    .bind(project)
    .bind(model)
    .fetch_one(db)
    .await?)
}

fn opacity(value: &Value) -> Option<f64> {
    value.as_f64().filter(|share| (0.05..=1.0).contains(share))
}

fn order(value: &Value) -> Option<i32> {
    value.as_i64().and_then(|at| i32::try_from(at).ok())
}

struct NewMember {
    model: String,
    discipline: String,
    color: Option<String>,
    visible: bool,
    order: i32,
    opacity: f64,
    pin: String,
}

impl Input for NewMember {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            model: fields.get("bim_model_id", id)?.required()?,
            discipline: fields.get("discipline", one_of(&DISCIPLINES))?.or("other".to_owned())?,
            color: fields.get("color_hint", stripped(0, 20))?.optional(),
            visible: fields.get("visible", flag)?.or(true)?,
            order: fields.get("z_order", order)?.or(0)?,
            opacity: fields.get("opacity", opacity)?.or(1.0)?,
            pin: fields.get("pin_mode", one_of(&PINS))?.or("pinned".to_owned())?,
        })
    }
}

async fn add_member(ctx: Ctx, user: Principal, new: NewMember, mut change: Change) -> Result<Written, Stop> {
    let federation = ctx.id("federation_id")?;
    let project = open_row(&ctx, &user, change.db(), A_FEDERATION, federation).await?;
    let fits: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_bim_model WHERE id = $1 AND project_id = $2) \
         AND NOT EXISTS (SELECT 1 FROM oe_bim_federation_model WHERE federation_id = $3 AND bim_model_id = $1)",
    )
    .bind(&new.model)
    .bind(&project)
    .bind(federation)
    .fetch_one(change.db())
    .await?;
    if !fits {
        return Err(REFUSED);
    }
    if filed(change.db(), &project, &new.model).await? {
        return Err(Stop::Forward("the model is filed in the CDE"));
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_bim_federation_model (id, created_at, updated_at, federation_id, bim_model_id, discipline, \
         color_hint, visible, z_order, opacity, pin_mode) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(federation)
    .bind(&new.model)
    .bind(&new.discipline)
    .bind(new.color)
    .bind(new.visible)
    .bind(new.order)
    .bind(new.opacity)
    .bind(&new.pin)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&member(change.db(), &id).await?)?.created();
    Ok(done(change, reply))
}

struct MemberPatch {
    discipline: Option<String>,
    color: Option<Option<String>>,
    visible: Option<bool>,
    opacity: Option<f64>,
    order: Option<i32>,
    pin: Option<String>,
    container: Option<Option<String>>,
}

impl Input for MemberPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let color = |value: &Value| {
            stripped(7, 7)(value)
                .filter(|text| text.starts_with('#') && text[1..].chars().all(|c| c.is_ascii_hexdigit()))
        };
        Ok(Self {
            discipline: kept(fields.get("discipline", stripped(0, 50))?.sent())?,
            color: fields.get("color_hint", color)?.sent(),
            visible: kept(fields.get("visible", flag)?.sent())?,
            opacity: kept(fields.get("opacity", opacity)?.sent())?,
            order: kept(fields.get("z_order", order)?.sent())?,
            pin: kept(fields.get("pin_mode", one_of(&PINS))?.sent())?,
            container: fields.get("cde_container_id", id)?.sent(),
        })
    }
}

#[derive(FromRow)]
struct HeldMember {
    id: String,
    discipline: String,
    color_hint: Option<String>,
    visible: bool,
    z_order: i32,
    opacity: f64,
    pin_mode: String,
    cde_container_id: Option<String>,
    cde_revision_id: Option<String>,
}

async fn held_member(db: &mut PgConnection, federation: &str, model: &str) -> Result<HeldMember, Stop> {
    let held: Option<HeldMember> = sqlx::query_as(
        "SELECT id::text, discipline, color_hint, visible, z_order, opacity::float8 AS opacity, pin_mode, \
         cde_container_id::text, cde_revision_id::text \
         FROM oe_bim_federation_model WHERE federation_id = $1 AND bim_model_id = $2 FOR UPDATE",
    )
    .bind(federation)
    .bind(model)
    .fetch_optional(db)
    .await?;
    held.ok_or(REFUSED)
}

async fn patch_member(ctx: Ctx, user: Principal, new: MemberPatch, mut change: Change) -> Result<Written, Stop> {
    let federation = ctx.id("federation_id")?;
    let model = ctx.id("model_id")?;
    let project = open_row(&ctx, &user, change.db(), A_FEDERATION, federation).await?;
    let held = held_member(change.db(), federation, model).await?;
    let container = new.container.clone().unwrap_or_else(|| held.cde_container_id.clone());
    if container.is_some() && held.cde_revision_id.is_none() && filed(change.db(), &project, model).await? {
        return Err(Stop::Forward("the model is filed in the CDE"));
    }
    let mut update = Update::new("oe_bim_federation_model");
    if let Some(discipline) = new.discipline {
        update.set("discipline", &held.discipline, discipline);
    }
    if let Some(color) = new.color {
        update.set("color_hint", &held.color_hint, color);
    }
    if let Some(visible) = new.visible {
        update.set("visible", &held.visible, visible);
    }
    if let Some(share) = new.opacity {
        update.set("opacity", &held.opacity, share);
    }
    if let Some(at) = new.order {
        update.set("z_order", &held.z_order, at);
    }
    if let Some(pin) = new.pin {
        update.set("pin_mode", &held.pin_mode, pin);
    }
    if let Some(container) = new.container {
        update.set("cde_container_id", &held.cde_container_id, container);
    }
    update.run(&held.id, change.db()).await?;
    let reply = Reply::json(&member(change.db(), &held.id).await?)?;
    Ok(done(change, reply))
}

async fn remove_member(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let federation = ctx.id("federation_id")?;
    open_row(&ctx, &user, change.db(), A_FEDERATION, federation).await?;
    let held = held_member(change.db(), federation, ctx.id("model_id")?).await?;
    sqlx::query("DELETE FROM oe_bim_federation_model WHERE id = $1").bind(&held.id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

// Element groups.

async fn delete_group(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("group_id")?;
    let sql = "SELECT project_id::text FROM oe_bim_element_group WHERE id = $1 FOR UPDATE";
    open_row(&ctx, &user, change.db(), sql, id).await?;
    sqlx::query("DELETE FROM oe_bim_element_group WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

// Quantity maps.

/// A plain positive number; every other spelling `Decimal` takes is Python's.
fn plain(text: &str) -> Option<f64> {
    let (whole, part) = text.split_once('.').unwrap_or((text, "0"));
    let digits = |run: &str| !run.is_empty() && run.len() <= 15 && run.bytes().all(|b| b.is_ascii_digit());
    if digits(whole) && digits(part) { text.parse().ok() } else { None }
}

fn multiplier(value: &Value) -> Option<String> {
    stripped(1, 20)(value).filter(|text| plain(text).is_some_and(|number| number > 0.0))
}

fn waste(value: &Value) -> Option<String> {
    stripped(1, 10)(value).filter(|text| plain(text).is_some_and(|number| number <= 100.0))
}

/// `dict[str, str]`
fn translations(value: &Value) -> Option<Value> {
    value.as_object().filter(|names| names.values().all(Value::is_string)).map(|_| value.clone())
}

fn object(value: &Value) -> Option<Value> {
    record(value).map(Value::Object)
}

struct MapBody {
    org: Option<String>,
    project: Option<String>,
    name: Option<String>,
    names: Option<Option<Value>>,
    element_type: Option<Option<String>>,
    source: Option<String>,
    multiplier: Option<String>,
    unit: Option<Option<String>>,
    waste: Option<String>,
    target: Option<Option<Value>>,
    active: Option<bool>,
    metadata: Option<Map<String, Value>>,
}

impl Input for MapBody {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // A condition on properties is judged by Python's rule engine.
        if fields.get("property_filter", object)?.optional().is_some() {
            return Err(Stop::Forward("a property condition"));
        }
        Ok(Self {
            org: fields.get("org_id", id)?.optional(),
            project: fields.get("project_id", id)?.optional(),
            name: kept(fields.get("name", stripped(1, 255))?.sent())?,
            names: fields.get("name_translations", translations)?.sent(),
            element_type: fields.get("element_type_filter", stripped(0, 100))?.sent(),
            source: kept(fields.get("quantity_source", stripped(1, 100))?.sent())?,
            multiplier: kept(fields.get("multiplier", multiplier)?.sent())?,
            unit: fields.get("unit", stripped(0, 20))?.sent(),
            waste: kept(fields.get("waste_factor_pct", waste)?.sent())?,
            target: fields.get("boq_target", object)?.sent(),
            active: kept(fields.get("is_active", flag)?.sent())?,
            metadata: kept(fields.get("metadata", record)?.sent())?,
        })
    }
}

async fn quantity_map(db: &mut PgConnection, id: &str) -> Result<QuantityMap, Stop> {
    sqlx::query_as(concat!(
        "SELECT t.id, t.org_id, t.project_id, t.name, t.name_translations::text AS name_translations, ",
        "t.element_type_filter, t.property_filter::text AS property_filter, t.quantity_source, t.multiplier, ",
        "t.unit, t.waste_factor_pct, t.boq_target::text AS boq_target, t.is_active, ",
        "COALESCE(NULLIF(t.metadata::text, 'null'), '{}') AS metadata, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_bim_quantity_map t WHERE t.id = $1"
    ))
    .bind(id)
    .fetch_one(db)
    .await
    .map_err(failed)
}

/// A rule may name a saved group, and only one of its own project.
async fn rule_group(db: &mut PgConnection, project: Option<&str>, metadata: &Map<String, Value>) -> Result<(), Stop> {
    let group = match metadata.get("element_group_id") {
        None | Some(Value::Null) => return Ok(()),
        Some(Value::String(group)) if group.is_empty() => return Ok(()),
        Some(value) => id(value).ok_or(REFUSED)?,
    };
    let found: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_bim_element_group WHERE id = $1 AND project_id = $2)")
            .bind(group)
            .bind(project.ok_or(REFUSED)?)
            .fetch_one(db)
            .await?;
    if found { Ok(()) } else { Err(REFUSED) }
}

fn stored(value: Option<Value>) -> Result<Option<Stored<Option<Record>>>, Stop> {
    value.map(Stored::sent).transpose()
}

async fn create_map(ctx: Ctx, user: Principal, new: MapBody, mut change: Change) -> Result<Written, Stop> {
    let name = new.name.ok_or(REFUSED)?;
    let source = new.source.ok_or(REFUSED)?;
    if let Some(project) = &new.project {
        may_open(&ctx, &user, project).await?;
    }
    let metadata = new.metadata.unwrap_or_default();
    rule_group(change.db(), new.project.as_deref(), &metadata).await?;
    let names = new.names.flatten();
    let target = new.target.flatten();
    let metadata = Value::Object(metadata);
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_bim_quantity_map (id, created_at, updated_at, org_id, project_id, name, name_translations, \
         element_type_filter, quantity_source, multiplier, unit, waste_factor_pct, boq_target, is_active, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5::text::json, $6, $7, $8, $9, $10, $11::text::json, $12, $13::text::json \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(new.org)
    .bind(new.project)
    .bind(name)
    .bind(names.as_ref().map(dumps))
    .bind(new.element_type.flatten())
    .bind(source)
    .bind(new.multiplier.unwrap_or_else(|| "1".to_owned()))
    .bind(new.unit.flatten())
    .bind(new.waste.unwrap_or_else(|| "0".to_owned()))
    .bind(target.as_ref().map(dumps))
    .bind(new.active.unwrap_or(true))
    .bind(dumps(&metadata))
    .execute(change.db())
    .await?;
    let mut row = quantity_map(change.db(), &id).await?;
    // Python answers the objects as they were sent, not as the column sorts them.
    row.name_translations = stored(names)?;
    row.boq_target = stored(target)?;
    row.metadata = Stored::sent(metadata)?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

/// `{**held, **sent}`: the held keys in their order, then the new ones.
fn merged(held: Option<String>, sent: Map<String, Value>) -> Value {
    let held = held.and_then(|text| serde_json::from_str::<Value>(&text).ok());
    let mut all = match held {
        Some(Value::Object(map)) => map,
        _ => Map::new(),
    };
    all.extend(sent);
    Value::Object(all)
}

async fn update_map(ctx: Ctx, user: Principal, new: MapBody, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("map_id")?;
    let held: Option<(Option<String>, Option<String>)> =
        sqlx::query_as("SELECT project_id::text, metadata::text FROM oe_bim_quantity_map WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, metadata) = held.ok_or(REFUSED)?;
    match &project {
        Some(project) => may_open(&ctx, &user, project).await?,
        None if user.is_admin() => {}
        None => return Err(REFUSED),
    }
    if let Some(sent) = &new.metadata
        && sent.contains_key("element_group_id")
    {
        rule_group(change.db(), project.as_deref(), sent).await?;
    }
    let mut update = Update::new("oe_bim_quantity_map");
    if let Some(name) = new.name {
        update.put("name", name, "");
    }
    let names = new.names;
    if let Some(names) = &names {
        update.put("name_translations", names.as_ref().map(dumps), "::text::json");
    }
    if let Some(element_type) = new.element_type {
        update.put("element_type_filter", element_type, "");
    }
    if let Some(source) = new.source {
        update.put("quantity_source", source, "");
    }
    if let Some(multiplier) = new.multiplier {
        update.put("multiplier", multiplier, "");
    }
    if let Some(unit) = new.unit {
        update.put("unit", unit, "");
    }
    if let Some(waste) = new.waste {
        update.put("waste_factor_pct", waste, "");
    }
    let target = new.target;
    if let Some(target) = &target {
        update.put("boq_target", target.as_ref().map(dumps), "::text::json");
    }
    if let Some(active) = new.active {
        update.put("is_active", active, "");
    }
    let all = new.metadata.map(|sent| merged(metadata, sent));
    if let Some(all) = &all {
        update.put("metadata", dumps(all), "::text::json");
    }
    update.run(id, change.db()).await?;
    let mut row = quantity_map(change.db(), id).await?;
    if let Some(names) = names {
        row.name_translations = stored(names)?;
    }
    if let Some(target) = target {
        row.boq_target = stored(target)?;
    }
    if let Some(all) = all {
        row.metadata = Stored::sent(all)?;
    }
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

// Models.

struct ModelBody {
    project: Option<String>,
    name: Option<String>,
    discipline: Option<Option<String>>,
    format: Option<Option<String>>,
    version: Option<String>,
    imported: Option<Option<String>>,
    status: Option<String>,
    elements: Option<i32>,
    storeys: Option<i32>,
    bounds: Option<Option<Value>>,
    file: Option<Option<String>>,
    parent: Option<Option<String>>,
    error: Option<Option<String>>,
    metadata: Option<Option<Map<String, Value>>>,
}

impl Input for ModelBody {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.optional(),
            name: kept(fields.get("name", stripped(1, 255))?.sent())?,
            discipline: fields.get("discipline", stripped(0, 50))?.sent(),
            format: fields.get("model_format", stripped(0, 20))?.sent(),
            version: kept(fields.get("version", stripped(0, 20))?.sent())?,
            imported: fields.get("import_date", stripped(0, 20))?.sent(),
            status: kept(fields.get("status", stripped(0, 50))?.sent())?,
            elements: kept(fields.get("element_count", order)?.sent())?,
            storeys: kept(fields.get("storey_count", order)?.sent())?,
            bounds: fields.get("bounding_box", object)?.sent(),
            file: fields.get("original_file_id", stripped(0, 36))?.sent(),
            parent: fields.get("parent_model_id", id)?.sent(),
            error: fields.get("error_message", stripped(0, usize::MAX))?.sent(),
            metadata: fields.get("metadata", record)?.sent(),
        })
    }
}

#[derive(Serialize, FromRow)]
struct Model {
    id: Id,
    project_id: Id,
    name: String,
    discipline: Option<String>,
    model_format: Option<String>,
    version: String,
    import_date: Option<String>,
    status: String,
    element_count: i32,
    storey_count: i32,
    bounding_box: Option<Stored<Option<Record>>>,
    original_file_id: Option<String>,
    canonical_file_path: Option<String>,
    parent_model_id: Option<Id>,
    error_message: Option<String>,
    #[sqlx(skip)]
    error_code: Option<String>,
    #[sqlx(skip)]
    conversion_artifact_size_mb: Option<f64>,
    #[sqlx(skip)]
    has_original: Option<bool>,
    #[sqlx(skip)]
    has_geometry: bool,
    conversion_stage: Option<String>,
    conversion_started_at: Option<String>,
    conversion_timeout_s: Option<i64>,
    created_by: Option<Id>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

/// A text field of the progress of a conversion, shown while the model is in it.
macro_rules! progress {
    ($key:literal) => {
        concat!(
            "CASE WHEN t.status = 'processing' AND jsonb_typeof(t.metadata::jsonb -> '",
            $key,
            "') = 'string' THEN t.metadata::jsonb ->> '",
            $key,
            "' END AS ",
            $key
        )
    };
}

async fn model(db: &mut PgConnection, id: &str) -> Result<Model, Stop> {
    sqlx::query_as(concat!(
        "SELECT t.id, t.project_id, t.name, t.discipline, t.model_format, t.version, t.import_date, t.status, ",
        "t.element_count, t.storey_count, t.bounding_box::text AS bounding_box, t.original_file_id, ",
        "t.canonical_file_path, t.parent_model_id, t.error_message, ",
        progress!("conversion_stage"),
        ", ",
        progress!("conversion_started_at"),
        ", CASE WHEN t.status = 'processing' AND t.metadata::jsonb ->> 'conversion_timeout_s' ~ '^-?[0-9]{1,15}$' ",
        "AND jsonb_typeof(t.metadata::jsonb -> 'conversion_timeout_s') = 'number' ",
        "THEN (t.metadata::jsonb ->> 'conversion_timeout_s')::bigint END AS conversion_timeout_s, ",
        "t.created_by, COALESCE(NULLIF(t.metadata::text, 'null'), '{}') AS metadata, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_bim_model t WHERE t.id = $1"
    ))
    .bind(id)
    .fetch_one(db)
    .await
    .map_err(failed)
}

async fn create_model(ctx: Ctx, user: Principal, new: ModelBody, mut change: Change) -> Result<Written, Stop> {
    let project = new.project.ok_or(REFUSED)?;
    let name = new.name.ok_or(REFUSED)?;
    may_open(&ctx, &user, &project).await?;
    let mut metadata = new.metadata.map(|sent| sent.ok_or(REFUSED)).transpose()?.unwrap_or_default();
    metadata.remove(RECEIPTS);
    let metadata = Value::Object(metadata);
    let status = new.status.unwrap_or_else(|| "processing".to_owned());
    let bounds = new.bounds.flatten();
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_bim_model (id, created_at, updated_at, project_id, name, discipline, model_format, version, \
         import_date, status, element_count, storey_count, bounding_box, original_file_id, parent_model_id, \
         created_by, metadata) SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, 0, 0, $9::text::json, $10, $11, $12, \
         $13::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&project)
    .bind(name)
    .bind(new.discipline.flatten())
    .bind(new.format.flatten())
    .bind(new.version.unwrap_or_else(|| "1".to_owned()))
    .bind(new.imported.flatten())
    .bind(status)
    .bind(bounds.as_ref().map(dumps))
    .bind(new.file.flatten())
    .bind(new.parent.flatten())
    .bind(&user.id)
    .bind(dumps(&metadata))
    .execute(change.db())
    .await?;
    let mut row = model(change.db(), &id).await?;
    row.bounding_box = stored(bounds)?;
    row.metadata = Stored::sent(metadata)?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

async fn update_model(ctx: Ctx, user: Principal, new: ModelBody, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("model_id")?;
    let held: Option<(String, Option<String>)> =
        sqlx::query_as("SELECT project_id::text, metadata::text FROM oe_bim_model WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, metadata) = held.ok_or(REFUSED)?;
    may_open(&ctx, &user, &project).await?;
    let mut update = Update::new("oe_bim_model");
    if let Some(name) = new.name {
        update.put("name", name, "");
    }
    for (column, value) in [
        ("discipline", new.discipline),
        ("model_format", new.format),
        ("import_date", new.imported),
        ("original_file_id", new.file),
        ("parent_model_id", new.parent),
        ("error_message", new.error),
    ] {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    if let Some(version) = new.version {
        update.put("version", version, "");
    }
    if let Some(status) = new.status {
        update.put("status", status, "");
    }
    if let Some(elements) = new.elements {
        update.put("element_count", elements, "");
    }
    if let Some(storeys) = new.storeys {
        update.put("storey_count", storeys, "");
    }
    let bounds = new.bounds;
    if let Some(bounds) = &bounds {
        update.put("bounding_box", bounds.as_ref().map(dumps), "::text::json");
    }
    let all = new.metadata.map(|sent| {
        let mut sent = sent.unwrap_or_default();
        sent.remove(RECEIPTS);
        merged(metadata, sent)
    });
    if let Some(all) = &all {
        update.put("metadata", dumps(all), "::text::json");
    }
    update.run(id, change.db()).await?;
    let mut row = model(change.db(), id).await?;
    if let Some(bounds) = bounds {
        row.bounding_box = stored(bounds)?;
    }
    if let Some(all) = all {
        row.metadata = Stored::sent(all)?;
    }
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}
