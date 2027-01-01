//! The progress statement of a pay application (`progress_billing.py`): what each work package is
//! planned at, was billed before, is billed now and has left, and what the rules say of it.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Refusal, Reply, State, Stop,
    Written,
    body::{id, list},
    num::{Num, Plain},
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::{
    claims::{amount, percent},
    judge::{self, Fail, Judge, Row, label},
    of_agreement, of_payment,
};

const NONE: Num = Num::new(0, 0);

pub(crate) fn routes(module: Module) -> Module {
    let of = || Access::NoProject {
        permission: Some("subcontractors.read"),
        reason: "the handler checks the project of the agreement",
    };
    module
        .get(
            "get_pay_application_statement",
            "/api/v1/subcontractors/payment-applications/{payment_id}/statement",
            of(),
            State::On,
            statement,
        )
        .write_body(
            "preview_pay_application_statement",
            Method::POST,
            "/api/v1/subcontractors/agreements/{agreement_id}/statement-preview",
            of(),
            State::On,
            preview,
        )
}

#[derive(FromRow)]
struct Agreement {
    title: String,
    currency: String,
    total: Num,
    retention: Num,
    changes: Num,
}

#[derive(FromRow)]
struct Package {
    id: String,
    name: String,
    planned: Num,
}

#[derive(FromRow)]
struct Application {
    id: String,
    application_number: String,
    status: String,
    currency: String,
    period_start: Option<String>,
    period_end: Option<String>,
    asked: Num,
    gross: Num,
    net: Num,
    reason: Option<String>,
}

impl Application {
    fn counts(&self) -> bool {
        matches!(self.status.as_str(), "finance_approved" | "paid")
    }
}

#[derive(FromRow)]
struct Billed {
    application: String,
    package: String,
    claimed: Num,
    approved: Num,
}

struct Sources {
    agreement: Agreement,
    packages: Vec<Package>,
    applications: Vec<Application>,
    lines: Vec<Billed>,
}

async fn sources(ctx: &Ctx, id: &str) -> Result<Sources, Stop> {
    let agreement: Option<Agreement> = sqlx::query_as(
        "SELECT a.title, COALESCE(a.currency, '') AS currency, COALESCE(a.total_value, 0)::text AS total, \
                COALESCE(a.retention_percent, 0)::text AS retention, \
                (SELECT COALESCE(sum(c.applied_amount), 0) FROM oe_subcontractors_change c \
                  WHERE c.agreement_id = a.id AND c.status = 'approved')::text AS changes \
           FROM oe_subcontractors_agreement a WHERE a.id = $1",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let packages = sqlx::query_as(
        "SELECT id::text AS id, COALESCE(name, '') AS name, COALESCE(planned_value, 0)::text AS planned \
           FROM oe_subcontractors_work_package WHERE agreement_id = $1 ORDER BY created_at, id",
    )
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let applications = sqlx::query_as(
        "SELECT id::text AS id, application_number, status, COALESCE(currency, '') AS currency, \
                to_char(period_start, 'YYYY-MM-DD') AS period_start, to_char(period_end, 'YYYY-MM-DD') AS period_end, \
                COALESCE(gross_amount, 0)::text AS asked, \
                COALESCE(approved_gross_amount, gross_amount, 0)::text AS gross, \
                COALESCE(approved_net_amount, net_amount, 0)::text AS net, \
                (metadata::jsonb -> 'override_reason')::text AS reason \
           FROM oe_subcontractors_payment_application WHERE agreement_id = $1 \
          ORDER BY COALESCE(submitted_at, created_at), application_number COLLATE \"C\", id",
    )
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let lines = sqlx::query_as(
        "SELECT l.payment_application_id::text AS application, l.work_package_id::text AS package, \
                COALESCE(l.claimed_amount, 0)::text AS claimed, COALESCE(l.approved_amount, 0)::text AS approved \
           FROM oe_subcontractors_payment_application_line l \
           JOIN oe_subcontractors_payment_application p ON p.id = l.payment_application_id WHERE p.agreement_id = $1",
    )
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let agreement = agreement.ok_or(Stop::Forward("no such agreement, which Python says"))?;
    Ok(Sources { agreement, packages, applications, lines })
}

#[derive(Serialize)]
struct Line {
    work_package_id: String,
    name: String,
    scheduled_value: Num,
    previous: Num,
    this_period: Num,
    this_period_percent: Option<Num>,
    total_completed: Num,
    percent_complete: Option<Num>,
    retention: Num,
    balance_to_finish: Num,
}

#[derive(Serialize)]
struct Summary {
    original_contract_sum: Num,
    change_orders: Num,
    contract_sum_to_date: Num,
    scheduled_total: Num,
    previous_completed: Num,
    this_period: Num,
    completed_to_date: Num,
    percent_complete: Option<Num>,
    retention_percent: Num,
    retention_held: Num,
    previous_certified: Num,
    current_due: Num,
    balance_to_finish: Num,
    previous_gross_billed: Num,
    this_gross: Num,
}

fn share(part: Num, whole: Num) -> Result<Option<Num>, Stop> {
    if whole.is_zero() {
        return Ok(None);
    }
    Ok(Some(part.times(Num::HUNDRED)?.over(whole)?.round(2)?))
}

fn sum(amounts: impl Iterator<Item = Num>) -> Result<Num, Stop> {
    amounts.into_iter().try_fold(NONE, Num::plus)
}

/// `build_statement`, for the pay application at `current` of the list, or for `typed` lines that are
/// not saved yet, where every application that counts came before.
fn build(from: &Sources, current: Option<&Application>, typed: &[(String, Num)]) -> Result<(Vec<Line>, Summary), Stop> {
    let rate = from.agreement.retention;
    let earlier: Vec<&Application> = from
        .applications
        .iter()
        .take_while(|one| current.is_none_or(|current| one.id != current.id))
        .filter(|one| one.counts())
        .collect();
    let previous_gross = sum(earlier.iter().map(|one| one.gross))?;
    let previous_net = sum(earlier.iter().map(|one| one.net))?;
    let now: Vec<(&str, Num)> = match current {
        Some(current) => {
            let own = from.lines.iter().filter(|line| line.application == current.id);
            let amount = |line: &Billed| if current.counts() { line.approved } else { line.claimed };
            own.map(|line| (line.package.as_str(), amount(line))).collect()
        }
        None => typed.iter().map(|(package, amount)| (package.as_str(), *amount)).collect(),
    };
    let this_gross = match current {
        Some(current) => current.gross,
        None => sum(now.iter().map(|(_, amount)| *amount))?,
    };
    let mut lines = Vec::with_capacity(from.packages.len());
    for package in &from.packages {
        let before = from.lines.iter().filter(|line| {
            line.package == package.id && earlier.iter().any(|application| application.id == line.application)
        });
        let previous = sum(before.map(|line| line.approved))?;
        let this_period = sum(now.iter().filter(|(id, _)| *id == package.id).map(|(_, amount)| *amount))?;
        let completed = previous.plus(this_period)?;
        lines.push(Line {
            work_package_id: package.id.clone(),
            name: package.name.clone(),
            scheduled_value: package.planned,
            previous,
            this_period,
            this_period_percent: share(this_period, package.planned)?,
            total_completed: completed,
            percent_complete: share(completed, package.planned)?,
            retention: completed.times(rate)?.over(Num::HUNDRED)?.round(2)?,
            balance_to_finish: package.planned.minus(completed)?,
        });
    }
    let (total, changes) = (from.agreement.total, from.agreement.changes);
    let completed = sum(lines.iter().map(|line| line.total_completed))?;
    let held = sum(lines.iter().map(|line| line.retention))?;
    let summary = Summary {
        original_contract_sum: total.minus(changes)?,
        change_orders: changes,
        contract_sum_to_date: total,
        scheduled_total: sum(lines.iter().map(|line| line.scheduled_value))?,
        previous_completed: sum(lines.iter().map(|line| line.previous))?,
        this_period: sum(lines.iter().map(|line| line.this_period))?,
        completed_to_date: completed,
        percent_complete: share(completed, total)?,
        retention_percent: rate,
        retention_held: held,
        previous_certified: previous_net,
        current_due: completed.minus(held)?.minus(previous_net)?,
        balance_to_finish: total.minus(completed)?,
        previous_gross_billed: previous_gross,
        this_gross,
    };
    Ok((lines, summary))
}

/// The `subcontract_pay_app` rules over a statement.
async fn findings(
    ctx: &Ctx,
    id: &str,
    from: &Sources,
    (lines, summary): (&[Line], &Summary),
    (number, gross, reason): (&str, Num, &str),
) -> Result<Vec<Value>, Stop> {
    const CENT: Num = Num::new(1, 2);
    const CORRECT: &str = "subcontract.pay_app_correct.suggestion";
    let over = |amount: Num, limit: Num| Ok::<_, Stop>(amount.minus(limit)?.compare(CENT)?.is_gt());
    let mut judge = Judge::new(ctx, "subcontract_pay_app", &from.agreement.currency)?;
    let known = [from.agreement.title.as_str(), number].into_iter().find(|text| !text.is_empty());
    judge.documents(&crate::asked(ctx).await?, &judge::held(ctx, id).await?, known.unwrap_or("?"))?;

    let mut full = Vec::new();
    for (at, line) in lines.iter().enumerate() {
        let (planned, completed) = (line.scheduled_value, line.total_completed);
        if !py_strip(reason).is_empty() || !line.this_period.is_positive() || !over(completed, planned)? {
            continue;
        }
        let percent = if planned.is_positive() {
            Plain(completed.times(Num::HUNDRED)?.over(planned)?.round_even(2)?).to_string()
        } else {
            "-".to_owned()
        };
        let values = vec![
            ("line", label(at, &line.name)),
            ("percent", percent),
            ("scheduled", judge.amount(planned)?),
            ("completed", judge.amount(completed)?),
        ];
        full.push(Fail { element: label(at, &line.name), values });
    }
    judge.check("subcontract.pay_app_over_complete", full)?;

    let mut below = Vec::new();
    for (at, line) in lines.iter().enumerate().filter(|(_, line)| line.total_completed.is_negative()) {
        let values = vec![("line", label(at, &line.name)), ("completed", judge.amount(line.total_completed)?)];
        below.push(Fail { element: label(at, &line.name), values });
    }
    judge.check_as("subcontract.pay_app_line_negative", CORRECT, below)?;

    let (limit, billed) = (summary.contract_sum_to_date, summary.previous_gross_billed.plus(gross)?);
    let mut beyond = Vec::new();
    if limit.is_positive() && over(billed, limit)? {
        let element = if number.is_empty() { "?" } else { number }.to_owned();
        let values = vec![("billed", judge.amount(billed)?), ("limit", judge.amount(limit)?)];
        beyond.push(Fail { element, values });
    }
    judge.check_as("subcontract.pay_app_within_agreement", CORRECT, beyond)?;
    Ok(judge.done()?.iter().map(finding).collect())
}

fn finding(row: &Row) -> Value {
    json!({
        "rule_id": row.rule_id,
        "severity": row.severity,
        "passed": row.passed,
        "message": row.message,
        "element_ref": row.element_ref,
        "suggestion": row.suggestion,
    })
}

#[derive(Serialize)]
struct Statement {
    payment_application_id: Option<Id>,
    agreement_id: Id,
    application_number: String,
    status: String,
    period_start: Option<String>,
    period_end: Option<String>,
    currency: String,
    override_reason: Option<String>,
    lines: Vec<Line>,
    summary: Summary,
    findings: Vec<Value>,
}

async fn statement(ctx: Ctx, user: Principal) -> Outcome {
    let payment = ctx.id("payment_id")?;
    let unknown = Stop::Forward("no such pay application, which Python says");
    let id = of_payment(&ctx, &user, payment).await?.ok_or(unknown)?;
    let from = sources(&ctx, &id).await?;
    let current = from.applications.iter().find(|one| one.id == payment);
    let current = current.ok_or(Stop::Forward("a pay application that was just removed"))?;
    let reason = match current.reason.as_deref().map(serde_json::from_str) {
        None | Some(Ok(Value::Null)) => String::new(),
        Some(Ok(Value::String(reason))) => reason,
        _ => return Err(Stop::Forward("a reason that is no text")),
    };
    let (lines, summary) = build(&from, Some(current), &[])?;
    let judged = (current.application_number.as_str(), current.asked, reason.as_str());
    let findings = findings(&ctx, &id, &from, (&lines, &summary), judged).await?;
    let currency = if current.currency.is_empty() { &from.agreement.currency } else { &current.currency };
    Reply::json(&Statement {
        payment_application_id: Some(Id(payment.to_owned())),
        application_number: current.application_number.clone(),
        status: current.status.clone(),
        period_start: current.period_start.clone(),
        period_end: current.period_end.clone(),
        currency: currency.clone(),
        override_reason: Some(reason).filter(|reason| !reason.is_empty()),
        agreement_id: Id(id),
        lines,
        summary,
        findings,
    })
}

struct Typed {
    package: String,
    claimed: Num,
    percent: Option<Num>,
}

struct Preview {
    lines: Vec<Typed>,
    reason: Option<String>,
}

impl Input for Preview {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let read = |fields: &Fields| -> Result<Typed, Stop> {
            Ok(Typed {
                package: fields.get("work_package_id", id)?.required()?,
                claimed: fields.get("claimed_amount", amount)?.or(NONE)?,
                percent: fields.get("this_period_percent", percent)?.optional(),
            })
        };
        let line = |value: &Value| Fields::of(value).and_then(|fields| read(&fields).ok());
        let reason = |value: &Value| value.as_str().filter(|text| text.chars().count() <= 1000).map(str::to_owned);
        Ok(Self {
            lines: fields.get("lines", list(0, usize::MAX, line))?.or(Vec::new())?,
            reason: fields.get("overage_reason", reason)?.optional(),
        })
    }
}

async fn preview(ctx: Ctx, user: Principal, new: Preview, change: Change) -> Result<Written, Stop> {
    let id = ctx.id("agreement_id")?;
    of_agreement(&ctx, &user, id).await?;
    let from = sources(&ctx, id).await?;
    let mut typed = Vec::with_capacity(new.lines.len());
    for line in new.lines {
        let Some(package) = from.packages.iter().find(|package| package.id == line.package) else {
            let detail = json!({"code": "work_package_not_on_agreement", "work_package_id": line.package});
            return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
        };
        let amount = match line.percent {
            Some(percent) => package.planned.times(percent)?.over(Num::HUNDRED)?.round(2)?,
            None => line.claimed,
        };
        typed.push((line.package, amount));
    }
    let (lines, summary) = build(&from, None, &typed)?;
    let reason = new.reason.unwrap_or_default();
    let judged = ("", summary.this_gross, reason.as_str());
    let findings = findings(&ctx, id, &from, (&lines, &summary), judged).await?;
    let reply = Reply::json(&Statement {
        payment_application_id: None,
        agreement_id: Id(id.to_owned()),
        application_number: String::new(),
        status: "draft".to_owned(),
        period_start: None,
        period_end: None,
        currency: from.agreement.currency.clone(),
        override_reason: Some(reason).filter(|reason| !reason.is_empty()),
        lines,
        summary,
        findings,
    })?;
    let history = History::Silent("a preview saves nothing");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}
