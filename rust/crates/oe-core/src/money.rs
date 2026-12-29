//! Money: an exact decimal that crosses the API as a string, never as a float.

use std::fmt;

use rust_decimal::{Decimal, RoundingStrategy};
use serde::{Serialize, Serializer};
use sqlx::{
    Decode, Postgres, Type,
    error::BoxDynError,
    postgres::{PgTypeInfo, PgValueFormat, PgValueRef},
};

/// An exact amount. The scale is part of the value: `1.50` stays `1.50`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct Money(pub Decimal);

impl Money {
    /// Round half away from zero to exactly `places` decimals (Python's `ROUND_HALF_UP`).
    #[must_use]
    pub fn round(self, places: u32) -> Self {
        let mut value = self.0.round_dp_with_strategy(places, RoundingStrategy::MidpointAwayFromZero);
        value.rescale(places);
        // Python keeps the sign of an amount that rounds to zero.
        value.set_sign_negative(self.0.is_sign_negative() && !self.0.is_zero());
        Self(value)
    }
}

/// The text of Python's `str(Decimal)`, which turns to an exponent for very small numbers.
impl fmt::Display for Money {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let digits = self.0.mantissa().unsigned_abs().to_string();
        let scale = self.0.scale() as usize;
        if self.0.is_sign_negative() {
            f.write_str("-")?;
        }
        if scale == 0 {
            f.write_str(&digits)
        } else if digits.len() > scale {
            let (whole, part) = digits.split_at(digits.len() - scale);
            write!(f, "{whole}.{part}")
        } else if scale - digits.len() < 6 {
            write!(f, "0.{digits:0>scale$}")
        } else {
            let (first, rest) = digits.split_at(1);
            let point = if rest.is_empty() { "" } else { "." };
            write!(f, "{first}{point}{rest}E-{}", scale + 1 - digits.len())
        }
    }
}

impl Serialize for Money {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.collect_str(self)
    }
}

impl Type<Postgres> for Money {
    fn type_info() -> PgTypeInfo {
        <Decimal as Type<Postgres>>::type_info()
    }
}

/// Unlike `Decimal`, this keeps the scale of a zero: the driver reads `0.00` as `0`.
impl<'r> Decode<'r, Postgres> for Money {
    fn decode(value: PgValueRef<'r>) -> Result<Self, BoxDynError> {
        let scale = match value.format() {
            PgValueFormat::Binary => Some(wire_scale(value.as_bytes()?)?),
            PgValueFormat::Text => None,
        };
        let mut amount = <Decimal as Decode<Postgres>>::decode(value)?;
        if let Some(scale) = scale {
            amount.rescale(scale);
            if amount.scale() != scale {
                return Err("an amount with more digits than can be kept exactly".into());
            }
        }
        Ok(Self(amount))
    }
}

/// The number of decimals in a binary `NUMERIC`: the last of its four leading 16-bit fields.
fn wire_scale(bytes: &[u8]) -> Result<u32, BoxDynError> {
    match bytes {
        [_, _, _, _, _, _, high, low, ..] => Ok(u32::from(u16::from_be_bytes([*high, *low]))),
        _ => Err("a NUMERIC that is cut short".into()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn money(value: &str) -> Money {
        Money(value.parse().unwrap())
    }

    #[test]
    fn is_written_as_an_exact_string() {
        assert_eq!(serde_json::to_string(&money("1234.50")).unwrap(), "\"1234.50\"");
        assert_eq!(Money(money("0.1").0 + money("0.2").0).to_string(), "0.3");
    }

    #[test]
    fn is_written_like_python() {
        for text in ["0", "0.0", "0.00", "0.000000", "0.000001", "12.50", "-0.0010", "100", "0.05"] {
            assert_eq!(money(text).to_string(), text);
        }
        for (value, text) in
            [("0.0000000", "0E-7"), ("0.00000000", "0E-8"), ("0.0000001", "1E-7"), ("-0.00000012", "-1.2E-7")]
        {
            assert_eq!(money(value).to_string(), text);
        }
    }

    #[test]
    fn rounds_half_up() {
        for (value, text) in
            [("1.125", "1.13"), ("-1.125", "-1.13"), ("2", "2.00"), ("-0.0010", "-0.00"), ("0", "0.00")]
        {
            assert_eq!(money(value).round(2).to_string(), text);
        }
        assert_eq!(Money(money("10.0").0 - money("10.0").0).round(2).to_string(), "0.00");
    }

    #[test]
    fn reads_the_scale_from_the_wire() {
        assert_eq!(wire_scale(&[0, 0, 0, 0, 0, 0, 0, 2]).unwrap(), 2);
        assert!(wire_scale(&[0, 0]).is_err());
    }
}
