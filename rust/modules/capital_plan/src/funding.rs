//! The figures of one scenario and a suggestion of what to fund, each with the findings of the `capital_plan` rules,
//! whose words are in the code of `validators.py`.

use std::{
    cmp::Reverse,
    collections::{BTreeMap, HashMap},
};

use oe_core::{
    Change, Ctx, Events, History, Outcome, Principal, Reply, Severity, Stop, Written, num::Num, stored::failed,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::compare::{CENTS, Row, Years, add, draws, funds, rows};

const NOTHING: Num = Num::new(0, CENTS);

#[derive(FromRow)]
struct Plan {
    id: String,
    currency: String,
    start_year: i32,
    horizon_years: i32,
    baselines: i64,
}

impl Plan {
    fn years(&self) -> std::ops::Range<i32> {
        self.start_year..self.start_year.saturating_add(self.horizon_years)
    }
}

/// An item with what it costs in each year.
struct Costed {
    row: Row,
    spend: Years,
}

struct Scenario {
    plan: Plan,
    funds: Years,
    /// The items the reader sees.
    items: Vec<Costed>,
    /// Those of projects the reader cannot open.
    hidden: Vec<Costed>,
}

fn demand<'a>(items: impl IntoIterator<Item = &'a Costed>) -> Result<Years, Stop> {
    let mut years = Years::new();
    for item in items.into_iter().filter(|item| draws(&item.row.status)) {
        for (year, amount) in &item.spend {
            add(&mut years, *year, *amount)?;
        }
    }
    Ok(years)
}

fn of(years: &Years, year: i32) -> Num {
    years.get(&year).copied().unwrap_or(NOTHING)
}

/// The sum of what lies outside the years of the plan.
fn outside(years: &Years, plan: &Plan) -> Result<Num, Stop> {
    years
        .iter()
        .filter(|(year, _)| !plan.years().contains(year))
        .try_fold(NOTHING, |sum, (_, amount)| sum.plus(*amount))
}

#[derive(Serialize)]
struct Finding {
    rule_id: &'static str,
    severity: Severity,
    message: String,
    element_ref: Option<String>,
    details: Value,
}

#[derive(Default)]
struct Findings(Vec<Finding>);

impl Findings {
    fn tell(&mut self, rule: &'static str, severity: Severity, element: Option<&str>, message: String, details: Value) {
        self.0.push(Finding { rule_id: rule, severity, message, element_ref: element.map(str::to_owned), details });
    }
}

impl Scenario {
    /// Every rule in the order of its name.
    fn findings(&self) -> Result<Vec<Finding>, Stop> {
        let mut found = Findings::default();
        self.links(&mut found);
        for item in &self.items {
            if let Some(year) = item.spend.keys().find(|year| !self.plan.years().contains(year)) {
                let title = &item.row.title;
                let message = format!("{title}: spend in {year} is outside the plan horizon");
                let details = json!({ "title": title, "year": year });
                found.tell("cp.item_within_horizon", Severity::Warning, Some(&item.row.id), message, details);
            }
        }
        for item in &self.items {
            if !item.row.total_cost.round(CENTS)?.is_positive() {
                let title = &item.row.title;
                let message = format!("{title}: no cost entered");
                let details = json!({ "title": title });
                found.tell("cp.item_without_cost", Severity::Warning, Some(&item.row.id), message, details);
            }
        }
        for year in self.plan.years().filter(|year| !self.funds.contains_key(year)) {
            let (named, message) = (year.to_string(), format!("{year}: no envelope defined"));
            let details = json!({ "year": year });
            found.tell("cp.no_envelope_for_year", Severity::Warning, Some(&named), message, details);
        }
        self.phasing(&mut found)?;
        let count = self.plan.baselines;
        if count > 1 {
            let message = format!("{count} baseline scenarios, expected one");
            found.tell("cp.single_baseline", Severity::Error, None, message, json!({ "count": count }));
        }
        let demand = demand(self.items.iter().chain(&self.hidden))?;
        for year in self.plan.years() {
            let (Some(fund), wanted) = (self.funds.get(&year), of(&demand, year)) else { continue };
            if wanted.compare(*fund)?.is_gt() {
                let over = wanted.minus(*fund)?;
                let message = format!("{year}: demand exceeds the envelope by {over}");
                let details = json!({ "year": year, "demand": wanted, "envelope": fund, "over": over });
                found.tell("cp.year_over_envelope", Severity::Error, Some(&year.to_string()), message, details);
            }
        }
        Ok(found.0)
    }

    /// What the projects of the items say about them.
    fn links(&self, found: &mut Findings) {
        let ours = self.plan.currency.to_uppercase();
        for Costed { row, .. } in &self.items {
            let theirs = row.currency.as_deref().unwrap_or_default().to_uppercase();
            if !theirs.is_empty() && !ours.is_empty() && theirs != ours {
                let message = format!("{}: project is in {theirs}, plan is in {ours}", row.title);
                let details = json!({ "title": row.title, "project": theirs, "plan": ours });
                found.tell("cp.currency_mismatch_with_project", Severity::Warning, Some(&row.id), message, details);
            }
        }
        let mut seen: HashMap<&str, &str> = HashMap::new();
        for Costed { row, .. } in &self.items {
            let Some(project) = row.project_id.as_deref() else { continue };
            if let Some(other) = seen.get(project) {
                let message = format!("{}: project already listed as {other}", row.title);
                let details = json!({ "title": row.title, "other": other });
                found.tell("cp.duplicate_project_in_scenario", Severity::Error, Some(&row.id), message, details);
            } else {
                seen.insert(project, &row.title);
            }
        }
    }

    fn phasing(&self, found: &mut Findings) -> Result<(), Stop> {
        let mut sums = Findings::default();
        for Costed { row, .. } in &self.items {
            let fractions = row.fractions()?;
            if fractions.is_empty() {
                continue;
            }
            let (values, title) = (fractions.len(), &row.title);
            let duration = if row.duration_years == 0 { 1 } else { row.duration_years };
            if usize::try_from(duration).ok() != Some(values) {
                let message = format!("{title}: {values} phasing values for {duration} years");
                let details = json!({ "title": title, "values": values, "duration": duration });
                let rule = "cp.phasing_length_matches_duration";
                found.tell(rule, Severity::Error, Some(&row.id), message, details);
            }
            let total = fractions.into_iter().try_fold(Num::ZERO, Num::plus)?;
            if total.minus(Num::ONE)?.abs().compare(Num::new(1, 4))?.is_gt() {
                let message = format!("{title}: phasing adds up to {total}, not 1");
                let details = json!({ "title": title, "total": total });
                sums.tell("cp.phasing_sums_to_one", Severity::Error, Some(&row.id), message, details);
            }
        }
        found.0.append(&mut sums.0);
        Ok(())
    }

    fn figures(&self) -> Result<Summary<'_>, Stop> {
        let (hidden, shown) = (demand(&self.hidden)?, demand(&self.items)?);
        let (mut rows, mut cumulative) = (Vec::new(), NOTHING);
        let (mut demand, mut envelope) = (NOTHING, NOTHING);
        for year in self.plan.years() {
            let (restricted, fund) = (of(&hidden, year), of(&self.funds, year));
            let wanted = restricted.plus(of(&shown, year))?;
            let gap = fund.minus(wanted)?;
            cumulative = cumulative.plus(gap)?;
            demand = demand.plus(wanted)?;
            envelope = envelope.plus(fund)?;
            rows.push(Year {
                year,
                demand: wanted,
                restricted_demand: restricted,
                envelope: fund,
                gap,
                cumulative_gap: cumulative,
            });
        }
        let spent = |item: &Costed| -> Result<Spent, Stop> {
            Ok(Spent {
                id: item.row.id.clone(),
                spend: self.plan.years().map(|year| (year, of(&item.spend, year))).collect(),
                outside_horizon: outside(&item.spend, &self.plan)?,
            })
        };
        Ok(Summary {
            years: self.plan.years().collect(),
            rows,
            items: self.items.iter().map(spent).collect::<Result<_, Stop>>()?,
            totals: Totals {
                demand,
                envelope,
                gap: envelope.minus(demand)?,
                beyond_horizon: outside(&hidden, &self.plan)?.plus(outside(&shown, &self.plan)?)?,
            },
            unfunded: self
                .items
                .iter()
                .filter(|item| item.row.status == "proposed")
                .map(|item| item.row.id.as_str())
                .collect(),
            findings: self.findings()?,
        })
    }

    /// Priority first, then the better score, then the smaller cost. What is hidden and funded is taken off the
    /// envelopes before; what is hidden and waits competes in silence.
    fn suggested(&self) -> Result<Vec<Suggestion<'_>>, Stop> {
        let committed = demand(self.hidden.iter().filter(|item| item.row.status == "funded"))?;
        let mut left = Years::new();
        for (year, amount) in &self.funds {
            let rest = amount.minus(of(&committed, *year))?;
            left.insert(*year, if rest.is_negative() { NOTHING } else { rest });
        }
        let seen = self.items.iter().filter(|item| draws(&item.row.status)).map(|item| (item, true));
        let silent = self.hidden.iter().filter(|item| item.row.status == "proposed").map(|item| (item, false));
        let mut queue: Vec<(&Costed, bool)> = seen.chain(silent).collect();
        let mut trouble = Ok(());
        queue.sort_by(|(a, _), (b, _)| {
            let rank = |row: &Row| (if row.priority == 0 { 3 } else { row.priority }, Reverse(row.score.unwrap_or(-1)));
            let cost = a.row.total_cost.compare(b.row.total_cost).unwrap_or_else(|stop| {
                trouble = Err(stop);
                std::cmp::Ordering::Equal
            });
            rank(&a.row).cmp(&rank(&b.row)).then(cost).then_with(|| a.row.id.cmp(&b.row.id))
        });
        trouble?;
        let mut out = Vec::new();
        for (item, told) in queue {
            let (status, confidence, reason) = fund(item, &mut left)?;
            if told {
                let changed = status != item.row.status;
                out.push(Suggestion { id: &item.row.id, status, confidence, reason, changed });
            }
        }
        Ok(out)
    }
}

/// Take an item from what is left of the envelopes, when it fits in every year.
fn fund(item: &Costed, left: &mut Years) -> Result<(&'static str, f64, String), Stop> {
    for (year, amount) in &item.spend {
        if amount.compare(of(left, *year))?.is_gt() {
            return Ok(("proposed", 0.8, format!("exceeds envelope in {year}")));
        }
    }
    let mut tight = false;
    for (year, amount) in &item.spend {
        let before = of(left, *year);
        let after = before.minus(*amount)?;
        tight |= !before.is_zero() && after.times(Num::new(10, 0))?.compare(before)?.is_lt();
        left.insert(*year, after);
    }
    Ok(if item.row.total_cost.round(CENTS)?.is_positive() {
        ("funded", if tight { 0.7 } else { 0.9 }, "fits the envelope in every year".to_owned())
    } else {
        ("funded", 0.5, "no cost entered".to_owned())
    })
}

#[derive(Serialize)]
struct Year {
    year: i32,
    demand: Num,
    restricted_demand: Num,
    envelope: Num,
    gap: Num,
    cumulative_gap: Num,
}

#[derive(Serialize)]
struct Spent {
    id: String,
    spend: BTreeMap<i32, Num>,
    outside_horizon: Num,
}

#[derive(Serialize)]
struct Totals {
    demand: Num,
    envelope: Num,
    gap: Num,
    beyond_horizon: Num,
}

#[derive(Serialize)]
struct Summary<'a> {
    years: Vec<i32>,
    rows: Vec<Year>,
    items: Vec<Spent>,
    totals: Totals,
    unfunded: Vec<&'a str>,
    findings: Vec<Finding>,
}

#[derive(Serialize)]
struct Suggestion<'a> {
    id: &'a str,
    status: &'static str,
    confidence: f64,
    reason: String,
    changed: bool,
}

#[derive(Serialize)]
struct Advice<'a> {
    items: Vec<Suggestion<'a>>,
    findings: Vec<Finding>,
}

async fn scenario(ctx: &Ctx, user: &Principal) -> Result<Scenario, Stop> {
    let id = ctx.id("scenario_id")?;
    let plan: Option<Plan> = sqlx::query_as(
        "SELECT p.id::text AS id, p.currency, p.start_year, p.horizon_years, \
         (SELECT count(*) FROM oe_capital_plan_scenario b WHERE b.plan_id = p.id AND b.is_baseline) AS baselines \
         FROM oe_capital_plan_scenario s JOIN oe_capital_plan p ON p.id = s.plan_id WHERE s.id = $1",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let plan = plan.ok_or(Stop::Forward("no such scenario"))?;
    ctx.state.runs_as_shipped("capital_plan")?;
    let funds = funds(ctx, &plan.id).await?;
    let (mut items, mut hidden) = (Vec::new(), Vec::new());
    for row in rows(ctx, user, id).await? {
        let spend = row.spend()?.into_iter().collect();
        let side = if row.visible { &mut items } else { &mut hidden };
        side.push(Costed { row, spend });
    }
    Ok(Scenario { plan, funds, items, hidden })
}

pub(crate) async fn summary(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&scenario(&ctx, &user).await?.figures()?)
}

pub(crate) async fn suggest(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let scenario = scenario(&ctx, &user).await?;
    let reply = Reply::json(&Advice { items: scenario.suggested()?, findings: scenario.findings()? })?;
    let why = "a suggestion saves nothing";
    Ok(change.done(reply, History::Silent(why), Events::Silent(why)))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn item(id: &str, priority: i32, cost: u128, visible: bool) -> Costed {
        let row = Row {
            id: id.to_owned(),
            project_id: None,
            title: id.to_owned(),
            priority,
            score: None,
            currency: None,
            start_year: 2027,
            duration_years: 1,
            total_cost: Num::new(cost, 2),
            phasing: None,
            status: "proposed".to_owned(),
            visible,
        };
        let spend = row.spend().unwrap().into_iter().collect();
        Costed { row, spend }
    }

    #[test]
    fn a_hidden_item_competes_in_silence() {
        let scenario = Scenario {
            plan: Plan {
                id: String::new(),
                currency: "EUR".to_owned(),
                start_year: 2027,
                horizon_years: 1,
                baselines: 1,
            },
            funds: Years::from([(2027, Num::new(10_000, 2))]),
            items: vec![item("late", 3, 4_000, true), item("small", 3, 1_000, true), item("free", 4, 0, true)],
            hidden: vec![item("first", 1, 7_000, false)],
        };
        let said: Vec<_> =
            scenario.suggested().unwrap().into_iter().map(|one| (one.id, one.status, one.reason)).collect();
        assert_eq!(said[0], ("small", "funded", "fits the envelope in every year".to_owned()));
        assert_eq!(said[1], ("late", "proposed", "exceeds envelope in 2027".to_owned()));
        assert_eq!(said[2], ("free", "funded", "no cost entered".to_owned()));
        let figures = scenario.figures().unwrap();
        assert_eq!(figures.rows[0].gap.to_string(), "-20.00");
        assert_eq!(
            figures.findings.iter().map(|one| one.rule_id).collect::<Vec<_>>(),
            ["cp.item_without_cost", "cp.year_over_envelope"]
        );
    }
}
