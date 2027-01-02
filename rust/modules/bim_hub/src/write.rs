//! Federations and their members, models, quantity maps and saved element groups.
//!
//! Every refusal of Python is worded in the language of the caller or comes from a check that is not
//! here, so it is forwarded. Python keeps no history of these changes and publishes no event.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{flag, id, one_of, record, stripped},
    json::dumps,
    moment, new_id,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{Federation, FullFederation, Group, GroupRow, Member, QuantityMap, Version, may_open};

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
    let saved = path!("federations/{federation_id}/versions");
    let restored = path!("federations/{federation_id}/versions/{version_number}/restore");
    let switched = path!("federations/{federation_id}/models/{model_id}/switch");
    let autolink = path!("federations/{federation_id}/autolink-cde");
    let groups = path!("element-groups/");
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
        .write_body("save_federation_version", Method::POST, saved, edit, State::On, save_version)
        .write("restore_federation_version", Method::POST, restored, edit, State::On, restore_version)
        .write("autolink_federation_cde", Method::POST, autolink, edit, State::On, autolink_cde)
        .write_body("switch_federation_member", Method::POST, switched, edit, State::On, switch_member)
        .write_body("create_element_group", Method::POST, groups, create, State::On, create_group)
        .write_body("update_element_group", Method::PATCH, group, edit, State::On, update_group)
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

/// A member that has no CDE filing yet.
#[derive(FromRow)]
struct Unfiled {
    id: String,
    model: String,
    project: String,
    revision: Option<String>,
    code: Option<String>,
}

#[derive(Serialize)]
struct Linked {
    linked: u32,
}

/// Fill the CDE container and revision of the members whose model is filed in the CDE.
async fn autolink_cde(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let federation = ctx.id("federation_id")?;
    open_row(&ctx, &user, change.db(), A_FEDERATION, federation).await?;
    let members: Vec<Unfiled> = sqlx::query_as(
        "SELECT f.id::text AS id, m.id::text AS model, m.project_id::text AS project, \
         f.cde_revision_id::text AS revision, f.cde_revision_code AS code \
         FROM oe_bim_federation_model f JOIN oe_bim_model m ON m.id = f.bim_model_id \
         WHERE f.federation_id = $1 AND f.cde_container_id IS NULL FOR UPDATE OF f",
    )
    .bind(federation)
    .fetch_all(change.db())
    .await?;
    let mut linked = 0;
    for member in members {
        let filing: Option<(String, String, Option<String>)> = sqlx::query_as(
            "SELECT r.container_id::text, r.id::text, r.revision_code FROM oe_cde_revision r \
             WHERE r.document_id::text IN (SELECT d.id::text FROM oe_documents_document d \
             WHERE d.project_id = $1 AND d.metadata::jsonb ->> 'source_id' = $2) \
             ORDER BY r.revision_number DESC LIMIT 1",
        )
        .bind(&member.project)
        .bind(&member.model)
        .fetch_optional(change.db())
        .await?;
        let Some((container, revision, code)) = filing else { continue };
        let mut update = Update::new("oe_bim_federation_model");
        update.set("cde_container_id", &None, Some(container));
        update.set("cde_revision_id", &member.revision, Some(revision));
        update.set("cde_revision_code", &member.code, code);
        update.run(&member.id, change.db()).await?;
        linked += 1;
    }
    let reply = Reply::json(&Linked { linked })?;
    Ok(done(change, reply))
}

// Saved versions.

/// Freeze the live composition as the next version and return the id of its row.
async fn freeze(
    db: &mut PgConnection,
    federation: &str,
    label: Option<String>,
    note: Option<String>,
    user: &str,
) -> Result<String, Stop> {
    let (number, origin, units): (Option<i32>, Option<String>, String) =
        sqlx::query_as("SELECT version_number, origin_offset::text, shared_units FROM oe_bim_federation WHERE id = $1")
            .bind(federation)
            .fetch_one(&mut *db)
            .await?;
    let rows: Vec<FrozenMember> = sqlx::query_as(
        "SELECT f.bim_model_id::text, COALESCE(m.name, '') AS model_name, m.version AS model_version, \
         f.discipline, f.color_hint, f.visible, COALESCE(f.opacity, 1)::float8 AS opacity, f.z_order, \
         COALESCE(NULLIF(f.pin_mode, ''), 'pinned') AS pin_mode, f.cde_container_id::text, \
         f.cde_revision_id::text, f.cde_revision_code \
         FROM oe_bim_federation_model f LEFT JOIN oe_bim_model m ON m.id = f.bim_model_id \
         WHERE f.federation_id = $1 ORDER BY f.z_order, f.id::text COLLATE \"C\"",
    )
    .bind(federation)
    .fetch_all(&mut *db)
    .await?;
    let origin = match origin.and_then(|text| serde_json::from_str::<Value>(&text).ok()) {
        Some(Value::Object(map)) => map,
        _ => Map::new(),
    };
    let composition = json!({"origin_offset": origin, "shared_units": units, "members": rows});
    let number = number.unwrap_or(0) + 1;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_bim_federation_version (id, created_at, updated_at, federation_id, version_number, label, \
         note, created_by, composition) SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(federation)
    .bind(number)
    .bind(label)
    .bind(note)
    .bind(user)
    .bind(dumps(&composition))
    .execute(&mut *db)
    .await?;
    let mut update = Update::new("oe_bim_federation");
    update.put("version_number", number, "");
    update.run(federation, db).await?;
    Ok(id)
}

#[derive(Serialize, FromRow)]
struct FrozenMember {
    bim_model_id: String,
    model_name: String,
    model_version: Option<String>,
    discipline: String,
    color_hint: Option<String>,
    visible: bool,
    opacity: f64,
    z_order: i32,
    pin_mode: String,
    cde_container_id: Option<String>,
    cde_revision_id: Option<String>,
    cde_revision_code: Option<String>,
}

struct Label {
    label: Option<String>,
    note: Option<String>,
}

impl Input for Label {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            label: fields.get("label", stripped(0, 255))?.optional(),
            note: fields.get("note", stripped(0, 4000))?.optional(),
        })
    }
}

async fn save_version(ctx: Ctx, user: Principal, new: Label, mut change: Change) -> Result<Written, Stop> {
    let federation = ctx.id("federation_id")?;
    open_row(&ctx, &user, change.db(), A_FEDERATION, federation).await?;
    let id = freeze(change.db(), federation, new.label, new.note, &user.id).await?;
    let row: Version = sqlx::query_as(concat!(
        "SELECT t.id, t.federation_id, t.version_number, t.label, t.note, t.created_by, ",
        moment!("t.created_at"),
        " AS created_at, COALESCE(json_array_length(t.composition::json -> 'members'), 0) AS member_count \
         FROM oe_bim_federation_version t WHERE t.id = $1"
    ))
    .bind(&id)
    .fetch_one(change.db())
    .await?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

/// The members of a saved composition by model, as this crate writes them. Anything else is Python's.
fn frozen(composition: &Value) -> Option<Vec<NewMember>> {
    let entries = composition.get("members")?.as_array()?;
    let text = |entry: &Value, key: &str| match entry.get(key) {
        None | Some(Value::Null) => Some(None),
        Some(Value::String(text)) => Some(Some(text.clone()).filter(|text| !text.is_empty())),
        Some(_) => None,
    };
    let mut all: Vec<NewMember> = Vec::new();
    for entry in entries {
        let member = NewMember {
            model: id(entry.get("bim_model_id")?)?,
            discipline: text(entry, "discipline")?.unwrap_or_else(|| "other".to_owned()),
            color: match entry.get("color_hint") {
                None | Some(Value::Null) => None,
                Some(value) => Some(value.as_str()?.to_owned()),
            },
            visible: entry.get("visible").map_or(Some(true), Value::as_bool)?,
            opacity: entry.get("opacity").map_or(Some(1.0), Value::as_f64).filter(|share| *share != 0.0)?,
            order: entry.get("z_order").map_or(Some(0), order)?,
            pin: text(entry, "pin_mode")?.unwrap_or_else(|| "pinned".to_owned()),
        };
        if all.iter().any(|known| known.model == member.model) {
            return None;
        }
        all.push(member);
    }
    Some(all)
}

async fn restore_version(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let federation = ctx.id("federation_id")?;
    let number: i32 = ctx.word("version_number")?.parse().map_err(|_| REFUSED)?;
    open_row(&ctx, &user, change.db(), A_FEDERATION, federation).await?;
    let composition: Option<String> = sqlx::query_scalar(
        "SELECT composition::text FROM oe_bim_federation_version WHERE federation_id = $1 AND version_number = $2",
    )
    .bind(federation)
    .bind(number)
    .fetch_optional(change.db())
    .await?;
    let composition: Value = composition.and_then(|text| serde_json::from_str(&text).ok()).ok_or(REFUSED)?;
    let unreadable = Stop::Forward("a saved composition of another shape");
    let wanted = frozen(&composition).ok_or(unreadable)?;
    let models: Vec<&str> = wanted.iter().map(|member| member.model.as_str()).collect();
    sqlx::query("DELETE FROM oe_bim_federation_model WHERE federation_id = $1 AND NOT (bim_model_id = ANY($2))")
        .bind(federation)
        .bind(&models)
        .execute(change.db())
        .await?;
    for (member, entry) in wanted.iter().zip(composition["members"].as_array().into_iter().flatten()) {
        restore_member(change.db(), federation, member, entry).await?;
    }
    if let Some(origin) = composition.get("origin_offset").filter(|value| !value.is_null()) {
        let held: Option<String> =
            sqlx::query_scalar("SELECT origin_offset::text FROM oe_bim_federation WHERE id = $1")
                .bind(federation)
                .fetch_one(change.db())
                .await?;
        if held.and_then(|text| serde_json::from_str::<Value>(&text).ok()).as_ref() != Some(origin) {
            let mut update = Update::new("oe_bim_federation");
            update.put("origin_offset", dumps(origin), "::text::json");
            update.run(federation, change.db()).await?;
        }
    }
    freeze(change.db(), federation, Some(format!("Restored v{number}")), None, &user.id).await?;
    let held = self::federation(change.db(), federation).await?;
    let members = members(change.db(), federation).await?;
    let reply = Reply::json(&FullFederation { federation: held, members })?;
    Ok(done(change, reply))
}

async fn restore_member(
    db: &mut PgConnection,
    federation: &str,
    member: &NewMember,
    entry: &Value,
) -> Result<(), Stop> {
    // A link that is not an id is dropped, as Python drops it.
    let link = |key: &str| entry.get(key).and_then(id);
    let code = entry.get("cde_revision_code").and_then(Value::as_str);
    let held: Option<String> = sqlx::query_scalar(
        "SELECT id::text FROM oe_bim_federation_model WHERE federation_id = $1 AND bim_model_id = $2 FOR UPDATE",
    )
    .bind(federation)
    .bind(&member.model)
    .fetch_optional(&mut *db)
    .await?;
    let sql = match &held {
        // Only a row that changes gets a new `updated_at`.
        Some(_) => {
            "UPDATE oe_bim_federation_model SET discipline = $4, color_hint = $5, visible = $6, z_order = $7, \
             opacity = $8, pin_mode = $9, cde_container_id = $10, cde_revision_id = $11, cde_revision_code = $12, \
             update_notice = CASE WHEN update_notice::text <> 'null' THEN 'null' ELSE update_notice END, \
             updated_at = clock_timestamp() WHERE id = $1 AND federation_id = $2 AND bim_model_id = $3 \
             AND (discipline, color_hint, visible, z_order, opacity::float8, pin_mode, cde_container_id::text, \
             cde_revision_id::text, cde_revision_code, COALESCE(update_notice::text, 'null')) IS DISTINCT FROM \
             ($4::text, $5::text, $6::bool, $7::int4, $8::float8, $9::text, $10::text, $11::text, $12::text, 'null')"
        }
        // A model that is gone cannot be brought back.
        None => {
            "INSERT INTO oe_bim_federation_model (id, created_at, updated_at, federation_id, bim_model_id, \
             discipline, color_hint, visible, z_order, opacity, pin_mode, cde_container_id, cde_revision_id, \
             cde_revision_code, update_notice) SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, \
             'null'::json FROM clock_timestamp() t WHERE EXISTS (SELECT 1 FROM oe_bim_model WHERE id = $3)"
        }
    };
    sqlx::query(sql)
        .bind(held.unwrap_or_else(new_id))
        .bind(federation)
        .bind(&member.model)
        .bind(&member.discipline)
        .bind(&member.color)
        .bind(member.visible)
        .bind(member.order)
        .bind(member.opacity)
        .bind(&member.pin)
        .bind(link("cde_container_id"))
        .bind(link("cde_revision_id"))
        .bind(code)
        .execute(db)
        .await?;
    Ok(())
}

struct Switch {
    target: Option<String>,
}

impl Input for Switch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { target: fields.get("target_model_id", id)?.optional() })
    }
}

async fn switch_member(ctx: Ctx, user: Principal, new: Switch, mut change: Change) -> Result<Written, Stop> {
    let federation = ctx.id("federation_id")?;
    let model = ctx.id("model_id")?;
    let project = open_row(&ctx, &user, change.db(), A_FEDERATION, federation).await?;
    let held = held_member(change.db(), federation, model).await?;
    let target = new.target.ok_or(Stop::Forward("the newest version is computed"))?;
    let found: Option<(String, String)> = sqlx::query_as(
        "SELECT t.version, o.name FROM oe_bim_model t \
         LEFT JOIN oe_bim_model c ON c.id = $3 JOIN oe_bim_model o ON o.id = COALESCE(c.id, t.id) \
         WHERE t.id = $1 AND t.project_id = $2 \
         AND lower(btrim(t.status, E' \\t\\n\\r')) IN ('ready', 'complete', 'completed', 'done')",
    )
    .bind(&target)
    .bind(&project)
    .bind(model)
    .fetch_optional(change.db())
    .await?;
    let (version, old) = found.ok_or(REFUSED)?;
    if target != model {
        let taken: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_bim_federation_model WHERE federation_id = $1 AND bim_model_id = $2)",
        )
        .bind(federation)
        .bind(&target)
        .fetch_one(change.db())
        .await?;
        if taken {
            return Err(REFUSED);
        }
        if filed(change.db(), &project, &target).await? {
            return Err(Stop::Forward("the model is filed in the CDE"));
        }
        sqlx::query(
            "UPDATE oe_bim_federation_model SET bim_model_id = $2, \
             update_notice = CASE WHEN update_notice::text <> 'null' THEN 'null' ELSE update_notice END, \
             updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(&held.id)
        .bind(&target)
        .execute(change.db())
        .await?;
        freeze(change.db(), federation, Some(format!("{old} to v{version}")), None, &user.id).await?;
    }
    let reply = Reply::json(&member(change.db(), &held.id).await?)?;
    Ok(done(change, reply))
}

// Element groups. A group that follows a filter is resolved by Python.

/// `#rgb`, `#rrggbb` or `#rrggbbaa`; an empty text is no colour.
fn hex(value: &Value) -> Option<Option<String>> {
    let text = stripped(0, 20)(value)?;
    if text.is_empty() {
        return Some(None);
    }
    let digits = text.strip_prefix('#')?;
    (matches!(digits.len(), 3 | 6 | 8) && digits.bytes().all(|b| b.is_ascii_hexdigit())).then_some(Some(text))
}

fn ids(value: &Value) -> Option<Vec<String>> {
    value.as_array()?.iter().map(id).collect()
}

struct GroupBody {
    name: Option<String>,
    description: Option<Option<String>>,
    folder: Option<Option<String>>,
    model: Option<Option<String>>,
    dynamic: Option<bool>,
    filtered: bool,
    members: Option<Vec<String>>,
    color: Option<Option<String>>,
    metadata: Option<Map<String, Value>>,
}

impl Input for GroupBody {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let criteria = kept(fields.get("filter_criteria", record)?.sent())?;
        // A filter is checked and resolved by Python.
        if criteria.as_ref().is_some_and(|criteria| !criteria.is_empty()) {
            return Err(Stop::Forward("a group filter"));
        }
        Ok(Self {
            name: kept(fields.get("name", stripped(1, 255))?.sent())?,
            description: fields.get("description", stripped(0, usize::MAX))?.sent(),
            // A blank folder is none.
            folder: fields
                .get("folder", stripped(0, 255))?
                .sent()
                .map(|folder| folder.filter(|folder| !folder.is_empty())),
            model: fields.get("model_id", id)?.sent(),
            dynamic: kept(fields.get("is_dynamic", flag)?.sent())?,
            filtered: criteria.is_some(),
            members: kept(fields.get("element_ids", ids)?.sent())?,
            color: fields.get("color", hex)?.sent().map(Option::flatten),
            metadata: kept(fields.get("metadata", record)?.sent())?,
        })
    }
}

async fn model_of(db: &mut PgConnection, project: &str, model: &str) -> Result<(), Stop> {
    let held: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_bim_model WHERE id = $1 AND project_id = $2)")
        .bind(model)
        .bind(project)
        .fetch_one(db)
        .await?;
    if held { Ok(()) } else { Err(REFUSED) }
}

async fn name_of_group_free(db: &mut PgConnection, project: &str, name: &str, but: &str) -> Result<(), Stop> {
    let taken: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_bim_element_group WHERE project_id = $1 AND name = $2 AND id <> $3)",
    )
    .bind(project)
    .bind(name)
    .bind(but)
    .fetch_one(db)
    .await?;
    if taken { Err(REFUSED) } else { Ok(()) }
}

async fn group_reply(db: &mut PgConnection, id: &str) -> Result<Reply, Stop> {
    let row: GroupRow = sqlx::query_as(concat!(
        "SELECT t.id, t.project_id, t.model_id, t.name, t.description, t.folder, t.is_dynamic, ",
        "COALESCE(NULLIF(t.filter_criteria::text, 'null'), '{}') AS filter_criteria, ",
        "COALESCE(NULLIF(t.element_ids::text, 'null'), '[]') AS element_ids, t.element_count, t.color, ",
        "t.created_by, COALESCE(NULLIF(t.metadata::text, 'null'), '{}') AS metadata, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_bim_element_group t WHERE t.id = $1"
    ))
    .bind(id)
    .fetch_one(db)
    .await
    .map_err(failed)?;
    let members = row.element_ids.0;
    if !members.iter().all(|member| oe_core::text::is_id(member)) {
        return Err(Stop::Forward("a member id in another spelling"));
    }
    Reply::json(&Group {
        id: row.id,
        project_id: row.project_id,
        model_id: row.model_id,
        name: row.name,
        description: row.description,
        folder: row.folder,
        is_dynamic: row.is_dynamic,
        filter_criteria: row.filter_criteria.0,
        member_element_ids: members.clone(),
        element_ids: members,
        element_count: row.element_count,
        color: row.color,
        created_by: row.created_by,
        metadata: row.metadata.0,
        created_at: row.created_at,
        updated_at: row.updated_at,
    })
}

async fn create_group(ctx: Ctx, user: Principal, new: GroupBody, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.query("project_id").filter(|text| oe_core::text::is_id(text)).ok_or(REFUSED)?;
    let name = new.name.ok_or(REFUSED)?;
    if new.dynamic.unwrap_or(true) {
        return Err(Stop::Forward("a group that follows a filter"));
    }
    may_open(&ctx, &user, project).await?;
    let model = new.model.flatten();
    if let Some(model) = &model {
        model_of(change.db(), project, model).await?;
    }
    name_of_group_free(change.db(), project, &name, "").await?;
    let members = new.members.unwrap_or_default();
    let count = i32::try_from(members.len()).map_err(|_| REFUSED)?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_bim_element_group (id, created_at, updated_at, project_id, model_id, name, description, \
         folder, is_dynamic, filter_criteria, element_ids, element_count, color, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, false, '{}'::json, $7::text::json, $8, $9, $10, $11::text::json \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(model)
    .bind(name)
    .bind(new.description.flatten())
    .bind(new.folder.flatten())
    .bind(dumps(&json!(members)))
    .bind(count)
    .bind(new.color.flatten())
    .bind(&user.id)
    .bind(dumps(&Value::Object(new.metadata.unwrap_or_default())))
    .execute(change.db())
    .await?;
    let reply = group_reply(change.db(), &id).await?.created();
    Ok(done(change, reply))
}

#[derive(FromRow)]
struct HeldGroup {
    project_id: String,
    model_id: Option<String>,
    name: String,
    description: Option<String>,
    folder: Option<String>,
    is_dynamic: bool,
    filter_criteria: Option<String>,
    element_ids: Option<String>,
    element_count: i32,
    color: Option<String>,
    metadata: Option<String>,
}

/// The value of a JSON column.
fn parsed(text: Option<&str>) -> Value {
    text.and_then(|text| serde_json::from_str(text).ok()).unwrap_or(Value::Null)
}

async fn update_group(ctx: Ctx, user: Principal, new: GroupBody, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("group_id")?;
    let held: Option<HeldGroup> = sqlx::query_as(
        "SELECT project_id::text, model_id::text, name, description, folder, is_dynamic, \
         filter_criteria::text, element_ids::text, element_count, color, metadata::text \
         FROM oe_bim_element_group WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let held = held.ok_or(REFUSED)?;
    may_open(&ctx, &user, &held.project_id).await?;
    let resolves = new.filtered || new.model.is_some() || new.dynamic.is_some();
    if resolves && new.dynamic.unwrap_or(held.is_dynamic) {
        return Err(Stop::Forward("a group that follows a filter"));
    }
    if let Some(Some(model)) = &new.model {
        model_of(change.db(), &held.project_id, model).await?;
    }
    let mut update = Update::new("oe_bim_element_group");
    if let Some(name) = new.name {
        name_of_group_free(change.db(), &held.project_id, &name, id).await?;
        update.set("name", &held.name, name);
    }
    if let Some(description) = new.description {
        update.set("description", &held.description, description);
    }
    if let Some(folder) = new.folder {
        update.set("folder", &held.folder, folder);
    }
    if let Some(model) = new.model {
        update.set("model_id", &held.model_id, model);
    }
    if let Some(dynamic) = new.dynamic {
        update.set("is_dynamic", &held.is_dynamic, dynamic);
    }
    if new.filtered && parsed(held.filter_criteria.as_deref()) != json!({}) {
        update.put("filter_criteria", "{}".to_owned(), "::text::json");
    }
    if let Some(members) = new.members {
        let count = i32::try_from(members.len()).map_err(|_| REFUSED)?;
        let members = json!(members);
        if parsed(held.element_ids.as_deref()) != members {
            update.put("element_ids", dumps(&members), "::text::json");
        }
        update.set("element_count", &held.element_count, count);
    }
    if let Some(color) = new.color {
        update.set("color", &held.color, color);
    }
    if let Some(sent) = new.metadata {
        let before = parsed(held.metadata.as_deref());
        let all = merged(held.metadata, sent);
        if before != all {
            update.put("metadata", dumps(&all), "::text::json");
        }
    }
    update.run(id, change.db()).await?;
    let reply = group_reply(change.db(), id).await?;
    Ok(done(change, reply))
}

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
         element_type_filter, property_filter, quantity_source, multiplier, unit, waste_factor_pct, boq_target, \
         is_active, metadata) SELECT $1, t, t, $2, $3, $4, $5::text::json, $6, 'null'::json, $7, $8, $9, $10, $11::text::json, $12, $13::text::json \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(new.org)
    .bind(new.project)
    .bind(name)
    .bind(names.as_ref().map_or_else(none, dumps))
    .bind(new.element_type.flatten())
    .bind(source)
    .bind(new.multiplier.unwrap_or_else(|| "1".to_owned()))
    .bind(new.unit.flatten())
    .bind(new.waste.unwrap_or_else(|| "0".to_owned()))
    .bind(target.as_ref().map_or_else(none, dumps))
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

/// Python stores nothing in such a column as the JSON value, not as NULL.
fn none() -> String {
    "null".to_owned()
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
        update.put("name_translations", names.as_ref().map_or_else(none, dumps), "::text::json");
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
        update.put("boq_target", target.as_ref().map_or_else(none, dumps), "::text::json");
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
pub(crate) struct Model {
    id: Id,
    project_id: Id,
    name: String,
    discipline: Option<String>,
    pub model_format: Option<String>,
    version: String,
    import_date: Option<String>,
    status: String,
    element_count: i32,
    storey_count: i32,
    bounding_box: Option<Stored<Option<Record>>>,
    original_file_id: Option<String>,
    pub canonical_file_path: Option<String>,
    parent_model_id: Option<Id>,
    error_message: Option<String>,
    #[sqlx(skip)]
    error_code: Option<String>,
    #[sqlx(skip)]
    pub conversion_artifact_size_mb: Option<f64>,
    #[sqlx(skip)]
    pub has_original: Option<bool>,
    #[sqlx(skip)]
    pub has_geometry: bool,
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

impl Model {
    /// The stable code of a failed conversion, lifted out of the metadata.
    pub fn read_error_code(&mut self) {
        self.error_code = self.metadata.0.get("error_code").and_then(Value::as_str).map(str::to_owned);
    }
}

pub(crate) async fn model(db: &mut PgConnection, id: &str) -> Result<Model, Stop> {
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
    .bind(bounds.as_ref().map_or_else(none, dumps))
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
        update.put("bounding_box", bounds.as_ref().map_or_else(none, dumps), "::text::json");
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
