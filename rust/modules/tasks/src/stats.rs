//! The counts of a project's tasks.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop,
    json::{list, one_decimal, truthy},
};
use serde::Serialize;
use serde_json::{Map, Value};

use crate::today;

pub(crate) fn add(module: Module) -> Module {
    let of_project = Access::Project { permission: None, rule: Rule::Shared };
    module.get("stats", "/api/v1/tasks/stats/", of_project, State::On, stats)
}

/// Somebody else's private task is not counted.
macro_rules! tasks {
    ($what:literal, $rest:literal) => {
        concat!(
            "SELECT ",
            $what,
            " FROM oe_tasks_task WHERE project_id = $1 AND (NOT is_private OR created_by = $2)",
            $rest
        )
    };
}
/// A due date is text, and is compared as text.
const STATES: &str =
    tasks!("status, count(*), count(*) FILTER (WHERE status <> 'completed' AND due_date < $3)", " GROUP BY status");
const TYPES: &str = tasks!("task_type, count(*)", " GROUP BY task_type");
const PRIORITIES: &str = tasks!("priority, count(*)", " GROUP BY priority");
const CHECKLISTS: &str =
    tasks!("checklist::text", " AND status <> 'completed' AND checklist::text NOT IN ('null', '[]')");

#[derive(Serialize)]
struct Stats {
    total: i64,
    by_status: Map<String, Value>,
    by_type: Map<String, Value>,
    by_priority: Map<String, Value>,
    overdue_count: i64,
    completed_count: i64,
    avg_checklist_progress: Option<f64>,
}

fn count(items: usize) -> f64 {
    f64::from(u32::try_from(items).unwrap_or(u32::MAX))
}

/// The finished share of a checklist in percent, unrounded.
fn share(checklist: &[Value]) -> Option<f64> {
    let done = checklist.iter().filter(|item| item.get("completed").is_some_and(truthy)).count();
    (!checklist.is_empty()).then(|| count(done) / count(checklist.len()) * 100.0)
}

/// `round(sum(shares) / len(shares), 1)`. Python's `sum` carries the lost digits of a float along.
fn mean(shares: &[f64]) -> Option<f64> {
    let (mut sum, mut lost) = (0.0_f64, 0.0_f64);
    for &share in shares {
        let next = sum + share;
        lost += if sum.abs() >= share.abs() { (sum - next) + share } else { (share - next) + sum };
        sum = next;
    }
    (!shares.is_empty()).then(|| one_decimal((sum + lost) / count(shares.len())))
}

/// The groups in the order of the database, as in Python.
fn named(groups: Vec<(String, i64)>) -> Map<String, Value> {
    groups.into_iter().map(|(name, tasks)| (name, tasks.into())).collect()
}

async fn stats(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let states: Vec<(String, i64, i64)> =
        sqlx::query_as(STATES).bind(project).bind(&user.id).bind(today()).fetch_all(&ctx.pool).await?;
    let groups = |sql| sqlx::query_as::<_, (String, i64)>(sql).bind(project).bind(&user.id).fetch_all(&ctx.pool);
    let (by_type, by_priority) = (named(groups(TYPES).await?), named(groups(PRIORITIES).await?));
    let checklists: Vec<String> =
        sqlx::query_scalar(CHECKLISTS).bind(project).bind(&user.id).fetch_all(&ctx.pool).await?;
    let mut shares = Vec::with_capacity(checklists.len());
    for checklist in &checklists {
        shares.extend(share(&list(checklist)?));
    }
    Reply::json(&Stats {
        total: states.iter().map(|(_, tasks, _)| tasks).sum(),
        overdue_count: states.iter().map(|(_, _, overdue)| overdue).sum(),
        completed_count: states.iter().find(|(name, ..)| name == "completed").map_or(0, |(_, tasks, _)| *tasks),
        by_status: named(states.into_iter().map(|(name, tasks, _)| (name, tasks)).collect()),
        by_type,
        by_priority,
        avg_checklist_progress: mean(&shares),
    })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn the_mean_of_shares() {
        assert_eq!(share(&[]), None);
        assert_eq!(share(&[json!({"completed": 1}), json!("text"), json!({"completed": ""}), json!({})]), Some(25.0));
        assert_eq!(mean(&[]), None);
        assert_eq!(mean(&[50.0, 0.0, 33.0]), Some(27.7));
        assert_eq!(mean(&[0.1; 10]), Some(0.1));
    }
}
