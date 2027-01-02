//! Where a crane, a hoist or a piece of register plant stands on the site plan. No module answers for
//! expansion stages, so a stage is refused.

use std::cmp::Ordering;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule, State, Stop, Written,
    body::{amount, id, stripped},
    json::dumps,
    new_id,
    num::Num,
    stored::failed,
};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{
    catalogue_of,
    checks::count,
    views::edit_reason,
    write::{conflict, done, editor, invalid, iso_day, lists, missing},
};

macro_rules! at {
    ($tail:literal) => {
        concat!("/api/v1/plant-register/projects/{project_id}/site-plant-positions", $tail)
    };
}

const NUMBERS: [(&str, u32, u32, bool); 5] = [
    ("x", 9, 3, true),
    ("y", 9, 3, true),
    ("reach_m", 6, 2, false),
    ("max_load_t", 8, 2, false),
    ("power_demand_kva", 8, 2, false),
];
const LINKS: [&str; 3] = ["plant_item_id", "stage_id", "laydown_zone_id"];
const FIELDS: [&str; 13] = [
    "kind",
    "name",
    "note",
    "x",
    "y",
    "reach_m",
    "max_load_t",
    "power_demand_kva",
    "from_date",
    "to_date",
    "plant_item_id",
    "stage_id",
    "laydown_zone_id",
];

#[derive(Serialize, Deserialize, FromRow)]
struct Position {
    id: String,
    project_id: String,
    kind: String,
    name: String,
    x: Option<String>,
    y: Option<String>,
    reach_m: Option<String>,
    max_load_t: Option<String>,
    power_demand_kva: Option<String>,
    from_date: Option<String>,
    to_date: Option<String>,
    plant_item_id: Option<String>,
    plant_item_code: Option<String>,
    plant_item_title: Option<String>,
    plant_item_status: Option<String>,
    stage_id: Option<String>,
    laydown_zone_id: Option<String>,
    equipment_id: Option<String>,
    note: String,
}

macro_rules! positions {
    ($tail:literal) => {
        concat!(
            "SELECT p.id, p.project_id, p.kind, p.name, p.x::text AS x, p.y::text AS y, ",
            "p.reach_m::text AS reach_m, p.max_load_t::text AS max_load_t, ",
            "p.power_demand_kva::text AS power_demand_kva, p.from_date::text AS from_date, ",
            "p.to_date::text AS to_date, p.plant_item_id, i.code AS plant_item_code, i.title AS plant_item_title, ",
            "i.status AS plant_item_status, p.stage_id, p.laydown_zone_id, p.equipment_id, p.note ",
            "FROM oe_site_logistics_plant_position p ",
            "LEFT JOIN oe_plant_item i ON i.id = p.plant_item_id AND i.project_id = p.project_id ",
            $tail
        )
    };
}
const LISTED: &str = positions!(
    "WHERE p.project_id = $1 AND ($2::text IS NULL OR p.stage_id = $2) \
     AND ($3::text IS NULL OR p.plant_item_id = $3) ORDER BY p.kind, p.name, p.id"
);
const ONE: &str = positions!("WHERE p.id = $1 AND p.project_id = $2");
const HELD: &str = positions!("WHERE p.id = $1 AND p.project_id = $2 FOR UPDATE OF p");

/// A position with what the caller may do to it.
#[derive(Serialize)]
struct Shown {
    #[serde(flatten)]
    position: Position,
    can: Value,
}

fn verdict(reason: Option<&str>) -> Value {
    json!({"applies": true, "allowed": reason.is_none(), "reason": reason})
}

async fn shown(ctx: &Ctx, user: &Principal, position: Position) -> Result<Shown, Stop> {
    let reason = edit_reason(ctx, user).await?;
    Ok(Shown { position, can: json!({"move": verdict(reason), "remove": verdict(reason)}) })
}

/// An id of the query, in the one spelling that is compared with the column as it is.
fn linked<'a>(ctx: &'a Ctx, name: &str) -> Result<Option<&'a str>, Stop> {
    let plain =
        |text: &str| text.len() == 36 && text.bytes().all(|b| b == b'-' || matches!(b, b'0'..=b'9' | b'a'..=b'f'));
    match ctx.query(name) {
        Some(text) if !plain(text) => Err(Stop::Forward("an id in another spelling")),
        text => Ok(text),
    }
}

async fn list_positions(ctx: Ctx, user: Principal) -> Outcome {
    let (stage, item) = (linked(&ctx, "stage_id")?, linked(&ctx, "plant_item_id")?);
    let offset = count(&ctx, "offset", 0, 1_000_000, 0)?;
    let limit = count(&ctx, "limit", 1, 1000, 500)?;
    let found: Vec<Position> = sqlx::query_as(LISTED)
        .bind(ctx.project()?)
        .bind(stage)
        .bind(item)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let total = found.len();
    let mut items = Vec::new();
    for position in found.into_iter().skip(offset).take(limit) {
        items.push(shown(&ctx, &user, position).await?);
    }
    let place = verdict(edit_reason(&ctx, &user).await?);
    Reply::json(&json!({
        "items": items, "total": total, "offset": offset, "limit": limit, "can": {"place": place},
    }))
}

async fn get_position(ctx: Ctx, user: Principal) -> Outcome {
    let found: Option<Position> = sqlx::query_as(ONE)
        .bind(ctx.id("position_id")?)
        .bind(ctx.project()?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    match found {
        Some(position) => Reply::json(&shown(&ctx, &user, position).await?),
        None => missing(&ctx, "position_not_found"),
    }
}

/// The fields of a change, each as Python writes it back; a null text is empty.
struct Sent(Map<String, Value>);

fn read(body: &Fields) -> Result<Map<String, Value>, Stop> {
    body.only_known(&FIELDS)?;
    let mut sent = Map::new();
    let mut keep = |name: &str, field: Option<Option<String>>| {
        if let Some(value) = field {
            sent.insert(name.to_owned(), value.map_or(Value::Null, Value::from));
        }
    };
    keep("kind", body.get("kind", stripped(1, 40))?.sent());
    keep("name", body.get("name", stripped(0, 255))?.sent().map(|v| Some(v.unwrap_or_default())));
    keep("note", body.get("note", stripped(0, 10_000))?.sent().map(|v| Some(v.unwrap_or_default())));
    for (name, whole, places, signed) in NUMBERS {
        // A float is refused by the schema, and so is what the column cannot hold unchanged.
        let fits = |value: &Value| {
            let limit = Num::new(10u128.pow(whole), 0);
            amount(value)
                .filter(|number| !value.is_f64() && (signed || !number.is_negative()) && number.places() <= places)
                .filter(|number| number.abs().compare(limit).is_ok_and(Ordering::is_lt))
                .map(|number| number.to_string())
        };
        keep(name, body.get(name, fits)?.sent());
    }
    for name in ["from_date", "to_date"] {
        keep(name, body.get(name, iso_day)?.sent());
    }
    for name in LINKS {
        keep(name, body.get(name, id)?.sent());
    }
    if ["kind", "x", "y"].iter().any(|name| sent.get(*name).is_some_and(Value::is_null)) {
        return Err(Stop::Forward("a null Python refuses"));
    }
    Ok(sent)
}

struct Placed(Sent);

impl Input for Placed {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        let sent = read(body)?;
        if ["kind", "x", "y"].iter().any(|name| !sent.contains_key(*name)) {
            return Err(Stop::Forward("a body the schema refuses"));
        }
        Ok(Self(Sent(sent)))
    }
}

struct Moved(Sent);

impl Input for Moved {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        Ok(Self(Sent(read(body)?)))
    }
}

/// The position with the changed fields laid over it.
fn laid(position: &Position, changed: &Map<String, Value>) -> Result<Position, Stop> {
    let unread = |_| Stop::Forward("a position that does not read back");
    let mut row = serde_json::to_value(position).map_err(unread)?;
    if let Value::Object(row) = &mut row {
        row.extend(changed.clone());
    }
    serde_json::from_value(row).map_err(unread)
}

/// What a stored position must satisfy; `changed` names what this write touched.
async fn check(ctx: &Ctx, db: &mut PgConnection, row: &Position, changed: &Map<String, Value>) -> Result<(), Stop> {
    if changed.contains_key("kind") {
        let catalogue = catalogue_of(ctx).await?;
        if !lists(&catalogue, "site_plant_kinds", &row.kind) {
            return invalid(ctx, "unknown_site_plant_kind");
        }
    }
    if let (Some(from), Some(to)) = (&row.from_date, &row.to_date)
        && to < from
    {
        return invalid(ctx, "position_range_invalid");
    }
    let set = |name: &str| changed.get(name).and_then(Value::as_str);
    if let Some(item) = set("plant_item_id") {
        let found: Option<(String, String, String)> =
            sqlx::query_as("SELECT code, title, status FROM oe_plant_item WHERE id = $1 AND project_id = $2")
                .bind(item)
                .bind(ctx.project()?)
                .fetch_optional(&mut *db)
                .await?;
        let Some((_, _, status)) = found else { return missing(ctx, "item_not_found") };
        if status == "cancelled" {
            return conflict(ctx, "item_closed");
        }
    }
    if set("stage_id").is_some() {
        return invalid(ctx, "stage_unavailable");
    }
    if let Some(zone) = set("laydown_zone_id") {
        let found: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_site_logistics_laydown_zone WHERE id = $1 AND project_id = $2)",
        )
        .bind(zone)
        .bind(ctx.project()?)
        .fetch_one(&mut *db)
        .await?;
        if !found {
            return missing(ctx, "laydown_zone_not_found");
        }
    }
    Ok(())
}

/// Read the register item the row now names.
async fn named(ctx: &Ctx, db: &mut PgConnection, row: &mut Position) -> Result<(), Stop> {
    let found: Option<(String, String, String)> =
        sqlx::query_as("SELECT code, title, status FROM oe_plant_item WHERE id = $1 AND project_id = $2")
            .bind(&row.plant_item_id)
            .bind(ctx.project()?)
            .fetch_optional(db)
            .await?;
    (row.plant_item_code, row.plant_item_title, row.plant_item_status) = match found {
        Some((code, title, status)) => (Some(code), Some(title), Some(status)),
        None => (None, None, None),
    };
    Ok(())
}

fn sorted(sent: &Map<String, Value>) -> Vec<&str> {
    let mut names: Vec<&str> = sent.keys().map(String::as_str).collect();
    names.sort_unstable();
    names
}

async fn place(ctx: Ctx, user: Principal, sent: Placed, mut change: Change) -> Result<Written, Stop> {
    let sent = sent.0.0;
    editor(&ctx, &user).await?;
    let mut row = json!({"name": "", "note": ""});
    if let Value::Object(row) = &mut row {
        row.extend(sent.clone());
        row.insert("id".to_owned(), new_id().into());
        row.insert("project_id".to_owned(), ctx.project()?.into());
    }
    let mut position: Position =
        serde_json::from_value(row.clone()).map_err(|_| Stop::Forward("a position that does not read back"))?;
    check(&ctx, change.db(), &position, &sent).await?;
    sqlx::query(
        "INSERT INTO oe_site_logistics_plant_position (id, created_at, updated_at, project_id, kind, name, x, y, \
         reach_m, max_load_t, power_demand_kva, from_date, to_date, plant_item_id, stage_id, laydown_zone_id, note) \
         SELECT id, clock_timestamp(), clock_timestamp(), project_id, kind, name, x, y, reach_m, max_load_t, \
         power_demand_kva, from_date, to_date, plant_item_id, stage_id, laydown_zone_id, note \
         FROM json_populate_record(NULL::oe_site_logistics_plant_position, $1::text::json)",
    )
    .bind(dumps(&row))
    .execute(change.db())
    .await?;
    named(&ctx, change.db(), &mut position).await?;
    let id = position.id.clone();
    let reply = Reply::json(&shown(&ctx, &user, position).await?)?.created();
    Ok(done(change, reply, ("site_plant_position", &id), "placed", json!({"fields": sorted(&sent)})))
}

async fn held(ctx: &Ctx, change: &mut Change) -> Result<Position, Stop> {
    let found: Option<Position> = sqlx::query_as(HELD)
        .bind(ctx.id("position_id")?)
        .bind(ctx.project()?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    match found {
        Some(position) => Ok(position),
        None => missing(ctx, "position_not_found"),
    }
}

/// Whether the column already holds this value.
fn same(was: &Value, sent: &Value) -> bool {
    let number = |value: &Value| value.as_str().and_then(|text| Num::read(text).ok().flatten());
    match (number(was), number(sent)) {
        (Some(a), Some(b)) => a.compare(b).is_ok_and(Ordering::is_eq),
        _ => was == sent,
    }
}

async fn move_position(ctx: Ctx, user: Principal, sent: Moved, mut change: Change) -> Result<Written, Stop> {
    let mut changed = sent.0.0;
    editor(&ctx, &user).await?;
    let position = held(&ctx, &mut change).await?;
    let was = serde_json::to_value(&position).map_err(|_| Stop::Forward("a position that does not write out"))?;
    changed.retain(|name, value| {
        let old = was.get(name).unwrap_or(&Value::Null);
        // Only a number column is compared by its amount.
        if NUMBERS.iter().any(|(number, ..)| *number == name.as_str()) { !same(old, value) } else { old != value }
    });
    if changed.is_empty() {
        let reply = Reply::json(&shown(&ctx, &user, position).await?)?;
        return Ok(change.done(reply, History::Silent("nothing changed"), Events::Silent("and nothing is published")));
    }
    let mut position = laid(&position, &changed)?;
    check(&ctx, change.db(), &position, &changed).await?;
    sqlx::query(
        "UPDATE oe_site_logistics_plant_position p SET updated_at = clock_timestamp(), (kind, name, x, y, reach_m, \
         max_load_t, power_demand_kva, from_date, to_date, plant_item_id, stage_id, laydown_zone_id, note) = \
         (SELECT kind, name, x, y, reach_m, max_load_t, power_demand_kva, from_date, to_date, plant_item_id, \
         stage_id, laydown_zone_id, note FROM json_populate_record(p, $1::text::json)) WHERE p.id = $2",
    )
    .bind(dumps(&Value::Object(changed.clone())))
    .bind(&position.id)
    .execute(change.db())
    .await?;
    // Python reads the row again, so a number is answered with the places of its column.
    let mut position = held(&ctx, &mut change).await?;
    named(&ctx, change.db(), &mut position).await?;
    let id = position.id.clone();
    let reply = Reply::json(&shown(&ctx, &user, position).await?)?;
    Ok(done(change, reply, ("site_plant_position", &id), "moved", json!({"fields": sorted(&changed)})))
}

async fn remove_position(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    editor(&ctx, &user).await?;
    let position = held(&ctx, &mut change).await?;
    sqlx::query("DELETE FROM oe_site_logistics_plant_position WHERE id = $1")
        .bind(&position.id)
        .execute(change.db())
        .await?;
    let metadata = json!({"fields": [position.kind]});
    Ok(done(change, Reply::empty(), ("site_plant_position", &position.id), "removed", metadata))
}

pub fn declare(module: Module) -> Module {
    let read = Access::Project { permission: Some("plant.read"), rule: Rule::Shared };
    let edit = Access::Project { permission: Some("plant.edit"), rule: Rule::Shared };
    module
        .get("list_site_plant_positions", at!(""), read, State::On, list_positions)
        .write_body("place_site_plant_position", Method::POST, at!(""), edit, State::On, place)
        .get("get_site_plant_position", at!("/{position_id}"), read, State::On, get_position)
        .write_body("move_site_plant_position", Method::PATCH, at!("/{position_id}"), edit, State::On, move_position)
        .write("remove_site_plant_position", Method::DELETE, at!("/{position_id}"), edit, State::On, remove_position)
}
