//! Leases of a project, with their events and rent schedule. Amounts stay decimal text.

mod arrears;
mod check;
mod rent;

use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;

const READ: &str = "leasing.read";
const STATUSES: [&str; 4] = ["draft", "active", "notice", "ended"];

mod write;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let by_id = Access::NoProject { permission: Some(READ), reason: "the handler checks the project of the lease" };
    write::declare(Module::new("leasing"))
        .get("list_leases", "/api/v1/leasing/", of_project, State::On, leases)
        .get("rent_roll", "/api/v1/leasing/rent-roll", of_project, State::On, rent::rent_roll)
        .get("arrears", "/api/v1/leasing/arrears", of_project, State::On, arrears::arrears)
        .get("get_lease", "/api/v1/leasing/{lease_id}", by_id, State::On, lease)
        .get("get_schedule", "/api/v1/leasing/{lease_id}/schedule", by_id, State::On, schedule)
        .get("validate_lease", "/api/v1/leasing/{lease_id}/validate", by_id, State::On, check::validate)
}

#[derive(Serialize, FromRow)]
struct Lease {
    id: Id,
    project_id: Id,
    code: String,
    unit_kind: String,
    unit_ref: String,
    unit_label: String,
    tenant_contact_id: String,
    landlord_legal_entity_id: Option<Id>,
    start_date: String,
    end_date: String,
    term_months: i32,
    rent_amount: String,
    currency: String,
    frequency: String,
    deposit: String,
    escalation_kind: String,
    escalation_rate: Option<String>,
    escalation_index: Option<String>,
    escalation_every_months: i32,
    tax_code: Option<String>,
    tax_rate: String,
    payment_terms_days: i32,
    status: String,
    break_date: Option<String>,
    notice_date: Option<String>,
    ended_on: Option<String>,
    renewed_from_id: Option<Id>,
    document_ids: Stored<Vec<String>>,
    ext_refs: Stored<Record>,
    notes: Option<String>,
    created_at: String,
    updated_at: String,
}

macro_rules! lease_rows {
    ($rest:literal) => {
        concat!(
            "SELECT s.id, s.project_id, s.code, s.unit_kind, s.unit_ref, s.unit_label, s.tenant_contact_id, ",
            "s.landlord_legal_entity_id, s.start_date::text AS start_date, s.end_date::text AS end_date, ",
            "s.term_months, s.rent_amount::text AS rent_amount, s.currency, s.frequency, ",
            "s.deposit::text AS deposit, s.escalation_kind, s.escalation_rate::text AS escalation_rate, ",
            "s.escalation_index, s.escalation_every_months, s.tax_code, s.tax_rate::text AS tax_rate, ",
            "s.payment_terms_days, s.status, s.break_date::text AS break_date, ",
            "s.notice_date::text AS notice_date, s.ended_on::text AS ended_on, s.renewed_from_id, ",
            "COALESCE((SELECT json_agg(d.document_id ORDER BY d.created_at) FROM oe_leasing_lease_document d ",
            "WHERE d.lease_id = s.id)::text, '[]') AS document_ids, ",
            "s.ext_refs::text AS ext_refs, s.notes, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM oe_leasing_lease s WHERE ",
            $rest
        )
    };
}

const LEASES: &str = lease_rows!(
    "s.project_id = $1 AND ($2::text IS NULL OR s.status = $2) AND ($3::text IS NULL OR s.unit_ref = $3) \
     ORDER BY s.code LIMIT $4 OFFSET $5"
);
const LEASE: &str = lease_rows!("s.id = $1");

#[derive(Serialize)]
struct Page {
    items: Vec<Lease>,
    total: usize,
}

async fn leases(ctx: Ctx, _: Principal) -> Outcome {
    let PageQuery { limit, offset } = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 200, 500)?;
    let status = ctx.query("status");
    let unit = ctx.query("unit_ref");
    if status.is_some_and(|status| !STATUSES.contains(&status)) || unit.is_some_and(|unit| unit.chars().count() > 64) {
        return Err(Stop::Forward("Python words this refusal"));
    }
    let items: Vec<Lease> = sqlx::query_as(LEASES)
        .bind(ctx.project()?)
        .bind(status)
        .bind(unit.filter(|unit| !unit.is_empty()))
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Page { total: items.len(), items })
}

/// The lease, after the project it belongs to is checked.
async fn one(ctx: &Ctx, user: &Principal) -> Result<Lease, Stop> {
    let row: Option<Lease> =
        sqlx::query_as(LEASE).bind(ctx.id("lease_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python words this refusal"))?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    Ok(row)
}

#[derive(Serialize, FromRow)]
struct Event {
    id: Id,
    lease_id: Id,
    kind: String,
    event_date: String,
    payload: Stored<Record>,
    actor_id: Option<String>,
    created_at: String,
}

const EVENTS: &str = concat!(
    "SELECT s.id, s.lease_id, s.kind, s.event_date::text AS event_date, s.payload::text AS payload, s.actor_id, ",
    moment!("s.created_at"),
    " AS created_at FROM oe_leasing_event s WHERE s.lease_id = $1 ORDER BY s.created_at"
);

#[derive(Serialize, FromRow)]
struct Document {
    id: Id,
    name: String,
    category: String,
}

const DOCUMENTS: &str = "SELECT d.id, d.name, d.category FROM oe_documents_document d \
    JOIN oe_leasing_lease_document l ON l.document_id = d.id WHERE l.lease_id = $1 AND d.project_id = $2";

#[derive(Serialize)]
struct Detail {
    lease: Lease,
    events: Vec<Event>,
    documents: Vec<Document>,
}

async fn lease(ctx: Ctx, user: Principal) -> Outcome {
    let lease = one(&ctx, &user).await?;
    let events: Vec<Event> = sqlx::query_as(EVENTS).bind(&lease.id.0).fetch_all(&ctx.pool).await.map_err(failed)?;
    let documents: Vec<Document> = sqlx::query_as(DOCUMENTS)
        .bind(&lease.id.0)
        .bind(&lease.project_id.0)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    // Python asks for them without an order.
    if documents.len() > 1 {
        return Err(Stop::Forward("several documents, in an order only the database knows"));
    }
    Reply::json(&Detail { lease, events, documents })
}

#[derive(Serialize, FromRow)]
struct Line {
    id: Id,
    lease_id: Id,
    seq: i32,
    period_start: String,
    period_end: String,
    due_date: String,
    amount: String,
    tax_code: Option<String>,
    tax_amount: String,
    review_number: i32,
    invoice_id: Option<Id>,
}

const LINES: &str = "SELECT s.id, s.lease_id, s.seq, s.period_start::text AS period_start, \
    s.period_end::text AS period_end, s.due_date::text AS due_date, s.amount::text AS amount, s.tax_code, \
    s.tax_amount::text AS tax_amount, s.review_number, s.invoice_id \
    FROM oe_leasing_schedule_line s WHERE s.lease_id = $1 ORDER BY s.period_start";
// Added up by the database, in decimals; nothing to add is written "0", as Python writes it.
const TOTAL: &str = "SELECT COALESCE(SUM(s.amount + s.tax_amount)::text, '0') \
    FROM oe_leasing_schedule_line s WHERE s.lease_id = $1";

#[derive(Serialize)]
struct Schedule {
    lease_id: Id,
    currency: String,
    total: String,
    items: Vec<Line>,
}

async fn schedule(ctx: Ctx, user: Principal) -> Outcome {
    let lease = one(&ctx, &user).await?;
    let items: Vec<Line> = sqlx::query_as(LINES).bind(&lease.id.0).fetch_all(&ctx.pool).await.map_err(failed)?;
    let total: String = sqlx::query_scalar(TOTAL).bind(&lease.id.0).fetch_one(&ctx.pool).await?;
    Reply::json(&Schedule { lease_id: lease.id, currency: lease.currency, total, items })
}
