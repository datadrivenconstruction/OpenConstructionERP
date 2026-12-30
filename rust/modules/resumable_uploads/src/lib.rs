//! Uploads in parts: how far a session has come. While parts still arrive, Python also looks at
//! the files on its disk, so only a session that has ended is answered here.

use std::collections::BTreeSet;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, moment, projects,
    stored::{Id, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let by_id = Access::NoProject {
        permission: Some("resumable_uploads.read"),
        reason: "the handler checks the project of the session",
    };
    Module::new("resumable_uploads").get(
        "get_session_status",
        "/api/v1/resumable-uploads/sessions/{session_id}/",
        by_id,
        State::On,
        session,
    )
}

#[derive(FromRow)]
struct Row {
    id: Id,
    project_id: Id,
    filename: String,
    category: String,
    total_size: i32,
    chunk_size: i32,
    total_chunks: i32,
    received: Stored<Vec<Value>>,
    sha256: Option<String>,
    status: String,
    document_id: Option<Id>,
    created_at: String,
    expires_at: String,
}

const SESSION: &str = concat!(
    "SELECT u.id, u.project_id, u.filename, u.category, u.total_size, u.chunk_size, u.total_chunks, \
     u.received_chunks::text AS received, u.sha256, u.status, u.document_id, ",
    moment!("u.created_at"),
    " AS created_at, ",
    moment!("u.expires_at"),
    " AS expires_at FROM oe_resumable_uploads_session u WHERE u.id = $1"
);

#[derive(Serialize)]
struct Session {
    id: Id,
    project_id: Id,
    filename: String,
    category: String,
    total_size: i32,
    chunk_size: i32,
    total_chunks: i32,
    received_chunks: Vec<i64>,
    missing_chunks: Vec<i64>,
    sha256: Option<String>,
    status: String,
    document_id: Option<Id>,
    created_at: String,
    expires_at: String,
}

async fn session(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Row> =
        sqlx::query_as(SESSION).bind(ctx.id("session_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python words this refusal"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    if matches!(row.status.as_str(), "in_progress" | "assembling") {
        return Err(Stop::Forward("the parts are on the disk of Python"));
    }
    let received: Option<Vec<i64>> = row.received.0.iter().map(Value::as_i64).collect();
    let mut received_chunks = received.ok_or(Stop::Forward("a part without a whole number"))?;
    received_chunks.sort_unstable();
    let held: BTreeSet<i64> = received_chunks.iter().copied().collect();
    let missing_chunks = (0..i64::from(row.total_chunks)).filter(|part| !held.contains(part)).collect();
    Reply::json(&Session {
        id: row.id,
        project_id: row.project_id,
        filename: row.filename,
        category: row.category,
        total_size: row.total_size,
        chunk_size: row.chunk_size,
        total_chunks: row.total_chunks,
        received_chunks,
        missing_chunks,
        sha256: row.sha256,
        status: row.status,
        document_id: row.document_id,
        created_at: row.created_at,
        expires_at: row.expires_at,
    })
}
