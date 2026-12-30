//! How well the stated confidence of each agent matched what turned out to be right, over the
//! caller's own runs.

use std::{collections::BTreeMap, hint::black_box};

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, ask, json::truthy, num::sure, stored::failed};
use serde::Serialize;
use serde_json::Value;

use crate::results::float;

const BINS: usize = 10;

#[derive(Serialize)]
struct Bin {
    lower: f64,
    upper: f64,
    count: usize,
    mean_confidence: f64,
    observed_rate: f64,
}

#[derive(Serialize)]
struct Score {
    agent_name: String,
    count: usize,
    brier_score: f64,
    mean_confidence: f64,
    observed_rate: f64,
    calibration_error: f64,
    bins: Vec<Bin>,
}

#[derive(Serialize)]
struct Board {
    scores: Vec<Score>,
}

/// Confidence and outcome of a run that has both.
fn prediction(trust: &Value) -> Result<Option<(f64, bool)>, Stop> {
    let confidence = match trust.get("confidence") {
        Some(Value::Number(number)) => number.as_f64(),
        Some(Value::String(text)) => float(text)?,
        _ => None,
    };
    let outcome = trust.get("actual_outcome").and_then(Value::as_bool);
    Ok(confidence.map(|value| value.clamp(0.0, 1.0)).zip(outcome))
}

/// `sum` of floats as CPython adds them since 3.12, with Neumaier's compensation.
fn total(numbers: impl Iterator<Item = f64>) -> f64 {
    let (mut sum, mut lost) = (0.0_f64, 0.0_f64);
    for number in numbers {
        let next = sum + number;
        lost += if sum.abs() >= number.abs() { (sum - next) + number } else { (number - next) + sum };
        sum = next;
    }
    if lost != 0.0 { sum + lost } else { sum }
}

fn share(part: usize, whole: usize) -> f64 {
    part as f64 / whole as f64
}

fn score(agent_name: String, runs: &[(f64, bool)]) -> Result<Score, Stop> {
    let count = runs.len();
    let mut squares = 0.0;
    let mut buckets = [(0usize, 0.0_f64, 0usize); BINS];
    for (confidence, right) in runs {
        let target = if *right { 1.0 } else { 0.0 };
        // `**` calls pow, which may differ from a product in the last place.
        squares += black_box(confidence - target).powf(black_box(2.0));
        let bucket = &mut buckets[((confidence * BINS as f64) as usize).min(BINS - 1)];
        bucket.0 += 1;
        bucket.1 += confidence;
        bucket.2 += usize::from(*right);
    }
    let width = 1.0 / BINS as f64;
    let mut calibration_error = 0.0;
    let mut bins = Vec::new();
    for (at, (held, sum, right)) in buckets.into_iter().enumerate().filter(|(_, bucket)| bucket.0 > 0) {
        let (mean, rate) = (sum / held as f64, share(right, held));
        calibration_error += share(held, count) * (mean - rate).abs();
        bins.push(Bin {
            lower: sure(at as f64 * width)?,
            upper: if at == BINS - 1 { 1.0 } else { sure((at + 1) as f64 * width)? },
            count: held,
            mean_confidence: sure(mean)?,
            observed_rate: sure(rate)?,
        });
    }
    Ok(Score {
        agent_name,
        count,
        brier_score: sure(squares / count as f64)?,
        mean_confidence: sure(total(runs.iter().map(|run| run.0)) / count as f64)?,
        observed_rate: sure(share(runs.iter().filter(|run| run.1).count(), count))?,
        calibration_error: sure(calibration_error)?,
        bins,
    })
}

pub(crate) async fn board(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?;
    let agent = ctx.query("agent_name").filter(|name| !name.is_empty());
    let rows: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT agent_name, coalesce(trust::text, 'null'), trigger_source FROM oe_ai_agents_run \
         WHERE user_id = $1 AND ($2::text IS NULL OR project_id = $2) AND ($3::text IS NULL OR agent_name = $3)",
    )
    .bind(&user.id)
    .bind(project)
    .bind(agent)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut agents: BTreeMap<String, Vec<(f64, bool)>> = BTreeMap::new();
    for (agent, trust, source) in rows {
        let trust: Value =
            serde_json::from_str(&trust).map_err(|_| Stop::Forward("a trust record of another shape"))?;
        if source == "sample" || trust.get("sample").is_some_and(truthy) {
            return Err(Stop::Forward("sample runs, which only a demo server counts"));
        }
        if let Some(prediction) = prediction(&trust)? {
            agents.entry(agent).or_default().push(prediction);
        }
    }
    let scores = agents.into_iter().map(|(agent, runs)| score(agent, &runs)).collect::<Result<_, _>>()?;
    Reply::json(&Board { scores })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn usable_runs() {
        let read = |trust: Value| prediction(&trust).unwrap();
        assert_eq!(read(json!({"confidence": 1.7, "actual_outcome": true})), Some((1.0, true)));
        assert_eq!(read(json!({"confidence": " 0.25 ", "actual_outcome": false})), Some((0.25, false)));
        for other in [
            json!(null),
            json!({"confidence": true, "actual_outcome": true}),
            json!({"confidence": 0.5, "actual_outcome": 1}),
            json!({"confidence": "high", "actual_outcome": null}),
        ] {
            assert_eq!(read(other), None);
        }
    }

    #[test]
    fn scores() {
        let score = score("a".into(), &[(0.5, true), (1.0, true), (0.95, false)]).unwrap();
        assert_eq!((score.count, score.bins.len(), score.bins[1].count), (3, 2, 2));
        assert_eq!((score.bins[1].lower, score.bins[1].upper), (0.9, 1.0));
        assert!((score.brier_score - 0.3841666666666667).abs() < 1e-12);
    }
}
