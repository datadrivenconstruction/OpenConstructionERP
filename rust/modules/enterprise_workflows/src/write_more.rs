//! Deciding and withdrawing a request.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Written,
    body::stripped,
    json::{self, dumps},
    permissions::{Role, meets},
    projects,
    stored::{Stored, alike, failed},
    text,
};
use serde_json::{Value, json};

use crate::generated::{ApprovalRequestResponse, approval_request_response};

const MAX_STEPS: i32 = 32;

pub fn routes(module: Module) -> Module {
    let access = |permission: &'static str| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the workflow",
    };
    module
        .write(
            "cancel_request",
            Method::POST,
            "/api/v1/enterprise-workflows/requests/{request_id}/cancel/",
            access("enterprise_workflows.cancel"),
            State::On,
            cancel,
        )
        .write_body(
            "approve_request",
            Method::POST,
            "/api/v1/enterprise-workflows/requests/{request_id}/approve/",
            access("enterprise_workflows.decide"),
            State::On,
            approve,
        )
        .write_body(
            "reject_request",
            Method::POST,
            "/api/v1/enterprise-workflows/requests/{request_id}/reject/",
            access("enterprise_workflows.decide"),
            State::On,
            reject,
        )
}

pub struct Decision {
    notes: Option<String>,
}

impl Input for Decision {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { notes: fields.get("decision_notes", stripped(0, usize::MAX))?.optional() })
    }
}

async fn approve(ctx: Ctx, user: Principal, new: Decision, change: Change) -> Result<Written, Stop> {
    decide(ctx, user, new.notes, change, true).await
}

async fn reject(ctx: Ctx, user: Principal, new: Decision, change: Change) -> Result<Written, Stop> {
    decide(ctx, user, new.notes, change, false).await
}

/// `_require_step_role`.
fn step_allows(steps: &str, current: i32, user: &Principal) -> Result<(), Stop> {
    let odd = Stop::Forward("steps of another shape");
    let steps: Value = serde_json::from_str(steps).map_err(|_| Stop::Forward("steps of another shape"))?;
    let steps = match steps {
        Value::Array(steps) => steps,
        Value::Null => return Ok(()),
        _ => return Err(odd),
    };
    if steps.is_empty() {
        return Ok(());
    }
    let index = usize::try_from(current - 1).unwrap_or(0).min(steps.len() - 1);
    let step = match &steps[index] {
        Value::Object(step) => step,
        other if !json::truthy(other) => return Ok(()),
        _ => return Err(odd),
    };
    let text_of = |key: &str| match step.get(key) {
        Some(Value::String(value)) => Ok(value.as_str()),
        Some(other) if json::truthy(other) => Err(Stop::Forward("steps of another shape")),
        _ => Ok(""),
    };
    let role = text::py_strip(text_of("role")?);
    let assignee = text_of("assignee_id")?;
    let refuse = |detail: String| -> Result<(), Stop> { Err(Refusal::new(StatusCode::FORBIDDEN, detail).into()) };
    if !assignee.is_empty() && assignee != user.id {
        return refuse("Step is assigned to a different reviewer".to_owned());
    }
    let known = Role::parse(&user.role).is_some() && Role::parse(role).is_some();
    let held = known && meets(&user.role, role);
    if !role.is_empty() && !held {
        return refuse(format!("Step requires role '{role}'"));
    }
    Ok(())
}

/// `metadata` with one more entry in its `audit_log`.
fn trail(stored: &str, user: &str, action: &str, step: i32, at: &str, notes: Option<&str>) -> Result<Value, Stop> {
    let mut metadata = json::record(stored)?;
    let mut log = match metadata.get("audit_log") {
        None | Some(Value::Null) => Vec::new(),
        Some(Value::Array(entries)) => entries.clone(),
        Some(_) => return Err(Stop::Forward("a trail of another shape")),
    };
    log.push(json!({ "actor": user, "action": action, "step": step, "at": at, "notes": notes }));
    metadata.insert("audit_log".to_owned(), Value::Array(log));
    let metadata = Value::Object(metadata);
    if !alike(&metadata) {
        return Err(Stop::Forward("numbers Python writes its own way"));
    }
    Ok(metadata)
}

/// `datetime.now(UTC).isoformat()`, which leaves a zero fraction out.
async fn now(change: &mut Change) -> Result<String, Stop> {
    sqlx::query_scalar(
        "SELECT replace(to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
         '.000000+', '+')",
    )
    .fetch_one(change.db())
    .await
    .map_err(failed)
}

async fn decide(
    ctx: Ctx,
    user: Principal,
    notes: Option<String>,
    mut change: Change,
    approving: bool,
) -> Result<Written, Stop> {
    let id = ctx.id("request_id")?;
    let found: Option<(Option<String>, String, String, String, i32)> = sqlx::query_as(
        "SELECT w.project_id::text, r.status, COALESCE(w.steps::text, 'null'), \
         COALESCE(r.metadata::text, 'null'), r.current_step \
         FROM oe_workflows_request r JOIN oe_workflows_approval w ON w.id = r.workflow_id \
         WHERE r.id = $1 FOR NO KEY UPDATE OF r",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let (project, status, steps, stored, step) =
        found.ok_or_else(|| Stop::from(Refusal::new(StatusCode::NOT_FOUND, "Approval request not found")))?;
    let action = if approving { "approve" } else { "reject" };
    // Python refuses the status before it looks at the project.
    if status != "pending" {
        let detail = format!("Cannot {action} request in status '{status}'");
        return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
    }
    if let Some(project) = &project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    if approving && step > MAX_STEPS {
        let detail = format!("Request exceeds maximum step count ({MAX_STEPS})");
        return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
    }
    step_allows(&steps, step, &user)?;
    let total = match serde_json::from_str::<Value>(&steps) {
        Ok(Value::Array(steps)) if !steps.is_empty() => steps.len(),
        _ => 1,
    };
    let at = now(&mut change).await?;
    let metadata = trail(&stored, &user.id, action, step, &at, notes.as_deref())?;
    if approving && usize::try_from(step).is_ok_and(|step| step < total) {
        sqlx::query(
            "UPDATE oe_workflows_request SET current_step = $2, decision_notes = $3, metadata = $4::text::json, \
             updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(id)
        .bind(step + 1)
        .bind(&notes)
        .bind(dumps(&metadata))
        .execute(change.db())
        .await?;
    } else {
        let decided = now(&mut change).await?;
        sqlx::query(
            "UPDATE oe_workflows_request SET status = $2, decided_by = $3, decided_at = $4, decision_notes = $5, \
             metadata = $6::text::json, updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(id)
        .bind(if approving { "approved" } else { "rejected" })
        .bind(&user.id)
        .bind(decided)
        .bind(&notes)
        .bind(dumps(&metadata))
        .execute(change.db())
        .await?;
    }
    const SQL: &str = concat!("SELECT ", approval_request_response!(), "FROM oe_workflows_request t WHERE t.id = $1");
    let mut row: ApprovalRequestResponse = sqlx::query_as(SQL).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    // Python answers the trail as it built it, not as jsonb orders it.
    row.metadata = Stored::sent(metadata)?;
    let reply = Reply::json(&row)?;
    let history = History::Silent("the trail of the request is its history");
    Ok(change.done(reply, history, Events::Silent("Python publishes none")))
}

async fn cancel(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("request_id")?;
    let found: Option<(Option<String>, String, String, String, i32)> = sqlx::query_as(
        "SELECT w.project_id::text, r.status, r.requested_by::text, COALESCE(r.metadata::text, 'null'), \
         r.current_step FROM oe_workflows_request r JOIN oe_workflows_approval w ON w.id = r.workflow_id \
         WHERE r.id = $1 FOR NO KEY UPDATE OF r",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let (project, status, requester, stored, step) = found.ok_or(Stop::Forward("Python words this refusal"))?;
    if let Some(project) = &project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    if status != "pending" {
        let detail = format!("Cannot cancel request in status '{status}'");
        return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
    }
    if requester != user.id && !user.is_admin() {
        return Err(Stop::Forward("Python reads the role of who asks"));
    }
    let at = now(&mut change).await?;
    let metadata = trail(&stored, &user.id, "cancel", step, &at, None)?;
    sqlx::query(
        "UPDATE oe_workflows_request SET status = 'cancelled', decided_by = $2, decided_at = $3, \
         metadata = $4::text::json, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .bind(&user.id)
    .bind(&at)
    .bind(dumps(&metadata))
    .execute(change.db())
    .await?;
    const SQL: &str = concat!("SELECT ", approval_request_response!(), "FROM oe_workflows_request t WHERE t.id = $1");
    let mut row: ApprovalRequestResponse = sqlx::query_as(SQL).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    // Python answers the trail as it built it, not as jsonb orders it.
    row.metadata = Stored::sent(metadata)?;
    let reply = Reply::json(&row)?;
    let history = History::Silent("the trail of the request is its history");
    Ok(change.done(reply, history, Events::Silent("Python publishes none")))
}
