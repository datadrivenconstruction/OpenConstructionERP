//! Totals per firm, spread and outliers over the bids of a project. A sealed package that has
//! not been opened takes no part.

use std::collections::{BTreeSet, HashMap};

use oe_core::{Ctx, Money, Outcome, Principal, Reply, Stop, stored, text::id, text::py_strip};
use rust_decimal::Decimal;
use serde::Serialize;

#[derive(sqlx::FromRow)]
struct Row {
    id: String,
    company_name: String,
    total_amount: String,
    currency: String,
}

const BIDS: &str = "SELECT b.id, b.company_name, b.total_amount, b.currency FROM oe_tendering_bid b \
     JOIN oe_tendering_package p ON b.package_id = p.id WHERE p.project_id = $1 \
     AND NOT EXISTS (SELECT 1 FROM oe_tendering_sealing s WHERE s.package_id = p.id AND s.opened_at IS NULL)";

struct Bid {
    id: String,
    company: String,
    currency: String,
    total: Decimal,
}

#[derive(Serialize)]
struct Vendor {
    company_name: String,
    total: f64,
    currency: String,
    bid_count: usize,
}

#[derive(Serialize)]
struct Outlier {
    bid_id: String,
    company_name: String,
    total: f64,
    reason: &'static str,
}

#[derive(Serialize, Default)]
struct Spread {
    min: f64,
    max: f64,
    p25: f64,
    p50: f64,
    p75: f64,
    mean: f64,
    std: f64,
    sample_size: usize,
}

#[derive(Serialize, Default)]
struct Report {
    vendors: Vec<Vendor>,
    outliers: Vec<Outlier>,
    spread: Spread,
}

const LARGE: Stop = Stop::Forward("amounts beyond the exact range");

/// An amount written as a plain number. Python reads more spellings than these.
fn amount(text: &str) -> Result<Decimal, Stop> {
    if text.is_empty() {
        return Ok(Decimal::ZERO);
    }
    let digits = |part: &str, most: usize| (1..=most).contains(&part.len()) && part.bytes().all(|b| b.is_ascii_digit());
    let bare = text.strip_prefix('-').unwrap_or(text);
    let (whole, part) = bare.split_once('.').map_or((bare, None), |(whole, part)| (whole, Some(part)));
    if !digits(whole, 13) || part.is_some_and(|part| !digits(part, 4)) {
        return Err(Stop::Forward("an amount written in another way"));
    }
    text.parse().map_err(|_| LARGE)
}

/// Half up to cents, as the number Python writes.
fn cents(value: Decimal) -> Result<f64, Stop> {
    let number = Money(value).round(2).to_string().parse::<f64>().map_err(|_| LARGE)?;
    if stored::plain(number) { Ok(number) } else { Err(LARGE) }
}

/// The square root of `variance`, half up to cents. A float proposes it and exact squares of
/// the two half steps around it settle it.
fn root(variance: Decimal) -> Result<Decimal, Stop> {
    let guess = variance.to_string().parse::<f64>().map_err(|_| LARGE)?.sqrt();
    let mut steps: Decimal = format!("{:.0}", (guess * 100.0).round()).parse().map_err(|_| LARGE)?;
    let edge = |half_steps: Decimal| {
        let edge = half_steps.checked_div(Decimal::from(200)).ok_or(LARGE)?;
        edge.checked_mul(edge).ok_or(LARGE)
    };
    for _ in 0..4 {
        let twice = steps * Decimal::TWO;
        if steps > Decimal::ZERO && variance < edge(twice - Decimal::ONE)? {
            steps -= Decimal::ONE;
        } else if variance >= edge(twice + Decimal::ONE)? {
            steps += Decimal::ONE;
        } else {
            return Ok(steps / Decimal::ONE_HUNDRED);
        }
    }
    Err(LARGE)
}

fn sum<'a>(mut values: impl Iterator<Item = &'a Decimal>) -> Result<Decimal, Stop> {
    values.try_fold(Decimal::ZERO, |total, value| total.checked_add(*value).ok_or(LARGE))
}

fn report_of(bids: &[Bid]) -> Result<Report, Stop> {
    let mut counts: HashMap<&str, usize> = HashMap::new();
    for bid in bids {
        *counts.entry(&bid.currency).or_default() += 1;
    }
    let Some((dominant, _)) = counts.into_iter().max_by(|a, b| (a.1, a.0).cmp(&(b.1, b.0))) else {
        return Ok(Report::default());
    };

    // Firms in the order of their first bid, then by total, largest first.
    let mut places: HashMap<&str, usize> = HashMap::new();
    let mut firms: Vec<(&str, Decimal, BTreeSet<&str>, usize)> = Vec::new();
    for bid in bids {
        let at = *places.entry(&bid.company).or_insert_with(|| {
            firms.push((&bid.company, Decimal::ZERO, BTreeSet::new(), 0));
            firms.len() - 1
        });
        let firm = &mut firms[at];
        firm.1 = firm.1.checked_add(bid.total).ok_or(LARGE)?;
        firm.2.insert(&bid.currency);
        firm.3 += 1;
    }
    firms.sort_by_key(|firm| std::cmp::Reverse(firm.1));
    let vendors = firms
        .into_iter()
        .map(|(company, total, currencies, bid_count)| {
            // A firm with bids in two currencies gets no currency rather than a mixed total.
            let currency = if currencies.len() == 1 { currencies.into_iter().collect() } else { String::new() };
            Ok(Vendor { company_name: company.to_owned(), total: cents(total)?, currency, bid_count })
        })
        .collect::<Result<Vec<_>, Stop>>()?;

    // A bid without an amount is unpriced, so it takes no part in the spread.
    let cohort: Vec<&Bid> = bids.iter().filter(|bid| bid.currency == dominant && bid.total > Decimal::ZERO).collect();
    if cohort.is_empty() {
        return Ok(Report { vendors, ..Report::default() });
    }
    let mut sorted: Vec<Decimal> = cohort.iter().map(|bid| bid.total).collect();
    sorted.sort_unstable();
    let count = sorted.len();
    let at = |share: f64| {
        #[allow(clippy::cast_precision_loss, clippy::cast_possible_truncation, clippy::cast_sign_loss)]
        let index = ((count - 1) as f64 * share).round_ties_even() as usize;
        sorted[index.min(count - 1)]
    };
    let (p25, p50, p75) = (at(0.25), at(0.50), at(0.75));
    let number = Decimal::from(count);
    let total = sum(sorted.iter())?;
    let squares = sorted.iter().try_fold(Decimal::ZERO, |all, value| {
        value.checked_mul(*value).and_then(|square| all.checked_add(square)).ok_or(LARGE)
    })?;
    // n·Σx² − (Σx)² over n², exact until the one division.
    let spread_of = number
        .checked_mul(squares)
        .and_then(|left| total.checked_mul(total).and_then(|right| left.checked_sub(right)))
        .ok_or(LARGE)?;
    let variance = spread_of.checked_div(number * number).ok_or(LARGE)?;
    let spread = Spread {
        min: cents(sorted[0])?,
        max: cents(sorted[count - 1])?,
        p25: cents(p25)?,
        p50: cents(p50)?,
        p75: cents(p75)?,
        mean: cents(total.checked_div(number).ok_or(LARGE)?)?,
        std: cents(root(variance)?)?,
        sample_size: count,
    };

    let range = p75 - p25;
    let reach = range.checked_mul(Decimal::new(15, 1)).ok_or(LARGE)?;
    let (low, high) = (p25 - reach, p75 + reach);
    let mut outliers = Vec::new();
    if count >= 4 && range > Decimal::ZERO {
        for bid in cohort.iter().filter(|bid| bid.total < low || bid.total > high) {
            outliers.push(Outlier {
                bid_id: id(bid.id.clone())?,
                company_name: bid.company.clone(),
                total: cents(bid.total)?,
                reason: if bid.total < low { "too_low" } else { "too_high" },
            });
        }
    }
    Ok(Report { vendors, outliers, spread })
}

pub(crate) async fn report(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Row> = sqlx::query_as(BIDS).bind(ctx.project()?).fetch_all(&ctx.pool).await?;
    let bids = rows
        .into_iter()
        .map(|row| {
            let company = py_strip(&row.company_name);
            Ok(Bid {
                company: if company.is_empty() { "(unnamed)".to_owned() } else { company.to_owned() },
                currency: py_strip(&row.currency).to_uppercase(),
                total: amount(&row.total_amount)?,
                id: row.id,
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&report_of(&bids)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn decimal(text: &str) -> Decimal {
        text.parse().unwrap()
    }

    #[test]
    fn roots_round_half_up() {
        for (variance, wanted) in [("0", "0"), ("0.015625", "0.13"), ("0.015624", "0.12"), ("2", "1.41")] {
            assert_eq!(root(decimal(variance)).unwrap(), decimal(wanted), "{variance}");
        }
    }

    #[test]
    fn amounts() {
        assert_eq!(amount("").unwrap(), Decimal::ZERO);
        assert_eq!(amount("-12.50").unwrap(), decimal("-12.50"));
        for other in ["1e3", " 1", "NaN", "1,5", "1.", ".5", "12345678901234"] {
            assert!(amount(other).is_err(), "{other}");
        }
    }
}
