//! What the register says about the items and their permits as of one day.

use oe_core::{Stop, num::Num, num::Plain, stored::Id};
use serde::Serialize;
use serde_json::{Map, Value};
use time::Date;

use crate::{CHECK_CATEGORIES, ITEM_STATUSES};

#[derive(sqlx::FromRow)]
pub struct Item {
    pub id: Id,
    pub reference: String,
    pub title: String,
    pub tw_type: String,
    pub design_check_category: Option<String>,
    pub status: String,
    pub required_load_date: Option<Date>,
    pub required_strike_date: Option<Date>,
}

#[derive(sqlx::FromRow)]
pub struct Permit {
    pub item_id: String,
    pub permit_type: String,
    pub status: String,
    pub valid_from: Option<Date>,
    pub valid_to: Option<Date>,
    pub prereq_design_check_accepted: bool,
    pub prereq_inspection_passed: bool,
}

impl Permit {
    fn valid(&self, as_of: Date) -> bool {
        matches!(self.status.as_str(), "issued" | "active")
            && self.valid_from.is_none_or(|from| from <= as_of)
            && self.valid_to.is_none_or(|to| as_of <= to)
    }
}

/// An item with the permits that are in force on the day.
struct Held<'a> {
    item: &'a Item,
    in_force: Vec<&'a Permit>,
}

impl Held<'_> {
    fn has(&self, kind: &str) -> bool {
        self.in_force.iter().any(|permit| permit.permit_type == kind)
    }

    fn may_load(&self) -> bool {
        self.in_force.iter().any(|permit| {
            permit.permit_type == "permit_to_load"
                && permit.prereq_design_check_accepted
                && permit.prereq_inspection_passed
        })
    }

    fn breach(&self) -> bool {
        matches!(self.item.status.as_str(), "loaded" | "in_use") && !self.has("permit_to_load")
    }
}

fn held<'a>(items: &'a [Item], permits: &'a [Permit], as_of: Date) -> Vec<Held<'a>> {
    items
        .iter()
        .map(|item| Held {
            item,
            in_force: permits.iter().filter(|permit| permit.item_id == item.id.0 && permit.valid(as_of)).collect(),
        })
        .collect()
}

#[derive(Serialize)]
pub struct Gate {
    item_id: String,
    reference: String,
    cleared_to_load: bool,
    cleared_to_strike: bool,
}

#[derive(Serialize)]
pub struct Breach {
    item_id: String,
    reference: String,
    title: String,
    reason: String,
}

#[derive(Serialize)]
pub struct Named {
    item_id: String,
    reference: String,
    title: String,
    tw_type: String,
    status: String,
    required_load_date: Option<String>,
    required_strike_date: Option<String>,
}

impl From<&Item> for Named {
    fn from(item: &Item) -> Self {
        Self {
            item_id: item.id.0.clone(),
            reference: item.reference.clone(),
            title: item.title.clone(),
            tw_type: item.tw_type.clone(),
            status: item.status.clone(),
            required_load_date: item.required_load_date.map(|day| day.to_string()),
            required_strike_date: item.required_strike_date.map(|day| day.to_string()),
        }
    }
}

fn gates(held: &[Held]) -> Vec<Gate> {
    held.iter()
        .map(|held| Gate {
            item_id: held.item.id.0.clone(),
            reference: held.item.reference.clone(),
            cleared_to_load: held.may_load(),
            cleared_to_strike: held.has("permit_to_strike"),
        })
        .collect()
}

fn breaches(held: &[Held], as_of: Date) -> Vec<Breach> {
    held.iter()
        .filter(|held| held.breach())
        .map(|held| Breach {
            item_id: held.item.id.0.clone(),
            reference: held.item.reference.clone(),
            title: held.item.title.clone(),
            reason: format!(
                "Status '{}' means the temporary works are bearing load, but no valid permit to load is in \
                 force as of {as_of}.",
                held.item.status
            ),
        })
        .collect()
}

/// How often each name occurs, the known ones first and at zero when they do not.
fn tally<'a>(known: &[&str], seen: impl Iterator<Item = &'a str>) -> Map<String, Value> {
    let mut counts: Map<String, Value> = known.iter().map(|name| ((*name).to_owned(), 0.into())).collect();
    for name in seen {
        let count = counts.entry(name.to_owned()).or_insert(0.into());
        *count = (count.as_u64().unwrap_or_default() + 1).into();
    }
    counts
}

#[derive(Serialize)]
pub struct Register {
    project_id: String,
    as_of: String,
    total: usize,
    status_counts: Map<String, Value>,
    category_counts: Map<String, Value>,
    design_clearance_pct: Option<Plain>,
    is_compliant: bool,
    overdue_to_load: Vec<Named>,
    overdue_to_strike: Vec<Named>,
    compliance_breaches: Vec<Breach>,
    gate_statuses: Vec<Gate>,
}

pub fn register(project: &str, items: &[Item], permits: &[Permit], as_of: Date) -> Result<Register, Stop> {
    let held = held(items, permits, as_of);
    let cleared = items
        .iter()
        .filter(|item| {
            matches!(
                item.status.as_str(),
                "design_checked"
                    | "approved_to_load"
                    | "loaded"
                    | "in_use"
                    | "approved_to_strike"
                    | "struck"
                    | "removed"
            )
        })
        .count();
    let percent = if items.is_empty() {
        None
    } else {
        let share = Num::new(cleared as u128, 0).over(Num::new(items.len() as u128, 0))?;
        Some(Plain(share.times(Num::HUNDRED)?.round(2)?))
    };
    let past = |day: Option<Date>| day.is_some_and(|day| day < as_of);
    let waiting_to_load = |item: &&Item| {
        past(item.required_load_date)
            && !matches!(
                item.status.as_str(),
                "approved_to_load" | "loaded" | "in_use" | "approved_to_strike" | "struck" | "removed"
            )
    };
    let waiting_to_strike =
        |item: &&Item| past(item.required_strike_date) && !matches!(item.status.as_str(), "struck" | "removed");
    let mut categories: Vec<&str> = CHECK_CATEGORIES.to_vec();
    categories.push("unassigned");
    let breaches = breaches(&held, as_of);
    Ok(Register {
        project_id: project.to_owned(),
        as_of: as_of.to_string(),
        total: items.len(),
        status_counts: tally(ITEM_STATUSES, items.iter().map(|item| item.status.as_str())),
        category_counts: tally(
            &categories,
            items.iter().map(|item| item.design_check_category.as_deref().unwrap_or("unassigned")),
        ),
        design_clearance_pct: percent,
        is_compliant: breaches.is_empty(),
        overdue_to_load: items.iter().filter(waiting_to_load).map(Named::from).collect(),
        overdue_to_strike: items.iter().filter(waiting_to_strike).map(Named::from).collect(),
        compliance_breaches: breaches,
        gate_statuses: gates(&held),
    })
}

#[derive(Serialize)]
pub struct LoadStatus {
    project_id: String,
    as_of: String,
    total: usize,
    is_compliant: bool,
    gate_statuses: Vec<Gate>,
    compliance_breaches: Vec<Breach>,
}

pub fn load_status(project: &str, items: &[Item], permits: &[Permit], as_of: Date) -> LoadStatus {
    let held = held(items, permits, as_of);
    let breaches = breaches(&held, as_of);
    LoadStatus {
        project_id: project.to_owned(),
        as_of: as_of.to_string(),
        total: items.len(),
        is_compliant: breaches.is_empty(),
        gate_statuses: gates(&held),
        compliance_breaches: breaches,
    }
}
