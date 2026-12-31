//! `POST /finance/payments/` and `.../record-payment/`: a payment or refund against an invoice, with
//! the retainage held back. A payment that settles an approved invoice marks it paid. A replayed key
//! and every refusal are answered by Python.

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Events, Field, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop,
    Written,
    body::{self, id, stripped},
    moment, new_id,
    num::Num,
    projects,
    registry::Currencies,
    stored::{Id, Record},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use oe_core::finance::{budget_sync, in_turn, settle};

use crate::{MISSING, committed::dec};

pub(crate) fn routes(module: Module) -> Module {
    let record = Access::NoProject {
        permission: Some("finance.record_payment"),
        reason: "the handler checks the project of the invoice",
    };
    let module = module.write_body(
        "record_payment_with_withholding",
        Method::POST,
        "/api/v1/finance/invoices/{invoice_id}/record-payment/",
        record,
        State::On,
        record_payment,
    );
    module.write_body(
        "create_payment",
        Method::POST,
        "/api/v1/finance/payments/",
        Access::NoProject {
            permission: Some("finance.record_payment"),
            reason: "the handler checks the project of the invoice",
        },
        State::On,
        create_payment,
    )
}

struct NewPayment {
    invoice: String,
    date: String,
    amount: String,
    currency: String,
    rate: String,
    reference: Option<String>,
    key: Option<String>,
    refund: bool,
    claim: Option<String>,
    metadata: Record,
}

/// A positive plain decimal the column of this many places keeps as it was sent.
fn positive(places: usize) -> impl Fn(&Value) -> Option<String> {
    move |value| {
        let text = value.as_str()?.trim();
        let (whole, part) = text.split_once('.').unwrap_or((text, ""));
        let digits = |part: &str| part.bytes().all(|b| b.is_ascii_digit());
        (!whole.is_empty()
            && whole.len() <= 12
            && part.len() <= places
            && !text.ends_with('.')
            && digits(whole)
            && digits(part)
            && text.bytes().any(|b| matches!(b, b'1'..=b'9')))
        .then(|| text.to_owned())
    }
}

/// `^\d{4}-\d{2}-\d{2}$`, which does not ask whether the day exists.
fn dated(value: &Value) -> Option<String> {
    let text = value.as_str()?.trim();
    let shaped = text.len() == 10
        && text.bytes().enumerate().all(|(at, b)| if at == 4 || at == 7 { b == b'-' } else { b.is_ascii_digit() });
    shaped.then(|| text.to_owned())
}

impl Input for NewPayment {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Money held back is refused here, and the field has its own validator.
        for name in ["withholding_amount", "withholding_release_date"] {
            if !matches!(fields.get(name, |value| Some(value.clone()))?, Field::Absent) {
                return Err(Stop::Forward("retainage is recorded by another route"));
            }
        }
        Ok(Self {
            invoice: fields.get("invoice_id", id)?.required()?,
            date: fields.get("payment_date", dated)?.required()?,
            amount: fields.get("amount", positive(2))?.required()?,
            currency: fields.get("currency_code", stripped(0, 10))?.or(String::new())?,
            rate: fields.get("exchange_rate_snapshot", positive(6))?.or("1".to_owned())?,
            reference: fields.get("reference", stripped(0, 255))?.optional(),
            key: fields.get("idempotency_key", stripped(0, 64))?.optional(),
            refund: fields.get("is_refund", body::flag)?.or(false)?,
            claim: fields.get("source_claim_id", id)?.optional(),
            metadata: fields.get("metadata", body::record)?.or(Map::new())?,
        })
    }
}

#[derive(Serialize)]
struct Recorded {
    id: String,
    invoice_id: String,
    payment_date: String,
    amount: String,
    currency_code: String,
    exchange_rate_snapshot: String,
    reference: Option<String>,
    idempotency_key: Option<String>,
    is_refund: bool,
    withholding_amount: String,
    withholding_release_date: Option<String>,
    source_claim_id: Option<Id>,
    invoice_number: Option<String>,
    status: &'static str,
    metadata: Record,
    created_at: String,
    updated_at: String,
}

async fn create_payment(ctx: Ctx, user: Principal, sent: NewPayment, mut change: Change) -> Result<Written, Stop> {
    in_turn(change.db(), "invoice", &sent.invoice).await?;
    let found: Option<(String, String, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT project_id, status, currency_code, source_claim_id::text FROM oe_finance_invoice WHERE id = $1",
    )
    .bind(&sent.invoice)
    .fetch_optional(change.db())
    .await?;
    let (project, status, currency, claim) = found.ok_or(MISSING)?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if let Some(key) = sent.key.as_deref().filter(|key| !key.is_empty()) {
        let used: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_finance_payment WHERE idempotency_key = $1)")
                .bind(key)
                .fetch_one(change.db())
                .await?;
        if used {
            return Err(Stop::Forward("a replayed idempotency key"));
        }
    }
    if !sent.refund && status == "cancelled" {
        return Err(Stop::Forward("a cancelled invoice takes no payment"));
    }
    if sent.claim.is_some() && sent.claim != claim {
        return Err(Stop::Forward("another claim than the invoice was raised from"));
    }
    let currency = currency.unwrap_or_default();
    if !currency.is_empty()
        && !sent.currency.is_empty()
        && currency != sent.currency
        && Num::read(&sent.rate)?.is_some_and(|rate| rate.compare(Num::ONE).is_ok_and(|order| order.is_eq()))
    {
        return Err(Stop::Forward("another currency without a rate"));
    }
    if sent.refund {
        let paid_in = if sent.currency.is_empty() { &currency } else { &sent.currency }.trim().to_uppercase();
        let net: Option<String> = sqlx::query_scalar(
            "SELECT SUM(CASE WHEN is_refund THEN -amount ELSE amount END)::text FROM oe_finance_payment \
             WHERE invoice_id = $1 AND upper(btrim(COALESCE(NULLIF(currency_code, ''), $2))) = $3",
        )
        .bind(&sent.invoice)
        .bind(&currency)
        .bind(paid_in)
        .fetch_one(change.db())
        .await?;
        if dec(net.as_deref())?.minus(dec(Some(&sent.amount))?)?.is_negative() {
            return Err(Stop::Forward("a refund over what was paid"));
        }
    }
    let payment = new_id();
    let (created_at, updated_at): (String, String) = sqlx::query_as(concat!(
        "INSERT INTO oe_finance_payment (id, invoice_id, payment_date, amount, currency_code, \
         exchange_rate_snapshot, reference, idempotency_key, is_refund, withholding_amount, source_claim_id, \
         metadata) SELECT $1, $2, $3, $4::numeric, $5, $6::numeric, $7, $8, $9, 0, source_claim_id, \
         $10::text::json FROM oe_finance_invoice WHERE id = $2 RETURNING ",
        moment!("created_at"),
        ", ",
        moment!("updated_at")
    ))
    .bind(&payment)
    .bind(&sent.invoice)
    .bind(&sent.date)
    .bind(&sent.amount)
    .bind(&sent.currency)
    .bind(&sent.rate)
    .bind(&sent.reference)
    .bind(&sent.key)
    .bind(sent.refund)
    .bind(Value::Object(sent.metadata.clone()).to_string())
    .fetch_one(change.db())
    .await?;
    budget_sync::sync(change.db(), &project).await?;
    let metadata = json!({
        "invoice_id": sent.invoice,
        "amount": sent.amount,
        "currency_code": sent.currency,
        "payment_date": sent.date,
        "reference": sent.reference.clone().unwrap_or_default(),
    });
    let history = History::Rows(vec![Activity {
        entity_type: "payment",
        entity_id: payment.clone(),
        action: "created",
        module: None,
        metadata: metadata.as_object().cloned().unwrap_or_default(),
    }])
    .because("Payment recorded via create_payment()".to_owned());
    let reply = Reply::json(&Recorded {
        id: payment,
        invoice_id: sent.invoice,
        payment_date: sent.date,
        amount: sent.amount,
        currency_code: sent.currency,
        exchange_rate_snapshot: sent.rate,
        reference: sent.reference,
        idempotency_key: sent.key,
        is_refund: sent.refund,
        withholding_amount: "0".to_owned(),
        withholding_release_date: None,
        source_claim_id: claim.map(Id),
        invoice_number: None,
        status: "completed",
        metadata: sent.metadata,
        created_at,
        updated_at,
    })?;
    Ok(change.done(reply.created(), history, Events::Silent("Python publishes none for a payment")))
}

struct Settlement {
    date: String,
    amount: Option<String>,
    currency: String,
    rate: String,
    reference: Option<String>,
    key: Option<String>,
    withholding: Option<String>,
    release: Option<String>,
    metadata: Record,
}

/// A non-negative plain decimal of at most four places, which is rounded to the currency later.
fn figure(value: &Value) -> Option<String> {
    let text = value.as_str()?.trim();
    let (whole, part) = text.split_once('.').unwrap_or((text, ""));
    let digits = |part: &str| part.bytes().all(|b| b.is_ascii_digit());
    (!whole.is_empty() && whole.len() <= 12 && part.len() <= 4 && digits(whole) && digits(part))
        .then(|| text.to_owned())
}

impl Input for Settlement {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            date: fields.get("payment_date", dated)?.required()?,
            amount: fields.get("amount", figure)?.optional(),
            currency: fields.get("currency_code", stripped(0, 10))?.or(String::new())?,
            rate: fields.get("exchange_rate_snapshot", positive(6))?.or("1".to_owned())?,
            reference: fields.get("reference", stripped(0, 255))?.optional(),
            key: fields.get("idempotency_key", stripped(0, 64))?.optional(),
            withholding: fields.get("withholding_amount", figure)?.optional(),
            release: fields.get("withholding_release_date", stripped(0, 40))?.optional(),
            metadata: fields.get("metadata", body::record)?.or(Map::new())?,
        })
    }
}

/// `_settled_totals`: what the payments of an invoice settle, and how much of it was held back.
async fn settled(db: &mut PgConnection, invoice: &str) -> Result<(Num, Num), Stop> {
    let (total, held): (Option<String>, Option<String>) = sqlx::query_as(
        "SELECT SUM(CASE WHEN is_refund THEN -amount ELSE amount + withholding_amount END)::text, \
         SUM(CASE WHEN is_refund THEN 0 ELSE withholding_amount END)::text \
         FROM oe_finance_payment WHERE invoice_id = $1",
    )
    .bind(invoice)
    .fetch_one(db)
    .await?;
    Ok((dec(total.as_deref())?, dec(held.as_deref())?))
}

fn least(a: Num, b: Num) -> Result<Num, Stop> {
    Ok(if b.compare(a)?.is_lt() { b } else { a })
}

fn floored(a: Num) -> Num {
    if a.is_negative() { Num::ZERO } else { a }
}

async fn record_payment(ctx: Ctx, user: Principal, sent: Settlement, mut change: Change) -> Result<Written, Stop> {
    let invoice = ctx.id("invoice_id")?.to_owned();
    type Billed = (String, String, String, Option<String>, Option<String>, Option<String>, Option<String>);
    in_turn(change.db(), "invoice", &invoice).await?;
    let found: Option<Billed> = sqlx::query_as(
        "SELECT project_id, status, invoice_direction, currency_code, amount_total::text, retention_amount::text, \
         source_claim_id::text FROM oe_finance_invoice WHERE id = $1",
    )
    .bind(&invoice)
    .fetch_optional(change.db())
    .await?;
    let (project, status, direction, currency, total, retention, claim) = found.ok_or(MISSING)?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if let Some(key) = sent.key.as_deref().filter(|key| !key.is_empty()) {
        let used: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_finance_payment WHERE idempotency_key = $1)")
                .bind(key)
                .fetch_one(change.db())
                .await?;
        if used {
            return Err(Stop::Forward("a replayed idempotency key"));
        }
    }
    if status == "cancelled" {
        return Err(Stop::Forward("a cancelled invoice takes no payment"));
    }
    let currency = currency.unwrap_or_default();
    if !sent.currency.is_empty() && !currency.is_empty() && sent.currency != currency {
        return Err(Stop::Forward("another currency than the invoice's"));
    }
    let total = dec(total.as_deref())?;
    let retention = dec(retention.as_deref())?;
    let (settled_gross, held) = settled(change.db(), &invoice).await?;
    let retention_left = floored(retention.minus(held)?);
    let explicit = sent.withholding.as_deref().map(|text| dec(Some(text))).transpose()?;
    let (gross, withheld) = if let Some(cash) = &sent.amount {
        let cash = dec(Some(cash))?;
        let withheld = match explicit {
            Some(withheld) => withheld,
            None if total.compare(retention)?.is_gt() => {
                least(retention_left, cash.times(retention)?.over(total.minus(retention)?)?)?
            }
            None => retention_left,
        };
        (cash.plus(withheld)?, withheld)
    } else {
        (floored(total.minus(settled_gross)?), explicit.unwrap_or(retention_left))
    };
    // `compute_payment_withholding`
    let gross = floored(gross);
    let withheld = least(floored(withheld), gross)?;
    let places = ctx.registry::<Currencies>(Currencies::FILE)?.minor_units(&currency);
    let withheld = withheld.round(places)?;
    let cash = gross.round(places)?.minus(withheld)?;
    if cash.is_zero() && withheld.is_zero() {
        return Err(Stop::Forward("a payment that settles nothing"));
    }
    let currency = if sent.currency.is_empty() { currency } else { sent.currency.clone() };
    let (cash, withheld) = (cash.to_string(), withheld.to_string());
    // Python holds it as a Decimal here: `01.5` is answered as `1.5`.
    let rate = dec(Some(&sent.rate))?.to_string();
    let payment = new_id();
    let (created_at, updated_at): (String, String) = sqlx::query_as(concat!(
        "INSERT INTO oe_finance_payment (id, invoice_id, payment_date, amount, currency_code, \
         exchange_rate_snapshot, reference, idempotency_key, is_refund, withholding_amount, \
         withholding_release_date, source_claim_id, metadata) \
         SELECT $1, $2, $3, $4::numeric, $5, $6::numeric, $7, $8, false, $9::numeric, $10, source_claim_id, \
         $11::text::json FROM oe_finance_invoice WHERE id = $2 RETURNING ",
        moment!("created_at"),
        ", ",
        moment!("updated_at")
    ))
    .bind(&payment)
    .bind(&invoice)
    .bind(&sent.date)
    .bind(&cash)
    .bind(&currency)
    .bind(&rate)
    .bind(&sent.reference)
    .bind(&sent.key)
    .bind(&withheld)
    .bind(&sent.release)
    .bind(Value::Object(sent.metadata.clone()).to_string())
    .fetch_one(change.db())
    .await?;
    let mut paid = None;
    if matches!(status.as_str(), "approved" | "sent") && total.is_positive() {
        let (settled_now, _) = settled(change.db(), &invoice).await?;
        if !settled_now.compare(total)?.is_lt() {
            let currencies = ctx.registry::<Currencies>(Currencies::FILE)?;
            paid = Some(settle::pay_invoice(change.db(), &currencies, &invoice, "Settled by its payments").await?);
        }
    }
    if paid.is_none() && direction == "payable" {
        budget_sync::sync(change.db(), &project).await?;
    }
    let metadata = json!({
        "invoice_id": invoice,
        "amount": cash,
        "withholding_amount": withheld,
        "currency_code": currency,
        "source_claim_id": claim.clone().unwrap_or_default(),
    });
    let history = History::Rows(vec![Activity {
        entity_type: "payment",
        entity_id: payment.clone(),
        action: "created_with_withholding",
        module: None,
        metadata: metadata.as_object().cloned().unwrap_or_default(),
    }])
    .because("Claim payment recorded with retainage withholding".to_owned());
    let (history, events) = match paid {
        Some(paid) => (History::Several(vec![paid.history, history]), Events::Send(paid.events)),
        None => (history, Events::Silent("Python publishes none for a part payment")),
    };
    let reply = Reply::json(&Recorded {
        id: payment,
        invoice_id: invoice,
        payment_date: sent.date,
        amount: cash,
        currency_code: currency,
        exchange_rate_snapshot: rate,
        reference: sent.reference,
        idempotency_key: sent.key,
        is_refund: false,
        withholding_amount: withheld,
        withholding_release_date: sent.release,
        source_claim_id: claim.map(Id),
        invoice_number: None,
        status: "completed",
        metadata: sent.metadata,
        created_at,
        updated_at,
    })?;
    Ok(change.done(reply.created(), history, events))
}
