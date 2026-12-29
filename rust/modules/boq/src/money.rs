//! What a line of a bill costs in the currency of its project.

use std::{cmp::Ordering, collections::HashMap};

use oe_core::{Stop, text::py_strip};
use serde_json::Value;

use crate::{
    num::Num,
    stored::{Fields, amount_of, text_of},
};

include!(concat!(env!("OUT_DIR"), "/minor_units.rs"));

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
pub fn row_currency(row: &Fields) -> Result<String, Stop> {
    Ok(py_strip(&text_of(row, "currency")?).to_uppercase())
}

/// The cost of resource rows in the base currency, by their `quantity` or by another reading of it.
pub fn rows_total<'a>(
    rows: impl IntoIterator<Item = &'a Fields>,
    fx: &Fx,
    quantity: impl Fn(&Fields) -> Result<Num, Stop>,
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
    pub metadata: &'a Fields,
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

    fn resources(&self) -> impl Iterator<Item = &Fields> {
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
        let metadata = Fields::new();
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
}
