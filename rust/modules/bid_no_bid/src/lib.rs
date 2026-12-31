//! Whether to bid for a tender: the scorecard of a tender and the ledger of a project. The first opening
//! of a card makes it, which is Python's, and so is every 409.

mod scorecard;

use http::StatusCode;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Refusal, Reply, Rule, State, Stop,
    num::Num,
    stored::{Id, Record, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;

/// The criteria with the weight each has when the card names none.
const CRITERIA: [(&str, i64); 5] =
    [("client", 20), ("capacity", 20), ("risk", 20), ("margin", 25), ("competition", 15)];
const BEST: u128 = 5;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("bid_no_bid.read"), rule: Rule::Shared };
    let module =
        Module::new("bid_no_bid").get("win_loss_ledger", "/api/v1/bid-no-bid/ledger", of_project, State::On, ledger);
    scorecard::declare(module)
}

#[derive(sqlx::FromRow)]
struct Card {
    id: Id,
    project_id: Id,
    tender_id: Id,
    tender: Option<String>,
    weights: Stored<Option<Record>>,
    scores: Stored<Option<Record>>,
    threshold: i32,
    decision: String,
    decision_reason: String,
    decided_at: Option<String>,
    entry: Option<String>,
    crm: Option<String>,
}

/// The ledger of bids says how a tender ended. While it does not, an opportunity of the same
/// project or of none may.
const CARDS: &str = concat!(
    "SELECT t.id, t.project_id, t.tender_id, p.name AS tender, t.weights::text AS weights, \
     t.scores::text AS scores, t.threshold, t.decision, t.decision_reason, ",
    oe_core::moment!("t.decided_at"),
    " AS decided_at, e.outcome AS entry, o.status AS crm FROM oe_bid_no_bid_scorecard t \
     LEFT JOIN oe_tendering_package p ON p.id = t.tender_id \
     LEFT JOIN oe_win_loss_entry e ON e.tender_id = t.tender_id \
     LEFT JOIN oe_crm_opportunity o ON o.id = t.opportunity_id \
          AND (o.project_id IS NULL OR o.project_id = t.project_id) \
     WHERE t.project_id = $1 ORDER BY t.created_at DESC LIMIT 500"
);

#[derive(Serialize)]
struct Row {
    id: Id,
    project_id: Id,
    tender_id: Id,
    tender_name: String,
    score: Option<String>,
    threshold: i32,
    recommendation: &'static str,
    decision: String,
    decision_reason: String,
    decided_at: Option<String>,
    outcome: String,
    outcome_source: &'static str,
}

#[derive(Default, Serialize)]
struct Summary {
    total: usize,
    bid: u128,
    no_bid: u128,
    undecided: u128,
    won: u128,
    lost: u128,
    win_rate_pct: Option<String>,
}

#[derive(Serialize)]
struct Ledger {
    summary: Summary,
    rows: Vec<Row>,
}

/// A whole number, also one written as a text. Everything else is no number.
fn whole(value: Option<&Value>) -> Result<Option<i64>, Stop> {
    const ODD: Stop = Stop::Forward("a number in a spelling only Python reads");
    match value {
        Some(Value::Number(number)) if number.is_f64() => Ok(None),
        Some(Value::Number(number)) => number.as_i64().map(Some).ok_or(ODD),
        Some(Value::String(text)) => {
            let digits = py_strip(text);
            let bare = digits.trim_start_matches('-');
            if !bare.is_ascii() {
                Err(ODD)
            } else if bare.is_empty() || !bare.bytes().all(|b| b.is_ascii_digit()) {
                Ok(None)
            } else {
                digits.parse().map(Some).map_err(|_| ODD)
            }
        }
        _ => Ok(None),
    }
}

/// 0 to 100 with one decimal, once every criterion is rated and there is a weight.
fn score(weights: &Record, scores: &Record) -> Result<Option<Num>, Stop> {
    let mut rated = true;
    let (mut total, mut got) = (0u128, 0u128);
    for (name, usual) in CRITERIA {
        let weight = whole(weights.get(name))?.unwrap_or(usual).max(0).unsigned_abs();
        let Some(rating) = whole(scores.get(name))? else {
            rated = false;
            continue;
        };
        let rating = u64::try_from(rating).map_err(|_| Stop::Forward("a rating below zero"))?;
        total += u128::from(weight);
        got += u128::from(weight) * u128::from(rating);
    }
    if !rated || total == 0 {
        return Ok(None);
    }
    Num::new(got, 0).times(Num::HUNDRED)?.over(Num::new(total * BEST, 0))?.round(1).map(Some)
}

fn counted(rows: &[Row]) -> Result<Summary, Stop> {
    let mut summary = Summary { total: rows.len(), ..Summary::default() };
    for row in rows {
        match row.decision.as_str() {
            "bid" => {
                summary.bid += 1;
                summary.won += u128::from(row.outcome == "won");
                summary.lost += u128::from(row.outcome == "lost");
            }
            "no_bid" => summary.no_bid += 1,
            "" => summary.undecided += 1,
            _ => {}
        }
    }
    let closed = summary.won + summary.lost;
    if closed > 0 {
        let share = Num::new(summary.won * 100, 0).over(Num::new(closed, 0))?;
        summary.win_rate_pct = Some(share.round_even(1)?.to_string());
    }
    Ok(summary)
}

async fn ledger(ctx: Ctx, _: Principal) -> Outcome {
    let cards: Vec<Card> = sqlx::query_as(CARDS).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    if cards.iter().any(|card| card.tender.is_none()) {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Tender not found").into());
    }
    let mut rows = Vec::with_capacity(cards.len());
    for card in cards {
        let score = score(&card.weights.0.unwrap_or_default(), &card.scores.0.unwrap_or_default())?;
        let recommendation = match score {
            None => "",
            Some(score) => {
                let least = Num::new(u64::from(card.threshold.unsigned_abs()).into(), 0);
                if card.threshold <= 0 || score.compare(least)?.is_ge() { "bid" } else { "no_bid" }
            }
        };
        let ended = card.entry.filter(|outcome| matches!(outcome.as_str(), "won" | "lost" | "withdrawn"));
        let (outcome, outcome_source) = match (ended, card.crm) {
            (Some(outcome), _) => (outcome, "ledger"),
            (None, Some(status)) if card.decision == "bid" && matches!(status.as_str(), "won" | "lost") => {
                (status, "crm")
            }
            _ => (String::new(), ""),
        };
        rows.push(Row {
            id: card.id,
            project_id: card.project_id,
            tender_id: card.tender_id,
            tender_name: card.tender.unwrap_or_default(),
            score: score.map(|score| score.to_string()),
            threshold: card.threshold,
            recommendation,
            decision: card.decision,
            decision_reason: card.decision_reason,
            decided_at: card.decided_at,
            outcome,
            outcome_source,
        });
    }
    Reply::json(&Ledger { summary: counted(&rows)?, rows })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn record(value: Value) -> Record {
        serde_json::from_value(value).unwrap_or_default()
    }

    #[test]
    fn a_card_is_scored_once_every_criterion_is_rated() {
        let all = record(json!({"client": 4, "capacity": "3", "risk": 5, "margin": 2, "competition": 1}));
        let shown =
            |weights: &Record, scores: &Record| score(weights, scores).ok().flatten().map(|score| score.to_string());
        // (80 + 60 + 100 + 50 + 15) * 100 / 500
        assert_eq!(shown(&Record::new(), &all), Some("61.0".into()));
        let mut some = all.clone();
        some.insert("risk".into(), json!(3.0));
        assert_eq!(shown(&Record::new(), &some), None);
        let nothing = record(json!({"client": 0, "capacity": 0, "risk": -5, "margin": 0, "competition": 0}));
        assert_eq!(shown(&nothing, &all), None);
    }

    #[test]
    fn numbers_are_read_as_python_does() {
        let read = |value: Value| whole(Some(&value)).ok();
        assert_eq!(read(json!(" -7 ")), Some(Some(-7)));
        assert_eq!(read(json!("7.0")), Some(None));
        assert_eq!(read(json!(true)), Some(None));
        assert_eq!(read(json!("--7")), None);
        assert_eq!(read(json!("٣")), None);
    }
}
