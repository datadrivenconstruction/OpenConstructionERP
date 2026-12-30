//! The figures of a project as they stand on a day, and of every project the user may open.
//! The arithmetic is that of `wip_report/logic.py`, on the same decimals.

use std::{cmp::Ordering, collections::BTreeMap};

use oe_core::{Principal, Stop, num::Num, stored::Id, stored::failed};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::PgPool;
use time::Date;

const CONTRACTS: &str = "SELECT id, total_value::text FROM oe_contracts_contract \
    WHERE project_id = $1 AND counterparty_type = 'client' AND parent_contract_id IS NULL \
    AND status NOT IN ('draft', 'terminated')";
const CHANGES: &str = "SELECT COALESCE(approved_amount, cost_impact)::text FROM oe_changeorders_order \
    WHERE project_id = $1 AND status IN ('approved', 'executed') \
    AND (approved_at IS NULL OR approved_at = '' OR left(approved_at, 10) COLLATE \"C\" <= $2)";
const COST_REPORT: &str = "SELECT id, period FROM oe_cvr_report WHERE project_id = $1 AND period <= $2 \
    ORDER BY period DESC LIMIT 1";
const COST_LINES: &str = "SELECT COALESCE(SUM(cost_to_date + accruals), 0)::text, \
    COALESCE(SUM(forecast_cost), 0)::text FROM oe_cvr_line WHERE report_id = $1";
const CLAIMED: &str = "SELECT COALESCE(SUM(gross_amount), 0)::text FROM oe_contracts_progress_claim \
    WHERE contract_id = ANY($1) AND status NOT IN ('draft', 'rejected') \
    AND (period_to IS NULL OR period_to <= $2)";
const INVOICED: &str = "SELECT COALESCE(SUM(amount_subtotal), 0)::text FROM oe_finance_invoice \
    WHERE project_id = $1 AND invoice_direction = 'receivable' AND source_claim_id IS NULL \
    AND status IN ('approved', 'sent', 'paid') AND substr(invoice_date, 1, 10) <= $2";
const PREVIOUS: &str = "SELECT period, projected_gross_profit::text FROM oe_wip_report_period \
    WHERE project_id = $1 AND period < $2 ORDER BY period DESC LIMIT 1";
/// Every project with a contract that the user may open, in the order of its name.
const PORTFOLIO: &str = "SELECT p.id FROM oe_projects_project p \
    WHERE p.status <> 'archived' AND p.id IN (SELECT DISTINCT project_id FROM oe_contracts_contract) \
    AND ($1 OR p.owner_id = $2 \
         OR EXISTS (SELECT 1 FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                     WHERE t.project_id = p.id AND m.user_id = $2) \
         OR EXISTS (SELECT 1 FROM oe_legal_entities_member c WHERE c.user_id = $2 \
                     AND c.legal_entity_id = COALESCE(p.legal_entity_id, \
                         (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)))) \
    ORDER BY p.name";

/// An amount as the database writes it.
fn amount(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("an amount that is no number"))
}

/// Cents, rounded half up. A figure that rests on a quotient without an end, and lies on the edge
/// of a cent, could be rounded the other way by Python, so it is left to Python.
fn cents(value: Num, exact: bool) -> Result<Num, Stop> {
    let rounded = value.round(2)?;
    if !exact {
        let off = value.minus(rounded)?.abs();
        if off.minus(Num::new(5, 3))?.abs().compare(Num::new(1, 12))? == Ordering::Less {
            return Err(Stop::Forward("a figure on the edge of a cent"));
        }
    }
    Ok(rounded)
}

fn at_least_zero(value: Num) -> Num {
    if value.is_negative() { Num::ZERO } else { value }
}

/// What the stored records say about one project.
struct Facts {
    base: Num,
    changes: Num,
    cost_to_date: Num,
    estimate: Num,
    billed: Num,
    previous: Option<Num>,
}

struct Figures {
    original_contract_value: Num,
    approved_changes: Num,
    contract_value: Num,
    estimated_cost: Num,
    cost_to_date: Num,
    cost_to_complete: Num,
    percent_complete: Num,
    percent_complete_raw: Num,
    earned_revenue: Num,
    billed_to_date: Num,
    over_billing: Num,
    under_billing: Num,
    projected_gross_profit: Num,
    projected_margin_pct: Num,
    gross_profit_to_date: Num,
    previous_gross_profit: Option<Num>,
    fade: Option<Num>,
    backlog: Num,
    loss_job: bool,
    flags: Vec<&'static str>,
}

fn compute(facts: &Facts) -> Result<Figures, Stop> {
    let contract = facts.base.plus(facts.changes)?;
    let (estimate, spent, billed) = (facts.estimate, facts.cost_to_date, facts.billed);
    let raw = if estimate.is_positive() {
        spent.over(estimate)?.times(Num::HUNDRED)?
    } else if spent.is_positive() {
        Num::HUNDRED
    } else {
        Num::ZERO
    };
    let exact = raw.compare(raw.round(10)?)? == Ordering::Equal;
    let over_100 = raw.compare(Num::HUNDRED)? == Ordering::Greater;
    let (percent, earned) = if over_100 {
        (Num::HUNDRED, contract)
    } else if raw.is_negative() {
        (Num::ZERO, Num::ZERO)
    } else if estimate.is_positive() {
        // Multiplied first: the product of a quotient with 28 digits does not fit.
        (raw, contract.times(spent)?.over(estimate)?)
    } else if spent.is_positive() {
        (raw, contract)
    } else {
        (raw, Num::ZERO)
    };
    let difference = billed.minus(earned)?;
    let profit = contract.minus(estimate)?;
    let margin = if contract.is_positive() { profit.over(contract)?.times(Num::HUNDRED)? } else { Num::ZERO };
    let fade = facts.previous.map(|previous| profit.minus(previous)?.round(2)).transpose()?;
    let to_date = earned.minus(spent)?;
    if !exact && to_date.abs().compare(Num::new(1, 12))? == Ordering::Less {
        return Err(Stop::Forward("a figure that Python may write as a negative zero"));
    }
    let mut flags = Vec::new();
    if !estimate.is_positive() && spent.is_positive() {
        flags.push("no_estimate");
    }
    if estimate.is_positive() && estimate.compare(spent)? == Ordering::Less {
        flags.push("eac_below_cost_to_date");
    }
    if over_100 {
        flags.push("percent_over_100");
    }
    if contract.is_positive() && billed.compare(contract)? == Ordering::Greater {
        flags.push("billed_exceeds_contract");
    }
    if profit.is_negative() {
        flags.push("loss_job");
    }
    let nothing = Num::ZERO.round(2)?;
    Ok(Figures {
        original_contract_value: facts.base.round(2)?,
        approved_changes: facts.changes.round(2)?,
        contract_value: contract.round(2)?,
        estimated_cost: estimate.round(2)?,
        cost_to_date: spent.round(2)?,
        cost_to_complete: at_least_zero(estimate.minus(spent)?).round(2)?,
        percent_complete: percent.round(4)?.round(2)?,
        percent_complete_raw: cents(raw, exact)?,
        earned_revenue: cents(earned, exact)?,
        billed_to_date: billed.round(2)?,
        over_billing: if difference.is_positive() { cents(difference, exact)? } else { nothing },
        under_billing: if difference.is_negative() { cents(Num::ZERO.minus(difference)?, exact)? } else { nothing },
        projected_gross_profit: profit.round(2)?,
        projected_margin_pct: margin.round(2)?,
        gross_profit_to_date: cents(to_date, exact)?,
        previous_gross_profit: facts.previous.map(|previous| previous.round(2)).transpose()?,
        fade,
        backlog: cents(at_least_zero(contract.minus(earned)?), exact)?,
        loss_job: profit.is_negative(),
        flags,
    })
}

#[derive(Serialize)]
pub struct Row {
    currency: String,
    original_contract_value: Num,
    approved_changes: Num,
    contract_value: Num,
    estimated_cost: Num,
    cost_to_date: Num,
    percent_complete: Num,
    earned_revenue: Num,
    billed_to_date: Num,
    over_billing: Num,
    under_billing: Num,
    projected_gross_profit: Num,
    previous_gross_profit: Option<Num>,
    fade: Option<Num>,
    backlog: Num,
    loss_job: bool,
    flags: Vec<&'static str>,
    project_id: Id,
    project_name: String,
    as_of: String,
    previous_period: Option<String>,
    cost_to_complete: Num,
    percent_complete_raw: Num,
    projected_margin_pct: Num,
    gross_profit_to_date: Num,
    forecast_note: Option<String>,
    sources: Map<String, Value>,
}

pub async fn row(pool: &PgPool, project: &str, day: Date) -> Result<Row, Stop> {
    let (name, currency): (String, Option<String>) =
        sqlx::query_as("SELECT name, currency FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_optional(pool)
            .await?
            .ok_or(Stop::Forward("no such project, which Python says"))?;
    let until = day.to_string();
    let month = format!("{:04}-{:02}", day.year(), u8::from(day.month()));

    let contracts: Vec<(String, String)> = sqlx::query_as(CONTRACTS).bind(project).fetch_all(pool).await?;
    let mut base = Num::ZERO;
    for (_, value) in &contracts {
        base = base.plus(amount(value)?)?;
    }
    let ids: Vec<String> = contracts.into_iter().map(|(id, _)| id).collect();
    let agreed: Vec<Option<String>> = sqlx::query_scalar(CHANGES).bind(project).bind(&until).fetch_all(pool).await?;
    let mut changes = Num::ZERO;
    for value in agreed.into_iter().flatten() {
        changes = changes.plus(amount(&value)?)?;
    }

    let mut sources = Map::new();
    let mut cost_to_date = Num::ZERO;
    let mut estimate = Num::ZERO;
    let report: Option<(String, String)> =
        sqlx::query_as(COST_REPORT).bind(project).bind(&month).fetch_optional(pool).await?;
    if let Some((report, period)) = report {
        let (spent, forecast): (String, String) = sqlx::query_as(COST_LINES).bind(&report).fetch_one(pool).await?;
        cost_to_date = amount(&spent)?;
        estimate = amount(&forecast)?;
        sources.insert("cvr_report_id".into(), report.into());
        sources.insert("cvr_period".into(), period.into());
    }
    let entered = forecast(pool, project).await?;
    if let Some(entered) = &entered {
        estimate = amount(entered.estimated_cost.as_deref().unwrap_or("0"))?;
        sources.insert("forecast_override".into(), true.into());
    }

    let mut billed = Num::ZERO;
    if !ids.is_empty() {
        let claimed: String = sqlx::query_scalar(CLAIMED).bind(&ids).bind(day).fetch_one(pool).await?;
        billed = billed.plus(amount(&claimed)?)?;
    }
    let invoiced: String = sqlx::query_scalar(INVOICED).bind(project).bind(&until).fetch_one(pool).await?;
    billed = billed.plus(amount(&invoiced)?)?;
    let previous: Option<(String, String)> =
        sqlx::query_as(PREVIOUS).bind(project).bind(&month).fetch_optional(pool).await?;
    let (previous_period, previous) = match previous {
        Some((period, profit)) => (Some(period), Some(amount(&profit)?)),
        None => (None, None),
    };

    let mut figures = compute(&Facts { base, changes, cost_to_date, estimate, billed, previous })?;
    if ids.is_empty() {
        figures.flags.push("no_contract");
    }
    sources.insert("contract_ids".into(), ids.into());
    Ok(Row {
        currency: currency.unwrap_or_default(),
        original_contract_value: figures.original_contract_value,
        approved_changes: figures.approved_changes,
        contract_value: figures.contract_value,
        estimated_cost: figures.estimated_cost,
        cost_to_date: figures.cost_to_date,
        percent_complete: figures.percent_complete,
        earned_revenue: figures.earned_revenue,
        billed_to_date: figures.billed_to_date,
        over_billing: figures.over_billing,
        under_billing: figures.under_billing,
        projected_gross_profit: figures.projected_gross_profit,
        previous_gross_profit: figures.previous_gross_profit,
        fade: figures.fade,
        backlog: figures.backlog,
        loss_job: figures.loss_job,
        flags: figures.flags,
        project_id: Id(project.to_owned()),
        project_name: name,
        as_of: until,
        previous_period,
        cost_to_complete: figures.cost_to_complete,
        percent_complete_raw: figures.percent_complete_raw,
        projected_margin_pct: figures.projected_margin_pct,
        gross_profit_to_date: figures.gross_profit_to_date,
        forecast_note: entered.and_then(|entered| entered.note),
        sources,
    })
}

#[derive(Default, Serialize, sqlx::FromRow)]
pub struct Forecast {
    pub estimated_cost: Option<String>,
    pub note: Option<String>,
}

pub async fn forecast(pool: &PgPool, project: &str) -> Result<Option<Forecast>, Stop> {
    sqlx::query_as("SELECT estimated_cost::text, note FROM oe_wip_report_forecast WHERE project_id = $1")
        .bind(project)
        .fetch_optional(pool)
        .await
        .map_err(failed)
}

#[derive(Serialize)]
pub struct Total {
    currency: String,
    projects: usize,
    contract_value: Num,
    estimated_cost: Num,
    cost_to_date: Num,
    cost_to_complete: Num,
    earned_revenue: Num,
    billed_to_date: Num,
    over_billing: Num,
    under_billing: Num,
    projected_gross_profit: Num,
    fade: Num,
    backlog: Num,
    percent_complete: Num,
}

/// The sum of one figure over the rows of a currency.
fn sum(rows: &[&Row], figure: impl Fn(&Row) -> Num) -> Result<Num, Stop> {
    rows.iter().try_fold(Num::ZERO, |sum, row| sum.plus(figure(row)))?.round(2)
}

fn totals(rows: &[Row]) -> Result<Vec<Total>, Stop> {
    let mut by_currency: BTreeMap<&str, Vec<&Row>> = BTreeMap::new();
    for row in rows {
        by_currency.entry(&row.currency).or_default().push(row);
    }
    by_currency
        .into_iter()
        .map(|(currency, rows)| {
            let contract = sum(&rows, |row| row.contract_value)?;
            let earned = sum(&rows, |row| row.earned_revenue)?;
            let percent = if contract.is_positive() { earned.over(contract)?.times(Num::HUNDRED)? } else { Num::ZERO };
            Ok(Total {
                currency: currency.to_owned(),
                projects: rows.len(),
                contract_value: contract,
                estimated_cost: sum(&rows, |row| row.estimated_cost)?,
                cost_to_date: sum(&rows, |row| row.cost_to_date)?,
                cost_to_complete: sum(&rows, |row| row.cost_to_complete)?,
                earned_revenue: earned,
                billed_to_date: sum(&rows, |row| row.billed_to_date)?,
                over_billing: sum(&rows, |row| row.over_billing)?,
                under_billing: sum(&rows, |row| row.under_billing)?,
                projected_gross_profit: sum(&rows, |row| row.projected_gross_profit)?,
                fade: sum(&rows, |row| row.fade.unwrap_or_default())?,
                backlog: sum(&rows, |row| row.backlog)?,
                percent_complete: percent.round(2)?,
            })
        })
        .collect()
}

#[derive(Serialize)]
pub struct Portfolio {
    as_of: String,
    rows: Vec<Row>,
    totals: Vec<Total>,
}

pub async fn portfolio(pool: &PgPool, user: &Principal, day: Date) -> Result<Portfolio, Stop> {
    let ids: Vec<String> = sqlx::query_scalar(PORTFOLIO).bind(user.is_admin()).bind(&user.id).fetch_all(pool).await?;
    let mut rows = Vec::new();
    for id in ids {
        let row = row(pool, &id, day).await?;
        if row.contract_value.is_positive() || row.cost_to_date.is_positive() {
            rows.push(row);
        }
    }
    let totals = totals(&rows)?;
    Ok(Portfolio { as_of: day.to_string(), rows, totals })
}
