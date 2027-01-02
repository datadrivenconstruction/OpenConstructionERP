//! The carbon budget of a project, its dashboard card, the hotspots of an inventory and the
//! comparison with another material.

use std::cmp::Ordering;

use oe_core::{Ctx, Outcome, Principal, Refusal, Reply, Rule, Stop, num::Num, projects, stored::failed};
use serde::Serialize;
use sqlx::FromRow;

use crate::{
    inventory,
    summaries::{Sums, TOTALS},
};

const SYSTEMS: [&str; 3] = ["din276", "nrm", "masterformat"];

/// A column's text as the number Python holds.
fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a number that is none"))
}

// Budget.

const BUDGET_TARGET: &str = "SELECT id, target_value::text FROM oe_carbon_target \
     WHERE project_id = $1 AND target_type = 'budget' ORDER BY created_at DESC, id LIMIT 1";
const LATEST_INVENTORY: &str =
    "SELECT id FROM oe_carbon_inventory WHERE project_id = $1 ORDER BY created_at DESC, id LIMIT 1";

#[derive(Serialize)]
pub(crate) struct Budget {
    actual_kg: String,
    budget_kg: String,
    remaining_kg: String,
    used_pct: f64,
    over_budget: bool,
    project_id: String,
    target_id: Option<String>,
    inventory_id: Option<String>,
}

pub(crate) async fn budget_of(ctx: &Ctx, project: &str) -> Result<Budget, Stop> {
    let target: Option<(String, Option<String>)> =
        sqlx::query_as(BUDGET_TARGET).bind(project).fetch_optional(&ctx.pool).await?;
    let latest: Option<String> = sqlx::query_scalar(LATEST_INVENTORY).bind(project).fetch_optional(&ctx.pool).await?;
    let mut actual = Num::ZERO;
    if let Some(id) = &latest {
        let sums: Sums = sqlx::query_as(TOTALS).bind(id).fetch_one(&ctx.pool).await.map_err(failed)?;
        if sums.odd {
            return Err(Stop::Forward("a stage in a spelling Python reads"));
        }
        actual = number(&sums.a15)?.plus(number(&sums.b)?)?.plus(number(&sums.c)?)?;
    }
    let budget = match &target {
        Some((_, Some(value))) => number(value)?,
        _ => Num::ZERO,
    };
    let positive = budget.is_positive();
    let over = positive && actual.compare(budget)? == Ordering::Greater;
    if over {
        return Err(Stop::Forward("Python publishes that the budget is exceeded"));
    }
    let used = if positive { actual.over(budget)?.times(Num::HUNDRED)?.float()? } else { 0.0 };
    Ok(Budget {
        actual_kg: actual.to_string(),
        budget_kg: budget.to_string(),
        remaining_kg: budget.minus(actual)?.to_string(),
        used_pct: two_places(used)?,
        over_budget: over,
        project_id: project.to_owned(),
        target_id: target.map(|(id, _)| id),
        inventory_id: latest,
    })
}

/// Python's `round(value, 2)`, which rounds the exact binary value.
fn two_places(value: f64) -> Result<f64, Stop> {
    format!("{value:.2}").parse().map_err(|_| Stop::Forward("a share that is no number"))
}

pub async fn budget(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&budget_of(&ctx, ctx.project()?).await?)
}

// Hotspots.

/// The carbon of each entry and the code of its position in the asked system.
const COSTED: &str = "SELECT coalesce(e.carbon_kg, 0)::text AS carbon, \
     jsonb_typeof(p.classification::jsonb -> $2) AS kind, p.classification::jsonb ->> $2 AS code \
     FROM oe_carbon_embodied_entry e \
     LEFT JOIN oe_boq_position p ON p.id = e.metadata::jsonb ->> 'boq_position_id' \
     WHERE e.inventory_id = $1 ORDER BY e.ctid";

#[derive(FromRow)]
struct Costed {
    carbon: String,
    kind: Option<String>,
    code: Option<String>,
}

#[derive(Serialize, Clone)]
struct Hotspot {
    group: String,
    carbon_kg: String,
    share_pct: f64,
}

fn group_of(code: &str, system: &str) -> String {
    let digits = || code.chars().filter(char::is_ascii_digit);
    match system {
        "din276" => digits().take(3).collect(),
        "masterformat" => digits().take(2).collect(),
        _ => code.split('.').next().unwrap_or_default().to_owned(),
    }
}

async fn hotspots_of(ctx: &Ctx, inventory: &str, system: &str) -> Result<Vec<Hotspot>, Stop> {
    let entries: Vec<Costed> =
        sqlx::query_as(COSTED).bind(inventory).bind(system).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut groups: Vec<(String, Num)> = Vec::new();
    let mut total = Num::ZERO;
    for entry in entries {
        if !matches!(entry.kind.as_deref(), None | Some("string" | "null")) {
            return Err(Stop::Forward("a classification code that is no text"));
        }
        let code = entry.code.unwrap_or_default();
        if !code.is_ascii() {
            return Err(Stop::Forward("a classification code Python reads"));
        }
        let code = code.trim();
        let mut group = if code.is_empty() { String::new() } else { group_of(code, system) };
        if group.is_empty() {
            "unclassified".clone_into(&mut group);
        }
        let carbon = number(&entry.carbon)?;
        total = total.plus(carbon)?;
        match groups.iter_mut().find(|(name, _)| *name == group) {
            Some((_, sum)) => *sum = sum.plus(carbon)?,
            None => groups.push((group, Num::ZERO.plus(carbon)?)),
        }
    }
    let mut sorted: Vec<(String, Num)> = Vec::with_capacity(groups.len());
    for (group, sum) in groups {
        // Stable, the largest first.
        let mut at = sorted.len();
        while at > 0 && sorted[at - 1].1.compare(sum)? == Ordering::Less {
            at -= 1;
        }
        sorted.insert(at, (group, sum));
    }
    sorted.truncate(10);
    sorted
        .into_iter()
        .map(|(group, sum)| {
            let share_pct = if total.is_zero() { 0.0 } else { sum.over(total)?.times(Num::HUNDRED)?.float()? };
            Ok(Hotspot { group, carbon_kg: sum.to_string(), share_pct })
        })
        .collect()
}

#[derive(Serialize)]
struct Page {
    items: Vec<Hotspot>,
    total: usize,
    offset: usize,
    limit: usize,
}

/// A whole query number within its bounds.
fn asked(ctx: &Ctx, name: &str, default: usize, least: usize, most: usize) -> Result<usize, Stop> {
    let Some(text) = ctx.query(name) else { return Ok(default) };
    let plain = !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit());
    let value = plain.then(|| text.parse::<usize>().ok()).flatten();
    value.filter(|value| (least..=most).contains(value)).ok_or(Stop::Forward("Python words the refused query"))
}

pub async fn hotspots(ctx: Ctx, user: Principal) -> Outcome {
    let system = ctx.query("system").unwrap_or("din276");
    if !SYSTEMS.contains(&system) {
        return Err(Stop::Forward("Python words the refused query"));
    }
    let offset = asked(&ctx, "offset", 0, 0, usize::MAX)?;
    let limit = asked(&ctx, "limit", 50, 1, 100)?;
    let rows = hotspots_of(&ctx, inventory(&ctx, &user).await?, system).await?;
    let total = rows.len();
    let items = rows.into_iter().skip(offset).take(limit).collect();
    Reply::json(&Page { items, total, offset, limit })
}

// The dashboard card.

const STANDARD: &str = "SELECT lower(coalesce(classification_standard, '')) FROM oe_projects_project WHERE id = $1";

#[derive(Serialize)]
struct Widget {
    budget: Budget,
    system: String,
    top_hotspot: Option<Hotspot>,
}

pub async fn widget(ctx: Ctx, _: Principal) -> Outcome {
    let budget = budget_of(&ctx, ctx.project()?).await?;
    let standard: Option<String> = sqlx::query_scalar(STANDARD).bind(ctx.project()?).fetch_optional(&ctx.pool).await?;
    let system = standard.filter(|std| SYSTEMS.contains(&std.as_str())).unwrap_or_else(|| "din276".to_owned());
    let mut top_hotspot = None;
    if let Some(id) = &budget.inventory_id {
        let rows = hotspots_of(&ctx, id, &system).await?;
        top_hotspot = rows.iter().find(|row| row.group != "unclassified").or_else(|| rows.first()).cloned();
    }
    Reply::json(&Widget { budget, system, top_hotspot })
}

// The swap of a material.

const ENTRY: &str = "SELECT i.project_id, coalesce(nullif(e.factor_value_used, 0), 0)::text, \
     coalesce(nullif(e.carbon_kg, 0), 0)::text, coalesce(nullif(e.quantity, 0), 0)::text \
     FROM oe_carbon_embodied_entry e JOIN oe_carbon_inventory i ON i.id = e.inventory_id WHERE e.id = $1";
/// The override of the factor, else the product stage of its declaration.
const VALUE: &str = "SELECT coalesce(f.manual_override_factor::text, nullif(d.gwp_a1a3, 0)::text, '0') \
     FROM oe_carbon_material_factor f LEFT JOIN oe_carbon_epd_record d ON d.id = f.epd_id WHERE f.id = $1";

#[derive(Serialize)]
struct Swap {
    co2_current_kg: String,
    co2_alternative_kg: String,
    co2_delta_kg: String,
    cost_current: String,
    cost_alternative: String,
    cost_delta: String,
    entry_id: String,
    alternative_factor_id: String,
}

/// A unit rate of the query, as `Decimal(text)` writes it back.
fn rate(ctx: &Ctx, name: &str) -> Result<Num, Stop> {
    let text = ctx.query(name).unwrap_or("0");
    let plain = !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit() || b == b'.');
    let value = if plain { Num::read(text)? } else { None };
    value.ok_or(Stop::Forward("Python words the refused query"))
}

pub async fn swap(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("entry_id")?;
    let alternative = ctx.query("alternative_factor_id").ok_or(Stop::Forward("Python words the refused query"))?;
    if alternative.len() != 36 || !alternative.bytes().all(|b| b == b'-' || matches!(b, b'0'..=b'9' | b'a'..=b'f')) {
        return Err(Stop::Forward("an id in another spelling"));
    }
    let now_rate = rate(&ctx, "current_unit_rate")?;
    let other_rate = rate(&ctx, "alternative_unit_rate")?;
    let entry: Option<(String, String, String, String)> =
        sqlx::query_as(ENTRY).bind(id).fetch_optional(&ctx.pool).await?;
    let (project, used, carbon, quantity) =
        entry.ok_or_else(|| Refusal::new(http::StatusCode::NOT_FOUND, "Embodied entry not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let value: Option<String> = sqlx::query_scalar(VALUE).bind(alternative).fetch_optional(&ctx.pool).await?;
    let value = value.ok_or_else(|| Refusal::new(http::StatusCode::NOT_FOUND, "Material factor not found"))?;
    let (current, other) = (number(&used)?, number(&value)?);
    if !current.is_zero() && number(&carbon)?.is_zero() {
        return Err(Stop::Forward("Python writes the products of a zero in its own way"));
    }
    let amount = if current.is_zero() { number(&quantity)? } else { number(&carbon)?.over(current)? };
    let (co2_now, co2_other) = (amount.times(current)?, amount.times(other)?);
    let (cost_now, cost_other) = (amount.times(now_rate)?, amount.times(other_rate)?);
    Reply::json(&Swap {
        co2_current_kg: co2_now.to_string(),
        co2_alternative_kg: co2_other.to_string(),
        co2_delta_kg: co2_other.minus(co2_now)?.to_string(),
        cost_current: cost_now.to_string(),
        cost_alternative: cost_other.to_string(),
        cost_delta: cost_other.minus(cost_now)?.to_string(),
        entry_id: id.to_owned(),
        alternative_factor_id: alternative.to_owned(),
    })
}

// Whole life.

/// The sums of the embodied entries by stage, without the use phase of the operational lines.
const EMBODIED_STAGES: &str = r"
WITH e AS (
    SELECT lower(replace(coalesce(nullif(stage, ''), 'a1a3'), ' ', '')) AS s, nullif(carbon_kg, 0) AS c,
           coalesce(stage, '') !~ '^[A-Za-z0-9 ]*$' AS odd, element_id
    FROM oe_carbon_embodied_entry WHERE inventory_id = $1
)
SELECT coalesce(bool_or(odd), false) AS odd,
       coalesce(sum(c) FILTER (WHERE s IN ('a1', 'a2', 'a3', 'a1a3')), 0)::text AS a13,
       coalesce(sum(c) FILTER (WHERE s = 'a4'), 0)::text AS a4,
       coalesce(sum(c) FILTER (WHERE s = 'a5'), 0)::text AS a5,
       coalesce(sum(c) FILTER (WHERE s ~ '^b[0-9]?$'), 0)::text AS b,
       coalesce(sum(c) FILTER (WHERE s ~ '^c[0-9]?$'), 0)::text AS c,
       coalesce(sum(c) FILTER (WHERE s = 'd'), 0)::text AS d,
       count(DISTINCT element_id) AS linked
FROM e
";
const USE_PHASE: &str = "SELECT coalesce(sum(nullif(carbon_kg, 0)), 0)::text, count(DISTINCT element_id), \
     max(study_period_years) FROM oe_carbon_operational_entry WHERE inventory_id = $1";
const COST_SUMS: &str = "SELECT coalesce(sum(capex), 0)::text AS capex, coalesce(sum(opex_pv), 0)::text AS opex, \
     coalesce(sum(replacement_pv), 0)::text AS replacement, coalesce(sum(eol_pv), 0)::text AS eol, \
     coalesce(sum(capex + opex_pv + replacement_pv + eol_pv - whole_life_cost), 0)::text AS residual, coalesce(sum(whole_life_cost), 0)::text AS whole, \
     count(*) AS entries, count(DISTINCT element_id) AS linked, max(study_period_years) AS period, \
     (SELECT currency FROM oe_carbon_lcc_entry WHERE inventory_id = $1 \
      ORDER BY created_at DESC, id LIMIT 1) AS currency \
     FROM oe_carbon_lcc_entry WHERE inventory_id = $1";
const MODELLED: &str = "SELECT count(e.id) FROM oe_bim_element e JOIN oe_bim_model m ON e.model_id = m.id \
     JOIN oe_carbon_inventory i ON i.project_id = m.project_id WHERE i.id = $1";

#[derive(FromRow)]
struct Stages {
    odd: bool,
    a13: String,
    a4: String,
    a5: String,
    b: String,
    c: String,
    d: String,
    linked: i64,
}

#[derive(FromRow)]
struct Costs {
    capex: String,
    opex: String,
    replacement: String,
    eol: String,
    residual: String,
    whole: String,
    entries: i64,
    linked: i64,
    period: Option<i32>,
    currency: Option<String>,
}

#[derive(Serialize)]
struct Carbon {
    a1a3: String,
    a4: String,
    a5: String,
    a1a5: String,
    b_embodied: String,
    b6_operational: String,
    b_total: String,
    c_end_of_life: String,
    d_beyond: String,
    whole_life_total: String,
}

#[derive(Serialize)]
struct Cost {
    currency: String,
    capex: String,
    opex_pv: String,
    replacement_pv: String,
    eol_pv: String,
    residual_value_pv: String,
    whole_life_cost: String,
    entry_count: i64,
}

#[derive(Serialize)]
struct Coverage {
    bim_element_count: i64,
    embodied_linked_count: i64,
    operational_linked_count: i64,
    lcc_linked_count: i64,
    embodied_coverage_pct: f64,
    operational_coverage_pct: f64,
    lcc_coverage_pct: f64,
}

#[derive(Serialize)]
struct WholeLife<'a> {
    inventory_id: &'a str,
    study_period_years: i32,
    carbon: Carbon,
    cost: Cost,
    coverage: Coverage,
    carbon_price_per_tonne: Option<String>,
    cost_of_whole_life_carbon: Option<String>,
}

/// Python's `round(linked / total * 100, 1)`.
fn share(linked: i64, total: i64) -> Result<f64, Stop> {
    if total <= 0 {
        return Ok(0.0);
    }
    #[expect(clippy::cast_precision_loss, reason = "counts of elements")]
    let value = linked as f64 / total as f64 * 100.0;
    format!("{value:.1}").parse().map_err(|_| Stop::Forward("a share that is no number"))
}

/// The price of a tonne, if one is asked for. What is no plain number from zero up is Python's to answer.
fn price(ctx: &Ctx) -> Result<Option<Num>, Stop> {
    let Some(text) = ctx.query("carbon_price_per_tonne") else { return Ok(None) };
    match Num::read(text)? {
        Some(value) if !value.is_negative() => Ok(Some(value)),
        _ => Err(Stop::Forward("a price Python refuses")),
    }
}

pub async fn whole_life(ctx: Ctx, user: Principal) -> Outcome {
    let price = price(&ctx)?;
    let id = inventory(&ctx, &user).await?;
    let stages: Stages = sqlx::query_as(EMBODIED_STAGES).bind(id).fetch_one(&ctx.pool).await.map_err(failed)?;
    if stages.odd {
        return Err(Stop::Forward("a stage in a spelling Python reads"));
    }
    let (b6, running, running_period): (String, i64, Option<i32>) =
        sqlx::query_as(USE_PHASE).bind(id).fetch_one(&ctx.pool).await.map_err(failed)?;
    let costs: Costs = sqlx::query_as(COST_SUMS).bind(id).fetch_one(&ctx.pool).await.map_err(failed)?;
    let elements: i64 = sqlx::query_scalar(MODELLED).bind(id).fetch_one(&ctx.pool).await?;
    let a1a5 = number(&stages.a13)?.plus(number(&stages.a4)?)?.plus(number(&stages.a5)?)?;
    let use_phase = number(&stages.b)?.plus(number(&b6)?)?;
    let total = a1a5.plus(use_phase)?.plus(number(&stages.c)?)?;
    let charged = match price {
        Some(price) => Some(total.over(Num::new(1000, 0))?.times(price)?.to_string()),
        None => None,
    };
    let coverage = Coverage {
        bim_element_count: elements,
        embodied_linked_count: stages.linked,
        operational_linked_count: running,
        lcc_linked_count: costs.linked,
        embodied_coverage_pct: share(stages.linked, elements)?,
        operational_coverage_pct: share(running, elements)?,
        lcc_coverage_pct: share(costs.linked, elements)?,
    };
    Reply::json(&WholeLife {
        inventory_id: id,
        study_period_years: running_period.max(costs.period).unwrap_or(60),
        carbon: Carbon {
            a1a5: a1a5.to_string(),
            b_total: use_phase.to_string(),
            whole_life_total: total.to_string(),
            a1a3: stages.a13,
            a4: stages.a4,
            a5: stages.a5,
            b_embodied: stages.b,
            b6_operational: b6,
            c_end_of_life: stages.c,
            d_beyond: stages.d,
        },
        cost: Cost {
            currency: costs.currency.unwrap_or_else(|| "EUR".to_owned()),
            capex: costs.capex,
            opex_pv: costs.opex,
            replacement_pv: costs.replacement,
            eol_pv: costs.eol,
            residual_value_pv: costs.residual,
            whole_life_cost: costs.whole,
            entry_count: costs.entries,
        },
        coverage,
        carbon_price_per_tonne: price.map(|price| price.to_string()),
        cost_of_whole_life_carbon: charged,
    })
}
