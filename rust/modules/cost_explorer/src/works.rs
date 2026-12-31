//! The three questions that are asked with a `POST` and write nothing: which works use a set of
//! resources, one rate code across the regions, and a rate with one resource re-priced. Every
//! refusal stays in Python.
//!
//! Where Python cuts or takes rows in no order, this side orders them: candidates by the number
//! of matches and the work, a code by region and work, a catalogue resource by its own id.

use std::{cmp::Reverse, collections::HashMap};

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::{list, text, whole},
    stored::{failed, plain},
    text::{is_id, py_strip},
    visible_costs,
};
use rust_decimal::Decimal;
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, PgPool};

use crate::prices::{CURRENCIES, price};

const UNSURE: Stop = Stop::Forward("Python reads this value");
const REFUSED: Stop = Stop::Forward("Python refuses in its own words");

/// A stored number, only in a spelling that is written back as it stands.
fn exact(text: &str) -> Result<Decimal, Stop> {
    let number = price(text)?;
    if text.is_empty() || number.to_string() == text { Ok(number) } else { Err(UNSURE) }
}

fn currency_of(currency: &str, region: Option<&str>) -> String {
    let currency = py_strip(currency);
    if !currency.is_empty() {
        return currency.to_owned();
    }
    let region = py_strip(region.unwrap_or_default()).to_uppercase();
    CURRENCIES.iter().find(|(key, _)| *key == region).map_or_else(String::new, |&(_, currency)| currency.to_owned())
}

/// `round(value, places)`: a value exactly half way goes to the even neighbour.
fn rounded(value: f64, places: usize) -> Result<f64, Stop> {
    let (scale, halves) = if places == 2 { (100.0, 8.0) } else { (10_000.0, 32.0) };
    let number = if (value * halves).fract() == 0.0 && (value * halves) % 2.0 != 0.0 {
        let low = (value * scale).floor();
        (if low % 2.0 == 0.0 { low } else { low + 1.0 }) / scale
    } else {
        format!("{value:.places$}").parse().map_err(|_| UNSURE)?
    };
    if number == 0.0 || plain(number) { Ok(number) } else { Err(UNSURE) }
}

fn float(number: Decimal) -> Result<f64, Stop> {
    number.to_string().parse().map_err(|_| UNSURE)
}

#[derive(FromRow)]
struct Item {
    id: String,
    code: String,
    description: String,
    unit: String,
    rate: String,
    currency: String,
    region: Option<String>,
    source: String,
    classification: Option<String>,
    components: Option<String>,
}

/// The works the caller may read: `$1` the caller, `$2` an administrator.
macro_rules! items {
    () => {
        concat!(
            "SELECT i.id::text AS id, i.code, i.description, i.unit, i.rate, i.currency, i.region, i.source, ",
            "i.classification::text AS classification, i.components::text AS components ",
            "FROM oe_costs_item i WHERE ",
            visible_costs!("i", "$1", "$2")
        )
    };
}

async fn item(pool: &PgPool, user: &Principal, id: &str) -> Result<Option<Item>, Stop> {
    if !is_id(id) {
        return Err(REFUSED);
    }
    sqlx::query_as(concat!(items!(), " AND i.id = $3"))
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(id.to_lowercase())
        .fetch_optional(pool)
        .await
        .map_err(failed)
}

fn answered<T: Serialize>(reply: &T, change: Change) -> Result<Written, Stop> {
    let history = History::Silent("a question, nothing is written");
    Ok(change.done(Reply::json(reply)?, history, Events::Silent("and no event")))
}

// -- by resources -------------------------------------------------------------------------------

pub(crate) struct ByResources {
    region: Option<String>,
    resources: Vec<(String, f64)>,
    sources: Option<Vec<String>>,
    limit: i64,
}

fn resource(sent: &Value) -> Option<(String, f64)> {
    let fields = Fields::of(sent)?;
    let code = fields.get("code", text(0, 64)).ok()?.required().ok()?;
    let weight = |w: &Value| w.as_f64().filter(|n| *n >= 0.0 && *n < 1e12);
    Some((code, fields.get("weight", weight).ok()?.or(1.0).ok()?))
}

impl Input for ByResources {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            region: fields.get("region", text(0, usize::MAX))?.optional(),
            resources: fields.get("resources", list(1, 50, resource))?.required()?,
            sources: fields.get("sources", list(0, 20, text(0, usize::MAX)))?.optional(),
            limit: fields.get("limit", whole(1, 200))?.or(50)?,
        })
    }
}

#[derive(FromRow)]
struct Edge {
    cost_item_id: String,
    resource_code: String,
    resource_name: String,
    cost: String,
    quantity: String,
}

#[derive(Serialize)]
struct Matched {
    code: String,
    name: String,
    cost: String,
    quantity: String,
}

#[derive(Serialize)]
struct Match {
    cost_item_id: String,
    code: String,
    description: String,
    unit: String,
    rate: String,
    currency: String,
    region: Option<String>,
    source: String,
    classification: Value,
    score: f64,
    coverage: f64,
    cost_weight: f64,
    matched: Vec<Matched>,
    missing_codes: Vec<String>,
}

#[derive(Serialize)]
struct Found {
    requested_count: usize,
    result_count: usize,
    results: Vec<Match>,
    hint: Option<String>,
    hint_code: Option<&'static str>,
}

impl Found {
    /// `search.by_resources_hint`.
    fn new(requested_count: usize, results: Vec<Match>, has_region: bool, has_sources: bool) -> Self {
        let (hint, hint_code) = if requested_count == 0 {
            let message = "Add at least one resource code to find the works that use it.";
            (Some(message.to_owned()), Some("cost_explorer.hint.no_resources"))
        } else if results.is_empty() {
            let mut message = "No priced works use these resources together. Try fewer resources, or check the \
                               resource codes."
                .to_owned();
            let filters = match (has_region, has_sources) {
                (true, true) => "the region and source filters",
                (true, false) => "the region filter",
                (false, true) => "the source filter",
                (false, false) => "",
            };
            if !filters.is_empty() {
                message = format!("{message} You can also remove {filters} to widen the search.");
            }
            (Some(message), Some("cost_explorer.hint.no_results"))
        } else {
            (None, None)
        };
        Self { requested_count, result_count: results.len(), results, hint, hint_code }
    }
}

/// `ranking.score_candidate`. `None` for a work that carries none of the resources.
fn scored(weights: &[(String, f64)], item: Item, edges: &[Edge]) -> Result<Option<Match>, Stop> {
    let mut by_code: HashMap<&str, (&Edge, Decimal, Decimal)> = HashMap::new();
    for edge in edges {
        let (cost, quantity) = (exact(&edge.cost)?, exact(&edge.quantity)?);
        match by_code.get(edge.resource_code.as_str()) {
            Some(&(_, held, _)) if cost <= held => {}
            _ => {
                by_code.insert(&edge.resource_code, (edge, cost, quantity));
            }
        }
    }
    let mut total: f64 = weights.iter().map(|(_, weight)| weight).sum();
    let uniform = total <= 0.0;
    if uniform {
        total = weights.len() as f64;
    }
    let mut carried = 0.0;
    let mut matched_cost = Decimal::ZERO;
    let mut matched: Vec<(Decimal, Matched)> = Vec::new();
    let mut missing_codes = Vec::new();
    for (code, weight) in weights {
        let Some(&(edge, cost, quantity)) = by_code.get(code.as_str()) else {
            missing_codes.push(code.clone());
            continue;
        };
        carried += if uniform { 1.0 } else { *weight };
        matched_cost = matched_cost.checked_add(cost).ok_or(UNSURE)?;
        let line = Matched {
            code: code.clone(),
            name: edge.resource_name.clone(),
            cost: cost.to_string(),
            quantity: quantity.to_string(),
        };
        matched.push((cost, line));
    }
    if matched.is_empty() {
        return Ok(None);
    }
    missing_codes.sort();
    // The dearest first; equal ones stay in the order they were asked for.
    matched.sort_by_key(|one| Reverse(one.0));
    let rate = exact(&item.rate)?;
    let coverage = (carried / total).clamp(0.0, 1.0);
    let cost_weight =
        if rate > Decimal::ZERO { float(matched_cost.checked_div(rate).ok_or(UNSURE)?)?.clamp(0.0, 1.0) } else { 0.0 };
    let extra = by_code.len().saturating_sub(matched.len()) as f64;
    let score = (0.6 * coverage + 0.4 * cost_weight - 0.05 * (extra / 40.0).min(1.0)).clamp(0.0, 1.0);
    let classification = match item.classification.as_deref() {
        None => Value::Object(serde_json::Map::new()),
        Some(stored) => match serde_json::from_str::<Value>(stored) {
            Ok(value @ Value::Object(_)) if oe_core::stored::alike(&value) => value,
            Ok(Value::Null) => Value::Object(serde_json::Map::new()),
            _ => return Err(UNSURE),
        },
    };
    Ok(Some(Match {
        currency: currency_of(&item.currency, item.region.as_deref()),
        cost_item_id: item.id,
        code: item.code,
        description: item.description,
        unit: item.unit,
        rate: rate.to_string(),
        region: item.region,
        source: item.source,
        classification,
        score: rounded(score, 4)?,
        coverage: rounded(coverage, 4)?,
        cost_weight: rounded(cost_weight, 4)?,
        matched: matched.into_iter().map(|(_, line)| line).collect(),
        missing_codes,
    }))
}

pub(crate) async fn by_resources(
    ctx: Ctx,
    user: Principal,
    asked: ByResources,
    change: Change,
) -> Result<Written, Stop> {
    // As a `dict`: a code sent twice keeps its first place and its last weight.
    let mut weights: Vec<(String, f64)> = Vec::new();
    for (code, weight) in &asked.resources {
        let code = py_strip(code);
        if code.is_empty() {
            continue;
        }
        match weights.iter_mut().find(|(held, _)| held == code) {
            Some(held) => held.1 = *weight,
            None => weights.push((code.to_owned(), *weight)),
        }
    }
    let has_region = asked.region.is_some();
    let sources = asked.sources.filter(|sources| !sources.is_empty());
    let has_sources = sources.is_some();
    if weights.is_empty() {
        return answered(&Found::new(0, Vec::new(), false, false), change);
    }
    let codes: Vec<&str> = weights.iter().map(|(code, _)| code.as_str()).collect();
    let ids: Vec<String> = sqlx::query_scalar(concat!(
        "SELECT e.cost_item_id::text FROM oe_cost_item_resource e JOIN oe_costs_item i ON i.id = e.cost_item_id ",
        "AND ",
        visible_costs!("i", "$1", "$2"),
        " WHERE e.resource_code = ANY($3) AND i.is_active AND ($4::text IS NULL OR e.region = $4) ",
        "AND ($5::text[] IS NULL OR i.source = ANY($5)) GROUP BY e.cost_item_id ",
        "ORDER BY count(*) DESC, e.cost_item_id LIMIT 600"
    ))
    .bind(&user.id)
    .bind(user.is_admin())
    .bind(&codes)
    .bind(asked.region.as_deref())
    .bind(sources.as_deref())
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let edges: Vec<Edge> = sqlx::query_as(
        "SELECT cost_item_id::text AS cost_item_id, resource_code, resource_name, cost, quantity \
         FROM oe_cost_item_resource WHERE cost_item_id = ANY($1) ORDER BY cost_item_id, id",
    )
    .bind(&ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let items: Vec<Item> = sqlx::query_as(concat!(items!(), " AND i.id = ANY($3)"))
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(&ids)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut items: HashMap<String, Item> = items.into_iter().map(|item| (item.id.clone(), item)).collect();
    let mut of_item: HashMap<String, Vec<Edge>> = HashMap::new();
    for edge in edges {
        of_item.entry(edge.cost_item_id.clone()).or_default().push(edge);
    }
    let mut results = Vec::new();
    for id in &ids {
        let Some(item) = items.remove(id) else { continue };
        results.extend(scored(&weights, item, of_item.get(id).map_or(&[][..], Vec::as_slice))?);
    }
    // Stable, so that equal matches keep the order of the candidates.
    results.sort_by(|a, b| {
        (b.score, b.coverage, b.cost_weight)
            .partial_cmp(&(a.score, a.coverage, a.cost_weight))
            .unwrap_or(std::cmp::Ordering::Equal)
            .then_with(|| a.missing_codes.len().cmp(&b.missing_codes.len()))
    });
    results.truncate(usize::try_from(asked.limit).map_err(|_| UNSURE)?);
    answered(&Found::new(weights.len(), results, has_region, has_sources), change)
}

// -- compare ------------------------------------------------------------------------------------

pub(crate) struct Compare {
    code: Option<String>,
    cost_item_id: Option<String>,
    limit: i64,
}

impl Input for Compare {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let code = fields.get("code", text(0, 64))?.optional().filter(|code| !code.is_empty());
        let cost_item_id = fields.get("cost_item_id", text(0, 64))?.optional().filter(|id| !id.is_empty());
        if code.is_none() && cost_item_id.is_none() {
            return Err(REFUSED);
        }
        Ok(Self { code, cost_item_id, limit: fields.get("limit", whole(1, 200))?.or(60)? })
    }
}

#[derive(Serialize)]
struct Row {
    cost_item_id: String,
    code: String,
    description: String,
    unit: String,
    rate: String,
    currency: String,
    region: Option<String>,
    source: String,
}

#[derive(Serialize)]
struct Compared {
    code: String,
    unit: String,
    description: String,
    region_count: usize,
    currencies: Vec<String>,
    rows: Vec<Row>,
}

pub(crate) async fn compare(ctx: Ctx, user: Principal, asked: Compare, change: Change) -> Result<Written, Stop> {
    let mut code = asked.code;
    if code.is_none()
        && let Some(id) = &asked.cost_item_id
    {
        code = item(&ctx.pool, &user, id).await?.map(|item| item.code).filter(|code| !code.is_empty());
    }
    let items: Vec<Item> = match &code {
        Some(code) => sqlx::query_as(concat!(
            items!(),
            " AND i.code = $3 AND i.is_active ORDER BY coalesce(i.region, '') COLLATE \"C\", i.id LIMIT $4"
        ))
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(code)
        .bind(asked.limit)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?,
        None => Vec::new(),
    };
    let mut rows = Vec::with_capacity(items.len());
    for item in items {
        rows.push(Row {
            currency: currency_of(&item.currency, item.region.as_deref()),
            rate: exact(&item.rate)?.to_string(),
            cost_item_id: item.id,
            code: item.code,
            description: item.description,
            unit: item.unit,
            region: item.region,
            source: item.source,
        });
    }
    let mut currencies: Vec<String> =
        rows.iter().map(|row| row.currency.clone()).filter(|currency| !currency.is_empty()).collect();
    currencies.sort();
    currencies.dedup();
    let reply = Compared {
        code: code.unwrap_or_default(),
        unit: rows.first().map_or_else(String::new, |row| row.unit.clone()),
        description: rows.first().map_or_else(String::new, |row| row.description.clone()),
        region_count: rows.len(),
        currencies,
        rows,
    };
    answered(&reply, change)
}

// -- substitute ---------------------------------------------------------------------------------

pub(crate) struct Substitute {
    cost_item_id: String,
    resource_code: String,
    new_unit_rate: Option<String>,
    substitute_resource_code: Option<String>,
}

impl Input for Substitute {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let asked = Self {
            cost_item_id: fields.get("cost_item_id", text(0, 64))?.required()?,
            resource_code: fields.get("resource_code", text(0, 64))?.required()?,
            new_unit_rate: fields
                .get("new_unit_rate", text(0, 32))?
                .optional()
                .filter(|rate| !py_strip(rate).is_empty()),
            substitute_resource_code: fields.get("substitute_resource_code", text(0, 64))?.optional(),
        };
        if asked.new_unit_rate.is_none() && asked.substitute_resource_code.as_deref().is_none_or(str::is_empty) {
            return Err(REFUSED);
        }
        Ok(asked)
    }
}

/// `comp.get(name) or ''` of a text; anything else is left to `str()` of Python.
fn worded(line: &Value, name: &str, most: usize) -> Result<String, Stop> {
    match line.get(name) {
        None | Some(Value::Null) => Ok(String::new()),
        Some(Value::String(value)) => Ok(value.chars().take(most).collect()),
        Some(_) => Err(UNSURE),
    }
}

/// `to_decimal` of a number inside the JSON of a work.
fn numbered(line: &Value, name: &str) -> Result<Decimal, Stop> {
    match line.get(name) {
        None | Some(Value::Null) => Ok(Decimal::ZERO),
        Some(Value::String(value)) => exact(value),
        Some(Value::Number(value)) => exact(&value.to_string()),
        Some(_) => Err(UNSURE),
    }
}

/// The line of `parse_components` that carries the resource.
fn line_of(components: Option<&str>, code: &str) -> Result<Value, Stop> {
    let lines: Vec<Value> = serde_json::from_str(components.ok_or(REFUSED)?).map_err(|_| REFUSED)?;
    for line in lines {
        if !line.is_object() {
            continue;
        }
        let held = match line.get("code") {
            None | Some(Value::Null) => "",
            Some(Value::String(value)) => py_strip(value),
            Some(_) => return Err(UNSURE),
        };
        if !held.is_empty() && held.chars().take(100).eq(code.chars()) {
            return Ok(line);
        }
    }
    Err(REFUSED)
}

/// Exact as `Decimal` multiplies, its places added up.
fn times(a: Decimal, b: Decimal) -> Result<Decimal, Stop> {
    let digits = |number: Decimal| number.mantissa().unsigned_abs().to_string().len();
    if digits(a) + digits(b) > 28 {
        return Err(UNSURE);
    }
    let mut product = a.checked_mul(b).ok_or(UNSURE)?;
    product.rescale(a.scale() + b.scale());
    Ok(product)
}

fn plus(a: Decimal, b: Decimal) -> Result<Decimal, Stop> {
    let mut sum = a.checked_add(b).ok_or(UNSURE)?;
    sum.rescale(a.scale().max(b.scale()));
    if sum.is_zero() {
        sum.set_sign_positive(true);
    }
    Ok(sum)
}

/// `casefold()` and `to_lowercase` agree on these letters.
fn differ(a: &str, b: &str) -> Result<bool, Stop> {
    let known = |c: char| c.is_ascii() || matches!(c, '²' | '³' | 'Ё' | 'ё' | 'А'..='я');
    if a == b {
        return Ok(false);
    }
    if !a.chars().chain(b.chars()).all(known) {
        return Err(UNSURE);
    }
    Ok(a.to_lowercase() != b.to_lowercase())
}

#[derive(FromRow)]
struct Priced {
    name: String,
    unit: Option<String>,
    base_price: String,
    currency: String,
}

async fn catalogue(pool: &PgPool, code: &str, region: Option<&str>) -> Result<Option<Priced>, Stop> {
    sqlx::query_as(
        "SELECT name, unit, base_price, currency FROM oe_catalog_resource \
         WHERE resource_code = $1 AND ($2::text IS NULL OR region = $2) ORDER BY id LIMIT 1",
    )
    .bind(code)
    .bind(region)
    .fetch_optional(pool)
    .await
    .map_err(failed)
}

#[derive(Serialize)]
struct Repriced {
    cost_item_id: String,
    code: String,
    description: String,
    unit: String,
    currency: String,
    region: Option<String>,
    resource_code: String,
    resource_name: String,
    quantity: String,
    old_unit_rate: String,
    new_unit_rate: String,
    substitute_resource_code: Option<String>,
    substitute_resource_name: Option<String>,
    original_unit: Option<String>,
    substitute_unit: Option<String>,
    unit_mismatch: bool,
    old_rate: String,
    new_rate: String,
    delta: String,
    delta_pct: f64,
    clamped: bool,
}

pub(crate) async fn substitute(ctx: Ctx, user: Principal, asked: Substitute, change: Change) -> Result<Written, Stop> {
    let held = item(&ctx.pool, &user, &asked.cost_item_id).await?.ok_or(REFUSED)?;
    let line = line_of(held.components.as_deref(), &asked.resource_code)?;
    let quantity = numbered(&line, "quantity")?;
    let old_unit_rate = numbered(&line, "unit_rate")?;
    let currency = currency_of(&held.currency, held.region.as_deref());
    let (new_unit_rate, sub_name, sub_unit) = if let Some(rate) = &asked.new_unit_rate {
        (exact(rate)?, None, None)
    } else {
        let code = asked.substitute_resource_code.as_deref().ok_or(REFUSED)?;
        let mut sub = catalogue(&ctx.pool, code, held.region.as_deref()).await?;
        if sub.is_none() {
            sub = catalogue(&ctx.pool, code, None).await?.filter(|found| found.currency == currency);
        }
        let sub = sub.ok_or(REFUSED)?;
        let unit = py_strip(sub.unit.as_deref().unwrap_or_default()).to_owned();
        (exact(&sub.base_price)?, Some(sub.name), Some(unit).filter(|unit| !unit.is_empty()))
    };
    let original_unit = Some(py_strip(&worded(&line, "unit", 20)?).to_owned()).filter(|unit| !unit.is_empty());
    let unit_mismatch = match (&sub_unit, &original_unit) {
        (Some(new), Some(old)) => differ(new, old)?,
        _ => false,
    };
    let rate = exact(&held.rate)?;
    // The signs of a zero are Python's business.
    if [rate, quantity, old_unit_rate, new_unit_rate].iter().any(Decimal::is_sign_negative) {
        return Err(UNSURE);
    }
    let delta = plus(times(quantity, new_unit_rate)?, -times(quantity, old_unit_rate)?)?;
    let raw = plus(rate, delta)?;
    let clamped = raw < Decimal::ZERO;
    let delta_pct = if rate > Decimal::ZERO {
        let share = delta.checked_div(rate).and_then(|share| share.checked_mul(Decimal::ONE_HUNDRED));
        rounded(float(share.ok_or(UNSURE)?)?, 2)?
    } else {
        0.0
    };
    let reply = Repriced {
        cost_item_id: held.id,
        code: held.code,
        description: held.description,
        unit: held.unit,
        currency,
        region: held.region,
        resource_name: worded(&line, "name", 500)?,
        resource_code: asked.resource_code,
        quantity: quantity.to_string().chars().take(50).collect(),
        old_unit_rate: old_unit_rate.to_string(),
        new_unit_rate: new_unit_rate.to_string(),
        substitute_resource_code: asked.substitute_resource_code,
        substitute_resource_name: sub_name,
        original_unit,
        substitute_unit: sub_unit,
        unit_mismatch,
        old_rate: rate.to_string(),
        new_rate: if clamped { "0".to_owned() } else { raw.to_string() },
        delta: delta.to_string(),
        delta_pct,
        clamped,
    };
    answered(&reply, change)
}
