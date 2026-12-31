//! The bill as a client sees it, the largest lines of a project and the lines that look wrong.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Ctx, Outcome, PageQuery, Principal, Reply, Stop, moment,
    stored::{Id, Record, Stored, failed},
    text::{is_id, py_strip},
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::{FromRow, PgPool};

use crate::access;

#[derive(FromRow)]
struct Shown {
    id: Id,
    parent_id: Option<Id>,
    ordinal: String,
    description: String,
    unit: String,
    quantity: String,
    unit_rate: String,
    total: String,
    metadata: Stored<Record>,
}

#[derive(Serialize)]
struct Row {
    id: Id,
    parent_id: Option<Id>,
    ordinal: String,
    description: String,
    unit: String,
    quantity: String,
    unit_rate: String,
    total: String,
    is_section: bool,
    metadata: Record,
}

#[derive(Serialize)]
struct ClientView<'a> {
    boq_id: &'a str,
    name: String,
    positions: Vec<Row>,
}

pub(crate) async fn client_view(ctx: Ctx, user: Principal) -> Outcome {
    let bill = access::bill(&ctx, &user).await?;
    let name: Option<String> = sqlx::query_scalar("SELECT name FROM oe_boq_boq WHERE id = $1")
        .bind(bill)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let rows: Vec<Shown> = sqlx::query_as(
        "SELECT id, parent_id, ordinal, description, unit, quantity, unit_rate, total, \
         COALESCE(metadata::text, '{}') AS metadata FROM oe_boq_position WHERE boq_id = $1 \
         ORDER BY sort_order, ordinal",
    )
    .bind(bill)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let positions = rows
        .into_iter()
        .map(|row| {
            let mut metadata = Map::new();
            for key in ["custom_fields", "alternate", "note"] {
                if let Some(value) = row.metadata.0.get(key) {
                    metadata.insert(key.to_owned(), value.clone());
                }
            }
            Row {
                is_section: row.unit.is_empty() || row.unit == "section",
                id: row.id,
                parent_id: row.parent_id.filter(|parent| !parent.0.is_empty()),
                ordinal: row.ordinal,
                description: row.description,
                unit: row.unit,
                quantity: row.quantity,
                unit_rate: row.unit_rate,
                total: row.total,
                metadata,
            }
        })
        .collect();
    Reply::json(&ClientView { boq_id: bill, name: name.unwrap_or_default(), positions })
}

#[derive(FromRow)]
struct Bill {
    id: String,
    project_id: String,
    status: Option<String>,
    approved_at: Option<String>,
    created_at: String,
    estimate_type: Option<String>,
    parent_estimate_id: Option<String>,
    branch_of_id: Option<String>,
    variation_request_id: Option<String>,
    metadata: Stored<Value>,
}

impl Bill {
    fn is_alternative(&self) -> bool {
        self.branch_of_id.is_some() || self.metadata.0.get("scenario").is_some_and(Value::is_object)
    }

    fn revision(&self, key: &str) -> Option<&Value> {
        self.metadata.0.get("revision")?.as_object()?.get(key)
    }

    fn issue_order(&self) -> (&str, i64) {
        (&self.created_at, self.revision("number").and_then(Value::as_i64).filter(|number| *number >= 0).unwrap_or(-1))
    }

    fn stored_root(&self) -> Result<Option<String>, Stop> {
        match self.revision("root_id") {
            None | Some(Value::Null) => Ok(None),
            Some(Value::String(root)) if is_id(root) => Ok(Some(root.to_ascii_lowercase())),
            Some(_) => Err(Stop::Forward("a root that Python may read another way")),
        }
    }
}

/// `_lineage_root`: the first bill of the chain this one belongs to, or nothing for an alternative.
fn root<'a>(bill: &'a Bill, by_id: &HashMap<&str, &'a Bill>) -> Result<Option<String>, Stop> {
    let mut node = bill;
    let mut seen: HashSet<&str> = HashSet::new();
    while !seen.contains(node.id.as_str()) {
        if node.is_alternative() {
            return Ok(None);
        }
        seen.insert(&node.id);
        match node.parent_estimate_id.as_deref().and_then(|parent| by_id.get(parent)) {
            Some(&parent) => node = parent,
            None => return Ok(Some(node.stored_root()?.unwrap_or_else(|| node.id.clone()))),
        }
    }
    Ok(seen.into_iter().min().map(str::to_owned))
}

/// The first of the greatest, as `max` keeps it.
fn newest<'a, K: Ord>(bills: &[&'a Bill], key: impl Fn(&'a Bill) -> K) -> Option<&'a Bill> {
    bills.iter().copied().reduce(|held, next| if key(next) > key(held) { next } else { held })
}

/// `select_governing_bills` of the bills of one project.
fn governing(bills: &[Bill]) -> Result<Vec<String>, Stop> {
    let by_id: HashMap<&str, &Bill> = bills.iter().map(|bill| (bill.id.as_str(), bill)).collect();
    let mut lineages: Vec<(String, Vec<&Bill>)> = Vec::new();
    for bill in bills {
        if bill.status.as_deref() == Some("archived") || bill.variation_request_id.is_some() {
            continue;
        }
        let Some(root) = root(bill, &by_id)? else { continue };
        match lineages.iter_mut().find(|(held, _)| *held == root) {
            Some((_, members)) => members.push(bill),
            None => lineages.push((root, vec![bill])),
        }
    }
    let is_final = |bill: &&Bill| bill.status.as_deref() == Some("final");
    let current: Vec<&Bill> = lineages
        .iter()
        .filter_map(|(_, members)| {
            let approved: Vec<&Bill> = members.iter().copied().filter(is_final).collect();
            if approved.is_empty() {
                newest(members, Bill::issue_order)
            } else {
                newest(&approved, |bill| (bill.approved_at.as_deref().unwrap_or(""), bill.issue_order()))
            }
        })
        .collect();
    let (budgets, scopes): (Vec<&Bill>, Vec<&Bill>) =
        current.iter().copied().partition(|bill| bill.estimate_type.as_deref() == Some("budget"));
    let chosen = if budgets.is_empty() || scopes.is_empty() {
        current
    } else if budgets.iter().any(is_final) && !scopes.iter().any(is_final) {
        budgets.into_iter().filter(is_final).collect()
    } else {
        scopes
    };
    Ok(chosen.into_iter().map(|bill| bill.id.clone()).collect())
}

#[derive(FromRow)]
struct Priced {
    id: String,
    boq_id: String,
    ordinal: Option<String>,
    description: Option<String>,
    unit: Option<String>,
    quantity: Option<String>,
    unit_rate: Option<String>,
    total: Option<String>,
    sort_order: i32,
    classification: Stored<Value>,
}

/// The bills whose totals add up to the estimate of a project.
pub(crate) async fn governing_bills(pool: &PgPool, project: &str) -> Result<Vec<String>, Stop> {
    let bills: Vec<Bill> = sqlx::query_as(concat!(
        "SELECT id, project_id, status, approved_at, ",
        moment!("created_at"),
        " AS created_at, estimate_type, parent_estimate_id, branch_of_id, variation_request_id, ",
        "COALESCE(metadata::text, '{}') AS metadata FROM oe_boq_boq WHERE project_id = $1 ",
        "ORDER BY oe_boq_boq.created_at, id"
    ))
    .bind(project)
    .fetch_all(pool)
    .await
    .map_err(failed)?;
    if bills.iter().any(|bill| bill.project_id != project) {
        return Err(Stop::Forward("bills of another project"));
    }
    governing(&bills)
}

/// The lines of the governing bills that are no sections, in bill order.
async fn priced(pool: &PgPool, project: &str) -> Result<Vec<Priced>, Stop> {
    sqlx::query_as(
        "SELECT id, boq_id, ordinal, description, unit, quantity, unit_rate, total, sort_order, \
         COALESCE(classification::text, '{}') AS classification FROM oe_boq_position \
         WHERE boq_id = ANY($1) AND unit NOT IN ('', 'section') ORDER BY sort_order, ordinal LIMIT 20000",
    )
    .bind(governing_bills(pool, project).await?)
    .fetch_all(pool)
    .await
    .map_err(failed)
}

/// `_str_to_float`: what is no finite number counts as nothing.
fn number(text: Option<&str>) -> Result<f64, Stop> {
    let Some(text) = text else { return Ok(0.0) };
    if !text.is_ascii() || text.contains('_') {
        return Err(Stop::Forward("a number only Python reads"));
    }
    Ok(py_strip(text).parse::<f64>().ok().filter(|number| number.is_finite()).unwrap_or(0.0))
}

/// `sum` of floats as CPython 3.12 adds them, with the lost parts kept.
fn total(values: impl Iterator<Item = f64>) -> f64 {
    let (mut sum, mut lost) = (0.0_f64, 0.0_f64);
    for value in values {
        let next = sum + value;
        lost += if sum.abs() >= value.abs() { (sum - next) + value } else { (value - next) + sum };
        sum = next;
    }
    if lost != 0.0 && lost.is_finite() { sum + lost } else { sum }
}

/// `round(value, places)`.
fn rounded(value: f64, places: usize) -> f64 {
    format!("{value:.places$}").parse().unwrap_or(value)
}

/// `format(Decimal(str(value)), "f")`, which keeps the ".0" of a whole float.
fn money(value: f64) -> String {
    let text = value.to_string();
    let whole = !text.contains('.') && value.abs() < 1e16;
    if whole { format!("{text}.0") } else { text }
}

#[derive(Serialize)]
struct LineItem {
    position_id: String,
    description: String,
    unit: String,
    quantity: f64,
    unit_rate: String,
    total_cost: String,
    share_of_total: f64,
}

pub(crate) async fn line_items(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    if ctx.query("group").is_some_and(|group| group != "cost") {
        return Err(Stop::Forward("a grouping Python refuses"));
    }
    let top = PageQuery::read(ctx.query("top_n"), None, 20, 200)?.limit;
    let rows = priced(&ctx.pool, project).await?;
    let totals = rows.iter().map(|row| number(row.total.as_deref())).collect::<Result<Vec<_>, _>>()?;
    let aggregate = total(totals.iter().copied());
    let mut lines: Vec<(f64, Priced)> = totals.into_iter().zip(rows).collect();
    lines.sort_by(|(a, left), (b, right)| {
        b.partial_cmp(a)
            .unwrap_or(std::cmp::Ordering::Equal)
            .then_with(|| left.ordinal.as_deref().unwrap_or("").cmp(right.ordinal.as_deref().unwrap_or("")))
    });
    let top = usize::try_from(top).unwrap_or(20);
    let items = lines
        .into_iter()
        .take(top)
        .map(|(cost, row)| -> Result<LineItem, Stop> {
            Ok(LineItem {
                quantity: number(row.quantity.as_deref())?,
                unit_rate: money(number(row.unit_rate.as_deref())?),
                total_cost: money(rounded(cost, 2)),
                share_of_total: rounded(if aggregate > 0.0 { cost / aggregate } else { 0.0 }, 6),
                position_id: row.id,
                description: row.description.unwrap_or_default(),
                unit: row.unit.unwrap_or_default(),
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&items)
}

#[derive(Serialize)]
struct Anomaly {
    position_id: String,
    ordinal: String,
    description: String,
    #[serde(rename = "type")]
    kind: &'static str,
    severity: &'static str,
    detail: String,
    value: Option<f64>,
    reference: Option<f64>,
}

fn anomaly(
    row: &Priced,
    kind: &'static str,
    severity: &'static str,
    detail: String,
    seen: Option<(f64, f64)>,
) -> Anomaly {
    Anomaly {
        position_id: row.id.clone(),
        ordinal: row.ordinal.clone().unwrap_or_default(),
        description: row.description.clone().unwrap_or_default(),
        kind,
        severity,
        detail,
        value: seen.map(|(value, _)| rounded(value, 2)),
        reference: seen.map(|(_, reference)| rounded(reference, 2)),
    }
}

/// The classification a line is compared within.
fn family(classification: &Value) -> Result<String, Stop> {
    for standard in ["din276", "masterformat", "nrm"] {
        match classification.get(standard) {
            None | Some(Value::Null | Value::Bool(false)) => {}
            Some(Value::String(code)) if code.is_empty() => {}
            Some(Value::String(code)) => return Ok(code.clone()),
            Some(Value::Number(code)) if code.is_i64() && code.as_i64() != Some(0) => return Ok(code.to_string()),
            Some(_) => return Err(Stop::Forward("a code Python writes its own way")),
        }
    }
    Ok("(unclassified)".to_owned())
}

/// Rows kept together by a key, in the order the keys first appear.
fn grouped<'a>(rows: impl Iterator<Item = (String, (&'a Priced, f64))>) -> Vec<Vec<(&'a Priced, f64)>> {
    let mut at: HashMap<String, usize> = HashMap::new();
    let mut groups: Vec<Vec<(&Priced, f64)>> = Vec::new();
    for (key, row) in rows {
        let index = *at.entry(key).or_insert_with(|| {
            groups.push(Vec::new());
            groups.len() - 1
        });
        groups[index].push(row);
    }
    groups
}

fn judged(rows: &[Priced]) -> Result<Vec<Anomaly>, Stop> {
    let mut found = Vec::new();
    let rates = rows.iter().map(|row| number(row.unit_rate.as_deref())).collect::<Result<Vec<_>, _>>()?;
    for (row, &rate) in rows.iter().zip(&rates) {
        let mut missing = Vec::new();
        if py_strip(row.unit.as_deref().unwrap_or("")).is_empty() {
            missing.push("unit");
        }
        if number(row.quantity.as_deref())? <= 0.0 {
            missing.push("quantity");
        }
        if rate <= 0.0 {
            missing.push("unit_rate");
        }
        if !missing.is_empty() {
            let severity = if rate <= 0.0 { "error" } else { "warning" };
            found.push(anomaly(row, "format", severity, format!("Missing or zero: {}", missing.join(", ")), None));
        }
    }

    let priced = rows.iter().zip(rates.iter().copied()).filter(|(_, rate)| *rate > 0.0);
    let keyed = priced.map(|(row, rate)| -> Result<_, Stop> { Ok((family(&row.classification.0)?, (row, rate))) });
    for items in grouped(keyed.collect::<Result<Vec<_>, Stop>>()?.into_iter()) {
        if items.len() < 4 {
            continue;
        }
        let count = items.len() as f64;
        let mean = total(items.iter().map(|(_, rate)| *rate)) / count;
        let spread = (total(items.iter().map(|(_, rate)| (rate - mean).powi(2))) / count).powf(0.5);
        if spread <= 0.0 {
            continue;
        }
        for (row, rate) in items {
            let z = (rate - mean) / spread;
            if z.abs() > 3.0 {
                let detail = format!("Unit rate {rate:.2} is {z:+.2}\u{3c3} from the group mean {mean:.2}");
                found.push(anomaly(row, "outlier", "warning", detail, Some((rate, mean))));
            }
        }
    }

    for mut bill in grouped(rows.iter().zip(rates.iter().copied()).map(|(row, rate)| (row.boq_id.clone(), (row, rate))))
    {
        bill.sort_by(|(left, _), (right, _)| {
            (left.sort_order, left.ordinal.as_deref().unwrap_or(""))
                .cmp(&(right.sort_order, right.ordinal.as_deref().unwrap_or("")))
        });
        for (at, &(row, rate)) in bill.iter().enumerate() {
            if rate <= 0.0 {
                continue;
            }
            let mut near: Vec<f64> = [at.checked_sub(2), at.checked_sub(1), Some(at + 1), Some(at + 2)]
                .into_iter()
                .flatten()
                .filter_map(|other| bill.get(other))
                .map(|&(_, rate)| rate)
                .filter(|rate| *rate > 0.0)
                .collect();
            if near.len() < 2 {
                continue;
            }
            near.sort_by(f64::total_cmp);
            let mid = near.len() / 2;
            let median = if near.len() % 2 == 1 { near[mid] } else { (near[mid - 1] + near[mid]) / 2.0 };
            if median > 0.0 && rate > 2.0 * median {
                let detail = format!("Unit rate {rate:.2} exceeds 2x the neighbour median {median:.2}");
                found.push(anomaly(row, "jump", "warning", detail, Some((rate, median))));
            }
        }
    }
    Ok(found)
}

pub(crate) async fn anomalies(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    Reply::json(&judged(&priced(&ctx.pool, project).await?)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn floats_as_python_writes_and_adds_them() {
        assert_eq!(money(10.0), "10.0");
        assert_eq!(money(2.5), "2.5");
        assert_eq!(money(0.000_015), "0.000015");
        assert_eq!(total([0.1; 10].into_iter()), 1.0);
        assert_eq!(rounded(2.675, 2), 2.67);
    }
}
