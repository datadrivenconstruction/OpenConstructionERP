//! Checking pasted rate rows, `normalize_rows`. It changes nothing. A value of another kind than
//! the field is written in is Python's to spell.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    json::truthy,
    text::{day, py_strip},
};
use serde_json::{Map, Value, json};

const WORDS: Stop = Stop::Forward("Python words or reads this");
const REQUIRED: [&str; 7] = ["category", "description", "unit", "rate", "effective_date", "source", "geography"];
const CATEGORIES: [&str; 5] = ["labor", "material", "equipment", "freight", "subcontractor"];

pub(crate) struct Rows(Vec<Map<String, Value>>);

impl Input for Rows {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let rows = |value: &Value| {
            let rows = value.as_array().filter(|rows| rows.len() <= 5000)?;
            rows.iter().map(|row| row.as_object().cloned()).collect::<Option<Vec<_>>>()
        };
        Ok(Self(fields.get("rows", rows)?.required()?))
    }
}

/// A text field of a row: nothing for a missing or `null` one.
fn text<'a>(row: &'a Map<String, Value>, name: &str) -> Result<Option<&'a str>, Stop> {
    match row.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text)),
        Some(_) => Err(WORDS),
    }
}

/// The rate as `str` writes it, and whether it is above nothing. Text of digits, or a whole number.
fn rate(value: Option<&Value>) -> Result<Option<(String, bool)>, Stop> {
    let written = match value {
        None | Some(Value::Null) => return Ok(None),
        Some(Value::String(text)) if text.is_empty() => return Ok(None),
        Some(Value::String(text)) => text.clone(),
        Some(Value::Number(number)) if number.is_i64() => number.to_string(),
        Some(_) => return Err(WORDS),
    };
    let digits = written.strip_prefix('-').unwrap_or(&written);
    let (whole, part) = digits.split_once('.').unwrap_or((digits, "0"));
    let plain = |text: &str| !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit());
    // `Decimal` drops zeros in front and writes very small numbers with an exponent.
    if !plain(whole) || !plain(part) || (whole.len() > 1 && whole.starts_with('0')) || part.len() > 6 {
        return Err(WORDS);
    }
    let above = !written.starts_with('-') && digits.bytes().any(|b| (b'1'..=b'9').contains(&b));
    Ok(Some((written, above)))
}

fn normalized(row: &Map<String, Value>) -> Result<Result<Value, Vec<String>>, Stop> {
    let mut errors = Vec::new();
    for field in REQUIRED {
        let missing = match row.get(field) {
            Some(Value::Number(number)) => number.as_f64() == Some(0.0),
            _ => text(row, field)?.is_none_or(|value| py_strip(value).is_empty()),
        };
        if missing {
            errors.push(format!("{field} is required"));
        }
    }
    let category = text(row, "category")?.filter(|category| !category.is_empty());
    if category.is_some_and(|category| !CATEGORIES.contains(&category)) {
        errors.push(format!("category is not one of {}", CATEGORIES.join(", ")));
    }
    let rate = rate(row.get("rate"))?;
    if rate.as_ref().is_some_and(|(_, above)| !above) {
        errors.push("rate must be positive".to_owned());
    }
    let effective = text(row, "effective_date")?.filter(|written| !written.is_empty());
    // Python reads more forms of a date than this one, so anything else is its to judge.
    if effective.is_some_and(|written| day(written).is_none()) {
        return Err(WORDS);
    }
    if !errors.is_empty() {
        return Ok(Err(errors));
    }
    let of = |name| text(row, name).map(|value| py_strip(value.unwrap_or_default()).to_owned());
    let currency = text(row, "currency")?.filter(|currency| !currency.is_empty()).unwrap_or("USD");
    Ok(Ok(json!({
        "category": category,
        "description": of("description")?,
        "unit": of("unit")?,
        "rate": rate.map(|(written, _)| written),
        "currency": currency.to_uppercase(),
        "effective_date": effective,
        "source": of("source")?,
        "geography": of("geography")?,
        "verified": row.get("verified").is_some_and(truthy),
    })))
}

pub(crate) async fn validate(_: Ctx, _: Principal, new: Rows, change: Change) -> Result<Written, Stop> {
    let (mut accepted, mut rejected) = (Vec::new(), Vec::new());
    for (index, row) in new.0.iter().enumerate() {
        match normalized(row)? {
            Ok(row) => accepted.push(row),
            Err(errors) => rejected.push(json!({"index": index, "errors": errors})),
        }
    }
    let reply = Reply::json(&json!({"accepted": accepted, "rejected": rejected}))?;
    let history = History::Silent("the rows are checked and not kept");
    Ok(change.done(reply, history, Events::Silent("and nothing is told")))
}
