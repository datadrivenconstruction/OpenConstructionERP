//! Numbers a risk keeps as text. Python reads them into a `float` and writes that; amounts are
//! brought into the same form here without leaving the text.

use oe_core::{Stop, stored::plain};
use serde::Serialize;

/// Up to so many digits a `float` gives back the decimal it was read from.
const DIGITS: usize = 15;

/// The digits before and after the point of a plain decimal, without zeros that say nothing.
fn parts(text: &str) -> Option<(&str, &str)> {
    let (whole, rest) = text.split_once('.').unwrap_or((text, "0"));
    let digits = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
    let (whole, rest) = (digits(whole) && digits(rest)).then_some((whole, rest))?;
    let (whole, rest) = (whole.trim_start_matches('0'), rest.trim_end_matches('0'));
    (whole.len() + rest.len() <= DIGITS).then_some((whole, rest))
}

/// An amount as Python writes it: `1250.50` is `1250.5` and `7` is `7.0`.
#[derive(Debug, PartialEq, Serialize)]
#[serde(transparent)]
pub struct Amount(String);

impl TryFrom<String> for Amount {
    type Error = &'static str;

    fn try_from(text: String) -> Result<Self, Self::Error> {
        if text.is_empty() {
            return Ok(Self("0.0".to_owned()));
        }
        let (sign, digits) = text.strip_prefix('-').map_or(("", text.as_str()), |digits| ("-", digits));
        let (whole, rest) = parts(digits).ok_or("an amount in another form")?;
        let filled = |part: &str| if part.is_empty() { "0".to_owned() } else { part.to_owned() };
        Ok(Self(format!("{sign}{}.{}", filled(whole), filled(rest))))
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
#[serde(transparent)]
pub struct Probability(f64);

impl TryFrom<String> for Probability {
    type Error = &'static str;

    fn try_from(text: String) -> Result<Self, Self::Error> {
        if text.is_empty() {
            return Ok(Self(0.5));
        }
        let known = parts(&text).and_then(|_| text.parse().ok()).filter(|number| plain(*number));
        known.map(Self).ok_or("a probability in another form")
    }
}

/// `str(value)` of a number that is [`plain`].
pub fn python_float(value: f64) -> String {
    format!("{value:?}")
}

pub fn rank(severity: &str) -> f64 {
    match severity {
        "very_low" | "negligible" => 1.0,
        "medium" | "moderate" => 3.0,
        "high" | "major" => 4.0,
        "critical" | "catastrophic" => 5.0,
        // "low", "minor" and every unknown word.
        _ => 2.0,
    }
}

/// `round(probability * rank, 2)` in Python.
pub fn score(probability: Probability, severity: &str) -> Result<f64, Stop> {
    let product = probability.0 * rank(severity);
    // Only an eighth can lie exactly between two hundredths.
    if product * 8.0 % 2.0 == 1.0 {
        return Err(Stop::Forward("a score between two hundredths"));
    }
    format!("{product:.2}").parse().map_err(|_| Stop::Forward("a score that is no number"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn amounts() {
        for (text, written) in [
            ("", "0.0"),
            ("0", "0.0"),
            ("0.00", "0.0"),
            ("250000", "250000.0"),
            ("1250.50", "1250.5"),
            ("007.10", "7.1"),
            ("-3.25", "-3.25"),
            ("-0", "-0.0"),
            ("0.00001", "0.00001"),
            ("999999999999999", "999999999999999.0"),
        ] {
            assert_eq!(Amount::try_from(text.to_owned()), Ok(Amount(written.to_owned())), "{text}");
        }
        for text in ["1e5", " 1", "1,5", "nan", ".5", "5.", "1_000", "-", "1234567890123.456", "٣"] {
            assert!(Amount::try_from(text.to_owned()).is_err(), "{text}");
        }
    }

    #[test]
    fn scores() {
        let of = |text: &str, severity| score(Probability::try_from(text.to_owned()).unwrap(), severity);
        for (text, severity, wanted) in [
            ("0.7", "high", 2.8),
            ("", "critical", 2.5),
            ("0.35", "medium", 1.05),
            ("0.335", "negligible", 0.34),
            ("0.5", "unheard of", 1.0),
            ("0", "major", 0.0),
        ] {
            assert_eq!(of(text, severity).unwrap(), wanted, "{text} {severity}");
        }
        assert!(of("0.125", "very_low").is_err() && of("0.375", "low").is_ok());
        for text in ["0.00001", "-0.1", "50%", "1e-1"] {
            assert!(Probability::try_from(text.to_owned()).is_err(), "{text}");
        }
    }
}
