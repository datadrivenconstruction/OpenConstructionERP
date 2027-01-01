//! The writes that other modules hear of: the anchor of a project, a tile job, a survey from a scan
//! and what was seen of an activity. Nothing in the platform listens inside the open transaction.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Money, Principal, Refusal, Reply, State, Stop,
    Written,
    body::{self, flag, id, one_of, text, whole},
    json, moment, new_id,
    num::Num,
    stored::{Id, Record, Stored, failed},
    text::day,
    write::Event,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::{
    ANCHORS, Anchor, JOBS, Job, may_see,
    surveys::{CAPTURE, OTHER, date},
    write_more::{
        SOURCE_KINDS, WRITE, altitude, amounted, bounded, dumped, held, latitude, line, longitude, region, stored,
        stripped_record, word,
    },
};

/// The rules of `geo_hub/validators.py`. Those a write can break here are checked one by one below.
const RULES: &str = "geo_hub_survey";
/// `WINDOW_MARGIN_DAYS`
const MARGIN: i32 = 30;
/// `ANCHOR_MISS_KM`
const MISS_KM: f64 = 5.0;
const WORDED: Stop = Stop::Forward("Python words the finding of a survey rule");

pub(crate) fn declare(module: Module) -> Module {
    let checked = |permission: &'static str| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    module
        .write_body("create_anchor", Method::POST, "/api/v1/geo-hub/anchors/", checked(WRITE), State::On, create_anchor)
        .write_body(
            "enqueue_tile_job",
            Method::POST,
            "/api/v1/geo-hub/tilesets/generate/",
            checked("geo_hub.job_run"),
            State::On,
            enqueue,
        )
        .write_body(
            "survey_from_scan",
            Method::POST,
            "/api/v1/geo-hub/surveys/from-scan",
            checked("geo_hub.create"),
            State::On,
            from_scan,
        )
        .write_body(
            "put_observation",
            Method::PUT,
            "/api/v1/geo-hub/surveys/{survey_id}/observations/{activity_id}",
            checked("geo_hub.update"),
            State::On,
            observe,
        )
}

fn told(change: Change, reply: Reply, events: Events) -> Written {
    change.done(reply, History::Silent("geo hub keeps no history"), events)
}

fn event(name: &'static str, kind: &str, id: &str, data: Value) -> Events {
    Events::Send(vec![Event { name, source_module: "geo_hub", object: format!("{kind}:{id}"), data }])
}

// The anchor.

struct NewAnchor {
    project: String,
    lat: Num,
    lon: Num,
    alt: Num,
    epsg: i32,
    region: Option<String>,
    address: Option<String>,
    accuracy: Option<Num>,
    metadata: Record,
}

impl Input for NewAnchor {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let epsg = |value: &Value| whole(1, 999_999)(value).and_then(|n| i32::try_from(n).ok());
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            lat: fields.get("lat", latitude)?.or(Num::ZERO)?,
            lon: fields.get("lon", longitude)?.or(Num::ZERO)?,
            alt: fields.get("alt", altitude)?.or(Num::ZERO)?,
            epsg: fields.get("epsg_code", epsg)?.or(4326)?,
            region: fields.get("region_code", region)?.optional(),
            address: fields.get("address", line(500))?.optional(),
            accuracy: fields.get("accuracy_m", bounded(6, 2, 0, 10_000))?.optional(),
            metadata: fields.get("metadata", stripped_record)?.or(Record::new())?,
        })
    }
}

/// A project has one anchor, a second one is laid over the first and nobody is told.
async fn create_anchor(ctx: Ctx, user: Principal, new: NewAnchor, mut change: Change) -> Result<Written, Stop> {
    const LAID: &str = "UPDATE oe_geo_hub_anchor SET lat = $2::text::numeric, lon = $3::text::numeric, \
         alt = $4::text::numeric, epsg_code = $5, region_code = $6, address = $7, accuracy_m = $8::text::numeric, \
         metadata = $9::text::json, updated_at = clock_timestamp() WHERE id = $1 AND (lat, lon, alt, epsg_code, \
         region_code, address, accuracy_m, metadata::jsonb) IS DISTINCT FROM ($2::text::numeric, $3::text::numeric, \
         $4::text::numeric, $5, $6, $7, $8::text::numeric, $9::text::jsonb)";
    const ADDED: &str = "INSERT INTO oe_geo_hub_anchor (id, created_at, updated_at, lat, lon, alt, epsg_code, \
         region_code, address, accuracy_m, metadata, project_id) SELECT $1, t, t, $2::text::numeric, \
         $3::text::numeric, $4::text::numeric, $5, $6, $7, $8::text::numeric, $9::text::json, $10 \
         FROM clock_timestamp() t";
    may_see(&ctx, &user, &new.project).await?;
    let found: Option<String> = sqlx::query_scalar("SELECT id FROM oe_geo_hub_anchor WHERE project_id = $1 FOR UPDATE")
        .bind(&new.project)
        .fetch_optional(change.db())
        .await?;
    let added = found.is_none();
    let id = found.unwrap_or_else(new_id);
    let write = sqlx::query(if added { ADDED } else { LAID })
        .bind(&id)
        .bind(new.lat.to_string())
        .bind(new.lon.to_string())
        .bind(new.alt.to_string())
        .bind(new.epsg)
        .bind(&new.region)
        .bind(&new.address)
        .bind(new.accuracy.map(|number| number.to_string()))
        .bind(dumped(&new.metadata));
    let write = if added { write.bind(&new.project) } else { write };
    write.execute(change.db()).await?;
    let mut row: Anchor = stored(&mut change, ANCHORS, &id).await?;
    if !added {
        return Ok(told(
            change,
            Reply::json(&row)?.created(),
            Events::Silent("an anchor that is overwritten is no new one"),
        ));
    }
    // A new record is answered with the values as they were sent.
    row.lat = amounted(new.lat)?;
    row.lon = amounted(new.lon)?;
    row.alt = amounted(new.alt)?;
    row.accuracy_m = new.accuracy.map(amounted).transpose()?;
    let data = json!({"anchor_id": id, "project_id": new.project, "lat": row.lat, "lon": row.lon});
    Ok(told(change, Reply::json(&row)?.created(), event("geo_hub.anchor.created", "anchor", &id, data)))
}

// Tile jobs.

struct NewJob {
    project: String,
    source_kind: String,
    source: String,
    force: bool,
}

impl Input for NewJob {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            source_kind: fields.get("source_kind", word(&SOURCE_KINDS))?.or("bim_model".into())?,
            source: fields.get("source_id", id)?.required()?,
            force: fields.get("force", flag)?.or(false)?,
        })
    }
}

/// Only the job is written here, the tiles are made by Python.
async fn enqueue(ctx: Ctx, user: Principal, new: NewJob, mut change: Change) -> Result<Written, Stop> {
    if ctx.state.settings.heavy_disabled != Some(false) {
        return Err(Stop::Forward("Python refuses the conversions on the public demo"));
    }
    may_see(&ctx, &user, &new.project).await?;
    let newest: Option<(String, String, Option<String>)> = sqlx::query_as(
        "SELECT id, status, tileset_json_uri FROM oe_geo_hub_tileset WHERE source_kind = $1 AND source_id = $2 \
         AND project_id = $3 ORDER BY created_at DESC LIMIT 1",
    )
    .bind(&new.source_kind)
    .bind(&new.source)
    .bind(&new.project)
    .fetch_optional(change.db())
    .await?;
    let ready = newest.filter(|(_, status, _)| status == "ready" && !new.force);
    let metadata = match &ready {
        Some((tileset, ..)) => json!({"reused": true, "tileset_id": tileset}),
        None => json!({"force": new.force}),
    };
    let reused = ready.is_some();
    let (tileset, uri) = ready.map_or((None, None), |(tileset, _, uri)| (Some(tileset), uri));
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_geo_hub_tile_job (id, created_at, updated_at, tileset_id, project_id, source_kind, source_id, \
         requested_by, state, progress_pct, started_at, completed_at, output_uri, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, CASE WHEN $7 THEN 'completed' ELSE 'queued' END, \
         CASE WHEN $7 THEN 100 ELSE 0 END, CASE WHEN $7 THEN t END, CASE WHEN $7 THEN t END, $8, $9::text::json \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&tileset)
    .bind(&new.project)
    .bind(&new.source_kind)
    .bind(&new.source)
    .bind(&user.id)
    .bind(reused)
    .bind(&uri)
    .bind(json::dumps(&metadata))
    .execute(change.db())
    .await?;
    let row: Job = stored(&mut change, JOBS, &id).await?;
    let mut reply = Reply::json(&row)?;
    reply.status = StatusCode::ACCEPTED;
    let events = if reused {
        Events::Silent("there is nothing to do for a job whose tiles are ready")
    } else {
        let data = json!({
            "job_id": id,
            "project_id": new.project,
            "source_kind": new.source_kind,
            "source_id": new.source,
        });
        event("geo_hub.tile_job.queued", "tile_job", &id, data)
    };
    Ok(told(change, reply, events))
}

// Surveys.

/// A day as a number and in ISO form.
type Day = (i32, String);

struct FromScan {
    scan: String,
    captured: Option<Day>,
    platform: String,
    name: Option<String>,
}

impl Input for FromScan {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let whole_day = |value: &Value| body::day(value).map(|day| (day.to_julian_day(), day.to_string()));
        Ok(Self {
            scan: fields.get("scan_id", id)?.required()?,
            captured: fields.get("captured_on", whole_day)?.optional(),
            platform: fields.get("platform", one_of(&["drone", "aircraft", "ground", "other"]))?.or("drone".into())?,
            name: fields.get("name", text(0, 255))?.optional(),
        })
    }
}

#[derive(FromRow)]
struct Scan {
    project: String,
    owner: String,
    metadata: String,
    made: String,
    today: String,
    starts: Option<String>,
    ends: Option<String>,
    south: Option<f64>,
    west: Option<f64>,
    north: Option<f64>,
    east: Option<f64>,
    lat: Option<f64>,
    lon: Option<f64>,
}

/// A day that Python has in a column or reads from a text, where `parse_date` may read more than this.
fn on(stored: &str) -> Result<Day, Stop> {
    let found = stored.trim().get(..10).and_then(day).ok_or(OTHER)?;
    Ok((found.to_julian_day(), found.to_string()))
}

impl Scan {
    fn metadata(&self) -> Result<Record, Stop> {
        match serde_json::from_str(&self.metadata).map_err(|_| OTHER)? {
            Value::Object(fields) => Ok(fields),
            Value::Null => Ok(Record::new()),
            _ => Err(OTHER),
        }
    }

    /// The text under the key. What is empty or nothing counts as absent.
    fn said<'a>(metadata: &'a Record, key: &str) -> Result<Option<&'a str>, Stop> {
        match metadata.get(key).filter(|value| json::truthy(value)) {
            None => Ok(None),
            Some(Value::String(text)) => Ok(Some(text)),
            Some(_) => Err(OTHER),
        }
    }

    /// Whether every survey rule passes for a point cloud of this day.
    fn passes(&self, captured: i32) -> Result<bool, Stop> {
        let starts = date(self.starts.as_deref())?;
        let ends = date(self.ends.as_deref())?;
        Ok(captured <= on(&self.today)?.0
            && starts.is_none_or(|day| captured >= day - MARGIN)
            && ends.is_none_or(|day| captured <= day + MARGIN)
            && self.distance().is_none_or(|km| km <= MISS_KM))
    }

    /// `bbox_distance_km` of the anchor, when both are known.
    fn distance(&self) -> Option<f64> {
        let (lat, lon) = (self.lat?, self.lon?);
        let near_lat = lat.max(self.south?).min(self.north?).to_radians();
        let east = (lon.max(self.west?).min(self.east?) - lon).to_radians();
        let lat = lat.to_radians();
        let half = ((near_lat - lat) / 2.0).sin().powi(2) + lat.cos() * near_lat.cos() * (east / 2.0).sin().powi(2);
        Some(2.0 * 6371.0088 * half.sqrt().min(1.0).asin())
    }
}

async fn from_scan(ctx: Ctx, user: Principal, new: FromScan, mut change: Change) -> Result<Written, Stop> {
    ctx.state.runs_as_shipped(RULES)?;
    let scan: Option<Scan> = sqlx::query_as(
        "SELECT s.project_id AS project, p.owner_id AS owner, COALESCE(s.scan_metadata::text, 'null') AS metadata, \
         to_char(s.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS made, \
         to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS today, \
         p.planned_start_date AS starts, p.planned_end_date AS ends, s.bbox_min_lat::float8 AS south, \
         s.bbox_min_lon::float8 AS west, s.bbox_max_lat::float8 AS north, s.bbox_max_lon::float8 AS east, \
         a.lat::float8 AS lat, a.lon::float8 AS lon FROM oe_pointcloud_scan_dataset s \
         JOIN oe_projects_project p ON p.id = s.project_id \
         LEFT JOIN oe_geo_hub_anchor a ON a.project_id = p.id WHERE s.id = $1",
    )
    .bind(&new.scan)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let scan = scan.ok_or_else(|| Stop::Refuse(Refusal::new(StatusCode::NOT_FOUND, "Scan not found")))?;
    may_see(&ctx, &user, &scan.project).await?;
    let metadata = scan.metadata()?;
    let mut captured = new.captured;
    for key in ["captured_on", "capture_date", "scan_date", "date"] {
        if captured.is_none() {
            captured = Scan::said(&metadata, key)?.map(on).transpose()?;
        }
    }
    let (number, captured) = match captured {
        Some(day) => day,
        None => on(&scan.made)?,
    };
    if !scan.passes(number)? {
        return Err(WORDED);
    }
    let name = match new.name.filter(|name| !name.is_empty()) {
        Some(name) => name,
        None => match Scan::said(&metadata, "name")? {
            Some(name) => name.chars().take(255).collect(),
            None => format!("Scan {}", new.scan.get(..8).ok_or(OTHER)?),
        },
    };
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_geo_survey_capture (id, created_at, updated_at, project_id, tenant_id, kind, platform, \
         captured_on, name, scan_id, crs_epsg, bbox_min_lat, bbox_min_lon, bbox_max_lat, bbox_max_lon, metadata, \
         created_by) SELECT $1, t, t, $2, $3, 'point_cloud', $4, $5::text::date, $6, s.id, s.crs_epsg, \
         s.bbox_min_lat, s.bbox_min_lon, s.bbox_max_lat, s.bbox_max_lon, '{}'::json, $7 \
         FROM oe_pointcloud_scan_dataset s, clock_timestamp() t WHERE s.id = $8",
    )
    .bind(&id)
    .bind(&scan.project)
    .bind(&scan.owner)
    .bind(&new.platform)
    .bind(&captured)
    .bind(&name)
    .bind(&user.id)
    .bind(&new.scan)
    .execute(change.db())
    .await?;
    let row: Stored<Value> = sqlx::query_scalar(CAPTURE).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    let data = json!({"survey_id": id, "project_id": scan.project, "kind": "point_cloud", "captured_on": captured});
    Ok(told(change, reply, event("geo_hub.survey.created", "survey", &id, data)))
}

struct Seen {
    pct: Num,
    note: String,
}

impl Input for Seen {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            pct: fields.get("observed_pct", bounded(5, 2, 0, 100))?.required()?,
            note: fields.get("note", text(0, 4000))?.or(String::new())?,
        })
    }
}

#[derive(Serialize, FromRow)]
struct Observation {
    id: Id,
    capture_id: Id,
    activity_id: Id,
    observed_pct: Money,
    note: String,
    confirmed_by: Option<Id>,
    confirmed_at: Option<String>,
}

macro_rules! shown {
    ($write:literal) => {
        concat!(
            $write,
            " RETURNING id, capture_id, activity_id, observed_pct, note, confirmed_by, ",
            moment!("confirmed_at"),
            " AS confirmed_at"
        )
    };
}

const SEEN: &str = shown!(
    "INSERT INTO oe_geo_survey_observation (id, created_at, updated_at, observed_pct, note, confirmed_by, \
     confirmed_at, capture_id, activity_id) SELECT $1, t, t, $2::text::numeric, $3, $4, t, $5, $6 \
     FROM clock_timestamp() t"
);
const SEEN_AGAIN: &str = shown!(
    "UPDATE oe_geo_survey_observation SET observed_pct = $2::text::numeric, note = $3, confirmed_by = $4, \
     confirmed_at = clock_timestamp(), updated_at = clock_timestamp() \
     WHERE id = $1 AND capture_id = $5 AND activity_id = $6"
);

async fn observe(ctx: Ctx, user: Principal, seen: Seen, mut change: Change) -> Result<Written, Stop> {
    const HELD: &str = "SELECT project_id FROM oe_geo_survey_capture WHERE id = $1 FOR UPDATE";
    ctx.state.runs_as_shipped(RULES)?;
    let capture = held(&ctx, &user, &mut change, "survey_id", HELD, "Survey not found").await?;
    let activity = ctx.id("activity_id")?;
    let project: Option<String> = sqlx::query_scalar(
        "SELECT s.project_id FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON s.id = a.schedule_id \
         JOIN oe_geo_survey_capture c ON c.project_id = s.project_id WHERE a.id = $1 AND c.id = $2",
    )
    .bind(activity)
    .bind(&capture)
    .fetch_optional(change.db())
    .await?;
    let project = project.ok_or(WORDED)?;
    let found: Option<String> = sqlx::query_scalar(
        "SELECT id FROM oe_geo_survey_observation WHERE capture_id = $1 AND activity_id = $2 FOR UPDATE",
    )
    .bind(&capture)
    .bind(activity)
    .fetch_optional(change.db())
    .await?;
    let added = found.is_none();
    let row: Observation = sqlx::query_as(if added { SEEN } else { SEEN_AGAIN })
        .bind(found.unwrap_or_else(new_id))
        .bind(seen.pct.to_string())
        .bind(&seen.note)
        .bind(&user.id)
        .bind(&capture)
        .bind(activity)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let data = json!({
        "survey_id": capture,
        "project_id": project,
        "activity_id": activity,
        "observed_pct": row.observed_pct,
    });
    let reply = Reply::json(&row)?;
    Ok(told(change, reply, event("geo_hub.survey.observation.updated", "survey", &capture, data)))
}
