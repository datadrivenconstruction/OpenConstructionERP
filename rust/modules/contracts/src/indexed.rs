//! One settlement of a price adjustment by weighted indices, `compute_adjustment` of `price_adjustment.py`.
//! Nothing is stored. Python words every refusal.

use std::collections::HashSet;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Written,
    body::{amount, id, list, stripped},
    num::Num,
    stored::failed,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::PgConnection;

const INVALID: Stop = Stop::Forward("a settlement that cannot be computed");

pub(crate) fn add(module: Module) -> Module {
    module.write_body(
        "compute_price_adjustment",
        Method::POST,
        "/api/v1/contracts/price-adjustment/compute/",
        Access::Permission("contracts.read"),
        State::On,
        compute,
    )
}

#[derive(Clone, Copy, PartialEq)]
enum Weights {
    BelowOne,
    UpToOne,
    One,
}

struct Regime {
    code: &'static str,
    weights: Weights,
    /// The part of the value that is not adjusted, where the regime has one.
    portion: Option<Num>,
    /// The sum of the changes is rounded up to the thousandth before it is applied.
    rounded: bool,
}

const fn regime(code: &'static str, weights: Weights) -> Regime {
    Regime { code, weights, portion: None, rounded: false }
}

/// `PRICE_ADJUSTMENT_REGIMES`, what the calculation reads of it.
const REGIMES: [Regime; 6] = [
    regime("eg_law182_art97", Weights::BelowOne),
    Regime { rounded: true, ..regime("fr_ccag_travaux_2021_art_10_5", Weights::UpToOne) },
    regime("pk_pec_sbd_clause_70", Weights::UpToOne),
    Regime { portion: Some(Num::new(15, 2)), ..regime("za_cpap_haylett", Weights::One) },
    regime("pe_lgcp_formula_polinomica", Weights::UpToOne),
    regime("contract_indexation", Weights::UpToOne),
];

struct Weighed {
    item: String,
    coefficient: Num,
    base: Option<Num>,
    current: Option<Num>,
    series: Option<String>,
}

struct Asked {
    regime: String,
    value: Num,
    items: Vec<Weighed>,
    base_period: Option<String>,
    current_period: Option<String>,
    portion: Option<Num>,
}

/// `FiniteDecimal`: below 10^22, with every digit it was sent with.
fn finite(value: &Value) -> Option<Num> {
    let limit = Num::new(10u128.pow(22), 0);
    amount(value).filter(|number| number.abs().compare(limit).is_ok_and(std::cmp::Ordering::is_lt))
}

fn month(value: &Value) -> Option<String> {
    stripped(7, 7)(value).filter(|text| {
        text.bytes().enumerate().all(|(at, byte)| if at == 4 { byte == b'-' } else { byte.is_ascii_digit() })
    })
}

fn weighed(value: &Value) -> Option<Weighed> {
    let fields = Fields::of(value)?;
    Some(Weighed {
        item: fields.get("item", stripped(1, 120)).ok()?.required().ok()?,
        coefficient: fields.get("coefficient", finite).ok()?.required().ok()?,
        base: fields.get("base_index", finite).ok()?.optional(),
        current: fields.get("current_index", finite).ok()?.optional(),
        series: fields.get("index_series_id", id).ok()?.optional(),
    })
}

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            regime: fields.get("regime", stripped(1, 60))?.required()?,
            value: fields.get("value_subject", finite)?.required()?,
            items: fields.get("coefficients", list(1, 50, weighed))?.required()?,
            base_period: fields.get("base_period", month)?.optional(),
            current_period: fields.get("current_period", month)?.optional(),
            portion: fields.get("non_adjustable_portion", finite)?.optional(),
        })
    }
}

/// An index nobody sent, from its series.
async fn published(db: &mut PgConnection, series: Option<&str>, period: &str) -> Result<Num, Stop> {
    let series = series.ok_or(INVALID)?;
    sqlx::query_scalar("SELECT factor::text FROM oe_price_index_point WHERE series_id = $1 AND period = $2")
        .bind(series)
        .bind(period)
        .fetch_optional(db)
        .await
        .map_err(failed)?
        .ok_or(INVALID)
}

async fn indices(db: &mut PgConnection, asked: &Asked) -> Result<Vec<(Num, Num)>, Stop> {
    let mut found = Vec::with_capacity(asked.items.len());
    for row in &asked.items {
        found.push(if let (Some(base), Some(current)) = (row.base, row.current) {
            (base, current)
        } else {
            let (Some(first), Some(last)) = (&asked.base_period, &asked.current_period) else { return Err(INVALID) };
            let series = row.series.as_deref();
            let base = match row.base {
                Some(base) => base,
                None => published(&mut *db, series, first).await?,
            };
            let current = match row.current {
                Some(current) => current,
                None => published(&mut *db, series, last).await?,
            };
            (base, current)
        });
    }
    Ok(found)
}

#[derive(Serialize)]
struct Item<'a> {
    item: &'a str,
    coefficient: Num,
    base_index: Num,
    current_index: Num,
    change: Num,
    amount: Num,
}

#[derive(Serialize)]
struct Settlement<'a> {
    regime: &'a str,
    value_subject: Num,
    fixed_portion: Num,
    items: Vec<Item<'a>>,
    total: Num,
}

/// `quantize(Decimal("0.001"), ROUND_CEILING)`.
fn raised(value: Num) -> Result<Num, Stop> {
    let cut = value.round_down(3)?;
    if value.is_positive() && cut.compare(value)?.is_lt() { cut.plus(Num::new(1, 3)) } else { Ok(cut) }
}

fn settle<'a>(asked: &'a Asked, indices: &[(Num, Num)]) -> Result<Settlement<'a>, Stop> {
    let regime = REGIMES.iter().find(|regime| regime.code == asked.regime).ok_or(INVALID)?;
    let (mut seen, mut weights) = (HashSet::new(), Num::ZERO);
    for row in &asked.items {
        let allowed =
            !row.coefficient.is_negative() && !(regime.weights == Weights::BelowOne && row.coefficient.is_zero());
        if !allowed || !seen.insert(row.item.to_lowercase()) {
            return Err(INVALID);
        }
        weights = weights.plus(row.coefficient)?;
    }
    let sum = weights.compare(Num::ONE)?;
    let fits = match regime.weights {
        Weights::BelowOne => sum.is_lt(),
        Weights::UpToOne => sum.is_le(),
        Weights::One => sum.is_eq(),
    };
    let portion = asked.portion.or(regime.portion);
    let outside = match portion {
        Some(portion) => portion.is_negative() || portion.compare(Num::ONE)?.is_ge(),
        None => false,
    };
    if !fits || outside {
        return Err(INVALID);
    }
    let scale = portion.map_or(Ok(Num::ONE), |portion| Num::ONE.minus(portion))?;
    let (mut items, mut sum, mut moved) = (Vec::with_capacity(indices.len()), Num::ZERO, Num::ZERO);
    for (row, (base, current)) in asked.items.iter().zip(indices) {
        if !base.is_positive() {
            return Err(INVALID);
        }
        let change = current.minus(*base)?.over(*base)?;
        let amount = asked.value.times(scale)?.times(row.coefficient)?.times(change)?.round(2)?;
        sum = sum.plus(amount)?;
        moved = moved.plus(row.coefficient.times(change)?)?;
        items.push(Item {
            item: &row.item,
            coefficient: row.coefficient,
            base_index: *base,
            current_index: *current,
            change,
            amount,
        });
    }
    let (fixed_portion, total) = if regime.rounded {
        let coefficient = raised(Num::ONE.plus(moved)?)?;
        (Num::ONE.minus(weights)?, asked.value.times(coefficient.minus(Num::ONE)?)?.round(2)?)
    } else {
        (Num::ONE.minus(scale.times(weights)?)?, sum)
    };
    Ok(Settlement { regime: regime.code, value_subject: asked.value, fixed_portion, items, total })
}

/// A POST that changes nothing.
async fn compute(_: Ctx, _: Principal, asked: Asked, mut change: Change) -> Result<Written, Stop> {
    let indices = indices(change.db(), &asked).await?;
    let reply = Reply::json(&settle(&asked, &indices)?)?;
    Ok(change.done(reply, History::Silent("Python writes nothing here"), Events::Silent("and publishes nothing")))
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn settled(regime: &str, value: &str, rows: &[(&str, &str, &str)]) -> Result<Value, Stop> {
        let num = |text: &str| amount(&json!(text)).unwrap();
        let items = rows
            .iter()
            .enumerate()
            .map(|(at, (coefficient, base, current))| Weighed {
                item: format!("item {at}"),
                coefficient: num(coefficient),
                base: Some(num(base)),
                current: Some(num(current)),
                series: None,
            })
            .collect::<Vec<_>>();
        let indices: Vec<_> = items.iter().map(|row| (row.base.unwrap(), row.current.unwrap())).collect();
        let (regime, value) = (regime.to_owned(), num(value));
        let asked = Asked { regime, value, items, base_period: None, current_period: None, portion: None };
        settle(&asked, &indices).map(|settlement| serde_json::to_value(settlement).unwrap())
    }

    #[test]
    fn a_settlement_is_rounded_as_python_rounds_it() {
        let rows = [("0.30", "100", "130.5"), ("0.4", "3", "2")];
        let found = settled("eg_law182_art97", "1000000.50", &rows).unwrap();
        assert_eq!((&found["fixed_portion"], &found["total"]), (&json!("0.30"), &json!("-41833.35")));
        assert_eq!(found["items"][0]["change"], "0.305");
        assert_eq!(found["items"][1]["change"], "-0.3333333333333333333333333333");
        assert_eq!(found["items"][1]["amount"], "-133333.40");
    }

    #[test]
    fn a_rounded_sum_goes_up_in_both_directions() {
        let total = |current| {
            settled("fr_ccag_travaux_2021_art_10_5", "2000", &[("0.85", "110.2", current)]).unwrap()["total"].clone()
        };
        assert_eq!((total("113.7"), total("100")), (json!("54.00"), json!("-156.00")));
    }

    #[test]
    fn a_part_of_the_value_may_stand_still() {
        let rows = [("0.25", "1.50", "1.50"), ("0.75", "7", "6.999")];
        let found = settled("za_cpap_haylett", "777.77", &rows).unwrap();
        assert_eq!((&found["fixed_portion"], &found["total"]), (&json!("0.1500"), &json!("-0.07")));
        assert_eq!((&found["items"][0]["change"], &found["items"][0]["amount"]), (&json!("0"), &json!("0.00")));
    }

    #[test]
    fn weights_that_break_the_rule_are_for_python() {
        for (regime, weight) in
            [("eg_law182_art97", "1"), ("eg_law182_art97", "0"), ("za_cpap_haylett", "0.9"), ("none", "0.5")]
        {
            assert!(settled(regime, "1", &[(weight, "1", "2")]).is_err());
        }
        assert!(settled("contract_indexation", "1", &[("0.5", "0", "2")]).is_err());
    }
}
