//! Framework agreements of a company and what was called off from them.

use std::collections::{BTreeSet, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    num::{Num, Plain},
    stored::{Id, Stored, failed},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::{NAMED, all, answer};

const MANAGE: &str = "procurement_concept.frameworks.manage";

#[derive(Serialize, FromRow)]
pub(crate) struct Framework {
    id: Id,
    code: String,
    title: String,
    subcontractor_id: Option<Id>,
    vendor_id: Option<Id>,
    supplier_name: String,
    scope: String,
    package_kinds: Stored<Value>,
    lots: Stored<Value>,
    max_value: String,
    currency: String,
    start_date: String,
    end_date: String,
    call_off_mode: String,
    source_procedure_ref: String,
    pub(crate) state: String,
    #[serde(skip)]
    tenant_id: String,
}

const FRAMEWORKS: &str = "\
    SELECT id, code, title, subcontractor_id, vendor_id, supplier_name, scope, package_kinds::text AS package_kinds, \
           lots::text AS lots, max_value::text AS max_value, currency, start_date, end_date, call_off_mode, \
           source_procedure_ref, state, tenant_id \
      FROM oe_procurement_concept_framework WHERE tenant_id = $1 AND ($2::text IS NULL OR id = $2) ORDER BY code";

async fn of_company(ctx: &Ctx, tenant: &str, id: Option<&str>) -> Result<Vec<Framework>, Stop> {
    sqlx::query_as(FRAMEWORKS).bind(tenant).bind(id).fetch_all(&ctx.pool).await.map_err(failed)
}

/// Only the company that made an agreement finds it.
pub(crate) async fn own(ctx: &Ctx, user: &Principal) -> Result<Framework, Stop> {
    let found = of_company(ctx, &user.id, Some(ctx.id("framework_id")?)).await?.pop();
    found.ok_or_else(|| NAMED.not_found(ctx, "framework_not_found"))
}

/// `FRAMEWORK_FSM`.
pub(crate) fn next(state: &str) -> &'static [&'static str] {
    match state {
        "draft" | "exhausted" => &["active", "terminated"],
        "active" => &["expired", "exhausted", "terminated"],
        _ => &[],
    }
}

#[derive(Serialize)]
struct Out {
    #[serde(flatten)]
    row: Framework,
    can: Value,
}

fn out(row: Framework, user: &Principal, manages: bool) -> Out {
    let reason = if !manages {
        Some("permission_denied")
    } else if row.tenant_id != user.id {
        Some("not_framework_owner")
    } else {
        None
    };
    let transitions = if reason.is_none() { next(&row.state) } else { &[] };
    Out { row, can: json!({"edit": answer(reason), "transitions": transitions}) }
}

pub(crate) async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let manages = ctx.holds(&user, MANAGE)?;
    let rows = of_company(&ctx, &user.id, None).await?.into_iter().map(|row| out(row, &user, manages));
    let items: Vec<Out> = rows.collect();
    let total = items.len();
    let can = json!({"create": answer((!manages).then_some("permission_denied"))});
    Reply::json(&json!({"items": items, "total": total, "offset": 0, "limit": total, "can": can}))
}

pub(crate) async fn one(ctx: Ctx, user: Principal) -> Outcome {
    let manages = ctx.holds(&user, MANAGE)?;
    Reply::json(&out(own(&ctx, &user).await?, &user, manages))
}

/// The agreements of the owner of the project, then those of the reader.
pub(crate) async fn of_project(ctx: Ctx, user: Principal) -> Outcome {
    let manages = ctx.holds(&user, MANAGE)?;
    let sql = "SELECT owner_id FROM oe_projects_project WHERE id = $1";
    let owner: Option<String> = sqlx::query_scalar(sql).bind(ctx.project()?).fetch_optional(&ctx.pool).await?;
    let mut rows = Vec::new();
    if let Some(owner) = owner.filter(|owner| *owner != user.id) {
        rows = of_company(&ctx, &owner, None).await?;
    }
    rows.extend(of_company(&ctx, &user.id, None).await?);
    all(rows.into_iter().map(|row| out(row, &user, manages)).collect())
}

#[derive(FromRow)]
struct Package {
    id: Id,
    project_id: Id,
    estimated_value: Option<String>,
    currency: String,
    pub(crate) state: String,
}

const PACKAGES: &str = "SELECT id, project_id, estimated_value::text AS estimated_value, currency, state \
     FROM oe_procurement_concept_award_package WHERE framework_agreement_id = $1 AND state <> 'cancelled'";

#[derive(FromRow)]
struct Order {
    id: Id,
    project_id: Id,
    amount: String,
    currency: String,
    status: String,
    package: Option<String>,
}

const ORDERS: &str = "SELECT id, project_id, amount_subtotal AS amount, currency_code AS currency, status, \
     metadata ->> 'award_package_id' AS package FROM oe_procurement_po \
     WHERE project_id = ANY($1) AND metadata ->> 'framework_agreement_id' = $2";

struct Entry {
    line: Value,
    amount: Num,
    currency: String,
}

fn entry(kind: &str, id: Id, project: Id, amount: Num, currency: String, state: String) -> Entry {
    let line = json!({
        "kind": kind,
        "id": id,
        "project_id": project,
        "amount": Plain(amount),
        "currency": currency,
        "state": state,
    });
    Entry { line, amount, currency }
}

fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored amount that is no number"))
}

pub(crate) async fn ledger(ctx: Ctx, user: Principal) -> Outcome {
    let row = own(&ctx, &user).await?;
    let linked: Vec<Package> = sqlx::query_as(PACKAGES).bind(&row.id.0).fetch_all(&ctx.pool).await.map_err(failed)?;
    let ids: Vec<&str> = linked.iter().map(|package| package.id.0.as_str()).collect();
    let sql = "SELECT id FROM oe_delivery_model_package WHERE id = ANY($1)";
    let live: Vec<String> = sqlx::query_scalar(sql).bind(&ids).fetch_all(&ctx.pool).await?;
    let live: HashSet<String> = live.into_iter().collect();
    let sql = "SELECT id FROM oe_projects_project WHERE owner_id = $1";
    let owned: Vec<String> = sqlx::query_scalar(sql).bind(&row.tenant_id).fetch_all(&ctx.pool).await?;
    let mut projects: BTreeSet<String> = owned.into_iter().collect();

    let mut entries = Vec::new();
    for package in linked.into_iter().filter(|package| live.contains(&package.id.0)) {
        projects.insert(package.project_id.0.clone());
        let amount = package.estimated_value.as_deref().map(number).transpose()?;
        let amount = amount.filter(|amount| !amount.is_zero()).unwrap_or_default();
        entries.push(entry("award_package", package.id, package.project_id, amount, package.currency, package.state));
    }
    let projects: Vec<String> = projects.into_iter().collect();
    let orders: Vec<Order> =
        sqlx::query_as(ORDERS).bind(&projects).bind(&row.id.0).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut complete = true;
    for order in orders {
        // An order that came out of a package is in the ledger with that package.
        if order.package.as_ref().is_some_and(|package| live.contains(package)) {
            continue;
        }
        let amount = if order.amount.is_empty() { Some(Num::default()) } else { Num::read(&order.amount)? };
        let Some(amount) = amount else {
            complete = false;
            continue;
        };
        entries.push(entry("purchase_order", order.id, order.project_id, amount, order.currency, order.status));
    }

    let currency = row.currency.to_uppercase();
    let (mut called, mut other) = (Num::default(), 0_usize);
    for entry in &entries {
        if entry.currency.to_uppercase() == currency {
            called = called.plus(entry.amount)?;
        } else if !entry.amount.is_zero() {
            other += 1;
        }
    }
    let known = complete && other == 0;
    let most = number(&row.max_value)?;
    let left = if known { Some(Plain(most.minus(called)?)) } else { None };
    let items: Vec<Value> = entries.into_iter().map(|entry| entry.line).collect();
    let total = items.len();
    Reply::json(&json!({
        "framework_id": row.id,
        "max_value": Plain(most),
        "currency": row.currency,
        "call_off_value": Plain(called),
        "remaining_value": left,
        "remaining_known": known,
        "complete": complete,
        "unconverted_entries": other,
        "items": items,
        "total": total,
        "offset": 0,
        "limit": total,
    }))
}
