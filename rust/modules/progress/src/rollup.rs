//! The figures worked out from the readings: per period, per position and against the design.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop, ask,
    num::{Num, sure},
    projects,
    stored::{Fraction, Id},
    text::py_strip,
};
use serde::Serialize;
use sqlx::FromRow;

/// The reading that counts is the one appended last.
macro_rules! latest_first {
    () => {
        "e.seq DESC, e.recorded_at DESC, e.created_at DESC, e.id DESC"
    };
}

/// Python's `round(value, 3)` of a float.
fn round3(value: f64) -> Result<f64, Stop> {
    format!("{value:.3}").parse().map_err(|_| Stop::Forward("a number that cannot be rounded here"))
}

fn fraction(value: f64) -> Result<Fraction, Stop> {
    Ok(Fraction(sure(value)?))
}

/// A stored quantity as a finite number; anything unreadable counts as nothing.
fn quantity(text: &str) -> Result<Num, Stop> {
    Ok(Num::read(py_strip(text))?.unwrap_or(Num::ZERO))
}

#[derive(FromRow)]
struct Position {
    id: String,
    parent_id: Option<String>,
    ordinal: String,
    description: String,
    unit: String,
    quantity: String,
}

async fn positions(ctx: &Ctx, project: &str) -> Result<Vec<Position>, Stop> {
    Ok(sqlx::query_as(
        "SELECT p.id, p.parent_id, p.ordinal, p.description, p.unit, p.quantity \
         FROM oe_boq_position p JOIN oe_boq_boq b ON p.boq_id = b.id WHERE b.project_id = $1",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?)
}

async fn latest_of(ctx: &Ctx, project: &str, ids: &[String]) -> Result<Vec<(String, f64)>, Stop> {
    Ok(sqlx::query_as(concat!(
        "SELECT boq_position_id, pct FROM (SELECT e.boq_position_id, e.percent_complete::float8 AS pct, ",
        "row_number() OVER (PARTITION BY e.boq_position_id ORDER BY ",
        latest_first!(),
        ") AS rn FROM oe_progress_entry e WHERE e.project_id = $1 AND e.boq_position_id = ANY($2)) r ",
        "WHERE rn = 1 ORDER BY boq_position_id"
    ))
    .bind(project)
    .bind(ids)
    .fetch_all(&ctx.pool)
    .await?)
}

/// The quantity-weighted percentage, the plain mean when nothing carries a quantity.
fn weighted(pct: &HashMap<&str, f64>, weights: &[(String, Num)]) -> Result<Option<f64>, Stop> {
    if weights.is_empty() {
        return Ok(None);
    }
    let (mut sum, mut total) = (Num::ZERO, Num::ZERO);
    for (id, weight) in weights {
        let read = Num::of_float(pct.get(id.as_str()).copied().unwrap_or(0.0))?;
        sum = sum.plus(weight.times(read)?)?;
        total = total.plus(*weight)?;
    }
    if total.is_positive() {
        return Ok(Some(round3(sum.over(total)?.float()?)?));
    }
    let plain: f64 = weights.iter().map(|(id, _)| pct.get(id.as_str()).copied().unwrap_or(0.0)).sum();
    #[allow(clippy::cast_precision_loss)]
    Ok(Some(round3(plain / weights.len() as f64)?))
}

/// One percentage per period for the entries that name neither a position nor a zone.
async fn project_level(ctx: &Ctx, project: &str) -> Result<Vec<(String, f64)>, Stop> {
    Ok(sqlx::query_as(concat!(
        "SELECT period_label, pct FROM (SELECT e.period_label, e.percent_complete::float8 AS pct, ",
        "row_number() OVER (PARTITION BY e.period_label ORDER BY ",
        latest_first!(),
        ") AS rn FROM oe_progress_entry e WHERE e.project_id = $1 AND e.boq_position_id IS NULL ",
        "AND e.location_id IS NULL) r WHERE rn = 1 ORDER BY period_label"
    ))
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?)
}

/// The progress of the whole project per period, weighted by the quantities of the bill.
async fn project_by_period(ctx: &Ctx, project: &str) -> Result<Vec<(String, f64)>, Stop> {
    let readings: Vec<(String, String, f64)> = sqlx::query_as(concat!(
        "SELECT period_label, boq_position_id, pct FROM (SELECT e.period_label, e.boq_position_id, ",
        "e.percent_complete::float8 AS pct, row_number() OVER (PARTITION BY e.period_label, e.boq_position_id ",
        "ORDER BY ",
        latest_first!(),
        ") AS rn FROM oe_progress_entry e WHERE e.project_id = $1 AND e.boq_position_id IS NOT NULL) r ",
        "WHERE rn = 1 ORDER BY period_label, boq_position_id"
    ))
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    if readings.is_empty() {
        return project_level(ctx, project).await;
    }
    let rows = positions(ctx, project).await?;
    let parents: HashSet<&str> = rows.iter().filter_map(|row| row.parent_id.as_deref()).collect();
    let mut weights = Vec::new();
    for row in rows.iter().filter(|row| !parents.contains(row.id.as_str())) {
        weights.push((row.id.clone(), quantity(&row.quantity)?));
    }
    let known: HashSet<&str> = weights.iter().map(|(id, _)| id.as_str()).collect();
    if !readings.iter().any(|(_, id, _)| known.contains(id.as_str())) {
        return project_level(ctx, project).await;
    }
    let labels: Vec<String> = sqlx::query_scalar(
        "SELECT DISTINCT period_label FROM oe_progress_entry WHERE project_id = $1 ORDER BY period_label",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let mut carried: HashMap<&str, f64> = HashMap::new();
    let mut series = Vec::with_capacity(labels.len());
    for label in labels {
        for (_, id, pct) in readings.iter().filter(|(of, id, _)| *of == label && known.contains(id.as_str())) {
            carried.insert(id, *pct);
        }
        let rolled = weighted(&carried, &weights)?.unwrap_or(0.0);
        series.push((label, rolled));
    }
    Ok(series)
}

#[derive(Serialize)]
struct Period {
    period_label: String,
    delta_pct: Fraction,
    cumulative_pct: Fraction,
    entry_count: i64,
}

#[derive(Serialize)]
struct Cumulative {
    project_id: Id,
    boq_position_id: Option<Id>,
    periods: Vec<Period>,
    current_cumulative_pct: Fraction,
}

pub async fn cumulative(ctx: Ctx, _user: Principal) -> Outcome {
    let position = ask::id(&ctx, "boq_position_id")?;
    let project = ctx.project()?;
    let counts: Vec<(String, i64)> = sqlx::query_as(
        "SELECT period_label, count(*) FROM oe_progress_entry WHERE project_id = $1 \
         AND ($2::text IS NULL OR boq_position_id = $2) GROUP BY period_label",
    )
    .bind(project)
    .bind(position)
    .fetch_all(&ctx.pool)
    .await?;
    let counts: HashMap<String, i64> = counts.into_iter().collect();
    let rows = match position {
        None => project_by_period(&ctx, project).await?,
        Some(position) => {
            sqlx::query_as(concat!(
                "SELECT period_label, pct FROM (SELECT e.period_label, e.percent_complete::float8 AS pct, ",
                "row_number() OVER (PARTITION BY e.period_label ORDER BY ",
                latest_first!(),
                ") AS rn FROM oe_progress_entry e WHERE e.project_id = $1 AND e.boq_position_id = $2) r ",
                "WHERE rn = 1 ORDER BY period_label"
            ))
            .bind(project)
            .bind(position)
            .fetch_all(&ctx.pool)
            .await?
        }
    };
    let mut periods = Vec::with_capacity(rows.len());
    let (mut previous, mut current) = (0.0_f64, 0.0);
    for (label, pct) in rows {
        current = round3(pct)?;
        periods.push(Period {
            delta_pct: fraction(round3(pct - previous)?)?,
            cumulative_pct: fraction(current)?,
            entry_count: counts.get(&label).copied().unwrap_or(0),
            period_label: label,
        });
        previous = pct;
    }
    Reply::json(&Cumulative {
        project_id: Id(project.to_string()),
        boq_position_id: position.map(|id| Id(id.to_string())),
        periods,
        current_cumulative_pct: fraction(current)?,
    })
}

#[derive(Serialize)]
struct Summary {
    boq_position_id: Id,
    current_pct: Fraction,
    entries_count: usize,
    last_recorded_at: Option<String>,
    last_period_label: Option<String>,
    is_rollup: bool,
}

pub async fn position_summary(ctx: Ctx, user: Principal) -> Outcome {
    let position = ctx.id("position_id")?;
    let project = ask::required(ask::id(&ctx, "project_id")?)?;
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    let rows = positions(&ctx, project).await?;
    let mut children: HashMap<&str, Vec<&str>> = HashMap::new();
    let mut quantities: HashMap<&str, &str> = HashMap::new();
    for row in &rows {
        quantities.insert(&row.id, &row.quantity);
        if let Some(parent) = &row.parent_id {
            children.entry(parent).or_default().push(&row.id);
        }
    }
    let mut weights: Vec<(String, Num)> = Vec::new();
    let mut stack = children.get(position).cloned().unwrap_or_default();
    let mut seen = HashSet::new();
    while let Some(node) = stack.pop() {
        if !seen.insert(node) {
            continue;
        }
        if let Some(below) = children.get(node) {
            stack.extend(below);
            continue;
        }
        weights.push((node.to_string(), quantity(quantities.get(node).copied().unwrap_or("0"))?));
    }
    let entries: Vec<(f64, String, String)> = sqlx::query_as(concat!(
        "SELECT t.percent_complete::float8, ",
        oe_core::moment!("t.recorded_at"),
        ", t.period_label FROM oe_progress_entry t WHERE t.project_id = $1 AND t.boq_position_id = $2 ",
        "ORDER BY t.recorded_at, t.seq LIMIT 1000"
    ))
    .bind(project)
    .bind(position)
    .fetch_all(&ctx.pool)
    .await?;
    let current = if weights.is_empty() {
        entries.last().map_or(0.0, |last| last.0)
    } else {
        let ids: Vec<String> = weights.iter().map(|(id, _)| id.clone()).collect();
        let latest = latest_of(&ctx, project, &ids).await?;
        let pct: HashMap<&str, f64> = latest.iter().map(|(id, pct)| (id.as_str(), *pct)).collect();
        weighted(&pct, &weights)?.unwrap_or(0.0)
    };
    let last = entries.last();
    Reply::json(&Summary {
        boq_position_id: Id(position.to_string()),
        current_pct: fraction(current)?,
        entries_count: entries.len(),
        last_recorded_at: last.map(|last| last.1.clone()),
        last_period_label: last.map(|last| last.2.clone()),
        is_rollup: !weights.is_empty(),
    })
}

#[derive(Serialize)]
struct Point {
    period_label: String,
    actual_cumulative_pct: Fraction,
    planned_cumulative_pct: Option<Fraction>,
}

#[derive(Serialize)]
struct Curve {
    project_id: Id,
    points: Vec<Point>,
}

pub async fn s_curve(ctx: Ctx, _user: Principal) -> Outcome {
    let project = ctx.project()?;
    let mut actual = BTreeMap::new();
    for (label, pct) in project_by_period(&ctx, project).await? {
        actual.insert(label, round3(pct)?);
    }
    let plan: Vec<(String, f64)> = sqlx::query_as(
        "SELECT period_label, planned_pct::float8 FROM oe_progress_plan \
         WHERE project_id = $1 AND location_id IS NULL ORDER BY period_label",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let mut planned = BTreeMap::new();
    for (label, pct) in plan {
        planned.insert(label, round3(pct)?);
    }
    let labels: BTreeSet<&String> = actual.keys().chain(planned.keys()).collect();
    let mut points = Vec::with_capacity(labels.len());
    let mut carried = 0.0;
    for label in labels {
        carried = actual.get(label).copied().unwrap_or(carried);
        points.push(Point {
            period_label: label.clone(),
            actual_cumulative_pct: fraction(carried)?,
            planned_cumulative_pct: planned.get(label).map(|pct| fraction(*pct)).transpose()?,
        });
    }
    Reply::json(&Curve { project_id: Id(project.to_string()), points })
}

#[derive(Serialize)]
struct Variance {
    boq_position_id: Id,
    ordinal: String,
    description: String,
    unit: String,
    design_quantity: Num,
    earned_quantity: Num,
    percent_complete: Num,
    variance: Num,
    variance_percent: Option<Num>,
    status: &'static str,
    is_over_run: bool,
    is_under_run: bool,
}

#[derive(Serialize)]
struct Rollup {
    position_count: usize,
    over_run_count: usize,
    under_run_count: usize,
    on_target_count: usize,
    design_quantity_total: Num,
    earned_quantity_total: Num,
    variance_total: Num,
    variance_percent: Option<Num>,
}

#[derive(Serialize)]
struct Report {
    project_id: Id,
    positions: Vec<Variance>,
    rollup: Rollup,
}

/// `variance / design * 100` at three decimals, nothing when nothing was designed.
fn of_design(variance: Num, design: Num) -> Result<Option<Num>, Stop> {
    if design.is_zero() {
        return Ok(None);
    }
    Ok(Some(variance.over(design)?.times(Num::HUNDRED)?.round(3)?))
}

pub async fn quantity_variance(ctx: Ctx, _user: Principal) -> Outcome {
    let project = ctx.project()?;
    let rows = positions(&ctx, project).await?;
    let ids: Vec<String> = rows.iter().map(|row| row.id.clone()).collect();
    let meta: HashMap<&str, &Position> = rows.iter().map(|row| (row.id.as_str(), row)).collect();
    let latest = if ids.is_empty() { Vec::new() } else { latest_of(&ctx, project, &ids).await? };
    let mut out = Vec::with_capacity(latest.len());
    let (mut designed, mut earned_total, mut total) = (Num::ZERO, Num::ZERO, Num::ZERO);
    let (mut over_run, mut under_run) = (0, 0);
    for (id, pct) in latest {
        let Some(row) = meta.get(id.as_str()) else { continue };
        let design = quantity(&row.quantity)?;
        let percent = Num::of_float(pct)?;
        let earned = design.times(percent)?.over(Num::HUNDRED)?;
        let variance = earned.minus(design)?;
        let (is_over_run, is_under_run) = (variance.is_positive(), variance.is_negative());
        over_run += usize::from(is_over_run);
        under_run += usize::from(is_under_run);
        designed = designed.plus(design)?;
        earned_total = earned_total.plus(earned)?;
        total = total.plus(variance)?;
        out.push(Variance {
            boq_position_id: Id(id),
            ordinal: row.ordinal.clone(),
            description: row.description.clone(),
            unit: row.unit.clone(),
            design_quantity: design,
            earned_quantity: earned,
            percent_complete: percent,
            variance,
            variance_percent: of_design(variance, design)?,
            status: match (is_over_run, is_under_run) {
                (true, _) => "over_run",
                (_, true) => "under_run",
                _ => "on_target",
            },
            is_over_run,
            is_under_run,
        });
    }
    let rollup = Rollup {
        position_count: out.len(),
        over_run_count: over_run,
        under_run_count: under_run,
        on_target_count: out.len() - over_run - under_run,
        design_quantity_total: designed,
        earned_quantity_total: earned_total,
        variance_total: total,
        variance_percent: of_design(total, designed)?,
    };
    Reply::json(&Report { project_id: Id(project.to_string()), positions: out, rollup })
}

#[derive(Serialize)]
struct Recordable {
    boq_position_id: Id,
    ordinal: String,
    description: String,
    unit: String,
}

#[derive(Serialize)]
struct Recordables {
    items: Vec<Recordable>,
    total: usize,
    offset: i64,
    limit: i64,
}

/// `offset` and `limit` of the position picker.
pub fn picker(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    Ok((offset, ask::whole(ctx, "limit", 1, 5000)?.unwrap_or(5000)))
}

pub async fn recordable(ctx: Ctx, _user: Principal) -> Outcome {
    let (offset, limit) = picker(&ctx)?;
    let mut rows = positions(&ctx, ctx.project()?).await?;
    rows.sort_by(|a, b| (&a.ordinal, &a.description).cmp(&(&b.ordinal, &b.description)));
    let total = rows.len();
    let items = rows
        .into_iter()
        .skip(usize::try_from(offset).unwrap_or(usize::MAX))
        .take(usize::try_from(limit).unwrap_or(usize::MAX))
        .map(|row| Recordable {
            boq_position_id: Id(row.id),
            ordinal: row.ordinal,
            description: row.description,
            unit: row.unit,
        })
        .collect();
    Reply::json(&Recordables { items, total, offset, limit })
}
