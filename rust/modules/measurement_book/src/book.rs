//! The positions of a project with what was measured on them, the running bill, and the checks of the book.

use std::{
    cmp::Ordering,
    collections::{HashMap, HashSet},
};

use oe_core::{
    Ctx, Db, Outcome, Principal, Reply, Stop,
    num::Num,
    stored::{Id, failed},
};
use serde::Serialize;
use sqlx::FromRow;

const POSITIONS: &str = "\
    SELECT p.id, p.boq_id, b.name AS boq_name, p.parent_id, p.ordinal, p.description, p.unit, \
           p.quantity::text AS quantity, p.unit_rate::text AS unit_rate \
      FROM oe_boq_position p JOIN oe_boq_boq b ON p.boq_id = b.id \
     WHERE b.project_id = $1 AND p.unit <> '' ORDER BY b.created_at, p.sort_order";
/// The headers that positions hang under have no unit.
const SECTIONS: &str = "\
    SELECT p.id, p.parent_id, p.ordinal, p.description \
      FROM oe_boq_position p JOIN oe_boq_boq b ON p.boq_id = b.id WHERE b.project_id = $1 AND p.unit = ''";
const ENTRIES: &str = "\
    SELECT t.id, t.boq_position_id, to_char(t.entry_date, 'YYYY-MM-DD') AS entry_date, t.quantity::text AS quantity, \
           t.check_status, t.check_quantity::text AS check_quantity \
      FROM oe_measurement_book_entry t WHERE t.project_id = $1 ORDER BY t.entry_date, t.created_at";
const CURRENCY: &str = "SELECT currency FROM oe_projects_project WHERE id = $1";

#[derive(FromRow)]
struct Position {
    id: Id,
    boq_id: Id,
    boq_name: String,
    parent_id: Option<Id>,
    ordinal: String,
    description: String,
    unit: String,
    quantity: String,
    unit_rate: String,
}

#[derive(FromRow)]
struct Section {
    id: Id,
    parent_id: Option<Id>,
    ordinal: String,
    description: String,
}

#[derive(FromRow)]
struct Entry {
    id: Id,
    boq_position_id: Id,
    entry_date: String,
    quantity: String,
    check_status: String,
    check_quantity: Option<String>,
}

#[derive(Clone, Serialize)]
struct Header {
    id: String,
    ordinal: String,
    description: String,
}

#[derive(Serialize)]
struct Line {
    boq_position_id: Id,
    boq_id: Id,
    boq_name: String,
    sections: Vec<Header>,
    ordinal: String,
    description: String,
    unit: String,
    boq_quantity: Num,
    unit_rate: Num,
    measured_quantity: Num,
    checked_quantity: Num,
    entry_count: usize,
    unchecked_count: usize,
    percent_measured: Num,
    value_to_date: Num,
}

/// A number of the bill, where an unreadable one counts as nothing.
fn of_bill(text: &str) -> Result<Num, Stop> {
    let lower = text.to_lowercase();
    if lower.contains("nan") || lower.contains("inf") {
        return Err(Stop::Forward("a quantity or rate that is not finite"));
    }
    Ok(Num::read(text)?.unwrap_or(Num::ZERO))
}

fn stored(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a measured quantity that is not finite"))
}

/// The sections above a position, outermost first. A broken or circular chain stops where it breaks.
fn path(parent: Option<&Id>, sections: &HashMap<&str, &Section>) -> Vec<Header> {
    let (mut path, mut seen, mut next) = (Vec::new(), HashSet::new(), parent);
    while let Some(section) = next.and_then(|id| sections.get(id.0.as_str())) {
        if !seen.insert(section.id.0.as_str()) {
            break;
        }
        path.push(Header {
            id: section.id.0.clone(),
            ordinal: section.ordinal.clone(),
            description: section.description.clone(),
        });
        next = section.parent_id.as_ref();
    }
    path.reverse();
    path
}

fn lines(positions: Vec<Position>, sections: &[Section], entries: &[Entry]) -> Result<Vec<Line>, Stop> {
    let sections: HashMap<&str, &Section> = sections.iter().map(|section| (section.id.0.as_str(), section)).collect();
    let mut of_position: HashMap<&str, Vec<&Entry>> = HashMap::new();
    for entry in entries {
        of_position.entry(&entry.boq_position_id.0).or_default().push(entry);
    }
    let mut lines = Vec::with_capacity(positions.len());
    for position in positions {
        let rows = of_position.get(position.id.0.as_str()).map_or(&[][..], Vec::as_slice);
        let (quantity, rate) = (of_bill(&position.quantity)?, of_bill(&position.unit_rate)?);
        let (mut measured, mut checked, mut unchecked) = (Num::ZERO, Num::ZERO, 0);
        for row in rows {
            measured = measured.plus(stored(&row.quantity)?)?;
            if row.check_status == "checked" {
                checked = checked.plus(stored(row.check_quantity.as_ref().unwrap_or(&row.quantity))?)?;
            } else {
                unchecked += 1;
            }
        }
        let percent = if quantity.is_positive() {
            measured.over(quantity)?.times(Num::HUNDRED)?.round_even(2)?
        } else {
            Num::ZERO
        };
        lines.push(Line {
            sections: path(position.parent_id.as_ref(), &sections),
            boq_position_id: position.id,
            boq_id: position.boq_id,
            boq_name: position.boq_name,
            ordinal: position.ordinal,
            description: position.description,
            unit: position.unit,
            boq_quantity: quantity,
            unit_rate: rate,
            measured_quantity: measured,
            checked_quantity: checked,
            entry_count: rows.len(),
            unchecked_count: unchecked,
            percent_measured: percent,
            value_to_date: checked.times(rate)?.round_even(2)?,
        });
    }
    Ok(lines)
}

async fn load(pool: &Db, project: &str) -> Result<(Vec<Line>, Vec<Entry>), Stop> {
    let sections: Vec<Section> = sqlx::query_as(SECTIONS).bind(project).fetch_all(pool).await.map_err(failed)?;
    let positions = sqlx::query_as(POSITIONS).bind(project).fetch_all(pool).await.map_err(failed)?;
    let entries: Vec<Entry> = sqlx::query_as(ENTRIES).bind(project).fetch_all(pool).await.map_err(failed)?;
    Ok((lines(positions, &sections, &entries)?, entries))
}

/// What the bill says of a position with a unit and what is measured on it, if the project has it.
pub async fn quantities(pool: &Db, project: &str, position: &str) -> Result<Option<(Num, Num)>, Stop> {
    let (lines, _) = load(pool, project).await?;
    let line = lines.into_iter().find(|line| line.boq_position_id.0 == position);
    Ok(line.map(|line| (line.boq_quantity, line.measured_quantity)))
}

pub async fn positions(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&load(&ctx.pool, ctx.project()?).await?.0)
}

#[derive(Serialize)]
struct Bill<'a> {
    project_id: &'a str,
    currency: String,
    lines: Vec<Line>,
    total_value: Num,
    unchecked_count: usize,
    can_certify: bool,
}

pub async fn running_bill(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let currency: Option<String> =
        sqlx::query_scalar(CURRENCY).bind(project).fetch_optional(&ctx.pool).await?.flatten();
    let (mut lines, _) = load(&ctx.pool, project).await?;
    lines.retain(|line| line.entry_count > 0);
    let mut total = Num::ZERO;
    for line in &lines {
        total = total.plus(line.value_to_date)?;
    }
    if total.abs().compare(Num::new(10u128.pow(22), 0))?.is_ge() {
        return Err(Stop::Forward("a total beyond what Python accepts"));
    }
    let unchecked = lines.iter().map(|line| line.unchecked_count).sum();
    Reply::json(&Bill {
        project_id: project,
        currency: currency.unwrap_or_default(),
        lines,
        total_value: total,
        unchecked_count: unchecked,
        can_certify: unchecked == 0,
    })
}

#[derive(Serialize)]
struct Finding<D> {
    rule_id: &'static str,
    severity: &'static str,
    passed: bool,
    message: String,
    element_ref: String,
    details: D,
}

#[derive(Serialize)]
struct Report {
    status: &'static str,
    checked: usize,
    results: Vec<serde_json::Value>,
}

impl Report {
    fn add<D: Serialize>(
        &mut self,
        rule_id: &'static str,
        severity: &'static str,
        element_ref: &str,
        message: String,
        details: D,
    ) -> Result<(), Stop> {
        let finding =
            Finding { rule_id, severity, passed: false, message, element_ref: element_ref.to_owned(), details };
        let written = serde_json::to_value(finding).map_err(|_| Stop::Forward("a finding could not be written"))?;
        self.results.push(written);
        Ok(())
    }
}

#[derive(Serialize)]
struct Beyond {
    boq_quantity: Num,
    measured_quantity: Num,
}

#[derive(Serialize)]
struct Unchecked<'a> {
    check_status: &'a str,
}

#[derive(Serialize)]
struct Deviation {
    deviation_pct: Num,
    threshold_pct: Num,
}

/// The share by which a checker's quantity may differ. Zero means the usual five percent, as in Python.
pub fn threshold(ctx: &Ctx) -> Result<Num, Stop> {
    let five = Num::new(5, 0);
    let Some(text) = ctx.query("deviation_threshold_pct") else { return Ok(five) };
    let plain = text.len() <= 20 && text.starts_with(|c: char| c.is_ascii_digit()) && !text.ends_with('.');
    let digits = text.chars().all(|c| c == '.' || c.is_ascii_digit());
    let value = if plain && digits { Num::read(text)? } else { None };
    match value {
        Some(value) if value.compare(Num::HUNDRED)?.is_le() => Ok(if value.is_zero() { five } else { value }),
        _ => Err(Stop::Forward("a threshold that Python may refuse")),
    }
}

/// A zero is written without its decimals here.
fn bare(value: Num) -> Num {
    if value.is_zero() { Num::ZERO } else { value }
}

pub async fn validation(ctx: Ctx, _: Principal) -> Outcome {
    ctx.state.runs_as_shipped("measurement_book")?;
    let threshold = threshold(&ctx)?;
    let (lines, entries) = load(&ctx.pool, ctx.project()?).await?;
    Reply::json(&report(&lines, &entries, threshold)?)
}

fn report(lines: &[Line], entries: &[Entry], threshold: Num) -> Result<Report, Stop> {
    let mut report = Report { status: "passed", checked: 0, results: Vec::new() };
    for line in lines.iter().filter(|line| line.entry_count > 0) {
        report.checked += 1;
        let (planned, measured) = (bare(line.boq_quantity), bare(line.measured_quantity));
        if measured.compare(planned)? != Ordering::Greater {
            continue;
        }
        let name = if line.ordinal.is_empty() { &line.boq_position_id.0 } else { &line.ordinal };
        let message = format!(
            "Position {}: measured {measured} {} exceeds the BOQ quantity {planned}; raise a variation for the excess",
            line.ordinal, line.unit
        );
        let details = Beyond { boq_quantity: planned, measured_quantity: measured };
        report.add("measurement_book.measured_within_boq", "warning", name, message, details)?;
        report.status = "warnings";
    }
    let mut blocked = false;
    for entry in entries {
        report.checked += 1;
        let state = &entry.check_status;
        if state != "checked" {
            let message =
                format!("Measurement of {} is {state}; it blocks certification until checked", entry.entry_date);
            let details = Unchecked { check_status: state };
            report.add("measurement_book.checked_before_certification", "error", &entry.id.0, message, details)?;
            blocked = true;
        }
    }
    for entry in entries.iter().filter(|entry| entry.check_status != "unchecked") {
        let Some(check) = &entry.check_quantity else { continue };
        report.checked += 1;
        let (check, measured) = (stored(check)?, bare(stored(&entry.quantity)?));
        let deviation = if !measured.is_zero() {
            check.minus(measured)?.abs().over(measured.abs())?.times(Num::HUNDRED)?.round_even(2)?
        } else if check.is_zero() {
            Num::ZERO
        } else {
            Num::HUNDRED
        };
        if deviation.compare(threshold)? == Ordering::Greater {
            let message = format!(
                "Measurement of {}: check quantity {check} differs from measured {measured} by {deviation}%, \
                 over the {threshold}% threshold",
                entry.entry_date
            );
            let details = Deviation { deviation_pct: deviation, threshold_pct: threshold };
            report.add("measurement_book.check_deviation", "warning", &entry.id.0, message, details)?;
            report.status = "warnings";
        }
    }
    if blocked {
        report.status = "errors";
    }
    Ok(report)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn section(id: &str, parent: Option<&str>) -> Section {
        Section {
            id: Id(id.to_owned()),
            parent_id: parent.map(|id| Id(id.to_owned())),
            ordinal: id.to_owned(),
            description: String::new(),
        }
    }

    #[test]
    fn a_circle_of_sections_ends() {
        let all = [section("a", None), section("b", Some("a")), section("c", Some("d")), section("d", Some("c"))];
        let known = all.iter().map(|section| (section.id.0.as_str(), section)).collect();
        let names = |id: &str| -> Vec<String> {
            path(Some(&Id(id.to_owned())), &known).into_iter().map(|header| header.id).collect()
        };
        assert_eq!(names("b"), ["a", "b"]);
        assert_eq!(names("c"), ["d", "c"]);
        assert!(names("x").is_empty());
    }
}
