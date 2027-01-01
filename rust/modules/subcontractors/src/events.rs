//! The decisions on a firm and on a pay application that other modules hear of.

use std::collections::HashMap;

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Refusal, Reply, State,
    Stop, Update, Written, ask,
    body::{id as uuid, list, stripped},
    stored::{Id, failed},
    text::py_strip,
};
use serde_json::{Map, Value, json};

use crate::{
    generated::{PrequalificationResponse, SubcontractorResponse, prequalification_response, subcontractor_response},
    of_agreement, of_project,
    records::{PaymentApplication, payment_application},
    write::missing,
};

const UPDATE: &str = "subcontractors.update";
const APPROVE: &str = "subcontractors.approve_prequalification";
const BLOCK: &str = "subcontractors.block";
const FIRM: &str = "oe_subcontractors_subcontractor";

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "a firm belongs to no project, and the handler checks a pay application",
    };
    let post = Method::POST;
    module
        .write(
            "submit_prequalification",
            post.clone(),
            "/api/v1/subcontractors/prequalifications/{prequal_id}/submit",
            of(UPDATE),
            State::On,
            submit_prequalification,
        )
        .write(
            "approve_prequalification",
            post.clone(),
            "/api/v1/subcontractors/prequalifications/{prequal_id}/approve",
            of(APPROVE),
            State::On,
            approve_prequalification,
        )
        .write(
            "reject_prequalification",
            post.clone(),
            "/api/v1/subcontractors/prequalifications/{prequal_id}/reject",
            of(APPROVE),
            State::On,
            reject_prequalification,
        )
        .write_body(
            "block_subcontractor",
            post.clone(),
            "/api/v1/subcontractors/subcontractors/{sub_id}/block",
            of(BLOCK),
            State::On,
            block_firm,
        )
        .write(
            "unblock_subcontractor",
            post.clone(),
            "/api/v1/subcontractors/subcontractors/{sub_id}/unblock",
            of(BLOCK),
            State::On,
            unblock_firm,
        )
        .write_body(
            "include_payment_applications_in_claim",
            post.clone(),
            "/api/v1/subcontractors/progress-claims/{claim_id}/rollup/include",
            of(UPDATE),
            State::On,
            include_applications,
        )
        .write(
            "exclude_payment_application",
            post,
            "/api/v1/subcontractors/payment-applications/{payment_id}/exclude-from-claim",
            of(UPDATE),
            State::On,
            exclude_application,
        )
}

fn event(name: &'static str, kind: &str, id: &str, data: Value) -> Events {
    Events::Send(vec![Event { name, source_module: "subcontractors", object: format!("{kind}:{id}"), data }])
}

const UNRECORDED: History = History::Silent("Python keeps no history of this change");

// ── Prequalification ──

/// The state of an application and its firm, with the row locked.
async fn application(change: &mut Change, id: &str) -> Result<(String, String), Stop> {
    let found: Option<(String, String)> = sqlx::query_as(
        "SELECT status, subcontractor_id FROM oe_subcontractors_prequalification WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    found.ok_or(Stop::Forward("Python translates this refusal"))
}

async fn answered(change: &mut Change, id: &str) -> Result<Reply, Stop> {
    let row: PrequalificationResponse = sqlx::query_as(concat!(
        "SELECT ",
        prequalification_response!(),
        "FROM oe_subcontractors_prequalification t WHERE t.id = $1"
    ))
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    Reply::json(&row)
}

fn no_way(from: &str, to: &str) -> Stop {
    let text = format!("Invalid prequalification transition: {from} -> {to}");
    Refusal::new(StatusCode::BAD_REQUEST, text).into()
}

async fn submit_prequalification(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("prequal_id")?;
    let (from, firm) = application(&mut change, id).await?;
    if from != "draft" {
        return Err(no_way(&from, "submitted"));
    }
    sqlx::query(
        "UPDATE oe_subcontractors_prequalification SET status = 'submitted', submitted_at = clock_timestamp(), \
                updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .execute(change.db())
    .await?;
    let reply = answered(&mut change, id).await?;
    let data = json!({"prequalification_id": id, "subcontractor_id": firm});
    let told = event("subcontractors.prequalification.submitted", "prequalification", id, data);
    Ok(change.done(reply, UNRECORDED, told))
}

/// Write the decision to the application and to its firm.
async fn decide(
    change: &mut Change,
    user: &Principal,
    id: &str,
    firm: &str,
    from: &str,
    to: &'static str,
    notes: Option<&str>,
) -> Result<(Reply, History), Stop> {
    sqlx::query(
        "UPDATE oe_subcontractors_prequalification SET status = $2, reviewer_id = $3, decision_notes = $4, \
                decision_at = clock_timestamp(), updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .bind(to)
    .bind(&user.id)
    .bind(notes)
    .execute(change.db())
    .await?;
    let mut parent = Update::new(FIRM);
    parent.put("prequalification_status", to, "");
    parent.run(firm, change.db()).await?;
    let reply = answered(change, id).await?;
    let row = Activity {
        entity_type: "subcontractor_prequalification",
        entity_id: id.to_owned(),
        action: "status_changed",
        module: Some("subcontractors"),
        metadata: Map::new(),
    };
    let mut history = History::Moved { row, from: from.to_owned(), to: to.to_owned() }
        .between(Some(json!({"status": from})), Some(json!({"status": to})))
        .under("subcontractor", firm);
    if let Some(notes) = notes {
        history = history.because(notes);
    }
    Ok((reply, history))
}

async fn approve_prequalification(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("prequal_id")?;
    let notes = ask::text(&ctx, "notes", 0, usize::MAX)?;
    let (from, firm) = application(&mut change, id).await?;
    // Python takes a submitted one through the review first, and names that as the state it left.
    if !matches!(from.as_str(), "submitted" | "under_review") {
        return Err(no_way(&from, "approved"));
    }
    let (reply, history) = decide(&mut change, &user, id, &firm, "under_review", "approved", notes).await?;
    let data = json!({"prequalification_id": id, "subcontractor_id": firm});
    let told = event("subcontractors.prequalification.approved", "prequalification", id, data);
    Ok(change.done(reply, history, told))
}

async fn reject_prequalification(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("prequal_id")?;
    let notes = ask::text(&ctx, "notes", 0, usize::MAX)?;
    let (from, firm) = application(&mut change, id).await?;
    if !matches!(from.as_str(), "submitted" | "under_review") {
        return Err(no_way(&from, "rejected"));
    }
    let (reply, history) = decide(&mut change, &user, id, &firm, &from, "rejected", notes).await?;
    Ok(change.done(reply, history, Events::Silent("Python publishes only the approval")))
}

// ── The block on a firm ──

pub struct Reason(String);

impl Input for Reason {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Python turns line breaks and NUL into spaces and strips again.
        let plain = |value: &Value| stripped(1, 2000)(value).filter(|text| !text.contains(['\r', '\n', '\0']));
        Ok(Self(fields.get("reason", plain)?.required()?))
    }
}

/// Set or lift the block.
async fn set_block(change: &mut Change, id: &str, reason: Option<&str>) -> Result<Reply, Stop> {
    let row: Option<SubcontractorResponse> = sqlx::query_as(concat!(
        "SELECT ",
        subcontractor_response!(),
        "FROM oe_subcontractors_subcontractor t WHERE t.id = $1 FOR UPDATE"
    ))
    .bind(id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let mut row = row.ok_or_else(|| missing("Subcontractor not found"))?;
    let mut update = Update::new(FIRM);
    update.put("is_blocked", reason.is_some(), "");
    update.put("blocked_reason", reason, "");
    if let Some(at) = update.run(id, change.db()).await? {
        row.updated_at = at;
    }
    row.is_blocked = reason.is_some();
    row.blocked_reason = reason.map(str::to_owned);
    Reply::json(&row)
}

async fn block_firm(ctx: Ctx, user: Principal, new: Reason, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("sub_id")?;
    let reply = set_block(&mut change, id, Some(&new.0)).await?;
    let data = json!({"subcontractor_id": id, "reason": new.0, "by_user_id": user.id});
    let told = event("subcontractors.blocked", "subcontractor", id, data);
    Ok(change.done(reply, UNRECORDED, told))
}

async fn unblock_firm(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("sub_id")?;
    let reply = set_block(&mut change, id, None).await?;
    let data = json!({"subcontractor_id": id, "by_user_id": user.id});
    let told = event("subcontractors.unblocked", "subcontractor", id, data);
    Ok(change.done(reply, UNRECORDED, told))
}

// ── A pay application out of its claim ──

async fn exclude_application(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("payment_id")?;
    let row: Option<PaymentApplication> = sqlx::query_as(concat!(
        "SELECT ",
        payment_application!(),
        "FROM oe_subcontractors_payment_application t WHERE t.id = $1 FOR UPDATE"
    ))
    .bind(id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let mut row = row.ok_or_else(|| missing("Payment application not found"))?;
    let (agreement, claim): (String, Option<String>) = sqlx::query_as(
        "SELECT agreement_id, progress_claim_id FROM oe_subcontractors_payment_application WHERE id = $1",
    )
    .bind(id)
    .fetch_one(change.db())
    .await?;
    of_agreement(&ctx, &user, &agreement).await?;
    let Some(claim) = claim else {
        return Ok(change.done(Reply::json(&row)?, UNRECORDED, Events::Silent("it was part of no claim")));
    };
    let status: Option<String> = sqlx::query_scalar("SELECT status FROM oe_contracts_progress_claim WHERE id = $1")
        .bind(&claim)
        .fetch_optional(change.db())
        .await?;
    if let Some(status) = status.filter(|status| !matches!(status.as_str(), "draft" | "submitted")) {
        if status.contains(['\'', '\\']) || !status.is_ascii() {
            return Err(Stop::Forward("a state that Python quotes in its own way"));
        }
        let message = format!("The pay application is part of a claim that is '{status}' and can no longer change.");
        let detail = json!({"code": "claim_not_editable", "message": message, "claim_status": status});
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let mut update = Update::new("oe_subcontractors_payment_application");
    update.put("progress_claim_id", None::<String>, "");
    if let Some(at) = update.run(id, change.db()).await? {
        row.updated_at = at;
    }
    row.progress_claim_id = None;
    let data = json!({
        "payment_application_id": id,
        "progress_claim_id": claim,
        "agreement_id": agreement,
        "excluded_by": user.id,
    });
    let told = event("subcontractors.payment_application.excluded", "payment_application", id, data);
    Ok(change.done(Reply::json(&row)?, UNRECORDED, told))
}

// ── Pay applications into a claim ──

pub struct Included(Vec<String>);

impl Input for Included {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("payment_application_ids", list(1, 200, uuid))?.required()?))
    }
}

/// A refusal the claim page branches on by its code.
fn refused(status: StatusCode, code: &str, message: &str, extra: Value) -> Stop {
    let mut detail = json!({"code": code, "message": message});
    if let (Some(detail), Value::Object(extra)) = (detail.as_object_mut(), extra) {
        detail.extend(extra);
    }
    Refusal::new(status, detail).into()
}

#[derive(sqlx::FromRow)]
struct Billing {
    project_id: String,
    subcontractor_id: String,
    prime_contract_id: Option<String>,
    currency: Option<String>,
}

pub(crate) fn code(text: Option<&str>) -> String {
    py_strip(text.unwrap_or_default()).to_uppercase()
}

async fn include_applications(ctx: Ctx, user: Principal, new: Included, mut change: Change) -> Result<Written, Stop> {
    let claim = ctx.id("claim_id")?;
    let found: Option<(String, String, Option<String>)> =
        sqlx::query_as("SELECT contract_id, status, currency FROM oe_contracts_progress_claim WHERE id = $1")
            .bind(claim)
            .fetch_optional(change.db())
            .await?;
    let (contract, status, currency) = found.ok_or_else(|| missing("Progress claim not found"))?;
    let found: Option<(String, Option<String>)> =
        sqlx::query_as("SELECT project_id, currency FROM oe_contracts_contract WHERE id = $1")
            .bind(&contract)
            .fetch_optional(change.db())
            .await?;
    let (project, contract_currency) = found.ok_or_else(|| missing("Contract not found"))?;
    of_project(&ctx, &user, &project).await?;
    if !matches!(status.as_str(), "draft" | "submitted") {
        if status.contains(['\'', '\\']) || !status.is_ascii() {
            return Err(Stop::Forward("a state that Python quotes in its own way"));
        }
        let message =
            format!("Pay applications can only be included in a draft or submitted claim; this claim is '{status}'.");
        let extra = json!({"claim_status": status});
        return Err(refused(StatusCode::CONFLICT, "claim_not_editable", &message, extra));
    }
    let claim_currency =
        currency.filter(|text| !text.is_empty()).or(contract_currency).unwrap_or_default().to_uppercase();
    let mut wanted: Vec<&String> = Vec::with_capacity(new.0.len());
    for id in &new.0 {
        if !wanted.contains(&id) {
            wanted.push(id);
        }
    }
    let asked: Vec<String> = wanted.iter().map(|id| (*id).clone()).collect();
    let rows: Vec<PaymentApplication> = sqlx::query_as(concat!(
        "SELECT ",
        payment_application!(),
        "FROM oe_subcontractors_payment_application t WHERE t.id = ANY($1) ORDER BY t.id FOR UPDATE"
    ))
    .bind(&asked)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let mut locked: HashMap<String, PaymentApplication> = rows.into_iter().map(|row| (row.id.0.clone(), row)).collect();
    let absent: Vec<&String> = wanted.iter().copied().filter(|id| !locked.contains_key(*id)).collect();
    if !absent.is_empty() {
        let detail = json!({"code": "payment_application_not_found", "payment_application_ids": absent});
        return Err(Refusal::new(StatusCode::NOT_FOUND, detail).into());
    }

    let mut answer: Vec<PaymentApplication> = Vec::with_capacity(wanted.len());
    let mut linked: Vec<(String, String, String)> = Vec::new();
    for id in wanted {
        let Some(mut row) = locked.remove(id) else {
            return Err(Stop::Forward("a pay application listed twice"));
        };
        let billing: Option<Billing> = sqlx::query_as(
            "SELECT project_id, subcontractor_id, prime_contract_id, currency \
               FROM oe_subcontractors_agreement WHERE id = $1",
        )
        .bind(&row.agreement_id.0)
        .fetch_optional(change.db())
        .await?;
        let named = json!({"payment_application_id": id, "application_number": row.application_number});
        let Some(billing) = billing.filter(|billing| billing.project_id == project) else {
            let message = "This pay application belongs to a subcontract on another project.";
            return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "pay_application_other_project", message, named));
        };
        if billing.prime_contract_id.as_ref().is_some_and(|prime| *prime != contract) {
            let message = "This pay application's subcontract sits under a different prime contract.";
            let name = "pay_application_other_prime_contract";
            return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, name, message, named));
        }
        if row.status == "rejected" {
            let message = "A rejected pay application cannot be billed to the owner.";
            return Err(refused(StatusCode::CONFLICT, "pay_application_rejected", message, named));
        }
        let linked_to = row.progress_claim_id.as_ref().map(|other| other.0.clone());
        if let Some(other) = linked_to.as_deref().filter(|other| *other != claim) {
            let message = "This pay application is already included in another progress claim.";
            let extra = json!({"progress_claim_id": other, "payment_application_id": id,
                               "application_number": row.application_number});
            return Err(refused(StatusCode::CONFLICT, "pay_application_in_other_claim", message, extra));
        }
        let own = code(Some(&row.currency));
        let paid_in = if own.is_empty() { code(billing.currency.as_deref()) } else { own };
        let claimed_in = py_strip(&claim_currency);
        if !paid_in.is_empty() && !claimed_in.is_empty() && paid_in != claimed_in {
            let message =
                "The pay application is in a different currency than the claim; currencies are never blended.";
            let extra = json!({"pay_application_currency": paid_in, "claim_currency": claim_currency,
                               "payment_application_id": id, "application_number": row.application_number});
            return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "currency_mismatch", message, extra));
        }
        if linked_to.is_none() {
            linked.push((id.clone(), row.agreement_id.0.clone(), billing.subcontractor_id));
            row.progress_claim_id = Some(Id(claim.to_owned()));
        }
        answer.push(row);
    }

    let mut events = Vec::with_capacity(linked.len());
    for (id, agreement, firm) in linked {
        let mut update = Update::new("oe_subcontractors_payment_application");
        update.put("progress_claim_id", claim.to_owned(), "");
        let at = update.run(&id, change.db()).await?;
        if let (Some(at), Some(row)) = (at, answer.iter_mut().find(|row| row.id.0 == id)) {
            row.updated_at = at;
        }
        events.push(Event {
            name: "subcontractors.payment_application.included",
            source_module: "subcontractors",
            object: format!("payment_application:{id}"),
            data: json!({
                "payment_application_id": id,
                "progress_claim_id": claim,
                "contract_id": contract,
                "agreement_id": agreement,
                "subcontractor_id": firm,
                "project_id": project,
                "included_by": user.id,
            }),
        });
    }
    let told = if events.is_empty() {
        Events::Silent("every one was part of the claim already")
    } else {
        Events::Send(events)
    };
    Ok(change.done(Reply::json(&answer)?, UNRECORDED, told))
}
