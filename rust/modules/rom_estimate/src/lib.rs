//! Conceptual estimates: the reference data of the form and what is saved in a project.

use std::{collections::HashMap, sync::LazyLock};

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment,
    num::{Num, Plain},
    stored::{Id, Shape, Stored, failed},
};
use serde::{Deserialize, Serialize};
use serde_json::Value;

const READ: &str = "rom_estimate.read";

mod write;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let module = Module::new("rom_estimate")
        .get("get_reference", "/api/v1/rom-estimate/reference/", Access::Permission(READ), State::On, get_reference)
        .get(
            "list_estimates",
            "/api/v1/rom-estimate/projects/{project_id}/estimates/",
            of_project,
            State::On,
            list_estimates,
        )
        .reading(|ctx| page(ctx).map(drop));
    write::routes(module)
}

/// The answer of the Python `build_reference()`. The comparison holds it equal.
static REFERENCE: LazyLock<Value> = LazyLock::new(|| {
    serde_json::from_str(include_str!("reference.json")).expect("reference.json is checked by a test")
});

static BUILDING_TYPES: LazyLock<HashMap<&'static str, &'static str>> = LazyLock::new(|| {
    let types = REFERENCE["building_types"].as_array().map(Vec::as_slice).unwrap_or_default();
    types.iter().filter_map(|entry| Some((entry["key"].as_str()?, entry["label"].as_str()?))).collect()
});

async fn get_reference(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&*REFERENCE)
}

fn page(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50);
    Ok((offset, limit))
}

/// A number kept as text. Python writes it without an exponent.
fn number(text: &str) -> Result<Plain, Stop> {
    let shape = text.len() <= 22 && text.bytes().all(|b| b.is_ascii_digit() || b == b'.' || b == b'-');
    let value = if shape { Num::read(text)? } else { None };
    value.map(Plain).ok_or(Stop::Forward("a stored number in another form"))
}

/// One entry of the stored breakdown.
#[derive(Deserialize)]
struct Element {
    key: String,
    label: String,
    cost_share_pct: String,
    rate_per_m2: String,
    amount: String,
}

impl Shape for Element {
    fn read(value: Value) -> Option<Self> {
        serde_json::from_value(value).ok()
    }
}

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    project_id: Id,
    name: String,
    building_type: String,
    quality: String,
    region: String,
    currency: String,
    gross_floor_area: String,
    gfa_unit: String,
    cost_per_m2: String,
    total_cost: String,
    estimate_class: String,
    accuracy_low_pct: String,
    accuracy_high_pct: String,
    accuracy_low_amount: String,
    accuracy_high_amount: String,
    breakdown: Stored<Option<Vec<Element>>>,
    created: String,
    created_by: Option<Id>,
}

#[derive(Serialize)]
struct Share {
    key: String,
    label: String,
    cost_share_pct: Plain,
    rate_per_m2: Plain,
    amount: Plain,
}

#[derive(Serialize)]
struct Estimate {
    id: Id,
    project_id: Id,
    name: String,
    building_type: String,
    building_type_label: String,
    quality: String,
    region: String,
    currency: String,
    gross_floor_area: Plain,
    gfa_unit: String,
    cost_per_m2: Plain,
    total: Plain,
    estimate_class: String,
    accuracy_low_pct: Plain,
    accuracy_high_pct: Plain,
    accuracy_low_amount: Plain,
    accuracy_high_amount: Plain,
    elements: Vec<Share>,
    created_at: String,
    created_by: Option<Id>,
}

impl Row {
    fn shown(self) -> Result<Estimate, Stop> {
        let share = |element: Element| {
            Ok(Share {
                cost_share_pct: number(&element.cost_share_pct)?,
                rate_per_m2: number(&element.rate_per_m2)?,
                amount: number(&element.amount)?,
                key: element.key,
                label: element.label,
            })
        };
        let label = BUILDING_TYPES
            .get(self.building_type.as_str())
            .map_or_else(|| self.building_type.clone(), |label| (*label).to_owned());
        Ok(Estimate {
            id: self.id,
            project_id: self.project_id,
            name: self.name,
            building_type_label: label,
            building_type: self.building_type,
            quality: self.quality,
            region: self.region,
            currency: self.currency,
            gross_floor_area: number(&self.gross_floor_area)?,
            gfa_unit: self.gfa_unit,
            cost_per_m2: number(&self.cost_per_m2)?,
            total: number(&self.total_cost)?,
            estimate_class: self.estimate_class,
            accuracy_low_pct: number(&self.accuracy_low_pct)?,
            accuracy_high_pct: number(&self.accuracy_high_pct)?,
            accuracy_low_amount: number(&self.accuracy_low_amount)?,
            accuracy_high_amount: number(&self.accuracy_high_amount)?,
            elements: self.breakdown.0.unwrap_or_default().into_iter().map(share).collect::<Result<_, Stop>>()?,
            created_at: self.created,
            created_by: self.created_by,
        })
    }
}

const LIST: &str = concat!(
    "SELECT t.id, t.project_id, t.name, t.building_type, t.quality, t.region, t.currency, t.gross_floor_area, \
     t.gfa_unit, t.cost_per_m2, t.total_cost, t.estimate_class, t.accuracy_low_pct, t.accuracy_high_pct, \
     t.accuracy_low_amount, t.accuracy_high_amount, t.breakdown::text AS breakdown, t.created_by, ",
    moment!("t.created_at"),
    " AS created FROM oe_rom_estimate_estimate t WHERE t.project_id = $1 \
     ORDER BY t.created_at DESC, t.id LIMIT $2 OFFSET $3"
);

async fn list_estimates(ctx: Ctx, _: Principal) -> Outcome {
    let (offset, limit) = page(&ctx)?;
    let rows: Vec<Row> = sqlx::query_as(LIST)
        .bind(ctx.project()?)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let shown: Vec<Estimate> = rows.into_iter().map(Row::shown).collect::<Result<_, _>>()?;
    Reply::json(&shown)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_reference_is_read() {
        assert!(!BUILDING_TYPES.is_empty());
    }

    #[test]
    fn numbers_keep_their_decimals() {
        for text in ["0", "-25", "1200.00", "0.0000001"] {
            assert_eq!(number(text).unwrap().to_string(), text);
        }
        for text in ["", "NaN", "1e3", " 1"] {
            assert!(number(text).is_err(), "{text}");
        }
    }
}
