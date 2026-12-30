//! The logged phone calls of a project.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;

mod write;

#[must_use]
pub fn module() -> Module {
    let listed = Access::Project { permission: None, rule: Rule::Shared };
    let by_record = Access::NoProject { permission: None, reason: "the handler checks the project of the record" };
    let module = Module::new("phonelog")
        .get("list_phone_logs", "/api/v1/phonelog/", listed, State::On, list_phone_logs)
        .get("get_phone_log", "/api/v1/phonelog/{phone_log_id}", by_record, State::On, get_phone_log);
    write::routes(module)
}

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    project_id: Id,
    direction: String,
    channel: String,
    parties: Stored<Vec<String>>,
    occurred_at: Option<String>,
    duration_seconds: Option<i32>,
    transcript: String,
    summary: String,
    instructions: Stored<Vec<String>>,
    word_count: i32,
    audio_storage_key: String,
    status: String,
    created_by: Option<Id>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct PhoneLog {
    id: Id,
    project_id: Id,
    direction: String,
    channel: String,
    parties: Vec<String>,
    occurred_at: Option<String>,
    duration_seconds: Option<i32>,
    transcript: String,
    summary: String,
    instructions: Vec<String>,
    word_count: i32,
    audio_storage_key: String,
    status: String,
    created_by: Option<Id>,
    metadata: Record,
    created_at: String,
    updated_at: String,
}

impl From<Row> for PhoneLog {
    fn from(row: Row) -> Self {
        Self {
            id: row.id,
            project_id: row.project_id,
            direction: row.direction,
            channel: row.channel,
            parties: row.parties.0,
            occurred_at: row.occurred_at,
            duration_seconds: row.duration_seconds,
            transcript: row.transcript,
            summary: row.summary,
            instructions: row.instructions.0,
            word_count: row.word_count,
            audio_storage_key: row.audio_storage_key,
            status: row.status,
            created_by: row.created_by,
            metadata: row.metadata.0,
            created_at: row.created_at,
            updated_at: row.updated_at,
        }
    }
}

macro_rules! calls {
    ($rest:literal) => {
        concat!(
            "SELECT p.id, p.project_id, p.direction, p.channel, p.parties::text AS parties, p.occurred_at, ",
            "p.duration_seconds, p.transcript, p.summary, p.instructions::text AS instructions, p.word_count, ",
            "p.audio_storage_key, p.status, p.created_by, p.metadata::text AS metadata, ",
            oe_core::moment!("p.created_at"),
            " AS created_at, ",
            oe_core::moment!("p.updated_at"),
            " AS updated_at FROM oe_phonelog_phone_log p ",
            $rest
        )
    };
}

async fn list_phone_logs(ctx: Ctx, _: Principal) -> Outcome {
    let direction = ctx.query("direction").filter(|value| !value.is_empty());
    let channel = ctx.query("channel").filter(|value| !value.is_empty());
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 100)?.unwrap_or(50);
    let rows: Vec<Row> = sqlx::query_as(calls!(
        "WHERE p.project_id::text = $1 AND ($2::text IS NULL OR p.direction = $2) \
         AND ($3::text IS NULL OR p.channel = $3) ORDER BY p.created_at DESC OFFSET $4 LIMIT $5"
    ))
    .bind(ctx.project()?)
    .bind(direction)
    .bind(channel)
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows.into_iter().map(PhoneLog::from).collect::<Vec<_>>())
}

async fn get_phone_log(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Row> = sqlx::query_as(calls!("WHERE p.id::text = $1"))
        .bind(ctx.id("phone_log_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let call = PhoneLog::from(row.ok_or(Stop::Forward("no such call, which Python says"))?);
    projects::check(&ctx.pool, &call.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&call)
}
