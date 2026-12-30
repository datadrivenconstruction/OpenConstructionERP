//! The checks of the rule set `cost_recovery`, `validators.py` of the module.

use std::collections::BTreeSet;

use oe_core::{Fail, Found, RuleSet, Stop, num::Num, text::py_strip};

/// A back-charge as it is about to be, with the shares it is split into.
#[derive(Debug, Clone)]
pub struct Subject {
    pub charge: Charge,
    pub shares: Vec<Share>,
}

#[derive(Debug, Clone)]
pub struct Charge {
    pub id: String,
    pub party: String,
    pub gross: Num,
    /// The part of the gross amount that is charged, 1 being all of it.
    pub part: Num,
    pub recovered: Num,
    pub currency: String,
    pub status: String,
    /// The stored status, where the write may change it.
    pub previous: Option<String>,
}

#[derive(Debug, Clone)]
pub struct Share {
    pub id: String,
    pub party: String,
    pub part: Num,
    pub amount: Num,
    pub currency: String,
}

pub static RULES: RuleSet<Subject> = RuleSet {
    name: "cost_recovery",
    checks: &[
        ("cost_recovery.apportionment_totals", apportionment_totals),
        ("cost_recovery.values_in_range", values_in_range),
        ("cost_recovery.currency_consistent", currency_consistent),
        ("cost_recovery.references_present", references_present),
        ("cost_recovery.status_transition", status_transition),
    ],
};

const CENT: Num = Num::new(1, 2);
/// `1 + Decimal("0.0001")`
const WHOLE: Num = Num::new(10_001, 4);
/// `MAX_SANE_AMOUNT`, and how Python writes it.
const MOST: (Num, &str) = (Num::new(1_000_000_000_000, 0), "1E+12");
const ALL: (Num, &str) = (Num::ONE, "1");

fn blank(text: &str) -> bool {
    py_strip(text).is_empty()
}

fn code(currency: &str) -> String {
    py_strip(currency).to_uppercase()
}

fn outside(element: &str, field: &str, value: Num, high: impl std::fmt::Display) -> Fail {
    Fail::new("value_in_range", element).with("field", field).with("value", value).with("low", 0).with("high", high)
}

fn total(mut numbers: impl Iterator<Item = Num>) -> Result<Num, Stop> {
    numbers.try_fold(Num::ZERO, Num::plus)
}

fn apportionment_totals(subject: &Subject) -> Found {
    let (charge, shares) = (&subject.charge, &subject.shares);
    if shares.is_empty() {
        return Ok(Vec::new());
    }
    let expected = charge.gross.times(charge.part)?;
    let stated = total(shares.iter().map(|share| share.amount))?;
    let mut found =
        Vec::from_iter(Fail::total(&charge.id, "apportionment", stated, expected, &code(&charge.currency))?);
    let parts = total(shares.iter().map(|share| share.part))?;
    if parts.compare(WHOLE)?.is_gt() {
        found.push(outside(&charge.id, "share_pct", parts, 1));
    }
    Ok(found)
}

fn values_in_range(subject: &Subject) -> Found {
    let charge = &subject.charge;
    let mut checks = vec![
        (&charge.id, "gross_amount", charge.gross, MOST),
        (&charge.id, "chargeable_pct", charge.part, ALL),
        (&charge.id, "recovered_amount", charge.recovered, MOST),
    ];
    for share in &subject.shares {
        checks.push((&share.id, "share_pct", share.part, ALL));
        checks.push((&share.id, "share_amount", share.amount, MOST));
    }
    let mut found = Vec::new();
    for (element, field, value, (high, written)) in checks {
        if value.is_negative() || value.compare(high)?.is_gt() {
            found.push(outside(element, field, value, written));
        }
    }
    let chargeable = charge.gross.times(charge.part)?;
    if charge.recovered.minus(chargeable)?.compare(CENT)?.is_gt() {
        found.push(outside(&charge.id, "recovered_amount", charge.recovered, chargeable));
    }
    Ok(found)
}

fn currency_consistent(subject: &Subject) -> Found {
    let charge = &subject.charge;
    if charge.gross.is_zero() {
        return Ok(Vec::new());
    }
    let own = code(&charge.currency);
    if own.is_empty() {
        return Ok(vec![Fail::new("currency_present", &charge.id)]);
    }
    let mut codes: BTreeSet<String> =
        subject.shares.iter().map(|share| code(&share.currency)).filter(|code| !code.is_empty()).collect();
    codes.insert(own);
    if codes.len() == 1 {
        return Ok(Vec::new());
    }
    let codes: Vec<String> = codes.into_iter().collect();
    Ok(vec![Fail::new("currency_consistent", &charge.id).with("currencies", codes.join(", "))])
}

fn references_present(subject: &Subject) -> Found {
    let charge = &subject.charge;
    let mut found = Vec::new();
    if blank(&charge.party) {
        found.push(Fail::new("reference_present", &charge.id).with("field", "responsible_party"));
    }
    for share in subject.shares.iter().filter(|share| blank(&share.party)) {
        found.push(Fail::new("reference_present", &share.id).with("field", "party"));
    }
    Ok(found)
}

/// The statuses that may follow one.
fn after(status: &str) -> &'static [&'static str] {
    match status {
        "proposed" => &["agreed", "disputed", "waived"],
        "agreed" => &["recovered", "disputed", "waived"],
        "disputed" => &["agreed", "waived"],
        _ => &[],
    }
}

fn status_transition(subject: &Subject) -> Found {
    let (Some(previous), status) = (&subject.charge.previous, &subject.charge.status) else { return Ok(Vec::new()) };
    if blank(previous) || blank(status) || previous == status || after(previous).contains(&status.as_str()) {
        return Ok(Vec::new());
    }
    let fail = Fail::new("status_transition", &subject.charge.id);
    Ok(vec![fail.with("from_status", previous).with("to_status", status)])
}

#[cfg(test)]
mod tests {
    use super::*;

    fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    fn share(id: &str, party: &str, part: &str, amount: &str) -> Share {
        Share { id: id.into(), party: party.into(), part: num(part), amount: num(amount), currency: "USD".into() }
    }

    fn split() -> Subject {
        let charge = Charge {
            id: "bc1".into(),
            party: "Sub A".into(),
            gross: num("1000.00"),
            part: num("0.5"),
            recovered: num("0"),
            currency: "USD".into(),
            status: "proposed".into(),
            previous: None,
        };
        Subject { charge, shares: vec![share("s1", "Sub A", "0.6", "300.00"), share("s2", "B", "0.4", "200.00")] }
    }

    fn changed(change: impl FnOnce(&mut Subject)) -> Subject {
        let mut subject = split();
        change(&mut subject);
        subject
    }

    #[test]
    fn a_sound_split_passes() {
        for (_, check) in RULES.checks {
            assert_eq!(check(&split()).unwrap(), []);
        }
    }

    #[test]
    fn shares_add_up() {
        let missed = |stated: &str| Fail::total("bc1", "apportionment", num(stated), num("500.000"), "USD").unwrap();
        let short = changed(|s| s.shares[0].amount = num("100.00"));
        assert_eq!(apportionment_totals(&short).unwrap(), [missed("300.00").unwrap()]);
        let both = changed(|s| s.shares = vec![share("s1", "A", "0.7", "350.00"), share("s2", "B", "0.7", "350.00")]);
        assert_eq!(
            apportionment_totals(&both).unwrap(),
            [missed("700.00").unwrap(), outside("bc1", "share_pct", num("1.4"), 1)]
        );
        let over = changed(|s| s.shares = vec![share("s1", "A", "0.7", "200.00"), share("s2", "B", "0.7", "300.00")]);
        assert_eq!(apportionment_totals(&over).unwrap(), [outside("bc1", "share_pct", num("1.4"), 1)]);
        assert_eq!(apportionment_totals(&changed(|s| s.shares.clear())).unwrap(), []);
    }

    #[test]
    fn amounts_are_in_range() {
        let check = |change: fn(&mut Subject)| values_in_range(&changed(change)).unwrap();
        assert_eq!(check(|s| s.charge.part = num("1.5")), [outside("bc1", "chargeable_pct", num("1.5"), 1)]);
        assert_eq!(
            check(|s| s.charge.recovered = num("600")),
            [outside("bc1", "recovered_amount", num("600"), "500.000")]
        );
        assert_eq!(check(|s| s.charge.recovered = num("500.01")), []);
        assert_eq!(check(|s| s.shares[1].amount = num("-1")), [outside("s2", "share_amount", num("-1"), "1E+12")]);
    }

    #[test]
    fn one_currency_is_stated() {
        let check = |change: fn(&mut Subject)| currency_consistent(&changed(change)).unwrap();
        assert_eq!(check(|s| s.charge.currency.clear()), [Fail::new("currency_present", "bc1")]);
        assert_eq!(
            check(|s| s.shares[0].currency = "eur ".into()),
            [Fail::new("currency_consistent", "bc1").with("currencies", "EUR, USD")]
        );
        assert_eq!(check(|s| s.shares[0].currency.clear()), []);
    }

    #[test]
    fn parties_are_named() {
        let blank = changed(|s| {
            s.charge.party = " ".into();
            s.shares[0].party.clear();
        });
        let missing = |id: &str, field: &str| Fail::new("reference_present", id).with("field", field);
        assert_eq!(references_present(&blank).unwrap(), [missing("bc1", "responsible_party"), missing("s1", "party")]);
    }

    #[test]
    fn recovery_follows_agreement() {
        let check = |previous: &str, status: &str| {
            let moved = changed(|s| {
                s.charge.previous = Some(previous.into());
                s.charge.status = status.into();
            });
            status_transition(&moved).unwrap()
        };
        let refused = |previous: &str, status: &str| {
            [Fail::new("status_transition", "bc1").with("from_status", previous).with("to_status", status)]
        };
        assert_eq!(check("proposed", "agreed"), []);
        assert_eq!(check("proposed", "recovered"), refused("proposed", "recovered"));
        assert_eq!(check("waived", "agreed"), refused("waived", "agreed"));
        assert_eq!(check("absorbed", "absorbed"), []);
    }
}
