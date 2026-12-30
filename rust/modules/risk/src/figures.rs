//! The figures of a register: its summary, the matrix of chances and impacts, and the last simulation.

use std::collections::HashSet;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    json::{one_decimal, truthy},
    num::{Num, Plain, float_of, sure},
    stored::{Id, Record, alike, failed},
    text::{is_id, py_strip},
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;

use crate::number::rank;

include!(concat!(env!("OUT_DIR"), "/minor_units.rs"));

const RISKS: &str = "\
    SELECT r.id, r.title, r.category, r.status, r.probability, r.impact_cost, r.impact_severity, r.risk_tier, \
           r.mitigation_strategy, r.currency \
      FROM oe_risk_register r WHERE r.project_id = $1 ORDER BY r.created_at, r.id";
/// The budget lines that hold contingency, and with them the drawdowns people confirmed.
const LINES: &str = "\
    SELECT b.metadata::text FROM oe_finance_budget b \
     WHERE b.project_id = $1 AND lower(coalesce(b.category, '')) = 'contingency' \
     ORDER BY b.created_at, b.wbs_id, b.id";
const CURRENCY: &str = "SELECT currency FROM oe_projects_project WHERE id = $1";
const LAST: &str = "\
    SELECT r.last_simulation::text FROM oe_risk_register r \
     WHERE r.project_id = $1 AND json_typeof(r.last_simulation::json) = 'object' \
       AND r.last_simulation->>'iterations' NOT IN ('0', '0.0', '', 'false') \
     ORDER BY r.created_at, r.id LIMIT 1";

#[derive(FromRow)]
struct Row {
    id: Id,
    title: String,
    category: String,
    status: String,
    probability: String,
    impact_cost: String,
    impact_severity: String,
    risk_tier: Option<String>,
    mitigation_strategy: String,
    currency: String,
}

/// Python reads more spellings as a number than are read here.
fn usual(text: &str) -> Result<&str, Stop> {
    let lower = text.to_lowercase();
    if lower.contains("nan") || lower.contains("inf") || lower.contains('e') && lower.contains(|c: char| c.is_numeric())
    {
        return Err(Stop::Forward("a number in another spelling"));
    }
    Ok(text)
}

fn decimal(text: &str) -> Result<Option<Num>, Stop> {
    Num::read(usual(text)?)
}

/// `round(value, 2)` in Python.
fn cents(value: f64) -> Result<f64, Stop> {
    let eighths = value.abs() * 8.0;
    // Only an odd eighth can lie exactly between two hundredths, and Python then takes the even one.
    let rounded = if eighths < 1e15 && eighths.fract() == 0.0 && eighths % 2.0 == 1.0 {
        let hundredths = match eighths % 8.0 {
            1.0 => "12",
            3.0 => "38",
            5.0 => "62",
            _ => "88",
        };
        format!("{}{}.{hundredths}", if value < 0.0 { "-" } else { "" }, value.abs().trunc())
    } else {
        format!("{value:.2}")
    };
    sure(rounded.parse().map_err(|_| Stop::Forward("a score that is no number"))?)
}

/// `sum()` in Python, which carries the rounding error of every step along.
fn sum(values: &[f64]) -> f64 {
    let (mut total, mut lost) = (0.0_f64, 0.0_f64);
    for value in values {
        let next = total + value;
        lost += if total.abs() >= value.abs() { (total - next) + value } else { (value - next) + total };
        total = next;
    }
    total + lost
}

fn count(found: &mut Map<String, Value>, name: &str) {
    let before = found.get(name).and_then(Value::as_u64).unwrap_or(0);
    found.insert(name.to_owned(), (before + 1).into());
}

/// How much of the impact the register still has to carry.
fn weight(row: &Row, drawn: bool) -> Result<Num, Stop> {
    let status = py_strip(&row.status).to_lowercase();
    if drawn || status == "closed" {
        return Ok(Num::ZERO);
    }
    if status == "occurred" {
        return Ok(Num::ONE);
    }
    let chance = decimal(&row.probability)?.unwrap_or(Num::ZERO);
    if chance.is_negative() {
        Ok(Num::ZERO)
    } else if chance.compare(Num::ONE)?.is_gt() {
        Ok(Num::ONE)
    } else {
        Ok(chance)
    }
}

/// The risks whose money was drawn already, from the metadata of one contingency line.
fn drawn_on(metadata: &str, found: &mut HashSet<String>) -> Result<(), Stop> {
    let odd = || Stop::Forward("a drawdown of another shape");
    let fields = match serde_json::from_str(metadata) {
        Ok(Value::Object(fields)) => fields,
        Ok(Value::Null) => return Ok(()),
        _ => return Err(odd()),
    };
    for (key, raw) in &fields {
        let Some(source) = key.strip_prefix("contingency_drawdown:") else { continue };
        let of_source = source.strip_prefix("risk:").unwrap_or("");
        let (risk, amount) = match raw {
            Value::Object(record) => match record.get("risk_id") {
                Some(Value::String(risk)) if !risk.is_empty() => (risk.as_str(), record.get("amount")),
                None | Some(Value::Null | Value::String(_)) => (of_source, record.get("amount")),
                Some(_) => return Err(odd()),
            },
            other => (of_source, Some(other)),
        };
        let amount = match amount {
            Some(Value::String(text)) => decimal(text)?,
            Some(Value::Number(number)) => decimal(&number.to_string())?,
            None | Some(Value::Null | Value::Bool(_)) => None,
            Some(_) => return Err(odd()),
        };
        if amount.is_some_and(Num::is_positive) && !risk.is_empty() {
            found.insert(risk.to_owned());
        }
    }
    Ok(())
}

#[derive(Serialize)]
struct Top<'a> {
    title: &'a str,
    score: f64,
}

#[derive(Serialize)]
struct Summary<'a> {
    total: usize,
    total_risks: usize,
    by_status: Map<String, Value>,
    by_tier: Map<String, Value>,
    by_category: Map<String, Value>,
    high_critical_count: usize,
    avg_risk_score: f64,
    total_exposure: Plain,
    with_mitigation: usize,
    without_mitigation: usize,
    mitigated_count: usize,
    top_risks: Vec<Top<'a>>,
    currency: &'a str,
    exposure_by_currency: Map<String, Value>,
}

pub async fn summary(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let rows: Vec<Row> = sqlx::query_as(RISKS).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut drawn = HashSet::new();
    if !rows.is_empty() {
        let lines: Vec<String> = sqlx::query_scalar(LINES).bind(project).fetch_all(&ctx.pool).await?;
        for line in &lines {
            drawn_on(line, &mut drawn)?;
        }
    }
    let currency: Option<String> =
        sqlx::query_scalar(CURRENCY).bind(project).fetch_optional(&ctx.pool).await?.flatten();
    Reply::json(&summed(&rows, &drawn, currency.as_deref().unwrap_or(""))?)
}

fn summed<'a>(rows: &'a [Row], drawn: &HashSet<String>, currency: &'a str) -> Result<Summary<'a>, Stop> {
    let (mut by_status, mut by_tier, mut by_category) = (Map::new(), Map::new(), Map::new());
    let mut exposures: Vec<(&str, Num)> = Vec::new();
    let mut scores = Vec::new();
    let mut top = Vec::new();
    let limit = Num::new(10u128.pow(18), 0);
    for row in rows {
        count(&mut by_status, &row.status);
        count(&mut by_category, &row.category);
        let named = [row.risk_tier.as_deref().unwrap_or(""), &row.impact_severity, "medium"];
        count(&mut by_tier, named.into_iter().find(|name| !name.is_empty()).unwrap_or("medium"));

        let weight = weight(row, drawn.contains(&row.id.0))?;
        if let Some(impact) = decimal(&row.impact_cost)? {
            let exposure = impact.times(weight)?;
            if weight.is_positive() && exposure.abs().compare(limit)?.is_lt() {
                match exposures.iter_mut().find(|(known, _)| *known == row.currency) {
                    Some((_, total)) => *total = total.plus(exposure)?,
                    None => exposures.push((&row.currency, Num::ZERO.plus(exposure)?)),
                }
            }
        }

        if let Some(chance) = float_of(usual(&row.probability)?)? {
            let severity = if row.impact_severity.is_empty() { "medium" } else { &row.impact_severity };
            let score = cents(chance * rank(severity))?;
            scores.push(score);
            if py_strip(&row.status).to_lowercase() != "closed" {
                top.push(Top { title: &row.title, score });
            }
        }
    }
    top.sort_by(|a, b| b.score.total_cmp(&a.score));
    top.truncate(5);

    for (code, total) in &mut exposures {
        let code = if code.is_empty() { currency } else { code };
        *total = total.round(listed(&py_strip(code).to_uppercase()))?;
    }
    // One currency has a total. Amounts in several are never summed under one name.
    let named: Vec<Num> = exposures.iter().filter(|(code, _)| !code.is_empty()).map(|(_, total)| *total).collect();
    let total = match (named.as_slice(), exposures.as_slice()) {
        ([only], _) => *only,
        ([], [(_, unnamed)]) => Num::ZERO.plus(*unnamed)?,
        _ => Num::ZERO,
    };
    let by_currency = |(code, total): (&str, Num)| -> Result<(String, Value), Stop> {
        Ok((code.to_owned(), sure(total.float()?)?.into()))
    };
    let mitigated = |row: &&Row| ["mitigating", "mitigated", "monitoring", "closed"].contains(&row.status.as_str());
    let with_mitigation = rows.iter().filter(|row| !py_strip(&row.mitigation_strategy).is_empty()).count();
    Ok(Summary {
        total: rows.len(),
        total_risks: rows.len(),
        by_status,
        by_tier,
        by_category,
        high_critical_count: rows.iter().filter(|row| rank(&row.impact_severity) >= 4.0).count(),
        avg_risk_score: if scores.is_empty() { 0.0 } else { sure(one_decimal(sum(&scores) / scores.len() as f64))? },
        total_exposure: Plain(total),
        with_mitigation,
        without_mitigation: rows.len() - with_mitigation,
        mitigated_count: rows.iter().filter(mitigated).count(),
        top_risks: top,
        currency,
        exposure_by_currency: exposures.into_iter().map(by_currency).collect::<Result<_, Stop>>()?,
    })
}

const CHANCES: [(&str, f64); 5] = [("0.1", 0.1), ("0.3", 0.3), ("0.5", 0.5), ("0.7", 0.7), ("0.9", 0.9)];
const IMPACTS: [&str; 5] = ["very_low", "low", "medium", "high", "critical"];

#[derive(Serialize)]
struct Cell<'a> {
    probability_level: &'static str,
    impact_level: &'static str,
    count: usize,
    risk_ids: Vec<&'a Id>,
}

#[derive(Serialize)]
struct Matrix<'a> {
    cells: Vec<Cell<'a>>,
}

pub async fn matrix(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Row> = sqlx::query_as(RISKS).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Matrix { cells: cells(&rows)? })
}

/// Python looks for the nearest chance with the first one of two winning, and for an impact it
/// does not know it takes the middle.
fn cells(rows: &[Row]) -> Result<Vec<Cell<'_>>, Stop> {
    let mut cells: Vec<Cell> = Vec::with_capacity(25);
    for (probability_level, _) in CHANCES {
        for impact_level in IMPACTS {
            cells.push(Cell { probability_level, impact_level, count: 0, risk_ids: Vec::new() });
        }
    }
    for row in rows.iter().filter(|row| row.status != "closed") {
        let chance = float_of(usual(&row.probability)?)?.map_or(2, |chance| {
            let mut nearest = 0;
            for (at, (_, level)) in CHANCES.iter().enumerate() {
                if (level - chance).abs() < (CHANCES[nearest].1 - chance).abs() {
                    nearest = at;
                }
            }
            nearest
        });
        let impact = match row.impact_severity.as_str() {
            "very_low" | "negligible" => 0,
            "low" | "minor" => 1,
            "high" | "major" => 3,
            "critical" | "catastrophic" => 4,
            _ => 2,
        };
        let cell = &mut cells[chance * IMPACTS.len() + impact];
        cell.count += 1;
        cell.risk_ids.push(&row.id);
    }
    Ok(cells)
}

#[derive(Serialize)]
struct Simulation {
    iterations: i64,
    risk_count: i64,
    mode: String,
    p50_cost: Option<Num>,
    p80_cost: Option<Num>,
    p90_cost: Option<Num>,
    p95_cost: Option<Num>,
    target_cost: Option<Num>,
    p50_schedule_days: Option<i64>,
    p80_schedule_days: Option<i64>,
    p90_schedule_days: Option<i64>,
    p95_schedule_days: Option<i64>,
    target_schedule_days: Option<i64>,
    confidence: i64,
    range_low_pct: f64,
    range_high_pct: f64,
    point_estimate_risks: i64,
    histogram_bins: Vec<Bin>,
    tornado: Vec<Bar>,
    currency: String,
    mixed_currency: bool,
}

#[derive(Serialize)]
struct Bin {
    lower: Num,
    upper: Num,
    count: i64,
}

#[derive(Serialize)]
struct Bar {
    risk_id: String,
    code: String,
    contribution: Num,
}

const ODD: Stop = Stop::Forward("a simulation of another shape");

/// The fields of a stored simulation. Whatever is not of the plain type is Python's to read or refuse.
struct Fields<'a>(&'a Record);

impl Fields<'_> {
    fn whole(&self, name: &str) -> Result<i64, Stop> {
        self.0.get(name).and_then(Value::as_i64).ok_or(ODD)
    }

    fn whole_or(&self, name: &str, missing: i64) -> Result<i64, Stop> {
        if self.0.contains_key(name) { self.whole(name) } else { Ok(missing) }
    }

    fn maybe_whole(&self, name: &str) -> Result<Option<i64>, Stop> {
        if self.0.get(name).is_none_or(Value::is_null) { Ok(None) } else { self.whole(name).map(Some) }
    }

    fn amount(&self, name: &str) -> Result<Num, Stop> {
        match self.0.get(name) {
            Some(Value::Number(number)) => Num::read(&number.to_string())?.ok_or(ODD),
            _ => Err(ODD),
        }
    }

    fn maybe_amount(&self, name: &str) -> Result<Option<Num>, Stop> {
        if self.0.get(name).is_none_or(Value::is_null) { Ok(None) } else { self.amount(name).map(Some) }
    }

    fn share(&self, name: &str) -> Result<f64, Stop> {
        match self.0.get(name) {
            None => Ok(0.0),
            Some(Value::Number(number)) => sure(number.as_f64().ok_or(ODD)?),
            _ => Err(ODD),
        }
    }

    fn text(&self, name: &str) -> Result<String, Stop> {
        self.0.get(name).and_then(Value::as_str).map(str::to_owned).ok_or(ODD)
    }

    fn list<T>(&self, name: &str, one: fn(&Fields) -> Result<T, Stop>) -> Result<Vec<T>, Stop> {
        match self.0.get(name) {
            None => Ok(Vec::new()),
            Some(Value::Array(items)) => items.iter().map(|item| one(&Fields(item.as_object().ok_or(ODD)?))).collect(),
            _ => Err(ODD),
        }
    }
}

fn bin(fields: &Fields) -> Result<Bin, Stop> {
    Ok(Bin { lower: fields.amount("lower")?, upper: fields.amount("upper")?, count: fields.whole("count")? })
}

fn bar(fields: &Fields) -> Result<Bar, Stop> {
    let risk_id = fields.text("risk_id")?;
    if !is_id(&risk_id) {
        return Err(ODD);
    }
    Ok(Bar { risk_id, code: fields.text("code")?, contribution: fields.amount("contribution")? })
}

fn simulation(text: &str) -> Result<Simulation, Stop> {
    let stored: Value = serde_json::from_str(text).map_err(|_| ODD)?;
    let record = stored.as_object().filter(|_| alike(&stored)).ok_or(ODD)?;
    if !record.get("iterations").is_some_and(truthy) {
        return Err(ODD);
    }
    let fields = Fields(record);
    let mode = fields.text("mode")?;
    if !["cost", "schedule", "both"].contains(&mode.as_str()) {
        return Err(ODD);
    }
    Ok(Simulation {
        iterations: fields.whole("iterations")?,
        risk_count: fields.whole("risk_count")?,
        mode,
        p50_cost: fields.maybe_amount("p50_cost")?,
        p80_cost: fields.maybe_amount("p80_cost")?,
        p90_cost: fields.maybe_amount("p90_cost")?,
        p95_cost: fields.maybe_amount("p95_cost")?,
        target_cost: fields.maybe_amount("target_cost")?,
        p50_schedule_days: fields.maybe_whole("p50_schedule_days")?,
        p80_schedule_days: fields.maybe_whole("p80_schedule_days")?,
        p90_schedule_days: fields.maybe_whole("p90_schedule_days")?,
        p95_schedule_days: fields.maybe_whole("p95_schedule_days")?,
        target_schedule_days: fields.maybe_whole("target_schedule_days")?,
        confidence: fields.whole_or("confidence", 80)?,
        range_low_pct: fields.share("range_low_pct")?,
        range_high_pct: fields.share("range_high_pct")?,
        point_estimate_risks: fields.whole_or("point_estimate_risks", 0)?,
        histogram_bins: fields.list("histogram_bins", bin)?,
        tornado: fields.list("tornado", bar)?,
        currency: if record.contains_key("currency") { fields.text("currency")? } else { String::new() },
        mixed_currency: match record.get("mixed_currency") {
            None => false,
            Some(value) => value.as_bool().ok_or(ODD)?,
        },
    })
}

pub async fn last_simulation(ctx: Ctx, _: Principal) -> Outcome {
    let stored: Option<String> = sqlx::query_scalar(LAST).bind(ctx.project()?).fetch_optional(&ctx.pool).await?;
    Reply::json(&stored.as_deref().map(simulation).transpose()?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn drawdowns() {
        let mut found = HashSet::new();
        let metadata = r#"{"contingency_drawdown:risk:a": {"amount": "5.00"}, "contingency_drawdown:risk:b": 0,
            "contingency_drawdown:x": {"amount": 1.5, "risk_id": "c"}, "contingency_drawdown:risk:d": "7",
            "contingency_drawdown:risk:e": {"amount": "-1"}, "other": {"amount": 1, "risk_id": "f"}}"#;
        drawn_on(metadata, &mut found).unwrap();
        let mut found: Vec<String> = found.into_iter().collect();
        found.sort();
        assert_eq!(found, ["a", "c", "d"]);
    }

    #[test]
    fn simulations_of_another_shape_are_left_to_python() {
        let good = r#"{"iterations": 10, "risk_count": 1, "mode": "cost", "p50_cost": 12.5, "range_low_pct": 5}"#;
        let read = serde_json::to_string(&simulation(good).unwrap()).unwrap();
        assert!(read.contains(r#""p50_cost":"12.5","p80_cost":null"#) && read.contains(r#""range_low_pct":5.0"#));
        for bad in [
            r#"{"iterations": 0, "risk_count": 1, "mode": "cost"}"#,
            r#"{"iterations": 5, "risk_count": 1, "mode": "x"}"#,
            r#"{"iterations": 5, "mode": "cost"}"#,
            r#"{"iterations": 5.0, "risk_count": 1, "mode": "cost"}"#,
            r#"{"iterations": 5, "risk_count": 1, "mode": "cost", "tornado": [{"risk_id": "x"}]}"#,
        ] {
            assert!(simulation(bad).is_err(), "{bad}");
        }
    }
}
