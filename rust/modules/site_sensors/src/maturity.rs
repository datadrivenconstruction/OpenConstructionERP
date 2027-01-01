//! The maturity and estimated strength of a concrete pour, ASTM C1074, computed in the same order
//! of operations as `site_sensors/maturity.py` so that the floats come out alike.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, stored::failed, stored::plain};
use serde::Serialize;
use sqlx::{FromRow, PgConnection};

use crate::{iso, readings::device};

const GAS_J_MOL_K: f64 = 8.314;
const KELVIN: f64 = 273.15;
const WINDOW_S: f64 = 6.0 * 3600.0;

/// A temperature: microseconds since the epoch, degrees, and the time as Python writes it.
#[derive(FromRow)]
struct Temperature {
    us: i64,
    temp: f64,
    at: String,
}

#[derive(FromRow)]
struct Device {
    mix_id: Option<String>,
}

#[derive(FromRow)]
struct Mix {
    id: String,
    method: String,
    datum: f64,
    energy: f64,
    reference: f64,
    curve_a: f64,
    curve_b: f64,
    strip_strength: Option<f64>,
    fit_r2: Option<f64>,
    calibrated_min: Option<f64>,
    calibrated_max: Option<f64>,
}

#[derive(Serialize)]
pub(crate) struct Step {
    t: String,
    maturity: f64,
    temp: f64,
}

#[derive(Serialize)]
pub(crate) struct Maturity {
    device_id: String,
    mix_id: Option<String>,
    method: String,
    index_unit: &'static str,
    datum_temp_c: f64,
    activation_energy_kj_mol: Option<f64>,
    reference_temp_c: Option<f64>,
    maturity_c_h: f64,
    pub(crate) strength_mpa: Option<f64>,
    strength_status: Option<&'static str>,
    calibrated_min: Option<f64>,
    calibrated_max: Option<f64>,
    fit_r2: Option<f64>,
    pub(crate) target_strength_mpa: Option<f64>,
    hours_to_target: Option<f64>,
    hours_to_target_range: Option<[f64; 2]>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) series: Option<Vec<Step>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    target_maturity_c_h: Option<f64>,
}

/// A float both sides write alike.
pub(crate) fn written(number: f64) -> Result<f64, Stop> {
    if number == 0.0 || plain(number.abs()) {
        Ok(number)
    } else {
        Err(Stop::Forward("a number Python writes otherwise"))
    }
}

/// Python's `round`, which rounds the exact binary value half to even.
pub(crate) fn round(number: f64, places: usize) -> Result<f64, Stop> {
    written(format!("{number:.places$}").parse().map_err(|_| Stop::Forward("a number that does not round"))?)
}

#[allow(clippy::cast_precision_loss)]
fn seconds(from: i64, to: i64) -> f64 {
    (to - from) as f64 / 1e6
}

/// The cumulative index after each reading; the first is 0.
fn series(temps: &[Temperature], mix: Option<&Mix>) -> Vec<f64> {
    let arrhenius = mix.is_some_and(|mix| mix.method == "equivalent_age");
    let datum = mix.map_or(0.0, |mix| mix.datum);
    let q = mix.map_or(40.0, |mix| mix.energy) * 1000.0 / GAS_J_MOL_K;
    let reference = mix.map_or(20.0, |mix| mix.reference) + KELVIN;
    let mut total = 0.0_f64;
    let mut out = Vec::with_capacity(temps.len());
    for (i, now) in temps.iter().enumerate() {
        if i > 0 {
            let before = &temps[i - 1];
            let hours = seconds(before.us, now.us) / 3600.0;
            if arrhenius {
                let mean = (now.temp + before.temp) / 2.0 + KELVIN;
                if hours > 0.0 && mean > 0.0 {
                    total += (-q * (1.0 / mean - 1.0 / reference)).exp() * hours;
                }
            } else {
                let mean = (now.temp + before.temp) / 2.0;
                if hours > 0.0 && mean > datum {
                    total += (mean - datum) * hours;
                }
            }
        }
        out.push(total);
    }
    out
}

/// The hours to `target` at the mean rate of the last six hours, and at the fastest and slowest.
fn hours_to(temps: &[Temperature], values: &[f64], target: f64) -> (Option<f64>, Option<(f64, f64)>) {
    let (Some(last), Some(&now)) = (temps.last(), values.last()) else { return (None, None) };
    if now >= target {
        return (Some(0.0), Some((0.0, 0.0)));
    }
    let recent: Vec<(i64, f64)> = temps
        .iter()
        .zip(values)
        .filter(|(reading, _)| seconds(reading.us, last.us) <= WINDOW_S)
        .map(|(reading, value)| (reading.us, *value))
        .collect();
    let (mut fastest, mut slowest) = (None::<f64>, None::<f64>);
    for pair in recent.windows(2) {
        let ((from, low), (to, high)) = (pair[0], pair[1]);
        let hours = seconds(from, to) / 3600.0;
        if hours > 0.0 && high > low {
            let rate = (high - low) / hours;
            fastest = Some(fastest.map_or(rate, |best| best.max(rate)));
            slowest = Some(slowest.map_or(rate, |worst| worst.min(rate)));
        }
    }
    let (Some(fastest), Some(slowest), Some(&(first, start))) = (fastest, slowest, recent.first()) else {
        return (None, None);
    };
    let left = target - now;
    let range = (left / fastest, left / slowest);
    let mean = left / ((now - start) / (seconds(first, last.us) / 3600.0));
    (Some(mean), Some(range))
}

pub(crate) async fn read(ctx: Ctx, user: Principal) -> Outcome {
    let id = device(&ctx, &user).await?;
    Reply::json(&estimate(&ctx, &id).await?)
}

pub(crate) async fn estimate(ctx: &Ctx, id: &str) -> Result<Maturity, Stop> {
    let mut db = ctx.pool.acquire().await?;
    estimate_until(&mut db, id, None).await
}

/// `SiteSensorsService.maturity`, from the readings up to a moment or from all of them.
pub(crate) async fn estimate_until(db: &mut PgConnection, id: &str, until: Option<&str>) -> Result<Maturity, Stop> {
    let row: Device = sqlx::query_as("SELECT mix_id FROM oe_site_sensors_device WHERE id = $1")
        .bind(id)
        .fetch_one(&mut *db)
        .await
        .map_err(failed)?;
    let mix: Option<Mix> = sqlx::query_as(
        "SELECT id, method, datum_temp_c::float8 AS datum, activation_energy_kj_mol::float8 AS energy, \
         reference_temp_c::float8 AS reference, curve_a::float8 AS curve_a, curve_b::float8 AS curve_b, \
         strip_strength_mpa::float8 AS strip_strength, fit_r2, calibrated_min, calibrated_max \
         FROM oe_site_sensors_mix WHERE id = $1",
    )
    .bind(&row.mix_id)
    .fetch_optional(&mut *db)
    .await
    .map_err(failed)?;
    // Hourly means and raw readings together, from the cast of the pour on.
    let sql = concat!(
        "SELECT (extract(epoch FROM x.at) * 1000000)::bigint AS us, x.temp, ",
        iso!("x.at"),
        " AS at FROM (SELECT hour AS at, v_avg AS temp, device_id FROM oe_site_sensors_reading_hourly \
         UNION ALL SELECT recorded_at, value, device_id FROM oe_site_sensors_reading) x \
         JOIN oe_site_sensors_device d ON d.id = x.device_id \
         WHERE x.device_id = $1 AND (d.cast_at IS NULL OR x.at >= d.cast_at) \
         AND ($2::text IS NULL OR x.at <= $2::text::timestamptz) ORDER BY x.at, x.temp"
    );
    let temps: Vec<Temperature> = sqlx::query_as(sql).bind(id).bind(until).fetch_all(&mut *db).await.map_err(failed)?;
    let values = series(&temps, mix.as_ref());
    let now = values.last().copied().unwrap_or(0.0);
    let method = mix.as_ref().map(|mix| mix.method.clone()).filter(|method| !method.is_empty());
    let method = method.unwrap_or_else(|| "nurse_saul".to_owned());
    let from = temps.len().saturating_sub(200);
    let steps = temps
        .iter()
        .zip(&values)
        .skip(from)
        .map(|(reading, value)| {
            Ok(Step { t: reading.at.clone(), maturity: round(*value, 1)?, temp: written(reading.temp)? })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    let optional = |number: Option<f64>| number.map(written).transpose();
    let mut out = Maturity {
        device_id: id.to_owned(),
        mix_id: mix.as_ref().map(|mix| mix.id.clone()),
        index_unit: if method == "equivalent_age" { "h" } else { "c_h" },
        method,
        datum_temp_c: written(mix.as_ref().map_or(0.0, |mix| mix.datum))?,
        activation_energy_kj_mol: optional(mix.as_ref().map(|mix| mix.energy))?,
        reference_temp_c: optional(mix.as_ref().map(|mix| mix.reference))?,
        maturity_c_h: round(now, 1)?,
        strength_mpa: None,
        strength_status: None,
        calibrated_min: optional(mix.as_ref().and_then(|mix| mix.calibrated_min))?,
        calibrated_max: optional(mix.as_ref().and_then(|mix| mix.calibrated_max))?,
        fit_r2: optional(mix.as_ref().and_then(|mix| mix.fit_r2))?,
        target_strength_mpa: None,
        hours_to_target: None,
        hours_to_target_range: None,
        series: Some(steps),
        target_maturity_c_h: None,
    };
    let Some(mix) = mix else { return Ok(out) };
    let (low, high) = (mix.calibrated_min, mix.calibrated_max);
    if now <= 1.0 || low.is_some_and(|low| now < low) {
        out.strength_status = Some("below_range");
    } else {
        out.strength_mpa = Some(round((mix.curve_a + mix.curve_b * now.log10()).max(0.0), 2)?);
        out.strength_status = Some(match (low, high) {
            (Some(_), Some(high)) if now > high => "above_range",
            (Some(_), Some(_)) => "ok",
            _ => "uncalibrated",
        });
    }
    // The lowest target of the strips still standing, else the mix's own.
    let pending: Option<f64> = sqlx::query_scalar(
        "SELECT min(target_strength_mpa)::float8 FROM oe_site_sensors_strip WHERE device_id = $1 AND status <> 'struck'",
    )
    .bind(id)
    .fetch_one(db)
    .await
    .map_err(failed)?;
    if let Some(target) = pending.or(mix.strip_strength) {
        out.target_strength_mpa = Some(written(target)?);
        if mix.curve_b > 0.0 {
            // `black_box` keeps the power a `pow` call, as in Python.
            let need = std::hint::black_box(10.0_f64).powf((target - mix.curve_a) / mix.curve_b);
            out.target_maturity_c_h = Some(round(need, 1)?);
            let (mean, range) = hours_to(&temps, &values, need);
            out.hours_to_target = mean.map(|hours| round(hours, 1)).transpose()?;
            out.hours_to_target_range =
                range.map(|(fast, slow)| Ok::<_, Stop>([round(fast, 1)?, round(slow, 1)?])).transpose()?;
        }
    }
    Ok(out)
}
