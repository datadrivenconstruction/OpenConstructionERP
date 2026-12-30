//! The metric catalogue of `catalogue.py` and the figures of a project against it.

use oe_core::{
    Ctx, Outcome, PageQuery, Principal, Reply, Stop,
    num::{Num, sure},
    stored::failed,
};
use serde::Serialize;

#[derive(Serialize, Clone, Copy)]
pub(crate) struct Metric {
    key: &'static str,
    category: &'static str,
    label: &'static str,
    unit: &'static str,
    direction: &'static str,
    description: &'static str,
}

const fn metric(
    key: &'static str,
    category: &'static str,
    label: &'static str,
    unit: &'static str,
    direction: &'static str,
    description: &'static str,
) -> Metric {
    Metric { key, category, label, unit, direction, description }
}

static METRICS: [Metric; 14] = [
    metric(
        "energy_diesel_l",
        "environmental",
        "Diesel consumed",
        "L",
        "lower_better",
        "On-site diesel burned by plant, generators and vehicles in the period.",
    ),
    metric(
        "energy_grid_kwh",
        "environmental",
        "Grid electricity",
        "kWh",
        "lower_better",
        "Grid electricity drawn by the site in the period.",
    ),
    metric(
        "water_m3",
        "environmental",
        "Water consumed",
        "m3",
        "lower_better",
        "Mains and abstracted water used on site in the period.",
    ),
    metric(
        "waste_total_t",
        "environmental",
        "Waste generated",
        "t",
        "lower_better",
        "Total construction and demolition waste removed from site.",
    ),
    metric(
        "waste_recycled_pct",
        "environmental",
        "Waste recycled",
        "%",
        "higher_better",
        "Share of site waste diverted from landfill for reuse or recycling.",
    ),
    metric(
        "co2e_site_t",
        "environmental",
        "Site CO2e emissions",
        "t CO2e",
        "lower_better",
        "Operational carbon of running the site (fuel plus purchased energy).",
    ),
    metric(
        "local_labour_pct",
        "social",
        "Local labour",
        "%",
        "higher_better",
        "Share of the site workforce hired from the local area.",
    ),
    metric(
        "training_hours",
        "social",
        "Training delivered",
        "h",
        "higher_better",
        "Person-hours of training and toolbox instruction delivered on site.",
    ),
    metric(
        "apprentices",
        "social",
        "Apprentices on site",
        "count",
        "higher_better",
        "Number of apprentices or trainees working on site in the period.",
    ),
    metric(
        "incidents",
        "social",
        "Safety incidents",
        "count",
        "lower_better",
        "Recordable health and safety incidents in the period.",
    ),
    metric("near_misses", "social", "Near misses", "count", "lower_better", "Near-miss events recorded in the period."),
    metric(
        "audits_passed_pct",
        "governance",
        "Audits passed",
        "%",
        "higher_better",
        "Share of quality, safety and environmental audits passed in the period.",
    ),
    metric(
        "compliance_findings_open",
        "governance",
        "Open compliance findings",
        "count",
        "lower_better",
        "Compliance or non-conformance findings still open at period end.",
    ),
    metric(
        "subcontractor_prequalified_pct",
        "governance",
        "Subcontractors prequalified",
        "%",
        "higher_better",
        "Share of active subcontractors that passed prequalification.",
    ),
];

pub(crate) async fn definitions(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&METRICS)
}

#[derive(Serialize)]
struct Point {
    period: String,
    value: String,
}

#[derive(Serialize)]
struct Figure<'a> {
    metric_key: &'static str,
    category: &'static str,
    label: &'static str,
    unit: &'static str,
    direction: &'static str,
    latest_period: Option<&'a str>,
    latest_value: Option<&'a str>,
    target: Option<&'a str>,
    on_track: Option<bool>,
    delta_pct: Option<f64>,
    entry_count: usize,
    trend: &'a [Point],
}

#[derive(Serialize)]
struct Pillars<'a> {
    environmental: Vec<Figure<'a>>,
    social: Vec<Figure<'a>>,
    governance: Vec<Figure<'a>>,
}

#[derive(Serialize)]
struct Summary<'a> {
    project_id: &'a str,
    trend_periods: i64,
    latest_period: Option<&'a str>,
    by_category: Pillars<'a>,
}

#[derive(Default)]
struct Series {
    points: Vec<Point>,
    target: Option<String>,
}

fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a reading that is no number"))
}

/// Whether the latest reading meets its target, and how far from it in percent.
fn standing(direction: &str, value: &str, target: Option<&str>) -> Result<(Option<bool>, Option<f64>), Stop> {
    let Some(target) = target else { return Ok((None, None)) };
    let (value, target) = (number(value)?, number(target)?);
    let order = value.compare(target)?;
    let on_track = if direction == "higher_better" { order.is_ge() } else { order.is_le() };
    let delta = if target.is_zero() {
        None
    } else {
        let share = value.minus(target)?.over(target)?.times(Num::HUNDRED)?;
        Some(sure(share.round_even(2)?.float()?)?)
    };
    Ok((Some(on_track), delta))
}

pub(crate) async fn summary(ctx: Ctx, _: Principal) -> Outcome {
    let periods = PageQuery::read(ctx.query("trend_periods"), None, 6, 24)?.limit;
    let shown = usize::try_from(periods).unwrap_or(24);
    let project = ctx.project()?;
    let rows: Vec<(String, String, String, Option<String>)> = sqlx::query_as(
        "SELECT metric_key, period, value::text, target::text FROM oe_esg_entry WHERE project_id = $1 \
         ORDER BY metric_key, period",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut series: [Series; 14] = Default::default();
    for (key, period, value, target) in rows {
        let Some(at) = METRICS.iter().position(|metric| metric.key == key) else { continue };
        series[at].points.push(Point { period, value });
        series[at].target = target;
    }
    let mut by_category = Pillars { environmental: Vec::new(), social: Vec::new(), governance: Vec::new() };
    let mut latest_period: Option<&str> = None;
    for (metric, series) in METRICS.iter().zip(&series) {
        let latest = series.points.last();
        let (on_track, delta_pct) = match latest {
            Some(point) => standing(metric.direction, &point.value, series.target.as_deref())?,
            None => (None, None),
        };
        let figure = Figure {
            metric_key: metric.key,
            category: metric.category,
            label: metric.label,
            unit: metric.unit,
            direction: metric.direction,
            latest_period: latest.map(|point| point.period.as_str()),
            latest_value: latest.map(|point| point.value.as_str()),
            target: series.target.as_deref(),
            on_track,
            delta_pct,
            entry_count: series.points.len(),
            trend: &series.points[series.points.len().saturating_sub(shown)..],
        };
        latest_period = latest_period.max(figure.latest_period);
        match metric.category {
            "environmental" => by_category.environmental.push(figure),
            "social" => by_category.social.push(figure),
            _ => by_category.governance.push(figure),
        }
    }
    Reply::json(&Summary { project_id: project, trend_periods: periods, latest_period, by_category })
}
