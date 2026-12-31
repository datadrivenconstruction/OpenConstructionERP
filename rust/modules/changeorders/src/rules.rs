//! The checks of the rule set `changeorders`, `validators.py` of the module.

use std::collections::BTreeSet;

use oe_core::{Fail, Found, RuleSet, num::Num, text::py_strip};

/// An order as it is about to be, with its lines.
#[derive(Debug, Clone)]
pub struct Subject {
    pub id: String,
    pub project: String,
    pub code: String,
    /// Before the change and after it.
    pub status: (String, String),
    pub impact: Num,
    pub currency: String,
    /// The smallest amount of the currency.
    pub quantum: Num,
    pub days: i64,
    /// The purchase orders it is linked to.
    pub linked: Vec<String>,
    pub allocations: Vec<Allocation>,
    pub lines: Vec<Line>,
}

/// The whole of what the order stores; no rule reads more than the amount.
#[allow(dead_code)]
#[derive(Debug, Clone)]
pub struct Allocation {
    pub kind: String,
    pub id: String,
    pub amount: Num,
}

/// A line has no currency of its own.
#[derive(Debug, Clone)]
pub struct Line {
    /// None for the line that is changed, which Python passes on without it.
    pub id: Option<String>,
    /// Quantity and rate before the change of scope, then after it.
    pub before: (Num, Num),
    pub after: (Num, Num),
    pub delta: Num,
}

/// The last four judge an approval given outside the program, which no write here records.
pub static RULES: RuleSet<Subject> = RuleSet {
    name: "changeorders",
    checks: &[
        ("changeorders.total_matches_items", total_matches_items),
        ("changeorders.values_in_range", values_in_range),
        ("changeorders.currency_consistent", currency_consistent),
        ("changeorders.references_present", references_present),
        ("changeorders.status_transition", status_transition),
        ("changeorders.allocation_matches_amount", allocation_matches_amount),
        ("changeorders.allocation_needed", allocation_needed),
        ("changeorders.external_dates", nothing_outside),
        ("changeorders.external_party", nothing_outside),
        ("changeorders.external_evidence", nothing_outside),
        ("changeorders.external_period_open", nothing_outside),
    ],
};

const CENT: Num = Num::new(1, 2);
/// `MAX_SANE_AMOUNT`, and how Python writes it.
const MOST: (Num, &str) = (Num::new(1_000_000_000_000, 0), "1E+12");
const MOST_DAYS: i64 = 3650;

impl Subject {
    fn currency(&self) -> String {
        py_strip(&self.currency).to_uppercase()
    }

    fn named(&self) -> &str {
        if self.code.is_empty() { &self.id } else { &self.code }
    }
}

fn total_matches_items(subject: &Subject) -> Found {
    let currency = subject.currency();
    let slack = if subject.quantum.compare(CENT)?.is_gt() { subject.quantum } else { CENT };
    let mut found = Vec::new();
    let mut total = Num::ZERO;
    for line in &subject.lines {
        total = total.plus(line.delta)?;
        let expected = line.after.0.times(line.after.1)?.minus(line.before.0.times(line.before.1)?)?;
        let element = line.id.as_ref().unwrap_or(&subject.id);
        found.extend(Fail::total_within(slack, element, "item", line.delta, expected, &currency)?);
    }
    if !subject.lines.is_empty() {
        found.extend(Fail::total_within(slack, &subject.id, "change order", subject.impact, total, &currency)?);
    }
    Ok(found)
}

fn values_in_range(subject: &Subject) -> Found {
    let mut found = Vec::new();
    for line in &subject.lines {
        let fields = [
            ("original_quantity", line.before.0),
            ("new_quantity", line.after.0),
            ("original_rate", line.before.1),
            ("new_rate", line.after.1),
        ];
        for (field, value) in fields {
            if value.compare(Num::ZERO)?.is_lt() || value.compare(MOST.0)?.is_gt() {
                let fail = Fail::new("value_in_range", line.id.as_deref().unwrap_or("")).with("field", field);
                found.push(fail.with("value", value).with("low", 0).with("high", MOST.1));
            }
        }
    }
    if !(-MOST_DAYS..=MOST_DAYS).contains(&subject.days) {
        let fail = Fail::new("value_in_range", &subject.id).with("field", "schedule_impact_days");
        found.push(fail.with("value", subject.days).with("low", -MOST_DAYS).with("high", MOST_DAYS));
    }
    Ok(found)
}

fn currency_consistent(subject: &Subject) -> Found {
    let money = !subject.impact.is_zero() || subject.lines.iter().any(|line| !line.delta.is_zero());
    let unstated = money && subject.currency().is_empty();
    Ok(if unstated { vec![Fail::new("currency_present", &subject.id)] } else { Vec::new() })
}

fn references_present(subject: &Subject) -> Found {
    let fields = [("project_id", &subject.project), ("code", &subject.code)];
    let missing = fields.into_iter().filter(|(_, value)| py_strip(value).is_empty());
    Ok(missing.map(|(field, _)| Fail::new("reference_present", &subject.id).with("field", field)).collect())
}

/// `VALID_TRANSITIONS` of the service.
pub fn after(status: &str) -> &'static [&'static str] {
    match status {
        "draft" => &["submitted"],
        "submitted" => &["approved", "rejected", "draft"],
        "approved" => &["executed"],
        "rejected" => &["draft"],
        _ => &[],
    }
}

fn status_transition(subject: &Subject) -> Found {
    let (previous, status) = (subject.status.0.as_str(), subject.status.1.as_str());
    let blank = |text: &str| py_strip(text).is_empty();
    if blank(previous) || blank(status) || previous == status || after(previous).contains(&status) {
        return Ok(Vec::new());
    }
    let fail = Fail::new("status_transition", &subject.id);
    Ok(vec![fail.with("from_status", previous).with("to_status", status)])
}

fn allocation_matches_amount(subject: &Subject) -> Found {
    let allocated = subject.allocations.iter().try_fold(Num::ZERO, |sum, one| sum.plus(one.amount))?;
    if subject.allocations.is_empty() || !allocated.minus(subject.impact)?.abs().compare(CENT)?.is_gt() {
        return Ok(Vec::new());
    }
    let currency = subject.currency();
    let fail = Fail::new("sum", &subject.id).with("code", subject.named());
    Ok(vec![fail.with_amount("allocated", allocated, &currency).with_amount("amount", subject.impact, &currency)])
}

fn allocation_needed(subject: &Subject) -> Found {
    let touched = subject.linked.iter().collect::<BTreeSet<_>>().len();
    if touched < 2 || !subject.allocations.is_empty() {
        return Ok(Vec::new());
    }
    let fail = Fail::new("missing", &subject.id).with("code", subject.named());
    Ok(vec![fail.with("count", touched)])
}

fn nothing_outside(_: &Subject) -> Found {
    Ok(Vec::new())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    fn line(id: &str, before: (&str, &str), after: (&str, &str), delta: &str) -> Line {
        let pair = |(quantity, rate): (&str, &str)| (num(quantity), num(rate));
        Line { id: Some(id.into()), before: pair(before), after: pair(after), delta: num(delta) }
    }

    fn order() -> Subject {
        Subject {
            id: "co1".into(),
            project: "p".into(),
            code: "CO-001".into(),
            status: ("draft".into(), "draft".into()),
            impact: num("150.00"),
            currency: "eur ".into(),
            quantum: CENT,
            days: 5,
            linked: vec!["a".into()],
            allocations: Vec::new(),
            lines: vec![line("i1", ("0", "0"), ("10", "20"), "200.00"), line("i2", ("5", "10"), ("0", "10"), "-50.00")],
        }
    }

    fn changed(change: impl FnOnce(&mut Subject)) -> Subject {
        let mut subject = order();
        change(&mut subject);
        subject
    }

    fn off(element: &str, label: &str, stated: &str, expected: &str) -> Fail {
        let fail = Fail::new("total_matches_lines", element).with("label", label);
        fail.with_amount("stated", num(stated), "EUR").with_amount("expected", num(expected), "EUR")
    }

    #[test]
    fn a_sound_order_passes() {
        for (_, check) in RULES.checks {
            assert_eq!(check(&order()).unwrap(), []);
        }
    }

    #[test]
    fn the_total_is_the_sum_of_the_lines() {
        let check = |change: fn(&mut Subject)| total_matches_items(&changed(change)).unwrap();
        assert_eq!(check(|s| s.impact = num("150.02")), [off("co1", "change order", "150.02", "150.00")]);
        assert_eq!(check(|s| s.impact = num("150.01")), []);
        assert_eq!(
            check(|s| {
                s.lines[0].delta = num("210.00");
                s.lines[0].id = None;
                s.impact = num("160.00");
            }),
            [off("co1", "item", "210.00", "200")]
        );
        // Without lines the amount stands for itself, and a yen has no part.
        assert_eq!(check(|s| s.lines.clear()), []);
        assert_eq!(
            check(|s| {
                s.quantum = Num::new(1, 0);
                s.impact = num("151");
            }),
            []
        );
    }

    #[test]
    fn values_are_in_range() {
        let subject = changed(|s| {
            s.lines[0].after = (num("-1"), num("1000000000001"));
            s.lines[1].id = None;
            s.lines[1].before.0 = num("-0.5");
            s.days = -3651;
        });
        let fail = |element: &str, field: &str, value: &str| {
            Fail::new("value_in_range", element).with("field", field).with("value", value)
        };
        let money = |fail: Fail| fail.with("low", "0").with("high", "1E+12");
        assert_eq!(
            values_in_range(&subject).unwrap(),
            [
                money(fail("i1", "new_quantity", "-1")),
                money(fail("i1", "new_rate", "1000000000001")),
                money(fail("", "original_quantity", "-0.5")),
                fail("co1", "schedule_impact_days", "-3651").with("low", "-3650").with("high", "3650"),
            ]
        );
    }

    #[test]
    fn money_has_a_currency() {
        let check = |change: fn(&mut Subject)| currency_consistent(&changed(change)).unwrap();
        assert_eq!(check(|s| s.currency = " ".into()), [Fail::new("currency_present", "co1")]);
        assert_eq!(
            check(|s| {
                s.currency.clear();
                s.impact = num("0.00");
                s.lines.clear();
            }),
            []
        );
    }

    #[test]
    fn it_has_a_project_and_a_code() {
        let blank = changed(|s| {
            s.project.clear();
            s.code = " ".into();
        });
        let missing = |field: &str| Fail::new("reference_present", "co1").with("field", field);
        assert_eq!(references_present(&blank).unwrap(), [missing("project_id"), missing("code")]);
    }

    #[test]
    fn the_status_follows_the_workflow() {
        let check = |previous: &str, status: &str| {
            status_transition(&changed(|s| s.status = (previous.into(), status.into()))).unwrap()
        };
        let refused = |previous: &str, status: &str| {
            [Fail::new("status_transition", "co1").with("from_status", previous).with("to_status", status)]
        };
        assert_eq!(check("draft", "submitted"), []);
        assert_eq!(check("approved", "executed"), []);
        assert_eq!(check("draft", "approved"), refused("draft", "approved"));
        assert_eq!(check("executed", "draft"), refused("executed", "draft"));
        assert_eq!(check("voided", "voided"), []);
    }

    #[test]
    fn allocations_add_up() {
        let allocation =
            |amount: &str| Allocation { kind: "purchase_order".into(), id: "a".into(), amount: num(amount) };
        let short = changed(|s| s.allocations = vec![allocation("100"), allocation("49.98")]);
        let fail = Fail::new("sum", "co1").with("code", "CO-001").with_amount("allocated", num("149.98"), "EUR");
        assert_eq!(allocation_matches_amount(&short).unwrap(), [fail.with_amount("amount", num("150.00"), "EUR")]);
        let even = changed(|s| s.allocations = vec![allocation("100"), allocation("49.99")]);
        assert_eq!(allocation_matches_amount(&even).unwrap(), []);
    }

    #[test]
    fn several_commitments_share_the_amount() {
        let linked = |ids: &[&str]| changed(|s| s.linked = ids.iter().map(|id| (*id).to_owned()).collect());
        assert_eq!(allocation_needed(&linked(&["a", "a"])).unwrap(), []);
        let fail = Fail::new("missing", "co1").with("code", "CO-001").with("count", 2);
        assert_eq!(allocation_needed(&linked(&["a", "b"])).unwrap(), [fail]);
    }
}
