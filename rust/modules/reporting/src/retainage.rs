//! What the purchase orders of a period hold back, per currency and never blended.

use std::collections::{BTreeMap, HashMap};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    stored::{Id, failed},
    text::{self, py_strip},
};
use rust_decimal::{Decimal, RoundingStrategy};
use serde::Serialize;
use serde_json::json;
use sqlx::FromRow;

const UNSURE: Stop = Stop::Forward("Python words or reads this");

#[derive(FromRow)]
struct Order {
    id: Id,
    po_number: String,
    vendor_contact_id: Option<String>,
    issue_date: String,
    status: String,
    amount_total: String,
    currency_code: String,
    retention_percent: String,
    released: String,
}

const ORDERS: &str = "SELECT o.id, o.po_number, o.vendor_contact_id, o.issue_date, o.status, o.amount_total, \
    o.currency_code, o.retention_percent::text AS retention_percent, o.retainage_released_amount AS released \
    FROM oe_procurement_po o WHERE o.project_id = $1 AND o.retention_percent > 0 AND o.issue_date IS NOT NULL \
    AND o.issue_date >= $2 AND o.issue_date <= $3 ORDER BY o.issue_date";

#[derive(FromRow)]
struct Vendor {
    id: Id,
    company_name: Option<String>,
    legal_name: Option<String>,
    first_name: Option<String>,
    last_name: Option<String>,
    primary_email: Option<String>,
}

/// The name of the register, else the primary email.
fn label(vendor: &Vendor) -> String {
    let part = |value: &Option<String>| py_strip(value.as_deref().unwrap_or("")).to_owned();
    let person =
        [part(&vendor.first_name), part(&vendor.last_name)].into_iter().filter(|p| !p.is_empty()).collect::<Vec<_>>();
    [part(&vendor.company_name), person.join(" "), part(&vendor.legal_name), part(&vendor.primary_email)]
        .into_iter()
        .find(|name| !name.is_empty())
        .unwrap_or_default()
}

/// A stored amount, when Python would read it and write it back the same way.
fn amount(text: &str) -> Result<Decimal, Stop> {
    let text = if text.is_empty() { "0" } else { text };
    let digits = text.strip_prefix('-').unwrap_or(text);
    let plain = digits.starts_with(|c: char| c.is_ascii_digit())
        && digits.len() <= 20
        && digits.bytes().all(|b| b.is_ascii_digit() || b == b'.')
        && !(digits.len() > 1 && digits.starts_with('0') && !digits.starts_with("0."));
    let value = Decimal::from_str_exact(text).ok().filter(|v| plain && !digits.ends_with('.') && v.scale() <= 6);
    // A negative zero keeps its sign in Python.
    value.filter(|v| !(v.is_zero() && text.starts_with('-'))).ok_or(UNSURE)
}

/// A sum that keeps the longer of the two fractions, as Python's does.
fn add(a: Decimal, b: Decimal) -> Result<Decimal, Stop> {
    let mut sum = a.checked_add(b).ok_or(UNSURE)?;
    sum.rescale(a.scale().max(b.scale()));
    Ok(sum)
}

/// Committed, withheld, released and held.
type Figures = [Decimal; 4];

fn add_all(into: &mut Figures, figures: &Figures) -> Result<(), Stop> {
    for (total, value) in into.iter_mut().zip(figures) {
        *total = add(*total, *value)?;
    }
    Ok(())
}

#[derive(Serialize)]
struct Line {
    po_id: String,
    po_number: String,
    vendor_name: String,
    issue_date: String,
    status: String,
    amount_total: String,
    currency: String,
    retention_percent: String,
    retainage_withheld: String,
    retainage_released_ytd: String,
    retainage_held: String,
}

#[derive(Serialize)]
struct Totals {
    total_committed: String,
    total_withheld: String,
    total_released: String,
    total_held: String,
}

fn totals(f: &Figures) -> Totals {
    let [committed, withheld, released, held] = f.map(|value| value.to_string());
    Totals { total_committed: committed, total_withheld: withheld, total_released: released, total_held: held }
}

pub async fn reconciliation(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let (start, end) = (ctx.query("period_start").ok_or(UNSURE)?, ctx.query("period_end").ok_or(UNSURE)?);
    if text::day(start).zip(text::day(end)).is_none_or(|(a, b)| a > b) {
        return Err(UNSURE);
    }
    let orders: Vec<Order> =
        sqlx::query_as(ORDERS).bind(project).bind(start).bind(end).fetch_all(&ctx.pool).await.map_err(failed)?;
    let wanted: Vec<String> =
        orders.iter().filter_map(|o| o.vendor_contact_id.clone()).filter(|id| !id.is_empty()).collect();
    if wanted.iter().any(|id| !text::is_id(id)) {
        return Err(UNSURE);
    }
    let vendors: Vec<Vendor> = sqlx::query_as(
        "SELECT c.id, c.company_name, c.legal_name, c.first_name, c.last_name, c.primary_email \
         FROM oe_contacts_contact c WHERE c.id = ANY($1)",
    )
    .bind(&wanted)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let names: HashMap<&str, String> = vendors.iter().map(|v| (v.id.0.as_str(), label(v))).collect();

    let mut by_currency: BTreeMap<String, Figures> = BTreeMap::new();
    let mut lines = Vec::with_capacity(orders.len());
    for order in orders {
        let committed = amount(&order.amount_total)?;
        let percent = amount(&order.retention_percent)?;
        let released = amount(&order.released)?;
        let mut withheld = committed
            .checked_mul(percent)
            .and_then(|product| product.checked_div(Decimal::ONE_HUNDRED))
            .ok_or(UNSURE)?
            .round_dp_with_strategy(4, RoundingStrategy::MidpointNearestEven);
        withheld.rescale(4);
        if withheld.is_zero() && withheld.is_sign_negative() {
            return Err(UNSURE);
        }
        let mut held = withheld.checked_sub(released).ok_or(UNSURE)?;
        if held < Decimal::ZERO {
            held = Decimal::ZERO;
        } else {
            held.rescale(withheld.scale().max(released.scale()));
        }
        add_all(by_currency.entry(order.currency_code.clone()).or_default(), &[committed, withheld, released, held])?;
        let vendor = order.vendor_contact_id.as_deref().and_then(|id| names.get(id));
        lines.push(Line {
            po_id: order.id.0,
            po_number: order.po_number,
            vendor_name: vendor.cloned().unwrap_or_default(),
            issue_date: order.issue_date,
            status: order.status,
            amount_total: committed.to_string(),
            currency: order.currency_code,
            retention_percent: order.retention_percent,
            retainage_withheld: withheld.to_string(),
            retainage_released_ytd: released.to_string(),
            retainage_held: held.to_string(),
        });
    }
    let mut all = Figures::default();
    for figures in by_currency.values() {
        add_all(&mut all, figures)?;
    }
    let currencies: Vec<&String> = by_currency.keys().collect();
    let name: Option<String> = sqlx::query_scalar("SELECT name FROM oe_projects_project WHERE id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let [committed, withheld, released, held] = all.map(|value| value.to_string());
    Reply::json(&json!({
        "report_type": "po_retainage_reconciliation",
        "project_id": project,
        "project_name": name.filter(|n| !n.is_empty()).unwrap_or_else(|| project.to_owned()),
        "period_start": start,
        "period_end": end,
        "currencies": currencies,
        "summary": {
            "total_committed": committed,
            "total_withheld": withheld,
            "total_released": released,
            "total_held": held,
            "currency": if currencies.len() == 1 { currencies[0].as_str() } else { "" },
            "mixed_currency": currencies.len() > 1,
        },
        "summary_by_currency": by_currency.iter().map(|(c, f)| (c, totals(f))).collect::<BTreeMap<_, _>>(),
        "po_rows": lines,
    }))
}
