//! What a bill costs, without a database: conversion into the currency of the project, the rate the
//! resources of a line give, the line, and the markup cascade. Python is `boq/service.py`.
//!
//! Lines are stored to four places, half even. What a total adds up is named by [`Rounding`]; this
//! Python knows only [`Rounding::Total`], the next one adds `boq/calculation_basis.py`.

use std::{borrow::Cow, cmp::Ordering, collections::HashMap};

use serde_json::{Map, Value};
use uuid::Uuid;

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

/// The rule of a total. A total itself is rounded half up to the minor unit under either.
#[derive(Debug, Default, Clone, Copy, PartialEq, Eq)]
pub enum Rounding {
    /// Lines and markups are added up unrounded.
    #[default]
    Total,
    /// Each line and markup is rounded to the minor unit first, so that the total is their sum.
    Lines,
}

/// The rule of an open bill. `Lines` from the move onto the next Python on.
pub const IN_USE: Rounding = Rounding::Total;

/// The currency of a project and its rates: units of that currency for one unit of another.
#[derive(Debug, Default)]
pub struct Fx {
    pub base: String,
    rates: HashMap<String, String>,
    pub rounding: Rounding,
    /// Escalation factors recorded at approval, by markup.
    pub escalation: HashMap<Uuid, Num>,
    /// Whether these are the values a locked bill was approved with.
    pub approved: bool,
}

/// `rate_map`: a stored list of rates by upper-case code; entries without both are skipped.
fn rate_map(entries: &Value) -> Result<HashMap<String, String>, Stop> {
    let mut rates = HashMap::new();
    for entry in entries.as_array().into_iter().flatten().filter_map(Value::as_object) {
        let code = py_strip(&text_of(entry, "code")?).to_uppercase();
        let rate = py_strip(&text_of(entry, "rate")?).to_owned();
        if !code.is_empty() && !rate.is_empty() {
            rates.insert(code, rate);
        }
    }
    Ok(rates)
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
        let base = py_strip(&short).to_uppercase();
        Ok(Self { base, rates: rate_map(&stored)?, rounding: IN_USE, ..Self::default() })
    }

    /// `approved_rates`: what a locked bill is calculated with, from its `calculation_basis`, over
    /// the values of its project. Without a record it was approved under the rule of that time, at
    /// the rates of the project.
    pub fn approved(self, record: Option<&Value>) -> Result<Self, Stop> {
        let Some(record) = record.and_then(Value::as_object) else {
            return Ok(Self { rounding: Rounding::Total, approved: true, ..self });
        };
        let base = match record.get("base_currency").filter(|base| truthy(base)) {
            Some(base) => shown(base)?.into_owned(),
            None => self.base,
        };
        let mut escalation = HashMap::new();
        for (markup, factor) in record.get("escalation").and_then(Value::as_object).into_iter().flatten() {
            if let (Ok(markup), Some(factor)) = (Uuid::parse_str(markup), Num::read(&shown(factor)?)?) {
                escalation.insert(markup, factor);
            }
        }
        let total = record.get("rounding").and_then(Value::as_str) == Some("total");
        Ok(Self {
            base: py_strip(&base).to_uppercase(),
            rates: rate_map(record.get("fx_rates").unwrap_or(&Value::Null))?,
            rounding: if total { Rounding::Total } else { Rounding::Lines },
            escalation,
            approved: true,
        })
    }

    /// The places a line and a markup are rounded to before they are added up, if they are.
    pub fn line_places(&self) -> Option<u32> {
        (self.rounding == Rounding::Lines).then(|| minor_units(&self.base))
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

    /// What the line adds to the total, in the base currency. Resources in a foreign currency are
    /// converted one by one, every other line counts with its stored total.
    pub fn cost(&self, fx: &Fx) -> Result<Num, Stop> {
        if py_strip(&text_of(self.metadata, "gaeb_provis")?).to_lowercase() == "withouttotal" {
            return fx.line_places().map_or(Ok(Num::ZERO), |places| Num::ZERO.round(places));
        }
        let mut foreign = false;
        for row in self.resources() {
            let code = row_currency(row)?;
            foreign = foreign || !code.is_empty() && code != fx.base;
        }
        let stored = |text: &str| -> Result<Num, Stop> { Ok(Num::read(text)?.unwrap_or(Num::ZERO)) };
        let Some(places) = fx.line_places() else {
            if foreign {
                let rate = rows_total(self.resources(), fx, |row| amount_of(row.get("quantity")))?;
                return rate.times(stored(self.quantity)?);
            }
            return fx.convert(stored(self.total)?, &self.currency());
        };
        // Under the line rule, rows without a quantity price nothing and the stored total counts.
        let mut counted = false;
        for row in self.resources() {
            counted = counted || !finite_amount_of(row.get("quantity"))?.is_zero();
        }
        let total = if foreign && counted {
            let rows: Vec<&Object> = self.resources().collect();
            let quantity = stored(self.quantity)?;
            line_total(quantity, derived_rate(&rows, self.metadata, quantity, fx)?)?
        } else {
            fx.convert(stored(self.total)?, &self.currency())?
        };
        // From 22 digits on a number is no amount.
        if total.abs().compare(RATE_LIMIT)? != Ordering::Less {
            return Ok(Num::ZERO);
        }
        total.round(places)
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
    cascade_rounded(direct_cost, tax_inclusive, steps, None)
}

/// The cascade with every amount rounded half away from zero to `places` before the next one is taken
/// on it, as [`Fx::line_places`] asks for.
pub fn cascade_rounded(
    direct_cost: Num,
    tax_inclusive: Num,
    steps: &[Step],
    places: Option<u32>,
) -> Result<Vec<Num>, Stop> {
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
        if let Some(places) = places {
            amount = amount.round(places)?;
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

    /// Expected values are what `boq/service.py` of the next Python answers: `LinePricer` under both
    /// rules and `_calculate_markup_amounts` with and without `round_lines`.
    #[test]
    fn as_next_python_prices_lines() {
        let rows = json!({"resources": [
            {"quantity": "1.2345", "unit_rate": "87.65"}, {"quantity": 2, "unit_rate": "10.005", "currency": "usd"},
            {"quantity": "3", "unit_rate": null, "currency": "USD"},
            {"quantity": "0.5", "unit_rate": "1234.567", "currency": "AED"}]});
        let idle = json!({"resources": [{"quantity": "0", "unit_rate": "5", "currency": "USD"}]});
        let (usd, gbp) = (json!({"currency": "usd"}), json!({"currency": "GBP"}));
        let (plain, out) = (json!({}), json!({"gaeb_provis": "WithoutTotal"}));
        let lines = [
            ("7", "7", &rows),
            ("7", "7.0050", &idle),
            ("3", "100.0050", &plain),
            ("2", "20.0098", &usd),
            ("2", "20", &gbp),
            ("2", "20", &out),
        ];
        let rates = json!([{"code": "usd", "rate": "0.9137"}, {"code": "AED", "rate": "0"}]);
        for (base, rule, expected) in [
            ("EUR", "lines", ["885.43", "7.01", "100.01", "18.28", "0.00", "0.00"]),
            ("EUR", "total", ["885.4094340", "0.0000", "100.0050", "18.28295426", "0", "0"]),
            ("JPY", "lines", ["882", "7", "100", "18", "0", "0"]),
            ("KWD", "lines", ["885.409", "7.005", "100.005", "18.283", "0.000", "0.000"]),
            ("", "lines", ["5218.50", "7.01", "100.01", "20.01", "20.00", "0.00"]),
            ("", "total", ["5218.481975", "0", "100.0050", "20.0098", "20", "0"]),
        ] {
            let record = json!({"rounding": rule, "base_currency": base, "fx_rates": rates});
            let fx = Fx::new(Some(base), None).unwrap().approved(Some(&record)).unwrap();
            for ((quantity, total, metadata), expected) in lines.iter().zip(expected) {
                let metadata = metadata.as_object().unwrap();
                let line = Line { unit: "m3", description: "x", quantity, unit_rate: "1", total, metadata };
                assert_eq!(line.cost(&fx).unwrap().to_string(), expected, "{base} {rule} {total}");
            }
        }
    }

    #[test]
    fn as_next_python_rounds_markups() {
        let step =
            |charge, on_running_sum, is_tax| Step { charge, on_running_sum, is_tax, compounds: true, threshold: None };
        let num = |text: &str| Num::read(text).unwrap().unwrap();
        let steps = [
            step(Charge::Percentage(num("12.5")), false, false),
            step(Charge::Percentage(num("7.3")), true, false),
            step(Charge::Fixed(num("0.005")), false, false),
            step(Charge::Percentage(num("19")), true, true),
        ];
        for (places, expected) in [
            (None, ["154.32125", "101.38906125", "0.005", "283.1542091375"]),
            (Some(2), ["154.32", "101.39", "0.01", "283.16"]),
            (Some(0), ["154", "101", "0", "283"]),
            (Some(3), ["154.321", "101.389", "0.005", "283.154"]),
        ] {
            let amounts = cascade_rounded(num("1234.57"), Num::ZERO, &steps, places).unwrap();
            let amounts: Vec<String> = amounts.iter().map(ToString::to_string).collect();
            assert_eq!(amounts, expected, "{places:?}");
        }
    }

    #[test]
    fn as_next_python_reads_a_basis() {
        let open = || Fx::new(Some("CHF"), Some(r#"[{"code":"USD","rate":"0.9"}]"#)).unwrap();
        let old = open().approved(None).unwrap();
        assert_eq!((old.base.as_str(), old.rounding, old.approved), ("CHF", Rounding::Total, true));
        assert_eq!(old.factor("USD").unwrap().unwrap().to_string(), "0.9");
        let record = json!({"base_currency": " usd ", "fx_rates": [{"code": "eur", "rate": " 1.1 "}, {"code": "", "rate": "2"}, 5],
                            "escalation": {"6ba7b810-9dad-11d1-80b4-00c04fd430c8": "1.05", "no": "2"}});
        let locked = open().approved(Some(&record)).unwrap();
        assert_eq!((locked.base.as_str(), locked.rounding, locked.line_places()), ("USD", Rounding::Lines, Some(2)));
        assert_eq!(locked.factor("EUR").unwrap().unwrap().to_string(), "1.1");
        assert_eq!(locked.factor("CHF").unwrap().map(|rate| rate.to_string()), None);
        assert_eq!(locked.escalation.values().map(ToString::to_string).collect::<Vec<_>>(), ["1.05"]);
    }
}
