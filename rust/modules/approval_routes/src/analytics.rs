//! How long the approvals of a project take and where they wait, `approval_routes/analytics.py`.

use std::{cmp::Ordering, collections::HashMap};

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, ask, moment, room, stored::failed};
use serde::Serialize;
use sqlx::FromRow;

use crate::{
    TARGET_KINDS,
    timeline::{days, hours},
};

/// So many approvals are measured at most; the counts by status cover all of them.
const MOST: usize = 5000;
const RANKED: usize = 8;

#[derive(FromRow)]
struct Window {
    now_us: i64,
    generated_at: String,
    started_after: String,
}

#[derive(FromRow)]
struct Approval {
    id: String,
    route_id: String,
    status: String,
    current_step_ordinal: i32,
    started_us: i64,
    completed_us: Option<i64>,
}

#[derive(FromRow)]
struct Step {
    route_id: String,
    ordinal: i32,
    approver_role: Option<String>,
    sla_hours: Option<i32>,
}

#[derive(Serialize)]
struct Kpis {
    total_instances: i64,
    pending: i64,
    approved: i64,
    rejected: i64,
    cancelled: i64,
    approval_rate: Option<f64>,
    avg_cycle_days: Option<f64>,
    median_cycle_days: Option<f64>,
    breached_steps_total: usize,
    instances_with_breach: usize,
    open_overdue_now: usize,
}

#[derive(Serialize)]
struct RoleStat {
    role: Option<String>,
    decided_count: usize,
    avg_hours: f64,
    median_hours: f64,
    max_hours: i64,
    breach_count: usize,
    breach_rate: f64,
}

#[derive(Serialize)]
struct StepStat {
    route_id: String,
    route_name: String,
    ordinal: i32,
    approver_role: Option<String>,
    decided_count: usize,
    avg_hours: f64,
    median_hours: f64,
    breach_count: usize,
    breach_rate: f64,
    sla_hours: Option<i32>,
}

#[derive(Serialize)]
struct Bottleneck {
    kind: &'static str,
    label: String,
    r#ref: String,
    avg_hours: f64,
    median_hours: f64,
    breach_rate: f64,
    sample_size: usize,
}

#[derive(Serialize)]
struct Analytics<'a> {
    project_id: &'a str,
    generated_at: String,
    range_days: i64,
    started_after: String,
    started_before: Option<()>,
    sample_size: usize,
    truncated: bool,
    kpis: Kpis,
    by_role: Vec<RoleStat>,
    by_step: Vec<StepStat>,
    bottlenecks: Vec<Bottleneck>,
}

/// `round(value, places)`.
fn rounded(value: f64, places: usize) -> Result<f64, Stop> {
    format!("{value:.places$}").parse().map_err(|_| Stop::Forward("a number that does not round"))
}

#[allow(clippy::cast_precision_loss)]
fn share(part: usize, of: usize) -> Result<f64, Stop> {
    rounded(part as f64 / of as f64, 3)
}

/// `statistics.mean` of numbers of days with one decimal, zero or at least 0.1. Python adds the
/// fractions exactly and rounds once.
#[allow(clippy::cast_precision_loss, clippy::cast_possible_truncation)]
fn mean(values: &[f64]) -> f64 {
    const UNIT: i32 = 60;
    const MORE: i32 = 26;
    let sum: i128 = values.iter().map(|value| (value * 2f64.powi(UNIT)) as i128).sum();
    let (count, sum) = (values.len() as i128, sum << MORE);
    // What is left over only decides between two neighbours.
    let quotient = (sum / count) | i128::from(sum % count != 0);
    quotient as f64 / 2f64.powi(UNIT + MORE)
}

fn median(values: &[f64]) -> f64 {
    let mut sorted = values.to_vec();
    sorted.sort_by(f64::total_cmp);
    let middle = sorted.len() / 2;
    if sorted.len() % 2 == 1 { sorted[middle] } else { f64::midpoint(sorted[middle - 1], sorted[middle]) }
}

/// The decided steps of one role, or of one step of a route.
#[derive(Default)]
struct Held {
    hours: Vec<i64>,
    breaches: usize,
}

struct Figures {
    count: usize,
    average: f64,
    median: f64,
    rate: f64,
}

impl Held {
    fn add(&mut self, hours: i64, overdue: bool) {
        self.hours.push(hours);
        self.breaches += usize::from(overdue);
    }

    #[allow(clippy::cast_precision_loss)]
    fn figures(&self) -> Result<Figures, Stop> {
        let count = self.hours.len();
        let hours: Vec<f64> = self.hours.iter().map(|hours| *hours as f64).collect();
        Ok(Figures {
            count,
            average: rounded(self.hours.iter().sum::<i64>() as f64 / count as f64, 1)?,
            median: rounded(median(&hours), 1)?,
            rate: share(self.breaches, count)?,
        })
    }
}

type Decided = HashMap<(String, i32), i64>;

/// A step of a route by name and position, its role, its limit in hours and how long it was held.
type Taken = ((String, i32), Option<String>, Option<i32>, Held);

struct Measured {
    roles: Vec<(Option<String>, Held)>,
    steps: Vec<Taken>,
    cycles: Vec<f64>,
    approved: usize,
    breaches: usize,
    with_breach: usize,
    overdue_now: usize,
}

fn measure(approvals: &[Approval], steps: &[Step], decided: &Decided, now: i64) -> Result<Measured, Stop> {
    let mut of_route: HashMap<&str, Vec<&Step>> = HashMap::new();
    // Two steps of one ordinal share the role and the limit of the later one.
    let mut latest: HashMap<(&str, i32), &Step> = HashMap::new();
    for step in steps {
        of_route.entry(&step.route_id).or_default().push(step);
        latest.insert((step.route_id.as_str(), step.ordinal), step);
    }
    let mut seen_roles: HashMap<Option<&str>, usize> = HashMap::new();
    let mut seen_steps: HashMap<(&str, i32), usize> = HashMap::new();
    let mut found = Measured {
        roles: vec![],
        steps: vec![],
        cycles: vec![],
        approved: 0,
        breaches: 0,
        with_breach: 0,
        overdue_now: 0,
    };
    for approval in approvals {
        let mut start = approval.started_us;
        let mut breaches = 0;
        for step in of_route.get(approval.route_id.as_str()).into_iter().flatten() {
            let step = latest[&(step.route_id.as_str(), step.ordinal)];
            let at = decided.get(&(approval.id.clone(), step.ordinal)).copied();
            let held = hours(start, at.unwrap_or(now));
            let overdue = step.sla_hours.is_some_and(|limit| held > i64::from(limit));
            if let Some(at) = at {
                start = at;
                let role = *seen_roles.entry(step.approver_role.as_deref()).or_insert_with(|| {
                    found.roles.push((step.approver_role.clone(), Held::default()));
                    found.roles.len() - 1
                });
                found.roles[role].1.add(held, overdue);
                let key = (step.route_id.as_str(), step.ordinal);
                let place = *seen_steps.entry(key).or_insert_with(|| {
                    let key = (step.route_id.clone(), step.ordinal);
                    found.steps.push((key, step.approver_role.clone(), step.sla_hours, Held::default()));
                    found.steps.len() - 1
                });
                found.steps[place].3.add(held, overdue);
                breaches += usize::from(overdue);
            } else if overdue && step.ordinal == approval.current_step_ordinal && approval.status == "pending" {
                found.overdue_now += 1;
                breaches += 1;
            }
        }
        found.breaches += breaches;
        found.with_breach += usize::from(breaches > 0);
        if matches!(approval.status.as_str(), "approved" | "rejected") {
            found.cycles.push(days(hours(approval.started_us, approval.completed_us.unwrap_or(now)))?);
            found.approved += usize::from(approval.status == "approved");
        }
    }
    Ok(found)
}

fn by_role(mut roles: Vec<(Option<String>, Held)>) -> Result<Vec<RoleStat>, Stop> {
    // The steps of a named person come last.
    roles.sort_by(|(a, _), (b, _)| (a.is_none(), a).cmp(&(b.is_none(), b)));
    let stat = |(role, held): (Option<String>, Held)| {
        let figures = held.figures()?;
        Ok(RoleStat {
            role,
            decided_count: figures.count,
            avg_hours: figures.average,
            median_hours: figures.median,
            max_hours: held.hours.iter().copied().max().unwrap_or(0),
            breach_count: held.breaches,
            breach_rate: figures.rate,
        })
    };
    roles.into_iter().map(stat).collect()
}

fn ranked(roles: &[RoleStat], steps: &[StepStat]) -> Vec<Bottleneck> {
    let of_role = |stat: &RoleStat| Bottleneck {
        kind: "role",
        label: stat.role.clone().unwrap_or_else(|| "Specific user".to_owned()),
        r#ref: stat.role.clone().unwrap_or_default(),
        avg_hours: stat.avg_hours,
        median_hours: stat.median_hours,
        breach_rate: stat.breach_rate,
        sample_size: stat.decided_count,
    };
    let of_step = |stat: &StepStat| Bottleneck {
        kind: "step",
        label: format!("{} · Step {}", stat.route_name, stat.ordinal),
        r#ref: format!("{}:{}", stat.route_id, stat.ordinal),
        avg_hours: stat.avg_hours,
        median_hours: stat.median_hours,
        breach_rate: stat.breach_rate,
        sample_size: stat.decided_count,
    };
    let mut all: Vec<Bottleneck> = roles.iter().map(of_role).chain(steps.iter().map(of_step)).collect();
    let falling = |a: f64, b: f64| b.partial_cmp(&a).unwrap_or(Ordering::Equal);
    all.sort_by(|a, b| falling(a.median_hours, b.median_hours).then(falling(a.breach_rate, b.breach_rate)));
    all.truncate(RANKED);
    all
}

pub(crate) async fn read(ctx: Ctx, _: Principal) -> Outcome {
    let kind = ask::one_of(&ctx, "target_kind", &TARGET_KINDS)?;
    let range = ask::whole(&ctx, "days", 1, 730)?.unwrap_or(180);
    if ctx.query("started_after").is_some() || ctx.query("started_before").is_some() {
        return Err(Stop::Forward("a period of its own"));
    }
    let project = ctx.project()?;
    let sql = concat!(
        "SELECT (extract(epoch FROM t.at) * 1000000)::bigint AS now_us, ",
        moment!("t.at"),
        " AS generated_at, ",
        moment!("t.since"),
        " AS started_after FROM (SELECT now() AS at, now() - make_interval(hours => 24 * $1::int) AS since) t"
    );
    let window: Window = sqlx::query_as(sql).bind(range).fetch_one(&ctx.pool).await.map_err(failed)?;
    let routes: Vec<(String, String)> = sqlx::query_as(
        "SELECT id, name FROM oe_approval_routes_route WHERE project_id = $1 AND ($2::text IS NULL OR target_kind = $2)",
    )
    .bind(project)
    .bind(kind)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let ids: Vec<&str> = routes.iter().map(|(id, _)| id.as_str()).collect();
    let statuses: Vec<(String, i64)> = sqlx::query_as(
        "SELECT status, count(*) FROM oe_approval_routes_instance WHERE route_id = ANY($1) \
            AND started_at >= now() - make_interval(hours => 24 * $2::int) GROUP BY status",
    )
    .bind(&ids)
    .bind(range)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let statuses: HashMap<String, i64> = statuses.into_iter().collect();
    let total: i64 = statuses.values().sum();
    if total > 500 {
        room::big().await?;
    }
    let mut approvals: Vec<Approval> = sqlx::query_as(
        "SELECT id, route_id, status, current_step_ordinal, (extract(epoch FROM started_at) * 1000000)::bigint \
            AS started_us, (extract(epoch FROM completed_at) * 1000000)::bigint AS completed_us \
           FROM oe_approval_routes_instance WHERE route_id = ANY($1) \
            AND started_at >= now() - make_interval(hours => 24 * $2::int) ORDER BY started_at DESC LIMIT 5001",
    )
    .bind(&ids)
    .bind(range)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let truncated = approvals.len() > MOST;
    approvals.truncate(MOST);
    let steps: Vec<Step> = sqlx::query_as(
        "SELECT route_id, ordinal, approver_role, sla_hours FROM oe_approval_routes_step \
          WHERE route_id = ANY($1) ORDER BY route_id, ordinal",
    )
    .bind(&ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    // A step is decided at the last decision on any step of its ordinal.
    let decided: Vec<(String, i32, i64)> = sqlx::query_as(
        "SELECT t.instance_id, s.ordinal, (extract(epoch FROM max(t.decided_at)) * 1000000)::bigint \
           FROM oe_approval_routes_step_state t JOIN oe_approval_routes_instance i ON i.id = t.instance_id \
           JOIN oe_approval_routes_step s ON s.id = t.step_id AND s.route_id = i.route_id \
          WHERE t.instance_id = ANY($1) AND t.decided_at IS NOT NULL GROUP BY t.instance_id, s.ordinal",
    )
    .bind(approvals.iter().map(|approval| approval.id.as_str()).collect::<Vec<_>>())
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;

    let decided: Decided = decided.into_iter().map(|(id, ordinal, at)| ((id, ordinal), at)).collect();
    let found = measure(&approvals, &steps, &decided, window.now_us)?;
    let names: HashMap<&str, &str> = routes.iter().map(|(id, name)| (id.as_str(), name.as_str())).collect();
    let by_role = by_role(found.roles)?;
    let mut by_step = Vec::with_capacity(found.steps.len());
    for ((route_id, ordinal), approver_role, sla_hours, held) in found.steps {
        let figures = held.figures()?;
        by_step.push(StepStat {
            route_name: names.get(route_id.as_str()).map(|name| (*name).to_owned()).unwrap_or_default(),
            route_id,
            ordinal,
            approver_role,
            decided_count: figures.count,
            avg_hours: figures.average,
            median_hours: figures.median,
            breach_count: held.breaches,
            breach_rate: figures.rate,
            sla_hours,
        });
    }
    by_step.sort_by(|a, b| (&a.route_name, a.ordinal).cmp(&(&b.route_name, b.ordinal)));
    let cycles = Some(found.cycles).filter(|cycles| !cycles.is_empty());
    let of = |status: &str| statuses.get(status).copied().unwrap_or(0);
    Reply::json(&Analytics {
        project_id: project,
        generated_at: window.generated_at,
        range_days: range,
        started_after: window.started_after,
        started_before: None,
        sample_size: approvals.len(),
        truncated,
        kpis: Kpis {
            total_instances: total,
            pending: of("pending"),
            approved: of("approved"),
            rejected: of("rejected"),
            cancelled: of("cancelled"),
            approval_rate: cycles.as_ref().map(|cycles| share(found.approved, cycles.len())).transpose()?,
            avg_cycle_days: cycles.as_ref().map(|cycles| rounded(mean(cycles), 1)).transpose()?,
            median_cycle_days: cycles.as_ref().map(|cycles| rounded(median(cycles), 1)).transpose()?,
            breached_steps_total: found.breaches,
            instances_with_breach: found.with_breach,
            open_overdue_now: found.overdue_now,
        },
        bottlenecks: ranked(&by_role, &by_step),
        by_role,
        by_step,
    })
}

#[cfg(test)]
#[allow(clippy::float_cmp)]
mod tests {
    use super::*;

    #[test]
    fn averages_like_python() {
        // Adding the floats one after the other gives 180.54999999999998 here.
        assert_eq!(mean(&[23.5, 252.7, 50.6, 331.0, 57.2, 368.3]), 180.55);
        assert_eq!(mean(&[0.0, 0.0]), 0.0);
        assert_eq!(mean(&[1.0, 2.0, 2.0]), 5.0 / 3.0);
        assert_eq!(median(&[3.0, 1.0, 2.0, 10.0]), 2.5);
        assert_eq!(median(&[3.0, 1.0, 2.0]), 2.0);
    }
}
