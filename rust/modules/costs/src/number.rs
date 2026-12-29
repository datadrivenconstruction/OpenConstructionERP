//! Numbers in stored text and stored JSON, taken over only when Python certainly reads them alike.

use rust_decimal::Decimal;
use serde_json::Value;

/// Python computes with 28 digits. Anything longer would be rounded there.
const MOST: u128 = 10_u128.pow(28);

/// A plain decimal such as `-12.50`, exactly. `None` for every other text.
pub fn plain(text: &str) -> Option<Decimal> {
    let digits = text.strip_prefix('-').unwrap_or(text);
    let (whole, part) = digits.split_once('.').unwrap_or((digits, "0"));
    let ok = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
    if !ok(whole) || !ok(part) {
        return None;
    }
    let value = Decimal::from_str_exact(text).ok()?;
    let lost_sign = value.is_zero() && digits != text;
    (fits(value) && !lost_sign).then_some(value)
}

fn fits(value: Decimal) -> bool {
    value.mantissa().unsigned_abs() < MOST
}

/// The product, unless it would have to be rounded.
pub fn times(a: Decimal, b: Decimal) -> Option<Decimal> {
    if a.is_zero() || b.is_zero() {
        // The library drops the decimals of a product that is zero.
        return Decimal::try_from_i128_with_scale(0, a.scale() + b.scale()).ok();
    }
    let product = a.checked_mul(b)?;
    (product.scale() == a.scale() + b.scale() && fits(product)).then_some(product)
}

/// The sum, unless it would have to be rounded. Adding zero does not widen the scale.
pub fn plus(a: Decimal, b: Decimal) -> Option<Decimal> {
    if a.is_zero() || b.is_zero() {
        return Some(if a.is_zero() { b } else { a });
    }
    let sum = a.checked_add(b)?;
    (sum.scale() == a.scale().max(b.scale()) && fits(sum)).then_some(sum)
}

/// Whether Python writes every number in the value as it is written here. It turns to an exponent
/// for very small and very large fractions, and reads whole numbers of any length exactly.
pub fn alike(value: &Value) -> bool {
    match value {
        Value::Number(number) => match number.as_f64() {
            Some(fraction) if number.is_f64() => {
                (fraction == 0.0 && fraction.is_sign_positive()) || (1e-4..1e16).contains(&fraction.abs())
            }
            _ => true,
        },
        Value::Array(items) => items.iter().all(alike),
        Value::Object(fields) => fields.values().all(alike),
        _ => true,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn plain_decimals() {
        for (text, value) in [("0", "0"), ("0.00", "0.00"), ("007.50", "7.50"), ("-1.5", "-1.5")] {
            assert_eq!(plain(text).unwrap().to_string(), value);
        }
        for odd in ["", "-", ".5", "5.", "1e3", " 1", "+1", "1_0", "NaN", "-0", "-0.0", "1,5", "\u{661}"] {
            assert!(plain(odd).is_none(), "{odd}");
        }
        assert!(plain(&"9".repeat(28)).is_some());
        assert!(plain(&"9".repeat(29)).is_none());
        assert!(plain(&format!("0.{}1", "0".repeat(28))).is_none());
    }

    #[test]
    fn never_rounds_in_silence() {
        let number = |text: &str| plain(text).unwrap();
        assert_eq!(times(number("1.50"), number("2.0")).unwrap().to_string(), "3.000");
        assert_eq!(plus(number("1.5"), number("0.25")).unwrap().to_string(), "1.75");
        assert_eq!(times(number("0"), number("1.2345")).unwrap().to_string(), "0.0000");
        assert_eq!(plus(number("0.00"), number("5")).unwrap(), number("5"));
        let long = number("1.234567890123456789");
        assert!(times(long, long).is_none());
        assert!(plus(number("9999999999999999999999999999"), number("0.5")).is_none());
    }

    #[test]
    fn fractions_written_alike() {
        for text in ["[1.5,0.0001,1234567890123456.0,0.0,-2.25]", r#"{"a":[18446744073709551615]}"#, r#""1e-9""#] {
            let value: Value = serde_json::from_str(text).unwrap();
            assert!(alike(&value), "{text}");
            assert_eq!(serde_json::to_string(&value).unwrap(), text);
        }
        for text in ["0.00001", "1e16", "[99999999999999999999]", r#"{"a":-0.0}"#] {
            assert!(!alike(&serde_json::from_str(text).unwrap()), "{text}");
        }
    }
}
