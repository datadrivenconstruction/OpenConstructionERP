//! Health of a machine, the forecast of its next service and what the fleet could save,
//! worked out in floats as `predictive_service.py` does.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask, moment,
    num::Num,
    stored::{Fraction, failed},
};
use serde::Serialize;
use serde_json::{Value, json};
use time::{Duration, OffsetDateTime};

use crate::dashboards::{BUSY, Month, OPEN, Rented, rounded, share};
use crate::write::missing;

const NO_MACHINE: &str = "Equipment not found";

pub(crate) fn routes(module: Module) -> Module {
    let read = || Access::NoProject { permission: Some(crate::READ), reason: "a machine belongs to no project" };
    let health = "/api/v1/equipment/equipment/{equipment_id}/health-analytics";
    let forecast = "/api/v1/equipment/equipment/{equipment_id}/failure-forecast";
    let fleet = "/api/v1/equipment/dashboard/fleet/optimization";
    module
        .get("health_analytics", health, read(), State::On, health_analytics)
        .get("failure_forecast", forecast, read(), State::On, failure_forecast)
        .get("fleet_optimization", fleet, read(), State::On, optimization)
        .reading(|ctx| Asked::read(ctx).map(drop))
}

/// Python's `round(x, places)`: both round the exact binary value, ties to even.
fn cut(value: f64, places: usize) -> f64 {
    format!("{value:.places$}").parse().unwrap_or(value)
}

/// Python 3.12 adds floats with a correction term.
fn total(values: impl IntoIterator<Item = f64>) -> f64 {
    let (mut sum, mut lost) = (0.0_f64, 0.0_f64);
    for value in values {
        let next = sum + value;
        lost += if sum.abs() >= value.abs() { (sum - next) + value } else { (value - next) + sum };
        sum = next;
    }
    if lost.is_finite() { sum + lost } else { sum }
}

fn median(values: &[f64]) -> f64 {
    let mut sorted = values.to_vec();
    sorted.sort_by(f64::total_cmp);
    let half = sorted.len() / 2;
    if sorted.len() % 2 == 1 { sorted[half] } else { (sorted[half - 1] + sorted[half]) / 2.0 }
}

/// Scores against the median; not empty.
fn zscores(values: &[f64]) -> Vec<f64> {
    let middle = median(values);
    let apart: Vec<f64> = values.iter().map(|v| (v - middle).abs()).collect();
    let spread = median(&apart);
    if spread != 0.0 {
        return values.iter().map(|v| 0.6745 * (v - middle) / spread).collect();
    }
    let mean = total(apart.iter().copied()) / values.len() as f64;
    values.iter().map(|v| if mean == 0.0 { 0.0 } else { 0.7979 * (v - middle) / mean }).collect()
}

#[derive(sqlx::FromRow)]
struct Reading {
    micros: i64,
    at: String,
    hour_meter: Option<f64>,
    fuel_level: Option<f64>,
}

/// Days between two moments given in microseconds.
fn days(micros: i64) -> f64 {
    micros as f64 / 1e6 / 86400.0
}

#[derive(Serialize)]
struct Anomaly {
    recorded_at: String,
    metric: &'static str,
    value: Fraction,
    z_score: Fraction,
    reason: &'static str,
}

fn anomaly(at: &Reading, metric: &'static str, value: f64, score: f64, reason: &'static str) -> Anomaly {
    Anomaly { recorded_at: at.at.clone(), metric, value: Fraction(value), z_score: Fraction(score), reason }
}

/// The readings that carry an hour meter, oldest first.
fn metered(readings: &[Reading]) -> Vec<(&Reading, f64)> {
    readings.iter().filter_map(|r| r.hour_meter.map(|h| (r, h))).collect()
}

fn anomalies(readings: &[Reading]) -> Vec<Anomaly> {
    let mut found = Vec::new();
    let fuel: Vec<(&Reading, f64)> = readings.iter().filter_map(|r| r.fuel_level.map(|f| (r, f))).collect();
    if fuel.len() >= 5 {
        let scores = zscores(&fuel.iter().map(|(_, f)| *f).collect::<Vec<_>>());
        for ((at, level), score) in fuel.iter().zip(scores) {
            if score.abs() >= 3.5 {
                let reason = "Fuel reading far outside the normal range (possible sensor fault, leak or theft)";
                found.push(anomaly(at, "fuel_level", cut(*level, 2), cut(score, 2), reason));
            }
        }
    }
    let hours = metered(readings);
    if hours.len() >= 5 {
        let mut rates = Vec::new();
        for pair in hours.windows(2) {
            let ((from, before), (to, after)) = (pair[0], pair[1]);
            let delta = after - before;
            if delta < 0.0 {
                let reason = "Hour-meter went backwards (meter reset or data error)";
                found.push(anomaly(to, "hour_meter", cut(after, 1), 0.0, reason));
                continue;
            }
            rates.push((to, delta / days(to.micros - from.micros).max(1e-6)));
        }
        if rates.len() >= 4 {
            let scores = zscores(&rates.iter().map(|(_, rate)| *rate).collect::<Vec<_>>());
            for ((at, rate), score) in rates.iter().zip(scores) {
                if score >= 3.5 {
                    let reason = "Daily running hours spiked well above the usual pattern";
                    found.push(anomaly(at, "usage_rate", cut(*rate, 2), cut(score, 2), reason));
                }
            }
        }
    }
    found
}

struct Trend {
    slope: f64,
    rising: bool,
    recent: f64,
    samples: usize,
}

fn trend(readings: &[Reading]) -> Trend {
    let hours = metered(readings);
    let mut trend = Trend { slope: 0.0, rising: false, recent: 0.0, samples: hours.len() };
    let Some(&(first, _)) = hours.first() else { return trend };
    // The middle of every interval in days, and the hours a day in it.
    let mut points = Vec::new();
    for pair in hours.windows(2) {
        let ((from, before), (to, after)) = (pair[0], pair[1]);
        let delta = after - before;
        if delta < 0.0 {
            continue;
        }
        let since = |r: &Reading| (r.micros - first.micros) as f64 / 1e6;
        let middle = (since(from) + since(to)) / 2.0 / 86400.0;
        points.push((middle, delta / days(to.micros - from.micros).max(1e-6)));
    }
    if points.len() < 2 {
        trend.recent = points.first().map_or(0.0, |p| p.1);
        return trend;
    }
    let count = points.len() as f64;
    let mean_x = total(points.iter().map(|p| p.0)) / count;
    let mean_y = total(points.iter().map(|p| p.1)) / count;
    let below = total(points.iter().map(|p| (p.0 - mean_x) * (p.0 - mean_x)));
    let slope = if below == 0.0 { 0.0 } else { total(points.iter().map(|p| (p.0 - mean_x) * (p.1 - mean_y))) / below };
    let last = points[points.len() - 1].0;
    let recent: Vec<f64> = points.iter().filter(|p| p.0 >= last - 30.0).map(|p| p.1).collect();
    let used = if recent.is_empty() { mean_y } else { total(recent.iter().copied()) / recent.len() as f64 };
    trend.slope = cut(slope, 4);
    trend.rising = slope > 0.01;
    trend.recent = cut(used, 3);
    trend
}

#[derive(Serialize)]
struct Health {
    health_score: Fraction,
    band: &'static str,
    anomaly_detected: bool,
    maintenance_trend: &'static str,
    reasons: Vec<String>,
    anomalies: Vec<Anomaly>,
    sample_count: usize,
}

fn health(readings: &[Reading], open: i64, overdue: bool, now: i64) -> Health {
    let mut score = 100.0_f64;
    let mut reasons = Vec::new();
    let anomalies = anomalies(readings);
    if !anomalies.is_empty() {
        score -= (8.0 * anomalies.len() as f64).min(40.0);
        reasons.push(format!("{} anomalous reading(s) detected", anomalies.len()));
    }
    if open > 0 {
        score -= (10.0 * open as f64).min(30.0);
        reasons.push(format!("{open} open maintenance work order(s)"));
    }
    if overdue {
        score -= 25.0;
        reasons.push("A required inspection is overdue".to_owned());
    }
    if let Some(newest) = readings.last() {
        let age = days(now - newest.micros);
        if age > 45.0 {
            score -= 15.0;
            reasons.push("No telemetry in the last 45 days".to_owned());
        } else if age > 21.0 {
            score -= 7.0;
            reasons.push("Telemetry feed is going stale".to_owned());
        }
    } else {
        score -= 10.0;
        reasons.push("No telemetry recorded yet".to_owned());
    }
    let trend = trend(readings);
    let climbing = trend.rising && trend.slope > 0.05;
    if climbing {
        score -= 8.0;
        reasons.push("Daily usage is climbing steeply".to_owned());
    }
    let score = score.clamp(0.0, 100.0);
    let band = if score >= 75.0 {
        "green"
    } else if score >= 50.0 {
        "amber"
    } else {
        "red"
    };
    let maintenance_trend = if anomalies.len() >= 2 || climbing {
        "deteriorating"
    } else if anomalies.is_empty() && open == 0 && !overdue && band == "green" {
        "improving"
    } else {
        "stable"
    };
    if reasons.is_empty() {
        reasons.push("All monitored signals within normal range".to_owned());
    }
    Health {
        health_score: Fraction(cut(score, 1)),
        band,
        anomaly_detected: !anomalies.is_empty(),
        maintenance_trend,
        reasons,
        anomalies,
        sample_count: readings.len(),
    }
}

/// A machine that is there, its hour meter, its readings and its health.
struct Machine {
    hours: f64,
    readings: Vec<Reading>,
    health: Health,
}

fn micros(now: OffsetDateTime) -> i64 {
    now.unix_timestamp() * 1_000_000 + i64::from(now.microsecond())
}

async fn machine(ctx: &Ctx, id: &str) -> Result<Machine, Stop> {
    let hours: Option<Option<f64>> =
        sqlx::query_scalar("SELECT hour_meter::float8 FROM oe_equipment_equipment WHERE id = $1")
            .bind(id)
            .fetch_optional(&ctx.pool)
            .await?;
    let hours = hours.ok_or_else(|| missing(NO_MACHINE))?.unwrap_or(0.0);
    let mut readings: Vec<Reading> = sqlx::query_as(concat!(
        "SELECT (extract(epoch FROM recorded_at) * 1000000)::int8 AS micros, ",
        moment!("recorded_at"),
        " AS at, hour_meter::float8 AS hour_meter, fuel_level::float8 AS fuel_level \
         FROM oe_equipment_telemetry WHERE equipment_id = $1 ORDER BY recorded_at DESC, id LIMIT 1000"
    ))
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    readings.sort_by_key(|r| r.micros);
    let now = OffsetDateTime::now_utc();
    let open: i64 = sqlx::query_scalar(OPEN).bind(id).fetch_one(&ctx.pool).await?;
    let overdue: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_equipment_inspection WHERE equipment_id = $1 AND valid_until < $2)",
    )
    .bind(id)
    .bind(now.date().to_string())
    .fetch_one(&ctx.pool)
    .await?;
    let health = health(&readings, open, overdue, micros(now));
    Ok(Machine { hours, readings, health })
}

async fn health_analytics(ctx: Ctx, _: Principal) -> Outcome {
    let id = ctx.id("equipment_id")?;
    let health = machine(&ctx, id).await?.health;
    let mut reply = serde_json::to_value(&health).map_err(|_| Stop::Forward("a figure that JSON cannot hold"))?;
    if let Value::Object(fields) = &mut reply {
        fields.insert("equipment_id".into(), json!(id));
    }
    Reply::json(&reply)
}

fn confidence(trend: &Trend, band: &str, scheduled: bool) -> f64 {
    let base = if scheduled { 0.55 } else { 0.3 };
    let more = (0.03 * trend.samples.saturating_sub(4) as f64).min(0.25);
    let steady = if trend.recent > 0.0 {
        let volatility = trend.slope.abs() / (trend.recent + 1e-6);
        (0.15 * (1.0 - volatility.min(1.0))).max(0.0)
    } else {
        0.0
    };
    let leaning = match band {
        "green" => 0.05,
        "red" => -0.05,
        _ => 0.0,
    };
    (base + more + steady + leaning).clamp(0.05, 0.95)
}

async fn failure_forecast(ctx: Ctx, _: Principal) -> Outcome {
    let id = ctx.id("equipment_id")?;
    let machine = machine(&ctx, id).await?;
    let next: Option<f64> = sqlx::query_scalar(
        "SELECT min(next_due_meter)::float8 FROM oe_equipment_maintenance_schedule \
         WHERE equipment_id = $1 AND active AND trigger_type = 'hours' AND next_due_meter::float8 > $2",
    )
    .bind(id)
    .bind(machine.hours)
    .fetch_one(&ctx.pool)
    .await?;
    let trend = trend(&machine.readings);
    let used = trend.recent;
    let (ahead, basis, scheduled) = match next.filter(|_| used > 0.0) {
        Some(meter) => {
            let days = ((meter - machine.hours) / used).ceil().clamp(0.0, 3650.0);
            (days as i64, "projected_usage_to_service", true)
        }
        None => {
            let mut horizon: i64 = match machine.health.band {
                "green" => 180,
                "red" => 21,
                _ => 75,
            };
            if used > 0.0 {
                horizon = ((horizon as f64 * (1.0 / (1.0 + used / 12.0))) as i64).max(7);
            }
            (horizon, "health_band_horizon", false)
        }
    };
    let predicted = (OffsetDateTime::now_utc() + Duration::days(ahead)).date().to_string();
    Reply::json(&json!({
        "equipment_id": id,
        "predicted_failure_date": predicted,
        "failure_confidence": Fraction(cut(confidence(&trend, machine.health.band, scheduled), 2)),
        "days_to_failure": ahead,
        "basis": basis,
        "daily_usage": Fraction(cut(used, 2)),
    }))
}

struct Asked {
    target: f64,
    window: i64,
}

impl Asked {
    fn read(ctx: &Ctx) -> Result<Self, Stop> {
        let target = match ctx.query("target_utilization") {
            None => 70.0,
            Some(text) => text
                .bytes()
                .all(|b| b.is_ascii_digit() || b == b'.')
                .then(|| text.parse::<f64>().ok())
                .flatten()
                .filter(|v| (0.0..=100.0).contains(v))
                .ok_or(Stop::Forward("a target that Python may refuse"))?,
        };
        Ok(Self { target, window: ask::whole(ctx, "window_days", 1, 365)?.unwrap_or(30) })
    }
}

#[derive(Serialize)]
struct Idle {
    equipment_id: String,
    code: String,
    name: String,
    utilization_pct: Fraction,
    estimated_idle_days: Fraction,
    estimated_monthly_saving: String,
}

struct Unit {
    id: String,
    code: String,
    band: &'static str,
    open: i64,
}

fn bundle(label: &str, units: &[&Unit]) -> Value {
    json!({
        "label": label,
        "equipment_ids": units.iter().map(|u| u.id.as_str()).collect::<Vec<_>>(),
        "codes": units.iter().map(|u| u.code.as_str()).collect::<Vec<_>>(),
        "unit_count": units.len(),
    })
}

async fn optimization(ctx: Ctx, _: Principal) -> Outcome {
    let asked = Asked::read(&ctx)?;
    let machines: Vec<(String, String, String, String)> =
        sqlx::query_as("SELECT id, code, name, status FROM oe_equipment_equipment ORDER BY code, id LIMIT 10000")
            .fetch_all(&ctx.pool)
            .await?;
    let rentals: Vec<Rented> = sqlx::query_as(BUSY).bind(None::<&str>).fetch_all(&ctx.pool).await?;
    let opened: Vec<(String, i64)> = sqlx::query_as(
        "SELECT equipment_id, count(*) FROM oe_equipment_work_order \
         WHERE status IN ('scheduled', 'in_progress') GROUP BY equipment_id",
    )
    .fetch_all(&ctx.pool)
    .await?;
    let month = Month::now();
    let total_units = machines.len();
    let (mut units, mut idle) = (Vec::new(), Vec::new());
    let mut savings = Num::ZERO;
    for (id, code, name, status) in machines {
        let own: Vec<&Rented> = rentals.iter().filter(|(of, ..)| *of == id).collect();
        let used = rounded(share(&own, &month))?;
        let open = opened.iter().find(|(of, _)| *of == id).map_or(0, |(_, count)| *count);
        let band = if open >= 2 {
            "red"
        } else if open == 1 || status != "active" {
            "amber"
        } else {
            "green"
        };
        if used < 35.0 {
            let days = ((asked.target - used) / 100.0).max(0.0) * asked.window as f64;
            let whole = Num::read(&format!("{days:.2}"))?.ok_or(Stop::Forward("days that are no number"))?;
            let saving = Num::new(120, 0).times(whole)?.round_even(2)?;
            savings = savings.plus(saving)?;
            let row = Idle {
                equipment_id: id.clone(),
                code: code.clone(),
                name,
                utilization_pct: Fraction(cut(used, 1)),
                estimated_idle_days: Fraction(cut(days, 1)),
                estimated_monthly_saving: saving.to_string(),
            };
            idle.push((saving, row));
        }
        units.push(Unit { id, code, band, open });
    }
    let waiting: Vec<&Unit> = units.iter().filter(|u| u.band != "green" || u.open > 0).collect();
    let mut bundles = Vec::new();
    if waiting.len() >= 2 {
        let (red, other): (Vec<&Unit>, Vec<&Unit>) = waiting.iter().partition(|u| u.band == "red");
        if red.len() >= 2 {
            bundles.push(bundle("Priority service run", &red));
        }
        if other.len() >= 2 {
            bundles.push(bundle("Routine service run", &other));
        }
        if bundles.is_empty() {
            bundles.push(bundle("Combined service run", &waiting));
        }
    }
    idle.sort_by(|a, b| b.0.compare(a.0).unwrap_or(std::cmp::Ordering::Equal));
    let idle: Vec<Idle> = idle.into_iter().map(|(_, row)| row).collect();
    Reply::json(&json!({
        "total_units": total_units,
        "target_utilization_pct": Fraction(asked.target),
        "window_days": asked.window,
        "underutilized_count": idle.len(),
        "estimated_monthly_savings": savings.round_even(2)?.to_string(),
        "underutilized": idle,
        "maintenance_bundles": bundles,
    }))
}
