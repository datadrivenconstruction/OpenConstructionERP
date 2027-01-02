//! Editable estimate templates of one user. The built-in templates are code of Python, which
//! answers for them.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Fields, Input, Outcome, Principal, Refusal, Reply, Stop, Written,
    body::{flag, id, stripped},
    json::dumps,
    new_id,
    text::{is_id, py_strip},
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::PgConnection;

use crate::{access, write::done};

const ODD: Stop = Stop::Forward("a template of a shape Python judges");

/// A quantity or a rate as `money_text` writes it. `None` for what `_clean_amount` may judge.
pub(crate) fn money_text(text: &str) -> Option<Option<String>> {
    let text = py_strip(text).replace(',', ".");
    if text.is_empty() {
        return Some(None);
    }
    let (sign, body) = text.strip_prefix('-').map_or(("", text.as_str()), |rest| ("-", rest));
    let (whole, part) = body.split_once('.').map_or((body, None), |(whole, part)| (whole, Some(part)));
    let digits = |text: &str| (1..=15).contains(&text.len()) && text.bytes().all(|b| b.is_ascii_digit());
    if !digits(whole) || part.is_some_and(|part| !digits(part)) {
        return None;
    }
    let whole = whole.trim_start_matches('0');
    let whole = if whole.is_empty() { "0" } else { whole };
    let part = part.unwrap_or_default().trim_end_matches('0');
    let text = if part.is_empty() { whole.to_owned() } else { format!("{whole}.{part}") };
    // `-0` reads as `0`.
    Some(Some(if text == "0" { text } else { format!("{sign}{text}") }))
}

/// `str` with `str_strip_whitespace`.
fn string(value: &Value, most: usize) -> Option<String> {
    stripped(0, most)(value)
}

fn field(of: &Map<String, Value>, name: &str, most: usize, default: &str) -> Option<String> {
    of.get(name).map_or_else(|| Some(default.to_owned()), |value| string(value, most))
}

/// An optional quantity or rate, sent as a text or a whole number.
fn amount(of: &Map<String, Value>, name: &str) -> Option<Option<String>> {
    match of.get(name) {
        None | Some(Value::Null) => Some(None),
        Some(Value::String(text)) => money_text(text),
        Some(Value::Number(number)) => money_text(&number.as_i64()?.to_string()),
        Some(_) => None,
    }
}

/// `dict[str, str]`
fn codes(value: Option<&Value>) -> Option<Map<String, Value>> {
    let Some(value) = value else { return Some(Map::new()) };
    let mut codes = Map::new();
    for (key, code) in value.as_object()? {
        if py_strip(key) != key {
            return None;
        }
        codes.insert(key.clone(), Value::String(string(code, usize::MAX)?));
    }
    Some(codes)
}

#[derive(Serialize)]
pub(crate) struct Position {
    ordinal: String,
    description: String,
    unit: String,
    quantity: Option<String>,
    qty_factor: Option<String>,
    rate: Option<String>,
    classification: Map<String, Value>,
}

#[derive(Serialize)]
pub(crate) struct Section {
    ordinal: String,
    description: String,
    classification: Map<String, Value>,
    positions: Vec<Position>,
}

#[derive(Serialize)]
pub(crate) struct Markup {
    name: String,
    markup_type: String,
    category: String,
    percentage: String,
    fixed_amount: String,
    apply_to: String,
    metadata: Map<String, Value>,
}

fn position(value: &Value) -> Option<Position> {
    let of = value.as_object()?;
    Some(Position {
        ordinal: field(of, "ordinal", 50, "")?,
        description: field(of, "description", 5000, "")?,
        unit: field(of, "unit", 20, "")?,
        quantity: amount(of, "quantity")?,
        qty_factor: amount(of, "qty_factor")?,
        rate: amount(of, "rate")?,
        classification: codes(of.get("classification"))?,
    })
}

fn section(value: &Value) -> Option<Section> {
    let of = value.as_object()?;
    let positions = match of.get("positions") {
        None => Vec::new(),
        Some(list) => list.as_array().filter(|list| list.len() <= 5000)?.iter().map(position).collect::<Option<_>>()?,
    };
    Some(Section {
        ordinal: field(of, "ordinal", 50, "")?,
        description: field(of, "description", 1000, "")?,
        classification: codes(of.get("classification"))?,
        positions,
    })
}

fn markup(value: &Value) -> Option<Markup> {
    let of = value.as_object()?;
    // Only the pricing keys of the metadata are kept, which Python picks.
    if of.get("metadata").is_some_and(|value| !value.as_object().is_some_and(Map::is_empty)) {
        return None;
    }
    let number = |name| match of.get(name) {
        None => Some("0".to_owned()),
        Some(_) => amount(of, name).map(|sum| sum.unwrap_or_else(|| "0".to_owned())),
    };
    Some(Markup {
        name: string(of.get("name")?, 255).filter(|name| !name.is_empty())?,
        markup_type: field(of, "markup_type", 50, "percentage")?,
        category: field(of, "category", 100, "overhead")?,
        percentage: number("percentage")?,
        fixed_amount: number("fixed_amount")?,
        apply_to: field(of, "apply_to", 50, "direct_cost")?,
        metadata: Map::new(),
    })
}

fn sections(value: &Value) -> Option<Vec<Section>> {
    value.as_array().filter(|list| list.len() <= 500)?.iter().map(section).collect()
}

fn markups(value: &Value) -> Option<Vec<Markup>> {
    value.as_array().filter(|list| list.len() <= 100)?.iter().map(markup).collect()
}

/// `TemplateWrite`
pub(crate) struct Draft {
    name: String,
    description: String,
    icon: String,
    classification_standard: String,
    sections: Vec<Section>,
    markups: Vec<Markup>,
}

impl Input for Draft {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let word = |name, most, default: &str| fields.get(name, |value| string(value, most))?.or(default.to_owned());
        Ok(Self {
            name: word("name", 255, "")?,
            description: word("description", 5000, "")?,
            icon: word("icon", 50, "FileText")?,
            classification_standard: word("classification_standard", 50, "")?,
            sections: fields.get("sections", sections)?.or(Vec::new())?,
            markups: fields.get("markups", markups)?.or(Vec::new())?,
        })
    }
}

#[derive(Serialize)]
struct At {
    #[serde(skip_serializing_if = "Option::is_none")]
    section: Option<usize>,
    #[serde(skip_serializing_if = "Option::is_none")]
    position: Option<usize>,
}

#[derive(Serialize)]
struct Issue {
    rule_id: &'static str,
    severity: &'static str,
    path: At,
    params: Map<String, Value>,
}

fn issue(rule_id: &'static str, section: Option<usize>, position: Option<usize>, params: &[(&str, Value)]) -> Issue {
    let params = params.iter().map(|(name, value)| ((*name).to_owned(), value.clone())).collect();
    Issue { rule_id, severity: "warning", path: At { section, position }, params }
}

/// `validate_template`: every rule is a warning.
fn validate(name: &str, standard: &str, sections: &[Section], markups: &[Markup]) -> Vec<Issue> {
    let mut issues = Vec::new();
    if name.is_empty() {
        issues.push(issue("boq.template.name_present", None, None, &[]));
    }
    if sections.is_empty() {
        issues.push(issue("boq.template.has_sections", None, None, &[]));
    }
    let mut seen: Vec<(&str, usize, usize, bool)> = Vec::new();
    for (s, section) in sections.iter().enumerate() {
        let ordinal = ("ordinal", Value::from(section.ordinal.as_str()));
        if section.description.is_empty() {
            let params = [ordinal.clone()];
            issues.push(issue("boq.template.section_described", Some(s), None, &params));
        }
        if section.positions.is_empty() {
            let params = [ordinal, ("name", Value::from(section.description.as_str()))];
            issues.push(issue("boq.template.section_not_empty", Some(s), None, &params));
        }
        for (p, line) in section.positions.iter().enumerate() {
            let ordinal = ("ordinal", Value::from(line.ordinal.as_str()));
            let mut flag = |rule| issues.push(issue(rule, Some(s), Some(p), std::slice::from_ref(&ordinal)));
            if line.description.is_empty() {
                flag("boq.template.position_described");
            }
            if line.unit.is_empty() {
                flag("boq.template.position_has_unit");
            }
            if !standard.is_empty() && line.classification.values().all(|code| code.as_str() == Some("")) {
                let params = [ordinal.clone(), ("standard", Value::from(standard))];
                issues.push(issue("boq.template.position_classified", Some(s), Some(p), &params));
            }
            if line.ordinal.is_empty() {
                continue;
            }
            const TWICE: &str = "boq.template.ordinal_unique";
            if let Some(first) = seen.iter_mut().find(|first| first.0 == line.ordinal) {
                if !first.3 {
                    first.3 = true;
                    issues.push(issue(TWICE, Some(first.1), Some(first.2), std::slice::from_ref(&ordinal)));
                }
                issues.push(issue(TWICE, Some(s), Some(p), &[ordinal]));
            } else {
                seen.push((&line.ordinal, s, p, false));
            }
        }
    }
    for (index, markup) in markups.iter().enumerate() {
        let percent = markup.percentage.parse::<f64>().unwrap_or(0.0);
        if !(0.0..=100.0).contains(&percent) {
            let params = [
                ("name", Value::from(markup.name.as_str())),
                ("percentage", Value::from(markup.percentage.as_str())),
                ("index", Value::from(index)),
            ];
            issues.push(issue("boq.template.markup_within_band", None, None, &params));
        }
    }
    issues
}

pub(crate) async fn check(_: Ctx, _: Principal, new: Draft, change: Change) -> Result<Written, Stop> {
    let issues = validate(&new.name, &new.classification_standard, &new.sections, &new.markups);
    done(change, Reply::json(&issues)?)
}

#[derive(sqlx::FromRow)]
struct Stored {
    owner_id: String,
    name: String,
    description: String,
    icon: String,
    classification_standard: String,
    origin: String,
    copied_from: Option<String>,
    sections: Option<String>,
    markups: Option<String>,
}

const ONE: &str = "SELECT owner_id, name, description, icon, classification_standard, origin, copied_from, \
     sections::text AS sections, markups::text AS markups FROM oe_boq_template WHERE id = $1";

#[derive(Serialize)]
struct Detail<'a> {
    id: &'a str,
    builtin: bool,
    name: &'a str,
    description: &'a str,
    icon: &'a str,
    classification_standard: &'a str,
    origin: &'a str,
    copied_from: Option<&'a str>,
    sections: &'a [Section],
    markups: &'a [Markup],
    warnings: Vec<Issue>,
}

fn missing() -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, "Template not found").into()
}

/// The template in the path. A built-in one has a name for an id, which Python serves.
fn named(ctx: &Ctx) -> Result<&str, Stop> {
    let id = ctx.word("template_id")?;
    if !is_id(id) {
        return Err(Stop::Forward("not the id of an own template"));
    }
    Ok(id)
}

/// A stored list read as the schema reads it; an empty value is an empty list.
fn kept<T>(text: Option<&str>, read: fn(&Value) -> Option<Vec<T>>) -> Result<Vec<T>, Stop> {
    let value: Value = serde_json::from_str(text.unwrap_or("[]")).map_err(|_| ODD)?;
    if value.is_null() { Ok(Vec::new()) } else { read(&value).ok_or(ODD) }
}

/// The row of the caller; another user's template reads as missing.
async fn row(db: &mut PgConnection, template: &str, user: &str) -> Result<(Stored, Draft), Stop> {
    let row: Option<Stored> = sqlx::query_as(ONE).bind(template).fetch_optional(db).await?;
    let row = row.filter(|row| row.owner_id == user).ok_or_else(missing)?;
    let draft = Draft {
        name: row.name.clone(),
        description: row.description.clone(),
        icon: row.icon.clone(),
        classification_standard: row.classification_standard.clone(),
        sections: kept(row.sections.as_deref(), sections)?,
        markups: kept(row.markups.as_deref(), markups)?,
    };
    Ok((row, draft))
}

fn answer(id: &str, draft: &Draft, origin: &str, copied_from: Option<&str>) -> Outcome {
    Reply::json(&Detail {
        id,
        builtin: false,
        name: &draft.name,
        description: &draft.description,
        icon: &draft.icon,
        classification_standard: &draft.classification_standard,
        origin,
        copied_from,
        sections: &draft.sections,
        markups: &draft.markups,
        warnings: validate(&draft.name, &draft.classification_standard, &draft.sections, &draft.markups),
    })
}

pub(crate) async fn one(ctx: Ctx, user: Principal) -> Outcome {
    let id = named(&ctx)?;
    let mut db = ctx.pool.acquire().await?;
    let (row, draft) = self::row(&mut db, id, &user.id).await?;
    // Text that the schema would strip is no longer the stored text the warnings name.
    answer(id, &draft, &row.origin, row.copied_from.as_deref())
}

fn listed<T: Serialize>(items: &[T]) -> Result<String, Stop> {
    Ok(dumps(&serde_json::to_value(items).map_err(|_| ODD)?))
}

/// `TemplateService.create`
async fn insert(
    mut change: Change,
    owner: &str,
    mut draft: Draft,
    origin: &str,
    copied_from: Option<&str>,
) -> Result<Written, Stop> {
    let held: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_boq_template WHERE owner_id = $1")
        .bind(owner)
        .fetch_one(change.db())
        .await?;
    if held >= 500 {
        return Err(Stop::Forward("Python refuses one more template"));
    }
    if draft.name.is_empty() {
        "Template".clone_into(&mut draft.name);
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_boq_template (id, created_at, updated_at, owner_id, name, description, icon, \
         classification_standard, origin, copied_from, sections, markups) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::json, $10::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(owner)
    .bind(&draft.name)
    .bind(&draft.description)
    .bind(&draft.icon)
    .bind(&draft.classification_standard)
    .bind(origin)
    .bind(copied_from)
    .bind(listed(&draft.sections)?)
    .bind(listed(&draft.markups)?)
    .execute(change.db())
    .await?;
    let reply = answer(&id, &draft, origin, copied_from)?.created();
    done(change, reply)
}

pub(crate) async fn create(_: Ctx, user: Principal, new: Draft, change: Change) -> Result<Written, Stop> {
    insert(change, &user.id, new, "manual", None).await
}

pub(crate) async fn update(ctx: Ctx, user: Principal, mut new: Draft, mut change: Change) -> Result<Written, Stop> {
    let id = named(&ctx)?;
    let (held, _) = row(change.db(), id, &user.id).await?;
    if new.name.is_empty() {
        new.name.clone_from(&held.name);
    }
    sqlx::query(
        "UPDATE oe_boq_template SET name = $2, description = $3, icon = $4, classification_standard = $5, \
         sections = $6::text::json, markups = $7::text::json, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .bind(&new.name)
    .bind(&new.description)
    .bind(&new.icon)
    .bind(&new.classification_standard)
    .bind(listed(&new.sections)?)
    .bind(listed(&new.markups)?)
    .execute(change.db())
    .await?;
    let reply = answer(id, &new, &held.origin, held.copied_from.as_deref())?;
    done(change, reply)
}

pub(crate) async fn duplicate(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = named(&ctx)?;
    let name = ctx.query("name");
    if name.is_some_and(|name| name.chars().count() > 255 || py_strip(name) != name) {
        return Err(Stop::Forward("a name Python judges"));
    }
    let (held, mut draft) = row(change.db(), id, &user.id).await?;
    if let Some(name) = name.filter(|name| !name.is_empty()) {
        name.clone_into(&mut draft.name);
    }
    insert(change, &user.id, draft, "copy", held.copied_from.as_deref()).await
}

pub(crate) struct FromBill {
    bill: String,
    name: Option<String>,
    description: Option<String>,
    standard: String,
    quantities: bool,
    rates: bool,
    markups: bool,
    renumber: bool,
}

impl Input for FromBill {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let keep = |name, default| fields.get(name, flag)?.or(default);
        Ok(Self {
            bill: fields.get("boq_id", id)?.required()?,
            name: fields.get("name", |value| string(value, 255))?.optional(),
            description: fields.get("description", |value| string(value, 5000))?.optional(),
            standard: fields.get("classification_standard", |value| string(value, 50))?.or(String::new())?,
            quantities: keep("keep_quantities", false)?,
            rates: keep("keep_rates", true)?,
            markups: keep("include_markups", false)?,
            renumber: keep("renumber", true)?,
        })
    }
}

#[derive(sqlx::FromRow)]
struct Line {
    id: String,
    parent_id: Option<String>,
    ordinal: String,
    description: String,
    unit: String,
    quantity: String,
    unit_rate: String,
    classification: Option<String>,
    sort_order: i32,
}

/// The stored number of a line, as `to_decimal` reads it.
fn stored_amount(text: &str) -> Result<Option<String>, Stop> {
    money_text(text).ok_or(Stop::Forward("a stored number Python reads another way"))
}

fn cut(text: &str, most: usize) -> Result<String, Stop> {
    string(&Value::from(text), most).ok_or(ODD)
}

/// `{str(k): str(v) for k, v in classification.items() if v not in (None, "")}`
fn classified(text: Option<&str>) -> Result<Map<String, Value>, Stop> {
    let value: Value = serde_json::from_str(text.unwrap_or("{}")).map_err(|_| ODD)?;
    let stored = match value {
        Value::Object(fields) => fields,
        Value::Null => Map::new(),
        _ => return Err(ODD),
    };
    let mut codes = Map::new();
    for (key, code) in stored {
        match code {
            Value::Null => {}
            Value::String(code) if code.is_empty() => {}
            Value::String(code) => {
                codes.insert(key, Value::String(cut(&code, usize::MAX)?));
            }
            _ => return Err(ODD),
        }
    }
    Ok(codes)
}

/// `sections_from_positions`
fn taken(mut lines: Vec<Line>, ask: &FromBill) -> Result<Vec<Section>, Stop> {
    lines.sort_by(|a, b| (a.sort_order, &a.ordinal).cmp(&(b.sort_order, &b.ordinal)));
    let zero = |text: &str| Ok::<_, Stop>(stored_amount(text)?.is_none_or(|sum| sum == "0"));
    let mut sections: Vec<Section> = Vec::new();
    let mut headers: std::collections::HashMap<&str, usize> = std::collections::HashMap::new();
    let mut ungrouped = None;
    for line in &lines {
        let unit = py_strip(&line.unit).to_lowercase();
        if (unit.is_empty() || unit == "section") && zero(&line.quantity)? && zero(&line.unit_rate)? {
            headers.insert(&line.id, sections.len());
            sections.push(Section {
                ordinal: cut(py_strip(&line.ordinal), 50)?,
                description: cut(py_strip(&line.description), 1000)?,
                classification: classified(line.classification.as_deref())?,
                positions: Vec::new(),
            });
            continue;
        }
        let item = Position {
            ordinal: cut(py_strip(&line.ordinal), 50)?,
            description: cut(py_strip(&line.description), 5000)?,
            unit: cut(py_strip(&line.unit), 20)?,
            quantity: if ask.quantities { stored_amount(&line.quantity)? } else { None },
            qty_factor: None,
            rate: if ask.rates { stored_amount(&line.unit_rate)? } else { None },
            classification: classified(line.classification.as_deref())?,
        };
        if item.description.is_empty() && item.unit.is_empty() {
            continue;
        }
        let header = line.parent_id.as_deref().and_then(|parent| headers.get(parent).copied());
        let target = header.or(ungrouped).unwrap_or_else(|| {
            ungrouped = Some(sections.len());
            sections.push(Section {
                ordinal: String::new(),
                description: "General".to_owned(),
                classification: Map::new(),
                positions: Vec::new(),
            });
            sections.len() - 1
        });
        sections.get_mut(target).ok_or(ODD)?.positions.push(item);
    }
    sections.retain(|section| !section.positions.is_empty());
    if ask.renumber {
        for (s, section) in sections.iter_mut().enumerate() {
            section.ordinal = format!("{:02}", s + 1);
            for (p, line) in section.positions.iter_mut().enumerate() {
                line.ordinal = format!("{}.{:04}", section.ordinal, (p + 1) * 10);
            }
        }
    }
    if sections.len() > 500 || sections.iter().any(|section| section.positions.len() > 5000) {
        return Err(ODD);
    }
    Ok(sections)
}

const LINES: &str = "SELECT id, parent_id, ordinal, description, unit, quantity, unit_rate, \
     classification::text AS classification, sort_order FROM oe_boq_position WHERE boq_id = $1 \
     ORDER BY sort_order, ordinal LIMIT 10001";

/// Active bill-wide markups as JSON records.
const MARKUPS: &str = "SELECT json_build_object('name', name, 'markup_type', markup_type, 'category', category, \
     'percentage', percentage, 'fixed_amount', fixed_amount, 'apply_to', apply_to)::text, \
     COALESCE(metadata::text, '{}') FROM oe_boq_markup WHERE boq_id = $1 AND is_active \
     AND COALESCE(scope_position_id, '') = '' AND COALESCE(overrides_id, '') = '' ORDER BY sort_order, created_at";

const PRICING: [&str; 4] = ["bands", "rounding_step", "minimum_amount", "base_deduction"];

pub(crate) async fn from_bill(ctx: Ctx, user: Principal, ask: FromBill, mut change: Change) -> Result<Written, Stop> {
    access::named_bill(&ctx, &user, &ask.bill).await?;
    let head: Option<(String, String)> = sqlx::query_as("SELECT name, description FROM oe_boq_boq WHERE id = $1")
        .bind(&ask.bill)
        .fetch_optional(change.db())
        .await?;
    let (bill_name, bill_description) = head.ok_or(Stop::Forward("the bill is gone"))?;
    let lines: Vec<Line> = sqlx::query_as(LINES).bind(&ask.bill).fetch_all(change.db()).await?;
    if lines.len() > 10_000 {
        return Err(Stop::Forward("a bill too long to hold"));
    }
    let sections = taken(lines, &ask)?;
    let mut rows = Vec::new();
    if ask.markups {
        let held: Vec<(String, String)> = sqlx::query_as(MARKUPS).bind(&ask.bill).fetch_all(change.db()).await?;
        for (record, metadata) in held {
            let metadata: Value = serde_json::from_str(&metadata).map_err(|_| ODD)?;
            if PRICING.iter().any(|key| metadata.get(*key).is_some_and(|v| !v.is_null() && v.as_str() != Some(""))) {
                return Err(Stop::Forward("pricing terms of a markup"));
            }
            let record: Value = serde_json::from_str(&record).map_err(|_| ODD)?;
            rows.push(markup(&record).ok_or(ODD)?);
        }
    }
    if rows.len() > 100 {
        return Err(ODD);
    }
    let name = ask.name.filter(|name| !name.is_empty()).map_or_else(|| cut(&bill_name, 255), Ok)?;
    let description = ask.description.map_or_else(|| cut(&bill_description, 5000), Ok)?;
    let draft = Draft {
        name,
        description,
        icon: "FileText".to_owned(),
        classification_standard: ask.standard,
        sections,
        markups: rows,
    };
    insert(change, &user.id, draft, "boq", None).await
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn amounts_as_text() {
        for (sent, shown) in [("007,50", Some("7.5")), ("-0.00", Some("0")), (" ", None), ("-12", Some("-12"))] {
            assert_eq!(money_text(sent).unwrap().as_deref(), shown, "{sent}");
        }
        assert!(money_text("1e3").is_none());
    }

    #[test]
    fn a_number_used_twice_is_named_at_both_places() {
        let list = json!([{"description": "A", "positions": [
            {"ordinal": "1", "description": "x", "unit": "m"},
            {"ordinal": "1", "description": "y", "unit": "m"},
        ]}]);
        let issues = validate("T", "", &sections(&list).unwrap(), &[]);
        assert_eq!(issues.len(), 2);
    }
}
