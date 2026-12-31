//! The rule set `bid_day`, `validators.py` of the module. Its words are in the code, in English.

use oe_core::{Ctx, Fail, Found, RuleSet, Stop, num::Num};
use serde_json::{Value, json};

use crate::board::{Board, Row, Totals, fmt, held};

/// One failure and the details Python states beside it.
struct Said {
    element: String,
    message: String,
    details: Value,
}

#[derive(Default)]
pub struct Subject {
    no_quote: Vec<Said>,
    open: Vec<Said>,
    stale: Vec<Said>,
    single: Vec<Said>,
    far: Vec<Said>,
}

static RULES: RuleSet<Subject> = RuleSet {
    name: "bid_day",
    checks: &[
        ("bid_day.package_has_quote", no_quote),
        ("bid_day.chosen_exclusions_resolved", open),
        ("bid_day.quote_not_stale", stale),
        ("bid_day.more_than_one_quote", single),
        ("bid_day.total_near_estimate", far),
    ],
};

fn no_quote(subject: &Subject) -> Found {
    said(&subject.no_quote)
}

fn open(subject: &Subject) -> Found {
    said(&subject.open)
}

fn stale(subject: &Subject) -> Found {
    said(&subject.stale)
}

fn single(subject: &Subject) -> Found {
    said(&subject.single)
}

fn far(subject: &Subject) -> Found {
    said(&subject.far)
}

fn said(found: &[Said]) -> Found {
    Ok(found.iter().map(|one| Fail::said(one.message.clone(), &one.element)).collect())
}

fn of_rows(subject: &mut Subject, row: &Row, stale_days: i64) -> Result<(), Stop> {
    let name = &row.name;
    let one = |message: String, element: &str, details: Value| Said { element: element.to_owned(), message, details };
    if row.quotes.is_empty() {
        let message = format!("{name} has no quote; the estimate figure is used.");
        subject.no_quote.push(one(message, &row.id, json!({"name": name})));
    }
    if let Some(quote) = row.chosen() {
        let count = quote.open()?;
        if count != 0 {
            let vendor = &quote.vendor;
            let message = format!("{name}: the chosen quote from {vendor} has {count} open exclusion(s).");
            subject.open.push(one(message, &row.id, json!({"name": name, "vendor": vendor, "count": count})));
        }
    }
    for quote in &row.quotes {
        if let Some(days) = quote.age.filter(|days| *days > stale_days) {
            let vendor = &quote.vendor;
            let message = format!("{name}: the quote from {vendor} is {days} days old.");
            subject.stale.push(one(message, &quote.id, json!({"name": name, "vendor": vendor, "days": days})));
        }
    }
    if row.quotes.len() == 1 {
        let message = format!("{name} rests on a single quote.");
        subject.single.push(one(message, &row.id, json!({"name": name})));
    }
    Ok(())
}

pub fn check(ctx: &Ctx, board: &Board, totals: &Totals, stale_days: i64, limit: &str) -> Result<Vec<Value>, Stop> {
    let mut subject = Subject::default();
    for row in &board.rows {
        of_rows(&mut subject, row, stale_days)?;
    }
    // The rule reads the figures as the totals print them.
    let direct = held(&fmt(totals.direct)?, Num::ZERO)?;
    let estimate = held(&fmt(totals.estimate)?, Num::ZERO)?;
    if !estimate.is_zero() {
        let deviation = direct.minus(estimate)?.over(estimate)?.times(Num::HUNDRED)?;
        let most = held(limit, Num::new(10, 0))?;
        if deviation.abs().compare(most)?.is_gt() {
            let pct = deviation.round_even(1)?.to_string();
            let most = most.to_string();
            let message = format!("Direct cost is {pct}% away from the estimate (limit {most}%).");
            let details = json!({"pct": pct, "limit": most});
            subject.far.push(Said { element: String::new(), message, details });
        }
    }
    let found = RULES.report(ctx, ctx.language, &subject)?;
    let all = [&subject.no_quote, &subject.open, &subject.stale, &subject.single, &subject.far];
    Ok(found
        .into_iter()
        .map(|finding| {
            let own = all
                .iter()
                .flat_map(|list| list.iter())
                .find(|one| one.message == finding.message && one.element == finding.element_ref);
            json!({
                "rule_id": finding.rule_id,
                "severity": finding.severity,
                "message": finding.message,
                "element_ref": Some(&finding.element_ref).filter(|element| !element.is_empty()),
                "details": own.map_or_else(|| json!({}), |one| one.details.clone()),
            })
        })
        .collect())
}
