//! The registers of certified payroll: wage determinations with their classifications, the
//! classification of each worker and the certified weeks. A single week and its form stay with
//! Python, which derives the lines of a draft.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let project = Access::Project { permission: Some("certified_payroll.read"), rule: Rule::Shared };
    Module::new("certified_payroll")
        .get(
            "list_determinations",
            "/api/v1/certified-payroll/projects/{project_id}/determinations/",
            project,
            State::On,
            determinations,
        )
        .get(
            "list_assignments",
            "/api/v1/certified-payroll/projects/{project_id}/assignments/",
            project,
            State::On,
            assignments,
        )
        .get("list_weeks", "/api/v1/certified-payroll/projects/{project_id}/weeks/", project, State::On, weeks)
}

#[derive(Serialize, FromRow)]
struct Classification {
    id: Id,
    determination_id: Id,
    code: String,
    title: String,
    basic_hourly_rate: String,
    fringe_rate: String,
    note: String,
    ordinal: i32,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Determination {
    id: Id,
    project_id: Id,
    authority: String,
    authority_name: String,
    jurisdiction: String,
    locality: String,
    identifier: String,
    title: String,
    determination_method: Option<String>,
    decision_date: Option<String>,
    effective_date: Option<String>,
    expires_on: Option<String>,
    statute_reference: String,
    source_note: String,
    currency: String,
    locked: bool,
    metadata_: Stored<Record>,
    #[sqlx(skip)]
    classifications: Vec<Classification>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Assignment {
    id: Id,
    project_id: Id,
    resource_id: Option<Id>,
    worker_name: String,
    worker_identifier: String,
    classification_id: Id,
    valid_from: Option<String>,
    valid_to: Option<String>,
    paid_basic_rate: Option<String>,
    paid_fringe_rate: Option<String>,
    fringe_election: Option<String>,
    note: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Week {
    id: Id,
    project_id: Id,
    batch_id: Option<Id>,
    week_ending: String,
    payroll_number: String,
    is_final: bool,
    contractor_name: String,
    contractor_address: String,
    is_subcontractor: bool,
    project_name: String,
    project_location: String,
    contract_number: String,
    covered_authorities: Stored<Vec<Value>>,
    governing_determination_id: Option<Id>,
    governing_reason: String,
    fringe_election: String,
    fringe_exception_note: String,
    status: String,
    signatory_name: Option<String>,
    signatory_title: Option<String>,
    signed_at: Option<String>,
    signed_by: Option<Id>,
    statement_text: String,
    currency: String,
    notes: String,
    created_by: Option<Id>,
    metadata_: Stored<Record>,
    created_at: String,
    updated_at: String,
}

/// The offset and limit asked for, the limit being `usual` when none is.
fn window(ctx: &Ctx, usual: i64) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    Ok((offset, ask::whole(ctx, "limit", 1, 500)?.unwrap_or(usual)))
}

async fn determinations(ctx: Ctx, _: Principal) -> Outcome {
    let (offset, limit) = window(&ctx, 100)?;
    let mut rows: Vec<Determination> = sqlx::query_as(concat!(
        "SELECT t.id, t.project_id, t.authority, t.authority_name, t.jurisdiction, t.locality, t.identifier, \
         t.title, t.determination_method, t.decision_date, t.effective_date, t.expires_on, t.statute_reference, \
         t.source_note, t.currency, t.locked, t.metadata::text AS metadata_, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_certpay_determination t WHERE t.project_id = $1 \
         ORDER BY t.authority, t.identifier OFFSET $2 LIMIT $3"
    ))
    .bind(ctx.project()?)
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let ids: Vec<&str> = rows.iter().map(|row| row.id.0.as_str()).collect();
    // The relationship of Python names no order either.
    let found: Vec<Classification> = sqlx::query_as(concat!(
        "SELECT t.id, t.determination_id, t.code, t.title, t.basic_hourly_rate, t.fringe_rate, t.note, \
         t.ordinal, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_certpay_classification t WHERE t.determination_id = ANY($1)"
    ))
    .bind(ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    for classification in found {
        if let Some(row) = rows.iter_mut().find(|row| row.id.0 == classification.determination_id.0) {
            row.classifications.push(classification);
        }
    }
    Reply::json(&rows)
}

async fn assignments(ctx: Ctx, _: Principal) -> Outcome {
    let (offset, limit) = window(&ctx, 200)?;
    let rows: Vec<Assignment> = sqlx::query_as(concat!(
        "SELECT t.id, t.project_id, t.resource_id, t.worker_name, t.worker_identifier, t.classification_id, \
         t.valid_from, t.valid_to, t.paid_basic_rate, t.paid_fringe_rate, t.fringe_election, t.note, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_certpay_assignment t WHERE t.project_id = $1 \
         ORDER BY t.worker_name OFFSET $2 LIMIT $3"
    ))
    .bind(ctx.project()?)
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

async fn weeks(ctx: Ctx, _: Principal) -> Outcome {
    let (offset, limit) = window(&ctx, 100)?;
    let rows: Vec<Week> = sqlx::query_as(concat!(
        "SELECT t.id, t.project_id, t.batch_id, t.week_ending, t.payroll_number, t.is_final, t.contractor_name, \
         t.contractor_address, t.is_subcontractor, t.project_name, t.project_location, t.contract_number, \
         t.covered_authorities::text AS covered_authorities, t.governing_determination_id, t.governing_reason, \
         t.fringe_election, t.fringe_exception_note, t.status, t.signatory_name, t.signatory_title, ",
        moment!("t.signed_at"),
        " AS signed_at, t.signed_by, t.statement_text, t.currency, t.notes, t.created_by, \
         t.metadata::text AS metadata_, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_certpay_week t WHERE t.project_id = $1 \
         ORDER BY t.week_ending DESC, t.created_at DESC OFFSET $2 LIMIT $3"
    ))
    .bind(ctx.project()?)
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}
