//! Mappings of a source, and taking a source or its time entry map away. No history, no events. Sources
//! themselves are made and changed by Python, which keeps their secrets and who may deliver to them.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::record,
    body::{flag, stripped},
    json::{dumps, equal},
    moment, new_id,
    num::Num,
    stored::{Id, Record, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;

use crate::{Mapping, sees};

const TARGETS: &[&str] = &["contact_name", "contact_email", "contact_phone", "source", "qualification_notes"];
const TRANSFORMS: &[&str] = &["lower", "upper", "strip", "str", "title"];
const UNSEEN: Stop = Stop::Forward("no such record for this user");
const REFUSED: Stop = Stop::Forward("a mapping Python refuses");

fn silent(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("Python writes no history for this"), Events::Silent("Python publishes nothing"))
}

macro_rules! returned {
    () => {
        concat!(
            "id, source_id, target_field, source_path, transform, required, ",
            moment!("created_at"),
            " AS created_at, ",
            moment!("updated_at"),
            " AS updated_at"
        )
    };
}

/// The source of the path, locked, if the user sees it.
async fn held<'a>(ctx: &'a Ctx, user: &Principal, change: &mut Change) -> Result<&'a str, Stop> {
    let id = ctx.id("source_id")?;
    let found: Option<String> = sqlx::query_scalar("SELECT id FROM oe_webhook_leads_source WHERE id = $1 FOR UPDATE")
        .bind(id)
        .fetch_optional(change.db())
        .await?;
    found.ok_or(UNSEEN)?;
    sees(ctx, user, id).await?;
    Ok(id)
}

pub(crate) struct NewMapping {
    target_field: String,
    source_path: String,
    transform: Option<String>,
    required: bool,
}

impl Input for NewMapping {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            target_field: fields.get("target_field", stripped(1, 64))?.required()?,
            source_path: fields.get("source_path", stripped(1, 255))?.required()?,
            transform: fields.get("transform", stripped(0, 32))?.optional(),
            required: fields.get("required", flag)?.or(false)?,
        })
    }
}

fn allowed(target: &str, transform: Option<&str>) -> bool {
    TARGETS.contains(&target) && transform.is_none_or(|transform| TRANSFORMS.contains(&transform))
}

pub(crate) async fn create_mapping(
    ctx: Ctx,
    user: Principal,
    new: NewMapping,
    mut change: Change,
) -> Result<Written, Stop> {
    let source = held(&ctx, &user, &mut change).await?;
    if !allowed(&new.target_field, new.transform.as_deref()) {
        return Err(REFUSED);
    }
    let mapping: Mapping = sqlx::query_as(concat!(
        "INSERT INTO oe_webhook_leads_mapping (id, source_id, target_field, source_path, transform, required, ",
        "created_at, updated_at) VALUES ($1, $2, $3, $4, $5, $6, clock_timestamp(), clock_timestamp()) RETURNING ",
        returned!()
    ))
    .bind(new_id())
    .bind(source)
    .bind(new.target_field)
    .bind(new.source_path)
    .bind(new.transform)
    .bind(new.required)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    Ok(silent(change, Reply::json(&mapping)?.created()))
}

/// The outer `Option` says whether a field was sent.
pub(crate) struct Changed {
    target_field: Option<Option<String>>,
    source_path: Option<Option<String>>,
    transform: Option<Option<String>>,
    required: Option<Option<bool>>,
}

impl Input for Changed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            target_field: fields.get("target_field", stripped(0, 64))?.sent(),
            source_path: fields.get("source_path", stripped(0, 255))?.sent(),
            transform: fields.get("transform", stripped(0, 32))?.sent(),
            required: fields.get("required", flag)?.sent(),
        })
    }
}

/// The mapping of the path, locked, if the user sees its source.
async fn mapping(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Mapping, Stop> {
    let mapping: Mapping =
        sqlx::query_as(concat!("SELECT ", returned!(), " FROM oe_webhook_leads_mapping WHERE id = $1 FOR UPDATE"))
            .bind(ctx.id("mapping_id")?)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?
            .ok_or(UNSEEN)?;
    sees(ctx, user, &mapping.source_id.0).await?;
    Ok(mapping)
}

pub(crate) async fn update_mapping(
    ctx: Ctx,
    user: Principal,
    sent: Changed,
    mut change: Change,
) -> Result<Written, Stop> {
    let mut held = mapping(&ctx, &user, &mut change).await?;
    let any = sent.target_field.is_some()
        || sent.source_path.is_some()
        || sent.transform.is_some()
        || sent.required.is_some();
    // A null where the column takes none is a fault Python answers for.
    if let Some(target) = sent.target_field {
        held.target_field = target.filter(|target| TARGETS.contains(&target.as_str())).ok_or(REFUSED)?;
    }
    if let Some(path) = sent.source_path {
        held.source_path = path.ok_or(REFUSED)?;
    }
    if let Some(transform) = sent.transform {
        if transform.as_deref().is_some_and(|transform| !TRANSFORMS.contains(&transform)) {
            return Err(REFUSED);
        }
        held.transform = transform;
    }
    if let Some(required) = sent.required {
        held.required = required.ok_or(REFUSED)?;
    }
    // An update statement of Python stamps the row whether or not a value is another one.
    if any {
        held = sqlx::query_as(concat!(
            "UPDATE oe_webhook_leads_mapping SET target_field = $2, source_path = $3, transform = $4, ",
            "required = $5, updated_at = clock_timestamp() WHERE id = $1 RETURNING ",
            returned!()
        ))
        .bind(&held.id.0)
        .bind(&held.target_field)
        .bind(&held.source_path)
        .bind(&held.transform)
        .bind(held.required)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    }
    Ok(silent(change, Reply::json(&held)?))
}

pub(crate) async fn delete_mapping(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let held = mapping(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_webhook_leads_mapping WHERE id = $1").bind(&held.id.0).execute(change.db()).await?;
    Ok(silent(change, Reply::nothing()))
}

pub(crate) async fn delete_source(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let source = held(&ctx, &user, &mut change).await?;
    // Mappings, the time map and the references go by the cascades; the deliveries stay without a source.
    sqlx::query("DELETE FROM oe_webhook_leads_source WHERE id = $1").bind(source).execute(change.db()).await?;
    Ok(silent(change, Reply::nothing()))
}

pub(crate) async fn delete_time_map(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let source = held(&ctx, &user, &mut change).await?;
    let gone = sqlx::query("DELETE FROM oe_webhook_leads_time_map WHERE source_id = $1")
        .bind(source)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(Stop::Forward("no time entry map"));
    }
    Ok(silent(change, Reply::nothing()))
}

const RULE_KEYS: &[&str] = &["path", "const", "type", "divide", "multiply", "map", "default", "required"];
const TYPES: &[&str] = &["str", "int", "decimal", "date", "datetime", "bool", "uuid", "resource_ref"];
const TIME_TARGETS: &[&str] = &[
    "project_id",
    "date",
    "hours",
    "resource_id",
    "equipment_id",
    "cost_code",
    "wbs",
    "note",
    "started_at",
    "ended_at",
    "break_minutes",
    "hour_type",
    "is_daywork",
    "boq_position_id",
];

/// A path into a payload: text with something in it, at most 255 characters.
fn path(value: &Value) -> bool {
    value.as_str().is_some_and(|path| !py_strip(path).is_empty() && path.chars().count() <= 255)
}

/// Whether `validate_field_map` finds nothing to say about the rule of a field. What it would
/// name, and what it cannot read, is no.
fn usable(target: &str, rule: &Value) -> Result<bool, Stop> {
    if !TIME_TARGETS.contains(&target) {
        return Ok(false);
    }
    let Value::Object(rule) = rule else {
        return Ok(path(rule));
    };
    let present = |key| rule.get(key).filter(|value: &&Value| !value.is_null());
    if !rule.keys().all(|key| RULE_KEYS.contains(&key.as_str()))
        || present("path").is_none() != rule.contains_key("const")
        || present("path").is_some_and(|value| !path(value))
        || present("type").is_some_and(|kind| !kind.as_str().is_some_and(|kind| TYPES.contains(&kind)))
        || present("type").is_some_and(|kind| kind == "resource_ref") && target != "resource_id"
        || rule.get("map").is_some_and(|map| !map.is_object())
    {
        return Ok(false);
    }
    for key in ["divide", "multiply"] {
        let factor = match rule.get(key) {
            None => continue,
            Some(Value::Number(number)) => number.to_string(),
            Some(Value::String(text)) => text.clone(),
            Some(_) => return Ok(false),
        };
        let Some(factor) = Num::read(&factor)? else { return Ok(false) };
        if key == "divide" && factor.is_zero() {
            return Ok(false);
        }
    }
    Ok(true)
}

pub(crate) struct NewMap(Map<String, Value>);

impl Input for NewMap {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("field_map", record)?.required()?))
    }
}

#[derive(Serialize, FromRow)]
struct Filed {
    source_id: Id,
    field_map: Stored<Record>,
    updated_at: Option<String>,
}

macro_rules! filed {
    () => {
        concat!("source_id, field_map::text AS field_map, ", moment!("updated_at"), " AS updated_at")
    };
}

pub(crate) async fn put_time_map(ctx: Ctx, user: Principal, new: NewMap, mut change: Change) -> Result<Written, Stop> {
    let source = held(&ctx, &user, &mut change).await?;
    let external = new.0.get("external_id").is_some_and(path);
    let fields = new.0.get("fields").and_then(Value::as_object).filter(|fields| !fields.is_empty());
    let mut usable_map = external && fields.is_some();
    for (target, rule) in fields.into_iter().flatten() {
        usable_map &= usable(target, rule)?;
    }
    if !usable_map {
        return Err(Stop::Forward("a field map Python refuses"));
    }
    let held_map: Option<String> =
        sqlx::query_scalar("SELECT field_map::text FROM oe_webhook_leads_time_map WHERE source_id = $1 FOR UPDATE")
            .bind(source)
            .fetch_optional(change.db())
            .await?;
    let asked = Value::Object(new.0);
    let written = dumps(&asked);
    let mut same = false;
    let row: Filed = match held_map {
        None => sqlx::query_as(concat!(
            "INSERT INTO oe_webhook_leads_time_map (id, source_id, field_map, created_at, updated_at) ",
            "VALUES ($1, $2, $3::text::json, clock_timestamp(), clock_timestamp()) RETURNING ",
            filed!()
        ))
        .bind(new_id())
        .bind(source)
        .bind(written),
        // Python writes nothing for a map that compares equal, and so keeps its moment.
        Some(old) if serde_json::from_str::<Value>(&old).is_ok_and(|old| equal(&old, &asked)) => {
            same = true;
            sqlx::query_as(concat!("SELECT ", filed!(), " FROM oe_webhook_leads_time_map WHERE source_id = $1"))
                .bind(source)
        }
        Some(_) => sqlx::query_as(concat!(
            "UPDATE oe_webhook_leads_time_map SET field_map = $2::text::json, updated_at = clock_timestamp() ",
            "WHERE source_id = $1 RETURNING ",
            filed!()
        ))
        .bind(source)
        .bind(written),
    }
    .fetch_one(change.db())
    .await?;
    let reply = Reply::json(&row)?;
    Ok(silent(change, if same { reply } else { reply.ordered_as(&asked)? }))
}
