//! How far a team has got with the platform, and what that goes along with.

use std::collections::HashMap;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    num::{Num, sure},
    stored::Id,
};
use serde::Serialize;
use sqlx::FromRow;

use crate::summary::{live_projects, primary_rates, status};

/// The changes of one register, `$closed` being the states nobody waits in.
macro_rules! changes {
    ($table:literal, $closed:literal) => {
        concat!(
            "SELECT i.project_id, i.created_at, btrim(COALESCE(i.ball_in_court, ''), E' \\t\\n\\r\\f\\v') <> '' AS known, ",
            status!("i"),
            " NOT IN (",
            $closed,
            ") AS open FROM ",
            $table,
            " i WHERE i.project_id = ANY($1)"
        )
    };
}

const CHANGES: &str = concat!(
    "SELECT x.project_id, count(*) AS changes, count(*) FILTER (WHERE x.known) AS known, ",
    "(avg(extract(epoch FROM clock_timestamp() - x.created_at)) FILTER (WHERE x.open) / 86400)::float8 AS days FROM (",
    changes!("oe_changeorders_order", "'executed', 'rejected', 'cancelled', 'withdrawn', 'closed', 'voided'"),
    " UNION ALL ",
    changes!("oe_variations_notice", "'responded', 'closed', 'cancelled', 'withdrawn'"),
    " UNION ALL ",
    changes!("oe_variations_request", "'approved', 'rejected', 'converted_to_vo', 'cancelled', 'withdrawn', 'closed'"),
    " UNION ALL ",
    changes!("oe_variations_order", "'completed', 'voided', 'cancelled', 'closed'"),
    " UNION ALL ",
    changes!("oe_moc_entry", "'implemented', 'declined', 'rejected', 'cancelled', 'closed'"),
    ") x GROUP BY 1"
);

#[derive(FromRow)]
struct Changes {
    project_id: Id,
    changes: i64,
    known: i64,
    days: Option<f64>,
}

const EVENTS: &str = "SELECT x.project_id, count(*) FROM (SELECT t.parent_entity_id AS project_id \
     FROM oe_activity_log t WHERE t.parent_entity_id = ANY($1) UNION ALL SELECT t.entity_id FROM oe_activity_log t \
     WHERE t.entity_id = ANY($1) AND t.parent_entity_id IS DISTINCT FROM t.entity_id) x GROUP BY 1";

/// `float(Decimal(repr(value)).quantize(..., ROUND_HALF_UP))` with four places.
fn four_places(value: f64) -> Result<f64, Stop> {
    Num::of_float(value)?.round(4)?.float()
}

const fn float(count: i64) -> f64 {
    count as f64
}

#[derive(Serialize)]
struct Score<'a> {
    project_id: &'a str,
    adoption: f64,
    cohort: &'static str,
}

/// Half for the activity per change, full at five, and half for changes with a known holder.
fn adoption(changes: &Changes, activity: i64) -> Result<f64, Stop> {
    let density = (float(activity) / float(changes.changes) / 5.0).clamp(0.0, 1.0);
    let known = (float(changes.known) / float(changes.changes)).clamp(0.0, 1.0);
    four_places((density * 0.5 + known * 0.5).clamp(0.0, 1.0))
}

#[derive(Serialize)]
struct Comparison {
    metric: &'static str,
    high_mean: Option<f64>,
    low_mean: Option<f64>,
    delta: Option<f64>,
    high_n: usize,
    low_n: usize,
    higher_is_better: bool,
    favours_high: Option<bool>,
    confidence: &'static str,
}

/// From the weakest to the strongest.
const CONFIDENCE: [&str; 4] = ["none", "low", "medium", "high"];

const fn confidence(fewest: usize) -> usize {
    match fewest {
        0..2 => 0,
        2..5 => 1,
        5..10 => 2,
        _ => 3,
    }
}

fn mean(values: &[f64]) -> Result<Option<f64>, Stop> {
    let count = i64::try_from(values.len()).map_err(|_| Stop::Forward("too many projects"))?;
    if count == 0 { Ok(None) } else { four_places(values.iter().sum::<f64>() / float(count)).and_then(sure).map(Some) }
}

/// The values of the projects with a high score against those with a low one.
fn compare(metric: &'static str, higher_is_better: bool, sides: &[Vec<f64>; 2]) -> Result<(Comparison, usize), Stop> {
    let [high, low] = sides;
    let (high_mean, low_mean) = (mean(high)?, mean(low)?);
    let delta = match (high_mean, low_mean) {
        (Some(high), Some(low)) => Some(sure(four_places(high - low)?)?),
        _ => None,
    };
    let rank = confidence(high.len().min(low.len()));
    let comparison = Comparison {
        metric,
        high_mean,
        low_mean,
        delta,
        high_n: high.len(),
        low_n: low.len(),
        higher_is_better,
        favours_high: delta.filter(|delta| *delta != 0.0).map(|delta| (delta > 0.0) == higher_is_better),
        confidence: CONFIDENCE[rank],
    };
    Ok((comparison, rank))
}

#[derive(Serialize)]
struct Benchmark<'a> {
    project_scores: Vec<Score<'a>>,
    comparisons: Vec<Comparison>,
    confidence: &'static str,
    high_count: usize,
    low_count: usize,
}

pub(crate) async fn benchmark(ctx: Ctx, user: Principal) -> Outcome {
    let projects = live_projects(&ctx, &user).await?;
    let rows: Vec<Changes> = sqlx::query_as(CHANGES).bind(&projects).fetch_all(&ctx.pool).await?;
    let changes: HashMap<&str, &Changes> = rows.iter().map(|row| (row.project_id.0.as_str(), row)).collect();
    let events: Vec<(String, i64)> = sqlx::query_as(EVENTS).bind(&projects).fetch_all(&ctx.pool).await?;
    let events: HashMap<String, i64> = events.into_iter().collect();
    let rates = primary_rates(&ctx, &projects).await?;

    let mut project_scores = Vec::with_capacity(projects.len());
    let (mut recovery, mut days) = ([Vec::new(), Vec::new()], [Vec::new(), Vec::new()]);
    let mut counts = [0, 0];
    for project in &projects {
        let changes = changes.get(project.as_str());
        let score = match changes {
            Some(changes) => sure(adoption(changes, events.get(project).copied().unwrap_or(0))?)?,
            None => 0.0,
        };
        let side = usize::from(score < 0.5);
        counts[side] += 1;
        if let Some(rate) = rates.get(project) {
            recovery[side].push(rate.float()?);
        }
        if let Some(age) = changes.and_then(|changes| changes.days) {
            days[side].push(age);
        }
        project_scores.push(Score { project_id: project, adoption: score, cohort: ["high", "low"][side] });
    }
    project_scores.sort_by(|a, b| b.adoption.total_cmp(&a.adoption).then_with(|| a.project_id.cmp(b.project_id)));

    let none = [Vec::new(), Vec::new()];
    let compared = [
        compare("recovery_rate", true, &recovery)?,
        compare("overrun_pct", false, &none)?,
        compare("avg_cycle_days", false, &days)?,
    ];
    let weakest = compared.iter().map(|(_, rank)| *rank).min().unwrap_or(0);
    Reply::json(&Benchmark {
        project_scores,
        comparisons: compared.into_iter().map(|(comparison, _)| comparison).collect(),
        confidence: CONFIDENCE[weakest],
        high_count: counts[0],
        low_count: counts[1],
    })
}

/// A step, what it weighs and the roles it is for; none stands for everybody.
struct Step {
    key: &'static str,
    label: &'static str,
    module: &'static str,
    weight: u32,
    roles: &'static [&'static str],
}

const fn step(
    key: &'static str,
    label: &'static str,
    module: &'static str,
    weight: u32,
    roles: &'static [&'static str],
) -> Step {
    Step { key, label, module, weight, roles }
}

/// In the order of the columns of [`OBSERVED`].
const STEPS: [Step; 9] = [
    step("create_project", "Create a project", "projects", 1, &[]),
    step("import_boq", "Import a bill of quantities", "boq", 2, &["manager", "estimator"]),
    step("run_takeoff", "Run a takeoff", "takeoff", 2, &["manager", "estimator", "field"]),
    step("start_approval", "Start an approval route", "approvals", 2, &["manager", "reviewer"]),
    step("log_change_order", "Log a change order", "changeorders", 2, &[]),
    step("run_ai_agent", "Run an AI agent", "ai_agents", 3, &[]),
    step("record_ai_verdict", "Record an AI verdict", "ai_agents", 3, &["manager", "estimator", "reviewer"]),
    step("assemble_evidence_pack", "Assemble an evidence pack", "claims_evidence", 3, &["manager", "reviewer"]),
    step("generate_value_report", "Generate a value report", "value", 2, &["manager"]),
];

/// Whether the project has an event of this kind.
macro_rules! logged {
    ($module:literal, $action:literal) => {
        concat!(
            "EXISTS (SELECT 1 FROM oe_activity_log t WHERE (t.parent_entity_id = $1 OR t.entity_id = $1) ",
            "AND t.module = '",
            $module,
            "' AND t.action = '",
            $action,
            "')"
        )
    };
}

const OBSERVED: &str = concat!(
    "SELECT ARRAY[true, ",
    "EXISTS (SELECT 1 FROM oe_boq_boq b WHERE b.project_id = $1), ",
    "EXISTS (SELECT 1 FROM oe_takeoff_measurement m WHERE m.project_id = $1), ",
    "EXISTS (SELECT 1 FROM oe_approval_routes_instance i JOIN oe_approval_routes_route r ON r.id = i.route_id ",
    "WHERE r.project_id = $1), ",
    "EXISTS (SELECT 1 FROM oe_changeorders_order c WHERE c.project_id = $1), ",
    "EXISTS (SELECT 1 FROM oe_ai_agents_run a WHERE a.project_id = $1), ",
    "EXISTS (SELECT 1 FROM oe_ai_agents_run a WHERE a.project_id = $1 AND a.trust->>'actual_outcome' IS NOT NULL), ",
    logged!("claims_evidence", "evidence_pack_assembled"),
    ", ",
    logged!("value", "report_generated"),
    "]"
);

#[derive(Clone, Serialize)]
struct Shown {
    key: &'static str,
    label: &'static str,
    module: &'static str,
    done: bool,
}

#[derive(Serialize)]
struct Checklist<'a> {
    project_id: &'a str,
    role: &'a str,
    adoption_score: u32,
    steps: Vec<Shown>,
    next_actions: Vec<Shown>,
}

/// The share in percent, a half to the even number.
const fn percent(done: u32, total: u32) -> u32 {
    if total == 0 {
        return 0;
    }
    let (whole, rest) = (done * 100 / total, done * 100 % total);
    if rest * 2 > total || rest * 2 == total && whole % 2 == 1 { whole + 1 } else { whole }
}

pub(crate) async fn checklist(ctx: Ctx, _user: Principal) -> Outcome {
    let project = ctx.project()?;
    let role = ctx.query("role").unwrap_or("manager");
    let observed: Vec<bool> = sqlx::query_scalar(OBSERVED).bind(project).fetch_one(&ctx.pool).await?;
    let (mut steps, mut done, mut total) = (Vec::new(), 0, 0);
    for (step, seen) in STEPS.iter().zip(observed) {
        if !step.roles.is_empty() && !step.roles.contains(&role) {
            continue;
        }
        total += step.weight;
        done += if seen { step.weight } else { 0 };
        steps.push(Shown { key: step.key, label: step.label, module: step.module, done: seen });
    }
    let next_actions = steps.iter().filter(|step| !step.done).take(3).cloned().collect();
    Reply::json(&Checklist { project_id: project, role, adoption_score: percent(done, total), steps, next_actions })
}

#[cfg(test)]
mod tests {
    use super::percent;

    #[test]
    fn a_half_goes_to_the_even_percent() {
        assert_eq!((percent(1, 8), percent(3, 8), percent(5, 8)), (12, 38, 62));
        assert_eq!((percent(0, 20), percent(20, 20), percent(1, 3), percent(2, 3)), (0, 100, 33, 67));
    }
}
