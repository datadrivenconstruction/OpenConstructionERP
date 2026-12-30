//! How far a project is ready to start, worked out from its items as of one day.

use std::collections::BTreeSet;

use oe_core::{Stop, num::Num, stored::Id};
use serde::Serialize;
use serde_json::{Map, Value};
use time::Date;

use crate::{CATEGORIES, STATUSES};

/// One item, with what the report asks of it.
#[derive(sqlx::FromRow)]
pub struct Item {
    pub id: Id,
    pub category: String,
    pub status: String,
    pub title: String,
    pub is_gate: bool,
    pub due_date: Option<Date>,
}

impl Item {
    fn satisfied(&self) -> bool {
        matches!(self.status.as_str(), "ready" | "not_applicable")
    }

    /// A gate that keeps the works from starting.
    fn blocking(&self) -> bool {
        self.is_gate && !self.satisfied()
    }

    fn blocked(&self) -> bool {
        self.status == "blocked"
    }

    fn overdue(&self, as_of: Date) -> bool {
        !self.satisfied() && self.due_date.is_some_and(|due| due < as_of)
    }
}

/// An item as the report names it.
#[derive(Serialize)]
pub struct Named {
    item_id: String,
    title: String,
    category: String,
    status: String,
    is_gate: bool,
    due_date: Option<String>,
}

impl From<&Item> for Named {
    fn from(item: &Item) -> Self {
        Self {
            item_id: item.id.0.clone(),
            title: item.title.clone(),
            category: item.category.clone(),
            status: item.status.clone(),
            is_gate: item.is_gate,
            due_date: item.due_date.map(|day| day.to_string()),
        }
    }
}

#[derive(Clone, Serialize)]
pub struct Rollup {
    category: String,
    total: usize,
    applicable: usize,
    ready: usize,
    counts: Map<String, Value>,
    readiness_percent: Option<f64>,
    gate_total: usize,
    gate_ready: bool,
    blocked: usize,
    overdue: usize,
}

fn rollup(items: &[&Item], category: &str, as_of: Date) -> Result<Rollup, Stop> {
    let count = |wanted: &dyn Fn(&Item) -> bool| items.iter().filter(|item| wanted(item)).count();
    let ready = count(&|item| item.status == "ready");
    let applicable = count(&|item| item.status != "not_applicable");
    let mut counts: Map<String, Value> = STATUSES.iter().map(|name| ((*name).to_owned(), 0.into())).collect();
    for item in items {
        let seen = counts.entry(item.status.clone()).or_insert(0.into());
        *seen = (seen.as_u64().unwrap_or_default() + 1).into();
    }
    let percent = if applicable == 0 {
        None
    } else {
        let share = Num::new(ready as u128, 0).over(Num::new(applicable as u128, 0))?;
        Some(share.times(Num::HUNDRED)?.round(2)?.float()?)
    };
    Ok(Rollup {
        category: category.to_owned(),
        total: items.len(),
        applicable,
        ready,
        counts,
        readiness_percent: percent,
        gate_total: count(&|item| item.is_gate),
        gate_ready: count(&Item::blocking) == 0,
        blocked: count(&Item::blocked),
        overdue: count(&|item| item.overdue(as_of)),
    })
}

#[derive(Serialize)]
pub struct Report {
    project_id: String,
    as_of: String,
    target_start_date: Option<String>,
    days_to_target: Option<i64>,
    gate_ready: bool,
    on_track: bool,
    total_items: usize,
    applicable_items: usize,
    ready_items: usize,
    readiness_percent: Option<f64>,
    overall: Rollup,
    categories: Vec<Rollup>,
    blocked_items: Vec<Named>,
    overdue_items: Vec<Named>,
}

fn days_to(target: Option<Date>, as_of: Date) -> Option<i64> {
    target.map(|target| (target - as_of).whole_days())
}

pub fn report(project: &str, items: &[Item], target: Option<Date>, as_of: Date) -> Result<Report, Stop> {
    let all: Vec<&Item> = items.iter().collect();
    let overall = rollup(&all, "overall", as_of)?;
    let present: BTreeSet<&str> = items.iter().map(|item| item.category.as_str()).collect();
    let known = CATEGORIES.iter().copied().filter(|name| present.contains(name));
    let other = present.iter().copied().filter(|name| !CATEGORIES.contains(name));
    let categories = known
        .chain(other)
        .map(|name| rollup(&all.iter().copied().filter(|item| item.category == name).collect::<Vec<_>>(), name, as_of))
        .collect::<Result<_, _>>()?;
    let days = days_to(target, as_of);
    Ok(Report {
        project_id: project.to_owned(),
        as_of: as_of.to_string(),
        target_start_date: target.map(|day| day.to_string()),
        days_to_target: days,
        gate_ready: overall.gate_ready,
        on_track: overall.gate_ready || days.is_some_and(|days| days > 0),
        total_items: overall.total,
        applicable_items: overall.applicable,
        ready_items: overall.ready,
        readiness_percent: overall.readiness_percent,
        overall,
        categories,
        blocked_items: items.iter().filter(|item| item.blocked()).map(Named::from).collect(),
        overdue_items: items.iter().filter(|item| item.overdue(as_of)).map(Named::from).collect(),
    })
}

#[derive(Serialize)]
pub struct Gates {
    project_id: String,
    as_of: String,
    target_start_date: Option<String>,
    days_to_target: Option<i64>,
    gate_ready: bool,
    on_track: bool,
    gate_total: usize,
    gate_ready_count: usize,
    gate_blocking: Vec<Named>,
}

pub fn gates(project: &str, items: &[Item], target: Option<Date>, as_of: Date) -> Gates {
    let total = items.iter().filter(|item| item.is_gate).count();
    let blocking: Vec<Named> = items.iter().filter(|item| item.blocking()).map(Named::from).collect();
    let days = days_to(target, as_of);
    Gates {
        project_id: project.to_owned(),
        as_of: as_of.to_string(),
        target_start_date: target.map(|day| day.to_string()),
        days_to_target: days,
        gate_ready: blocking.is_empty(),
        on_track: blocking.is_empty() || days.is_some_and(|days| days > 0),
        gate_total: total,
        gate_ready_count: total - blocking.len(),
        gate_blocking: blocking,
    }
}
