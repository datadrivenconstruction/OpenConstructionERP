//! Changes of columns, crews, cards, booked moves and view settings. Python keeps no history of
//! these and publishes no event.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written,
    body::{day, flag, id, list, record, stripped, text, whole},
    json::dumps,
    new_id, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value};

use crate::{Crew, CrewRow, Location, Move, Preferences};

const CARD_KINDS: [&str; 4] = ["crew", "worker", "equipment", "rental"];
const LOCATION_KINDS: [&str; 4] = ["project", "yard", "shop", "rental_return"];
/// The most placements of one day Python reads.
const DAY: usize = 5000;

pub fn declare(module: Module) -> Module {
    let manage = Access::Permission("dispatch.manage");
    // Creating a column names its project in the body, when it has one at all.
    let new_column =
        Access::NoProject { permission: Some("dispatch.manage"), reason: "the handler checks the project sent" };
    let update = Access::Permission("dispatch.update");
    let read = Access::Permission("dispatch.read");
    module
        .write_body(
            "create_location",
            Method::POST,
            "/api/v1/dispatch/locations",
            new_column,
            State::On,
            create_location,
        )
        .write_body(
            "update_location",
            Method::PATCH,
            "/api/v1/dispatch/locations/{location_id}",
            Access::NoProject {
                permission: Some("dispatch.manage"),
                reason: "the handler checks the project of the board column",
            },
            State::On,
            update_location,
        )
        .write_body("create_crew", Method::POST, "/api/v1/dispatch/crews", manage, State::On, create_crew)
        .write_body(
            "update_crew",
            Method::PATCH,
            "/api/v1/dispatch/crews/{crew_id}",
            Access::NoProject { permission: Some("dispatch.manage"), reason: "a crew belongs to no project" },
            State::On,
            update_crew,
        )
        .write_body("place_cards", Method::POST, "/api/v1/dispatch/placements", update, State::On, place_cards)
        .write_body("move_cards", Method::POST, "/api/v1/dispatch/placements/move", update, State::On, move_cards)
        .write_body(
            "update_placement",
            Method::PATCH,
            "/api/v1/dispatch/placements/{placement_id}",
            Access::NoProject {
                permission: Some("dispatch.update"),
                reason: "the handler checks the project of the board column",
            },
            State::On,
            update_placement,
        )
        .write_body("remove_cards", Method::POST, "/api/v1/dispatch/placements/remove", update, State::On, remove_cards)
        .write_body("copy_day", Method::POST, "/api/v1/dispatch/copy-day", update, State::On, copy_day)
        .write_body("schedule_move", Method::POST, "/api/v1/dispatch/moves", update, State::On, schedule_move)
        .write(
            "cancel_move",
            Method::POST,
            "/api/v1/dispatch/moves/{move_id}/cancel",
            Access::NoProject {
                permission: Some("dispatch.update"),
                reason: "the handler checks the project of the board column",
            },
            State::On,
            cancel_move,
        )
        .write_body("set_preferences", Method::PUT, "/api/v1/dispatch/preferences", read, State::On, set_preferences)
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("Python writes no history for the board");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

fn refused(status: StatusCode, detail: &str) -> Stop {
    Refusal::new(status, detail).into()
}

fn gone(what: &str) -> Stop {
    refused(StatusCode::NOT_FOUND, what)
}

fn date(value: &Value) -> Option<String> {
    day(value)?;
    value.as_str().map(str::to_owned)
}

/// A string of one of these, as `str_strip_whitespace` and a pattern read it.
fn of_these<'a>(allowed: &'a [&'a str]) -> impl Fn(&Value) -> Option<String> + 'a {
    move |value| stripped(0, 100)(value).filter(|text| allowed.contains(&text.as_str()))
}

/// `^([01]\d|2[0-3]):[0-5]\d$`
fn clock(value: &Value) -> Option<String> {
    let text = stripped(5, 5)(value)?;
    let fits = match text.as_bytes() {
        [tens, ones, b':', minutes, last] => {
            let hour =
                matches!(tens, b'0' | b'1') && ones.is_ascii_digit() || *tens == b'2' && matches!(ones, b'0'..=b'3');
            hour && matches!(minutes, b'0'..=b'5') && last.is_ascii_digit()
        }
        _ => false,
    };
    fits.then_some(text)
}

struct Column {
    project: Option<String>,
    active: bool,
}

/// The column, locked: what is put on it at once waits for its turn.
async fn column(change: &mut Change, row: &str) -> Result<Option<Column>, Stop> {
    let found: Option<(Option<String>, bool)> =
        sqlx::query_as("SELECT project_id, is_active FROM oe_dispatch_location WHERE id = $1 FOR UPDATE")
            .bind(row)
            .fetch_optional(change.db())
            .await?;
    Ok(found.map(|(project, active)| Column { project, active }))
}

async fn open(ctx: &Ctx, user: &Principal, project: Option<&str>) -> Result<(), Stop> {
    if let Some(project) = project {
        projects::check(&ctx.pool, project, user, Rule::Shared).await?;
    }
    Ok(())
}

/// `_guard_placements`: the projects of the columns these cards stand on.
async fn open_cards(ctx: &Ctx, user: &Principal, change: &mut Change, cards: &[String]) -> Result<(), Stop> {
    let bound: Vec<String> = sqlx::query_scalar(
        "SELECT DISTINCT l.project_id FROM oe_dispatch_placement p JOIN oe_dispatch_location l ON l.id = p.location_id \
         WHERE p.id = ANY($1) AND l.project_id IS NOT NULL",
    )
    .bind(cards)
    .fetch_all(change.db())
    .await?;
    for project in bound {
        open(ctx, user, Some(&project)).await?;
    }
    Ok(())
}

// ── Columns ──

pub struct NewColumn {
    name: String,
    kind: String,
    project: Option<String>,
    order: i64,
}

impl Input for NewColumn {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            kind: fields.get("kind", of_these(&LOCATION_KINDS))?.or("project".to_owned())?,
            project: fields.get("project_id", id)?.optional(),
            order: fields.get("sort_order", whole(0, 100_000))?.or(0)?,
        })
    }
}

async fn create_location(ctx: Ctx, user: Principal, new: NewColumn, mut change: Change) -> Result<Written, Stop> {
    open(&ctx, &user, new.project.as_deref()).await?;
    if new.kind == "project" && new.project.is_none() {
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "A project column needs a project"));
    }
    let row: Location = sqlx::query_as(
        "INSERT INTO oe_dispatch_location (id, created_at, updated_at, name, kind, project_id, sort_order, is_active) \
         SELECT $1, t, t, $2, $3, $4, $5::int, true FROM clock_timestamp() t \
         RETURNING id, name, kind, project_id, sort_order, is_active",
    )
    .bind(new_id())
    .bind(&new.name)
    .bind(&new.kind)
    .bind(&new.project)
    .bind(new.order)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    done(change, reply)
}

pub struct ColumnChange {
    name: Option<String>,
    order: Option<i64>,
    active: Option<bool>,
}

impl Input for ColumnChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Every editable column is NOT NULL, so Python skips a null.
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.optional(),
            order: fields.get("sort_order", whole(0, 100_000))?.optional(),
            active: fields.get("is_active", flag)?.optional(),
        })
    }
}

async fn update_location(ctx: Ctx, user: Principal, new: ColumnChange, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("location_id")?.to_owned();
    let mut location: Location = sqlx::query_as(
        "SELECT id, name, kind, project_id, sort_order, is_active FROM oe_dispatch_location WHERE id = $1 FOR UPDATE",
    )
    .bind(&row)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?
    .ok_or_else(|| gone("Location not found"))?;
    open(&ctx, &user, location.project_id.as_ref().map(|project| project.0.as_str())).await?;
    let mut update = Update::new("oe_dispatch_location");
    if let Some(name) = new.name {
        update.set("name", &location.name, name.clone());
        location.name = name;
    }
    if let Some(order) = new.order {
        let order = i32::try_from(order).map_err(|_| Stop::Forward("a large place"))?;
        update.set("sort_order", &location.sort_order, order);
        location.sort_order = order;
    }
    if let Some(active) = new.active {
        update.set("is_active", &location.is_active, active);
        location.is_active = active;
    }
    update.run(&row, change.db()).await?;
    let reply = Reply::json(&location)?;
    done(change, reply)
}

// ── Crews ──

pub struct NewCrew {
    name: String,
    foreman_resource: Option<String>,
    foreman_user: Option<String>,
    members: Vec<String>,
    min_size: i64,
    trade: String,
    labor_crew: Option<String>,
}

impl Input for NewCrew {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            foreman_resource: fields.get("foreman_resource_id", id)?.optional(),
            foreman_user: fields.get("foreman_user_id", id)?.optional(),
            members: fields.get("member_ids", list(0, 200, id))?.or(Vec::new())?,
            min_size: fields.get("min_size", whole(0, 200))?.or(0)?,
            trade: fields.get("trade", stripped(0, 120))?.or(String::new())?,
            labor_crew: fields.get("labor_crew_id", id)?.optional(),
        })
    }
}

/// The columns of [`CrewRow`].
macro_rules! crew {
    () => {
        "id, name, foreman_resource_id, foreman_user_id, member_ids::text AS member_ids, min_size, trade, \
         labor_crew_id, is_active"
    };
}

fn crew(row: CrewRow) -> Crew {
    Crew {
        id: row.id,
        name: row.name,
        foreman_resource_id: row.foreman_resource_id,
        foreman_user_id: row.foreman_user_id,
        member_ids: row.member_ids.0,
        min_size: row.min_size,
        trade: row.trade,
        labor_crew_id: row.labor_crew_id,
        is_active: row.is_active,
    }
}

async fn create_crew(_: Ctx, _: Principal, new: NewCrew, mut change: Change) -> Result<Written, Stop> {
    let row: CrewRow = sqlx::query_as(concat!(
        "INSERT INTO oe_dispatch_crew (id, created_at, updated_at, name, foreman_resource_id, foreman_user_id, ",
        "member_ids, min_size, trade, labor_crew_id, is_active) ",
        "SELECT $1, t, t, $2, $3, $4, $5::text::json, $6::int, $7, $8, true FROM clock_timestamp() t RETURNING ",
        crew!()
    ))
    .bind(new_id())
    .bind(&new.name)
    .bind(&new.foreman_resource)
    .bind(&new.foreman_user)
    .bind(dumps(&Value::from(new.members)))
    .bind(new.min_size)
    .bind(&new.trade)
    .bind(&new.labor_crew)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&crew(row))?.created();
    done(change, reply)
}

pub struct CrewChange {
    name: Option<String>,
    foreman_resource: Option<Option<String>>,
    foreman_user: Option<Option<String>>,
    members: Option<Vec<String>>,
    min_size: Option<i64>,
    trade: Option<String>,
    active: Option<bool>,
}

impl Input for CrewChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Only the two foremen take a null. Python skips it for every other column.
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.optional(),
            foreman_resource: fields.get("foreman_resource_id", id)?.sent(),
            foreman_user: fields.get("foreman_user_id", id)?.sent(),
            members: fields.get("member_ids", list(0, 200, id))?.optional(),
            min_size: fields.get("min_size", whole(0, 200))?.optional(),
            trade: fields.get("trade", stripped(0, 120))?.optional(),
            active: fields.get("is_active", flag)?.optional(),
        })
    }
}

async fn update_crew(ctx: Ctx, _: Principal, new: CrewChange, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("crew_id")?.to_owned();
    let found: CrewRow = sqlx::query_as(concat!("SELECT ", crew!(), " FROM oe_dispatch_crew WHERE id = $1 FOR UPDATE"))
        .bind(&row)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(|| gone("Crew not found"))?;
    let mut found = crew(found);
    let mut update = Update::new("oe_dispatch_crew");
    if let Some(name) = new.name {
        update.set("name", &found.name, name.clone());
        found.name = name;
    }
    if let Some(foreman) = new.foreman_resource {
        update.set("foreman_resource_id", &found.foreman_resource_id, foreman.clone());
        found.foreman_resource_id = foreman;
    }
    if let Some(foreman) = new.foreman_user {
        if found.foreman_user_id.as_ref().map(|user| &user.0) != foreman.as_ref() {
            update.put("foreman_user_id", foreman.clone(), "");
        }
        found.foreman_user_id = foreman.map(Id);
    }
    if let Some(members) = new.members {
        if found.member_ids != members {
            update.put("member_ids", dumps(&Value::from(members.clone())), "::text::json");
        }
        found.member_ids = members;
    }
    if let Some(size) = new.min_size {
        let size = i32::try_from(size).map_err(|_| Stop::Forward("a large crew"))?;
        update.set("min_size", &found.min_size, size);
        found.min_size = size;
    }
    if let Some(trade) = new.trade {
        update.set("trade", &found.trade, trade.clone());
        found.trade = trade;
    }
    if let Some(active) = new.active {
        update.set("is_active", &found.is_active, active);
        found.is_active = active;
    }
    update.run(&row, change.db()).await?;
    let reply = Reply::json(&found)?;
    done(change, reply)
}

// ── Cards on the board ──

pub struct Placement {
    day: String,
    location: String,
    cards: Vec<(String, String)>,
    start: String,
    notes: String,
    operator: Option<String>,
}

/// `CardRef`, which does not strip.
fn card(value: &Value) -> Option<(String, String)> {
    let fields = value.as_object()?;
    let kind = fields.get("card_kind")?.as_str().filter(|kind| CARD_KINDS.contains(kind))?;
    Some((kind.to_owned(), text(1, 36)(fields.get("card_ref")?)?))
}

impl Input for Placement {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            day: fields.get("day", date)?.required()?,
            location: fields.get("location_id", id)?.required()?,
            cards: fields.get("cards", list(1, 200, card))?.required()?,
            start: fields.get("start_time", clock)?.or("07:00".to_owned())?,
            notes: fields.get("notes", stripped(0, 2000))?.or(String::new())?,
            operator: fields.get("operator_ref", stripped(0, 36))?.optional(),
        })
    }
}

#[derive(Serialize)]
struct Placed {
    created: usize,
    ids: Vec<String>,
}

async fn place_cards(ctx: Ctx, user: Principal, new: Placement, mut change: Change) -> Result<Written, Stop> {
    let target = column(&mut change, &new.location).await?;
    open(&ctx, &user, target.as_ref().and_then(|column| column.project.as_deref())).await?;
    if !target.is_some_and(|column| column.active) {
        return Err(gone("Location not found"));
    }
    let mut ids = Vec::new();
    for (kind, card) in &new.cards {
        // A card already on the column that day stays as it is.
        let added: Option<String> = sqlx::query_scalar(
            "INSERT INTO oe_dispatch_placement (id, created_at, updated_at, day, card_kind, card_ref, location_id, \
             operator_ref, start_time, notes, source, created_by) \
             SELECT $1, t, t, $2::text::date, $3, $4, $5, $6, $7, $8, 'manual', $9 FROM clock_timestamp() t \
             ON CONFLICT (day, card_kind, card_ref, location_id) DO NOTHING RETURNING id",
        )
        .bind(new_id())
        .bind(&new.day)
        .bind(kind)
        .bind(card)
        .bind(&new.location)
        .bind(&new.operator)
        .bind(&new.start)
        .bind(&new.notes)
        .bind(&user.id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
        ids.extend(added);
    }
    let reply = Reply::json(&Placed { created: ids.len(), ids })?.created();
    done(change, reply)
}

pub struct CardMove {
    cards: Vec<String>,
    to: String,
}

impl Input for CardMove {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            cards: fields.get("placement_ids", list(1, 200, id))?.required()?,
            to: fields.get("to_location_id", id)?.required()?,
        })
    }
}

#[derive(Serialize)]
struct Moved {
    moved: usize,
}

async fn move_cards(ctx: Ctx, user: Principal, new: CardMove, mut change: Change) -> Result<Written, Stop> {
    let target = column(&mut change, &new.to).await?;
    open(&ctx, &user, target.as_ref().and_then(|column| column.project.as_deref())).await?;
    open_cards(&ctx, &user, &mut change, &new.cards).await?;
    if !target.is_some_and(|column| column.active) {
        return Err(gone("Location not found"));
    }
    let cards: Vec<(String, String, String, String, String)> = sqlx::query_as(
        "SELECT id, location_id, day::text, card_kind, card_ref FROM oe_dispatch_placement WHERE id = ANY($1) \
         FOR UPDATE",
    )
    .bind(&new.cards)
    .fetch_all(change.db())
    .await?;
    let mut moved = 0;
    for (row, at, day, kind, card) in cards {
        if at != new.to {
            let there: Option<i32> = sqlx::query_scalar(
                "SELECT 1 FROM oe_dispatch_placement WHERE day = $1::text::date AND location_id = $2 \
                 AND card_kind = $3 AND card_ref = $4",
            )
            .bind(&day)
            .bind(&new.to)
            .bind(&kind)
            .bind(&card)
            .fetch_optional(change.db())
            .await?;
            if there.is_some() {
                sqlx::query("DELETE FROM oe_dispatch_placement WHERE id = $1").bind(&row).execute(change.db()).await?;
                continue;
            }
            let mut update = Update::new("oe_dispatch_placement");
            update.put("location_id", new.to.clone(), "");
            update.run(&row, change.db()).await.map_err(|_| Stop::Forward("a card that could not be moved"))?;
        }
        moved += 1;
    }
    let reply = Reply::json(&Moved { moved })?;
    done(change, reply)
}

pub struct CardChange {
    start: Option<String>,
    notes: Option<String>,
    operator: Option<Option<String>>,
}

impl Input for CardChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // A null keeps what stands there, except for the operator.
        Ok(Self {
            start: fields.get("start_time", clock)?.optional(),
            notes: fields.get("notes", stripped(0, 2000))?.optional(),
            operator: fields.get("operator_ref", stripped(0, 36))?.sent(),
        })
    }
}

#[derive(Serialize, sqlx::FromRow)]
struct Card {
    id: Id,
    start_time: String,
    notes: String,
    operator_ref: Option<String>,
}

async fn update_placement(ctx: Ctx, user: Principal, new: CardChange, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("placement_id")?.to_owned();
    open_cards(&ctx, &user, &mut change, std::slice::from_ref(&row)).await?;
    let mut card: Card = sqlx::query_as(
        "SELECT id, start_time, notes, operator_ref FROM oe_dispatch_placement WHERE id = $1 FOR UPDATE",
    )
    .bind(&row)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?
    .ok_or_else(|| gone("Placement not found"))?;
    let mut update = Update::new("oe_dispatch_placement");
    if let Some(start) = new.start {
        update.set("start_time", &card.start_time, start.clone());
        card.start_time = start;
    }
    if let Some(notes) = new.notes {
        update.set("notes", &card.notes, notes.clone());
        card.notes = notes;
    }
    if let Some(operator) = new.operator {
        update.set("operator_ref", &card.operator_ref, operator.clone());
        card.operator_ref = operator;
    }
    update.run(&row, change.db()).await?;
    let reply = Reply::json(&card)?;
    done(change, reply)
}

pub struct Removal {
    cards: Vec<String>,
}

impl Input for Removal {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { cards: fields.get("placement_ids", list(1, 500, id))?.required()? })
    }
}

#[derive(Serialize)]
struct Removed {
    removed: u64,
}

async fn remove_cards(ctx: Ctx, user: Principal, new: Removal, mut change: Change) -> Result<Written, Stop> {
    open_cards(&ctx, &user, &mut change, &new.cards).await?;
    let removed = sqlx::query("DELETE FROM oe_dispatch_placement WHERE id = ANY($1)")
        .bind(&new.cards)
        .execute(change.db())
        .await?
        .rows_affected();
    let reply = Reply::json(&Removed { removed })?;
    done(change, reply)
}

pub struct DayCopy {
    from: String,
    to: String,
    replace: bool,
}

impl Input for DayCopy {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            from: fields.get("from_day", date)?.required()?,
            to: fields.get("to_day", date)?.required()?,
            replace: fields.get("replace", flag)?.or(false)?,
        })
    }
}

#[derive(Serialize)]
struct Copied {
    copied: u64,
}

/// The cards of one day on columns the caller may see. `$1` and `$2` are the caller, `$3` the day.
async fn visible_on(change: &mut Change, user: &Principal, day: &str) -> Result<Vec<String>, Stop> {
    let all: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_dispatch_placement WHERE day = $1::text::date")
        .bind(day)
        .fetch_one(change.db())
        .await?;
    if usize::try_from(all).map_or(true, |all| all > DAY) {
        return Err(Stop::Forward("a day with more cards than Python reads"));
    }
    Ok(sqlx::query_scalar(concat!(
        "SELECT p.id FROM oe_dispatch_placement p WHERE p.day = $3::text::date AND p.location_id IN (",
        visible!(),
        ") ORDER BY p.day, p.start_time FOR UPDATE OF p"
    ))
    .bind(&user.id)
    .bind(user.is_admin())
    .bind(day)
    .fetch_all(change.db())
    .await?)
}

async fn copy_day(_: Ctx, user: Principal, new: DayCopy, mut change: Change) -> Result<Written, Stop> {
    if new.from == new.to {
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "Pick two different days"));
    }
    let source = visible_on(&mut change, &user, &new.from).await?;
    let target = visible_on(&mut change, &user, &new.to).await?;
    if new.replace {
        sqlx::query("DELETE FROM oe_dispatch_placement WHERE id = ANY($1)").bind(&target).execute(change.db()).await?;
    }
    let mut copied = 0;
    for row in source {
        // What already stands on the other day, and a column that is closed, are left out.
        copied += sqlx::query(
            "INSERT INTO oe_dispatch_placement (id, created_at, updated_at, day, card_kind, card_ref, location_id, \
             operator_ref, start_time, notes, source, created_by) \
             SELECT $1, t, t, $2::text::date, p.card_kind, p.card_ref, p.location_id, p.operator_ref, p.start_time, \
             p.notes, 'copied', $3 FROM clock_timestamp() t, oe_dispatch_placement p \
             JOIN oe_dispatch_location l ON l.id = p.location_id WHERE p.id = $4 AND l.is_active \
             ON CONFLICT (day, card_kind, card_ref, location_id) DO NOTHING",
        )
        .bind(new_id())
        .bind(&new.to)
        .bind(&user.id)
        .bind(&row)
        .execute(change.db())
        .await
        .map_err(failed)?
        .rows_affected();
    }
    let reply = Reply::json(&Copied { copied })?;
    done(change, reply)
}

// ── Booked moves ──

pub struct NewMove {
    kind: String,
    card: String,
    to: String,
    date: String,
    start: String,
    notes: String,
}

impl Input for NewMove {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            kind: fields.get("card_kind", of_these(&CARD_KINDS))?.required()?,
            card: fields.get("card_ref", stripped(1, 36))?.required()?,
            to: fields.get("to_location_id", id)?.required()?,
            date: fields.get("effective_date", date)?.required()?,
            start: fields.get("start_time", clock)?.or("07:00".to_owned())?,
            notes: fields.get("notes", stripped(0, 2000))?.or(String::new())?,
        })
    }
}

/// The columns of [`Move`].
macro_rules! booked {
    () => {
        concat!(
            "id, card_kind, card_ref, to_location_id, effective_date::text AS effective_date, start_time, notes, \
             status, ",
            oe_core::moment!("applied_at"),
            " AS applied_at"
        )
    };
}

async fn schedule_move(ctx: Ctx, user: Principal, new: NewMove, mut change: Change) -> Result<Written, Stop> {
    let target = column(&mut change, &new.to).await?;
    open(&ctx, &user, target.as_ref().and_then(|column| column.project.as_deref())).await?;
    // Booking takes the card off where it stands that day, so those columns count too.
    let leaves: Vec<String> = sqlx::query_scalar(
        "SELECT DISTINCT l.project_id FROM oe_dispatch_placement p JOIN oe_dispatch_location l ON l.id = p.location_id \
         WHERE p.day = $1::text::date AND p.card_kind = $2 AND p.card_ref = $3 AND l.project_id IS NOT NULL",
    )
    .bind(&new.date)
    .bind(&new.kind)
    .bind(&new.card)
    .fetch_all(change.db())
    .await?;
    for project in leaves {
        open(&ctx, &user, Some(&project)).await?;
    }
    if !target.is_some_and(|column| column.active) {
        return Err(gone("Location not found"));
    }
    let past: bool = sqlx::query_scalar("SELECT $1::text::date < (clock_timestamp() AT TIME ZONE 'UTC')::date")
        .bind(&new.date)
        .fetch_one(change.db())
        .await?;
    if past {
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "A move can only be booked for today or later"));
    }
    let row: Move = sqlx::query_as(concat!(
        "INSERT INTO oe_dispatch_scheduled_move (id, created_at, updated_at, card_kind, card_ref, to_location_id, ",
        "effective_date, start_time, notes, status, created_by) ",
        "SELECT $1, t, t, $2, $3, $4, $5::text::date, $6, $7, 'pending', $8 FROM clock_timestamp() t RETURNING ",
        booked!()
    ))
    .bind(new_id())
    .bind(&new.kind)
    .bind(&new.card)
    .bind(&new.to)
    .bind(&new.date)
    .bind(&new.start)
    .bind(&new.notes)
    .bind(&user.id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    done(change, reply)
}

async fn cancel_move(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("move_id")?.to_owned();
    let mut booked: Move =
        sqlx::query_as(concat!("SELECT ", booked!(), " FROM oe_dispatch_scheduled_move WHERE id = $1 FOR UPDATE"))
            .bind(&row)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?
            .ok_or_else(|| gone("Move not found"))?;
    let target = column(&mut change, &booked.to_location_id.0).await?;
    open(&ctx, &user, target.and_then(|column| column.project).as_deref()).await?;
    if booked.status != "pending" {
        return Err(refused(StatusCode::CONFLICT, "Only a pending move can be cancelled"));
    }
    booked.status = "cancelled".to_owned();
    let mut update = Update::new("oe_dispatch_scheduled_move");
    update.put("status", booked.status.clone(), "");
    update.run(&row, change.db()).await?;
    let reply = Reply::json(&booked)?;
    done(change, reply)
}

// ── View settings ──

pub struct View {
    density: String,
    settings: Record,
}

impl Input for View {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            density: fields
                .get("card_density", |value| {
                    value.as_str().filter(|text| ["compact", "detailed"].contains(text)).map(str::to_owned)
                })?
                .or("detailed".to_owned())?,
            settings: fields.get("settings", record)?.or(Map::new())?,
        })
    }
}

/// `==` of two loaded JSON values, by which SQLAlchemy decides whether the column changed.
fn equal(left: &Value, right: &Value) -> bool {
    let number = |value: &Value| value.as_f64().or_else(|| value.as_bool().map(|flag| f64::from(u8::from(flag))));
    match (left, right) {
        (Value::Object(left), Value::Object(right)) => {
            left.len() == right.len() && left.iter().all(|(key, value)| right.get(key).is_some_and(|b| equal(value, b)))
        }
        (Value::Array(left), Value::Array(right)) => {
            left.len() == right.len() && left.iter().zip(right).all(|(a, b)| equal(a, b))
        }
        _ => match (number(left), number(right)) {
            (Some(a), Some(b)) => a == b,
            _ => left == right,
        },
    }
}

async fn set_preferences(_: Ctx, user: Principal, new: View, mut change: Change) -> Result<Written, Stop> {
    let stored = dumps(&Value::Object(new.settings.clone()));
    let found: Option<(String, String, Stored<Record>)> = sqlx::query_as(
        "SELECT id, card_density, settings::text FROM oe_dispatch_view_pref WHERE user_id = $1 FOR UPDATE",
    )
    .bind(&user.id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    match found {
        // The user is unique, so of two first saves at once one is left to Python.
        None => {
            sqlx::query(
                "INSERT INTO oe_dispatch_view_pref (id, created_at, updated_at, user_id, card_density, settings) \
                 SELECT $1, t, t, $2, $3, $4::text::json FROM clock_timestamp() t",
            )
            .bind(new_id())
            .bind(&user.id)
            .bind(&new.density)
            .bind(&stored)
            .execute(change.db())
            .await
            .map_err(failed)?;
        }
        Some((row, density, settings)) => {
            let mut update = Update::new("oe_dispatch_view_pref");
            update.set("card_density", &density, new.density.clone());
            if !equal(&Value::Object(settings.0), &Value::Object(new.settings.clone())) {
                update.put("settings", stored, "::text::json");
            }
            update.run(&row, change.db()).await?;
        }
    }
    let reply = Reply::json(&Preferences { card_density: new.density, settings: new.settings })?;
    done(change, reply)
}
