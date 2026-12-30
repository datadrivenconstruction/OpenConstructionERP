//! What the finished runs of the caller say: a card for the dashboard and the BOQ lines a run
//! proposed. Text is read the way Python's `json` reads it, or the request goes to Python.

use std::collections::{BTreeSet, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    json::truthy,
    num::{Num, float_of, sure},
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};

const ODD: Stop = Stop::Forward("a result of a run that Python reads its own way");

/// `json.loads`, with `None` for what is no JSON to Python either.
fn loads(text: &str) -> Result<Option<Value>, Stop> {
    match serde_json::from_str(text) {
        Ok(value) => Ok(Some(value)),
        // Python also takes NaN, halves of a surrogate pair, and any depth or size of number.
        Err(error) => {
            let said = error.to_string();
            let lenient = ["NaN", "Infinity", "\\u"].iter().any(|part| text.contains(part))
                || said.contains("recursion")
                || said.contains("out of range");
            if lenient { Err(ODD) } else { Ok(None) }
        }
    }
}

/// The first text that is not empty under the keys.
fn first(object: &Map<String, Value>, keys: &[&str]) -> Result<Option<String>, Stop> {
    match keys.iter().filter_map(|key| object.get(*key)).find(|value| truthy(value)) {
        None => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(ODD),
    }
}

/// `float(text)`, where `None` is what Python refuses. The words for no number go to Python.
pub(crate) fn float(text: &str) -> Result<Option<f64>, Stop> {
    match float_of(text)? {
        None if text.to_lowercase().contains("nan") || text.to_lowercase().contains("inf") => Err(ODD),
        read => Ok(read),
    }
}

#[derive(Debug, PartialEq, Serialize)]
struct Card {
    id: String,
    title: String,
    summary: Option<String>,
    confidence: Option<f64>,
    severity: String,
}

fn confidence(value: Option<&Value>) -> Result<Option<f64>, Stop> {
    let read = match value {
        Some(Value::Number(number)) => number.as_f64(),
        Some(Value::String(text)) => float(text)?,
        Some(Value::Bool(_)) => return Err(ODD),
        _ => None,
    };
    let share = |value: f64| if value > 1.0 { value / 100.0 } else { value };
    read.map(|value| sure(share(value).clamp(0.0, 1.0) + 0.0)).transpose()
}

/// `boq_generator` as `Boq Generator`.
fn label(agent: &str) -> Result<String, Stop> {
    if !agent.is_ascii() {
        return Err(Stop::Forward("an agent name in letters Python knows better"));
    }
    let mut inside = false;
    let title: String = agent
        .replace(['_', '-'], " ")
        .trim()
        .chars()
        .map(|letter| {
            let shown = if inside { letter.to_ascii_lowercase() } else { letter.to_ascii_uppercase() };
            inside = letter.is_ascii_alphabetic();
            shown
        })
        .collect();
    Ok(if title.is_empty() { "AI agent".to_owned() } else { title })
}

/// The lines of `str.splitlines`; an empty one more or less makes no difference here.
fn lines(text: &str) -> impl Iterator<Item = &str> {
    text.split(['\n', '\r', '\u{b}', '\u{c}', '\u{1c}', '\u{1d}', '\u{1e}', '\u{85}', '\u{2028}', '\u{2029}'])
}

fn card(id: String, agent: &str, output: &str) -> Result<Card, Stop> {
    let raw = py_strip(output);
    let (mut title, mut summary, mut share, mut severity) = (None, None, None, None);
    if raw.starts_with('{')
        && let Some(Value::Object(said)) = loads(raw)?
    {
        title = first(&said, &["title", "headline"])?;
        summary = first(&said, &["summary", "message", "recommendation"])?;
        share = confidence(said.get("confidence"))?;
        severity = match said.get("severity") {
            None | Some(Value::Null) => None,
            Some(Value::String(text)) => Some(text.clone()),
            Some(_) => return Err(ODD),
        };
    }
    if summary.is_none() {
        let line = lines(raw).map(py_strip).find(|line| !line.is_empty()).unwrap_or_default();
        let long = line.char_indices().nth(200);
        summary = Some(long.map_or_else(|| line.to_owned(), |(end, _)| format!("{}...", &line[..end])));
    }
    Ok(Card {
        id,
        title: title.map_or_else(|| label(agent), Ok)?.chars().take(200).collect(),
        summary: summary.filter(|text| !text.is_empty()),
        confidence: share,
        severity: severity.unwrap_or_else(|| "info".to_owned()),
    })
}

pub(crate) async fn insights(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::required(ask::id(&ctx, "project_id")?)?;
    let limit = ask::whole(&ctx, "limit", 1, 50)?.unwrap_or(2);
    let runs: Vec<(String, String, String, Option<String>)> = sqlx::query_as(
        "SELECT id, agent_name, status, final_output FROM oe_ai_agents_run WHERE user_id = $1 AND project_id = $2 \
         ORDER BY created_at DESC LIMIT $3",
    )
    .bind(&user.id)
    .bind(project)
    .bind((limit * 5).max(10))
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let cards = runs
        .into_iter()
        .filter(|(_, _, status, _)| status == "completed")
        .filter_map(|(id, agent, _, output)| Some((id, agent, output.filter(|text| !py_strip(text).is_empty())?)))
        .take(usize::try_from(limit).unwrap_or(usize::MAX))
        .map(|(id, agent, output)| card(id, &agent, &output))
        .collect::<Result<Vec<_>, _>>()?;
    Reply::json(&cards)
}

const KIND: &str = "boq_position_proposal";

#[derive(Serialize)]
struct Line {
    description: String,
    unit: String,
    qty: f64,
    unit_rate: String,
    currency: String,
    total: String,
}

#[derive(Serialize)]
struct Lines {
    run_id: Id,
    project_id: Option<Id>,
    count: usize,
    currencies: BTreeSet<String>,
    mixed_currency: bool,
    proposals: Vec<Line>,
}

/// `Decimal(str(value))`, where anything that is no number counts as zero.
fn amount(value: Option<&Value>) -> Result<Num, Stop> {
    match value {
        Some(Value::Number(number)) if number.is_f64() => Num::of_float(number.as_f64().ok_or(ODD)?),
        Some(Value::Number(number)) => Ok(Num::read(&number.to_string())?.unwrap_or_default()),
        Some(Value::String(text)) => match Num::read(text)? {
            None if text.to_lowercase().contains("nan") || text.to_lowercase().contains("inf") => Err(ODD),
            read => Ok(read.unwrap_or_default()),
        },
        _ => Ok(Num::ZERO),
    }
}

/// The value under the first key that is set and not null.
fn given<'a>(object: &'a Map<String, Value>, keys: [&str; 2]) -> Option<&'a Value> {
    keys.iter().filter_map(|key| object.get(*key)).find(|value| !value.is_null())
}

/// A proposal with a description and a unit; anything less is noise.
fn line(raw: &Value) -> Result<Option<Line>, Stop> {
    let Some(raw) = raw.as_object() else { return Ok(None) };
    let word = |key| Ok::<_, Stop>(first(raw, &[key])?.map(|text| py_strip(&text).to_owned()).unwrap_or_default());
    let (description, unit) = (word("description")?, word("unit")?);
    if description.is_empty() || unit.is_empty() {
        return Ok(None);
    }
    let qty = match given(raw, ["qty", "quantity"]) {
        Some(Value::Number(number)) => number.as_f64().ok_or(ODD)?,
        Some(Value::String(text)) => float(text)?.unwrap_or_default(),
        Some(Value::Bool(_)) => return Err(ODD),
        _ => 0.0,
    };
    let unit_rate = amount(given(raw, ["unit_rate", "rate"]))?;
    let total = match raw.get("total") {
        None | Some(Value::Null) => Num::of_float(qty)?.times(unit_rate)?,
        Some(Value::String(text)) if text.is_empty() => Num::of_float(qty)?.times(unit_rate)?,
        stated => amount(stated)?,
    };
    let currency = word("currency")?.to_uppercase();
    Ok(Some(Line {
        description,
        unit,
        qty: sure(qty)?,
        unit_rate: unit_rate.to_string(),
        currency,
        total: total.to_string(),
    }))
}

/// The proposals in the final answer, when the answer is JSON.
fn answered(output: &str) -> Result<Vec<Value>, Stop> {
    let text = py_strip(output);
    if !text.starts_with(['{', '[']) {
        return Ok(Vec::new());
    }
    Ok(match loads(text)? {
        Some(Value::Array(rows)) => rows,
        Some(Value::Object(mut object)) => {
            let single = object.get("kind").and_then(Value::as_str) == Some(KIND)
                || object.contains_key("description") && object.contains_key("unit");
            let list = ["positions", "proposals", "items"]
                .into_iter()
                .find(|key| object.get(*key).is_some_and(Value::is_array));
            match list {
                _ if single => vec![Value::Object(object)],
                Some(key) => object.remove(key).and_then(|rows| rows.as_array().cloned()).unwrap_or_default(),
                None => Vec::new(),
            }
        }
        _ => Vec::new(),
    })
}

/// The proposed lines, each once: those of the steps, else those of the answer.
fn proposed(steps: &[Value], output: &str) -> Result<Vec<Line>, Stop> {
    let read = |rows: &[Value]| rows.iter().filter_map(|row| line(row).transpose()).collect::<Result<Vec<_>, _>>();
    let mut found = read(steps)?;
    if found.is_empty() {
        found = read(&answered(output)?)?;
    }
    let mut seen = HashSet::new();
    found.retain(|row| seen.insert((row.description.to_lowercase(), row.unit.to_lowercase(), row.unit_rate.clone())));
    Ok(found)
}

pub(crate) async fn proposals(ctx: Ctx, user: Principal) -> Outcome {
    let run: Option<(Id, Option<Id>, Option<String>)> =
        sqlx::query_as("SELECT id, project_id, final_output FROM oe_ai_agents_run WHERE id = $1 AND user_id = $2")
            .bind(ctx.id("run_id")?)
            .bind(&user.id)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let (run_id, project_id, output) = run.ok_or(Stop::Forward("Python translates this refusal"))?;
    let steps: Vec<String> = sqlx::query_scalar(
        "SELECT content::text FROM oe_ai_agents_step WHERE run_id = $1 AND role = 'observation' ORDER BY step_idx",
    )
    .bind(&run_id.0)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut observed = Vec::new();
    for step in steps {
        let step: Value = serde_json::from_str(&step).map_err(|_| ODD)?;
        if step.get("kind").and_then(Value::as_str) == Some(KIND) {
            observed.push(step);
        }
    }
    let proposals = proposed(&observed, output.as_deref().unwrap_or_default())?;
    let currencies: BTreeSet<String> =
        proposals.iter().map(|row| row.currency.clone()).filter(|currency| !currency.is_empty()).collect();
    Reply::json(&Lines {
        run_id,
        project_id,
        count: proposals.len(),
        mixed_currency: currencies.len() > 1,
        currencies,
        proposals,
    })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn cards() {
        let read = |output: &str| card("1".into(), "boq_generator-v2x", output).unwrap();
        let plain = read("\n\u{b}  Erste Zeile \u{2028}zweite");
        assert_eq!((plain.title.as_str(), plain.summary.as_deref()), ("Boq Generator V2X", Some("Erste Zeile")));
        assert_eq!((plain.confidence, plain.severity.as_str()), (None, "info"));
        let said =
            read(r#"{"title": "", "headline": "Kopf", "message": "Text", "confidence": "85", "severity": "high"}"#);
        assert_eq!((said.title.as_str(), said.confidence, said.severity.as_str()), ("Kopf", Some(0.85), "high"));
        assert_eq!(read(&"x".repeat(201)).summary.unwrap().len(), 203);
        assert_eq!(read("{broken").summary.as_deref(), Some("{broken"));
        assert!(card("1".into(), "a", r#"{"confidence": NaN}"#).is_err());
        assert!(card("1".into(), "a", r#"{"title": 5}"#).is_err());
    }

    #[test]
    fn lines_proposed() {
        let one = json!({"kind": KIND, "description": " Wand ", "unit": "m2", "qty": 2.5, "unit_rate": "10.10"});
        let again = json!({"kind": KIND, "description": "WAND", "unit": "M2", "quantity": 1, "rate": "10.10"});
        let found = proposed(&[one, again, json!({"kind": KIND, "description": "no unit"})], "").unwrap();
        assert_eq!(found.len(), 1);
        assert_eq!((found[0].total.as_str(), found[0].qty), ("25.250", 2.5));
        let wrapped = r#"{"items": [{"description": "a", "unit": "h", "qty": "x", "total": 7, "currency": "eur"}]}"#;
        let found = proposed(&[], wrapped).unwrap();
        assert_eq!((found[0].total.as_str(), found[0].currency.as_str(), found[0].qty), ("7", "EUR", 0.0));
        assert!(proposed(&[], "Nothing to apply").unwrap().is_empty());
    }
}
