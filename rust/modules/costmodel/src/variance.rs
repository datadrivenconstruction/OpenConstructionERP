//! Budget against the live total of the bills that make up a project's estimate: `get_variance` in Python
//! and `select_governing_bills` of `boq/project_bills.py`.
//!
//! The sums are floats added in the order Python adds them (bills newest first, their rows by sort order,
//! `quantity * rate` before it is added), so both arrive at the same bits.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    num::{Num, Plain},
    stored::{Stored, failed},
    text::{guid, is_id, py_strip},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::{amount, cents};

const BILLS: &str = "SELECT id, status, estimate_type, parent_estimate_id AS parent, branch_of_id AS branch, \
     variation_request_id AS variation, COALESCE(approved_at, '') AS approved, \
     COALESCE(to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS.US'), '') AS created, \
     COALESCE(metadata::text, 'null') AS metadata FROM oe_boq_boq WHERE project_id = $1";

const POSITIONS: &str = "SELECT p.unit, p.quantity, p.unit_rate, p.total, \
     COALESCE(p.metadata::text, 'null') AS metadata FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id \
     WHERE b.id = ANY($1) ORDER BY b.updated_at DESC, b.id, p.sort_order";

#[derive(FromRow)]
struct Bill {
    id: String,
    status: String,
    estimate_type: Option<String>,
    parent: Option<String>,
    branch: Option<String>,
    variation: Option<String>,
    approved: String,
    created: String,
    metadata: Stored<Value>,
}

impl Bill {
    fn revision(&self, key: &str) -> Option<&Value> {
        self.metadata.0.get("revision")?.as_object()?.get(key)
    }

    /// An estimate branch or a what-if scenario.
    fn alternative(&self) -> bool {
        self.branch.is_some() || self.metadata.0.get("scenario").is_some_and(Value::is_object)
    }

    fn issued(&self) -> (&str, i64) {
        let number = self.revision("number").and_then(Value::as_u64).and_then(|number| i64::try_from(number).ok());
        (&self.created, number.unwrap_or(-1))
    }

    /// The first bill named on a revision whose parent is gone.
    fn stored_root(&self) -> Result<Option<String>, Stop> {
        let Some(Value::String(root)) = self.revision("root_id") else { return Ok(None) };
        let root = guid(root.clone())?;
        Ok(Some(root).filter(|root| is_id(root)))
    }
}

/// The first bill of the revision chain; `None` when the chain starts from an alternative.
fn lineage<'a>(bill: &'a Bill, by_id: &HashMap<&str, &'a Bill>) -> Result<Option<String>, Stop> {
    let mut node = bill;
    let mut seen: HashSet<&'a str> = HashSet::new();
    while !seen.contains(node.id.as_str()) {
        if node.alternative() {
            return Ok(None);
        }
        seen.insert(&node.id);
        let Some(parent) = node.parent.as_deref().and_then(|id| by_id.get(id).copied()) else {
            return Ok(Some(node.stored_root()?.unwrap_or_else(|| node.id.clone())));
        };
        node = parent;
    }
    Ok(seen.into_iter().min().map(str::to_owned))
}

/// As `max` of Python: the first of equals.
fn latest<'a, K: Ord>(bills: impl Iterator<Item = &'a Bill>, key: impl Fn(&'a Bill) -> K) -> Option<&'a Bill> {
    bills.reduce(|best, next| if key(next) > key(best) { next } else { best })
}

fn governing(bills: &[Bill]) -> Result<Vec<&str>, Stop> {
    let by_id: HashMap<&str, &Bill> = bills.iter().map(|bill| (bill.id.as_str(), bill)).collect();
    let mut chains: Vec<(String, Vec<&Bill>)> = Vec::new();
    for bill in bills.iter().filter(|bill| bill.status != "archived" && bill.variation.is_none()) {
        let Some(root) = lineage(bill, &by_id)? else { continue };
        match chains.iter_mut().find(|chain| chain.0 == root) {
            Some(chain) => chain.1.push(bill),
            None => chains.push((root, vec![bill])),
        }
    }
    let approved = |bill: &&Bill| bill.status == "final";
    let current: Vec<&Bill> = chains
        .iter()
        .filter_map(|(_, members)| {
            let signed = members.iter().copied().filter(approved);
            latest(signed, |bill| (bill.approved.as_str(), bill.issued()))
                .or_else(|| latest(members.iter().copied(), Bill::issued))
        })
        .collect();
    let (budgets, scopes): (Vec<&Bill>, Vec<&Bill>) =
        current.iter().copied().partition(|bill| bill.estimate_type.as_deref() == Some("budget"));
    let chosen = if budgets.is_empty() || scopes.is_empty() {
        current
    } else if budgets.iter().any(approved) && !scopes.iter().any(approved) {
        budgets.into_iter().filter(approved).collect()
    } else {
        scopes
    };
    Ok(chosen.into_iter().map(|bill| bill.id.as_str()).collect())
}

#[derive(FromRow)]
struct Position {
    unit: String,
    quantity: String,
    unit_rate: String,
    total: String,
    metadata: Stored<Value>,
}

impl Position {
    /// `is_priced_leaf`: no section header and no provisional item without a total.
    fn priced_leaf(&self) -> Result<bool, Stop> {
        let nothing = |text: &str| Ok::<_, Stop>(Num::read(text)?.is_none_or(Num::is_zero));
        let unit = py_strip(&self.unit).to_lowercase();
        let section = (unit.is_empty() || unit == "section") && nothing(&self.quantity)? && nothing(&self.unit_rate)?;
        let provisional = self.metadata.0.get("gaeb_provis").and_then(Value::as_str);
        Ok(!section && !provisional.is_some_and(|kind| py_strip(kind).eq_ignore_ascii_case("WithoutTotal")))
    }
}

#[derive(Serialize)]
struct Variance {
    budget: String,
    current: f64,
    variance_abs: String,
    variance_pct: f64,
    red_line: f64,
    currency: String,
}

/// `str(Decimal(str(value)))` of a rounded float.
fn written(value: f64) -> Result<String, Stop> {
    Ok(Plain(Num::of_float(value)?).to_string())
}

pub async fn read(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let currency: Option<Option<String>> = sqlx::query_scalar("SELECT currency FROM oe_projects_project WHERE id = $1")
        .bind(project)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let currency = currency.flatten().unwrap_or_default();
    let bills: Vec<Bill> = sqlx::query_as(BILLS).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let chosen = governing(&bills)?;
    if chosen.is_empty() {
        return Reply::json(&Variance {
            budget: "0".to_owned(),
            current: 0.0,
            variance_abs: "0".to_owned(),
            variance_pct: 0.0,
            red_line: 5.0,
            currency,
        });
    }
    let positions: Vec<Position> = sqlx::query_as(POSITIONS).bind(chosen).fetch_all(&ctx.pool).await.map_err(failed)?;
    let (mut budget, mut current) = (0.0_f64, 0.0_f64);
    for position in &positions {
        if !position.priced_leaf()? {
            continue;
        }
        budget += amount(&position.quantity)? * amount(&position.unit_rate)?;
        current += amount(&position.total)?;
    }
    let difference = current - budget;
    Reply::json(&Variance {
        budget: written(cents(budget)?)?,
        current: cents(current)?,
        variance_abs: written(cents(difference)?)?,
        variance_pct: if budget > 0.0 { cents(difference / budget * 100.0)? } else { 0.0 },
        red_line: 5.0,
        currency,
    })
}
