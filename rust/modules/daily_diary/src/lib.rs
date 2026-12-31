//! Site diary: the days of a project, their entries, and what was recorded on site.

use http::StatusCode;
use oe_core::{
    Access, Change, Ctx, Module, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State, Stop, ask, body, moment,
    num::Num,
    projects,
    stored::{Fraction, Id, Record, Stored, failed},
    text,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, postgres::PgRow};

mod days;
mod entries;
mod figures;
mod media;
mod merge;
mod overviews;
mod pairs;
mod parts;
mod productivity;
mod records;
mod seal;
mod sensor;
mod weather;

const NAME: &str = "daily_diary";
/// Refusals that Python takes from its catalogue of texts.
const TRANSLATED: Stop = Stop::Forward("Python translates this refusal");

#[must_use]
pub fn module() -> Module {
    let permission = Some("daily_diary.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project the record belongs to" };
    let module = Module::new(NAME)
        .shipped(
            "list_productivity_trades",
            "/api/v1/daily-diary/productivity/trades",
            Access::Permission("daily_diary.read"),
        )
        .get("diaries", "/api/v1/daily-diary/diaries/", of_project, State::On, diaries)
        .reading(|ctx| Days::read(ctx).map(drop))
        .get("diary", "/api/v1/daily-diary/diaries/{diary_id}", by_id, State::On, diary)
        .get("entries", "/api/v1/daily-diary/diaries/{diary_id}/entries", by_id, State::On, entries)
        .get("entry", "/api/v1/daily-diary/diary-entries/{entry_id}", by_id, State::On, entry)
        .get("photos", "/api/v1/daily-diary/photos/", of_project, State::On, photos)
        .reading(|ctx| Taken::read(ctx).map(drop))
        .get("photo", "/api/v1/daily-diary/diary-photos/{photo_id}", by_id, State::On, photo)
        .get("weather", "/api/v1/daily-diary/weather-records/{weather_id}", by_id, State::On, weather)
        .get("videos", "/api/v1/daily-diary/diary-videos/", of_project, State::On, records::videos)
        .reading(|ctx| records::window(ctx).map(drop))
        .get("video", "/api/v1/daily-diary/diary-videos/{video_id}", by_id, State::On, records::video)
        .get("surveys", "/api/v1/daily-diary/drone-surveys/", of_project, State::On, records::surveys)
        .reading(|ctx| records::window(ctx).map(drop))
        .get("survey", "/api/v1/daily-diary/drone-surveys/{survey_id}", by_id, State::On, records::survey)
        .get("captures", "/api/v1/daily-diary/reality-captures/", of_project, State::On, records::captures)
        .reading(|ctx| records::window(ctx).map(drop))
        .get("capture", "/api/v1/daily-diary/reality-captures/{ds_id}", by_id, State::On, records::capture)
        .get("signatures", "/api/v1/daily-diary/archive-signatures/", by_id, State::On, records::signatures)
        .reading(|ctx| records::of_diary(ctx).map(drop))
        .get(
            "completeness",
            "/api/v1/daily-diary/diaries/{diary_id}/completeness",
            by_id,
            State::On,
            figures::completeness,
        )
        .get(
            "workforce",
            "/api/v1/daily-diary/diaries/{diary_id}/workforce-summary",
            by_id,
            State::On,
            figures::workforce,
        )
        .get("weather_today", "/api/v1/daily-diary/weather/today", of_project, State::On, figures::weather_today)
        .get(
            "signature",
            "/api/v1/daily-diary/archive-signatures/{signature_id}",
            by_id,
            State::On,
            records::signature,
        );
    let module = productivity::add(pairs::add(weather::add(entries::add(seal::add(days::add(media::add(module)))))));
    merge::add(overviews::add(sensor::add(module)))
}

#[derive(Serialize, FromRow)]
struct Diary {
    version: i32,
    id: Id,
    project_id: Id,
    diary_date: String,
    site_supervisor_id: Option<Id>,
    weather_summary: Stored<Record>,
    labour_count: i32,
    equipment_count: i32,
    status: String,
    notes: Option<String>,
    closed_at: Option<String>,
    closed_by: Option<Id>,
    owner_signature_ref: Option<String>,
    supervisor_signature_ref: Option<String>,
    pdf_export_ref: Option<Id>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! diary_rows {
    ($rest:expr) => {
        concat!(
            "SELECT d.version, d.id, d.project_id, d.diary_date, d.site_supervisor_id, ",
            "d.weather_summary::text AS weather_summary, d.labour_count, d.equipment_count, d.status, d.notes, ",
            moment!("d.closed_at"),
            " AS closed_at, d.closed_by, d.owner_signature_ref, d.supervisor_signature_ref, d.pdf_export_ref, ",
            "d.metadata::text AS metadata, ",
            moment!("d.created_at"),
            " AS created_at, ",
            moment!("d.updated_at"),
            " AS updated_at FROM oe_daily_diary_diary d WHERE ",
            $rest
        )
    };
}

macro_rules! wanted_diaries {
    () => {
        "d.project_id = $1 AND ($2::text IS NULL OR d.diary_date >= $2) AND ($3::text IS NULL OR d.diary_date <= $3) \
         AND ($4::text IS NULL OR d.status = $4)"
    };
}

const DIARY_COUNT: &str = concat!("SELECT count(*) FROM oe_daily_diary_diary d WHERE ", wanted_diaries!());
const DIARIES: &str = diary_rows!(concat!(wanted_diaries!(), " ORDER BY d.diary_date DESC LIMIT $5 OFFSET $6"));
const DIARY: &str = diary_rows!("d.id = $1");
const DIARY_TO_CHANGE: &str = diary_rows!("d.id = $1 FOR UPDATE");
/// The diary a device has sent before. The column holds the id as Python writes it, in quotes.
const DIARIES_OF_OP: &str = diary_rows!("d.project_id = $1 AND (d.metadata -> 'client_op_id')::text = $2 LIMIT 2");

#[derive(Serialize, FromRow)]
struct Entry {
    version: i32,
    id: Id,
    diary_id: Id,
    entry_type: String,
    entry_time: String,
    title: String,
    description: Option<String>,
    source_module: Option<String>,
    source_ref: Option<Id>,
    author_id: Option<Id>,
    photo_ids: Stored<Vec<String>>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! entry_rows {
    ($rest:expr) => {
        concat!(
            "SELECT e.version, e.id, e.diary_id, e.entry_type, ",
            moment!("e.entry_time"),
            " AS entry_time, e.title, e.description, e.source_module, e.source_ref, e.author_id, ",
            "e.photo_ids::text AS photo_ids, e.metadata::text AS metadata, ",
            moment!("e.created_at"),
            " AS created_at, ",
            moment!("e.updated_at"),
            " AS updated_at FROM oe_daily_diary_entry e WHERE ",
            $rest
        )
    };
}

macro_rules! wanted_entries {
    () => {
        "e.diary_id = $1 AND ($2::text IS NULL OR e.entry_type = $2)"
    };
}

const ENTRY_COUNT: &str = concat!("SELECT count(*) FROM oe_daily_diary_entry e WHERE ", wanted_entries!());
const ENTRIES: &str = entry_rows!(concat!(wanted_entries!(), " ORDER BY e.entry_time, e.id LIMIT $3 OFFSET $4"));
const ENTRY: &str = entry_rows!("e.id = $1");
const ENTRIES_OF_DAY: &str = entry_rows!("e.diary_id = $1 ORDER BY e.entry_time, e.id");
const ENTRY_TO_CHANGE: &str = entry_rows!("e.id = $1 FOR UPDATE");
const ENTRIES_OF_OP: &str = entry_rows!("e.diary_id = $1 AND (e.metadata -> 'client_op_id')::text = $2 LIMIT 2");

#[derive(Serialize, FromRow)]
#[allow(clippy::struct_excessive_bools)]
struct Photo {
    id: Id,
    diary_id: Option<Id>,
    project_id: Id,
    taken_at: String,
    photographer_id: Option<Id>,
    lat: Option<Fraction>,
    lng: Option<Fraction>,
    location_label: Option<String>,
    file_url: String,
    thumbnail_url: Option<String>,
    mime_type: String,
    file_size_bytes: i32,
    description: Option<String>,
    tags: Stored<Vec<String>>,
    is_360: bool,
    is_drone: bool,
    is_archived: bool,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! photo_rows {
    ($rest:expr) => {
        concat!(
            "SELECT p.id, p.diary_id, p.project_id, ",
            moment!("p.taken_at"),
            " AS taken_at, p.photographer_id, p.lat, p.lng, p.location_label, p.file_url, p.thumbnail_url, ",
            "p.mime_type, p.file_size_bytes, p.description, p.tags::text AS tags, p.is_360, p.is_drone, ",
            "p.is_archived, p.metadata::text AS metadata, ",
            moment!("p.created_at"),
            " AS created_at, ",
            moment!("p.updated_at"),
            " AS updated_at FROM oe_daily_diary_photo p WHERE ",
            $rest
        )
    };
}

/// Python reads a day as its first moment in UTC, also for the last day.
macro_rules! wanted_photos {
    () => {
        "p.project_id = $1 AND ($2::text IS NULL OR p.taken_at >= $2::timestamp AT TIME ZONE 'UTC') \
         AND ($3::text IS NULL OR p.taken_at <= $3::timestamp AT TIME ZONE 'UTC')"
    };
}

const PHOTO_COUNT: &str = concat!("SELECT count(*) FROM oe_daily_diary_photo p WHERE ", wanted_photos!());
const PHOTOS: &str = photo_rows!(concat!(wanted_photos!(), " ORDER BY p.taken_at DESC LIMIT $4 OFFSET $5"));
const PHOTO: &str = photo_rows!("p.id = $1");
const PHOTOS_OF_DAY: &str = photo_rows!("p.diary_id = $1");
const PHOTO_TO_CHANGE: &str = photo_rows!("p.id = $1 FOR UPDATE");

#[derive(Serialize, FromRow)]
struct Weather {
    id: Id,
    project_id: Id,
    captured_at: String,
    source: String,
    temperature_c: Option<Num>,
    humidity_pct: Option<Num>,
    wind_speed_kmh: Option<Num>,
    precipitation_mm: Option<Num>,
    conditions_code: Option<String>,
    conditions_text: Option<String>,
    sunrise: Option<String>,
    sunset: Option<String>,
    location_lat: Option<Fraction>,
    location_lng: Option<Fraction>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! weather_rows {
    ($rest:literal) => {
        concat!(
    "SELECT w.id, w.project_id, ",
    moment!("w.captured_at"),
    " AS captured_at, w.source, w.temperature_c::text AS temperature_c, w.humidity_pct::text AS humidity_pct, ",
    "w.wind_speed_kmh::text AS wind_speed_kmh, w.precipitation_mm::text AS precipitation_mm, w.conditions_code, ",
    "w.conditions_text, w.sunrise, w.sunset, w.location_lat, w.location_lng, w.metadata::text AS metadata, ",
    moment!("w.created_at"),
    " AS created_at, ",
    moment!("w.updated_at"),
    " AS updated_at FROM oe_daily_diary_weather w WHERE ",
    $rest
)
    };
}

const WEATHER: &str = weather_rows!("w.id = $1");
const WEATHER_TO_CHANGE: &str = weather_rows!("w.id = $1 FOR UPDATE");
pub(crate) const OF_DAY: &str = weather_rows!(
    "w.project_id = $1 \
     AND w.captured_at >= COALESCE($2::date, (now() AT TIME ZONE 'UTC')::date)::timestamp AT TIME ZONE 'UTC' \
     AND w.captured_at < (COALESCE($2::date, (now() AT TIME ZONE 'UTC')::date) + 1)::timestamp AT TIME ZONE 'UTC' \
     ORDER BY w.captured_at DESC"
);

/// Python writes the offset before the limit here.
#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

fn day<'a>(ctx: &'a Ctx, name: &str) -> Result<Option<&'a str>, Stop> {
    ask::day(ctx, name)?;
    Ok(ctx.query(name))
}

struct Days<'a> {
    page: PageQuery,
    from: Option<&'a str>,
    to: Option<&'a str>,
    status: Option<&'a str>,
}

impl<'a> Days<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 100, 500)?,
            from: day(ctx, "date_from")?,
            to: day(ctx, "date_to")?,
            status: ctx.query("status"),
        })
    }
}

struct Taken<'a> {
    page: PageQuery,
    from: Option<&'a str>,
    to: Option<&'a str>,
}

impl<'a> Taken<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 500, 2000)?,
            from: day(ctx, "date_from")?,
            to: day(ctx, "date_to")?,
        })
    }
}

/// A record that belongs to a project.
trait OfProject {
    fn project(&self) -> &str;
}

macro_rules! of_project {
    ($($record:ty),*) => {
        $(impl OfProject for $record {
            fn project(&self) -> &str {
                &self.project_id.0
            }
        })*
    };
}

of_project!(Diary, Photo, Weather, media::Video, media::Survey, media::Capture);

/// The record a path names, if the user may open its project. It stays locked until the change is done.
async fn locked<T>(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    query: &'static str,
    key: &str,
    missing: Stop,
) -> Result<T, Stop>
where
    T: OfProject + for<'r> FromRow<'r, PgRow> + Send + Sync + Unpin,
{
    let row: Option<T> = sqlx::query_as(query).bind(ctx.id(key)?).fetch_optional(change.db()).await.map_err(failed)?;
    let row = row.ok_or(missing)?;
    projects::check(&ctx.pool, row.project(), user, Rule::Shared).await?;
    Ok(row)
}

/// The record a path names, or the answer that there is none.
async fn one<T>(ctx: &Ctx, query: &'static str, key: &str, missing: &'static str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    let row = sqlx::query_as(query).bind(ctx.id(key)?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Ok(row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, missing))?)
}

fn missing_diary() -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, "Daily diary not found").into()
}

/// `client_op_id`: what a device calls its request, so that it can send it again.
fn op_id(value: &Value) -> Option<String> {
    let allowed = |b: u8| b.is_ascii_alphanumeric() || b"._:-".contains(&b);
    body::stripped(1, 64)(value).filter(|op| op.bytes().all(allowed))
}

fn stamped(metadata: &mut Record, op: String) {
    metadata.insert("client_op_id".into(), op.into());
}

async fn diary_for(ctx: &Ctx, user: &Principal) -> Result<Diary, Stop> {
    let diary: Diary = one(ctx, DIARY, "diary_id", "Daily diary not found").await?;
    projects::check(&ctx.pool, &diary.project_id.0, user, Rule::Shared).await?;
    Ok(diary)
}

async fn diaries(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let Days { page, from, to, status } = Days::read(&ctx)?;
    let total: i64 =
        sqlx::query_scalar(DIARY_COUNT).bind(project).bind(from).bind(to).bind(status).fetch_one(&ctx.pool).await?;
    let items: Vec<Diary> = sqlx::query_as(DIARIES)
        .bind(project)
        .bind(from)
        .bind(to)
        .bind(status)
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Page { items, total, offset: page.offset, limit: page.limit })
}

async fn diary(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&diary_for(&ctx, &user).await?)
}

fn checked(mut entry: Entry) -> Result<Entry, Stop> {
    entry.photo_ids.0 = entry.photo_ids.0.into_iter().map(text::id).collect::<Result<_, _>>()?;
    Ok(entry)
}

async fn entries(ctx: Ctx, user: Principal) -> Outcome {
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 500, 2000)?;
    let kind = ctx.query("entry_type");
    let diary = diary_for(&ctx, &user).await?.id.0;
    let total: i64 = sqlx::query_scalar(ENTRY_COUNT).bind(&diary).bind(kind).fetch_one(&ctx.pool).await?;
    let rows: Vec<Entry> = sqlx::query_as(ENTRIES)
        .bind(&diary)
        .bind(kind)
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let items = rows.into_iter().map(checked).collect::<Result<_, _>>()?;
    Reply::json(&Page::<Entry> { items, total, offset: page.offset, limit: page.limit })
}

async fn entry(ctx: Ctx, user: Principal) -> Outcome {
    let entry: Entry = one(&ctx, ENTRY, "entry_id", "Diary entry not found").await?;
    let project: String = sqlx::query_scalar("SELECT project_id FROM oe_daily_diary_diary WHERE id = $1")
        .bind(&entry.diary_id.0)
        .fetch_one(&ctx.pool)
        .await?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    Reply::json(&checked(entry)?)
}

async fn photos(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let Taken { page, from, to } = Taken::read(&ctx)?;
    let total: i64 = sqlx::query_scalar(PHOTO_COUNT).bind(project).bind(from).bind(to).fetch_one(&ctx.pool).await?;
    let items: Vec<Photo> = sqlx::query_as(PHOTOS)
        .bind(project)
        .bind(from)
        .bind(to)
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Page { items, total, offset: page.offset, limit: page.limit })
}

async fn photo(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Photo> =
        sqlx::query_as(PHOTO).bind(ctx.id("photo_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(TRANSLATED)?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}

async fn weather(ctx: Ctx, user: Principal) -> Outcome {
    let row: Weather = one(&ctx, WEATHER, "weather_id", "Weather record not found").await?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_of_requests() {
        assert_eq!(op_id(&Value::from(" a-1:B_.2 ")).as_deref(), Some("a-1:B_.2"));
        for other in ["", " ", "a b", "ö", "a/b", "a\"", &"x".repeat(65)] {
            assert!(op_id(&Value::from(other)).is_none(), "{other}");
        }
        let mut metadata = Record::new();
        metadata.insert("client_op_id".into(), 1.into());
        metadata.insert("a".into(), 2.into());
        stamped(&mut metadata, "x".into());
        assert_eq!(Value::Object(metadata).to_string(), r#"{"client_op_id":"x","a":2}"#);
    }
}
