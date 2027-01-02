//! What a contract holds back of its claims: the ledger of it, and the ladder it is held by.
//!
//! A ladder that Python refuses is left to Python, which says what is wrong with it.

use std::cmp::Ordering;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop,
    body::amount,
    num::Num,
    stored::{Record, failed},
};
use serde::Serialize;
use serde_json::Value;

use crate::{
    canonical_event,
    closing::{entries, noted, read, record},
    may_open,
    records::{RELEASES_OF, Release},
    write::MISSING,
};

const LADDER: Stop = Stop::Forward("a ladder of retention that Python has to judge");
const PERCENT: Stop = Stop::Forward("a percentage in another spelling");

pub(crate) fn add(module: Module) -> Module {
    let read = Access::NoProject {
        permission: Some("contracts.read"),
        reason: "the handler checks the project of the contract",
    };
    module
        .get("retention_summary", "/api/v1/contracts/contracts/{contract_id}/retention", read, State::On, summary)
        .get(
            "get_retention_policy",
            "/api/v1/contracts/contracts/{contract_id}/retention/policy",
            read,
            State::On,
            policy,
        )
}

#[derive(sqlx::FromRow)]
struct Contract {
    currency: String,
    percent: Option<String>,
    terms: Option<String>,
    metadata: Option<String>,
    country: Option<String>,
    accrued: String,
    /// A claim has left the contractor and did not come back.
    issued: bool,
}

const CONTRACT: &str = "\
    SELECT t.currency, t.retention_percent::text AS percent, t.terms::text AS terms, t.metadata::text AS metadata, \
           p.country_code AS country, \
           (SELECT COALESCE(sum(c.retention_amount), 0)::text FROM oe_contracts_progress_claim c \
             WHERE c.contract_id = t.id AND c.status IN ('approved', 'certified', 'paid')) AS accrued, \
           EXISTS (SELECT 1 FROM oe_contracts_progress_claim c \
             WHERE c.contract_id = t.id AND c.status NOT IN ('draft', 'rejected')) AS issued \
      FROM oe_contracts_contract t LEFT JOIN oe_projects_project p ON p.id = t.project_id WHERE t.id = $1";

async fn contract(ctx: &Ctx, id: &str) -> Result<Contract, Stop> {
    let row: Option<Contract> = sqlx::query_as(CONTRACT).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    row.ok_or(MISSING)
}

fn blank(value: Option<&Value>) -> bool {
    value.is_none_or(|value| value.is_null() || value.as_str() == Some(""))
}

/// A percentage somebody noted. What is no number, or not between 0 and 100, counts as none.
fn percentage(value: Option<&Value>) -> Result<Option<Num>, Stop> {
    let number = match value {
        Some(number @ (Value::Number(_) | Value::String(_))) if !blank(value) => amount(number).ok_or(PERCENT)?,
        _ => return Ok(None),
    };
    let within = !number.is_negative() && number.compare(Num::new(100, 0))? != Ordering::Greater;
    Ok(within.then_some(number))
}

/// The basis, the VAT in it and the reason, `_retention_basis_and_reason`. Only Germany holds it on the gross.
fn basis(
    country: Option<&str>,
    metadata: &Record,
    issued: bool,
) -> Result<(&'static str, Option<Num>, &'static str), Stop> {
    if !country.is_some_and(|code| code.trim().eq_ignore_ascii_case("DE")) {
        return Ok(("net", None, "country_net"));
    }
    let recorded = metadata.get("retention_basis").and_then(Value::as_str);
    if recorded == Some("net") || (recorded != Some("gross") && issued) {
        return Ok(("net", None, "claims_issued_on_net"));
    }
    let rate = metadata.get("einvoice").and_then(|invoice| invoice.get("vat_rate"));
    Ok(match percentage(rate)? {
        Some(rate) => ("gross", Some(rate), "vat_stated"),
        None => ("net", None, "vat_not_stated"),
    })
}

#[derive(Serialize)]
struct Summary<'a> {
    contract_id: &'a str,
    currency: String,
    accrued: Num,
    released: Num,
    held: Num,
    pending_release: Num,
    available_for_release: Num,
    retention_basis: &'static str,
    retention_basis_vat_percent: Option<Num>,
    retention_basis_reason: &'static str,
    releases: Vec<Release>,
}

const PAID_BACK: &str = "\
    SELECT r.amount::text, r.status = 'billed' AND COALESCE(c.status IN ('approved', 'certified', 'paid'), false) \
      FROM oe_contracts_retention_release r \
      LEFT JOIN oe_contracts_progress_claim c ON c.id = r.progress_claim_id AND c.contract_id = r.contract_id \
     WHERE r.contract_id = $1 AND r.status <> 'void' ORDER BY r.created_at, r.id";

/// `retention_summary`.
async fn summary(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("contract_id")?;
    may_open(&ctx, &user, id).await?;
    let row = contract(&ctx, id).await?;
    let metadata = record(row.metadata.as_deref())?;
    let accrued = read(Some(&row.accrued))?;
    let (mut released, mut pending) = (Num::ZERO, Num::ZERO);
    for entry in entries(metadata.get("retention_releases"))? {
        if let Value::Object(entry) = entry {
            released = released.plus(noted(entry.get("amount_released"))?)?;
        }
    }
    let amounts: Vec<(Option<String>, bool)> =
        sqlx::query_as(PAID_BACK).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    for (amount, paid) in amounts {
        let sum = if paid { &mut released } else { &mut pending };
        *sum = sum.plus(read(amount.as_deref())?)?;
    }
    let held = accrued.minus(released)?;
    let free = held.minus(pending)?;
    let (retention_basis, retention_basis_vat_percent, retention_basis_reason) =
        basis(row.country.as_deref(), &metadata, row.issued)?;
    let mut releases: Vec<Release> = sqlx::query_as(RELEASES_OF).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    releases.iter_mut().try_for_each(|release| canonical_event(&mut release.event))?;
    Reply::json(&Summary {
        contract_id: id,
        currency: row.currency,
        accrued,
        released,
        held,
        pending_release: pending,
        available_for_release: if free.is_negative() { Num::ZERO } else { free },
        retention_basis,
        retention_basis_vat_percent,
        retention_basis_reason,
        releases,
    })
}

#[derive(Serialize)]
struct Tier {
    from_percent_complete: Num,
    rate: Num,
}

#[derive(Serialize)]
struct Ladder {
    source: String,
    tiers: Vec<Tier>,
    tier_mode: String,
    stored_materials_rate: Option<Num>,
    cap_percent_of_contract_sum: Option<Num>,
    statute_reference: Option<String>,
    effective_date: Option<String>,
}

const FLAT: &str = "contract.retention_percent";
const PROSPECTIVE: &str = "prospective";

fn truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(value)) => *value,
        Some(Value::Number(number)) => number.as_f64() != Some(0.0),
        Some(Value::String(text)) => !text.is_empty(),
        Some(Value::Array(items)) => !items.is_empty(),
        Some(Value::Object(fields)) => !fields.is_empty(),
    }
}

fn words(value: Option<&Value>) -> Result<Option<String>, Stop> {
    match value {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(LADDER),
    }
}

fn figure(value: Option<&Value>) -> Result<Option<Num>, Stop> {
    if blank(value) { Ok(None) } else { value.and_then(amount).map(Some).ok_or(LADDER) }
}

/// `policy_from_rule` of a rule that has tiers.
fn ladder(rule: &Record, agreed_cap: Option<Num>) -> Result<Ladder, Stop> {
    let hundred = Num::new(100, 0);
    let mut tiers = Vec::new();
    for tier in rule.get("tiers").and_then(Value::as_array).ok_or(LADDER)? {
        let tier = tier.as_object().ok_or(LADDER)?;
        let from = tier.get("from_percent_complete").map_or(Some(Num::ZERO), amount).ok_or(LADDER)?;
        let rate = tier.get("rate").and_then(amount).ok_or(LADDER)?;
        for number in [from, rate] {
            if number.is_negative() || number.compare(hundred)? == Ordering::Greater {
                return Err(LADDER);
            }
        }
        let mut at = tiers.len();
        for (place, other) in tiers.iter().enumerate() {
            let other: &Tier = other;
            match from.compare(other.from_percent_complete)? {
                Ordering::Equal => return Err(LADDER),
                Ordering::Less => at = at.min(place),
                Ordering::Greater => {}
            }
        }
        tiers.insert(at, Tier { from_percent_complete: from, rate });
    }
    if !tiers.first().is_some_and(|tier| tier.from_percent_complete.is_zero()) {
        return Err(LADDER);
    }
    let tier_mode = match rule.get("tier_mode") {
        mode if !truthy(mode) => PROSPECTIVE.to_owned(),
        Some(Value::String(mode)) if matches!(mode.as_str(), PROSPECTIVE | "recompute") => mode.clone(),
        _ => return Err(LADDER),
    };
    let cap = match rule.get("cap") {
        None | Some(Value::Null) => agreed_cap,
        Some(cap) => figure(cap.get("percent_of_contract_sum"))?,
    };
    let source = if truthy(rule.get("source")) { words(rule.get("source"))? } else { None };
    Ok(Ladder {
        source: source.unwrap_or_else(|| FLAT.to_owned()),
        tiers,
        tier_mode,
        stored_materials_rate: figure(rule.get("stored_materials_rate"))?,
        cap_percent_of_contract_sum: cap,
        statute_reference: words(rule.get("statute_reference"))?,
        effective_date: words(rule.get("effective_date"))?,
    })
}

#[derive(Serialize, sqlx::FromRow)]
struct Lock {
    claim_id: String,
    claim_number: String,
    claim_status: String,
}

#[derive(Serialize)]
struct Policy<'a> {
    contract_id: &'a str,
    retention_schedule_id: Option<String>,
    #[serde(flatten)]
    ladder: Ladder,
    accrual_locked: bool,
    locked_by_claim: Option<Lock>,
    locked_fields: &'static [&'static str],
}

const ACCRUAL: [&str; 5] =
    ["tiers", "tier_mode", "stored_materials_rate", "cap_percent_of_contract_sum", "effective_date"];

const SCHEDULES: &str = "\
    SELECT id, accrual_rule::text, count(*) OVER (PARTITION BY created_at) > 1 \
      FROM oe_contracts_retention_schedule WHERE contract_id = $1 ORDER BY created_at DESC";

/// The first claim in billing order that has left draft and was not taken back.
const LOCK: &str = "\
    SELECT id AS claim_id, claim_number, status AS claim_status FROM oe_contracts_progress_claim \
     WHERE contract_id = $1 AND status NOT IN ('draft', 'rejected') \
     ORDER BY COALESCE(period_to, (created_at AT TIME ZONE 'UTC')::date), created_at, claim_number COLLATE \"C\" LIMIT 1";

/// `retention_policy_view`: the latest schedule that has tiers, else the flat rate of the contract.
async fn policy(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("contract_id")?;
    may_open(&ctx, &user, id).await?;
    let row = contract(&ctx, id).await?;
    let terms = record(row.terms.as_deref())?;
    let agreed_cap = percentage(terms.get("payment_terms").and_then(|terms| terms.get("retention_cap_percent")))?;
    let schedules: Vec<(String, Option<String>, bool)> =
        sqlx::query_as(SCHEDULES).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut found = None;
    for (schedule, rule, several) in schedules {
        let rule: Value = serde_json::from_str(rule.as_deref().unwrap_or("null")).map_err(|_| LADDER)?;
        if let Value::Object(rule) = rule
            && truthy(rule.get("tiers"))
        {
            if several {
                return Err(Stop::Forward("schedules of one moment"));
            }
            found = Some((schedule, ladder(&rule, agreed_cap)?));
            break;
        }
    }
    let (retention_schedule_id, ladder) = if let Some((schedule, ladder)) = found {
        (Some(schedule), ladder)
    } else {
        let rate = read(row.percent.as_deref())?;
        if rate.is_negative() || rate.compare(Num::new(100, 0))? == Ordering::Greater {
            return Err(LADDER);
        }
        let flat = Ladder {
            source: FLAT.to_owned(),
            tiers: vec![Tier { from_percent_complete: Num::ZERO, rate }],
            tier_mode: PROSPECTIVE.to_owned(),
            stored_materials_rate: None,
            cap_percent_of_contract_sum: agreed_cap,
            statute_reference: None,
            effective_date: None,
        };
        (None, flat)
    };
    let lock: Option<Lock> = sqlx::query_as(LOCK).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Policy {
        contract_id: id,
        retention_schedule_id,
        ladder,
        accrual_locked: lock.is_some(),
        locked_fields: if lock.is_some() { &ACCRUAL } else { &[] },
        locked_by_claim: lock,
    })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn read_rule(rule: &Value) -> Option<Ladder> {
        ladder(rule.as_object().expect("an object"), Some(Num::new(5, 0))).ok()
    }

    #[test]
    fn a_ladder_is_put_in_order_and_takes_the_agreed_ceiling_only_where_it_writes_none() {
        let tiers = json!([{"from_percent_complete": "50", "rate": 5.0}, {"rate": "10.00"}]);
        let read = read_rule(&json!({"tiers": tiers, "cap": null})).expect("a ladder");
        assert_eq!(read.tiers.iter().map(|tier| tier.rate.to_string()).collect::<Vec<_>>(), ["10.00", "5.0"]);
        assert_eq!(read.cap_percent_of_contract_sum.map(|cap| cap.to_string()), Some("5".to_owned()));
        assert_eq!(read.source, FLAT);
        let cleared = read_rule(&json!({"tiers": tiers, "cap": {"percent_of_contract_sum": null}}));
        assert!(cleared.expect("a ladder").cap_percent_of_contract_sum.is_none());
    }

    #[test]
    fn a_ladder_python_refuses_is_not_answered() {
        for tiers in [
            json!("10"),
            json!([{"from_percent_complete": 5, "rate": 5}]),
            json!([{"rate": 5}, {"from_percent_complete": "0.0", "rate": 6}]),
            json!([{"rate": 101}]),
            json!([{"rate": null}]),
        ] {
            assert!(read_rule(&json!({"tiers": tiers})).is_none());
        }
        assert!(read_rule(&json!({"tiers": [{"rate": 5}], "tier_mode": "stepped"})).is_none());
    }

    #[test]
    fn only_a_german_contract_that_states_its_vat_is_held_on_the_gross() {
        let stated = json!({"einvoice": {"vat_rate": "19"}});
        let of = |country, metadata: &Value, issued| {
            basis(Some(country), metadata.as_object().expect("an object"), issued).ok().map(|found| (found.0, found.2))
        };
        assert_eq!(of("FR", &stated, false), Some(("net", "country_net")));
        assert_eq!(of(" de", &stated, false), Some(("gross", "vat_stated")));
        assert_eq!(of("DE", &stated, true), Some(("net", "claims_issued_on_net")));
        assert_eq!(of("DE", &json!({"retention_basis": "gross"}), true), Some(("net", "vat_not_stated")));
    }
}
