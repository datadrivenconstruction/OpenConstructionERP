//! Money: an exact decimal that crosses the API as a string, never as a float.

use rust_decimal::{Decimal, RoundingStrategy};
use serde::{Serialize, Serializer};

/// An exact amount. The scale is part of the value: `1.50` stays `1.50`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct Money(pub Decimal);

impl Money {
    /// Round half away from zero to exactly `places` decimals (Python's `ROUND_HALF_UP`).
    #[must_use]
    pub fn round(self, places: u32) -> Self {
        let mut value = self.0.round_dp_with_strategy(places, RoundingStrategy::MidpointAwayFromZero);
        value.rescale(places);
        Self(value)
    }
}

impl Serialize for Money {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.collect_str(&self.0)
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
        assert_eq!((money("0.1").0 + money("0.2").0).to_string(), "0.3");
    }

    #[test]
    fn rounds_half_up() {
        assert_eq!(money("1.125").round(2), money("1.13"));
        assert_eq!(money("-1.125").round(2), money("-1.13"));
        assert_eq!(money("2").round(2).0.to_string(), "2.00");
    }
}
