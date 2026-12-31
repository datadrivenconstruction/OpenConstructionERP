//! The decisions on a firm and on a pay application that other modules hear of.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Refusal, Reply, State,
    Stop, Update, Written, ask, body::stripped, stored::failed,
};
use serde_json::{Map, Value, json};

use crate::{
    generated::{PrequalificationResponse, SubcontractorResponse, prequalification_response, subcontractor_response},
    of_agreement,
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

/// Set or lift the block. Python answers with the row it had read, so the time of the last change
/// is the one before.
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
    update.run(id, change.db()).await?;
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
    // Python answers with the row it had read here too.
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
    update.run(id, change.db()).await?;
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
