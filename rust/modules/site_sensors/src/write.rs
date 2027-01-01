//! The writes to mixes, calibration cubes, alerts and hand-entered readings. Python keeps no history
//! of them. Devices and their tokens stay in Python.

use std::cmp::Ordering;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update,
    Written, ask,
    body::{amount, decimal, id, list, one_of, stripped, text},
    moment, new_id,
    num::{Num, Plain},
    projects,
    stored::{Fraction, Id, failed, plain},
    text::day,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::{Calibration, Mix, Point, maturity::round};

const METHODS: &[&str] = &["nurse_saul", "equivalent_age"];

pub(crate) fn routes(module: Module) -> Module {
    let by = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    let manage = by("site_sensors.manage");
    let acknowledged = by("site_sensors.acknowledge");
    module
        .write_body("create_mix", Method::POST, "/api/v1/site-sensors/mixes/", manage, State::On, create_mix)
        .write_body("update_mix", Method::PATCH, "/api/v1/site-sensors/mixes/{mix_id}", manage, State::On, update_mix)
        .write_body(
            "put_calibration",
            Method::PUT,
            "/api/v1/site-sensors/mixes/{mix_id}/calibration",
            manage,
            State::On,
            put_calibration,
        )
        .write_body(
            "acknowledge",
            Method::POST,
            "/api/v1/site-sensors/alerts/{alert_id}/acknowledge",
            acknowledged,
            State::On,
            acknowledge,
        )
        .write_body(
            "link_alert",
            Method::POST,
            "/api/v1/site-sensors/alerts/{alert_id}/links",
            acknowledged,
            State::On,
            link_alert,
        )
        .write(
            "delete_reading",
            Method::DELETE,
            "/api/v1/site-sensors/devices/{device_id}/readings/manual",
            by("site_sensors.record"),
            State::On,
            delete_reading,
        )
        .reading(|ctx| recorded_at(ctx).map(drop))
        .write("downsample", Method::POST, "/api/v1/site-sensors/maintenance/downsample", manage, State::On, downsample)
        .reading(|ctx| age(ctx).map(drop))
}

pub(crate) fn answer(change: Change, reply: Reply, events: Events) -> Written {
    change.done(reply, History::Silent("site sensors keep no history of this"), events)
}

fn silent() -> Events {
    Events::Silent("Python publishes no event for this")
}

// ── Values ─────────────────────────────────────────────────────────────────

/// A finite decimal of the given size whose sent value passes `ok`.
fn number(digits: u32, places: u32, ok: fn(Num) -> bool) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        amount(value).filter(|sent| ok(*sent))?;
        // A number that rounds out of its range is Python's to judge.
        decimal(digits, places)(value).filter(|stored| ok(*stored))
    }
}

fn any(_: Num) -> bool {
    true
}

fn positive(number: Num) -> bool {
    number.compare(Num::ZERO).is_ok_and(Ordering::is_gt)
}

fn activation(number: Num) -> bool {
    positive(number) && number.compare(Num::HUNDRED).is_ok_and(Ordering::is_le)
}

fn datum(number: Num) -> bool {
    number.abs().compare(Num::new(30, 0)).is_ok_and(Ordering::is_le)
}

/// A float both sides write alike.
pub(crate) fn float(value: &Value) -> Option<f64> {
    value.as_f64().filter(|number| *number == 0.0 && number.is_sign_positive() || plain(number.abs()))
}

/// Set a numeric column when the value is another one, and hold what was sent.
fn put_number(update: &mut Update, column: &'static str, held: &mut String, new: Num) -> Result<(), Stop> {
    let old = Num::read(held)?.ok_or(Stop::Forward("a stored number of another shape"))?;
    if old.compare(new)? != Ordering::Equal {
        update.put(column, Plain(new).to_string(), "::text::numeric");
    }
    *held = new.to_string();
    Ok(())
}

// ── Mixes ──────────────────────────────────────────────────────────────────

pub struct NewMix {
    project: Option<String>,
    code: String,
    name: String,
    datum: Num,
    method: String,
    energy: Num,
    reference: Num,
    a: Num,
    b: Num,
    strip: Option<Num>,
    notes: Option<String>,
}

impl Input for NewMix {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.optional(),
            code: fields.get("code", stripped(1, 50))?.required()?,
            name: fields.get("name", stripped(0, 200))?.or(String::new())?,
            datum: fields.get("datum_temp_c", number(6, 2, any))?.or(Num::ZERO)?,
            method: fields.get("method", one_of(METHODS))?.or("nurse_saul".to_owned())?,
            energy: fields.get("activation_energy_kj_mol", number(6, 2, activation))?.or(Num::new(40, 0))?,
            reference: fields.get("reference_temp_c", number(6, 2, any))?.or(Num::new(20, 0))?,
            a: fields.get("curve_a", number(10, 4, any))?.required()?,
            b: fields.get("curve_b", number(10, 4, positive))?.required()?,
            strip: fields.get("strip_strength_mpa", number(8, 2, positive))?.optional(),
            notes: fields.get("notes", stripped(0, usize::MAX))?.optional(),
        })
    }
}

pub async fn create_mix(ctx: Ctx, user: Principal, new: NewMix, mut change: Change) -> Result<Written, Stop> {
    if let Some(project) = &new.project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let mix = Mix {
        id: Id(new_id()),
        project_id: new.project.map(Id),
        code: new.code,
        name: new.name,
        datum_temp_c: new.datum.to_string(),
        method: new.method,
        activation_energy_kj_mol: new.energy.to_string(),
        reference_temp_c: new.reference.to_string(),
        curve_a: new.a.to_string(),
        curve_b: new.b.to_string(),
        strip_strength_mpa: new.strip.map(|number| number.to_string()),
        notes: new.notes,
        fit_r2: None,
        calibrated_min: None,
        calibrated_max: None,
    };
    sqlx::query(
        "INSERT INTO oe_site_sensors_mix (id, created_at, updated_at, project_id, code, name, datum_temp_c, method, \
         activation_energy_kj_mol, reference_temp_c, curve_a, curve_b, strip_strength_mpa, notes) \
         SELECT $1, now, now, $2, $3, $4, $5::text::numeric, $6, $7::text::numeric, $8::text::numeric, \
         $9::text::numeric, $10::text::numeric, $11::text::numeric, $12 FROM clock_timestamp() now",
    )
    .bind(&mix.id.0)
    .bind(mix.project_id.as_ref().map(|project| project.0.as_str()))
    .bind(&mix.code)
    .bind(&mix.name)
    .bind(Plain(new.datum).to_string())
    .bind(&mix.method)
    .bind(Plain(new.energy).to_string())
    .bind(Plain(new.reference).to_string())
    .bind(Plain(new.a).to_string())
    .bind(Plain(new.b).to_string())
    .bind(new.strip.map(|number| Plain(number).to_string()))
    .bind(mix.notes.as_deref())
    .execute(change.db())
    .await?;
    let reply = Reply::json(&mix)?.created();
    Ok(answer(change, reply, silent()))
}

/// The mix of the path, locked, once the caller may see its project.
async fn mix_row(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Mix, Stop> {
    let mix: Option<Mix> = sqlx::query_as(mix_sql!("WHERE id = $1 FOR UPDATE"))
        .bind(ctx.id("mix_id")?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let mix = mix.ok_or(Stop::Forward("Python translates this refusal"))?;
    if let Some(project) = &mix.project_id {
        projects::check(&ctx.pool, &project.0, user, Rule::Shared).await?;
    }
    Ok(mix)
}

/// The sent fields of a change. A `null` counts only for the two columns that may be emptied.
pub struct MixChange {
    name: Option<String>,
    datum: Option<Num>,
    method: Option<String>,
    energy: Option<Num>,
    reference: Option<Num>,
    a: Option<Num>,
    b: Option<Num>,
    strip: Option<Option<Num>>,
    notes: Option<Option<String>>,
}

impl Input for MixChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(0, 200))?.optional(),
            datum: fields.get("datum_temp_c", number(6, 2, datum))?.optional(),
            method: fields.get("method", one_of(METHODS))?.optional(),
            energy: fields.get("activation_energy_kj_mol", number(6, 2, activation))?.optional(),
            reference: fields.get("reference_temp_c", number(6, 2, any))?.optional(),
            a: fields.get("curve_a", number(10, 4, any))?.optional(),
            b: fields.get("curve_b", number(10, 4, positive))?.optional(),
            strip: fields.get("strip_strength_mpa", number(8, 2, positive))?.sent(),
            notes: fields.get("notes", stripped(0, usize::MAX))?.sent(),
        })
    }
}

pub async fn update_mix(ctx: Ctx, user: Principal, sent: MixChange, mut change: Change) -> Result<Written, Stop> {
    let mut mix = mix_row(&ctx, &user, &mut change).await?;
    if mix.project_id.is_none() {
        return Err(Stop::Forward("Python words the refusal of a shared mix"));
    }
    let mut update = Update::new("oe_site_sensors_mix");
    if let Some(name) = sent.name {
        update.set("name", &mix.name, name.clone());
        mix.name = name;
    }
    if let Some(method) = sent.method {
        update.set("method", &mix.method, method.clone());
        mix.method = method;
    }
    for (column, held, new) in [
        ("datum_temp_c", &mut mix.datum_temp_c, sent.datum),
        ("activation_energy_kj_mol", &mut mix.activation_energy_kj_mol, sent.energy),
        ("reference_temp_c", &mut mix.reference_temp_c, sent.reference),
        ("curve_a", &mut mix.curve_a, sent.a),
        ("curve_b", &mut mix.curve_b, sent.b),
    ] {
        if let Some(new) = new {
            put_number(&mut update, column, held, new)?;
        }
    }
    match (sent.strip, &mut mix.strip_strength_mpa) {
        (Some(Some(new)), Some(held)) => put_number(&mut update, "strip_strength_mpa", held, new)?,
        (Some(Some(new)), held) => {
            update.put("strip_strength_mpa", Plain(new).to_string(), "::text::numeric");
            *held = Some(new.to_string());
        }
        (Some(None), held) => {
            if held.take().is_some() {
                update.put("strip_strength_mpa", None::<String>, "::text::numeric");
            }
        }
        (None, _) => {}
    }
    if let Some(notes) = sent.notes {
        update.set("notes", &mix.notes, notes.clone());
        mix.notes = notes;
    }
    update.run(&mix.id.0, change.db()).await?;
    let reply = Reply::json(&mix)?;
    Ok(answer(change, reply, silent()))
}

// ── Calibration ────────────────────────────────────────────────────────────

struct Cube {
    index: f64,
    strength: Num,
    age: Option<f64>,
    note: String,
}

fn cube(value: &Value) -> Option<Cube> {
    let fields = Fields::of(value)?;
    let index = |value: &Value| float(value).filter(|number| *number > 0.0);
    let age = |value: &Value| float(value).filter(|number| *number >= 0.0);
    Some(Cube {
        index: fields.get("maturity_index", index).ok()?.required().ok()?,
        strength: fields.get("strength_mpa", number(8, 2, positive)).ok()?.required().ok()?,
        age: fields.get("age_hours", age).ok()?.optional(),
        note: fields.get("note", text(0, 200)).ok()?.or(String::new()).ok()?,
    })
}

pub struct Cubes(Vec<Cube>);

impl Input for Cubes {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("points", list(0, 200, cube))?.required()?))
    }
}

/// `sum()` of floats as `CPython` 3.12 adds them up, with the lost part carried along.
pub(crate) fn total(values: impl Iterator<Item = f64>) -> f64 {
    let (mut sum, mut lost) = (0.0_f64, 0.0_f64);
    for value in values {
        let next = sum + value;
        lost += if sum.abs() >= value.abs() { (sum - next) + value } else { (value - next) + sum };
        sum = next;
    }
    if lost != 0.0 && lost.is_finite() { sum + lost } else { sum }
}

/// Least squares of `S = a + b * log10(x)`, as `fit_log_curve`: `(a, b, r2)`.
#[allow(clippy::cast_precision_loss, clippy::float_cmp)]
fn fit(points: &[(f64, f64)]) -> Option<(f64, f64, f64)> {
    let usable: Vec<(f64, f64)> = points.iter().filter(|(x, _)| *x > 1.0).map(|(x, s)| (x.log10(), *s)).collect();
    if usable.len() < 2 {
        return None;
    }
    let n = usable.len() as f64;
    let mx = total(usable.iter().map(|(x, _)| *x)) / n;
    let my = total(usable.iter().map(|(_, y)| *y)) / n;
    let sxx = total(usable.iter().map(|(x, _)| (x - mx) * (x - mx)));
    if sxx <= 0.0 {
        return None;
    }
    let b = total(usable.iter().map(|(x, y)| (x - mx) * (y - my))) / sxx;
    let a = my - b * mx;
    let all = total(usable.iter().map(|(_, y)| (y - my) * (y - my)));
    let left = total(usable.iter().map(|(x, y)| (y - (a + b * x)) * (y - (a + b * x))));
    let r2 = if all > 0.0 { 1.0 - left / all } else { 1.0 };
    Some((a, b, r2))
}

/// `Decimal(str(round(value, 4)))`.
fn coefficient(value: f64) -> Result<Num, Stop> {
    let rounded = round(value, 4)?;
    Num::read(&format!("{rounded:?}"))?.ok_or(Stop::Forward("a coefficient Python writes otherwise"))
}

pub async fn put_calibration(ctx: Ctx, user: Principal, cubes: Cubes, mut change: Change) -> Result<Written, Stop> {
    let mut mix = mix_row(&ctx, &user, &mut change).await?;
    let mut cubes = cubes.0;
    let mut numbers = Vec::with_capacity(cubes.len());
    for cube in &cubes {
        let strength: f64 = cube.strength.to_string().parse().map_err(|_| Stop::Forward("an odd strength"))?;
        numbers.push((cube.index, strength));
    }
    sqlx::query("DELETE FROM oe_site_sensors_calibration WHERE mix_id = $1")
        .bind(&mix.id.0)
        .execute(change.db())
        .await?;
    let mut update = Update::new("oe_site_sensors_mix");
    let (mut score, mut lowest, mut highest) = (None, None, None);
    if let Some((a, b, r2)) = fit(&numbers) {
        if b > 0.0 {
            put_number(&mut update, "curve_a", &mut mix.curve_a, coefficient(a)?)?;
            put_number(&mut update, "curve_b", &mut mix.curve_b, coefficient(b)?)?;
        }
        score = Some(Fraction(round(r2, 4)?));
        lowest = numbers.iter().map(|(index, _)| *index).reduce(f64::min).map(Fraction);
        highest = numbers.iter().map(|(index, _)| *index).reduce(f64::max).map(Fraction);
    }
    for (column, held, new) in [
        ("fit_r2", &mut mix.fit_r2, score),
        ("calibrated_min", &mut mix.calibrated_min, lowest),
        ("calibrated_max", &mut mix.calibrated_max, highest),
    ] {
        if held.map(|old| old.0) != new.map(|new: Fraction| new.0) {
            update.put(column, new.map(|new| new.0), "");
        }
        *held = new;
    }
    update.run(&mix.id.0, change.db()).await?;
    cubes.sort_by(|a, b| a.index.total_cmp(&b.index));
    let mut points = Vec::with_capacity(cubes.len());
    for cube in cubes {
        let mut point = Point {
            id: Id(new_id()),
            maturity_index: Fraction(cube.index),
            strength_mpa: String::new(),
            age_hours: cube.age.map(Fraction),
            note: cube.note,
        };
        point.strength_mpa = sqlx::query_scalar(
            "INSERT INTO oe_site_sensors_calibration (id, created_at, updated_at, mix_id, maturity_index, \
             strength_mpa, age_hours, note) SELECT $1, now, now, $2, $3, $4::text::numeric, $5, $6 \
             FROM clock_timestamp() now RETURNING strength_mpa::text",
        )
        .bind(&point.id.0)
        .bind(&mix.id.0)
        .bind(cube.index)
        .bind(Plain(cube.strength).to_string())
        .bind(cube.age)
        .bind(&point.note)
        .fetch_one(change.db())
        .await?;
        points.push(point);
    }
    let reply = Reply::json(&Calibration { mix, points })?;
    Ok(answer(change, reply, silent()))
}

// ── Alerts ─────────────────────────────────────────────────────────────────

#[derive(FromRow, Serialize)]
pub(crate) struct Alert {
    id: Id,
    project_id: Id,
    device_id: Id,
    kind: String,
    status: String,
    raised_at: String,
    value: Option<Fraction>,
    limit_value: Option<Fraction>,
    limit_source: String,
    acknowledged_at: Option<String>,
    acknowledged_by: Option<Id>,
    note: Option<String>,
    diary_id: Option<Id>,
    inspection_id: Option<Id>,
    punch_item_id: Option<Id>,
}

macro_rules! alert_sql {
    ($tail:literal) => {
        concat!(
            "SELECT a.id, a.project_id, a.device_id, a.kind, a.status, ",
            oe_core::moment!("a.raised_at"),
            " AS raised_at, a.value, a.limit_value, a.limit_source, ",
            oe_core::moment!("a.acknowledged_at"),
            " AS acknowledged_at, a.acknowledged_by, a.note, a.diary_id, a.inspection_id, a.punch_item_id \
             FROM oe_site_sensors_alert a ",
            $tail
        )
    };
}
pub(crate) use alert_sql;

/// The alert of the path, locked, once the caller may see its project.
async fn alert_row(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Alert, Stop> {
    let alert: Option<Alert> = sqlx::query_as(alert_sql!("WHERE a.id = $1 FOR UPDATE"))
        .bind(ctx.id("alert_id")?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let alert = alert.ok_or(Stop::Forward("Python translates this refusal"))?;
    projects::check(&ctx.pool, &alert.project_id.0, user, Rule::Shared).await?;
    Ok(alert)
}

pub struct Note(String);

impl Input for Note {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("note", text(0, 2000))?.or(String::new())?))
    }
}

pub async fn acknowledge(ctx: Ctx, user: Principal, note: Note, mut change: Change) -> Result<Written, Stop> {
    let mut alert = alert_row(&ctx, &user, &mut change).await?;
    let mut events = Vec::new();
    if alert.status == "open" {
        if !note.0.is_empty() {
            alert.note = Some(note.0);
        }
        let at: String = sqlx::query_scalar(concat!(
            "UPDATE oe_site_sensors_alert SET status = 'acknowledged', acknowledged_at = clock_timestamp(), \
             acknowledged_by = $1, note = $2, updated_at = clock_timestamp() WHERE id = $3 RETURNING ",
            moment!("acknowledged_at")
        ))
        .bind(&user.id)
        .bind(alert.note.as_deref())
        .bind(&alert.id.0)
        .fetch_one(change.db())
        .await?;
        alert.status = "acknowledged".to_owned();
        alert.acknowledged_at = Some(at);
        alert.acknowledged_by = Some(Id(user.id.clone()));
        events.push(Event {
            name: "site_sensors.alert.acknowledged",
            source_module: "site_sensors",
            object: format!("alert:{}", alert.id.0),
            data: json!({"alert_id": alert.id.0, "project_id": alert.project_id.0, "kind": alert.kind}),
        });
    }
    let reply = Reply::json(&alert)?;
    Ok(answer(change, reply, Events::Send(events)))
}

pub struct Links {
    diary: Option<String>,
    inspection: Option<String>,
    punch_item: Option<String>,
}

impl Input for Links {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            diary: fields.get("diary_id", id)?.optional(),
            inspection: fields.get("inspection_id", id)?.optional(),
            punch_item: fields.get("punch_item_id", id)?.optional(),
        })
    }
}

pub async fn link_alert(ctx: Ctx, user: Principal, links: Links, mut change: Change) -> Result<Written, Stop> {
    let mut alert = alert_row(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_site_sensors_alert");
    for (column, held, new) in [
        ("diary_id", &mut alert.diary_id, links.diary),
        ("inspection_id", &mut alert.inspection_id, links.inspection),
        ("punch_item_id", &mut alert.punch_item_id, links.punch_item),
    ] {
        if let Some(new) = new {
            if held.as_ref().is_none_or(|old| old.0 != new) {
                update.put(column, new.clone(), "");
            }
            *held = Some(Id(new));
        }
    }
    update.run(&alert.id.0, change.db()).await?;
    let reply = Reply::json(&alert)?;
    Ok(answer(change, reply, silent()))
}

// ── Readings ───────────────────────────────────────────────────────────────

/// `recorded_at` in the one spelling read here: a moment in UTC. Every other one is Python's.
fn recorded_at(ctx: &Ctx) -> Result<&str, Stop> {
    let sent = ask::required(ask::text(ctx, "recorded_at", 20, 32)?)?;
    let other = || Stop::Forward("a moment written another way");
    let local = sent.strip_suffix('Z').or_else(|| sent.strip_suffix("+00:00")).ok_or_else(other)?;
    let (date, time) = local.split_once('T').ok_or_else(other)?;
    let (clock, micros) = time.split_once('.').map_or((time, None), |(clock, micros)| (clock, Some(micros)));
    let digits = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
    let parts: Vec<&str> = clock.split(':').collect();
    let within = |part: &str, most: u32| part.len() == 2 && digits(part) && part.parse().is_ok_and(|n: u32| n <= most);
    let sound = day(date).is_some()
        && parts.len() == 3
        && within(parts[0], 23)
        && within(parts[1], 59)
        && within(parts[2], 59)
        && micros.is_none_or(|micros| micros.len() <= 6 && digits(micros));
    if sound { Ok(sent) } else { Err(other()) }
}

#[derive(FromRow)]
struct Reading {
    value: f64,
    source: String,
    entered_by: Option<String>,
    note: Option<String>,
    at: String,
}

/// The last raw reading becomes the last one of the device; without one the moment stays.
pub(crate) const REFRESH_LAST: &str = "UPDATE oe_site_sensors_device d SET last_seen_at = coalesce(l.recorded_at, d.last_seen_at), \
     last_value = l.value, updated_at = clock_timestamp() FROM (SELECT 1) one LEFT JOIN LATERAL (SELECT recorded_at, \
     value FROM oe_site_sensors_reading WHERE device_id = $1 ORDER BY recorded_at DESC LIMIT 1) l ON true \
     WHERE d.id = $1 AND (d.last_seen_at IS DISTINCT FROM coalesce(l.recorded_at, d.last_seen_at) \
     OR d.last_value IS DISTINCT FROM l.value)";

pub async fn delete_reading(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let sent = recorded_at(&ctx)?.to_owned();
    let device = ctx.id("device_id")?.to_owned();
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_site_sensors_device WHERE id = $1 FOR UPDATE")
            .bind(&device)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or(Stop::Forward("Python translates this refusal"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let reading: Option<Reading> = sqlx::query_as(concat!(
        "SELECT value, source, entered_by, note, ",
        iso!("recorded_at"),
        " AS at FROM oe_site_sensors_reading WHERE device_id = $1 AND recorded_at = $2::text::timestamptz"
    ))
    .bind(&device)
    .bind(&sent)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let reading = reading.ok_or(Stop::Forward("Python translates this refusal"))?;
    let editable = matches!(reading.source.as_str(), "manual" | "import");
    let allowed = reading.entered_by.as_deref() == Some(user.id.as_str()) || ctx.holds(&user, "site_sensors.manage")?;
    if !editable || !allowed {
        return Err(Stop::Forward("Python words why this reading stays"));
    }
    sqlx::query("DELETE FROM oe_site_sensors_reading WHERE device_id = $1 AND recorded_at = $2::text::timestamptz")
        .bind(&device)
        .bind(&sent)
        .execute(change.db())
        .await?;
    sqlx::query(
        "INSERT INTO oe_site_sensors_reading_audit (id, created_at, updated_at, device_id, recorded_at, action, \
         value_before, note, user_id) SELECT $1, now, now, $2, $3::text::timestamptz, 'delete', $4, $5, $6 \
         FROM clock_timestamp() now",
    )
    .bind(new_id())
    .bind(&device)
    .bind(&sent)
    .bind(reading.value)
    .bind(reading.note.unwrap_or_default())
    .bind(&user.id)
    .execute(change.db())
    .await?;
    sqlx::query(REFRESH_LAST).bind(&device).execute(change.db()).await?;
    let event = Event {
        name: "site_sensors.reading.changed",
        source_module: "site_sensors",
        object: format!("device:{device}"),
        data: json!({"device_id": device, "project_id": project, "recorded_at": reading.at, "action": "delete"}),
    };
    Ok(answer(change, Reply::empty(), Events::Send(vec![event])))
}

fn age(ctx: &Ctx) -> Result<i32, Stop> {
    let days = ask::whole(ctx, "older_than_days", 1, 3650)?.unwrap_or(30);
    i32::try_from(days).map_err(|_| Stop::Forward("too many days"))
}

/// Old device readings become hourly rows, in one statement.
const FOLD: &str = "WITH gone AS (DELETE FROM oe_site_sensors_reading \
     WHERE recorded_at < now() - make_interval(days => $1) AND source = 'device' \
     RETURNING device_id, recorded_at, value), \
     folded AS (INSERT INTO oe_site_sensors_reading_hourly AS h (device_id, hour, n, v_min, v_max, v_avg) \
     SELECT device_id, date_trunc('hour', recorded_at), count(*), min(value), max(value), avg(value) FROM gone \
     GROUP BY 1, 2 ON CONFLICT (device_id, hour) DO UPDATE SET n = h.n + excluded.n, \
     v_min = least(h.v_min, excluded.v_min), v_max = greatest(h.v_max, excluded.v_max), \
     v_avg = (h.v_avg * h.n + excluded.v_avg * excluded.n) / (h.n + excluded.n)) \
     SELECT count(*) FROM gone";

pub async fn downsample(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let folded: i64 = sqlx::query_scalar(FOLD).bind(age(&ctx)?).fetch_one(change.db()).await?;
    let reply = Reply::json(&json!({ "folded": folded }))?;
    Ok(answer(change, reply, silent()))
}
