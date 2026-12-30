//! The price figures of a package: the summary of its bids and the line-by-line parity of
//! `bid_management/analytics.py`. Every figure is exact decimal arithmetic.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Ctx, Money, Outcome, Principal, Reply, Stop,
    text::{id, py_strip},
};
use serde::Serialize;

use crate::{
    dec::{Dec, Half},
    leveling::{MatrixRow, built},
    opened,
};

#[derive(sqlx::FromRow)]
struct Submission {
    bidder_id: String,
    total_amount: Money,
    currency: String,
    completeness_score: Money,
    is_valid: bool,
    open_after_deadline: bool,
}

async fn submissions_of(ctx: &Ctx, package: &str) -> Result<Vec<Submission>, Stop> {
    Ok(sqlx::query_as(
        "SELECT s.bidder_id, s.total_amount, s.currency, s.completeness_score, s.is_valid, s.open_after_deadline \
         FROM oe_bid_management_submission s \
         JOIN oe_bid_management_invitation i ON i.id = s.invitation_id WHERE i.package_id = $1",
    )
    .bind(package)
    .fetch_all(&ctx.pool)
    .await?)
}

/// A currency with the bidder and total of every bid in it.
type Group<'a> = (String, Vec<(&'a str, Dec)>);

/// Positive totals of the valid bids by currency, in the order the currencies first appear.
fn by_currency(submissions: &[Submission]) -> Result<Vec<Group<'_>>, Stop> {
    let mut groups: Vec<Group<'_>> = Vec::new();
    for bid in submissions.iter().filter(|bid| bid.is_valid) {
        let total = Dec::money(bid.total_amount)?;
        if !total.positive() {
            continue;
        }
        let currency = py_strip(&bid.currency).to_uppercase();
        let entry = (bid.bidder_id.as_str(), total);
        match groups.iter_mut().find(|(code, _)| *code == currency) {
            Some((_, rows)) => rows.push(entry),
            None => groups.push((currency, vec![entry])),
        }
    }
    Ok(groups)
}

/// The first of the currencies with the most bids, Python's `max`.
fn dominant<'t, 'a: 't>(groups: impl Iterator<Item = &'t Group<'a>>) -> Option<&'t Group<'a>> {
    groups.reduce(|best, next| if next.1.len() > best.1.len() { next } else { best })
}

fn sum(values: &[Dec]) -> Dec {
    values.iter().fold(Dec::ZERO, |total, value| total.add(*value))
}

fn mean_and_variance(values: &[Dec]) -> Result<(Dec, Dec), Stop> {
    let count = Dec::int(values.len() as u64);
    let mean = sum(values).div(count)?;
    let squares: Vec<Dec> = values.iter().map(|value| value.sub(mean).mul(value.sub(mean))).collect();
    Ok((mean, sum(&squares).div(count)?))
}

/// Forty steps of Newton's method, as `analytics.py` and `detect_bid_outliers` take the root.
fn newton(value: Dec) -> Result<Dec, Stop> {
    if !value.positive() {
        return Ok(Dec::ZERO);
    }
    let mut x = value;
    for _ in 0..40 {
        x = x.add(value.div(x)?).div(Dec::int(2))?;
    }
    Ok(x)
}

fn cents(value: Dec) -> Result<Money, Stop> {
    value.rounded(2, Half::Even)
}

/// Python's `statistics.mean` of floats: the exact mean of the binary values, rounded once.
fn float_mean(values: &[f64]) -> Result<f64, Stop> {
    // Every value from 0.01 to a million is a whole number of these.
    const UNIT: i32 = 60;
    let mut total: u128 = 0;
    for value in values {
        if !(*value == 0.0 || (0.01..=1e6).contains(value)) {
            return Err(Stop::Forward("a completeness outside its range"));
        }
        total += (value * 2f64.powi(UNIT)) as u128;
    }
    if total == 0 {
        return Ok(0.0);
    }
    let count = values.len() as u128;
    let shift = total.leading_zeros();
    let scaled = total << shift;
    // The last bit records that something was left over, so the conversion rounds correctly.
    let quotient = (scaled / count) | u128::from(!scaled.is_multiple_of(count));
    Ok(quotient as f64 * 2f64.powi(-(UNIT + shift.cast_signed())))
}

#[derive(Serialize)]
struct Summary {
    package_id: String,
    count: usize,
    min_total: Option<Money>,
    max_total: Option<Money>,
    average_total: Option<Money>,
    std_dev_total: Option<Money>,
    completeness_avg: Option<Money>,
    valid_count: usize,
    late_count: usize,
    excluded_invalid_count: usize,
    currency: String,
    excluded_off_currency: usize,
    mixed_currency: bool,
}

pub(crate) async fn analytics(ctx: Ctx, user: Principal) -> Outcome {
    let package = ctx.id("package_id")?;
    opened(&ctx, &user, package).await?;
    let submissions = submissions_of(&ctx, package).await?;
    let valid_count = submissions.iter().filter(|bid| bid.is_valid).count();
    let groups = by_currency(&submissions)?;
    let report = dominant(groups.iter());
    let currency = report.map(|(code, _)| code.clone()).unwrap_or_default();
    let totals: Vec<Dec> = report.map(|(_, rows)| rows.iter().map(|(_, total)| *total).collect()).unwrap_or_default();
    let excluded_off_currency = groups.iter().map(|(_, rows)| rows.len()).sum::<usize>() - totals.len();

    let (mut low, mut high, mut average, mut deviation) = (None, None, None, None);
    if let (Some(min), Some(max)) = (
        totals.iter().copied().min_by(|a, b| a.order(*b)),
        totals.iter().copied().reduce(|best, next| if next.above(best) { next } else { best }),
    ) {
        let (mean, variance) = mean_and_variance(&totals)?;
        let root = if totals.len() > 1 { variance.sqrt() } else { Dec::ZERO };
        (low, high, average, deviation) =
            (Some(cents(min)?), Some(cents(max)?), Some(cents(mean)?), Some(cents(root)?));
    }

    let completeness: Vec<f64> = submissions
        .iter()
        .map(|bid| bid.completeness_score.0.to_string().parse::<f64>().map_err(|_| Stop::Forward("a completeness")))
        .collect::<Result<_, _>>()?;
    let completeness_avg = match completeness.is_empty() {
        true => None,
        false => Some(cents(Dec::parse(&float_mean(&completeness)?.to_string())?)?),
    };

    Reply::json(&Summary {
        package_id: package.to_owned(),
        count: submissions.len(),
        min_total: low,
        max_total: high,
        average_total: average,
        std_dev_total: deviation,
        completeness_avg,
        valid_count,
        late_count: submissions.iter().filter(|bid| bid.open_after_deadline).count(),
        excluded_invalid_count: submissions.len() - valid_count,
        currency,
        excluded_off_currency,
        mixed_currency: excluded_off_currency > 0,
    })
}

pub(crate) struct Screen {
    unit_price_threshold: Dec,
    dispersion_threshold: Dec,
    sigma_threshold: Dec,
    top_drivers: usize,
}

impl Screen {
    /// Only plain numbers are read here; Python reads and refuses the rest.
    pub(crate) fn read(ctx: &Ctx) -> Result<Self, Stop> {
        let other = || Stop::Forward("a threshold in another form");
        let threshold = |name: &str, default: u64| match ctx.query(name) {
            None => Ok(Dec::int(default)),
            Some(text)
                if text.len() <= 20
                    && text.starts_with(|c: char| c.is_ascii_digit())
                    && text.ends_with(|c: char| c.is_ascii_digit()) =>
            {
                Dec::parse(text)
            }
            Some(_) => Err(other()),
        };
        let top_drivers = match ctx.query("top_drivers") {
            None => 5,
            Some(text) if text.bytes().all(|b| b.is_ascii_digit()) => {
                text.parse::<usize>().ok().filter(|top| (1..=100).contains(top)).ok_or_else(other)?
            }
            Some(_) => return Err(other()),
        };
        Ok(Self {
            unit_price_threshold: threshold("unit_price_threshold_pct", 20)?,
            dispersion_threshold: threshold("high_dispersion_cv_pct", 30)?,
            sigma_threshold: threshold("sigma_threshold", 2)?,
            top_drivers,
        })
    }
}

#[derive(Serialize)]
struct LineCell {
    bidder_id: String,
    company_name: String,
    unit_price: Money,
    deviation_pct: Money,
    direction: &'static str,
    is_outlier: bool,
}

#[derive(Default, Serialize)]
struct LineStats {
    line_item_id: String,
    line_item_code: String,
    description: String,
    unit: String,
    is_mandatory: bool,
    bid_count: usize,
    median_unit_price: Option<Money>,
    mean_unit_price: Option<Money>,
    min_unit_price: Option<Money>,
    max_unit_price: Option<Money>,
    spread: Option<Money>,
    spread_pct: Option<Money>,
    cv_pct: Option<Money>,
    max_over_median: Option<Money>,
    high_dispersion: bool,
    outlier_count: usize,
    cells: Vec<LineCell>,
}

#[derive(Serialize)]
struct Driver {
    line_item_id: String,
    line_item_code: String,
    description: String,
    total_price: Money,
    contribution_pct: Money,
}

#[derive(Serialize)]
struct Health {
    outlier_line_count: usize,
    outlier_high_count: usize,
    outlier_low_count: usize,
    missing_mandatory_count: usize,
    missing_mandatory_codes: Vec<String>,
    abnormal_total: &'static str,
    consistency_score: Money,
    verdict: &'static str,
    flags: Vec<&'static str>,
}

#[derive(Serialize)]
struct BidFigures {
    bidder_id: String,
    company_name: String,
    bid_total: Money,
    priced_line_count: usize,
    cost_drivers: Vec<Driver>,
    health: Health,
}

#[derive(Serialize)]
struct FieldSummary {
    bid_count: usize,
    line_count: usize,
    priced_line_count: usize,
    high_dispersion_line_count: usize,
    high_dispersion_line_codes: Vec<String>,
    outlier_cell_count: usize,
    total_mean: Option<Money>,
    total_std_dev: Option<Money>,
    low_total_threshold: Option<Money>,
    high_total_threshold: Option<Money>,
    recommended_bidder_id: Option<String>,
    recommended_company_name: String,
    recommendation_reason: String,
}

#[derive(Serialize)]
struct Parity {
    package_id: String,
    currency: String,
    excluded_off_currency: usize,
    mixed_currency: bool,
    unit_price_threshold_pct: Money,
    high_dispersion_cv_pct: Money,
    sigma_threshold: Money,
    lines: Vec<LineStats>,
    bids: Vec<BidFigures>,
    summary: FieldSummary,
}

/// What one bidder gathers over the lines.
struct Rollup {
    bidder_id: String,
    company_name: String,
    total: Dec,
    /// Line id, code, description and price of every competing line.
    contributions: Vec<(String, String, String, Dec)>,
    above: usize,
    below: usize,
    missing: Vec<String>,
}

/// The figures of one line, and what it adds to each bidder.
fn line_stats(
    row: MatrixRow,
    screen: &Screen,
    left_out: &HashSet<&str>,
    bidders: &mut Vec<Rollup>,
    places: &mut HashMap<String, usize>,
) -> Result<LineStats, Stop> {
    let hundred = Dec::int(100);
    let mut competitive: Vec<(usize, String, String, Dec)> = Vec::new();
    for cell in row.cells {
        if left_out.contains(cell.bidder_id.as_str()) {
            continue;
        }
        let at = match places.get(&cell.bidder_id) {
            Some(at) => *at,
            None => {
                places.insert(cell.bidder_id.clone(), bidders.len());
                bidders.push(Rollup {
                    bidder_id: id(cell.bidder_id.clone())?,
                    company_name: cell.company_name.clone(),
                    total: Dec::ZERO,
                    contributions: Vec::new(),
                    above: 0,
                    below: 0,
                    missing: Vec::new(),
                });
                bidders.len() - 1
            }
        };
        let rollup = &mut bidders[at];
        if rollup.company_name.is_empty() {
            rollup.company_name.clone_from(&cell.company_name);
        }
        let (unit, total) = (Dec::money(cell.unit_price)?, Dec::money(cell.total_price)?);
        if row.is_mandatory && !unit.positive() && !total.positive() {
            rollup.missing.push(row.line_item_code.clone());
        }
        let competes = matches!(cell.inclusion_status.as_str(), "included" | "alternative" | "noted");
        if competes && total.positive() {
            rollup.total = rollup.total.add(total);
            rollup.contributions.push((
                row.line_item_id.clone(),
                row.line_item_code.clone(),
                row.description.clone(),
                total,
            ));
        }
        if competes && unit.positive() {
            competitive.push((at, rollup.bidder_id.clone(), cell.company_name, unit));
        }
    }

    let mut stats = LineStats {
        line_item_id: row.line_item_id,
        line_item_code: row.line_item_code,
        description: row.description,
        unit: row.unit,
        is_mandatory: row.is_mandatory,
        bid_count: competitive.len(),
        ..LineStats::default()
    };
    let mut units: Vec<Dec> = competitive.iter().map(|(.., unit)| *unit).collect();
    units.sort_by(|a, b| a.order(*b));
    let (Some(&low), Some(&high)) = (units.first(), units.last()) else { return Ok(stats) };
    let middle = units.len() / 2;
    let median =
        if units.len() % 2 == 1 { units[middle] } else { units[middle - 1].add(units[middle]).div(Dec::int(2))? };
    let (mean, variance) = mean_and_variance(&units)?;
    let deviation = newton(variance)?;
    let spread = high.sub(low);
    let over = |part: Dec, whole: Dec| if whole.positive() { part.div(whole) } else { Ok(Dec::ZERO) };
    let spread_pct = if median.positive() { spread.div(median)?.mul(hundred) } else { Dec::ZERO };
    let cv_pct = if mean.positive() { deviation.div(mean)?.mul(hundred) } else { Dec::ZERO };

    for (at, bidder_id, company_name, unit) in competitive {
        let apart = if median.positive() { unit.sub(median).abs().div(median)?.mul(hundred) } else { Dec::ZERO };
        let is_outlier = median.positive() && apart.above(screen.unit_price_threshold);
        let direction = if unit.above(median) {
            "above"
        } else if unit.below(median) {
            "below"
        } else {
            "at"
        };
        if is_outlier {
            stats.outlier_count += 1;
            if direction == "above" {
                bidders[at].above += 1;
            } else {
                bidders[at].below += 1;
            }
        }
        stats.cells.push(LineCell {
            bidder_id,
            company_name,
            unit_price: unit.shown()?,
            deviation_pct: cents(apart)?,
            direction,
            is_outlier,
        });
    }

    stats.median_unit_price = Some(cents(median)?);
    stats.mean_unit_price = Some(cents(mean)?);
    stats.min_unit_price = Some(cents(low)?);
    stats.max_unit_price = Some(cents(high)?);
    stats.spread = Some(cents(spread)?);
    stats.spread_pct = Some(cents(spread_pct)?);
    stats.cv_pct = Some(cents(cv_pct)?);
    stats.max_over_median = Some(over(high, median)?.rounded(4, Half::Even)?);
    stats.high_dispersion = stats.bid_count >= 2 && cv_pct.above(screen.dispersion_threshold);
    Ok(stats)
}

/// Mean, deviation and the band around the mean of the bid totals, when there are two or more.
struct Band {
    mean: Dec,
    deviation: Dec,
    low: Dec,
    high: Dec,
}

fn band(totals: &[Dec], sigma: Dec) -> Result<Option<Band>, Stop> {
    if totals.len() < 2 {
        return Ok(None);
    }
    let (mean, variance) = mean_and_variance(totals)?;
    let deviation = newton(variance)?;
    let width = sigma.mul(deviation);
    Ok(Some(Band { mean, deviation, low: mean.sub(width), high: mean.add(width) }))
}

fn figures(rollup: Rollup, band: Option<&Band>, top: usize) -> Result<(BidFigures, Dec), Stop> {
    let total = rollup.total;
    let priced_line_count = rollup.contributions.len();
    let mut contributions = rollup.contributions;
    // Stable and highest first, so equal prices keep the order of the lines.
    contributions.sort_by(|a, b| b.3.order(a.3));
    let cost_drivers = contributions
        .into_iter()
        .take(top)
        .map(|(line_item_id, line_item_code, description, price)| {
            let share = if total.positive() { price.div(total)?.mul(Dec::int(100)) } else { Dec::ZERO };
            Ok::<_, Stop>(Driver {
                line_item_id,
                line_item_code,
                description,
                total_price: cents(price)?,
                contribution_pct: cents(share)?,
            })
        })
        .collect::<Result<_, _>>()?;

    let abnormal = match band.filter(|_| total.positive()) {
        Some(band) if total.below(band.low) => "low",
        Some(band) if total.above(band.high) => "high",
        _ => "normal",
    };
    let outliers = rollup.above + rollup.below;
    let missing = rollup.missing.len();
    let penalty = outliers * 5 + missing * 10 + if abnormal == "normal" { 0 } else { 15 };
    let consistency = Dec::int(100usize.saturating_sub(penalty) as u64);
    let mut flags = Vec::new();
    match abnormal {
        "low" => flags.push("abnormally_low_total"),
        "high" => flags.push("abnormally_high_total"),
        _ => {}
    }
    if missing > 0 {
        flags.push("missing_mandatory");
    }
    if outliers > 0 {
        flags.push("outlier_lines");
    }
    let verdict = if abnormal != "normal" || missing > 0 {
        "attention"
    } else if outliers > 0 {
        "review"
    } else {
        "clean"
    };
    let figures = BidFigures {
        bidder_id: rollup.bidder_id,
        company_name: rollup.company_name,
        bid_total: cents(total)?,
        priced_line_count,
        cost_drivers,
        health: Health {
            outlier_line_count: outliers,
            outlier_high_count: rollup.above,
            outlier_low_count: rollup.below,
            missing_mandatory_count: missing,
            missing_mandatory_codes: rollup.missing,
            abnormal_total: abnormal,
            consistency_score: cents(consistency)?,
            verdict,
            flags,
        },
    };
    Ok((figures, consistency))
}

fn reason(health: &Health) -> String {
    let outliers = match health.outlier_line_count {
        0 => "no outlier lines".to_owned(),
        count => format!("{count} outlier line(s)"),
    };
    let mandatory = match health.missing_mandatory_count {
        0 => "full mandatory coverage".to_owned(),
        count => format!("{count} missing mandatory line(s)"),
    };
    format!("Most consistent bid with {outliers} and {mandatory}.")
}

pub(crate) async fn parity(ctx: Ctx, user: Principal) -> Outcome {
    let package = ctx.id("package_id")?;
    let screen = Screen::read(&ctx)?;
    opened(&ctx, &user, package).await?;
    let (_, rows) = built(&ctx, package).await?;
    let submissions = submissions_of(&ctx, package).await?;
    // A bid without a recorded currency neither votes nor counts as foreign.
    if submissions.iter().any(|bid| bid.total_amount.0.is_sign_negative() && !bid.total_amount.0.is_zero()) {
        return Err(Stop::Forward("a negative total"));
    }
    let groups = by_currency(&submissions)?;
    let labelled = || groups.iter().filter(|(code, _)| !code.is_empty());
    let currency = dominant(labelled()).map(|(code, _)| code.clone()).unwrap_or_default();
    let foreign: Vec<&(&str, Dec)> =
        labelled().filter(|(code, _)| *code != currency).flat_map(|(_, rows)| rows).collect();
    let left_out: HashSet<&str> = foreign.iter().map(|(bidder, _)| *bidder).collect();

    let line_count = rows.len();
    let mut rollups = Vec::new();
    let mut places = HashMap::new();
    let lines: Vec<LineStats> = rows
        .into_iter()
        .map(|row| line_stats(row, &screen, &left_out, &mut rollups, &mut places))
        .collect::<Result<_, _>>()?;

    let totals: Vec<Dec> = rollups.iter().map(|rollup| rollup.total).filter(|total| total.positive()).collect();
    let band = band(&totals, screen.sigma_threshold)?;
    let mut bids = Vec::with_capacity(rollups.len());
    // Highest score first, then the lower total; the first of equals stays.
    let mut winner: Option<(Dec, Dec, usize)> = None;
    for rollup in rollups {
        let total = rollup.total;
        let (figures, score) = figures(rollup, band.as_ref(), screen.top_drivers)?;
        let shown = total.quantize(2, Half::Even)?;
        let better = winner
            .is_none_or(|(best, lowest, _)| score.above(best) || (score.order(best).is_eq() && shown.below(lowest)));
        if shown.positive() && better {
            winner = Some((score, shown, bids.len()));
        }
        bids.push(figures);
    }
    let winner = winner.map(|(.., at)| &bids[at]);

    let high_dispersion_line_codes: Vec<String> =
        lines.iter().filter(|line| line.high_dispersion).map(|line| line.line_item_code.clone()).collect();
    let summary = FieldSummary {
        bid_count: totals.len(),
        line_count,
        priced_line_count: lines.iter().filter(|line| line.bid_count > 0).count(),
        high_dispersion_line_count: high_dispersion_line_codes.len(),
        high_dispersion_line_codes,
        outlier_cell_count: lines.iter().map(|line| line.outlier_count).sum(),
        total_mean: band.as_ref().map(|band| cents(band.mean)).transpose()?,
        total_std_dev: band.as_ref().map(|band| cents(band.deviation)).transpose()?,
        low_total_threshold: band.as_ref().map(|band| cents(band.low)).transpose()?,
        high_total_threshold: band.as_ref().map(|band| cents(band.high)).transpose()?,
        recommended_bidder_id: winner.map(|bid| bid.bidder_id.clone()),
        recommended_company_name: winner.map(|bid| bid.company_name.clone()).unwrap_or_default(),
        recommendation_reason: winner.map(|bid| reason(&bid.health)).unwrap_or_default(),
    };

    Reply::json(&Parity {
        package_id: package.to_owned(),
        currency,
        excluded_off_currency: foreign.len(),
        mixed_currency: !foreign.is_empty(),
        unit_price_threshold_pct: screen.unit_price_threshold.shown()?,
        high_dispersion_cv_pct: screen.dispersion_threshold.shown()?,
        sigma_threshold: screen.sigma_threshold.shown()?,
        lines,
        bids,
        summary,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    // The expected values are CPython's `statistics.mean`.
    #[test]
    fn mean_of_floats() {
        assert_eq!(float_mean(&[0.1, 0.2, 0.3]).ok(), Some(0.2));
        assert_eq!(float_mean(&[66.7, 66.7, 100.0]).ok(), Some(77.8));
        assert_eq!(float_mean(&[0.0]).ok(), Some(0.0));
    }
}
