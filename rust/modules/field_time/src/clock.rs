//! Clocking in and out, the decision on a clock outside the fence, and the day's timesheet made of
//! the closed shifts.

use std::collections::HashSet;

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Event, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update,
    Written,
    body::{Moment, id, moment, text},
    moment as shown, new_id,
    notice::{Notice, tell},
    projects,
    stored::{Stored, failed},
    text::{is_id, py_strip},
};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::{
    ClockEvent, ClockSettings, EVENTS_BY_ID, SETTINGS, corners,
    write::{PURGE, cutoff, latitude, longitude, refusal, within},
    write_more::{Instant, NewLine, NewSheet, date, open_day, sheet, worked, write_sheet},
};

const SOURCE: &str = "oe_field_time";
const MINUTE: i64 = 60_000_000;
const NO_HISTORY: History = History::Silent("Python logs no activity for this");
const NO_EVENT: &str = "This clock event does not exist or has been removed. Refresh the page and try again.";

fn told(name: &'static str, object: String, data: Value) -> Event {
    Event { name, source_module: SOURCE, object, data }
}

/// A moment of the database as `isoformat()` writes it.
pub(crate) fn iso(shown: &str) -> String {
    shown.strip_suffix('Z').map_or_else(|| shown.to_owned(), |clock| format!("{clock}+00:00"))
}

/// The events of these ids, in this order, as they are answered.
async fn answered(change: &mut Change, ids: &[String]) -> Result<Vec<ClockEvent>, Stop> {
    sqlx::query_as(EVENTS_BY_ID).bind(ids).fetch_all(change.db()).await.map_err(failed)
}

async fn answer(change: &mut Change, id: String) -> Result<Reply, Stop> {
    let event = answered(change, &[id]).await?.pop().ok_or(Stop::Forward("no clock event"))?;
    Reply::json(&event)
}

// ── Where a position lies ────────────────────────────────────────────────────

const EARTH_RADIUS_M: f64 = 6_371_008.8;

struct Fence {
    id: String,
    name: String,
    circle: Option<(f64, f64, f64)>,
    corners: Vec<(f64, f64)>,
    tolerance: f64,
    supervisors: Vec<String>,
}

struct Hit<'a> {
    fence: &'a Fence,
    inside: bool,
    distance: f64,
}

fn haversine(lat1: f64, lng1: f64, lat2: f64, lng2: f64) -> f64 {
    let (p1, p2) = (lat1.to_radians(), lat2.to_radians());
    let (dp, dl) = (p2 - p1, (lng2 - lng1).to_radians());
    let a = (dp / 2.0).sin().powi(2) + p1.cos() * p2.cos() * (dl / 2.0).sin().powi(2);
    2.0 * EARTH_RADIUS_M * a.sqrt().min(1.0).asin()
}

/// Ray casting. The ring may be open or closed.
fn contains(lat: f64, lng: f64, corners: &[(f64, f64)]) -> bool {
    let mut inside = false;
    let Some(mut last) = corners.last().filter(|_| corners.len() > 2) else { return false };
    for corner in corners {
        let ((yi, xi), (yj, xj)) = (*corner, *last);
        if (yi > lat) != (yj > lat) && lng < (xj - xi) * (lat - yi) / (yj - yi) + xi {
            inside = !inside;
        }
        last = corner;
    }
    inside
}

/// Metres to a side, on a plane that touches the earth at the position.
fn to_side(lat: f64, lng: f64, a: (f64, f64), b: (f64, f64)) -> f64 {
    let k = lat.to_radians().cos();
    let (ax, ay) = ((a.1 - lng) * k, a.0 - lat);
    let (bx, by) = ((b.1 - lng) * k, b.0 - lat);
    let (dx, dy) = (bx - ax, by - ay);
    let length = dx * dx + dy * dy;
    let t = if length == 0.0 { 0.0 } else { (-(ax * dx + ay * dy) / length).clamp(0.0, 1.0) };
    (ax + t * dx).hypot(ay + t * dy).to_radians() * EARTH_RADIUS_M
}

fn outside_by(lat: f64, lng: f64, fence: &Fence) -> f64 {
    if let Some((center_lat, center_lng, radius)) = fence.circle {
        return (haversine(lat, lng, center_lat, center_lng) - radius).max(0.0);
    }
    if contains(lat, lng, &fence.corners) {
        return 0.0;
    }
    let next = fence.corners.iter().cycle().skip(1);
    fence.corners.iter().zip(next).map(|(a, b)| to_side(lat, lng, *a, *b)).fold(f64::INFINITY, f64::min)
}

/// The nearest fence that holds the position, or else the nearest one. None without any fence.
fn nearest<'a>(lat: f64, lng: f64, fences: &'a [Fence]) -> Result<Option<Hit<'a>>, Stop> {
    const ODD: Stop = Stop::Forward("a fence without a distance");
    let mut best: Option<Hit<'a>> = None;
    for fence in fences {
        let outside_by = outside_by(lat, lng, fence);
        if !outside_by.is_finite() {
            return Err(ODD);
        }
        let distance = format!("{outside_by:.1}").parse().map_err(|_| ODD)?;
        let hit = Hit { fence, inside: outside_by <= fence.tolerance, distance };
        let better = best.as_ref().is_none_or(|best| {
            (hit.inside && !best.inside) || (hit.inside == best.inside && hit.distance < best.distance)
        });
        if better {
            best = Some(hit);
        }
    }
    Ok(best)
}

#[derive(sqlx::FromRow)]
struct FenceRow {
    id: String,
    name: String,
    shape: String,
    center_lat: Option<f64>,
    center_lng: Option<f64>,
    radius_m: f64,
    polygon: String,
    tolerance_m: f64,
    supervisor_user_ids: Stored<Vec<String>>,
}

async fn fences(change: &mut Change, project: &str) -> Result<Vec<Fence>, Stop> {
    let rows: Vec<FenceRow> = sqlx::query_as(
        "SELECT id, COALESCE(name, '') AS name, shape, center_lat::float8 AS center_lat, \
         center_lng::float8 AS center_lng, COALESCE(radius_m, 0)::float8 AS radius_m, \
         COALESCE(NULLIF(polygon::text, 'null'), '[]') AS polygon, \
         COALESCE(tolerance_m, 0)::float8 AS tolerance_m, \
         COALESCE(NULLIF(supervisor_user_ids::text, 'null'), '[]') AS supervisor_user_ids \
         FROM oe_field_time_geofence WHERE project_id = $1 AND active ORDER BY created_at, name",
    )
    .bind(project)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    rows.into_iter()
        .map(|row| {
            let center = row.center_lat.zip(row.center_lng).filter(|_| row.shape == "circle");
            Ok(Fence {
                id: row.id,
                name: row.name,
                circle: center.map(|(lat, lng)| (lat, lng, row.radius_m)),
                corners: corners(&row.polygon)?,
                tolerance: row.tolerance_m,
                supervisors: row.supervisor_user_ids.0,
            })
        })
        .collect()
}

// ── Clocking in and out ──────────────────────────────────────────────────────

pub(crate) struct NewClock {
    project: String,
    resource: String,
    kind: &'static str,
    latitude: f64,
    longitude: f64,
    accuracy: Option<f64>,
    occurred: Option<Moment>,
    client_op: Option<String>,
    note: Option<String>,
}

impl Input for NewClock {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            resource: fields.get("resource_id", id)?.required()?,
            kind: fields.get("kind", |value| ["in", "out"].into_iter().find(|kind| value == kind))?.required()?,
            latitude: fields.get("latitude", latitude)?.required()?,
            longitude: fields.get("longitude", longitude)?.required()?,
            accuracy: fields.get("accuracy_m", within(0.0, 100_000.0))?.optional(),
            occurred: fields.get("occurred_at", moment)?.optional(),
            client_op: fields.get("client_op_id", text(0, 64))?.optional(),
            note: fields.get("note", text(0, 2000))?.optional(),
        })
    }
}

fn refused(status: StatusCode, detail: Value) -> Result<Result<String, Refusal>, Stop> {
    Ok(Err(Refusal::new(status, detail)))
}

#[derive(sqlx::FromRow)]
struct Before {
    occurred_at: String,
    /// Whether its position is past the retention window already.
    late: bool,
    last_id: Option<String>,
    last_kind: Option<String>,
}

const BEFORE: &str = concat!(
    "SELECT ",
    shown!("o.at"),
    " AS occurred_at, o.at < ",
    cutoff!(),
    " AS late, l.id AS last_id, l.kind AS last_kind ",
    "FROM (SELECT COALESCE($3::text::timestamptz, clock_timestamp()) AS at) o LEFT JOIN LATERAL (",
    "SELECT id, kind FROM oe_field_time_clock_event WHERE project_id = $1 AND resource_id = $2 ",
    "AND occurred_at <= o.at ORDER BY occurred_at DESC LIMIT 1) l ON true"
);

/// `record_event`: the id of the new event, or of the one this operation left before.
async fn record(
    change: &mut Change,
    user: &Principal,
    new: &NewClock,
    resource: &str,
    client_op: Option<&str>,
    settings: &ClockSettings,
    sent: &mut Vec<Event>,
) -> Result<Result<String, Refusal>, Stop> {
    // The lock on the consent puts the clocks of one worker in a line.
    let consent: Option<bool> = sqlx::query_scalar(
        "SELECT granted FROM oe_field_time_clock_consent WHERE project_id = $1 AND resource_id = $2 FOR UPDATE",
    )
    .bind(&new.project)
    .bind(resource)
    .fetch_optional(change.db())
    .await?;
    if let Some(client_op) = client_op.filter(|client_op| !client_op.is_empty()) {
        let seen: Option<String> =
            sqlx::query_scalar("SELECT id FROM oe_field_time_clock_event WHERE project_id = $1 AND client_op_id = $2")
                .bind(&new.project)
                .bind(client_op)
                .fetch_optional(change.db())
                .await?;
        if let Some(seen) = seen {
            return Ok(Ok(seen));
        }
    }
    if !settings.enabled {
        return refused(
            StatusCode::UNPROCESSABLE_ENTITY,
            json!({"code": "clock_disabled", "message": "The time clock is switched off for this project."}),
        );
    }
    if consent != Some(true) {
        return refused(
            StatusCode::UNPROCESSABLE_ENTITY,
            json!({
                "code": "consent_required",
                "message": "This worker has not agreed to the position check at clock-in and clock-out. \
                            Ask for consent first, or book the hours on a timesheet.",
            }),
        );
    }
    let before: Before = sqlx::query_as(BEFORE)
        .bind(&new.project)
        .bind(resource)
        .bind(new.occurred.as_ref().map(Moment::stored))
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let open = before.last_id.filter(|_| before.last_kind.as_deref() == Some("in"));
    if new.kind == "in" {
        if let Some(open) = open {
            return refused(
                StatusCode::CONFLICT,
                json!({
                    "code": "already_clocked_in",
                    "event_id": open,
                    "message": "This worker is already clocked in. Clock out first.",
                }),
            );
        }
    } else if open.is_none() {
        return refused(
            StatusCode::CONFLICT,
            json!({
                "code": "not_clocked_in",
                "message": "This worker is not clocked in, so there is nothing to close.",
            }),
        );
    }

    let fences = fences(change, &new.project).await?;
    let hit = nearest(new.latitude, new.longitude, &fences)?;
    let inside = hit.as_ref().is_none_or(|hit| hit.inside);
    let approval = if inside { "not_required" } else { "pending" };
    let event = new_id();
    let position = |value: String| (!before.late).then_some(value);
    sqlx::query(
        "INSERT INTO oe_field_time_clock_event (id, created_at, updated_at, project_id, resource_id, kind, \
         occurred_at, latitude, longitude, accuracy_m, position_purged_at, geofence_id, inside, distance_m, \
         approval_status, pair_event_id, client_op_id, recorded_by, note) \
         SELECT $1, t, t, $2, $3, $4, $5::text::timestamptz, $6::text::numeric, $7::text::numeric, \
         $8::text::numeric, CASE WHEN $9 THEN t END, $10, $11, $12::text::numeric, $13, $14, $15, $16, $17 \
         FROM clock_timestamp() t",
    )
    .bind(&event)
    .bind(&new.project)
    .bind(resource)
    .bind(new.kind)
    .bind(&before.occurred_at)
    .bind(position(format!("{:.7}", new.latitude)))
    .bind(position(format!("{:.7}", new.longitude)))
    .bind(new.accuracy.and_then(|metres| position(format!("{metres:.2}"))))
    .bind(before.late)
    .bind(hit.as_ref().map(|hit| hit.fence.id.as_str()))
    .bind(inside)
    .bind(hit.as_ref().map(|hit| hit.distance.to_string()))
    .bind(approval)
    .bind(&open)
    .bind(client_op)
    .bind(&user.id)
    .bind(&new.note)
    .execute(change.db())
    .await?;
    // Retention runs on every write, so no position outlives its window.
    sqlx::query(PURGE).bind(&new.project).execute(change.db()).await?;

    let data = json!({
        "event_id": event,
        "project_id": new.project,
        "resource_id": resource,
        "kind": new.kind,
        "occurred_at": iso(&before.occurred_at),
        "work_date": before.occurred_at[..10],
        "inside": inside,
        "geofence_id": hit.as_ref().map(|hit| hit.fence.id.as_str()),
        "geofence_name": hit.as_ref().map(|hit| hit.fence.name.as_str()),
        "distance_m": hit.as_ref().map(|hit| hit.distance),
        "approval_status": approval,
    });
    let name = if new.kind == "in" { "field_time.clock_in" } else { "field_time.clock_out" };
    let object = format!("field_clock_event:{event}");
    sent.push(told(name, object.clone(), data.clone()));
    if let Some(hit) = hit.filter(|hit| !hit.inside) {
        sent.push(told("field_time.clock_flagged_outside", object, data));
        sent.extend(warn(change, new, resource, &event, &hit).await?);
    }
    Ok(Ok(event))
}

/// Each supervisor of the fence, and who owns the project, hears of a clock that waits for them.
async fn warn(
    change: &mut Change,
    new: &NewClock,
    resource: &str,
    event: &str,
    hit: &Hit<'_>,
) -> Result<Vec<Event>, Stop> {
    let (owner, worker): (Option<String>, Option<String>) = sqlx::query_as(
        "SELECT (SELECT owner_id FROM oe_projects_project WHERE id = $1), \
         (SELECT name FROM oe_resources_resource WHERE id = $2)",
    )
    .bind(&new.project)
    .bind(resource)
    .fetch_one(change.db())
    .await?;
    if !hit.fence.supervisors.iter().all(|id| is_id(id)) {
        return Err(Stop::Forward("a supervisor with an id of another form"));
    }
    let words: Map<String, Value> = Map::from_iter([
        ("worker".to_owned(), worker.unwrap_or_default().into()),
        ("site".to_owned(), hit.fence.name.clone().into()),
        ("distance".to_owned(), format!("{:.0}", hit.distance).into()),
        ("kind".to_owned(), new.kind.into()),
    ]);
    let mut known = HashSet::new();
    let mut sent = Vec::new();
    for user in hit.fence.supervisors.iter().chain(&owner) {
        if known.insert(user) {
            let notice = Notice {
                kind: "field_clock_outside",
                about: ("field_clock_event", event),
                title: "notifications.field_clock.outside.title",
                body: "notifications.field_clock.outside.body",
                words: words.clone(),
                link: Some(format!("/projects/{}/field-time?tab=approvals", new.project)),
            };
            sent.push(tell(change.db(), user, notice).await?);
        }
    }
    Ok(sent)
}

async fn settings(change: &mut Change, project: &str) -> Result<ClockSettings, Stop> {
    sqlx::query_as(SETTINGS).bind(project).fetch_one(change.db()).await.map_err(failed)
}

fn published(sent: Vec<Event>) -> Events {
    if sent.is_empty() { Events::Silent("nothing was recorded") } else { Events::Send(sent) }
}

pub(crate) async fn record_clock_event(
    _: Ctx,
    user: Principal,
    new: NewClock,
    mut change: Change,
) -> Result<Written, Stop> {
    let settings = settings(&mut change, &new.project).await?;
    let mut sent = Vec::new();
    let client_op = new.client_op.as_deref();
    let event = record(&mut change, &user, &new, &new.resource, client_op, &settings, &mut sent).await??;
    let reply = answer(&mut change, event).await?.created();
    Ok(change.done(reply, NO_HISTORY, published(sent)))
}

#[derive(Serialize)]
struct Skipped {
    resource_id: String,
    code: String,
}

#[derive(Serialize)]
struct Crew {
    events: Vec<ClockEvent>,
    skipped: Vec<Skipped>,
}

/// The crew and each of its members. Who cannot be clocked is named, and the others are clocked.
pub(crate) async fn record_crew_clock_event(
    _: Ctx,
    user: Principal,
    new: NewClock,
    mut change: Change,
) -> Result<Written, Stop> {
    let settings = settings(&mut change, &new.project).await?;
    let linked: Vec<String> = sqlx::query_scalar(
        "SELECT secondary_resource_id FROM oe_resources_resource_link \
         WHERE primary_resource_id = $1 AND link_type = 'crew_member'",
    )
    .bind(&new.resource)
    .fetch_all(change.db())
    .await?;
    let mut known = HashSet::new();
    let members: Vec<&String> =
        std::iter::once(&new.resource).chain(&linked).filter(|member| known.insert(*member)).collect();
    let (mut recorded, mut skipped, mut sent) = (Vec::new(), Vec::new(), Vec::new());
    for (index, member) in members.into_iter().enumerate() {
        let client_op = new.client_op.as_ref().filter(|op| !op.is_empty()).map(|op| format!("{op}:{index}"));
        match record(&mut change, &user, &new, member, client_op.as_deref(), &settings, &mut sent).await? {
            Ok(event) => recorded.push(event),
            Err(refusal) => skipped.push(Skipped {
                resource_id: member.clone(),
                code: refusal.detail["code"].as_str().unwrap_or("error").to_owned(),
            }),
        }
    }
    let events = answered(&mut change, &recorded).await?;
    let reply = Reply::json(&Crew { events, skipped })?.created();
    Ok(change.done(reply, NO_HISTORY, published(sent)))
}

// ── A supervisor decides ─────────────────────────────────────────────────────

pub(crate) struct Decision(String);

impl Input for Decision {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(py_strip(&fields.get("reason", text(3, 2000))?.required()?).to_owned()))
    }
}

#[derive(sqlx::FromRow)]
struct Waiting {
    project_id: String,
    resource_id: String,
    kind: String,
    occurred_at: String,
    inside: bool,
    geofence_id: Option<String>,
    approval_status: String,
}

const WAITING: &str = concat!(
    "SELECT project_id, resource_id, kind, ",
    shown!("occurred_at"),
    " AS occurred_at, COALESCE(inside, false) AS inside, geofence_id, approval_status ",
    "FROM oe_field_time_clock_event WHERE id = $1 FOR UPDATE"
);

pub(crate) async fn approve(ctx: Ctx, user: Principal, why: Decision, change: Change) -> Result<Written, Stop> {
    decide(ctx, user, why.0, change, "approved").await
}

pub(crate) async fn reject(ctx: Ctx, user: Principal, why: Decision, change: Change) -> Result<Written, Stop> {
    decide(ctx, user, why.0, change, "rejected").await
}

async fn decide(
    ctx: Ctx,
    user: Principal,
    reason: String,
    mut change: Change,
    decision: &'static str,
) -> Result<Written, Stop> {
    let id = ctx.id("event_id")?.to_owned();
    let event: Option<Waiting> = sqlx::query_as(WAITING).bind(&id).fetch_optional(change.db()).await.map_err(failed)?;
    let event = event.ok_or_else(|| refusal(StatusCode::NOT_FOUND, NO_EVENT))?;
    projects::check(&ctx.pool, &event.project_id, &user, Rule::Shared).await?;
    let prior = event.approval_status;
    if prior != "pending" && !(prior == "rejected" && decision == "approved") {
        let message = format!("This clock is '{prior}' and has nothing waiting for a decision.");
        return Err(refusal(StatusCode::CONFLICT, json!({"code": "not_pending", "message": message})));
    }
    let now = change.now().await?;
    let mut update = Update::new("oe_field_time_clock_event");
    update.put("approval_status", decision, "");
    update.put("approval_reason", reason.clone(), "");
    update.put("approved_by", user.id.clone(), "");
    update.put("approved_at", now, "::text::timestamptz");
    update.run(&id, change.db()).await?;
    let data = json!({
        "event_id": id,
        "project_id": event.project_id,
        "resource_id": event.resource_id,
        "kind": event.kind,
        "occurred_at": iso(&event.occurred_at),
        "work_date": event.occurred_at[..10],
        "inside": event.inside,
        "geofence_id": event.geofence_id,
        "geofence_name": null,
        "distance_m": null,
        "approval_status": decision,
        "decision": decision,
        "actor_id": user.id,
    });
    let history = History::Moved {
        row: Activity {
            entity_type: "field_clock_event",
            entity_id: id.clone(),
            action: "status_changed",
            module: Some("field_time"),
            metadata: Map::new(),
        },
        from: prior.clone(),
        to: decision.to_owned(),
    }
    .under("project", event.project_id)
    .because(reason)
    .between(Some(json!({"approval_status": prior})), Some(json!({"approval_status": decision})));
    let object = format!("field_clock_event:{id}");
    let reply = answer(&mut change, id).await?;
    Ok(change.done(reply, history, Events::Send(vec![told("field_time.clock_decided", object, data)])))
}

// ── The timesheet of a day ───────────────────────────────────────────────────

pub(crate) struct Day {
    project: String,
    date: String,
}

impl Input for Day {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { project: fields.get("project_id", id)?.required()?, date: fields.get("date", date)?.required()? })
    }
}

#[derive(sqlx::FromRow)]
struct Clocked {
    id: String,
    resource_id: String,
    kind: String,
    occurred_at: String,
    at: i64,
    /// Whether it happened on the day itself. The days beside it only close its shifts.
    on_day: bool,
    settled: bool,
    cost_code: String,
}

/// By worker and time, a clock-in before a clock-out of the same instant.
const CLOCKED: &str = concat!(
    "SELECT * FROM (SELECT e.id, e.resource_id, e.kind, ",
    shown!("e.occurred_at"),
    " AS occurred_at, (extract(epoch FROM e.occurred_at) * 1000000)::bigint AS at, ",
    "(e.occurred_at AT TIME ZONE 'UTC')::date = $2::date AS on_day, ",
    "COALESCE(NULLIF(e.approval_status, ''), 'not_required') IN ('not_required', 'approved') AS settled, ",
    "COALESCE(g.default_cost_code, '') AS cost_code FROM oe_field_time_clock_event e ",
    "LEFT JOIN oe_field_time_geofence g ON g.id = e.geofence_id AND g.project_id = e.project_id ",
    "WHERE e.project_id = $1 AND e.occurred_at >= ($2::date - 1)::timestamp AT TIME ZONE 'UTC' ",
    "AND e.occurred_at < ($2::date + 2)::timestamp AT TIME ZONE 'UTC' ",
    "ORDER BY e.occurred_at DESC LIMIT 20000) w ORDER BY w.resource_id COLLATE \"C\", w.at, w.kind <> 'in'"
);

/// The closed shifts that began on the day.
fn shifts(events: &[Clocked]) -> Vec<(&Clocked, &Clocked)> {
    let mut open: Option<&Clocked> = None;
    let mut closed = Vec::new();
    for event in events {
        if event.kind == "in" {
            open = Some(event);
        } else if let Some(begun) = open.take().filter(|begun| begun.resource_id == event.resource_id) {
            closed.push((begun, event));
        }
    }
    closed.retain(|(begun, _)| begun.on_day);
    closed
}

pub(crate) async fn build_timesheet_from_clock(
    _: Ctx,
    user: Principal,
    day: Day,
    mut change: Change,
) -> Result<Written, Stop> {
    let settings = settings(&mut change, &day.project).await?;
    let events: Vec<Clocked> =
        sqlx::query_as(CLOCKED).bind(&day.project).bind(&day.date).fetch_all(change.db()).await.map_err(failed)?;
    let shifts = shifts(&events);
    let existing: Option<(String, String)> = sqlx::query_as(
        "SELECT id, status FROM oe_field_time_timesheet WHERE project_id = $1 AND date = $2::date \
         AND reverses_id IS NULL AND status IN ('draft', 'submitted', 'approved') \
         AND metadata->>'source' = 'clock' LIMIT 1 FOR UPDATE",
    )
    .bind(&day.project)
    .bind(&day.date)
    .fetch_optional(change.db())
    .await?;
    if let Some((id, status)) = existing.as_ref().filter(|(_, status)| status != "draft") {
        let message = format!("The clock timesheet for {} is '{status}'. Reverse it to change its hours.", day.date);
        let detail = json!({"code": "timesheet_locked", "timesheet_id": id, "message": message});
        return Err(refusal(StatusCode::CONFLICT, detail));
    }
    let flagged = |shift: &(&Clocked, &Clocked)| !(shift.0.settled && shift.1.settled);
    let lines = shifts
        .iter()
        .map(|shift| {
            let (begun, ended) = *shift;
            let whole = (ended.at - begun.at) / MINUTE;
            let pause = i64::from(settings.default_break_minutes).min(whole).max(0);
            Ok(NewLine {
                resource: Some(begun.resource_id.clone()),
                hours: worked(begun.at, ended.at, pause)?.to_string(),
                cost_code: begun.cost_code.clone(),
                started: Some(Instant { text: begun.occurred_at.clone(), at: begun.at }),
                ended: Some(Instant { text: ended.occurred_at.clone(), at: ended.at }),
                break_minutes: Some(pause).filter(|pause| *pause > 0),
                note: flagged(shift).then(|| "Clocked outside the site fence, waiting for approval".to_owned()),
                hour_type: "regular".to_owned(),
                ..NewLine::default()
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    let count = lines.len();
    let id = if let Some((id, _)) = existing {
        open_day(change.db(), &day.project, &day.date).await?;
        sqlx::query("DELETE FROM oe_field_time_line WHERE timesheet_id = $1").bind(&id).execute(change.db()).await?;
        for line in &lines {
            line.insert(change.db(), &id).await?;
        }
        id
    } else {
        let new = NewSheet {
            project: day.project.clone(),
            date: day.date.clone(),
            note: Some("Built from the time clock".to_owned()),
            metadata: Map::from_iter([("source".to_owned(), Value::from("clock"))]),
            lines,
            regime: None,
        };
        write_sheet(&mut change, &user, &new).await?
    };
    let used: Vec<&str> = shifts.iter().flat_map(|(begun, ended)| [begun.id.as_str(), ended.id.as_str()]).collect();
    sqlx::query(
        "UPDATE oe_field_time_clock_event SET timesheet_id = $1, updated_at = clock_timestamp() \
         WHERE id = ANY($2) AND timesheet_id IS DISTINCT FROM $1",
    )
    .bind(&id)
    .bind(&used)
    .execute(change.db())
    .await?;
    let data = json!({
        "project_id": day.project,
        "timesheet_id": id,
        "work_date": day.date,
        "lines": count,
        "flagged_lines": shifts.iter().filter(|shift| flagged(shift)).count(),
        "actor_id": user.id,
    });
    let reply = Reply::json(&sheet(change.db(), &id).await?)?;
    let event = told("field_time.clock_timesheet_built", format!("field_timesheet:{id}"), data);
    Ok(change.done(reply, NO_HISTORY, Events::Send(vec![event])))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fence(circle: Option<(f64, f64, f64)>, corners: &[(f64, f64)], tolerance: f64) -> Fence {
        let (id, name) = (String::new(), String::new());
        Fence { id, name, circle, corners: corners.to_vec(), tolerance, supervisors: Vec::new() }
    }

    #[test]
    fn where_a_position_lies() {
        let square = [(48.0, 11.0), (48.0, 11.01), (48.01, 11.01), (48.01, 11.0)];
        let fences = [fence(Some((48.1, 11.5, 100.0)), &[], 5.0), fence(None, &square, 0.0)];
        let hit = nearest(48.1, 11.5, &fences).unwrap().unwrap();
        assert!(hit.inside && hit.distance == 0.0 && hit.fence.circle.is_some());
        let hit = nearest(48.005, 11.005, &fences).unwrap().unwrap();
        assert!(hit.inside && hit.distance == 0.0 && hit.fence.circle.is_none());
        // A thousandth of a degree south of the square.
        let hit = nearest(47.999, 11.005, &fences).unwrap().unwrap();
        assert!(!hit.inside && hit.distance == 111.2);
        assert!(nearest(48.0, 11.0, &[]).unwrap().is_none());
        assert!(nearest(48.0, 11.0, &[fence(None, &[], 0.0)]).is_err());
    }

    #[test]
    fn shifts_of_a_day() {
        let event = |id: &str, worker: &str, kind: &str, on_day| Clocked {
            id: id.to_owned(),
            resource_id: worker.to_owned(),
            kind: kind.to_owned(),
            occurred_at: String::new(),
            at: 0,
            on_day,
            settled: true,
            cost_code: String::new(),
        };
        let events = [
            event("1", "a", "in", false),
            event("2", "a", "out", true),
            event("3", "a", "in", true),
            event("4", "a", "in", true),
            event("5", "a", "out", false),
            event("6", "b", "out", true),
            event("7", "b", "in", true),
        ];
        let found: Vec<(&str, &str)> = shifts(&events).iter().map(|(a, b)| (a.id.as_str(), b.id.as_str())).collect();
        assert_eq!(found, [("4", "5")]);
    }
}
