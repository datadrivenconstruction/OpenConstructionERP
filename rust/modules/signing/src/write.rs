//! Opening, changing and removing a session. Signing, declining and the PDF certificate stay in Python.
//! The provider the platform ships with is the only one there is, and these changes publish nothing.

use std::collections::BTreeSet;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, History, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{self, Fields, Input},
    json::dumps,
    new_id, projects,
    stored::{Record, Stored, failed},
};
use serde_json::{Map, Value, json};

use crate::{OF_SESSION, SESSION, Session, Signature, filled};

const CAPABILITIES: [&str; 4] =
    ["qualified_electronic", "advanced_electronic", "simple_electronic", "digital_certificate"];
const SETTABLE: [&str; 2] = ["draft", "awaiting_signatures"];
const ODD: Stop = Stop::Forward("a session Python refuses or reads its own way");

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    Ok(change.done(reply, History::Silent("Python writes none"), Events::Silent("Python publishes none")))
}

/// A `SignatoryEntry` as `model_dump` writes it.
fn signatory(value: &Value) -> Option<Value> {
    let sent = value.as_object()?;
    let text = |name: &str, most: usize| body::stripped(1, most)(sent.get(name)?);
    let required = match sent.get("required") {
        None => true,
        Some(value) => body::flag(value)?,
    };
    let user = match sent.get("user_id") {
        None | Some(Value::Null) => None,
        Some(value) => Some(body::stripped(0, 36)(value)?),
    };
    Some(json!({"name": text("name", 255)?, "role": text("role", 64)?, "required": required, "user_id": user}))
}

fn unique_roles(map: &[Value]) -> Result<(), Stop> {
    let mut seen = BTreeSet::new();
    let fresh = map.iter().all(|entry| seen.insert(entry.get("role").and_then(Value::as_str)));
    if fresh { Ok(()) } else { Err(ODD) }
}

/// A moment with a zone: Python fails on comparing one without to the clock.
fn zoned(value: &Value) -> Option<body::Moment> {
    body::moment(value).filter(|moment| moment.shown() == moment.stored())
}

pub(crate) struct NewSession {
    columns: Map<String, Value>,
    /// The expiry as it was sent, which the answer to the creation shows.
    expires: Option<String>,
}

impl Input for NewSession {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let project = fields.get("project_id", body::id)?.required()?;
        let document = fields.get("document_ref", body::stripped(1, 512))?.required()?;
        let hash = fields.get("document_content_hash", body::stripped(1, 128))?.required()?;
        let capability =
            fields.get("provider_capability", body::one_of(&CAPABILITIES))?.or("simple_electronic".to_owned())?;
        let map = fields.get("signatory_map", body::list(0, usize::MAX, signatory))?.or(Vec::new())?;
        unique_roles(&map)?;
        let expires = fields.get("expires_at", zoned)?.optional();
        let status = fields.get("status", body::one_of(&SETTABLE))?.optional();
        let metadata = fields.get("metadata", body::record)?.or(Map::new())?;
        let Value::Object(columns) = json!({
            "project_id": project, "document_ref": document, "document_content_hash": hash,
            "provider_capability": capability, "signatory_map": map, "status": status,
            "expires_at": expires.as_ref().map(body::Moment::stored), "metadata": metadata,
        }) else {
            return Err(ODD);
        };
        Ok(Self { columns, expires: expires.map(|moment| moment.shown()) })
    }
}

/// `recompute_session_status` over what the database holds for the session, which moves the time of
/// the change only when something is different, as the ORM decides it.
async fn status(change: &mut Change, id: &str) -> Result<(), Stop> {
    // Signed roles count only for the hash the session now has.
    sqlx::query(
        "UPDATE oe_signing_session t \
            SET delivered_capability = 'simple_electronic', status = n.status, updated_at = clock_timestamp() \
           FROM (SELECT s.id, CASE \
            WHEN s.status = 'declined' OR EXISTS (SELECT 1 FROM oe_signing_signature g \
                  WHERE g.session_id = s.id AND g.status = 'declined') THEN 'declined' \
            WHEN EXISTS (SELECT 1 FROM json_array_elements(s.signatory_map::json) e \
                  WHERE coalesce(e->>'role', '') <> '' AND coalesce(e->>'required', 'true') <> 'false') \
             AND NOT EXISTS (SELECT 1 FROM json_array_elements(s.signatory_map::json) e \
                  WHERE coalesce(e->>'role', '') <> '' AND coalesce(e->>'required', 'true') <> 'false' \
                    AND NOT EXISTS (SELECT 1 FROM oe_signing_signature g WHERE g.session_id = s.id \
                          AND g.status = 'signed' AND g.signatory_role = e->>'role' \
                          AND g.content_hash = s.document_content_hash)) THEN 'fully_signed' \
            WHEN s.expires_at < now() THEN 'expired' \
            WHEN EXISTS (SELECT 1 FROM oe_signing_signature g WHERE g.session_id = s.id AND g.status = 'signed' \
                  AND g.signatory_role <> '' AND g.content_hash = s.document_content_hash) THEN 'partially_signed' \
            WHEN s.status = 'draft' THEN 'draft' ELSE 'awaiting_signatures' END AS status \
              FROM oe_signing_session s WHERE s.id = $1) n \
          WHERE t.id = n.id \
            AND (t.status, t.delivered_capability) IS DISTINCT FROM (n.status, 'simple_electronic')",
    )
    .bind(id)
    .execute(change.db())
    .await?;
    Ok(())
}

/// The session as the router answers it.
async fn shown(change: &mut Change, id: &str) -> Result<Session, Stop> {
    let row: Session = sqlx::query_as(SESSION).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let signatures: Vec<Signature> =
        sqlx::query_as(OF_SESSION).bind(id).fetch_all(change.db()).await.map_err(failed)?;
    Ok(filled(row, signatures))
}

pub(crate) async fn create(_: Ctx, user: Principal, new: NewSession, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    let mut columns = new.columns;
    columns.insert("id".to_owned(), json!(id));
    columns.insert("created_by".to_owned(), json!(user.id));
    // Nobody has signed yet, so only the expiry and the draft asked for decide the state.
    sqlx::query(
        "INSERT INTO oe_signing_session (id, project_id, document_ref, document_content_hash, provider_capability, \
                delivered_capability, signatory_map, status, expires_at, metadata, created_by, created_at, updated_at) \
         SELECT id, project_id, document_ref, document_content_hash, provider_capability, 'simple_electronic', \
                signatory_map, CASE WHEN expires_at < now() THEN 'expired' WHEN status = 'draft' THEN 'draft' \
                ELSE 'awaiting_signatures' END, expires_at, metadata, created_by, now(), now() \
           FROM json_populate_record(NULL::oe_signing_session, $1::text::json)",
    )
    .bind(dumps(&Value::Object(columns.clone())))
    .execute(change.db())
    .await?;
    let now: String = sqlx::query_scalar(
        "SELECT replace(to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US'), '.000000', '') || '+00:00'",
    )
    .fetch_one(change.db())
    .await?;
    let Some(Value::Object(mut metadata)) = columns.remove("metadata") else { return Err(ODD) };
    let initiation = json!({
        "accepted": true, "provider_name": "null", "external_reference": null,
        "details": {"mode": "manual_attestation", "initiated_at": now},
    });
    metadata.insert("provider_initiation".to_owned(), initiation);
    sqlx::query(
        "UPDATE oe_signing_session SET metadata = $2::text::json, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&id)
    .bind(dumps(&Value::Object(metadata.clone())))
    .execute(change.db())
    .await?;
    let mut row = shown(&mut change, &id).await?;
    // Python answers with what it was sent, before the database orders the keys its own way.
    row.metadata = Stored(metadata);
    if let Some(Value::Array(map)) = columns.remove("signatory_map") {
        row.signatory_map = Stored(map.into_iter().filter_map(|entry| entry.as_object().cloned()).collect());
    }
    if new.expires.is_some() {
        row.expires_at = new.expires;
    }
    done(change, Reply::json(&row)?.created())
}

pub(crate) struct Changes {
    columns: Map<String, Value>,
    metadata: Option<Record>,
}

impl Input for Changes {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut columns = Map::new();
        // A `null` for one of these is a fault in Python, so only a value is taken.
        for (name, most) in [("document_ref", 512), ("document_content_hash", 128)] {
            if let Some(sent) = fields.get(name, body::stripped(1, most))?.sent() {
                columns.insert(name.to_owned(), json!(sent.ok_or(ODD)?));
            }
        }
        if let Some(sent) = fields.get("provider_capability", body::one_of(&CAPABILITIES))?.sent() {
            columns.insert("provider_capability".to_owned(), json!(sent.ok_or(ODD)?));
        }
        if let Some(sent) = fields.get("status", body::one_of(&SETTABLE))?.sent() {
            columns.insert("status".to_owned(), json!(sent.ok_or(ODD)?));
        }
        if let Some(sent) = fields.get("signatory_map", body::list(0, usize::MAX, signatory))?.sent() {
            let map = sent.ok_or(ODD)?;
            unique_roles(&map)?;
            columns.insert("signatory_map".to_owned(), Value::Array(map));
        }
        if let Some(sent) = fields.get("expires_at", zoned)?.sent() {
            columns.insert("expires_at".to_owned(), json!(sent.map(|moment| moment.stored())));
        }
        let metadata = fields.get("metadata", body::record)?.optional();
        Ok(Self { columns, metadata })
    }
}

/// The session of the path, locked, after the project it belongs to is checked.
async fn held(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<String, Stop> {
    let id = ctx.id("session_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id::text FROM oe_signing_session WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let project =
        project.ok_or_else(|| Stop::from(Refusal::new(StatusCode::NOT_FOUND, "Signing session not found.")))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(id.to_owned())
}

pub(crate) async fn update(ctx: Ctx, user: Principal, new: Changes, mut change: Change) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change).await?;
    let mut columns = new.columns;
    if let Some(incoming) = new.metadata {
        let held: String =
            sqlx::query_scalar("SELECT coalesce(metadata, '{}')::text FROM oe_signing_session WHERE id = $1")
                .bind(&id)
                .fetch_one(change.db())
                .await?;
        let mut merged: Record = serde_json::from_str(&held).map_err(|_| ODD)?;
        merged.extend(incoming);
        columns.insert("metadata".to_owned(), Value::Object(merged));
    }
    sqlx::query(
        "UPDATE oe_signing_session s SET (document_ref, document_content_hash, provider_capability, status, \
                signatory_map, expires_at, metadata, updated_at) = (n.document_ref, n.document_content_hash, \
                n.provider_capability, n.status, n.signatory_map, n.expires_at, n.metadata, clock_timestamp()) \
           FROM (SELECT (json_populate_record(o, $2::text::json)).* FROM oe_signing_session o WHERE o.id = $1) n \
          WHERE s.id = $1 AND to_jsonb(s) <> to_jsonb(n)",
    )
    .bind(&id)
    .bind(dumps(&Value::Object(columns)))
    .execute(change.db())
    .await?;
    status(&mut change, &id).await?;
    let row = shown(&mut change, &id).await?;
    done(change, Reply::json(&row)?)
}

pub(crate) async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change).await?;
    // Its signatures go with it by the keys of the database.
    sqlx::query("DELETE FROM oe_signing_session WHERE id = $1").bind(&id).execute(change.db()).await?;
    done(change, Reply::nothing())
}
