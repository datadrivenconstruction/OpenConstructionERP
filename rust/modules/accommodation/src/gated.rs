//! The writes the rules of the module look at. An error refuses them, a warning goes into the answer.

use std::cmp::Ordering;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, Finding, History, Input, Money, Principal, Refusal, Reply, Stop, Update, Written,
    body::{amount, day, decimal, id, list, one_of, record, stripped, whole},
    json, moment, new_id,
    num::Num,
    stored::{Id, Record, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, PgConnection};
use time::Date;

use crate::{
    Charge, House, Room, Stay, check,
    rules::{self, RULES, Subject, exact},
};

const HOUSE_KINDS: &[&str] = &["worker_camp", "rental", "hotel"];
const ROOM_STATUSES: &[&str] = &["available", "occupied", "maintenance", "blocked"];
const STAY_STATUSES: &[&str] = &["reserved", "checked_in", "checked_out", "cancelled"];
const SOURCES: &[&str] = &["manual", "hr_autobook", "propdev_import", "pms_sync"];
const CHARGE_KINDS: &[&str] = &["base_rent", "extra", "deposit", "refund"];
const CHARGE_STATUSES: &[&str] = &["pending", "invoiced", "paid", "waived"];

/// What a field of a change was sent with: nothing, a null or a value.
type Sent<T> = Option<Option<T>>;

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("the module keeps no history"), Events::Silent("the module publishes none"))
}

fn missing(detail: &'static str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, detail).into()
}

fn conflict(detail: String) -> Stop {
    Refusal::new(StatusCode::CONFLICT, detail).into()
}

/// A null for a column that takes none.
fn some<T>(value: Option<T>) -> Result<T, Stop> {
    value.ok_or(Stop::Forward("a null the table refuses"))
}

fn count(least: i64) -> impl Fn(&Value) -> Option<i32> {
    move |value| i32::try_from(whole(least, i32::MAX.into())(value)?).ok()
}

/// `Decimal10_7` between -`most` and `most`.
fn degrees(most: u128) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        let fits = |number: &Num| number.abs().compare(Num::new(most, 0)).is_ok_and(Ordering::is_le);
        amount(value).filter(fits)?;
        decimal(10, 7)(value).filter(fits)
    }
}

/// `Decimal18_2` from zero on.
fn price(value: &Value) -> Option<Num> {
    amount(value).filter(|number| !number.is_negative())?;
    decimal(18, 2)(value)
}

/// Three capitals or nothing.
fn currency(value: &Value) -> Option<String> {
    stripped(0, 3)(value)
        .filter(|code| code.is_empty() || code.len() == 3 && code.bytes().all(|b| b.is_ascii_uppercase()))
}

fn long(value: &Value) -> Option<String> {
    stripped(0, usize::MAX)(value)
}

fn number(money: Money) -> Result<Num, Stop> {
    exact(&money.to_string())
}

fn set_number(update: &mut Update, column: &'static str, old: Option<Money>, new: Option<Num>) -> Result<(), Stop> {
    let same = match (old.map(number).transpose()?, new) {
        (Some(old), Some(new)) => old.compare(new)?.is_eq(),
        (None, None) => true,
        _ => false,
    };
    if !same {
        update.put(column, new.map(|new| new.to_string()), "::text::numeric");
    }
    Ok(())
}

/// Lay the sent fields over the stored ones. A null changes nothing.
fn merge(update: &mut Update, stored: &Record, sent: Sent<Record>) {
    if let Some(patch) = sent.flatten() {
        let mut merged = stored.clone();
        merged.extend(patch);
        let (stored, merged) = (Value::Object(stored.clone()), Value::Object(merged));
        if !json::equal(&stored, &merged) {
            update.put("metadata", json::dumps(&merged), "::text::json");
        }
    }
}

fn text_of(id: Option<&Id>) -> Option<String> {
    id.map(|id| id.0.clone())
}

/// The house a record belongs to.
#[derive(FromRow)]
struct Around {
    id: Id,
    project_id: Id,
    kind: String,
    capacity_total: i32,
}

impl Around {
    fn seen(&self, beds: i64) -> rules::House {
        rules::House { id: self.id.0.clone(), kind: self.kind.clone(), capacity: self.capacity_total.into(), beds }
    }
}

/// The house with this id, if the user may open it.
async fn around(ctx: &Ctx, user: &Principal, id: &str, db: &mut PgConnection) -> Result<Around, Stop> {
    let house: Option<Around> = sqlx::query_as(
        "SELECT id, project_id, kind, capacity_total FROM oe_accommodation_accommodation \
          WHERE id = $1 AND deleted_at IS NULL",
    )
    .bind(id)
    .fetch_optional(db)
    .await
    .map_err(failed)?;
    let house = house.ok_or_else(|| missing("Accommodation not found"))?;
    check(ctx, &house.project_id.0, user).await?;
    Ok(house)
}

/// The same for the house in the path, which stays locked until the change is done.
async fn locked(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Around, Stop> {
    let id = ctx.id("accommodation_id")?;
    sqlx::query("SELECT 1 FROM oe_accommodation_accommodation WHERE id = $1 FOR UPDATE")
        .bind(id)
        .execute(change.db())
        .await?;
    around(ctx, user, id, change.db()).await
}

/// The beds of a house, without those of one room.
async fn beds(house: &str, without: Option<&str>, db: &mut PgConnection) -> Result<i64, Stop> {
    Ok(sqlx::query_scalar(
        "SELECT coalesce(sum(capacity), 0) FROM oe_accommodation_room \
          WHERE accommodation_id = $1 AND ($2::text IS NULL OR id <> $2)",
    )
    .bind(house)
    .bind(without)
    .fetch_one(db)
    .await?)
}

async fn currency_of_project(project: &str, db: &mut PgConnection) -> Result<String, Stop> {
    let code: Option<String> = sqlx::query_scalar("SELECT currency FROM oe_projects_project WHERE id = $1")
        .bind(project)
        .fetch_optional(db)
        .await?;
    Ok(code.unwrap_or_default().chars().take(3).collect())
}

// Houses

pub(crate) struct NewHouse {
    project: String,
    name: String,
    kind: String,
    address: Option<String>,
    lat: Option<Num>,
    lon: Option<Num>,
    model: Option<String>,
    block: Option<String>,
    capacity: i32,
    notes: Option<String>,
    metadata: Record,
}

impl Input for NewHouse {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("name", stripped(0, 255))?.or(String::new())?,
            kind: fields.get("kind", one_of(HOUSE_KINDS))?.or("worker_camp".to_owned())?,
            address: fields.get("address", long)?.optional(),
            lat: fields.get("geo_lat", degrees(90))?.optional(),
            lon: fields.get("geo_lon", degrees(180))?.optional(),
            model: fields.get("bim_model_id", id)?.optional(),
            block: fields.get("property_dev_block_id", id)?.optional(),
            capacity: fields.get("capacity_total", count(0))?.or(0)?,
            notes: fields.get("notes", long)?.optional(),
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        })
    }
}

/// The house as the table has it now: Python reads it again as well.
async fn house(id: &str, warnings: Vec<Finding>, db: &mut PgConnection) -> Result<House, Stop> {
    let mut house: House = sqlx::query_as(houses!("WHERE t.id = $1")).bind(id).fetch_one(db).await.map_err(failed)?;
    house.validation_warnings = warnings;
    Ok(house)
}

pub(crate) async fn create_house(
    ctx: Ctx,
    user: Principal,
    new: NewHouse,
    mut change: Change,
) -> Result<Written, Stop> {
    check(&ctx, &new.project, &user).await?;
    let seen = rules::House { id: String::new(), kind: new.kind.clone(), capacity: new.capacity.into(), beds: 0 };
    let subject = Subject { house: Some(seen), ..Subject::default() };
    let warnings = RULES.gate_quality(&ctx, ("create", "accommodation"), &subject, None)?;
    let id = new_id();
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_accommodation_accommodation (id, created_at, updated_at, project_id, name, kind, address, \
         geo_lat, geo_lon, bim_model_id, property_dev_block_id, capacity_total, notes, created_by, metadata) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7::text::numeric, \
         $8::text::numeric, $9, $10, $11, $12, $13, $14::text::json)",
    )
    .bind(&id)
    .bind(now)
    .bind(new.project)
    .bind(new.name)
    .bind(new.kind)
    .bind(new.address)
    .bind(new.lat.map(|number| number.to_string()))
    .bind(new.lon.map(|number| number.to_string()))
    .bind(new.model)
    .bind(new.block)
    .bind(new.capacity)
    .bind(new.notes)
    .bind(&user.id)
    .bind(json::dumps(&Value::Object(new.metadata)))
    .execute(change.db())
    .await?;
    let reply = Reply::json(&house(&id, warnings, change.db()).await?)?.created();
    Ok(done(change, reply))
}

pub(crate) struct HouseFields {
    name: Sent<String>,
    kind: Sent<String>,
    address: Sent<String>,
    lat: Sent<Num>,
    lon: Sent<Num>,
    model: Sent<String>,
    block: Sent<String>,
    capacity: Sent<i32>,
    notes: Sent<String>,
    metadata: Sent<Record>,
}

impl Input for HouseFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(0, 255))?.sent(),
            kind: fields.get("kind", one_of(HOUSE_KINDS))?.sent(),
            address: fields.get("address", long)?.sent(),
            lat: fields.get("geo_lat", degrees(90))?.sent(),
            lon: fields.get("geo_lon", degrees(180))?.sent(),
            model: fields.get("bim_model_id", id)?.sent(),
            block: fields.get("property_dev_block_id", id)?.sent(),
            capacity: fields.get("capacity_total", count(0))?.sent(),
            notes: fields.get("notes", long)?.sent(),
            metadata: fields.get("metadata", record)?.sent(),
        })
    }
}

pub(crate) async fn update_house(
    ctx: Ctx,
    user: Principal,
    sent: HouseFields,
    mut change: Change,
) -> Result<Written, Stop> {
    let mut around = locked(&ctx, &user, &mut change).await?;
    let id = around.id.0.clone();
    let old = house(&id, Vec::new(), change.db()).await?;
    let beds = beds(&id, None, change.db()).await?;
    let before = Subject { house: Some(around.seen(beds)), ..Subject::default() };

    let mut update = Update::new("oe_accommodation_accommodation");
    if let Some(name) = sent.name {
        update.set("name", &old.name, some(name)?);
    }
    if let Some(kind) = sent.kind {
        around.kind = some(kind)?;
        update.set("kind", &old.kind, around.kind.clone());
    }
    if let Some(capacity) = sent.capacity {
        around.capacity_total = some(capacity)?;
        update.set("capacity_total", &old.capacity_total, around.capacity_total);
    }
    for (column, old, new) in [
        ("address", old.address, sent.address),
        ("notes", old.notes, sent.notes),
        ("bim_model_id", text_of(old.bim_model_id.as_ref()), sent.model),
        ("property_dev_block_id", text_of(old.property_dev_block_id.as_ref()), sent.block),
    ] {
        if let Some(new) = new {
            update.set(column, &old, new);
        }
    }
    for (column, old, new) in [("geo_lat", old.geo_lat, sent.lat), ("geo_lon", old.geo_lon, sent.lon)] {
        if let Some(new) = new {
            set_number(&mut update, column, old, new)?;
        }
    }
    merge(&mut update, &old.metadata_.0, sent.metadata);

    let after = Subject { house: Some(around.seen(beds)), ..Subject::default() };
    let warnings = RULES.gate_quality(&ctx, ("update", "accommodation"), &after, Some(&before))?;
    update.run(&id, change.db()).await?;
    let reply = Reply::json(&house(&id, warnings, change.db()).await?)?;
    Ok(done(change, reply))
}

// Rooms

struct NewRoom {
    id: String,
    label: String,
    capacity: i32,
    bim_element_id: Option<String>,
    rate: Num,
    currency: String,
    status: String,
    metadata: Record,
}

impl NewRoom {
    fn read(value: &Value) -> Option<Self> {
        let fields = Fields::of(value)?;
        let read = || -> Result<Self, Stop> {
            Ok(Self {
                id: new_id(),
                label: fields.get("label", stripped(1, 120))?.required()?,
                capacity: fields.get("capacity", count(1))?.or(1)?,
                bim_element_id: fields.get("bim_element_id", stripped(0, 120))?.optional(),
                rate: fields.get("base_rate", price)?.or(Num::ZERO)?,
                currency: fields.get("base_rate_currency", currency)?.or(String::new())?,
                status: fields.get("status", one_of(ROOM_STATUSES))?.or("available".to_owned())?,
                metadata: fields.get("metadata", record)?.or(Record::new())?,
            })
        };
        read().ok()
    }
}

pub(crate) struct NewRooms(Vec<NewRoom>);

impl Input for NewRooms {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("rooms", list(1, 2000, NewRoom::read))?.required()?))
    }
}

async fn add_rooms(house: &str, rooms: &[NewRoom], change: &mut Change) -> Result<(), Stop> {
    if rooms.is_empty() {
        return Ok(());
    }
    let now = change.now().await?;
    let texts = |of: fn(&NewRoom) -> String| rooms.iter().map(of).collect::<Vec<String>>();
    sqlx::query(
        "INSERT INTO oe_accommodation_room (id, created_at, updated_at, accommodation_id, label, capacity, \
         bim_element_id, base_rate, base_rate_currency, status, metadata) \
         SELECT r.id, $2::text::timestamptz, $2::text::timestamptz, $1, r.label, r.capacity, r.element, \
                r.rate::numeric, r.currency, r.status, r.metadata::json \
           FROM unnest($3::text[], $4::text[], $5::int4[], $6::text[], $7::text[], $8::text[], $9::text[], \
                $10::text[]) AS r (id, label, capacity, element, rate, currency, status, metadata)",
    )
    .bind(house)
    .bind(now)
    .bind(texts(|room| room.id.clone()))
    .bind(texts(|room| room.label.clone()))
    .bind(rooms.iter().map(|room| room.capacity).collect::<Vec<i32>>())
    .bind(rooms.iter().map(|room| room.bim_element_id.clone()).collect::<Vec<Option<String>>>())
    .bind(texts(|room| room.rate.to_string()))
    .bind(texts(|room| room.currency.clone()))
    .bind(texts(|room| room.status.clone()))
    .bind(texts(|room| json::dumps(&Value::Object(room.metadata.clone()))))
    .execute(change.db())
    .await?;
    Ok(())
}

async fn labels(house: &str, db: &mut PgConnection) -> Result<std::collections::HashSet<String>, Stop> {
    let labels: Vec<String> = sqlx::query_scalar("SELECT label FROM oe_accommodation_room WHERE accommodation_id = $1")
        .bind(house)
        .fetch_all(db)
        .await?;
    Ok(labels.into_iter().collect())
}

pub(crate) async fn create_rooms(
    ctx: Ctx,
    user: Principal,
    new: NewRooms,
    mut change: Change,
) -> Result<Written, Stop> {
    let around = locked(&ctx, &user, &mut change).await?;
    let mut rooms = new.0;
    let mut sent = std::collections::BTreeSet::new();
    for room in &rooms {
        if !sent.insert(room.label.as_str()) {
            return Err(conflict(format!("Duplicate label in batch: {}", room.label)));
        }
    }
    let taken = labels(&around.id.0, change.db()).await?;
    let twice: Vec<&str> = sent.into_iter().filter(|label| taken.contains(*label)).collect();
    if !twice.is_empty() {
        return Err(conflict(format!("Label(s) already exist: {}", twice.join(", "))));
    }
    let of_project = currency_of_project(&around.project_id.0, change.db()).await?;
    for room in rooms.iter_mut().filter(|room| room.currency.is_empty()) {
        room.currency.clone_from(&of_project);
    }

    let beds = beds(&around.id.0, None, change.db()).await?;
    let subject = Subject {
        house: Some(around.seen(beds + rooms.iter().map(|room| i64::from(room.capacity)).sum::<i64>())),
        rooms: rooms
            .iter()
            .map(|room| rules::Room {
                id: String::new(),
                label: room.label.clone(),
                rate: room.rate,
                currency: room.currency.clone(),
            })
            .collect(),
        ..Subject::default()
    };
    let warnings = RULES.gate_quality(&ctx, ("rooms_bulk", "room batch"), &subject, None)?;
    add_rooms(&around.id.0, &rooms, &mut change).await?;
    let ids: Vec<String> = rooms.into_iter().map(|room| room.id).collect();
    let mut stored: Vec<Room> =
        sqlx::query_as(rooms!("WHERE t.id = ANY($1::text[]) ORDER BY array_position($1::text[], t.id::text)"))
            .bind(ids)
            .fetch_all(change.db())
            .await
            .map_err(failed)?;
    for room in &mut stored {
        room.validation_warnings.clone_from(&warnings);
    }
    let reply = Reply::json(&stored)?.created();
    Ok(done(change, reply))
}

pub(crate) struct RoomFields {
    label: Sent<String>,
    capacity: Sent<i32>,
    bim_element_id: Sent<String>,
    rate: Sent<Num>,
    currency: Sent<String>,
    status: Sent<String>,
    metadata: Sent<Record>,
}

impl Input for RoomFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            label: fields.get("label", stripped(1, 120))?.sent(),
            capacity: fields.get("capacity", count(1))?.sent(),
            bim_element_id: fields.get("bim_element_id", stripped(0, 120))?.sent(),
            rate: fields.get("base_rate", price)?.sent(),
            currency: fields.get("base_rate_currency", currency)?.sent(),
            status: fields.get("status", one_of(ROOM_STATUSES))?.sent(),
            metadata: fields.get("metadata", record)?.sent(),
        })
    }
}

/// The room in the path and its house. The room stays locked until the change is done.
async fn room(ctx: &Ctx, user: &Principal, id: &str, db: &mut PgConnection) -> Result<(Room, Around), Stop> {
    let room: Option<Room> =
        sqlx::query_as(rooms!("WHERE t.id = $1 FOR UPDATE")).bind(id).fetch_optional(&mut *db).await.map_err(failed)?;
    let room = room.ok_or_else(|| missing("Room not found"))?;
    let around = around(ctx, user, &room.accommodation_id.0, db).await?;
    Ok((room, around))
}

pub(crate) async fn update_room(
    ctx: Ctx,
    user: Principal,
    sent: RoomFields,
    mut change: Change,
) -> Result<Written, Stop> {
    let (old, around) = room(&ctx, &user, ctx.id("room_id")?, change.db()).await?;
    let id = old.id.0.as_str();
    let others = beds(&around.id.0, Some(id), change.db()).await?;
    let seen = |capacity: i32, label: String, rate: Num, currency: String| Subject {
        house: Some(around.seen(others + i64::from(capacity))),
        rooms: vec![rules::Room { id: id.to_owned(), label, rate, currency }],
        ..Subject::default()
    };
    let before = seen(old.capacity, old.label.clone(), number(old.base_rate)?, old.base_rate_currency.clone());

    let mut update = Update::new("oe_accommodation_room");
    let (mut label, mut capacity) = (old.label.clone(), old.capacity);
    let (mut rate, mut currency) = (number(old.base_rate)?, old.base_rate_currency.clone());
    if let Some(new) = sent.label {
        label = some(new)?;
        update.set("label", &old.label, label.clone());
    }
    if let Some(new) = sent.capacity {
        capacity = some(new)?;
        update.set("capacity", &old.capacity, capacity);
    }
    if let Some(new) = sent.bim_element_id {
        update.set("bim_element_id", &old.bim_element_id, new);
    }
    if let Some(new) = sent.rate {
        rate = some(new)?;
        set_number(&mut update, "base_rate", Some(old.base_rate), Some(rate))?;
    }
    if let Some(new) = sent.currency {
        currency = some(new)?;
        update.set("base_rate_currency", &old.base_rate_currency, currency.clone());
    }
    if let Some(new) = sent.status {
        update.set("status", &old.status, some(new)?);
    }
    merge(&mut update, &old.metadata_.0, sent.metadata);

    let after = seen(capacity, label, rate, currency);
    let warnings = RULES.gate_quality(&ctx, ("room_update", "room"), &after, Some(&before))?;
    update.run(id, change.db()).await?;
    let mut stored: Room =
        sqlx::query_as(rooms!("WHERE t.id = $1")).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    stored.validation_warnings = warnings;
    let reply = Reply::json(&stored)?;
    Ok(done(change, reply))
}

// Stays

pub(crate) struct NewStay {
    contact: Option<String>,
    name: Option<String>,
    member: Option<String>,
    check_in: Date,
    check_out: Option<Date>,
    status: String,
    source: String,
    metadata: Record,
}

impl Input for NewStay {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let new = Self {
            contact: fields.get("occupant_contact_id", id)?.optional(),
            name: fields.get("occupant_name", stripped(0, 255))?.optional(),
            member: fields.get("roster_member_id", id)?.optional(),
            check_in: fields.get("check_in", day)?.required()?,
            check_out: fields.get("check_out", day)?.optional(),
            status: fields.get("status", one_of(STAY_STATUSES))?.or("reserved".to_owned())?,
            source: fields.get("source", one_of(SOURCES))?.or("manual".to_owned())?,
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        };
        let nobody = new.contact.is_none() && new.name.as_deref().is_none_or(str::is_empty);
        if nobody || new.check_out.is_some_and(|end| end <= new.check_in) {
            return Err(Stop::Forward("a stay the schema refuses"));
        }
        Ok(new)
    }
}

/// Whether a stay that holds the room overlaps these days. The last day is free again.
async fn no_overlap(
    room: &str,
    check_in: Date,
    check_out: Option<Date>,
    except: Option<&str>,
    db: &mut PgConnection,
) -> Result<(), Stop> {
    let taken: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_accommodation_booking \
          WHERE room_id = $1 AND status IN ('reserved', 'checked_in') AND ($4::text IS NULL OR id <> $4) \
            AND (check_out IS NULL OR check_out > $2) AND ($3::date IS NULL OR check_in < $3))",
    )
    .bind(room)
    .bind(check_in)
    .bind(check_out)
    .bind(except)
    .fetch_one(db)
    .await?;
    if taken {
        return Err(conflict("Booking dates overlap an existing reservation for this room".to_owned()));
    }
    Ok(())
}

async fn stay(id: &str, warnings: Vec<Finding>, db: &mut PgConnection) -> Result<Stay, Stop> {
    let mut stay: Stay =
        sqlx::query_as(stays!("NULL::text", "WHERE t.id = $1")).bind(id).fetch_one(db).await.map_err(failed)?;
    stay.validation_warnings = warnings;
    Ok(stay)
}

fn seen_stay(id: &str, check_in: Date, check_out: Option<Date>) -> Subject {
    Subject { stay: Some(rules::Stay { id: id.to_owned(), check_in, check_out }), ..Subject::default() }
}

async fn set_room_status(room: &Room, status: &'static str, db: &mut PgConnection) -> Result<(), Stop> {
    let mut update = Update::new("oe_accommodation_room");
    update.set("status", &room.status, status.to_owned());
    update.run(&room.id.0, db).await?;
    Ok(())
}

pub(crate) async fn create_stay(ctx: Ctx, user: Principal, new: NewStay, mut change: Change) -> Result<Written, Stop> {
    // The lock on the room keeps two requests from taking the same days.
    let (room, around) = room(&ctx, &user, ctx.id("room_id")?, change.db()).await?;
    if matches!(room.status.as_str(), "maintenance" | "blocked") {
        return Err(conflict(format!("Room is {} and cannot accept bookings", room.status)));
    }
    no_overlap(&room.id.0, new.check_in, new.check_out, None, change.db()).await?;
    if let Some(member) = &new.member {
        let here: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_teams_roster_member WHERE id = $1 AND project_id = $2)",
        )
        .bind(member)
        .bind(&around.project_id.0)
        .fetch_one(change.db())
        .await?;
        if !here {
            return Err(missing("Roster member not found"));
        }
    }
    let subject = seen_stay("", new.check_in, new.check_out);
    let warnings = RULES.gate_quality(&ctx, ("booking_create", "booking"), &subject, None)?;
    let id = new_id();
    let now = change.now().await?;
    let arrives = new.status == "checked_in";
    sqlx::query(
        "INSERT INTO oe_accommodation_booking (id, created_at, updated_at, room_id, occupant_contact_id, \
         occupant_name, roster_member_id, check_in, check_out, status, source, created_by, metadata) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8, $9, $10, $11, \
         $12::text::json)",
    )
    .bind(&id)
    .bind(now)
    .bind(&room.id.0)
    .bind(new.contact)
    .bind(new.name)
    .bind(new.member)
    .bind(new.check_in)
    .bind(new.check_out)
    .bind(new.status)
    .bind(new.source)
    .bind(&user.id)
    .bind(json::dumps(&Value::Object(new.metadata)))
    .execute(change.db())
    .await?;
    if arrives {
        set_room_status(&room, "occupied", change.db()).await?;
    }
    let reply = Reply::json(&stay(&id, warnings, change.db()).await?)?.created();
    Ok(done(change, reply))
}

pub(crate) struct StayFields {
    contact: Sent<String>,
    name: Sent<String>,
    check_in: Sent<Date>,
    check_out: Sent<Date>,
    status: Sent<String>,
    source: Sent<String>,
    metadata: Sent<Record>,
}

impl Input for StayFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let sent = Self {
            contact: fields.get("occupant_contact_id", id)?.sent(),
            name: fields.get("occupant_name", stripped(0, 255))?.sent(),
            check_in: fields.get("check_in", day)?.sent(),
            check_out: fields.get("check_out", day)?.sent(),
            status: fields.get("status", one_of(STAY_STATUSES))?.sent(),
            source: fields.get("source", one_of(SOURCES))?.sent(),
            metadata: fields.get("metadata", record)?.sent(),
        };
        if sent.check_in.flatten().zip(sent.check_out.flatten()).is_some_and(|(start, end)| end <= start) {
            return Err(Stop::Forward("a stay the schema refuses"));
        }
        Ok(sent)
    }
}

/// A stay as it is stored.
#[derive(FromRow)]
struct Held {
    id: Id,
    room_id: Id,
    occupant_contact_id: Option<Id>,
    occupant_name: Option<String>,
    check_in: Date,
    check_out: Option<Date>,
    status: String,
    source: String,
    metadata: Stored<Record>,
}

/// The stay with this id, its room and its house. The stay and the room stay locked.
async fn held(ctx: &Ctx, user: &Principal, id: &str, db: &mut PgConnection) -> Result<(Held, Room, Around), Stop> {
    let held: Option<Held> = sqlx::query_as(
        "SELECT id, room_id, occupant_contact_id, occupant_name, check_in, check_out, status, source, \
                metadata::text AS metadata FROM oe_accommodation_booking WHERE id = $1",
    )
    .bind(id)
    .fetch_optional(&mut *db)
    .await
    .map_err(failed)?;
    let held = held.ok_or_else(|| missing("Booking not found"))?;
    let (room, around) = room(ctx, user, &held.room_id.0, db).await?;
    Ok((held, room, around))
}

pub(crate) async fn update_stay(
    ctx: Ctx,
    user: Principal,
    sent: StayFields,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("booking_id")?;
    // The room is locked before the stay, as when a stay is made.
    let (_, room, _) = held(&ctx, &user, id, change.db()).await?;
    let old: Option<Held> = sqlx::query_as(
        "SELECT id, room_id, occupant_contact_id, occupant_name, check_in, check_out, status, source, \
                metadata::text AS metadata FROM oe_accommodation_booking WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let old = old.ok_or_else(|| missing("Booking not found"))?;
    let status = sent.status.map(some).transpose()?;
    if let Some(status) = &status {
        let allowed = *status == old.status
            || matches!(
                (old.status.as_str(), status.as_str()),
                ("reserved", "checked_in" | "cancelled") | ("checked_in", "checked_out" | "cancelled")
            );
        if !allowed {
            return Err(conflict(format!("Invalid transition: {} → {status}", old.status)));
        }
    }
    let check_in = sent.check_in.map_or(Ok(old.check_in), some)?;
    let check_out = sent.check_out.unwrap_or(old.check_out);
    let moves = sent.check_in.is_some() || sent.check_out.is_some();
    if moves && matches!(status.as_ref().unwrap_or(&old.status).as_str(), "reserved" | "checked_in") {
        no_overlap(&old.room_id.0, check_in, check_out, Some(id), change.db()).await?;
    }

    let before = seen_stay(id, old.check_in, old.check_out);
    let after = seen_stay(id, check_in, check_out);
    let warnings = RULES.gate_quality(&ctx, ("booking_update", "booking"), &after, Some(&before))?;

    let mut update = Update::new("oe_accommodation_booking");
    if let Some(contact) = sent.contact {
        update.set("occupant_contact_id", &text_of(old.occupant_contact_id.as_ref()), contact);
    }
    if let Some(name) = sent.name {
        update.set("occupant_name", &old.occupant_name, name);
    }
    update.set("check_in", &old.check_in, check_in);
    update.set("check_out", &old.check_out, check_out);
    if let Some(status) = &status {
        update.set("status", &old.status, status.clone());
    }
    if let Some(source) = sent.source {
        update.set("source", &old.source, some(source)?);
    }
    merge(&mut update, &old.metadata.0, sent.metadata);
    update.run(id, change.db()).await?;

    match (status.as_deref(), room.status.as_str()) {
        (Some("checked_in"), "maintenance" | "blocked") => {}
        (Some("checked_in"), _) => set_room_status(&room, "occupied", change.db()).await?,
        (Some("checked_out" | "cancelled"), "occupied") => set_room_status(&room, "available", change.db()).await?,
        _ => {}
    }
    let reply = Reply::json(&stay(id, warnings, change.db()).await?)?;
    Ok(done(change, reply))
}

// Charges

/// The currency of the charge, else of the room, else of the project.
async fn currency_of(
    explicit: Option<&str>,
    room: &Room,
    around: &Around,
    db: &mut PgConnection,
) -> Result<String, Stop> {
    for code in [explicit.unwrap_or_default(), room.base_rate_currency.as_str()].map(py_strip) {
        if !code.is_empty() {
            return Ok(code.to_owned());
        }
    }
    currency_of_project(&around.project_id.0, db).await
}

fn ordered(start: Option<Date>, end: Option<Date>) -> Result<(), Stop> {
    if start.zip(end).is_some_and(|(start, end)| end < start) {
        return Err(Stop::Forward("a period the schema refuses"));
    }
    Ok(())
}

pub(crate) struct NewCharge {
    kind: String,
    description: Option<String>,
    amount: Num,
    currency: String,
    start: Option<Date>,
    end: Option<Date>,
    status: String,
    metadata: Record,
}

impl Input for NewCharge {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let new = Self {
            kind: fields.get("kind", one_of(CHARGE_KINDS))?.or("extra".to_owned())?,
            description: fields.get("description", long)?.optional(),
            amount: fields.get("amount", price)?.required()?,
            currency: fields.get("currency", currency)?.or(String::new())?,
            start: fields.get("period_start", day)?.optional(),
            end: fields.get("period_end", day)?.optional(),
            status: fields.get("status", one_of(CHARGE_STATUSES))?.or("pending".to_owned())?,
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        };
        ordered(new.start, new.end)?;
        Ok(new)
    }
}

async fn charge(id: &str, warnings: Vec<Finding>, db: &mut PgConnection) -> Result<Charge, Stop> {
    let mut charge: Charge =
        sqlx::query_as(charges!("WHERE t.id = $1")).bind(id).fetch_one(db).await.map_err(failed)?;
    charge.validation_warnings = warnings;
    Ok(charge)
}

pub(crate) async fn create_charge(
    ctx: Ctx,
    user: Principal,
    new: NewCharge,
    mut change: Change,
) -> Result<Written, Stop> {
    let (stay, room, around) = held(&ctx, &user, ctx.id("booking_id")?, change.db()).await?;
    let currency = currency_of(Some(&new.currency), &room, &around, change.db()).await?;
    let seen = rules::Charge {
        id: String::new(),
        amount: new.amount,
        currency: currency.clone(),
        start: new.start,
        end: new.end,
        stay_start: stay.check_in,
        stay_end: stay.check_out,
    };
    let subject = Subject { charge: Some(seen), ..Subject::default() };
    let warnings = RULES.gate_quality(&ctx, ("charge_create", "charge"), &subject, None)?;
    let id = new_id();
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_accommodation_charge (id, created_at, updated_at, booking_id, kind, description, amount, \
         currency, period_start, period_end, status, metadata) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6::text::numeric, $7, $8, $9, $10, \
         $11::text::json)",
    )
    .bind(&id)
    .bind(now)
    .bind(&stay.id.0)
    .bind(new.kind)
    .bind(new.description)
    .bind(new.amount.to_string())
    .bind(currency)
    .bind(new.start)
    .bind(new.end)
    .bind(new.status)
    .bind(json::dumps(&Value::Object(new.metadata)))
    .execute(change.db())
    .await?;
    let reply = Reply::json(&charge(&id, warnings, change.db()).await?)?.created();
    Ok(done(change, reply))
}

pub(crate) struct ChargeFields {
    kind: Sent<String>,
    description: Sent<String>,
    amount: Sent<Num>,
    currency: Sent<String>,
    start: Sent<Date>,
    end: Sent<Date>,
    status: Sent<String>,
    metadata: Sent<Record>,
}

impl Input for ChargeFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let sent = Self {
            kind: fields.get("kind", one_of(CHARGE_KINDS))?.sent(),
            description: fields.get("description", long)?.sent(),
            amount: fields.get("amount", price)?.sent(),
            currency: fields.get("currency", currency)?.sent(),
            start: fields.get("period_start", day)?.sent(),
            end: fields.get("period_end", day)?.sent(),
            status: fields.get("status", one_of(CHARGE_STATUSES))?.sent(),
            metadata: fields.get("metadata", record)?.sent(),
        };
        ordered(sent.start.flatten(), sent.end.flatten())?;
        Ok(sent)
    }
}

/// A charge as it is stored.
#[derive(FromRow)]
struct Billed {
    booking_id: Id,
    kind: String,
    description: Option<String>,
    amount: Money,
    currency: String,
    period_start: Option<Date>,
    period_end: Option<Date>,
    status: String,
    metadata: Stored<Record>,
}

pub(crate) async fn update_charge(
    ctx: Ctx,
    user: Principal,
    sent: ChargeFields,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("charge_id")?;
    let old: Option<Billed> = sqlx::query_as(
        "SELECT booking_id, kind, description, amount, currency, period_start, period_end, status, \
                metadata::text AS metadata FROM oe_accommodation_charge WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let old = old.ok_or_else(|| missing("Charge not found"))?;
    let (stay, room, around) = held(&ctx, &user, &old.booking_id.0, change.db()).await?;
    if matches!(old.status.as_str(), "paid" | "waived") {
        return Err(conflict(format!("Charge is {} and can no longer be modified", old.status)));
    }
    let status = sent.status.map(some).transpose()?;
    if let Some(status) = &status {
        let allowed = *status == old.status
            || matches!(
                (old.status.as_str(), status.as_str()),
                ("pending", "invoiced" | "paid" | "waived") | ("invoiced", "paid" | "waived")
            );
        if !allowed {
            return Err(conflict(format!("Invalid charge transition: {} -> {status}", old.status)));
        }
    }
    let currency = match sent.currency {
        Some(explicit) => currency_of(explicit.as_deref(), &room, &around, change.db()).await?,
        None => old.currency.clone(),
    };
    let was = number(old.amount)?;
    let amount = sent.amount.map_or(Ok(was), some)?;
    let start = sent.start.unwrap_or(old.period_start);
    let end = sent.end.unwrap_or(old.period_end);

    let seen = |amount: Num, currency: String, start: Option<Date>, end: Option<Date>| Subject {
        charge: Some(rules::Charge {
            id: id.to_owned(),
            amount,
            currency,
            start,
            end,
            stay_start: stay.check_in,
            stay_end: stay.check_out,
        }),
        ..Subject::default()
    };
    let before = seen(was, old.currency.clone(), old.period_start, old.period_end);
    let after = seen(amount, currency.clone(), start, end);
    let warnings = RULES.gate_quality(&ctx, ("charge_update", "charge"), &after, Some(&before))?;

    let mut update = Update::new("oe_accommodation_charge");
    if let Some(kind) = sent.kind {
        update.set("kind", &old.kind, some(kind)?);
    }
    if let Some(description) = sent.description {
        update.set("description", &old.description, description);
    }
    set_number(&mut update, "amount", Some(old.amount), Some(amount))?;
    update.set("currency", &old.currency, currency);
    update.set("period_start", &old.period_start, start);
    update.set("period_end", &old.period_end, end);
    if let Some(status) = status {
        update.set("status", &old.status, status);
    }
    merge(&mut update, &old.metadata.0, sent.metadata);
    update.run(id, change.db()).await?;
    let reply = Reply::json(&charge(id, warnings, change.db()).await?)?;
    Ok(done(change, reply))
}

// Rooms from the plots of a development

#[derive(FromRow)]
struct Plot {
    plot_number: String,
    currency: String,
    metadata: Stored<Value>,
}

#[derive(Serialize)]
struct Filled<'a> {
    accommodation_id: &'a str,
    block_id: &'a str,
    rooms_created: usize,
    rooms_skipped: usize,
    total_rooms: usize,
}

/// One room per plot of a block. What the rules find is only logged by Python, so it is not asked here.
pub(crate) async fn rooms_of_block(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let around = locked(&ctx, &user, &mut change).await?;
    let house = around.id.0.as_str();
    let block = ctx.id("block_id")?;
    let here: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_property_dev_block b JOIN oe_property_dev_phase p ON p.id = b.phase_id \
           JOIN oe_property_dev_development d ON d.id = p.development_id WHERE b.id = $1 AND d.project_id = $2)",
    )
    .bind(block)
    .bind(&around.project_id.0)
    .fetch_one(change.db())
    .await?;
    if !here {
        return Err(missing("PropDev block not found"));
    }
    let plots: Vec<Plot> = sqlx::query_as(
        "SELECT plot_number, currency, metadata::text AS metadata FROM oe_property_dev_plot WHERE block_id = $1",
    )
    .bind(block)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let mut known = labels(house, change.db()).await?;
    let mut rooms = Vec::new();
    for plot in &plots {
        let label = py_strip(&plot.plot_number);
        if label.is_empty() || !known.insert(label.to_owned()) {
            continue;
        }
        let element = plot.metadata.0.get("bim_element_id").and_then(Value::as_str).filter(|id| !id.is_empty());
        rooms.push(NewRoom {
            id: new_id(),
            label: label.to_owned(),
            capacity: 1,
            bim_element_id: element.map(|id| id.chars().take(120).collect()),
            rate: Num::ZERO,
            currency: plot.currency.chars().take(3).collect(),
            status: "available".to_owned(),
            metadata: Record::new(),
        });
    }
    add_rooms(house, &rooms, &mut change).await?;
    let linked: Option<String> =
        sqlx::query_scalar("SELECT property_dev_block_id FROM oe_accommodation_accommodation WHERE id = $1")
            .bind(house)
            .fetch_one(change.db())
            .await?;
    let mut update = Update::new("oe_accommodation_accommodation");
    update.set("property_dev_block_id", &linked, Some(block.to_owned()));
    update.run(house, change.db()).await?;
    let reply = Reply::json(&Filled {
        accommodation_id: house,
        block_id: block,
        rooms_created: rooms.len(),
        rooms_skipped: plots.len() - rooms.len(),
        total_rooms: known.len(),
    })?;
    Ok(done(change, reply))
}
