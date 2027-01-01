//! Two scenarios of a plan beside each other: the demand and the gap of every year, and the items
//! that are new, gone, of another status or of another start.

use std::collections::BTreeMap;

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, ask, json, num::Num, stored::failed};
use serde::Serialize;
use sqlx::FromRow;

use crate::{plan, seen_as};

pub(crate) const CENTS: u32 = 2;

#[derive(FromRow)]
pub(crate) struct Row {
    pub(crate) id: String,
    pub(crate) project_id: Option<String>,
    pub(crate) title: String,
    pub(crate) priority: i32,
    pub(crate) score: Option<i32>,
    /// That of the project.
    pub(crate) currency: Option<String>,
    pub(crate) start_year: i32,
    pub(crate) duration_years: i32,
    pub(crate) total_cost: Num,
    pub(crate) phasing: Option<String>,
    pub(crate) status: String,
    pub(crate) visible: bool,
}

impl Row {
    /// What is the same work in both scenarios.
    fn key(&self) -> String {
        self.project_id.as_ref().map_or_else(|| format!("t:{}", self.title), |project| format!("p:{project}"))
    }

    /// The fractions as they are stored.
    pub(crate) fn fractions(&self) -> Result<Vec<Num>, Stop> {
        let stored = self.phasing.as_deref().filter(|text| text.trim() != "null");
        let texts = stored.map(json::texts).transpose()?.unwrap_or_default();
        texts.iter().map(|text| Num::read(text)?.ok_or(Stop::Forward("a stored fraction that is no number"))).collect()
    }

    /// `item_spend_by_year`: the last year takes what the rounding leaves.
    pub(crate) fn spend(&self) -> Result<Vec<(i32, Num)>, Stop> {
        let mut fractions = self.fractions()?;
        if fractions.is_empty() {
            let years = u32::try_from(self.duration_years).unwrap_or_default().max(1);
            let share = Num::ONE.over(Num::new(u128::from(years), 0))?;
            fractions = (0..years).map(|_| share).collect();
        }
        let total = self.total_cost.round(CENTS)?;
        let mut rest = total;
        let mut spend = Vec::with_capacity(fractions.len());
        let last = fractions.len() - 1;
        for (year, (place, fraction)) in (self.start_year..).zip(fractions.into_iter().enumerate()) {
            let part = if place == last { rest } else { total.times(fraction)?.round(CENTS)? };
            rest = rest.minus(part)?;
            spend.push((year, part));
        }
        Ok(spend)
    }
}

pub(crate) type Years = BTreeMap<i32, Num>;

pub(crate) fn add(years: &mut Years, year: i32, amount: Num) -> Result<(), Stop> {
    let sum = years.entry(year).or_insert(Num::new(0, CENTS));
    *sum = sum.plus(amount)?;
    Ok(())
}

/// Whether an item of this status takes from the envelope.
pub(crate) fn draws(status: &str) -> bool {
    ["proposed", "funded"].contains(&status)
}

/// What a scenario draws on the envelope in each year; a deferred item costs nothing.
fn demand(rows: &[Row]) -> Result<Years, Stop> {
    let mut years = Years::new();
    for row in rows.iter().filter(|row| draws(&row.status)) {
        for (year, amount) in row.spend()? {
            add(&mut years, year, amount)?;
        }
    }
    Ok(years)
}

#[derive(Serialize)]
struct Year {
    year: i32,
    demand_a: Num,
    demand_b: Num,
    delta_demand: Num,
    gap_a: Num,
    gap_b: Num,
    delta_gap: Num,
}

#[derive(Serialize)]
struct Changed<'a> {
    title: &'a str,
    change: &'static str,
    status_a: Option<&'a str>,
    status_b: Option<&'a str>,
    start_year_a: Option<i32>,
    start_year_b: Option<i32>,
}

#[derive(Serialize)]
struct Totals {
    delta_demand: Num,
    delta_gap: Num,
}

#[derive(Serialize)]
struct Comparison<'a> {
    years: Vec<Year>,
    changed_items: Vec<Changed<'a>>,
    totals: Totals,
}

fn changed<'a>(a: &'a [Row], b: &'a [Row]) -> Vec<Changed<'a>> {
    let mut pairs: BTreeMap<String, (Option<&Row>, Option<&Row>)> = BTreeMap::new();
    for row in a.iter().filter(|row| row.visible) {
        pairs.entry(row.key()).or_default().0 = Some(row);
    }
    for row in b.iter().filter(|row| row.visible) {
        pairs.entry(row.key()).or_default().1 = Some(row);
    }
    let alone = |row: &'a Row, change| Changed {
        title: &row.title,
        change,
        status_a: None,
        status_b: None,
        start_year_a: None,
        start_year_b: None,
    };
    pairs
        .into_values()
        .filter_map(|pair| match pair {
            (None, Some(row)) => Some(alone(row, "added")),
            (Some(row), None) => Some(alone(row, "removed")),
            (Some(old), Some(new)) if old.status != new.status || old.start_year != new.start_year => Some(Changed {
                title: &new.title,
                change: "changed",
                status_a: Some(&old.status),
                status_b: Some(&new.status),
                start_year_a: Some(old.start_year),
                start_year_b: Some(new.start_year),
            }),
            _ => None,
        })
        .collect()
}

fn compared<'a>(first: i32, horizon: i32, funds: &Years, a: &'a [Row], b: &'a [Row]) -> Result<Comparison<'a>, Stop> {
    let (of_a, of_b) = (demand(a)?, demand(b)?);
    let nothing = Num::new(0, CENTS);
    let mut totals = Totals { delta_demand: nothing, delta_gap: nothing };
    let mut years = Vec::new();
    for year in first..first.saturating_add(horizon) {
        let of = |years: &Years| years.get(&year).copied().unwrap_or(nothing);
        let (fund, demand_a, demand_b) = (of(funds), of(&of_a), of(&of_b));
        let (gap_a, gap_b) = (fund.minus(demand_a)?, fund.minus(demand_b)?);
        let (delta_demand, delta_gap) = (demand_b.minus(demand_a)?, gap_b.minus(gap_a)?);
        totals.delta_demand = totals.delta_demand.plus(delta_demand)?;
        totals.delta_gap = totals.delta_gap.plus(delta_gap)?;
        years.push(Year { year, demand_a, demand_b, delta_demand, gap_a, gap_b, delta_gap });
    }
    Ok(Comparison { years, changed_items: changed(a, b), totals })
}

/// What is there to spend in each year, from every source.
pub(crate) async fn funds(ctx: &Ctx, plan: &str) -> Result<Years, Stop> {
    let envelopes: Vec<(i32, Num)> =
        sqlx::query_as("SELECT year, amount::text FROM oe_capital_plan_envelope WHERE plan_id = $1")
            .bind(plan)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    let mut funds = Years::new();
    for (year, amount) in envelopes {
        add(&mut funds, year, amount.round(CENTS)?)?;
    }
    Ok(funds)
}

pub(crate) async fn rows(ctx: &Ctx, user: &Principal, scenario: &str) -> Result<Vec<Row>, Stop> {
    sqlx::query_as(concat!(
        "SELECT t.id::text AS id, t.project_id::text AS project_id, t.title, t.priority, t.score, \
         (SELECT j.currency FROM oe_projects_project j WHERE j.id = t.project_id) AS currency, t.start_year, t.duration_years, \
         t.total_cost::text AS total_cost, t.phasing_json::text AS phasing, t.status, ",
        seen_as!(),
        " AS visible FROM oe_capital_plan_item t WHERE t.scenario_id = $1 \
         ORDER BY t.priority, t.start_year, t.title, t.id"
    ))
    .bind(scenario)
    .bind(&user.id)
    .bind(user.is_admin())
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)
}

pub(crate) async fn read(ctx: Ctx, user: Principal) -> Outcome {
    let a = ask::required(ask::id(&ctx, "a")?)?;
    let b = ask::required(ask::id(&ctx, "b")?)?;
    let plan = plan(&ctx).await?;
    let id = ctx.id("plan_id")?;
    for scenario in [a, b] {
        let known: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_capital_plan_scenario WHERE id = $1 AND plan_id = $2)")
                .bind(scenario)
                .bind(id)
                .fetch_one(&ctx.pool)
                .await
                .map_err(failed)?;
        if !known {
            return Err(Stop::Forward("no such scenario of this plan"));
        }
    }
    let funds = funds(&ctx, id).await?;
    let (of_a, of_b) = (rows(&ctx, &user, a).await?, rows(&ctx, &user, b).await?);
    Reply::json(&compared(plan.start_year, plan.horizon_years, &funds, &of_a, &of_b)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn row(title: &str, start_year: i32, years: i32, cost: u128, phasing: &str, status: &str) -> Row {
        Row {
            id: String::new(),
            project_id: None,
            priority: 3,
            score: None,
            currency: None,
            title: title.to_owned(),
            start_year,
            duration_years: years,
            total_cost: Num::new(cost, 2),
            phasing: Some(phasing.to_owned()),
            status: status.to_owned(),
            visible: true,
        }
    }

    #[test]
    fn the_last_year_takes_the_rest() {
        let spend = |row: Row| row.spend().map(|years| years.iter().map(|(_, part)| part.to_string()).collect());
        let even: Result<Vec<String>, Stop> = spend(row("a", 2027, 3, 10_000, "[]", "proposed"));
        assert_eq!(even.ok(), Some(vec!["33.33".to_owned(), "33.33".to_owned(), "33.34".to_owned()]));
        let own: Result<Vec<String>, Stop> = spend(row("a", 2027, 1, 101, "[\"0.5\", \"0.5\"]", "proposed"));
        assert_eq!(own.ok(), Some(vec!["0.51".to_owned(), "0.50".to_owned()]));
    }

    #[test]
    fn a_deferred_item_costs_nothing_and_is_named() {
        let (a, b) = ([row("a", 2027, 1, 500, "[]", "funded")], [row("a", 2027, 1, 500, "[]", "deferred")]);
        let both = compared(2027, 2, &Years::from([(2027, Num::new(700, 2))]), &a, &b).unwrap();
        assert_eq!(both.years[0].gap_a.to_string(), "2.00");
        assert_eq!(both.totals.delta_demand.to_string(), "-5.00");
        assert_eq!(both.totals.delta_gap.to_string(), "5.00");
        assert_eq!(both.changed_items.len(), 1);
    }
}
