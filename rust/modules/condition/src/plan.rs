//! The maintenance plan: the approved actions in year buckets over a horizon, with the cost of today,
//! the cost with inflation and the present value of all of it.

use std::collections::{BTreeMap, BTreeSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    num::Num,
    stored::{Id, failed},
};
use serde::Serialize;

use crate::MOST;

const CENTS: u32 = 2;
/// The decimals a power keeps when Python's 28 digits are too many to go on with here.
const KEPT: u32 = 18;
/// More than what a power loses that way.
const LOSS: Num = Num::new(1, 17);
const CLOSE: Stop = Stop::Forward("an amount too close to half a cent for the digits kept here");

pub(crate) struct Asked<'a> {
    start: Option<i64>,
    horizon: i64,
    inflation: Option<Num>,
    series: Option<&'a str>,
    discount: Num,
    proposed: bool,
    area: Option<&'a str>,
    asset: Option<&'a str>,
}

/// A rate up to 1, from -0.5 on if it may be `below` zero, written with digits and a point.
fn rate(ctx: &Ctx, name: &str, below: bool) -> Result<Option<Num>, Stop> {
    let Some(text) = ctx.query(name) else { return Ok(None) };
    let bare = if below { text.strip_prefix('-').unwrap_or(text) } else { text };
    let plain = bare.len() <= 12
        && bare.starts_with(|c: char| c.is_ascii_digit())
        && !bare.ends_with('.')
        && bare.chars().all(|c| c == '.' || c.is_ascii_digit());
    let number = if plain { Num::read(text)? } else { None };
    let least = if below { Num::ZERO.minus(Num::new(5, 1))? } else { Num::ZERO };
    match number {
        Some(number) if number.compare(least)?.is_ge() && number.compare(Num::ONE)?.is_le() => Ok(Some(number)),
        _ => Err(Stop::Forward("a rate that Python may refuse")),
    }
}

pub(crate) fn asked(ctx: &Ctx) -> Result<Asked<'_>, Stop> {
    let some = |name, longest| ask::text(ctx, name, 0, longest).map(|text| text.filter(|text| !text.is_empty()));
    Ok(Asked {
        start: ask::whole(ctx, "start_year", 1900, 2300)?,
        horizon: ask::whole(ctx, "horizon_years", 1, 100)?.unwrap_or(10),
        inflation: rate(ctx, "inflation_rate", true)?,
        series: ask::id(ctx, "index_series_id")?,
        discount: rate(ctx, "discount_rate", false)?.unwrap_or_default(),
        proposed: ask::flag(ctx, "include_proposed")?.unwrap_or_default(),
        area: some("area", 255)?,
        asset: some("asset_ref", 100)?,
    })
}

#[derive(Clone, Serialize, sqlx::FromRow)]
struct Action {
    id: Id,
    asset_ref: Option<String>,
    element_name: String,
    area: Option<String>,
    action_type: String,
    description: String,
    status: String,
    priority: i32,
    first_year: i32,
    interval_years: Option<i32>,
    quantity: Option<Num>,
    unit: Option<String>,
    unit_cost: Option<Num>,
    currency: Option<String>,
}

#[derive(Serialize)]
struct Item {
    #[serde(flatten)]
    action: Action,
    year: i64,
    cost: Num,
    cost_inflated: Num,
}

#[derive(Serialize)]
struct Year {
    year: i64,
    cost: Num,
    cost_inflated: Num,
    items: Vec<Item>,
}

#[derive(Serialize)]
struct Totals {
    cost: Num,
    cost_inflated: Num,
    present_value: Num,
    annual_equivalent: Num,
    unpriced_actions: usize,
}

#[derive(Serialize)]
struct Plan {
    start_year: i64,
    horizon_years: i64,
    inflation_rate: Num,
    discount_rate: Num,
    years: Vec<Year>,
    totals: Totals,
    by_asset: BTreeMap<String, Num>,
    inflation_source: &'static str,
    currencies: BTreeSet<String>,
}

/// `(1 + rate) ** years`, and whether no digit is lost.
fn growth(rate: Num, years: i64) -> Result<(Num, bool), Stop> {
    let step = Num::ONE.plus(rate)?;
    let (mut factor, mut exact) = (Num::ONE, true);
    for _ in 0..years {
        let next = factor.times(step)?;
        exact &= next.places() == factor.places() + step.places();
        factor = next;
    }
    Ok((factor, exact))
}

fn shortened(factor: Num) -> Result<Num, Stop> {
    if factor.places() > KEPT { factor.round_even(KEPT) } else { Ok(factor) }
}

/// Cents of a value that may be wrong by `slack`, if that makes no difference.
fn settled(value: Num, slack: Num) -> Result<Num, Stop> {
    let (low, high) = (value.minus(slack)?.round(CENTS)?, value.plus(slack)?.round(CENTS)?);
    if low.compare(high)?.is_eq() { Ok(high) } else { Err(CLOSE) }
}

fn inflated(base: Num, rate: Num, years: i64) -> Result<Num, Stop> {
    if years == 0 || rate.is_zero() || base.is_zero() {
        return base.round(CENTS);
    }
    let (factor, exact) = growth(rate, years)?;
    if exact && let Ok(product) = base.times(factor) {
        return product.round(CENTS);
    }
    settled(base.times(shortened(factor)?)?, base.abs().times(LOSS)?)
}

/// The sum of discounted costs with what it may be wrong by.
#[derive(Default)]
struct Present {
    sum: Num,
    slack: Num,
}

impl Present {
    fn add(&mut self, cost: Num, rate: Num, years: i64) -> Result<(), Stop> {
        if years == 0 || rate.is_zero() || cost.is_zero() {
            self.sum = self.sum.plus(cost)?;
            return Ok(());
        }
        let value = cost.over(shortened(growth(rate, years)?.0)?)?;
        self.sum = self.sum.plus(if value.places() > KEPT { value.round_even(KEPT)? } else { value })?;
        self.slack = self.slack.plus(cost.abs().times(LOSS)?)?.plus(LOSS)?;
        Ok(())
    }

    fn cents(&self) -> Result<Num, Stop> {
        if self.slack.is_zero() { self.sum.round(CENTS) } else { settled(self.sum, self.slack) }
    }
}

/// The years of the plan an action falls into. One-off work that is overdue lands in the first.
fn occurrences(first: i64, interval: i64, start: i64, end: i64) -> Vec<i64> {
    if interval <= 0 {
        return if first > end { Vec::new() } else { vec![first.max(start)] };
    }
    let mut year = first;
    if year < start {
        year += (start - year + interval - 1) / interval * interval;
    }
    let mut years = Vec::new();
    while year <= end {
        years.push(year);
        year += interval;
    }
    years
}

fn build(actions: Vec<Action>, start: i64, asked: &Asked) -> Result<Plan, Stop> {
    let (rate, discount) = (asked.inflation.unwrap_or_default(), asked.discount);
    let nothing = Num::new(0, CENTS);
    let mut years: Vec<Year> = (start..start + asked.horizon)
        .map(|year| Year { year, cost: nothing, cost_inflated: nothing, items: Vec::new() })
        .collect();
    let mut by_asset: BTreeMap<String, Num> = BTreeMap::new();
    let (mut unpriced, mut present) = (0, Present::default());
    let currencies =
        actions.iter().filter_map(|action| action.currency.clone()).filter(|currency| !currency.is_empty()).collect();
    for action in actions {
        let quantity = action.quantity.filter(|quantity| !quantity.is_zero()).unwrap_or(Num::ONE);
        let base = match action.unit_cost {
            Some(cost) => quantity.times(cost)?.round(CENTS)?,
            None => {
                unpriced += 1;
                Num::ZERO
            }
        };
        let first = if action.first_year == 0 { start } else { action.first_year.into() };
        let end = start + asked.horizon - 1;
        let named = action.asset_ref.as_ref().filter(|name| !name.is_empty()).unwrap_or(&action.element_name).clone();
        for year in occurrences(first, action.interval_years.unwrap_or_default().into(), start, end) {
            let offset = year - start;
            let cost_inflated = inflated(base, rate, offset)?;
            present.add(cost_inflated, discount, offset)?;
            if !named.is_empty() {
                let sum = by_asset.entry(named.clone()).or_insert(nothing);
                *sum = sum.plus(cost_inflated)?;
            }
            let at = usize::try_from(offset).map_err(|_| Stop::Forward("a year before the plan"))?;
            let bucket = &mut years[at];
            bucket.cost = bucket.cost.plus(base)?;
            bucket.cost_inflated = bucket.cost_inflated.plus(cost_inflated)?;
            bucket.items.push(Item { action: action.clone(), year, cost: base, cost_inflated });
        }
    }
    let mut totals = Totals {
        cost: nothing,
        cost_inflated: nothing,
        present_value: present.cents()?,
        annual_equivalent: nothing,
        unpriced_actions: unpriced,
    };
    for year in &years {
        totals.cost = totals.cost.plus(year.cost)?;
        totals.cost_inflated = totals.cost_inflated.plus(year.cost_inflated)?;
    }
    let span = Num::new(asked.horizon.unsigned_abs().into(), 0);
    totals.annual_equivalent = totals.cost_inflated.over(span)?.round(CENTS)?;
    let bare = |rate: Num| if rate.is_zero() { Num::ZERO } else { rate };
    Ok(Plan {
        start_year: start,
        horizon_years: asked.horizon,
        inflation_rate: bare(rate),
        discount_rate: bare(discount),
        years,
        totals,
        by_asset,
        inflation_source: if asked.inflation.is_some() { "explicit" } else { "none" },
        currencies,
    })
}

pub(crate) async fn read(ctx: Ctx, _: Principal) -> Outcome {
    let asked = asked(&ctx)?;
    if asked.inflation.is_none() && asked.series.is_some() {
        return Err(Stop::Forward("a rate from a price index, which is a float to the power of another"));
    }
    let actions: Vec<Action> = sqlx::query_as(
        "SELECT t.id, t.asset_ref, t.element_name, t.area, t.action_type, t.description, t.status, t.priority, \
         t.first_year, t.interval_years, t.quantity::text AS quantity, t.unit, t.unit_cost::text AS unit_cost, \
         t.currency FROM oe_condition_action t WHERE t.project_id = $1 \
         AND (t.status = 'approved' OR $2::bool AND t.status = 'proposed') \
         AND ($3::text IS NULL OR t.area = $3) AND ($4::text IS NULL OR t.asset_ref = $4) \
         ORDER BY t.first_year, t.priority LIMIT $5",
    )
    .bind(ctx.project()?)
    .bind(asked.proposed)
    .bind(asked.area)
    .bind(asked.asset)
    .bind(MOST)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let start = match asked.start {
        Some(year) => year,
        None => sqlx::query_scalar("SELECT extract(year FROM now() AT TIME ZONE 'UTC')::int8")
            .fetch_one(&ctx.pool)
            .await
            .map_err(failed)?,
    };
    Reply::json(&build(actions, start, &asked)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn text(number: Result<Num, Stop>) -> Option<String> {
        number.ok().map(|number| number.to_string())
    }

    #[test]
    fn work_falls_into_its_years() {
        assert_eq!(occurrences(2020, 0, 2026, 2030), [2026]);
        assert!(occurrences(2031, 0, 2026, 2030).is_empty());
        assert_eq!(occurrences(2020, 4, 2026, 2035), [2028, 2032]);
        assert_eq!(occurrences(2026, 4, 2026, 2030), [2026, 2030]);
    }

    #[test]
    fn costs_grow_to_the_cent() {
        // Exact, a half cent goes up; then a power with more digits than are kept.
        assert_eq!(text(inflated(Num::new(1, 2), Num::new(5, 1), 1)), Some("0.02".into()));
        assert_eq!(text(inflated(Num::new(100_000, 2), Num::new(35, 3), 30)), Some("2806.79".into()));
    }

    #[test]
    fn a_present_value_of_one_year() {
        let mut present = Present::default();
        assert!(present.add(Num::new(10_500, 2), Num::new(5, 2), 1).is_ok());
        assert_eq!(text(present.cents()), Some("100.00".into()));
    }
}
