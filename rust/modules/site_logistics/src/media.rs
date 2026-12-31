//! The supply connections of the site and the demands on them. A change that leaves a stage short of
//! a utility tells the subscribers. A point on the map and a link to the plant register stay with Python.

use std::{
    cmp::Ordering,
    collections::{BTreeMap, HashMap},
};

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Entry, Event, Events, Fields, History, Input, Principal, Reply, Stop, Update, Written,
    body::{id, one_of, stripped},
    new_id,
    num::Num,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{
    NAME,
    plan::{Flag, MEDIA, Moves, may, moves},
    planned,
    registers::{audit, catalogue, code, date, needed, some},
    values::{bounded, same_number, start},
};

#[derive(Serialize)]
struct Steps {
    edit: Flag,
    delete: Flag,
    transitions: Moves,
}

#[derive(Serialize)]
struct Frozen {
    edit: Flag,
    frozen_fields: &'static [&'static str],
    delete: Flag,
}

#[derive(Serialize, FromRow)]
struct Medium {
    id: Id,
    media_kind: String,
    phase: String,
    provider_name: String,
    provider_vendor_id: Option<Id>,
    connection_point: String,
    connection_point_geometry: Option<oe_core::stored::Stored<Value>>,
    capacity_unit: String,
    available_capacity: Option<String>,
    contracted_capacity: Option<String>,
    application_ref: String,
    applied_on: Option<String>,
    promised_on: Option<String>,
    connected_on: Option<String>,
    document_ref: Option<String>,
    state: String,
    #[sqlx(skip)]
    can: Option<Steps>,
}

impl Medium {
    fn allow(&mut self) {
        let contracted = self.contracted_capacity.is_some();
        self.can = Some(Steps {
            edit: may(true),
            delete: may(true),
            transitions: moves(MEDIA, &self.state, true, |target| {
                (target == "contracted" && !contracted).then_some("contracted_capacity_required")
            }),
        });
    }
}

#[derive(Serialize, FromRow)]
pub(crate) struct Demand {
    id: Id,
    media_connection_id: Option<Id>,
    media_kind: String,
    stage_id: Id,
    consumer: String,
    site_plant_position_id: Option<Id>,
    plant_item_id: Option<Id>,
    peak_demand: String,
    simultaneity_factor: String,
    from_plant_position: bool,
    #[sqlx(skip)]
    can: Option<Frozen>,
}

impl Demand {
    pub(crate) fn allow(&mut self, write: bool) {
        let frozen: &'static [&'static str] = if self.from_plant_position { &["peak_demand"] } else { &[] };
        self.can = Some(Frozen { edit: may(write), frozen_fields: frozen, delete: may(write) });
    }
}

/// The fields of a connection. The outer `Option` says whether a field was sent, the inner one is its `null`.
pub struct MediumFields {
    media_kind: Option<Option<String>>,
    phase: Option<Option<String>>,
    provider_name: Option<Option<String>>,
    provider_vendor_id: Option<Option<String>>,
    connection_point: Option<Option<String>>,
    connection_point_geometry: Option<Option<()>>,
    capacity_unit: Option<Option<String>>,
    available_capacity: Option<Option<Num>>,
    contracted_capacity: Option<Option<Num>>,
    application_ref: Option<Option<String>>,
    applied_on: Option<Option<String>>,
    promised_on: Option<Option<String>>,
    connected_on: Option<Option<String>>,
    document_ref: Option<Option<String>>,
}

impl Input for MediumFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "media_kind",
            "phase",
            "provider_name",
            "provider_vendor_id",
            "connection_point",
            "connection_point_geometry",
            "capacity_unit",
            "available_capacity",
            "contracted_capacity",
            "application_ref",
            "applied_on",
            "promised_on",
            "connected_on",
            "document_ref",
        ])?;
        Ok(Self {
            media_kind: fields.get("media_kind", code)?.sent(),
            phase: fields.get("phase", one_of(&["construction", "operation", "both"]))?.sent(),
            provider_name: fields.get("provider_name", stripped(0, 255))?.sent(),
            provider_vendor_id: fields.get("provider_vendor_id", id)?.sent(),
            connection_point: fields.get("connection_point", stripped(0, 2000))?.sent(),
            // Only a `null`: the check of a point is Python's.
            connection_point_geometry: fields.get("connection_point_geometry", |_| None::<()>)?.sent(),
            capacity_unit: fields.get("capacity_unit", stripped(0, 20))?.sent(),
            available_capacity: fields.get("available_capacity", bounded(14, 3))?.sent(),
            contracted_capacity: fields.get("contracted_capacity", bounded(14, 3))?.sent(),
            application_ref: fields.get("application_ref", stripped(0, 120))?.sent(),
            applied_on: fields.get("applied_on", date)?.sent(),
            promised_on: fields.get("promised_on", date)?.sent(),
            connected_on: fields.get("connected_on", date)?.sent(),
            document_ref: fields.get("document_ref", stripped(0, 120))?.sent(),
        })
    }
}

macro_rules! medium {
    ($rest:literal) => {
        concat!(
            "SELECT id, media_kind, phase, provider_name, provider_vendor_id, connection_point, \
                    connection_point_geometry::text AS connection_point_geometry, capacity_unit, \
                    available_capacity::text AS available_capacity, contracted_capacity::text AS contracted_capacity, \
                    application_ref, applied_on::text AS applied_on, promised_on::text AS promised_on, \
                    connected_on::text AS connected_on, document_ref, state \
               FROM oe_site_logistics_media ",
            $rest
        )
    };
}

/// The connection of the path, locked until the change is done.
async fn medium(ctx: &Ctx, change: &mut Change) -> Result<Medium, Stop> {
    sqlx::query_as(medium!("WHERE id = $1 AND project_id = $2 FOR UPDATE"))
        .bind(ctx.id("media_id")?)
        .bind(ctx.project()?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(|| planned(StatusCode::NOT_FOUND, "media_not_found", ctx.language))
}

async fn vendor(ctx: &Ctx, change: &mut Change, sent: Option<&String>) -> Result<(), Stop> {
    let Some(sent) = sent else { return Ok(()) };
    let found: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_supplier_catalogs_vendor WHERE id = $1")
        .bind(sent)
        .fetch_optional(change.db())
        .await?;
    found.map(|_| ()).ok_or_else(|| planned(StatusCode::NOT_FOUND, "vendor_not_found", ctx.language))
}

pub async fn create_media(ctx: Ctx, _: Principal, fields: MediumFields, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    start(&ctx, &mut change).await?;
    let body = catalogue(&ctx).await?;
    if fields.connection_point_geometry.is_some() {
        return Err(Stop::Forward("Python writes a JSON null here"));
    }
    let kind = some(fields.media_kind.flatten())?;
    let found = needed(&body, "media_kinds", &kind)?;
    let provider_vendor_id = fields.provider_vendor_id.flatten();
    vendor(&ctx, &mut change, provider_vendor_id.as_ref()).await?;
    let text = |value: Option<Option<String>>, default: &str| value.map_or(Ok(default.to_owned()), some);
    let mut capacity_unit = text(fields.capacity_unit, "")?;
    if capacity_unit.is_empty() {
        let unit = found.get("capacity_unit").and_then(Value::as_str);
        capacity_unit = unit.ok_or(Stop::Forward("a kind without a unit"))?.to_owned();
    }
    let mut row = Medium {
        id: Id(new_id()),
        media_kind: kind,
        phase: text(fields.phase, "construction")?,
        provider_name: text(fields.provider_name, "")?,
        provider_vendor_id: provider_vendor_id.map(Id),
        connection_point: text(fields.connection_point, "")?,
        connection_point_geometry: None,
        capacity_unit,
        available_capacity: fields.available_capacity.flatten().map(|n| n.to_string()),
        contracted_capacity: fields.contracted_capacity.flatten().map(|n| n.to_string()),
        application_ref: text(fields.application_ref, "")?,
        applied_on: fields.applied_on.flatten(),
        promised_on: fields.promised_on.flatten(),
        connected_on: fields.connected_on.flatten(),
        document_ref: fields.document_ref.flatten(),
        state: "identified".to_owned(),
        can: None,
    };
    sqlx::query(
        "INSERT INTO oe_site_logistics_media (id, created_at, updated_at, project_id, media_kind, phase, \
         provider_name, provider_vendor_id, connection_point, capacity_unit, available_capacity, \
         contracted_capacity, application_ref, applied_on, promised_on, connected_on, document_ref, state) \
         VALUES ($1, clock_timestamp(), clock_timestamp(), $2, $3, $4, $5, $6, $7, $8, $9::text::numeric, \
         $10::text::numeric, $11, $12::text::date, $13::text::date, $14::text::date, $15, $16)",
    )
    .bind(&row.id.0)
    .bind(project)
    .bind(&row.media_kind)
    .bind(&row.phase)
    .bind(&row.provider_name)
    .bind(row.provider_vendor_id.as_ref().map(|v| &v.0))
    .bind(&row.connection_point)
    .bind(&row.capacity_unit)
    .bind(&row.available_capacity)
    .bind(&row.contracted_capacity)
    .bind(&row.application_ref)
    .bind(&row.applied_on)
    .bind(&row.promised_on)
    .bind(&row.connected_on)
    .bind(&row.document_ref)
    .bind(&row.state)
    .execute(change.db())
    .await?;
    row.allow();
    let metadata = Map::from_iter([("kind".to_owned(), json!(row.media_kind))]);
    let history = audit("logistics_media", &row.id.0, "media_created", metadata);
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, history, Events::Silent("a new connection publishes no event")))
}

pub async fn update_media(ctx: Ctx, _: Principal, fields: MediumFields, mut change: Change) -> Result<Written, Stop> {
    let mut row = medium(&ctx, &mut change).await?;
    if let Some(kind) = &fields.media_kind {
        needed(&catalogue(&ctx).await?, "media_kinds", some(kind.as_deref())?)?;
    }
    vendor(&ctx, &mut change, fields.provider_vendor_id.as_ref().and_then(Option::as_ref)).await?;
    let mut update = Update::new("oe_site_logistics_media");
    let mut changed = Map::new();
    for (column, value, held) in [
        ("media_kind", fields.media_kind, &mut row.media_kind),
        ("phase", fields.phase, &mut row.phase),
        ("provider_name", fields.provider_name, &mut row.provider_name),
        ("connection_point", fields.connection_point, &mut row.connection_point),
        ("capacity_unit", fields.capacity_unit, &mut row.capacity_unit),
        ("application_ref", fields.application_ref, &mut row.application_ref),
    ] {
        if let Some(value) = value {
            let value = some(value)?;
            changed.insert(column.to_owned(), json!(value));
            update.set(column, held, value.clone());
            *held = value;
        }
    }
    if let Some(value) = fields.provider_vendor_id {
        changed.insert("provider_vendor_id".to_owned(), json!(value));
        if value.as_ref() != row.provider_vendor_id.as_ref().map(|v| &v.0) {
            update.put("provider_vendor_id", value.clone(), "");
        }
        row.provider_vendor_id = value.map(Id);
    }
    if fields.connection_point_geometry.is_some() {
        changed.insert("connection_point_geometry".to_owned(), Value::Null);
        if row.connection_point_geometry.is_some() {
            return Err(Stop::Forward("a point taken off the map"));
        }
    }
    let contracted = fields.contracted_capacity;
    for (column, value, held) in [
        ("available_capacity", fields.available_capacity, &mut row.available_capacity),
        ("contracted_capacity", fields.contracted_capacity, &mut row.contracted_capacity),
    ] {
        if let Some(value) = value {
            let value = value.map(|number| number.to_string());
            changed.insert(column.to_owned(), json!(value));
            if !same_number(held.as_deref(), value.as_deref())? {
                update.put(column, value.clone(), "::text::numeric");
            }
            *held = value;
        }
    }
    for (column, value, held) in [
        ("applied_on", fields.applied_on, &mut row.applied_on),
        ("promised_on", fields.promised_on, &mut row.promised_on),
        ("connected_on", fields.connected_on, &mut row.connected_on),
    ] {
        if let Some(value) = value {
            changed.insert(column.to_owned(), json!(value));
            if value != *held {
                update.put(column, value.clone(), "::text::date");
                *held = value;
            }
        }
    }
    if let Some(value) = fields.document_ref {
        changed.insert("document_ref".to_owned(), json!(value));
        if value != row.document_ref {
            update.put("document_ref", value.clone(), "");
            row.document_ref = value;
        }
    }
    let id = row.id.0.clone();
    update.run(&id, change.db()).await?;
    let sent = contracted.map(|number| (id.as_str(), number));
    let events = short_events(&ctx, &mut change, sent).await?;
    row.allow();
    let history = audit("logistics_media", &id, "media_updated", changed);
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, history, events))
}

pub struct Target(String);

impl Input for Target {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["target"])?;
        Ok(Self(fields.get("target", stripped(1, 30))?.required()?))
    }
}

pub async fn transition_media(ctx: Ctx, _: Principal, to: Target, mut change: Change) -> Result<Written, Stop> {
    let mut row = medium(&ctx, &mut change).await?;
    let Target(target) = to;
    let next = MEDIA.iter().find(|(from, _)| *from == row.state).map_or(&[][..], |(_, to)| *to);
    if !next.contains(&target.as_str()) {
        return Err(Stop::Forward("Python says that the state cannot be reached"));
    }
    if target == "contracted" && row.contracted_capacity.is_none() {
        return Err(planned(StatusCode::UNPROCESSABLE_ENTITY, "contracted_capacity_required", ctx.language));
    }
    if target == "connected" && row.connected_on.is_none() {
        row.connected_on = Some(crate::values::site_today(&mut change, ctx.project()?).await?);
    }
    let before = std::mem::replace(&mut row.state, target.clone());
    sqlx::query(
        "UPDATE oe_site_logistics_media SET state = $2, connected_on = $3::text::date, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&row.id.0)
    .bind(&row.state)
    .bind(&row.connected_on)
    .execute(change.db())
    .await?;
    let events = short_events(&ctx, &mut change, None).await?;
    row.allow();
    let entry = Entry {
        from: Some(before),
        to: Some(target),
        ..Entry::of(Activity {
            entity_type: "logistics_media",
            entity_id: row.id.0.clone(),
            action: "media_transition",
            module: Some(NAME),
            metadata: Map::new(),
        })
    };
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, History::Full(Box::new(entry)), events))
}

pub async fn delete_media(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = medium(&ctx, &mut change).await?;
    // Its demands stay and lose the link by the foreign key.
    sqlx::query("DELETE FROM oe_site_logistics_media WHERE id = $1").bind(&row.id.0).execute(change.db()).await?;
    let events = short_events(&ctx, &mut change, None).await?;
    let history = audit("logistics_media", &row.id.0, "media_deleted", Map::new());
    Ok(change.done(Reply::empty(), history, events))
}

pub struct DemandFields {
    media_connection_id: Option<Option<String>>,
    stage_id: Option<Option<String>>,
    consumer: Option<Option<String>>,
    plant_item_id: Option<Option<String>>,
    peak_demand: Option<Option<Num>>,
    simultaneity_factor: Option<Option<Num>>,
}

impl Input for DemandFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "media_connection_id",
            "stage_id",
            "consumer",
            "plant_item_id",
            "peak_demand",
            "simultaneity_factor",
        ])?;
        let factor = |value: &Value| bounded(4, 3)(value).filter(|n| n.compare(Num::ONE).is_ok_and(Ordering::is_le));
        Ok(Self {
            media_connection_id: fields.get("media_connection_id", id)?.sent(),
            stage_id: fields.get("stage_id", id)?.sent(),
            consumer: fields.get("consumer", stripped(0, 255))?.sent(),
            plant_item_id: fields.get("plant_item_id", id)?.sent(),
            peak_demand: fields.get("peak_demand", bounded(14, 3))?.sent(),
            simultaneity_factor: fields.get("simultaneity_factor", factor)?.sent(),
        })
    }
}

macro_rules! demand {
    ($rest:literal) => {
        concat!(
            "SELECT id, media_connection_id, media_kind, stage_id, consumer, site_plant_position_id, plant_item_id, \
                    peak_demand::text AS peak_demand, simultaneity_factor::text AS simultaneity_factor, \
                    site_plant_position_id IS NOT NULL AS from_plant_position \
               FROM oe_site_logistics_media_demand ",
            $rest
        )
    };
}

pub(crate) use demand;

async fn stage_exists(ctx: &Ctx, change: &mut Change, stage: &str) -> Result<(), Stop> {
    let found: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_site_logistics_stage WHERE id = $1 AND project_id = $2")
            .bind(stage)
            .bind(ctx.project()?)
            .fetch_optional(change.db())
            .await?;
    found.map(|_| ()).ok_or_else(|| planned(StatusCode::NOT_FOUND, "stage_not_found", ctx.language))
}

/// The kind of utility of a connection of the project.
async fn kind_of(ctx: &Ctx, change: &mut Change, medium: &str) -> Result<String, Stop> {
    let kind: Option<String> =
        sqlx::query_scalar("SELECT media_kind FROM oe_site_logistics_media WHERE id = $1 AND project_id = $2")
            .bind(medium)
            .bind(ctx.project()?)
            .fetch_optional(change.db())
            .await?;
    kind.ok_or_else(|| planned(StatusCode::NOT_FOUND, "media_not_found", ctx.language))
}

pub async fn create_demand(ctx: Ctx, _: Principal, fields: DemandFields, mut change: Change) -> Result<Written, Stop> {
    let (project, medium) = (ctx.project()?, ctx.id("media_id")?);
    let media_kind = kind_of(&ctx, &mut change, medium).await?;
    let stage = fields.stage_id.flatten().ok_or(Stop::Forward("Python says that the stage is required"))?;
    stage_exists(&ctx, &mut change, &stage).await?;
    if fields.plant_item_id.flatten().is_some() {
        return Err(Stop::Forward("a link to the plant register"));
    }
    let mut row = Demand {
        id: Id(new_id()),
        media_connection_id: Some(Id(medium.to_owned())),
        media_kind,
        stage_id: Id(stage),
        consumer: fields.consumer.map_or(Ok(String::new()), some)?,
        site_plant_position_id: None,
        plant_item_id: None,
        peak_demand: fields.peak_demand.map_or(Ok("0".to_owned()), |v| some(v).map(|n| n.to_string()))?,
        simultaneity_factor: fields.simultaneity_factor.flatten().map_or("1".to_owned(), |n| n.to_string()),
        from_plant_position: false,
        can: None,
    };
    sqlx::query(
        "INSERT INTO oe_site_logistics_media_demand (id, created_at, updated_at, project_id, media_connection_id, \
         media_kind, stage_id, consumer, peak_demand, simultaneity_factor) \
         VALUES ($1, clock_timestamp(), clock_timestamp(), $2, $3, $4, $5, $6, $7::text::numeric, $8::text::numeric)",
    )
    .bind(&row.id.0)
    .bind(project)
    .bind(medium)
    .bind(&row.media_kind)
    .bind(&row.stage_id.0)
    .bind(&row.consumer)
    .bind(&row.peak_demand)
    .bind(&row.simultaneity_factor)
    .execute(change.db())
    .await?;
    let events = short_events(&ctx, &mut change, None).await?;
    row.allow(true);
    let metadata = Map::from_iter([("demand".to_owned(), json!(row.id.0))]);
    let history = audit("logistics_media", medium, "demand_created", metadata);
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, history, events))
}

pub async fn update_demand(ctx: Ctx, _: Principal, fields: DemandFields, mut change: Change) -> Result<Written, Stop> {
    let demand = ctx.id("demand_id")?;
    let mut row: Demand = sqlx::query_as(demand!("WHERE id = $1 AND project_id = $2 FOR UPDATE"))
        .bind(demand)
        .bind(ctx.project()?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(|| planned(StatusCode::NOT_FOUND, "demand_not_found", ctx.language))?;
    if row.from_plant_position && fields.peak_demand.is_some() {
        return Err(planned(StatusCode::CONFLICT, "demand_owned_by_plant_position", ctx.language));
    }
    if let Some(stage) = &fields.stage_id {
        stage_exists(&ctx, &mut change, some(stage.as_deref())?).await?;
    }
    if let Some(Some(item)) = &fields.plant_item_id
        && row.plant_item_id.as_ref().is_none_or(|held| held.0 != *item)
    {
        return Err(Stop::Forward("a link to the plant register"));
    }
    let mut update = Update::new("oe_site_logistics_media_demand");
    let mut changed = Map::new();
    if let Some(value) = fields.media_connection_id {
        changed.insert("media_connection_id".to_owned(), json!(value));
        if let Some(medium) = &value {
            let kind = kind_of(&ctx, &mut change, medium).await?;
            changed.insert("media_kind".to_owned(), json!(kind));
            update.set("media_kind", &row.media_kind, kind.clone());
            row.media_kind = kind;
        }
        if value.as_ref() != row.media_connection_id.as_ref().map(|v| &v.0) {
            update.put("media_connection_id", value.clone(), "");
        }
        row.media_connection_id = value.map(Id);
    }
    if let Some(value) = fields.stage_id {
        let value = some(value)?;
        changed.insert("stage_id".to_owned(), json!(value));
        update.set("stage_id", &row.stage_id.0, value.clone());
        row.stage_id = Id(value);
    }
    if let Some(value) = fields.consumer {
        let value = some(value)?;
        changed.insert("consumer".to_owned(), json!(value));
        update.set("consumer", &row.consumer, value.clone());
        row.consumer = value;
    }
    if let Some(value) = fields.plant_item_id {
        changed.insert("plant_item_id".to_owned(), json!(value));
        if value.is_none() && row.plant_item_id.is_some() {
            update.put("plant_item_id", value.clone(), "");
        }
        row.plant_item_id = value.map(Id);
    }
    if let Some(value) = fields.peak_demand {
        let value = some(value)?.to_string();
        changed.insert("peak_demand".to_owned(), json!(value));
        if !same_number(Some(&row.peak_demand), Some(&value))? {
            update.put("peak_demand", value.clone(), "::text::numeric");
        }
        row.peak_demand = value;
    }
    if let Some(value) = fields.simultaneity_factor {
        let value = some(value)?.to_string();
        if !same_number(Some(&row.simultaneity_factor), Some(&value))? {
            update.put("simultaneity_factor", value.clone(), "::text::numeric");
        }
        row.simultaneity_factor = value;
    }
    update.run(demand, change.db()).await?;
    let events = short_events(&ctx, &mut change, None).await?;
    row.allow(true);
    let medium = row.media_connection_id.as_ref().map(|v| v.0.clone());
    let Some(medium) = medium else { return Err(Stop::Forward("a history row without an id")) };
    let history = audit("logistics_media", &medium, "demand_updated", changed);
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, history, events))
}

#[derive(FromRow)]
struct Need {
    stage_id: String,
    media_kind: String,
    media_connection_id: Option<String>,
    peak_demand: String,
    simultaneity_factor: String,
}

fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored number that is none"))
}

/// `_publish_media_short`: every open stage and utility that needs more than is contracted.
/// `sent` is a contracted capacity of this request, which Python sums with the decimals it was sent with.
async fn short_events(ctx: &Ctx, change: &mut Change, sent: Option<(&str, Option<Num>)>) -> Result<Events, Stop> {
    let project = ctx.project()?;
    let body = catalogue(ctx).await?;
    let reserve = match body.pointer("/resolved_thresholds/media_reserve_pct") {
        Some(Value::String(text)) => number(text)?,
        Some(Value::Number(value)) => number(&value.to_string())?,
        _ => return Err(Stop::Forward("a catalogue without a reserve")),
    };
    let raised = Num::ONE.plus(reserve.over(Num::HUNDRED)?)?;
    let stages: Vec<String> = sqlx::query_scalar(
        "SELECT id FROM oe_site_logistics_stage WHERE project_id = $1 AND state <> 'closed' ORDER BY ordinal, code",
    )
    .bind(project)
    .fetch_all(change.db())
    .await?;
    let demands: Vec<Need> = sqlx::query_as(
        "SELECT stage_id, media_kind, media_connection_id, peak_demand::text AS peak_demand, \
                simultaneity_factor::text AS simultaneity_factor \
           FROM oe_site_logistics_media_demand WHERE project_id = $1",
    )
    .bind(project)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let rows: Vec<(String, String, Option<String>)> = sqlx::query_as(
        "SELECT id, state, contracted_capacity::text FROM oe_site_logistics_media WHERE project_id = $1",
    )
    .bind(project)
    .fetch_all(change.db())
    .await?;
    let mut contracts: HashMap<String, Option<Num>> = HashMap::new();
    for (medium, state, capacity) in rows {
        let capacity = match sent {
            Some((touched, value)) if touched == medium => value,
            _ => capacity.as_deref().map(number).transpose()?,
        };
        let counts = matches!(state.as_str(), "contracted" | "connected");
        contracts.insert(medium, capacity.filter(|_| counts));
    }
    let mut events = Vec::new();
    for stage in stages {
        let mut kinds: BTreeMap<&str, Vec<&Need>> = BTreeMap::new();
        for demand in demands.iter().filter(|demand| demand.stage_id == stage) {
            kinds.entry(&demand.media_kind).or_default().push(demand);
        }
        for (kind, rows) in kinds {
            let mut base = Num::ZERO;
            for row in &rows {
                base = base.plus(number(&row.peak_demand)?.times(number(&row.simultaneity_factor)?)?)?;
            }
            let required = base.times(raised)?.round_even(3)?;
            let mut used: Vec<&String> = rows.iter().filter_map(|row| row.media_connection_id.as_ref()).collect();
            used.sort();
            used.dedup();
            let mut contracted = Num::ZERO;
            for medium in used {
                if let Some(Some(capacity)) = contracts.get(medium).filter(|c| c.is_some_and(|c| !c.is_zero())) {
                    contracted = contracted.plus(*capacity)?;
                }
            }
            if required.compare(contracted)? == Ordering::Greater {
                events.push(Event {
                    name: "site_logistics.media.short",
                    source_module: NAME,
                    object: format!("project:{project}"),
                    data: json!({
                        "project_id": project,
                        "stage_id": stage,
                        "media_kind": kind,
                        "required": required.to_string(),
                        "contracted": contracted.to_string(),
                    }),
                });
            }
        }
    }
    Ok(Events::Send(events))
}
