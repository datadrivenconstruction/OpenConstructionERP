//! What was recorded on site: photos, videos, drone surveys and reality captures. An answer shows a
//! field as it was sent, not as the database rounds or converts it.

use std::cmp::Ordering;

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, Field, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State,
    Stop, Update, Written,
    body::{self, Moment, amount, decimal, flag, id, list, one_of, stripped, whole},
    json, moment, new_id,
    num::Num,
    stored::{Fraction, Id, Record, Shape, Stored, failed, plain},
    text,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{NAME, PHOTO_TO_CHANGE, Photo, TRANSLATED, locked};

const PHOTO: &str = "oe_daily_diary_photo";
const VIDEO: &str = "oe_daily_diary_video";
const SURVEY: &str = "oe_daily_diary_drone_survey";
const CAPTURE: &str = "oe_daily_diary_reality_capture";
const PHOTO_KINDS: &[&str] =
    &["image/jpeg", "image/png", "image/gif", "image/webp", "image/heic", "image/heif", "image/avif", "image/tiff"];
const VIDEO_KINDS: &[&str] = &[
    "video/mp4",
    "video/quicktime",
    "video/webm",
    "video/x-msvideo",
    "video/x-matroska",
    "video/3gpp",
    "video/3gpp2",
    "video/mpeg",
];
const CAPTURE_KINDS: &[&str] = &["laser_scan", "photogrammetry", "mobile_scan"];
const NO_HISTORY: History = History::Silent("the diary writes no activity log");
const NO_EVENT: Events = Events::Silent("only a new photo, survey or capture is announced");

pub fn add(module: Module) -> Module {
    let of_body = |permission| Access::ProjectInBody { permission: Some(permission), rule: Rule::Shared };
    let of_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project the record belongs to",
    };
    let (update, delete) = (of_record("daily_diary.update"), of_record("daily_diary.delete"));
    let on = State::On;
    const PHOTOS: &str = "/api/v1/daily-diary/diary-photos/";
    const ONE_PHOTO: &str = "/api/v1/daily-diary/diary-photos/{photo_id}";
    const VIDEOS: &str = "/api/v1/daily-diary/diary-videos/";
    const ONE_VIDEO: &str = "/api/v1/daily-diary/diary-videos/{video_id}";
    const SURVEYS: &str = "/api/v1/daily-diary/drone-surveys/";
    const ONE_SURVEY: &str = "/api/v1/daily-diary/drone-surveys/{survey_id}";
    const CAPTURES: &str = "/api/v1/daily-diary/reality-captures/";
    const ONE_CAPTURE: &str = "/api/v1/daily-diary/reality-captures/{ds_id}";
    module
        .write_body("upload_photo", Method::POST, PHOTOS, of_body("daily_diary.upload_photo"), on, create_photo)
        .write_body("update_photo", Method::PATCH, ONE_PHOTO, update, on, update_photo)
        .write("delete_photo", Method::DELETE, ONE_PHOTO, delete, on, delete_photo)
        .write_body("create_video", Method::POST, VIDEOS, of_body("daily_diary.create"), on, create_video)
        .write_body("update_video", Method::PATCH, ONE_VIDEO, update, on, update_video)
        .write("delete_video", Method::DELETE, ONE_VIDEO, delete, on, delete_video)
        .write_body(
            "create_drone_survey",
            Method::POST,
            SURVEYS,
            of_body("daily_diary.attach_drone"),
            on,
            create_survey,
        )
        .write_body("update_drone_survey", Method::PATCH, ONE_SURVEY, update, on, update_survey)
        .write("delete_drone_survey", Method::DELETE, ONE_SURVEY, delete, on, delete_survey)
        .write_body(
            "create_reality_capture",
            Method::POST,
            CAPTURES,
            of_body("daily_diary.attach_reality_capture"),
            on,
            create_capture,
        )
        .write_body("update_reality_capture", Method::PATCH, ONE_CAPTURE, update, on, update_capture)
        .write("delete_reality_capture", Method::DELETE, ONE_CAPTURE, delete, on, delete_capture)
}

/// Whether a field was sent, and inside its `null`.
type Sent<T> = Option<Option<T>>;

/// `_validate_storage_url`: an address of the web or a path, and nothing for an empty text.
fn address(value: &Value) -> Option<Option<String>> {
    let text = stripped(0, 2000)(value)?;
    let web = ["http://", "https://"]
        .iter()
        .any(|scheme| text.get(..scheme.len()).is_some_and(|start| start.eq_ignore_ascii_case(scheme)));
    if text.is_empty() {
        return Some(None);
    }
    (web || text.starts_with('/')).then_some(Some(text))
}

fn file(fields: &Fields) -> Result<String, Stop> {
    fields.get("file_url", address)?.required()?.ok_or(Stop::Forward("a file without an address"))
}

/// A field that may be left out, while its `null` fails in the database.
fn unless_null<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Absent => Ok(None),
        Field::Null => Err(Stop::Forward("a null for a column that takes none")),
        Field::Is(value) => Ok(Some(value)),
    }
}

fn tags(fields: &Fields) -> Result<Field<Vec<String>>, Stop> {
    fields.get("tags", list(0, 10_000, stripped(0, usize::MAX)))
}

/// `int` for a column of 32 bits.
fn count(most: i64) -> impl Fn(&Value) -> Option<i32> {
    move |value| whole(0, most)(value).and_then(|number| i32::try_from(number).ok())
}

fn degrees(most: f64) -> impl Fn(&Value) -> Option<Fraction> {
    move |value| value.as_f64().filter(|number| plain(*number) && number.abs() <= most).map(Fraction)
}

/// `DecimalN_2` between two bounds, which count before and after rounding.
fn between(digits: u32, below: u128, above: u128) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        let within = |number: Num| {
            let bound = Num::new(if number.is_negative() { below } else { above }, 0);
            number.abs().compare(bound).is_ok_and(Ordering::is_le)
        };
        decimal(digits, 2)(value).filter(|number| within(*number) && amount(value).is_some_and(within))
    }
}

/// `dict[str, float]`, where a whole number becomes a fraction.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(transparent)]
pub struct Corner(Map<String, Value>);

impl Shape for Corner {
    fn read(value: Value) -> Option<Self> {
        let Value::Object(fields) = value else { return None };
        let number = |value: Value| value.as_f64().filter(|number| plain(*number)).map(Value::from);
        fields.into_iter().map(|(name, value)| Some((name, number(value)?))).collect::<Option<Map<_, _>>>().map(Self)
    }
}

/// The same from a body, whose names lose the space around them.
fn corner(value: &Value) -> Option<Corner> {
    let bare = |name: &String| name.trim() == name && text::py_strip(name) == name;
    value.as_object().filter(|fields| fields.keys().all(bare))?;
    Corner::read(value.clone())
}

fn json_text<T: Serialize>(value: &T) -> String {
    json::dumps(&json!(value))
}

fn digits(number: Option<Num>) -> Option<String> {
    number.map(|number| number.to_string())
}

fn put_text(update: &mut Update, column: &'static str, old: &mut Option<String>, new: Sent<String>) {
    if let Some(new) = new {
        update.put(column, new.clone(), "");
        *old = new;
    }
}

fn put_id(update: &mut Update, column: &'static str, old: &mut Option<Id>, new: Sent<String>) {
    if let Some(new) = new {
        update.put(column, new.clone(), "");
        *old = new.map(Id);
    }
}

fn put_number(update: &mut Update, column: &'static str, old: &mut Option<Num>, new: Sent<Num>) {
    if let Some(new) = new {
        update.put(column, digits(new), "::text::numeric");
        *old = new;
    }
}

fn put_moment(update: &mut Update, column: &'static str, old: &mut String, new: Option<&Moment>) {
    if let Some(new) = new {
        update.put(column, new.stored(), "::text::timestamptz");
        *old = new.shown();
    }
}

fn put_tags(update: &mut Update, old: &mut Stored<Vec<String>>, new: Option<Vec<String>>) {
    if let Some(new) = new {
        update.put("tags", json_text(&new), "::text::json");
        old.0 = new;
    }
}

/// Run the update of a record and show it.
async fn changed<T: Serialize>(
    mut change: Change,
    update: Update,
    id: &str,
    mut record: T,
    stamp: impl FnOnce(&mut T, String),
) -> Result<Written, Stop> {
    if let Some(at) = update.run(id, change.db()).await? {
        stamp(&mut record, at);
    }
    let reply = Reply::json(&record)?;
    Ok(change.done(reply, NO_HISTORY, NO_EVENT))
}

async fn deleted(mut change: Change, sql: &'static str, id: &str) -> Result<Written, Stop> {
    sqlx::query(sql).bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), NO_HISTORY, NO_EVENT))
}

fn attached(name: &'static str, object: String, data: Value) -> Events {
    Events::Send(vec![Event { name, source_module: NAME, object, data }])
}

/// The signature of a sealed diary covers its photos. The diary stays as it is until the change is
/// done. Says whether there is one.
async fn may_change(change: &mut Change, diary: &str) -> Result<bool, Stop> {
    let status: Option<String> = sqlx::query_scalar("SELECT status FROM oe_daily_diary_diary WHERE id = $1 FOR SHARE")
        .bind(diary)
        .fetch_optional(change.db())
        .await?;
    let Some(status) = status else { return Ok(false) };
    if status != "signed" && status != "archived" {
        return Ok(true);
    }
    // Python writes these braces as they are.
    let message = format!("Cannot modify entries of a {status} diary - the signed snapshot would be invalidated. ")
        + "Use POST /diaries/{diary_id}/unlock (manager+) first.";
    let detail = json!({"code": "entry_signed_immutable", "message": message, "diary_id": diary, "status": status});
    Err(Refusal::new(StatusCode::CONFLICT, detail).into())
}

struct NewPhoto(Photo, Moment);

impl Input for NewPhoto {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let taken = fields.get("taken_at", body::moment)?.required()?;
        let photo = Photo {
            id: Id(new_id()),
            diary_id: fields.get("diary_id", id)?.optional().map(Id),
            project_id: Id(fields.get("project_id", id)?.required()?),
            taken_at: taken.shown(),
            photographer_id: fields.get("photographer_id", id)?.optional().map(Id),
            lat: fields.get("lat", degrees(90.0))?.optional(),
            lng: fields.get("lng", degrees(180.0))?.optional(),
            location_label: fields.get("location_label", stripped(0, 255))?.optional(),
            file_url: file(fields)?,
            thumbnail_url: fields.get("thumbnail_url", address)?.optional().flatten(),
            mime_type: fields.get("mime_type", one_of(PHOTO_KINDS))?.or("image/jpeg".into())?,
            file_size_bytes: fields.get("file_size_bytes", count(200 << 20))?.or(0)?,
            description: fields.get("description", stripped(0, 20_000))?.optional(),
            tags: Stored(tags(fields)?.or(Vec::new())?),
            is_360: fields.get("is_360", flag)?.or(false)?,
            is_drone: fields.get("is_drone", flag)?.or(false)?,
            is_archived: false,
            metadata: Stored(Record::new()),
            created_at: String::new(),
            updated_at: String::new(),
        };
        Ok(Self(photo, taken))
    }
}

async fn create_photo(_: Ctx, _: Principal, new: NewPhoto, mut change: Change) -> Result<Written, Stop> {
    let NewPhoto(mut photo, taken) = new;
    if photo.diary_id.is_none() {
        // A photo joins the diary of its day.
        let mut days: Vec<Id> =
            sqlx::query_scalar("SELECT id FROM oe_daily_diary_diary WHERE project_id = $1 AND diary_date = $2 LIMIT 2")
                .bind(&photo.project_id.0)
                .bind(taken.day())
                .fetch_all(change.db())
                .await
                .map_err(failed)?;
        if days.len() > 1 {
            return Err(Stop::Forward("a day with two diaries"));
        }
        photo.diary_id = days.pop();
    }
    if let Some(diary) = &photo.diary_id
        && !may_change(&mut change, &diary.0).await?
    {
        return Err(Stop::Forward("a photo of a diary nobody knows"));
    }
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_daily_diary_photo (id, created_at, updated_at, diary_id, project_id, taken_at, \
         photographer_id, lat, lng, location_label, file_url, thumbnail_url, mime_type, file_size_bytes, description, \
         tags, is_360, is_drone, is_archived, metadata) \
         SELECT $1, t, t, $3, $4, $5::text::timestamptz, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15::text::json, \
         $16, $17, false, '{}'::json FROM (SELECT $2::text::timestamptz AS t) now",
    )
    .bind(&photo.id.0)
    .bind(&now)
    .bind(photo.diary_id.as_ref().map(|diary| &diary.0))
    .bind(&photo.project_id.0)
    .bind(taken.stored())
    .bind(photo.photographer_id.as_ref().map(|who| &who.0))
    .bind(photo.lat.map(|lat| lat.0))
    .bind(photo.lng.map(|lng| lng.0))
    .bind(&photo.location_label)
    .bind(&photo.file_url)
    .bind(&photo.thumbnail_url)
    .bind(&photo.mime_type)
    .bind(photo.file_size_bytes)
    .bind(&photo.description)
    .bind(json_text(&photo.tags))
    .bind(photo.is_360)
    .bind(photo.is_drone)
    .execute(change.db())
    .await?;
    (photo.created_at, photo.updated_at) = (now.clone(), now);
    let data = json!({
        "photo_id": photo.id,
        "project_id": photo.project_id,
        "diary_id": photo.diary_id,
        "taken_at": taken.iso(),
    });
    let events = attached("daily_diary.photo.registered", format!("diary_photo:{}", photo.id.0), data);
    let reply = Reply::json(&photo)?.created();
    Ok(change.done(reply, NO_HISTORY, events))
}

struct PhotoPatch {
    diary_id: Sent<String>,
    photographer_id: Sent<String>,
    lat: Sent<Fraction>,
    lng: Sent<Fraction>,
    location_label: Sent<String>,
    thumbnail_url: Sent<String>,
    description: Sent<String>,
    tags: Option<Vec<String>>,
    is_360: Option<bool>,
    is_drone: Option<bool>,
    is_archived: Option<bool>,
}

impl Input for PhotoPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            diary_id: fields.get("diary_id", id)?.sent(),
            photographer_id: fields.get("photographer_id", id)?.sent(),
            lat: fields.get("lat", degrees(90.0))?.sent(),
            lng: fields.get("lng", degrees(180.0))?.sent(),
            location_label: fields.get("location_label", stripped(0, 255))?.sent(),
            thumbnail_url: fields.get("thumbnail_url", address)?.sent().map(Option::flatten),
            description: fields.get("description", stripped(0, 20_000))?.sent(),
            tags: unless_null(tags(fields)?)?,
            is_360: unless_null(fields.get("is_360", flag)?)?,
            is_drone: unless_null(fields.get("is_drone", flag)?)?,
            is_archived: unless_null(fields.get("is_archived", flag)?)?,
        })
    }
}

/// The photo in the path, which only an open or closed diary lets go or change.
async fn photo(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Photo, Stop> {
    let photo: Photo = locked(ctx, user, change, PHOTO_TO_CHANGE, "photo_id", TRANSLATED).await?;
    if let Some(diary) = &photo.diary_id {
        may_change(change, &diary.0).await?;
    }
    Ok(photo)
}

async fn update_photo(ctx: Ctx, user: Principal, patch: PhotoPatch, mut change: Change) -> Result<Written, Stop> {
    let mut photo = photo(&ctx, &user, &mut change).await?;
    let mut update = Update::new(PHOTO);
    put_id(&mut update, "diary_id", &mut photo.diary_id, patch.diary_id);
    put_id(&mut update, "photographer_id", &mut photo.photographer_id, patch.photographer_id);
    for (column, old, new) in [("lat", &mut photo.lat, patch.lat), ("lng", &mut photo.lng, patch.lng)] {
        if let Some(new) = new {
            update.put(column, new.map(|number| number.0), "");
            *old = new;
        }
    }
    put_text(&mut update, "location_label", &mut photo.location_label, patch.location_label);
    put_text(&mut update, "thumbnail_url", &mut photo.thumbnail_url, patch.thumbnail_url);
    put_text(&mut update, "description", &mut photo.description, patch.description);
    put_tags(&mut update, &mut photo.tags, patch.tags);
    for (column, old, new) in [
        ("is_360", &mut photo.is_360, patch.is_360),
        ("is_drone", &mut photo.is_drone, patch.is_drone),
        ("is_archived", &mut photo.is_archived, patch.is_archived),
    ] {
        if let Some(new) = new {
            update.put(column, new, "");
            *old = new;
        }
    }
    let id = photo.id.0.clone();
    changed(change, update, &id, photo, |photo, at| photo.updated_at = at).await
}

async fn delete_photo(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let photo = photo(&ctx, &user, &mut change).await?;
    deleted(change, "DELETE FROM oe_daily_diary_photo WHERE id = $1", &photo.id.0).await
}

#[derive(Serialize, FromRow)]
pub struct Video {
    id: Id,
    diary_id: Option<Id>,
    pub project_id: Id,
    recorded_at: String,
    file_url: String,
    thumbnail_url: Option<String>,
    duration_seconds: i32,
    file_size_bytes: i32,
    description: Option<String>,
    tags: Stored<Vec<String>>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

const VIDEO_TO_CHANGE: &str = concat!(
    "SELECT v.id, v.diary_id, v.project_id, ",
    moment!("v.recorded_at"),
    " AS recorded_at, v.file_url, v.thumbnail_url, v.duration_seconds, v.file_size_bytes, v.description, ",
    "v.tags::text AS tags, v.metadata::text AS metadata, ",
    moment!("v.created_at"),
    " AS created_at, ",
    moment!("v.updated_at"),
    " AS updated_at FROM oe_daily_diary_video v WHERE v.id = $1 FOR UPDATE"
);

struct NewVideo(Video, Moment);

impl Input for NewVideo {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let recorded = fields.get("recorded_at", body::moment)?.required()?;
        // Checked and then forgotten, in Python too.
        fields.get("mime_type", one_of(VIDEO_KINDS))?;
        let video = Video {
            id: Id(new_id()),
            diary_id: fields.get("diary_id", id)?.optional().map(Id),
            project_id: Id(fields.get("project_id", id)?.required()?),
            recorded_at: recorded.shown(),
            file_url: file(fields)?,
            thumbnail_url: fields.get("thumbnail_url", address)?.optional().flatten(),
            duration_seconds: fields.get("duration_seconds", count(86_400))?.or(0)?,
            file_size_bytes: fields.get("file_size_bytes", count(5 << 30))?.or(0)?,
            description: fields.get("description", stripped(0, 20_000))?.optional(),
            tags: Stored(tags(fields)?.or(Vec::new())?),
            metadata: Stored(Record::new()),
            created_at: String::new(),
            updated_at: String::new(),
        };
        Ok(Self(video, recorded))
    }
}

async fn create_video(_: Ctx, _: Principal, new: NewVideo, mut change: Change) -> Result<Written, Stop> {
    let NewVideo(mut video, recorded) = new;
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_daily_diary_video (id, created_at, updated_at, diary_id, project_id, recorded_at, file_url, \
         thumbnail_url, duration_seconds, file_size_bytes, description, tags, metadata) \
         SELECT $1, t, t, $3, $4, $5::text::timestamptz, $6, $7, $8, $9, $10, $11::text::json, '{}'::json \
         FROM (SELECT $2::text::timestamptz AS t) now",
    )
    .bind(&video.id.0)
    .bind(&now)
    .bind(video.diary_id.as_ref().map(|diary| &diary.0))
    .bind(&video.project_id.0)
    .bind(recorded.stored())
    .bind(&video.file_url)
    .bind(&video.thumbnail_url)
    .bind(video.duration_seconds)
    .bind(video.file_size_bytes)
    .bind(&video.description)
    .bind(json_text(&video.tags))
    .execute(change.db())
    .await?;
    (video.created_at, video.updated_at) = (now.clone(), now);
    let reply = Reply::json(&video)?.created();
    Ok(change.done(reply, NO_HISTORY, NO_EVENT))
}

struct VideoPatch {
    diary_id: Sent<String>,
    thumbnail_url: Sent<String>,
    duration_seconds: Option<i32>,
    description: Sent<String>,
    tags: Option<Vec<String>>,
}

impl Input for VideoPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("mime_type", |value| Some(value.clone()))? != Field::Absent {
            return Err(Stop::Forward("a field without a column"));
        }
        Ok(Self {
            diary_id: fields.get("diary_id", id)?.sent(),
            thumbnail_url: fields.get("thumbnail_url", stripped(0, 2000))?.sent(),
            duration_seconds: unless_null(fields.get("duration_seconds", count(86_400))?)?,
            description: fields.get("description", stripped(0, 20_000))?.sent(),
            tags: unless_null(tags(fields)?)?,
        })
    }
}

async fn update_video(ctx: Ctx, user: Principal, patch: VideoPatch, mut change: Change) -> Result<Written, Stop> {
    let mut video: Video = locked(&ctx, &user, &mut change, VIDEO_TO_CHANGE, "video_id", TRANSLATED).await?;
    let mut update = Update::new(VIDEO);
    put_id(&mut update, "diary_id", &mut video.diary_id, patch.diary_id);
    put_text(&mut update, "thumbnail_url", &mut video.thumbnail_url, patch.thumbnail_url);
    if let Some(seconds) = patch.duration_seconds {
        update.put("duration_seconds", seconds, "");
        video.duration_seconds = seconds;
    }
    put_text(&mut update, "description", &mut video.description, patch.description);
    put_tags(&mut update, &mut video.tags, patch.tags);
    let id = video.id.0.clone();
    changed(change, update, &id, video, |video, at| video.updated_at = at).await
}

async fn delete_video(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let video: Video = locked(&ctx, &user, &mut change, VIDEO_TO_CHANGE, "video_id", TRANSLATED).await?;
    deleted(change, "DELETE FROM oe_daily_diary_video WHERE id = $1", &video.id.0).await
}

#[derive(Serialize, FromRow)]
pub struct Survey {
    id: Id,
    pub project_id: Id,
    flown_at: String,
    pilot_name: Option<String>,
    drone_model: Option<String>,
    area_m2: Option<Num>,
    ortho_file_url: Option<String>,
    dsm_file_url: Option<String>,
    point_cloud_url: Option<String>,
    elevation_min_m: Option<Num>,
    elevation_max_m: Option<Num>,
    notes: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

const SURVEY_TO_CHANGE: &str = concat!(
    "SELECT s.id, s.project_id, ",
    moment!("s.flown_at"),
    " AS flown_at, s.pilot_name, s.drone_model, s.area_m2::text AS area_m2, s.ortho_file_url, s.dsm_file_url, ",
    "s.point_cloud_url, s.elevation_min_m::text AS elevation_min_m, s.elevation_max_m::text AS elevation_max_m, ",
    "s.notes, s.metadata::text AS metadata, ",
    moment!("s.created_at"),
    " AS created_at, ",
    moment!("s.updated_at"),
    " AS updated_at FROM oe_daily_diary_drone_survey s WHERE s.id = $1 FOR UPDATE"
);

const LARGEST_AREA: u128 = 100_000_000;
const DEEPEST: u128 = 12_000;
const HIGHEST: u128 = 10_000;

fn upside_down(lowest: Option<Num>, highest: Option<Num>) -> Result<bool, Stop> {
    match (lowest, highest) {
        (Some(lowest), Some(highest)) => Ok(lowest.compare(highest)? == Ordering::Greater),
        _ => Ok(false),
    }
}

/// Python allows a flight one day ahead. It judges those close to that or later itself.
async fn flown_by_now(change: &mut Change, flown: &Moment) -> Result<(), Stop> {
    let past: bool = sqlx::query_scalar("SELECT $1::text::timestamptz < clock_timestamp() + interval '23 hours'")
        .bind(flown.stored())
        .fetch_one(change.db())
        .await?;
    if past { Ok(()) } else { Err(Stop::Forward("a flight in the future")) }
}

struct NewSurvey(Survey, Moment);

impl Input for NewSurvey {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let flown = fields.get("flown_at", body::moment)?.required()?;
        let survey = Survey {
            id: Id(new_id()),
            project_id: Id(fields.get("project_id", id)?.required()?),
            flown_at: flown.shown(),
            pilot_name: fields.get("pilot_name", stripped(0, 255))?.optional(),
            drone_model: fields.get("drone_model", stripped(0, 255))?.optional(),
            area_m2: fields.get("area_m2", between(14, 0, LARGEST_AREA))?.optional(),
            ortho_file_url: fields.get("ortho_file_url", address)?.optional().flatten(),
            dsm_file_url: fields.get("dsm_file_url", address)?.optional().flatten(),
            point_cloud_url: fields.get("point_cloud_url", address)?.optional().flatten(),
            elevation_min_m: fields.get("elevation_min_m", between(10, DEEPEST, HIGHEST))?.optional(),
            elevation_max_m: fields.get("elevation_max_m", between(10, DEEPEST, HIGHEST))?.optional(),
            notes: fields.get("notes", stripped(0, 20_000))?.optional(),
            metadata: Stored(Record::new()),
            created_at: String::new(),
            updated_at: String::new(),
        };
        if upside_down(survey.elevation_min_m, survey.elevation_max_m)? {
            return Err(Stop::Forward("the lowest point above the highest"));
        }
        Ok(Self(survey, flown))
    }
}

async fn create_survey(_: Ctx, _: Principal, new: NewSurvey, mut change: Change) -> Result<Written, Stop> {
    let NewSurvey(mut survey, flown) = new;
    flown_by_now(&mut change, &flown).await?;
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_daily_diary_drone_survey (id, created_at, updated_at, project_id, flown_at, pilot_name, \
         drone_model, area_m2, ortho_file_url, dsm_file_url, point_cloud_url, elevation_min_m, elevation_max_m, \
         notes, metadata) \
         SELECT $1, t, t, $3, $4::text::timestamptz, $5, $6, $7::text::numeric, $8, $9, $10, $11::text::numeric, \
         $12::text::numeric, $13, '{}'::json FROM (SELECT $2::text::timestamptz AS t) now",
    )
    .bind(&survey.id.0)
    .bind(&now)
    .bind(&survey.project_id.0)
    .bind(flown.stored())
    .bind(&survey.pilot_name)
    .bind(&survey.drone_model)
    .bind(digits(survey.area_m2))
    .bind(&survey.ortho_file_url)
    .bind(&survey.dsm_file_url)
    .bind(&survey.point_cloud_url)
    .bind(digits(survey.elevation_min_m))
    .bind(digits(survey.elevation_max_m))
    .bind(&survey.notes)
    .execute(change.db())
    .await?;
    (survey.created_at, survey.updated_at) = (now.clone(), now);
    let data = json!({"drone_survey_id": survey.id, "project_id": survey.project_id, "flown_at": flown.iso()});
    let events = attached("daily_diary.drone.attached", format!("drone_survey:{}", survey.id.0), data);
    let reply = Reply::json(&survey)?.created();
    Ok(change.done(reply, NO_HISTORY, events))
}

struct SurveyPatch {
    flown_at: Option<Moment>,
    pilot_name: Sent<String>,
    drone_model: Sent<String>,
    area_m2: Sent<Num>,
    ortho_file_url: Sent<String>,
    dsm_file_url: Sent<String>,
    point_cloud_url: Sent<String>,
    elevation_min_m: Sent<Num>,
    elevation_max_m: Sent<Num>,
    notes: Sent<String>,
}

impl Input for SurveyPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let patch = Self {
            flown_at: unless_null(fields.get("flown_at", body::moment)?)?,
            pilot_name: fields.get("pilot_name", stripped(0, 255))?.sent(),
            drone_model: fields.get("drone_model", stripped(0, 255))?.sent(),
            area_m2: fields.get("area_m2", between(14, 0, LARGEST_AREA))?.sent(),
            ortho_file_url: fields.get("ortho_file_url", stripped(0, 2000))?.sent(),
            dsm_file_url: fields.get("dsm_file_url", stripped(0, 2000))?.sent(),
            point_cloud_url: fields.get("point_cloud_url", stripped(0, 2000))?.sent(),
            elevation_min_m: fields.get("elevation_min_m", between(10, DEEPEST, HIGHEST))?.sent(),
            elevation_max_m: fields.get("elevation_max_m", between(10, DEEPEST, HIGHEST))?.sent(),
            notes: fields.get("notes", stripped(0, 20_000))?.sent(),
        };
        if upside_down(patch.elevation_min_m.flatten(), patch.elevation_max_m.flatten())? {
            return Err(Stop::Forward("the lowest point above the highest"));
        }
        Ok(patch)
    }
}

async fn update_survey(ctx: Ctx, user: Principal, patch: SurveyPatch, mut change: Change) -> Result<Written, Stop> {
    let mut survey: Survey = locked(&ctx, &user, &mut change, SURVEY_TO_CHANGE, "survey_id", TRANSLATED).await?;
    let mut update = Update::new(SURVEY);
    let climbs = patch.elevation_min_m.is_some() || patch.elevation_max_m.is_some();
    put_number(&mut update, "elevation_min_m", &mut survey.elevation_min_m, patch.elevation_min_m);
    put_number(&mut update, "elevation_max_m", &mut survey.elevation_max_m, patch.elevation_max_m);
    if climbs && upside_down(survey.elevation_min_m, survey.elevation_max_m)? {
        let detail = "elevation_min_m must be less than or equal to elevation_max_m (would conflict with stored value)";
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    }
    if let Some(flown) = &patch.flown_at {
        flown_by_now(&mut change, flown).await?;
    }
    put_moment(&mut update, "flown_at", &mut survey.flown_at, patch.flown_at.as_ref());
    put_text(&mut update, "pilot_name", &mut survey.pilot_name, patch.pilot_name);
    put_text(&mut update, "drone_model", &mut survey.drone_model, patch.drone_model);
    put_number(&mut update, "area_m2", &mut survey.area_m2, patch.area_m2);
    put_text(&mut update, "ortho_file_url", &mut survey.ortho_file_url, patch.ortho_file_url);
    put_text(&mut update, "dsm_file_url", &mut survey.dsm_file_url, patch.dsm_file_url);
    put_text(&mut update, "point_cloud_url", &mut survey.point_cloud_url, patch.point_cloud_url);
    put_text(&mut update, "notes", &mut survey.notes, patch.notes);
    let id = survey.id.0.clone();
    changed(change, update, &id, survey, |survey, at| survey.updated_at = at).await
}

async fn delete_survey(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let survey: Survey = locked(&ctx, &user, &mut change, SURVEY_TO_CHANGE, "survey_id", TRANSLATED).await?;
    deleted(change, "DELETE FROM oe_daily_diary_drone_survey WHERE id = $1", &survey.id.0).await
}

#[derive(Serialize, FromRow)]
pub struct Capture {
    id: Id,
    pub project_id: Id,
    captured_at: String,
    capture_type: String,
    file_url: String,
    point_count_estimate: Option<i32>,
    bbox_min: Stored<Option<Corner>>,
    bbox_max: Stored<Option<Corner>>,
    accuracy_mm: Option<Num>,
    notes: Option<String>,
    linked_bim_model_ref: Option<Id>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

const CAPTURE_TO_CHANGE: &str = concat!(
    "SELECT c.id, c.project_id, ",
    moment!("c.captured_at"),
    " AS captured_at, c.capture_type, c.file_url, c.point_count_estimate, ",
    "coalesce(c.bbox_min::text, 'null') AS bbox_min, coalesce(c.bbox_max::text, 'null') AS bbox_max, ",
    "c.accuracy_mm::text AS accuracy_mm, c.notes, c.linked_bim_model_ref, c.metadata::text AS metadata, ",
    moment!("c.created_at"),
    " AS created_at, ",
    moment!("c.updated_at"),
    " AS updated_at FROM oe_daily_diary_reality_capture c WHERE c.id = $1 FOR UPDATE"
);

const MOST_POINTS: i64 = 2_000_000_000;
const LEAST_EXACT: u128 = 999_999;

struct NewCapture(Capture, Moment);

impl Input for NewCapture {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let captured = fields.get("captured_at", body::moment)?.required()?;
        let capture = Capture {
            id: Id(new_id()),
            project_id: Id(fields.get("project_id", id)?.required()?),
            captured_at: captured.shown(),
            capture_type: fields.get("capture_type", one_of(CAPTURE_KINDS))?.or("laser_scan".into())?,
            file_url: file(fields)?,
            point_count_estimate: fields.get("point_count_estimate", count(MOST_POINTS))?.optional(),
            bbox_min: Stored(fields.get("bbox_min", corner)?.optional()),
            bbox_max: Stored(fields.get("bbox_max", corner)?.optional()),
            accuracy_mm: fields.get("accuracy_mm", between(8, 0, LEAST_EXACT))?.optional(),
            notes: fields.get("notes", stripped(0, 20_000))?.optional(),
            linked_bim_model_ref: fields.get("linked_bim_model_ref", id)?.optional().map(Id),
            metadata: Stored(Record::new()),
            created_at: String::new(),
            updated_at: String::new(),
        };
        Ok(Self(capture, captured))
    }
}

async fn create_capture(_: Ctx, _: Principal, new: NewCapture, mut change: Change) -> Result<Written, Stop> {
    let NewCapture(mut capture, captured) = new;
    let now = change.now().await?;
    // Python stores a missing corner as the JSON value null, not as NULL.
    sqlx::query(
        "INSERT INTO oe_daily_diary_reality_capture (id, created_at, updated_at, project_id, captured_at, \
         capture_type, file_url, point_count_estimate, bbox_min, bbox_max, accuracy_mm, notes, linked_bim_model_ref, \
         metadata) \
         SELECT $1, t, t, $3, $4::text::timestamptz, $5, $6, $7, $8::text::json, $9::text::json, $10::text::numeric, \
         $11, $12, '{}'::json FROM (SELECT $2::text::timestamptz AS t) now",
    )
    .bind(&capture.id.0)
    .bind(&now)
    .bind(&capture.project_id.0)
    .bind(captured.stored())
    .bind(&capture.capture_type)
    .bind(&capture.file_url)
    .bind(capture.point_count_estimate)
    .bind(json_text(&capture.bbox_min))
    .bind(json_text(&capture.bbox_max))
    .bind(digits(capture.accuracy_mm))
    .bind(&capture.notes)
    .bind(capture.linked_bim_model_ref.as_ref().map(|model| &model.0))
    .execute(change.db())
    .await?;
    (capture.created_at, capture.updated_at) = (now.clone(), now);
    let data = json!({
        "reality_capture_id": capture.id,
        "project_id": capture.project_id,
        "captured_at": captured.iso(),
        "capture_type": capture.capture_type,
    });
    let events = attached("daily_diary.reality_capture.attached", format!("reality_capture:{}", capture.id.0), data);
    let reply = Reply::json(&capture)?.created();
    Ok(change.done(reply, NO_HISTORY, events))
}

struct CapturePatch {
    captured_at: Option<Moment>,
    capture_type: Option<String>,
    point_count_estimate: Sent<i32>,
    bbox_min: Sent<Corner>,
    bbox_max: Sent<Corner>,
    accuracy_mm: Sent<Num>,
    notes: Sent<String>,
    linked_bim_model_ref: Sent<String>,
}

impl Input for CapturePatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            captured_at: unless_null(fields.get("captured_at", body::moment)?)?,
            capture_type: unless_null(fields.get("capture_type", one_of(CAPTURE_KINDS))?)?,
            point_count_estimate: fields.get("point_count_estimate", count(MOST_POINTS))?.sent(),
            bbox_min: fields.get("bbox_min", corner)?.sent(),
            bbox_max: fields.get("bbox_max", corner)?.sent(),
            accuracy_mm: fields.get("accuracy_mm", between(8, 0, LEAST_EXACT))?.sent(),
            notes: fields.get("notes", stripped(0, 20_000))?.sent(),
            linked_bim_model_ref: fields.get("linked_bim_model_ref", id)?.sent(),
        })
    }
}

async fn capture(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Capture, Stop> {
    let missing = Refusal::new(StatusCode::NOT_FOUND, "Reality capture not found").into();
    locked(ctx, user, change, CAPTURE_TO_CHANGE, "ds_id", missing).await
}

async fn update_capture(ctx: Ctx, user: Principal, patch: CapturePatch, mut change: Change) -> Result<Written, Stop> {
    let mut capture = capture(&ctx, &user, &mut change).await?;
    let mut update = Update::new(CAPTURE);
    put_moment(&mut update, "captured_at", &mut capture.captured_at, patch.captured_at.as_ref());
    if let Some(kind) = patch.capture_type {
        update.put("capture_type", kind.clone(), "");
        capture.capture_type = kind;
    }
    if let Some(points) = patch.point_count_estimate {
        update.put("point_count_estimate", points, "");
        capture.point_count_estimate = points;
    }
    for (column, old, new) in
        [("bbox_min", &mut capture.bbox_min, patch.bbox_min), ("bbox_max", &mut capture.bbox_max, patch.bbox_max)]
    {
        if let Some(new) = new {
            update.put(column, json_text(&new), "::text::json");
            old.0 = new;
        }
    }
    put_number(&mut update, "accuracy_mm", &mut capture.accuracy_mm, patch.accuracy_mm);
    put_text(&mut update, "notes", &mut capture.notes, patch.notes);
    put_id(&mut update, "linked_bim_model_ref", &mut capture.linked_bim_model_ref, patch.linked_bim_model_ref);
    let id = capture.id.0.clone();
    changed(change, update, &id, capture, |capture, at| capture.updated_at = at).await
}

async fn delete_capture(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let capture = capture(&ctx, &user, &mut change).await?;
    deleted(change, "DELETE FROM oe_daily_diary_reality_capture WHERE id = $1", &capture.id.0).await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn addresses() {
        assert_eq!(address(&json!(" /p/ö.jpg ")).unwrap().as_deref(), Some("/p/ö.jpg"));
        assert_eq!(address(&json!("HTTPS://a.example/ü")).unwrap().as_deref(), Some("HTTPS://a.example/ü"));
        assert_eq!(address(&json!("  ")), Some(None));
        for other in ["javascript:alert(1)", "p.jpg", "ftp://a", "http:/a", "ö"] {
            assert!(address(&json!(other)).is_none(), "{other}");
        }
    }

    #[test]
    fn numbers_between_bounds() {
        let height = between(10, DEEPEST, HIGHEST);
        for (sent, kept) in [("-12000", "-12000"), ("10000.00", "10000.00"), ("0.005", "0.01"), ("-0.10", "-0.10")] {
            assert_eq!(height(&json!(sent)).unwrap().to_string(), kept);
        }
        for other in ["-12000.001", "10000.001", "10000.01"] {
            assert!(height(&json!(other)).is_none(), "{other}");
        }
        assert!(between(14, 0, LARGEST_AREA)(&json!("-0.01")).is_none());
    }

    #[test]
    fn corners() {
        assert_eq!(json_text(&corner(&json!({"y": 1, "x": -0.5})).unwrap()), r#"{"y": 1.0, "x": -0.5}"#);
        for other in [json!({"x": "1"}), json!({" x": 1}), json!({"x": null}), json!({"x": 1e-5}), json!([1])] {
            assert!(corner(&other).is_none(), "{other}");
        }
    }

    #[test]
    fn places_on_earth() {
        assert_eq!(degrees(90.0)(&json!(52)), Some(Fraction(52.0)));
        assert!(degrees(90.0)(&json!(90.1)).is_none() && degrees(90.0)(&json!("52")).is_none());
    }
}
