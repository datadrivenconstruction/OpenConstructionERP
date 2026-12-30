//! The day's range of the weather sensors of a project, noted on an open diary and as one weather
//! record at noon.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, History, Module, Principal, Reply, State, Stop, Written, body, json, new_id,
    num::sure, stored::failed,
};
use serde_json::{Map, Value, json};

use crate::{DIARY_TO_CHANGE, Diary, locked, missing_diary};

/// `round(value, 2)`: both languages round the exact binary value, halves to even.
fn rounded(value: f64) -> Result<f64, Stop> {
    let text = format!("{value:.2}");
    sure(text.parse().map_err(|_| Stop::Forward("a reading that is no number"))?)
}

struct Range {
    min: f64,
    max: f64,
    unit: String,
    devices: Vec<String>,
}

async fn day_range(change: &mut Change, project: &str, day: &str) -> Result<Option<Range>, Stop> {
    let devices: Vec<(String, String, String)> =
        sqlx::query_as("SELECT id, code, unit FROM oe_site_sensors_device WHERE project_id = $1 AND kind = 'weather'")
            .bind(project)
            .fetch_all(change.db())
            .await?;
    let Some((_, _, unit)) = devices.first() else { return Ok(None) };
    let unit = unit.clone();
    // Python takes the unit of whichever device the database gives first.
    if devices.iter().any(|(_, _, other)| *other != unit) {
        return Err(Stop::Forward("weather devices of several units"));
    }
    let ids: Vec<String> = devices.iter().map(|(id, _, _)| id.clone()).collect();
    let (min, max): (Option<f64>, Option<f64>) = sqlx::query_as(
        "WITH day AS (SELECT ($2 || ' 00:00:00+00')::timestamptz AS start) \
         SELECT LEAST( \
           (SELECT min(value) FROM oe_site_sensors_reading, day WHERE device_id::text = ANY($1) \
              AND recorded_at >= start AND recorded_at < start + interval '24 hours'), \
           (SELECT min(v_min) FROM oe_site_sensors_reading_hourly, day WHERE device_id::text = ANY($1) \
              AND hour >= start AND hour < start + interval '24 hours')), \
         GREATEST( \
           (SELECT max(value) FROM oe_site_sensors_reading, day WHERE device_id::text = ANY($1) \
              AND recorded_at >= start AND recorded_at < start + interval '24 hours'), \
           (SELECT max(v_max) FROM oe_site_sensors_reading_hourly, day WHERE device_id::text = ANY($1) \
              AND hour >= start AND hour < start + interval '24 hours'))",
    )
    .bind(&ids)
    .bind(day)
    .fetch_one(change.db())
    .await?;
    let (Some(min), Some(max)) = (min, max) else { return Ok(None) };
    let mut codes: Vec<String> = devices.into_iter().map(|(_, code, _)| code).collect();
    codes.sort();
    Ok(Some(Range { min: rounded(min)?, max: rounded(max)?, unit, devices: codes }))
}

/// The one sensor record of the day, written only when it says something else.
async fn record(change: &mut Change, project: &str, day: &str, range: &Range) -> Result<(), Stop> {
    let wind = if range.unit == "m/s" { Some(format!("{:.2}", range.max * 3.6)) } else { None };
    let metadata = json::dumps(&json!({
        "day_min": range.min, "day_max": range.max, "unit": range.unit, "devices": range.devices,
    }));
    let found: Option<String> = sqlx::query_scalar(
        "SELECT id FROM oe_daily_diary_weather WHERE project_id = $1 AND source = 'sensor' \
          AND captured_at = ($2 || ' 12:00:00+00')::timestamptz LIMIT 1 FOR UPDATE",
    )
    .bind(project)
    .bind(day)
    .fetch_optional(change.db())
    .await?;
    let sql = match found {
        Some(_) => {
            "UPDATE oe_daily_diary_weather SET wind_speed_kmh = COALESCE($2::text::numeric, wind_speed_kmh), \
             metadata = $3::text::json, updated_at = clock_timestamp() WHERE id = $1 \
             AND (wind_speed_kmh IS DISTINCT FROM COALESCE($2::text::numeric, wind_speed_kmh) \
              OR metadata::jsonb IS DISTINCT FROM $3::text::jsonb)"
        }
        None => {
            "INSERT INTO oe_daily_diary_weather (id, wind_speed_kmh, metadata, project_id, captured_at, source) \
             VALUES ($1, $2::text::numeric, $3::text::json, $4, ($5 || ' 12:00:00+00')::timestamptz, 'sensor')"
        }
    };
    let new = found.is_none();
    let query = sqlx::query(sql).bind(found.unwrap_or_else(new_id)).bind(wind).bind(metadata);
    let query = if new { query.bind(project).bind(day) } else { query };
    query.execute(change.db()).await?;
    Ok(())
}

async fn refresh(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let diary: Diary = locked(&ctx, &user, &mut change, DIARY_TO_CHANGE, "diary_id", missing_diary()).await?;
    let date = Value::String(diary.diary_date.clone());
    if diary.diary_date.len() != 10 || body::day(&date).is_none() {
        // Python reads other forms too, and today's date for a text that is none.
        return Err(Stop::Forward("a diary date of another form"));
    }
    let range = day_range(&mut change, &diary.project_id.0, &diary.diary_date).await?;
    if let Some(range) = range.filter(|_| diary.status == "open") {
        let sensor = json!({
            "min": range.min, "max": range.max, "unit": range.unit, "devices": range.devices,
            "source": "sensor",
        });
        if diary.weather_summary.0.get("sensor") != Some(&sensor) {
            let mut summary: Map<String, Value> = diary.weather_summary.0.clone();
            summary.insert("sensor".to_owned(), sensor);
            sqlx::query(
                "UPDATE oe_daily_diary_diary SET weather_summary = $2::text::json, updated_at = clock_timestamp() \
                  WHERE id = $1",
            )
            .bind(&diary.id.0)
            .bind(json::dumps(&Value::Object(summary)))
            .execute(change.db())
            .await?;
        }
        record(&mut change, &diary.project_id.0, &diary.diary_date, &range).await?;
    }
    let after: Diary =
        sqlx::query_as(DIARY_TO_CHANGE).bind(&diary.id.0).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&after)?;
    Ok(change.done(reply, History::Silent("Python writes no history here"), Events::Silent("and publishes no event")))
}

pub fn add(module: Module) -> Module {
    module.write(
        "refresh_sensor_weather",
        Method::POST,
        "/api/v1/daily-diary/diaries/{diary_id}/sensor-weather",
        Access::NoProject {
            permission: Some("daily_diary.update"),
            reason: "the handler checks the project the diary belongs to",
        },
        State::On,
        refresh,
    )
}
