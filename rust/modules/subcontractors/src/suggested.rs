//! Lines for a claim to the owner, suggested from what the subcontractors were approved for
//! (`rollup.py`), and the retention and net amount that follow from them. Nothing is written.

use std::{
    cmp::Ordering,
    collections::{HashMap, HashSet},
};

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop,
    num::Num,
    retention::{Capped, flat_within_cap, policy_from_rule},
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::{events::code, of_project, write::missing};

const ZERO: Num = Num::ZERO;

pub(crate) fn routes(module: Module) -> Module {
    module.get(
        "get_suggested_claim_lines",
        "/api/v1/subcontractors/progress-claims/{claim_id}/rollup/suggested-lines",
        Access::NoProject {
            permission: Some("subcontractors.read"),
            reason: "the handler checks the project of the contract",
        },
        State::On,
        suggest,
    )
}

#[derive(FromRow)]
struct Contract {
    id: Id,
    project_id: Id,
    currency: Option<String>,
    total: Num,
    retention: Num,
    terms: Option<String>,
    metadata: Option<String>,
}

/// A line of the schedule of values.
#[derive(FromRow)]
struct Scheduled {
    id: Id,
    parent_line_id: Option<Id>,
    code: Option<String>,
    description: Option<String>,
    unit: Option<String>,
    quantity: Num,
    total: Num,
}

/// A line the claim has already.
#[derive(FromRow)]
struct Billed {
    line: Id,
    quantity: Num,
    value: Num,
    percent: Num,
    cumulative: Num,
}

/// A line of a pay application in this claim or an earlier one.
#[derive(FromRow)]
struct Approved {
    now: bool,
    status: String,
    currency: Option<String>,
    agreed_currency: Option<String>,
    line: Option<Id>,
    amount: Num,
}

#[derive(Serialize)]
struct Item<'a> {
    contract_line_id: &'a str,
    contract_line_code: &'a str,
    contract_line_description: &'a str,
    boq_position_id: (),
    unit: Option<&'a str>,
    contract_quantity: Num,
    contract_line_value: Num,
    observed_pct: Num,
    period_label: (),
    recorded_at: (),
    period_completed_qty: Num,
    period_completed_value: Num,
    cumulative_completed_value: Num,
    origin: &'static str,
    current_period_value: Option<Num>,
}

#[derive(Serialize)]
struct Suggested<'a> {
    claim_id: &'a str,
    contract_id: &'a str,
    currency: &'a str,
    items: Vec<Item<'a>>,
    skipped_unlinked: usize,
    skipped_no_progress: usize,
    skipped_foreign_currency: usize,
    gross: Num,
    retention: Num,
    prior_claims_total: Num,
    net_due: Num,
}

/// Python's `min(first, second)`.
fn least(first: Num, second: Num) -> Result<Num, Stop> {
    Ok(if second.compare(first)? == Ordering::Less { second } else { first })
}

/// Python's `max(first, 0)`.
fn floored(value: Num) -> Num {
    if value.is_negative() { ZERO } else { value }
}

/// A percentage from 0 to 100 in a JSON field, `None` for anything else.
fn percent(value: Option<&Value>) -> Result<Option<Num>, Stop> {
    let read = match value {
        Some(Value::String(text)) => Num::read(text)?,
        Some(Value::Number(number)) => Num::read(&number.to_string())?,
        _ => None,
    };
    let Some(read) = read.filter(|read| !read.is_negative()) else { return Ok(None) };
    Ok((read.compare(Num::HUNDRED)? != Ordering::Greater).then_some(read))
}

fn json(text: Option<&str>) -> Result<Value, Stop> {
    serde_json::from_str(text.unwrap_or("null")).map_err(|_| Stop::Forward("a JSON column with something else in it"))
}

fn add(sums: &mut HashMap<String, Num>, line: &str, amount: Num) -> Result<(), Stop> {
    let sum = sums.entry(line.to_owned()).or_insert(ZERO);
    *sum = sum.plus(amount)?;
    Ok(())
}

impl Scheduled {
    fn item(&self, origin: &'static str) -> Item<'_> {
        Item {
            contract_line_id: &self.id.0,
            contract_line_code: self.code.as_deref().unwrap_or_default(),
            contract_line_description: self.description.as_deref().unwrap_or_default(),
            boq_position_id: (),
            unit: self.unit.as_deref(),
            contract_quantity: self.quantity,
            contract_line_value: self.total,
            observed_pct: ZERO,
            period_label: (),
            recorded_at: (),
            period_completed_qty: ZERO,
            period_completed_value: ZERO,
            cumulative_completed_value: ZERO,
            origin,
            current_period_value: None,
        }
    }

    /// What the firms were approved for on this line, in this period and to date.
    fn from_subcontracts(&self, period: Num, to_date: Num) -> Result<Item<'_>, Stop> {
        let mut item = self.item("subcontract");
        item.period_completed_value = period;
        item.cumulative_completed_value = to_date;
        if self.total.is_positive() {
            let billed = least(period, self.total)?;
            item.period_completed_value = billed;
            item.cumulative_completed_value = least(to_date, self.total)?;
            item.observed_pct = to_date.over(self.total)?.times(Num::HUNDRED)?;
            item.period_completed_qty = self.quantity.times(billed)?.over(self.total)?.round_even(4)?;
        }
        item.observed_pct = least(floored(item.observed_pct), Num::HUNDRED)?.round_even(4)?;
        Ok(item)
    }
}

/// `contract_retention_cap` under the latest schedule with tiers.
async fn cap(ctx: &Ctx, contract: &Contract) -> Result<Option<Num>, Stop> {
    let terms = json(contract.terms.as_deref())?;
    let agreed = percent(terms.get("payment_terms").and_then(|terms| terms.get("retention_cap_percent")))?;
    let rules: Vec<Option<String>> = sqlx::query_scalar(
        "SELECT accrual_rule::text FROM oe_contracts_retention_schedule WHERE contract_id = $1 \
          ORDER BY created_at DESC",
    )
    .bind(&contract.id.0)
    .fetch_all(&ctx.pool)
    .await?;
    let tiered = |rule: &Value| rule.get("tiers").is_some_and(oe_core::json::truthy);
    let rules = rules.iter().map(|rule| json(rule.as_deref())).collect::<Result<Vec<Value>, Stop>>()?;
    let Some(rule) = rules.into_iter().find(tiered) else { return Ok(agreed) };
    let policy = policy_from_rule(Some(&rule), contract.retention)?;
    Ok(if rule.get("cap").is_none_or(Value::is_null) && agreed.is_some() {
        agreed
    } else {
        policy.cap_percent_of_contract_sum
    })
}

/// The VAT the retention is measured with, `None` on the net.
async fn basis(ctx: &Ctx, contract: &Contract) -> Result<Option<Num>, Stop> {
    let metadata = json(contract.metadata.as_deref())?;
    let invoice = metadata.get("einvoice");
    let Some(vat) = percent(invoice.and_then(|invoice| invoice.get("vat_rate")))? else { return Ok(None) };
    let (country, issued): (Option<String>, bool) = sqlx::query_as(
        "SELECT (SELECT country_code FROM oe_projects_project WHERE id = $1), \
                EXISTS (SELECT FROM oe_contracts_progress_claim \
                         WHERE contract_id = $2 AND status NOT IN ('draft', 'rejected'))",
    )
    .bind(&contract.project_id.0)
    .bind(&contract.id.0)
    .fetch_one(&ctx.pool)
    .await?;
    // `COUNTRY_RETENTION_BASIS`: the only country that measures on the gross.
    if code(country.as_deref()) != "DE" {
        return Ok(None);
    }
    let recorded = metadata.get("retention_basis").and_then(Value::as_str);
    Ok((recorded == Some("gross") || (recorded != Some("net") && !issued)).then_some(vat))
}

async fn suggest(ctx: Ctx, user: Principal) -> Outcome {
    let claim = ctx.id("claim_id")?;
    let found: Option<(String, Option<String>)> =
        sqlx::query_as("SELECT contract_id, currency FROM oe_contracts_progress_claim WHERE id = $1")
            .bind(claim)
            .fetch_optional(&ctx.pool)
            .await?;
    let (contract, currency) = found.ok_or_else(|| missing("Progress claim not found"))?;
    let contract: Option<Contract> = sqlx::query_as(
        "SELECT id, project_id, currency, total_value::text AS total, retention_percent::text AS retention, \
                terms::text AS terms, metadata::text AS metadata \
           FROM oe_contracts_contract WHERE id = $1",
    )
    .bind(&contract)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let contract = contract.ok_or_else(|| missing("Contract not found"))?;
    of_project(&ctx, &user, &contract.project_id.0).await?;
    let own_currency =
        currency.filter(|text| !text.is_empty()).or_else(|| contract.currency.clone()).unwrap_or_default();
    let currency = own_currency.to_uppercase();

    // The claims in billing order, without the rejected ones.
    let claims: Vec<(String, Num)> = sqlx::query_as(
        "SELECT id, retention_amount::text FROM oe_contracts_progress_claim \
          WHERE contract_id = $1 AND (status <> 'rejected' OR id = $2) \
          ORDER BY coalesce(period_to, (created_at AT TIME ZONE 'UTC')::date), created_at, claim_number COLLATE \"C\"",
    )
    .bind(&contract.id.0)
    .bind(claim)
    .fetch_all(&ctx.pool)
    .await?;
    let earlier: Vec<&(String, Num)> = claims.iter().take_while(|(id, _)| id != claim).collect();
    let mut accrued = ZERO;
    for (_, held) in &earlier {
        accrued = accrued.plus(*held)?;
    }
    let earlier: Vec<&str> = earlier.iter().map(|(id, _)| id.as_str()).collect();

    let schedule: Vec<Scheduled> = sqlx::query_as(
        "SELECT id, parent_line_id, code, description, unit, quantity::text AS quantity, total_value::text AS total \
           FROM oe_contracts_contract_line WHERE contract_id = $1 ORDER BY order_index, code",
    )
    .bind(&contract.id.0)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    // In the order of the table, as Python reads them.
    let billed: Vec<Billed> = sqlx::query_as(
        "SELECT contract_line_id AS line, period_completed_qty::text AS quantity, \
                period_completed_value::text AS value, period_completed_pct::text AS percent, \
                cumulative_completed_value::text AS cumulative \
           FROM oe_contracts_progress_claim_line WHERE progress_claim_id = $1",
    )
    .bind(claim)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let approved: Vec<Approved> = sqlx::query_as(
        "SELECT p.progress_claim_id = $1 AS now, p.status, p.currency, a.currency AS agreed_currency, \
                coalesce(l.contract_line_id, w.contract_line_id) AS line, l.approved_amount::text AS amount \
           FROM oe_subcontractors_payment_application_line l \
           JOIN oe_subcontractors_payment_application p ON p.id = l.payment_application_id \
           LEFT JOIN oe_subcontractors_agreement a ON a.id = p.agreement_id \
           LEFT JOIN oe_subcontractors_work_package w ON w.id = l.work_package_id \
          WHERE p.progress_claim_id = $1 OR p.progress_claim_id = ANY($2)",
    )
    .bind(claim)
    .bind(&earlier)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;

    let parents: HashSet<&str> =
        schedule.iter().filter_map(|line| Some(line.parent_line_id.as_ref()?.0.as_str())).collect();
    let open: HashSet<&str> =
        schedule.iter().map(|line| line.id.0.as_str()).filter(|line| !parents.contains(line)).collect();
    let (mut period, mut to_date) = (HashMap::new(), HashMap::new());
    let (mut unlinked, mut foreign) = (0, 0);
    let wanted = py_strip(&currency);
    for row in &approved {
        let own = Some(code(row.currency.as_deref())).filter(|own| !own.is_empty());
        let own = own.unwrap_or_else(|| code(row.agreed_currency.as_deref()));
        let other = !own.is_empty() && !wanted.is_empty() && own != wanted;
        let line = row.line.as_ref().map(|line| line.0.as_str()).filter(|line| open.contains(line));
        match line {
            _ if other => foreign += usize::from(row.now),
            _ if !row.now && row.status == "rejected" => {}
            None => unlinked += usize::from(row.now),
            Some(line) => {
                if row.now {
                    add(&mut period, line, row.amount)?;
                }
                add(&mut to_date, line, row.amount)?;
            }
        }
    }

    let mut current = HashMap::new();
    for row in &billed {
        add(&mut current, &row.line.0, row.value)?;
    }
    let mut items = Vec::new();
    for line in &schedule {
        let id = line.id.0.as_str();
        if let Some(period) = period.get(id).filter(|period| period.is_positive()) {
            let mut item = line.from_subcontracts(*period, to_date.get(id).copied().unwrap_or(ZERO))?;
            item.current_period_value = current.get(id).copied();
            items.push(item);
        }
    }
    let mut seen: HashSet<&str> = items.iter().map(|item| item.contract_line_id).collect();
    for row in &billed {
        let id = row.line.0.as_str();
        let Some(line) = schedule.iter().find(|line| line.id.0 == id).filter(|_| seen.insert(id)) else { continue };
        // Of two lines on one line of the schedule Python shows the last, with the sum of both.
        let last = billed.iter().rfind(|row| row.line.0 == id).unwrap_or(row);
        let mut item = line.item("existing");
        item.observed_pct = least(floored(last.percent), Num::HUNDRED)?;
        item.period_completed_qty = last.quantity;
        item.period_completed_value = current.get(id).copied().unwrap_or(ZERO);
        item.cumulative_completed_value = last.cumulative;
        item.current_period_value = current.get(id).copied();
        items.push(item);
    }

    let mut gross = ZERO;
    for item in &items {
        gross = gross.plus(item.period_completed_value)?;
    }
    let (bonded, paid): (bool, Num) = sqlx::query_as(
        "SELECT EXISTS (SELECT FROM oe_guarantees_guarantee WHERE contract_id = $1 \
                           AND guarantee_type = 'retention_bond' AND replaces_cash_retention \
                           AND status IN ('issued', 'extended', 'reduced')), \
                (SELECT coalesce(sum(net_due), 0) FROM oe_contracts_progress_claim \
                  WHERE contract_id = $1 AND status = 'paid')::text",
    )
    .bind(&contract.id.0)
    .fetch_one(&ctx.pool)
    .await?;
    let paid = if paid.is_zero() { ZERO } else { paid };
    let retention = if bonded {
        ZERO
    } else {
        flat_within_cap(Capped {
            gross,
            rate: contract.retention,
            cap_percent: cap(&ctx, &contract).await?,
            contract_sum: contract.total,
            accrued_before: accrued,
            basis_vat: basis(&ctx, &contract).await?,
            currency: &own_currency,
        })?
    };
    Reply::json(&Suggested {
        claim_id: claim,
        contract_id: &contract.id.0,
        currency: &currency,
        items,
        skipped_unlinked: unlinked,
        skipped_no_progress: 0,
        skipped_foreign_currency: foreign,
        gross,
        retention,
        prior_claims_total: paid,
        net_due: floored(gross.minus(retention)?.minus(paid)?),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn num(text: &str) -> Num {
        Num::read(text).ok().flatten().expect("a number")
    }

    #[test]
    fn a_line_is_billed_up_to_its_value() {
        let line = Scheduled {
            id: Id("a".to_owned()),
            parent_line_id: None,
            code: None,
            description: None,
            unit: None,
            quantity: num("30.0000"),
            total: num("900.0000"),
        };
        let shown = |period, to_date| {
            let item = line.from_subcontracts(num(period), num(to_date)).ok().expect("an item");
            [item.observed_pct, item.period_completed_qty, item.period_completed_value].map(|n| n.to_string())
        };
        assert_eq!(shown("100.00", "400.00"), ["44.4444", "3.3333", "100.00"]);
        assert_eq!(shown("1000.00", "1000.00"), ["100.0000", "30.0000", "900.0000"]);
    }
}
