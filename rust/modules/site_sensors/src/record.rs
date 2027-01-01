//! Readings a person adds or corrects, with the alerts they raise, and the strike of a formwork.
//! Readings a sensor sends itself stay in Python: no user is signed in, and Python counts the
//! requests of each client in its memory.

use std::collections::BTreeMap;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    body::{Moment, list, moment, one_of, text},
    new_id,
    notice::{Notice, tell},
    projects,
    stored::{Id, failed},
    text::{day, py_strip},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{
    Strip, iso,
    limits::{self, Place, general},
    maturity::{estimate_until, round, written},
    strip_sql,
    write::{REFRESH_LAST, answer, float, total},
};

pub(crate) fn routes(module: Module) -> Module {
    let recorded = Access::NoProject {
        permission: Some("site_sensors.record"),
        reason: "the handler checks the project of the device or strip",
    };
    module
        .write_body(
            "add_readings",
            Method::POST,
            "/api/v1/site-sensors/devices/{device_id}/readings",
            recorded,
            State::On,
            add_readings,
        )
        .write_body(
            "edit_reading",
            Method::PATCH,
            "/api/v1/site-sensors/devices/{device_id}/readings/manual",
            recorded,
            State::On,
            edit_reading,
        )
        .write_body(
            "strike",
            Method::POST,
            "/api/v1/site-sensors/strips/{strip_id}/strike",
            recorded,
            State::On,
            strike,
        )
}

fn event(name: &'static str, object: String, data: Value) -> Event {
    Event { name, source_module: "site_sensors", object, data }
}

// ── The device ─────────────────────────────────────────────────────────────

#[derive(FromRow)]
struct Device {
    id: String,
    project_id: String,
    code: String,
    kind: String,
    unit: String,
    own_limit: Option<f64>,
    lower: Option<f64>,
    limit_note: String,
    rolling: Option<f64>,
    record_only: bool,
    zone: String,
    building: String,
    band: String,
    pour_ref: String,
    country: String,
    owner: Option<String>,
}

/// The device of the path, locked, once the caller may see its project.
async fn device_row(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Device, Stop> {
    let device: Option<Device> = sqlx::query_as(
        "SELECT d.id, d.project_id, d.code, d.kind, d.unit, d.limit_value::float8 AS own_limit, \
         d.lower_limit::float8 AS lower, d.limit_note, d.rolling_mean_hours AS rolling, d.record_only, \
         d.noise_zone AS zone, d.building_class AS building, d.frequency_band AS band, d.pour_ref, \
         COALESCE(NULLIF(d.country_code, ''), p.country_code, '') AS country, p.owner_id AS owner \
         FROM oe_site_sensors_device d LEFT JOIN oe_projects_project p ON p.id = d.project_id \
         WHERE d.id = $1 FOR UPDATE OF d",
    )
    .bind(ctx.id("device_id")?)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let device = device.ok_or(Stop::Forward("Python translates this refusal"))?;
    projects::check(&ctx.pool, &device.project_id, user, Rule::Shared).await?;
    Ok(device)
}

/// Tell the owner of the project, if it has one.
async fn notify(
    db: &mut PgConnection,
    device: &Device,
    kind: &str,
    texts: (&str, &str),
    words: &[(&str, String)],
) -> Result<Option<Event>, Stop> {
    let Some(owner) = &device.owner else { return Ok(None) };
    let notice = Notice {
        kind,
        about: ("site_sensor", &device.id),
        title: texts.0,
        body: texts.1,
        words: words.iter().map(|(name, word)| ((*name).to_owned(), word.as_str().into())).collect(),
        link: Some(format!("/projects/{}/site-sensors", device.project_id)),
    };
    tell(db, owner, notice).await.map(Some)
}

// ── Limits ─────────────────────────────────────────────────────────────────

/// A reading on its way in.
struct Row {
    /// Microseconds since the epoch.
    us: i64,
    /// As it is bound for a column.
    at: String,
    /// The minute of the day where it was sent from.
    minute: u32,
    value: f64,
    frequency: Option<f64>,
    note: String,
}

const MICROS: i64 = 1_000_000;

/// The microseconds since the epoch and the minute of the day.
fn instant(moment: &Moment) -> Option<(i64, u32)> {
    let sent = moment.stored();
    let part = |from: usize, to: usize| sent.get(from..to)?.parse::<i64>().ok();
    let days = i64::from(day(sent.get(..10)?)?.to_julian_day()) - 2_440_588;
    let (hours, minutes) = (part(11, 13)?, part(14, 16)?);
    let (micros, zone) =
        if sent.as_bytes().get(19) == Some(&b'.') { (part(20, 26)?, sent.get(26..)?) } else { (0, sent.get(19..)?) };
    let ahead = if zone == "Z" {
        0
    } else {
        let size = zone.get(1..3)?.parse::<i64>().ok()? * 3600 + zone.get(4..6)?.parse::<i64>().ok()? * 60;
        if zone.starts_with('-') { -size } else { size }
    };
    let seconds = days * 86_400 + hours * 3600 + minutes * 60 + part(17, 19)? - ahead;
    Some((seconds * MICROS + micros, u32::try_from(hours * 60 + minutes).ok()?))
}

/// The open alert of an exceedance.
#[derive(FromRow)]
struct Open {
    id: String,
    value: Option<f64>,
    limit_value: Option<f64>,
}

/// The mean of the readings in `(end - window, end]`, in order of time.
#[allow(clippy::cast_precision_loss)]
fn mean(history: &[(i64, f64)], end: i64, window: i64) -> Option<f64> {
    let from = history.partition_point(|(at, _)| *at <= end - window);
    let to = history.partition_point(|(at, _)| *at <= end);
    let within = history.get(from..to).filter(|within| !within.is_empty())?;
    Some(total(within.iter().map(|(_, value)| *value)) / within.len() as f64)
}

/// The limit of a reading and where it comes from.
fn upper(device: &Device, row: &Row) -> Option<limits::Limit> {
    let place = Place { zone: &device.zone, building: &device.building, band: &device.band, frequency: row.frequency };
    match device.own_limit {
        Some(own) => Some((own, "device".to_owned())),
        None => limits::sensor(&device.country, &device.kind, Some(row.minute), &place),
    }
}

/// Raise the alert for every reading past a limit, or raise its value. The readings are in order of
/// time and already stored. Returns how many there were.
async fn check_limits(
    db: &mut PgConnection,
    device: &Device,
    rows: &[Row],
    events: &mut Vec<Event>,
) -> Result<usize, Stop> {
    let (Some(first), Some(last)) = (rows.first(), rows.last()) else { return Ok(0) };
    if device.kind == "concrete_maturity" || device.record_only {
        return Ok(0);
    }
    if !limits::known() {
        return Err(Stop::Forward("the limits of the countries are not read"));
    }
    let hours = device.rolling.filter(|hours| *hours != 0.0).or((device.kind == "dust_pm10").then_some(24.0));
    let mut window = None;
    let mut history: Vec<(i64, f64)> = Vec::new();
    if let Some(hours) = hours {
        let seconds = hours * 3600.0;
        if seconds.fract() != 0.0 || !(1.0..1e9).contains(&seconds) {
            return Err(Stop::Forward("a window of an odd length"));
        }
        #[allow(clippy::cast_possible_truncation)]
        let whole = seconds as i64;
        window = Some(whole * MICROS);
        history = sqlx::query_as(
            "SELECT (extract(epoch FROM recorded_at) * 1000000)::bigint, value FROM oe_site_sensors_reading \
             WHERE device_id = $1 AND recorded_at >= $2::text::timestamptz - make_interval(secs => $3) \
             AND recorded_at <= $4::text::timestamptz ORDER BY recorded_at",
        )
        .bind(&device.id)
        .bind(&first.at)
        .bind(seconds)
        .bind(&last.at)
        .fetch_all(&mut *db)
        .await?;
    }
    let mut open: Option<Open> = sqlx::query_as(
        "SELECT id, value, limit_value FROM oe_site_sensors_alert WHERE device_id = $1 AND kind = 'exceedance' \
         AND status = 'open' ORDER BY raised_at DESC LIMIT 1",
    )
    .bind(&device.id)
    .fetch_optional(&mut *db)
    .await?;
    let mut exceeded = 0;
    for row in rows {
        let value = match window.and_then(|window| mean(&history, row.us, window)) {
            Some(mean) => round(mean, 2)?,
            None => row.value,
        };
        let (limit, source, below) = match (upper(device, row), device.lower) {
            (Some((limit, source)), _) if value > limit => (limit, source, false),
            (_, Some(lower)) if value < lower => (lower, "device".to_owned(), true),
            _ => continue,
        };
        exceeded += 1;
        if let Some(alert) = &mut open {
            let was_below = alert.value.zip(alert.limit_value).is_some_and(|(value, limit)| value < limit);
            let further = |held: f64| was_below == below && if below { value < held } else { value > held };
            if alert.value.is_none_or(further) {
                sqlx::query(
                    "UPDATE oe_site_sensors_alert SET value = $1, updated_at = clock_timestamp() WHERE id = $2",
                )
                .bind(value)
                .bind(&alert.id)
                .execute(&mut *db)
                .await?;
                alert.value = Some(value);
            }
            continue;
        }
        let source = if source == "device" && !device.limit_note.is_empty() { &device.limit_note } else { &source };
        let id = new_id();
        raise(db, device, (id.as_str(), "exceedance", row.at.as_str()), (value, limit), source).await?;
        let (written_value, written_limit) = (written(value)?, written(limit)?);
        events.push(event(
            "site_sensors.limit.exceeded",
            format!("alert:{id}"),
            json!({
                "alert_id": id, "device_id": device.id, "project_id": device.project_id, "kind": device.kind,
                "value": written_value, "limit": written_limit,
            }),
        ));
        let words = [
            ("device", device.code.clone()),
            ("value", general(value)),
            ("limit", general(limit)),
            ("unit", device.unit.clone()),
        ];
        let texts = ("notifications.site_sensors_exceedance_title", "notifications.site_sensors_exceedance_body");
        events.extend(notify(db, device, "warning", texts, &words).await?);
        open = Some(Open { id, value: Some(value), limit_value: Some(limit) });
    }
    Ok(exceeded)
}

/// Store an open alert: its id, kind and moment, its value and limit, and the source of the limit.
async fn raise(
    db: &mut PgConnection,
    device: &Device,
    (id, kind, at): (&str, &str, &str),
    (value, limit): (f64, f64),
    source: &str,
) -> Result<(), Stop> {
    sqlx::query(
        "INSERT INTO oe_site_sensors_alert (id, created_at, updated_at, project_id, device_id, kind, status, \
         raised_at, value, limit_value, limit_source) SELECT $1, now, now, $2, $3, $4, 'open', \
         $5::text::timestamptz, $6, $7, $8 FROM clock_timestamp() now",
    )
    .bind(id)
    .bind(&device.project_id)
    .bind(&device.id)
    .bind(kind)
    .bind(at)
    .bind(value)
    .bind(limit)
    .bind(source.chars().take(300).collect::<String>())
    .execute(db)
    .await?;
    Ok(())
}

// ── Strength ───────────────────────────────────────────────────────────────

/// Release the planned strips whose strength is reached. Returns how many.
async fn check_strength(change: &mut Change, device: &Device, events: &mut Vec<Event>) -> Result<usize, Stop> {
    let estimate = estimate_until(change.db(), &device.id, None).await?;
    let Some(strength) = estimate.strength_mpa else { return Ok(0) };
    let now = change.now().await?;
    let strips: Vec<(String, Option<String>, f64)> = sqlx::query_as(
        "SELECT id::text, schedule_activity_id::text, target_strength_mpa::float8 FROM oe_site_sensors_strip \
         WHERE device_id = $1 AND status = 'planned' ORDER BY created_at FOR UPDATE",
    )
    .bind(&device.id)
    .fetch_all(change.db())
    .await?;
    let mut released = 0;
    for (strip, activity, target) in strips.into_iter().filter(|(_, _, target)| strength >= *target) {
        sqlx::query(
            "UPDATE oe_site_sensors_strip SET status = 'released', released_at = $1::text::timestamptz, \
             updated_at = clock_timestamp() WHERE id = $2",
        )
        .bind(&now)
        .bind(&strip)
        .execute(change.db())
        .await?;
        released += 1;
        events.push(event(
            "site_sensors.strength.reached",
            format!("strip:{strip}"),
            json!({
                "device_id": device.id, "project_id": device.project_id, "strip_id": strip,
                "schedule_activity_id": activity, "strength_mpa": strength, "target_mpa": written(target)?,
            }),
        ));
    }
    let Some(target) = estimate.target_strength_mpa.filter(|target| strength >= *target) else { return Ok(released) };
    let told: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_site_sensors_alert WHERE device_id = $1 AND kind = 'strength_reached')",
    )
    .bind(&device.id)
    .fetch_one(change.db())
    .await?;
    if !told {
        raise(change.db(), device, (new_id().as_str(), "strength_reached", now.as_str()), (strength, target), "mix")
            .await?;
        let words =
            [("device", device.code.clone()), ("pour", device.pour_ref.clone()), ("strength", general(strength))];
        let texts =
            ("notifications.site_sensors_strength_reached_title", "notifications.site_sensors_strength_reached_body");
        events.extend(notify(change.db(), device, "info", texts, &words).await?);
    }
    Ok(released)
}

// ── Readings of a person ───────────────────────────────────────────────────

struct Sent {
    at: Moment,
    us: i64,
    minute: u32,
    value: f64,
    frequency: Option<f64>,
    note: String,
}

fn reading(value: &Value) -> Option<Sent> {
    let fields = Fields::of(value)?;
    let frequency = |value: &Value| float(value).filter(|number| *number > 0.0 && *number <= 1000.0);
    let at = fields.get("recorded_at", moment).ok()?.required().ok()?;
    let (us, minute) = instant(&at)?;
    Some(Sent {
        at,
        us,
        minute,
        value: fields.get("value", float).ok()?.required().ok()?,
        frequency: fields.get("frequency_hz", frequency).ok()?.optional(),
        note: fields.get("note", text(0, 500)).ok()?.or(String::new()).ok()?,
    })
}

pub struct Readings {
    readings: Vec<Sent>,
    source: String,
}

impl Input for Readings {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            readings: fields.get("readings", list(1, 5000, reading))?.required()?,
            source: fields.get("source", one_of(&["manual", "import"]))?.or("manual".to_owned())?,
        })
    }
}

#[derive(Serialize, Default)]
struct Report {
    accepted: usize,
    exceedances: usize,
    strips_released: usize,
    duplicates: Vec<String>,
    skipped: usize,
}

pub async fn add_readings(ctx: Ctx, user: Principal, sent: Readings, mut change: Change) -> Result<Written, Stop> {
    let device = device_row(&ctx, &user, &mut change).await?;
    // Of a moment that comes twice the first spelling and the last value count, as in a dict.
    let mut latest: BTreeMap<i64, Row> = BTreeMap::new();
    for Sent { at, us, minute, value, frequency, note } in sent.readings {
        let (at, minute) = latest.remove(&us).map_or_else(|| (at.stored(), minute), |first| (first.at, first.minute));
        latest.insert(us, Row { us, at, minute, value, frequency, note });
    }
    let moments: Vec<&str> = latest.values().map(|row| row.at.as_str()).collect();
    let taken: Vec<(i64, String)> = sqlx::query_as(concat!(
        "SELECT (extract(epoch FROM recorded_at) * 1000000)::bigint, ",
        iso!("recorded_at"),
        " FROM oe_site_sensors_reading WHERE device_id = $1 \
         AND recorded_at = ANY(ARRAY(SELECT t::timestamptz FROM unnest($2::text[]) t))"
    ))
    .bind(&device.id)
    .bind(&moments)
    .fetch_all(change.db())
    .await?;
    for (us, _) in &taken {
        latest.remove(us);
    }
    let rows: Vec<Row> = latest.into_values().collect();
    let mut report = Report { skipped: taken.len(), ..Report::default() };
    report.duplicates = taken.into_iter().map(|(_, at)| at).collect();
    report.duplicates.sort();
    report.duplicates.truncate(100);
    let mut events = Vec::new();
    if let Some(last) = rows.last() {
        store(&mut change, &device, &rows, &sent.source, &user.id).await?;
        sqlx::query(
            "UPDATE oe_site_sensors_device SET last_seen_at = $2::text::timestamptz, last_value = $3, \
             updated_at = clock_timestamp() WHERE id = $1 \
             AND (last_seen_at IS NULL OR last_seen_at <= $2::text::timestamptz) \
             AND (last_seen_at, last_value) IS DISTINCT FROM ($2::text::timestamptz, $3)",
        )
        .bind(&device.id)
        .bind(&last.at)
        .bind(last.value)
        .execute(change.db())
        .await?;
        sqlx::query(
            "UPDATE oe_site_sensors_alert SET status = 'closed', updated_at = clock_timestamp() WHERE id = \
             (SELECT id FROM oe_site_sensors_alert WHERE device_id = $1 AND kind = 'offline' AND status = 'open' \
             ORDER BY raised_at DESC LIMIT 1)",
        )
        .bind(&device.id)
        .execute(change.db())
        .await?;
        report.accepted = rows.len();
        report.exceedances = check_limits(change.db(), &device, &rows, &mut events).await?;
        if device.kind == "concrete_maturity" {
            report.strips_released = check_strength(&mut change, &device, &mut events).await?;
        }
    }
    let reply = Reply::json(&report)?;
    Ok(answer(change, reply, Events::Send(events)))
}

/// The readings and a line in the change log for each.
async fn store(change: &mut Change, device: &Device, rows: &[Row], source: &str, user: &str) -> Result<(), Stop> {
    let moments: Vec<&str> = rows.iter().map(|row| row.at.as_str()).collect();
    let values: Vec<f64> = rows.iter().map(|row| row.value).collect();
    let frequencies: Vec<Option<f64>> = rows.iter().map(|row| row.frequency).collect();
    let notes: Vec<&str> = rows.iter().map(|row| row.note.as_str()).collect();
    let ids: Vec<String> = rows.iter().map(|_| new_id()).collect();
    sqlx::query(
        "INSERT INTO oe_site_sensors_reading (device_id, recorded_at, value, frequency_hz, source, entered_by, note) \
         SELECT $1, x.at::timestamptz, x.value, x.frequency, $2, $3, x.note \
         FROM unnest($4::text[], $5::float8[], $6::float8[], $7::text[]) x(at, value, frequency, note) \
         ON CONFLICT (device_id, recorded_at) DO NOTHING",
    )
    .bind(&device.id)
    .bind(source)
    .bind(user)
    .bind(&moments)
    .bind(&values)
    .bind(&frequencies)
    .bind(&notes)
    .execute(change.db())
    .await?;
    sqlx::query(
        "INSERT INTO oe_site_sensors_reading_audit (id, created_at, updated_at, device_id, recorded_at, action, \
         value_after, note, user_id) SELECT x.id, now, now, $1, x.at::timestamptz, 'create', x.value, x.note, $2 \
         FROM clock_timestamp() now, unnest($3::text[], $4::text[], $5::float8[], $6::text[]) x(id, at, value, note)",
    )
    .bind(&device.id)
    .bind(user)
    .bind(&ids)
    .bind(&moments)
    .bind(&values)
    .bind(&notes)
    .execute(change.db())
    .await?;
    Ok(())
}

pub struct Correction {
    at: Moment,
    value: f64,
    note: String,
}

impl Input for Correction {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            at: fields.get("recorded_at", moment)?.required()?,
            value: fields.get("value", float)?.required()?,
            note: fields.get("note", text(0, 500))?.or(String::new())?,
        })
    }
}

#[derive(FromRow)]
struct Held {
    value: f64,
    source: String,
    entered_by: Option<String>,
    at: String,
    minute: i32,
}

#[derive(Serialize)]
struct Corrected<'a> {
    recorded_at: &'a str,
    value: f64,
    note: &'a str,
    exceedances: usize,
}

pub async fn edit_reading(ctx: Ctx, user: Principal, sent: Correction, mut change: Change) -> Result<Written, Stop> {
    let device = device_row(&ctx, &user, &mut change).await?;
    let at = sent.at.stored();
    let held: Option<Held> = sqlx::query_as(concat!(
        "SELECT value, source, entered_by, ",
        iso!("recorded_at"),
        " AS at, (extract(hour FROM recorded_at AT TIME ZONE 'UTC') * 60 \
         + extract(minute FROM recorded_at AT TIME ZONE 'UTC'))::int4 AS minute \
         FROM oe_site_sensors_reading WHERE device_id = $1 AND recorded_at = $2::text::timestamptz"
    ))
    .bind(&device.id)
    .bind(&at)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let held = held.ok_or(Stop::Forward("Python translates this refusal"))?;
    let editable = matches!(held.source.as_str(), "manual" | "import");
    let allowed = held.entered_by.as_deref() == Some(user.id.as_str()) || ctx.holds(&user, "site_sensors.manage")?;
    if !editable || !allowed {
        return Err(Stop::Forward("Python words why this reading stays"));
    }
    sqlx::query(
        "UPDATE oe_site_sensors_reading SET value = $1, note = $2 \
         WHERE device_id = $3 AND recorded_at = $4::text::timestamptz",
    )
    .bind(sent.value)
    .bind(&sent.note)
    .bind(&device.id)
    .bind(&at)
    .execute(change.db())
    .await?;
    sqlx::query(
        "INSERT INTO oe_site_sensors_reading_audit (id, created_at, updated_at, device_id, recorded_at, action, \
         value_before, value_after, note, user_id) SELECT $1, now, now, $2, $3::text::timestamptz, 'update', $4, $5, \
         $6, $7 FROM clock_timestamp() now",
    )
    .bind(new_id())
    .bind(&device.id)
    .bind(&at)
    .bind(held.value)
    .bind(sent.value)
    .bind(&sent.note)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let mut events = Vec::new();
    let (us, _) = instant(&sent.at).ok_or(Stop::Forward("a moment that is not read"))?;
    let minute = u32::try_from(held.minute).unwrap_or_default();
    let row = Row { us, at, minute, value: sent.value, frequency: None, note: String::new() };
    let exceedances = check_limits(change.db(), &device, &[row], &mut events).await?;
    sqlx::query(REFRESH_LAST).bind(&device.id).execute(change.db()).await?;
    events.push(event(
        "site_sensors.reading.changed",
        format!("device:{}", device.id),
        json!({
            "device_id": device.id, "project_id": device.project_id, "recorded_at": held.at, "action": "update",
        }),
    ));
    let reply = Reply::json(&Corrected { recorded_at: &held.at, value: sent.value, note: &sent.note, exceedances })?;
    Ok(answer(change, reply, Events::Send(events)))
}

// ── Strikes ────────────────────────────────────────────────────────────────

pub struct Strike {
    at: Option<Moment>,
    reason: String,
}

impl Input for Strike {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            at: fields.get("struck_at", moment)?.optional(),
            reason: fields.get("reason", text(0, 2000))?.or(String::new())?,
        })
    }
}

fn number(text: &str) -> Result<f64, Stop> {
    written(text.parse().map_err(|_| Stop::Forward("an odd strength"))?)
}

pub async fn strike(ctx: Ctx, user: Principal, sent: Strike, mut change: Change) -> Result<Written, Stop> {
    let strip: Option<Strip> = sqlx::query_as(strip_sql!("WHERE s.id = $1 FOR UPDATE"))
        .bind(ctx.id("strip_id")?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let mut strip = strip.ok_or(Stop::Forward("Python translates this refusal"))?;
    projects::check(&ctx.pool, &strip.project_id.0, &user, Rule::Shared).await?;
    let when = match sent.at {
        Some(at) => at.stored(),
        None => change.now().await?,
    };
    let strength = estimate_until(change.db(), &strip.device_id.0, Some(&when)).await?.strength_mpa;
    let target = number(&strip.target_strength_mpa)?;
    let reason = py_strip(&sent.reason);
    if strength.is_none_or(|strength| strength < target) && reason.is_empty() {
        return Err(Stop::Forward("Python translates this refusal"));
    }
    let mut update = Update::new("oe_site_sensors_strip");
    let same: bool = sqlx::query_scalar(
        "SELECT struck_at IS NOT DISTINCT FROM $2::text::timestamptz FROM oe_site_sensors_strip WHERE id = $1",
    )
    .bind(&strip.id.0)
    .bind(&when)
    .fetch_one(change.db())
    .await?;
    if !same {
        update.put("struck_at", when.clone(), "::text::timestamptz");
    }
    if let Some(strength) = strength {
        let stored = Some(format!("{strength:.2}"));
        if strip.strength_at_strike_mpa != stored {
            update.put("strength_at_strike_mpa", stored.clone(), "::text::numeric");
            strip.strength_at_strike_mpa = stored;
        }
    }
    let reason = Some(reason.to_owned()).filter(|reason| !reason.is_empty());
    update.set("strike_reason", &strip.strike_reason, reason.clone());
    strip.strike_reason = reason;
    if strip.struck_by.as_ref().is_none_or(|by| by.0 != user.id) {
        update.put("struck_by", user.id.clone(), "");
        strip.struck_by = Some(Id(user.id.clone()));
    }
    update.set("status", &strip.status, "struck".to_owned());
    "struck".clone_into(&mut strip.status);
    update.run(&strip.id.0, change.db()).await?;
    let struck = event(
        "site_sensors.strip.struck",
        format!("strip:{}", strip.id.0),
        json!({
            "strip_id": strip.id.0,
            "device_id": strip.device_id.0,
            "project_id": strip.project_id.0,
            "element": strip.element,
            "struck_at": when.strip_suffix('Z').map_or_else(|| when.clone(), |clock| format!("{clock}+00:00")),
            "strength_mpa": strip.strength_at_strike_mpa.as_deref().map(number).transpose()?,
            "target_mpa": target,
        }),
    );
    strip.struck_at = Some(when);
    let reply = Reply::json(&strip)?;
    Ok(answer(change, reply, Events::Send(vec![struck])))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_moment_is_counted_from_the_epoch() {
        let at = |text: &str| instant(&moment(&json!(text)).expect("a moment")).expect("an instant");
        assert_eq!(at("1970-01-01T00:00:01Z"), (MICROS, 0));
        assert_eq!(at("1970-01-02T01:30:00.5+01:30"), (86_400 * MICROS + 500_000, 90));
        assert_eq!(at("1969-12-31T23:00:00-01:00"), (0, 23 * 60));
    }

    #[test]
    fn a_mean_leaves_out_the_start_of_its_window() {
        let history = [(0, 10.0), (10, 20.0), (20, 40.0)];
        assert_eq!(mean(&history, 20, 20), Some(30.0));
        assert_eq!(mean(&history, 20, 30), Some(70.0 / 3.0));
        assert_eq!(mean(&history, 50, 10), None);
    }
}
