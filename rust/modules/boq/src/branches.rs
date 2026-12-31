//! Two bills compared line by line, matched by the lineage a branch copy keeps.

use std::cmp::Ordering;
use std::collections::{BTreeMap, HashMap, HashSet};

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, num::Num, stored::failed, text};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::access;

const OTHER: Stop = Stop::Forward("a stored line that Python reads its own way");

#[derive(FromRow)]
struct Stored {
    id: String,
    parent_id: Option<String>,
    ordinal: Option<String>,
    description: Option<String>,
    unit: Option<String>,
    quantity: Option<String>,
    unit_rate: Option<String>,
    total: Option<String>,
    classification: Option<String>,
    metadata: Option<String>,
}

struct Line {
    key: String,
    parent_key: Option<String>,
    ordinal: String,
    description: String,
    unit: String,
    quantity: Num,
    unit_rate: Num,
    total: Num,
    classification: BTreeMap<String, String>,
}

impl Line {
    fn section(&self) -> bool {
        let unit = text::py_strip(&self.unit).to_lowercase();
        (unit.is_empty() || unit == "section") && self.quantity.is_zero() && self.unit_rate.is_zero()
    }
}

/// The lines of a bill in their order, and where each key is.
struct Lines {
    list: Vec<Line>,
    at: HashMap<String, usize>,
}

impl Lines {
    fn get(&self, key: &str) -> Option<&Line> {
        self.at.get(key).map(|index| &self.list[*index])
    }
}

fn number(text: Option<&str>) -> Result<Num, Stop> {
    match text {
        None | Some("") => Ok(Num::ZERO),
        Some(text) => Num::read(text)?.filter(|number| !number.is_zero() || !text.starts_with('-')).ok_or(OTHER),
    }
}

fn parsed(text: Option<&str>) -> Result<Value, Stop> {
    text.map_or(Ok(Value::Null), serde_json::from_str).map_err(|_| OTHER)
}

/// An object of texts. Numbers and flags compare and print as Python does it, so Python does it.
fn codes(value: Value) -> Result<BTreeMap<String, String>, Stop> {
    let Value::Object(map) = value else { return Ok(BTreeMap::new()) };
    map.into_iter()
        .map(|(name, code)| match code {
            Value::String(code) => Ok((name, code)),
            _ => Err(OTHER),
        })
        .collect()
}

async fn lines(ctx: &Ctx, bill: &str) -> Result<Lines, Stop> {
    let rows: Vec<Stored> = sqlx::query_as(
        "SELECT id, parent_id, ordinal, description, unit, quantity, unit_rate, total, \
         classification::text AS classification, metadata::text AS metadata FROM oe_boq_position \
         WHERE boq_id = $1 ORDER BY sort_order, ordinal",
    )
    .bind(bill)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut seen = HashSet::new();
    let mut keys = Vec::with_capacity(rows.len());
    let mut of_id = HashMap::new();
    for row in &rows {
        let metadata = parsed(row.metadata.as_deref())?;
        let lineage = metadata.get("branch_lineage").and_then(Value::as_str).map(text::py_strip);
        let mut key = lineage.filter(|key| !key.is_empty()).unwrap_or(&row.id).to_owned();
        if seen.contains(&key) {
            key = format!("id:{}", row.id);
        }
        seen.insert(key.clone());
        of_id.insert(row.id.clone(), key.clone());
        keys.push(key);
    }
    let mut out = Lines { list: Vec::with_capacity(rows.len()), at: HashMap::new() };
    for (row, key) in rows.into_iter().zip(keys) {
        let line = Line {
            key: key.clone(),
            parent_key: row.parent_id.as_ref().and_then(|parent| of_id.get(parent)).cloned(),
            ordinal: row.ordinal.unwrap_or_default(),
            description: row.description.unwrap_or_default(),
            unit: row.unit.unwrap_or_default(),
            quantity: number(row.quantity.as_deref())?,
            unit_rate: number(row.unit_rate.as_deref())?,
            total: number(row.total.as_deref())?,
            classification: codes(parsed(row.classification.as_deref())?)?,
        };
        // Python's dict keeps the place of a key and takes the later value.
        match out.at.get(&key) {
            Some(index) => out.list[*index] = line,
            None => {
                out.at.insert(key, out.list.len());
                out.list.push(line);
            }
        }
    }
    Ok(out)
}

/// The top section a line is under, and how it is called.
fn section_of(lines: &Lines, line: &Line) -> (String, String) {
    let mut seen = HashSet::from([line.key.as_str()]);
    let mut current = line.parent_key.as_deref();
    let mut top = None;
    while let Some(parent) = current.filter(|key| !seen.contains(key)).and_then(|key| lines.get(key)) {
        seen.insert(parent.key.as_str());
        if parent.section() {
            top = Some(parent);
        }
        current = parent.parent_key.as_deref();
    }
    top.map_or_else(Default::default, |top| {
        let label = format!("{} {}", top.ordinal, top.description);
        (top.key.clone(), text::py_strip(&label).to_owned())
    })
}

fn group_of(line: &Line, standard: &str) -> String {
    let filled = |code: &&String| !text::py_strip(code).is_empty();
    let named = line.classification.get(standard).filter(filled).map(|code| (standard, code));
    let first = || line.classification.iter().find(|(_, code)| filled(code)).map(|(name, code)| (name.as_str(), code));
    named
        .filter(|_| !standard.is_empty())
        .or_else(first)
        .map_or_else(String::new, |(name, code)| format!("{name}:{}", text::py_strip(code)))
}

struct Sum {
    key: String,
    label: String,
    total_a: Num,
    total_b: Num,
}

fn add(sums: &mut Vec<Sum>, key: &str, label: &str, a: Num, b: Num) -> Result<(), Stop> {
    let index = sums.iter().position(|sum| sum.key == key).unwrap_or_else(|| {
        sums.push(Sum { key: key.to_owned(), label: label.to_owned(), total_a: Num::ZERO, total_b: Num::ZERO });
        sums.len() - 1
    });
    sums[index].total_a = sums[index].total_a.plus(a)?;
    sums[index].total_b = sums[index].total_b.plus(b)?;
    Ok(())
}

#[derive(Serialize)]
struct Bucket {
    key: String,
    label: String,
    total_a: Num,
    total_b: Num,
    delta: Num,
}

fn finish(sums: Vec<Sum>) -> Result<Vec<Bucket>, Stop> {
    sums.into_iter()
        .map(|sum| {
            let delta = sum.total_b.minus(sum.total_a)?;
            Ok(Bucket { key: sum.key, label: sum.label, total_a: sum.total_a, total_b: sum.total_b, delta })
        })
        .collect()
}

#[derive(Serialize)]
struct Row {
    key: String,
    change_type: &'static str,
    changed_fields: Vec<&'static str>,
    ordinal: String,
    description: String,
    unit: String,
    a_description: Option<String>,
    b_description: Option<String>,
    a_quantity: Option<Num>,
    b_quantity: Option<Num>,
    a_unit_rate: Option<Num>,
    b_unit_rate: Option<Num>,
    a_total: Num,
    b_total: Num,
    delta: Num,
    section_key: String,
    section: String,
    cost_group: String,
}

#[derive(Serialize)]
struct Summary {
    added: u32,
    removed: u32,
    changed: u32,
    unchanged: u32,
    total_a: Num,
    total_b: Num,
    delta: Num,
    delta_percent: f64,
}

#[derive(Serialize)]
struct Comparison<'a> {
    a_boq_id: &'a str,
    b_boq_id: &'a str,
    a_name: String,
    b_name: String,
    currency: String,
    summary: Summary,
    rows: Vec<Row>,
    by_section: Vec<Bucket>,
    by_cost_group: Vec<Bucket>,
}

fn changed(a: &Line, b: &Line) -> Result<Vec<&'static str>, Stop> {
    let differs = [
        ("ordinal", a.ordinal != b.ordinal),
        ("description", a.description != b.description),
        ("unit", a.unit != b.unit),
        ("quantity", a.quantity.compare(b.quantity)? != Ordering::Equal),
        ("unit_rate", a.unit_rate.compare(b.unit_rate)? != Ordering::Equal),
        ("classification", a.classification != b.classification),
    ];
    Ok(differs.into_iter().filter_map(|(name, differs)| differs.then_some(name)).collect())
}

pub(crate) async fn compare(ctx: Ctx, user: Principal) -> Outcome {
    let first = access::bill(&ctx, &user).await?;
    let second = ctx.id("other_id")?;
    access::named_bill(&ctx, &user, second).await?;
    let header = "SELECT b.name, p.currency, p.classification_standard FROM oe_boq_boq b \
                  JOIN oe_projects_project p ON p.id = b.project_id WHERE b.id = $1";
    let (a_name, currency, standard): (String, Option<String>, Option<String>) =
        sqlx::query_as(header).bind(first).fetch_one(&ctx.pool).await.map_err(failed)?;
    let b_name: String = sqlx::query_scalar("SELECT name FROM oe_boq_boq WHERE id = $1")
        .bind(second)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let (a_lines, b_lines) = (lines(&ctx, first).await?, lines(&ctx, second).await?);
    let standard = standard.unwrap_or_default();

    let (mut added, mut removed, mut altered, mut unchanged) = (0, 0, 0, 0);
    let (mut total_a, mut total_b) = (Num::ZERO, Num::ZERO);
    let (mut sections, mut groups) = (Vec::new(), Vec::new());
    let mut rows = Vec::new();
    let only_b = b_lines.list.iter().filter(|line| a_lines.get(&line.key).is_none());
    for listed in a_lines.list.iter().chain(only_b) {
        let (a, b) = (a_lines.get(&listed.key), b_lines.get(&listed.key));
        let line = b.unwrap_or(listed);
        if line.section() && a.is_none_or(Line::section) && b.is_none_or(Line::section) {
            continue;
        }
        let a_total = a.map_or(Num::ZERO, |a| a.total);
        let b_total = b.map_or(Num::ZERO, |b| b.total);
        total_a = total_a.plus(a_total)?;
        total_b = total_b.plus(b_total)?;
        let (change_type, changed_fields) = match (a, b) {
            (Some(a), Some(b)) => {
                let fields = changed(a, b)?;
                if fields.is_empty() {
                    unchanged += 1;
                    ("unchanged", fields)
                } else {
                    altered += 1;
                    ("changed", fields)
                }
            }
            (None, _) => {
                added += 1;
                ("added", Vec::new())
            }
            (_, None) => {
                removed += 1;
                ("removed", Vec::new())
            }
        };
        let (section_key, section) = section_of(if b.is_some() { &b_lines } else { &a_lines }, line);
        let cost_group = group_of(line, &standard);
        add(&mut sections, &section_key, &section, a_total, b_total)?;
        add(&mut groups, &cost_group, &cost_group, a_total, b_total)?;
        rows.push(Row {
            key: listed.key.clone(),
            change_type,
            changed_fields,
            ordinal: line.ordinal.clone(),
            description: line.description.clone(),
            unit: line.unit.clone(),
            a_description: a.map(|a| a.description.clone()),
            b_description: b.map(|b| b.description.clone()),
            a_quantity: a.map(|a| a.quantity),
            b_quantity: b.map(|b| b.quantity),
            a_unit_rate: a.map(|a| a.unit_rate),
            b_unit_rate: b.map(|b| b.unit_rate),
            a_total,
            b_total,
            delta: b_total.minus(a_total)?,
            section_key,
            section,
            cost_group,
        });
    }
    let delta = total_b.minus(total_a)?;
    if total_a.is_negative() {
        return Err(Stop::Forward("a negative total, where Python may write a negative zero"));
    }
    let percent = if total_a.is_zero() { 0.0 } else { delta.over(total_a)?.times(Num::HUNDRED)?.float()? };
    Reply::json(&Comparison {
        a_boq_id: first,
        b_boq_id: second,
        a_name,
        b_name,
        currency: currency.unwrap_or_default(),
        summary: Summary {
            added,
            removed,
            changed: altered,
            unchanged,
            total_a,
            total_b,
            delta,
            delta_percent: format!("{percent:.2}").parse().unwrap_or(percent),
        },
        rows,
        by_section: finish(sections)?,
        by_cost_group: finish(groups)?,
    })
}
