//! What a firm bills on its subcontract: the pay application, its first approval or refusal, and the
//! retention that is released.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Refusal, Reply, State,
    Stop, Update, Written, ask,
    body::{decimal, id, list, stripped},
    json, new_id,
    num::Num,
    stored::{Record, Stored, failed},
};
use serde_json::{Value, json};

use crate::{
    eligibility, of_agreement, of_payment, payables,
    records::{Line, PaymentApplication, line, payment_application},
    write::{date, done, filled, missing, money},
};

pub(crate) const APPLICATION: &str = "oe_subcontractors_payment_application";
const LINE: &str = "oe_subcontractors_payment_application_line";
const ZERO: Num = Num::ZERO;
pub(crate) const NO_AGREEMENT: Stop = Stop::Forward("Python translates that there is no such agreement");

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the agreement",
    };
    module
        .write_body(
            "submit_payment_application",
            Method::POST,
            "/api/v1/subcontractors/payment-applications/",
            of("subcontractors.create"),
            State::On,
            submit,
        )
        .write_body(
            "update_payment_application",
            Method::PATCH,
            "/api/v1/subcontractors/payment-applications/{payment_id}",
            of("subcontractors.update"),
            State::On,
            update,
        )
        .write_body(
            "update_payment_application_line_quantities",
            Method::PATCH,
            "/api/v1/subcontractors/payment-application-lines/{line_id}/quantities",
            of("subcontractors.update"),
            State::On,
            measure,
        )
        .write(
            "approve_payment_foreman",
            Method::POST,
            "/api/v1/subcontractors/payment-applications/{payment_id}/approve-foreman",
            of("subcontractors.approve_payment_foreman"),
            State::On,
            approve,
        )
        .write(
            "reject_payment_application",
            Method::POST,
            "/api/v1/subcontractors/payment-applications/{payment_id}/reject",
            of("subcontractors.approve_payment_foreman"),
            State::On,
            reject,
        )
        .reading(|ctx| why(ctx).map(drop))
        .write_body(
            "release_retention",
            Method::POST,
            "/api/v1/subcontractors/retention/release",
            of("subcontractors.release_retention"),
            State::On,
            release,
        )
}

pub(crate) fn conflict(detail: impl Into<Value>) -> Stop {
    Refusal::new(StatusCode::CONFLICT, detail.into()).into()
}

fn told(name: &'static str, object: String, data: Value) -> Events {
    Events::Send(vec![Event { name, source_module: "subcontractors", object, data }])
}

/// A state inside Python's quotes, as `repr` writes a plain word.
pub(crate) fn quoted(status: &str) -> Result<String, Stop> {
    let plain = status.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_');
    plain.then(|| format!("'{status}'")).ok_or(Stop::Forward("a state that Python quotes in its own way"))
}

/// `currency`: three letters, or nothing for that of the agreement.
fn currency(value: &Value) -> Option<String> {
    let code = stripped(0, 3)(value)?;
    (code.is_empty() || code.len() == 3 && code.bytes().all(|b| b.is_ascii_alphabetic()))
        .then(|| code.to_ascii_uppercase())
}

pub(crate) fn read(stored: &str) -> Result<Num, Stop> {
    Num::read(stored)?.ok_or(Stop::Forward("a stored amount that is no number"))
}

/// The retention held from a gross amount, to the cent, and what is left to pay.
pub(crate) fn held(gross: Num, percent: Num) -> Result<(Num, Num), Stop> {
    let retention = gross.times(percent)?.times(Num::new(1, 2))?.round(2)?;
    Ok((retention, gross.minus(retention)?))
}

pub(crate) async fn application(change: &mut Change, id: &str) -> Result<PaymentApplication, Stop> {
    let row: Option<PaymentApplication> = sqlx::query_as(concat!(
        "SELECT ",
        payment_application!(),
        "FROM oe_subcontractors_payment_application t WHERE t.id = $1 FOR UPDATE"
    ))
    .bind(id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    row.ok_or_else(|| missing("Payment application not found"))
}

/// The application of the path, once the caller may see its project.
pub(crate) async fn wanted(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<PaymentApplication, Stop> {
    let row = application(change, ctx.id("payment_id")?).await?;
    of_agreement(ctx, user, &row.agreement_id.0).await?;
    Ok(row)
}

/// Refuses while the application stands on a claim to the client that is past editing.
async fn unbilled(row: &PaymentApplication, change: &mut Change, end: &str) -> Result<(), Stop> {
    let Some(claim) = &row.progress_claim_id else { return Ok(()) };
    let status: Option<String> = sqlx::query_scalar("SELECT status FROM oe_contracts_progress_claim WHERE id = $1")
        .bind(&claim.0)
        .fetch_optional(change.db())
        .await?;
    let Some(status) = status.filter(|status| !matches!(status.as_str(), "draft" | "submitted")) else {
        return Ok(());
    };
    let message =
        format!("The pay application is billed on a claim that is {} and can no longer {end}.", quoted(&status)?);
    Err(conflict(json!({"code": "claim_not_editable", "message": message, "claim_status": status})))
}

#[derive(sqlx::FromRow)]
struct Agreement {
    subcontractor_id: String,
    project_id: String,
    status: String,
    currency: String,
    total: String,
    retention: String,
}

async fn agreement(id: &str, change: &mut Change) -> Result<Agreement, Stop> {
    let row: Option<Agreement> = sqlx::query_as(
        "SELECT subcontractor_id, project_id, status, currency, total_value::text AS total, \
                retention_percent::text AS retention \
           FROM oe_subcontractors_agreement WHERE id = $1 FOR NO KEY UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    row.ok_or(NO_AGREEMENT)
}

const PAY_APP_RULES: &str = "subcontract_pay_app";

/// The two errors of the `subcontract_pay_app` rules: all that is billed stays within the value of the
/// agreement, and no line falls below zero. Python words the refusal.
async fn within(id: &str, total: &str, gross: Num, this: Option<&str>, change: &mut Change) -> Result<(), Stop> {
    let (billed, negative): (String, bool) = sqlx::query_as(
        "SELECT COALESCE(sum(COALESCE(p.approved_gross_amount, p.gross_amount)), 0)::text, \
                EXISTS (SELECT 1 FROM oe_subcontractors_payment_application_line l \
                          JOIN oe_subcontractors_payment_application a ON a.id = l.payment_application_id \
                         WHERE a.agreement_id = $1 AND least(l.approved_amount, l.claimed_amount) < 0) \
           FROM oe_subcontractors_payment_application p \
          WHERE p.agreement_id = $1 AND p.status IN ('finance_approved', 'paid') \
            AND ($2::text IS NULL OR (COALESCE(p.submitted_at, p.created_at), p.application_number COLLATE \"C\") < \
                 (SELECT COALESCE(c.submitted_at, c.created_at), c.application_number COLLATE \"C\" \
                    FROM oe_subcontractors_payment_application c WHERE c.id = $2))",
    )
    .bind(id)
    .bind(this)
    .fetch_one(change.db())
    .await?;
    if negative {
        return Err(Stop::Forward("a line below zero"));
    }
    if beyond(read(total)?, read(&billed)?, gross)? {
        return Err(Stop::Forward("Python words that the agreement cannot carry the claim"));
    }
    Ok(())
}

/// Whether the claims go beyond the value by more than a cent. An agreement without a value has no limit.
fn beyond(limit: Num, billed: Num, gross: Num) -> Result<bool, Stop> {
    Ok(limit.is_positive() && billed.plus(gross)?.minus(limit)?.compare(Num::new(1, 2))?.is_gt())
}

struct Billed {
    package: String,
    claimed: Num,
    certified: Num,
    approved: Num,
    percent: Option<Num>,
    line: Option<String>,
}

/// `Decimal18_2` with the bound of a claim.
pub(crate) fn amount(value: &Value) -> Option<Num> {
    money(value).filter(|sum| sum.compare(Num::new(10u128.pow(15), 0)).is_ok_and(|order| order.is_le()))
}

pub(crate) fn percent(value: &Value) -> Option<Num> {
    let most = Num::new(1000, 0);
    decimal(8, 4)(value).filter(|sent| !sent.is_negative() && sent.compare(most).is_ok_and(|order| order.is_le()))
}

fn billed(fields: &Fields) -> Result<Billed, Stop> {
    // Python checks the quantities and keeps none of them here.
    for name in ["claimed_qty", "assessed_qty", "certified_qty"] {
        fields.get(name, decimal(18, 4))?.or(ZERO)?;
    }
    Ok(Billed {
        package: fields.get("work_package_id", id)?.required()?,
        claimed: fields.get("claimed_amount", amount)?.or(ZERO)?,
        certified: fields.get("certified_amount", amount)?.or(ZERO)?,
        approved: fields.get("approved_amount", amount)?.or(ZERO)?,
        percent: fields.get("this_period_percent", percent)?.optional(),
        line: fields.get("contract_line_id", id)?.optional(),
    })
}

pub struct New {
    agreement: String,
    number: Option<String>,
    start: Option<String>,
    end: Option<String>,
    gross: Num,
    currency: String,
    lines: Vec<Billed>,
    reason: Option<String>,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let line = |value: &Value| Fields::of(value).and_then(|fields| billed(&fields).ok());
        Ok(Self {
            agreement: fields.get("agreement_id", id)?.required()?,
            number: fields.get("application_number", stripped(0, 40))?.optional().filter(|text| !text.is_empty()),
            start: fields.get("period_start", date)?.optional(),
            end: fields.get("period_end", date)?.optional(),
            gross: fields.get("gross_amount", amount)?.or(ZERO)?,
            currency: fields.get("currency", currency)?.or(String::new())?,
            lines: fields.get("lines", list(0, usize::MAX, line))?.or(Vec::new())?,
            reason: fields.get("overage_reason", stripped(0, 1000))?.optional().filter(|text| !text.is_empty()),
        })
    }
}

fn no_gross() -> Stop {
    let text = "Payment application gross amount must be greater than zero";
    Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, text).into()
}

/// The amount each line claims: of a percentage, that share of the planned value.
async fn claimed(new: &New, change: &mut Change) -> Result<Vec<Num>, Stop> {
    let planned: Vec<(String, String)> = sqlx::query_as(
        "SELECT id, COALESCE(planned_value, 0)::text FROM oe_subcontractors_work_package WHERE agreement_id = $1",
    )
    .bind(&new.agreement)
    .fetch_all(change.db())
    .await?;
    let mut amounts = Vec::with_capacity(new.lines.len());
    for line in &new.lines {
        let Some((_, value)) = planned.iter().find(|(id, _)| *id == line.package) else {
            let detail = json!({"code": "work_package_not_on_agreement", "work_package_id": line.package});
            return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
        };
        amounts.push(match line.percent {
            Some(percent) => read(value)?.times(percent)?.times(Num::new(1, 2))?.round(2)?,
            None => line.claimed,
        });
    }
    Ok(amounts)
}

async fn submit(ctx: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    of_agreement(&ctx, &user, &new.agreement).await?;
    let parent = agreement(&new.agreement, &mut change).await?;
    if new.gross.is_zero() {
        return Err(no_gross());
    }
    if !matches!(parent.status.as_str(), "active" | "completed") {
        return Err(conflict(format!(
            "Cannot submit a payment application against an agreement in status {}; agreement must be active",
            quoted(&parent.status)?
        )));
    }
    let lacking = eligibility::may_bill(&ctx, &parent.subcontractor_id).await?;
    let sov: Vec<&str> = new.lines.iter().filter_map(|line| line.line.as_deref()).collect();
    let strange: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM unnest($1::text[]) AS w(id) WHERE NOT EXISTS \
           (SELECT 1 FROM oe_contracts_contract_line l JOIN oe_contracts_contract c ON c.id = l.contract_id \
             WHERE l.id = w.id AND c.project_id = $2 AND c.counterparty_type = 'client'))",
    )
    .bind(&sov)
    .bind(&parent.project_id)
    .fetch_one(change.db())
    .await?;
    if strange {
        return Err(Stop::Forward("Python says what is wrong with a line of the contract"));
    }
    if !lacking.is_empty() {
        return Err(conflict(json!({"code": "payment_blocked", "reasons": lacking})));
    }
    let amounts = claimed(&new, &mut change).await?;
    ctx.state.runs_as_shipped(PAY_APP_RULES)?;
    within(&new.agreement, &parent.total, new.gross, None, &mut change).await?;
    let (retention, net) = held(new.gross, read(&parent.retention)?)?;
    let number = match new.number {
        Some(number) => number,
        None => {
            let sql = "SELECT count(*) FROM oe_subcontractors_payment_application WHERE agreement_id = $1";
            let count: i64 = sqlx::query_scalar(sql).bind(&new.agreement).fetch_one(change.db()).await?;
            format!("PA-{:04}", count + 1)
        }
    };
    let currency = if new.currency.is_empty() { parent.currency } else { new.currency };
    let mut metadata = Record::new();
    if let Some(reason) = new.reason {
        metadata.insert("override_reason".into(), reason.into());
    }
    let (id, now) = (new_id(), change.now().await?);
    sqlx::query(
        "INSERT INTO oe_subcontractors_payment_application (id, created_at, updated_at, agreement_id, \
         application_number, period_start, period_end, gross_amount, retention_amount, net_amount, currency, status, \
         submitted_at, created_by, metadata) \
         SELECT $1, t, t, $3, $4, $5::text::date, $6::text::date, $7::text::numeric, $8::text::numeric, \
                $9::text::numeric, $10, 'submitted', t, $11, $12::text::json \
           FROM (SELECT $2::text::timestamptz AS t) now",
    )
    .bind(&id)
    .bind(&now)
    .bind(&new.agreement)
    .bind(&number)
    .bind(&new.start)
    .bind(&new.end)
    .bind(new.gross.to_string())
    .bind(retention.to_string())
    .bind(net.to_string())
    .bind(&currency)
    .bind(&user.id)
    .bind(json::dumps(&Value::Object(metadata)))
    .execute(change.db())
    .await?;
    for (line, amount) in new.lines.iter().zip(amounts) {
        sqlx::query(
            "INSERT INTO oe_subcontractors_payment_application_line (id, created_at, updated_at, \
             payment_application_id, work_package_id, claimed_amount, certified_amount, approved_amount, claimed_qty, \
             assessed_qty, certified_qty, contract_line_id) \
             SELECT $1, t, t, $3, $4, $5::text::numeric, $6::text::numeric, $7::text::numeric, 0, 0, 0, $8 \
               FROM (SELECT $2::text::timestamptz AS t) now",
        )
        .bind(new_id())
        .bind(&now)
        .bind(&id)
        .bind(&line.package)
        .bind(amount.to_string())
        .bind(line.certified.to_string())
        .bind(line.approved.to_string())
        .bind(&line.line)
        .execute(change.db())
        .await?;
    }
    sqlx::query(
        "INSERT INTO oe_subcontractors_retention_ledger (id, created_at, updated_at, agreement_id, \
         payment_application_id, accrued_amount, released_amount) \
         SELECT $1, t, t, $3, $4, $5::text::numeric, 0 FROM (SELECT $2::text::timestamptz AS t) now",
    )
    .bind(new_id())
    .bind(&now)
    .bind(&new.agreement)
    .bind(&id)
    .bind(retention.to_string())
    .execute(change.db())
    .await?;
    let row = application(&mut change, &id).await?;
    let mut answer = serde_json::to_value(&row).map_err(|_| Stop::Forward("an answer that is no JSON"))?;
    // Python answers with the gross as it was sent.
    answer["gross_amount"] = new.gross.to_string().into();
    let data = json!({
        "payment_application_id": id,
        "agreement_id": new.agreement,
        "subcontractor_id": parent.subcontractor_id,
        "gross_amount": new.gross.to_string(),
        "net_amount": net.to_string(),
        "currency": currency,
    });
    let events = told("subcontractors.payment_application.submitted", format!("payment_application:{id}"), data);
    let history = History::Silent("Python keeps no history of a new pay application");
    Ok(change.done(Reply::json(&answer)?.created(), history, events))
}

pub struct Sets {
    start: Option<Option<String>>,
    end: Option<Option<String>>,
    gross: Option<Num>,
    currency: Option<String>,
    reason: Option<Option<String>>,
}

impl Input for Sets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Python turns line breaks and NUL into spaces and strips again.
        let plain = |value: &Value| stripped(0, usize::MAX)(value).filter(|text| !text.contains(['\r', '\n', '\0']));
        Ok(Self {
            start: fields.get("period_start", date)?.sent(),
            end: fields.get("period_end", date)?.sent(),
            gross: filled(fields.get("gross_amount", money)?.sent())?,
            currency: filled(fields.get("currency", currency)?.sent())?,
            reason: fields.get("rejection_reason", plain)?.sent(),
        })
    }
}

async fn update(ctx: Ctx, user: Principal, new: Sets, mut change: Change) -> Result<Written, Stop> {
    let row = wanted(&ctx, &user, &mut change).await?;
    if row.status != "submitted" {
        return Err(conflict("Only submitted payment applications can be edited"));
    }
    unbilled(&row, &mut change, "change").await?;
    let mut update = Update::new(APPLICATION);
    if let Some(start) = new.start {
        update.put("period_start", start, "::text::date");
    }
    if let Some(end) = new.end {
        update.put("period_end", end, "::text::date");
    }
    if let Some(gross) = new.gross {
        if gross.is_zero() {
            return Err(no_gross());
        }
        let parent = agreement(&row.agreement_id.0, &mut change).await?;
        ctx.state.runs_as_shipped(PAY_APP_RULES)?;
        within(&row.agreement_id.0, &parent.total, gross, Some(&row.id.0), &mut change).await?;
        let (retention, net) = held(gross, read(&parent.retention)?)?;
        sqlx::query(
            "UPDATE oe_subcontractors_retention_ledger SET accrued_amount = $2::text::numeric, \
                    updated_at = clock_timestamp() WHERE payment_application_id = $1 AND released_amount = 0",
        )
        .bind(&row.id.0)
        .bind(retention.to_string())
        .execute(change.db())
        .await?;
        for (column, amount) in [("gross_amount", gross), ("retention_amount", retention), ("net_amount", net)] {
            update.put(column, amount.to_string(), "::text::numeric");
        }
    }
    if let Some(currency) = new.currency {
        update.put("currency", currency, "");
    }
    if let Some(reason) = new.reason {
        update.put("rejection_reason", reason, "");
    }
    if update.changes() {
        update.run(&row.id.0, change.db()).await?;
    }
    let row = application(&mut change, &row.id.0).await?;
    done(change, Reply::json(&row)?)
}

/// Claimed, assessed and certified.
const MEASURED: [&str; 3] = ["claimed_qty", "assessed_qty", "certified_qty"];

pub struct Measured([Option<Num>; 3]);

impl Input for Measured {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = [None; 3];
        for (quantity, name) in sent.iter_mut().zip(MEASURED) {
            let read = |value: &Value| decimal(18, 4)(value).filter(|number| !number.is_negative());
            *quantity = fields.get(name, read)?.optional();
        }
        Ok(Self(sent))
    }
}

async fn measure(ctx: Ctx, user: Principal, Measured(sent): Measured, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("line_id")?;
    let row: Option<Line> = sqlx::query_as(concat!(
        "SELECT ",
        line!(),
        "FROM oe_subcontractors_payment_application_line t WHERE t.id = $1 FOR UPDATE"
    ))
    .bind(id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let row = row.ok_or_else(|| missing("Payment application line not found"))?;
    of_payment(&ctx, &user, &row.payment_application_id.0).await?;
    let status: Option<String> =
        sqlx::query_scalar("SELECT status FROM oe_subcontractors_payment_application WHERE id = $1 FOR SHARE")
            .bind(&row.payment_application_id.0)
            .fetch_optional(change.db())
            .await?;
    if let Some(status) = status.filter(|status| !matches!(status.as_str(), "submitted" | "foreman_approved")) {
        let message = format!("The pay application is {}; its quantities can no longer change.", quoted(&status)?);
        return Err(conflict(json!({"code": "quantities_locked", "message": message, "pay_app_status": status})));
    }
    let mut answer = serde_json::to_value(&row).map_err(|_| Stop::Forward("an answer that is no JSON"))?;
    let (mut update, mut moved, mut now) = (Update::new(LINE), Record::new(), [ZERO; 3]);
    for ((quantity, name), now) in sent.into_iter().zip(MEASURED).zip(&mut now) {
        let before = answer[name].as_str().ok_or(Stop::Forward("a quantity that is no text"))?.to_owned();
        *now = read(&before)?;
        if let Some(quantity) = quantity {
            *now = quantity;
            update.put(name, quantity.to_string(), "::text::numeric");
            moved.insert(name.into(), json!({"from": before, "to": quantity.to_string()}));
            // Python answers with the quantity as it was sent.
            answer[name] = quantity.to_string().into();
        }
    }
    let [claimed, assessed, certified] = now;
    if assessed.compare(claimed)?.is_gt() || certified.compare(assessed)?.is_gt() {
        return Err(Stop::Forward("Python words that a quantity is above the one before it"));
    }
    let nothing = Events::Silent("Python publishes no event of a quantity");
    if !update.changes() {
        let history = History::Silent("nothing was changed");
        return Ok(change.done(Reply::json(&answer)?, history, nothing));
    }
    update.run(id, change.db()).await?;
    let history = History::Rows(vec![Activity {
        entity_type: "subcontract_payment_line",
        entity_id: id.to_owned(),
        action: "quantities_updated",
        module: Some("subcontractors"),
        metadata: moved,
    }]);
    Ok(change.done(Reply::json(&answer)?, history, nothing))
}

async fn approve(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = wanted(&ctx, &user, &mut change).await?;
    let blocks: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_subcontractors_document_policy \
          WHERE scope = 'installation' AND enforcement = 'block')",
    )
    .fetch_one(change.db())
    .await?;
    if blocks {
        return Err(Stop::Forward("a policy that asks for documents before an approval"));
    }
    if row.status != "submitted" {
        let text = format!("Invalid payment transition: {} -> foreman_approved", row.status);
        return Err(Refusal::new(StatusCode::BAD_REQUEST, text).into());
    }
    let now = change.now().await?;
    let mut update = Update::new(APPLICATION);
    update.put("status", "foreman_approved", "");
    update.put("foreman_approved_at", now, "::text::timestamptz");
    update.put("foreman_approved_by", user.id.clone(), "");
    update.run(&row.id.0, change.db()).await?;
    let row = application(&mut change, &row.id.0).await?;
    done(change, Reply::json(&row)?)
}

fn why(ctx: &Ctx) -> Result<&str, Stop> {
    ask::required(ask::text(ctx, "reason", 1, 255)?)
}

async fn reject(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let reason = why(&ctx)?.to_owned();
    let row = wanted(&ctx, &user, &mut change).await?;
    if matches!(row.status.as_str(), "paid" | "rejected") {
        return Err(conflict(format!("Cannot reject a payment in status {}", row.status)));
    }
    unbilled(&row, &mut change, "be rejected").await?;
    let Stored(metadata) = &row.metadata;
    let payable = payables::open(&mut change, metadata).await?;
    let mut update = Update::new(APPLICATION);
    update.put("status", "rejected", "");
    update.put("rejection_reason", reason, "");
    update.run(&row.id.0, change.db()).await?;
    if let Some(payable) = payable {
        payables::cancel(&mut change, payable).await?;
    }
    // What was held from a refused application is owed to nobody.
    sqlx::query(
        "UPDATE oe_subcontractors_retention_ledger SET accrued_amount = 0, notes = COALESCE(notes, '') || $2, \
                updated_at = clock_timestamp() \
          WHERE payment_application_id = $1 AND released_amount = 0 AND accrued_amount <> 0",
    )
    .bind(&row.id.0)
    .bind(format!(" [reversed: payment {} rejected]", row.application_number))
    .execute(change.db())
    .await?;
    let row = application(&mut change, &row.id.0).await?;
    done(change, Reply::json(&row)?)
}

pub struct Release {
    agreement: String,
    amount: Num,
    reason: String,
}

impl Input for Release {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let plain = |value: &Value| stripped(1, 255)(value).filter(|text| !text.contains(['\r', '\n', '\0']));
        Ok(Self {
            agreement: fields.get("agreement_id", id)?.required()?,
            amount: fields.get("amount", |value| money(value).filter(|sum| sum.is_positive()))?.required()?,
            reason: fields.get("reason", plain)?.required()?,
        })
    }
}

async fn release(ctx: Ctx, user: Principal, new: Release, mut change: Change) -> Result<Written, Stop> {
    of_agreement(&ctx, &user, &new.agreement).await?;
    let waiver: Option<bool> = sqlx::query_scalar(
        "SELECT requires_lien_waiver AND NOT EXISTS (SELECT 1 FROM oe_subcontractors_lien_waiver w \
                  JOIN oe_subcontractors_payment_application p ON p.id = w.payment_application_id \
                 WHERE p.agreement_id = a.id AND w.waiver_type IN ('conditional_final', 'unconditional_final')) \
           FROM oe_subcontractors_agreement a WHERE a.id = $1 FOR NO KEY UPDATE OF a",
    )
    .bind(&new.agreement)
    .fetch_optional(change.db())
    .await?;
    let unwaived = waiver.ok_or(NO_AGREEMENT)?;
    let balance: String = sqlx::query_scalar(
        "SELECT COALESCE(sum(accrued_amount) - sum(released_amount), 0)::text \
           FROM oe_subcontractors_retention_ledger WHERE agreement_id = $1",
    )
    .bind(&new.agreement)
    .fetch_one(change.db())
    .await?;
    if new.amount.compare(read(&balance)?)?.is_gt() {
        let text = format!("Cannot release {}: exceeds the outstanding retention balance of {balance}", new.amount);
        return Err(conflict(text));
    }
    let warnings: &[&str] = if unwaived { &["no_final_lien_waiver"] } else { &[] };
    let notes = unwaived.then_some("Released without a final lien waiver on file.");
    let (id, now) = (new_id(), change.now().await?);
    sqlx::query(
        "INSERT INTO oe_subcontractors_retention_ledger (id, created_at, updated_at, agreement_id, accrued_amount, released_amount, \
         released_at, release_reason, notes) \
         SELECT $1, t, t, $3, 0, $4::text::numeric, t, $5, $6 FROM (SELECT $2::text::timestamptz AS t) now",
    )
    .bind(&id)
    .bind(&now)
    .bind(&new.agreement)
    .bind(new.amount.to_string())
    .bind(&new.reason)
    .bind(notes)
    .execute(change.db())
    .await?;
    // The amounts are those Python holds in memory, not those of the columns.
    let answer = json!({
        "id": id,
        "agreement_id": new.agreement,
        "payment_application_id": null,
        "accrued_amount": "0",
        "released_amount": new.amount.to_string(),
        "released_at": now,
        "release_reason": new.reason,
        "notes": notes,
        "created_at": now,
        "updated_at": now,
        "warnings": warnings,
    });
    let data = json!({
        "agreement_id": new.agreement,
        "amount": new.amount.to_string(),
        "reason": new.reason,
        "warnings": warnings,
    });
    let events = told("subcontractors.retention.released", format!("retention:{id}"), data);
    let history = History::Silent("Python keeps no history of a release");
    Ok(change.done(Reply::json(&answer)?.created(), history, events))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    #[test]
    fn retention_is_held_to_the_cent() {
        for (gross, percent, wanted) in [
            ("1000", "5.00", ("50.00", "950.00")),
            ("100.10", "5.00", ("5.01", "95.09")),
            ("0.10", "5.00", ("0.01", "0.09")),
            ("99.99", "0.00", ("0.00", "99.99")),
        ] {
            let (retention, net) = held(num(gross), num(percent)).unwrap();
            assert_eq!((retention.to_string().as_str(), net.to_string().as_str()), wanted);
        }
    }

    #[test]
    fn a_cent_beyond_the_value_is_let_through() {
        assert!(!beyond(num("100"), num("60.00"), num("40.01")).unwrap());
        assert!(beyond(num("100"), num("60.00"), num("40.02")).unwrap());
        assert!(!beyond(num("0.00"), num("60.00"), num("40.02")).unwrap());
    }

    #[test]
    fn a_currency_is_three_letters_or_none() {
        assert_eq!(currency(&json!(" eur")).as_deref(), Some("EUR"));
        assert_eq!(currency(&json!("")).as_deref(), Some(""));
        assert!(currency(&json!("eu")).is_none() && currency(&json!("e1r")).is_none());
    }
}
