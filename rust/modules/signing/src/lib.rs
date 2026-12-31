//! Signing sessions, their signatures and the certificates that are about to expire.

mod write;

use std::collections::{BTreeSet, HashMap};

use http::Method;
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
    let create = Access::ProjectInBody { permission: Some("signing.create"), rule: Rule::Shared };
    let update = Access::NoProject { permission: Some("signing.update"), reason: "the handler checks the project" };
    let delete = Access::NoProject { permission: Some("signing.delete"), reason: "the handler checks the project" };
    let one_session = "/api/v1/signing/sessions/{session_id}/";
    let by_id =
        Access::NoProject { permission: Some(READ), reason: "the handler checks the project the record belongs to" };
    Module::new("signing")
        .get("list_sessions", "/api/v1/signing/sessions/", of_project, State::On, sessions)
        .get("get_session", "/api/v1/signing/sessions/{session_id}/", by_id, State::On, session)
        .get("get_stale", "/api/v1/signing/sessions/{session_id}/stale", by_id, State::On, stale)
        .get("expiring_certs", "/api/v1/signing/expiring-certs", of_project, State::On, expiring)
        .get("get_meta", "/api/v1/signing/meta", Access::Permission(READ), State::On, meta)
        .get("get_certificate", "/api/v1/signing/sessions/{session_id}/certificate", by_id, State::On, certificate)
        .get("get_manifest", "/api/v1/signing/sessions/{session_id}/manifest", by_id, State::On, manifest)
        .write_body("create_session", Method::POST, "/api/v1/signing/sessions/", create, State::On, write::create)
        .write_body("update_session", Method::PATCH, one_session, update, State::On, write::update)
        .write("delete_session", Method::DELETE, one_session, delete, State::On, write::delete)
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

/// `signed_at` as `isoformat()` writes it.
fn iso(moment: &str) -> String {
    moment.replace('Z', "+00:00")
}

#[derive(Serialize)]
struct Signed<'a> {
    signatory_name: &'a str,
    signatory_role: &'a str,
    typed_name: Option<&'a str>,
    method: &'a str,
    status: &'a str,
    signed_at: String,
    content_hash: &'a str,
    valid: bool,
    consent_given: bool,
    signer_ip: Option<&'a str>,
    signer_user_agent: Option<&'a str>,
}

#[derive(Serialize)]
struct Certificate<'a> {
    session_id: &'a str,
    document_ref: &'a str,
    document_content_hash: &'a str,
    hash_algorithm: &'static str,
    hash_covers: &'static str,
    status: &'a str,
    locked: bool,
    capability: &'static str,
    signatures: Vec<Signed<'a>>,
}

const COVERS: &str = "The canonical serialisation of the document record as it stood when the last signature was \
    recorded. Any later change gives a different hash.";

async fn certificate(ctx: Ctx, user: Principal) -> Outcome {
    let (row, signatures) = one(&ctx, &user).await?;
    let current = row.document_content_hash.as_str();
    Reply::json(&Certificate {
        session_id: &row.id.0,
        document_ref: &row.document_ref,
        document_content_hash: current,
        hash_algorithm: "SHA-256",
        hash_covers: COVERS,
        status: &row.status,
        locked: row.status == "fully_signed",
        capability: "simple_electronic",
        signatures: signatures
            .iter()
            .map(|s| Signed {
                signatory_name: &s.signatory_name,
                signatory_role: &s.signatory_role,
                typed_name: s.typed_name.as_deref(),
                method: &s.method,
                status: &s.status,
                signed_at: iso(&s.signed_at),
                content_hash: &s.content_hash,
                valid: s.status == "signed" && s.content_hash == current,
                consent_given: s.consent_given,
                signer_ip: s.signer_ip.as_deref(),
                signer_user_agent: s.signer_user_agent.as_deref(),
            })
            .collect(),
    })
}

async fn manifest(ctx: Ctx, user: Principal) -> Outcome {
    let (row, signatures) = one(&ctx, &user).await?;
    let current = row.document_content_hash.as_str();
    let mut issued = serde_json::Map::new();
    if !row.document_ref.is_empty() && !current.is_empty() {
        issued.insert(row.document_ref.clone(), current.into());
    }
    let listed: Vec<Value> = signatures
        .iter()
        .map(|s| {
            json!({
                "signatory_name": s.signatory_name,
                "signatory_role": s.signatory_role,
                "status": s.status,
                "content_hash": s.content_hash,
                "matches_current": s.status == "signed" && s.content_hash == current,
                "signed_at": iso(&s.signed_at),
            })
        })
        .collect();
    Reply::json(&json!({
        "session_id": row.id.0,
        "document_ref": row.document_ref,
        "document_content_hash": current,
        "provider_capability": row.provider_capability,
        "delivered_capability": row.delivered_capability,
        "status": row.status,
        "manifest": issued,
        "provider_artifact": {
            "available": signatures.iter().any(|s| s.status == "signed"),
            "provider_name": "null",
            "manifest": issued,
            "certificate": null,
        },
        "signatures": listed,
    }))
}

const CAPABILITIES: &[(&str, [&str; 4])] = &[
    (
        "qualified_electronic",
        [
            "Qualified electronic signature",
            "Qualifizierte elektronische Signatur",
            "Firma electrónica cualificada",
            "Квалифицированная электронная подпись",
        ],
    ),
    (
        "advanced_electronic",
        [
            "Advanced electronic signature",
            "Fortgeschrittene elektronische Signatur",
            "Firma electrónica avanzada",
            "Усиленная электронная подпись",
        ],
    ),
    (
        "simple_electronic",
        [
            "Simple electronic signature",
            "Einfache elektronische Signatur",
            "Firma electrónica simple",
            "Простая электронная подпись",
        ],
    ),
    (
        "digital_certificate",
        [
            "Digital-certificate signature",
            "Signatur mit digitalem Zertifikat",
            "Firma con certificado digital",
            "Подпись цифровым сертификатом",
        ],
    ),
];
const STATUSES: &[(&str, [&str; 4])] = &[
    ("draft", ["Draft", "Entwurf", "Borrador", "Черновик"]),
    (
        "awaiting_signatures",
        ["Awaiting signatures", "Warten auf Unterschriften", "Esperando firmas", "Ожидает подписей"],
    ),
    ("partially_signed", ["Partially signed", "Teilweise unterzeichnet", "Parcialmente firmado", "Частично подписан"]),
    ("fully_signed", ["Fully signed", "Vollständig unterzeichnet", "Totalmente firmado", "Полностью подписан"]),
    ("declined", ["Declined", "Abgelehnt", "Rechazado", "Отклонён"]),
    ("expired", ["Expired", "Abgelaufen", "Vencido", "Истёк"]),
];

/// The language of a route that takes `LangDep`, among those the label tables speak.
fn column(ctx: &Ctx) -> usize {
    let asked = ctx.query("locale").map(|value| value.trim().to_lowercase()).filter(|value| !value.is_empty());
    let code = asked.unwrap_or_else(|| {
        let first = ctx.accept_language.as_deref().unwrap_or("").split(',').next().unwrap_or("");
        let code = first.split(';').next().unwrap_or("").trim().split('-').next().unwrap_or("").to_lowercase();
        if code.chars().all(char::is_alphabetic) { code } else { String::new() }
    });
    let short: String = code.chars().take(2).collect();
    match short.split(['-', '_']).next() {
        Some("de") => 1,
        Some("es") => 2,
        Some("ru") => 3,
        _ => 0,
    }
}

#[derive(Serialize)]
struct Label {
    code: &'static str,
    label: &'static str,
}

fn labels(table: &'static [(&'static str, [&'static str; 4])], column: usize) -> Vec<Label> {
    table.iter().map(|(code, spoken)| Label { code, label: spoken[column] }).collect()
}

/// What the provider shipped with the platform says about itself.
#[derive(Serialize)]
struct Provider {
    name: &'static str,
    capability: &'static str,
    cryptographic_verification: bool,
    records_attestations: bool,
    accepts_keys_or_passwords: bool,
    description: &'static str,
}

async fn meta(ctx: Ctx, _: Principal) -> Outcome {
    #[derive(Serialize)]
    struct Meta {
        capabilities: Vec<Label>,
        statuses: Vec<Label>,
        default_provider: Provider,
    }
    let column = column(&ctx);
    Reply::json(&Meta {
        capabilities: labels(CAPABILITIES, column),
        statuses: labels(STATUSES, column),
        default_provider: Provider {
            name: "null",
            capability: "simple_electronic",
            cryptographic_verification: false,
            records_attestations: true,
            accepts_keys_or_passwords: false,
            description: "Attestation-only provider. Records who signed what and when; performs no \
                cryptography and stores no credentials.",
        },
    })
}
