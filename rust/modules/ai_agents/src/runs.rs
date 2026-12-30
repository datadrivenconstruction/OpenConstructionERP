//! Runs of the caller and of a project, and the drafts of a project.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask, moment,
    stored::{Fraction, Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;

/// `AgentRunListItem`.
#[derive(Serialize, sqlx::FromRow)]
struct Listed {
    id: Id,
    agent_name: String,
    project_id: Option<Id>,
    user_id: Id,
    status: String,
    trigger_source: String,
    failure_reason: Option<String>,
    iterations: i32,
    total_tokens: i32,
    created_at: String,
    updated_at: String,
}

const LISTED: &str = concat!(
    "SELECT r.id, r.agent_name, r.project_id, r.user_id, r.status, r.trigger_source, r.failure_reason, \
     r.iterations, r.total_tokens, ",
    moment!("r.created_at"),
    " AS created_at, ",
    moment!("r.updated_at"),
    " AS updated_at FROM oe_ai_agents_run r WHERE r.user_id = $1"
);

fn limit(ctx: &Ctx) -> Result<i64, Stop> {
    Ok(ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50))
}

pub(crate) async fn own(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?;
    let sql = format!("{LISTED} AND ($2::text IS NULL OR r.project_id = $2) ORDER BY r.created_at DESC, r.id LIMIT $3");
    let runs: Vec<Listed> = sqlx::query_as(sqlx::AssertSqlSafe(sql))
        .bind(&user.id)
        .bind(project)
        .bind(limit(&ctx)?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&runs)
}

pub(crate) async fn automated(ctx: Ctx, user: Principal) -> Outcome {
    let sql = format!("{LISTED} AND r.trigger_source <> 'manual' ORDER BY r.created_at DESC, r.id LIMIT $2");
    let runs: Vec<Listed> = sqlx::query_as(sqlx::AssertSqlSafe(sql))
        .bind(&user.id)
        .bind(limit(&ctx)?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&runs)
}

#[derive(sqlx::FromRow)]
struct RunRow {
    id: Id,
    agent_name: String,
    project_id: Option<Id>,
    user_id: Id,
    status: String,
    trigger_source: String,
    failure_reason: Option<String>,
    user_input: String,
    final_output: Option<String>,
    trust: Option<Stored<Option<Record>>>,
    iterations: i32,
    total_tokens: i32,
    started_at: Option<String>,
    finished_at: Option<String>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, sqlx::FromRow)]
struct Step {
    id: Id,
    step_idx: i32,
    role: String,
    content: Stored<Value>,
    token_count: i32,
    created_at: String,
}

/// `AgentRunResponse`.
#[derive(Serialize)]
struct Run {
    id: Id,
    agent_name: String,
    project_id: Option<Id>,
    user_id: Id,
    status: String,
    trigger_source: String,
    failure_reason: Option<String>,
    user_input: String,
    final_output: Option<String>,
    trust: Option<Stored<Option<Record>>>,
    iterations: i32,
    total_tokens: i32,
    started_at: Option<String>,
    finished_at: Option<String>,
    created_at: String,
    updated_at: String,
    steps: Vec<Step>,
}

pub(crate) async fn one(ctx: Ctx, user: Principal) -> Outcome {
    let sql = concat!(
        "SELECT r.id, r.agent_name, r.project_id, r.user_id, r.status, r.trigger_source, r.failure_reason, \
         r.user_input, r.final_output, r.trust::text AS trust, r.iterations, r.total_tokens, r.started_at, \
         r.finished_at, ",
        moment!("r.created_at"),
        " AS created_at, ",
        moment!("r.updated_at"),
        " AS updated_at FROM oe_ai_agents_run r WHERE r.id = $1 AND r.user_id = $2"
    );
    let row: Option<RunRow> =
        sqlx::query_as(sql).bind(ctx.id("run_id")?).bind(&user.id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python translates this refusal"))?;
    let sql = concat!(
        "SELECT s.id, s.step_idx, s.role, s.content::text AS content, s.token_count, ",
        moment!("s.created_at"),
        " AS created_at FROM oe_ai_agents_step s WHERE s.run_id = $1 ORDER BY s.step_idx, s.id"
    );
    let steps: Vec<Step> = sqlx::query_as(sql).bind(&row.id.0).fetch_all(&ctx.pool).await.map_err(failed)?;
    let trigger_source = if row.trigger_source.is_empty() { "manual".to_owned() } else { row.trigger_source };
    Reply::json(&Run {
        id: row.id,
        agent_name: row.agent_name,
        project_id: row.project_id,
        user_id: row.user_id,
        status: row.status,
        trigger_source,
        failure_reason: row.failure_reason,
        user_input: row.user_input,
        final_output: row.final_output,
        trust: row.trust,
        iterations: row.iterations,
        total_tokens: row.total_tokens,
        started_at: row.started_at,
        finished_at: row.finished_at,
        created_at: row.created_at,
        updated_at: row.updated_at,
        steps,
    })
}

#[derive(Serialize)]
struct Paged<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

/// `DraftOut`.
#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Draft {
    id: Id,
    project_id: Id,
    run_id: Option<Id>,
    agent_name: String,
    draft_kind: String,
    title: String,
    payload: Stored<Record>,
    confidence: Fraction,
    sources: Stored<Vec<Record>>,
    status: String,
    created_by: Id,
    reviewed_by: Option<Id>,
    reviewed_at: Option<String>,
    review_note: Option<String>,
    applied_record_id: Option<String>,
    created_at: String,
}

pub(crate) async fn drafts(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let status = ctx.query("status").filter(|status| !status.is_empty());
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(100);
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_ai_agents_draft WHERE project_id = $1 AND ($2::text IS NULL OR status = $2)",
    )
    .bind(project)
    .bind(status)
    .fetch_one(&ctx.pool)
    .await?;
    let sql = concat!(
        "SELECT d.id, d.project_id, d.run_id, d.agent_name, d.draft_kind, d.title, d.payload::text AS payload, \
         d.confidence::float8 AS confidence, d.sources::text AS sources, d.status, d.created_by, d.reviewed_by, \
         d.reviewed_at, d.review_note, d.applied_record_id, ",
        moment!("d.created_at"),
        " AS created_at FROM oe_ai_agents_draft d WHERE d.project_id = $1 AND ($2::text IS NULL OR d.status = $2) \
         ORDER BY d.created_at DESC, d.id LIMIT $3 OFFSET $4"
    );
    let items: Vec<Draft> = sqlx::query_as(sql)
        .bind(project)
        .bind(status)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Paged { items, total, offset, limit })
}

/// `RunOut`.
#[derive(Serialize, sqlx::FromRow)]
struct Past {
    id: Id,
    agent_name: String,
    status: String,
    failure_reason: Option<String>,
    trigger_source: String,
    user_id: Id,
    total_tokens: i32,
    iterations: i32,
    final_output: Option<String>,
    started_at: Option<String>,
    finished_at: Option<String>,
}

/// The names in `catalogue.CATALOGUE`.
const OF_THE_CATALOGUE: &str = " WHERE project_id = $1 \
    AND agent_name IN ('rfi_drafter', 'daily_reporter', 'clause_reviewer', 'submittal_checker')";

pub(crate) async fn history(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(50);
    let count = format!("SELECT count(*) FROM oe_ai_agents_run{OF_THE_CATALOGUE}");
    let total: i64 = sqlx::query_scalar(sqlx::AssertSqlSafe(count)).bind(project).fetch_one(&ctx.pool).await?;
    let page = format!(
        "SELECT id, agent_name, status, failure_reason, trigger_source, user_id, total_tokens, iterations, \
         final_output, started_at, finished_at FROM oe_ai_agents_run{OF_THE_CATALOGUE} \
         ORDER BY created_at DESC, id LIMIT $2 OFFSET $3"
    );
    let items: Vec<Past> = sqlx::query_as(sqlx::AssertSqlSafe(page))
        .bind(project)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Paged { items, total, offset, limit })
}
