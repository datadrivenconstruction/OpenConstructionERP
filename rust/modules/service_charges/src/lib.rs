//! Service charges: associations, keys, budgets, demands and reconciliations as stored, and the
//! charge of every unit, the rule check of an association, and the changes to budgets and their lines.
//! Budgets are approved and reconciliations computed here; the export, the keys that run the rules
//! and whatever raises invoices stay in Python.

mod check;
mod settle;
mod split;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::{FromRow, postgres::PgRow};

#[must_use]
pub fn module() -> Module {
    let read = "service_charges.read";
    let of_project = Access::Project { permission: Some(read), rule: Rule::Shared };
    let by_record =
        Access::NoProject { permission: Some(read), reason: "the handler checks the project of the record" };
    let of_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    let creating = of_record("service_charges.create");
    let changing = of_record("service_charges.update");
    let removing = of_record("service_charges.delete");
    Module::new("service_charges")
        .get("list_associations", "/api/v1/service-charges/", of_project, State::On, associations)
        .get("get_key", "/api/v1/service-charges/keys/{key_id}", by_record, State::On, key)
        .get("get_budget", "/api/v1/service-charges/budgets/{budget_id}", by_record, State::On, budget)
        .get("budget_units", "/api/v1/service-charges/budgets/{budget_id}/units", by_record, State::On, units)
        .get("list_demands", "/api/v1/service-charges/budgets/{budget_id}/demands", by_record, State::On, demands)
        .get(
            "get_reconciliation",
            "/api/v1/service-charges/budgets/{budget_id}/reconciliation",
            by_record,
            State::On,
            reconciliation,
        )
        .get("get_association", "/api/v1/service-charges/{association_id}", by_record, State::On, association)
        .get("list_budgets", "/api/v1/service-charges/{association_id}/budgets", by_record, State::On, budgets)
        .get("list_keys", "/api/v1/service-charges/{association_id}/keys", by_record, State::On, keys)
        .get("validate", "/api/v1/service-charges/{association_id}/validate", by_record, State::On, check::validate)
        .write(
            "delete_key",
            Method::DELETE,
            "/api/v1/service-charges/keys/{key_id}",
            removing,
            State::On,
            write::delete_key,
        )
        .write_body(
            "update_budget",
            Method::PATCH,
            "/api/v1/service-charges/budgets/{budget_id}",
            changing,
            State::On,
            write::update_budget,
        )
        .write(
            "approve_budget",
            Method::POST,
            "/api/v1/service-charges/budgets/{budget_id}/approve",
            of_record("service_charges.approve"),
            State::On,
            settle::approve_budget,
        )
        .write(
            "compute_reconciliation",
            Method::POST,
            "/api/v1/service-charges/budgets/{budget_id}/reconciliation/compute",
            changing,
            State::On,
            settle::compute_reconciliation,
        )
        .write(
            "delete_budget",
            Method::DELETE,
            "/api/v1/service-charges/budgets/{budget_id}",
            removing,
            State::On,
            write::delete_budget,
        )
        .write_body(
            "add_budget_line",
            Method::POST,
            "/api/v1/service-charges/budgets/{budget_id}/lines",
            changing,
            State::On,
            write::add_budget_line,
        )
        .write_body(
            "update_budget_line",
            Method::PATCH,
            "/api/v1/service-charges/budget-lines/{line_id}",
            changing,
            State::On,
            write::update_budget_line,
        )
        .write(
            "delete_budget_line",
            Method::DELETE,
            "/api/v1/service-charges/budget-lines/{line_id}",
            changing,
            State::On,
            write::delete_budget_line,
        )
        .write(
            "delete_association",
            Method::DELETE,
            "/api/v1/service-charges/{association_id}",
            removing,
            State::On,
            write::delete_association,
        )
        .write_body(
            "create_budget",
            Method::POST,
            "/api/v1/service-charges/{association_id}/budgets",
            creating,
            State::On,
            write::create_budget,
        )
}

macro_rules! association_sql {
    ($tail:literal) => {
        concat!(
            "SELECT id, project_id, name, legal_entity_id, registration::text AS registration, currency, \
             fiscal_year_start_month, notes, ",
            moment!("created_at"),
            " AS created_at FROM oe_service_charges_association ",
            $tail
        )
    };
}

macro_rules! key_sql {
    ($tail:literal) => {
        concat!("SELECT project_id, id, association_id, name, method FROM oe_service_charges_key ", $tail)
    };
}

macro_rules! budget_sql {
    ($tail:literal) => {
        concat!(
            "SELECT b.project_id, b.id, b.association_id, b.year, b.status, b.demand_frequency, b.default_key_id, ",
            moment!("b.approved_at"),
            " AS approved_at, b.approved_by, b.notes, (SELECT COALESCE(SUM(amount), 0)::text FROM \
             oe_service_charges_budget_line WHERE budget_id = b.id) AS total FROM oe_service_charges_budget b ",
            $tail
        )
    };
}

const BUDGET_BY_ID: &str = budget_sql!("WHERE b.id = $1");
const LINES_OF_BUDGET: &str = "SELECT budget_id, id, category, description, amount::text AS amount, key_id \
     FROM oe_service_charges_budget_line WHERE budget_id = ANY($1) ORDER BY category";

mod write;

#[derive(FromRow, Serialize)]
pub(crate) struct Association {
    pub(crate) id: Id,
    project_id: Id,
    name: String,
    pub(crate) legal_entity_id: Option<Id>,
    registration: Stored<Record>,
    pub(crate) currency: String,
    fiscal_year_start_month: i32,
    notes: Option<String>,
    created_at: Option<String>,
}

#[derive(FromRow, Serialize)]
struct KeyLine {
    #[serde(skip)]
    key_id: String,
    unit_ref: String,
    unit_label: String,
    share: String,
    payer_contact_id: Option<String>,
}

#[derive(FromRow, Serialize)]
struct Key {
    #[serde(skip)]
    project_id: String,
    id: Id,
    association_id: Id,
    name: String,
    method: String,
    #[sqlx(skip)]
    lines: Vec<KeyLine>,
}

#[derive(FromRow, Serialize)]
struct BudgetLine {
    #[serde(skip)]
    budget_id: String,
    id: Id,
    category: String,
    description: String,
    amount: String,
    key_id: Id,
}

#[derive(FromRow)]
struct BudgetRow {
    project_id: String,
    id: Id,
    association_id: Id,
    year: i32,
    status: String,
    demand_frequency: String,
    default_key_id: Option<Id>,
    approved_at: Option<String>,
    approved_by: Option<String>,
    notes: Option<String>,
    total: String,
}

#[derive(Serialize)]
struct Budget {
    id: Id,
    association_id: Id,
    year: i32,
    status: String,
    demand_frequency: String,
    default_key_id: Option<Id>,
    approved_at: Option<String>,
    approved_by: Option<String>,
    notes: Option<String>,
    lines: Vec<BudgetLine>,
    total: String,
}

/// The row under the id in the path. A missing one is refused by Python in its own words.
async fn one<T>(ctx: &Ctx, parameter: &str, sql: &'static str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    let row = sqlx::query_as(sql).bind(ctx.id(parameter)?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    row.ok_or(Stop::Forward("Python translates this refusal"))
}

async fn may_read(ctx: &Ctx, user: &Principal, project: &str) -> Result<(), Stop> {
    projects::check(&ctx.pool, project, user, Rule::Shared).await
}

/// The association of the path, once the caller may read its project.
pub(crate) async fn owned(ctx: &Ctx, user: &Principal) -> Result<Association, Stop> {
    let row: Association = one(ctx, "association_id", association_sql!("WHERE id = $1")).await?;
    may_read(ctx, user, &row.project_id.0).await?;
    Ok(row)
}

/// The budget of the path, once the caller may read its project.
async fn budget_row(ctx: &Ctx, user: &Principal) -> Result<BudgetRow, Stop> {
    let row: BudgetRow = one(ctx, "budget_id", budget_sql!("WHERE b.id = $1")).await?;
    may_read(ctx, user, &row.project_id).await?;
    Ok(row)
}

async fn associations(ctx: Ctx, _: Principal) -> Outcome {
    let items: Vec<Association> = sqlx::query_as(association_sql!("WHERE project_id = $1 ORDER BY name"))
        .bind(ctx.project()?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    // The order of the fields of the Python schema.
    #[derive(Serialize)]
    struct Listed {
        items: Vec<Association>,
        total: usize,
    }
    let total = items.len();
    Reply::json(&Listed { items, total })
}

async fn association(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&owned(&ctx, &user).await?)
}

/// Every line of the keys, each key's in the order of its units.
async fn with_lines(ctx: &Ctx, mut keys: Vec<Key>) -> Result<Vec<Key>, Stop> {
    let ids: Vec<String> = keys.iter().map(|key| key.id.0.clone()).collect();
    let lines: Vec<KeyLine> = sqlx::query_as(
        "SELECT key_id, unit_ref, unit_label, share::text AS share, payer_contact_id \
         FROM oe_service_charges_key_line WHERE key_id = ANY($1) ORDER BY unit_ref",
    )
    .bind(ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    for line in lines {
        if let Some(key) = keys.iter_mut().find(|key| key.id.0 == line.key_id) {
            key.lines.push(line);
        }
    }
    Ok(keys)
}

async fn keys_of(ctx: &Ctx, association: &str) -> Result<Vec<Key>, Stop> {
    let rows: Vec<Key> = sqlx::query_as(key_sql!("WHERE association_id = $1 ORDER BY name"))
        .bind(association)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    with_lines(ctx, rows).await
}

async fn keys(ctx: Ctx, user: Principal) -> Outcome {
    let assoc = owned(&ctx, &user).await?;
    Reply::json(&keys_of(&ctx, &assoc.id.0).await?)
}

async fn key(ctx: Ctx, user: Principal) -> Outcome {
    let row: Key = one(&ctx, "key_id", key_sql!("WHERE id = $1")).await?;
    may_read(&ctx, &user, &row.project_id).await?;
    let found = with_lines(&ctx, vec![row]).await?.pop();
    Reply::json(&found)
}

fn with_lines_of(row: BudgetRow, lines: Vec<BudgetLine>) -> Budget {
    Budget {
        id: row.id,
        association_id: row.association_id,
        year: row.year,
        status: row.status,
        demand_frequency: row.demand_frequency,
        default_key_id: row.default_key_id,
        approved_at: row.approved_at,
        approved_by: row.approved_by,
        notes: row.notes,
        lines,
        total: row.total,
    }
}

async fn with_budget_lines(ctx: &Ctx, rows: Vec<BudgetRow>) -> Result<Vec<Budget>, Stop> {
    let ids: Vec<String> = rows.iter().map(|row| row.id.0.clone()).collect();
    let mut lines: Vec<BudgetLine> =
        sqlx::query_as(LINES_OF_BUDGET).bind(ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    let budget = |row: BudgetRow| {
        let (own, rest) = std::mem::take(&mut lines).into_iter().partition(|line| line.budget_id == row.id.0);
        lines = rest;
        with_lines_of(row, own)
    };
    Ok(rows.into_iter().map(budget).collect())
}

async fn budget(ctx: Ctx, user: Principal) -> Outcome {
    let row = budget_row(&ctx, &user).await?;
    let found = with_budget_lines(&ctx, vec![row]).await?.pop();
    Reply::json(&found)
}

async fn budgets(ctx: Ctx, user: Principal) -> Outcome {
    let assoc = owned(&ctx, &user).await?;
    let rows: Vec<BudgetRow> = sqlx::query_as(budget_sql!("WHERE b.association_id = $1 ORDER BY b.year DESC"))
        .bind(&assoc.id.0)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&with_budget_lines(&ctx, rows).await?)
}

#[derive(Serialize)]
struct UnitCharge {
    unit_ref: String,
    yearly: String,
    per_period: Vec<String>,
}

#[derive(Serialize)]
struct Units {
    budget_id: Id,
    currency: String,
    periods: usize,
    units: Vec<UnitCharge>,
}

async fn units(ctx: Ctx, user: Principal) -> Outcome {
    let row = budget_row(&ctx, &user).await?;
    let currency: Option<String> =
        sqlx::query_scalar("SELECT currency FROM oe_service_charges_association WHERE id = $1")
            .bind(&row.association_id.0)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let currency = currency.ok_or(Stop::Forward("Python translates this refusal"))?;
    let keys = keys_of(&ctx, &row.association_id.0).await?;
    let periods = match row.demand_frequency.as_str() {
        "annual" => 1,
        "semiannual" => 2,
        "quarterly" => 4,
        "monthly" => 12,
        _ => return Err(Stop::Forward("Python fails on this frequency")),
    };
    let budget_id = row.id.0.clone();
    let found = with_budget_lines(&ctx, vec![row]).await?.pop();
    let lines = found.map(|budget| budget.lines).unwrap_or_default();

    let mut yearly = split::Parts::new();
    for line in &lines {
        let Some(key) = keys.iter().find(|key| key.id.0 == line.key_id.0) else { continue };
        let equal = key.method == "equal";
        let weights: Vec<(&str, i128)> = key
            .lines
            .iter()
            .map(|share| {
                let weight = if equal { Some(1) } else { split::scaled(&share.share, 6) };
                Ok((share.unit_ref.as_str(), weight.ok_or(Stop::Forward("an unreadable share"))?))
            })
            .collect::<Result<_, Stop>>()?;
        let amount = split::scaled(&line.amount, 2).ok_or(Stop::Forward("an unreadable amount"))?;
        for (unit, cents) in split::allocate(amount, &weights)? {
            *yearly.entry(unit).or_default() += cents;
        }
    }
    let numbers: Vec<String> = (1..=periods).map(|period: usize| period.to_string()).collect();
    let instalments: Vec<(&str, i128)> = numbers.iter().map(|number| (number.as_str(), 1)).collect();
    let units = yearly
        .into_iter()
        .map(|(unit_ref, cents)| {
            let parts = split::allocate(cents, &instalments)?;
            let per_period = numbers.iter().map(|number| split::money(parts.get(number).copied().unwrap_or(0)));
            Ok(UnitCharge { unit_ref, yearly: split::money(cents), per_period: per_period.collect() })
        })
        .collect::<Result<_, Stop>>()?;
    Reply::json(&Units { budget_id: Id(budget_id), currency, periods, units })
}

#[derive(FromRow, Serialize)]
struct Demand {
    id: Id,
    budget_id: Id,
    unit_ref: String,
    period: i32,
    issue_date: String,
    amount: String,
    currency: String,
    payer_contact_id: Option<String>,
    invoice_id: Option<Id>,
}

async fn demands(ctx: Ctx, user: Principal) -> Outcome {
    let budget = budget_row(&ctx, &user).await?;
    let rows: Vec<Demand> = sqlx::query_as(
        "SELECT id, budget_id, unit_ref, period, issue_date::text AS issue_date, amount::text AS amount, \
         currency, payer_contact_id, invoice_id FROM oe_service_charges_demand \
         WHERE budget_id = $1 ORDER BY period, unit_ref",
    )
    .bind(&budget.id.0)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

#[derive(FromRow, Serialize)]
struct Reconciliation {
    id: Id,
    budget_id: Id,
    status: String,
    actual_by_category: Stored<Record>,
    unit_balances: Stored<Vec<Record>>,
    unallocated: Stored<Record>,
    sources: Stored<Vec<Record>>,
    total_actual: String,
    total_demanded: String,
    posted_invoice_ids: Stored<Vec<String>>,
    posted_credit_ids: Stored<Vec<String>>,
    posted_at: Option<String>,
}

async fn reconciliation(ctx: Ctx, user: Principal) -> Outcome {
    let budget = budget_row(&ctx, &user).await?;
    let sql = concat!(
        "SELECT id, budget_id, status, actual_by_category::text AS actual_by_category, \
         unit_balances::text AS unit_balances, unallocated::text AS unallocated, sources::text AS sources, \
         total_actual::text AS total_actual, total_demanded::text AS total_demanded, \
         posted_invoice_ids::text AS posted_invoice_ids, posted_credit_ids::text AS posted_credit_ids, ",
        moment!("posted_at"),
        " AS posted_at FROM oe_service_charges_reconciliation WHERE budget_id = $1"
    );
    let row: Option<Reconciliation> =
        sqlx::query_as(sql).bind(&budget.id.0).fetch_optional(&ctx.pool).await.map_err(failed)?;
    if let Some(row) = &row {
        // The schema promises texts; anything else is Python's to refuse.
        let mut amounts = row.actual_by_category.0.values().chain(row.unallocated.0.values());
        if !amounts.all(serde_json::Value::is_string) {
            return Err(Stop::Forward("an amount that is no text"));
        }
    }
    Reply::json(&row)
}
