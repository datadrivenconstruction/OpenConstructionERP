//! The price that stands in for a line a quote left out: `bid_management/plugs.py`.

use oe_core::Stop;

use crate::dec::{Dec, Half};

/// What a quote says about one line: the amount, or that it leaves the line out.
#[derive(Clone, Copy)]
pub(crate) enum Priced {
    Amount(Dec),
    Excluded,
}

pub(crate) struct ScopeLine {
    pub id: String,
    pub quantity: Dec,
    /// The estimate rate, when it is positive and in the currency of the comparison.
    pub rate: Option<Dec>,
}

pub(crate) struct Plug {
    pub line_id: String,
    pub amount: Dec,
    pub source: &'static str,
    pub reason: &'static str,
}

/// The price of a line really priced.
fn price(entry: Option<&Priced>) -> Option<Dec> {
    match entry {
        Some(Priced::Amount(amount)) if amount.positive() => Some(*amount),
        _ => None,
    }
}

fn median(prices: &mut [Dec]) -> Result<Dec, Stop> {
    prices.sort_by(|a, b| a.order(*b));
    let middle = prices.len() / 2;
    if prices.len() % 2 == 1 { Ok(prices[middle]) } else { prices[middle - 1].add(prices[middle]).div(Dec::int(2)) }
}

/// The gaps of the quote at `own` among all the quotes that take part, one list of entries each.
///
/// `entry(quote, line)` is what a quote says about a line.
pub(crate) fn gaps<'a>(
    lines: &[ScopeLine],
    quotes: usize,
    own: usize,
    entry: impl Fn(usize, &str) -> Option<&'a Priced>,
) -> Result<Vec<Plug>, Stop> {
    let mut plugs = Vec::new();
    for line in lines {
        let said = entry(own, &line.id);
        if price(said).is_some() {
            continue;
        }
        let reason = if matches!(said, Some(Priced::Excluded)) { "excluded" } else { "missing" };
        let mut others: Vec<Dec> =
            (0..quotes).filter(|at| *at != own).filter_map(|at| price(entry(at, &line.id))).collect();
        let estimate = line.rate.map(|rate| rate.mul(line.quantity).quantize(2, Half::Even)).transpose()?;
        let (amount, source) = if others.len() >= 2 {
            (median(&mut others)?.quantize(2, Half::Even)?, if others.len() == 2 { "median_of_2" } else { "median" })
        } else if let Some(estimate) = estimate.filter(|estimate| estimate.positive()) {
            (estimate, "estimate")
        } else if let Some(other) = others.first() {
            (other.quantize(2, Half::Even)?, "single_bid")
        } else {
            (Dec::ZERO.quantize(2, Half::Even)?, "none")
        };
        plugs.push(Plug { line_id: line.id.clone(), amount, source, reason });
    }
    Ok(plugs)
}
