//! The devices of a project, each with the limit that applies to it now, and what the page of the
//! sensors needs to know about the project.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, moment,
    page::PageQuery,
    stored::{Fraction, Id, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::{
    limits::{self, Place},
    maturity::{estimate, written},
    page,
};

#[derive(FromRow, Serialize)]
struct Columns {
    id: Id,
    project_id: Id,
    code: String,
    name: String,
    kind: String,
    unit: String,
    limit_value: Option<String>,
    lower_limit: Option<String>,
    limit_note: String,
    rolling_mean_hours: Option<Fraction>,
    record_only: bool,
    country_code: String,
    offline_after_minutes: i32,
    token_prefix: String,
    active: bool,
    last_seen_at: Option<String>,
    last_value: Option<Fraction>,
    lat: Option<Fraction>,
    lng: Option<Fraction>,
    mix_id: Option<Id>,
    pour_ref: String,
    cast_at: Option<String>,
    schedule_activity_id: Option<Id>,
    noise_zone: String,
    building_class: String,
    frequency_band: String,
    // These come later in the answer, or not at all.
    #[serde(skip)]
    own_limit: Option<f64>,
    #[serde(skip)]
    bim_model_id: Option<Id>,
    #[serde(skip)]
    bim_element_id: Option<Id>,
}

#[derive(Serialize)]
struct Device {
    #[serde(flatten)]
    row: Columns,
    effective_limit: Option<f64>,
    limit_source: String,
    night_limit_by_ordinance: bool,
    country_limit: Option<f64>,
    country_limit_source: String,
    bim_model_id: Option<Id>,
    bim_element_id: Option<Id>,
}

const DEVICES: &str = concat!(
    "SELECT d.id, d.project_id, d.code, d.name, d.kind, d.unit, d.limit_value::text AS limit_value, \
     d.limit_value::float8 AS own_limit, d.lower_limit::text AS lower_limit, d.limit_note, d.rolling_mean_hours, \
     d.record_only, d.country_code, d.offline_after_minutes, d.token_prefix, d.active, ",
    moment!("d.last_seen_at"),
    " AS last_seen_at, d.last_value, d.lat, d.lng, d.mix_id, d.pour_ref, ",
    moment!("d.cast_at"),
    " AS cast_at, d.schedule_activity_id, d.noise_zone, d.building_class, d.frequency_band, d.bim_model_id, \
     d.bim_element_id FROM oe_site_sensors_device d WHERE d.project_id = $1 AND ($2 = '' OR d.kind = $2) \
     ORDER BY d.code"
);

/// The country of the project and the unit system it chose.
async fn project(ctx: &Ctx) -> Result<(String, Value), Stop> {
    if !limits::known() {
        return Err(Stop::Forward("the limits of the countries are not read"));
    }
    let (country, metadata): (Option<String>, Option<Stored<Value>>) =
        sqlx::query_as("SELECT country_code, metadata::text FROM oe_projects_project WHERE id = $1")
            .bind(ctx.project()?)
            .fetch_one(&ctx.pool)
            .await
            .map_err(failed)?;
    let chosen = match metadata.map(|metadata| metadata.0) {
        None | Some(Value::Null) => Value::Null,
        Some(Value::Object(fields)) => fields.get("unit_system").cloned().unwrap_or(Value::Null),
        Some(_) => return Err(Stop::Forward("settings of another shape")),
    };
    Ok((country.unwrap_or_default(), chosen))
}

fn described(mut row: Columns, project: &str, minute: u32) -> Device {
    let (bim_model_id, bim_element_id, own_limit) = (row.bim_model_id.take(), row.bim_element_id.take(), row.own_limit);
    let country = if row.country_code.is_empty() { project } else { row.country_code.as_str() };
    let place =
        Place { zone: &row.noise_zone, building: &row.building_class, band: &row.frequency_band, frequency: None };
    let of_country = limits::sensor(country, &row.kind, Some(minute), &place);
    let effective = match own_limit {
        _ if row.record_only => None,
        Some(own) => Some((own, "device".to_owned())),
        None => of_country.clone(),
    };
    let replaced = of_country.filter(|_| own_limit.is_some() && row.kind != "custom");
    let night_limit_by_ordinance = row.kind == "noise" && own_limit.is_none() && limits::by_ordinance(country);
    let (effective_limit, limit_source) = effective.unzip();
    let (country_limit, country_limit_source) = replaced.unzip();
    Device {
        row,
        effective_limit,
        limit_source: limit_source.unwrap_or_default(),
        night_limit_by_ordinance,
        country_limit,
        country_limit_source: country_limit_source.unwrap_or_default(),
        bim_model_id,
        bim_element_id,
    }
}

pub(crate) async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let cut = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?;
    let (country, _) = project(&ctx).await?;
    let rows: Vec<Columns> = sqlx::query_as(DEVICES)
        .bind(ctx.project()?)
        .bind(ctx.query("kind").unwrap_or_default())
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let minute: i32 = sqlx::query_scalar(
        "SELECT (extract(hour FROM now() AT TIME ZONE 'UTC') * 60 + \
         extract(minute FROM now() AT TIME ZONE 'UTC'))::int4",
    )
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    let minute = u32::try_from(minute).unwrap_or_default();
    let devices = rows.into_iter().map(|row| described(row, &country, minute)).collect();
    page(devices, cut)
}

#[derive(Serialize)]
struct Ready {
    strip_id: String,
    element: String,
    device_code: String,
    strength_mpa: Option<f64>,
    target_strength_mpa: f64,
}

#[derive(Serialize)]
struct Context {
    country: String,
    unit_system: &'static str,
    strike_ready: Vec<Ready>,
    limit_grading: limits::Grading,
}

/// Country, unit system and the pours whose formwork may be struck now.
pub(crate) async fn context(ctx: Ctx, _: Principal) -> Outcome {
    let (country, chosen) = project(&ctx).await?;
    let country = country.to_uppercase();
    let unit_system = match chosen.as_str() {
        Some("metric") => "metric",
        Some("imperial") => "imperial",
        _ if ["US", "LR", "MM"].contains(&country.as_str()) => "imperial",
        _ => "metric",
    };
    // A device of another project has no code here.
    let strips: Vec<(String, String, String, String, f64)> = sqlx::query_as(
        "SELECT s.id::text, s.element, s.device_id::text, \
         COALESCE((SELECT d.code FROM oe_site_sensors_device d WHERE d.id = s.device_id \
         AND d.project_id = s.project_id), ''), s.target_strength_mpa::float8 \
         FROM oe_site_sensors_strip s WHERE s.project_id = $1 AND s.status = 'released' AND s.struck_at IS NULL \
         ORDER BY s.created_at",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut strike_ready = Vec::with_capacity(strips.len());
    for (strip_id, element, device, device_code, target) in strips {
        let strength_mpa = estimate(&ctx, &device).await?.strength_mpa;
        strike_ready.push(Ready {
            strip_id,
            element,
            device_code,
            strength_mpa,
            target_strength_mpa: written(target)?,
        });
    }
    let limit_grading = limits::grading(&country);
    Reply::json(&Context { country, unit_system, strike_ready, limit_grading })
}
