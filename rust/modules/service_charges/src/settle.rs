//! Approving a budget and computing its year-end reconciliation. Whatever Python would refuse
//! with a rule finding is left to Python, which words it; nothing is committed before that.

use std::collections::{BTreeMap, BTreeSet};

use http::StatusCode;
use oe_core::{Change, Ctx, Events, History, Principal, Refusal, Reply, Stop, Written, json, new_id, stored::failed};
use serde::Serialize;
use serde_json::Value;
use sqlx::PgConnection;

use crate::{
    BUDGET_BY_ID, BudgetLine, BudgetRow, LINES_OF_BUDGET, check, split, with_lines_of,
    write::{draft_only, stored_budget},
};

const UNKNOWN: Stop = Stop::Forward("Python words this finding");
const SOURCE_TAG: &str = "service_charges";

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("Python keeps none"), Events::Silent("nor publishes an event"))
}

fn conflict(detail: &'static str) -> Stop {
    Refusal::new(StatusCode::CONFLICT, detail).into()
}

/// A stored amount of two places, in cents.
fn cents(text: &str) -> Result<i128, Stop> {
    let (negative, plain) = match text.strip_prefix('-') {
        Some(rest) => (true, rest),
        None => (false, text),
    };
    let value = split::scaled(plain, 2).ok_or(Stop::Forward("an amount of more than two places"))?;
    Ok(if negative { -value } else { value })
}

fn written(value: i128) -> String {
    let sign = if value < 0 { "-" } else { "" };
    format!("{sign}{}", split::money(value.abs()))
}

struct Association {
    id: String,
    project_id: String,
    currency: String,
    start_month: i32,
    legal_entity_id: Option<String>,
}

async fn association(db: &mut PgConnection, id: &str) -> Result<Association, Stop> {
    let row: Option<(String, String, String, i32, Option<String>)> = sqlx::query_as(
        "SELECT id, project_id, currency, fiscal_year_start_month, legal_entity_id \
         FROM oe_service_charges_association WHERE id = $1",
    )
    .bind(id)
    .fetch_optional(db)
    .await
    .map_err(failed)?;
    let (id, project_id, currency, start_month, legal_entity_id) =
        row.ok_or(Stop::Forward("Python translates this refusal"))?;
    Ok(Association { id, project_id, currency, start_month, legal_entity_id })
}

struct Demanded {
    unit_ref: String,
    period: i32,
    cents: i128,
    currency: String,
}

async fn demands(db: &mut PgConnection, budget: &str) -> Result<Vec<Demanded>, Stop> {
    let rows: Vec<(String, i32, String, String)> = sqlx::query_as(
        "SELECT unit_ref, period, amount::text, currency FROM oe_service_charges_demand WHERE budget_id = $1",
    )
    .bind(budget)
    .fetch_all(db)
    .await
    .map_err(failed)?;
    rows.into_iter()
        .map(|(unit_ref, period, amount, currency)| Ok(Demanded { unit_ref, period, cents: cents(&amount)?, currency }))
        .collect()
}

/// What the rules look at beside the association.
struct Payload<'a> {
    default_key: Option<&'a str>,
    frequency: &'a str,
    lines: &'a [BudgetLine],
    demanded: &'a [Demanded],
    sources: &'a [String],
}

/// The rules of the set over the payload of a budget; any finding sends the request to Python.
async fn rules_pass(db: &mut PgConnection, assoc: &Association, payload: Payload<'_>) -> Result<(), Stop> {
    let Payload { default_key, frequency, lines, demanded, sources } = payload;
    let used: Vec<&str> = lines.iter().map(|line| line.key_id.0.as_str()).chain(default_key).collect();
    let keys: Vec<check::Key> =
        sqlx::query_as(check::KEYS).bind(&assoc.id).fetch_all(&mut *db).await.map_err(failed)?;
    if keys.iter().filter(|key| used.contains(&key.id.as_str())).any(|key| !key.passes()) {
        return Err(UNKNOWN);
    }
    let twice: Vec<i32> = sqlx::query_scalar(check::TWICE).bind(&assoc.id).fetch_all(&mut *db).await.map_err(failed)?;
    let company: Option<Option<String>> = match &assoc.legal_entity_id {
        Some(company) => {
            sqlx::query_scalar(check::COMPANY).bind(company).fetch_optional(&mut *db).await.map_err(failed)?
        }
        None => None,
    };
    let other = |currency: &str| !currency.is_empty() && currency != assoc.currency;
    if !twice.is_empty()
        || company.flatten().is_some_and(|currency| other(&currency))
        || sources.iter().any(|currency| other(currency))
        || demanded.iter().any(|demand| other(&demand.currency))
    {
        return Err(UNKNOWN);
    }
    let mut total = 0;
    for line in lines {
        let amount = cents(&line.amount)?;
        if amount < 0 {
            return Err(UNKNOWN);
        }
        total += amount;
    }
    let periods: i32 = match frequency {
        "annual" => 1,
        "semiannual" => 2,
        "quarterly" => 4,
        "monthly" => 12,
        _ => return Err(Stop::Forward("Python fails on this frequency")),
    };
    let numbers: Vec<String> = (1..=periods).map(|period| period.to_string()).collect();
    let instalments: Vec<(&str, i128)> = numbers.iter().map(|number| (number.as_str(), 1)).collect();
    let expected = split::allocate(total, &instalments)?;
    let mut by_period: BTreeMap<i32, (i128, i128)> = BTreeMap::new();
    for demand in demanded {
        let entry = by_period.entry(demand.period).or_default();
        entry.0 += demand.cents;
        entry.1 += 1;
    }
    for (period, (sum, units)) in by_period {
        if (1..=periods).contains(&period) {
            let asked = expected.get(&period.to_string()).copied().unwrap_or(0);
            if (sum - asked).abs() > units.max(1) {
                return Err(UNKNOWN);
            }
        }
    }
    Ok(())
}

async fn lines_of(db: &mut PgConnection, budget: &str) -> Result<Vec<BudgetLine>, Stop> {
    sqlx::query_as(LINES_OF_BUDGET).bind(vec![budget]).fetch_all(db).await.map_err(failed)
}

pub(crate) async fn approve_budget(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    ctx.state.runs_as_shipped("service_charges")?;
    let budget = ctx.id("budget_id")?;
    let old = stored_budget(&ctx, &user, &mut change, budget).await?;
    let assoc = association(change.db(), &old.association_id).await?;
    draft_only(&old.status)?;
    let lines = lines_of(change.db(), budget).await?;
    if lines.is_empty() {
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, "A budget needs at least one line").into());
    }
    let demanded = demands(change.db(), budget).await?;
    let default_key = old.default_key_id.as_deref();
    let payload =
        Payload { default_key, frequency: &old.demand_frequency, lines: &lines, demanded: &demanded, sources: &[] };
    rules_pass(change.db(), &assoc, payload).await?;
    sqlx::query(
        "UPDATE oe_service_charges_budget SET status = 'approved', approved_at = clock_timestamp(), \
         approved_by = $2, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(budget)
    .bind(&user.id)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let row: BudgetRow = sqlx::query_as(BUDGET_BY_ID).bind(budget).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&with_lines_of(row, lines))?;
    Ok(done(change, reply))
}

#[derive(Serialize)]
struct Source {
    kind: &'static str,
    id: String,
    #[serde(rename = "ref")]
    reference: String,
    currency: String,
    amount: String,
}

#[derive(Default)]
struct Costs {
    by_category: BTreeMap<String, i128>,
    sources: Vec<Source>,
}

impl Costs {
    fn add(&mut self, category: &str, amount: i128) {
        *self.by_category.entry(category.to_owned()).or_default() += amount;
    }
}

/// `str(meta.get("cost_category") or fallback)`.
fn category(meta: &serde_json::Map<String, Value>, fallback: &str) -> Result<String, Stop> {
    match meta.get("cost_category") {
        Some(Value::String(text)) if !text.is_empty() => Ok(text.clone()),
        Some(other) if json::truthy(other) => Err(Stop::Forward("a cost category that is no text")),
        _ => Ok(fallback.to_owned()),
    }
}

#[derive(sqlx::FromRow)]
struct Cost {
    id: String,
    status: String,
    date: Option<String>,
    metadata: Option<String>,
    amount: String,
    number: String,
    currency: Option<String>,
}

fn metadata(text: Option<&str>) -> Result<serde_json::Map<String, Value>, Stop> {
    match text {
        None | Some("null") => Ok(serde_json::Map::new()),
        Some(text) => json::record(text),
    }
}

/// Payable invoices and finished service work orders of the fiscal year.
async fn actual_costs(db: &mut PgConnection, assoc: &Association, year: i32) -> Result<Costs, Stop> {
    let month = assoc.start_month;
    if !(1..=12).contains(&month) || !(1..=9998).contains(&year) {
        return Err(Stop::Forward("a fiscal year Python cannot date"));
    }
    let low = format!("{year:04}-{month:02}-01");
    let high = format!("{:04}-{month:02}-01", year + 1);
    let within = |date: Option<&str>| {
        let day: String = date.unwrap_or("").chars().take(10).collect();
        low <= day && day < high
    };
    let mut costs = Costs::default();
    let invoices: Vec<Cost> = sqlx::query_as(
        "SELECT id, status, invoice_date AS date, metadata::text AS metadata, amount_subtotal::text AS amount, \
         invoice_number AS number, currency_code AS currency FROM oe_finance_invoice \
         WHERE project_id = $1 AND invoice_direction = 'payable'",
    )
    .bind(&assoc.project_id)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    for invoice in invoices {
        let meta = metadata(invoice.metadata.as_deref())?;
        if matches!(invoice.status.as_str(), "draft" | "cancelled" | "void" | "rejected")
            || meta.get("source").and_then(Value::as_str) == Some(SOURCE_TAG)
            || !within(invoice.date.as_deref())
        {
            continue;
        }
        let fallback = category(&meta, "uncategorised")?;
        let items: Vec<(Option<String>, String)> =
            sqlx::query_as("SELECT cost_category, amount::text FROM oe_finance_invoice_item WHERE invoice_id = $1")
                .bind(&invoice.id)
                .fetch_all(&mut *db)
                .await
                .map_err(failed)?;
        if items.is_empty() {
            costs.add(&fallback, cents(&invoice.amount)?);
        }
        for (own, amount) in &items {
            let own = own.as_deref().filter(|own| !own.is_empty()).unwrap_or(&fallback);
            costs.add(own, cents(amount)?);
        }
        let amount = written(cents(&invoice.amount)?);
        let currency = invoice.currency.filter(|c| !c.is_empty()).unwrap_or_else(|| assoc.currency.clone());
        costs.sources.push(Source { kind: "payable", id: invoice.id, reference: invoice.number, currency, amount });
    }
    let orders: Vec<Cost> = sqlx::query_as(
        "SELECT w.id, w.status, w.completed_at AS date, w.metadata::text AS metadata, \
         COALESCE((SELECT NULLIF(sum(i.total), 0) FROM oe_service_work_order_item i WHERE i.work_order_id = w.id), \
         w.billed_amount, 0)::numeric(20, 2)::text AS amount, w.work_order_number AS number, w.currency \
         FROM oe_service_work_order w JOIN oe_service_ticket t ON t.id = w.ticket_id \
         JOIN oe_service_contract c ON c.id = t.contract_id \
         WHERE c.project_id = $1 AND w.status IN ('completed', 'verified', 'billed', 'closed')",
    )
    .bind(&assoc.project_id)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    for order in orders {
        if !within(order.date.as_deref()) {
            continue;
        }
        let amount = cents(&order.amount)?;
        costs.add(&category(&metadata(order.metadata.as_deref())?, "maintenance")?, amount);
        let currency = order.currency.filter(|c| !c.is_empty()).unwrap_or_else(|| assoc.currency.clone());
        let amount = written(amount);
        costs.sources.push(Source { kind: "work_order", id: order.id, reference: order.number, currency, amount });
    }
    // A negative cost gives Python signed zeros in the shares.
    if costs.by_category.values().any(|amount| *amount < 0) {
        return Err(Stop::Forward("a negative actual cost"));
    }
    Ok(costs)
}

/// The weights of every key, by id, the units in the order of their references.
async fn key_weights(db: &mut PgConnection, association: &str) -> Result<BTreeMap<String, Vec<(String, i128)>>, Stop> {
    let rows: Vec<(String, String, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT k.id, k.method, l.unit_ref, l.share::text FROM oe_service_charges_key k \
         LEFT JOIN oe_service_charges_key_line l ON l.key_id = k.id \
         WHERE k.association_id = $1 ORDER BY l.unit_ref",
    )
    .bind(association)
    .fetch_all(db)
    .await
    .map_err(failed)?;
    let mut keys: BTreeMap<String, Vec<(String, i128)>> = BTreeMap::new();
    for (key, method, unit, share) in rows {
        let weights = keys.entry(key).or_default();
        let (Some(unit), Some(share)) = (unit, share) else { continue };
        let weight = if method == "equal" { Some(1) } else { split::scaled(&share, 6) };
        weights.push((unit, weight.ok_or(Stop::Forward("an unreadable share"))?));
    }
    Ok(keys)
}

#[derive(Serialize)]
struct Balance {
    unit_ref: String,
    demanded: String,
    actual_share: String,
    balance: String,
}

#[derive(Serialize)]
struct Computed {
    id: String,
    budget_id: String,
    status: &'static str,
    actual_by_category: BTreeMap<String, String>,
    unit_balances: Vec<Balance>,
    unallocated: BTreeMap<String, String>,
    sources: Vec<Source>,
    total_actual: String,
    total_demanded: String,
    posted_invoice_ids: Vec<String>,
    posted_credit_ids: Vec<String>,
    posted_at: Option<String>,
}

fn dumps<T: Serialize>(value: &T) -> Result<String, Stop> {
    let value = serde_json::to_value(value).map_err(|_| Stop::Forward("a row that cannot be written"))?;
    Ok(json::dumps(&value))
}

pub(crate) async fn compute_reconciliation(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    ctx.state.runs_as_shipped("service_charges")?;
    let budget = ctx.id("budget_id")?;
    let old = stored_budget(&ctx, &user, &mut change, budget).await?;
    let assoc = association(change.db(), &old.association_id).await?;
    if old.status == "draft" {
        return Err(conflict("Approve the budget before reconciling it"));
    }
    let held: Option<(String, String, String, String)> = sqlx::query_as(
        "SELECT id, status, posted_invoice_ids::text, posted_credit_ids::text \
         FROM oe_service_charges_reconciliation WHERE budget_id = $1 FOR UPDATE",
    )
    .bind(budget)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    if held.as_ref().is_some_and(|held| held.1 == "posted") {
        return Err(conflict("The reconciliation is already posted"));
    }
    let (project, year): (String, i32) =
        sqlx::query_as("SELECT project_id, year FROM oe_service_charges_budget WHERE id = $1")
            .bind(budget)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    let costs = actual_costs(change.db(), &assoc, year).await?;
    let keys = key_weights(change.db(), &assoc.id).await?;
    let lines = lines_of(change.db(), budget).await?;
    let demanded = demands(change.db(), budget).await?;
    let currencies: Vec<String> = costs.sources.iter().map(|source| source.currency.clone()).collect();
    let default_key = old.default_key_id.as_deref();
    let payload = Payload {
        default_key,
        frequency: &old.demand_frequency,
        lines: &lines,
        demanded: &demanded,
        sources: &currencies,
    };
    rules_pass(change.db(), &assoc, payload).await?;

    let mut owed: BTreeMap<String, i128> = BTreeMap::new();
    for demand in &demanded {
        *owed.entry(demand.unit_ref.clone()).or_default() += demand.cents;
    }
    let mut share = split::Parts::new();
    let mut unallocated = BTreeMap::new();
    for (name, amount) in &costs.by_category {
        let key = lines.iter().rev().find(|line| line.category == *name).map(|line| line.key_id.0.as_str());
        let weights = key.or(default_key).and_then(|key| keys.get(key)).filter(|weights| !weights.is_empty());
        let Some(weights) = weights else {
            unallocated.insert(name.clone(), written(*amount));
            continue;
        };
        let weights: Vec<(&str, i128)> = weights.iter().map(|(unit, weight)| (unit.as_str(), *weight)).collect();
        for (unit, part) in split::allocate(*amount, &weights)? {
            *share.entry(unit).or_default() += part;
        }
    }
    let units: BTreeSet<&String> = share.keys().chain(owed.keys()).collect();
    let balances: Vec<Balance> = units
        .into_iter()
        .map(|unit| {
            let demanded = owed.get(unit).copied().unwrap_or(0);
            let actual = share.get(unit).copied();
            Balance {
                unit_ref: unit.clone(),
                demanded: written(demanded),
                // A unit without any share keeps the bare zero Python starts from.
                actual_share: actual.map_or_else(|| "0".to_owned(), written),
                balance: written(demanded - actual.unwrap_or(0)),
            }
        })
        .collect();
    let total = |any: bool, sum: i128| if any { written(sum) } else { "0".to_owned() };
    let total_actual = total(!costs.by_category.is_empty(), costs.by_category.values().sum());
    let total_demanded = total(!owed.is_empty(), owed.values().sum());
    let (id, posted, credits) = match held {
        Some((id, _, posted, credits)) => (id, texts(&posted)?, texts(&credits)?),
        None => (new_id(), Vec::new(), Vec::new()),
    };
    let found = Computed {
        id,
        budget_id: budget.to_owned(),
        status: "draft",
        actual_by_category: costs.by_category.iter().map(|(name, sum)| (name.clone(), written(*sum))).collect(),
        unit_balances: balances,
        unallocated,
        sources: costs.sources,
        total_actual,
        total_demanded,
        posted_invoice_ids: posted,
        posted_credit_ids: credits,
        posted_at: None,
    };
    sqlx::query(
        "INSERT INTO oe_service_charges_reconciliation AS r (id, created_at, updated_at, budget_id, project_id, \
         status, actual_by_category, unit_balances, unallocated, sources, total_actual, total_demanded, \
         posted_invoice_ids, posted_credit_ids) \
         SELECT $1, t, t, $2, $3, 'draft', $4::text::json, $5::text::json, $6::text::json, $7::text::json, \
         $8::text::numeric, $9::text::numeric, '[]'::json, '[]'::json FROM clock_timestamp() t \
         ON CONFLICT (id) DO UPDATE SET status = 'draft', actual_by_category = EXCLUDED.actual_by_category, \
         unit_balances = EXCLUDED.unit_balances, unallocated = EXCLUDED.unallocated, sources = EXCLUDED.sources, \
         total_actual = EXCLUDED.total_actual, total_demanded = EXCLUDED.total_demanded, \
         updated_at = EXCLUDED.updated_at \
         WHERE (r.status, r.actual_by_category::jsonb, r.unit_balances::jsonb, r.unallocated::jsonb, \
         r.sources::jsonb, r.total_actual, r.total_demanded) IS DISTINCT FROM ('draft', \
         EXCLUDED.actual_by_category::jsonb, EXCLUDED.unit_balances::jsonb, EXCLUDED.unallocated::jsonb, \
         EXCLUDED.sources::jsonb, EXCLUDED.total_actual, EXCLUDED.total_demanded)",
    )
    .bind(&found.id)
    .bind(budget)
    .bind(&project)
    .bind(dumps(&found.actual_by_category)?)
    .bind(dumps(&found.unit_balances)?)
    .bind(dumps(&found.unallocated)?)
    .bind(dumps(&found.sources)?)
    .bind(&found.total_actual)
    .bind(&found.total_demanded)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&found)?;
    Ok(done(change, reply))
}

fn texts(stored: &str) -> Result<Vec<String>, Stop> {
    serde_json::from_str(stored).map_err(|_| Stop::Forward("posted ids of another shape"))
}
