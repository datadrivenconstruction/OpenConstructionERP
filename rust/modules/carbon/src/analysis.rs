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
struct Budget {
    actual_kg: String,
    budget_kg: String,
    remaining_kg: String,
    used_pct: f64,
    over_budget: bool,
    project_id: String,
    target_id: Option<String>,
    inventory_id: Option<String>,
}

async fn budget_of(ctx: &Ctx, project: &str) -> Result<Budget, Stop> {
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
const COSTED: &str = "SELECT coalesce(nullif(e.carbon_kg, 0), 0)::text AS carbon, \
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
    let (project, used, carbon, quantity) = entry.ok_or(Stop::Forward("no such entry"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared)
        .await
        .map_err(|_| Stop::Forward("Python words this refusal"))?;
    let value: Option<String> = sqlx::query_scalar(VALUE).bind(alternative).fetch_optional(&ctx.pool).await?;
    let value = value.ok_or_else(|| Refusal::new(http::StatusCode::NOT_FOUND, "Material factor not found"))?;
    let (current, other) = (number(&used)?, number(&value)?);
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
