//! The quantities a plan would write to the line of a bill and the requisition item of its job.

use std::cmp::Ordering;

use oe_core::{
    Ctx, Money, Outcome, Principal, Reply, Rule, Stop,
    num::Num,
    projects,
    stored::{Id, Record, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

#[derive(FromRow)]
struct Plan {
    id: Id,
    project_id: Id,
    kind: String,
    pieces_unplaced: i32,
    pieces_total: Money,
    scrap_total: Money,
    yield_pct: Money,
    waste_pct: Money,
    proven_optimal: bool,
    stock_usage: Stored<Vec<Record>>,
    job_project: Id,
    threshold: Money,
    unit_mass_kg: Option<Money>,
    boq_position_id: Option<Id>,
    procurement_req_item_id: Option<Id>,
}

/// The line of a bill, or the item of a requisition.
#[derive(FromRow)]
struct Target {
    id: Id,
    project_id: Id,
    number: String,
    description: String,
    unit: Option<String>,
    quantity: String,
    /// The bill is locked, or the requisition is no draft any more.
    shut: bool,
}

#[derive(Serialize)]
struct Line {
    target: &'static str,
    target_id: Id,
    label: String,
    unit: String,
    current_quantity: Num,
    proposed_quantity: Num,
    basis: &'static str,
    appliable: bool,
    reason: Option<&'static str>,
}

#[derive(Serialize)]
struct Proposal {
    plan_id: Id,
    waste_factor: Num,
    waste_pct: Money,
    yield_pct: Money,
    confidence: f64,
    lines: Vec<Line>,
}

const LINE: &str = "\
    SELECT p.id, b.project_id, p.ordinal AS number, p.description, p.unit, p.quantity, b.is_locked AS shut \
      FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id WHERE p.id = $1";
const ITEM: &str = "\
    SELECT i.id, r.project_id, coalesce(r.req_number, '') AS number, i.description, i.unit, \
           i.quantity_requested AS quantity, r.status <> 'draft' AS shut \
      FROM oe_procurement_req_item i JOIN oe_procurement_requisition r ON r.id = i.requisition_id WHERE i.id = $1";

fn number(money: &Money) -> Result<Num, Stop> {
    Num::read(&money.to_string())?.ok_or(Stop::Forward("a column that is no number"))
}

/// What Python makes of a stored value: nothing and what is no number count as zero.
fn loose(value: Option<&Value>) -> Result<Num, Stop> {
    match value {
        None | Some(Value::Null | Value::Bool(_)) => Ok(Num::ZERO),
        Some(Value::String(text)) => Ok(Num::read(text)?.unwrap_or_default()),
        Some(Value::Number(value)) => Ok(Num::read(&value.to_string())?.unwrap_or_default()),
        Some(_) => Err(Stop::Forward("a stored value that is no number")),
    }
}

/// Pieces of new stock with their metres or square metres; reused offcuts are not bought.
fn bought(kind: &str, usage: &[Record]) -> Result<(Num, Num), Stop> {
    let (mut pieces, mut total) = (0_u32, Num::ZERO);
    for used in usage {
        match used.get("is_offcut") {
            None | Some(Value::Null | Value::Bool(false)) => {}
            Some(Value::Bool(true)) => continue,
            Some(_) => return Err(Stop::Forward("a mark that is neither true nor false")),
        }
        let count = used.get("count").and_then(Value::as_u64).and_then(|count| u32::try_from(count).ok());
        let count = count.ok_or(Stop::Forward("a count Python reads otherwise"))?;
        pieces = pieces.checked_add(count).ok_or(Stop::Forward("too many pieces"))?;
        let length = loose(Some(used.get("length_mm").ok_or(Stop::Forward("stock without a length"))?))?;
        let count = Num::new(count.into(), 0);
        total = total.plus(if kind == "sheet" {
            length.times(loose(used.get("width_mm"))?)?.times(count)?.over(Num::new(1_000_000, 0))?
        } else {
            length.times(count)?.over(Num::new(1000, 0))?
        })?;
    }
    Ok((Num::new(pieces.into(), 0), total.round_even(4)?))
}

/// Millimetres, square metres and kilograms in a unit.
fn length_of(unit: &str) -> Option<Num> {
    Some(match unit {
        "mm" => Num::ONE,
        "cm" => Num::new(10, 0),
        "m" | "lm" | "m1" | "rm" | "lfm" => Num::new(1000, 0),
        "km" => Num::new(1_000_000, 0),
        "in" => Num::new(254, 1),
        "ft" | "lf" => Num::new(3048, 1),
        "yd" => Num::new(9144, 1),
        _ => return None,
    })
}

fn area_of(unit: &str) -> Option<Num> {
    match unit {
        "m2" | "m²" | "sqm" => Some(Num::ONE),
        "ft2" | "sf" | "sqft" => Some(Num::new(9_290_304, 8)),
        _ => None,
    }
}

fn mass_of(unit: &str) -> Option<Num> {
    match unit {
        "kg" => Some(Num::ONE),
        "t" | "to" | "tonne" => Some(Num::new(1000, 0)),
        _ => None,
    }
}

const COUNTED: [&str; 14] =
    ["pcs", "pc", "nr", "no", "ea", "each", "st", "stk", "stck", "pce", "u", "un", "unit", "шт"];

/// What the plan amounts to in a unit with the measure it comes from, or why it cannot be said.
fn quantity(
    kind: &str,
    mass: Option<Num>,
    unit: &str,
    pieces: Num,
    base: Num,
) -> Result<Result<(Num, &'static str), &'static str>, Stop> {
    let key = py_strip(unit).to_lowercase();
    let key = key.trim_end_matches('.').replace(' ', "");
    if COUNTED.contains(&key.as_str()) {
        return Ok(Ok((pieces, "stock_count")));
    }
    if let Some(size) = length_of(&key).filter(|_| kind == "linear") {
        return Ok(Ok((base.times(Num::new(1000, 0))?.over(size)?.round_even(4)?, "length")));
    }
    if let Some(size) = area_of(&key).filter(|_| kind == "sheet") {
        return Ok(Ok((base.over(size)?.round_even(4)?, "area")));
    }
    let Some(size) = mass_of(&key) else { return Ok(Err("unit_not_convertible")) };
    let Some(mass) = mass else { return Ok(Err("unit_mass_missing")) };
    Ok(Ok((base.times(mass)?.over(size)?.round_even(4)?, "mass")))
}

async fn line(ctx: &Ctx, plan: &Plan, id: Id, purchase: bool) -> Result<Line, Stop> {
    let (target, sql, shut) = if purchase {
        ("requisition_item", ITEM, "requisition_not_draft")
    } else {
        ("boq_position", LINE, "boq_locked")
    };
    let row: Option<Target> = sqlx::query_as(sql).bind(&id.0).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let Some(row) = row.filter(|row| row.project_id.0 == plan.job_project.0) else {
        return Ok(Line {
            target,
            target_id: id,
            label: String::new(),
            unit: String::new(),
            current_quantity: Num::ZERO,
            proposed_quantity: Num::ZERO,
            basis: "",
            appliable: false,
            reason: Some("not_found"),
        });
    };
    let unit = row.unit.unwrap_or_default();
    let (pieces, total) = bought(&plan.kind, &plan.stock_usage.0)?;
    let base = if purchase { total } else { number(&plan.pieces_total)?.plus(number(&plan.scrap_total)?)? };
    let mass = plan.unit_mass_kg.as_ref().map(number).transpose()?;
    let (proposed_quantity, basis, reason) = match quantity(&plan.kind, mass, &unit, pieces, base)? {
        Ok((quantity, basis)) => {
            let shut = row.shut.then_some(shut);
            (quantity, basis, if plan.pieces_unplaced == 0 { shut } else { Some("pieces_unplaced") })
        }
        Err(reason) => (Num::ZERO, "", Some(reason)),
    };
    let label = format!("{} {}", row.number, row.description);
    Ok(Line {
        target,
        target_id: row.id,
        label: py_strip(&label).chars().take(300).collect(),
        unit,
        current_quantity: Num::read(&row.quantity)?.unwrap_or_default(),
        proposed_quantity,
        basis,
        appliable: reason.is_none(),
        reason,
    })
}

pub async fn proposal(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Plan> = sqlx::query_as(
        "SELECT t.id, t.project_id, t.kind, t.pieces_unplaced, t.pieces_total, t.scrap_total, t.yield_pct, \
                t.waste_pct, t.proven_optimal, t.stock_usage::text AS stock_usage, j.project_id AS job_project, \
                j.yield_threshold_pct AS threshold, j.unit_mass_kg, j.boq_position_id, j.procurement_req_item_id \
           FROM oe_cutting_plan t JOIN oe_cutting_job j ON j.id = t.job_id WHERE t.id = $1",
    )
    .bind(ctx.id("plan_id")?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut plan = row.ok_or(Stop::Forward("no such cutting plan"))?;
    projects::check(&ctx.pool, &plan.project_id.0, &user, Rule::Shared).await?;
    let mut lines = Vec::new();
    if let Some(id) = plan.boq_position_id.take() {
        lines.push(line(&ctx, &plan, id, false).await?);
    }
    if let Some(id) = plan.procurement_req_item_id.take() {
        lines.push(line(&ctx, &plan, id, true).await?);
    }
    let pieces = number(&plan.pieces_total)?;
    let waste_factor = if pieces.is_positive() {
        pieces.plus(number(&plan.scrap_total)?)?.over(pieces)?.round(4)?
    } else {
        Num::ONE
    };
    let confidence = if plan.pieces_unplaced != 0 {
        0.4
    } else if plan.proven_optimal {
        1.0
    } else if number(&plan.yield_pct)?.compare(number(&plan.threshold)?)? == Ordering::Less {
        0.75
    } else {
        0.9
    };
    Reply::json(&Proposal {
        plan_id: plan.id,
        waste_factor,
        waste_pct: plan.waste_pct,
        yield_pct: plan.yield_pct,
        confidence,
        lines,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn said(kind: &str, unit: &str) -> String {
        let mass = Num::read("7.85").unwrap();
        match quantity(kind, mass, unit, Num::new(3, 0), Num::new(100, 1)).unwrap() {
            Ok((quantity, basis)) => format!("{quantity} {basis}"),
            Err(reason) => reason.to_owned(),
        }
    }

    #[test]
    fn units() {
        assert_eq!(said("linear", " Stk. "), "3 stock_count");
        assert_eq!(said("linear", "ft"), "32.8084 length");
        assert_eq!(said("sheet", "sf"), "107.6391 area");
        assert_eq!(said("linear", "t"), "0.0785 mass");
        assert_eq!(said("sheet", "m"), "unit_not_convertible");
    }
}
