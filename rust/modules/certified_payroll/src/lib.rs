//! The registers of certified payroll: wage determinations with their classifications, the
//! classification of each worker and the certified weeks. The form stays with Python, and so does
//! a draft week, whose lines are derived from the payroll.

mod write_more;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, PgExecutor};

mod write;

#[must_use]
pub fn module() -> Module {
    let project = Access::Project { permission: Some("certified_payroll.read"), rule: Rule::Shared };
    let row = Access::NoProject {
        permission: Some("certified_payroll.read"),
        reason: "the handler checks the project of the record",
    };
    let writes = Access::Project { permission: Some("certified_payroll.manage"), rule: Rule::Shared };
    let changes = Access::NoProject {
        permission: Some("certified_payroll.manage"),
        reason: "the handler checks the project of the record",
    };
    write_more::declare(Module::new("certified_payroll"))
        .get(
            "list_determinations",
            "/api/v1/certified-payroll/projects/{project_id}/determinations/",
            project,
            State::On,
            determinations,
        )
        .get(
            "get_determination",
            "/api/v1/certified-payroll/determinations/{determination_id}",
            row,
            State::On,
            determination,
        )
        .get(
            "list_assignments",
            "/api/v1/certified-payroll/projects/{project_id}/assignments/",
            project,
            State::On,
            assignments,
        )
        .get("list_weeks", "/api/v1/certified-payroll/projects/{project_id}/weeks/", project, State::On, weeks)
        .get("get_week", "/api/v1/certified-payroll/weeks/{week_id}", row, State::On, week)
        .write_body(
            "create_determination",
            Method::POST,
            "/api/v1/certified-payroll/projects/{project_id}/determinations/",
            writes,
            State::On,
            write::create_determination,
        )
        .write_body(
            "update_determination",
            Method::PATCH,
            "/api/v1/certified-payroll/determinations/{determination_id}",
            changes,
            State::On,
            write::update_determination,
        )
        .write(
            "delete_determination",
            Method::DELETE,
            "/api/v1/certified-payroll/determinations/{determination_id}",
            changes,
            State::On,
            write::delete_determination,
        )
        .write_body(
            "add_classification",
            Method::POST,
            "/api/v1/certified-payroll/determinations/{determination_id}/classifications/",
            changes,
            State::On,
            write::add_classification,
        )
        .write_body(
            "create_assignment",
            Method::POST,
            "/api/v1/certified-payroll/projects/{project_id}/assignments/",
            writes,
            State::On,
            write::create_assignment,
        )
        .write_body(
            "update_assignment",
            Method::PATCH,
            "/api/v1/certified-payroll/assignments/{assignment_id}",
            changes,
            State::On,
            write::update_assignment,
        )
        .write(
            "delete_assignment",
            Method::DELETE,
            "/api/v1/certified-payroll/assignments/{assignment_id}",
            changes,
            State::On,
            write::delete_assignment,
        )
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

macro_rules! determination_columns {
    () => {
        concat!(
            "SELECT t.id, t.project_id, t.authority, t.authority_name, t.jurisdiction, t.locality, t.identifier, \
             t.title, t.determination_method, t.decision_date, t.effective_date, t.expires_on, t.statute_reference, \
             t.source_note, t.currency, t.locked, t.metadata::text AS metadata_, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at "
        )
    };
}

macro_rules! week_columns {
    () => {
        concat!(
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
            " AS updated_at "
        )
    };
}

/// The week of one worker as it was certified.
#[derive(Serialize, FromRow)]
struct Line {
    id: Id,
    week_id: Id,
    resource_id: Option<Id>,
    worker_name: String,
    worker_identifier: String,
    classification_id: Option<Id>,
    classification_code: String,
    classification_title: String,
    determination_id: Option<Id>,
    determination_identifier: String,
    determination_authority: String,
    /// Said for the lines of a draft only.
    #[sqlx(skip)]
    determination_effective_date: (),
    #[sqlx(skip)]
    determination_expires_on: (),
    hours_by_day: Stored<Record>,
    straight_hours: String,
    overtime_hours: String,
    required_basic_rate: String,
    required_fringe_rate: String,
    paid_basic_rate: String,
    paid_fringe_rate: String,
    fringe_election: String,
    overtime_multiplier: String,
    overtime_base_rate: String,
    gross_amount: String,
    total_deductions: String,
    net_amount: String,
    deductions_detail: Stored<Vec<Record>>,
    currency: String,
    ordinal: i32,
    note: String,
}

#[derive(Serialize)]
struct WeekWithLines {
    #[serde(flatten)]
    week: Week,
    lines: Vec<Line>,
    lines_are_derived: bool,
}

/// The offset and limit asked for, the limit being `usual` when none is.
fn window(ctx: &Ctx, usual: i64) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    Ok((offset, ask::whole(ctx, "limit", 1, 500)?.unwrap_or(usual)))
}

async fn classify<'e>(db: impl PgExecutor<'e>, rows: &mut [Determination]) -> Result<(), Stop> {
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
    .fetch_all(db)
    .await
    .map_err(failed)?;
    for classification in found {
        if let Some(row) = rows.iter_mut().find(|row| row.id.0 == classification.determination_id.0) {
            row.classifications.push(classification);
        }
    }
    Ok(())
}

async fn determinations(ctx: Ctx, _: Principal) -> Outcome {
    let (offset, limit) = window(&ctx, 100)?;
    let mut rows: Vec<Determination> = sqlx::query_as(concat!(
        determination_columns!(),
        "FROM oe_certpay_determination t WHERE t.project_id = $1 \
         ORDER BY t.authority, t.identifier OFFSET $2 LIMIT $3"
    ))
    .bind(ctx.project()?)
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    classify(&ctx.pool, &mut rows).await?;
    Reply::json(&rows)
}

async fn determination(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Determination> =
        sqlx::query_as(concat!(determination_columns!(), "FROM oe_certpay_determination t WHERE t.id = $1"))
            .bind(ctx.id("determination_id")?)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let mut row = row.ok_or(Stop::Forward("no such determination"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    classify(&ctx.pool, std::slice::from_mut(&mut row)).await?;
    Reply::json(&row)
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
        week_columns!(),
        "FROM oe_certpay_week t WHERE t.project_id = $1 \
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

async fn week(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("week_id")?;
    let row: Option<Week> = sqlx::query_as(concat!(week_columns!(), "FROM oe_certpay_week t WHERE t.id = $1"))
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let week = row.ok_or(Stop::Forward("no such week"))?;
    projects::check(&ctx.pool, &week.project_id.0, &user, Rule::Shared).await?;
    if week.status != "certified" {
        return Err(Stop::Forward("the lines of a draft are derived from the payroll"));
    }
    let lines: Vec<Line> = sqlx::query_as(
        "SELECT id, week_id, resource_id, worker_name, worker_identifier, classification_id, classification_code, \
                classification_title, determination_id, determination_identifier, determination_authority, \
                hours_by_day::text AS hours_by_day, straight_hours, overtime_hours, required_basic_rate, \
                required_fringe_rate, paid_basic_rate, paid_fringe_rate, fringe_election, overtime_multiplier, \
                overtime_base_rate, gross_amount, total_deductions, net_amount, \
                deductions_detail::text AS deductions_detail, currency, ordinal, note \
           FROM oe_certpay_line WHERE week_id = $1 ORDER BY ordinal",
    )
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&WeekWithLines { week, lines, lines_are_derived: false })
}
