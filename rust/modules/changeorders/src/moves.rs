//! Submitting and rejecting an order, and the start of its chain of approvers. Each tells the subscribers.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Refusal, Reply, State,
    Stop, Update, Written,
    body::{id as identifier, list},
    new_id,
    stored::{Record, failed},
};
use serde_json::{Value, json};

use crate::{
    ONE, STEPS, Step, finished,
    rules::{RULES, after},
    write::{Held, lines, opened, places},
};

const TABLE: &str = "oe_changeorders_order";
const WAITING: &str = "changeorders.notify.awaiting_approval";

pub(crate) fn declare(module: Module) -> Module {
    let may = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the order",
    };
    let approve = may("changeorders.approve");
    module
        .write(
            "submit_order",
            Method::POST,
            "/api/v1/changeorders/{order_id}/submit/",
            may("changeorders.update"),
            State::Off,
            submit,
        )
        .write("reject_order", Method::POST, "/api/v1/changeorders/{order_id}/reject/", approve, State::Off, reject)
        .write_body(
            "start_approval_chain",
            Method::POST,
            "/api/v1/changeorders/{order_id}/approval-chain",
            approve,
            State::Off,
            start_chain,
        )
}

fn refused(status: StatusCode, detail: impl Into<String>) -> Stop {
    Refusal::new(status, detail.into()).into()
}

fn may_become(status: &str, target: &str) -> Result<(), Stop> {
    if after(status).contains(&target) {
        return Ok(());
    }
    Err(refused(StatusCode::BAD_REQUEST, format!("Cannot transition from '{status}' to '{target}'")))
}

fn moved(order: &str, row: &Held, to: &str) -> History {
    let mut metadata = Record::new();
    metadata.insert("code".into(), Value::String(row.code.clone()));
    History::Moved {
        row: Activity {
            entity_type: "change_order",
            entity_id: order.to_owned(),
            action: "status_changed",
            module: None,
            metadata,
        },
        from: row.status.clone(),
        to: to.to_owned(),
    }
}

fn event(name: &'static str, order: &str, data: Value) -> Event {
    Event { name, source_module: "oe_changeorders", object: format!("change_order:{order}"), data }
}

/// `datetime.now(UTC).isoformat()[:19]`.
async fn second(change: &mut Change) -> Result<String, Stop> {
    let mut now = change.now().await?;
    now.truncate(19);
    Ok(now)
}

async fn shown(ctx: &Ctx, id: &str, change: &mut Change) -> Result<Reply, Stop> {
    let order: crate::Order = sqlx::query_as(ONE).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&finished(ctx, vec![order]).await?.remove(0))
}

async fn submit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("order_id")?;
    let row = opened(&ctx, &user, id, &mut change).await?;
    may_become(&row.status, "submitted")?;
    if row.mirrors() {
        return Err(Stop::Forward("the amount of a mirrored order"));
    }
    let mut subject = row.subject(id, places(&ctx, &row.currency)?, lines(id, &mut change).await?)?;
    subject.status.1 = "submitted".into();
    subject.linked = row.linked();
    subject.allocations = row.allocations()?;
    if !RULES.gate_money(&ctx, "submitted", &subject, None)?.is_empty() {
        return Err(Stop::Forward("Python words the warnings"));
    }
    let now = second(&mut change).await?;
    let mut update = Update::new(TABLE);
    update.put("status", "submitted", "");
    update.put("submitted_by", user.id.clone(), "");
    update.put("submitted_at", now, "");
    update.run(id, change.db()).await?;
    let told = event(WAITING, id, json!({"change_order_id": id, "project_id": row.project_id, "actor_id": user.id}));
    let reply = shown(&ctx, id, &mut change).await?;
    Ok(change.done(reply, moved(id, &row, "submitted"), Events::Send(vec![told])))
}

async fn has_chain(id: &str, change: &mut Change) -> Result<bool, Stop> {
    sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_changeorder_approval WHERE change_order_id = $1)")
        .bind(id)
        .fetch_one(change.db())
        .await
        .map_err(failed)
}

async fn reject(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("order_id")?;
    let row = opened(&ctx, &user, id, &mut change).await?;
    if has_chain(id, &mut change).await? {
        let detail = "This change order has a multi-step approval chain. \
                      Use POST /v1/changeorders/{id}/advance-approval instead.";
        return Err(refused(StatusCode::CONFLICT, detail));
    }
    if row.submitted_by.as_deref() == Some(user.id.as_str()) {
        let detail = "You cannot reject a change order you submitted yourself (four-eyes principle).";
        return Err(refused(StatusCode::FORBIDDEN, detail));
    }
    may_become(&row.status, "rejected")?;
    let now = second(&mut change).await?;
    let mut update = Update::new(TABLE);
    update.put("status", "rejected", "");
    update.put("rejected_by", user.id.clone(), "");
    update.put("rejected_at", now, "");
    update.put("current_approval_step", None::<i32>, "");
    update.run(id, change.db()).await?;
    let told = event(
        "changeorders.notify.decided",
        id,
        json!({"change_order_id": id, "project_id": row.project_id, "decision": "rejected", "actor_id": user.id}),
    );
    let reply = shown(&ctx, id, &mut change).await?;
    Ok(change.done(reply, moved(id, &row, "rejected"), Events::Send(vec![told])))
}

struct Chain {
    approvers: Vec<String>,
}

impl Input for Chain {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { approvers: fields.get("approver_user_ids", list(1, 20, identifier))?.required()? })
    }
}

async fn start_chain(ctx: Ctx, user: Principal, new: Chain, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("order_id")?;
    let row = opened(&ctx, &user, id, &mut change).await?;
    if row.status != "submitted" {
        let detail = format!(
            "Approval chain can only be started on a 'submitted' change order (current status: '{}').",
            row.status
        );
        return Err(refused(StatusCode::BAD_REQUEST, detail));
    }
    if has_chain(id, &mut change).await? {
        let detail =
            "An approval chain already exists for this change order. Use /advance-approval to drive it forward.";
        return Err(refused(StatusCode::CONFLICT, detail));
    }
    if row.submitted_by.as_ref().is_some_and(|submitter| new.approvers.contains(submitter)) {
        let detail = "The change-order submitter cannot be an approver on their own chain (four-eyes principle). \
                      Remove the submitter from the approver list.";
        return Err(refused(StatusCode::FORBIDDEN, detail));
    }
    let known: bool = sqlx::query_scalar(
        "SELECT NOT EXISTS (SELECT 1 FROM unnest($1::text[]) a WHERE a NOT IN (SELECT id FROM oe_users_user))",
    )
    .bind(&new.approvers)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    if !known {
        return Err(Stop::Forward("an approver the database refuses"));
    }
    for (step, approver) in (1_i32..).zip(&new.approvers) {
        sqlx::query(
            "INSERT INTO oe_changeorder_approval (id, created_at, updated_at, change_order_id, step_order, \
             approver_user_id, decision) SELECT $1, t, t, $2, $3, $4, 'pending' FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(id)
        .bind(step)
        .bind(approver)
        .execute(change.db())
        .await?;
    }
    let mut update = Update::new(TABLE);
    update.put("current_approval_step", 1_i32, "");
    update.run(id, change.db()).await?;
    let steps: Vec<Step> = sqlx::query_as(STEPS).bind(id).fetch_all(change.db()).await.map_err(failed)?;
    let started = json!({"co_id": id, "steps": steps.len(), "first_approver_user_id": new.approvers.first()});
    let waiting = json!({"change_order_id": id, "project_id": row.project_id, "actor_id": null});
    let events = vec![event("changeorders.approval.started", id, started), event(WAITING, id, waiting)];
    let reply = Reply::json(&steps)?.created();
    Ok(change.done(reply, History::Silent("Python logs the start of a chain nowhere"), Events::Send(events)))
}
