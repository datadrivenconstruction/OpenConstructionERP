//! Submitting and deciding a variation request, issuing and completing an order, and lines added in
//! bulk. A request with a bill of its own, a project with a commitment matrix and every refusal are
//! Python's.

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop,
    Update, Written,
    body::{id, record, stripped, text, whole},
    commitment, json, new_id,
    num::{Num, Plain},
    stored::{Stored, failed},
};
use serde_json::{Map, Value, json};

use crate::{
    ORDER, Order, REQUEST, Request,
    events::next_code,
    write::{self, MISSING, ORDER_STATE, choice, finite, locked, moved, now_iso},
};

const REQUEST_HELD: &str = "SELECT project_id, status::text FROM oe_variations_request WHERE id = $1 FOR UPDATE";

pub(crate) fn routes(module: Module) -> Module {
    let by = |permission| Access::NoProject { permission: Some(permission), reason: crate::CHECKED };
    let approve = by("variations.approve_request");
    module
        .write(
            "submit_variation_request",
            Method::POST,
            "/api/v1/variations/variation-requests/{vr_id}/submit",
            by("variations.submit_request"),
            State::On,
            submit,
        )
        .write_body(
            "approve_variation_request",
            Method::POST,
            "/api/v1/variations/variation-requests/{vr_id}/approve",
            approve,
            State::On,
            approve_request,
        )
        .write_body(
            "reject_variation_request",
            Method::POST,
            "/api/v1/variations/variation-requests/{vr_id}/reject",
            approve,
            State::On,
            reject_request,
        )
        .write_body(
            "create_variation_order",
            Method::POST,
            "/api/v1/variations/variation-orders/",
            Access::ProjectInBody { permission: Some("variations.create"), rule: Rule::Shared },
            State::On,
            create_order,
        )
        .write(
            "complete_variation_order",
            Method::POST,
            "/api/v1/variations/variation-orders/{vo_id}/complete",
            by("variations.complete_vo"),
            State::On,
            complete_order,
        )
        .write_rows(
            "bulk_cost_impacts",
            Method::POST,
            "/api/v1/variations/variation-orders/{vo_id}/cost-impacts/bulk",
            by("variations.update"),
            State::On,
            write::bulk_cost_impacts,
        )
        .write_rows(
            "bulk_daywork_lines",
            Method::POST,
            "/api/v1/variations/daywork-sheets/{sheet_id}/lines/bulk",
            by("variations.update"),
            State::On,
            write::bulk_daywork_lines,
        )
}

fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored amount that is no number"))
}

/// The high value gate. Only an administrator or an amount under the built-in bar passes here; a
/// project with a matrix has a bar of its own.
async fn authorised(change: &mut Change, user: &Principal, project: &str, value: Num) -> Result<(), Stop> {
    if user.is_admin() {
        return Ok(());
    }
    commitment::no_change_threshold(change.db(), project).await?;
    if value.abs().compare(Num::new(100_000, 0))?.is_gt() { Err(MISSING) } else { Ok(()) }
}

/// The request as it is after the change, with its row of history and its events.
async fn told(
    mut change: Change,
    user: &Principal,
    id: &str,
    update: Update,
    (from, to): (String, &'static str),
    notes: Option<String>,
) -> Result<Written, Stop> {
    let name = match to {
        "submitted" => "variations.request.submitted",
        "approved" => "variations.request.approved",
        _ => "variations.request.rejected",
    };
    update.run(id, change.db()).await?;
    let row: Request = sqlx::query_as(REQUEST).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let mut metadata = Map::new();
    metadata.insert("code".to_owned(), row.code.clone().into());
    let activity = Activity {
        entity_type: "variation_request",
        entity_id: id.to_owned(),
        action: "status_changed",
        module: None,
        metadata,
    };
    let mut history = History::Moved { row: activity, from, to: to.to_owned() };
    if let Some(notes) = notes {
        history = history.because(notes);
    }
    let object = format!("variation_request:{id}");
    let data = json!({"project_id": row.project_id.0, "request_id": id, "code": row.code, "to_status": to});
    let notify = json!({"request_id": id, "to_status": to, "actor_id": user.id});
    let events = vec![
        Event { name, source_module: "variations", object: object.clone(), data },
        Event { name: "variations.notify.request", source_module: "variations", object, data: notify },
    ];
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, history, Events::Send(events)))
}

async fn submit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, status) = locked(&ctx, &user, &mut change, REQUEST_HELD, "vr_id").await?;
    if status.as_deref() != Some("draft") {
        return Err(MISSING);
    }
    let billed: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_boq_boq WHERE variation_request_id = $1)")
        .bind(&id)
        .fetch_one(change.db())
        .await?;
    if billed {
        return Err(Stop::Forward("Python freezes the bill of the request with it"));
    }
    let now = now_iso(&mut change).await?;
    let mut update = Update::new("oe_variations_request");
    update.put("status", "submitted", "");
    update.put("submitted_at", now, "");
    update.put("submitted_boq_id", None::<String>, "");
    update.put("submitted_boq_total", None::<String>, "::text::numeric");
    update.put("submitted_boq_snapshot_id", None::<String>, "");
    told(change, &user, &id, update, ("draft".to_owned(), "submitted"), None).await
}

pub(crate) struct Decision {
    notes: Option<String>,
    amount: Option<Num>,
    variance: Option<String>,
}

impl Input for Decision {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The days are checked by the schema and used by nobody here.
        fields.get("granted_days", whole(0, 3650))?;
        Ok(Self {
            notes: fields.get("decision_notes", text(0, usize::MAX))?.optional(),
            amount: fields.get("decided_amount", finite)?.optional(),
            variance: fields.get("agreed_variance_note", text(0, usize::MAX))?.optional(),
        })
    }
}

async fn open_request(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, Request), Stop> {
    let (id, _) = locked(ctx, user, change, REQUEST_HELD, "vr_id").await?;
    let row: Request = sqlx::query_as(REQUEST).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    Ok((id, row))
}

async fn approve_request(ctx: Ctx, user: Principal, new: Decision, mut change: Change) -> Result<Written, Stop> {
    let (id, row) = open_request(&ctx, &user, &mut change).await?;
    let estimated = number(&row.estimated_cost_impact)?;
    let value = match new.amount {
        Some(named) if named.compare(estimated)?.is_gt() => named,
        _ => estimated,
    };
    authorised(&mut change, &user, &row.project_id.0, value).await?;
    if !matches!(row.status.as_str(), "submitted" | "under_review") {
        return Err(MISSING);
    }
    let baseline = row.submitted_boq_total.as_deref().map(number).transpose()?;
    let note = oe_core::text::py_strip(new.variance.as_deref().unwrap_or_default()).to_owned();
    let (agreed, basis) = match (new.amount, baseline) {
        (Some(named), baseline) => {
            if let Some(baseline) = baseline {
                let gap = named.plus(Num::ZERO.minus(baseline)?)?.abs();
                if note.is_empty() && !gap.compare(Num::new(1, 2))?.is_lt() {
                    return Err(Stop::Forward("Python asks why the amount differs"));
                }
            }
            (named, "negotiated")
        }
        (None, Some(baseline)) => (baseline, "priced_boq"),
        (None, None) => (estimated, "headline_estimate"),
    };
    let now = now_iso(&mut change).await?;
    let mut update = Update::new("oe_variations_request");
    update.put("status", "approved", "");
    update.put("decision_at", now, "");
    update.put("decided_by", user.id.clone(), "");
    if let Some(notes) = &new.notes {
        update.put("decision_notes", notes.clone(), "");
    }
    update.put("agreed_cost_impact", agreed.to_string(), "::text::numeric");
    update.put("agreed_basis", basis, "");
    update.put("agreed_variance_note", note, "");
    told(change, &user, &id, update, (row.status, "approved"), new.notes).await
}

async fn reject_request(ctx: Ctx, user: Principal, new: Decision, mut change: Change) -> Result<Written, Stop> {
    let (id, row) = open_request(&ctx, &user, &mut change).await?;
    if !matches!(row.status.as_str(), "submitted" | "under_review") {
        return Err(MISSING);
    }
    let now = now_iso(&mut change).await?;
    let mut update = Update::new("oe_variations_request");
    update.put("status", "rejected", "");
    update.put("decision_at", now, "");
    update.put("decided_by", user.id.clone(), "");
    if let Some(notes) = &new.notes {
        update.put("decision_notes", notes.clone(), "");
    }
    told(change, &user, &id, update, (row.status, "rejected"), new.notes).await
}

// ── Orders ───────────────────────────────────────────────────────────────────

pub(crate) struct NewOrder {
    project_id: String,
    request: Option<String>,
    title: String,
    amount: Num,
    days: i32,
    currency: String,
    agreed: Option<String>,
    signed: Option<String>,
    reference: Option<String>,
    contract: Option<String>,
    standard: String,
    clause: String,
    metadata: Map<String, Value>,
}

impl Input for NewOrder {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // A new order starts as issued; Python refuses any other.
        fields.get("status", choice(&["issued"]))?.or(String::new())?;
        let days = |value: &Value| whole(-3650, 3650)(value).and_then(|days| i32::try_from(days).ok());
        Ok(Self {
            project_id: fields.get("project_id", id)?.required()?,
            request: fields.get("variation_request_id", id)?.optional(),
            title: fields.get("title", stripped(0, 500))?.or(String::new())?,
            amount: fields.get("final_cost_impact", finite)?.or(Num::ZERO)?,
            days: fields.get("final_schedule_days", days)?.or(0)?,
            currency: fields.get("currency", stripped(0, 10))?.or(String::new())?,
            agreed: fields.get("agreed_at", stripped(0, 40))?.optional(),
            signed: fields.get("signed_by", stripped(0, 36))?.optional(),
            reference: fields.get("reference_change_order_id", id)?.optional(),
            contract: fields.get("affected_contract_id", id)?.optional(),
            standard: fields.get("contract_standard", stripped(0, 20))?.or(String::new())?,
            clause: fields.get("contract_clause_ref", stripped(0, 60))?.or(String::new())?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_order(_: Ctx, user: Principal, new: NewOrder, mut change: Change) -> Result<Written, Stop> {
    authorised(&mut change, &user, &new.project_id, new.amount).await?;
    let codes: Vec<String> = sqlx::query_scalar("SELECT code FROM oe_variations_order WHERE project_id = $1")
        .bind(&new.project_id)
        .fetch_all(change.db())
        .await?;
    let code = next_code("VO-", &codes)?;
    let mut standard = new.standard.to_uppercase();
    let mut clause = new.clause;
    if let Some(request) = new.request.as_ref().filter(|_| standard.is_empty() || clause.is_empty()) {
        let found: Option<(String, String, String)> = sqlx::query_as(
            "SELECT project_id, contract_standard, contract_clause_ref FROM oe_variations_request WHERE id = $1",
        )
        .bind(request)
        .fetch_optional(change.db())
        .await?;
        let (project, of_standard, of_clause) = found.ok_or(MISSING)?;
        if project != new.project_id {
            return Err(Stop::Forward("a request of another project"));
        }
        if standard.is_empty() {
            standard = of_standard;
        }
        if clause.is_empty() {
            clause = of_clause;
        }
    }
    let agreed = match new.agreed.filter(|agreed| !agreed.is_empty()) {
        Some(agreed) => agreed,
        None => now_iso(&mut change).await?,
    };
    let signed = new.signed.filter(|signed| !signed.is_empty()).unwrap_or_else(|| user.id.clone());
    let order = new_id();
    let metadata = Value::Object(new.metadata);
    sqlx::query(
        "INSERT INTO oe_variations_order (id, project_id, variation_request_id, code, title, final_cost_impact, \
         final_schedule_days, currency, agreed_at, signed_by, status, reference_change_order_id, \
         affected_contract_id, contract_standard, contract_clause_ref, metadata, created_at, updated_at) \
         SELECT $1, $2, $3, $4, $5, $6::text::numeric, $7, $8, $9, $10, 'issued', $11, $12, $13, $14, \
         $15::text::json, t, t FROM clock_timestamp() t",
    )
    .bind(&order)
    .bind(&new.project_id)
    .bind(&new.request)
    .bind(&code)
    .bind(&new.title)
    .bind(new.amount.to_string())
    .bind(new.days)
    .bind(&new.currency)
    .bind(&agreed)
    .bind(&signed)
    .bind(&new.reference)
    .bind(&new.contract)
    .bind(&standard)
    .bind(&clause)
    .bind(json::dumps(&metadata))
    .execute(change.db())
    .await?;
    let mut row: Order = sqlx::query_as(ORDER).bind(&order).fetch_one(change.db()).await.map_err(failed)?;
    // The answer shows what was sent, before the column rounds it.
    row.final_cost_impact = Plain(new.amount).to_string();
    if let Value::Object(metadata) = metadata {
        row.metadata = Stored::sent(metadata)?;
    }
    let data = json!({
        "project_id": new.project_id,
        "vo_id": order,
        "code": code,
        "final_cost_impact": row.final_cost_impact,
    });
    let object = format!("variation_order:{order}");
    let event = Event { name: "variations.vo.issued", source_module: "variations", object, data };
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, History::Silent("Python logs no activity for this"), Events::Send(vec![event])))
}

async fn complete_order(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, status) = locked(&ctx, &user, &mut change, ORDER_STATE, "vo_id").await?;
    if status.as_deref() != Some("in_progress") {
        return Err(MISSING);
    }
    let order: Order = sqlx::query_as(ORDER).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    commitment::enforce(change.db(), &order.project_id.0).await?;
    // The contracts module moves its sum when it hears of this; that stays with Python.
    if order.affected_contract_id.is_some() {
        return Err(Stop::Forward("an order that moves a contract sum"));
    }
    let now = now_iso(&mut change).await?;
    let mut update = Update::new("oe_variations_order");
    update.put("status", "completed", "");
    update.put("implementation_completed_at", now, "");
    moved(change, &id, update, "variations.vo.completed", "completed").await
}
