//! A pay application that finance has paid: `mark_paid` and `finance_bridge.settle_payable`. Its
//! payable is approved, paid with the retention held back, and brought to the budget.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, History, Module, Principal, Refusal, Reply, State, Stop, Update,
    Written,
    finance::{budget_sync, id_of, in_turn, settle},
    registry::Currencies,
    stored::Record,
};
use oe_mod_finance::{payments::record_rest, posting};
use serde_json::{Map, Value, json};

use crate::{
    claims::{APPLICATION, NO_AGREEMENT, application, read, wanted},
    payables::{self, Terms},
    records::PaymentApplication,
};

const REASON: &str = "Subcontract payment";

pub(crate) fn routes(module: Module) -> Module {
    module.write(
        "mark_payment_paid",
        Method::POST,
        "/api/v1/subcontractors/payment-applications/{payment_id}/mark-paid",
        Access::NoProject {
            permission: Some("subcontractors.approve_payment_finance"),
            reason: "the handler checks the project of the agreement",
        },
        State::On,
        mark_paid,
    )
}

#[derive(sqlx::FromRow)]
struct Invoice {
    project_id: String,
    status: String,
    invoice_direction: String,
    invoice_number: Option<String>,
    invoice_date: Option<String>,
    scheduled_payment_date: Option<String>,
    contact_id: Option<String>,
    currency_code: Option<String>,
    subtotal: String,
    retention: String,
    total: String,
    purchase_order_id: Option<String>,
    agreement_id: Option<String>,
    metadata: Option<String>,
}

/// What the steps of one settlement leave behind, in order.
#[derive(Default)]
struct Trace {
    history: Vec<History>,
    events: Vec<Event>,
}

async fn mark_paid(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = wanted(&ctx, &user, &mut change).await?;
    let payment = row.id.0.clone();
    let terms = Terms::of(&mut change, &row.agreement_id.0).await?.ok_or(NO_AGREEMENT)?;
    payables::covered(&mut change, &payment, &terms).await?;
    if row.status != "finance_approved" {
        let text = format!("Invalid payment transition: {} -> paid", row.status);
        return Err(Refusal::new(StatusCode::BAD_REQUEST, text).into());
    }
    let now = change.now().await?;
    let mut update = Update::new(APPLICATION);
    update.put("status", "paid", "");
    update.put("paid_at", now, "::text::timestamptz");
    update.run(&payment, change.db()).await?;

    let invoice = payable(&mut change, &user, &row, &terms).await?;
    let mut trace = Trace::default();
    settle_payable(&ctx, &user, &mut change, &invoice, &mut trace).await?;

    let paid = row.approved_net_amount.as_ref().unwrap_or(&row.net_amount).to_string();
    trace.events.push(Event {
        name: "subcontractors.payment_application.paid",
        source_module: "subcontractors",
        object: format!("payment_application:{payment}"),
        data: json!({
            "payment_application_id": payment,
            "agreement_id": row.agreement_id.0,
            "net_amount": paid,
            "claimed_net_amount": row.net_amount.to_string(),
            "currency": row.currency,
        }),
    });
    let answer = application(&mut change, &payment).await?;
    Ok(change.done(Reply::json(&answer)?, History::Several(trace.history), Events::Send(trace.events)))
}

/// `raise_payable_for_pay_app`: the payable on file, or a new one where the approval raised none.
async fn payable(
    change: &mut Change,
    user: &Principal,
    row: &PaymentApplication,
    terms: &Terms,
) -> Result<String, Stop> {
    let mut metadata: Record = row.metadata.0.clone();
    let named = match metadata.get("payable_invoice_id") {
        None | Some(Value::Null) => None,
        Some(Value::String(named)) if named.is_empty() => None,
        Some(named) => Some(id_of(named.as_str())?.ok_or(Stop::Forward("a payable named in another way"))?),
    };
    if let Some(named) = named {
        in_turn(change.db(), "invoice", &named).await?;
        let status: Option<String> = sqlx::query_scalar("SELECT status FROM oe_finance_invoice WHERE id = $1")
            .bind(&named)
            .fetch_optional(change.db())
            .await?;
        match status.as_deref() {
            Some("cancelled") => return Err(Stop::Forward("a cancelled payable that comes back as a draft")),
            Some(_) => return Ok(named),
            None => {}
        }
    }
    let gross = read(&row.approved_gross_amount.as_ref().unwrap_or(&row.gross_amount).to_string())?;
    let retention = read(&row.approved_retention_amount.as_ref().unwrap_or(&row.retention_amount).to_string())?;
    let invoice = payables::raise(change, user, row, terms, gross, retention).await?;
    metadata.insert("payable_invoice_id".to_owned(), invoice.clone().into());
    let mut update = Update::new(APPLICATION);
    update.put("metadata", Value::Object(metadata).to_string(), "::text::json");
    update.run(&row.id.0, change.db()).await?;
    payables::name_waivers(change, &row.id.0, &invoice).await?;
    Ok(invoice)
}

async fn settle_payable(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    invoice: &str,
    trace: &mut Trace,
) -> Result<(), Stop> {
    let found: Invoice = sqlx::query_as(
        "SELECT project_id, status, invoice_direction, invoice_number, invoice_date::text AS invoice_date, \
                scheduled_payment_date::text AS scheduled_payment_date, contact_id::text AS contact_id, \
                currency_code, COALESCE(amount_subtotal, 0)::text AS subtotal, \
                COALESCE(retention_amount, 0)::text AS retention, COALESCE(amount_total, 0)::text AS total, \
                purchase_order_id::text AS purchase_order_id, subcontract_agreement_id::text AS agreement_id, \
                metadata::text AS metadata \
           FROM oe_finance_invoice WHERE id = $1 FOR NO KEY UPDATE",
    )
    .bind(invoice)
    .fetch_one(change.db())
    .await?;
    if found.status == "paid" {
        return Ok(());
    }
    let metadata = oe_core::finance::json_of(found.metadata.as_deref())?;
    let ordered = found.purchase_order_id.is_some() || metadata.get("po_id").is_some_and(|order| !order.is_null());
    if ordered || found.invoice_direction != "payable" {
        return Err(Stop::Forward("a payable that was given to an order or turned round"));
    }
    // The waiver of the application was looked at before; of another one, Python looks at it.
    let application = metadata.get("payment_application_id").filter(|_| metadata["source"] == payables::SOURCE);
    let payment = ctx.id("payment_id")?;
    if application.is_some_and(|other| other.as_str() != Some(payment)) {
        return Err(Stop::Forward("a payable of another pay application"));
    }
    match found.status.as_str() {
        "draft" | "pending" => approve(ctx, user, change, invoice, &found, metadata, trace).await?,
        "approved" | "sent" => {}
        _ => return Err(Stop::Forward("a payable in a state Python judges")),
    }
    let currencies = ctx.registry::<Currencies>(Currencies::FILE)?;
    let key = format!("subcontract-pay:{invoice}");
    let earlier: Option<String> =
        sqlx::query_scalar("SELECT invoice_id::text FROM oe_finance_payment WHERE idempotency_key = $1 LIMIT 1")
            .bind(&key)
            .fetch_optional(change.db())
            .await?;
    let (recorded, reason) = match earlier {
        Some(other) if other != invoice => return Err(Stop::Forward("a payment key of another invoice")),
        Some(_) => (None, REASON),
        None => (Some(record_rest(change.db(), &currencies, invoice, &key).await?), "Settled by its payments"),
    };
    let paid = settle::pay_released(change.db(), &currencies, invoice, reason).await?;
    // Python notes the payment after the invoice it has settled.
    trace.history.push(paid.history);
    trace.history.extend(recorded);
    trace.events.extend(paid.events);
    Ok(())
}

/// `approve_invoice` of a payable that no order stands behind.
async fn approve(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    invoice: &str,
    found: &Invoice,
    metadata: Value,
    trace: &mut Trace,
) -> Result<(), Stop> {
    let agreement = match id_of(found.agreement_id.as_deref())? {
        Some(agreement) => Some(agreement),
        None => id_of(metadata["agreement_id"].as_str())?,
    };
    let payable = posting::Payable {
        project: found.project_id.clone(),
        invoice: invoice.to_owned(),
        contact: found.contact_id.clone(),
        number: found.invoice_number.clone(),
        date: found.invoice_date.clone(),
        scheduled: found.scheduled_payment_date.clone(),
        currency: found.currency_code.clone().unwrap_or_default(),
        subtotal: found.subtotal.clone(),
        retention: found.retention.clone(),
        total: found.total.clone(),
        agreement,
        metadata,
    };
    posting::allow(ctx, payable).await?;
    let now: String = sqlx::query_scalar(settle::STAMP).fetch_one(change.db()).await?;
    sqlx::query(
        "UPDATE oe_finance_invoice SET status = 'approved', approved_by = $2, approved_at = $3, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(invoice)
    .bind(&user.id)
    .bind(now)
    .execute(change.db())
    .await?;
    budget_sync::sync(change.db(), &found.project_id).await?;
    let mut facts = Map::new();
    facts.insert("invoice_number".to_owned(), json!(found.invoice_number));
    let row = Activity {
        entity_type: "invoice",
        entity_id: invoice.to_owned(),
        action: "status_changed",
        module: None,
        metadata: facts,
    };
    let moved = History::Moved { row, from: found.status.clone(), to: "approved".to_owned() };
    trace.history.push(moved.because(REASON));
    trace.events.push(Event {
        name: "invoice.approved",
        source_module: "finance",
        object: format!("invoice:{invoice}"),
        data: json!({
            "project_id": found.project_id,
            "invoice_id": invoice,
            "amount_total": found.total,
            "currency_code": found.currency_code.as_deref().unwrap_or_default(),
        }),
    });
    Ok(())
}
