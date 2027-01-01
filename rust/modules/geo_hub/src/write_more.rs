//! Creating, changing and removing anchors, tilesets, imagery, viewpoints and overlays, and
//! cancelling a tile job. The module keeps no history of these.
//!
//! A change answers with the record as it was read, under the values as they were sent.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Field, Fields, History, Input, Module, Money, Principal, Refusal, Reply, Rule, State,
    Stop, Update, Written,
    body::{amount, decimal, flag, id, record, stripped, whole},
    json, new_id,
    num::Num,
    projects,
    stored::{Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, Postgres, QueryBuilder, postgres::PgRow};

use crate::{
    ANCHORS, Anchor, IMAGERY, Imagery, JOBS, Job, OVERLAYS, Overlay, RASTERS, Raster, TILESETS, Tileset, VIEWPOINTS,
    Viewpoint, may_see,
};

pub(crate) const WRITE: &str = "geo_hub.write";
const DELETE: &str = "geo_hub.delete";

const PROVIDERS: [&str; 5] = ["osm", "bing", "wms", "wmts", "custom"];
pub(crate) const SOURCE_KINDS: [&str; 6] =
    ["bim_model", "federation", "development", "upload", "point_cloud", "photogrammetry"];
const TILE_FORMATS: [&str; 5] = ["b3dm", "i3dm", "pnts", "cmpt", "copc"];
const TILESET_STATUSES: [&str; 5] = ["draft", "generating", "ready", "failed", "obsolete"];
const OVERLAY_KINDS: [&str; 12] = [
    "boundary",
    "survey",
    "contour",
    "drone_photo",
    "site_plan",
    "easement",
    "flood_zone",
    "clash_marker",
    "incident",
    "field_report",
    "risk_zone",
    "ncr",
];
/// The collection Python stores for an overlay without features.
const NO_FEATURES: &str = r#"{"type": "FeatureCollection", "features": []}"#;

pub(crate) fn declare(module: Module) -> Module {
    let checked = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record or of the body",
    };
    module
        .write_body(
            "update_anchor",
            Method::PATCH,
            "/api/v1/geo-hub/anchors/{anchor_id}",
            checked(WRITE),
            State::On,
            update_anchor,
        )
        .write(
            "delete_anchor",
            Method::DELETE,
            "/api/v1/geo-hub/anchors/{anchor_id}",
            checked(DELETE),
            State::On,
            delete_anchor,
        )
        .write_body(
            "create_tileset",
            Method::POST,
            "/api/v1/geo-hub/tilesets/",
            checked(WRITE),
            State::On,
            create_tileset,
        )
        .write_body(
            "update_tileset",
            Method::PATCH,
            "/api/v1/geo-hub/tilesets/{tileset_id}",
            checked(WRITE),
            State::On,
            update_tileset,
        )
        .write(
            "cancel_tile_job",
            Method::POST,
            "/api/v1/geo-hub/jobs/{job_id}/cancel",
            checked("geo_hub.job_run"),
            State::On,
            cancel_tile_job,
        )
        .write_body(
            "create_imagery_layer",
            Method::POST,
            "/api/v1/geo-hub/imagery-layers/",
            checked(WRITE),
            State::On,
            create_imagery,
        )
        .write_body(
            "update_imagery_layer",
            Method::PATCH,
            "/api/v1/geo-hub/imagery-layers/{layer_id}",
            checked(WRITE),
            State::On,
            update_imagery,
        )
        .write(
            "delete_imagery_layer",
            Method::DELETE,
            "/api/v1/geo-hub/imagery-layers/{layer_id}",
            checked(DELETE),
            State::On,
            delete_imagery,
        )
        .write_body(
            "create_viewpoint",
            Method::POST,
            "/api/v1/geo-hub/viewpoints/",
            checked(WRITE),
            State::On,
            create_viewpoint,
        )
        .write_body(
            "update_viewpoint",
            Method::PATCH,
            "/api/v1/geo-hub/viewpoints/{vp_id}",
            checked(WRITE),
            State::On,
            update_viewpoint,
        )
        .write(
            "delete_viewpoint",
            Method::DELETE,
            "/api/v1/geo-hub/viewpoints/{vp_id}",
            checked(DELETE),
            State::On,
            delete_viewpoint,
        )
        .write_body(
            "create_overlay",
            Method::POST,
            "/api/v1/geo-hub/overlays/",
            checked(WRITE),
            State::On,
            create_overlay,
        )
        .write_body(
            "update_overlay",
            Method::PATCH,
            "/api/v1/geo-hub/overlays/{overlay_id}",
            checked(WRITE),
            State::On,
            update_overlay,
        )
        .write(
            "delete_overlay",
            Method::DELETE,
            "/api/v1/geo-hub/overlays/{overlay_id}",
            checked(DELETE),
            State::On,
            delete_overlay,
        )
        .write_body(
            "update_raster_overlay",
            Method::PATCH,
            "/api/v1/geo-hub/raster-overlays/{overlay_id}",
            checked(WRITE),
            State::On,
            update_raster,
        )
        .write(
            "delete_raster_overlay",
            Method::DELETE,
            "/api/v1/geo-hub/raster-overlays/{overlay_id}",
            // Python asks for the right only after it has found the overlay.
            Access::NoProject { permission: None, reason: "the handler checks the project, then the right" },
            State::On,
            delete_raster,
        )
}

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("geo hub keeps no history"), Events::Silent("and these publish no event"))
}

// The fields.

/// `str` of a schema that strips: the length is that of the stripped text.
pub(crate) fn line(most: usize) -> impl Fn(&Value) -> Option<String> {
    move |value| stripped(0, most)(value)
}

/// A stripped text that is one of the words of the pattern.
pub(crate) fn word(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| stripped(0, usize::MAX)(value).filter(|text| allowed.contains(&text.as_str()))
}

pub(crate) fn stripped_record(value: &Value) -> Option<Record> {
    record(value).filter(|fields| fields.keys().all(|key| key.trim() == key))
}

/// A bounded decimal of `digits` and `places`, from `-below` to `above`. The number that is sent and
/// the rounded one both have to be inside, what rounds across a bound goes to Python.
pub(crate) fn bounded(digits: u32, places: u32, below: u128, above: u128) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        let inside = |number: &Num| {
            let bound = if number.is_negative() { below } else { above };
            number.abs().compare(Num::new(bound, 0)).is_ok_and(std::cmp::Ordering::is_le)
        };
        amount(value).filter(inside)?;
        decimal(digits, places)(value).filter(inside)
    }
}

pub(crate) fn latitude(value: &Value) -> Option<Num> {
    bounded(10, 7, 90, 90)(value)
}

pub(crate) fn longitude(value: &Value) -> Option<Num> {
    bounded(10, 7, 180, 180)(value)
}

pub(crate) fn altitude(value: &Value) -> Option<Num> {
    decimal(8, 2)(value)
}

fn count(value: &Value) -> Option<i64> {
    whole(0, i64::from(i32::MAX))(value)
}

/// `^[A-Z]{2}(-[A-Z0-9]{1,3})?$`
pub(crate) fn region(value: &Value) -> Option<String> {
    stripped(0, 8)(value).filter(|text| {
        let (country, part) = match text.split_once('-') {
            Some((country, part)) => (country, Some(part)),
            None => (text.as_str(), None),
        };
        country.len() == 2
            && country.bytes().all(|b| b.is_ascii_uppercase())
            && part.is_none_or(|part| {
                (1..=3).contains(&part.len()) && part.bytes().all(|b| b.is_ascii_uppercase() || b.is_ascii_digit())
            })
    })
}

/// A change of a column that cannot be empty. Python lets a `null` through to the database.
fn filled<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field.sent() {
        Some(None) => Err(Stop::Forward("a null the column does not take")),
        sent => Ok(sent.flatten()),
    }
}

pub(crate) fn amounted(number: Num) -> Result<Money, Stop> {
    number.to_string().parse().map(Money).map_err(|_| Stop::Forward("an amount with more digits than are kept here"))
}

pub(crate) fn dumped(fields: &Record) -> String {
    json::dumps(&Value::Object(fields.clone()))
}

// The rows.

pub(crate) async fn stored<T>(change: &mut Change, select: &'static str, id: &str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    let mut query = QueryBuilder::<Postgres>::new(select);
    query.push("WHERE t.id = ").push_bind(id.to_owned());
    query.build_query_as().fetch_one(change.db()).await.map_err(failed)
}

/// The record of the path, locked, if the user may see its project. `lock` names its project. Python
/// says `missing` both for a record it has not and for one of a project that is not the user's.
pub(crate) async fn held(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    param: &'static str,
    lock: &'static str,
    missing: &'static str,
) -> Result<String, Stop> {
    let gone = || Stop::Refuse(Refusal::new(StatusCode::NOT_FOUND, missing));
    let id = ctx.id(param)?.to_owned();
    let project: Option<String> =
        sqlx::query_scalar(lock).bind(&id).fetch_optional(change.db()).await.map_err(failed)?;
    let project = project.ok_or_else(gone)?;
    if !user.is_admin() {
        match projects::check(&ctx.pool, &project, user, Rule::Shared).await {
            Err(Stop::Refuse(_)) => return Err(gone()),
            other => other?,
        }
    }
    Ok(id)
}

async fn remove(change: &mut Change, sql: &'static str, id: &str) -> Result<(), Stop> {
    sqlx::query(sql).bind(id).execute(change.db()).await?;
    Ok(())
}

async fn answered<T: Serialize>(
    mut change: Change,
    update: Update,
    mut row: T,
    id: &str,
    updated_at: fn(&mut T) -> &mut String,
) -> Result<Written, Stop> {
    if let Some(at) = update.run(id, change.db()).await? {
        *updated_at(&mut row) = at;
    }
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

fn created<T: Serialize>(change: Change, row: &T) -> Result<Written, Stop> {
    let reply = Reply::json(row)?.created();
    Ok(done(change, reply))
}

fn keep(update: &mut Update, column: &'static str, sent: Option<String>, shown: &mut String) {
    if let Some(value) = sent {
        shown.clone_from(&value);
        update.put(column, value, "");
    }
}

fn keep_or_clear(update: &mut Update, column: &'static str, sent: Option<Option<String>>, shown: &mut Option<String>) {
    if let Some(value) = sent {
        shown.clone_from(&value);
        update.put(column, value, "");
    }
}

fn keep_flag(update: &mut Update, column: &'static str, sent: Option<bool>, shown: &mut bool) {
    if let Some(value) = sent {
        *shown = value;
        update.put(column, value, "");
    }
}

fn keep_amount(update: &mut Update, column: &'static str, sent: Option<Num>, shown: &mut Money) -> Result<(), Stop> {
    if let Some(value) = sent {
        *shown = amounted(value)?;
        update.put(column, value.to_string(), "::text::numeric");
    }
    Ok(())
}

fn keep_record(update: &mut Update, column: &'static str, sent: Option<Record>, shown: &mut Stored<Record>) {
    if let Some(value) = sent {
        update.put(column, dumped(&value), "::text::json");
        shown.0 = value;
    }
}

/// The stored metadata with the sent keys on top.
fn keep_meta(update: &mut Update, sent: Option<Record>, shown: &mut Stored<Record>) {
    if let Some(sent) = sent {
        shown.0.extend(sent);
        update.put("metadata", dumped(&shown.0), "::text::json");
    }
}

// Anchors.

struct AnchorChange {
    lat: Option<Num>,
    lon: Option<Num>,
    alt: Option<Num>,
    epsg: Option<i32>,
    region: Option<Option<String>>,
    address: Option<Option<String>>,
    accuracy: Option<Option<Num>>,
    metadata: Option<Record>,
}

impl Input for AnchorChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let epsg = |value: &Value| whole(1, 999_999)(value).and_then(|n| i32::try_from(n).ok());
        Ok(Self {
            lat: filled(fields.get("lat", latitude)?)?,
            lon: filled(fields.get("lon", longitude)?)?,
            alt: filled(fields.get("alt", altitude)?)?,
            epsg: filled(fields.get("epsg_code", epsg)?)?,
            region: fields.get("region_code", region)?.sent(),
            address: fields.get("address", line(500))?.sent(),
            accuracy: fields.get("accuracy_m", bounded(6, 2, 0, 10_000))?.sent(),
            metadata: filled(fields.get("metadata", stripped_record)?)?,
        })
    }
}

const ANCHOR_HELD: &str = "SELECT project_id FROM oe_geo_hub_anchor WHERE id = $1 FOR UPDATE";

async fn update_anchor(ctx: Ctx, user: Principal, sent: AnchorChange, mut change: Change) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "anchor_id", ANCHOR_HELD, "Anchor not found").await?;
    let mut row: Anchor = stored(&mut change, ANCHORS, &id).await?;
    let mut update = Update::new("oe_geo_hub_anchor");
    keep_amount(&mut update, "lat", sent.lat, &mut row.lat)?;
    keep_amount(&mut update, "lon", sent.lon, &mut row.lon)?;
    keep_amount(&mut update, "alt", sent.alt, &mut row.alt)?;
    if let Some(value) = sent.epsg {
        row.epsg_code = value;
        update.put("epsg_code", value, "");
    }
    keep_or_clear(&mut update, "region_code", sent.region, &mut row.region_code);
    keep_or_clear(&mut update, "address", sent.address, &mut row.address);
    if let Some(value) = sent.accuracy {
        row.accuracy_m = value.map(amounted).transpose()?;
        update.put("accuracy_m", value.map(|number| number.to_string()), "::text::numeric");
    }
    keep_meta(&mut update, sent.metadata, &mut row.metadata_);
    answered(change, update, row, &id, |row| &mut row.updated_at).await
}

async fn delete_anchor(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "anchor_id", ANCHOR_HELD, "Anchor not found").await?;
    remove(&mut change, "DELETE FROM oe_geo_hub_anchor WHERE id = $1", &id).await?;
    Ok(done(change, Reply::empty()))
}

// Tilesets and their jobs.

struct NewTileset {
    project: String,
    source_kind: String,
    source: String,
    name: String,
    bucket: String,
    prefix: String,
    uri: Option<String>,
    volume: Option<Record>,
    error: Num,
    format: String,
    tiles: i64,
    bytes: i64,
    status: String,
    metadata: Record,
}

impl Input for NewTileset {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            source_kind: fields.get("source_kind", word(&SOURCE_KINDS))?.or("bim_model".into())?,
            source: fields.get("source_id", id)?.required()?,
            name: fields.get("name", line(255))?.or(String::new())?,
            bucket: fields.get("bucket", line(100))?.or(String::new())?,
            prefix: fields.get("prefix", line(500))?.or(String::new())?,
            uri: fields.get("tileset_json_uri", line(2000))?.optional(),
            volume: fields.get("bounding_volume", stripped_record)?.optional(),
            error: fields.get("geometric_error", bounded(10, 2, 0, 100_000_000))?.or(Num::ZERO)?,
            format: fields.get("tile_format", word(&TILE_FORMATS))?.or("b3dm".into())?,
            tiles: fields.get("tile_count", count)?.or(0)?,
            bytes: fields.get("total_bytes", count)?.or(0)?,
            status: fields.get("status", word(&TILESET_STATUSES))?.or("draft".into())?,
            metadata: fields.get("metadata", stripped_record)?.or(Record::new())?,
        })
    }
}

async fn create_tileset(ctx: Ctx, user: Principal, new: NewTileset, mut change: Change) -> Result<Written, Stop> {
    may_see(&ctx, &user, &new.project).await?;
    let id = new_id();
    // Python stores a volume that was not sent as the JSON null.
    let volume = new.volume.as_ref().map_or_else(|| "null".to_owned(), dumped);
    sqlx::query(
        "INSERT INTO oe_geo_hub_tileset (id, created_at, updated_at, project_id, source_kind, source_id, name, \
         bucket, prefix, tileset_json_uri, bounding_volume, geometric_error, tile_format, tile_count, total_bytes, \
         status, metadata) SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::json, $10::text::numeric, $11, \
         $12, $13, $14, $15::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.source_kind)
    .bind(&new.source)
    .bind(&new.name)
    .bind(&new.bucket)
    .bind(&new.prefix)
    .bind(&new.uri)
    .bind(volume)
    .bind(new.error.to_string())
    .bind(&new.format)
    .bind(new.tiles)
    .bind(new.bytes)
    .bind(&new.status)
    .bind(dumped(&new.metadata))
    .execute(change.db())
    .await?;
    let mut row: Tileset = stored(&mut change, TILESETS, &id).await?;
    row.geometric_error = amounted(new.error)?;
    created(change, &row)
}

struct TilesetChange {
    name: Option<String>,
    uri: Option<Option<String>>,
    volume: Option<Record>,
    error: Option<Num>,
    metadata: Option<Record>,
}

impl Input for TilesetChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Python holds which status may follow which and words the refusal.
        if !matches!(fields.get("status", word(&TILESET_STATUSES))?, Field::Absent) {
            return Err(Stop::Forward("a change of the status of a tileset"));
        }
        Ok(Self {
            name: filled(fields.get("name", line(255))?)?,
            uri: fields.get("tileset_json_uri", line(2000))?.sent(),
            volume: filled(fields.get("bounding_volume", stripped_record)?)?,
            error: filled(fields.get("geometric_error", bounded(10, 2, 0, 100_000_000))?)?,
            metadata: filled(fields.get("metadata", stripped_record)?)?,
        })
    }
}

async fn update_tileset(ctx: Ctx, user: Principal, sent: TilesetChange, mut change: Change) -> Result<Written, Stop> {
    const HELD: &str = "SELECT project_id FROM oe_geo_hub_tileset WHERE id = $1 FOR UPDATE";
    let id = held(&ctx, &user, &mut change, "tileset_id", HELD, "Tileset not found").await?;
    let mut row: Tileset = stored(&mut change, TILESETS, &id).await?;
    let mut update = Update::new("oe_geo_hub_tileset");
    keep(&mut update, "name", sent.name, &mut row.name);
    keep_or_clear(&mut update, "tileset_json_uri", sent.uri, &mut row.tileset_json_uri);
    if let Some(value) = sent.volume {
        update.put("bounding_volume", dumped(&value), "::text::json");
        row.bounding_volume = Some(Stored(Some(value)));
    }
    keep_amount(&mut update, "geometric_error", sent.error, &mut row.geometric_error)?;
    keep_meta(&mut update, sent.metadata, &mut row.metadata_);
    answered(change, update, row, &id, |row| &mut row.updated_at).await
}

async fn cancel_tile_job(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    const HELD: &str = "SELECT project_id FROM oe_geo_hub_tile_job WHERE id = $1 FOR UPDATE";
    let id = held(&ctx, &user, &mut change, "job_id", HELD, "Job not found").await?;
    let mut row: Job = stored(&mut change, JOBS, &id).await?;
    if !matches!(row.state.as_str(), "queued" | "running") {
        return Err(Stop::Forward("Python words the refusal of a job that cannot be cancelled"));
    }
    sqlx::query(
        "UPDATE oe_geo_hub_tile_job SET state = 'cancelled', completed_at = t, updated_at = t \
         FROM clock_timestamp() t WHERE id = $1",
    )
    .bind(&id)
    .execute(change.db())
    .await?;
    row = stored(&mut change, JOBS, &id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

// Imagery layers.

struct NewImagery {
    project: String,
    name: String,
    provider: String,
    url: String,
    attribution: String,
    key: bool,
    default: bool,
    visible: bool,
    metadata: Record,
}

impl Input for NewImagery {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("name", line(120))?.or(String::new())?,
            provider: fields.get("provider", word(&PROVIDERS))?.or("osm".into())?,
            url: fields.get("url_template", line(2000))?.or(String::new())?,
            attribution: fields.get("attribution", line(500))?.or(String::new())?,
            key: fields.get("requires_api_key", flag)?.or(false)?,
            default: fields.get("default_for_project", flag)?.or(false)?,
            visible: fields.get("is_visible", flag)?.or(true)?,
            metadata: fields.get("metadata", stripped_record)?.or(Record::new())?,
        })
    }
}

/// A project has one default layer.
async fn no_default(change: &mut Change, project: &str, but: &str) -> Result<(), Stop> {
    sqlx::query(
        "UPDATE oe_geo_hub_imagery_layer SET default_for_project = false, updated_at = clock_timestamp() \
         WHERE project_id = $1 AND default_for_project AND id <> $2",
    )
    .bind(project)
    .bind(but)
    .execute(change.db())
    .await?;
    Ok(())
}

async fn create_imagery(ctx: Ctx, user: Principal, new: NewImagery, mut change: Change) -> Result<Written, Stop> {
    may_see(&ctx, &user, &new.project).await?;
    let id = new_id();
    if new.default {
        no_default(&mut change, &new.project, &id).await?;
    }
    sqlx::query(
        "INSERT INTO oe_geo_hub_imagery_layer (id, created_at, updated_at, project_id, name, provider, url_template, \
         attribution, requires_api_key, default_for_project, is_visible, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.name)
    .bind(&new.provider)
    .bind(&new.url)
    .bind(&new.attribution)
    .bind(new.key)
    .bind(new.default)
    .bind(new.visible)
    .bind(dumped(&new.metadata))
    .execute(change.db())
    .await?;
    let row: Imagery = stored(&mut change, IMAGERY, &id).await?;
    created(change, &row)
}

struct ImageryChange {
    name: Option<String>,
    provider: Option<String>,
    url: Option<String>,
    attribution: Option<String>,
    key: Option<bool>,
    default: Option<bool>,
    visible: Option<bool>,
    metadata: Option<Record>,
}

impl Input for ImageryChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", line(120))?)?,
            provider: filled(fields.get("provider", word(&PROVIDERS))?)?,
            url: filled(fields.get("url_template", line(2000))?)?,
            attribution: filled(fields.get("attribution", line(500))?)?,
            key: filled(fields.get("requires_api_key", flag)?)?,
            default: filled(fields.get("default_for_project", flag)?)?,
            visible: filled(fields.get("is_visible", flag)?)?,
            metadata: filled(fields.get("metadata", stripped_record)?)?,
        })
    }
}

const IMAGERY_HELD: &str = "SELECT project_id FROM oe_geo_hub_imagery_layer WHERE id = $1 FOR UPDATE";

async fn update_imagery(ctx: Ctx, user: Principal, sent: ImageryChange, mut change: Change) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "layer_id", IMAGERY_HELD, "Imagery layer not found").await?;
    let mut row: Imagery = stored(&mut change, IMAGERY, &id).await?;
    if sent.default == Some(true) {
        no_default(&mut change, &row.project_id.0, &id).await?;
    }
    let mut update = Update::new("oe_geo_hub_imagery_layer");
    keep(&mut update, "name", sent.name, &mut row.name);
    keep(&mut update, "provider", sent.provider, &mut row.provider);
    keep(&mut update, "url_template", sent.url, &mut row.url_template);
    keep(&mut update, "attribution", sent.attribution, &mut row.attribution);
    keep_flag(&mut update, "requires_api_key", sent.key, &mut row.requires_api_key);
    keep_flag(&mut update, "default_for_project", sent.default, &mut row.default_for_project);
    keep_flag(&mut update, "is_visible", sent.visible, &mut row.is_visible);
    keep_meta(&mut update, sent.metadata, &mut row.metadata_);
    answered(change, update, row, &id, |row| &mut row.updated_at).await
}

async fn delete_imagery(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "layer_id", IMAGERY_HELD, "Imagery layer not found").await?;
    remove(&mut change, "DELETE FROM oe_geo_hub_imagery_layer WHERE id = $1", &id).await?;
    Ok(done(change, Reply::empty()))
}

// Viewpoints.

/// `camera_lat`, `camera_lon`, `camera_alt`, `heading`, `pitch`, `roll`, in that order.
const CAMERA: [&str; 6] = ["camera_lat", "camera_lon", "camera_alt", "heading", "pitch", "roll"];

fn camera(fields: &Fields) -> Result<[Field<Num>; 6], Stop> {
    Ok([
        fields.get(CAMERA[0], latitude)?,
        fields.get(CAMERA[1], longitude)?,
        fields.get(CAMERA[2], altitude)?,
        fields.get(CAMERA[3], bounded(7, 3, 360, 720))?,
        fields.get(CAMERA[4], bounded(7, 3, 180, 180))?,
        fields.get(CAMERA[5], bounded(7, 3, 180, 180))?,
    ])
}

struct NewViewpoint {
    project: String,
    name: String,
    description: Option<String>,
    camera: [Num; 6],
    metadata: Record,
}

impl Input for NewViewpoint {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut numbers = [Num::ZERO; 6];
        for (number, sent) in numbers.iter_mut().zip(camera(fields)?) {
            *number = sent.or(Num::ZERO)?;
        }
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("name", stripped(1, 120))?.required()?,
            description: fields.get("description", line(usize::MAX))?.optional(),
            camera: numbers,
            metadata: fields.get("metadata", stripped_record)?.or(Record::new())?,
        })
    }
}

async fn create_viewpoint(ctx: Ctx, user: Principal, new: NewViewpoint, mut change: Change) -> Result<Written, Stop> {
    may_see(&ctx, &user, &new.project).await?;
    let id = new_id();
    let [lat, lon, alt, heading, pitch, roll] = new.camera.map(|number| number.to_string());
    sqlx::query(
        "INSERT INTO oe_geo_hub_viewpoint (id, created_at, updated_at, project_id, name, description, camera_lat, \
         camera_lon, camera_alt, heading, pitch, roll, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6::text::numeric, $7::text::numeric, $8::text::numeric, \
         $9::text::numeric, $10::text::numeric, $11, $12::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.name)
    .bind(&new.description)
    .bind(lat)
    .bind(lon)
    .bind(alt)
    .bind(heading)
    .bind(pitch)
    .bind(roll)
    .bind(&user.id)
    .bind(dumped(&new.metadata))
    .execute(change.db())
    .await?;
    let mut row: Viewpoint = stored(&mut change, VIEWPOINTS, &id).await?;
    let [lat, lon, alt, heading, pitch, roll] = new.camera;
    row.camera_lat = amounted(lat)?;
    row.camera_lon = amounted(lon)?;
    row.camera_alt = amounted(alt)?;
    row.heading = amounted(heading)?;
    row.pitch = amounted(pitch)?;
    row.roll = amounted(roll)?;
    created(change, &row)
}

struct ViewpointChange {
    name: Option<String>,
    description: Option<Option<String>>,
    camera: [Option<Num>; 6],
    metadata: Option<Record>,
}

impl Input for ViewpointChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut numbers = [None; 6];
        for (number, sent) in numbers.iter_mut().zip(camera(fields)?) {
            *number = filled(sent)?;
        }
        Ok(Self {
            name: filled(fields.get("name", stripped(1, 120))?)?,
            description: fields.get("description", line(usize::MAX))?.sent(),
            camera: numbers,
            metadata: filled(fields.get("metadata", stripped_record)?)?,
        })
    }
}

const VIEWPOINT_HELD: &str = "SELECT project_id FROM oe_geo_hub_viewpoint WHERE id = $1 FOR UPDATE";

async fn update_viewpoint(
    ctx: Ctx,
    user: Principal,
    sent: ViewpointChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "vp_id", VIEWPOINT_HELD, "Viewpoint not found").await?;
    let mut row: Viewpoint = stored(&mut change, VIEWPOINTS, &id).await?;
    let mut update = Update::new("oe_geo_hub_viewpoint");
    keep(&mut update, "name", sent.name, &mut row.name);
    keep_or_clear(&mut update, "description", sent.description, &mut row.description);
    let shown = [
        &mut row.camera_lat,
        &mut row.camera_lon,
        &mut row.camera_alt,
        &mut row.heading,
        &mut row.pitch,
        &mut row.roll,
    ];
    for ((column, number), shown) in CAMERA.into_iter().zip(sent.camera).zip(shown) {
        keep_amount(&mut update, column, number, shown)?;
    }
    keep_meta(&mut update, sent.metadata, &mut row.metadata_);
    answered(change, update, row, &id, |row| &mut row.updated_at).await
}

async fn delete_viewpoint(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "vp_id", VIEWPOINT_HELD, "Viewpoint not found").await?;
    remove(&mut change, "DELETE FROM oe_geo_hub_viewpoint WHERE id = $1", &id).await?;
    Ok(done(change, Reply::empty()))
}

// Vector overlays. Features are checked by Python, so only an overlay without them is made here.

struct NewOverlay {
    project: String,
    name: String,
    kind: String,
    source_file: Option<String>,
    style: Record,
    visible: bool,
    metadata: Record,
}

impl Input for NewOverlay {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if !fields.get("geojson", record)?.or(Record::new())?.is_empty() {
            return Err(Stop::Forward("features Python checks"));
        }
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("name", line(255))?.or(String::new())?,
            kind: fields.get("kind", word(&OVERLAY_KINDS))?.or("boundary".into())?,
            source_file: fields.get("source_file", line(500))?.optional(),
            style: fields.get("style", stripped_record)?.or(Record::new())?,
            visible: fields.get("is_visible", flag)?.or(true)?,
            metadata: fields.get("metadata", stripped_record)?.or(Record::new())?,
        })
    }
}

async fn create_overlay(ctx: Ctx, user: Principal, new: NewOverlay, mut change: Change) -> Result<Written, Stop> {
    may_see(&ctx, &user, &new.project).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_geo_hub_overlay (id, created_at, updated_at, project_id, name, kind, geojson, source_file, \
         style, is_visible, metadata) SELECT $1, t, t, $2, $3, $4, $5::text::json, $6, $7::text::json, $8, \
         $9::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.name)
    .bind(&new.kind)
    .bind(NO_FEATURES)
    .bind(&new.source_file)
    .bind(dumped(&new.style))
    .bind(new.visible)
    .bind(dumped(&new.metadata))
    .execute(change.db())
    .await?;
    let row: Overlay = stored(&mut change, OVERLAYS, &id).await?;
    created(change, &row)
}

struct OverlayChange {
    name: Option<String>,
    kind: Option<String>,
    style: Option<Record>,
    visible: Option<bool>,
    metadata: Option<Record>,
}

impl Input for OverlayChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if !matches!(fields.get("geojson", record)?, Field::Absent) {
            return Err(Stop::Forward("features Python checks"));
        }
        Ok(Self {
            name: filled(fields.get("name", line(255))?)?,
            kind: filled(fields.get("kind", word(&OVERLAY_KINDS))?)?,
            style: filled(fields.get("style", stripped_record)?)?,
            visible: filled(fields.get("is_visible", flag)?)?,
            metadata: filled(fields.get("metadata", stripped_record)?)?,
        })
    }
}

const OVERLAY_HELD: &str = "SELECT project_id FROM oe_geo_hub_overlay WHERE id = $1 FOR UPDATE";

async fn update_overlay(ctx: Ctx, user: Principal, sent: OverlayChange, mut change: Change) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "overlay_id", OVERLAY_HELD, "Overlay not found").await?;
    let mut row: Overlay = stored(&mut change, OVERLAYS, &id).await?;
    let mut update = Update::new("oe_geo_hub_overlay");
    keep(&mut update, "name", sent.name, &mut row.name);
    keep(&mut update, "kind", sent.kind, &mut row.kind);
    keep_record(&mut update, "style", sent.style, &mut row.style);
    keep_flag(&mut update, "is_visible", sent.visible, &mut row.is_visible);
    keep_meta(&mut update, sent.metadata, &mut row.metadata_);
    answered(change, update, row, &id, |row| &mut row.updated_at).await
}

async fn delete_overlay(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "overlay_id", OVERLAY_HELD, "Overlay not found").await?;
    remove(&mut change, "DELETE FROM oe_geo_hub_overlay WHERE id = $1", &id).await?;
    Ok(done(change, Reply::empty()))
}

// Raster overlays. A removed one stays in the table, marked.

const RASTER_HELD: &str =
    "SELECT project_id FROM oe_geo_hub_raster_overlay WHERE id = $1 AND deleted_at IS NULL FOR UPDATE";

struct RasterChange {
    name: Option<String>,
    rotation: Option<Num>,
    opacity: Option<Num>,
    z_order: Option<i32>,
    visible: Option<bool>,
    metadata: Option<Record>,
}

impl Input for RasterChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let any = |value: &Value| Some(value.clone());
        for shape in ["corners_geojson", "crop_polygon_geojson"] {
            if !matches!(fields.get(shape, any)?, Field::Absent) {
                return Err(Stop::Forward("a shape Python checks"));
            }
        }
        let layer = |value: &Value| whole(-1000, 1000)(value).and_then(|n| i32::try_from(n).ok());
        Ok(Self {
            name: filled(fields.get("name", line(255))?)?,
            rotation: filled(fields.get("rotation_deg", bounded(7, 3, 720, 720))?)?,
            opacity: filled(fields.get("opacity", bounded(4, 3, 0, 1))?)?,
            z_order: filled(fields.get("z_order", layer)?)?,
            visible: filled(fields.get("visible", flag)?)?,
            metadata: filled(fields.get("metadata", stripped_record)?)?,
        })
    }
}

async fn update_raster(ctx: Ctx, user: Principal, sent: RasterChange, mut change: Change) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "overlay_id", RASTER_HELD, "Overlay not found").await?;
    let mut row: Raster = stored(&mut change, RASTERS, &id).await?;
    let mut update = Update::new("oe_geo_hub_raster_overlay");
    keep(&mut update, "name", sent.name, &mut row.name);
    keep_amount(&mut update, "rotation_deg", sent.rotation, &mut row.rotation_deg)?;
    keep_amount(&mut update, "opacity", sent.opacity, &mut row.opacity)?;
    if let Some(value) = sent.z_order {
        row.z_order = value;
        update.put("z_order", value, "");
    }
    keep_flag(&mut update, "visible", sent.visible, &mut row.visible);
    keep_meta(&mut update, sent.metadata, &mut row.metadata_);
    answered(change, update, row, &id, |row| &mut row.updated_at).await
}

async fn delete_raster(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "overlay_id", RASTER_HELD, "Overlay not found").await?;
    if !ctx.holds(&user, DELETE)? {
        return Err(Stop::Forward("Python words this refusal"));
    }
    sqlx::query(
        "UPDATE oe_geo_hub_raster_overlay SET deleted_at = t, updated_at = t FROM clock_timestamp() t WHERE id = $1",
    )
    .bind(&id)
    .execute(change.db())
    .await?;
    Ok(done(change, Reply::empty()))
}
