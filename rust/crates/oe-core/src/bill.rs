//! What a bill costs, without a database: conversion into the currency of the project, the rate the
//! resources of a line give, the line, and the markup cascade. Python is `boq/service.py`.
//!
//! Lines are stored to four places, half even. Conversion and markups are not rounded on the way;
//! a total is rounded once, half up, to the minor unit of the currency.

use std::{borrow::Cow, cmp::Ordering, collections::HashMap};

use serde_json::{Map, Value};

use crate::{
    Stop,
    json::truthy,
    num::{Num, sure},
    text::py_strip,
};

include!(concat!(env!("OUT_DIR"), "/minor_units.rs"));

/// A JSON object of a stored column.
pub type Object = Map<String, Value>;

/// The decimals of a currency; two when it is blank or not known.
pub fn minor_units(currency: &str) -> u32 {
    listed(&py_strip(currency).to_uppercase())
}

/// The currency of a project and its rates: units of that currency for one unit of another.
#[derive(Debug, Default)]
pub struct Fx {
    pub base: String,
    rates: HashMap<String, String>,
}

/// Rates from here on are taken for a fault in the table.
const RATE_LIMIT: Num = Num::new(10u128.pow(22), 0);

impl Fx {
    /// From the columns `currency` and `fx_rates` of the project.
    pub fn new(currency: Option<&str>, rates: Option<&str>) -> Result<Self, Stop> {
        let short: String = py_strip(currency.unwrap_or_default()).chars().take(3).collect();
        let stored = match rates {
            Some(text) => serde_json::from_str(text).map_err(|_| Stop::Forward("exchange rates of another shape"))?,
            None => Value::Null,
        };
        let mut rates = HashMap::new();
        for entry in stored.as_array().into_iter().flatten().filter_map(Value::as_object) {
            let code = py_strip(&text_of(entry, "code")?).to_uppercase();
            let rate = py_strip(&text_of(entry, "rate")?).to_owned();
            if !code.is_empty() && !rate.is_empty() {
                rates.insert(code, rate);
            }
        }
        Ok(Self { base: py_strip(&short).to_uppercase(), rates })
    }

    /// The factor into the base currency, `None` when it is needed and there is no usable rate.
    /// A blank code and a project without a currency need none.
    pub fn factor(&self, code: &str) -> Result<Option<Num>, Stop> {
        let (code, base) = (py_strip(code), py_strip(&self.base));
        if code.is_empty() || base.is_empty() || code == base {
            return Ok(Some(Num::ONE));
        }
        let Some(rate) = self.rates.get(code) else { return Ok(None) };
        let rate = Num::read(rate)?.filter(|rate| rate.is_positive());
        Ok(match rate {
            Some(rate) if rate.compare(RATE_LIMIT)? == Ordering::Less => Some(rate),
            _ => None,
        })
    }

    /// An amount in the base currency. One that cannot be converted counts as nothing.
    pub fn convert(&self, amount: Num, code: &str) -> Result<Num, Stop> {
        match self.factor(code)? {
            None => Ok(Num::ZERO),
            Some(_) if code.is_empty() || self.base.is_empty() || code == self.base => Ok(amount),
            Some(factor) => amount.times(factor),
        }
    }

    /// Rounded half up to the smallest unit of the base currency.
    pub fn round(&self, amount: Num) -> Result<Num, Stop> {
        amount.round(minor_units(&self.base))
    }
}

/// The upper-case currency code of a resource row.
pub fn row_currency(row: &Object) -> Result<String, Stop> {
    Ok(py_strip(&text_of(row, "currency")?).to_uppercase())
}

/// The cost of resource rows in the base currency, by their `quantity` or by another reading of it.
pub fn rows_total<'a>(
    rows: impl IntoIterator<Item = &'a Object>,
    fx: &Fx,
    quantity: impl Fn(&Object) -> Result<Num, Stop>,
) -> Result<Num, Stop> {
    let mut total = Num::ZERO;
    for row in rows {
        let cost = quantity(row)?.times(amount_of(row.get("unit_rate"))?)?;
        total = total.plus(fx.convert(cost, &row_currency(row)?)?)?;
    }
    Ok(total)
}

/// The part of a position that its cost depends on.
#[derive(Debug, Clone, Copy)]
pub struct Line<'a> {
    pub unit: &'a str,
    pub description: &'a str,
    pub quantity: &'a str,
    pub unit_rate: &'a str,
    pub total: &'a str,
    pub metadata: &'a Object,
}

fn is_nothing(text: &str) -> Result<bool, Stop> {
    Ok(Num::read(text)?.is_none_or(Num::is_zero))
}

impl Line<'_> {
    /// A header row: a blank or `section` unit, no quantity and no rate.
    pub fn is_section(&self) -> Result<bool, Stop> {
        let unit = py_strip(self.unit).to_lowercase();
        Ok((unit.is_empty() || unit == "section") && is_nothing(self.quantity)? && is_nothing(self.unit_rate)?)
    }

    /// A row nobody has filled in yet. Only asked for a line that is no section.
    pub fn is_empty(&self) -> Result<bool, Stop> {
        Ok(py_strip(self.description).is_empty() && is_nothing(self.quantity)?)
    }

    /// Priced with its tax already in it.
    pub fn is_tax_inclusive(&self) -> bool {
        self.metadata.get("tax_inclusive") == Some(&Value::Bool(true))
    }

    /// The currency the line itself names.
    pub fn currency(&self) -> String {
        let named = |key: &&str| self.metadata.get(*key).and_then(Value::as_str).map(py_strip);
        let codes = ["currency", "position_currency", "project_currency"];
        codes.iter().filter_map(named).find(|code| !code.is_empty()).map(str::to_uppercase).unwrap_or_default()
    }

    fn resources(&self) -> impl Iterator<Item = &Object> {
        self.metadata.get("resources").and_then(Value::as_array).into_iter().flatten().filter_map(Value::as_object)
    }

    /// The cost in the base currency. Resources in a foreign currency are converted one by one,
    /// every other line counts with its stored total.
    pub fn cost(&self, fx: &Fx) -> Result<Num, Stop> {
        if py_strip(&text_of(self.metadata, "gaeb_provis")?).to_lowercase() == "withouttotal" {
            return Ok(Num::ZERO);
        }
        for row in self.resources() {
            let code = row_currency(row)?;
            if !code.is_empty() && code != fx.base {
                let rate = rows_total(self.resources(), fx, |row| amount_of(row.get("quantity")))?;
                return rate.times(Num::read(self.quantity)?.unwrap_or(Num::ZERO));
            }
        }
        fx.convert(Num::read(self.total)?.unwrap_or(Num::ZERO), &self.currency())
    }
}

/// `str(value)` in Python, where that is certain.
pub fn shown(value: &Value) -> Result<Cow<'_, str>, Stop> {
    match value {
        Value::String(text) => Ok(text.into()),
        Value::Bool(true) => Ok("True".into()),
        Value::Bool(false) => Ok("False".into()),
        Value::Null => Ok("None".into()),
        Value::Number(number) => match number.as_f64().filter(|_| number.is_f64()) {
            Some(value) => Ok(format!("{:?}", sure(value)?).into()),
            None => Ok(number.to_string().into()),
        },
        Value::Array(_) | Value::Object(_) => Err(Stop::Forward("a stored list or record in the place of a text")),
    }
}

/// `str(fields.get(name) or "")`.
pub fn text_of<'a>(fields: &'a Object, name: &str) -> Result<Cow<'a, str>, Stop> {
    match fields.get(name) {
        Some(value) if truthy(value) => shown(value),
        _ => Ok("".into()),
    }
}

/// The amount in a stored value; what is no number counts as zero.
pub fn amount_of(value: Option<&Value>) -> Result<Num, Stop> {
    match value {
        Some(Value::Number(number)) => match number.as_f64().filter(|_| number.is_f64()) {
            Some(value) => Num::of_float(value),
            None => Ok(Num::read(&number.to_string())?.unwrap_or(Num::ZERO)),
        },
        Some(Value::String(text)) => Ok(Num::read(text)?.unwrap_or(Num::ZERO)),
        _ => Ok(Num::ZERO),
    }
}

/// The same for a place where Python also calculates with `NaN` and `Infinity`.
pub fn finite_amount_of(value: Option<&Value>) -> Result<Num, Stop> {
    if let Some(Value::String(text)) = value {
        let text = text.to_lowercase();
        if text.contains("nan") || text.contains("inf") {
            return Err(Stop::Forward("a stored number without an end"));
        }
    }
    amount_of(value)
}

/// The rate the rows give, rounded as the editor stores it.
pub fn derived_rate(rows: &[&Object], metadata: &Object, quantity: Num, fx: &Fx) -> Result<Num, Stop> {
    let whole = metadata.get("resource_quantity_basis").is_some_and(|basis| basis == "per_position");
    let rate = if whole && quantity.is_positive() {
        // The quantities were entered for the whole line; a row without one keeps its norm.
        let entered = |row: &Object| {
            let read = match row.get("quantity_for_position") {
                Some(Value::String(text)) => Num::read(text)?,
                Some(value @ Value::Number(_)) => Some(finite_amount_of(Some(value))?),
                _ => None,
            };
            read.map_or_else(|| finite_amount_of(row.get("quantity")), Ok)
        };
        rows_total(rows.iter().copied(), fx, entered)?.over(quantity)?
    } else {
        rows_total(rows.iter().copied(), fx, |row| finite_amount_of(row.get("quantity")))?
    };
    rate.round(minor_units(&fx.base))?.round_even(4)
}

/// The currencies of the rows that the project has no rate for, in the order of the rows.
pub fn fx_missing(rows: &[&Object], fx: &Fx) -> Result<Vec<String>, Stop> {
    let mut missing = Vec::new();
    for code in rows.iter().filter_map(|row| row.get("currency")).filter_map(Value::as_str) {
        let code = py_strip(code).to_uppercase();
        if fx.factor(&code)?.is_none() && !missing.contains(&code) {
            missing.push(code);
        }
    }
    Ok(missing)
}

/// `_compute_total`: what a line comes to as it is stored.
pub fn line_total(quantity: Num, unit_rate: Num) -> Result<Num, Stop> {
    quantity.times(unit_rate)?.round_even(4)
}

/// What a line charges.
#[derive(Debug)]
pub enum Charge {
    Nothing,
    Percentage(Num),
    Fixed(Num),
    /// Ceilings and rates, the one without a ceiling last.
    Banded(Vec<(Option<Num>, Num)>),
}

#[derive(Debug)]
pub struct Step {
    pub charge: Charge,
    /// On the direct cost with the lines before it, else on the direct cost alone.
    pub on_running_sum: bool,
    pub is_tax: bool,
    /// Whether the lines after it are charged on this one, too.
    pub compounds: bool,
    /// Nothing is charged unless the base is above this value.
    pub threshold: Option<Num>,
}

fn percent(base: Num, rate: Num) -> Result<Num, Stop> {
    base.times(rate)?.over(Num::HUNDRED)
}

/// Each part of the base at the rate of its own band.
fn banded(base: Num, bands: &[(Option<Num>, Num)]) -> Result<Num, Stop> {
    let (mut total, mut lower) = (Num::ZERO, Num::ZERO);
    for (ceiling, rate) in bands {
        let top = match ceiling {
            Some(ceiling) if ceiling.compare(base)? == Ordering::Less => *ceiling,
            _ => base,
        };
        if top.compare(lower)? != Ordering::Greater {
            continue;
        }
        total = total.plus(percent(top.minus(lower)?, *rate)?)?;
        lower = top;
        if lower.compare(base)? != Ordering::Less {
            break;
        }
    }
    Ok(total)
}

/// The amount of every line, not rounded. `tax_inclusive` is the part of the direct cost that
/// already has its tax in it, so a tax line is not charged on it.
pub fn cascade(direct_cost: Num, tax_inclusive: Num, steps: &[Step]) -> Result<Vec<Num>, Stop> {
    let mut running = Num::ZERO;
    let mut amounts = Vec::with_capacity(steps.len());
    for step in steps {
        let mut base = if step.on_running_sum { direct_cost.plus(running)? } else { direct_cost };
        if step.is_tax && !tax_inclusive.is_zero() {
            base = base.minus(tax_inclusive)?;
        }
        let mut amount = match &step.charge {
            Charge::Nothing => Num::ZERO,
            Charge::Percentage(rate) => percent(base, *rate)?,
            Charge::Fixed(amount) => *amount,
            Charge::Banded(bands) => banded(base, bands)?,
        };
        if let Some(threshold) = step.threshold
            && base.compare(threshold)? != Ordering::Greater
        {
            amount = Num::ZERO;
        }
        if step.compounds {
            running = running.plus(amount)?;
        }
        amounts.push(amount);
    }
    Ok(amounts)
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn fx() -> Fx {
        let rates = r#"[{"code":"usd","rate":"0.9"},{"code":"USD","rate":0.92},{"code":"JPY","rate":"0"},
            {"code":"GBP","rate":"abc"},{"code":"CHF"},{"code":"TRY","rate":"10000000000000000000000"},"x",{"code":"PLN","rate":" 0.23 "}]"#;
        Fx::new(Some(" euro"), Some(rates)).unwrap()
    }

    fn cost(total: &str, quantity: &str, metadata: Value, fx: &Fx) -> String {
        let metadata = metadata.as_object().unwrap();
        let line = Line { unit: "m2", description: "", quantity, unit_rate: "1", total, metadata };
        line.cost(fx).unwrap().to_string()
    }

    #[test]
    fn decimals_of_currencies() {
        for (code, places) in [("EUR", 2), (" jpy ", 0), ("KWD", 3), ("", 2), ("XXX", 2)] {
            assert_eq!(minor_units(code), places, "{code}");
        }
    }

    #[test]
    fn factors() {
        let fx = fx();
        assert_eq!(fx.base, "EUR");
        for (code, factor) in [("", Some("1")), ("EUR", Some("1")), ("USD", Some("0.92")), ("PLN", Some("0.23"))] {
            assert_eq!(fx.factor(code).unwrap().map(|factor| factor.to_string()).as_deref(), factor, "{code}");
        }
        for code in ["JPY", "GBP", "CHF", "TRY", "AED"] {
            assert!(fx.factor(code).unwrap().is_none(), "{code}");
        }
        assert_eq!(Fx::default().factor("USD").unwrap().unwrap().to_string(), "1");
    }

    #[test]
    fn costs() {
        let fx = fx();
        assert_eq!(cost("100.50", "2", json!({}), &fx), "100.50");
        assert_eq!(cost("oops", "2", json!({}), &fx), "0");
        assert_eq!(cost("100.50", "2", json!({"currency": " usd "}), &fx), "92.4600");
        assert_eq!(cost("100.50", "2", json!({"currency": " ", "project_currency": "USD"}), &fx), "92.4600");
        assert_eq!(cost("100.50", "2", json!({"currency": "AED"}), &fx), "0");
        assert_eq!(cost("100.50", "2", json!({"gaeb_provis": " WithoutTotal"}), &fx), "0");
        let own = json!([{"quantity": 1.5, "unit_rate": "4"}, "x", {"currency": "eur"}]);
        assert_eq!(cost("100.50", "2", json!({"resources": own}), &fx), "100.50");
        let mixed = json!([{"quantity": 1.5, "unit_rate": "4"}, {"quantity": 2, "unit_rate": 10, "currency": "USD"}]);
        assert_eq!(cost("100.50", "2", json!({"resources": mixed, "currency": "USD"}), &fx), "48.80");
        let unknown = json!([{"quantity": 1.5, "unit_rate": "4"}, {"quantity": 2, "unit_rate": 10, "currency": "AED"}]);
        assert_eq!(cost("100.50", "2", json!({"resources": unknown}), &fx), "12.0");
        assert_eq!(cost("100.50", "2", json!({"resources": mixed_in_no_currency()}), &Fx::default()), "40");
    }

    fn mixed_in_no_currency() -> Value {
        json!([{"quantity": 2, "unit_rate": 10, "currency": "USD"}])
    }

    #[test]
    fn kinds_of_rows() {
        let metadata = Object::new();
        let line = |unit, description, quantity, unit_rate| Line {
            unit,
            description,
            quantity,
            unit_rate,
            total: "9",
            metadata: &metadata,
        };
        for unit in ["", " Section "] {
            assert!(line(unit, "x", "0", "0.00").is_section().unwrap());
            assert!(line(unit, "x", "", "abc").is_section().unwrap());
            assert!(!line(unit, "x", "1", "0").is_section().unwrap());
        }
        assert!(!line("m", "x", "0", "0").is_section().unwrap());
        assert!(line("m", " ", "0.0", "5").is_empty().unwrap());
        assert!(!line("m", " ", "1", "5").is_empty().unwrap());
        assert!(!line("m", "x", "0", "5").is_empty().unwrap());
    }

    /// Expected values are what `boq/service.py` answers for the same rows: `_resource_total_in_base`,
    /// `_derived_unit_rate_str` with the quantities per unit and per position, and `_round_currency`.
    #[test]
    fn as_python_prices_resources() {
        let rows = json!([
            {"quantity": "1.2345", "unit_rate": "87.65", "quantity_for_position": "1.2345"},
            {"quantity": 2, "unit_rate": "10.005", "currency": "usd", "quantity_for_position": 2},
            {"quantity": "3", "unit_rate": null, "currency": "USD", "quantity_for_position": "3"},
            {"quantity": "0.5", "unit_rate": "1234.567", "currency": "AED", "quantity_for_position": "0.5"},
        ]);
        let rows: Vec<&Object> = rows.as_array().unwrap().iter().filter_map(Value::as_object).collect();
        let whole = json!({"resource_quantity_basis": "per_position"});
        let (whole, unit) = (whole.as_object().unwrap(), Object::new());
        let seven = Num::new(7, 0);
        for (base, total, rounded, rate, per_position) in [
            ("EUR", "126.4870620", "126.49", "126.4900", "18.0700"),
            ("JPY", "126.4870620", "126", "126.0000", "18.0000"),
            ("KWD", "126.4870620", "126.487", "126.4870", "18.0700"),
            ("", "745.497425", "745.50", "745.5000", "106.5000"),
        ] {
            let rates = r#"[{"code":"USD","rate":"0.9137"},{"code":"AED","rate":"0"}]"#;
            let fx = Fx::new(Some(base), Some(rates)).unwrap();
            let sum = rows_total(rows.iter().copied(), &fx, |row| finite_amount_of(row.get("quantity"))).unwrap();
            assert_eq!((sum.to_string(), fx.round(sum).unwrap().to_string()), (total.into(), rounded.into()), "{base}");
            assert_eq!(derived_rate(&rows, &unit, seven, &fx).unwrap().to_string(), rate, "{base}");
            assert_eq!(derived_rate(&rows, whole, seven, &fx).unwrap().to_string(), per_position, "{base}");
        }
    }

    /// `_compute_total`.
    #[test]
    fn as_python_totals_a_line() {
        let num = |text: &str| Num::read(text).unwrap().unwrap_or(Num::ZERO);
        for (quantity, rate, total) in [
            ("2.5", "0.00005", "0.0001"),
            ("2.5", "0.00015", "0.0004"),
            ("3", "0", "0.0000"),
            ("0", "9.99", "0.0000"),
            ("-1.5", "0.00003", "-0.0000"),
            ("12.345", "87.6543", "1082.0923"),
        ] {
            assert_eq!(line_total(num(quantity), num(rate)).unwrap().to_string(), total, "{quantity} x {rate}");
        }
    }
}
