//! The checks of the rule set `assemblies`, `validators.py` of the module.

use std::{cmp::Ordering, collections::HashSet};

use oe_core::{Fail, Found, RuleSet, Stop, num::Num, text::py_strip};

/// A component as the rules see it, its numbers still as text.
#[derive(Clone)]
pub struct Line {
    pub id: String,
    pub cost_item: Option<String>,
    pub description: String,
    pub factor: String,
    pub unit_cost: String,
}

/// An assembly as it will be after the write.
#[derive(Clone)]
pub struct Judged {
    pub id: String,
    pub code: String,
    pub currency: String,
    pub total_rate: String,
    pub bid_factor: String,
    /// Whether it is about to be placed on a bill.
    pub applied: bool,
    pub lines: Vec<Line>,
}

pub static RULES: RuleSet<Judged> = RuleSet {
    name: "assemblies",
    checks: &[
        ("assemblies.factors_in_range", factors_in_range),
        ("assemblies.bid_factor_plausible", bid_factor_plausible),
        ("assemblies.duplicate_cost_item", duplicate_cost_item),
        ("assemblies.currency_stated", currency_stated),
        ("assemblies.applicable", applicable),
    ],
};

/// The bounds of the factor of a component, those of the bid factor and what is usual for the latter.
const FACTOR: (Num, Num) = (Num::ZERO, Num::new(10, 0));
const BID: (Num, Num) = (Num::new(1, 1), Num::new(10, 0));
const USUAL_BID: (Num, Num) = (Num::new(5, 1), Num::new(2, 0));

/// `to_dec`: a finite number or nothing.
fn read(text: &str) -> Result<Option<Num>, Stop> {
    if text.is_empty() { Ok(None) } else { Num::read(text) }
}

fn within(value: Num, (low, high): (Num, Num)) -> Result<bool, Stop> {
    Ok(value.compare(low)? != Ordering::Less && value.compare(high)? != Ordering::Greater)
}

fn outside(element: &str, field: &str, value: &str, bounds: (Num, Num)) -> Result<Option<Fail>, Stop> {
    let Some(value) = read(value)? else { return Ok(None) };
    if within(value, bounds)? {
        return Ok(None);
    }
    let fail = Fail::new("value_in_range", element).with("field", field).with("value", value);
    Ok(Some(fail.with("low", bounds.0).with("high", bounds.1)))
}

/// The component a finding points at, or the assembly while the component has no id yet.
fn element<'a>(assembly: &'a Judged, line: &'a Line) -> &'a str {
    if line.id.is_empty() { &assembly.id } else { &line.id }
}

fn factors_in_range(assembly: &Judged) -> Found {
    let mut found = Vec::new();
    for line in &assembly.lines {
        let name = if line.description.is_empty() { "component" } else { &line.description };
        found.extend(outside(element(assembly, line), &format!("factor ({name})"), &line.factor, FACTOR)?);
    }
    found.extend(outside(&assembly.id, "bid_factor", &assembly.bid_factor, BID)?);
    Ok(found)
}

fn bid_factor_plausible(assembly: &Judged) -> Found {
    let possible = read(&assembly.bid_factor)?.map(|value| within(value, BID)).transpose()?.unwrap_or(false);
    let unusual = outside(&assembly.id, "bid_factor", &assembly.bid_factor, USUAL_BID)?;
    Ok(unusual.filter(|_| possible).into_iter().collect())
}

fn duplicate_cost_item(assembly: &Judged) -> Found {
    let mut seen = HashSet::new();
    let mut found = Vec::new();
    for line in &assembly.lines {
        let Some(item) = &line.cost_item else { continue };
        if !seen.insert(item) {
            let label = if line.description.is_empty() { item } else { &line.description };
            found.push(Fail::new("duplicate_line", element(assembly, line)).with("label", label));
        }
    }
    Ok(found)
}

fn currency_stated(assembly: &Judged) -> Found {
    let mut priced = false;
    for text in assembly.lines.iter().map(|line| &line.unit_cost).chain([&assembly.total_rate]) {
        priced |= read(text)?.is_some_and(Num::is_positive);
    }
    let unstated = priced && py_strip(&assembly.currency).is_empty();
    Ok(if unstated { vec![Fail::new("currency_present", &assembly.id)] } else { Vec::new() })
}

fn applicable(assembly: &Judged) -> Found {
    let priced = read(&assembly.total_rate)?.is_some_and(Num::is_positive);
    if !assembly.applied || priced && !assembly.lines.is_empty() {
        return Ok(Vec::new());
    }
    Ok(vec![Fail::new("empty_assembly", &assembly.id).with("code", &assembly.code)])
}

#[cfg(test)]
mod tests {
    use super::*;

    fn wall() -> Judged {
        let line = Line {
            id: "c".to_owned(),
            cost_item: Some("i".to_owned()),
            description: "Beton".to_owned(),
            factor: "1.0".to_owned(),
            unit_cost: "10".to_owned(),
        };
        Judged {
            id: "a".to_owned(),
            code: "W".to_owned(),
            currency: "EUR".to_owned(),
            total_rate: "10".to_owned(),
            bid_factor: "1.0".to_owned(),
            applied: false,
            lines: vec![line],
        }
    }

    fn found(assembly: &Judged) -> Vec<usize> {
        RULES.checks.iter().map(|(_, check)| check(assembly).unwrap().len()).collect()
    }

    #[test]
    fn a_sound_assembly_passes() {
        assert_eq!(found(&wall()), [0; 5]);
    }

    #[test]
    fn each_rule_finds_its_fault() {
        let mut wall = wall();
        wall.lines.push(Line { factor: "10.01".to_owned(), ..wall.lines[0].clone() });
        wall.bid_factor = "2.5".to_owned();
        wall.currency = " ".to_owned();
        wall.applied = true;
        wall.total_rate = "0".to_owned();
        assert_eq!(found(&wall), [1; 5]);
        wall.bid_factor = "11".to_owned();
        assert_eq!(found(&wall), [2, 0, 1, 1, 1]);
    }
}
