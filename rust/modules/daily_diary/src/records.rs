//! What was recorded on site besides the diary itself: videos, drone flights, reality captures and
//! the signatures that freeze a day.

use std::collections::BTreeMap;

use oe_core::{
    Ctx, Outcome, PageQuery, Principal, Reply, Rule, Stop, moment, projects,
    stored::{Id, Record, Shape, Stored, failed, plain},
    text,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, postgres::PgRow};

use crate::one;

/// A corner of a capture's box. The answer promises fractions, so a stored whole number gets one.
#[derive(Serialize)]
#[serde(transparent)]
pub(crate) struct Corner(BTreeMap<String, f64>);

impl Shape for Corner {
    fn read(value: Value) -> Option<Self> {
        let Value::Object(fields) = value else { return None };
        fields
            .into_iter()
            .map(|(name, value)| value.as_f64().filter(|number| plain(*number)).map(|number| (name, number)))
            .collect::<Option<_>>()
            .map(Self)
    }
}

#[derive(Serialize, FromRow)]
struct Video {
    id: Id,
    diary_id: Option<Id>,
    project_id: Id,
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

#[derive(Serialize, FromRow)]
struct Survey {
    id: Id,
    project_id: Id,
    flown_at: String,
    pilot_name: Option<String>,
    drone_model: Option<String>,
    area_m2: Option<String>,
    ortho_file_url: Option<String>,
    dsm_file_url: Option<String>,
    point_cloud_url: Option<String>,
    elevation_min_m: Option<String>,
    elevation_max_m: Option<String>,
    notes: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Capture {
    id: Id,
    project_id: Id,
    captured_at: String,
    capture_type: String,
    file_url: String,
    point_count_estimate: Option<i32>,
    bbox_min: Option<Stored<Option<Corner>>>,
    bbox_max: Option<Stored<Option<Corner>>>,
    accuracy_mm: Option<String>,
    notes: Option<String>,
    linked_bim_model_ref: Option<Id>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
pub(crate) struct Signature {
    pub(crate) id: Id,
    pub(crate) diary_id: Id,
    pub(crate) content_sha256: String,
    pub(crate) signed_at: String,
    pub(crate) signed_by: Option<Id>,
    pub(crate) signature_payload: Stored<Record>,
    pub(crate) revision: i32,
    pub(crate) created_at: String,
    pub(crate) updated_at: String,
}

macro_rules! video_rows {
    ($rest:expr) => {
        concat!(
            "SELECT v.id, v.diary_id, v.project_id, ",
            moment!("v.recorded_at"),
            " AS recorded_at, v.file_url, v.thumbnail_url, v.duration_seconds, v.file_size_bytes, v.description, ",
            "v.tags::text AS tags, v.metadata::text AS metadata, ",
            moment!("v.created_at"),
            " AS created_at, ",
            moment!("v.updated_at"),
            " AS updated_at FROM oe_daily_diary_video v WHERE ",
            $rest
        )
    };
}

macro_rules! survey_rows {
    ($rest:expr) => {
        concat!(
            "SELECT s.id, s.project_id, ",
            moment!("s.flown_at"),
            " AS flown_at, s.pilot_name, s.drone_model, s.area_m2::text AS area_m2, s.ortho_file_url, ",
            "s.dsm_file_url, s.point_cloud_url, s.elevation_min_m::text AS elevation_min_m, ",
            "s.elevation_max_m::text AS elevation_max_m, s.notes, s.metadata::text AS metadata, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM oe_daily_diary_drone_survey s WHERE ",
            $rest
        )
    };
}

macro_rules! capture_rows {
    ($rest:expr) => {
        concat!(
            "SELECT c.id, c.project_id, ",
            moment!("c.captured_at"),
            " AS captured_at, c.capture_type, c.file_url, c.point_count_estimate, c.bbox_min::text AS bbox_min, ",
            "c.bbox_max::text AS bbox_max, c.accuracy_mm::text AS accuracy_mm, c.notes, c.linked_bim_model_ref, ",
            "c.metadata::text AS metadata, ",
            moment!("c.created_at"),
            " AS created_at, ",
            moment!("c.updated_at"),
            " AS updated_at FROM oe_daily_diary_reality_capture c WHERE ",
            $rest
        )
    };
}

macro_rules! signature_rows {
    ($rest:expr) => {
        concat!(
            "SELECT g.id, g.diary_id, g.content_sha256, ",
            moment!("g.signed_at"),
            " AS signed_at, g.signed_by, g.signature_payload::text AS signature_payload, g.revision, ",
            moment!("g.created_at"),
            " AS created_at, ",
            moment!("g.updated_at"),
            " AS updated_at FROM oe_daily_diary_archive_signature g WHERE ",
            $rest
        )
    };
}

const VIDEOS: &str = video_rows!("v.project_id = $1 ORDER BY v.recorded_at DESC LIMIT $2 OFFSET $3");
const VIDEO: &str = video_rows!("v.id = $1");
const SURVEYS: &str = survey_rows!("s.project_id = $1 ORDER BY s.flown_at DESC LIMIT $2 OFFSET $3");
const SURVEY: &str = survey_rows!("s.id = $1");
const CAPTURES: &str = capture_rows!("c.project_id = $1 ORDER BY c.captured_at DESC LIMIT $2 OFFSET $3");
const CAPTURE: &str = capture_rows!("c.id = $1");
const SIGNATURES: &str = signature_rows!("g.diary_id = $1 ORDER BY g.revision");
pub(crate) const SIGNATURE: &str = signature_rows!("g.id = $1");

pub(crate) fn window(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 100, 500)
}

/// A page of a project's records, as a bare list.
async fn listed<T>(ctx: &Ctx, query: &'static str) -> Outcome
where
    T: for<'r> FromRow<'r, PgRow> + Serialize + Send + Unpin,
{
    let project = ctx.project()?;
    let page = window(ctx)?;
    let rows: Vec<T> = sqlx::query_as(query)
        .bind(project)
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

/// The record a path names, if the caller may open its project. An unknown id is Python's to refuse.
async fn found<T>(ctx: &Ctx, query: &'static str, key: &str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    let row = sqlx::query_as(query).bind(ctx.id(key)?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    row.ok_or(Stop::Forward("Python translates this refusal"))
}

async fn open_diary(ctx: &Ctx, user: &Principal, diary: &str) -> Result<(), Stop> {
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_daily_diary_diary WHERE id = $1")
        .bind(diary)
        .fetch_optional(&ctx.pool)
        .await?;
    let project = project.ok_or(Stop::Forward("Python translates this refusal"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(())
}

pub(crate) async fn videos(ctx: Ctx, _: Principal) -> Outcome {
    listed::<Video>(&ctx, VIDEOS).await
}

pub(crate) async fn video(ctx: Ctx, user: Principal) -> Outcome {
    let row: Video = found(&ctx, VIDEO, "video_id").await?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}

pub(crate) async fn surveys(ctx: Ctx, _: Principal) -> Outcome {
    listed::<Survey>(&ctx, SURVEYS).await
}

pub(crate) async fn survey(ctx: Ctx, user: Principal) -> Outcome {
    let row: Survey = found(&ctx, SURVEY, "survey_id").await?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}

pub(crate) async fn captures(ctx: Ctx, _: Principal) -> Outcome {
    listed::<Capture>(&ctx, CAPTURES).await
}

pub(crate) async fn capture(ctx: Ctx, user: Principal) -> Outcome {
    let row: Capture = one(&ctx, CAPTURE, "ds_id", "Reality capture not found").await?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}

/// The diary the query names; anything but a plain id is Python's to judge.
pub(crate) fn of_diary(ctx: &Ctx) -> Result<String, Stop> {
    text::id(ctx.query("diary_id").ok_or(Stop::Forward("Python asks for the diary"))?.to_owned())
}

pub(crate) async fn signatures(ctx: Ctx, user: Principal) -> Outcome {
    let diary = of_diary(&ctx)?;
    open_diary(&ctx, &user, &diary).await?;
    let rows: Vec<Signature> = sqlx::query_as(SIGNATURES).bind(&diary).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

pub(crate) async fn signature(ctx: Ctx, user: Principal) -> Outcome {
    let row: Signature = one(&ctx, SIGNATURE, "signature_id", "Archive signature not found").await?;
    open_diary(&ctx, &user, &row.diary_id.0).await?;
    Reply::json(&row)
}
