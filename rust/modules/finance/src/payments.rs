//! `POST /finance/payments/` and `.../record-payment/`: a payment or refund against an invoice, with
//! the retainage held back. A payment that settles an approved invoice marks it paid. Refusals that
//! need a translation or a validation report are answered by Python.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Events, Field, Fields, History, Input, Module, Principal, Refusal, Reply, Rule,
    State, Stop, Written,
    body::{self, id, stripped},
    moment, new_id,
    num::Num,
    projects,
    registry::Currencies,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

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

/// What is paid out and what is held back, in this order: the one place that splits a payment.
/// `total` and `retention` are those of the invoice, `settled` and `held` those of its payments so far,
/// `cash` and `withheld` what the caller stated.
fn divide(
    (total, retention): (Num, Num),
    (settled, held): (Num, Num),
    (cash, withheld): (Option<Num>, Option<Num>),
    places: u32,
) -> Result<(Num, Num), Stop> {
    let left = floored(retention.minus(held)?);
    let (gross, withheld) = match cash {
        Some(cash) => {
            let withheld = match withheld {
                Some(withheld) => withheld,
                None if total.compare(retention)?.is_gt() => {
                    least(left, cash.times(retention)?.over(total.minus(retention)?)?)?
                }
                None => left,
            };
            (cash.plus(withheld)?, withheld)
        }
        None => (floored(total.minus(settled)?), withheld.unwrap_or(left)),
    };
    // `compute_payment_withholding`
    let gross = floored(gross);
    let withheld = least(floored(withheld), gross)?.round(places)?;
    Ok((gross.round(places)?.minus(withheld)?, withheld))
}

/// The payment a key was used for before.
#[derive(FromRow)]
struct Earlier {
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
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

const EARLIER: &str = concat!(
    "SELECT id, invoice_id, payment_date, amount::text AS amount, currency_code, \
     exchange_rate_snapshot::text AS exchange_rate_snapshot, reference, idempotency_key, is_refund, \
     withholding_amount::text AS withholding_amount, withholding_release_date, source_claim_id, \
     COALESCE(NULLIF(metadata::text, 'null'), '{}') AS metadata, ",
    moment!("created_at"),
    " AS created_at, ",
    moment!("updated_at"),
    " AS updated_at FROM oe_finance_payment WHERE idempotency_key = $1 LIMIT 1"
);

fn refused(status: StatusCode, detail: impl Into<Value>) -> Stop {
    Refusal::new(status, detail).into()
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
        let earlier: Option<Earlier> =
            sqlx::query_as(EARLIER).bind(key).fetch_optional(change.db()).await.map_err(failed)?;
        if let Some(earlier) = earlier {
            if earlier.invoice_id != invoice {
                let detail = "This idempotency_key was already used for a payment on a different invoice.";
                return Err(refused(StatusCode::CONFLICT, detail));
            }
            let reply = Reply::json(&Recorded {
                id: earlier.id,
                invoice_id: earlier.invoice_id,
                payment_date: earlier.payment_date,
                amount: earlier.amount,
                currency_code: earlier.currency_code,
                exchange_rate_snapshot: earlier.exchange_rate_snapshot,
                reference: earlier.reference,
                idempotency_key: earlier.idempotency_key,
                is_refund: earlier.is_refund,
                withholding_amount: earlier.withholding_amount,
                withholding_release_date: earlier.withholding_release_date,
                source_claim_id: earlier.source_claim_id,
                invoice_number: None,
                status: "completed",
                metadata: earlier.metadata.0,
                created_at: earlier.created_at,
                updated_at: earlier.updated_at,
            })?;
            let history = History::Silent("the payment was recorded before");
            return Ok(change.done(reply.created(), history, Events::Silent("a replayed payment changes nothing")));
        }
    }
    if status == "cancelled" {
        let detail = "Cannot record a payment on a cancelled invoice. Reopen it first.";
        return Err(refused(StatusCode::CONFLICT, detail));
    }
    let currency = currency.unwrap_or_default();
    if !sent.currency.is_empty() && !currency.is_empty() && sent.currency != currency {
        let detail = format!(
            "Payment currency {} does not match invoice currency {currency}; settle in the invoice currency.",
            sent.currency
        );
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, detail));
    }
    let total = dec(total.as_deref())?;
    let retention = dec(retention.as_deref())?;
    let before = settled(change.db(), &invoice).await?;
    let given = |text: &Option<String>| text.as_deref().map(|text| dec(Some(text))).transpose();
    let stated = (given(&sent.amount)?, given(&sent.withholding)?);
    let places = ctx.registry::<Currencies>(Currencies::FILE)?.minor_units(&currency);
    let (cash, withheld) = divide((total, retention), before, stated, places)?;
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

/// `record_payment_with_withholding` of all that is open on an invoice, today and in its currency. The
/// caller holds the invoice, has found no payment of this key and marks the invoice paid.
pub async fn record_rest(
    db: &mut PgConnection,
    currencies: &Currencies,
    invoice: &str,
    key: &str,
) -> Result<History, Stop> {
    type Billed = (Option<String>, Option<String>, Option<String>, Option<String>, Option<String>);
    let (number, currency, total, retention, claim): Billed = sqlx::query_as(
        "SELECT invoice_number, currency_code, amount_total::text, retention_amount::text, source_claim_id::text \
           FROM oe_finance_invoice WHERE id = $1",
    )
    .bind(invoice)
    .fetch_one(&mut *db)
    .await?;
    let currency = currency.unwrap_or_default();
    let sums = (dec(total.as_deref())?, dec(retention.as_deref())?);
    let before = settled(db, invoice).await?;
    let (cash, withheld) = divide(sums, before, (None, None), currencies.minor_units(&currency))?;
    if cash.is_zero() && withheld.is_zero() {
        return Err(Stop::Forward("a payment that settles nothing"));
    }
    let (cash, withheld) = (cash.to_string(), withheld.to_string());
    let payment = new_id();
    sqlx::query(
        "INSERT INTO oe_finance_payment (id, invoice_id, payment_date, amount, currency_code, \
         exchange_rate_snapshot, reference, idempotency_key, is_refund, withholding_amount, source_claim_id, \
         metadata) VALUES ($1, $2, (clock_timestamp() AT TIME ZONE 'UTC')::date::text, $3::numeric, $4, 1, $5, $6, \
         false, $7::numeric, $8, '{}'::json)",
    )
    .bind(&payment)
    .bind(invoice)
    .bind(&cash)
    .bind(&currency)
    .bind(number)
    .bind(key)
    .bind(&withheld)
    .bind(&claim)
    .execute(&mut *db)
    .await?;
    let metadata = json!({
        "invoice_id": invoice,
        "amount": cash,
        "withholding_amount": withheld,
        "currency_code": currency,
        "source_claim_id": claim.unwrap_or_default(),
    });
    let row = Activity {
        entity_type: "payment",
        entity_id: payment,
        action: "created_with_withholding",
        module: None,
        metadata: metadata.as_object().cloned().unwrap_or_default(),
    };
    Ok(History::Rows(vec![row]).because("Claim payment recorded with retainage withholding"))
}

#[cfg(test)]
mod tests {
    use oe_core::num::Plain;

    use super::*;

    fn num(text: &str) -> Num {
        Num::read(text).ok().flatten().unwrap()
    }

    /// Of an invoice of 1000.00 that holds 50.00 back.
    fn shares(cash: Option<&str>, withheld: Option<&str>, before: (&str, &str), places: u32) -> (String, String) {
        let before = (num(before.0), num(before.1));
        let stated = (cash.map(num), withheld.map(num));
        let (paid, held) = divide((num("1000.00"), num("50.00")), before, stated, places).ok().unwrap();
        (Plain(paid).to_string(), Plain(held).to_string())
    }

    #[test]
    fn retention_is_held_once() {
        let of = |paid: &str, held: &str| (paid.to_owned(), held.to_owned());
        let none = ("0", "0");
        assert_eq!(shares(None, None, none, 2), of("950.00", "50.00"));
        assert_eq!(shares(Some("100"), None, none, 2), of("100.00", "5.26"));
        assert_eq!(shares(Some("100"), None, ("900.00", "48.00"), 2), of("100.00", "2.00"));
        assert_eq!(shares(None, None, ("900.00", "50.00"), 2), of("100.00", "0.00"));
        assert_eq!(shares(None, Some("2000"), none, 2), of("0.00", "1000.00"));
        assert_eq!(shares(Some("99.5"), Some("0"), none, 0), of("100", "0"));
    }

    #[test]
    fn a_day_is_only_read_by_its_shape() {
        assert!(dated(&json!("2026-02-31")).is_some() && dated(&json!("2026-2-3")).is_none());
        assert!(figure(&json!(5)).is_none() && figure(&json!("-1")).is_none() && figure(&json!("NaN")).is_none());
    }
}
