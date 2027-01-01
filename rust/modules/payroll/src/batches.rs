//! A batch on its way: submitted, approved, which puts its cost on the budget, and posted to the ledger.

use std::collections::BTreeSet;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, History, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    finance::settle::{STAMP, sha256},
    new_id,
    num::Num,
    projects,
    stored::failed,
    text::py_strip,
};
use serde_json::{Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{
    NO_BATCH,
    deductions::{amount, detail, sum},
    labour::{Cost, Day, settle},
};

const TABLE: &str = "oe_payroll_batch";
const KIND: &str = "payroll_batch";
const NO_HISTORY: History = History::Silent("Python logs no activity for this");
const UNCHANGED: Events = Events::Silent("the batch is there already, so Python changes and tells nothing");

#[derive(FromRow)]
struct Batch {
    id: String,
    project_id: String,
    period_label: String,
    status: String,
    currency: String,
    total_amount: String,
}

#[derive(FromRow)]
struct Entry {
    resource_id: Option<String>,
    worker: String,
    work_date: Option<String>,
    hours: String,
    amount: String,
}

fn refusal(status: StatusCode, detail: impl Into<Value>) -> Stop {
    Refusal::new(status, detail).into()
}

fn told(name: &'static str, batch: &str, data: Value) -> Event {
    Event { name, source_module: "oe_payroll", object: format!("payroll_batch:{batch}"), data }
}

/// The batch for a change, once its project is known to be open to the caller.
async fn held(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Batch, Stop> {
    let batch: Option<Batch> = sqlx::query_as(
        "SELECT id, project_id, period_label, status, currency, total_amount FROM oe_payroll_batch WHERE id = $1 \
         FOR UPDATE",
    )
    .bind(ctx.id("batch_id")?)
    .fetch_optional(change.db())
    .await?;
    let batch = batch.ok_or(NO_BATCH)?;
    projects::check(&ctx.pool, &batch.project_id, user, Rule::Shared).await?;
    Ok(batch)
}

async fn entries(db: &mut PgConnection, batch: &str) -> Result<Vec<Entry>, Stop> {
    sqlx::query_as(
        "SELECT resource_id, worker, work_date, hours, amount FROM oe_payroll_entry WHERE batch_id = $1 \
         ORDER BY work_date, worker",
    )
    .bind(batch)
    .fetch_all(db)
    .await
    .map_err(failed)
}

/// What the batch pays: its payslips as they are now, or its stored total when it has none.
fn total(batch: &Batch, entries: &[Entry]) -> Result<Num, Stop> {
    if entries.is_empty() {
        return amount(&batch.total_amount)?.round_even(2);
    }
    let amounts: Vec<String> = entries.iter().map(|entry| entry.amount.clone()).collect();
    sum(&amounts)
}

/// Set the new state with the time and the user of the step, and answer with the whole batch.
async fn moved(
    mut change: Change,
    user: &Principal,
    batch: &str,
    status: &'static str,
    (at, by): (&'static str, &'static str),
    ledger: Option<String>,
    events: Vec<Event>,
) -> Result<Written, Stop> {
    let now = change.now().await?;
    let mut update = Update::new(TABLE);
    update.put("status", status, "");
    update.put(at, now, "::text::timestamptz");
    update.put(by, user.id.clone(), "");
    if let Some(ledger) = ledger {
        update.put("gl_transaction_ref", ledger, "");
    }
    update.run(batch, change.db()).await?;
    let reply = Reply::json(&detail(&mut change, batch).await?)?;
    Ok(change.done(reply, NO_HISTORY, Events::Send(events)))
}

async fn unchanged(mut change: Change, batch: &str) -> Result<Written, Stop> {
    let reply = Reply::json(&detail(&mut change, batch).await?)?;
    Ok(change.done(reply, NO_HISTORY, UNCHANGED))
}

pub async fn submit_batch(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let batch = held(&ctx, &user, &mut change).await?;
    match batch.status.as_str() {
        "submitted" => return unchanged(change, &batch.id).await,
        "draft" => {}
        status => {
            let detail = format!("Cannot submit a batch in status '{status}' (must be 'draft').");
            return Err(refusal(StatusCode::BAD_REQUEST, detail));
        }
    }
    let data = json!({"project_id": batch.project_id, "batch_id": batch.id});
    let events = vec![told("payroll.batch.submitted", &batch.id, data)];
    moved(change, &user, &batch.id, "submitted", ("submitted_at", "submitted_by"), None, events).await
}

/// Two batches over the same days must not both put their cost on the budget.
async fn refuse_days_already_paid(db: &mut PgConnection, batch: &Batch) -> Result<(), Stop> {
    let days: BTreeSet<String> = sqlx::query_scalar(
        "SELECT DISTINCT e.worker || ' ' || e.work_date FROM oe_payroll_entry e \
         WHERE e.batch_id = $1 AND e.work_date <> '' AND EXISTS ( \
             SELECT 1 FROM oe_payroll_entry o JOIN oe_payroll_batch b ON b.id = o.batch_id \
              WHERE b.project_id = $2 AND b.id <> $1 AND b.status IN ('approved', 'posted') \
                AND o.work_date = e.work_date \
                AND COALESCE(o.resource_id, o.worker) = COALESCE(e.resource_id, e.worker))",
    )
    .bind(&batch.id)
    .bind(&batch.project_id)
    .fetch_all(db)
    .await?
    .into_iter()
    .collect();
    if days.is_empty() {
        return Ok(());
    }
    let detail = json!({
        "code": "payroll_days_already_paid",
        "message": "Some days of this batch are already paid by another approved batch",
        "days": days.into_iter().take(50).collect::<Vec<_>>(),
    });
    Err(refusal(StatusCode::CONFLICT, detail))
}

pub async fn finalize_batch(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let batch = held(&ctx, &user, &mut change).await?;
    match batch.status.as_str() {
        "approved" | "posted" => return unchanged(change, &batch.id).await,
        "draft" | "submitted" => {}
        status => {
            let detail = format!("Cannot approve a batch in status '{status}' (must be 'draft' or 'submitted').");
            return Err(refusal(StatusCode::BAD_REQUEST, detail));
        }
    }
    refuse_days_already_paid(change.db(), &batch).await?;
    let entries = entries(change.db(), &batch.id).await?;
    let total = total(&batch, &entries)?;
    let currency = py_strip(&batch.currency).to_uppercase();
    let (mut events, mut line) = (Vec::new(), None);
    if total.is_positive() {
        if currency.is_empty() {
            let detail = "Batch has no currency - cannot post labour cost to the budget.";
            return Err(refusal(StatusCode::BAD_REQUEST, detail));
        }
        let day = |entry: Entry| Day {
            worker: entry.resource_id,
            date: entry.work_date.unwrap_or_default(),
            hours: entry.hours,
        };
        let days: Vec<Day> = entries.into_iter().map(day).collect();
        let cost = Cost {
            project: &batch.project_id,
            amount: total,
            currency: &currency,
            kind: KIND,
            source: &batch.id,
            key: sha256(&batch.id),
            payer: &batch.id,
        };
        line = Some(settle(change.db(), cost, &days, &mut events).await?);
    }
    let data = json!({
        "project_id": batch.project_id,
        "batch_id": batch.id,
        "amount": total.to_string(),
        "currency": currency,
        "budget_line_id": line,
    });
    events.push(told("payroll.batch.finalized", &batch.id, data));
    moved(change, &user, &batch.id, "approved", ("approved_at", "approved_by"), None, events).await
}

/// The accrual of the wages, `FinanceService.create_ledger_transaction`: what the work cost against what is owed.
async fn accrue(
    db: &mut PgConnection,
    user: &Principal,
    batch: &Batch,
    total: Num,
    currency: &str,
    ledger: &str,
) -> Result<(), Stop> {
    let held: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_finance_ledger WHERE transaction_ref = $1)")
        .bind(ledger)
        .fetch_one(&mut *db)
        .await?;
    if held {
        return Ok(());
    }
    let posted_at: String = sqlx::query_scalar(STAMP).fetch_one(&mut *db).await?;
    let source = sha256(&format!("{}|{ledger}|{KIND}|{}", batch.project_id, batch.id));
    let key: String = format!("auto:{source}").chars().take(64).collect();
    let description = format!("Payroll batch {}", batch.period_label);
    for (account, debit, credit) in [("5000", total, Num::ZERO), ("2100", Num::ZERO, total)] {
        sqlx::query(
            "INSERT INTO oe_finance_ledger (id, project_id, transaction_ref, account_code, description, debit_amount, \
             credit_amount, currency_code, posted_at, source_type, source_id, is_reversal, created_by, \
             idempotency_key) VALUES ($1, $2, $3, $4, $5, $6::text::numeric, $7::text::numeric, $8, $9, $10, $11, \
             false, $12, $13)",
        )
        .bind(new_id())
        .bind(&batch.project_id)
        .bind(ledger)
        .bind(account)
        .bind(py_strip(&description))
        .bind(debit.to_string())
        .bind(credit.to_string())
        .bind(currency)
        .bind(&posted_at)
        .bind(KIND)
        .bind(&batch.id)
        .bind(&user.id)
        .bind(&key)
        .execute(&mut *db)
        .await?;
    }
    Ok(())
}

pub async fn post_batch(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let batch = held(&ctx, &user, &mut change).await?;
    match batch.status.as_str() {
        "posted" => return unchanged(change, &batch.id).await,
        "approved" => {}
        status => {
            let detail = format!("Cannot post a batch in status '{status}' (must be 'approved').");
            return Err(refusal(StatusCode::BAD_REQUEST, detail));
        }
    }
    let total = total(&batch, &entries(change.db(), &batch.id).await?)?;
    let currency = py_strip(&batch.currency).to_uppercase();
    let ledger = format!("PAYROLL-{}", batch.id);
    if total.is_positive() {
        if currency.is_empty() {
            let detail = "Batch has no currency - cannot post to the ledger.";
            return Err(refusal(StatusCode::BAD_REQUEST, detail));
        }
        accrue(change.db(), &user, &batch, total, &currency, &ledger).await?;
    }
    let data = json!({
        "project_id": batch.project_id,
        "batch_id": batch.id,
        "amount": total.to_string(),
        "currency": currency,
        "gl_transaction_ref": ledger,
    });
    let events = vec![told("payroll.batch.posted", &batch.id, data)];
    moved(change, &user, &batch.id, "posted", ("posted_at", "posted_by"), Some(ledger), events).await
}
