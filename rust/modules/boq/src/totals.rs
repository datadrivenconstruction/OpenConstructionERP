//! What a line and a bill cost. The reads and the writes use these and no other sums.

use oe_core::{Stop, num::Num};

use crate::{
    markups::{self, Step, cascade},
    money::{Fx, Line},
};

/// The total that is stored with a line or a resource row: quantity times rate, four places, half to
/// even. A text that is no number counts as nothing.
#[cfg_attr(not(test), expect(dead_code, reason = "for the position writes, which publish events"))]
pub(crate) fn line_total(quantity: &str, unit_rate: &str) -> Result<Num, Stop> {
    let read = |text| Num::read(text).map(|number| number.unwrap_or(Num::ZERO));
    read(quantity)?.times(read(unit_rate)?)?.round_even(4)
}

/// The sum of the lines of a bill, line by line.
#[derive(Debug, Default)]
pub(crate) struct Costs {
    direct: Num,
    tax_inclusive: Num,
}

impl Costs {
    /// Headers cost nothing; every other line counts, filled in or not. Says what this one adds.
    pub(crate) fn add(&mut self, line: &Line, fx: &Fx) -> Result<Num, Stop> {
        if line.is_section()? {
            return Ok(Num::ZERO);
        }
        let cost = line.cost(fx)?;
        self.direct = self.direct.plus(cost)?;
        if line.is_tax_inclusive() {
            self.tax_inclusive = self.tax_inclusive.plus(cost)?;
        }
        Ok(cost)
    }

    pub(crate) fn totals(&self, steps: &[Step]) -> Result<Totals, Stop> {
        Ok(Totals { direct: self.direct, markups: cascade(self.direct, self.tax_inclusive, steps)? })
    }
}

/// What a bill costs, not rounded.
pub(crate) struct Totals {
    pub(crate) direct: Num,
    /// What each markup line adds, in the order of the lines.
    pub(crate) markups: Vec<Num>,
}

impl Totals {
    pub(crate) fn markup(&self) -> Result<Num, Stop> {
        self.markups.iter().try_fold(Num::ZERO, |sum, amount| sum.plus(*amount))
    }

    pub(crate) fn grand(&self) -> Result<Num, Stop> {
        self.direct.plus(self.markup()?)
    }
}

/// Rounded and taken through a float, as the shared total of Python hands it on.
pub(crate) fn through_float(amount: Num, fx: &Fx) -> Result<Num, Stop> {
    Num::of_float(fx.round(amount)?.float()?)
}

pub(crate) fn steps(rows: &[markups::Row]) -> Result<Vec<Step>, Stop> {
    rows.iter().map(markups::Row::step).collect()
}

#[cfg(test)]
mod tests {
    use serde_json::{Value, json};

    use super::*;

    /// From `test_boq_resource_line_rounding.py`.
    #[test]
    fn stored_totals() {
        for (quantity, rate, total) in [
            ("3", "0.335", "1.0050"),
            ("2.5", "19.99", "49.9750"),
            ("", "x", "0.0000"),
            // Half to even, where an amount of money would go up.
            ("1", "0.00005", "0.0000"),
            ("1", "0.00015", "0.0002"),
            ("-1", "0.00015", "-0.0002"),
        ] {
            assert_eq!(line_total(quantity, rate).unwrap().to_string(), total, "{quantity} x {rate}");
        }
    }

    /// Money goes half away from zero.
    #[test]
    fn rounded_parts() {
        let fx = Fx::new(Some("EUR"), None).unwrap();
        for (amount, rounded) in [("1000.005", "1000.01"), ("100.0049", "100.00"), ("-33.335", "-33.34")] {
            let amount = Num::read(amount).unwrap().unwrap();
            assert_eq!(fx.round(amount).unwrap().to_string(), rounded);
        }
    }

    /// From `test_boq_missing_fx_exclusion.py`: a foreign row without a rate counts as nothing.
    #[test]
    fn a_missing_rate() {
        let metadata = json!({"resources": [
            {"quantity": 2, "unit_rate": 10, "currency": "EUR"},
            {"quantity": 1, "unit_rate": -3, "currency": "EUR"},
            {"quantity": 3, "unit_rate": 100, "currency": "USD"},
        ]});
        let line = Line {
            unit: "m2",
            description: "",
            quantity: "0.5",
            unit_rate: "0",
            total: "317",
            metadata: metadata.as_object().unwrap(),
        };
        let mut costs = Costs::default();
        costs.add(&line, &Fx::new(Some("EUR"), None).unwrap()).unwrap();
        assert_eq!(costs.totals(&[]).unwrap().direct.to_string(), "8.5");
    }

    #[test]
    fn totals_of_a_bill() {
        let (plain, inclusive) = (json!({}), json!({"tax_inclusive": true}));
        let line = |unit, quantity, total, metadata: &'_ Value| (unit, quantity, total, metadata.clone());
        let lines = [
            line("", "0", "999", &plain),
            line("m2", "2", "100.005", &plain),
            line("m2", "0", "1", &plain),
            line("m3", "1", "50", &inclusive),
        ];
        let lines = lines.iter().map(|(unit, quantity, total, metadata)| Line {
            unit,
            description: "",
            quantity,
            unit_rate: "0",
            total,
            metadata: metadata.as_object().unwrap(),
        });
        let tax = Step {
            charge: markups::Charge::Percentage(Num::new(20, 0)),
            on_running_sum: true,
            is_tax: true,
            compounds: true,
            threshold: None,
        };
        let mut costs = Costs::default();
        for line in lines {
            costs.add(&line, &Fx::default()).unwrap();
        }
        let totals = costs.totals(&[tax]).unwrap();
        assert_eq!(totals.direct.to_string(), "151.005");
        assert_eq!(totals.markup().unwrap().to_string(), "20.201");
        assert_eq!(through_float(totals.grand().unwrap(), &Fx::default()).unwrap().to_string(), "171.21");
        assert_eq!(through_float(Num::new(5, 0), &Fx::default()).unwrap().to_string(), "5.0");
    }
}
