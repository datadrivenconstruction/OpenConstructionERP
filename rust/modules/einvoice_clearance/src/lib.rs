//! E-invoice clearance: the registrations, the documents filed under them and what happened to each.

mod lifecycle;

use http::{HeaderValue, Method, StatusCode, header};
use oe_core::{
    Access, Change, Ctx, Events, History, Module, Outcome, Principal, Refusal, Reply, Rule, State, Stop, Written, ask,
    moment, projects,
    stored::{Id, Record, Stored, failed},
    text,
};
use serde::Serialize;
use sqlx::FromRow;

const OWNER: &str = "the handler checks the project the document belongs to";

#[must_use]
pub fn module() -> Module {
    let permission = "einvoice_clearance.read";
    let any = Access::Permission(permission);
    let of_project = Access::Project { permission: Some(permission), rule: Rule::Shared };
    let by_id = Access::NoProject { permission: Some(permission), reason: OWNER };
    let registration = Access::NoProject {
        permission: Some(permission),
        reason: "a registration belongs to the installation, not to a project",
    };
    Module::new("einvoice_clearance")
        .get("profiles", "/api/v1/einvoice-clearance/profiles/", any, State::On, profiles)
        .reading(|ctx| Wanted::read(ctx).map(drop))
        .get("profile", "/api/v1/einvoice-clearance/profiles/{profile_id}", registration, State::On, profile)
        .get("documents", "/api/v1/einvoice-clearance/documents/", of_project, State::On, documents)
        .reading(|ctx| Filed::read(ctx).map(drop))
        .get("overview", "/api/v1/einvoice-clearance/documents/overview", of_project, State::On, lifecycle::overview)
        .get("setup", "/api/v1/einvoice-clearance/setup/", any, State::On, lifecycle::setup)
        .get(
            "lifecycle",
            "/api/v1/einvoice-clearance/documents/{document_id}/lifecycle",
            by_id,
            State::On,
            lifecycle::lifecycle,
        )
        .get("document", "/api/v1/einvoice-clearance/documents/{document_id}", by_id, State::On, document)
        .get("events", "/api/v1/einvoice-clearance/documents/{document_id}/events", by_id, State::On, events)
        .write(
            "remove_registration",
            Method::DELETE,
            "/api/v1/einvoice-clearance/profiles/{profile_id}",
            Access::NoProject {
                permission: Some("einvoice_clearance.write"),
                reason: "a registration belongs to the installation, not to a project",
            },
            State::On,
            remove_registration,
        )
        .get(
            "read_clearance_payload",
            "/api/v1/einvoice-clearance/documents/{document_id}/payload",
            by_id,
            State::On,
            payload,
        )
        .write_body(
            "preview_consolidated",
            Method::POST,
            "/api/v1/einvoice-clearance/consolidated/preview",
            Access::NoProject {
                permission: Some(permission),
                reason: "the project is named in the body, and the handler checks it",
            },
            State::On,
            lifecycle::preview::preview,
        )
}

#[derive(Serialize, FromRow)]
struct Profile {
    id: Id,
    company_key: String,
    country: String,
    regime: String,
    platform: String,
    tax_registration_id: String,
    network_participant_id: String,
    certificate_reference: String,
    adapter_key: String,
    sandbox: bool,
    mode: String,
    is_active: bool,
    settings: Stored<Record>,
    notes: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Document {
    id: Id,
    project_id: Id,
    invoice_id: Option<Id>,
    profile_id: Id,
    country: String,
    regime: String,
    document_format: String,
    invoice_number: String,
    invoice_date: String,
    currency_code: String,
    total_amount: String,
    payload_hash: String,
    payload_media_type: String,
    payload_size: i32,
    country_fields: Stored<Record>,
    status: String,
    authority_identifier: String,
    submitted_at: Option<String>,
    cleared_at: Option<String>,
    cancelled_at: Option<String>,
    rejection_code: String,
    rejection_message: String,
    cancellation_reason: String,
    retry_count: i32,
    adapter_key: String,
    document_kind: String,
    previous_hash: String,
    period: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Event {
    id: Id,
    document_id: Id,
    sequence: i32,
    event_type: String,
    from_status: String,
    to_status: String,
    message: String,
    authority_code: String,
    raw_response: Stored<Record>,
    actor_id: Option<Id>,
    created_at: String,
}

macro_rules! profile_rows {
    ($rest:expr) => {
        concat!(
            "SELECT p.id, p.company_key, p.country, p.regime, p.platform, p.tax_registration_id, ",
            "p.network_participant_id, p.certificate_reference, p.adapter_key, p.sandbox, p.mode, p.is_active, ",
            "p.settings::text AS settings, p.notes, ",
            moment!("p.created_at"),
            " AS created_at, ",
            moment!("p.updated_at"),
            " AS updated_at FROM oe_einvoice_clearance_profile p WHERE ",
            $rest
        )
    };
}

macro_rules! document_rows {
    ($rest:expr) => {
        concat!(
            "SELECT d.id, d.project_id, d.invoice_id, d.profile_id, d.country, d.regime, d.document_format, ",
            "d.invoice_number, d.invoice_date, d.currency_code, d.total_amount::text AS total_amount, ",
            "d.payload_hash, d.payload_media_type, d.payload_size, d.country_fields::text AS country_fields, ",
            "d.status, d.authority_identifier, ",
            moment!("d.submitted_at"),
            " AS submitted_at, ",
            moment!("d.cleared_at"),
            " AS cleared_at, ",
            moment!("d.cancelled_at"),
            " AS cancelled_at, d.rejection_code, d.rejection_message, d.cancellation_reason, d.retry_count, ",
            "d.adapter_key, d.document_kind, d.previous_hash, d.period, ",
            moment!("d.created_at"),
            " AS created_at, ",
            moment!("d.updated_at"),
            " AS updated_at FROM oe_einvoice_clearance_document d WHERE ",
            $rest
        )
    };
}

const PROFILES: &str = profile_rows!(
    "($1::text IS NULL OR p.country = $1) AND ($2::text IS NULL OR p.company_key = $2) \
     AND (NOT $3 OR p.is_active) ORDER BY p.country, p.company_key"
);
const PROFILE: &str = profile_rows!("p.id = $1");
const DOCUMENTS: &str = document_rows!(
    "d.project_id = $1 AND ($2::text IS NULL OR d.country = $2) AND ($3::text IS NULL OR d.status = $3) \
     AND ($4::text IS NULL OR d.regime = $4) AND ($5::text IS NULL OR d.invoice_id = $5) \
     ORDER BY d.created_at DESC LIMIT 200"
);
const DOCUMENT: &str = document_rows!("d.id = $1");
const EVENTS: &str = concat!(
    "SELECT e.id, e.document_id, e.sequence, e.event_type, e.from_status, e.to_status, e.message, ",
    "e.authority_code, e.raw_response::text AS raw_response, e.actor_id, ",
    moment!("e.created_at"),
    " AS created_at FROM oe_einvoice_clearance_event e WHERE e.document_id = $1 ORDER BY e.sequence"
);

/// A filter of the query as Python applies it: nothing when empty, else trimmed and in one case.
fn word(ctx: &Ctx, name: &str, longest: usize, case: fn(&str) -> String) -> Result<Option<String>, Stop> {
    let value = ask::text(ctx, name, 0, longest)?;
    Ok(value.filter(|value| !value.is_empty()).map(|value| case(text::py_strip(value))))
}

struct Wanted {
    country: Option<String>,
    company: Option<String>,
    active: bool,
}

impl Wanted {
    fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self {
            country: word(ctx, "country", 2, str::to_uppercase)?,
            company: word(ctx, "company_key", 120, str::to_owned)?,
            active: ask::flag(ctx, "active_only")?.unwrap_or(false),
        })
    }
}

struct Filed<'a> {
    country: Option<String>,
    status: Option<String>,
    regime: Option<String>,
    invoice: Option<&'a str>,
}

impl<'a> Filed<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            country: word(ctx, "country", 2, str::to_uppercase)?,
            status: word(ctx, "status", 24, str::to_lowercase)?,
            regime: word(ctx, "regime", 16, str::to_lowercase)?,
            invoice: ask::id(ctx, "invoice_id")?,
        })
    }
}

async fn profiles(ctx: Ctx, _: Principal) -> Outcome {
    let wanted = Wanted::read(&ctx)?;
    let rows: Vec<Profile> = sqlx::query_as(PROFILES)
        .bind(wanted.country)
        .bind(wanted.company)
        .bind(wanted.active)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn profile(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<Profile> =
        sqlx::query_as(PROFILE).bind(ctx.id("profile_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("Python words this refusal"))?)
}

async fn documents(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let filed = Filed::read(&ctx)?;
    let rows: Vec<Document> = sqlx::query_as(DOCUMENTS)
        .bind(project)
        .bind(filed.country)
        .bind(filed.status)
        .bind(filed.regime)
        .bind(filed.invoice)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

/// The document a path names, once the caller is let into its project.
async fn opened(ctx: &Ctx, user: &Principal) -> Result<Document, Stop> {
    let row: Option<Document> =
        sqlx::query_as(DOCUMENT).bind(ctx.id("document_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python words this refusal"))?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    let registered: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_einvoice_clearance_profile WHERE id = $1)")
            .bind(&row.profile_id.0)
            .fetch_one(&ctx.pool)
            .await
            .map_err(failed)?;
    if !registered {
        return Err(Stop::Forward("Python words this refusal"));
    }
    Ok(row)
}

async fn document(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&opened(&ctx, &user).await?)
}

/// Exactly the document that was or will be sent, under the type it was stored with.
async fn payload(ctx: Ctx, user: Principal) -> Outcome {
    let document = opened(&ctx, &user).await?;
    let payload: Option<String> =
        sqlx::query_scalar("SELECT payload FROM oe_einvoice_clearance_document WHERE id = $1")
            .bind(&document.id.0)
            .fetch_one(&ctx.pool)
            .await
            .map_err(failed)?;
    let odd = |_| Stop::Forward("a stored type or country that fits in no header");
    let mut media = document.payload_media_type;
    if media.is_empty() {
        media = "application/xml".to_owned();
    }
    // As starlette does for every text.
    if media.starts_with("text/") && !media.to_lowercase().contains("charset=") {
        media.push_str("; charset=utf-8");
    }
    let name = format!("attachment; filename=\"einvoice_{}_{}.xml\"", document.country, document.id.0);
    Ok(Reply {
        status: http::StatusCode::OK,
        body: payload.unwrap_or_default().into_bytes(),
        typed: false,
        headers: vec![
            (header::CONTENT_TYPE, HeaderValue::from_str(&media).map_err(odd)?),
            (header::CONTENT_DISPOSITION, HeaderValue::from_str(&name).map_err(odd)?),
        ],
    })
}

async fn events(ctx: Ctx, user: Principal) -> Outcome {
    let document = opened(&ctx, &user).await?;
    let rows: Vec<Event> = sqlx::query_as(EVENTS).bind(&document.id.0).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

/// A registration with nothing filed under it. The lock keeps a document from being filed meanwhile.
async fn remove_registration(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let profile = ctx.id("profile_id")?;
    let found: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_einvoice_clearance_profile WHERE id = $1 FOR UPDATE")
        .bind(profile)
        .fetch_optional(change.db())
        .await?;
    found.ok_or_else(|| Stop::from(Refusal::new(StatusCode::NOT_FOUND, "Registration not found")))?;
    let filed: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_einvoice_clearance_document WHERE profile_id = $1")
        .bind(profile)
        .fetch_one(change.db())
        .await?;
    if filed > 0 {
        let detail = format!(
            "{filed} document(s) were filed under this registration, and it is the only record of the identity \
             they were sent with. Deactivate it instead."
        );
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    sqlx::query("DELETE FROM oe_einvoice_clearance_profile WHERE id = $1").bind(profile).execute(change.db()).await?;
    let history = History::Silent("registrations have no history");
    Ok(change.done(Reply::nothing(), history, Events::Silent("and publish no event")))
}
