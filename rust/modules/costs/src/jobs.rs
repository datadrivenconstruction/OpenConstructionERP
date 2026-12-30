//! Where a price list import of the caller stands. Reading the file and the import stay with Python.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, stored};
use serde_json::{Map, Value, json};
use sqlx::FromRow;

const ODD: Stop = Stop::Forward("a stored value of another shape");

#[derive(FromRow)]
struct Job {
    id: String,
    kind: String,
    status: String,
    progress_percent: Option<i32>,
    payload: Option<String>,
    result: Option<String>,
}

/// A stored object, or an empty one for an empty column.
fn object(text: Option<&str>) -> Result<Map<String, Value>, Stop> {
    match text.map(|text| stored::read::<Value>(text).ok_or(ODD)).transpose()? {
        None | Some(Value::Null) => Ok(Map::new()),
        Some(Value::Object(fields)) => Ok(fields),
        Some(_) => Err(ODD),
    }
}

/// `int(value or 0)` for the values the import writes.
fn count(value: Option<&Value>) -> Result<i64, Stop> {
    match value {
        None | Some(Value::Null) => Ok(0),
        Some(value) => value.as_i64().ok_or(ODD),
    }
}

pub(crate) async fn pricelist(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("job_id")?;
    let row: Option<Job> = sqlx::query_as(concat!(
        "SELECT id::text AS id, kind, status, progress_percent, payload_jsonb::text AS payload, ",
        "result_jsonb::text AS result FROM oe_job_run WHERE id::text = $1 ",
        "AND kind IN ('costs.pricelist_preview', 'costs.pricelist_import')"
    ))
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await?;
    let gone = Stop::Forward("no such job of this user, which Python says");
    let row = row.ok_or(gone)?;
    let payload = object(row.payload.as_deref())?;
    if payload.get("owner_user_id").and_then(Value::as_str) != Some(user.id.as_str()) {
        return Err(Stop::Forward("no such job of this user, which Python says"));
    }
    let mut state = object(row.result.as_deref())?;
    let refused = state.remove("refused").filter(|value| match value {
        Value::Object(fields) => !fields.is_empty(),
        Value::Null => false,
        _ => true,
    });
    let status = if row.status == "success" && refused.is_some() { "failed" } else { row.status.as_str() };
    let preview = row.kind == "costs.pricelist_preview";
    let mut view = json!({
        "job_id": row.id,
        "kind": if preview { "preview" } else { "import" },
        "upload_id": payload.get("upload_id"),
        "status": status,
        "progress_percent": if status == "success" { 100 } else { row.progress_percent.unwrap_or(0) },
        "stage": state.get("progress_message"),
        "rows_read": count(state.get("rows_read"))?,
        "imported": count(state.get("imported"))?,
    });
    if status == "success" {
        view["result"] = state.remove(if preview { "preview" } else { "result" }).unwrap_or(Value::Null);
    } else if status == "failed" || status == "cancelled" {
        view["error"] = refused.unwrap_or_else(|| json!({"code": "import_failed", "message": "", "params": {}}));
    }
    Reply::json(&view)
}
