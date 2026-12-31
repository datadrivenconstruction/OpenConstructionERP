//! The preferential procurement score of a bid, `score_pppfa`. It changes nothing.

use oe_core::{Change, Ctx, Events, History, Principal, Reply, Stop, Written, num::Num};
use serde_json::json;

const WORDS: Stop = Stop::Forward("Python words or reads this");
/// `PPPFA_THRESHOLD_ZAR`: up to here the price weighs 80 points.
const THRESHOLD: Num = Num::new(50_000_000, 0);

/// An amount written with digits and a point only; any other form is Python's.
fn amount(text: &str) -> Result<Num, Stop> {
    if !text.bytes().all(|b| b.is_ascii_digit() || b == b'.') {
        return Err(WORDS);
    }
    Num::read(text)?.ok_or(WORDS)
}

pub(crate) async fn score(ctx: Ctx, _: Principal, change: Change) -> Result<Written, Stop> {
    let bid = amount(ctx.query("bid_price").ok_or(WORDS)?)?;
    let lowest = amount(ctx.query("lowest_acceptable_price").ok_or(WORDS)?)?;
    let points = ctx.query("preference_points").map(amount).transpose()?.unwrap_or(Num::ZERO);
    let estimate = ctx.query("estimated_value").map(amount).transpose()?;
    if !bid.is_positive() || !lowest.is_positive() || bid.compare(lowest)?.is_lt() {
        return Err(WORDS);
    }
    let system = match ctx.query("system").filter(|system| ["80/20", "90/10"].contains(system)) {
        Some(system) => system,
        None if estimate.unwrap_or(bid).compare(THRESHOLD)?.is_le() => "80/20",
        None => "90/10",
    };
    let weight = Num::new(if system == "80/20" { 80 } else { 90 }, 0);
    let cap = Num::HUNDRED.minus(weight)?;
    let awarded = if points.compare(cap)?.is_le() { points } else { cap };
    let raw = weight.times(Num::ONE.minus(bid.minus(lowest)?.over(lowest)?)?)?;
    let price = if raw.is_negative() { Num::ZERO } else { raw }.round_even(2)?;
    let reply = Reply::json(&json!({
        "system": system,
        "price_weight": weight,
        "preference_weight": cap,
        "bid_price": bid,
        "lowest_acceptable_price": lowest,
        "price_points": price,
        "preference_points": awarded.round_even(2)?,
        "total_points": price.plus(awarded)?.round_even(2)?,
        "formula": "Ps = W * (1 - (Pt - P_min) / P_min)",
    }))?;
    let history = History::Silent("a score is worked out and nothing is kept");
    Ok(change.done(reply, history, Events::Silent("and nothing is told")))
}
