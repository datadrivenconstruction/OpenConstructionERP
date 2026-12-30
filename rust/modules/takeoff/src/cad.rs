//! Questions about the elements of a CAD session. They change nothing; they are posts because the
//! question is a body. Every refusal, and a session only Python holds in memory, stays with Python.

use std::{
    cmp::Reverse,
    collections::{HashMap, HashSet},
};

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Reply, Rule, State, Stop, Written,
    body::{list, record, whole},
    json::one_decimal,
    num::{float_of, sure},
    projects,
    stored::alike,
    text::{is_id, py_strip},
};
use serde_json::{Map, Value, json};

use crate::write::done;

type Element = Map<String, Value>;

pub(crate) fn routes(module: Module) -> Module {
    let read = Access::Permission("takeoff.read");
    module
        .write_body(
            "cad_data_value_counts",
            Method::POST,
            "/api/v1/takeoff/cad-data/value-counts/",
            read,
            State::On,
            value_counts,
        )
        .write_body(
            "get_group_elements",
            Method::POST,
            "/api/v1/takeoff/cad-group/elements/",
            read,
            State::On,
            group_elements,
        )
        .write_body("cad_data_describe", Method::POST, "/api/v1/takeoff/cad-data/describe/", read, State::On, describe)
        .write_body(
            "cad_data_aggregate",
            Method::POST,
            "/api/v1/takeoff/cad-data/aggregate/",
            read,
            State::On,
            aggregate,
        )
}

struct Session {
    elements: Vec<Element>,
    filename: String,
    format: String,
}

/// The session, if it is on file and the user's to see.
async fn session(ctx: &Ctx, user: &Principal, id: &str) -> Result<Session, Stop> {
    type Row = (String, String, String, Option<String>, Option<String>);
    let row: Option<Row> = sqlx::query_as(
        "SELECT elements_data::text, filename, file_format, user_id, project_id \
         FROM oe_takeoff_cad_session WHERE session_id = $1 AND expires_at > now()",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await?;
    let (elements, filename, format, owner, project) = row.ok_or(Stop::Forward("Python may hold the session"))?;
    match project.as_deref().filter(|project| !project.is_empty()) {
        Some(project) if is_id(project) => projects::check(&ctx.pool, project, user, Rule::Shared).await?,
        Some(_) => return Err(Stop::Forward("a project id of another form")),
        None => {
            if owner.as_deref().map(py_strip) != Some(user.id.as_str()) {
                return Err(Stop::Forward("Python words this refusal"));
            }
        }
    }
    let elements: Vec<Element> =
        serde_json::from_str(&elements).map_err(|_| Stop::Forward("elements of another shape"))?;
    if !elements.iter().all(|element| element.values().all(alike)) {
        return Err(Stop::Forward("a number Python writes in another form"));
    }
    Ok(Session { elements, filename, format })
}

/// `str(value)` of a value that is not `None`.
fn shown(value: &Value) -> Result<String, Stop> {
    match value {
        Value::String(text) => Ok(text.clone()),
        Value::Bool(true) => Ok("True".to_owned()),
        Value::Bool(false) => Ok("False".to_owned()),
        Value::Number(number) => Ok(number.to_string()),
        _ => Err(Stop::Forward("Python writes a nested value in its own way")),
    }
}

/// `float(value)`, `None` where Python refuses.
fn number(value: &Value) -> Result<Option<f64>, Stop> {
    Ok(match value {
        Value::Bool(value) => Some(f64::from(u8::from(*value))),
        Value::Number(number) => number.as_f64(),
        Value::String(text) => float_of(text)?,
        _ => None,
    })
}

/// `round(value, 4)`
fn round4(value: f64) -> Result<f64, Stop> {
    sure(format!("{value:.4}").parse().map_err(|_| Stop::Forward("no number"))?)
}

/// `sum(values)` of floats, which Python 3.12 adds with Neumaier's compensation.
fn total(values: &[f64]) -> f64 {
    let (mut sum, mut lost) = (0.0_f64, 0.0_f64);
    for &value in values {
        let next = sum + value;
        lost += if sum.abs() >= value.abs() { (sum - next) + value } else { (value - next) + sum };
        sum = next;
    }
    sum + lost
}

/// `round(statistics.mean(values), 4)`. Python's mean is exact; this one is close, so it answers only
/// where the difference cannot change the fourth decimal.
fn mean4(values: &[f64]) -> Result<f64, Stop> {
    if values.iter().any(|value| *value < 0.0) && values.iter().any(|value| *value > 0.0) {
        return Err(Stop::Forward("a mean of both signs"));
    }
    #[allow(clippy::cast_precision_loss)]
    let mean = total(values) / values.len() as f64;
    let slack = mean.abs() * 1e-15;
    let (below, above) = (round4(mean - slack), round4(mean + slack));
    match (below, above) {
        (Ok(below), Ok(above)) if below.to_bits() == above.to_bits() => Ok(below),
        _ if mean == 0.0 => Ok(0.0),
        _ => Err(Stop::Forward("a mean between two roundings")),
    }
}

fn smallest(values: &[f64]) -> f64 {
    values.iter().copied().fold(f64::INFINITY, f64::min)
}

fn largest(values: &[f64]) -> f64 {
    values.iter().copied().fold(f64::NEG_INFINITY, f64::max)
}

/// Every column, in the order of first sight.
fn columns<'a>(elements: impl IntoIterator<Item = &'a Element>) -> Vec<&'a str> {
    let mut seen = HashSet::new();
    let mut columns = Vec::new();
    for element in elements {
        for name in element.keys() {
            if seen.insert(name.as_str()) {
                columns.push(name.as_str());
            }
        }
    }
    columns
}

/// The texts with how often each occurs, in the order of first sight.
fn counted(texts: impl IntoIterator<Item = String>) -> Vec<(String, usize)> {
    let mut at: HashMap<String, usize> = HashMap::new();
    let mut counts: Vec<(String, usize)> = Vec::new();
    for text in texts {
        if let Some(&found) = at.get(&text) {
            counts[found].1 += 1;
        } else {
            at.insert(text.clone(), counts.len());
            counts.push((text, 1));
        }
    }
    counts
}

fn id(value: &Value) -> Option<String> {
    value.as_str().map(str::to_owned)
}

pub struct ValueCounts {
    session_id: String,
    column: String,
    limit: i64,
}

impl Input for ValueCounts {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            session_id: fields.get("session_id", id)?.required()?,
            column: fields.get("column", id)?.required()?,
            limit: fields.get("limit", whole(1, 500))?.or(50)?,
        })
    }
}

#[allow(clippy::cast_precision_loss)]
fn percent(part: usize, whole: usize) -> Value {
    json!(one_decimal(part as f64 / whole as f64 * 100.0))
}

async fn value_counts(ctx: Ctx, user: Principal, asked: ValueCounts, change: Change) -> Result<Written, Stop> {
    let held = session(&ctx, &user, &asked.session_id).await?;
    if !columns(&held.elements).contains(&asked.column.as_str()) {
        return Err(Stop::Forward("Python words this refusal"));
    }
    let mut nulls = 0;
    let mut keys = Vec::with_capacity(held.elements.len());
    for element in &held.elements {
        keys.push(match element.get(&asked.column) {
            None | Some(Value::Null) => {
                nulls += 1;
                "(null)".to_owned()
            }
            Some(value) => shown(value)?,
        });
    }
    let all = held.elements.len();
    let filled = all - nulls;
    let mut counts = counted(keys);
    counts.sort_by_key(|(_, count)| Reverse(*count));
    counts.truncate(usize::try_from(asked.limit).unwrap_or_default());
    let values: Vec<Value> = counts
        .into_iter()
        .map(|(value, count)| {
            let of_filled = if value == "(null)" || filled == 0 { json!(0) } else { percent(count, filled) };
            json!({
                "value": value,
                "count": count,
                "percentage": percent(count, all),
                "percentage_of_non_null": of_filled,
            })
        })
        .collect();
    let reply = Reply::json(&json!({
        "column": asked.column,
        "total": all,
        "null_count": nulls,
        "non_null_total": filled,
        "values": values,
    }))?;
    done(change, reply)
}

pub struct GroupElements {
    session_id: String,
    group_key: Map<String, Value>,
}

impl Input for GroupElements {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let texts = |value: &Value| record(value).filter(|key| key.values().all(Value::is_string));
        Ok(Self {
            session_id: fields.get("session_id", id)?.required()?,
            group_key: fields.get("group_key", texts)?.required()?,
        })
    }
}

/// The text an element is grouped by in one column.
fn group_text(element: &Element, column: &str) -> Result<String, Stop> {
    let text = match element.get(column) {
        None | Some(Value::Null) => String::new(),
        Some(value) => py_strip(&shown(value)?).to_owned(),
    };
    Ok(if text.is_empty() || text == "None" { "(empty)".to_owned() } else { text })
}

async fn group_elements(ctx: Ctx, user: Principal, asked: GroupElements, change: Change) -> Result<Written, Stop> {
    let held = session(&ctx, &user, &asked.session_id).await?;
    let mut matching: Vec<&Element> = Vec::new();
    'elements: for element in &held.elements {
        for (column, expected) in &asked.group_key {
            if Some(group_text(element, column)?.as_str()) != expected.as_str() {
                continue 'elements;
            }
        }
        matching.push(element);
    }
    let all = columns(matching.iter().copied());
    let mut totals = Map::new();
    let mut excluded = Map::new();
    for &column in &all {
        let (mut sum, mut numeric, mut filled) = (0.0_f64, 0_usize, 0_usize);
        for element in &matching {
            let Some(value) = element.get(column).filter(|value| !value.is_null()) else { continue };
            filled += 1;
            if let Some(value) = number(value)? {
                sum += value;
                numeric += 1;
            }
        }
        if numeric > 0 && numeric * 2 > filled {
            totals.insert(column.to_owned(), json!(round4(sum)?));
            if filled > numeric {
                excluded.insert(column.to_owned(), json!(filled - numeric));
            }
        }
    }
    let count = matching.len();
    let shown_elements = &matching[..count.min(500)];
    let reply = Reply::json(&json!({
        "group_key": asked.group_key,
        "total_elements": count,
        "columns": all,
        "elements": shown_elements,
        "totals": totals,
        "totals_excluded_non_numeric": excluded,
        "truncated": count > 500,
    }))?;
    done(change, reply)
}

pub struct Describe {
    session_id: String,
}

impl Input for Describe {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { session_id: fields.get("session_id", id)?.required()? })
    }
}

async fn describe(ctx: Ctx, user: Principal, asked: Describe, change: Change) -> Result<Written, Stop> {
    let held = session(&ctx, &user, &asked.session_id).await?;
    let names = columns(&held.elements);
    let mut described = Vec::with_capacity(names.len());
    for &name in &names {
        let mut texts = Vec::new();
        let mut numbers = Vec::new();
        for element in &held.elements {
            let Some(value) = element.get(name).filter(|value| !value.is_null()) else { continue };
            texts.push(shown(value)?);
            if let Some(value) = number(value)? {
                numbers.push(value);
            }
        }
        let filled = texts.len();
        let counts = counted(texts);
        let numeric = !numbers.is_empty() && numbers.len() * 2 > filled;
        let mut column = Map::new();
        column.insert("name".to_owned(), json!(name));
        column.insert("dtype".to_owned(), json!(if numeric { "number" } else { "string" }));
        column.insert("non_null".to_owned(), json!(filled));
        column.insert("unique".to_owned(), json!(counts.len()));
        if numeric {
            column.insert("min".to_owned(), json!(round4(smallest(&numbers))?));
            column.insert("max".to_owned(), json!(round4(largest(&numbers))?));
            column.insert("mean".to_owned(), json!(mean4(&numbers)?));
            column.insert("sum".to_owned(), json!(round4(total(&numbers))?));
            let excluded = filled - numbers.len();
            column.insert("numeric_count".to_owned(), json!(numbers.len()));
            column.insert("excluded_non_numeric".to_owned(), json!(excluded));
            if excluded > 0 {
                let note = format!(
                    "min/max/mean/sum computed over {} numeric value(s); {excluded} non-numeric value(s) excluded",
                    numbers.len()
                );
                column.insert("stats_note".to_owned(), json!(note));
            }
        } else if let Some((top, often)) = counts.iter().rev().max_by_key(|(_, count)| *count) {
            // `max_by_key` takes the last of equals, so the reverse gives Python's first.
            column.insert("top".to_owned(), json!(top));
            column.insert("top_freq".to_owned(), json!(often));
        }
        described.push(Value::Object(column));
    }
    let reply = Reply::json(&json!({
        "filename": held.filename,
        "format": held.format,
        "total_elements": held.elements.len(),
        "total_columns": names.len(),
        "columns": described,
    }))?;
    done(change, reply)
}

pub struct Aggregate {
    session_id: String,
    group_by: Vec<String>,
    /// Column and function, in the order they were sent.
    aggregations: Vec<(String, String)>,
}

fn functions(value: &Value) -> Option<Vec<(String, String)>> {
    record(value)?.into_iter().map(|(column, function)| Some((column, id(&function)?))).collect()
}

impl Input for Aggregate {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            session_id: fields.get("session_id", id)?.required()?,
            group_by: fields.get("group_by", list(1, usize::MAX, id))?.required()?,
            aggregations: fields.get("aggregations", functions)?.required()?,
        })
    }
}

/// One column of some elements under a function that is known to be supported.
fn combined(elements: &[&Element], column: &str, function: &str) -> Result<Value, Stop> {
    if function == "count" {
        return Ok(json!(elements.len()));
    }
    let mut numbers = Vec::new();
    for element in elements {
        if let Some(value) = element.get(column)
            && let Some(value) = number(value)?
        {
            numbers.push(value);
        }
    }
    if numbers.is_empty() {
        return Ok(json!(0.0));
    }
    Ok(json!(match function {
        "sum" => round4(total(&numbers))?,
        "min" => round4(smallest(&numbers))?,
        "max" => round4(largest(&numbers))?,
        _ => mean4(&numbers)?,
    }))
}

async fn aggregate(ctx: Ctx, user: Principal, asked: Aggregate, change: Change) -> Result<Written, Stop> {
    let held = session(&ctx, &user, &asked.session_id).await?;
    let known: HashSet<&str> = columns(&held.elements).into_iter().collect();
    let mut functions = Vec::with_capacity(asked.aggregations.len());
    for (column, function) in &asked.aggregations {
        let function = function.to_ascii_lowercase();
        let supported = ["sum", "avg", "mean", "min", "max", "count"].contains(&function.as_str());
        if !supported || (function != "count" && !known.contains(column.as_str())) {
            return Err(Stop::Forward("Python words this refusal"));
        }
        functions.push((column.as_str(), function));
    }
    if asked.group_by.iter().any(|column| !known.contains(column.as_str())) {
        return Err(Stop::Forward("Python words this refusal"));
    }
    let mut at: HashMap<Vec<String>, usize> = HashMap::new();
    let mut groups: Vec<(Vec<String>, Vec<&Element>)> = Vec::new();
    for element in &held.elements {
        let mut key = Vec::with_capacity(asked.group_by.len());
        for column in &asked.group_by {
            key.push(match element.get(column) {
                None => String::new(),
                Some(Value::Null) => "None".to_owned(),
                Some(value) => shown(value)?,
            });
        }
        let found = *at.entry(key.clone()).or_insert_with(|| {
            groups.push((key, Vec::new()));
            groups.len() - 1
        });
        groups[found].1.push(element);
    }
    groups.sort_by(|a, b| a.0.cmp(&b.0));
    let mut result = Vec::with_capacity(groups.len());
    for (key, members) in &groups {
        let key: Map<String, Value> = asked.group_by.iter().cloned().zip(key.iter().map(|text| json!(text))).collect();
        let mut results = Map::new();
        for (column, function) in &functions {
            results.insert((*column).to_owned(), combined(members, column, function)?);
        }
        result.push(json!({ "key": key, "results": results, "count": members.len() }));
    }
    let everything: Vec<&Element> = held.elements.iter().collect();
    let mut totals = Map::new();
    let mut semantics = Map::new();
    for (column, function) in &functions {
        totals.insert((*column).to_owned(), combined(&everything, column, function)?);
        let kind = if matches!(function.as_str(), "sum" | "count") { "additive" } else { "global_statistic" };
        semantics.insert((*column).to_owned(), json!(kind));
    }
    let reply = Reply::json(&json!({
        "groups": result,
        "totals": totals,
        "totals_semantics": semantics,
        "total_count": everything.len(),
    }))?;
    done(change, reply)
}
