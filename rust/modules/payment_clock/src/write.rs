//! A clock is closed: the application goes, its notices and register entries with it. And the shipped
//! regimes are written over the stored ones. Python keeps no history of either and publishes no event.

use std::sync::Arc;

use http::StatusCode;
use oe_core::{Change, Ctx, Events, History, Principal, Refusal, Reply, Rule, Stop, Written, projects};
use serde::Serialize;
use serde_json::Value;

#[derive(Serialize)]
struct Reloaded {
    created: usize,
    updated: usize,
    unchanged: usize,
}

/// A regime that already reads as shipped keeps the time of its last change.
const RELOAD: &str = "UPDATE oe_payment_clock_regime t SET \
     (jurisdiction, country_code, statute, statute_reference, due_date_basis, due_date_days, \
     due_date_day_basis, payment_notice_basis, payment_notice_days, payment_notice_day_basis, \
     final_date_basis, final_date_days, final_date_day_basis, pay_less_days, pay_less_day_basis, \
     no_notice_effect, interest_basis, interest_reference_rate, interest_margin_percent, \
     interest_fixed_percent, interest_statute, notes, applies_from, min_contract_value, \
     min_contract_value_supply, private_scope_rule, early_claim_counts_from_billing_date, \
     adjudication_window_days, conditional_payment_void) = \
     (SELECT r.jurisdiction, r.country_code, r.statute, r.statute_reference, r.due_date_basis, \
     r.due_date_days, r.due_date_day_basis, r.payment_notice_basis, r.payment_notice_days, \
     r.payment_notice_day_basis, r.final_date_basis, r.final_date_days, r.final_date_day_basis, \
     r.pay_less_days, r.pay_less_day_basis, r.no_notice_effect, r.interest_basis, \
     r.interest_reference_rate, r.interest_margin_percent, r.interest_fixed_percent, \
     r.interest_statute, r.notes, r.applies_from, r.min_contract_value, r.min_contract_value_supply, \
     r.private_scope_rule, r.early_claim_counts_from_billing_date, r.adjudication_window_days, \
     r.conditional_payment_void \
     FROM jsonb_populate_record(t, e.entry) r), updated_at = $2::text::timestamptz \
     FROM jsonb_array_elements($1::text::jsonb) AS e(entry) \
     WHERE t.code = e.entry->>'code' AND to_jsonb(t) <> to_jsonb(jsonb_populate_record(t, e.entry))";

pub async fn reload(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let shipped: Arc<Vec<Value>> = ctx.registry("tables/payment_regimes.json")?;
    let stored: Vec<String> =
        sqlx::query_scalar("SELECT code FROM oe_payment_clock_regime").fetch_all(change.db()).await?;
    let known = |regime: &Value| stored.iter().any(|code| Some(code.as_str()) == regime["code"].as_str());
    if !shipped.iter().all(known) {
        return Err(Stop::Forward("a shipped regime is not stored yet"));
    }
    let entries = serde_json::to_string(&*shipped).map_err(|_| Stop::Forward("the shipped regimes"))?;
    let now = change.now().await?;
    sqlx::query(RELOAD).bind(entries).bind(now).execute(change.db()).await?;
    let reply = Reply::json(&Reloaded { created: 0, updated: shipped.len(), unchanged: 0 })?;
    let history = History::Silent("Python writes none for this");
    Ok(change.done(reply, history, Events::Silent("and publishes no event")))
}

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("application_id")?;
    let (project, regime): (String, bool) = sqlx::query_as(
        "SELECT a.project_id, EXISTS (SELECT 1 FROM oe_payment_clock_regime r WHERE r.id = a.regime_id) \
         FROM oe_payment_clock_application a WHERE a.id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?
    .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Payment application not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if !regime {
        return Err(Stop::Forward("an application without its regime"));
    }
    sqlx::query("DELETE FROM oe_payment_clock_application WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("Python writes none for this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("and publishes no event")))
}
