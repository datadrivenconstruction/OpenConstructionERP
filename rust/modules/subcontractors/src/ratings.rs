//! The rating of a firm for a month, from scores or from what went wrong.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Refusal, Reply, State, Stop, Update,
    Written,
    body::{decimal, id, record, text},
    json, new_id,
    num::Num,
    stored::{Record, Stored, failed},
};
use serde_json::{Value, json};

use crate::{
    records::{Rating, rating},
    write::done,
};

const RATE: Access = Access::Permission("subcontractors.rate");
const COUNTED: [&str; 3] = ["ncr_count", "hse_incidents", "schedule_deviations_days"];

pub(crate) fn routes(module: Module) -> Module {
    module
        .write_body("update_rating", Method::POST, "/api/v1/subcontractors/ratings/", RATE, State::On, update)
        .write(
            "compute_monthly_rating",
            Method::POST,
            "/api/v1/subcontractors/subcontractors/{sub_id}/ratings/compute",
            Access::NoProject { permission: Some("subcontractors.rate"), reason: "a firm belongs to no project" },
            State::On,
            compute,
        )
        .reading(|ctx| month_of(ctx).map(drop))
}

/// `YYYY-MM`
fn month(text: &str) -> bool {
    text.len() == 7 && text.bytes().enumerate().all(|(at, b)| if at == 4 { b == b'-' } else { b.is_ascii_digit() })
}

fn month_of(ctx: &Ctx) -> Result<&str, Stop> {
    ctx.query("period").filter(|period| month(period)).ok_or(Stop::Forward("a period Python refuses"))
}

/// Quality, safety, schedule and cost.
type Four = [Num; 4];

/// `_clamp`
fn clamp(score: Num) -> Result<Num, Stop> {
    let most = Num::HUNDRED;
    let score = if score.is_negative() {
        Num::ZERO
    } else if score.compare(most)?.is_gt() {
        most
    } else {
        score
    };
    score.round(2)
}

/// Quality and safety weigh 30 percent each, schedule and cost 20.
fn overall(scores: Four) -> Result<Num, Stop> {
    let mut sum = Num::ZERO;
    for (score, weight) in scores.into_iter().zip([30, 30, 20, 20]) {
        sum = sum.plus(score.times(Num::new(weight, 2))?)?;
    }
    clamp(sum)
}

/// `_safe_int` of a count. Python reads more spellings than a whole number.
fn count(value: Option<&Value>) -> Result<i64, Stop> {
    match value {
        None | Some(Value::Null) => Ok(0),
        Some(Value::Number(number)) => number
            .as_i64()
            .filter(|number| number.unsigned_abs() < 1 << 40)
            .ok_or(Stop::Forward("a count that is no whole number")),
        Some(_) => Err(Stop::Forward("a count that is no number")),
    }
}

/// `str(value or 0)` of the variance
fn variance(value: Option<&Value>) -> Result<String, Stop> {
    match value {
        None | Some(Value::Null) => Ok("0".into()),
        Some(Value::Number(number)) if number.is_i64() => Ok(number.to_string()),
        Some(Value::String(text)) if Num::read(text)?.is_some_and(|number| number.to_string() == *text) => {
            Ok(text.clone())
        }
        Some(_) => Err(Stop::Forward("a variance that Python reads in its own way")),
    }
}

/// `compute_rating`: the scores, and what they come from.
fn rated(events: &Record) -> Result<(Four, Record), Stop> {
    if events.get("direct_scores").is_some_and(|scores| !scores.is_null()) {
        return Err(Stop::Forward("scores given beside the events"));
    }
    let less = |name: &str, each: i64| -> Result<Num, Stop> {
        let left = 100 - each.saturating_mul(count(events.get(name))?.max(0));
        clamp(Num::new(u128::try_from(left).unwrap_or(0), 0))
    };
    let variance = variance(events.get("cost_variance_percent"))?;
    let off = Num::read(&variance)?.unwrap_or(Num::ZERO).abs();
    let scores = [
        less(COUNTED[0], 15)?,
        less(COUNTED[1], 20)?,
        less(COUNTED[2], 2)?,
        clamp(Num::HUNDRED.minus(off.times(Num::new(3, 0))?)?)?,
    ];
    let mut basis = Record::new();
    for name in COUNTED {
        basis.insert(name.into(), events.get(name).cloned().unwrap_or_default());
    }
    basis.insert("cost_variance_percent".into(), variance.into());
    basis.insert("weights".into(), json!({"quality": "0.30", "hse": "0.30", "schedule": "0.20", "cost": "0.20"}));
    Ok((scores, basis))
}

pub struct New {
    firm: String,
    period: String,
    scores: Four,
    basis: Record,
    events: Option<Record>,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Two parts of one body: Python looks for each under its name.
        let data = fields.get("data", Some)?.required()?;
        let data = Fields::of(data).ok_or(Stop::Forward("a rating that is no object"))?;
        let score = |value: &Value| {
            decimal(5, 2)(value)
                .filter(|score| !score.is_negative() && score.compare(Num::HUNDRED).is_ok_and(|order| order.is_le()))
        };
        let mut scores = [Num::ZERO; 4];
        for (at, name) in ["quality_score", "hse_score", "schedule_score", "cost_score"].into_iter().enumerate() {
            scores[at] = data.get(name, score)?.or(Num::ZERO)?;
        }
        Ok(Self {
            firm: data.get("subcontractor_id", id)?.required()?,
            period: data.get("period", |value| text(7, 7)(value).filter(|period| month(period)))?.required()?,
            scores,
            basis: data.get("basis", record)?.or(Record::new())?,
            events: fields
                .get("events", |value| record(value).filter(|events| events.len() <= 50))?
                .optional()
                .filter(|events| !events.is_empty()),
        })
    }
}

/// Lock the firm, so that two ratings of a month wait for each other.
async fn lock(firm: &str, change: &mut Change) -> Result<(), Stop> {
    let found: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_subcontractors_subcontractor WHERE id = $1 FOR UPDATE")
            .bind(firm)
            .fetch_optional(change.db())
            .await?;
    found.map(drop).ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Subcontractor not found").into())
}

/// The rating of the month, and what it was made of.
async fn kept(firm: &str, period: &str, change: &mut Change) -> Result<Option<(String, Stored<Record>)>, Stop> {
    sqlx::query_as(
        "SELECT id, COALESCE(NULLIF(basis::text, 'null'), '{}') AS basis FROM oe_subcontractors_rating \
          WHERE subcontractor_id = $1 AND period = $2 FOR UPDATE",
    )
    .bind(firm)
    .bind(period)
    .fetch_optional(change.db())
    .await
    .map_err(failed)
}

/// Write the rating of the month and carry it to the firm.
async fn write(
    firm: &str,
    period: &str,
    before: Option<String>,
    scores: Four,
    basis: Record,
    change: &mut Change,
) -> Result<Rating, Stop> {
    let total = overall(scores)?.to_string();
    let [quality, hse, schedule, cost] = scores.map(|score| score.to_string());
    let basis = json::dumps(&Value::Object(basis));
    let id = if let Some(id) = before {
        let mut update = Update::new("oe_subcontractors_rating");
        for (column, score) in [
            ("quality_score", quality),
            ("hse_score", hse),
            ("schedule_score", schedule),
            ("cost_score", cost),
            ("overall_score", total.clone()),
        ] {
            update.put(column, score, "::text::numeric");
        }
        update.put("basis", basis, "::text::json");
        update.run(&id, change.db()).await?;
        id
    } else {
        let id = new_id();
        let made = sqlx::query(
            "INSERT INTO oe_subcontractors_rating (id, created_at, updated_at, subcontractor_id, period, \
             quality_score, hse_score, schedule_score, cost_score, overall_score, basis) \
             SELECT $1, t, t, $2, $3, $4::text::numeric, $5::text::numeric, $6::text::numeric, $7::text::numeric, \
                    $8::text::numeric, $9::text::json FROM clock_timestamp() t ON CONFLICT DO NOTHING",
        )
        .bind(&id)
        .bind(firm)
        .bind(period)
        .bind(quality)
        .bind(hse)
        .bind(schedule)
        .bind(cost)
        .bind(&total)
        .bind(basis)
        .execute(change.db())
        .await?;
        if made.rows_affected() == 0 {
            return Err(Stop::Forward("a rating that came in between"));
        }
        id
    };
    let mut parent = Update::new("oe_subcontractors_subcontractor");
    parent.put("rating_score", total, "::text::numeric");
    parent.run(firm, change.db()).await?;
    sqlx::query_as(concat!("SELECT ", rating!(), "FROM oe_subcontractors_rating t WHERE t.id = $1"))
        .bind(&id)
        .fetch_one(change.db())
        .await
        .map_err(failed)
}

/// Where a number came from stays inside.
fn answer(mut row: Rating) -> Result<Reply, Stop> {
    row.basis.0.shift_remove("sources");
    Reply::json(&row)
}

async fn update(_: Ctx, _: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    lock(&new.firm, &mut change).await?;
    let (scores, basis) = match &new.events {
        Some(events) => {
            let (scores, mut basis) = rated(events)?;
            basis.extend(new.basis);
            (scores, basis)
        }
        None => (new.scores, new.basis),
    };
    let before = kept(&new.firm, &new.period, &mut change).await?.map(|(id, _)| id);
    let row = write(&new.firm, &new.period, before, scores, basis, &mut change).await?;
    done(change, answer(row)?.created())
}

async fn compute(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let firm = ctx.id("sub_id")?;
    let period = month_of(&ctx)?;
    lock(firm, &mut change).await?;
    // Python counts the records of other modules where they name the firm. No shipped table does.
    let named: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() \
            AND (table_name, column_name) IN (('oe_ncr_ncr', 'responsible_subcontractor_id'), \
                ('oe_safety_incident', 'responsible_subcontractor_id'), \
                ('oe_schedule_activity', 'assigned_subcontractor_id')))",
    )
    .fetch_one(change.db())
    .await?;
    if named {
        return Err(Stop::Forward("records of other modules that name the firm"));
    }
    let (before, heard) = match kept(firm, period, &mut change).await? {
        Some((id, Stored(basis))) => (Some(id), basis),
        None => (None, Record::new()),
    };
    let (mut events, mut sources) = (Record::new(), Record::new());
    for name in COUNTED {
        let seen = count(heard.get(name))?;
        events.insert(name.into(), seen.max(0).into());
        sources.insert(name.into(), json!({"event": seen, "direct": 0}));
    }
    events.insert("cost_variance_percent".into(), heard.get("cost_variance_percent").cloned().unwrap_or_default());
    let (scores, mut basis) = rated(&events)?;
    basis.insert("sources".into(), sources.into());
    let row = write(firm, period, before, scores, basis.clone(), &mut change).await?;
    let data = json!({
        "subcontractor_id": firm,
        "period": period,
        "overall_score": row.overall_score,
        "basis": basis,
        "trigger": "monthly_compute",
    });
    let events = Events::Send(vec![Event {
        name: "subcontractors.rating.updated",
        source_module: "subcontractors",
        object: format!("rating:{}", row.id.0),
        data,
    }]);
    let history = History::Silent("Python keeps no history of a rating");
    Ok(change.done(answer(row)?, history, events))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The numbers are those of `compute_rating`.
    #[test]
    fn a_rating_from_what_went_wrong() {
        let events = json!({"ncr_count": 2, "schedule_deviations_days": -3, "cost_variance_percent": "-4.5"});
        let Value::Object(events) = events else { unreachable!() };
        let (scores, basis) = rated(&events).unwrap();
        assert_eq!(scores.map(|score| score.to_string()), ["70.00", "100.00", "100.00", "86.50"]);
        assert_eq!(overall(scores).unwrap().to_string(), "88.30");
        assert_eq!(basis["hse_incidents"], Value::Null);
        assert_eq!(basis["cost_variance_percent"], "-4.5");
    }

    #[test]
    fn a_month_is_four_and_two_digits() {
        assert!(month("2026-01") && month("0000-99"));
        assert!(!month("2026-1") && !month("2026/01") && !month("2026-0a"));
    }
}
