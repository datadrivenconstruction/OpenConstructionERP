//! The project dashboard of lean planning and the charts behind it.

use oe_core::{Ctx, Money, Outcome, Principal, Reply, Rule, Stop, ask, projects, stored::failed};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::PgPool;

use super::lps::half_even;

const CATEGORIES: [&str; 9] =
    ["manpower", "material", "equipment", "info", "weather", "predecessor", "changes", "quality", "other"];

#[derive(Serialize)]
struct Ppc {
    week_start_date: String,
    total_commitments: i64,
    completed_commitments: i64,
    ppc_percent: Money,
}

/// The last closed weeks of a project, oldest first. A week without a share shows as `0`.
async fn trend(pool: &PgPool, project: &str, weeks: i64) -> Result<Vec<Ppc>, Stop> {
    let found: Vec<(String, Option<Money>)> = sqlx::query_as(
        "SELECT to_char(w.week_start_date, 'YYYY-MM-DD'), w.ppc_percent FROM oe_schedule_advanced_weekly_plan w \
         JOIN oe_schedule_advanced_master_schedule m ON m.id = w.master_schedule_id \
         WHERE m.project_id = $1 AND w.status = 'closed' ORDER BY w.week_start_date DESC LIMIT $2",
    )
    .bind(project)
    .bind(weeks)
    .fetch_all(pool)
    .await
    .map_err(failed)?;
    Ok(found
        .into_iter()
        .rev()
        .map(|(week_start_date, share)| Ppc {
            week_start_date,
            total_commitments: 0,
            completed_commitments: 0,
            ppc_percent: share.filter(|s| !s.0.is_zero()).unwrap_or(Money(sqlx::types::Decimal::ZERO)),
        })
        .collect())
}

/// How often each category was given in the weeks inside the two days, in the fixed order.
/// Without days, the ninety days up to today.
async fn reasons(pool: &PgPool, project: &str, from: Option<&str>, to: Option<&str>) -> Result<[i64; 9], Stop> {
    let found: Vec<String> = sqlx::query_scalar(
        "SELECT r.category FROM oe_schedule_advanced_rnc r \
         JOIN oe_schedule_advanced_commitment c ON c.id = r.commitment_id \
         JOIN oe_schedule_advanced_weekly_plan w ON w.id = c.week_plan_id \
         JOIN oe_schedule_advanced_master_schedule m ON m.id = w.master_schedule_id \
         WHERE m.project_id = $1 \
         AND w.week_start_date >= COALESCE($2::date, (now() AT TIME ZONE 'UTC')::date - 90) \
         AND w.week_end_date <= COALESCE($3::date, (now() AT TIME ZONE 'UTC')::date)",
    )
    .bind(project)
    .bind(from)
    .bind(to)
    .fetch_all(pool)
    .await
    .map_err(failed)?;
    let mut counts = [0; 9];
    for category in found {
        counts[CATEGORIES.iter().position(|c| *c == category).unwrap_or(8)] += 1;
    }
    Ok(counts)
}

fn by_category(counts: [i64; 9]) -> Map<String, Value> {
    CATEGORIES.iter().zip(counts).map(|(name, count)| ((*name).to_owned(), count.into())).collect()
}

async fn open_project<'a>(ctx: &'a Ctx, user: &Principal) -> Result<&'a str, Stop> {
    let project = ctx.id("project_id")?;
    projects::check(&ctx.pool, project, user, Rule::Shared).await?;
    Ok(project)
}

#[derive(Serialize)]
struct Dashboard<'a> {
    project_id: &'a str,
    ppc_trend: Vec<Ppc>,
    open_constraints: usize,
    constraints_by_type: Map<String, Value>,
    rnc_pareto: Map<String, Value>,
    active_master_schedules: i64,
    active_baselines: i64,
    current_week_commitments: i64,
}

const COUNTS: &str = "SELECT \
    (SELECT count(*) FROM (SELECT status FROM oe_schedule_advanced_master_schedule WHERE project_id = $1 \
        ORDER BY created_at DESC, id LIMIT 200) newest WHERE status = 'active'), \
    (SELECT count(*) FROM oe_schedule_advanced_baseline b \
        JOIN oe_schedule_advanced_master_schedule m ON m.id = b.master_schedule_id \
        WHERE m.project_id = $1 AND b.status = 'active'), \
    (SELECT count(c.id) FROM oe_schedule_advanced_commitment c \
        JOIN oe_schedule_advanced_weekly_plan w ON w.id = c.week_plan_id \
        JOIN oe_schedule_advanced_master_schedule m ON m.id = w.master_schedule_id \
        WHERE m.project_id = $1 AND m.status = 'active' \
        AND w.week_start_date <= (now() AT TIME ZONE 'UTC')::date \
        AND w.week_end_date >= (now() AT TIME ZONE 'UTC')::date)";

// The joins of Python's query, so that the types come out in the same order.
const HELD: &str = "SELECT k.constraint_type FROM oe_schedule_advanced_constraint k \
    LEFT JOIN oe_schedule_advanced_look_ahead l ON l.id = k.look_ahead_id \
    LEFT JOIN oe_schedule_advanced_master_schedule m ON m.id = l.master_schedule_id \
    WHERE m.project_id = $1 AND k.status IN ('open', 'in_progress', 'escalated')";

pub async fn project_dashboard(ctx: Ctx, user: Principal) -> Outcome {
    let project = open_project(&ctx, &user).await?;
    let held: Vec<String> = sqlx::query_scalar(HELD).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut by_type = Map::new();
    for kind in &held {
        let count = by_type.get(kind).and_then(Value::as_i64).unwrap_or(0) + 1;
        by_type.insert(kind.clone(), count.into());
    }
    let (masters, baselines, this_week): (i64, i64, i64) =
        sqlx::query_as(COUNTS).bind(project).fetch_one(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Dashboard {
        project_id: project,
        ppc_trend: trend(&ctx.pool, project, 12).await?,
        open_constraints: held.len(),
        constraints_by_type: by_type,
        rnc_pareto: by_category(reasons(&ctx.pool, project, None, None).await?),
        active_master_schedules: masters,
        active_baselines: baselines,
        current_week_commitments: this_week,
    })
}

pub struct TrendQuery {
    weeks: i64,
}

impl TrendQuery {
    pub fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self { weeks: ask::whole(ctx, "weeks", 1, 104)?.unwrap_or(12) })
    }
}

pub async fn ppc_trend(ctx: Ctx, user: Principal) -> Outcome {
    let weeks = TrendQuery::read(&ctx)?.weeks;
    let project = open_project(&ctx, &user).await?;
    Reply::json(&trend(&ctx.pool, project, weeks).await?)
}

pub struct Period<'a> {
    start: &'a str,
    end: &'a str,
}

impl<'a> Period<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        ask::required(ask::day(ctx, "period_start")?)?;
        ask::required(ask::day(ctx, "period_end")?)?;
        Ok(Self { start: ask::required(ctx.query("period_start"))?, end: ask::required(ctx.query("period_end"))? })
    }
}

#[derive(Serialize)]
struct Counts<'a> {
    period_start: &'a str,
    period_end: &'a str,
    counts: Map<String, Value>,
    total: i64,
}

pub async fn rnc_counts(ctx: Ctx, _: Principal) -> Outcome {
    let asked = Period::read(&ctx)?;
    let counts = reasons(&ctx.pool, ctx.project()?, Some(asked.start), Some(asked.end)).await?;
    Reply::json(&Counts {
        period_start: asked.start,
        period_end: asked.end,
        counts: by_category(counts),
        total: counts.iter().sum(),
    })
}

#[derive(Serialize)]
struct Bar {
    category: &'static str,
    count: i64,
    percent: f64,
    cum_percent: f64,
}

#[derive(Serialize)]
struct Chart<'a> {
    period_start: &'a str,
    period_end: &'a str,
    rows: Vec<Bar>,
    total: i64,
}

/// Every category, the most frequent first. Python keeps these shares as `float`.
pub async fn rnc_chart(ctx: Ctx, user: Principal) -> Outcome {
    let asked = Period::read(&ctx)?;
    let project = open_project(&ctx, &user).await?;
    let counts = reasons(&ctx.pool, project, Some(asked.start), Some(asked.end)).await?;
    let total: i64 = counts.iter().sum();
    let mut sorted: Vec<(&'static str, i64)> = CATEGORIES.iter().copied().zip(counts).collect();
    sorted.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(b.0)));
    let percent = |hundredths: i64| f64::from(i32::try_from(hundredths).unwrap_or(i32::MAX)) / 100.0;
    let mut running = 0;
    let rows = sorted
        .into_iter()
        .map(|(category, count)| {
            let share = half_even(count * 10_000, total.max(1));
            running += share;
            Bar { category, count, percent: percent(share), cum_percent: percent(running) }
        })
        .collect();
    Reply::json(&Chart { period_start: asked.start, period_end: asked.end, rows, total })
}
