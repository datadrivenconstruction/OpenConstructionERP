//! Putting the quotes of a request on one basis before ranking them: `rfq_bidding/comparison.py`.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Money, Stop,
    json::record,
    text::{id, py_strip},
};
use serde::Serialize;
use serde_json::{Map, Value};
use time::{Date, Duration, Month, OffsetDateTime};

use crate::{
    dec::{Dec, Half},
    plug::{Plug, Priced, ScopeLine, gaps},
    rfq::{LineRow, Quote, RfqRow},
};

const BEST_VALUE: &str = "best_value";

/// Python's `parse_money`: nothing for a missing or empty value.
fn amount(raw: Option<&str>) -> Result<Option<Dec>, Stop> {
    match raw.map(py_strip) {
        None | Some("") => Ok(None),
        Some(text) => Dec::parse(text).map(Some),
    }
}

fn hundred() -> Dec {
    Dec::int(100)
}

/// A unit folded for comparing. Letters that Python folds differently are left to it.
fn folded(unit: &str) -> Result<String, Stop> {
    let unit = py_strip(unit);
    if unit.chars().any(|c| matches!(c, 'ß' | 'ẞ' | 'ſ' | 'µ' | 'ς' | 'ϐ'..='ϵ' | '\u{fb00}'..='\u{fb17}')) {
        return Err(Stop::Forward("a unit that folds differently"));
    }
    Ok(unit.to_lowercase())
}

fn day(text: &str) -> Option<Date> {
    let number = |range: std::ops::Range<usize>| {
        text.get(range)
            .filter(|part| part.bytes().all(|b| b.is_ascii_digit()))
            .and_then(|part| part.parse::<u32>().ok())
    };
    let dashed = text.get(4..5) == Some("-") && text.get(7..8) == Some("-");
    if !dashed {
        return None;
    }
    let month = Month::try_from(u8::try_from(number(5..7)?).ok()?).ok()?;
    Date::from_calendar_date(i32::try_from(number(0..4)?).ok()?, month, u8::try_from(number(8..10)?).ok()?).ok()
}

/// The date part of a stored moment, Python's `parse_date`.
fn stated_day(raw: Option<&str>) -> Result<Option<Date>, Stop> {
    let text = py_strip(raw.unwrap_or_default());
    if !text.starts_with(|c: char| c.is_ascii_digit()) {
        return Ok(None);
    }
    // Python also reads the basic form and the week dates.
    if text.get(4..5) != Some("-") || text.get(7..8) != Some("-") {
        return Err(Stop::Forward("a date in another form"));
    }
    Ok(day(text))
}

/// A line a supplier is asked to price.
struct Wanted {
    id: String,
    reference: String,
    unit: String,
}

/// A human reference for a scope line: its number, code and description.
fn reference(line: &LineRow) -> String {
    let number = if line.line_no == 0 { String::new() } else { line.line_no.to_string() };
    let code = py_strip(line.code.as_deref().unwrap_or_default());
    let mut description = py_strip(&line.description).to_owned();
    if description.chars().count() > 40 {
        description = description.chars().take(37).chain("...".chars()).collect();
    }
    let head: Vec<&str> = [number.as_str(), code].into_iter().filter(|part| !part.is_empty()).collect();
    let head = if head.is_empty() { "?".to_owned() } else { head.join("-") };
    if description.is_empty() { head } else { format!("{head} ({description})") }
}

/// A quote while it is being restated.
struct Restated {
    bid_id: String,
    contact: String,
    status: String,
    is_late: bool,
    admitted: bool,
    currency: String,
    headline: Option<Dec>,
    rate: Option<Dec>,
    converted: Option<Dec>,
    adjustments: Dec,
    included: usize,
    normalised: Option<Dec>,
    covered: usize,
    coverage: Dec,
    uncovered: Vec<String>,
    excluded: Vec<String>,
    extra: usize,
    line_total: Option<Dec>,
    technical: Option<Dec>,
    price_score: Option<Dec>,
    total_score: Option<Dec>,
    reasons: Vec<&'static str>,
    notes: Vec<&'static str>,
    rank: Option<usize>,
    raw_total: Option<Dec>,
    plug_total: Dec,
    plugged_total: Option<Dec>,
    plugs_applied: bool,
    plugs: Vec<Plug>,
}

/// Whether the quote may rank at all, before any arithmetic.
fn standing(quote: &Quote) -> (Vec<&'static str>, Vec<&'static str>, bool) {
    let (mut reasons, mut notes) = (Vec::new(), Vec::new());
    let status = status_of(quote);
    let admitted = !py_strip(quote.bid.admitted_at.as_deref().unwrap_or_default()).is_empty();
    if status == "withdrawn" {
        reasons.push("withdrawn");
    }
    if status == "disqualified" {
        reasons.push("disqualified");
    }
    if quote.bid.is_late || status == "late" {
        if admitted {
            notes.push("late_admitted");
        } else {
            reasons.push("late_not_admitted");
        }
    }
    (reasons, notes, admitted)
}

fn status_of(quote: &Quote) -> &str {
    let status = py_strip(&quote.bid.status);
    if status.is_empty() { "received" } else { status }
}

/// The quote's currency and the rate that takes it to the basis currency.
fn rate_of(quote: &Quote, basis: &str) -> Result<(String, Option<Dec>), Stop> {
    let currency = py_strip(&quote.bid.currency_code).to_uppercase();
    if currency.is_empty() || currency == basis {
        let currency = if currency.is_empty() { basis.to_owned() } else { currency };
        return Ok((currency, Some(Dec::int(1))));
    }
    let rate = quote.bid.exchange_rate.map(Dec::money).transpose()?.filter(|rate| rate.positive());
    Ok((currency, rate))
}

fn lines_of_prices(quote: &Quote) -> Result<Vec<(Option<String>, Dec)>, Stop> {
    quote
        .prices
        .iter()
        .map(|price| Ok((price.rfq_line_id.clone().map(id).transpose()?, Dec::money(price.amount)?)))
        .collect()
}

struct Basis<'a> {
    currency: &'a str,
    wanted: &'a [Wanted],
    full_scope: bool,
    today: Date,
}

fn restate(quote: &Quote, basis: &Basis<'_>, mut plugs: Vec<Plug>) -> Result<Restated, Stop> {
    let (mut reasons, mut notes, admitted) = standing(quote);

    let headline = amount(Some(&quote.bid.bid_amount))?.filter(|headline| headline.positive());
    if headline.is_none() {
        reasons.push("amount_unreadable");
    }
    let (currency, rate) = rate_of(quote, basis.currency)?;
    match rate {
        None => reasons.push("currency_not_converted"),
        Some(rate) if rate.order(Dec::int(1)).is_ne() => notes.push("converted_to_basis_currency"),
        Some(_) => {}
    }
    let converted = headline.zip(rate).map(|(headline, rate)| headline.mul(rate));

    let mut adjustments = Dec::ZERO;
    let mut included = 0;
    for row in &quote.adjustments {
        if row.included_in_bid {
            included += 1;
            continue;
        }
        let value = Dec::money(row.amount)?;
        let mut other = py_strip(&row.currency_code).to_uppercase();
        if other.is_empty() {
            other.clone_from(&currency);
        }
        let moved = if other == basis.currency {
            value
        } else if other == currency {
            match rate {
                Some(rate) => value.mul(rate),
                None => {
                    reasons.push("currency_not_converted");
                    continue;
                }
            }
        } else {
            reasons.push("adjustment_currency_not_converted");
            continue;
        };
        adjustments = adjustments.add(moved);
        if !moved.is_zero() {
            notes.push("adjusted_for_exclusions");
        }
    }

    let by_id: HashMap<&str, &Wanted> = basis.wanted.iter().map(|line| (line.id.as_str(), line)).collect();
    let mut covered: HashSet<String> = HashSet::new();
    let mut excluded = Vec::new();
    let mut extra = 0;
    let mut line_total: Option<Dec> = None;
    for (row, (line_id, value)) in quote.prices.iter().zip(lines_of_prices(quote)?) {
        if !row.is_excluded {
            line_total = Some(line_total.unwrap_or(Dec::ZERO).add(value));
        }
        let Some(target) = line_id.as_deref().and_then(|line| by_id.get(line)) else {
            if line_id.is_none() {
                extra += 1;
            }
            continue;
        };
        if row.is_excluded {
            excluded.push(target.reference.clone());
            continue;
        }
        let (quoted, asked) = (folded(&row.unit)?, folded(&target.unit)?);
        if !quoted.is_empty() && !asked.is_empty() && quoted != asked {
            let factor = row.unit_conversion_factor.map(Dec::money).transpose()?;
            if !factor.is_some_and(Dec::positive) {
                reasons.push("unit_not_convertible");
            }
        }
        covered.insert(target.id.clone());
    }
    let uncovered: Vec<String> =
        basis.wanted.iter().filter(|line| !covered.contains(&line.id)).map(|line| line.reference.clone()).collect();
    if !uncovered.is_empty() || !excluded.is_empty() {
        notes.push("partial_scope");
        if basis.full_scope {
            reasons.push("scope_not_covered");
        }
    }
    if extra > 0 {
        notes.push("extra_lines_priced");
    }
    // A cent per line rounds up quickly, so a small difference is no news.
    let tolerance = Dec::parse("0.05")?;
    if let (Some(total), Some(headline)) = (line_total, headline)
        && total.sub(headline).abs().above(tolerance)
    {
        notes.push("lines_disagree_with_total");
    }
    if let Some(submitted) = stated_day(quote.bid.submitted_at.as_deref())?
        && quote.bid.validity_days > 0
    {
        let until = submitted
            .checked_add(Duration::days(i64::from(quote.bid.validity_days)))
            .ok_or(Stop::Forward("a validity beyond the calendar"))?;
        if until < basis.today {
            notes.push("validity_expired");
        }
    }

    let apply = !basis.full_scope;
    if apply
        && !plugs.is_empty()
        && let (Some(total), Some(headline)) = (line_total, headline)
        && headline.sub(total).above(tolerance)
    {
        // The lump sum may already cover the unlisted items, so no plug is added on top.
        reasons.push("lump_sum_exceeds_lines_needs_clarification");
        plugs.clear();
    }
    if apply && line_total.is_none() && !uncovered.is_empty() && !confirmed(&record(&quote.bid.metadata)?) {
        reasons.push("lump_sum_scope_unconfirmed");
    }
    let plug_total = plugs.iter().fold(Dec::ZERO, |total, plug| total.add(plug.amount));
    if apply && plugs.iter().any(|plug| plug.source == "none") {
        notes.push("gap_not_pluggable");
    }
    let applied = apply && !plugs.is_empty();
    if applied {
        notes.push("ranked_on_plugged_total");
    }

    let raw_total = converted.map(|converted| converted.add(adjustments));
    let plugged_total = raw_total.map(|total| total.add(plug_total));
    let normalised = if apply { plugged_total } else { raw_total };
    if normalised.is_some_and(|total| !total.positive()) {
        reasons.push("normalised_total_not_positive");
    }
    let coverage = if basis.wanted.is_empty() {
        Dec::int(1)
    } else {
        Dec::int(covered.len() as u64).div(Dec::int(basis.wanted.len() as u64))?
    };
    let technical = amount(quote.bid.technical_score.as_deref())?;
    once(&mut reasons);
    once(&mut notes);
    Ok(Restated {
        bid_id: id(quote.bid.id.clone())?,
        contact: py_strip(&quote.bid.bidder_contact_id).to_owned(),
        status: status_of(quote).to_owned(),
        is_late: quote.bid.is_late,
        admitted,
        currency,
        headline,
        rate,
        converted,
        adjustments,
        included,
        normalised: normalised.filter(|_| reasons.is_empty()),
        covered: covered.len(),
        coverage,
        uncovered,
        excluded,
        extra,
        line_total,
        technical,
        price_score: None,
        total_score: None,
        reasons,
        notes,
        rank: None,
        raw_total,
        plug_total,
        plugged_total,
        plugs_applied: applied,
        plugs,
    })
}

/// Each entry once, where it first stood.
fn once(entries: &mut Vec<&'static str>) {
    let mut seen = HashSet::new();
    entries.retain(|entry| seen.insert(*entry));
}

/// Python's `bool()` of the recorded confirmation.
fn confirmed(metadata: &Map<String, Value>) -> bool {
    match metadata.get("scope_confirmed") {
        None | Some(Value::Null) => false,
        Some(Value::Bool(value)) => *value,
        Some(Value::Number(value)) => value.as_f64() != Some(0.0),
        Some(Value::String(value)) => !value.is_empty(),
        Some(Value::Array(value)) => !value.is_empty(),
        Some(Value::Object(value)) => !value.is_empty(),
    }
}

/// Price and technical score blended into one number per quote.
fn score(quotes: &mut [Restated], weight: Dec) -> Result<(), Stop> {
    let Some(cheapest) = quotes.iter().filter_map(|quote| quote.normalised).min_by(|a, b| a.order(*b)) else {
        return Ok(());
    };
    for quote in quotes {
        let Some(total) = quote.normalised.filter(|total| total.positive()) else { continue };
        let Some(technical) = quote.technical else {
            quote.normalised = None;
            quote.reasons.push("technical_score_missing");
            continue;
        };
        let price = hundred().mul(cheapest).div(total)?;
        let blended = weight.mul(technical).add(hundred().sub(weight).mul(price)).div(hundred())?;
        quote.price_score = Some(price);
        quote.total_score = Some(blended);
    }
    Ok(())
}

#[derive(Serialize)]
struct PlugSource {
    line_id: String,
    line: String,
    amount: Money,
    source: &'static str,
    reason: &'static str,
}

#[derive(Serialize)]
struct Row {
    bid_id: String,
    bidder_contact_id: String,
    status: String,
    is_late: bool,
    admitted: bool,
    currency_code: String,
    headline_amount: Option<Money>,
    exchange_rate: Option<String>,
    converted_amount: Option<Money>,
    adjustments_applied: Money,
    adjustments_included: usize,
    normalised_amount: Option<Money>,
    lines_required: usize,
    lines_covered: usize,
    coverage: Money,
    uncovered_lines: Vec<String>,
    excluded_lines: Vec<String>,
    extra_lines: usize,
    line_total: Option<Money>,
    technical_score: Option<Money>,
    price_score: Option<Money>,
    total_score: Option<Money>,
    comparable: bool,
    reasons: Vec<&'static str>,
    notes: Vec<&'static str>,
    rank: Option<usize>,
    raw_total: Option<Money>,
    plug_total: Money,
    plugged_total: Option<Money>,
    plugs_applied: bool,
    plug_sources: Vec<PlugSource>,
}

fn money(value: Dec) -> Result<Money, Stop> {
    value.rounded(2, Half::Up)
}

fn ratio(value: Dec) -> Result<Money, Stop> {
    value.rounded(4, Half::Up)
}

fn row(quote: Restated, wanted: &[Wanted]) -> Result<Row, Stop> {
    let lines: HashMap<&str, &str> = wanted.iter().map(|line| (line.id.as_str(), line.reference.as_str())).collect();
    let plug_sources = quote
        .plugs
        .iter()
        .map(|plug| {
            Ok::<_, Stop>(PlugSource {
                line_id: plug.line_id.clone(),
                line: lines.get(plug.line_id.as_str()).copied().unwrap_or_default().to_owned(),
                amount: money(plug.amount)?,
                source: plug.source,
                reason: plug.reason,
            })
        })
        .collect::<Result<_, _>>()?;
    Ok(Row {
        comparable: quote.reasons.is_empty(),
        bid_id: quote.bid_id,
        bidder_contact_id: quote.contact,
        status: quote.status,
        is_late: quote.is_late,
        admitted: quote.admitted,
        currency_code: quote.currency,
        headline_amount: quote.headline.map(money).transpose()?,
        exchange_rate: quote.rate.map(|rate| rate.shown().map(|rate| rate.0.to_string())).transpose()?,
        converted_amount: quote.converted.map(money).transpose()?,
        adjustments_applied: money(quote.adjustments)?,
        adjustments_included: quote.included,
        normalised_amount: quote.normalised.map(money).transpose()?,
        lines_required: wanted.len(),
        lines_covered: quote.covered,
        coverage: ratio(quote.coverage)?,
        uncovered_lines: quote.uncovered,
        excluded_lines: quote.excluded,
        extra_lines: quote.extra,
        line_total: quote.line_total.map(money).transpose()?,
        technical_score: quote.technical.map(ratio).transpose()?,
        price_score: quote.price_score.map(ratio).transpose()?,
        total_score: quote.total_score.map(ratio).transpose()?,
        reasons: quote.reasons,
        notes: quote.notes,
        rank: quote.rank,
        raw_total: quote.raw_total.map(money).transpose()?,
        plug_total: money(quote.plug_total)?,
        plugged_total: quote.plugged_total.map(money).transpose()?,
        plugs_applied: quote.plugs_applied,
        plug_sources,
    })
}

#[derive(Serialize)]
pub(crate) struct Comparison {
    rfq_id: String,
    rfq_number: String,
    basis_currency: String,
    method: String,
    technical_weight: Money,
    require_full_scope: bool,
    as_of: String,
    lines_required: usize,
    recommended_bid_id: Option<String>,
    ranked: Vec<Row>,
    excluded: Vec<Row>,
}

/// The currency of the request, or the one currency all quotes name.
fn basis_currency(rfq: &RfqRow, quotes: &[Quote]) -> String {
    let stated = py_strip(&rfq.currency_code).to_uppercase();
    if !stated.is_empty() {
        return stated;
    }
    let mut quoted: HashSet<String> =
        quotes.iter().map(|quote| py_strip(&quote.bid.currency_code).to_uppercase()).collect();
    quoted.remove("");
    match quoted.len() {
        1 => quoted.into_iter().next().unwrap_or_default(),
        _ => String::new(),
    }
}

/// The estimate rate kept on a line, when it can be read as money of the basis currency.
fn estimate_rate(metadata: &Map<String, Value>, basis: &str) -> Result<Option<Dec>, Stop> {
    let stated = match metadata.get("estimate_currency") {
        None | Some(Value::Null) => String::new(),
        Some(Value::String(text)) => py_strip(text).to_uppercase(),
        Some(_) => return Err(Stop::Forward("an estimate currency that is no text")),
    };
    if !stated.is_empty() && stated != basis {
        return Ok(None);
    }
    let rate = match metadata.get("estimate_rate") {
        None | Some(Value::Null) => None,
        Some(Value::String(text)) => amount(Some(text))?,
        Some(Value::Number(number)) if number.is_u64() => number.as_u64().map(Dec::int),
        Some(_) => return Err(Stop::Forward("an estimate rate that is no text")),
    };
    Ok(rate.filter(|rate| rate.positive()))
}

/// A quote whose prices can set a plug and receive one.
struct Offered {
    bid_id: String,
    said: HashMap<String, Priced>,
    /// Lines priced at nothing on purpose.
    free: HashSet<String>,
}

/// The gaps of every quote that may rank, by the id of the quote.
fn plan(quotes: &[Quote], scope: &[ScopeLine], basis: &str) -> Result<HashMap<String, Vec<Plug>>, Stop> {
    let ids: HashSet<&str> = scope.iter().map(|line| line.id.as_str()).collect();
    let mut taking_part = Vec::new();
    for quote in quotes {
        // A quote with a lump sum only has no line to plug against.
        if !standing(quote).0.is_empty() || quote.prices.is_empty() {
            continue;
        }
        let Some(rate) = rate_of(quote, basis)?.1 else { continue };
        let mut said: HashMap<String, Priced> = HashMap::new();
        let mut free = HashSet::new();
        for (row, (line, value)) in quote.prices.iter().zip(lines_of_prices(quote)?) {
            let Some(line) = line.filter(|line| ids.contains(line.as_str())) else { continue };
            if row.is_excluded {
                said.entry(line).or_insert(Priced::Excluded);
                continue;
            }
            // A free line or a credit is an answer, not a gap.
            if !value.positive() {
                free.insert(line.clone());
            }
            let before = match said.get(&line) {
                Some(Priced::Amount(before)) => *before,
                _ => Dec::ZERO,
            };
            said.insert(line, Priced::Amount(before.add(value.mul(rate))));
        }
        taking_part.push(Offered { bid_id: id(quote.bid.id.clone())?, said, free });
    }
    let mut plans = HashMap::new();
    for (own, offered) in taking_part.iter().enumerate() {
        let mut found = gaps(scope, taking_part.len(), own, |at, line| taking_part[at].said.get(line))?;
        found.retain(|plug| !offered.free.contains(&plug.line_id));
        plans.insert(offered.bid_id.clone(), found);
    }
    Ok(plans)
}

pub(crate) fn compare(rfq: &RfqRow, lines: &[LineRow], quotes: &[Quote]) -> Result<Comparison, Stop> {
    let basis = basis_currency(rfq, quotes);
    let method = match py_strip(&rfq.evaluation_method) {
        "" => "lowest_price",
        method => method,
    };
    let now = OffsetDateTime::now_utc().date();

    let mut wanted = Vec::new();
    let mut scope = Vec::new();
    for line in lines.iter().filter(|line| !line.is_optional) {
        let line_id = id(line.id.clone())?;
        scope.push(ScopeLine {
            id: line_id.clone(),
            quantity: Dec::money(line.quantity)?,
            rate: estimate_rate(&record(&line.metadata)?, &basis)?,
        });
        wanted.push(Wanted { id: line_id, reference: reference(line), unit: line.unit.clone() });
    }

    let mut plans = plan(quotes, &scope, &basis)?;
    let on = Basis { currency: &basis, wanted: &wanted, full_scope: rfq.require_full_scope, today: now };
    let mut restated = Vec::with_capacity(quotes.len());
    for quote in quotes {
        let plugs = plans.remove(&id(quote.bid.id.clone())?).unwrap_or_default();
        restated.push(restate(quote, &on, plugs)?);
    }

    let mut weight = Dec::money(rfq.technical_weight)?;
    if weight.negative() {
        weight = Dec::ZERO;
    } else if weight.above(hundred()) {
        weight = hundred();
    }
    if method == BEST_VALUE {
        score(&mut restated, weight)?;
    }

    let (mut ranked, excluded): (Vec<Restated>, Vec<Restated>) =
        restated.into_iter().partition(|quote| quote.reasons.is_empty() && quote.normalised.is_some());
    ranked.sort_by(|a, b| {
        let by_score = if method == BEST_VALUE {
            b.total_score.unwrap_or(Dec::ZERO).order(a.total_score.unwrap_or(Dec::ZERO))
        } else {
            std::cmp::Ordering::Equal
        };
        by_score
            .then_with(|| a.normalised.unwrap_or(Dec::ZERO).order(b.normalised.unwrap_or(Dec::ZERO)))
            .then_with(|| a.contact.cmp(&b.contact))
            .then_with(|| a.bid_id.cmp(&b.bid_id))
    });
    for (at, quote) in ranked.iter_mut().enumerate() {
        quote.rank = Some(at + 1);
    }

    Ok(Comparison {
        rfq_id: id(rfq.id.clone())?,
        rfq_number: rfq.rfq_number.clone(),
        technical_weight: ratio(weight)?,
        require_full_scope: rfq.require_full_scope,
        as_of: format!("{:04}-{:02}-{:02}", now.year(), u8::from(now.month()), now.day()),
        lines_required: wanted.len(),
        recommended_bid_id: ranked.first().map(|quote| quote.bid_id.clone()),
        ranked: ranked.into_iter().map(|quote| row(quote, &wanted)).collect::<Result<_, _>>()?,
        excluded: excluded.into_iter().map(|quote| row(quote, &wanted)).collect::<Result<_, _>>()?,
        method: method.to_owned(),
        basis_currency: basis,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn days() {
        let read = |text: &str| stated_day(Some(text)).ok().flatten().map(|d| (d.year(), u8::from(d.month()), d.day()));
        assert_eq!(read("2026-05-01T12:00:00Z"), Some((2026, 5, 1)));
        assert_eq!(read(" 2026-05-01 "), Some((2026, 5, 1)));
        assert_eq!(read("2026-13-01"), None);
        assert_eq!(read("soon"), None);
        assert!(stated_day(Some("20260501")).is_err());
    }
}
