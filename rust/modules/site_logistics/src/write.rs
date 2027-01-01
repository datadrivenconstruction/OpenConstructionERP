//! The gates and laydown zones of a site. No history is kept of them and nobody is told.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{amount, decimal, id, record, stripped, whole},
    json::dumps,
    moment, new_id,
    num::Num,
    projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

fn done(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("gates and laydown zones keep no history"),
        Events::Silent("nor do they publish an event"),
    )
}

fn refused(status: StatusCode, detail: &str) -> Stop {
    Refusal::new(status, detail).into()
}

/// `can_plain` of the service. Only who may write reaches a write, so both are allowed.
fn can() -> Value {
    let allowed = json!({"allowed": true, "applies": true, "reason": null});
    json!({"edit": allowed, "delete": allowed})
}

/// A null where Python takes none, or writes none into the column.
fn some<T>(value: Option<T>) -> Result<T, Stop> {
    value.ok_or(Stop::Forward("a null Python refuses"))
}

fn given<T>(sent: Option<Option<T>>, default: T) -> Result<T, Stop> {
    sent.map_or(Ok(default), some)
}

/// "HH:MM" in ASCII digits. Python's pattern takes other digits too, those are left to it.
fn time(value: &Value) -> Option<String> {
    let text = stripped(5, 5)(value)?;
    let [h, i, b':', m, n] = *text.as_bytes() else { return None };
    let hour = match (h, i) {
        (b'0' | b'1', i) => i.is_ascii_digit(),
        (b'2', i) => (b'0'..=b'3').contains(&i),
        _ => false,
    };
    (hour && (b'0'..=b'5').contains(&m) && n.is_ascii_digit()).then_some(text)
}

/// A load limit: a `finite_decimal` that is not negative.
fn limit(digits: u32) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        amount(value).filter(|number| !number.is_negative())?;
        decimal(digits, 2)(value)
    }
}

const LIMITS: [(&str, u32); 6] = [
    ("max_axle_load_t", 10),
    ("max_gross_t", 10),
    ("max_height_m", 8),
    ("max_width_m", 8),
    ("max_length_m", 8),
    ("turning_radius_m", 8),
];

/// The fields of a gate. The outer `Option` says whether a field was sent, the inner one is its `null`.
pub struct GateFields {
    name: Option<Option<String>>,
    open_time: Option<Option<String>>,
    close_time: Option<Option<String>>,
    capacity_per_slot: Option<Option<i64>>,
    notes: Option<Option<String>>,
    access_kind: Option<Option<String>>,
    limits: [Option<Option<Num>>; 6],
    metadata: Option<Option<Record>>,
}

impl Input for GateFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut limits = [None; 6];
        for (slot, (name, digits)) in limits.iter_mut().zip(LIMITS) {
            *slot = fields.get(name, limit(digits))?.sent();
        }
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.sent(),
            open_time: fields.get("open_time", time)?.sent(),
            close_time: fields.get("close_time", time)?.sent(),
            capacity_per_slot: fields.get("capacity_per_slot", whole(1, 100))?.sent(),
            notes: fields.get("notes", stripped(0, usize::MAX))?.sent(),
            access_kind: fields.get("access_kind", stripped(0, 40))?.sent(),
            limits,
            metadata: fields.get("metadata", record)?.sent(),
        })
    }
}

pub struct NewGate {
    project: String,
    gate: GateFields,
}

impl Input for NewGate {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { project: fields.get("project_id", id)?.required()?, gate: GateFields::read(ctx, fields)? })
    }
}

#[derive(Serialize, FromRow)]
struct Gate {
    #[sqlx(skip)]
    can: Value,
    id: Id,
    project_id: Id,
    name: String,
    open_time: String,
    close_time: String,
    capacity_per_slot: i32,
    notes: Option<String>,
    access_kind: Option<String>,
    max_axle_load_t: Option<Num>,
    max_gross_t: Option<Num>,
    max_height_m: Option<Num>,
    max_width_m: Option<Num>,
    max_length_m: Option<Num>,
    turning_radius_m: Option<Num>,
    created_by: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! gate {
    ($rest:literal) => {
        concat!(
            "SELECT g.id, g.project_id, g.name, g.open_time, g.close_time, g.capacity_per_slot, g.notes, \
             g.access_kind, g.max_axle_load_t::text AS max_axle_load_t, g.max_gross_t::text AS max_gross_t, \
             g.max_height_m::text AS max_height_m, g.max_width_m::text AS max_width_m, \
             g.max_length_m::text AS max_length_m, g.turning_radius_m::text AS turning_radius_m, g.created_by, \
             g.metadata::text AS metadata, ",
            moment!("g.created_at"),
            " AS created_at, ",
            moment!("g.updated_at"),
            " AS updated_at FROM oe_site_logistics_gate g WHERE g.id = $1",
            $rest
        )
    };
}

pub async fn create_gate(_: Ctx, user: Principal, new: NewGate, mut change: Change) -> Result<Written, Stop> {
    let fields = new.gate;
    let open_time = given(fields.open_time, "07:00".into())?;
    let close_time = given(fields.close_time, "18:00".into())?;
    if close_time <= open_time {
        return Err(Stop::Forward("Python says that the gate closes too early"));
    }
    let now = change.now().await?;
    let [axle, gross, height, width, length, radius] = fields.limits.map(Option::flatten);
    let gate = Gate {
        can: can(),
        id: Id(new_id()),
        project_id: Id(new.project),
        name: some(fields.name.flatten())?,
        open_time,
        close_time,
        capacity_per_slot: i32::try_from(given(fields.capacity_per_slot, 1)?)
            .map_err(|_| Stop::Forward("a capacity out of range"))?,
        notes: fields.notes.flatten(),
        access_kind: fields.access_kind.flatten(),
        max_axle_load_t: axle,
        max_gross_t: gross,
        max_height_m: height,
        max_width_m: width,
        max_length_m: length,
        turning_radius_m: radius,
        created_by: Some(user.id),
        metadata: Stored(given(fields.metadata, Record::new())?),
        created_at: now.clone(),
        updated_at: now,
    };
    let mut insert = sqlx::query(
        "INSERT INTO oe_site_logistics_gate (id, created_at, updated_at, project_id, name, open_time, close_time, \
         capacity_per_slot, notes, access_kind, created_by, metadata, max_axle_load_t, max_gross_t, max_height_m, \
         max_width_m, max_length_m, turning_radius_m) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8, $9, $10, $11::text::json, \
         $12::text::numeric, $13::text::numeric, $14::text::numeric, $15::text::numeric, $16::text::numeric, \
         $17::text::numeric)",
    )
    .bind(&gate.id.0)
    .bind(&gate.created_at)
    .bind(&gate.project_id.0)
    .bind(&gate.name)
    .bind(&gate.open_time)
    .bind(&gate.close_time)
    .bind(gate.capacity_per_slot)
    .bind(&gate.notes)
    .bind(&gate.access_kind)
    .bind(&gate.created_by)
    .bind(dumps(&Value::Object(gate.metadata.0.clone())));
    for number in [axle, gross, height, width, length, radius] {
        insert = insert.bind(number.map(|number| number.to_string()));
    }
    insert.execute(change.db()).await?;
    let reply = Reply::json(&gate)?.created();
    Ok(done(change, reply))
}

/// The gate in the path, if the user may open its project. It stays locked until the change is done.
async fn gate(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Gate, Stop> {
    let mut gate: Gate = sqlx::query_as(gate!(" FOR UPDATE"))
        .bind(ctx.id("gate_id")?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(|| refused(StatusCode::NOT_FOUND, "Gate not found"))?;
    projects::check(&ctx.pool, &gate.project_id.0, user, Rule::Shared).await?;
    gate.can = can();
    Ok(gate)
}

pub async fn update_gate(ctx: Ctx, user: Principal, fields: GateFields, mut change: Change) -> Result<Written, Stop> {
    let mut current = gate(&ctx, &user, &mut change).await?;
    // Python writes every field that was sent, also with the value it had.
    let mut update = Update::new("oe_site_logistics_gate");
    let open = fields.open_time.map(some).transpose()?;
    let close = fields.close_time.map(some).transpose()?;
    let closes_late = close.as_ref().unwrap_or(&current.close_time) > open.as_ref().unwrap_or(&current.open_time);
    for (column, value) in [("open_time", open), ("close_time", close)] {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    if let Some(name) = fields.name {
        update.put("name", some(name)?, "");
    }
    if let Some(capacity) = fields.capacity_per_slot {
        update.put("capacity_per_slot", some(capacity)?, "");
    }
    for (column, value) in [("notes", fields.notes), ("access_kind", fields.access_kind)] {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    for ((column, _), value) in LIMITS.into_iter().zip(fields.limits) {
        if let Some(value) = value {
            update.put(column, value.map(|number| number.to_string()), "::text::numeric");
        }
    }
    if let Some(patch) = fields.metadata {
        current.metadata.0.extend(some(patch)?);
        update.put("metadata", dumps(&Value::Object(current.metadata.0.clone())), "::text::json");
    }
    if update.changes() {
        if !closes_late {
            return Err(refused(StatusCode::BAD_REQUEST, "close_time must be later than open_time"));
        }
        update.run(&current.id.0, change.db()).await?;
        // Python reads the row again, so the numbers come with the digits of their columns.
        current = sqlx::query_as(gate!("")).bind(&current.id.0).fetch_one(change.db()).await.map_err(failed)?;
        current.can = can();
    }
    let reply = Reply::json(&current)?;
    Ok(done(change, reply))
}

pub async fn delete_gate(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let gate = gate(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_site_logistics_gate WHERE id = $1").bind(&gate.id.0).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

pub struct NewZone {
    project: String,
    name: String,
    capacity_desc: Option<String>,
    usage_note: Option<String>,
    site_area_id: Option<String>,
    metadata: Option<Option<Record>>,
}

impl Input for NewZone {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            capacity_desc: fields.get("capacity_desc", stripped(0, 255))?.optional(),
            usage_note: fields.get("usage_note", stripped(0, usize::MAX))?.optional(),
            site_area_id: fields.get("site_area_id", id)?.optional(),
            metadata: fields.get("metadata", record)?.sent(),
        })
    }
}

#[derive(Serialize)]
struct Zone {
    can: Value,
    id: String,
    project_id: String,
    name: String,
    capacity_desc: Option<String>,
    usage_note: Option<String>,
    site_area_id: Option<String>,
    created_by: Option<String>,
    metadata: Record,
    created_at: String,
    updated_at: String,
}

pub async fn create_zone(_: Ctx, user: Principal, new: NewZone, mut change: Change) -> Result<Written, Stop> {
    if let Some(area) = &new.site_area_id {
        let of: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_site_logistics_area WHERE id = $1")
            .bind(area)
            .fetch_optional(change.db())
            .await?;
        if of.as_ref() != Some(&new.project) {
            return Err(refused(StatusCode::NOT_FOUND, "Area not found"));
        }
    }
    let now = change.now().await?;
    let zone = Zone {
        can: can(),
        id: new_id(),
        project_id: new.project,
        name: new.name,
        capacity_desc: new.capacity_desc,
        usage_note: new.usage_note,
        site_area_id: new.site_area_id,
        created_by: Some(user.id),
        metadata: given(new.metadata.clone(), Record::new())?,
        created_at: now.clone(),
        updated_at: now,
    };
    sqlx::query(
        "INSERT INTO oe_site_logistics_laydown_zone (id, created_at, updated_at, project_id, name, capacity_desc, \
         usage_note, site_area_id, created_by, metadata) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8, $9::text::json)",
    )
    .bind(&zone.id)
    .bind(&zone.created_at)
    .bind(&zone.project_id)
    .bind(&zone.name)
    .bind(&zone.capacity_desc)
    .bind(&zone.usage_note)
    .bind(&zone.site_area_id)
    .bind(&zone.created_by)
    .bind(dumps(&Value::Object(zone.metadata.clone())))
    .execute(change.db())
    .await?;
    let reply = Reply::json(&zone)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

pub async fn delete_zone(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("zone_id")?;
    let of: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_site_logistics_laydown_zone WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let of = of.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Laydown zone not found"))?;
    projects::check(&ctx.pool, &of, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_site_logistics_laydown_zone WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

pub struct ZoneFields {
    name: Option<Option<String>>,
    capacity_desc: Option<Option<String>>,
    usage_note: Option<Option<String>>,
    site_area_id: Option<Option<String>>,
    metadata: Option<Option<Record>>,
}

impl Input for ZoneFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.sent(),
            capacity_desc: fields.get("capacity_desc", stripped(0, 255))?.sent(),
            usage_note: fields.get("usage_note", stripped(0, usize::MAX))?.sent(),
            site_area_id: fields.get("site_area_id", id)?.sent(),
            metadata: fields.get("metadata", record)?.sent(),
        })
    }
}

#[derive(Serialize, FromRow)]
struct StoredZone {
    #[sqlx(skip)]
    can: Value,
    id: Id,
    project_id: Id,
    name: String,
    capacity_desc: Option<String>,
    usage_note: Option<String>,
    site_area_id: Option<Id>,
    created_by: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! stored_zone {
    ($rest:literal) => {
        concat!(
            "SELECT z.id, z.project_id, z.name, z.capacity_desc, z.usage_note, z.site_area_id, z.created_by, \
             z.metadata::text AS metadata, ",
            moment!("z.created_at"),
            " AS created_at, ",
            moment!("z.updated_at"),
            " AS updated_at FROM oe_site_logistics_laydown_zone z WHERE z.id = $1",
            $rest
        )
    };
}

pub async fn update_zone(ctx: Ctx, user: Principal, fields: ZoneFields, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("zone_id")?;
    let mut current: StoredZone = sqlx::query_as(stored_zone!(" FOR UPDATE"))
        .bind(id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(|| refused(StatusCode::NOT_FOUND, "Laydown zone not found"))?;
    projects::check(&ctx.pool, &current.project_id.0, &user, Rule::Shared).await?;
    // Python writes every field that was sent, also with the value it had.
    let mut update = Update::new("oe_site_logistics_laydown_zone");
    if let Some(name) = fields.name {
        update.put("name", some(name)?, "");
    }
    for (column, value) in [("capacity_desc", fields.capacity_desc), ("usage_note", fields.usage_note)] {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    if let Some(area) = fields.site_area_id {
        if let Some(area) = &area {
            let of: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_site_logistics_area WHERE id = $1")
                .bind(area)
                .fetch_optional(change.db())
                .await?;
            if of.as_ref() != Some(&current.project_id.0) {
                return Err(refused(StatusCode::NOT_FOUND, "Area not found"));
            }
        }
        update.put("site_area_id", area, "");
    }
    if let Some(patch) = fields.metadata {
        current.metadata.0.extend(some(patch)?);
        update.put("metadata", dumps(&Value::Object(current.metadata.0.clone())), "::text::json");
    }
    if update.changes() {
        update.run(&current.id.0, change.db()).await?;
        current = sqlx::query_as(stored_zone!("")).bind(&current.id.0).fetch_one(change.db()).await.map_err(failed)?;
    }
    current.can = can();
    let reply = Reply::json(&current)?;
    Ok(done(change, reply))
}

/// Removes a delivery booking. Its bill lines go with it by their foreign key.
pub async fn delete_delivery(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("delivery_id")?;
    let project: String =
        sqlx::query_scalar("SELECT project_id FROM oe_site_logistics_delivery WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?
            .ok_or_else(|| refused(StatusCode::NOT_FOUND, "Delivery not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_site_logistics_delivery_line WHERE delivery_id = $1")
        .bind(id)
        .execute(change.db())
        .await?;
    sqlx::query("DELETE FROM oe_site_logistics_delivery WHERE id = $1").bind(id).execute(change.db()).await?;
    let reply = Reply::nothing();
    Ok(done(change, reply))
}
