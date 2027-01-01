//! Where a survey finds the programme of its project, and the counters of the geocoding cache.
//! The arithmetic is `geo_hub/survey_logic.py`.

use std::collections::HashMap;

use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, State, Stop, moment,
    stored::{Stored, failed},
    text::day,
};
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::may_see;

const REFUSED: Stop = Stop::Forward("Python words this refusal");
pub(crate) const OTHER: Stop = Stop::Forward("a stored value of another shape");
/// `CACHE_TTL`
const DAYS: i32 = 30;

pub(crate) fn routes(module: Module) -> Module {
    let read =
        Access::NoProject { permission: Some("geo_hub.read"), reason: "the handler checks the project of the survey" };
    let admin = Access::NoProject { permission: Some("geo_hub.admin"), reason: "the cache serves every project" };
    let owned =
        Access::NoProject { permission: Some("geo_hub.read"), reason: "the handler checks the project asked for" };
    let module = module.get("list_surveys", "/api/v1/geo-hub/surveys/", owned, State::On, list);
    module.get("survey_progress", "/api/v1/geo-hub/surveys/{survey_id}/progress", read, State::On, progress).get(
        "geocode_cache_stats",
        "/api/v1/geo-hub/geocode/cache/stats",
        admin,
        State::On,
        cache,
    )
}

/// The `SELECT` of captures as the API shows them, without findings.
macro_rules! captures {
    ($rest:literal) => {
        concat!(
            "SELECT json_build_object('id', t.id, 'project_id', t.project_id, 'kind', t.kind, 'platform', t.platform, ",
            "'captured_on', t.captured_on, 'name', t.name, 'overlay_id', t.overlay_id, 'scan_id', t.scan_id, ",
            "'gsd_cm', t.gsd_cm::text, 'crs_epsg', t.crs_epsg, 'bbox_min_lat', t.bbox_min_lat::text, ",
            "'bbox_min_lon', t.bbox_min_lon::text, 'bbox_max_lat', t.bbox_max_lat::text, ",
            "'bbox_max_lon', t.bbox_max_lon::text, 'sensor', t.sensor, 'width_px', t.width_px, ",
            "'height_px', t.height_px, 'metadata', t.metadata, 'created_at', ",
            moment!("t.created_at"),
            ", 'updated_at', ",
            moment!("t.updated_at"),
            ", 'warnings', CASE WHEN json_typeof(t.metadata::json -> 'warnings') = 'array' ",
            "THEN t.metadata::json -> 'warnings' ELSE '[]'::json END, 'findings', '[]'::json)::text ",
            "FROM oe_geo_survey_capture t WHERE ",
            $rest
        )
    };
}

const CAPTURES: &str =
    captures!("t.project_id = $1 ORDER BY t.captured_on DESC, t.created_at DESC, t.id LIMIT $2 OFFSET $3");
pub(crate) const CAPTURE: &str = captures!("t.id = $1");

/// A list carries no findings: the rules run for one capture at a time.
async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 200, 500)?;
    let project = crate::asked_project(&ctx, &user).await?;
    let items: Vec<Stored<Value>> = sqlx::query_scalar(CAPTURES)
        .bind(project)
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_geo_survey_capture WHERE project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;
    Reply::json(&json!({"items": items, "total": total, "offset": page.offset, "limit": page.limit}))
}

async fn cache(ctx: Ctx, _: Principal) -> Outcome {
    let (total, stale, hits, oldest, newest): (i64, i64, i64, Option<String>, Option<String>) =
        sqlx::query_as(concat!(
            "SELECT count(*), count(*) FILTER (WHERE cached_at < now() - make_interval(days => $1)), ",
            "COALESCE(sum(hit_count), 0)::bigint, ",
            moment!("min(cached_at)"),
            ", ",
            moment!("max(cached_at)"),
            " FROM oe_geo_hub_geocode_cache"
        ))
        .bind(DAYS)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&json!({
        "total": total,
        "fresh": total - stale,
        "stale": stale,
        "hit_sum": hits,
        "ttl_days": DAYS,
        "oldest_cached_at": oldest,
        "newest_cached_at": newest,
    }))
}

/// A stored date as `parse_date` reads it: the number of a day, or nothing for none.
pub(crate) fn date(stored: Option<&str>) -> Result<Option<i32>, Stop> {
    let Some(text) = stored.filter(|text| !text.is_empty()) else { return Ok(None) };
    // Python also reads other spellings, and takes what it cannot read for none.
    let found = text.trim().get(..10).and_then(day);
    Ok(Some(found.ok_or(OTHER)?.to_julian_day()))
}

fn two_places(value: f64) -> Result<f64, Stop> {
    format!("{value:.2}").parse().map_err(|_| OTHER)
}

/// `planned_pct_on_date`
fn planned(start: Option<i32>, end: Option<i32>, on: i32) -> Result<f64, Stop> {
    let (Some(start), Some(end)) = (start.or(end), end.or(start)) else { return Ok(0.0) };
    if on >= end {
        return Ok(100.0);
    }
    if on <= start {
        return Ok(0.0);
    }
    two_places(f64::from(on - start) / f64::from(end - start) * 100.0)
}

/// `tolerance_from`
fn tolerance(metadata: &Value) -> Result<f64, Stop> {
    let mut raw = metadata.get("geo_hub.survey_tolerance_pct").filter(|v| !v.is_null());
    if raw.is_none() {
        raw = metadata.get("geo_hub").and_then(|nested| nested.get("survey_tolerance_pct")).filter(|v| !v.is_null());
    }
    match raw {
        None => Ok(5.0),
        Some(value) => {
            let number = value.as_f64().ok_or(OTHER)?;
            Ok(if (0.0..=100.0).contains(&number) { number } else { 5.0 })
        }
    }
}

type Dates = (Option<String>, Option<String>);

/// `baseline_dates`, laid into the map by schedule and by activity alone.
fn baseline(into: &mut HashMap<(String, String), Dates>, schedule: &str, snapshot: &Value) -> Result<(), Stop> {
    let entries = if snapshot.is_object() { snapshot.get("activities") } else { Some(snapshot) };
    for entry in entries.and_then(Value::as_array).into_iter().flatten().filter_map(Value::as_object) {
        let first = |names: &[&str]| -> Result<Option<String>, Stop> {
            match names.iter().filter_map(|name| entry.get(*name)).find(|value| oe_core::json::truthy(value)) {
                None => Ok(None),
                Some(Value::String(text)) => Ok(Some(text.clone())),
                Some(_) => Err(OTHER),
            }
        };
        let id = first(&["activity_id", "id"])?;
        let start = first(&["start_date", "start", "baseline_start"])?;
        let end = first(&["end_date", "finish", "baseline_finish"])?;
        if let Some(id) = id.filter(|_| start.is_some() || end.is_some()) {
            into.insert((schedule.to_owned(), id.clone()), (start.clone(), end.clone()));
            into.insert((String::new(), id), (start, end));
        }
    }
    Ok(())
}

#[derive(FromRow)]
struct Activity {
    id: String,
    schedule_id: String,
    name: String,
    wbs_code: Option<String>,
    start_date: Option<String>,
    end_date: Option<String>,
}

async fn progress(ctx: Ctx, user: Principal) -> Outcome {
    let PageQuery { limit, offset } = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 500, 2000)?;
    let capture = ctx.id("survey_id")?;
    let found: Option<(String, String)> = sqlx::query_as(
        "SELECT project_id, to_char(captured_on, 'YYYY-MM-DD') FROM oe_geo_survey_capture WHERE id = $1",
    )
    .bind(capture)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let (project, captured) = found.ok_or(REFUSED)?;
    may_see(&ctx, &user, &project).await?;
    let on = date(Some(&captured))?.ok_or(OTHER)?;
    let metadata: Option<String> =
        sqlx::query_scalar("SELECT COALESCE(metadata::text, 'null') FROM oe_projects_project WHERE id = $1")
            .bind(&project)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let metadata: Value = serde_json::from_str(metadata.as_deref().unwrap_or("null")).map_err(|_| OTHER)?;
    let tolerance = tolerance(&metadata)?;
    let total: i64 = sqlx::query_scalar(
        "SELECT count(a.id) FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON s.id = a.schedule_id \
         WHERE s.project_id = $1",
    )
    .bind(&project)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    let activities: Vec<Activity> = sqlx::query_as(
        "SELECT a.id, a.schedule_id, a.name, a.wbs_code, a.start_date, a.end_date FROM oe_schedule_activity a \
         JOIN oe_schedule_schedule s ON s.id = a.schedule_id WHERE s.project_id = $1 \
         ORDER BY a.sort_order, a.start_date, a.id LIMIT $2 OFFSET $3",
    )
    .bind(&project)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let snapshots: Vec<(Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT schedule_id, snapshot_data::text FROM oe_schedule_baseline WHERE project_id = $1 AND is_active \
         ORDER BY COALESCE(baseline_date, ''), id",
    )
    .bind(&project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut base = HashMap::new();
    for (schedule, snapshot) in snapshots {
        let snapshot: Value = serde_json::from_str(snapshot.as_deref().unwrap_or("null")).map_err(|_| OTHER)?;
        baseline(&mut base, schedule.as_deref().unwrap_or_default(), &snapshot)?;
    }
    let observed: HashMap<String, (f64, String)> = sqlx::query_as::<_, (String, f64, String)>(
        "SELECT activity_id, observed_pct::float8, note FROM oe_geo_survey_observation WHERE capture_id = $1",
    )
    .bind(capture)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?
    .into_iter()
    .map(|(activity, pct, note)| (activity, (pct, note)))
    .collect();
    let mut items = Vec::with_capacity(activities.len());
    for a in activities {
        let dates =
            base.get(&(a.schedule_id.clone(), a.id.clone())).or_else(|| base.get(&(String::new(), a.id.clone())));
        let (start, end) = dates.map_or((&a.start_date, &a.end_date), |(start, end)| (start, end));
        let planned = planned(date(start.as_deref())?, date(end.as_deref())?, on)?;
        let seen = observed.get(&a.id);
        let variance = seen.map(|(pct, _)| two_places(pct - planned)).transpose()?;
        let status = match variance {
            None => "unobserved",
            Some(v) if v.abs() <= tolerance => "on_track",
            Some(v) if v > 0.0 => "ahead",
            Some(_) => "behind",
        };
        let code = a.wbs_code.filter(|code| !code.is_empty()).unwrap_or_else(|| a.id.chars().take(8).collect());
        items.push(json!({
            "activity_id": a.id,
            "code": code,
            "name": a.name,
            "planned_pct_on_date": planned,
            "observed_pct": seen.map(|(pct, _)| *pct),
            "variance_pct": variance,
            "status": status,
            "note": seen.map(|(_, note)| note.as_str()).unwrap_or_default(),
        }));
    }
    Reply::json(&json!({"items": items, "total": total, "offset": offset, "limit": limit}))
}
