//! A new storage location, and removing a location or an item that nothing refers to.
//!
//! What still holds one is counted and named by Python.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Written,
    body::{flag, record, stripped},
    json, moment, new_id,
    stored::{Record, failed},
};
use serde::Serialize;
use serde_json::Value;

const SILENT: (History, Events) =
    (History::Silent("the site store has no history"), Events::Silent("and publishes no event here"));

pub fn declare(module: Module) -> Module {
    let project = Access::Project { permission: Some("site_inventory.write"), rule: Rule::Shared };
    module
        .write_body(
            "create_location",
            Method::POST,
            "/api/v1/site-inventory/projects/{project_id}/locations",
            project,
            State::On,
            create_location,
        )
        .write(
            "delete_location",
            Method::DELETE,
            "/api/v1/site-inventory/projects/{project_id}/locations/{location_id}",
            project,
            State::On,
            delete_location,
        )
        .write(
            "delete_item",
            Method::DELETE,
            "/api/v1/site-inventory/projects/{project_id}/items/{item_id}",
            project,
            State::On,
            delete_item,
        )
}

/// A coordinate written the way `str(Decimal)` writes it back, which fits `Numeric(9, 6)`.
fn coordinate(value: &Value) -> Option<String> {
    let text = value.as_str()?;
    let bare = text.strip_prefix('-').unwrap_or(text);
    let (whole, part) = match bare.split_once('.') {
        Some((_, "")) => return None,
        Some(parts) => parts,
        None => (bare, ""),
    };
    let digits = |part: &str| part.bytes().all(|b| b.is_ascii_digit());
    let fits = (1..=3).contains(&whole.len()) && (whole.len() == 1 || !whole.starts_with('0'));
    // `0.0000001` is written `1E-7` by Python, so no more than six places.
    (fits && part.len() <= 6 && digits(whole) && digits(part)).then(|| text.to_owned())
}

struct New {
    name: String,
    code: Option<String>,
    latitude: Option<String>,
    longitude: Option<String>,
    address: Option<String>,
    is_active: bool,
    metadata: Record,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            code: fields.get("code", stripped(0, 64))?.optional(),
            latitude: fields.get("latitude", coordinate)?.optional(),
            longitude: fields.get("longitude", coordinate)?.optional(),
            address: fields.get("address", stripped(0, 500))?.optional(),
            is_active: fields.get("is_active", flag)?.or(true)?,
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        })
    }
}

#[derive(Serialize)]
struct Location {
    id: String,
    project_id: String,
    name: String,
    code: Option<String>,
    latitude: Option<String>,
    longitude: Option<String>,
    address: Option<String>,
    is_active: bool,
    created_at: String,
    updated_at: String,
}

const INSERT: &str = concat!(
    "INSERT INTO oe_site_inventory_location AS t \
     (id, project_id, name, code, latitude, longitude, address, is_active, metadata) \
     VALUES ($1, $2, $3, $4, $5::text::numeric, $6::text::numeric, $7, $8, $9::text::json) RETURNING ",
    moment!("t.created_at"),
    ", ",
    moment!("t.updated_at")
);

async fn create_location(ctx: Ctx, _: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    let project = ctx.project()?.to_owned();
    let (created_at, updated_at): (String, String) = sqlx::query_as(INSERT)
        .bind(&id)
        .bind(&project)
        .bind(&new.name)
        .bind(&new.code)
        .bind(&new.latitude)
        .bind(&new.longitude)
        .bind(&new.address)
        .bind(new.is_active)
        .bind(json::dumps(&Value::Object(new.metadata)))
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let reply = Reply::json(&Location {
        id,
        project_id: project,
        name: new.name,
        code: new.code,
        latitude: new.latitude,
        longitude: new.longitude,
        address: new.address,
        is_active: new.is_active,
        created_at,
        updated_at,
    })?
    .created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

/// Lock a row of the project of the path. An unknown one is Python's to refuse.
async fn locked(change: &mut Change, sql: &'static str, id: &str, project: &str) -> Result<(), Stop> {
    let found: Option<i32> =
        sqlx::query_scalar(sql).bind(id).bind(project).fetch_optional(change.db()).await.map_err(failed)?;
    found.map(drop).ok_or(Stop::Forward("Python words this refusal"))
}

/// Delete what nothing holds.
async fn delete(mut change: Change, id: &str, held: &'static str, statement: &'static str) -> Result<Written, Stop> {
    let held: bool = sqlx::query_scalar(held).bind(id).fetch_one(change.db()).await?;
    if held {
        return Err(Stop::Forward("Python names what holds it"));
    }
    sqlx::query(statement).bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

async fn delete_location(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("location_id")?;
    let sql = "SELECT 1 FROM oe_site_inventory_location WHERE id = $1 AND project_id = $2 FOR UPDATE";
    locked(&mut change, sql, id, ctx.project()?).await?;
    // Stock can only lie where a movement was booked, so the movements cover it.
    delete(
        change,
        id,
        "SELECT EXISTS (SELECT 1 FROM oe_site_inventory_movement WHERE location_id = $1 OR to_location_id = $1) \
         OR EXISTS (SELECT 1 FROM oe_site_inventory_item WHERE default_location_id = $1)",
        "DELETE FROM oe_site_inventory_location WHERE id = $1",
    )
    .await
}

async fn delete_item(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("item_id")?;
    let sql = "SELECT 1 FROM oe_site_inventory_item WHERE id = $1 AND project_id = $2 FOR UPDATE";
    locked(&mut change, sql, id, ctx.project()?).await?;
    delete(
        change,
        id,
        "SELECT EXISTS (SELECT 1 FROM oe_site_inventory_movement WHERE item_id = $1)",
        "DELETE FROM oe_site_inventory_item WHERE id = $1",
    )
    .await
}
