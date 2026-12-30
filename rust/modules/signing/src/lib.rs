//! Signing sessions, their signatures and the certificates that are about to expire.

use std::collections::{BTreeSet, HashMap};

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

const READ: &str = "signing.read";

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let by_id =
        Access::NoProject { permission: Some(READ), reason: "the handler checks the project the record belongs to" };
    Module::new("signing")
        .get("list_sessions", "/api/v1/signing/sessions/", of_project, State::On, sessions)
        .get("get_session", "/api/v1/signing/sessions/{session_id}/", by_id, State::On, session)
        .get("get_stale", "/api/v1/signing/sessions/{session_id}/stale", by_id, State::On, stale)
        .get("expiring_certs", "/api/v1/signing/expiring-certs", of_project, State::On, expiring)
}

#[derive(Serialize, FromRow)]
struct Session {
    id: Id,
    project_id: Id,
    document_ref: String,
    document_content_hash: String,
    provider_capability: String,
    delivered_capability: Option<String>,
    signatory_map: Stored<Vec<Record>>,
    status: String,
    expires_at: Option<String>,
    metadata: Stored<Record>,
    created_by: Option<String>,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    required_count: usize,
    #[sqlx(skip)]
    signed_count: usize,
    #[sqlx(skip)]
    declined_count: usize,
    #[sqlx(skip)]
    signatures: Vec<Signature>,
}

#[derive(Serialize, FromRow)]
struct Signature {
    id: Id,
    session_id: Id,
    project_id: Id,
    signatory_name: String,
    signatory_role: String,
    signed_at: String,
    cert_subject: Option<String>,
    cert_valid_until: Option<String>,
    content_hash: String,
    status: String,
    notes: String,
    method: String,
    signer_user_id: Option<String>,
    typed_name: Option<String>,
    consent_given: bool,
    signer_ip: Option<String>,
    signer_user_agent: Option<String>,
    created_by: Option<String>,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    stale: bool,
}

macro_rules! session_rows {
    ($rest:literal) => {
        concat!(
            "SELECT s.id, s.project_id, s.document_ref, s.document_content_hash, s.provider_capability, ",
            "s.delivered_capability, s.signatory_map::text AS signatory_map, s.status, ",
            moment!("s.expires_at"),
            " AS expires_at, s.metadata::text AS metadata, s.created_by, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM oe_signing_session s WHERE ",
            $rest
        )
    };
}

macro_rules! signature_rows {
    ($rest:literal) => {
        concat!(
            "SELECT g.id, g.session_id, g.project_id, g.signatory_name, g.signatory_role, ",
            moment!("g.signed_at"),
            " AS signed_at, g.cert_subject, g.cert_valid_until::text AS cert_valid_until, g.content_hash, ",
            "g.status, g.notes, g.method, g.signer_user_id, g.typed_name, g.consent_given, g.signer_ip, ",
            "g.signer_user_agent, g.created_by, ",
            moment!("g.created_at"),
            " AS created_at, ",
            moment!("g.updated_at"),
            " AS updated_at FROM oe_signing_signature g WHERE ",
            $rest
        )
    };
}

const SESSIONS: &str = session_rows!(
    "s.project_id = $1 AND ($2::text IS NULL OR s.status = $2) \
     AND ($3::text IS NULL OR s.provider_capability = $3) ORDER BY s.created_at DESC"
);
const SESSION: &str = session_rows!("s.id = $1");
const OF_PROJECT: &str = signature_rows!("g.project_id = $1 ORDER BY g.signed_at");
const OF_SESSION: &str = signature_rows!("g.session_id = $1 ORDER BY g.signed_at");

/// Whether the value counts as true where Python tests it.
fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(number) => number.as_f64() != Some(0.0),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(fields) => !fields.is_empty(),
    }
}

/// The session with its signatures and the counts the answer promises.
fn filled(mut row: Session, mut signatures: Vec<Signature>) -> Session {
    for signature in &mut signatures {
        signature.stale = signature.status == "signed" && signature.content_hash != row.document_content_hash;
    }
    let required = |slot: &&Record| slot.get("required").is_none_or(truthy);
    row.required_count = row.signatory_map.0.iter().filter(required).count();
    row.signed_count = signatures.iter().filter(|s| s.status == "signed").count();
    row.declined_count = signatures.iter().filter(|s| s.status == "declined").count();
    row.signatures = signatures;
    row
}

/// The session, after the project it belongs to is checked, with its signatures.
async fn one(ctx: &Ctx, user: &Principal) -> Result<(Session, Vec<Signature>), Stop> {
    let id = ctx.id("session_id")?;
    let row: Option<Session> = sqlx::query_as(SESSION).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python words this refusal"))?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    let signatures = sqlx::query_as(OF_SESSION).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    Ok((row, signatures))
}

async fn sessions(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let rows: Vec<Session> = sqlx::query_as(SESSIONS)
        .bind(project)
        .bind(ctx.query("status"))
        .bind(ctx.query("capability"))
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let signatures: Vec<Signature> =
        sqlx::query_as(OF_PROJECT).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut by_session: HashMap<String, Vec<Signature>> = HashMap::new();
    for signature in signatures {
        by_session.entry(signature.session_id.0.clone()).or_default().push(signature);
    }
    let answer: Vec<Session> = rows
        .into_iter()
        .map(|row| {
            let signatures = by_session.remove(&row.id.0).unwrap_or_default();
            filled(row, signatures)
        })
        .collect();
    Reply::json(&answer)
}

async fn session(ctx: Ctx, user: Principal) -> Outcome {
    let (row, signatures) = one(&ctx, &user).await?;
    Reply::json(&filled(row, signatures))
}

async fn stale(ctx: Ctx, user: Principal) -> Outcome {
    let (row, signatures) = one(&ctx, &user).await?;
    let hash = ctx.query("content_hash").filter(|hash| !hash.is_empty()).unwrap_or(&row.document_content_hash);
    let names: BTreeSet<&str> = signatures
        .iter()
        .filter(|s| s.status == "signed" && s.content_hash != hash)
        .map(|s| s.signatory_name.as_str())
        .collect();
    Reply::json(&json!({ "session_id": row.id.0, "content_hash": hash, "stale_signatories": names }))
}

#[derive(Serialize, FromRow)]
struct Expiry {
    session_id: Id,
    signature_id: Id,
    signatory_name: String,
    signatory_role: String,
    cert_subject: Option<String>,
    cert_valid_until: String,
    days_until_expiry: i32,
    expired: bool,
}

const EXPIRING: &str = "SELECT g.session_id, g.id AS signature_id, g.signatory_name, g.signatory_role, \
    g.cert_subject, g.cert_valid_until::text AS cert_valid_until, \
    g.cert_valid_until - d.today AS days_until_expiry, g.cert_valid_until < d.today AS expired \
    FROM oe_signing_signature g CROSS JOIN (SELECT (now() AT TIME ZONE 'utc')::date AS today) d \
    WHERE g.project_id = $1 AND g.status = 'signed' AND g.cert_valid_until - d.today <= $2 \
    ORDER BY days_until_expiry, g.signed_at";

async fn expiring(ctx: Ctx, _: Principal) -> Outcome {
    let within = match ctx.query("within_days") {
        None => 30,
        Some(text) => (text.parse::<i32>().ok())
            .filter(|days| (0..=3650).contains(days) && days.to_string() == text)
            .ok_or(Stop::Forward("Python words this refusal"))?,
    };
    let rows: Vec<Expiry> =
        sqlx::query_as(EXPIRING).bind(ctx.project()?).bind(within).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}
