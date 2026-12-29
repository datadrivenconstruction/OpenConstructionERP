//! The manual bar bending schedule with its totals per diameter.

use std::cmp::Ordering;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    num::Num,
    stored::{Id, failed},
};
use serde::Serialize;

#[derive(Serialize, sqlx::FromRow)]
struct Entry {
    id: Id,
    project_id: Id,
    member: String,
    member_id: Option<Id>,
    bar_mark: String,
    diameter_mm: String,
    shape_standard: String,
    shape_code: String,
    dim_a: Option<String>,
    dim_b: Option<String>,
    dim_c: Option<String>,
    dim_d: Option<String>,
    dim_e: Option<String>,
    members_count: i32,
    bars_per_member: i32,
    steel_grade: Option<String>,
    lap_length_mm: Option<String>,
    boq_position_id: Option<Id>,
    notes: Option<String>,
    cut_length_mm: String,
    unit_weight_kg_m: String,
    total_length_m: String,
    weight_kg: String,
}

const ENTRIES: &str = "\
    SELECT id, project_id, member, member_id, bar_mark, diameter_mm::text AS diameter_mm, shape_standard, \
           shape_code, dim_a::text AS dim_a, dim_b::text AS dim_b, dim_c::text AS dim_c, dim_d::text AS dim_d, \
           dim_e::text AS dim_e, members_count, bars_per_member, steel_grade, \
           lap_length_mm::text AS lap_length_mm, boq_position_id, notes, cut_length_mm::text AS cut_length_mm, \
           unit_weight_kg_m::text AS unit_weight_kg_m, total_length_m::text AS total_length_m, \
           weight_kg::text AS weight_kg \
      FROM oe_rebar_bbs_entry WHERE project_id = $1 ORDER BY member, bar_mark, id";

#[derive(Serialize)]
struct Total {
    diameter_mm: String,
    bar_count: i64,
    total_length_m: Num,
    weight_kg: Num,
}

#[derive(Serialize)]
struct Schedule {
    items: Vec<Entry>,
    totals_by_diameter: Vec<Total>,
    total_weight_kg: Num,
}

fn decimal(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored amount that is no number"))
}

/// `str(Decimal(text).normalize())` for a positive stored number. Python writes a whole number that
/// ends in zeros with an exponent, so 10.00 comes out as "1E+1". That is what its answer says today.
fn normalized(text: &str) -> Result<String, Stop> {
    if !decimal(text)?.is_positive() {
        return Err(Stop::Forward("a diameter that is not above zero"));
    }
    let trimmed = if text.contains('.') { text.trim_end_matches('0').trim_end_matches('.') } else { text };
    let kept = trimmed.trim_end_matches('0');
    if trimmed.contains('.') || kept.len() == trimmed.len() {
        return Ok(trimmed.to_owned());
    }
    let exponent = trimmed.len() - 1;
    let (first, rest) = kept.split_at(1);
    let point = if rest.is_empty() { "" } else { "." };
    Ok(format!("{first}{point}{rest}E+{exponent}"))
}

/// Bars, length and weight per diameter, smallest diameter first, and the weight of everything.
fn totals(rows: &[Entry]) -> Result<(Vec<Total>, Num), Stop> {
    let mut found: Vec<(Num, Total)> = Vec::new();
    for row in rows {
        let diameter = decimal(&row.diameter_mm)?;
        let mut at = found.len();
        let mut known = false;
        for (index, (other, _)) in found.iter().enumerate() {
            let order = diameter.compare(*other)?;
            if order != Ordering::Greater {
                at = index;
                known = order == Ordering::Equal;
                break;
            }
        }
        if !known {
            let total = Total {
                diameter_mm: normalized(&row.diameter_mm)?,
                bar_count: 0,
                total_length_m: Num::ZERO,
                weight_kg: Num::ZERO,
            };
            found.insert(at, (diameter, total));
        }
        let total = &mut found[at].1;
        total.bar_count += i64::from(row.members_count) * i64::from(row.bars_per_member);
        total.total_length_m = total.total_length_m.plus(decimal(&row.total_length_m)?)?;
        total.weight_kg = total.weight_kg.plus(decimal(&row.weight_kg)?)?;
    }
    let mut weight = Num::ZERO;
    let mut listed = Vec::with_capacity(found.len());
    for (_, total) in found {
        weight = weight.plus(total.weight_kg)?;
        listed.push(total);
    }
    Ok((listed, weight))
}

pub(crate) async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let items: Vec<Entry> = sqlx::query_as(ENTRIES).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    let (totals_by_diameter, total_weight_kg) = totals(&items)?;
    Reply::json(&Schedule { items, totals_by_diameter, total_weight_kg })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn diameters_as_python_normalizes_them() {
        for (stored, written) in
            [("12.00", "12"), ("12.50", "12.5"), ("10.00", "1E+1"), ("100.00", "1E+2"), ("0.50", "0.5"), ("8.00", "8")]
        {
            assert_eq!(normalized(stored).unwrap(), written, "{stored}");
        }
        assert!(normalized("0.00").is_err());
    }
}
