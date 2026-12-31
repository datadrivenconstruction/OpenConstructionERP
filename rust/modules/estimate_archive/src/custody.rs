//! What is added to the custody of a sealed estimate without computing anything: a looked-at position,
//! a receipt from outside, the closing of an opening, and the refusal to change a seal.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Written,
    body::{id, text},
    json::dumps,
    moment, new_id, projects,
    stored::{Id, alike, failed},
};
use serde::Serialize;
use serde_json::{Value, json};

const NO_EVENT: &str = "Python publishes no event for the custody log";
const NO_HISTORY: &str = "the custody log is the history of a seal";

pub(crate) fn declare(module: Module) -> Module {
    let checked = "the handler checks the project of the seal";
    let changes = Access::NoProject { permission: None, reason: checked };
    let read = Access::NoProject { permission: Some("estimate_archive.read"), reason: checked };
    let seals = Access::NoProject { permission: Some("estimate_archive.seal"), reason: checked };
    let attends = Access::NoProject { permission: Some("estimate_archive.attend"), reason: checked };
    let seal = "/api/v1/estimate-archive/seals/{seal_id}";
    module
        .write("mutate_seal", Method::PATCH, seal, changes, State::On, mutate_seal)
        .write("mutate_seal_put", Method::PUT, seal, changes, State::On, mutate_seal)
        .write("mutate_seal_delete", Method::DELETE, seal, changes, State::On, mutate_seal)
        .write(
            "position_viewed",
            Method::POST,
            "/api/v1/estimate-archive/seals/{seal_id}/positions/{ordinal}/viewed",
            read,
            State::On,
            position_viewed,
        )
        .write_body(
            "external_receipt",
            Method::POST,
            "/api/v1/estimate-archive/seals/{seal_id}/receipt/external",
            seals,
            State::On,
            external_receipt,
        )
        .write_body(
            "close_opening",
            Method::POST,
            "/api/v1/estimate-archive/openings/{opening_id}/close",
            attends,
            State::On,
            close_opening,
        )
}

/// The seal, locked, if it is there and the user may open its project.
async fn seal_of(ctx: &Ctx, user: &Principal, change: &mut Change, seal: &str) -> Result<(), Stop> {
    let project: Option<String> = sqlx::query_scalar(
        "SELECT project_id::text FROM oe_estimate_archive_seal WHERE id::text = $1 FOR NO KEY UPDATE",
    )
    .bind(seal)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let project = project.ok_or(Stop::Forward("no such sealed estimate, which Python says"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(())
}

async fn name_of(change: &mut Change, user: &str) -> Result<String, Stop> {
    let name: Option<String> =
        sqlx::query_scalar("SELECT COALESCE(NULLIF(full_name, ''), email, '') FROM oe_users_user WHERE id::text = $1")
            .bind(user)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    Ok(name.unwrap_or_default())
}

/// One entry of the custody log, in the name of the user.
async fn log(
    change: &mut Change,
    user: &Principal,
    seal: &str,
    opening: Option<&str>,
    kind: &'static str,
    detail: &Value,
) -> Result<(), Stop> {
    let name = name_of(change, &user.id).await?;
    sqlx::query(
        "INSERT INTO oe_estimate_archive_event (id, created_at, updated_at, seal_id, opening_id, event_type, \
         actor_id, actor_name, actor_organisation, detail) SELECT $1, t, t, $2, $3, $4, $5, $6, '', \
         $7::text::json FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(seal)
    .bind(opening)
    .bind(kind)
    .bind(&user.id)
    .bind(name)
    .bind(dumps(detail))
    .execute(change.db())
    .await
    .map_err(failed)?;
    Ok(())
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    Ok(change.done(reply, History::Silent(NO_HISTORY), Events::Silent(NO_EVENT)))
}

async fn mutate_seal(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    seal_of(&ctx, &user, &mut change, ctx.id("seal_id")?).await?;
    let texts = ctx.texts("core/validation/messages")?;
    let message = texts.say("estimate_archive.arc_mutation_refused.fail", &[])?;
    Err(Refusal::new(StatusCode::CONFLICT, json!({ "code": "ARC_MUTATION_REFUSED", "message": message })).into())
}

async fn position_viewed(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let seal = ctx.id("seal_id")?;
    let ordinal = ctx.word("ordinal")?;
    seal_of(&ctx, &user, &mut change, seal).await?;
    let opening: Option<(String, String)> = sqlx::query_as(
        "SELECT id::text, COALESCE(positions_viewed::text, 'null') FROM oe_estimate_archive_opening \
         WHERE seal_id::text = $1 AND status = 'open' ORDER BY requested_at DESC LIMIT 1 FOR NO KEY UPDATE",
    )
    .bind(seal)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    if let Some((opening, viewed)) = &opening {
        let viewed: Option<Vec<String>> =
            serde_json::from_str(viewed).map_err(|_| Stop::Forward("viewed positions of another shape"))?;
        let mut viewed = viewed.unwrap_or_default();
        if !viewed.iter().any(|seen| seen == ordinal) {
            viewed.push(ordinal.to_owned());
            sqlx::query(
                "UPDATE oe_estimate_archive_opening SET positions_viewed = $2::text::json, \
                 updated_at = clock_timestamp() WHERE id::text = $1",
            )
            .bind(opening)
            .bind(dumps(&json!(viewed)))
            .execute(change.db())
            .await
            .map_err(failed)?;
        }
    }
    let opening = opening.as_ref().map(|(opening, _)| opening.as_str());
    log(&mut change, &user, seal, opening, "position_viewed", &json!({ "ordinal": ordinal })).await?;
    done(change, Reply::nothing())
}

struct Outside {
    reference: String,
    document: Option<String>,
}

impl Input for Outside {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            reference: fields.get("external_reference", text(1, 255))?.required()?,
            document: fields.get("receipt_document_id", id)?.optional(),
        })
    }
}

#[derive(sqlx::FromRow, Serialize)]
struct Receipt {
    id: Id,
    kind: String,
    signing_session_id: Option<Id>,
    external_reference: String,
    receipt_document_id: Option<Id>,
    acknowledged_hash: String,
    status: String,
    signed_at: Option<String>,
    created_at: String,
}

async fn external_receipt(ctx: Ctx, user: Principal, new: Outside, mut change: Change) -> Result<Written, Stop> {
    let seal = ctx.id("seal_id")?;
    seal_of(&ctx, &user, &mut change, seal).await?;
    let receipt = new_id();
    sqlx::query(
        "INSERT INTO oe_estimate_archive_receipt (id, created_at, updated_at, seal_id, kind, external_reference, \
         receipt_document_id, acknowledged_hash, status, signed_at, created_by) \
         SELECT $1, t, t, s.id, 'external', $3, $4, s.content_hash, 'external', t, $5 \
         FROM clock_timestamp() t, oe_estimate_archive_seal s WHERE s.id::text = $2",
    )
    .bind(&receipt)
    .bind(seal)
    .bind(&new.reference)
    .bind(&new.document)
    .bind(&user.id)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let detail = json!({ "reference": new.reference });
    log(&mut change, &user, seal, None, "receipt_external", &detail).await?;
    let shown: Receipt = sqlx::query_as(concat!(
        "SELECT r.id, r.kind, r.signing_session_id, r.external_reference, r.receipt_document_id, ",
        "r.acknowledged_hash, r.status, ",
        moment!("r.signed_at"),
        " AS signed_at, ",
        moment!("r.created_at"),
        " AS created_at FROM oe_estimate_archive_receipt r WHERE r.id::text = $1"
    ))
    .bind(&receipt)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&shown)?;
    done(change, reply.created())
}

struct Minutes(Option<String>);

impl Input for Minutes {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("minutes_document_id", id)?.optional()))
    }
}

#[derive(sqlx::FromRow)]
struct OpeningRow {
    id: Id,
    seal_id: Id,
    seal_label: String,
    requested_by: Option<Id>,
    reason: String,
    reference_type: String,
    reference_id: Option<Id>,
    reference_label: String,
    scope: String,
    scope_ordinals: String,
    attendees: String,
    one_party_reason: String,
    status: String,
    requested_at: String,
    opened_at: Option<String>,
    closed_at: Option<String>,
    hash_check: Option<String>,
    hash_seen: Option<String>,
    minutes_document_id: Option<Id>,
    positions_viewed: String,
}

#[derive(Serialize)]
struct Opening {
    id: Id,
    seal_id: Id,
    seal_label: String,
    requested_by: Option<Id>,
    requested_by_name: String,
    reason: String,
    reference_type: String,
    reference_id: Option<Id>,
    reference_label: String,
    scope: String,
    scope_ordinals: Vec<String>,
    attendees: Value,
    one_party_reason: String,
    status: String,
    requested_at: String,
    opened_at: Option<String>,
    closed_at: Option<String>,
    hash_check: Option<String>,
    hash_seen: Option<String>,
    minutes_document_id: Option<Id>,
    positions_viewed: Vec<String>,
    /// A closed opening has none: only one left open for a week is flagged.
    findings: Vec<Value>,
}

fn words(text: &str) -> Result<Vec<String>, Stop> {
    let words: Option<Vec<String>> =
        serde_json::from_str(text).map_err(|_| Stop::Forward("a stored list of another shape"))?;
    words.ok_or(Stop::Forward("a stored list that is null"))
}

async fn opening_out(change: &mut Change, opening: &str) -> Result<Opening, Stop> {
    let row: OpeningRow = sqlx::query_as(concat!(
        "SELECT o.id, o.seal_id, s.label AS seal_label, o.requested_by, o.reason, o.reference_type, ",
        "o.reference_id, o.reference_label, o.scope, o.scope_ordinals::text AS scope_ordinals, ",
        "o.attendees::text AS attendees, o.one_party_reason, o.status, ",
        moment!("o.requested_at"),
        " AS requested_at, ",
        moment!("o.opened_at"),
        " AS opened_at, ",
        moment!("o.closed_at"),
        " AS closed_at, o.hash_check, o.hash_seen, o.minutes_document_id, ",
        "o.positions_viewed::text AS positions_viewed ",
        "FROM oe_estimate_archive_opening o JOIN oe_estimate_archive_seal s ON s.id = o.seal_id ",
        "WHERE o.id::text = $1"
    ))
    .bind(opening)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let attendees: Value =
        serde_json::from_str(&row.attendees).map_err(|_| Stop::Forward("attendees of another shape"))?;
    if !attendees.is_array() || !alike(&attendees) {
        return Err(Stop::Forward("attendees of another shape"));
    }
    let requested_by_name = match &row.requested_by {
        Some(user) => name_of(change, &user.0).await?,
        None => String::new(),
    };
    Ok(Opening {
        scope_ordinals: words(&row.scope_ordinals)?,
        positions_viewed: words(&row.positions_viewed)?,
        attendees,
        requested_by_name,
        findings: Vec::new(),
        id: row.id,
        seal_id: row.seal_id,
        seal_label: row.seal_label,
        requested_by: row.requested_by,
        reason: row.reason,
        reference_type: row.reference_type,
        reference_id: row.reference_id,
        reference_label: row.reference_label,
        scope: row.scope,
        one_party_reason: row.one_party_reason,
        status: row.status,
        requested_at: row.requested_at,
        opened_at: row.opened_at,
        closed_at: row.closed_at,
        hash_check: row.hash_check,
        hash_seen: row.hash_seen,
        minutes_document_id: row.minutes_document_id,
    })
}

async fn close_opening(ctx: Ctx, user: Principal, new: Minutes, mut change: Change) -> Result<Written, Stop> {
    let opening = ctx.id("opening_id")?;
    let found: Option<(String, String)> = sqlx::query_as(
        "SELECT seal_id::text, status FROM oe_estimate_archive_opening WHERE id::text = $1 FOR NO KEY UPDATE",
    )
    .bind(opening)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let (seal, status) = found.ok_or(Stop::Forward("no such opening, which Python says"))?;
    seal_of(&ctx, &user, &mut change, &seal).await?;
    if !matches!(status.as_str(), "open" | "halted" | "requested") {
        return Err(Refusal::new(StatusCode::CONFLICT, "This opening is already closed").into());
    }
    sqlx::query(
        "UPDATE oe_estimate_archive_opening SET status = 'closed', closed_at = clock_timestamp(), \
         minutes_document_id = COALESCE($2, minutes_document_id), updated_at = clock_timestamp() \
         WHERE id::text = $1",
    )
    .bind(opening)
    .bind(&new.0)
    .execute(change.db())
    .await
    .map_err(failed)?;
    sqlx::query(
        "UPDATE oe_estimate_archive_seal SET status = 'sealed', updated_at = clock_timestamp() \
         WHERE id::text = $1 AND status IN ('open', 'opening_requested')",
    )
    .bind(&seal)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let shown = opening_out(&mut change, opening).await?;
    let detail = json!({ "positions_viewed": shown.positions_viewed });
    log(&mut change, &user, &seal, Some(opening), "opening_closed", &detail).await?;
    if let Some(document) = &new.0 {
        let detail = json!({ "document_id": document });
        log(&mut change, &user, &seal, Some(opening), "minutes", &detail).await?;
    }
    let reply = Reply::json(&shown)?;
    done(change, reply)
}
