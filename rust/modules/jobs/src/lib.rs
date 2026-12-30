//! Background jobs, for administrators: the list and one job.

use http::StatusCode;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Refusal, Reply, State, Stop, ask, moment,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;

#[must_use]
pub fn module() -> Module {
    Module::new("jobs")
        .get("list_jobs", "/api/v1/jobs", Access::Admin, State::On, list_jobs)
        .get("list_jobs_slash", "/api/v1/jobs/", Access::Admin, State::On, list_jobs)
        .get("get_job", "/api/v1/jobs/{job_id}", Access::Admin, State::On, get_job)
}

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    kind: String,
    status: String,
    progress_percent: i32,
    result: Stored<Option<Record>>,
    error: Stored<Value>,
    started_at: Option<String>,
    completed_at: Option<String>,
    retry_count: i32,
    idempotency_key: Option<String>,
    created: String,
    updated: String,
    tenant_id: Option<Id>,
}

#[derive(Serialize)]
struct Job {
    id: Id,
    kind: String,
    status: String,
    progress_percent: i32,
    result: Option<Record>,
    error: Option<Record>,
    started_at: Option<String>,
    completed_at: Option<String>,
    retry_count: i32,
    idempotency_key: Option<String>,
    created_at: String,
    updated_at: String,
    tenant_id: Option<Id>,
}

/// The parts of an error that may leave the server. The traceback may not.
const SAFE: [&str; 3] = ["type", "message", "phase"];

fn safe(error: Value) -> Option<Record> {
    let Value::Object(fields) = error else { return None };
    let kept: Record = fields.into_iter().filter(|(name, _)| SAFE.contains(&name.as_str())).collect();
    (!kept.is_empty()).then_some(kept)
}

fn job(row: Row) -> Result<Job, Stop> {
    if !(0..=100).contains(&row.progress_percent) {
        return Err(Stop::Forward("a progress Python refuses"));
    }
    Ok(Job {
        id: row.id,
        kind: row.kind,
        status: row.status,
        progress_percent: row.progress_percent,
        result: row.result.0,
        error: safe(row.error.0),
        started_at: row.started_at,
        completed_at: row.completed_at,
        retry_count: row.retry_count,
        idempotency_key: row.idempotency_key,
        created_at: row.created,
        updated_at: row.updated,
        tenant_id: row.tenant_id,
    })
}

#[derive(Serialize)]
struct Page {
    items: Vec<Job>,
    total: i64,
    limit: i64,
    offset: i64,
    has_more: bool,
}

macro_rules! jobs {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.kind, t.status, t.progress_percent, coalesce(t.result_jsonb::text, 'null') AS result, \
             coalesce(t.error_jsonb::text, 'null') AS error, ",
            moment!("t.started_at"),
            " AS started_at, ",
            moment!("t.completed_at"),
            " AS completed_at, t.retry_count, t.idempotency_key, ",
            moment!("t.created_at"),
            " AS created, ",
            moment!("t.updated_at"),
            " AS updated, t.tenant_id FROM oe_job_run t WHERE ",
            $rest
        )
    };
}

const COUNT: &str = "SELECT count(*) FROM oe_job_run t \
     WHERE ($1::text IS NULL OR t.kind = $1) AND ($2::text IS NULL OR t.status = $2)";
const LIST: &str = jobs!(
    "($1::text IS NULL OR t.kind = $1) AND ($2::text IS NULL OR t.status = $2) \
     ORDER BY t.created_at DESC, t.ctid LIMIT $3 OFFSET $4"
);
const ONE: &str = jobs!("t.id = $1");

async fn list_jobs(ctx: Ctx, _: Principal) -> Outcome {
    let kind = ask::text(&ctx, "kind", 0, usize::MAX)?;
    let status = ask::text(&ctx, "status", 0, usize::MAX)?;
    let limit = ask::whole(&ctx, "limit", 1, 10_000)?.unwrap_or(50).min(200);
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let total: i64 = sqlx::query_scalar(COUNT).bind(kind).bind(status).fetch_one(&ctx.pool).await?;
    let rows: Vec<Row> = sqlx::query_as(LIST)
        .bind(kind)
        .bind(status)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let has_more = i64::try_from(rows.len()).is_ok_and(|count| offset + count < total);
    let items = rows.into_iter().map(job).collect::<Result<_, _>>()?;
    Reply::json(&Page { items, total, limit, offset, has_more })
}

async fn get_job(ctx: Ctx, _: Principal) -> Outcome {
    let id = ctx.id("job_id")?;
    let row: Option<Row> = sqlx::query_as(ONE).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, format!("JobRun {id} not found")))?;
    Reply::json(&job(row)?)
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn no_traceback_leaves() {
        let error = json!({"type": "E", "traceback": "secret", "message": "m"});
        assert_eq!(Value::Object(safe(error).unwrap()), json!({"type": "E", "message": "m"}));
        assert!(safe(json!({"traceback": "secret"})).is_none());
        assert!(safe(json!("text")).is_none());
    }
}
