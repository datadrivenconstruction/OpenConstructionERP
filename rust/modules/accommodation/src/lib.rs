//! Workers' housing: the houses, their rooms, the stays in them and what is charged for a stay.

use http::{Method, StatusCode};
use oe_core::{
    Access, Ctx, Finding, Module, Money, Outcome, Principal, Refusal, Reply, State, Stop, ask, moment,
    page::Page,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;
use time::Date;

mod rules;
mod write;

const READ: &str = "accommodation.read";

#[must_use]
pub fn module() -> Module {
    let own = Access::NoProject { permission: Some(READ), reason: "the query keeps to the projects of the user" };
    let record = Access::NoProject { permission: Some(READ), reason: "the handler checks the project of the house" };
    Module::new("accommodation")
        .get("list_accommodations", "/api/v1/accommodation/", own, State::On, houses)
        .get("get_accommodation", "/api/v1/accommodation/{accommodation_id}", record, State::On, house)
        .get(
            "list_bookings_for_accommodation_endpoint",
            "/api/v1/accommodation/{accommodation_id}/bookings",
            record,
            State::On,
            stays_in_house,
        )
        .get("list_rooms", "/api/v1/accommodation/{accommodation_id}/rooms", record, State::On, rooms)
        .get(
            "list_bookings_for_room_endpoint",
            "/api/v1/accommodation/rooms/{room_id}/bookings",
            record,
            State::On,
            stays_in_room,
        )
        .get("get_booking", "/api/v1/accommodation/bookings/{booking_id}", record, State::On, stay)
        .get("list_charges", "/api/v1/accommodation/bookings/{booking_id}/charges", record, State::On, charges)
        .write(
            "delete_accommodation",
            Method::DELETE,
            "/api/v1/accommodation/{accommodation_id}",
            checked("accommodation.delete"),
            State::On,
            write::delete_house,
        )
        .write(
            "delete_charge",
            Method::DELETE,
            "/api/v1/accommodation/charges/{charge_id}",
            checked("accommodation.charge.delete"),
            State::On,
            write::delete_charge,
        )
        .write_body(
            "suggest_from_hr",
            Method::POST,
            "/api/v1/accommodation/bookings/suggest-from-hr",
            checked("accommodation.suggest_from_hr"),
            State::On,
            write::suggest,
        )
        .write_body(
            "create_accommodation",
            Method::POST,
            "/api/v1/accommodation/",
            checked("accommodation.create"),
            State::On,
            gated::create_house,
        )
        .write_body(
            "update_accommodation",
            Method::PATCH,
            "/api/v1/accommodation/{accommodation_id}",
            checked("accommodation.update"),
            State::On,
            gated::update_house,
        )
        .write_body(
            "bulk_create_rooms",
            Method::POST,
            "/api/v1/accommodation/{accommodation_id}/rooms",
            checked("accommodation.room.create"),
            State::On,
            gated::create_rooms,
        )
        .write_body(
            "update_room",
            Method::PATCH,
            "/api/v1/accommodation/rooms/{room_id}",
            checked("accommodation.room.update"),
            State::On,
            gated::update_room,
        )
        .write_body(
            "create_booking",
            Method::POST,
            "/api/v1/accommodation/rooms/{room_id}/bookings",
            checked("accommodation.booking.create"),
            State::On,
            gated::create_stay,
        )
        .write_body(
            "update_booking",
            Method::PATCH,
            "/api/v1/accommodation/bookings/{booking_id}",
            checked("accommodation.booking.update"),
            State::On,
            gated::update_stay,
        )
        .write_body(
            "create_charge",
            Method::POST,
            "/api/v1/accommodation/bookings/{booking_id}/charges",
            checked("accommodation.charge.create"),
            State::On,
            gated::create_charge,
        )
        .write_body(
            "update_charge",
            Method::PATCH,
            "/api/v1/accommodation/charges/{charge_id}",
            checked("accommodation.charge.update"),
            State::On,
            gated::update_charge,
        )
        .write(
            "bootstrap_from_propdev",
            Method::POST,
            "/api/v1/accommodation/{accommodation_id}/bootstrap-from-propdev/{block_id}",
            checked("accommodation.bootstrap_from_propdev"),
            State::On,
            gated::rooms_of_block,
        )
}

const fn checked(permission: &'static str) -> Access {
    Access::NoProject { permission: Some(permission), reason: "the handler checks the project of the house" }
}

#[derive(Serialize, FromRow)]
struct House {
    id: Id,
    project_id: Id,
    name: String,
    kind: String,
    address: Option<String>,
    geo_lat: Option<Money>,
    geo_lon: Option<Money>,
    bim_model_id: Option<Id>,
    property_dev_block_id: Option<Id>,
    capacity_total: i32,
    notes: Option<String>,
    created_by: Option<String>,
    created_at: String,
    updated_at: String,
    metadata_: Stored<Record>,
    /// Filled after a write only, as in the other records.
    #[sqlx(skip)]
    validation_warnings: Vec<Finding>,
}

#[derive(Serialize)]
struct Detail {
    #[serde(flatten)]
    house: House,
    rooms: Vec<Room>,
    active_bookings_count: i64,
}

#[derive(Serialize, FromRow)]
struct Room {
    id: Id,
    accommodation_id: Id,
    label: String,
    capacity: i32,
    bim_element_id: Option<String>,
    base_rate: Money,
    base_rate_currency: String,
    status: String,
    created_at: String,
    updated_at: String,
    metadata_: Stored<Record>,
    #[sqlx(skip)]
    validation_warnings: Vec<Finding>,
}

#[derive(Serialize, FromRow)]
struct Stay {
    id: Id,
    room_id: Id,
    room_label: Option<String>,
    occupant_contact_id: Option<Id>,
    occupant_name: Option<String>,
    roster_member_id: Option<Id>,
    check_in: String,
    check_out: Option<String>,
    status: String,
    source: String,
    created_by: Option<String>,
    created_at: String,
    updated_at: String,
    metadata_: Stored<Record>,
    #[sqlx(skip)]
    validation_warnings: Vec<Finding>,
}

#[derive(Serialize)]
struct Charged {
    #[serde(flatten)]
    stay: Stay,
    charges: Vec<Charge>,
}

#[derive(Serialize, FromRow)]
struct Charge {
    id: Id,
    booking_id: Id,
    kind: String,
    description: Option<String>,
    amount: Money,
    currency: String,
    period_start: Option<String>,
    period_end: Option<String>,
    status: String,
    created_at: String,
    updated_at: String,
    metadata_: Stored<Record>,
    #[sqlx(skip)]
    validation_warnings: Vec<Finding>,
}

/// The columns every record ends with.
macro_rules! stamped {
    () => {
        concat!(
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at, t.metadata::text AS metadata_ "
        )
    };
}

macro_rules! houses {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.project_id, t.name, t.kind, t.address, t.geo_lat, t.geo_lon, t.bim_model_id, \
             t.property_dev_block_id, t.capacity_total, t.notes, t.created_by, ",
            stamped!(),
            "FROM oe_accommodation_accommodation t ",
            $rest
        )
    };
}

macro_rules! stays {
    ($label:literal, $($rest:tt)*) => {
        concat!(
            "SELECT t.id, t.room_id, ",
            $label,
            " AS room_label, t.occupant_contact_id, t.occupant_name, t.roster_member_id, \
             t.check_in::text AS check_in, t.check_out::text AS check_out, t.status, t.source, t.created_by, ",
            stamped!(),
            "FROM oe_accommodation_booking t ",
            $($rest)*
        )
    };
}

macro_rules! rooms {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.accommodation_id, t.label, t.capacity, t.bim_element_id, t.base_rate, \
             t.base_rate_currency, t.status, ",
            stamped!(),
            "FROM oe_accommodation_room t ",
            $rest
        )
    };
}

macro_rules! charges {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.booking_id, t.kind, t.description, t.amount, t.currency, \
             t.period_start::text AS period_start, t.period_end::text AS period_end, t.status, ",
            stamped!(),
            "FROM oe_accommodation_charge t ",
            $rest
        )
    };
}

// Below the macros, which it uses.
mod gated;

/// Only the owner of the project and an administrator read here, so the rule of the other modules
/// does not fit. The words are the same for a project of someone else and for none.
async fn check(ctx: &Ctx, project: &str, user: &Principal) -> Result<(), Stop> {
    let owner: Option<Option<String>> = sqlx::query_scalar("SELECT owner_id FROM oe_projects_project WHERE id = $1")
        .bind(project)
        .fetch_optional(&ctx.pool)
        .await?;
    match owner {
        Some(owner) if user.is_admin() || owner.as_deref() == Some(user.id.as_str()) => Ok(()),
        _ => Err(Refusal::new(StatusCode::NOT_FOUND, "Accommodation not found").into()),
    }
}

/// Ask for the project behind an id with `sql` and check it.
async fn open(ctx: &Ctx, user: &Principal, sql: &'static str, id: &str) -> Result<(), Stop> {
    let project: Option<String> = sqlx::query_scalar(sql).bind(id).fetch_optional(&ctx.pool).await?;
    check(ctx, &project.ok_or(Stop::Forward("no such record, which Python names"))?, user).await
}

const OF_HOUSE: &str = "SELECT project_id FROM oe_accommodation_accommodation WHERE id = $1 AND deleted_at IS NULL";
const OF_HOUSE_LOCKED: &str =
    "SELECT project_id FROM oe_accommodation_accommodation WHERE id = $1 AND deleted_at IS NULL FOR UPDATE";
const OF_ROOM: &str = "\
    SELECT h.project_id FROM oe_accommodation_room r \
      JOIN oe_accommodation_accommodation h ON h.id = r.accommodation_id \
     WHERE r.id = $1 AND h.deleted_at IS NULL";
const OF_STAY: &str = "\
    SELECT h.project_id FROM oe_accommodation_booking b JOIN oe_accommodation_room r ON r.id = b.room_id \
      JOIN oe_accommodation_accommodation h ON h.id = r.accommodation_id \
     WHERE b.id = $1 AND h.deleted_at IS NULL";

fn page(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    let limit = ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50);
    Ok((limit, ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0)))
}

async fn houses(ctx: Ctx, user: Principal) -> Outcome {
    let (limit, offset) = page(&ctx)?;
    let project = ask::id(&ctx, "project_id")?;
    if let Some(project) = project {
        check(&ctx, project, &user).await?;
    }
    let rows: Vec<House> = sqlx::query_as(houses!(
        "WHERE t.deleted_at IS NULL AND CASE WHEN $1::text IS NOT NULL THEN t.project_id = $1 ELSE t.project_id IN \
             (SELECT p.id FROM oe_projects_project p WHERE ($2 OR p.owner_id = $3) AND p.status <> 'archived') END \
         ORDER BY t.created_at DESC LIMIT $4 OFFSET $5"
    ))
    .bind(project)
    .bind(user.is_admin())
    .bind(&user.id)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

async fn rooms_of(ctx: &Ctx, house: &str, status: Option<&str>) -> Result<Vec<Room>, Stop> {
    sqlx::query_as(rooms!("WHERE t.accommodation_id = $1 AND ($2::text IS NULL OR t.status = $2) ORDER BY t.label"))
        .bind(house)
        .bind(status)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)
}

async fn house(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("accommodation_id")?;
    let row: Option<House> = sqlx::query_as(houses!("WHERE t.id = $1 AND t.deleted_at IS NULL"))
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let house = row.ok_or(Stop::Forward("no such house"))?;
    check(&ctx, &house.project_id.0, &user).await?;
    let rooms = rooms_of(&ctx, id, None).await?;
    let active_bookings_count: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_accommodation_booking b JOIN oe_accommodation_room r ON r.id = b.room_id \
          WHERE r.accommodation_id = $1 AND b.status IN ('reserved', 'checked_in')",
    )
    .bind(id)
    .fetch_one(&ctx.pool)
    .await?;
    Reply::json(&Detail { house, rooms, active_bookings_count })
}

async fn rooms(ctx: Ctx, user: Principal) -> Outcome {
    let status = ask::text(&ctx, "status", 0, 10_000)?;
    let id = ctx.id("accommodation_id")?;
    open(&ctx, &user, OF_HOUSE, id).await?;
    Reply::json(&rooms_of(&ctx, id, status).await?)
}

/// What a list of stays is narrowed by.
struct Asked<'a> {
    statuses: Option<Vec<&'a str>>,
    from: Option<Date>,
    to: Option<Date>,
    limit: i64,
    offset: i64,
}

fn read(ctx: &Ctx) -> Result<Asked<'_>, Stop> {
    let statuses = ctx.queries("status");
    if statuses.iter().any(|status| !matches!(*status, "reserved" | "checked_in" | "checked_out" | "cancelled")) {
        return Err(Stop::Forward("a status Python refuses"));
    }
    let (limit, offset) = page(ctx)?;
    Ok(Asked {
        statuses: (!statuses.is_empty()).then_some(statuses),
        from: ask::day(ctx, "from_date")?,
        to: ask::day(ctx, "to_date")?,
        limit,
        offset,
    })
}

/// A stay counts for a window it overlaps; one without an end has no end.
macro_rules! asked {
    ($of:literal, $rest:literal) => {
        concat!(
            "JOIN oe_accommodation_room r ON r.id = t.room_id WHERE ",
            $of,
            " = $1 AND ($2::text[] IS NULL OR t.status = ANY($2)) \
             AND ($3::date IS NULL OR t.check_out IS NULL OR t.check_out > $3) \
             AND ($4::date IS NULL OR t.check_in <= $4) ",
            $rest
        )
    };
}

macro_rules! listed {
    ($of:literal) => {
        (
            stays!("r.label", asked!($of, "ORDER BY t.check_in DESC, t.created_at DESC LIMIT $5 OFFSET $6")),
            concat!("SELECT count(*) FROM oe_accommodation_booking t ", asked!($of, "")),
        )
    };
}

async fn stays(ctx: &Ctx, asked: Asked<'_>, id: &str, sql: (&'static str, &'static str)) -> Outcome {
    let items: Vec<Stay> = sqlx::query_as(sql.0)
        .bind(id)
        .bind(asked.statuses.as_deref())
        .bind(asked.from)
        .bind(asked.to)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let total: i64 = sqlx::query_scalar(sql.1)
        .bind(id)
        .bind(asked.statuses.as_deref())
        .bind(asked.from)
        .bind(asked.to)
        .fetch_one(&ctx.pool)
        .await?;
    Reply::json(&Page { items, total, limit: asked.limit, offset: asked.offset })
}

async fn stays_in_house(ctx: Ctx, user: Principal) -> Outcome {
    let asked = read(&ctx)?;
    let id = ctx.id("accommodation_id")?;
    open(&ctx, &user, OF_HOUSE, id).await?;
    stays(&ctx, asked, id, listed!("r.accommodation_id")).await
}

async fn stays_in_room(ctx: Ctx, user: Principal) -> Outcome {
    let asked = read(&ctx)?;
    let id = ctx.id("room_id")?;
    open(&ctx, &user, OF_ROOM, id).await?;
    stays(&ctx, asked, id, listed!("r.id")).await
}

async fn charges_of(ctx: &Ctx, stay: &str) -> Result<Vec<Charge>, Stop> {
    sqlx::query_as(charges!("WHERE t.booking_id = $1 ORDER BY t.created_at"))
        .bind(stay)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)
}

async fn stay(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("booking_id")?;
    open(&ctx, &user, OF_STAY, id).await?;
    let row: Option<Stay> = sqlx::query_as(stays!("NULL::text", "WHERE t.id = $1"))
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let stay = row.ok_or(Stop::Forward("no such stay"))?;
    Reply::json(&Charged { charges: charges_of(&ctx, id).await?, stay })
}

async fn charges(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("booking_id")?;
    open(&ctx, &user, OF_STAY, id).await?;
    Reply::json(&charges_of(&ctx, id).await?)
}
