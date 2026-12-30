//! The value of the platform on a project and over all projects, currency by currency.

use std::{
    cell::Cell,
    cmp::Ordering,
    collections::{BTreeMap, HashMap},
};

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, num::Num, stored::Id};
use serde::Serialize;
use sqlx::FromRow;

use crate::{Factors, factors, hours};

/// The status of `$row` as it is compared.
macro_rules! status {
    ($row:literal) => {
        concat!("lower(btrim(", $row, ".status, E' \\t\\n\\r\\f\\v'))")
    };
}
pub(crate) use status;

/// The agreed changes. A change order that mirrors an agreed variation order is counted once.
const IMPACTS: &str = concat!(
    "SELECT x.project_id, x.currency, count(*) AS items, sum(x.cost)::text AS cost, sum(x.days)::bigint AS days FROM (",
    "SELECT v.project_id, COALESCE(v.currency, '') AS currency, COALESCE(v.final_cost_impact, 0) AS cost, ",
    "COALESCE(v.final_schedule_days, 0) AS days FROM oe_variations_order v WHERE v.project_id = ANY($1) AND ",
    status!("v"),
    " IN ('issued', 'in_progress', 'completed') ",
    "UNION ALL SELECT c.project_id, COALESCE(c.currency, ''), COALESCE(c.cost_impact, 0), ",
    "COALESCE(c.schedule_impact_days, 0) FROM oe_changeorders_order c WHERE c.project_id = ANY($1) AND ",
    status!("c"),
    " IN ('approved', 'executed') AND NOT EXISTS (SELECT 1 FROM oe_variations_order v ",
    "WHERE v.project_id = c.project_id AND v.id = c.metadata->>'variation_order_id' AND ",
    status!("v"),
    " IN ('issued', 'in_progress', 'completed'))) x GROUP BY 1, 2"
);

#[derive(FromRow)]
struct Impact {
    project_id: Id,
    currency: String,
    items: i64,
    cost: String,
    days: i64,
}

/// What was charged back, with every charge and its recovery held to what can be charged.
const RECOVERIES: &str = "SELECT y.project_id, y.currency, sum(y.charge)::text AS charged, \
     sum(y.recovered)::text AS recovered, \
     sum(CASE WHEN y.status IN ('waived', 'absorbed') THEN y.charge - y.recovered ELSE 0 END)::text AS absorbed \
     FROM (SELECT x.project_id, x.currency, x.status, x.charge, LEAST(GREATEST(x.recovered, 0), x.charge) AS recovered \
     FROM (SELECT b.project_id, COALESCE(b.currency, '') AS currency, b.status, \
     COALESCE(b.recovered_amount, 0) AS recovered, GREATEST(round(COALESCE(b.gross_amount, 0) * \
     LEAST(GREATEST(COALESCE(b.chargeable_pct, 1), 0), 1), 2), 0) AS charge \
     FROM oe_cost_recovery_back_charge b WHERE b.project_id = ANY($1)) x) y GROUP BY 1, 2";

#[derive(FromRow)]
struct Recovered {
    project_id: Id,
    currency: String,
    charged: String,
    recovered: String,
    absorbed: String,
}

/// The events of each project, which names it as their parent or as the entity itself.
const EVENTS: &str = "SELECT x.project_id, COALESCE(x.module, '') AS module, COALESCE(x.action, '') AS action, \
     count(*) AS events FROM (SELECT t.parent_entity_id AS project_id, t.module, t.action FROM oe_activity_log t \
     WHERE t.parent_entity_id = ANY($1) UNION ALL SELECT t.entity_id, t.module, t.action FROM oe_activity_log t \
     WHERE t.entity_id = ANY($1) AND t.parent_entity_id IS DISTINCT FROM t.entity_id) x GROUP BY 1, 2, 3";

#[derive(FromRow)]
struct Events {
    project_id: Id,
    module: String,
    action: String,
    events: i64,
}

/// Projects of the caller that are not archived, as `accessible_project_ids` lists them. `$1` is
/// the caller, `$2` whether they are an administrator.
const LIVE: &str = "SELECT j.id FROM oe_projects_project j WHERE j.status <> 'archived' AND ($2 OR j.owner_id = $1 \
     OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                 WHERE m.user_id = $1) \
     OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
        IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $1)) ORDER BY j.id";

pub(crate) async fn live_projects(ctx: &Ctx, user: &Principal) -> Result<Vec<String>, Stop> {
    Ok(sqlx::query_scalar(LIVE).bind(&user.id).bind(user.is_admin()).fetch_all(&ctx.pool).await?)
}

pub(crate) fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored amount that is no number"))
}

/// The share that came back, or `None` where nothing was charged.
pub(crate) fn rate(recovered: Num, charged: Num) -> Result<Option<Num>, Stop> {
    if !charged.is_positive() {
        return Ok(None);
    }
    let rate = recovered.over(charged)?;
    let held = if rate.is_negative() {
        Num::ZERO
    } else if rate.compare(Num::ONE)?.is_gt() {
        Num::ONE
    } else {
        rate
    };
    held.round(4).map(Some)
}

/// The largest amount first, equal ones by currency.
fn largest_first<T>(rows: &mut [T], amount: impl Fn(&T) -> Num, currency: impl Fn(&T) -> &str) -> Result<(), Stop> {
    let failed = Cell::new(false);
    rows.sort_by(|a, b| {
        let by_amount = amount(b).compare(amount(a)).unwrap_or_else(|_| {
            failed.set(true);
            Ordering::Equal
        });
        by_amount.then_with(|| currency(a).cmp(currency(b)))
    });
    if failed.get() { Err(Stop::Forward("amounts that are not compared here")) } else { Ok(()) }
}

/// What was charged back in one currency.
#[derive(Clone, Copy, Default)]
struct Back {
    items: i64,
    charged: Num,
    recovered: Num,
    absorbed: Num,
}

/// By project, then by currency.
type Backs = HashMap<String, BTreeMap<String, Back>>;

async fn backs(ctx: &Ctx, projects: &[String]) -> Result<Backs, Stop> {
    let rows: Vec<Recovered> = sqlx::query_as(RECOVERIES).bind(projects).fetch_all(&ctx.pool).await?;
    let mut found = Backs::new();
    for row in rows {
        let back = Back {
            items: 1,
            charged: number(&row.charged)?,
            recovered: number(&row.recovered)?,
            absorbed: number(&row.absorbed)?,
        };
        found.entry(row.project_id.0).or_default().insert(row.currency, back);
    }
    Ok(found)
}

/// The rate of the currency with the largest charge, by project.
pub(crate) async fn primary_rates(ctx: &Ctx, projects: &[String]) -> Result<HashMap<String, Num>, Stop> {
    let mut rates = HashMap::new();
    for (project, by_currency) in backs(ctx, projects).await? {
        let mut listed: Vec<_> = by_currency.into_iter().collect();
        largest_first(&mut listed, |(_, back)| back.charged, |(currency, _)| currency)?;
        if let Some((_, back)) = listed.first()
            && let Some(rate) = rate(back.recovered, back.charged)?
        {
            rates.insert(project, rate);
        }
    }
    Ok(rates)
}

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize)]
#[serde(rename_all = "lowercase")]
enum Confidence {
    None,
    Low,
    Medium,
    High,
}

impl Confidence {
    fn of(sample: i64) -> Self {
        match sample {
            ..1 => Self::None,
            1..3 => Self::Low,
            3..10 => Self::Medium,
            _ => Self::High,
        }
    }
}

#[derive(Serialize)]
struct Currency {
    currency: String,
    overrun_exposure_managed: Num,
    chargeable_total: Num,
    recovered_total: Num,
    absorbed_total: Num,
    recovery_rate: Option<Num>,
    schedule_days_managed: String,
    impact_count: i64,
    recovery_item_count: i64,
    #[serde(skip)]
    days: i64,
}

#[derive(Serialize)]
struct Summary {
    project_id: Option<String>,
    by_currency: Vec<Currency>,
    primary_currency: String,
    estimated_hours_saved: Num,
    dispute_risk_reduction: Option<Num>,
    exposure_confidence: Confidence,
    recovery_confidence: Confidence,
    hours_confidence: Confidence,
    risk_confidence: Confidence,
    cost_position_percentile: Option<f64>,
    impact_count: i64,
    recovery_item_count: i64,
    hours_sample: i64,
    activity_count: i64,
}

/// The figures of one project, or of several folded together.
#[derive(Default)]
struct Figures {
    /// By currency: how many changes, their cost and their days.
    impacts: BTreeMap<String, (i64, Num, i64)>,
    backs: BTreeMap<String, Back>,
    hours: Num,
    sample: i64,
    activity: i64,
}

impl Figures {
    /// The amounts are given with the exact sums; a row rounds them, the rate does not.
    fn summary(mut self, project_id: Option<String>) -> Result<Summary, Stop> {
        let (mut charged, mut recovered) = (Num::ZERO, Num::ZERO);
        let (mut impact_count, mut recovery_item_count) = (0, 0);
        for back in self.backs.values() {
            charged = charged.plus(back.charged)?;
            recovered = recovered.plus(back.recovered)?;
        }
        let mut currencies: Vec<String> = self.impacts.keys().cloned().collect();
        currencies.extend(self.backs.keys().filter(|currency| !self.impacts.contains_key(*currency)).cloned());
        let mut by_currency = Vec::with_capacity(currencies.len());
        for currency in currencies {
            let (impacts, cost, days) = self.impacts.remove(&currency).unwrap_or_default();
            let back = self.backs.remove(&currency).unwrap_or_default();
            impact_count += impacts;
            recovery_item_count += back.items;
            by_currency.push(Currency {
                currency,
                overrun_exposure_managed: cost.round(2)?,
                chargeable_total: back.charged.round(2)?,
                recovered_total: back.recovered.round(2)?,
                absorbed_total: back.absorbed.round(2)?,
                recovery_rate: rate(back.recovered, back.charged)?,
                schedule_days_managed: days.to_string(),
                impact_count: impacts,
                recovery_item_count: back.items,
                days,
            });
        }
        largest_first(&mut by_currency, |row| row.overrun_exposure_managed, |row| &row.currency)?;
        let dispute_risk_reduction = rate(recovered, charged)?;
        let shown = if self.sample > 0 { self.sample } else { self.activity };
        let risk = dispute_risk_reduction.map_or(Confidence::None, |_| Confidence::of(recovery_item_count));
        Ok(Summary {
            project_id,
            primary_currency: by_currency.first().map(|row| row.currency.clone()).unwrap_or_default(),
            by_currency,
            estimated_hours_saved: self.hours.round(2)?,
            dispute_risk_reduction,
            exposure_confidence: Confidence::of(impact_count),
            recovery_confidence: Confidence::of(recovery_item_count),
            hours_confidence: Confidence::of(shown),
            risk_confidence: risk,
            cost_position_percentile: None,
            impact_count,
            recovery_item_count,
            hours_sample: self.sample,
            activity_count: self.activity,
        })
    }

    /// Add the rounded figures of one project.
    fn fold(&mut self, project: &Summary) -> Result<(), Stop> {
        for row in &project.by_currency {
            let impact = self.impacts.entry(row.currency.clone()).or_default();
            impact.0 += row.impact_count;
            impact.1 = impact.1.plus(row.overrun_exposure_managed)?;
            impact.2 += row.days;
            let back = self.backs.entry(row.currency.clone()).or_default();
            back.items += row.recovery_item_count;
            back.charged = back.charged.plus(row.chargeable_total)?;
            back.recovered = back.recovered.plus(row.recovered_total)?;
            back.absorbed = back.absorbed.plus(row.absorbed_total)?;
        }
        self.hours = self.hours.plus(project.estimated_hours_saved)?;
        self.sample += project.hours_sample;
        self.activity += project.activity_count;
        Ok(())
    }
}

/// The summary of every project in the list, also of one without any row.
async fn summaries(ctx: &Ctx, projects: &[String], factors: &Factors) -> Result<Vec<Summary>, Stop> {
    let mut figures: HashMap<String, Figures> =
        projects.iter().map(|project| (project.clone(), Figures::default())).collect();
    let impacts: Vec<Impact> = sqlx::query_as(IMPACTS).bind(projects).fetch_all(&ctx.pool).await?;
    for row in impacts {
        let of = figures.entry(row.project_id.0).or_default();
        of.impacts.insert(row.currency, (row.items, number(&row.cost)?, row.days));
    }
    for (project, mut by_currency) in backs(ctx, projects).await? {
        for back in by_currency.values_mut() {
            back.recovered = back.recovered.round(2)?;
            back.absorbed = back.absorbed.round(2)?;
        }
        figures.entry(project).or_default().backs = by_currency;
    }
    let events: Vec<Events> = sqlx::query_as(EVENTS).bind(projects).fetch_all(&ctx.pool).await?;
    for row in events {
        let of = figures.entry(row.project_id.0).or_default();
        of.activity += row.events;
        if let Some(factor) = factors.get(&(row.module, row.action)).filter(|factor| factor.is_positive()) {
            let count = u128::try_from(row.events).map_err(|_| Stop::Forward("a count below zero"))?;
            of.sample += row.events;
            // Minutes until all rows are in.
            of.hours = of.hours.plus(factor.times(Num::new(count, 0))?)?;
        }
    }
    let mut listed = Vec::with_capacity(figures.len());
    for (project, mut of) in figures {
        of.hours = hours(of.hours)?;
        listed.push(of.summary(Some(project))?);
    }
    Ok(listed)
}

pub(crate) async fn of_project(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?.to_owned();
    let factors = factors(&ctx, &user).await?;
    let listed = summaries(&ctx, &[project], &factors).await?;
    listed.first().map_or(Err(Stop::Forward("no summary")), Reply::json)
}

/// Every project rounded on its own, then added up. No confidence is higher than that of the
/// weakest project.
pub(crate) async fn of_portfolio(ctx: Ctx, user: Principal) -> Outcome {
    let projects = live_projects(&ctx, &user).await?;
    let factors = factors(&ctx, &user).await?;
    let listed = summaries(&ctx, &projects, &factors).await?;
    let mut all = Figures::default();
    for project in &listed {
        all.fold(project)?;
    }
    let mut summary = all.summary(None)?;
    let weakest = |of: fn(&Summary) -> Confidence| listed.iter().map(of).min().unwrap_or(Confidence::None);
    summary.exposure_confidence = summary.exposure_confidence.min(weakest(|project| project.exposure_confidence));
    summary.recovery_confidence = summary.recovery_confidence.min(weakest(|project| project.recovery_confidence));
    summary.hours_confidence = summary.hours_confidence.min(weakest(|project| project.hours_confidence));
    summary.risk_confidence = summary.risk_confidence.min(weakest(|project| project.risk_confidence));
    Reply::json(&summary)
}
