//! The finance dashboard: invoice, budget and payment totals in one currency beside the cost position.

use std::collections::{BTreeSet, HashMap};

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop,
    num::{Num, float_of, sure},
    registry::Currencies,
    stored::failed,
};
use serde_json::{Value, json};

use crate::{
    MISSING,
    committed::{dec, json_of},
    named,
    position::{self, Sums, add},
};

pub(crate) fn routes(module: Module) -> Module {
    let read = Access::NoProject {
        permission: Some("finance.read"),
        reason: "the handler checks a named project and keeps to those the caller can open",
    };
    module.get("finance_dashboard", "/api/v1/finance/dashboard/", read, State::On, dashboard)
}

/// `accessible_project_ids`: `$1` caller, `$2` administrator.
const ACCESSIBLE: &str = "SELECT j.id FROM oe_projects_project j WHERE $2 OR j.owner_id = $1 \
    OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
    WHERE m.user_id = $1) OR COALESCE(j.legal_entity_id, \
    (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
    IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $1)";

/// `_project_fx_map`
fn fx_map(rates: &Value) -> Result<HashMap<String, String>, Stop> {
    let text = |value: &Value| match value {
        Value::String(value) => Ok(value.trim().to_owned()),
        Value::Number(number) if number.as_f64() == Some(0.0) => Ok(String::new()),
        Value::Number(number) if !number.to_string().contains('e') => Ok(number.to_string()),
        Value::Null | Value::Bool(false) => Ok(String::new()),
        _ => Err(Stop::Forward("an exchange rate Python reads")),
    };
    let mut found = HashMap::new();
    for entry in rates.as_array().into_iter().flatten().filter(|entry| entry.is_object()) {
        let (code, rate) = (text(&entry["code"])?.to_uppercase(), text(&entry["rate"])?);
        if !code.is_empty() && !rate.is_empty() {
            found.insert(code, rate);
        }
    }
    Ok(found)
}

/// `_convert_to_base`, before its rounding: a currency without a rate keeps its own units.
fn convert(
    amounts: &Sums,
    base: &str,
    rates: &HashMap<String, String>,
    missing: &mut BTreeSet<String>,
) -> Result<Num, Stop> {
    let mut total = Num::ZERO;
    for (code, amount) in amounts {
        let code = code.trim().to_uppercase();
        let mut value = *amount;
        if !code.is_empty() && code != base {
            match rates.get(&code) {
                Some(rate) => {
                    let rate = Num::read(rate)?.unwrap_or(Num::ONE);
                    if rate.is_positive() {
                        value = value.times(rate)?;
                    }
                }
                None => {
                    missing.insert(code);
                }
            }
        }
        total = total.plus(value)?;
    }
    Ok(total)
}

#[derive(Default)]
struct Invoices {
    payable: Sums,
    receivable: Sums,
    overdue: Sums,
    overdue_count: i64,
    statuses: HashMap<String, i64>,
}

async fn invoices(ctx: &Ctx, projects: &[String]) -> Result<Invoices, Stop> {
    let rows: Vec<(String, String, Option<String>, i64, Option<String>, i64, Option<String>)> = sqlx::query_as(
        "SELECT invoice_direction, status, currency_code, count(*), sum(amount_total::numeric)::text, \
         count(*) FILTER (WHERE due_date < to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD') AND due_date <> ''), \
         sum(amount_total::numeric) FILTER (WHERE due_date < to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD') \
         AND due_date <> '')::text FROM oe_finance_invoice WHERE project_id = ANY($1) GROUP BY 1, 2, 3",
    )
    .bind(projects)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut found = Invoices::default();
    for (direction, status, currency, count, total, late, late_total) in rows {
        let currency = currency.unwrap_or_default();
        *found.statuses.entry(status.clone()).or_default() += count;
        if status == "paid" || status == "cancelled" {
            continue;
        }
        let amount = dec(total.as_deref())?;
        match direction.as_str() {
            "payable" => add(&mut found.payable, &currency, amount)?,
            "receivable" => add(&mut found.receivable, &currency, amount)?,
            _ => {}
        }
        if late > 0 {
            found.overdue_count += late;
            add(&mut found.overdue, &currency, dec(late_total.as_deref())?)?;
        }
    }
    Ok(found)
}

#[derive(Default)]
struct Budgets {
    original: Sums,
    revised: Sums,
    committed: Sums,
    actual: Sums,
    outturn: Sums,
}

async fn budgets(ctx: &Ctx, projects: &[String]) -> Result<Budgets, Stop> {
    type Row = (Option<String>, String, String, String, String, String);
    let rows: Vec<Row> = sqlx::query_as(
        "SELECT currency_code, COALESCE(sum(original_budget::numeric), 0)::text, \
         COALESCE(sum(revised_budget::numeric), 0)::text, COALESCE(sum(committed::numeric), 0)::text, \
         COALESCE(sum(actual::numeric), 0)::text, COALESCE(sum(CASE WHEN forecast_final::numeric > 0 \
         THEN forecast_final::numeric ELSE committed::numeric + actual::numeric END), 0)::text \
         FROM oe_finance_budget WHERE project_id = ANY($1) GROUP BY 1",
    )
    .bind(projects)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut found = Budgets::default();
    for (currency, original, revised, committed, actual, outturn) in rows {
        let currency = currency.unwrap_or_default();
        add(&mut found.original, &currency, dec(Some(&original))?)?;
        add(&mut found.revised, &currency, dec(Some(&revised))?)?;
        add(&mut found.committed, &currency, dec(Some(&committed))?)?;
        add(&mut found.actual, &currency, dec(Some(&actual))?)?;
        add(&mut found.outturn, &currency, dec(Some(&outturn))?)?;
    }
    Ok(found)
}

/// `_change_order_only_baselines`: the original budget of projects whose rows are all change orders.
async fn baselines(ctx: &Ctx, projects: &[String], budgets: &mut Budgets) -> Result<(), Stop> {
    let rows: Vec<(String, Option<String>, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT b.project_id, b.currency_code, b.original_budget::text, b.revised_budget::text \
         FROM oe_finance_budget b WHERE b.project_id IN (SELECT project_id FROM oe_finance_budget \
         WHERE project_id = ANY($1) GROUP BY project_id \
         HAVING count(*) = count(metadata->>'change_order_id')) ORDER BY b.project_id, b.id",
    )
    .bind(projects)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    if rows.is_empty() {
        return Ok(());
    }
    let mut deltas: HashMap<String, Vec<(String, Num)>> = HashMap::new();
    for (project, currency, original, revised) in rows {
        let effect = dec(revised.as_deref())?.minus(dec(original.as_deref())?)?;
        let currency = currency.unwrap_or_default().trim().to_uppercase();
        deltas.entry(project).or_default().push((currency, effect));
    }
    let ids: Vec<&str> = deltas.keys().map(String::as_str).collect();
    let found: Vec<(String, Option<String>, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT id, currency, budget_estimate::text, fx_rates::text FROM oe_projects_project \
         WHERE id = ANY($1) ORDER BY id",
    )
    .bind(&ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    for (project, currency, estimate, rates) in found {
        let Some(estimate) = estimate.filter(|estimate| !estimate.is_empty()) else { continue };
        let Some(estimate) = Num::read(&estimate)? else { continue };
        let base = currency.unwrap_or_default().trim().to_uppercase();
        let rates = fx_map(&json_of(rates.as_deref())?)?;
        let mut written_back = Num::ZERO;
        for (code, effect) in deltas.get(&project).into_iter().flatten() {
            let mut effect = *effect;
            if !code.is_empty() && !base.is_empty() && *code != base {
                // No rate: the approval never wrote it into the project's figure.
                let Some(rate) = rates.get(code) else { continue };
                let rate = Num::read(rate)?.unwrap_or(Num::ONE);
                if rate.is_positive() {
                    effect = effect.times(rate)?;
                }
                effect = effect.round(ctx.registry::<Currencies>(Currencies::FILE)?.minor_units(&base))?;
            }
            written_back = written_back.plus(effect)?;
        }
        let baseline = estimate.minus(written_back)?;
        if baseline.is_positive() {
            add(&mut budgets.original, &base, baseline)?;
            add(&mut budgets.revised, &base, baseline)?;
        }
    }
    Ok(())
}

/// Payments net of refunds per invoice direction and payment currency.
async fn cash(ctx: &Ctx, projects: &[String]) -> Result<(Sums, Sums, Sums), Stop> {
    let rows: Vec<(Option<String>, Option<String>, String)> = sqlx::query_as(
        "SELECT i.invoice_direction, p.currency_code, \
         COALESCE(sum(CASE WHEN p.is_refund THEN -p.amount::numeric ELSE p.amount::numeric END), 0)::text \
         FROM oe_finance_payment p JOIN oe_finance_invoice i ON i.id = p.invoice_id \
         WHERE i.project_id = ANY($1) GROUP BY 1, 2",
    )
    .bind(projects)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let (mut all, mut received, mut paid) = (Sums::new(), Sums::new(), Sums::new());
    for (direction, currency, total) in rows {
        let (currency, total) = (currency.unwrap_or_default(), dec(Some(&total))?);
        add(&mut all, &currency, total)?;
        match direction.as_deref() {
            Some("receivable") => add(&mut received, &currency, total)?,
            Some("payable") => add(&mut paid, &currency, total)?,
            _ => {}
        }
    }
    Ok((all, received, paid))
}

/// The currency most rows of a table carry.
async fn dominant(ctx: &Ctx, sql: &'static str, projects: &[String]) -> Result<String, Stop> {
    let found: Option<String> =
        sqlx::query_scalar(sql).bind(projects).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Ok(found.unwrap_or_default())
}

/// A fraction both languages write alike.
fn float(value: Num) -> Result<f64, Stop> {
    sure(float_of(&value.to_string())?.ok_or(MISSING)?)
}

async fn dashboard(ctx: Ctx, user: Principal) -> Outcome {
    let project = named(&ctx, &user).await?;
    let projects: Vec<String> = match project {
        Some(project) => vec![project.to_owned()],
        None => sqlx::query_scalar(ACCESSIBLE)
            .bind(&user.id)
            .bind(user.is_admin())
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?,
    };
    let invoices = invoices(&ctx, &projects).await?;
    let mut budgets = budgets(&ctx, &projects).await?;
    baselines(&ctx, &projects, &mut budgets).await?;
    let (payments, received, paid_out) = cash(&ctx, &projects).await?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    let position = position::load(&mut db, &projects).await?;

    let (mut base, mut rates) = (String::new(), HashMap::new());
    if let Some(project) = project {
        let found: Option<(Option<String>, Option<String>)> =
            sqlx::query_as("SELECT currency, fx_rates::text FROM oe_projects_project WHERE id = $1")
                .bind(project)
                .fetch_optional(&ctx.pool)
                .await
                .map_err(failed)?;
        if let Some((currency, fx)) = found {
            base = currency.unwrap_or_default().trim().to_uppercase();
            rates = fx_map(&json_of(fx.as_deref())?)?;
        }
    }
    let mut currency = base;
    if currency.is_empty() {
        currency = dominant(
            &ctx,
            "SELECT currency_code FROM oe_finance_budget WHERE currency_code <> '' AND project_id = ANY($1) \
             GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1",
            &projects,
        )
        .await?;
    }
    if currency.is_empty() {
        currency = dominant(
            &ctx,
            "SELECT currency_code FROM oe_finance_invoice WHERE currency_code <> '' AND project_id = ANY($1) \
             GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1",
            &projects,
        )
        .await?;
    }
    let stored = [
        &invoices.payable,
        &invoices.receivable,
        &invoices.overdue,
        &budgets.original,
        &budgets.revised,
        &budgets.committed,
        &budgets.actual,
        &payments,
    ];
    let in_play: BTreeSet<&String> = stored
        .into_iter()
        .flat_map(|sums| sums.keys())
        .filter(|code| !code.is_empty())
        .chain(position.currencies())
        .collect();

    let places = ctx.registry::<Currencies>(Currencies::FILE)?.minor_units(&currency);
    let based = currency.trim().to_uppercase();
    let mut missing = BTreeSet::new();
    let mut to_base = |sums: &Sums| -> Result<Num, Stop> { convert(sums, &based, &rates, &mut missing)?.round(places) };
    let payable = to_base(&invoices.payable)?;
    let receivable = to_base(&invoices.receivable)?;
    let overdue = to_base(&invoices.overdue)?;
    let original = to_base(&budgets.original)?;
    let revised = to_base(&budgets.revised)?;
    let committed = to_base(&position.committed)?;
    let invoiced = to_base(&position.invoiced)?;
    let actual = to_base(&position.actual)?;
    let paid = to_base(&position.paid)?;
    let over = to_base(&position.over_commitment)?;
    let mut outturn = to_base(&budgets.outturn)?;
    let spent = committed.plus(actual)?;
    if spent.compare(outturn)?.is_gt() {
        outturn = spent;
    }
    let total_payments = to_base(&payments)?;
    let cash_flow = to_base(&received)?.minus(to_base(&paid_out)?)?;
    let share = |part: Num| -> Result<Num, Stop> {
        if revised.is_positive() { part.over(revised)?.times(Num::HUNDRED) } else { Ok(Num::ZERO) }
    };
    let (consumed, pledged) = (share(actual)?, share(outturn)?);
    let level = if !pledged.compare(Num::read("95")?.ok_or(MISSING)?)?.is_lt() {
        "critical"
    } else if !pledged.compare(Num::read("80")?.ok_or(MISSING)?)?.is_lt() {
        "caution"
    } else {
        "normal"
    };
    let money = |value: Num| -> Result<Value, Stop> { Ok(json!(value.round(places)?.to_string())) };
    let count = |status: &str| invoices.statuses.get(status).copied().unwrap_or(0);
    Reply::json(&json!({
        "total_payable": money(payable)?,
        "total_receivable": money(receivable)?,
        "total_overdue": money(overdue)?,
        "overdue_count": invoices.overdue_count,
        "invoices_draft": count("draft"),
        "invoices_pending": count("pending"),
        "invoices_approved": count("approved") + count("sent"),
        "invoices_paid": count("paid"),
        "total_budget_original": money(original)?,
        "total_budget_revised": money(revised)?,
        "total_committed": money(committed)?,
        "total_invoiced": money(invoiced)?,
        "total_actual": money(actual)?,
        "total_paid": money(paid)?,
        "total_over_commitment": money(over)?,
        "total_variance": money(revised.minus(outturn)?)?,
        "budget_consumed_pct": float(consumed.round_even(1)?)?,
        "budget_warning_level": level,
        "total_payments": money(total_payments)?,
        "cash_flow_net": float(cash_flow.round(places)?)?,
        "currency": currency,
        "mixed_currencies": in_play.len() > 1,
        "missing_fx_rates": missing,
    }))
}
