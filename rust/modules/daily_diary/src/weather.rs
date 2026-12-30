//! The weather of a day. An answer shows a field as it was sent, not as the database rounds or
//! converts it.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update, Written,
    body::{self, Moment, id, one_of, record, stripped},
    json, new_id,
    num::Num,
    stored::{Fraction, Id, Record, Stored},
    text,
};
use serde_json::Value;

use crate::{
    WEATHER_TO_CHANGE, Weather, locked,
    parts::{
        NO_HISTORY, Sent, between, changed, degrees, deleted, digits, is_past, put_moment, put_number, put_text,
        unless_null,
    },
};

const SOURCES: &[&str] = &["open_meteo", "manual", "sensor"];

pub fn add(module: Module) -> Module {
    const RECORDS: &str = "/api/v1/daily-diary/weather-records/";
    const RECORD: &str = "/api/v1/daily-diary/weather-records/{weather_id}";
    let of_body = Access::ProjectInBody { permission: Some("daily_diary.create"), rule: Rule::Shared };
    let of_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project the record belongs to",
    };
    module
        .write_body("create_weather_record", Method::POST, RECORDS, of_body, State::On, create)
        .write_body("update_weather_record", Method::PATCH, RECORD, of_record("daily_diary.update"), State::On, update)
        .write("delete_weather_record", Method::DELETE, RECORD, of_record("daily_diary.delete"), State::On, delete)
}

/// `_is_before_rise`, where every spelling but the usual ones is left to Python. It refuses a sun
/// that sets first.
fn sun_in_order(rise: Option<&str>, set: Option<&str>) -> Result<(), Stop> {
    let given = |text: Option<&str>| text.is_some_and(|text| !text::py_strip(text).is_empty());
    if !given(rise) || !given(set) {
        return Ok(());
    }
    let ordered = rise.zip(set).is_some_and(|(rise, set)| match (moment_of(rise), moment_of(set)) {
        (Some(rise), Some(set)) => rise.1 == set.1 && rise.0 < set.0,
        (None, None) => is_clock(rise) && is_clock(set) && rise < set,
        _ => false,
    });
    if ordered { Ok(()) } else { Err(Stop::Forward("a sun that may set before it rises")) }
}

/// The time without its zone, and the zone. The seconds may be missing.
fn moment_of(text: &str) -> Option<(String, String)> {
    let whole = if text.len() == 16 { format!("{text}:00") } else { text.to_owned() };
    let moment = body::moment(&Value::String(whole))?;
    let (iso, clock) = (moment.iso(), if moment.iso().as_bytes().get(19) == Some(&b'.') { 26 } else { 19 });
    Some((iso[..clock].to_owned(), iso[clock..].to_owned()))
}

/// `HH:MM`
fn is_clock(text: &str) -> bool {
    text.len() == 5 && moment_of(&format!("2026-01-01T{text}")).is_some()
}

/// What Python checks of a record that is new or changed.
async fn checked(change: &mut Change, weather: &Weather, captured: &str) -> Result<(), Stop> {
    sun_in_order(weather.sunrise.as_deref(), weather.sunset.as_deref())?;
    if weather.source == "open_meteo" { Ok(()) } else { is_past(change, captured).await }
}

struct New(Weather, Moment);

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let captured = fields.get("captured_at", body::moment)?.required()?;
        let weather = Weather {
            id: Id(new_id()),
            project_id: Id(fields.get("project_id", id)?.required()?),
            captured_at: captured.shown(),
            source: fields.get("source", one_of(SOURCES))?.or("manual".into())?,
            temperature_c: fields.get("temperature_c", between(6, 100, 100))?.optional(),
            humidity_pct: fields.get("humidity_pct", between(5, 0, 100))?.optional(),
            wind_speed_kmh: fields.get("wind_speed_kmh", between(6, 0, 1000))?.optional(),
            precipitation_mm: fields.get("precipitation_mm", between(6, 0, 9999))?.optional(),
            conditions_code: fields.get("conditions_code", stripped(0, 32))?.optional(),
            conditions_text: fields.get("conditions_text", stripped(0, 255))?.optional(),
            sunrise: fields.get("sunrise", stripped(0, 40))?.optional(),
            sunset: fields.get("sunset", stripped(0, 40))?.optional(),
            location_lat: fields.get("location_lat", degrees(90.0))?.optional(),
            location_lng: fields.get("location_lng", degrees(180.0))?.optional(),
            metadata: Stored(fields.get("metadata", record)?.or(Record::new())?),
            created_at: String::new(),
            updated_at: String::new(),
        };
        Ok(Self(weather, captured))
    }
}

async fn create(_: Ctx, _: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let New(mut weather, captured) = new;
    checked(&mut change, &weather, &captured.stored()).await?;
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_daily_diary_weather (id, created_at, updated_at, project_id, captured_at, source, \
         temperature_c, humidity_pct, wind_speed_kmh, precipitation_mm, conditions_code, conditions_text, sunrise, \
         sunset, location_lat, location_lng, metadata) \
         SELECT $1, t, t, $3, $4::text::timestamptz, $5, $6::text::numeric, $7::text::numeric, $8::text::numeric, \
         $9::text::numeric, $10, $11, $12, $13, $14, $15, $16::text::json \
         FROM (SELECT $2::text::timestamptz AS t) now",
    )
    .bind(&weather.id.0)
    .bind(&now)
    .bind(&weather.project_id.0)
    .bind(captured.stored())
    .bind(&weather.source)
    .bind(digits(weather.temperature_c))
    .bind(digits(weather.humidity_pct))
    .bind(digits(weather.wind_speed_kmh))
    .bind(digits(weather.precipitation_mm))
    .bind(&weather.conditions_code)
    .bind(&weather.conditions_text)
    .bind(&weather.sunrise)
    .bind(&weather.sunset)
    .bind(weather.location_lat.map(|lat| lat.0))
    .bind(weather.location_lng.map(|lng| lng.0))
    .bind(json::dumps(&Value::Object(weather.metadata.0.clone())))
    .execute(change.db())
    .await?;
    (weather.created_at, weather.updated_at) = (now.clone(), now);
    let reply = Reply::json(&weather)?.created();
    Ok(change.done(reply, NO_HISTORY, Events::Silent("the weather is not announced")))
}

struct Patch {
    captured_at: Option<Moment>,
    source: Option<String>,
    temperature_c: Sent<Num>,
    humidity_pct: Sent<Num>,
    wind_speed_kmh: Sent<Num>,
    precipitation_mm: Sent<Num>,
    conditions_code: Sent<String>,
    conditions_text: Sent<String>,
    sunrise: Sent<String>,
    sunset: Sent<String>,
    location_lat: Sent<Fraction>,
    location_lng: Sent<Fraction>,
    metadata: Option<Record>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            captured_at: unless_null(fields.get("captured_at", body::moment)?)?,
            source: unless_null(fields.get("source", one_of(SOURCES))?)?,
            temperature_c: fields.get("temperature_c", between(6, 100, 100))?.sent(),
            humidity_pct: fields.get("humidity_pct", between(5, 0, 100))?.sent(),
            wind_speed_kmh: fields.get("wind_speed_kmh", between(6, 0, 1000))?.sent(),
            precipitation_mm: fields.get("precipitation_mm", between(6, 0, 9999))?.sent(),
            conditions_code: fields.get("conditions_code", stripped(0, 32))?.sent(),
            conditions_text: fields.get("conditions_text", stripped(0, 255))?.sent(),
            sunrise: fields.get("sunrise", stripped(0, 40))?.sent(),
            sunset: fields.get("sunset", stripped(0, 40))?.sent(),
            location_lat: fields.get("location_lat", degrees(90.0))?.sent(),
            location_lng: fields.get("location_lng", degrees(180.0))?.sent(),
            metadata: unless_null(fields.get("metadata", record)?)?,
        })
    }
}

async fn stored(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Weather, Stop> {
    let missing = Refusal::new(StatusCode::NOT_FOUND, "Weather record not found").into();
    locked(ctx, user, change, WEATHER_TO_CHANGE, "weather_id", missing).await
}

async fn update(ctx: Ctx, user: Principal, patch: Patch, mut change: Change) -> Result<Written, Stop> {
    let mut weather = stored(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_daily_diary_weather");
    let judged =
        patch.captured_at.is_some() || patch.source.is_some() || patch.sunrise.is_some() || patch.sunset.is_some();
    let captured = patch.captured_at.as_ref().map_or_else(|| weather.captured_at.clone(), Moment::stored);
    put_moment(&mut update, "captured_at", &mut weather.captured_at, patch.captured_at.as_ref());
    if let Some(source) = patch.source {
        update.put("source", source.clone(), "");
        weather.source = source;
    }
    put_number(&mut update, "temperature_c", &mut weather.temperature_c, patch.temperature_c);
    put_number(&mut update, "humidity_pct", &mut weather.humidity_pct, patch.humidity_pct);
    put_number(&mut update, "wind_speed_kmh", &mut weather.wind_speed_kmh, patch.wind_speed_kmh);
    put_number(&mut update, "precipitation_mm", &mut weather.precipitation_mm, patch.precipitation_mm);
    put_text(&mut update, "conditions_code", &mut weather.conditions_code, patch.conditions_code);
    put_text(&mut update, "conditions_text", &mut weather.conditions_text, patch.conditions_text);
    put_text(&mut update, "sunrise", &mut weather.sunrise, patch.sunrise);
    put_text(&mut update, "sunset", &mut weather.sunset, patch.sunset);
    for (column, old, new) in [
        ("location_lat", &mut weather.location_lat, patch.location_lat),
        ("location_lng", &mut weather.location_lng, patch.location_lng),
    ] {
        if let Some(new) = new {
            update.put(column, new.map(|number| number.0), "");
            *old = new;
        }
    }
    if let Some(metadata) = patch.metadata {
        update.put("metadata", json::dumps(&Value::Object(metadata.clone())), "::text::json");
        weather.metadata.0 = metadata;
    }
    if judged {
        checked(&mut change, &weather, &captured).await?;
    }
    let id = weather.id.0.clone();
    changed(change, update, &id, weather, |weather, at| weather.updated_at = at).await
}

async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let weather = stored(&ctx, &user, &mut change).await?;
    deleted(change, "DELETE FROM oe_daily_diary_weather WHERE id = $1", &weather.id.0).await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_sun_rises_first() {
        for (rise, set) in [
            ("05:41", "21:03"),
            ("2026-05-01T05:41", "2026-05-01T21:03"),
            ("2026-05-01T05:41:00+02:00", "2026-05-01T05:41:00.5+02:00"),
            (" ", "nothing"),
        ] {
            assert!(sun_in_order(Some(rise), Some(set)).is_ok(), "{rise} {set}");
        }
        for (rise, set) in [
            ("21:03", "05:41"),
            ("05:41", "05:41"),
            ("05:41", "2026-05-01T21:03"),
            ("2026-05-01T05:41Z", "2026-05-01T21:03+02:00"),
            ("5:41", "9:03"),
            ("aa:aa", "bb:bb"),
        ] {
            assert!(sun_in_order(Some(rise), Some(set)).is_err(), "{rise} {set}");
        }
        assert!(sun_in_order(None, Some("05:41")).is_ok());
    }
}
