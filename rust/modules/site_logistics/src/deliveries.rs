//! Booking, changing, approving and rejecting a delivery.
//!
//! An approved delivery holds its slot. The gate hours, the load of the gate, the hourly limit of the concept
//! and the slots already held are checked in one place, for the write and for the moves an answer offers.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{Moment, amount, id, list, moment as sent_moment, one_of, record, stripped},
    catalogues,
    json::dumps,
    moment, new_id,
    num::Num,
    projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::{FromRow, PgConnection};

use crate::values::bounded;

const STATUSES: [&str; 5] = ["requested", "approved", "rejected", "arrived", "completed"];
const WORDED: Stop = Stop::Forward("Python words this refusal");

fn refused(status: StatusCode, detail: &str) -> Stop {
    Refusal::new(status, detail).into()
}

/// What an approval fails on: the code `can` shows, and the refusal where its text is a plain one.
struct Bad {
    code: &'static str,
    refusal: Option<(StatusCode, &'static str)>,
}

impl Bad {
    const fn coded(code: &'static str) -> Self {
        Self { code, refusal: None }
    }

    const fn plain(code: &'static str, status: StatusCode, detail: &'static str) -> Self {
        Self { code, refusal: Some((status, detail)) }
    }

    fn stop(self) -> Stop {
        self.refusal.map_or(WORDED, |(status, detail)| refused(status, detail))
    }
}

/// What the logistics concept says about deliveries. A project without one has no such rules.
#[derive(Default)]
struct Site {
    zone: Option<String>,
    hours: Option<(String, String)>,
    limit: Option<i32>,
    flows: Vec<String>,
}

#[derive(FromRow)]
struct Concept {
    site_timezone: Option<String>,
    zone: Option<String>,
    delivery_open: Option<String>,
    delivery_close: Option<String>,
    max_deliveries_per_hour: Option<i32>,
    strategy: Stored<Value>,
    #[sqlx(flatten)]
    pin: catalogues::Pin,
}

impl Site {
    async fn of(ctx: &Ctx, db: &mut PgConnection, project: &str) -> Result<Self, Stop> {
        let concept: Option<Concept> = sqlx::query_as(
            "SELECT c.site_timezone, CASE WHEN c.site_timezone <> '' \
                    THEN (SELECT z.name FROM pg_timezone_names z WHERE z.name = c.site_timezone LIMIT 1) END AS zone, \
                    c.delivery_open, c.delivery_close, c.max_deliveries_per_hour, c.strategy::text AS strategy, \
                    c.catalogue_source, c.catalogue_id, c.catalogue_version \
               FROM oe_site_logistics_concept c WHERE c.project_id = $1",
        )
        .bind(project)
        .fetch_optional(db)
        .await
        .map_err(failed)?;
        let Some(concept) = concept else { return Ok(Self::default()) };
        if concept.site_timezone.is_some_and(|name| !name.is_empty()) && concept.zone.is_none() {
            return Err(Stop::Forward("a time zone the database does not know"));
        }
        // An approval reads the catalogue, which has to be there.
        let catalogues::Pin { catalogue_source, catalogue_id, catalogue_version } = concept.pin;
        let version = Some(catalogue_version.into());
        if catalogue_source != "shipped" || catalogues::body(ctx, "site_logistics", &catalogue_id, version)?.is_none() {
            return Err(Stop::Forward("a catalogue that does not come with the code"));
        }
        let hours = concept.delivery_open.zip(concept.delivery_close);
        let flows = concept.strategy.0.as_array().into_iter().flatten();
        Ok(Self {
            zone: concept.zone,
            hours: hours.filter(|(open, close)| !open.is_empty() && !close.is_empty()),
            limit: concept.max_deliveries_per_hour.filter(|limit| *limit != 0),
            flows: flows.filter_map(|flow| flow.get("flow_code")?.as_str().map(str::to_owned)).collect(),
        })
    }

    /// The opening hours that count, in minutes: those of the gate, or of the concept where it is narrower.
    fn open(&self, open: &str, close: &str) -> Result<Option<(i32, i32)>, Stop> {
        let (mut from, mut to) = (minutes(open)?, minutes(close)?);
        if let Some((open, close)) = &self.hours {
            from = from.max(minutes(open)?);
            to = to.min(minutes(close)?);
        }
        Ok((from < to).then_some((from, to)))
    }
}

/// "HH:MM" as both modules store it. Python reads other spellings too, those are left to it.
fn minutes(time: &str) -> Result<i32, Stop> {
    let read = || {
        let (hours, minutes) = time.split_once(':')?;
        let two = |part: &str| (part.len() == 2 && part.bytes().all(|b| b.is_ascii_digit())).then(|| part.parse().ok());
        let (hours, minutes): (i32, i32) = (two(hours)??, two(minutes)??);
        (hours < 24 && minutes < 60).then_some(hours * 60 + minutes)
    };
    read().ok_or(Stop::Forward("a time of day in another spelling"))
}

/// A delivery as it would stand, for the checks.
struct Slot<'a> {
    project: &'a str,
    gate: Option<&'a str>,
    transport: Option<&'a str>,
    weight: Option<String>,
    start: &'a str,
    end: &'a str,
    except: Option<&'a str>,
}

#[derive(FromRow)]
struct Entry {
    project_id: Id,
    open_time: String,
    close_time: String,
    ordered: bool,
    heavy: bool,
    starts: Option<i32>,
    ends: Option<i32>,
    one_day: Option<bool>,
}

/// The gate and its hours, for every delivery that names one. Says whether the load is above its limit.
async fn at_gate(db: &mut PgConnection, site: &Site, slot: &Slot<'_>) -> Result<Result<bool, Bad>, Stop> {
    let Some(gate) = slot.gate else { return Ok(Ok(false)) };
    let entry: Option<Entry> = sqlx::query_as(
        "SELECT g.project_id, g.open_time, g.close_time, \
                $2::text::timestamptz < $3::text::timestamptz AS ordered, \
                coalesce($4::text::numeric > g.max_gross_t, false) AS heavy, \
                (extract(hour FROM w.s) * 60 + extract(minute FROM w.s))::int4 AS starts, \
                (extract(hour FROM w.e) * 60 + extract(minute FROM w.e))::int4 AS ends, \
                w.s::date = w.e::date AS one_day \
           FROM oe_site_logistics_gate g, \
                (SELECT $2::text::timestamptz AT TIME ZONE $5::text AS s, \
                        $3::text::timestamptz AT TIME ZONE $5::text AS e) w \
          WHERE g.id = $1",
    )
    .bind(gate)
    .bind(slot.start)
    .bind(slot.end)
    .bind(&slot.weight)
    .bind(&site.zone)
    .fetch_optional(db)
    .await
    .map_err(failed)?;
    let Some(entry) = entry else {
        return Ok(Err(Bad::plain("delivery_refused", StatusCode::NOT_FOUND, "Gate not found")));
    };
    if entry.project_id.0 != slot.project {
        let detail = "Gate belongs to a different project";
        return Ok(Err(Bad::plain("delivery_refused", StatusCode::BAD_REQUEST, detail)));
    }
    let outside = "outside_gate_hours";
    if !entry.ordered {
        return Ok(Err(Bad::coded(outside)));
    }
    let Some((open, close)) = site.open(&entry.open_time, &entry.close_time)? else { return Ok(Ok(entry.heavy)) };
    // Without a time zone of the site the hours are not compared, which a warning says.
    let (Some(starts), Some(ends), Some(one_day)) = (entry.starts, entry.ends, entry.one_day) else {
        return Ok(Ok(entry.heavy));
    };
    if !one_day {
        let detail = "Delivery window must start and end on the same day as the gate's opening hours";
        return Ok(Err(Bad::plain(outside, StatusCode::BAD_REQUEST, detail)));
    }
    Ok(if starts < open || ends > close { Err(Bad::coded(outside)) } else { Ok(entry.heavy) })
}

/// Everything an approved delivery has to satisfy.
async fn approvable(db: &mut PgConnection, site: &Site, slot: &Slot<'_>) -> Result<Option<Bad>, Stop> {
    let heavy = match at_gate(db, site, slot).await? {
        Ok(heavy) => heavy,
        Err(bad) => return Ok(Some(bad)),
    };
    if heavy {
        let permit: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_site_logistics_transport_permit p \
              WHERE p.project_id = $1 AND p.state = 'granted' AND (p.transport_id = $2 OR p.id IN \
                    (SELECT l.permit_id FROM oe_site_logistics_permit_transport l \
                      WHERE l.project_id = $1 AND l.transport_id = $2)))",
        )
        .bind(slot.project)
        .bind(slot.transport)
        .fetch_one(&mut *db)
        .await?;
        if permit {
            return Err(Stop::Forward("a granted permit may lift the limit of the gate"));
        }
        return Ok(Some(Bad::coded("gate_load_exceeded")));
    }
    if let Some(limit) = site.limit {
        let Some(zone) = &site.zone else {
            let code = "site_timezone_missing";
            return Ok(Some(Bad::plain(code, StatusCode::BAD_REQUEST, code)));
        };
        let others: i64 = sqlx::query_scalar(
            "SELECT count(*) FROM oe_site_logistics_delivery d \
              WHERE d.project_id = $1 AND d.status = 'approved' AND ($2::text IS NULL OR d.id <> $2) \
                AND date_trunc('hour', d.window_start AT TIME ZONE $4) \
                  = date_trunc('hour', $3::text::timestamptz AT TIME ZONE $4)",
        )
        .bind(slot.project)
        .bind(slot.except)
        .bind(slot.start)
        .bind(zone)
        .fetch_one(&mut *db)
        .await?;
        if others + 1 > i64::from(limit) {
            return Ok(Some(Bad::coded("delivery_rate_exceeded")));
        }
    }
    // Two windows that only touch do not overlap. Without a gate there is no slot to hold.
    let taken: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_site_logistics_delivery d \
          WHERE d.gate_id = $1 AND d.status = 'approved' AND ($2::text IS NULL OR d.id <> $2) \
            AND d.window_start < $4::text::timestamptz AND d.window_end > $3::text::timestamptz)",
    )
    .bind(slot.gate)
    .bind(slot.except)
    .bind(slot.start)
    .bind(slot.end)
    .fetch_one(db)
    .await?;
    Ok(taken.then_some(Bad::coded("slot_taken")))
}

/// Queue the approvals of a project: the row the hourly limit hangs on, then the one of the slots.
async fn lock(db: &mut PgConnection, project: &str, gate: Option<&str>) -> Result<(), Stop> {
    sqlx::query("SELECT id FROM oe_site_logistics_concept WHERE project_id = $1 FOR NO KEY UPDATE")
        .bind(project)
        .execute(&mut *db)
        .await?;
    sqlx::query("SELECT id FROM oe_site_logistics_gate WHERE id = $1 FOR NO KEY UPDATE").bind(gate).execute(db).await?;
    Ok(())
}

#[derive(Serialize, FromRow)]
struct Line {
    id: Id,
    delivery_id: Id,
    boq_position_id: Option<Id>,
    position_ordinal: Option<String>,
    description: String,
    quantity: String,
    unit: String,
    note: Option<String>,
    sort_order: i32,
}

#[derive(Serialize, FromRow)]
struct Delivery {
    #[sqlx(skip)]
    can: Value,
    #[sqlx(skip)]
    warnings: Vec<Value>,
    id: Id,
    project_id: Id,
    gate_id: Option<Id>,
    supplier_name: String,
    contact_name: Option<String>,
    contact_phone: Option<String>,
    vehicle_type: Option<String>,
    materials_desc: Option<String>,
    window_start: String,
    window_end: String,
    status: String,
    po_ref: Option<String>,
    notes: Option<String>,
    transport_id: Option<Id>,
    direction: String,
    gross_weight_t: Option<Num>,
    plant_item_id: Option<Id>,
    takt_location_id: Option<Id>,
    /// Python stores the flow and never answers with it.
    #[sqlx(skip)]
    flow_code: Option<String>,
    created_by: Option<String>,
    #[sqlx(skip)]
    lines: Vec<Line>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! delivery {
    ($rest:literal) => {
        concat!(
            "SELECT d.id, d.project_id, d.gate_id, d.supplier_name, d.contact_name, d.contact_phone, \
             d.vehicle_type, d.materials_desc, d.status, d.po_ref, d.notes, d.transport_id, d.direction, \
             d.gross_weight_t::text AS gross_weight_t, d.plant_item_id, d.takt_location_id, d.created_by, \
             d.metadata::text AS metadata, ",
            moment!("d.window_start"),
            " AS window_start, ",
            moment!("d.window_end"),
            " AS window_end, ",
            moment!("d.created_at"),
            " AS created_at, ",
            moment!("d.updated_at"),
            " AS updated_at FROM oe_site_logistics_delivery d WHERE d.id = $1",
            $rest
        )
    };
}

impl Delivery {
    fn slot(&self) -> Slot<'_> {
        Slot {
            project: &self.project_id.0,
            gate: self.gate_id.as_ref().map(|gate| gate.0.as_str()),
            transport: self.transport_id.as_ref().map(|transport| transport.0.as_str()),
            weight: self.gross_weight_t.map(|weight| weight.to_string()),
            start: &self.window_start,
            end: &self.window_end,
            except: Some(&self.id.0),
        }
    }

    fn on_site(&self) -> bool {
        matches!(self.status.as_str(), "arrived" | "completed")
    }

    fn event(&self, name: &'static str, user: Option<&str>) -> Event {
        Event {
            name,
            source_module: "site_logistics",
            object: format!("delivery:{}", self.id.0),
            data: json!({
                "project_id": self.project_id,
                "delivery_id": self.id,
                "gate_id": self.gate_id,
                "supplier_name": self.supplier_name,
                "window_start": iso(&self.window_start),
                "window_end": iso(&self.window_end),
                "status": self.status,
                "user_id": user,
            }),
        }
    }
}

/// `isoformat()` of a moment in UTC.
fn iso(moment: &str) -> String {
    moment.strip_suffix('Z').map_or_else(|| moment.to_owned(), |clock| format!("{clock}+00:00"))
}

/// The delivery in the path, if the user may open its project. It stays locked until the change is done.
///
/// An approval first queues behind the others, so what it reads here is what they have left.
async fn held(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    approving: impl FnOnce(&str, Option<String>) -> Option<Option<String>>,
) -> Result<Delivery, Stop> {
    let id = ctx.id("delivery_id")?;
    let missing = || refused(StatusCode::NOT_FOUND, "Delivery not found");
    let (project, gate, status): (Id, Option<Id>, String) =
        sqlx::query_as("SELECT project_id, gate_id, status FROM oe_site_logistics_delivery WHERE id = $1")
            .bind(id)
            .fetch_optional(change.db())
            .await?
            .ok_or_else(missing)?;
    projects::check(&ctx.pool, &project.0, user, Rule::Shared).await?;
    if let Some(gate) = approving(&status, gate.map(|gate| gate.0)) {
        lock(change.db(), &project.0, gate.as_deref()).await?;
    }
    sqlx::query_as(delivery!(" FOR UPDATE"))
        .bind(id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(missing)
}

fn flag(permitted: bool, applies: bool, reason: Option<&str>) -> Value {
    let reason = if permitted { reason } else { Some("permission_denied") };
    json!({"allowed": permitted && applies && reason.is_none(), "applies": applies, "reason": reason})
}

/// The delivery as it is stored now, with what the user may do with it and what was not checked.
async fn shown(ctx: &Ctx, user: &Principal, change: &mut Change, site: &Site, id: &str) -> Result<Delivery, Stop> {
    let mut row: Delivery = sqlx::query_as(delivery!("")).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    row.lines = sqlx::query_as(
        "SELECT id, delivery_id, boq_position_id, position_ordinal, description, quantity::text AS quantity, unit, \
                note, sort_order FROM oe_site_logistics_delivery_line WHERE delivery_id = $1 ORDER BY sort_order",
    )
    .bind(id)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let (write, decide) = (ctx.holds(user, "site_logistics.write")?, ctx.holds(user, "site_logistics.approve")?);
    let on_site = row.on_site().then_some("delivery_already_on_site");
    let settled = Some("invalid_transition");
    let approve = if row.status == "approved" {
        flag(decide, false, settled)
    } else if on_site.is_some() || !decide {
        flag(decide, true, on_site)
    } else {
        flag(decide, true, approvable(change.db(), site, &row.slot()).await?.map(|bad| bad.code))
    };
    let reject = if row.status == "rejected" { flag(decide, false, settled) } else { flag(decide, true, on_site) };
    row.can = json!({
        "edit": flag(write, true, None),
        "delete": flag(write, true, None),
        "approve": approve,
        "reject": reject,
    });
    if site.zone.is_none()
        && let Some(gate) = &row.gate_id
    {
        let times: Option<(String, String, bool)> = sqlx::query_as(
            "SELECT g.open_time, g.close_time, d.window_start < d.window_end \
               FROM oe_site_logistics_gate g, oe_site_logistics_delivery d WHERE g.id = $1 AND d.id = $2",
        )
        .bind(&gate.0)
        .bind(id)
        .fetch_optional(change.db())
        .await?;
        if let Some((open, close, true)) = times
            && site.open(&open, &close)?.is_some()
        {
            row.warnings.push(json!({"code": "gate_hours_unchecked", "severity": "warning", "field": "site_timezone"}));
        }
    }
    Ok(row)
}

fn done(change: Change, reply: Reply, events: Vec<Event>) -> Written {
    let events = if events.is_empty() {
        Events::Silent("nobody is told of a change that decides nothing")
    } else {
        Events::Send(events)
    };
    change.done(reply, History::Silent("deliveries keep no history"), events)
}

pub struct Decision {
    reason: Option<String>,
}

impl Input for Decision {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { reason: fields.get("reason", stripped(0, 500))?.optional() })
    }
}

/// Stores the decision with a note of who made it, when and why.
async fn decide(
    user: &Principal,
    change: &mut Change,
    row: Delivery,
    status: &'static str,
    reason: Option<String>,
) -> Result<(), Stop> {
    let mut metadata = row.metadata.0;
    let at = iso(&change.now().await?);
    metadata.insert("last_decision".to_owned(), json!({"decision": status, "by": user.id, "at": at, "reason": reason}));
    let mut update = Update::new("oe_site_logistics_delivery");
    update.put("status", status, "");
    update.put("metadata", dumps(&Value::Object(metadata)), "::text::json");
    update.run(&row.id.0, change.db()).await?;
    Ok(())
}

pub async fn approve_delivery(
    ctx: Ctx,
    user: Principal,
    decision: Decision,
    mut change: Change,
) -> Result<Written, Stop> {
    let row = held(&ctx, &user, &mut change, |_, gate| Some(gate)).await?;
    let site = Site::of(&ctx, change.db(), &row.project_id.0).await?;
    let id = row.id.0.clone();
    let mut events = Vec::new();
    let decided = row.status != "approved";
    if decided {
        if row.on_site() {
            return Err(WORDED);
        }
        if let Some(bad) = approvable(change.db(), &site, &row.slot()).await? {
            return Err(bad.stop());
        }
        decide(&user, &mut change, row, "approved", decision.reason).await?;
    }
    let row = shown(&ctx, &user, &mut change, &site, &id).await?;
    if decided {
        events.push(row.event("site_logistics.delivery.approved", Some(&user.id)));
    }
    let reply = Reply::json(&row)?;
    Ok(done(change, reply, events))
}

pub async fn reject_delivery(
    ctx: Ctx,
    user: Principal,
    decision: Decision,
    mut change: Change,
) -> Result<Written, Stop> {
    let row = held(&ctx, &user, &mut change, |_, _| None).await?;
    if row.on_site() {
        return Err(WORDED);
    }
    let site = Site::of(&ctx, change.db(), &row.project_id.0).await?;
    let id = row.id.0.clone();
    let mut events = Vec::new();
    let decided = row.status != "rejected";
    if decided {
        decide(&user, &mut change, row, "rejected", decision.reason).await?;
    }
    let row = shown(&ctx, &user, &mut change, &site, &id).await?;
    if decided {
        events.push(row.event("site_logistics.delivery.rejected", Some(&user.id)));
    }
    let reply = Reply::json(&row)?;
    Ok(done(change, reply, events))
}

#[derive(Clone)]
struct Item {
    position: Option<String>,
    ordinal: Option<String>,
    description: String,
    quantity: Num,
    unit: String,
    note: Option<String>,
}

/// `DeliveryLineInput`. The quantity is a text in which Python reads a number above zero.
fn item(value: &Value) -> Option<Item> {
    let fields = Fields::of(value)?;
    let quantity = |value: &Value| {
        value.as_str()?;
        // What the column cannot hold is left to Python.
        let limit = Num::new(10u128.pow(14), 0);
        amount(value)
            .filter(|number| number.is_positive() && number.compare(limit).is_ok_and(std::cmp::Ordering::is_lt))
    };
    let item = Item {
        position: fields.get("boq_position_id", id).ok()?.optional(),
        ordinal: fields.get("position_ordinal", stripped(0, 50)).ok()?.optional(),
        description: fields.get("description", stripped(0, 500)).ok()?.or(String::new()).ok()?,
        quantity: fields.get("quantity", quantity).ok()?.or(Num::new(1, 0)).ok()?,
        unit: fields.get("unit", stripped(0, 20)).ok()?.or(String::new()).ok()?,
        note: fields.get("note", stripped(0, 2000)).ok()?.optional(),
    };
    (item.position.is_some() || !item.description.is_empty()).then_some(item)
}

/// The fields of a booking. The outer `Option` says whether a field was sent, the inner one is its `null`.
pub struct Booking {
    gate_id: Option<Option<String>>,
    supplier_name: Option<Option<String>>,
    contact_name: Option<Option<String>>,
    contact_phone: Option<Option<String>>,
    vehicle_type: Option<Option<String>>,
    materials_desc: Option<Option<String>>,
    window_start: Option<Option<Moment>>,
    window_end: Option<Option<Moment>>,
    status: Option<Option<String>>,
    po_ref: Option<Option<String>>,
    notes: Option<Option<String>>,
    transport_id: Option<Option<String>>,
    direction: Option<Option<String>>,
    gross_weight_t: Option<Option<Num>>,
    plant_item_id: Option<Option<String>>,
    takt_location_id: Option<Option<String>>,
    flow_code: Option<Option<String>>,
    lines: Option<Option<Vec<Item>>>,
    metadata: Option<Option<Record>>,
}

impl Input for Booking {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            gate_id: fields.get("gate_id", id)?.sent(),
            supplier_name: fields.get("supplier_name", stripped(1, 255))?.sent(),
            contact_name: fields.get("contact_name", stripped(0, 255))?.sent(),
            contact_phone: fields.get("contact_phone", stripped(0, 50))?.sent(),
            vehicle_type: fields.get("vehicle_type", stripped(0, 120))?.sent(),
            materials_desc: fields.get("materials_desc", stripped(0, usize::MAX))?.sent(),
            window_start: fields.get("window_start", sent_moment)?.sent(),
            window_end: fields.get("window_end", sent_moment)?.sent(),
            status: fields.get("status", one_of(&STATUSES))?.sent(),
            po_ref: fields.get("po_ref", stripped(0, 120))?.sent(),
            notes: fields.get("notes", stripped(0, usize::MAX))?.sent(),
            transport_id: fields.get("transport_id", id)?.sent(),
            direction: fields.get("direction", one_of(&["inbound", "outbound"]))?.sent(),
            gross_weight_t: fields.get("gross_weight_t", bounded(10, 2))?.sent(),
            plant_item_id: fields.get("plant_item_id", id)?.sent(),
            takt_location_id: fields.get("takt_location_id", id)?.sent(),
            flow_code: fields.get("flow_code", stripped(0, 40))?.sent(),
            lines: fields.get("lines", list(0, 50, item))?.sent(),
            metadata: fields.get("metadata", record)?.sent(),
        })
    }
}

pub struct NewBooking {
    project: String,
    booking: Booking,
}

impl Input for NewBooking {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { project: fields.get("project_id", id)?.required()?, booking: Booking::read(ctx, fields)? })
    }
}

fn local(sent: &Moment) -> bool {
    sent.shown() != sent.stored()
}

/// The instant a window names. One without an offset is the wall clock of the site, or UTC without a time zone.
async fn instant(db: &mut PgConnection, sent: &Moment, zone: Option<&str>) -> Result<String, Stop> {
    let Some(zone) = zone.filter(|_| local(sent)) else { return Ok(sent.stored()) };
    let (at, sure): (String, bool) = sqlx::query_as(concat!(
        "SELECT ",
        moment!("t.at"),
        ", t.at AT TIME ZONE $2 = $1::text::timestamp \
            AND (t.at - interval '1 hour') AT TIME ZONE $2 <> $1::text::timestamp \
            AND (t.at + interval '1 hour') AT TIME ZONE $2 <> $1::text::timestamp \
         FROM (SELECT $1::text::timestamp AT TIME ZONE $2::text AS at) t"
    ))
    .bind(sent.shown())
    .bind(zone)
    .fetch_one(db)
    .await?;
    if sure { Ok(at) } else { Err(Stop::Forward("an hour the clocks go through twice or not at all")) }
}

async fn ordered(db: &mut PgConnection, start: &str, end: &str) -> Result<bool, Stop> {
    Ok(sqlx::query_scalar("SELECT $1::text::timestamptz < $2::text::timestamptz")
        .bind(start)
        .bind(end)
        .fetch_one(db)
        .await?)
}

/// What a booking newly links to has to belong to its project.
async fn linked(
    db: &mut PgConnection,
    site: &Site,
    project: &str,
    sent: &Booking,
    plant: Option<&str>,
) -> Result<(), Stop> {
    if let Some(transport) = sent.transport_id.as_ref().and_then(Option::as_ref) {
        let of: Option<Id> = sqlx::query_scalar("SELECT project_id FROM oe_site_logistics_transport WHERE id = $1")
            .bind(transport)
            .fetch_optional(&mut *db)
            .await?;
        if of.is_none_or(|of| of.0 != project) {
            return Err(refused(StatusCode::NOT_FOUND, "Transport not found"));
        }
    }
    if let Some(location) = sent.takt_location_id.as_ref().and_then(Option::as_ref) {
        let here: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_schedule_advanced_takt_location l \
               JOIN oe_schedule_advanced_takt_schedule k ON k.id = l.takt_schedule_id \
               JOIN oe_schedule_advanced_master_schedule m ON m.id = k.master_schedule_id \
              WHERE l.id = $1 AND m.project_id = $2)",
        )
        .bind(location)
        .bind(project)
        .fetch_one(&mut *db)
        .await?;
        if !here {
            return Err(WORDED);
        }
    }
    if sent.plant_item_id.as_ref().and_then(Option::as_deref).is_some_and(|item| plant != Some(item)) {
        return Err(Stop::Forward("the plant register says in Python whose item it is"));
    }
    if sent.flow_code.as_ref().and_then(Option::as_ref).is_some_and(|flow| !site.flows.contains(flow)) {
        return Err(WORDED);
    }
    Ok(())
}

#[derive(FromRow)]
struct Position {
    id: Id,
    project_id: Id,
    ordinal: Option<String>,
    description: Option<String>,
    unit: Option<String>,
}

/// The lines of a booking. What a line with a bill position says comes from the bill.
async fn add_lines(db: &mut PgConnection, project: &str, delivery: &str, items: Vec<Item>) -> Result<(), Stop> {
    let wanted: Vec<String> = items.iter().filter_map(|item| item.position.clone()).collect();
    let positions: Vec<Position> = if wanted.is_empty() {
        Vec::new()
    } else {
        sqlx::query_as(
            "SELECT p.id, b.project_id, p.ordinal, p.description, p.unit FROM oe_boq_position p \
               JOIN oe_boq_boq b ON b.id = p.boq_id WHERE p.id = ANY($1)",
        )
        .bind(&wanted)
        .fetch_all(&mut *db)
        .await
        .map_err(failed)?
    };
    let find = |id: &str| positions.iter().find(|position| position.id.0 == id);
    if wanted.iter().any(|id| find(id).is_none()) {
        return Err(WORDED);
    }
    if positions.iter().any(|position| position.project_id.0 != project) {
        let detail = "A bill position on this delivery belongs to a different project";
        return Err(refused(StatusCode::BAD_REQUEST, detail));
    }
    for (order, item) in (0i32..).zip(items) {
        let (ordinal, description, unit) = match item.position.as_deref().and_then(find) {
            Some(position) => {
                if position.ordinal.as_ref().is_some_and(|ordinal| ordinal.chars().count() > 50) {
                    return Err(Stop::Forward("an ordinal too long for the line"));
                }
                let cut = |text: &Option<String>, most: usize| -> String {
                    text.iter().flat_map(|text| text.chars()).take(most).collect()
                };
                (position.ordinal.clone(), cut(&position.description, 500), cut(&position.unit, 20))
            }
            None => (item.ordinal, item.description, item.unit),
        };
        sqlx::query(
            "INSERT INTO oe_site_logistics_delivery_line (id, created_at, updated_at, delivery_id, boq_position_id, \
             position_ordinal, description, quantity, unit, note, sort_order) \
             VALUES ($1, clock_timestamp(), clock_timestamp(), $2, $3, $4, $5, $6::text::numeric, $7, $8, $9)",
        )
        .bind(new_id())
        .bind(delivery)
        .bind(item.position)
        .bind(ordinal)
        .bind(description)
        .bind(item.quantity.to_string())
        .bind(unit)
        .bind(item.note)
        .bind(order)
        .execute(&mut *db)
        .await?;
    }
    Ok(())
}

pub async fn create_delivery(ctx: Ctx, user: Principal, new: NewBooking, mut change: Change) -> Result<Written, Stop> {
    let (project, sent) = (new.project, new.booking);
    let unsure = || Stop::Forward("a value Python refuses");
    let supplier = sent.supplier_name.clone().flatten().ok_or_else(unsure)?;
    let (Some(from), Some(to)) = (sent.window_start.clone().flatten(), sent.window_end.clone().flatten()) else {
        return Err(unsure());
    };
    let status = sent.status.clone().unwrap_or_else(|| Some("requested".into())).ok_or_else(unsure)?;
    let direction = sent.direction.clone().unwrap_or_else(|| Some("inbound".into())).ok_or_else(unsure)?;
    let metadata = sent.metadata.clone().unwrap_or_else(|| Some(Record::new())).ok_or_else(unsure)?;
    let items = sent.lines.clone().unwrap_or_else(|| Some(Vec::new())).ok_or_else(unsure)?;
    if local(&from) != local(&to) {
        return Err(Stop::Forward("a window with one offset"));
    }
    let site = Site::of(&ctx, change.db(), &project).await?;
    let start = instant(change.db(), &from, site.zone.as_deref()).await?;
    let end = instant(change.db(), &to, site.zone.as_deref()).await?;
    if !ordered(change.db(), &start, &end).await? {
        return Err(unsure());
    }
    linked(change.db(), &site, &project, &sent, None).await?;
    let (gate, transport) = (sent.gate_id.flatten(), sent.transport_id.flatten());
    let weight = sent.gross_weight_t.flatten().map(|weight| weight.to_string());
    let slot = Slot {
        project: &project,
        gate: gate.as_deref(),
        transport: transport.as_deref(),
        weight: weight.clone(),
        start: &start,
        end: &end,
        except: None,
    };
    let bad = if status == "approved" {
        lock(change.db(), &project, gate.as_deref()).await?;
        approvable(change.db(), &site, &slot).await?
    } else {
        at_gate(change.db(), &site, &slot).await?.err()
    };
    if let Some(bad) = bad {
        return Err(bad.stop());
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_site_logistics_delivery (id, created_at, updated_at, project_id, gate_id, supplier_name, \
         contact_name, contact_phone, vehicle_type, materials_desc, window_start, window_end, status, po_ref, notes, \
         transport_id, direction, gross_weight_t, plant_item_id, takt_location_id, flow_code, created_by, metadata) \
         VALUES ($1, clock_timestamp(), clock_timestamp(), $2, $3, $4, $5, $6, $7, $8, $9::text::timestamptz, \
         $10::text::timestamptz, $11, $12, $13, $14, $15, $16::text::numeric, NULL, $17, $18, $19, $20::text::json)",
    )
    .bind(&id)
    .bind(&project)
    .bind(&gate)
    .bind(supplier)
    .bind(sent.contact_name.flatten())
    .bind(sent.contact_phone.flatten())
    .bind(sent.vehicle_type.flatten())
    .bind(sent.materials_desc.flatten())
    .bind(&start)
    .bind(&end)
    .bind(&status)
    .bind(sent.po_ref.flatten())
    .bind(sent.notes.flatten())
    .bind(&transport)
    .bind(direction)
    .bind(weight)
    .bind(sent.takt_location_id.flatten())
    .bind(sent.flow_code.flatten())
    .bind(&user.id)
    .bind(dumps(&Value::Object(metadata)))
    .execute(change.db())
    .await?;
    add_lines(change.db(), &project, &id, items).await?;
    let row = shown(&ctx, &user, &mut change, &site, &id).await?;
    let mut events = vec![row.event("site_logistics.delivery.booked", Some(&user.id))];
    if status == "approved" {
        events.push(row.event("site_logistics.delivery.approved", Some(&user.id)));
    }
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply, events))
}

pub async fn update_delivery(
    ctx: Ctx,
    user: Principal,
    mut sent: Booking,
    mut change: Change,
) -> Result<Written, Stop> {
    let approving = |status: &str, gate: Option<String>| {
        let status = sent.status.as_ref().map_or(Some(status), Option::as_deref);
        (status == Some("approved")).then(|| sent.gate_id.clone().unwrap_or(gate))
    };
    let row = held(&ctx, &user, &mut change, approving).await?;
    let site = Site::of(&ctx, change.db(), &row.project_id.0).await?;
    let id = row.id.0.clone();
    let project = row.project_id.0.clone();
    let required = [sent.window_start.as_ref().map(Option::is_none), sent.window_end.as_ref().map(Option::is_none)];
    let nulls = required.contains(&Some(true))
        || matches!(sent.status, Some(None))
        || matches!(sent.direction, Some(None))
        || matches!(sent.supplier_name, Some(None))
        || matches!(sent.metadata, Some(None));
    if nulls {
        return Err(WORDED);
    }

    let zone = site.zone.as_deref();
    let mut update = Update::new("oe_site_logistics_delivery");
    let mut window = [row.window_start.clone(), row.window_end.clone()];
    for ((column, moment), held) in
        [("window_start", &sent.window_start), ("window_end", &sent.window_end)].into_iter().zip(&mut window)
    {
        if let Some(Some(moment)) = moment {
            *held = instant(change.db(), moment, zone).await?;
            update.put(column, held.clone(), "::text::timestamptz");
        }
    }
    let status = sent.status.clone().flatten().unwrap_or_else(|| row.status.clone());
    let items = sent.lines.take().flatten();
    let quantities: Vec<String> = items.iter().flatten().map(|item| item.quantity.to_string()).collect();
    let mut slot = Slot { start: &window[0], end: &window[1], ..row.slot() };
    if let Some(gate) = &sent.gate_id {
        slot.gate = gate.as_deref();
        update.put("gate_id", gate.clone(), "");
    }
    if let Some(transport) = &sent.transport_id {
        slot.transport = transport.as_deref();
        update.put("transport_id", transport.clone(), "");
    }
    if let Some(weight) = &sent.gross_weight_t {
        slot.weight = weight.map(|weight| weight.to_string());
        update.put("gross_weight_t", slot.weight.clone(), "::text::numeric");
    }
    for (column, value) in [
        ("supplier_name", &sent.supplier_name),
        ("contact_name", &sent.contact_name),
        ("contact_phone", &sent.contact_phone),
        ("vehicle_type", &sent.vehicle_type),
        ("materials_desc", &sent.materials_desc),
        ("status", &sent.status),
        ("po_ref", &sent.po_ref),
        ("notes", &sent.notes),
        ("direction", &sent.direction),
        ("plant_item_id", &sent.plant_item_id),
        ("takt_location_id", &sent.takt_location_id),
        ("flow_code", &sent.flow_code),
    ] {
        if let Some(value) = value {
            update.put(column, value.clone(), "");
        }
    }
    if let Some(Some(patch)) = sent.metadata.take() {
        let mut metadata = row.metadata.0.clone();
        metadata.extend(patch);
        update.put("metadata", dumps(&Value::Object(metadata)), "::text::json");
    }

    let mut events = Vec::new();
    if update.changes() || items.is_some() {
        if !ordered(change.db(), slot.start, slot.end).await? {
            return Err(refused(StatusCode::BAD_REQUEST, "window_end must be after window_start"));
        }
        let plant = row.plant_item_id.as_ref().map(|item| item.0.as_str());
        linked(change.db(), &site, &project, &sent, plant).await?;
        let bad = if status == "approved" {
            approvable(change.db(), &site, &slot).await?
        } else {
            at_gate(change.db(), &site, &slot).await?.err()
        };
        if let Some(bad) = bad {
            return Err(bad.stop());
        }
        if let Some(items) = items {
            sqlx::query("DELETE FROM oe_site_logistics_delivery_line WHERE delivery_id = $1")
                .bind(&id)
                .execute(change.db())
                .await?;
            add_lines(change.db(), &project, &id, items).await?;
        }
        update.run(&id, change.db()).await?;
    }
    let mut shown = shown(&ctx, &user, &mut change, &site, &id).await?;
    // Python answers with the quantities as they were sent.
    for (line, quantity) in shown.lines.iter_mut().zip(quantities) {
        line.quantity = quantity;
    }
    if status == "approved" && row.status != "approved" {
        events.push(shown.event("site_logistics.delivery.approved", shown.created_by.as_deref()));
    }
    let reply = Reply::json(&shown)?;
    Ok(done(change, reply, events))
}
