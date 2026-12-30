//! The checks of the rule set `allowances`, `validators.py` of the module.

use oe_core::{Fail, Found, RuleSet, Stop, num::Num, text::py_strip};

/// An allowance as it is about to be, with what was drawn from it.
#[derive(Debug, Clone)]
pub struct Subject {
    /// Empty before it is stored.
    pub id: String,
    pub project: String,
    pub label: String,
    pub held: Num,
    pub currency: String,
    pub drawn: Vec<Drawn>,
}

#[derive(Debug, Clone)]
pub struct Drawn {
    pub id: String,
    pub amount: Num,
    /// Hands the amount back.
    pub release: bool,
}

pub static RULES: RuleSet<Subject> = RuleSet {
    name: "allowances",
    checks: &[
        ("allowances.references_present", references_present),
        ("allowances.values_in_range", values_in_range),
        ("allowances.release_within_drawn", release_within_drawn),
        ("allowances.currency_present", currency_present),
        ("allowances.not_overdrawn", not_overdrawn),
    ],
};

const CENT: Num = Num::new(1, 2);
/// `MAX_SANE_AMOUNT`, and how Python writes it.
const MOST: (Num, &str) = (Num::new(1_000_000_000_000, 0), "1E+12");

impl Subject {
    fn code(&self) -> String {
        py_strip(&self.currency).to_uppercase()
    }

    fn total(&self) -> Result<Num, Stop> {
        self.drawn.iter().try_fold(Num::ZERO, |sum, drawn| {
            if drawn.release { sum.minus(drawn.amount) } else { sum.plus(drawn.amount) }
        })
    }
}

fn references_present(subject: &Subject) -> Found {
    let missing = [("project_id", &subject.project), ("label", &subject.label)];
    let missing = missing.into_iter().filter(|(_, value)| py_strip(value).is_empty());
    Ok(missing.map(|(field, _)| Fail::new("reference_present", &subject.id).with("field", field)).collect())
}

fn values_in_range(subject: &Subject) -> Found {
    let mut checks = vec![(&subject.id, "held_amount", subject.held, Num::ZERO)];
    for drawn in &subject.drawn {
        let element = if drawn.id.is_empty() { &subject.id } else { &drawn.id };
        checks.push((element, "amount", drawn.amount, CENT));
    }
    let mut found = Vec::new();
    for (element, field, value, low) in checks {
        if value.compare(low)?.is_lt() || value.compare(MOST.0)?.is_gt() {
            let fail = Fail::new("value_in_range", element).with("field", field).with("value", value);
            found.push(fail.with("low", low).with("high", MOST.1));
        }
    }
    Ok(found)
}

fn release_within_drawn(subject: &Subject) -> Found {
    let drawn = subject.total()?;
    let fail = || Fail::new("release_exceeds_drawn", &subject.id).with_amount("drawn", drawn, &subject.code());
    Ok(if drawn.is_negative() { vec![fail()] } else { Vec::new() })
}

fn currency_present(subject: &Subject) -> Found {
    let unstated = !subject.held.is_zero() && subject.code().is_empty();
    Ok(if unstated { vec![Fail::new("currency_present", &subject.id)] } else { Vec::new() })
}

fn not_overdrawn(subject: &Subject) -> Found {
    let drawn = subject.total()?;
    if !drawn.minus(subject.held)?.compare(CENT)?.is_gt() {
        return Ok(Vec::new());
    }
    let currency = subject.code();
    let fail = Fail::new("overdrawn", &subject.id).with_amount("drawn", drawn, &currency);
    Ok(vec![fail.with_amount("held", subject.held, &currency)])
}

#[cfg(test)]
mod tests {
    use super::*;

    fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    fn subject(held: &str, drawn: &[(&str, bool)]) -> Subject {
        let drawn = drawn.iter().enumerate();
        Subject {
            id: "a".into(),
            project: "p".into(),
            label: "Kitchen".into(),
            held: num(held),
            currency: "eur ".into(),
            drawn: drawn
                .map(|(at, (amount, release))| Drawn { id: format!("d{at}"), amount: num(amount), release: *release })
                .collect(),
        }
    }

    #[test]
    fn a_sound_allowance_passes() {
        for (_, check) in RULES.checks {
            assert_eq!(check(&subject("100", &[("60.00", false), ("40", true), ("80.01", false)])).unwrap(), []);
        }
    }

    #[test]
    fn it_has_a_project_and_a_label() {
        let blank = Subject { project: String::new(), label: " ".into(), ..subject("1", &[]) };
        let missing = |field: &str| Fail::new("reference_present", "a").with("field", field);
        assert_eq!(references_present(&blank).unwrap(), [missing("project_id"), missing("label")]);
    }

    #[test]
    fn amounts_are_in_range() {
        let outside = |element: &str, field: &str, value: &str, low: &str| {
            let fail = Fail::new("value_in_range", element).with("field", field).with("value", value);
            fail.with("low", low).with("high", "1E+12")
        };
        assert_eq!(
            values_in_range(&subject("-1.00", &[("0.00", false), ("0.01", true), ("1000000000000.01", false)]))
                .unwrap(),
            [
                outside("a", "held_amount", "-1.00", "0"),
                outside("d0", "amount", "0.00", "0.01"),
                outside("d2", "amount", "1000000000000.01", "0.01"),
            ]
        );
        let mut new = subject("1", &[("0", false)]);
        new.drawn[0].id.clear();
        assert_eq!(values_in_range(&new).unwrap(), [outside("a", "amount", "0", "0.01")]);
    }

    #[test]
    fn a_release_hands_back_what_was_drawn() {
        let check = |drawn: &[(&str, bool)]| release_within_drawn(&subject("100", drawn)).unwrap();
        assert_eq!(check(&[("50", false), ("50", true)]), []);
        let fail = Fail::new("release_exceeds_drawn", "a").with_amount("drawn", num("-10.50"), "EUR");
        assert_eq!(check(&[("50", false), ("60.50", true)]), [fail]);
    }

    #[test]
    fn money_has_a_currency() {
        let check = |held: &str| currency_present(&Subject { currency: String::new(), ..subject(held, &[]) }).unwrap();
        assert_eq!(check("5"), [Fail::new("currency_present", "a")]);
        assert_eq!(check("0.00"), []);
    }

    #[test]
    fn more_is_drawn_than_is_held() {
        assert_eq!(not_overdrawn(&subject("100", &[("100.01", false)])).unwrap(), []);
        let fail = Fail::new("overdrawn", "a").with_amount("drawn", num("100.02"), "EUR");
        assert_eq!(
            not_overdrawn(&subject("100", &[("100.02", false)])).unwrap(),
            [fail.with_amount("held", num("100"), "EUR")]
        );
    }
}
