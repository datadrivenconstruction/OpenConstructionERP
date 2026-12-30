//! `apportion.py`: the largest remainder split at the cent, on integers. Amounts are cents, weights
//! are scaled alike, and a remainder is the one Python sees after dividing at 28 significant digits,
//! so equal shares of a cent are ranked as Python ranks them.

use std::collections::BTreeMap;

use oe_core::Stop;

pub type Parts = BTreeMap<String, i128>;

const PRECISION: usize = 28;

/// A stored decimal as an integer of its smallest unit. None if it has more places or is negative.
pub fn scaled(text: &str, places: usize) -> Option<i128> {
    let (whole, part) = text.split_once('.').unwrap_or((text, ""));
    if part.len() > places || !whole.bytes().chain(part.bytes()).all(|b| b.is_ascii_digit()) {
        return None;
    }
    format!("{whole}{part:0<places$}").parse().ok()
}

/// Cents as Python writes the quantized amount.
pub fn money(cents: i128) -> String {
    format!("{}.{:02}", cents / 100, cents % 100)
}

/// The whole cents of `numerator / total`, and the digits behind them as Python's rounded quotient
/// has them, trailing zeros cut, so that they compare as text.
fn divide(numerator: i128, total: i128) -> Option<(i128, Vec<u8>)> {
    let mut whole = numerator / total;
    let mut rest = numerator % total;
    let mut digits = Vec::new();
    let mut significant = if whole == 0 { 0 } else { whole.to_string().len() };
    while rest != 0 && significant < PRECISION {
        rest = rest.checked_mul(10)?;
        let digit = (rest / total) as u8;
        rest %= total;
        digits.push(digit);
        if significant > 0 || digit > 0 {
            significant += 1;
        }
    }
    // Half even on what the quotient leaves off.
    let twice = rest.checked_mul(2)?;
    let odd = digits.last().map_or(whole % 2 == 1, |d| d % 2 == 1);
    if twice > total || (twice == total && odd) {
        loop {
            match digits.pop() {
                Some(9) => continue,
                Some(d) => digits.push(d + 1),
                None => whole += 1,
            }
            break;
        }
    }
    while digits.last() == Some(&0) {
        digits.pop();
    }
    Some((whole, digits))
}

/// `allocate`: the parts add up to `amount` exactly. Empty without a positive total weight.
pub fn allocate(amount: i128, weights: &[(&str, i128)]) -> Result<Parts, Stop> {
    let too_large = || Stop::Forward("Python rounds a product this large");
    let total: i128 = weights.iter().map(|(_, weight)| weight).sum();
    let mut parts = Parts::new();
    if total <= 0 {
        return Ok(parts);
    }
    let mut remainders = Vec::with_capacity(weights.len());
    let mut given = 0;
    for (index, (unit, weight)) in weights.iter().enumerate() {
        let product = amount.checked_mul(*weight).filter(|p| *p < 10_i128.pow(PRECISION as u32));
        let (floor, behind) = divide(product.ok_or_else(too_large)?, total).ok_or_else(too_large)?;
        *parts.entry((*unit).to_string()).or_default() += floor;
        given += floor;
        remainders.push((behind, std::cmp::Reverse(index), *unit));
    }
    remainders.sort();
    let left = usize::try_from(amount - given).unwrap_or(0);
    for (_, _, unit) in remainders.iter().rev().take(left) {
        if let Some(part) = parts.get_mut(*unit) {
            *part += 1;
        }
    }
    Ok(parts)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn cents(amount: i128, weights: &[(&str, i128)]) -> Vec<i128> {
        allocate(amount, weights).ok().map(|parts| parts.into_values().collect()).unwrap_or_default()
    }

    #[test]
    fn a_left_cent_goes_to_the_first() {
        assert_eq!(cents(100, &[("a", 1), ("b", 1), ("c", 1)]), [34, 33, 33]);
    }

    #[test]
    fn a_longer_whole_part_keeps_fewer_digits() {
        // A third of a cent behind 0, 100 and 201 whole cents: Python keeps most digits behind 0.
        assert_eq!(cents(302, &[("a", 301), ("b", 1), ("c", 604)]), [100, 1, 201]);
    }
}
