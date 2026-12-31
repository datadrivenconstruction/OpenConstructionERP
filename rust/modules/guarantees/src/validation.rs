//! The four rules of `validators.py` over the register of a project. Each finding is worded here in
//! English with the numbers in it, as Python does.

use std::collections::{HashMap, HashSet};

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, num::Num, registry::Currencies, stored::failed};
use serde_json::{Map, Value, json};

const ODD: Stop = Stop::Forward("a figure of a guarantee or a contract Rust does not read as Python does");

#[derive(sqlx::FromRow)]
struct Bond {
    id: String,
    reference: String,
    guarantee_type: String,
    direction: String,
    status: String,
    amount: String,
    original_amount: String,
    currency: String,
    percent: Option<String>,
    contract_value: Option<String>,
    expiry: Option<String>,
    auto_extend: bool,
    months: Option<i32>,
    advance: Option<String>,
    recovered: String,
    contract_id: Option<String>,
}

impl Bond {
    fn closed(&self) -> bool {
        matches!(self.status.as_str(), "released" | "called" | "expired")
    }
}

#[derive(sqlx::FromRow)]
struct Contract {
    id: String,
    code: String,
    value: String,
    completion: Option<String>,
    terms: Option<String>,
    payment_due: bool,
    secured: bool,
}

impl Contract {
    fn terms(&self) -> Result<Map<String, Value>, Stop> {
        match self.terms.as_deref().map(serde_json::from_str::<Value>) {
            None | Some(Ok(Value::Null)) => Ok(Map::new()),
            Some(Ok(Value::Object(terms))) => Ok(terms),
            _ => Err(ODD),
        }
    }
}

/// Python's truth of a JSON value.
fn truthy(value: Option<&Value>) -> bool {
    value.is_some_and(crate::truthy)
}

fn number(written: &str) -> Result<Num, Stop> {
    Num::read(written)?.ok_or(ODD)
}

/// `format(amount, ",.2f")` and the currency.
fn money(amount: Num, currency: &str) -> Result<String, Stop> {
    let written = amount.round_even(2)?.to_string();
    let (sign, bare) = written.strip_prefix('-').map_or(("", written.as_str()), |bare| ("-", bare));
    let (whole, part) = bare.split_once('.').ok_or(ODD)?;
    let mut grouped = String::new();
    for (at, digit) in whole.chars().enumerate() {
        if at > 0 && (whole.len() - at) % 3 == 0 {
            grouped.push(',');
        }
        grouped.push(digit);
    }
    Ok(format!("{sign}{grouped}.{part} {currency}").trim().to_owned())
}

struct Rules {
    found: Vec<Value>,
}

impl Rules {
    fn add(&mut self, rule: &str, severity: &str, message: String, element: &str, details: Value) {
        self.found.push(json!({
            "rule_id": format!("guarantees.{rule}"),
            "severity": severity,
            "message": message,
            "element_ref": element,
            "details": details,
        }));
    }
}

pub(crate) async fn project(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    Reply::json(&json!({"project_id": project, "findings": findings(&ctx, project).await?}))
}

/// What the rules say about every guarantee and contract of a project.
pub(crate) async fn findings(ctx: &Ctx, project: &str) -> Result<Vec<Value>, Stop> {
    let bonds: Vec<Bond> = sqlx::query_as(
        "SELECT id, reference, guarantee_type, direction, status, amount::text AS amount, \
                original_amount::text AS original_amount, currency, percent_of_contract::text AS percent, \
                contract_value::text AS contract_value, expiry_date::text AS expiry, auto_extend, \
                defects_period_months AS months, advance_amount::text AS advance, \
                advance_recovered::text AS recovered, contract_id \
           FROM oe_guarantees_guarantee WHERE project_id = $1 ORDER BY expiry_date ASC NULLS LAST, reference",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let contracts: Vec<Contract> = sqlx::query_as(
        "SELECT c.id, c.code, c.total_value::text AS value, c.end_date::text AS completion, c.terms::text AS terms, \
                EXISTS (SELECT 1 FROM oe_contracts_progress_claim p \
                         WHERE p.contract_id = c.id AND p.status <> 'draft') AS payment_due, \
                EXISTS (SELECT 1 FROM oe_contracts_security s \
                         WHERE s.contract_id = c.id AND s.security_type = 'performance_bond') AS secured \
           FROM oe_contracts_contract c \
          WHERE c.project_id = $1 AND coalesce(c.counterparty_type, '') <> 'subcontractor'",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let by_id: HashMap<&str, &Contract> = contracts.iter().map(|c| (c.id.as_str(), c)).collect();
    let of = |bond: &Bond| bond.contract_id.as_deref().and_then(|id| by_id.get(id).copied());
    let currencies = ctx.registry::<Currencies>(Currencies::FILE)?;
    ctx.state.runs_as_shipped("guarantees")?;
    let mut rules = Rules { found: Vec::new() };

    let live: HashSet<&str> = bonds
        .iter()
        .filter(|bond| bond.guarantee_type == "performance_bond" && bond.direction == "given")
        .filter(|bond| matches!(bond.status.as_str(), "issued" | "extended" | "reduced"))
        .filter_map(|bond| bond.contract_id.as_deref())
        .collect();
    for contract in &contracts {
        let required = contract.secured || truthy(contract.terms()?.get("performance_security_required"));
        if !required || !contract.payment_due || live.contains(contract.id.as_str()) {
            continue;
        }
        let named = if contract.code.is_empty() { &contract.id } else { &contract.code };
        let message = format!(
            "Contract {named} has an interim payment due or made but no issued performance bond is on the register."
        );
        let details = json!({"contract_id": contract.id});
        rules.add("performance_bond_before_first_payment", "error", message, named, details);
    }

    for bond in &bonds {
        let lasting = matches!(bond.guarantee_type.as_str(), "performance_bond" | "retention_bond" | "warranty_bond");
        if !lasting || bond.closed() {
            continue;
        }
        let Some((contract, expiry)) = of(bond).zip(bond.expiry.as_deref()) else { continue };
        let Some(completion) = contract.completion.as_deref().filter(|day| !day.is_empty()) else { continue };
        if oe_core::text::day(completion).is_none() {
            return Err(ODD);
        }
        let months = match bond.months {
            Some(months) => i64::from(months),
            None => {
                let terms = contract.terms()?;
                let named = terms.get("defects_period_months").filter(|v| truthy(Some(v)));
                match named.or_else(|| terms.get("dlp_months")) {
                    None | Some(Value::Null) => 0,
                    Some(value) => value.as_i64().filter(|months| (0..=1200).contains(months)).ok_or(ODD)?,
                }
            }
        };
        let (needed, short, days): (String, bool, i32) = sqlx::query_as(
            "SELECT n.day::text, $3::date < n.day, n.day - $3::date \
               FROM (SELECT ($1::date + make_interval(months => $2::int))::date AS day) n",
        )
        .bind(completion)
        .bind(i32::try_from(months).map_err(|_| ODD)?)
        .bind(expiry)
        .fetch_one(&ctx.pool)
        .await?;
        if !short || bond.auto_extend {
            continue;
        }
        let message = format!(
            "{} expires on {expiry}, {days} days before completion plus the defects period ends on {needed}.",
            bond.reference
        );
        let details = json!({"guarantee_id": bond.id, "expiry_date": expiry, "required_until": needed});
        rules.add("expiry_covers_defects_period", "warning", message, &bond.reference, details);
    }

    for bond in &bonds {
        let Some(advance) = bond.advance.as_deref() else { continue };
        if bond.guarantee_type != "advance_payment" || bond.closed() {
            continue;
        }
        // `max` keeps the difference when it is zero, with its decimals.
        let left = number(advance)?.minus(number(&bond.recovered)?)?;
        let left = if left.is_negative() && !left.is_zero() { Num::ZERO } else { left };
        let amount = number(&bond.amount)?;
        let amount = if amount.is_zero() { Num::ZERO } else { amount };
        if amount.compare(left)?.is_ge() {
            continue;
        }
        let message = format!(
            "{} is worth {} but {} of the advance is still to be recovered.",
            bond.reference,
            money(amount, &bond.currency)?,
            money(left, &bond.currency)?
        );
        let details =
            json!({"guarantee_id": bond.id, "amount": amount.to_string(), "outstanding_advance": left.to_string()});
        rules.add("advance_covers_outstanding", "error", message, &bond.reference, details);
    }

    for bond in &bonds {
        if bond.guarantee_type == "advance_payment" && bond.status == "reduced" {
            continue;
        }
        let value = bond.contract_value.as_deref().or_else(|| of(bond).map(|c| c.value.as_str()));
        let (Some(percent), Some(value)) = (bond.percent.as_deref(), value) else { continue };
        let (rate, value) = (number(percent)?, number(value)?);
        if !value.is_positive() {
            continue;
        }
        let places = currencies.minor_units(&bond.currency);
        let expected = value.times(rate)?.over(Num::HUNDRED)?.round(places)?;
        let mut amount = number(&bond.original_amount)?;
        if amount.is_zero() {
            amount = number(&bond.amount)?;
        }
        let share = expected.times(Num::new(5, 3))?;
        let quantum = Num::new(1, places);
        let tolerance = if share.compare(quantum)?.is_gt() { share } else { quantum };
        if amount.minus(expected)?.abs().compare(tolerance)?.is_le() {
            continue;
        }
        let message = format!(
            "{} is {}, but {percent}% of the contract value {} is {}.",
            bond.reference,
            money(amount, &bond.currency)?,
            money(value, &bond.currency)?,
            money(expected, &bond.currency)?
        );
        let details = json!({"guarantee_id": bond.id, "expected_amount": expected.to_string()});
        rules.add("amount_matches_contract_percent", "warning", message, &bond.reference, details);
    }

    Ok(rules.found)
}
