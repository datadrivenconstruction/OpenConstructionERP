//! Completing an inspection, and deleting one that is not completed. No history is kept of either.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::one_of,
    projects,
    stored::{Record, failed},
};
use serde_json::{Value, json};

use crate::{Inspection, ONE, named};

/// The body of a completion. A request without one is left to Python.
pub struct Completion {
    result: String,
}

impl Input for Completion {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { result: fields.get("result", one_of(&["pass", "fail", "partial"]))?.or("pass".to_owned())? })
    }
}

/// A checklist answer that counts as a failed check, whatever its case.
pub fn contradicts(response: &Value) -> bool {
    match response {
        Value::String(text) => matches!(text.to_lowercase().as_str(), "fail" | "no" | "false"),
        Value::Bool(answer) => !answer,
        _ => false,
    }
}

/// The failed checks as the punch list hears of them.
pub fn failed_items(row: &Inspection) -> Value {
    let failed = |item: &&Record| matches!(item.get("response").and_then(Value::as_str), Some("fail" | "no" | "false"));
    row.checklist_data.0.iter().filter(failed).map(|item| json!(item)).collect()
}

pub async fn complete(ctx: Ctx, user: Principal, new: Completion, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("inspection_id")?;
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_inspections_inspection WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, status) = found.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Inspection not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if !matches!(status.as_str(), "scheduled" | "in_progress") {
        return Err(Stop::Forward("Python words this refusal"));
    }
    let stored: Inspection = sqlx::query_as(ONE).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let failing = |item: &Record| item.get("response").is_some_and(contradicts);
    // A pass over a failed check breaks a rule, and Python words the finding.
    if new.result == "pass" && stored.checklist_data.0.iter().any(failing) {
        return Err(Stop::Forward("a passing result over a failed checklist item"));
    }
    sqlx::query(
        "UPDATE oe_inspections_inspection SET status = 'completed', result = $2, \
         inspector_id = COALESCE(NULLIF(inspector_id, ''), $3), updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .bind(&new.result)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    // Python counts the version up after the change, as a write of its own.
    sqlx::query(
        "UPDATE oe_inspections_inspection SET version = COALESCE(NULLIF(version, 0), 1) + 1, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .execute(change.db())
    .await?;
    let row: Inspection = sqlx::query_as(ONE).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let mut data = json!({
        "project_id": project, "inspection_id": id,
        "inspection_number": row.inspection_number, "result": new.result,
    });
    let name = if new.result == "pass" {
        "inspection.completed.passed"
    } else {
        data["failed_items"] = failed_items(&row);
        "inspection.completed.failed"
    };
    let row = named(&ctx, vec![row]).await?;
    let reply = Reply::json(&row[0])?;
    let event = Event { name, source_module: "inspections", object: format!("inspection:{id}"), data };
    Ok(change.done(reply, History::Silent("inspections keep no history of a completion"), Events::Send(vec![event])))
}

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("inspection_id")?;
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_inspections_inspection WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, status) = found.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Inspection not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status == "completed" {
        let detail = "Cannot delete a completed inspection: it is the quality record and is kept.";
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    sqlx::query("DELETE FROM oe_inspections_inspection WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(
        Reply::nothing(),
        History::Silent("inspections keep no history of a deletion"),
        Events::Silent("nor is one published"),
    ))
}
