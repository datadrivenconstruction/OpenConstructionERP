//! What an order would do to the budget, the programme, the earned value and the bill, and a copy of it
//! kept with the order.

use std::collections::HashMap;

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop,
    Written,
    body::{stripped, whole},
    json::{dumps, truthy},
    num::{Num, Plain},
    projects,
    registry::Currencies,
    stored::alike,
    text::{day, is_id, py_strip},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::{ONE, Order, finished, missing};

pub fn declare(module: Module) -> Module {
    let by = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project the order belongs to",
    };
    module
        .write_body(
            "simulate_impact",
            Method::POST,
            "/api/v1/changeorders/{order_id}/simulate-impact/",
            by("changeorders.read"),
            State::On,
            simulate,
        )
        .write_body(
            "publish_scenario",
            Method::POST,
            "/api/v1/changeorders/{order_id}/publish-scenario/",
            by("changeorders.update"),
            State::On,
            publish,
        )
}

const ODD: Stop = Stop::Forward("a stored value of another kind");

pub struct Asked {
    cost: Option<Num>,
    days: Option<i64>,
}

fn cost(value: &Value) -> Option<Num> {
    let number = Num::read(&stripped(1, 50)(value)?).ok().flatten()?;
    number.abs().compare(Num::new(1_000_000_000_000_000, 0)).is_ok_and(|order| order.is_lt()).then_some(number)
}

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            cost: fields.get("cost_impact", cost)?.optional(),
            days: fields.get("schedule_impact_days", whole(0, i64::from(i32::MAX)))?.optional(),
        })
    }
}

#[derive(Serialize)]
struct Cost {
    budget_before: String,
    budget_after: String,
    delta: String,
    pct_of_budget: f64,
}

#[derive(Serialize)]
struct Schedule {
    current_end_date: Option<String>,
    projected_end_date: Option<String>,
    days_added: i64,
    finish_moves: bool,
}

#[derive(Serialize)]
struct Earned {
    bac_before: String,
    bac_after: String,
    eac_before: String,
    eac_after: String,
    vac_before: String,
    vac_after: String,
    spi: String,
    cpi: String,
}

#[derive(Serialize)]
struct Bill {
    item_count: i64,
    sections_added: i64,
    positions_added: i64,
    positions_applied: i64,
    target_boq_name: Option<String>,
    target_boq_ambiguous: bool,
}

#[derive(Serialize)]
struct Impact {
    order_id: String,
    code: String,
    base_currency: String,
    as_of: String,
    co_cost_native: String,
    co_currency: String,
    co_cost_base: String,
    fx_converted: bool,
    already_applied: bool,
    approved_cost_base: Option<String>,
    approved_days: Option<i64>,
    baseline_fx_missing: Vec<String>,
    cost: Cost,
    schedule: Schedule,
    evm: Earned,
    boq: Bill,
    notes: Vec<String>,
}

fn cents(value: Num) -> Result<String, Stop> {
    Ok(value.round(2)?.to_string())
}

fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(ODD)
}

/// `_index`: four decimals, those at the end that are zero left out.
fn index(value: Num) -> Result<String, Stop> {
    let text = Plain(value.round_even(4)?).to_string();
    Ok(text.trim_end_matches('0').trim_end_matches('.').to_owned())
}

/// The rates of a project, and the currency they lead to.
struct Rates {
    base: String,
    places: u32,
    rates: HashMap<String, String>,
}

fn code(text: &str) -> String {
    py_strip(text).to_uppercase()
}

impl Rates {
    /// `_project_fx_map`
    fn read(base: String, places: u32, stored: &str) -> Result<Self, Stop> {
        let stored: Value = serde_json::from_str(stored).map_err(|_| ODD)?;
        let text = |value: Option<&Value>| match value {
            Some(Value::String(text)) => Ok(text.clone()),
            Some(value @ Value::Number(number)) if alike(value) => {
                Ok(if truthy(value) { number.to_string() } else { String::new() })
            }
            None | Some(Value::Null) => Ok(String::new()),
            Some(_) => Err(ODD),
        };
        let mut rates = HashMap::new();
        for entry in stored.as_array().into_iter().flatten().filter_map(Value::as_object) {
            let (code, rate) = (code(&text(entry.get("code"))?), text(entry.get("rate"))?);
            let rate = py_strip(&rate);
            if !code.is_empty() && !rate.is_empty() {
                rates.insert(code, rate.to_owned());
            }
        }
        Ok(Self { base, places, rates })
    }

    /// `_convert_to_base`. A currency without a rate counts in its own units and is named.
    fn sum<'a>(&self, amounts: impl IntoIterator<Item = (&'a str, Num)>) -> Result<(Num, Vec<String>), Stop> {
        let (mut total, mut missing) = (Num::ZERO, Vec::new());
        for (currency, mut amount) in amounts {
            let currency = code(currency);
            if !currency.is_empty() && currency != self.base {
                match self.rates.get(&currency) {
                    Some(rate) => {
                        let rate = Num::read(rate)?.unwrap_or(Num::ONE);
                        if rate.is_positive() {
                            amount = amount.times(rate)?;
                        }
                    }
                    None if !missing.contains(&currency) => missing.push(currency),
                    None => {}
                }
            }
            total = total.plus(amount)?;
        }
        Ok((total.round(self.places)?, missing))
    }
}

#[derive(sqlx::FromRow)]
struct Budget {
    currency: String,
    original: String,
    revised: String,
    committed: String,
    actual: String,
}

/// The sums of the budget by currency, in the order the database groups them, as in Python.
const BUDGETS: &str = "SELECT currency_code AS currency, COALESCE(sum(original_budget), 0)::text AS original, \
    COALESCE(sum(revised_budget), 0)::text AS revised, COALESCE(sum(committed), 0)::text AS committed, \
    COALESCE(sum(actual), 0)::text AS actual FROM oe_finance_budget WHERE project_id = $1 GROUP BY currency_code";
const DELTAS: &str = "SELECT currency_code, (COALESCE(revised_budget, 0) - COALESCE(original_budget, 0))::text, \
    metadata ->> 'change_order_id' IS NOT NULL FROM oe_finance_budget WHERE project_id = $1";

/// `_change_order_only_baselines`: the budget of a project whose only budget rows are change orders.
async fn baseline(
    db: &mut PgConnection,
    project: &str,
    estimate: Option<&str>,
    rates: &Rates,
) -> Result<Option<Num>, Stop> {
    let deltas: Vec<(String, String, bool)> = sqlx::query_as(DELTAS).bind(project).fetch_all(db).await?;
    if deltas.is_empty() || deltas.iter().any(|(_, _, linked)| !linked) {
        return Ok(None);
    }
    let Some(budget) = estimate.filter(|text| !text.is_empty()) else { return Ok(None) };
    let Some(budget) = Num::read(budget)? else { return Ok(None) };
    let mut written = Num::ZERO;
    for (currency, effect, _) in &deltas {
        let (currency, mut effect) = (code(currency), number(effect)?);
        if !currency.is_empty() && !rates.base.is_empty() && currency != rates.base {
            let (converted, missing) = rates.sum([(currency.as_str(), effect)])?;
            if !missing.is_empty() {
                continue;
            }
            effect = converted;
        }
        written = written.plus(effect)?;
    }
    Ok(Some(budget.minus(written)?).filter(|baseline| baseline.is_positive()))
}

/// The bill an applied order was written to, and how many positions it holds there.
async fn applied(db: &mut PgConnection, order: &Order) -> Result<(Option<String>, i64), Stop> {
    let section = order.metadata.0.get("writeback").and_then(Value::as_object).and_then(|at| at.get("boq_section_id"));
    let section = match section.filter(|section| truthy(section)) {
        None => None,
        Some(Value::String(section)) if is_id(section) => Some(section.as_str()),
        Some(_) => return Err(ODD),
    };
    let found: Option<(String, i64)> = sqlx::query_as(
        "SELECT b.name, (SELECT count(*) FROM oe_boq_position c WHERE c.parent_id = l.id) \
           FROM oe_boq_position l JOIN oe_boq_boq b ON b.id = l.boq_id WHERE b.project_id = $1 \
            AND CASE WHEN $2::text IS NOT NULL THEN l.id = $2 \
                ELSE l.parent_id IS NULL AND l.metadata ->> 'change_order_id' = $3 END \
          ORDER BY l.created_at, l.id LIMIT 1",
    )
    .bind(&order.project_id.0)
    .bind(section)
    .bind(&order.id.0)
    .fetch_optional(db)
    .await?;
    Ok(found.map_or((None, 0), |(name, count)| (Some(name), count)))
}

/// The only open bill of the project; with several of them there is a question instead.
async fn target(db: &mut PgConnection, project: &str) -> Result<(Option<String>, bool), Stop> {
    let mut open: Vec<String> = sqlx::query_scalar(
        "SELECT name FROM oe_boq_boq WHERE project_id = $1 AND variation_request_id IS NULL \
         AND branch_of_id IS NULL AND NOT is_locked ORDER BY created_at LIMIT 2",
    )
    .bind(project)
    .fetch_all(db)
    .await?;
    let several = open.len() > 1;
    Ok((open.pop().filter(|_| !several), several))
}

/// The figures of a project before the order.
struct Before {
    bac: Num,
    ev: Num,
    ac: Num,
}

/// `_compute_impact_projection`, the money of it.
fn project(before: &Before, delta: Num) -> Result<(Cost, Earned), Stop> {
    let Before { bac, ev, ac } = *before;
    let share = |part: Num, whole: Num| if whole.is_zero() { Ok(Num::ZERO) } else { part.over(whole) };
    let (spi, cpi) = (share(ev, bac)?, share(ev, ac)?);
    let forecast = |bac: Num| {
        let rest = bac.minus(ev)?;
        ac.plus(if cpi.is_zero() { rest } else { rest.over(cpi)? })?.round_even(2)
    };
    let after = bac.plus(delta)?;
    let (eac_before, eac_after) = (forecast(bac)?, forecast(after)?);
    let pct_of_budget =
        if bac.is_positive() { delta.over(bac)?.times(Num::HUNDRED)?.round_even(2)?.float()? } else { 0.0 };
    let cost = Cost { budget_before: cents(bac)?, budget_after: cents(after)?, delta: cents(delta)?, pct_of_budget };
    let evm = Earned {
        bac_before: cents(bac)?,
        bac_after: cents(after)?,
        eac_before: eac_before.to_string(),
        eac_after: eac_after.to_string(),
        vac_before: bac.minus(eac_before)?.round_even(2)?.to_string(),
        vac_after: after.minus(eac_after)?.round_even(2)?.to_string(),
        spi: index(spi)?,
        cpi: index(cpi)?,
    };
    Ok((cost, evm))
}

#[derive(sqlx::FromRow)]
struct Project {
    currency: Option<String>,
    planned_end: Option<String>,
    estimate: Option<String>,
    rates: String,
}

/// `simulate_impact`
async fn impact(ctx: &Ctx, change: &mut Change, order: &Order, asked: &Asked) -> Result<(Impact, Event), Stop> {
    let as_of = change.now().await?.replace('Z', "+00:00");
    let db = change.db();
    let place = &order.project_id.0;
    let owner: Project = sqlx::query_as(
        "SELECT currency, planned_end_date AS planned_end, budget_estimate AS estimate, \
         COALESCE(fx_rates::text, 'null') AS rates FROM oe_projects_project WHERE id = $1",
    )
    .bind(place)
    .fetch_one(&mut *db)
    .await?;
    let base = code(owner.currency.as_deref().unwrap_or_default());
    let places = ctx.registry::<Currencies>(Currencies::FILE)?.minor_units(&base);
    let rates = Rates::read(base, places, &owner.rates)?;

    let budgets: Vec<Budget> = sqlx::query_as(BUDGETS).bind(place).fetch_all(&mut *db).await?;
    let extra = baseline(&mut *db, place, owner.estimate.as_deref(), &rates).await?;
    let mut unrated: Vec<String> = Vec::new();
    let mut sum = |read: fn(&Budget) -> &str, extra: Option<Num>| {
        let mut amounts = Vec::new();
        for budget in &budgets {
            amounts.push((budget.currency.as_str(), number(read(budget))?));
        }
        amounts.extend(extra.map(|extra| (rates.base.as_str(), extra)));
        let (total, missing) = rates.sum(amounts)?;
        for code in missing {
            if !unrated.contains(&code) {
                unrated.push(code);
            }
        }
        Ok::<Num, Stop>(total)
    };
    let revised = sum(|budget| &budget.revised, extra)?;
    let original = sum(|budget| &budget.original, extra)?;
    let ac = sum(|budget| &budget.actual, None)?;
    let committed = sum(|budget| &budget.committed, None)?;
    let before = Before {
        bac: if revised.is_zero() { original } else { revised },
        ev: if committed.is_positive() { committed } else { ac },
        ac,
    };

    let own = code(&order.currency);
    let approved = number(&order.cost_impact.0.to_string())?;
    let approved_days = i64::from(order.schedule_impact_days);
    let native = asked.cost.unwrap_or(approved);
    let days = asked.days.unwrap_or(approved_days);
    let already_applied = matches!(order.status.as_str(), "approved" | "executed");
    let mut notes = Vec::new();
    let (mut in_base, mut approved_base, mut fx_converted) = (native, approved, true);
    if !own.is_empty() && !rates.base.is_empty() && own != rates.base {
        let (converted, missing) = rates.sum([(own.as_str(), native)])?;
        in_base = converted;
        approved_base = rates.sum([(own.as_str(), approved)])?.0;
        fx_converted = missing.is_empty();
        if !fx_converted {
            notes.push(format!(
                "No FX rate is configured for {own}, so its cost is shown unconverted in the budget projection. \
                 Add an FX rate in project settings for an accurate figure."
            ));
        }
    }
    if !unrated.is_empty() {
        let plural = if unrated.len() > 1 { "those currencies are" } else { "that currency is" };
        notes.push(format!(
            "No FX rate is configured for {}, so project budget held in {plural} counted unconverted in the \
             baseline and EVM figures below. Add the missing rate in project settings for an accurate comparison.",
            unrated.join(", ")
        ));
    }
    let item_count = order.item_count;
    let (target_boq_name, target_boq_ambiguous, positions_applied) = if already_applied {
        let (name, count) = applied(&mut *db, order).await?;
        (name, false, count)
    } else {
        let (name, several) = target(&mut *db, place).await?;
        (name, several, 0)
    };
    let (delta, days_added) =
        if already_applied { (in_base.minus(approved_base)?, days - approved_days) } else { (in_base, days) };
    let ends = match owner.planned_end.as_deref().map(py_strip).filter(|end| !end.is_empty()) {
        None => None,
        Some(end) => {
            let end = end.get(..10).filter(|end| day(end).is_some()).ok_or(ODD)?;
            let moved: String = sqlx::query_scalar("SELECT ($1::date + $2::bigint::int)::text")
                .bind(end)
                .bind(days_added)
                .fetch_one(&mut *db)
                .await?;
            if day(&moved).is_none() {
                return Err(Stop::Forward("a day beyond the calendar of Python"));
            }
            Some((end.to_owned(), moved))
        }
    };
    if ends.is_none() {
        notes.push("The project has no planned end date, so only the number of days added is shown.".to_owned());
    }
    if !before.bac.is_positive() {
        let note = "No project budget is recorded yet, so cost-percentage and EVM figures are limited.";
        notes.push(note.to_owned());
    }
    if item_count == 0 {
        notes.push("This change order has no line items yet, so the BOQ preview is empty.".to_owned());
    }
    let (cost, evm) = project(&before, delta)?;
    let (current_end_date, projected_end_date) = ends.unzip();
    let id = &order.id.0;
    let event = Event {
        name: "changeorder.impact_simulated",
        source_module: "changeorders",
        object: format!("changeorder:{id}"),
        data: json!({
            "change_order_id": id,
            "project_id": place,
            "code": order.code,
            "cost_delta_base": cents(delta)?,
            "schedule_days": days_added,
        }),
    };
    let impact = Impact {
        order_id: id.clone(),
        code: order.code.clone(),
        as_of,
        co_cost_native: cents(native)?,
        co_currency: if own.is_empty() { rates.base.clone() } else { own },
        base_currency: rates.base,
        co_cost_base: cents(in_base)?,
        fx_converted,
        already_applied,
        approved_cost_base: if already_applied { Some(cents(approved_base)?) } else { None },
        approved_days: already_applied.then_some(approved_days),
        baseline_fx_missing: unrated,
        cost,
        schedule: Schedule { current_end_date, projected_end_date, days_added, finish_moves: days_added > 0 },
        evm,
        boq: Bill {
            item_count,
            sections_added: i64::from(item_count > 0 && !already_applied),
            positions_added: if already_applied { 0 } else { item_count },
            positions_applied,
            target_boq_name,
            target_boq_ambiguous,
        },
        notes,
    };
    Ok((impact, event))
}

async fn read(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Order, Stop> {
    let order: Option<Order> = sqlx::query_as(ONE).bind(ctx.id("order_id")?).fetch_optional(change.db()).await?;
    let order = order.ok_or_else(missing)?;
    projects::check(&ctx.pool, &order.project_id.0, user, Rule::Shared).await?;
    Ok(order)
}

async fn simulate(ctx: Ctx, user: Principal, asked: Asked, mut change: Change) -> Result<Written, Stop> {
    let order = read(&ctx, &user, &mut change).await?;
    let (impact, event) = impact(&ctx, &mut change, &order, &asked).await?;
    let reply = Reply::json(&impact)?;
    Ok(change.done(reply, History::Silent("a projection changes nothing"), Events::Send(vec![event])))
}

/// The ten latest projections stay with the order.
fn kept(metadata: &Map<String, Value>, at: &str, snapshot: Value) -> Result<Map<String, Value>, Stop> {
    let mut metadata = metadata.clone();
    let mut scenarios = match metadata.get("simulations") {
        Some(Value::Array(earlier)) => earlier.clone(),
        Some(other) if truthy(other) => return Err(ODD),
        _ => Vec::new(),
    };
    scenarios.push(json!({"at": at, "snapshot": snapshot}));
    let old = scenarios.len().saturating_sub(10);
    metadata.insert("simulations".to_owned(), Value::Array(scenarios.split_off(old)));
    Ok(metadata)
}

async fn publish(ctx: Ctx, user: Principal, asked: Asked, mut change: Change) -> Result<Written, Stop> {
    sqlx::query("SELECT 1 FROM oe_changeorders_order WHERE id = $1 FOR NO KEY UPDATE")
        .bind(ctx.id("order_id")?)
        .execute(change.db())
        .await?;
    let order = read(&ctx, &user, &mut change).await?;
    let (impact, event) = impact(&ctx, &mut change, &order, &asked).await?;
    let snapshot = serde_json::to_value(&impact).map_err(|_| ODD)?;
    let at = change.now().await?.replace('Z', "+00:00");
    let metadata = kept(&order.metadata.0, &at, snapshot.clone())?;
    sqlx::query(
        "UPDATE oe_changeorders_order SET metadata = $2::text::json, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&order.id.0)
    .bind(dumps(&Value::Object(metadata)))
    .execute(change.db())
    .await?;
    let order: Order = sqlx::query_as(ONE).bind(&order.id.0).fetch_one(change.db()).await?;
    let mut shown = finished(&ctx, vec![order]).await?;
    let shown = shown.pop().ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Change order not found"))?;
    let reply = Reply::json(&shown)?.ordered_as(&snapshot)?;
    Ok(change.done(reply, History::Silent("Python logs no kept projection"), Events::Send(vec![event])))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn num(text: &str) -> Num {
        Num::read(text).ok().flatten().unwrap()
    }

    #[test]
    fn a_projection() {
        let before = Before { bac: num("100000.00"), ev: num("40000.00"), ac: num("50000.00") };
        let (cost, evm) = project(&before, num("2500.00")).ok().unwrap();
        assert_eq!((cost.budget_after.as_str(), cost.pct_of_budget), ("102500.00", 2.5));
        assert_eq!((evm.spi.as_str(), evm.cpi.as_str()), ("0.4", "0.8"));
        assert_eq!((evm.eac_before.as_str(), evm.eac_after.as_str()), ("125000.00", "128125.00"));
        assert_eq!((evm.vac_before.as_str(), evm.vac_after.as_str()), ("-25000.00", "-25625.00"));
        let nothing = Before { bac: Num::ZERO, ev: Num::ZERO, ac: Num::ZERO };
        let (cost, evm) = project(&nothing, num("5")).ok().unwrap();
        assert_eq!((cost.pct_of_budget, evm.cpi.as_str(), evm.eac_after.as_str()), (0.0, "0", "5.00"));
    }

    #[test]
    fn currencies_without_a_rate_are_named() {
        let stored =
            r#"[{"code": "usd ", "rate": "0.925"}, {"code": "CHF", "rate": 1.05}, {"code": "GBP", "rate": 0}]"#;
        let rates = Rates::read("EUR".to_owned(), 2, stored).ok().unwrap();
        let amounts = [("USD", num("100")), ("", num("1")), ("JPY", num("7")), ("chf", num("10")), ("GBP", num("1"))];
        let (total, missing) = rates.sum(amounts).ok().unwrap();
        assert_eq!((total.to_string(), missing), ("112.00".to_owned(), vec!["JPY".to_owned(), "GBP".to_owned()]));
    }

    #[test]
    fn only_ten_are_kept() {
        let earlier: Vec<Value> = (0..12).map(|at| json!(at)).collect();
        let metadata = json!({"simulations": earlier, "z": 1});
        let metadata = kept(metadata.as_object().unwrap(), "now", json!({})).ok().unwrap();
        let scenarios = metadata["simulations"].as_array().unwrap();
        assert_eq!((scenarios.len(), &scenarios[0], metadata.len()), (10, &json!(3), 2));
        assert_eq!(index(num("100")).ok().unwrap(), "100");
    }
}
