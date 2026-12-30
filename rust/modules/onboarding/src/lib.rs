//! The state of the jobs a user started while setting up.

use http::StatusCode;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Refusal, Reply, State, Stop,
    stored::{Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;

#[must_use]
pub fn module() -> Module {
    let own = Access::NoProject { permission: None, reason: "a job belongs to the user who started it" };
    let module = Module::new("onboarding")
        .get("list_jobs", "/api/v1/onboarding/jobs/", Access::SignedIn, State::On, list_jobs)
        .get("get_job", "/api/v1/onboarding/jobs/{job_id}", own, State::On, get_job);
    write::routes(module)
}

#[derive(sqlx::FromRow)]
struct Row {
    id: String,
    kind: String,
    status: String,
    progress_percent: Option<i32>,
    payload: Option<Stored<Record>>,
    result: Option<Stored<Record>>,
    error: Option<Stored<Record>>,
    created_at: Option<String>,
    completed_at: Option<String>,
}

#[derive(Serialize)]
struct Job {
    id: String,
    kind: String,
    arg: Option<String>,
    state: String,
    outcome: Option<&'static str>,
    pct: i32,
    message: Option<String>,
    error: Option<String>,
    imported: Option<i64>,
    total: Option<i64>,
    failed_items: i64,
    text_language: Option<String>,
    text_language_requested: Option<String>,
    text_language_error: Option<String>,
    created_at: Option<String>,
    completed_at: Option<String>,
}

const UNSURE: Stop = Stop::Forward("a job result Python converts");

fn text(record: &Record, key: &str) -> Result<Option<String>, Stop> {
    match record.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(UNSURE),
    }
}

fn number(record: &Record, key: &str) -> Result<Option<i64>, Stop> {
    match record.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(value) => value.as_i64().map(Some).ok_or(UNSURE),
    }
}

/// Python's truthiness of a value, where it is beyond doubt.
fn truthy(record: &Record, key: &str) -> bool {
    match record.get(key) {
        None | Some(Value::Null | Value::Bool(false)) => false,
        Some(Value::String(text)) => !text.is_empty(),
        Some(Value::Number(number)) => number.as_f64() != Some(0.0),
        Some(Value::Array(items)) => !items.is_empty(),
        Some(Value::Object(fields)) => !fields.is_empty(),
        Some(Value::Bool(true)) => true,
    }
}

fn job(row: Row) -> Result<Job, Stop> {
    let result = row.result.map(|stored| stored.0).unwrap_or_default();
    let payload = row.payload.map(|stored| stored.0).unwrap_or_default();
    let failed_items = number(&result, "failed")?.unwrap_or(0);
    let outcome = match row.status.as_str() {
        "failed" | "cancelled" => Some("failed"),
        "success" if result.get("skipped") == Some(&Value::Bool(true)) => Some("failed"),
        "success" if failed_items > 0 || truthy(&result, "resource_prices_error") => Some("partial"),
        "success" => Some("completed"),
        _ => None,
    };
    let error = match row.error.map(|stored| stored.0).filter(|error| !error.is_empty()) {
        Some(error) => Some(text(&error, "message")?.filter(|m| !m.is_empty()).unwrap_or_else(|| "failed".to_owned())),
        None if outcome == Some("failed") => text(&result, "reason")?.filter(|reason| !reason.is_empty()),
        None => None,
    };
    let arg = match text(&payload, "db_id")?.filter(|id| !id.is_empty()) {
        Some(id) => Some(id),
        None => text(&payload, "demo_id")?,
    };
    Ok(Job {
        id: row.id,
        kind: row.kind,
        arg,
        state: row.status,
        outcome,
        pct: row.progress_percent.unwrap_or(0),
        message: text(&result, "progress_message")?,
        error,
        imported: number(&result, "imported")?,
        total: number(&result, "total_items")?,
        failed_items,
        text_language: text(&result, "text_language")?,
        text_language_requested: text(&result, "text_language_requested")?,
        text_language_error: text(&result, "text_language_error")?,
        created_at: row.created_at,
        completed_at: row.completed_at,
    })
}

/// The jobs of the two onboarding kinds that the caller owns.
macro_rules! owned {
    ($rest:literal) => {
        concat!(
            "SELECT j.id::text AS id, j.kind, j.status, j.progress_percent, j.payload_jsonb::text AS payload, ",
            "j.result_jsonb::text AS result, j.error_jsonb::text AS error, ",
            oe_core::moment!("j.created_at"),
            " AS created_at, ",
            oe_core::moment!("j.completed_at"),
            " AS completed_at FROM oe_job_run j WHERE j.kind IN ('onboarding.install_demo', 'onboarding.load_cwicr') ",
            "AND j.payload_jsonb ->> 'owner_user_id' = $1 ",
            $rest
        )
    };
}

mod write;

#[derive(Serialize)]
struct Jobs {
    jobs: Vec<Job>,
}

async fn list_jobs(ctx: Ctx, user: Principal) -> Outcome {
    let rows: Vec<Row> = sqlx::query_as(owned!("ORDER BY j.created_at DESC LIMIT 50"))
        .bind(&user.id)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Jobs { jobs: rows.into_iter().map(job).collect::<Result<_, _>>()? })
}

async fn get_job(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Row> = sqlx::query_as(owned!("AND j.id::text = $2"))
        .bind(&user.id)
        .bind(ctx.id("job_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let row = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Onboarding job not found"))?;
    Reply::json(&job(row)?)
}
