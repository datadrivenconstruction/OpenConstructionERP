//! Amounts a purchase order keeps as text. Python reads them with `Decimal`; only the plain spelling is
//! read here, everything else is left to it.

use std::str::FromStr;

use oe_core::Stop;
use rust_decimal::{Decimal, RoundingStrategy};

const UNSURE: Stop = Stop::Forward("a stored amount Python reads in its own way");

/// Digits with at most one point, and nothing Python would keep as a negative zero.
pub(crate) fn plain(text: &str) -> Result<Decimal, Stop> {
    let digits = text.strip_prefix('-').unwrap_or(text);
    let (whole, part) = digits.split_once('.').map_or((digits, None), |(whole, part)| (whole, Some(part)));
    let number = |run: &str, most: usize| (1..=most).contains(&run.len()) && run.bytes().all(|b| b.is_ascii_digit());
    if !number(whole, 15) || part.is_some_and(|part| !number(part, 8)) {
        return Err(UNSURE);
    }
    let amount = Decimal::from_str(text).map_err(|_| UNSURE)?;
    if amount.is_zero() && text.starts_with('-') { Err(UNSURE) } else { Ok(amount) }
}

/// The sum with the decimals of the longer side, as Python adds.
pub(crate) fn add(total: Decimal, more: Decimal) -> Result<Decimal, Stop> {
    let mut sum = total.checked_add(more).ok_or(UNSURE)?;
    let scale = total.scale().max(more.scale());
    sum.rescale(scale);
    if sum.scale() != scale {
        return Err(UNSURE);
    }
    if sum.is_zero() {
        sum.set_sign_positive(true);
    }
    Ok(sum)
}

/// What is withheld of an order and what of that is still held, both as `str(Decimal)` would write them.
pub(crate) fn retainage(total: &str, percent: Decimal, released: &str) -> Result<(Decimal, Decimal), Stop> {
    let amount = |text: &str| if text.is_empty() { Ok(Decimal::ZERO) } else { plain(text) };
    let total = amount(total)?;
    let product = total.checked_mul(percent).and_then(|p| p.checked_div(Decimal::ONE_HUNDRED)).ok_or(UNSURE)?;
    let mut withheld = product.round_dp_with_strategy(4, RoundingStrategy::MidpointNearestEven);
    withheld.rescale(4);
    if withheld.scale() != 4 {
        return Err(UNSURE);
    }
    withheld.set_sign_negative(product.is_sign_negative() && !product.is_zero());
    let held = add(withheld, -amount(released)?)?;
    Ok((withheld, if held < Decimal::ZERO { Decimal::ZERO } else { held }))
}

#[cfg(test)]
mod tests {
    use oe_core::Money;

    use super::*;

    #[test]
    fn retention_of_an_order() {
        let of = |total: &str, percent: &str, released: &str| {
            let (withheld, held) = retainage(total, percent.parse().unwrap(), released).unwrap();
            format!("{} {}", Money(withheld), Money(held))
        };
        assert_eq!(of("1000", "5.00", "0"), "50.0000 50.0000");
        assert_eq!(of("0", "0.00", "0"), "0.0000 0.0000");
        assert_eq!(of("", "5.00", ""), "0.0000 0.0000");
        assert_eq!(of("1000.00", "5.00", "50"), "50.0000 0.0000");
        assert_eq!(of("1000.00", "5.00", "60.5"), "50.0000 0");
        assert_eq!(of("0.01", "0.50", "0"), "0.0000 0.0000");
        assert_eq!(of("0.03", "0.50", "0"), "0.0002 0.0002");
    }

    #[test]
    fn only_the_plain_spelling() {
        for text in ["1e3", " 1", "1_000", "NaN", "-0", "-0.00", "1.", ".5", "+1", "abc"] {
            assert!(plain(text).is_err(), "{text}");
        }
        assert_eq!(Money(add(Decimal::ZERO, plain("12.50").unwrap()).unwrap()).to_string(), "12.50");
    }
}
