//! The changes to site fences, clock settings, consent, stored positions and export profiles. None
//! of them keeps a history or tells anybody.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Field, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written, ask,
    body::{amount, flag, id, list, one_of, stripped, text, whole},
    json, new_id,
    num::Num,
    projects,
    stored::{Fraction, failed, plain},
    text::py_strip,
};
use serde_json::{Map, Value, json};

use crate::{CONSENT, ClockSettings, Consent, FENCE, FenceRow, PROFILE, Profile, SETTINGS, fence};

const FENCES_TABLE: &str = "oe_field_time_geofence";
const SETTINGS_TABLE: &str = "oe_field_time_clock_settings";
const PROFILES_TABLE: &str = "oe_field_time_payroll_profile";
const SHAPES: [&str; 2] = ["circle", "polygon"];

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("Python keeps none"), Events::Silent("nor publishes an event"))
}

pub(crate) fn refusal(status: StatusCode, detail: impl Into<Value>) -> Stop {
    Refusal::new(status, detail).into()
}

/// A field that may be left out but that takes no `null`.
fn kept<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Absent => Ok(None),
        Field::Is(value) => Ok(Some(value)),
        Field::Null => Err(Stop::Forward("a null for a column that takes none")),
    }
}

// ── Site fences ──────────────────────────────────────────────────────────────

/// `float` with bounds, of a number both sides write alike.
pub(crate) fn within(least: f64, most: f64) -> impl Fn(&Value) -> Option<f64> {
    move |value| value.as_f64().filter(|number| plain(*number) && (least..=most).contains(number))
}

pub(crate) fn latitude(value: &Value) -> Option<f64> {
    within(-90.0, 90.0)(value)
}

pub(crate) fn longitude(value: &Value) -> Option<f64> {
    within(-180.0, 180.0)(value)
}

fn radius(value: &Value) -> Option<f64> {
    within(0.0, 50_000.0)(value).filter(|metres| *metres > 0.0)
}

fn tolerance(value: &Value) -> Option<f64> {
    within(0.0, 5_000.0)(value)
}

fn corner(value: &Value) -> Option<(f64, f64)> {
    let [a, b] = value.as_array()?.as_slice() else { return None };
    let number = |value: &Value| value.as_f64().filter(|number| plain(*number));
    Some((number(a)?, number(b)?))
}

fn corners(value: &Value) -> Option<Vec<(f64, f64)>> {
    list(0, 500, corner)(value)
}

fn supervisors(value: &Value) -> Option<Vec<String>> {
    list(0, 50, id)(value)
}

/// The geometry a fence is left with.
struct Geometry<'a> {
    shape: &'a str,
    center: (Option<f64>, Option<f64>),
    radius: Option<f64>,
    polygon: &'a [(f64, f64)],
}

impl Geometry<'_> {
    fn usable(&self) -> Result<(), Stop> {
        let mut problems = Vec::new();
        if self.shape == "circle" {
            if self.center.0.is_none() || self.center.1.is_none() {
                problems.push("center_required");
            }
            if self.radius.is_none_or(|metres| metres <= 0.0) {
                problems.push("radius_positive");
            }
        } else {
            if self.polygon.len() < 3 {
                problems.push("polygon_min_points");
            }
            if self.polygon.iter().any(|(lat, lng)| !(-90.0..=90.0).contains(lat) || !(-180.0..=180.0).contains(lng)) {
                problems.push("polygon_out_of_range");
            }
        }
        if problems.is_empty() {
            return Ok(());
        }
        let detail = json!({
            "code": "geofence_invalid",
            "problems": problems,
            "message": "This site boundary cannot be used: a circle needs a centre and a radius, \
                        a polygon needs at least three points on the map.",
        });
        Err(refusal(StatusCode::UNPROCESSABLE_ENTITY, detail))
    }
}

/// A float as the text the database reads into its `NUMERIC` column, as Python's `Decimal(str(x))`.
fn digits(number: Option<f64>) -> Option<String> {
    number.map(|number| number.to_string())
}

/// The fence as stored, with the numbers that were sent in place of the rounded ones, which is what
/// the object Python answers with holds.
async fn fence_as_left(change: &mut Change, geofence: &str, sent: [Option<Option<f64>>; 4]) -> Result<Reply, Stop> {
    let row: FenceRow = sqlx::query_as(FENCE).bind(geofence).fetch_one(change.db()).await.map_err(failed)?;
    let mut answer = fence(row)?;
    let [lat, lng, radius, tolerance] = sent;
    if let Some(lat) = lat {
        answer.center_lat = lat.map(Fraction);
    }
    if let Some(lng) = lng {
        answer.center_lng = lng.map(Fraction);
    }
    if let Some(radius) = radius {
        answer.radius_m = radius.map(Fraction);
    }
    if let Some(Some(tolerance)) = tolerance {
        answer.tolerance_m = Fraction(tolerance);
    }
    Reply::json(&answer)
}

pub(crate) struct NewFence {
    project: String,
    name: String,
    shape: String,
    center_lat: Option<f64>,
    center_lng: Option<f64>,
    radius: Option<f64>,
    polygon: Vec<(f64, f64)>,
    tolerance: f64,
    supervisors: Vec<String>,
    cost_code: String,
    active: bool,
}

impl Input for NewFence {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("name", text(0, 200))?.or(String::new())?,
            shape: fields.get("shape", one_of(&SHAPES))?.or("circle".to_owned())?,
            center_lat: fields.get("center_lat", latitude)?.optional(),
            center_lng: fields.get("center_lng", longitude)?.optional(),
            radius: fields.get("radius_m", radius)?.optional(),
            polygon: fields.get("polygon", corners)?.or(Vec::new())?,
            tolerance: fields.get("tolerance_m", tolerance)?.or(0.0)?,
            supervisors: fields.get("supervisor_user_ids", supervisors)?.or(Vec::new())?,
            cost_code: fields.get("default_cost_code", text(0, 100))?.or(String::new())?,
            active: fields.get("active", flag)?.or(true)?,
        })
    }
}

pub(crate) async fn create_geofence(
    _: Ctx,
    user: Principal,
    new: NewFence,
    mut change: Change,
) -> Result<Written, Stop> {
    let center = (new.center_lat, new.center_lng);
    Geometry { shape: &new.shape, center, radius: new.radius, polygon: &new.polygon }.usable()?;
    let name = Some(py_strip(&new.name)).filter(|name| !name.is_empty()).unwrap_or("Site").to_owned();
    let geofence = new_id();
    sqlx::query(
        "INSERT INTO oe_field_time_geofence (id, created_at, updated_at, project_id, name, shape, center_lat, \
         center_lng, radius_m, polygon, tolerance_m, supervisor_user_ids, default_cost_code, active, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6::text::numeric, $7::text::numeric, $8::text::json, \
         $9::text::numeric, $10::text::json, $11, $12, $13 FROM clock_timestamp() t",
    )
    .bind(&geofence)
    .bind(&new.project)
    .bind(&name)
    .bind(&new.shape)
    .bind(digits(new.center_lat))
    .bind(digits(new.center_lng))
    .bind(digits(new.radius))
    .bind(json::dumps(&json!(new.polygon)))
    .bind(new.tolerance.to_string())
    .bind(json::dumps(&json!(new.supervisors)))
    .bind(py_strip(&new.cost_code))
    .bind(new.active)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let sent = [Some(new.center_lat), Some(new.center_lng), Some(new.radius), Some(Some(new.tolerance))];
    let reply = fence_as_left(&mut change, &geofence, sent).await?.created();
    Ok(done(change, reply))
}

pub(crate) struct FenceChange {
    name: Option<String>,
    shape: Option<String>,
    center_lat: Option<Option<f64>>,
    center_lng: Option<Option<f64>>,
    radius: Option<Option<f64>>,
    polygon: Option<Vec<(f64, f64)>>,
    tolerance: Option<f64>,
    supervisors: Option<Vec<String>>,
    cost_code: Option<String>,
    active: Option<bool>,
}

impl Input for FenceChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", text(0, 200))?.optional(),
            shape: fields.get("shape", one_of(&SHAPES))?.optional(),
            center_lat: fields.get("center_lat", latitude)?.sent(),
            center_lng: fields.get("center_lng", longitude)?.sent(),
            radius: fields.get("radius_m", radius)?.sent(),
            // A `null` empties the two lists.
            polygon: fields.get("polygon", corners)?.sent().map(Option::unwrap_or_default),
            tolerance: kept(fields.get("tolerance_m", tolerance)?)?,
            supervisors: fields.get("supervisor_user_ids", supervisors)?.sent().map(Option::unwrap_or_default),
            cost_code: fields.get("default_cost_code", text(0, 100))?.optional(),
            active: fields.get("active", flag)?.optional(),
        })
    }
}

#[derive(sqlx::FromRow)]
struct StoredFence {
    project_id: String,
    name: String,
    shape: String,
    center_lat: Option<String>,
    center_lng: Option<String>,
    radius_m: Option<String>,
    polygon: String,
    tolerance_m: String,
    supervisor_user_ids: String,
    default_cost_code: String,
    active: bool,
}

fn gone_fence() -> Stop {
    let detail = "This site geofence does not exist or has been removed. Refresh the page and try again.";
    refusal(StatusCode::NOT_FOUND, detail)
}

/// The fence, once the caller may open its project.
async fn stored_fence(ctx: &Ctx, user: &Principal, change: &mut Change, geofence: &str) -> Result<StoredFence, Stop> {
    let row: Option<StoredFence> = sqlx::query_as(
        "SELECT project_id, name, shape, center_lat::text AS center_lat, center_lng::text AS center_lng, \
         radius_m::text AS radius_m, COALESCE(NULLIF(polygon::text, 'null'), '[]') AS polygon, \
         tolerance_m::text AS tolerance_m, \
         COALESCE(NULLIF(supervisor_user_ids::text, 'null'), '[]') AS supervisor_user_ids, default_cost_code, active \
         FROM oe_field_time_geofence WHERE id = $1 FOR UPDATE",
    )
    .bind(geofence)
    .fetch_optional(change.db())
    .await?;
    let row = row.ok_or_else(gone_fence)?;
    projects::check(&ctx.pool, &row.project_id, user, Rule::Shared).await?;
    Ok(row)
}

fn number(stored: &str) -> Result<Num, Stop> {
    Num::read(stored)?.ok_or(Stop::Forward("a stored number of another shape"))
}

/// The value a column is left with, set when it is another one than the stored.
fn merged(
    update: &mut Update,
    column: &'static str,
    stored: Option<&str>,
    sent: Option<Option<f64>>,
) -> Result<Option<f64>, Stop> {
    let held = stored.map(|text| text.parse().map_err(|_| Stop::Forward("a stored number of another shape")));
    let Some(new) = sent else { return held.transpose() };
    let same = match (stored, new) {
        (Some(old), Some(new)) => number(old)?.compare(Num::of_float(new)?)?.is_eq(),
        (None, None) => true,
        _ => false,
    };
    if !same {
        update.put(column, digits(new), "::text::numeric");
    }
    Ok(new)
}

pub(crate) async fn update_geofence(
    ctx: Ctx,
    user: Principal,
    new: FenceChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let geofence = ctx.id("geofence_id")?;
    let old = stored_fence(&ctx, &user, &mut change, geofence).await?;
    let mut update = Update::new(FENCES_TABLE);
    let lat = merged(&mut update, "center_lat", old.center_lat.as_deref(), new.center_lat)?;
    let lng = merged(&mut update, "center_lng", old.center_lng.as_deref(), new.center_lng)?;
    let metres = merged(&mut update, "radius_m", old.radius_m.as_deref(), new.radius)?;
    merged(&mut update, "tolerance_m", Some(&old.tolerance_m), new.tolerance.map(Some))?;
    let stored: Vec<(f64, f64)> =
        serde_json::from_str(&old.polygon).map_err(|_| Stop::Forward("a fence of another shape"))?;
    let polygon = new.polygon.as_ref().unwrap_or(&stored);
    if *polygon != stored {
        update.put("polygon", json::dumps(&json!(polygon)), "::text::json");
    }
    if let Some(ids) = new.supervisors {
        let stored = json::list(&old.supervisor_user_ids)?;
        if Value::Array(stored) != json!(ids) {
            update.put("supervisor_user_ids", json::dumps(&json!(ids)), "::text::json");
        }
    }
    if let Some(name) = new.name {
        update.set("name", &old.name, py_strip(&name).to_owned());
    }
    let shape = new.shape.unwrap_or_else(|| old.shape.clone());
    update.set("shape", &old.shape, shape.clone());
    if let Some(code) = new.cost_code {
        update.set("default_cost_code", &old.default_cost_code, py_strip(&code).to_owned());
    }
    if let Some(active) = new.active {
        update.set("active", &old.active, active);
    }
    Geometry { shape: &shape, center: (lat, lng), radius: metres, polygon }.usable()?;
    update.run(geofence, change.db()).await?;
    let sent = [new.center_lat, new.center_lng, new.radius, new.tolerance.map(Some)];
    let reply = fence_as_left(&mut change, geofence, sent).await?;
    Ok(done(change, reply))
}

pub(crate) async fn delete_geofence(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let geofence = ctx.id("geofence_id")?;
    stored_fence(&ctx, &user, &mut change, geofence).await?;
    // Past clocks lose the reference and keep their verdict, as the database is told to.
    sqlx::query("DELETE FROM oe_field_time_geofence WHERE id = $1").bind(geofence).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

// ── Clock settings, consent and stored positions ─────────────────────────────

pub(crate) struct NewSettings {
    project: String,
    enabled: bool,
    retention: i64,
    pause: i64,
}

impl Input for NewSettings {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            enabled: fields.get("enabled", flag)?.or(true)?,
            retention: fields.get("retention_days", whole(1, 3650))?.or(90)?,
            pause: fields.get("default_break_minutes", whole(0, 240))?.or(0)?,
        })
    }
}

#[derive(sqlx::FromRow)]
struct StoredSettings {
    id: String,
    enabled: bool,
    retention_days: i32,
    default_break_minutes: i32,
}

pub(crate) async fn put_clock_settings(
    _: Ctx,
    _: Principal,
    new: NewSettings,
    mut change: Change,
) -> Result<Written, Stop> {
    let out_of_range = |_| Stop::Forward("a number out of range");
    let retention = i32::try_from(new.retention).map_err(out_of_range)?;
    let pause = i32::try_from(new.pause).map_err(out_of_range)?;
    sqlx::query(
        "INSERT INTO oe_field_time_clock_settings (id, created_at, updated_at, project_id, enabled, \
         retention_days, default_break_minutes, consent_text_version) \
         SELECT $1, t, t, $2, $3, $4, $5, '1' FROM clock_timestamp() t ON CONFLICT (project_id) DO NOTHING",
    )
    .bind(new_id())
    .bind(&new.project)
    .bind(new.enabled)
    .bind(retention)
    .bind(pause)
    .execute(change.db())
    .await?;
    let old: StoredSettings = sqlx::query_as(
        "SELECT id, enabled, retention_days, default_break_minutes \
         FROM oe_field_time_clock_settings WHERE project_id = $1 FOR UPDATE",
    )
    .bind(&new.project)
    .fetch_one(change.db())
    .await?;
    let mut update = Update::new(SETTINGS_TABLE);
    update.set("enabled", &old.enabled, new.enabled);
    update.set("retention_days", &old.retention_days, retention);
    update.set("default_break_minutes", &old.default_break_minutes, pause);
    update.run(&old.id, change.db()).await?;
    let row: ClockSettings =
        sqlx::query_as(SETTINGS).bind(&new.project).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

pub(crate) struct NewConsent {
    project: String,
    resource: String,
    granted: bool,
    version: String,
}

impl Input for NewConsent {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            resource: fields.get("resource_id", id)?.required()?,
            granted: fields.get("granted", flag)?.required()?,
            version: fields.get("text_version", text(0, 20))?.or("1".to_owned())?,
        })
    }
}

pub(crate) async fn set_clock_consent(
    _: Ctx,
    user: Principal,
    new: NewConsent,
    mut change: Change,
) -> Result<Written, Stop> {
    let worker: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_resources_resource WHERE id = $1")
        .bind(&new.resource)
        .fetch_optional(change.db())
        .await?;
    if worker.is_none() {
        return Err(Stop::Forward("a worker that the database refuses"));
    }
    sqlx::query(
        "INSERT INTO oe_field_time_clock_consent (id, created_at, updated_at, project_id, resource_id, granted, \
         text_version) SELECT $1, t, t, $2, $3, false, '1' FROM clock_timestamp() t \
         ON CONFLICT (project_id, resource_id) DO NOTHING",
    )
    .bind(new_id())
    .bind(&new.project)
    .bind(&new.resource)
    .execute(change.db())
    .await?;
    let consent: String = sqlx::query_scalar(
        "SELECT id FROM oe_field_time_clock_consent WHERE project_id = $1 AND resource_id = $2 FOR UPDATE",
    )
    .bind(&new.project)
    .bind(&new.resource)
    .fetch_one(change.db())
    .await?;
    // The time of the consent moves every time, so the row always changes.
    let statement = if new.granted {
        "UPDATE oe_field_time_clock_consent SET granted = true, text_version = $2, recorded_by = $3, \
         granted_at = clock_timestamp(), withdrawn_at = NULL, updated_at = clock_timestamp() WHERE id = $1"
    } else {
        "UPDATE oe_field_time_clock_consent SET granted = false, text_version = $2, recorded_by = $3, \
         withdrawn_at = clock_timestamp(), updated_at = clock_timestamp() WHERE id = $1"
    };
    sqlx::query(statement).bind(&consent).bind(&new.version).bind(&user.id).execute(change.db()).await?;
    if !new.granted {
        sqlx::query(
            "UPDATE oe_field_time_clock_event SET latitude = NULL, longitude = NULL, accuracy_m = NULL, \
             position_purged_at = clock_timestamp(), updated_at = clock_timestamp() \
             WHERE project_id = $1 AND resource_id = $2 AND position_purged_at IS NULL",
        )
        .bind(&new.project)
        .bind(&new.resource)
        .execute(change.db())
        .await?;
    }
    let row: Consent =
        sqlx::query_as(CONSENT).bind(&new.project).bind(&new.resource).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

/// The start of the day that lies the retention window of the project `$1` behind today, in UTC.
macro_rules! cutoff {
    () => {
        "(((now() AT TIME ZONE 'UTC')::date - GREATEST(1, LEAST(3650, COALESCE( \
         (SELECT retention_days FROM oe_field_time_clock_settings WHERE project_id = $1), 90))))::timestamp \
         AT TIME ZONE 'UTC')"
    };
}
pub(crate) use cutoff;

/// Erase the positions captured before that day.
pub(crate) const PURGE: &str = concat!(
    "UPDATE oe_field_time_clock_event SET latitude = NULL, longitude = NULL, accuracy_m = NULL, \
     position_purged_at = clock_timestamp(), updated_at = clock_timestamp() \
     WHERE project_id = $1 AND position_purged_at IS NULL AND occurred_at < ",
    cutoff!()
);

pub(crate) async fn purge_clock_positions(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let purged = sqlx::query(PURGE).bind(project).execute(change.db()).await?.rows_affected();
    let reply = Reply::json(&json!({ "purged": purged }))?;
    Ok(done(change, reply))
}

/// What the query of the purge must hold before the project is looked at.
pub(crate) fn purge_query(ctx: &Ctx) -> Result<(), Stop> {
    ask::required(ask::id(ctx, "project_id")?).map(drop)
}

// ── Export profiles ──────────────────────────────────────────────────────────

/// One column of a layout, its texts as sent.
fn column(value: &Value) -> Option<Value> {
    let fields = Fields::of(value)?;
    let read = |name: &str, most| fields.get(name, text(0, most)).and_then(|field| field.or(String::new())).ok();
    Some(json!({ "header": read("header", 100)?, "source": read("source", 30)?, "constant": read("constant", 100)? }))
}

fn columns(value: &Value) -> Option<Vec<Value>> {
    list(0, 30, column)(value)
}

/// `dict[str, str]` of a schema that strips its texts. A key that stripping would change is Python's.
fn pay_codes(value: &Value) -> Option<Map<String, Value>> {
    let entry = |(key, value): (&String, &Value)| {
        let value = stripped(0, usize::MAX)(value)?;
        (key.trim() == key && py_strip(key) == key).then(|| (key.clone(), Value::String(value)))
    };
    value.as_object()?.iter().map(entry).collect()
}

/// `Decimal | None` above nothing and up to a day.
fn threshold(value: &Value) -> Option<Num> {
    let day = Num::new(24, 0);
    amount(value)
        .filter(|hours| !hours.is_negative() && !hours.is_zero() && hours.compare(day).is_ok_and(|order| order.is_le()))
}

/// The layout as `ProfileConfig.model_dump(mode="json")` writes it, in the order of its fields.
fn config(value: &Value) -> Option<Map<String, Value>> {
    let fields = Fields::of(value)?;
    let line = |name: &str, most, least, default: &str| {
        let field = fields.get(name, stripped(least, most)).ok()?;
        field.or(default.to_owned()).ok()
    };
    let one = |name: &str, allowed: &[&str], default: &str| {
        let field = fields.get(name, one_of(allowed)).ok()?;
        field.or(default.to_owned()).ok()
    };
    let yes = |name: &str, default| fields.get(name, flag).and_then(|field| field.or(default)).ok();
    let mut config = Map::new();
    let mut put = |name: &str, value: Value| config.insert(name.to_owned(), value);
    put("columns", Value::Array(fields.get("columns", columns).ok()?.or(Vec::new()).ok()?));
    put("delimiter", json!(line("delimiter", 1, 1, ";")?));
    put("decimal", json!(one("decimal", &[".", ","], ",")?));
    put("date_format", json!(line("date_format", 30, 0, "DD.MM.YYYY")?));
    put("encoding", json!(one("encoding", &["utf-8", "utf-8-sig", "cp1252", "latin-1"], "utf-8")?));
    put("grouping", json!(one("grouping", &["day", "week"], "day")?));
    put("week_start", json!(fields.get("week_start", whole(0, 6)).ok()?.or(0).ok()?));
    put("include_daywork", json!(yes("include_daywork", true)?));
    put("include_header", json!(yes("include_header", true)?));
    put("fallback_to_code", json!(yes("fallback_to_code", false)?));
    let hours = fields.get("day_threshold", threshold).ok()?.optional();
    put("day_threshold", json!(hours.map(|hours| hours.to_string())));
    put("pay_codes", Value::Object(fields.get("pay_codes", pay_codes).ok()?.or(Map::new()).ok()?));
    Some(config)
}

pub(crate) struct NewProfile {
    name: String,
    legal_entity: Option<String>,
    sample: bool,
    config: Map<String, Value>,
}

impl Input for NewProfile {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let defaults = config(&json!({})).ok_or(Stop::Forward("a layout that cannot be read"))?;
        Ok(Self {
            name: fields.get("name", stripped(1, 200))?.required()?,
            legal_entity: fields.get("legal_entity_id", id)?.optional(),
            sample: fields.get("is_sample", flag)?.or(false)?,
            config: fields.get("config", config)?.or(defaults)?,
        })
    }
}

/// Refuse a name that another profile has.
async fn free(change: &mut Change, name: &str, own: Option<&str>) -> Result<(), Stop> {
    let holder: Option<String> = sqlx::query_scalar("SELECT id FROM oe_field_time_payroll_profile WHERE name = $1")
        .bind(name)
        .fetch_optional(change.db())
        .await?;
    if holder.is_some() && holder.as_deref() != own {
        return Err(refusal(StatusCode::CONFLICT, format!("A profile named '{name}' already exists")));
    }
    Ok(())
}

async fn profile_as_left(change: &mut Change, profile: &str) -> Result<Reply, Stop> {
    let row: Profile = sqlx::query_as(PROFILE).bind(profile).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&row)
}

pub(crate) async fn create_profile(_: Ctx, _: Principal, new: NewProfile, mut change: Change) -> Result<Written, Stop> {
    free(&mut change, &new.name, None).await?;
    let profile = new_id();
    let made = sqlx::query(
        "INSERT INTO oe_field_time_payroll_profile (id, created_at, updated_at, name, legal_entity_id, is_sample, \
         config) SELECT $1, t, t, $2, $3, $4, $5::text::json FROM clock_timestamp() t ON CONFLICT (name) DO NOTHING",
    )
    .bind(&profile)
    .bind(&new.name)
    .bind(&new.legal_entity)
    .bind(new.sample)
    .bind(json::dumps(&Value::Object(new.config.clone())))
    .execute(change.db())
    .await?;
    if made.rows_affected() == 0 {
        return Err(Stop::Forward("a name taken meanwhile"));
    }
    let reply = profile_as_left(&mut change, &profile).await?.ordered_as(&new.config)?.created();
    Ok(done(change, reply))
}

#[derive(sqlx::FromRow)]
struct StoredProfile {
    name: String,
    legal_entity_id: Option<String>,
    is_sample: bool,
    config: String,
}

async fn stored_profile(change: &mut Change, profile: &str) -> Result<StoredProfile, Stop> {
    let row: Option<StoredProfile> = sqlx::query_as(
        "SELECT name, legal_entity_id, is_sample, config::text AS config \
         FROM oe_field_time_payroll_profile WHERE id = $1 FOR UPDATE",
    )
    .bind(profile)
    .fetch_optional(change.db())
    .await?;
    row.ok_or_else(|| refusal(StatusCode::NOT_FOUND, "Export profile not found"))
}

pub(crate) async fn update_profile(
    ctx: Ctx,
    _: Principal,
    new: NewProfile,
    mut change: Change,
) -> Result<Written, Stop> {
    let profile = ctx.id("profile_id")?;
    // A taken name is refused before an unknown profile.
    free(&mut change, &new.name, Some(profile)).await?;
    let old = stored_profile(&mut change, profile).await?;
    let mut update = Update::new(PROFILES_TABLE);
    update.set("name", &old.name, new.name);
    update.set("legal_entity_id", &old.legal_entity_id, new.legal_entity);
    update.set("is_sample", &old.is_sample, false);
    let stored = Value::Object(json::record(&old.config)?);
    let config = Value::Object(new.config);
    let written = config.clone();
    if stored != config {
        update.put("config", json::dumps(&config), "::text::json");
    }
    update.run(profile, change.db()).await?;
    let reply = profile_as_left(&mut change, profile).await?.ordered_as(&written)?;
    Ok(done(change, reply))
}

pub(crate) async fn delete_profile(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let profile = ctx.id("profile_id")?;
    stored_profile(&mut change, profile).await?;
    sqlx::query("DELETE FROM oe_field_time_payroll_profile WHERE id = $1").bind(profile).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}
