//! What a package covers of its bill, who holds each section and how the bids compare.
//! A resource scope splits lines by their cost rows, which Python computes.

use std::{
    cmp::Ordering,
    collections::{HashMap, HashSet},
};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    bill::{Line, amount_of, text_of},
    json::truthy,
    num::{Num, Plain},
    text::{py_strip, unit_label},
};
use serde::Serialize;
use serde_json::{Map, Value};

use crate::{
    addenda::records,
    packages::{object, opened},
};

type Meta = Map<String, Value>;
/// The name of the bill and its rows.
type Bill = Option<(String, Vec<Row>)>;

#[derive(sqlx::FromRow)]
struct Held {
    name: String,
    boq_id: Option<String>,
    metadata: String,
}

#[derive(sqlx::FromRow)]
struct Position {
    id: String,
    parent_id: Option<String>,
    ordinal: String,
    description: String,
    unit: String,
    quantity: String,
    unit_rate: String,
    total: String,
    metadata: String,
}

/// A position with its metadata read.
struct Row {
    at: Position,
    metadata: Meta,
}

impl Row {
    fn line(&self) -> Line<'_> {
        Line {
            unit: &self.at.unit,
            description: &self.at.description,
            quantity: &self.at.quantity,
            unit_rate: &self.at.unit_rate,
            total: &self.at.total,
            metadata: &self.metadata,
        }
    }

    /// A section heading, never a line to price.
    fn is_heading(&self) -> Result<bool, Stop> {
        Ok(py_strip(&self.at.unit).to_lowercase() == "section" || self.line().is_section()?)
    }

    /// `str(unit) in ("", "section")`, as the awards by section read a bill.
    fn groups(&self) -> bool {
        self.at.unit.is_empty() || self.at.unit == "section"
    }
}

/// The package of a caller who may open it, and its bill in bill order with the bill's name.
async fn package_and_bill(ctx: &Ctx, user: &Principal) -> Result<(Held, Meta, Bill), Stop> {
    opened(ctx, user).await?;
    let held: Held =
        sqlx::query_as("SELECT name, boq_id, metadata::text AS metadata FROM oe_tendering_package WHERE id = $1")
            .bind(ctx.id("package_id")?)
            .fetch_one(&ctx.pool)
            .await?;
    let meta = object(&held.metadata)?;
    let Some(boq) = &held.boq_id else { return Ok((held, meta, None)) };
    let name: Option<String> =
        sqlx::query_scalar("SELECT name FROM oe_boq_boq WHERE id = $1").bind(boq).fetch_optional(&ctx.pool).await?;
    let Some(name) = name else { return Ok((held, meta, None)) };
    let positions: Vec<Position> = sqlx::query_as(
        "SELECT id, parent_id, ordinal, description, unit, quantity, unit_rate, total, metadata::text AS metadata \
           FROM oe_boq_position WHERE boq_id = $1 ORDER BY sort_order, ordinal",
    )
    .bind(boq)
    .fetch_all(&ctx.pool)
    .await?;
    let mut rows = Vec::with_capacity(positions.len());
    for at in positions {
        let metadata = serde_json::from_str::<Value>(&at.metadata).ok();
        let Some(Value::Object(metadata)) = metadata else {
            return Err(Stop::Forward("a stored value of another shape"));
        };
        rows.push(Row { at, metadata });
    }
    Ok((held, meta, Some((name, rows))))
}

/// A read of bids of a sealed package is refused or recorded, both by Python.
pub(crate) async fn unsealed(ctx: &Ctx) -> Result<(), Stop> {
    let sealed: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_tendering_sealing WHERE package_id = $1)")
        .bind(ctx.id("package_id")?)
        .fetch_one(&ctx.pool)
        .await?;
    if sealed { Err(Stop::Forward("a sealed package, whose reads Python records")) } else { Ok(()) }
}

/// `_scope_position_ids`
pub(crate) fn declared(meta: &Meta) -> Result<HashSet<&str>, Stop> {
    let odd = || Stop::Forward("a scope of another shape");
    let mut scope = HashSet::new();
    for value in meta.get("scope_position_ids").and_then(Value::as_array).into_iter().flatten() {
        if truthy(value) {
            scope.insert(value.as_str().ok_or_else(odd)?);
        }
    }
    for item in meta.get("line_item_template").and_then(Value::as_array).into_iter().flatten() {
        if let Some(value) = item.get("position_id").filter(|value| truthy(value)) {
            scope.insert(value.as_str().ok_or_else(odd)?);
        }
    }
    Ok(scope)
}

// ── Scope ──

#[derive(Serialize)]
struct Section {
    id: String,
    ordinal: String,
    description: String,
    position_count: usize,
}

#[derive(Serialize)]
struct Scope {
    package_id: String,
    boq_id: Option<String>,
    boq_name: String,
    covers_whole_bill: bool,
    sections_recorded: bool,
    included_position_count: usize,
    boq_position_count: usize,
    sections: Vec<Section>,
}

pub(crate) async fn scope(ctx: Ctx, user: Principal) -> Outcome {
    let (held, meta, bill) = package_and_bill(&ctx, &user).await?;
    let mut answer = Scope {
        package_id: ctx.id("package_id")?.to_string(),
        covers_whole_bill: held.boq_id.is_some(),
        boq_id: held.boq_id,
        boq_name: String::new(),
        sections_recorded: false,
        included_position_count: 0,
        boq_position_count: 0,
        sections: Vec::new(),
    };
    let Some((name, rows)) = bill else { return Reply::json(&answer) };
    let by_id: HashMap<&str, &Row> = rows.iter().map(|row| (row.at.id.as_str(), row)).collect();
    let parent = |id: &str| by_id.get(id).and_then(|row| row.at.parent_id.as_deref()).filter(|p| !p.is_empty());
    let parents: HashSet<&str> = rows.iter().filter_map(|row| parent(&row.at.id)).collect();
    let mut lines = Vec::new();
    for row in &rows {
        if !parents.contains(row.at.id.as_str()) && !row.is_heading()? {
            lines.push(row.at.id.as_str());
        }
    }
    let declared = declared(&meta)?;
    let in_scope: Vec<&str> = lines.iter().copied().filter(|id| declared.contains(id)).collect();
    let counted = if in_scope.is_empty() { &lines } else { &in_scope };
    let mut per_section: Vec<(&str, usize)> = Vec::new();
    for id in counted {
        let mut root: &str = id;
        let mut seen = HashSet::new();
        while let Some(above) = parent(root) {
            if !seen.insert(root) {
                break;
            }
            root = above;
        }
        match per_section.iter_mut().find(|(section, _)| *section == root) {
            Some((_, count)) => *count += 1,
            None => per_section.push((root, 1)),
        }
    }
    let mut recorded = Vec::new();
    for value in meta.get("source_section_ids").and_then(Value::as_array).into_iter().flatten() {
        let id = value.as_str().ok_or(Stop::Forward("a scope of another shape"))?;
        if by_id.contains_key(id) {
            recorded.push(id);
        }
    }
    answer.sections_recorded = !recorded.is_empty();
    let ids: Vec<&str> = if recorded.is_empty() {
        let mut ids: Vec<&str> = per_section.iter().map(|(id, _)| *id).collect();
        // A parent that is not of this bill has no row to name.
        if ids.iter().any(|id| !by_id.contains_key(id)) {
            return Err(Stop::Forward("a position under a parent of another bill"));
        }
        ids.sort_by(|a, b| by_id[a].at.ordinal.cmp(&by_id[b].at.ordinal));
        ids
    } else {
        recorded
    };
    answer.boq_name = name;
    answer.covers_whole_bill = in_scope.is_empty() || in_scope.len() == lines.len();
    answer.included_position_count = counted.len();
    answer.boq_position_count = lines.len();
    answer.sections = ids
        .into_iter()
        .map(|id| Section {
            id: id.to_owned(),
            ordinal: by_id[id].at.ordinal.clone(),
            description: by_id[id].at.description.clone(),
            position_count: per_section.iter().find(|(section, _)| *section == id).map_or(0, |(_, count)| *count),
        })
        .collect();
    Reply::json(&answer)
}

// ── Awards by section ──

#[derive(Serialize)]
struct Awarded {
    section_id: String,
    ordinal: String,
    description: String,
    award: Option<Value>,
}

#[derive(Serialize)]
struct Awards {
    package_id: String,
    sections: Vec<Awarded>,
    open_sections: Vec<String>,
    complete: bool,
}

/// Whether the package covers a line somewhere under the section.
fn covers(rows: &[Row], section: &str, scope: &HashSet<&str>) -> bool {
    let mut stack = vec![section];
    let mut seen = HashSet::new();
    while let Some(current) = stack.pop() {
        if !seen.insert(current) {
            continue;
        }
        for child in rows.iter().filter(|row| row.at.parent_id.as_deref() == Some(current)) {
            if child.groups() {
                stack.push(&child.at.id);
            } else if scope.is_empty() || scope.contains(child.at.id.as_str()) {
                return true;
            }
        }
    }
    false
}

pub(crate) async fn section_awards(ctx: Ctx, user: Principal) -> Outcome {
    opened(&ctx, &user).await?;
    unsealed(&ctx).await?;
    let (_, meta, bill) = package_and_bill(&ctx, &user).await?;
    let rows = bill.map(|(_, rows)| rows).unwrap_or_default();
    let awards = match meta.get("section_awards") {
        Some(Value::Object(awards)) => awards.clone(),
        _ => Map::new(),
    };
    let mut scope = declared(&meta)?;
    scope.retain(|id| rows.iter().any(|row| row.at.id == *id));
    let mut sections = Vec::new();
    for row in &rows {
        let id = row.at.id.as_str();
        if row.at.parent_id.as_deref().is_some_and(|p| !p.is_empty()) || !row.groups() {
            continue;
        }
        if scope.is_empty() || awards.contains_key(id) || covers(&rows, id, &scope) {
            sections.push(Awarded {
                section_id: id.to_owned(),
                ordinal: row.at.ordinal.clone(),
                description: row.at.description.clone(),
                award: awards.get(id).filter(|award| !award.is_null()).cloned(),
            });
        }
    }
    let open_sections: Vec<String> =
        sections.iter().filter(|s| s.award.is_none()).map(|s| s.section_id.clone()).collect();
    let complete = open_sections.is_empty();
    let package_id = ctx.id("package_id")?.to_string();
    Reply::json(&Awards { package_id, sections, open_sections, complete })
}

// ── Comparison ──

#[derive(sqlx::FromRow)]
struct Offer {
    id: String,
    company_name: String,
    total_amount: String,
    currency: String,
    status: String,
    line_items: String,
    metadata: String,
}

#[derive(Serialize)]
struct Priced {
    company_name: String,
    bid_id: String,
    unit_rate: Option<f64>,
    total: Option<f64>,
    deviation_pct: f64,
    priced: bool,
}

#[derive(Serialize)]
struct Compared {
    position_id: String,
    ordinal: String,
    description: String,
    unit: String,
    unit_label: String,
    budget_quantity: f64,
    budget_rate: String,
    budget_total: String,
    bids: Vec<Priced>,
    provis: String,
    section_id: String,
    section_ordinal: String,
    section_title: String,
}

#[derive(Serialize)]
struct Total {
    bid_id: String,
    company_name: String,
    total: f64,
    currency: String,
    deviation_pct: f64,
    deviation_known: bool,
    status: String,
    matched_lines: usize,
    total_lines: usize,
    provis_total: f64,
    boq_revision_no: i64,
    current_boq_revision: i64,
    revision_current: bool,
    missing_addenda: Vec<i64>,
    compliant: bool,
}

#[derive(Serialize)]
struct Comparison {
    package_id: String,
    package_name: String,
    bid_count: usize,
    bid_companies: Vec<String>,
    budget_total: String,
    budget_computed: String,
    budget_override: Option<String>,
    budget_provis_total: String,
    rows: Vec<Compared>,
    bid_totals: Vec<Total>,
    current_boq_revision: i64,
    published_addenda: usize,
}

/// `float(value.quantize(cents, ROUND_HALF_UP))`
fn cents(value: Num) -> Result<f64, Stop> {
    let value = value.round(2)?.float()?;
    // Python writes a larger one with an exponent of another spelling.
    if value.abs() < 1e15 { Ok(value) } else { Err(Stop::Forward("a figure too large to write alike")) }
}

/// A money field that is declared a decimal and given a float.
fn money(value: Num) -> Result<String, Stop> {
    Ok(format!("{:?}", cents(value)?))
}

/// `round(float((value - budget) / budget * 100), 1)`
fn deviation(value: Num, budget: Num) -> Result<f64, Stop> {
    let percent = value.minus(budget)?.over(budget)?.times(Num::HUNDRED)?.float()?;
    format!("{percent:.1}").parse().map_err(|_| Stop::Forward("a deviation that cannot be read"))
}

/// A number we wrote ourselves, 0 when there is none.
fn revision(meta: &Meta, name: &str) -> Result<i64, Stop> {
    match meta.get(name) {
        None | Some(Value::Null) => Ok(0),
        Some(value) => value.as_i64().ok_or(Stop::Forward("a revision number of another shape")),
    }
}

/// The outermost heading of every row, `(id, ordinal, title)`.
fn headings(rows: &[Row]) -> Result<HashMap<&str, [String; 3]>, Stop> {
    let by_id: HashMap<&str, &Row> = rows.iter().map(|row| (row.at.id.as_str(), row)).collect();
    let label = |row: &Row| [row.at.id.clone(), row.at.ordinal.clone(), row.at.description.clone()];
    let mut out = HashMap::new();
    let mut current: [String; 3] = Default::default();
    for row in rows {
        let mut top = None;
        let mut above = row.at.parent_id.as_deref();
        let mut seen = HashSet::new();
        while let Some(node) = above.and_then(|id| by_id.get(id)) {
            if !seen.insert(node.at.id.as_str()) {
                break;
            }
            if node.is_heading()? {
                top = Some(*node);
            }
            above = node.at.parent_id.as_deref();
        }
        if top.is_none() && row.at.parent_id.is_none() && row.is_heading()? {
            current = label(row);
            out.insert(row.at.id.as_str(), current.clone());
            continue;
        }
        out.insert(row.at.id.as_str(), top.map_or_else(|| current.clone(), label));
    }
    Ok(out)
}

pub(crate) async fn comparison(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&compared(&ctx, &user).await?)
}

/// The bids of an open package against its bill.
async fn compared(ctx: &Ctx, user: &Principal) -> Result<Comparison, Stop> {
    opened(ctx, user).await?;
    unsealed(ctx).await?;
    let (held, meta, bill) = package_and_bill(ctx, user).await?;
    if meta.get("resource_scope").is_some_and(Value::is_object) {
        return Err(Stop::Forward("a resource scope, which Python prices"));
    }
    let bids: Vec<Offer> = sqlx::query_as(
        "SELECT id, company_name, total_amount, currency, status, line_items::text AS line_items, \
         metadata::text AS metadata FROM oe_tendering_bid WHERE package_id = $1 \
         ORDER BY created_at DESC, company_name, id",
    )
    .bind(ctx.id("package_id")?)
    .fetch_all(&ctx.pool)
    .await?;
    let rows = bill.map(|(_, rows)| rows).unwrap_or_default();
    let scope = declared(&meta)?;
    let narrowed = rows.iter().any(|row| scope.contains(row.at.id.as_str()));
    let sections = headings(&rows)?;

    // Each bid's lines by position, the first one named wins.
    let mut lines = Vec::new();
    let mut bid_meta = Vec::new();
    for bid in &bids {
        let items = match serde_json::from_str::<Value>(&bid.line_items) {
            Ok(Value::Array(items)) => items,
            Ok(Value::Null) => Vec::new(),
            _ => return Err(Stop::Forward("priced lines of another shape")),
        };
        let mut index: HashMap<String, Meta> = HashMap::new();
        for item in items {
            let Value::Object(item) = item else { return Err(Stop::Forward("priced lines of another shape")) };
            if let Some(key) = item.get("position_id").and_then(Value::as_str).filter(|key| !key.is_empty()) {
                index.entry(key.to_owned()).or_insert(item);
            }
        }
        lines.push(index);
        bid_meta.push(object(&bid.metadata)?);
    }
    let codes: Vec<String> = bids.iter().map(|bid| py_strip(&bid.currency).to_uppercase()).collect();
    let mut counts: Vec<(&str, usize)> = Vec::new();
    for code in codes.iter().map(String::as_str).filter(|code| !code.is_empty()) {
        match counts.iter_mut().find(|entry| entry.0 == code) {
            Some((_, count)) => *count += 1,
            None => counts.push((code, 1)),
        }
    }
    let baseline = counts.iter().max_by(|a, b| a.1.cmp(&b.1).then(a.0.cmp(b.0))).map_or("", |(code, _)| *code);
    let same = |code: &str| baseline.is_empty() || code.is_empty() || code == baseline;

    let mut out = Vec::new();
    let (mut budget_total, mut provis_total) = (Num::ZERO, Num::ZERO);
    let mut line_count = 0;
    let mut matched = vec![0usize; bids.len()];
    let mut provis_by_bid = vec![Num::ZERO; bids.len()];
    for row in rows.iter().filter(|row| !narrowed || scope.contains(row.at.id.as_str())) {
        if row.is_heading()? {
            continue;
        }
        let number = |text: &str| Num::read(text).map(|value| value.unwrap_or(Num::ZERO));
        let (quantity, rate) = (number(&row.at.quantity)?, number(&row.at.unit_rate)?);
        let mut total = number(&row.at.total)?;
        if total.is_zero() {
            total = quantity.times(rate)?;
        }
        let provis = py_strip(&text_of(&row.metadata, "gaeb_provis")?).to_owned();
        let excluded = provis.to_lowercase() == "withouttotal";
        if excluded {
            provis_total = provis_total.plus(total)?;
        } else {
            budget_total = budget_total.plus(total)?;
        }
        let unit = py_strip(&row.at.unit).to_lowercase();
        let is_line = !unit.is_empty() && unit != "section" && !row.line().is_empty()?;
        line_count += usize::from(is_line);
        let mut entries = Vec::new();
        for (at, bid) in bids.iter().enumerate() {
            let offered = lines[at]
                .get(&row.at.id)
                .filter(|item| item.get("unit_rate").is_some_and(|rate| !rate.is_null() && rate.as_str() != Some("")));
            let mut entry = Priced {
                company_name: bid.company_name.clone(),
                bid_id: bid.id.clone(),
                unit_rate: None,
                total: None,
                deviation_pct: 0.0,
                priced: false,
            };
            if let Some(item) = offered {
                matched[at] += usize::from(is_line);
                let (bid_rate, bid_total) = (amount_of(item.get("unit_rate"))?, amount_of(item.get("total"))?);
                if excluded {
                    provis_by_bid[at] = provis_by_bid[at].plus(bid_total)?;
                }
                if rate.is_positive() && same(&codes[at]) {
                    entry.deviation_pct = deviation(bid_rate, rate)?;
                }
                entry.unit_rate = Some(cents(bid_rate)?);
                entry.total = Some(cents(bid_total)?);
                entry.priced = true;
            }
            entries.push(entry);
        }
        let [section_id, section_ordinal, section_title] =
            sections.get(row.at.id.as_str()).cloned().unwrap_or_default();
        out.push(Compared {
            position_id: row.at.id.clone(),
            ordinal: row.at.ordinal.clone(),
            description: row.at.description.clone(),
            unit: row.at.unit.clone(),
            unit_label: unit_label(&row.at.unit),
            budget_quantity: cents(quantity)?,
            budget_rate: money(rate)?,
            budget_total: money(total)?,
            bids: entries,
            provis,
            section_id,
            section_ordinal,
            section_title,
        });
    }

    let computed = budget_total;
    let budget_override = entered(&meta)?;
    budget_total = budget_override.unwrap_or(budget_total);

    let current = revision(&meta, "boq_revision_no")?;
    let mut published = Vec::new();
    for addendum in records(&meta, "addenda") {
        if addendum.get("published_at").is_some_and(truthy) {
            let acknowledged: HashSet<String> = records(&addendum, "acknowledged_by")
                .iter()
                .map(|entry| match entry.get("bidder_id") {
                    Some(Value::String(id)) => Ok(id.clone()),
                    _ => Err(Stop::Forward("an acknowledgement of another shape")),
                })
                .collect::<Result<_, Stop>>()?;
            published.push((revision(&addendum, "revision_no")?, acknowledged));
        }
    }
    published.sort_by_key(|(number, _)| *number);

    let mut bid_totals = Vec::new();
    for (at, bid) in bids.iter().enumerate() {
        let total = Num::read(&bid.total_amount)?.unwrap_or(Num::ZERO);
        let known = budget_total.is_positive() && total.is_positive() && same(&codes[at]);
        let recipient = match bid_meta[at].get("recipient_id") {
            Some(Value::String(id)) => Some(id),
            Some(value) if truthy(value) => return Err(Stop::Forward("a recipient of another shape")),
            _ => None,
        };
        let missing: Vec<i64> = published
            .iter()
            .filter(|(_, by)| !by.contains(&bid.id) && !recipient.is_some_and(|id| by.contains(id)))
            .map(|(number, _)| *number)
            .collect();
        let priced_revision = revision(&bid_meta[at], "boq_revision_no")?;
        bid_totals.push(Total {
            bid_id: bid.id.clone(),
            company_name: bid.company_name.clone(),
            total: cents(total)?,
            currency: bid.currency.clone(),
            deviation_pct: if known { deviation(total, budget_total)? } else { 0.0 },
            deviation_known: known,
            status: bid.status.clone(),
            matched_lines: matched[at],
            total_lines: line_count,
            provis_total: cents(provis_by_bid[at])?,
            boq_revision_no: priced_revision,
            current_boq_revision: current,
            revision_current: priced_revision >= current,
            compliant: missing.is_empty() && priced_revision >= current,
            missing_addenda: missing,
        });
    }
    let override_text = budget_override.map(money).transpose()?;
    Ok(Comparison {
        package_id: ctx.id("package_id")?.to_string(),
        package_name: held.name,
        bid_count: bids.len(),
        bid_companies: bids.iter().map(|bid| bid.company_name.clone()).collect(),
        budget_total: money(budget_total)?,
        budget_computed: money(computed)?,
        budget_override: override_text,
        budget_provis_total: money(provis_total)?,
        rows: out,
        bid_totals,
        current_boq_revision: current,
        published_addenda: published.len(),
    })
}

/// The figure the buyer entered, when it is one of zero or more.
fn entered(meta: &Meta) -> Result<Option<Num>, Stop> {
    Ok(match meta.get("budget_override") {
        None | Some(Value::Null) => None,
        Some(Value::String(text)) if text.is_empty() => None,
        value => Some(amount_of(value)?).filter(|value| !value.is_negative()),
    })
}

/// `_package_budget`: the lines in scope added up, or the figure the buyer entered.
pub(crate) async fn budget(ctx: &Ctx, user: &Principal) -> Result<String, Stop> {
    let (_, meta, bill) = package_and_bill(ctx, user).await?;
    let Some((_, rows)) = bill else { return Ok("0".to_owned()) };
    if meta.get("resource_scope").is_some_and(Value::is_object) {
        return Err(Stop::Forward("a resource scope, which Python prices"));
    }
    let scope = declared(&meta)?;
    let narrowed = rows.iter().any(|row| scope.contains(row.at.id.as_str()));
    let mut total = Num::ZERO;
    for row in rows.iter().filter(|row| !narrowed || scope.contains(row.at.id.as_str())) {
        if py_strip(&text_of(&row.metadata, "gaeb_provis")?).to_lowercase() == "withouttotal" {
            continue;
        }
        let number = |text: &str| Num::read(text).map(|value| value.unwrap_or(Num::ZERO));
        let mut line = number(&row.at.total)?;
        if line.is_zero() {
            line = number(&row.at.quantity)?.times(number(&row.at.unit_rate)?)?;
        }
        total = total.plus(line)?;
    }
    Ok(Plain(entered(&meta)?.unwrap_or(total)).to_string())
}

// ── Price mirror ──

#[derive(Serialize)]
struct Bidder {
    bid_id: String,
    company_name: String,
    currency: String,
    comparable: bool,
    total: String,
    lines: usize,
    priced: usize,
    missing: usize,
    high: usize,
    low: usize,
}

#[derive(Serialize)]
struct Cell {
    bid_id: String,
    priced: bool,
    rate: Option<String>,
    total: Option<String>,
    flag: Option<&'static str>,
    lowest: bool,
}

#[derive(Serialize)]
struct Ranked {
    position_id: String,
    ordinal: String,
    description: String,
    unit: String,
    quantity: Value,
    budget_rate: String,
    min_rate: Option<String>,
    median_rate: Option<String>,
    missing: usize,
    bids: Vec<Cell>,
}

#[derive(Serialize)]
struct Totals {
    line_count: usize,
    missing_prices: usize,
    outliers: usize,
}

#[derive(Serialize)]
struct Mirror {
    package_id: String,
    currency: String,
    outlier_threshold_pct: u8,
    bidders: Vec<Bidder>,
    rows: Vec<Ranked>,
    totals: Totals,
}

/// The decimal of a figure the comparison writes as a float.
fn figure(value: f64) -> Result<Num, Stop> {
    Num::of_float(value)
}

/// The middle of prices that are sorted and not empty.
fn median(sorted: &[Num]) -> Result<Num, Stop> {
    let mid = sorted.len() / 2;
    if sorted.len() % 2 == 1 { Ok(sorted[mid]) } else { sorted[mid - 1].plus(sorted[mid])?.over(Num::new(2, 0)) }
}

/// `classify_rate`: 15 percent and more away from the median.
fn outlier(rate: Num, priced: &[Num]) -> Result<Option<&'static str>, Stop> {
    if priced.len() < 2 || !rate.is_positive() {
        return Ok(None);
    }
    let median = median(priced)?;
    if rate.compare(median.times(Num::new(115, 2))?)? != Ordering::Less {
        return Ok(Some("high"));
    }
    let low = rate.compare(median.times(Num::new(85, 2))?)? != Ordering::Greater;
    Ok(low.then_some("low"))
}

pub(crate) async fn price_mirror(ctx: Ctx, user: Principal) -> Outcome {
    if ask::flag(&ctx, "validate")? == Some(true) {
        return Err(Stop::Forward("the rules of the price mirror, which Python runs"));
    }
    let comparison = compared(&ctx, &user).await?;
    // The currency most bids quote, the first of equally many.
    let mut counts: Vec<(String, usize)> = Vec::new();
    for bid in comparison.bid_totals.iter().filter(|bid| !bid.currency.is_empty()) {
        let code = bid.currency.to_uppercase();
        match counts.iter_mut().find(|entry| entry.0 == code) {
            Some(entry) => entry.1 += 1,
            None => counts.push((code, 1)),
        }
    }
    let mut base = (String::new(), 0);
    for (code, count) in counts {
        if count > base.1 {
            base = (code, count);
        }
    }
    let base = base.0;
    let mut bidders: Vec<Bidder> = comparison
        .bid_totals
        .iter()
        .map(|bid| Bidder {
            bid_id: bid.bid_id.clone(),
            company_name: bid.company_name.clone(),
            currency: bid.currency.clone(),
            comparable: base.is_empty() || bid.currency.to_uppercase() == base,
            total: format!("{:?}", bid.total),
            lines: 0,
            priced: 0,
            missing: 0,
            high: 0,
            low: 0,
        })
        .collect();

    let mut rows = Vec::new();
    for row in comparison.rows {
        // The entries of a row are the bids in their order, as the totals are.
        if row.bids.is_empty() {
            continue;
        }
        let budget = Num::read(&row.budget_total)?.unwrap_or(Num::ZERO);
        if !row.bids.iter().any(|entry| entry.priced) && budget.is_zero() {
            continue;
        }
        let mut positive = Vec::new();
        for (entry, bidder) in row.bids.iter().zip(&bidders) {
            if let (true, Some(rate)) = (bidder.comparable, entry.unit_rate) {
                let rate = figure(rate)?;
                if rate.is_positive() {
                    positive.push(rate);
                }
            }
        }
        // A stable order, so that the first of equal prices is the lowest, as `min` takes it.
        let mut failed = None;
        positive.sort_by(|a, b| {
            a.compare(*b).unwrap_or_else(|stop| {
                failed = Some(stop);
                Ordering::Equal
            })
        });
        if let Some(stop) = failed {
            return Err(stop);
        }
        let mut cells = Vec::new();
        for (entry, bidder) in row.bids.iter().zip(&mut bidders) {
            bidder.lines += 1;
            let rate = entry.unit_rate.map(figure).transpose()?;
            let mut flag = None;
            if entry.priced {
                bidder.priced += 1;
                if let (true, Some(rate)) = (bidder.comparable, rate) {
                    flag = outlier(rate, &positive)?;
                    bidder.high += usize::from(flag == Some("high"));
                    bidder.low += usize::from(flag == Some("low"));
                }
            } else {
                bidder.missing += 1;
            }
            let mut lowest = false;
            if let (true, Some(rate), true, Some(least)) =
                (bidder.comparable, rate, positive.len() >= 2, positive.first())
            {
                lowest = rate.compare(*least)? == Ordering::Equal;
            }
            cells.push(Cell {
                bid_id: entry.bid_id.clone(),
                priced: entry.priced,
                rate: entry.unit_rate.map(|rate| format!("{rate:?}")),
                total: entry.total.map(|total| format!("{total:?}")),
                flag,
                lowest,
            });
        }
        rows.push(Ranked {
            position_id: row.position_id,
            ordinal: row.ordinal,
            description: row.description,
            unit: row.unit,
            // `value or 0`: nothing of it is the whole number.
            quantity: if row.budget_quantity == 0.0 { 0.into() } else { row.budget_quantity.into() },
            budget_rate: row.budget_rate,
            min_rate: positive.first().map(|rate| Plain(*rate).to_string()),
            median_rate: if positive.is_empty() { None } else { Some(Plain(median(&positive)?).to_string()) },
            missing: cells.iter().filter(|cell| !cell.priced).count(),
            bids: cells,
        });
    }
    let totals = Totals {
        line_count: rows.len(),
        missing_prices: bidders.iter().map(|bidder| bidder.missing).sum(),
        outliers: bidders.iter().map(|bidder| bidder.high + bidder.low).sum(),
    };
    Reply::json(&Mirror {
        package_id: comparison.package_id,
        currency: base,
        outlier_threshold_pct: 15,
        bidders,
        rows,
        totals,
    })
}

// ── Bid leveling ──

#[derive(Serialize)]
struct Levelled {
    bid_id: String,
    company_name: String,
    raw_amount: String,
    leveled_amount: String,
    matched_lines: usize,
    scaled_lines: usize,
    imputed_lines: usize,
    currency: String,
}

#[derive(Serialize)]
struct LevelCell {
    bid_id: String,
    company_name: String,
    raw_total: f64,
    leveled_total: f64,
    status: &'static str,
    unit_rate: String,
    imputed_rule: &'static str,
    imputed_from: usize,
}

#[derive(Serialize)]
struct LevelRow {
    position_id: String,
    line_code: String,
    description: String,
    unit: String,
    unit_label: String,
    reference_quantity: f64,
    reference_rate: f64,
    reference_total: f64,
    cells: Vec<LevelCell>,
}

#[derive(Serialize)]
struct Matrix {
    package_id: String,
    package_name: String,
    currency: String,
    excluded_off_currency: usize,
    imputation_rule: &'static str,
    bid_summaries: Vec<Levelled>,
    rows: Vec<LevelRow>,
}

/// `str(value.quantize(cents, ROUND_HALF_UP))`
fn amount_text(value: Num) -> Result<String, Stop> {
    Ok(Plain(value.round(2)?).to_string())
}

/// A priced line has a unit rate that is neither missing nor empty.
fn quoted(item: &Meta) -> bool {
    item.get("unit_rate").is_some_and(|rate| !rate.is_null() && rate.as_str() != Some(""))
}

/// The rate an unpriced line costs: the median of what the others quoted, else the reference rate.
fn imputed(
    indexes: &[HashMap<String, Meta>],
    at: usize,
    position: &str,
    reference: Num,
) -> Result<(Num, &'static str, usize), Stop> {
    let mut others = Vec::new();
    for (other, index) in indexes.iter().enumerate() {
        if let Some(item) = index.get(position).filter(|item| other != at && quoted(item)) {
            let rate = amount_of(item.get("unit_rate"))?;
            if rate.is_positive() {
                others.push(rate);
            }
        }
    }
    if others.is_empty() {
        return Ok(if reference.is_positive() { (reference, "reference_rate", 0) } else { (Num::ZERO, "none", 0) });
    }
    let mut failed = None;
    others.sort_by(|a, b| {
        a.compare(*b).unwrap_or_else(|stop| {
            failed = Some(stop);
            Ordering::Equal
        })
    });
    if let Some(stop) = failed {
        return Err(stop);
    }
    Ok((median(&others)?, "median_of_bids", others.len()))
}

pub(crate) async fn leveling(ctx: Ctx, user: Principal) -> Outcome {
    opened(&ctx, &user).await?;
    unsealed(&ctx).await?;
    let (held, meta, bill) = package_and_bill(&ctx, &user).await?;
    if meta.get("resource_scope").is_some_and(Value::is_object) {
        return Err(Stop::Forward("a resource scope, which Python prices"));
    }
    let project_currency: Option<String> = sqlx::query_scalar(
        "SELECT p.currency FROM oe_projects_project p JOIN oe_tendering_package t ON t.project_id = p.id \
          WHERE t.id = $1",
    )
    .bind(ctx.id("package_id")?)
    .fetch_one(&ctx.pool)
    .await?;
    let currency = py_strip(&project_currency.unwrap_or_default()).to_uppercase();
    let mut bids: Vec<Offer> = sqlx::query_as(
        "SELECT id, company_name, total_amount, currency, status, line_items::text AS line_items, \
         metadata::text AS metadata FROM oe_tendering_bid WHERE package_id = $1 \
         ORDER BY created_at DESC, company_name, id",
    )
    .bind(ctx.id("package_id")?)
    .fetch_all(&ctx.pool)
    .await?;
    let all = bids.len();
    bids.retain(|bid| {
        let code = py_strip(&bid.currency).to_uppercase();
        currency.is_empty() || code.is_empty() || code == currency
    });

    // Each bid's lines by position, the last one named wins.
    let mut indexes = Vec::new();
    for bid in &bids {
        let items = match serde_json::from_str::<Value>(&bid.line_items) {
            Ok(Value::Array(items)) => items,
            Ok(Value::Null) => Vec::new(),
            _ => return Err(Stop::Forward("priced lines of another shape")),
        };
        let mut index: HashMap<String, Meta> = HashMap::new();
        for item in items {
            let Value::Object(item) = item else { continue };
            match item.get("position_id") {
                Some(Value::String(key)) if !key.is_empty() => {
                    index.insert(key.clone(), item);
                }
                Some(key) if truthy(key) => return Err(Stop::Forward("priced lines of another shape")),
                _ => {}
            }
        }
        indexes.push(index);
    }
    let mut summaries = Vec::new();
    for bid in &bids {
        summaries.push((Num::read(&bid.total_amount)?.unwrap_or(Num::ZERO), Num::ZERO, [0usize; 3]));
    }

    let rows = bill.map(|(_, rows)| rows).unwrap_or_default();
    let scope = declared(&meta)?;
    let narrowed = rows.iter().any(|row| scope.contains(row.at.id.as_str()));
    let mut out = Vec::new();
    for row in rows.iter().filter(|row| !narrowed || scope.contains(row.at.id.as_str())) {
        let unit = py_strip(&row.at.unit).to_lowercase();
        if unit.is_empty() || unit == "section" || row.line().is_empty()? {
            continue;
        }
        let number = |text: &str| Num::read(text).map(|value| value.unwrap_or(Num::ZERO));
        let (quantity, rate) = (number(&row.at.quantity)?, number(&row.at.unit_rate)?);
        let mut total = number(&row.at.total)?;
        if total.is_zero() {
            total = quantity.times(rate)?;
        }
        let mut cells = Vec::new();
        for (at, bid) in bids.iter().enumerate() {
            let (_, levelled, counts) = &mut summaries[at];
            let (unit_rate, raw, leveled, status, rule, from) =
                match indexes[at].get(&row.at.id).filter(|item| quoted(item)) {
                    Some(item) => {
                        let (unit_rate, raw) = (amount_of(item.get("unit_rate"))?, amount_of(item.get("total"))?);
                        let leveled = if quantity.is_positive() { unit_rate.times(quantity)? } else { raw };
                        let apart = raw.is_positive()
                            && leveled.minus(raw)?.abs().compare(Num::new(1, 2))? == Ordering::Greater;
                        counts[usize::from(apart)] += 1;
                        (unit_rate, raw, leveled, if apart { "scaled" } else { "matched" }, "", 0)
                    }
                    None => {
                        let (unit_rate, rule, from) = imputed(&indexes, at, &row.at.id, rate)?;
                        let leveled = if quantity.is_positive() { unit_rate.times(quantity)? } else { Num::ZERO };
                        counts[2] += 1;
                        (unit_rate, Num::ZERO, leveled, "imputed", rule, from)
                    }
                };
            *levelled = levelled.plus(leveled)?;
            cells.push(LevelCell {
                bid_id: bid.id.clone(),
                company_name: bid.company_name.clone(),
                raw_total: cents(raw)?,
                leveled_total: cents(leveled)?,
                status,
                unit_rate: amount_text(unit_rate)?,
                imputed_rule: rule,
                imputed_from: from,
            });
        }
        out.push(LevelRow {
            position_id: row.at.id.clone(),
            line_code: row.at.ordinal.clone(),
            description: row.at.description.clone(),
            unit: row.at.unit.clone(),
            unit_label: unit_label(&row.at.unit),
            reference_quantity: quantity.float()?,
            reference_rate: cents(rate)?,
            reference_total: cents(total)?,
            cells,
        });
    }
    let mut bid_summaries = Vec::new();
    for (bid, (raw, leveled, [matched, scaled, imputed])) in bids.into_iter().zip(summaries) {
        bid_summaries.push(Levelled {
            bid_id: bid.id,
            company_name: bid.company_name,
            raw_amount: amount_text(raw)?,
            leveled_amount: amount_text(leveled)?,
            matched_lines: matched,
            scaled_lines: scaled,
            imputed_lines: imputed,
            currency: bid.currency,
        });
    }
    Reply::json(&Matrix {
        package_id: ctx.id("package_id")?.to_string(),
        package_name: held.name,
        currency,
        excluded_off_currency: all - bid_summaries.len(),
        imputation_rule: "median_of_other_bids_else_reference_rate",
        bid_summaries,
        rows: out,
    })
}
