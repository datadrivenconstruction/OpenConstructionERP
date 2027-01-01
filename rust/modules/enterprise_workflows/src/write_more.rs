//! Withdrawing a request. Approving and rejecting check the role of the step and stay in Python.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, History, Module, Principal, Refusal, Reply, Rule, State, Stop, Written,
    json::{self, dumps},
    projects,
    stored::{alike, failed},
};
use serde_json::{Value, json};

use crate::generated::{ApprovalRequestResponse, approval_request_response};

pub fn routes(module: Module) -> Module {
    module.write(
        "cancel_request",
        Method::POST,
        "/api/v1/enterprise-workflows/requests/{request_id}/cancel/",
        Access::NoProject {
            permission: Some("enterprise_workflows.cancel"),
            reason: "the handler checks the project of the workflow",
        },
        State::On,
        cancel,
    )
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
    // `datetime.now(UTC).isoformat()`, which leaves a zero fraction out.
    let now: String = sqlx::query_scalar(
        "SELECT replace(to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
         '.000000+', '+')",
    )
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let mut metadata = json::record(&stored)?;
    let mut trail = match metadata.get("audit_log") {
        None | Some(Value::Null) => Vec::new(),
        Some(Value::Array(entries)) => entries.clone(),
        Some(_) => return Err(Stop::Forward("a trail of another shape")),
    };
    trail.push(json!({ "actor": user.id, "action": "cancel", "step": step, "at": now, "notes": null }));
    metadata.insert("audit_log".to_owned(), Value::Array(trail));
    let metadata = Value::Object(metadata);
    if !alike(&metadata) {
        return Err(Stop::Forward("numbers Python writes its own way"));
    }
    sqlx::query(
        "UPDATE oe_workflows_request SET status = 'cancelled', decided_by = $2, decided_at = $3, \
         metadata = $4::text::json, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .bind(&user.id)
    .bind(&now)
    .bind(dumps(&metadata))
    .execute(change.db())
    .await?;
    const SQL: &str = concat!("SELECT ", approval_request_response!(), "FROM oe_workflows_request t WHERE t.id = $1");
    let row: ApprovalRequestResponse = sqlx::query_as(SQL).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?.ordered_as(&metadata)?;
    let history = History::Silent("the trail of the request is its history");
    Ok(change.done(reply, history, Events::Silent("Python publishes none")))
}
