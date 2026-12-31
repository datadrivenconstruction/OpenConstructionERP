//! The counts of a project's tasks.

use std::collections::BTreeMap;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop,
    json::{list, one_decimal, truthy},
};
use serde::Serialize;
use serde_json::Value;

use crate::today;

pub(crate) fn add(module: Module) -> Module {
    let of_project = Access::Project { permission: None, rule: Rule::Shared };
    module.get("stats", "/api/v1/tasks/stats/", of_project, State::On, stats)
}

#[derive(sqlx::FromRow)]
struct Group {
    status: String,
    task_type: String,
    priority: String,
    tasks: i64,
    overdue: i64,
}

/// Somebody else's private task is not counted. A due date is text, and is compared as text.
const GROUPS: &str = "\
    SELECT status, task_type, priority, count(*) AS tasks, \
           count(*) FILTER (WHERE status <> 'completed' AND due_date < $3) AS overdue \
      FROM oe_tasks_task WHERE project_id = $1 AND (NOT is_private OR created_by = $2) \
     GROUP BY status, task_type, priority";
const CHECKLISTS: &str = "\
    SELECT checklist::text FROM oe_tasks_task \
     WHERE project_id = $1 AND (NOT is_private OR created_by = $2) AND status <> 'completed' \
       AND checklist::text NOT IN ('null', '[]')";

#[derive(Serialize)]
struct Stats {
    total: i64,
    by_status: BTreeMap<String, i64>,
    by_type: BTreeMap<String, i64>,
    by_priority: BTreeMap<String, i64>,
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

async fn stats(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let groups: Vec<Group> =
        sqlx::query_as(GROUPS).bind(project).bind(&user.id).bind(today()).fetch_all(&ctx.pool).await?;
    let checklists: Vec<String> =
        sqlx::query_scalar(CHECKLISTS).bind(project).bind(&user.id).fetch_all(&ctx.pool).await?;
    let mut shares = Vec::with_capacity(checklists.len());
    for checklist in &checklists {
        shares.extend(share(&list(checklist)?));
    }
    let mut stats = Stats {
        total: 0,
        by_status: BTreeMap::new(),
        by_type: BTreeMap::new(),
        by_priority: BTreeMap::new(),
        overdue_count: 0,
        completed_count: 0,
        avg_checklist_progress: mean(&shares),
    };
    for Group { status, task_type, priority, tasks, overdue } in groups {
        stats.total += tasks;
        stats.overdue_count += overdue;
        if status == "completed" {
            stats.completed_count += tasks;
        }
        *stats.by_status.entry(status).or_default() += tasks;
        *stats.by_type.entry(task_type).or_default() += tasks;
        *stats.by_priority.entry(priority).or_default() += tasks;
    }
    Reply::json(&stats)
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
