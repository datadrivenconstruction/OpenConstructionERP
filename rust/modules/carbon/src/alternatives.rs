//! What an entry of an inventory would weigh with another declared product of the same kind.

use http::StatusCode;
use oe_core::{Ctx, Outcome, Principal, Refusal, Reply, Stop, ask, num::Num, stored::failed};
use serde::Serialize;

use crate::inventory;

/// The amounts of an entry, and the kind of material its factor was declared for.
const ENTRY: &str = "SELECT e.inventory_id, e.factor_value_used::text AS factor, e.carbon_kg::text AS carbon, \
     d.id AS epd, d.material_class FROM oe_carbon_embodied_entry e \
     LEFT JOIN oe_carbon_material_factor f ON f.id = e.factor_id \
     LEFT JOIN oe_carbon_epd_record d ON d.id = f.epd_id WHERE e.id = $1";

/// Python takes a page of the kind first and drops the current declaration from it afterwards.
const SAME_KIND: &str = "SELECT t.id, t.gwp_a1a3::text AS factor FROM oe_carbon_epd_record t \
     WHERE ((t.tenant_id IS NULL AND t.source <> 'custom') OR t.tenant_id = $1) AND t.material_class = $2 \
     ORDER BY t.created_at DESC LIMIT 100";

#[derive(sqlx::FromRow)]
struct Entry {
    inventory_id: String,
    factor: Num,
    carbon: Num,
    epd: Option<String>,
    material_class: Option<String>,
}

#[derive(sqlx::FromRow)]
struct Declared {
    id: String,
    factor: Num,
}

#[derive(Serialize)]
struct Choice {
    factor_id: String,
    factor_value: Num,
    carbon_kg: Num,
    savings_kg: Num,
    savings_pct: f64,
    confidence: &'static str,
}

#[derive(Serialize)]
struct Comparison<'a> {
    entry_id: &'a str,
    current_factor_value: Num,
    current_carbon_kg: Num,
    options: Vec<Choice>,
}

/// A stored zero of any scale is a bare zero to Python.
fn bare(value: Num) -> Num {
    if value.is_zero() { Num::ZERO } else { value }
}

/// Six decimals at most, and no more digits than Python lets into the answer.
fn weight(carbon: Num) -> Result<Num, Stop> {
    let shown = if carbon.places() > 6 { carbon.round(6)? } else { carbon };
    if shown.abs().compare(Num::new(1_000_000_000_000, 0))?.is_lt() {
        Ok(shown)
    } else {
        Err(Stop::Forward("a weight Python refuses to answer"))
    }
}

/// The choices, the largest saving first.
fn compare(factor: Num, carbon: Num, declared: Vec<Declared>) -> Result<Vec<Choice>, Stop> {
    let mut choices = Vec::new();
    if declared.is_empty() {
        return Ok(choices);
    }
    if carbon.is_zero() && !factor.is_zero() {
        return Err(Stop::Forward("a quantity of zero, which Python writes with an exponent"));
    }
    let quantity = if factor.is_zero() { Num::ZERO } else { carbon.over(factor)? };
    for other in declared {
        let factor_value = bare(other.factor);
        let weighs = quantity.times(factor_value)?;
        let savings_kg = carbon.minus(weighs)?;
        let savings_pct = if carbon.is_zero() { 0.0 } else { savings_kg.over(carbon)?.float()? * 100.0 };
        let choice = Choice {
            factor_id: other.id,
            factor_value,
            carbon_kg: weight(weighs)?,
            savings_kg,
            savings_pct,
            confidence: "medium",
        };
        // Behind all that save as much or more, so equal ones keep their order.
        let mut at = choices.len();
        for (place, before) in choices.iter().enumerate() {
            let before: &Choice = before;
            if before.savings_kg.compare(savings_kg)?.is_lt() {
                at = place;
                break;
            }
        }
        choices.insert(at, choice);
    }
    Ok(choices)
}

pub(crate) async fn read(ctx: Ctx, user: Principal) -> Outcome {
    let id = ask::required(ask::id(&ctx, "entry_id")?)?;
    let inventory = inventory(&ctx, &user).await?;
    let entry: Option<Entry> = sqlx::query_as(ENTRY).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let entry = entry.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Embodied entry not found"))?;
    if entry.inventory_id != inventory {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Entry not found in this inventory").into());
    }
    let mut declared: Vec<Declared> = Vec::new();
    if let (Some(epd), Some(class)) = (&entry.epd, &entry.material_class) {
        declared = sqlx::query_as(SAME_KIND).bind(&user.id).bind(class).fetch_all(&ctx.pool).await.map_err(failed)?;
        declared.retain(|other| other.id != *epd);
    }
    let (factor, carbon) = (bare(entry.factor), bare(entry.carbon));
    let options = compare(factor, carbon, declared)?;
    Reply::json(&Comparison { entry_id: id, current_factor_value: factor, current_carbon_kg: carbon, options })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn declared(id: &str, factor: u128) -> Declared {
        Declared { id: id.into(), factor: Num::new(factor, 6) }
    }

    #[test]
    fn the_largest_saving_comes_first() {
        let others = vec![declared("same", 2_000_000), declared("worse", 3_000_000), declared("better", 1_000_000)];
        let choices = compare(Num::new(2_000_000, 6), Num::new(9_000_000, 6), others).ok().unwrap_or_default();
        let ids: Vec<&str> = choices.iter().map(|choice| choice.factor_id.as_str()).collect();
        assert_eq!(ids, ["better", "same", "worse"]);
        assert_eq!(choices[0].carbon_kg.to_string(), "4.500000");
        assert_eq!(choices[2].savings_kg.to_string(), "-4.5000000");
    }
}
