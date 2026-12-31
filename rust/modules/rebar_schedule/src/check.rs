//! The rule set `bar_bending_schedule` over the manual schedule, as `bbs_validators.py` judges it.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, body::amount, num::Num, stored::failed};
use serde::Serialize;
use serde_json::{Value, json as value};

use crate::bbs::{self, Entry, bars};
use crate::shapes;

#[derive(Serialize)]
struct Failed {
    rule_id: &'static str,
    severity: &'static str,
    passed: bool,
    message: String,
    element_ref: String,
    details: Value,
}

#[derive(Serialize)]
struct Report {
    status: &'static str,
    checked: usize,
    results: Vec<Failed>,
}

struct Judged {
    checked: usize,
    results: Vec<Failed>,
}

impl Judged {
    fn add(
        &mut self,
        rule: (&'static str, &'static str),
        passed: bool,
        element_ref: &str,
        message: String,
        details: Value,
    ) {
        self.checked += 1;
        if !passed {
            let (rule_id, severity) = rule;
            let element_ref = element_ref.to_owned();
            self.results.push(Failed { rule_id, severity, passed, message, element_ref, details });
        }
    }
}

const LAP: (&str, &str) = ("bar_bending_schedule.lap_length_min", "error");
const WEIGHT: (&str, &str) = ("bar_bending_schedule.unit_weight", "error");
const LENGTH: (&str, &str) = ("bar_bending_schedule.cut_length_current", "warning");
const TOTAL: (&str, &str) = ("bar_bending_schedule.total_vs_boq", "warning");

/// Kilograms per BOQ unit.
fn kg_per(unit: &str) -> Result<Option<Num>, Stop> {
    let factor = match unit {
        "kg" => "1",
        "t" | "to" | "tonne" | "mt" => "1000",
        "qtl" => "100",
        "cwt" => "50.80234544",
        _ => return Ok(None),
    };
    bbs::decimal(factor).map(Some)
}

/// A query decimal inside the bounds of the route, or the default.
fn limit(ctx: &Ctx, name: &str, default: u128, zero: bool, most: u128) -> Result<Num, Stop> {
    let Some(text) = ctx.query(name) else { return Ok(Num::new(default, 0)) };
    let number = amount(&Value::String(text.to_owned())).filter(|number| {
        let above = if zero { !number.is_negative() } else { number.is_positive() };
        above && number.compare(Num::new(most, 0)).is_ok_and(std::cmp::Ordering::is_le)
    });
    number.ok_or(Stop::Forward("a limit Python reads or refuses"))
}

pub(crate) fn query(ctx: &Ctx) -> Result<(), Stop> {
    limit(ctx, "lap_multiple", 50, false, 200)?;
    limit(ctx, "tolerance_pct", 5, true, 100).map(drop)
}

fn judge(rows: &[Entry], positions: &[Position], multiple: Num, tolerance: Num) -> Result<Judged, Stop> {
    let mut out = Judged { checked: 0, results: Vec::new() };
    let refs: Vec<String> = rows.iter().map(|row| format!("{}/{}", row.member, row.bar_mark)).collect();
    for (row, name) in rows.iter().zip(&refs) {
        let Some(lap) = &row.lap_length_mm else { continue };
        let diameter = &row.diameter_mm;
        let need = multiple.times(bbs::decimal(diameter)?)?;
        let passed = bbs::decimal(lap)?.compare(need)?.is_ge();
        // A whole number that ends in zeros is written with an exponent, as `normalize` does.
        let need = bbs::normalized(&need.to_string())?;
        let message = format!("Bar {name}: lap {lap} mm is under {multiple} x {diameter} mm = {need} mm");
        out.add(LAP, passed, name, message, value!({"lap_length_mm": lap, "required_mm": need}));
    }
    for (row, name) in rows.iter().zip(&refs) {
        let (diameter, stated) = (&row.diameter_mm, &row.unit_weight_kg_m);
        let expected = shapes::unit_weight(bbs::decimal(diameter)?)?;
        let off = bbs::decimal(stated)?.minus(expected)?.abs();
        let passed = off.compare(expected.times(Num::new(5, 3))?)?.is_le();
        let message = format!("Bar {name}: unit weight {stated} kg/m, expected {expected} kg/m for {diameter} mm");
        out.add(WEIGHT, passed, name, message, value!({"stated": stated, "expected": expected.to_string()}));
    }
    for (row, name) in rows.iter().zip(&refs) {
        if row.shape_code.is_empty() {
            continue;
        }
        let stored = &row.cut_length_mm;
        let read = |text: &Option<String>| text.as_deref().map(bbs::decimal).transpose();
        let dims = [read(&row.dim_a)?, read(&row.dim_b)?, read(&row.dim_c)?, read(&row.dim_d)?, read(&row.dim_e)?];
        let now = shapes::cut_length(&row.shape_standard, &row.shape_code, bbs::decimal(&row.diameter_mm)?, &dims)?;
        let shape = format!("{} {}", row.shape_standard, row.shape_code);
        let passed = match now {
            Some(now) => now.compare(bbs::decimal(stored)?)?.is_eq(),
            None => false,
        };
        let message = match now {
            None => format!(
                "Bar {name}: shape {shape} has no confirmed formula, the stored cut length is {stored} mm; \
                 check it and enter the bar again"
            ),
            Some(now) => format!(
                "Bar {name}: the stored cut length is {stored} mm, the formula of shape {shape} gives {now} mm; \
                 enter the bar again to take it over"
            ),
        };
        let current = now.map(|now| now.to_string());
        out.add(LENGTH, passed, name, message, value!({"stored_mm": stored, "current_mm": current}));
    }
    // The weight scheduled against each position, in the order the rows name them.
    let mut scheduled: Vec<(&str, Num)> = Vec::new();
    for row in rows {
        let Some(position) = &row.boq_position_id else { continue };
        let weight = bbs::decimal(&row.weight_kg)?;
        match scheduled.iter_mut().find(|(id, _)| *id == position.0) {
            Some((_, kg)) => *kg = kg.plus(weight)?,
            None => scheduled.push((&position.0, Num::ZERO.plus(weight)?)),
        }
    }
    for (id, kg) in scheduled {
        let Some(position) = positions.iter().find(|position| position.id == id) else { continue };
        let unit = position.unit.as_deref().unwrap_or("").trim().to_lowercase();
        let ordinal = position.ordinal.as_deref().filter(|ordinal| !ordinal.is_empty()).unwrap_or(id);
        let Some(factor) = kg_per(&unit)? else {
            let unit = if unit.is_empty() { "-" } else { &unit };
            let message = format!("Position {ordinal} is billed in {unit}, not a weight; scheduled steel is {kg} kg");
            out.add(TOTAL, false, ordinal, message, value!({"scheduled_kg": kg.to_string()}));
            continue;
        };
        let quantity = match position.quantity.as_deref().filter(|quantity| !quantity.is_empty()) {
            Some(quantity) => Num::read(quantity)?.ok_or(Stop::Forward("a quantity that is no number"))?,
            None => Num::ZERO,
        };
        let billed = quantity.times(factor)?;
        let apart = if billed.is_zero() {
            Num::HUNDRED
        } else {
            kg.minus(billed)?.abs().over(billed)?.times(Num::HUNDRED)?.round_even(2)?
        };
        let passed = apart.compare(tolerance)?.is_le();
        let message = format!(
            "Position {ordinal}: scheduled {} kg against BOQ {} kg, {apart}% apart (tolerance {tolerance}%)",
            kg.round_even(1)?,
            billed.round_even(1)?
        );
        let details = value!({"scheduled_kg": kg.to_string(), "boq_kg": billed.to_string(),
            "deviation_pct": apart.to_string()});
        out.add(TOTAL, passed, ordinal, message, details);
    }
    Ok(out)
}

#[derive(sqlx::FromRow)]
struct Position {
    id: String,
    ordinal: Option<String>,
    unit: Option<String>,
    quantity: Option<String>,
}

pub(crate) async fn validate(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let multiple = limit(&ctx, "lap_multiple", 50, false, 200)?;
    let mut tolerance = limit(&ctx, "tolerance_pct", 5, true, 100)?;
    // Python takes a tolerance of nothing for the default.
    if tolerance.is_zero() {
        tolerance = Num::new(5, 0);
    }
    // A pack that adds, replaces or switches off a rule of the set leaves it to Python.
    ctx.state.runs_as_shipped("bar_bending_schedule")?;
    let rows: Vec<Entry> = sqlx::query_as(bars!("WHERE project_id = $1 ORDER BY member, bar_mark, id"))
        .bind(project)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let ids: Vec<&str> = rows.iter().filter_map(|row| row.boq_position_id.as_ref()).map(|id| id.0.as_str()).collect();
    let positions: Vec<Position> = sqlx::query_as(
        "SELECT id::text AS id, ordinal, unit, quantity::text AS quantity FROM oe_boq_position WHERE id = ANY($1)",
    )
    .bind(&ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let judged = judge(&rows, &positions, multiple, tolerance)?;
    let status = if judged.results.iter().any(|result| result.severity == "error") {
        "errors"
    } else if judged.results.is_empty() {
        "passed"
    } else {
        "warnings"
    };
    Reply::json(&Report { status, checked: judged.checked, results: judged.results })
}
