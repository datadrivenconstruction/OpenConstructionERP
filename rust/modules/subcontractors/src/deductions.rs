//! What an invoice of a subcontract loses on the way to its payment: retention, levies, discount
//! (`terms.py`, `SubcontractTermsService.deduction_statement`).

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, History, Module, Outcome, Principal, Reply, State, Stop, Update, Written, ask,
    json::dumps,
    num::Num,
    stored::{Id, Record, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;
use time::{Date, Duration};

use crate::{
    bidders::{Judged, amount},
    of_agreement, written,
};

const RULES: &str = "subcontract_terms";
/// What the statement keeps by the way it is computed: it adds up, and the discount is its rate.
const KEPT: [&str; 2] = ["subcontract.levies_reconcile", "subcontract.payment_discount_reconciles"];

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the subcontract",
    };
    module
        .get(
            "get_deductions",
            "/api/v1/subcontractors/agreements/{agreement_id}/deductions",
            of("subcontractors.read"),
            State::On,
            get_deductions,
        )
        .write(
            "record_deductions",
            Method::POST,
            "/api/v1/subcontractors/agreements/{agreement_id}/payment-applications/{payment_application_id}/deductions",
            of("subcontractors.update"),
            State::On,
            record_deductions,
        )
}

#[derive(FromRow)]
struct Agreement {
    contract_id: Option<String>,
    total_value: Num,
    currency: String,
    retention_percent: Num,
    country: Option<String>,
}

#[derive(FromRow)]
struct Application {
    application_number: String,
    work: Num,
    submitted: Option<Date>,
    paid: Option<Date>,
}

#[derive(FromRow)]
struct Terms {
    id: String,
    retention_cap_percent: Option<Num>,
    payment_discount_percent: Option<Num>,
    payment_discount_days: Option<i32>,
    payment_discount_agreed: bool,
}

#[derive(FromRow)]
struct Agreed {
    code: String,
    name: String,
    basis: String,
    rate_percent: Option<Num>,
    fixed_amount: Option<Num>,
    applies_at: String,
    levy_base: String,
}

#[derive(Serialize)]
struct Levy {
    code: String,
    name: String,
    basis: String,
    rate_percent: Option<Num>,
    fixed_amount: Option<Num>,
    applies_at: String,
    levy_base: &'static str,
    base: Num,
    amount: Num,
}

#[derive(Serialize)]
struct Line {
    kind: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    code: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    name: Option<String>,
    amount: Num,
    running: Num,
}

impl Line {
    const fn of(kind: &'static str, amount: Num, running: Num) -> Self {
        Self { kind, code: None, name: None, amount, running }
    }
}

#[derive(Serialize)]
struct Statement {
    agreement_id: Id,
    payment_application_id: Option<Id>,
    application_number: Option<String>,
    currency: String,
    contract_sum: Num,
    work_value: Num,
    final_account: bool,
    levies: Vec<Levy>,
    levies_total: Num,
    retention_base: Num,
    retention_percent: Num,
    retention_amount: Num,
    retention_capped: bool,
    retention_cap_amount: Option<Num>,
    retained_to_date: Num,
    payable: Num,
    payment_discount_percent: Option<Num>,
    payment_discount_days: Option<i32>,
    payment_discount_agreed: bool,
    payment_discount_amount: Num,
    payable_with_discount: Num,
    discount_due_date: Option<String>,
    discount_applies: Option<bool>,
    amount_to_pay: Num,
    lines: Vec<Line>,
    validation: Vec<Judged>,
}

const ZERO: Num = Num::new(0, 0);

fn percent_of(base: Num, rate: Num) -> Result<Num, Stop> {
    base.times(rate)?.over(Num::HUNDRED)?.round(2)
}

/// What is held back, and whether the cap has cut it.
fn retention(work: Num, rate: Num, cap: Option<Num>, held: Num) -> Result<(Num, bool), Stop> {
    let computed = percent_of(work, rate)?;
    let Some(cap) = cap else { return Ok((computed, false)) };
    let room = cap.minus(held)?;
    let room = if room.is_positive() { room } else { ZERO };
    Ok(if computed.compare(room)?.is_gt() { (room.round(2)?, true) } else { (computed, false) })
}

fn levy(agreed: Agreed, gross: Num, net: Num) -> Result<Levy, Stop> {
    let on_net = agreed.levy_base == "net_after_retention";
    let base = if on_net { net } else { gross };
    let amount = if agreed.basis == "fixed" {
        agreed.fixed_amount.unwrap_or(ZERO).round(2)?
    } else {
        percent_of(base, agreed.rate_percent.unwrap_or(ZERO))?
    };
    Ok(Levy {
        code: agreed.code,
        name: agreed.name,
        basis: agreed.basis,
        rate_percent: agreed.rate_percent,
        fixed_amount: agreed.fixed_amount,
        applies_at: agreed.applies_at,
        levy_base: if on_net { "net_after_retention" } else { "gross" },
        base,
        amount,
    })
}

async fn application(ctx: &Ctx, id: &str, agreement: &str) -> Result<Application, Stop> {
    sqlx::query_as(
        "SELECT application_number, COALESCE(approved_gross_amount, gross_amount)::text AS work, \
                (submitted_at AT TIME ZONE 'UTC')::date AS submitted, (paid_at AT TIME ZONE 'UTC')::date AS paid \
           FROM oe_subcontractors_payment_application WHERE id = $1 AND agreement_id = $2",
    )
    .bind(id)
    .bind(agreement)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?
    .ok_or(Stop::Forward("no such pay application under the agreement"))
}

/// The terms filed under the agreement, else those of its contract, with the levies.
async fn terms(ctx: &Ctx, agreement: &str, contract: Option<&str>) -> Result<Option<(Terms, Vec<Agreed>)>, Stop> {
    let found: Option<Terms> = sqlx::query_as(
        "SELECT t.id::text AS id, t.retention_cap_percent::text AS retention_cap_percent, \
                t.payment_discount_percent::text AS payment_discount_percent, t.payment_discount_days, \
                t.payment_discount_agreed \
           FROM oe_subcontractors_subcontract_terms t WHERE t.agreement_id = $1 OR t.contract_id = $2 \
          ORDER BY t.agreement_id IS NOT DISTINCT FROM $1 DESC LIMIT 1",
    )
    .bind(agreement)
    .bind(contract)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let Some(terms) = found else { return Ok(None) };
    let levies = sqlx::query_as(
        "SELECT code, name, basis, rate_percent::text AS rate_percent, fixed_amount::text AS fixed_amount, \
                applies_at, levy_base \
           FROM oe_subcontractors_subcontract_levy WHERE terms_id = $1 ORDER BY sort_order, id",
    )
    .bind(&terms.id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Ok(Some((terms, levies)))
}

/// What is held on the other pay applications of the agreement.
async fn held(ctx: &Ctx, agreement: &str, without: Option<&str>) -> Result<Num, Stop> {
    let (accrued, released): (Num, Num) = sqlx::query_as(
        "SELECT COALESCE(sum(accrued_amount), 0)::text, COALESCE(sum(released_amount), 0)::text \
           FROM oe_subcontractors_retention_ledger WHERE agreement_id = $1 \
            AND ($2::text IS NULL OR payment_application_id IS NULL OR payment_application_id <> $2)",
    )
    .bind(agreement)
    .bind(without)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    accrued.minus(released)
}

/// What is asked for beside the agreement.
#[derive(Default)]
struct Asked<'a> {
    payment: Option<&'a str>,
    work: Option<Num>,
    final_account: bool,
    invoiced: Option<Date>,
    paid: Option<Date>,
}

async fn get_deductions(ctx: Ctx, user: Principal) -> Outcome {
    let asked = Asked {
        payment: ask::id(&ctx, "payment_application_id")?,
        work: amount(&ctx, "work_value")?,
        final_account: ask::flag(&ctx, "final_account")?.unwrap_or(false),
        invoiced: ask::day(&ctx, "invoice_date")?,
        paid: ask::day(&ctx, "paid_on")?,
    };
    Reply::json(&statement(&ctx, &user, asked).await?)
}

/// The statement as it stands today, kept with the pay application. Later terms do not rewrite it.
async fn record_deductions(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let payment = ctx.id("payment_application_id")?;
    let statement = statement(&ctx, &user, Asked { payment: Some(payment), ..Asked::default() }).await?;
    let stored: Option<String> = sqlx::query_scalar(
        "SELECT COALESCE(NULLIF(metadata::text, 'null'), '{}') FROM oe_subcontractors_payment_application \
          WHERE id = $1 FOR UPDATE",
    )
    .bind(payment)
    .fetch_optional(change.db())
    .await?;
    let stored = stored.ok_or(Stop::Forward("a pay application that was just removed"))?;
    let unread = |_| Stop::Forward("metadata of another shape");
    let mut metadata: Record = serde_json::from_str(&stored).map_err(unread)?;
    let now = change.now().await?;
    metadata.insert("deductions".to_owned(), Value::Object(recorded(&statement, &now)?));
    let mut update = Update::new("oe_subcontractors_payment_application");
    update.put("metadata", dumps(&Value::Object(metadata)), "::text::json");
    update.run(payment, change.db()).await?;
    let history = History::Silent("Python keeps no history of this change");
    Ok(change.done(Reply::json(&statement)?, history, Events::Silent("nor does it publish an event")))
}

/// The statement in the order Python keeps it: what it says of the agreement comes last.
fn recorded(statement: &Statement, now: &str) -> Result<Record, Stop> {
    let Ok(Value::Object(mut kept)) = serde_json::to_value(statement) else {
        return Err(Stop::Forward("a statement that is no object"));
    };
    kept.shift_remove("validation");
    for name in ["agreement_id", "payment_application_id", "application_number", "currency", "contract_sum"] {
        let value = kept.shift_remove(name).unwrap_or_default();
        kept.insert(name.to_owned(), value);
    }
    kept.insert("recorded_at".to_owned(), now.replace('Z', "+00:00").into());
    Ok(kept)
}

async fn statement(ctx: &Ctx, user: &Principal, asked: Asked<'_>) -> Result<Statement, Stop> {
    let Asked { payment, work: asked, final_account, mut invoiced, mut paid } = asked;
    if let Some(asked) = asked
        && asked.compare(Num::new(1_000_000_000_000_000, 0))?.is_gt()
    {
        return Err(Stop::Forward("a work value that Python refuses"));
    }
    let id = ctx.id("agreement_id")?;
    of_agreement(ctx, user, id).await?;
    let agreement: Option<Agreement> = sqlx::query_as(
        "SELECT a.contract_id::text AS contract_id, a.total_value::text AS total_value, a.currency, \
                a.retention_percent::text AS retention_percent, p.country_code AS country \
           FROM oe_subcontractors_agreement a LEFT JOIN oe_projects_project p ON p.id = a.project_id WHERE a.id = $1",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let agreement = agreement.ok_or(Stop::Forward("no such agreement"))?;
    if agreement.country.as_deref().is_some_and(|country| py_strip(country).eq_ignore_ascii_case("DE")) {
        return Err(Stop::Forward("a statement that the German rules judge"));
    }
    ctx.state.runs_as_shipped(RULES)?;

    let application = match payment {
        Some(payment) => Some(application(ctx, payment, id).await?),
        None => None,
    };
    if let Some(application) = &application {
        invoiced = invoiced.or(application.submitted);
        paid = paid.or(application.paid);
    }
    let work = asked.or(application.as_ref().map(|found| found.work)).unwrap_or(ZERO).round(2)?;
    let (terms, agreed) = match terms(ctx, id, agreement.contract_id.as_deref()).await? {
        Some((terms, agreed)) => (Some(terms), agreed),
        None => (None, Vec::new()),
    };
    let terms = terms.as_ref();
    let rate = terms.and_then(|terms| terms.payment_discount_percent);
    if rate.is_some_and(|rate| rate.is_negative() && !rate.is_zero()) {
        return Err(Stop::Forward("a discount below nothing"));
    }
    let cap = terms.and_then(|terms| terms.retention_cap_percent);
    let cap = cap.map(|cap| percent_of(agreement.total_value, cap)).transpose()?;
    let held = held(ctx, id, payment).await?;
    let (retained, capped) = retention(work, agreement.retention_percent, cap, held)?;
    let net = work.minus(retained)?;

    let mut running = net;
    let mut lines = vec![Line::of("work_value", work, work), Line::of("retention", retained, running)];
    let (mut levies, mut levied) = (Vec::new(), ZERO);
    for agreed in agreed.into_iter().filter(|agreed| final_account || agreed.applies_at != "final_account") {
        let levy = levy(agreed, work, net)?;
        levied = levied.plus(levy.amount)?;
        running = running.minus(levy.amount)?;
        let (code, name) = (Some(levy.code.clone()), Some(levy.name.clone()));
        lines.push(Line { code, name, ..Line::of("levy", levy.amount, running) });
        levies.push(levy);
    }
    let payable = running;
    lines.push(Line::of("payable", payable, payable));
    let discount = match rate.filter(|rate| rate.is_positive()) {
        Some(rate) => percent_of(payable, rate)?,
        None => ZERO,
    };
    let offered = discount.is_positive();
    let days = terms.and_then(|terms| terms.payment_discount_days);
    let due = match (invoiced, days) {
        (Some(day), Some(days)) if offered => {
            let due = day.checked_add(Duration::days(days.into()));
            Some(due.ok_or(Stop::Forward("a day beyond the calendar"))?)
        }
        _ => None,
    };
    let applies = paid.zip(due).map(|(paid, due)| paid <= due);
    let reduced = payable.minus(discount)?;
    if offered {
        lines.push(Line::of("payment_discount", discount, reduced));
    }

    let well = ctx.texts("core/validation/messages")?.say("common.ok", &[])?;
    let kept = |rule_id| Judged {
        rule_id,
        severity: "error",
        passed: true,
        message: well.clone(),
        element_ref: None,
        suggestion: None,
    };
    Ok(Statement {
        agreement_id: Id(id.to_owned()),
        payment_application_id: payment.map(|payment| Id(payment.to_owned())),
        application_number: application.map(|found| found.application_number),
        currency: agreement.currency,
        contract_sum: agreement.total_value,
        work_value: work,
        final_account,
        levies,
        levies_total: levied,
        retention_base: work,
        retention_percent: agreement.retention_percent,
        retention_amount: retained,
        retention_capped: capped,
        retention_cap_amount: cap,
        retained_to_date: held,
        payable,
        payment_discount_percent: rate,
        payment_discount_days: days,
        payment_discount_agreed: terms.is_some_and(|terms| terms.payment_discount_agreed),
        payment_discount_amount: discount,
        payable_with_discount: reduced,
        discount_due_date: due.map(written),
        discount_applies: applies,
        amount_to_pay: if applies == Some(true) { reduced } else { payable },
        lines,
        validation: KEPT.into_iter().map(kept).collect(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn told((amount, capped): (Num, bool)) -> (String, bool) {
        (amount.to_string(), capped)
    }

    #[test]
    fn the_cap_stops_the_retention() {
        let (work, rate) = (Num::new(1000, 0), Num::new(500, 2));
        let of = |cap, held| told(retention(work, rate, cap, held).ok().unwrap());
        assert_eq!(of(None, ZERO), ("50.00".into(), false));
        assert_eq!(of(Some(Num::new(6000, 2)), Num::new(2000, 2)), ("40.00".into(), true));
        assert_eq!(of(Some(Num::new(6000, 2)), Num::new(7000, 2)), ("0.00".into(), true));
        assert_eq!(of(Some(Num::new(5000, 2)), ZERO), ("50.00".into(), false));
    }

    #[test]
    fn half_a_cent_goes_up() {
        assert_eq!(percent_of(Num::new(1, 1), Num::new(5, 0)).ok().unwrap().to_string(), "0.01");
    }
}
