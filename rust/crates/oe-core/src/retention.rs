//! Retention held on a contract, without a database. Python is `contracts/retention.py`; a rule or a
//! figure it would refuse is left to Python, which says why.
//!
//! Amounts are rounded to the minor unit of the currency handed in (two places without one). Python
//! leaves the currency out in the tiers and in the rate of a line, so those keep two places.

use std::cmp::Ordering;

use serde_json::Value;

use crate::{
    Stop,
    bill::{minor_units, shown},
    json::truthy,
    num::Num,
    text::py_strip,
};

const REFUSED: Stop = Stop::Forward("a retention rule or figure that Python refuses");
const RATE_PLACES: u32 = 4;

const ALIASES: [(&str, &str); 8] = [
    ("practical_completion", "substantial_completion"),
    ("handover", "substantial_completion"),
    ("taking_over", "substantial_completion"),
    ("completion", "substantial_completion"),
    ("final_account", "final_completion"),
    ("punch_list_complete", "final_completion"),
    ("performance_certificate", "defects_period_end"),
    ("defects_liability_end", "defects_period_end"),
];

/// Python's `max(value, ZERO)`, which keeps the value when the two are equal.
fn floored(value: Num) -> Result<Num, Stop> {
    Ok(if value.compare(Num::ZERO)? == Ordering::Less { Num::ZERO } else { value })
}

/// Python's `min(first, second)`.
fn least(first: Num, second: Num) -> Result<Num, Stop> {
    Ok(if second.compare(first)? == Ordering::Less { second } else { first })
}

/// Python's `value or 0`: a zero loses its decimals.
fn or_zero(value: Num) -> Num {
    if value.is_zero() { Num::ZERO } else { value }
}

fn percent_of(amount: Num, rate: Num) -> Result<Num, Stop> {
    amount.times(rate)?.over(Num::HUNDRED)
}

fn cents(value: Num, currency: &str) -> Result<Num, Stop> {
    value.round(minor_units(currency))
}

/// `_decimal` of a value of a stored rule.
fn number(value: &Value) -> Result<Num, Stop> {
    match value {
        Value::String(_) | Value::Number(_) => Num::read(&shown(value)?)?.ok_or(REFUSED),
        _ => Err(REFUSED),
    }
}

/// A figure of a rule that may be left out, as nothing or as an empty text.
fn optional(value: Option<&Value>) -> Result<Option<Num>, Stop> {
    match value {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) if text.is_empty() => Ok(None),
        Some(value) => number(value).map(Some),
    }
}

/// The canonical name of a release event.
pub fn release_event(event: &str) -> String {
    let key = py_strip(event).to_lowercase();
    ALIASES.iter().find(|(alias, _)| *alias == key).map_or(key, |(_, name)| (*name).to_owned())
}

/// What is retained on top of an amount where retention is on the figure with VAT.
pub fn on_basis(amount: Num, basis_vat: Option<Num>, currency: &str) -> Result<Num, Stop> {
    let amount = or_zero(amount);
    match basis_vat.filter(|rate| !rate.is_zero()) {
        Some(rate) => amount.plus(cents(percent_of(amount, rate)?, currency)?),
        None => Ok(amount),
    }
}

#[derive(Debug, Clone, Copy)]
pub struct Tier {
    pub from_percent_complete: Num,
    pub rate: Num,
}

#[derive(Debug, Clone)]
pub struct Policy {
    /// Never empty; the first starts at 0 percent.
    pub tiers: Vec<Tier>,
    /// A tier reached applies to all the work, not only to the work above its threshold.
    pub recompute: bool,
    pub stored_materials_rate: Option<Num>,
    pub cap_percent_of_contract_sum: Option<Num>,
    pub source: String,
    pub statute_reference: Value,
    pub effective_date: Value,
}

/// The single rate of a contract.
pub fn flat(rate: Num) -> Policy {
    Policy {
        tiers: vec![Tier { from_percent_complete: Num::ZERO, rate: or_zero(rate) }],
        recompute: false,
        stored_materials_rate: None,
        cap_percent_of_contract_sum: None,
        source: "contract.retention_percent".into(),
        statute_reference: Value::Null,
        effective_date: Value::Null,
    }
}

/// The policy a stored accrual rule names, else the rate of the contract.
pub fn policy_from_rule(rule: Option<&Value>, fallback_rate: Num) -> Result<Policy, Stop> {
    let Some(rule) = rule.filter(|rule| truthy(rule)) else { return Ok(flat(fallback_rate)) };
    let rule = rule.as_object().ok_or(REFUSED)?;
    let Some(declared) = rule.get("tiers").filter(|tiers| truthy(tiers)) else { return Ok(flat(fallback_rate)) };
    let mut tiers = Vec::new();
    for tier in declared.as_array().ok_or(REFUSED)? {
        let tier = tier.as_object().ok_or(REFUSED)?;
        let from_percent_complete = tier.get("from_percent_complete").map_or(Ok(Num::ZERO), number)?;
        let rate = number(tier.get("rate").unwrap_or(&Value::Null))?;
        tiers.push(Tier { from_percent_complete, rate });
    }
    tiers.sort_by(|a, b| a.from_percent_complete.compare(b.from_percent_complete).unwrap_or(Ordering::Equal));
    if !tiers[0].from_percent_complete.is_zero() {
        return Err(REFUSED);
    }
    for pair in tiers.windows(2) {
        if pair[0].from_percent_complete.compare(pair[1].from_percent_complete)? != Ordering::Less {
            return Err(REFUSED);
        }
    }
    for tier in &tiers {
        if tier.rate.compare(Num::ZERO)? == Ordering::Less || tier.rate.compare(Num::HUNDRED)? == Ordering::Greater {
            return Err(REFUSED);
        }
    }
    let recompute = match rule.get("tier_mode").filter(|mode| truthy(mode)) {
        None => false,
        Some(Value::String(mode)) if mode == "prospective" => false,
        Some(Value::String(mode)) if mode == "recompute" => true,
        Some(_) => return Err(REFUSED),
    };
    let cap = rule.get("cap").and_then(Value::as_object).and_then(|cap| cap.get("percent_of_contract_sum"));
    let source = match rule.get("source").filter(|source| truthy(source)) {
        Some(source) => shown(source)?.into_owned(),
        None => String::new(),
    };
    Ok(Policy {
        tiers,
        recompute,
        stored_materials_rate: optional(rule.get("stored_materials_rate"))?,
        cap_percent_of_contract_sum: optional(cap)?,
        source,
        statute_reference: rule.get("statute_reference").cloned().unwrap_or_default(),
        effective_date: rule.get("effective_date").cloned().unwrap_or_default(),
    })
}

impl Policy {
    /// The rate of the last tier the work has reached.
    pub fn rate_at(&self, percent_complete: Num) -> Result<Num, Stop> {
        let mut rate = self.tiers[0].rate;
        for tier in &self.tiers {
            if percent_complete.compare(tier.from_percent_complete)? != Ordering::Less {
                rate = tier.rate;
            }
        }
        Ok(rate)
    }
}

pub fn percent_complete(completed: Num, contract_sum: Num) -> Result<Num, Stop> {
    if !contract_sum.is_positive() {
        return Ok(Num::ZERO);
    }
    completed.over(contract_sum)?.times(Num::HUNDRED)
}

/// Retention on the work done, unrounded.
pub fn work_retention(completed: Num, contract_sum: Num, policy: &Policy, basis_vat: Option<Num>) -> Result<Num, Stop> {
    let completed = floored(completed)?;
    if policy.recompute || policy.tiers.len() == 1 || !contract_sum.is_positive() {
        let base = on_basis(completed, basis_vat, "")?;
        return percent_of(base, policy.rate_at(percent_complete(completed, contract_sum)?)?);
    }
    if let Some(vat) = basis_vat {
        let on_net = work_retention(completed, contract_sum, policy, None)?;
        return on_net.plus(percent_of(on_net, vat)?);
    }
    let mut held = Num::ZERO;
    for (index, tier) in policy.tiers.iter().enumerate() {
        let start = percent_of(contract_sum, tier.from_percent_complete)?;
        if completed.compare(start)? != Ordering::Greater {
            break;
        }
        let end = match policy.tiers.get(index + 1) {
            Some(next) => least(completed, percent_of(contract_sum, next.from_percent_complete)?)?,
            None => completed,
        };
        held = held.plus(percent_of(end.minus(start)?, tier.rate)?)?;
    }
    Ok(held)
}

fn sum(values: impl IntoIterator<Item = Num>) -> Result<Num, Stop> {
    values.into_iter().try_fold(Num::ZERO, Num::plus)
}

/// `total` shared by weight, in minor units that add up to it: the largest remainders get the rest.
pub fn allocate(total: Num, weights: &[Num], currency: &str) -> Result<Vec<Num>, Stop> {
    let places = minor_units(currency);
    let total = total.round(places)?;
    let mut shares = vec![Num::ZERO; weights.len()];
    let positive: Vec<usize> = (0..weights.len()).filter(|index| weights[*index].is_positive()).collect();
    let weight_sum = sum(positive.iter().map(|index| weights[*index]))?;
    if total.is_negative() || weight_sum.is_zero() && !total.is_zero() {
        return Err(REFUSED);
    }
    if weight_sum.is_zero() {
        return Ok(shares);
    }
    let mut remainders = Vec::with_capacity(positive.len());
    for index in positive {
        let exact = total.times(weights[index])?.over(weight_sum)?;
        shares[index] = exact.round_down(places)?;
        remainders.push((exact.minus(shares[index])?, index));
    }
    let quantum = Num::new(1, places);
    let left = total.minus(sum(shares.iter().copied())?)?.over(quantum)?.round_down(0)?;
    let left: usize = left.to_string().parse().map_err(|_| REFUSED)?;
    // Stable, so equal remainders stay in the order of the lines.
    remainders.sort_by(|a, b| b.0.compare(a.0).unwrap_or(Ordering::Equal));
    for (_, index) in remainders.into_iter().take(left) {
        shares[index] = shares[index].plus(quantum)?;
    }
    Ok(shares)
}

/// Work done and materials stored of one line. Lines go in the order of the claim, those with only
/// stored materials last.
#[derive(Debug, Clone, Copy, Default)]
pub struct Valued {
    pub completed: Num,
    pub stored: Num,
}

#[derive(Debug, Clone, Copy)]
pub struct Held {
    pub work: Num,
    pub stored: Num,
    /// Percent, four places.
    pub rate: Num,
}

#[derive(Debug, Clone)]
pub struct Position {
    pub completed_to_date: Num,
    pub stored_to_date: Num,
    pub percent_complete: Num,
    pub rate_now: Num,
    pub work: Num,
    pub stored: Num,
    pub capped: bool,
    pub lines: Vec<Held>,
    pub basis_vat: Option<Num>,
    pub currency: String,
}

impl Position {
    pub fn total(&self) -> Result<Num, Stop> {
        self.work.plus(self.stored)
    }
}

fn line_rate(held: Num, base: Num, basis_vat: Option<Num>) -> Result<Num, Stop> {
    let measured = on_basis(base, basis_vat, "")?;
    if !measured.is_positive() {
        return Ok(Num::ZERO);
    }
    held.over(measured)?.times(Num::HUNDRED)?.round(RATE_PLACES)
}

fn held_lines(lines: &[Valued], work: &[Num], stored: &[Num], vat: Option<Num>) -> Result<Vec<Held>, Stop> {
    let mut held = Vec::with_capacity(lines.len());
    for (index, line) in lines.iter().enumerate() {
        let base = floored(line.completed)?.plus(floored(line.stored)?)?;
        let rate = line_rate(work[index].plus(stored[index])?, base, vat)?;
        held.push(Held { work: work[index], stored: stored[index], rate });
    }
    Ok(held)
}

fn columns(lines: &[Valued]) -> Result<(Vec<Num>, Vec<Num>), Stop> {
    let completed: Vec<Num> = lines.iter().map(|line| or_zero(line.completed)).collect();
    let stored: Vec<Num> = lines.iter().map(|line| floored(or_zero(line.stored))).collect::<Result<_, _>>()?;
    Ok((completed, stored))
}

/// What the policy requires to be held on the lines to date.
pub fn compute(
    lines: &[Valued],
    contract_sum: Num,
    policy: &Policy,
    currency: &str,
    basis_vat: Option<Num>,
) -> Result<Position, Stop> {
    let total_sum = or_zero(contract_sum);
    let (completed, stored) = columns(lines)?;
    let completed_total = floored(sum(completed.iter().copied())?)?;
    let stored_total = sum(stored.iter().copied())?;
    let percent = percent_complete(completed_total, total_sum)?;
    let rate_now = policy.rate_at(percent)?;
    let mut work = cents(work_retention(completed_total, total_sum, policy, basis_vat)?, currency)?;
    let stored_rate = policy.stored_materials_rate.unwrap_or(rate_now);
    let measured = on_basis(stored_total, basis_vat, currency)?;
    let mut on_stored = cents(percent_of(measured, stored_rate)?, currency)?;
    let mut capped = false;
    if let Some(cap_percent) = policy.cap_percent_of_contract_sum.filter(|_| total_sum.is_positive()) {
        let cap = cents(percent_of(on_basis(total_sum, basis_vat, currency)?, cap_percent)?, currency)?;
        if work.plus(on_stored)?.compare(cap)? == Ordering::Greater {
            capped = true;
            work = least(work, cap)?;
            on_stored = least(on_stored, cap.minus(work)?)?;
        }
    }
    let work_shares = allocate(work, &completed, currency)?;
    let stored_shares = allocate(on_stored, &stored, currency)?;
    Ok(Position {
        completed_to_date: completed_total,
        stored_to_date: stored_total,
        percent_complete: percent.round(RATE_PLACES)?,
        rate_now,
        work,
        stored: on_stored,
        capped,
        lines: held_lines(lines, &work_shares, &stored_shares, basis_vat)?,
        basis_vat,
        currency: currency.to_owned(),
    })
}

/// The retention a progress claim carries.
#[derive(Debug, Clone)]
pub struct Claim {
    pub accrual: Num,
    pub held: Num,
    pub held_on_work: Num,
    pub held_on_stored: Num,
    pub completed_stored_to_date: Num,
    pub lines: Vec<Held>,
    pub accrued_to_date: Num,
    pub released_to_date: Num,
}

/// The claim over a position: `lines` are those the position was computed from.
pub fn claim(position: &Position, lines: &[Valued], accrued_before: Num, released_to_date: Num) -> Result<Claim, Stop> {
    let currency = position.currency.as_str();
    let places = minor_units(currency);
    let (before, released) = (or_zero(accrued_before), or_zero(released_to_date));
    let accrual = floored(position.total()?.minus(before)?)?.round_down(places)?;
    let held = cents(floored(before.plus(accrual)?.minus(released)?)?, currency)?;
    let on_stored = least(position.stored, held)?;
    let on_work = held.minus(on_stored)?;
    let (completed, stored) = columns(lines)?;
    let mut weights = completed.clone();
    let none_positive = |weights: &[Num]| !weights.iter().any(|weight| weight.is_positive());
    if on_work.is_positive() && none_positive(&weights) {
        weights = Vec::with_capacity(lines.len());
        for (completed, stored) in completed.iter().zip(&stored) {
            weights.push(floored(*completed)?.plus(*stored)?);
        }
    }
    if on_work.is_positive() && none_positive(&weights) {
        weights = vec![Num::ONE; lines.len()];
    }
    let (work_shares, stored_shares) = if lines.is_empty() {
        (Vec::new(), Vec::new())
    } else {
        (allocate(on_work, &weights, currency)?, allocate(on_stored, &stored, currency)?)
    };
    let done = sum(completed.iter().copied())?.plus(sum(stored.iter().copied())?)?;
    Ok(Claim {
        accrual,
        held,
        held_on_work: on_work,
        held_on_stored: on_stored,
        completed_stored_to_date: cents(done, currency)?,
        lines: held_lines(lines, &work_shares, &stored_shares, position.basis_vat)?,
        accrued_to_date: cents(before.plus(accrual)?, currency)?,
        released_to_date: cents(released, currency)?,
    })
}

/// The figures a flat rate with a ceiling is worked out from.
#[derive(Debug, Clone, Copy)]
pub struct Capped<'a> {
    pub gross: Num,
    pub rate: Num,
    pub cap_percent: Option<Num>,
    pub contract_sum: Num,
    pub accrued_before: Num,
    pub basis_vat: Option<Num>,
    pub currency: &'a str,
}

/// `flat_retention_within_cap`: the rate on this claim, limited to what is left under the ceiling.
pub fn flat_within_cap(of: Capped<'_>) -> Result<Num, Stop> {
    let base = on_basis(of.gross, of.basis_vat, of.currency)?;
    let retention = cents(percent_of(base, of.rate)?, of.currency)?;
    let Some(cap_percent) = of.cap_percent else { return Ok(retention) };
    if !retention.is_positive() || !of.contract_sum.is_positive() {
        return Ok(retention);
    }
    let ceiling = on_basis(of.contract_sum, of.basis_vat, of.currency)?;
    let ceiling = cents(percent_of(ceiling, cap_percent)?, of.currency)?;
    let room = floored(ceiling.minus(floored(of.accrued_before)?)?)?.round_down(minor_units(of.currency))?;
    least(retention, room)
}

/// What a lower rate frees of what is held, when a tier reached applies to all the work.
pub fn step_down(
    policy: &Policy,
    held_before: Num,
    required_now: Num,
    rate_before: Num,
    rate_now: Num,
    currency: &str,
) -> Result<Num, Stop> {
    if !policy.recompute || or_zero(rate_now).compare(or_zero(rate_before))? != Ordering::Less {
        return Ok(Num::ZERO);
    }
    floored(cents(or_zero(held_before).minus(or_zero(required_now))?, currency)?)
}

/// What one release event pays out of retention held.
#[derive(Debug, Clone)]
pub struct Release {
    pub event: String,
    pub held: Num,
    pub percent_of_held: Option<Num>,
    pub withheld_for_open_items: Num,
    pub amount: Num,
    pub remaining: Num,
    pub required_documents: Vec<Value>,
    pub required_documents_when_bonded: Vec<Value>,
    pub statute_reference: Value,
}

/// `plan_release`. `amount` is one a person sized by hand; without it the rule names the percentage.
pub fn plan_release(
    held: Num,
    event: &str,
    release_rule: Option<&Value>,
    open_items_value: Num,
    amount: Option<Num>,
    currency: &str,
) -> Result<Release, Stop> {
    let event = release_event(event);
    let mut spec = None;
    if let Some(rule) = release_rule.filter(|rule| truthy(rule)) {
        let entries = rule.as_object().ok_or(REFUSED)?.get("events").filter(|entries| truthy(entries));
        if let Some(entries) = entries {
            for entry in entries.as_array().ok_or(REFUSED)? {
                let entry = entry.as_object().ok_or(REFUSED)?;
                let named = match entry.get("event") {
                    None | Some(Value::Null) => "",
                    Some(Value::String(named)) => named,
                    Some(_) => return Err(REFUSED),
                };
                if release_event(named) == event {
                    spec = Some(entry);
                    break;
                }
            }
        }
    }
    let field = |name: &str| spec.and_then(|spec| spec.get(name));
    let held_now = floored(or_zero(held))?;
    let (mut percent, mut withheld) = (None, Num::ZERO);
    let gross = match amount {
        Some(amount) => amount,
        None => {
            let named = optional(field("release_percent_of_held"))?.ok_or(REFUSED)?;
            let share = least(floored(named)?, Num::HUNDRED)?;
            percent = Some(share);
            let open = floored(or_zero(open_items_value))?;
            // The policy shape writes the multiplier flat, the pack shape nests it.
            let multiplier = match field("open_items_withholding").and_then(Value::as_object) {
                Some(nested) => optional(nested.get("multiplier"))?,
                None => optional(field("withhold_open_items_multiplier"))?,
            };
            withheld = cents(open.times(multiplier.unwrap_or(Num::ONE))?, currency)?;
            percent_of(held_now, share)?
        }
    };
    let held = cents(held_now, currency)?;
    let released = least(floored(cents(gross, currency)?.minus(withheld)?)?, held)?;
    let documents = |name: &str| match field(name).filter(|value| truthy(value)) {
        None => Ok(Vec::new()),
        Some(Value::Array(list)) => Ok(list.clone()),
        Some(_) => Err(REFUSED),
    };
    Ok(Release {
        event,
        held,
        percent_of_held: percent,
        withheld_for_open_items: withheld,
        amount: released,
        remaining: held.minus(released)?,
        required_documents: documents("required_documents")?,
        required_documents_when_bonded: documents("required_documents_when_bonded")?,
        statute_reference: field("statute_reference").cloned().unwrap_or_default(),
    })
}

/// Expected values are what `contracts/retention.py` answers for the same claim.
#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    fn lines() -> Vec<Valued> {
        [("333333.33", "0"), ("250000.00", "0"), ("16666.67", "1000.50"), ("0", "999.99")]
            .map(|(completed, stored)| Valued { completed: num(completed), stored: num(stored) })
            .to_vec()
    }

    fn shares(held: &[Held]) -> Vec<String> {
        held.iter().map(|line| format!("{} {} {}", line.work, line.stored, line.rate)).collect()
    }

    fn texts(values: &[Num]) -> Vec<String> {
        values.iter().map(ToString::to_string).collect()
    }

    #[test]
    fn as_python_holds_retention() {
        let rule = |mode: &str| {
            json!({"tiers": [{"from_percent_complete": "50", "rate": "5"}, {"rate": 10}], "tier_mode": mode,
                   "cap": {"percent_of_contract_sum": "7.5"}, "stored_materials_rate": "2.5"})
        };
        let lines = lines();
        for (currency, vat, mode, position, claimed, first) in [
            (
                "EUR",
                None,
                "prospective",
                "600000.00 2000.49 60.0000 55000.00 50.01",
                "15050.00 53815.44 53765.43 50.01 602000.49 55050.01 1234.57",
                "29869.68 0 8.9609",
            ),
            (
                "JPY",
                None,
                "prospective",
                "600000.00 2000.49 60.0000 55000 50",
                "15049 53814 53764 50 602000 55049 1235",
                "29869 0 8.9607",
            ),
            (
                "KWD",
                Some("20"),
                "prospective",
                "600000.00 2000.49 60.0000 66000.000 60.015",
                "26060.010 64825.450 64765.435 60.015 602000.490 66060.015 1234.565",
                "35980.797 0 8.9952",
            ),
            (
                "EUR",
                Some("0"),
                "recompute",
                "600000.00 2000.49 60.0000 30000.00 50.01",
                "0.00 38765.44 38715.43 50.01 602000.49 40000.01 1234.57",
                "21508.57 0 6.4526",
            ),
        ] {
            let policy = policy_from_rule(Some(&rule(mode)), num("3")).unwrap();
            let held = compute(&lines, num("1000000"), &policy, currency, vat.map(num)).unwrap();
            let p = &held;
            let found = texts(&[p.completed_to_date, p.stored_to_date, p.percent_complete, p.work, p.stored]);
            assert_eq!(found.join(" "), position, "{currency} {mode}");
            let c = claim(&held, &lines, num("40000.005"), num("1234.565")).unwrap();
            let found = [c.accrual, c.held, c.held_on_work, c.held_on_stored, c.completed_stored_to_date];
            let found = [texts(&found), texts(&[c.accrued_to_date, c.released_to_date])].concat();
            assert_eq!(found.join(" "), claimed, "{currency} {mode}");
            assert_eq!(shares(&c.lines)[0], first, "{currency} {mode}");
        }
    }

    #[test]
    fn as_python_shares_and_caps() {
        let thirds = allocate(num("100"), &[num("1"), num("1"), num("1"), num("0")], "EUR").unwrap();
        assert_eq!(texts(&thirds), ["33.34", "33.33", "33.33", "0"]);
        for (cap, before, expected) in [
            (None, "0", "12345.68"),
            (Some("5"), "49000", "1000.00"),
            (Some("5"), "60000", "0.00"),
            (Some("5"), "0", "12345.68"),
        ] {
            let of = Capped {
                gross: num("123456.785"),
                rate: num("10"),
                cap_percent: cap.map(num),
                contract_sum: num("1000000"),
                accrued_before: num(before),
                basis_vat: None,
                currency: "EUR",
            };
            assert_eq!(flat_within_cap(of).unwrap().to_string(), expected, "{cap:?} {before}");
        }
        let nothing = compute(&[], Num::ZERO, &flat(Num::ZERO), "", None).unwrap();
        let p = &nothing;
        let found = texts(&[p.completed_to_date, p.stored_to_date, p.percent_complete, p.work, p.stored]);
        assert_eq!(found.join(" "), "0 0 0.0000 0.00 0.00");
    }

    #[test]
    fn as_python_releases() {
        let rule = json!({"events": [{"event": "handover", "release_percent_of_held": 50,
            "open_items_withholding": {"multiplier": "1.5"}, "required_documents": ["waiver"]}]});
        for (held, amount, open, expected) in [
            ("1000.005", None, "100", "1000.01 150.00 350.00 650.01"),
            ("1000", Some("1200"), "0", "1000.00 0 1000.00 0.00"),
            ("100", None, "500", "100.00 750.00 0 100.00"),
        ] {
            let amount = amount.map(num);
            let r = plan_release(num(held), "practical_completion", Some(&rule), num(open), amount, "EUR").unwrap();
            assert_eq!(r.event, "substantial_completion");
            let found = texts(&[r.held, r.withheld_for_open_items, r.amount, r.remaining]);
            assert_eq!(found.join(" "), expected, "{held}");
        }
    }
}
