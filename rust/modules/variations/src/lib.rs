//! Variations: notices, variation requests and orders, site measurements, daywork, claims and the
//! final account of a project.
//!
//! Money and quantities are read as the text of their `NUMERIC` column, which is how Python writes
//! a `Decimal`: every digit of the column's scale, never an exponent.

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, moment, projects,
    stored::{Id, Record, Stored, failed},
    text::day,
};
use serde::Serialize;
use sqlx::{FromRow, postgres::PgRow};
use time::{Date, OffsetDateTime};

mod decide;
mod events;
mod write;
mod write_more;

#[must_use]
pub fn module() -> Module {
    let permission = Some("variations.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project the record belongs to" };
    let update = Access::NoProject { permission: Some("variations.update"), reason: CHECKED };
    let remove = Access::NoProject { permission: Some("variations.delete"), reason: CHECKED };
    let module = Module::new("variations")
        .get("list_notices", "/api/v1/variations/notices/", of_project, State::On, list_notices)
        .get(
            "notices_for_field_event",
            "/api/v1/variations/notices/by-source/{source_type}/{source_id}",
            by_id,
            State::On,
            notices_for_field_event,
        )
        .get("get_notice", "/api/v1/variations/notices/{notice_id}", by_id, State::On, get_notice)
        .get("list_variation_requests", "/api/v1/variations/variation-requests/", of_project, State::On, list_requests)
        .get("get_variation_request", "/api/v1/variations/variation-requests/{vr_id}", by_id, State::On, get_request)
        .get("list_variation_orders", "/api/v1/variations/variation-orders/", of_project, State::On, list_orders)
        .get("get_variation_order", "/api/v1/variations/variation-orders/{vo_id}", by_id, State::On, get_order)
        .get("list_site_measurements", "/api/v1/variations/site-measurements/", of_project, State::On, measurements)
        .get("list_daywork_sheets", "/api/v1/variations/daywork-sheets/", of_project, State::On, daywork_sheets)
        .get("list_disruption_claims", "/api/v1/variations/disruption-claims/", of_project, State::On, disruption)
        .get("list_eot_claims", "/api/v1/variations/eot-claims/", of_project, State::On, eot_claims)
        .get("list_final_accounts", "/api/v1/variations/final-accounts/", of_project, State::On, final_accounts)
        .get("get_final_account", "/api/v1/variations/final-accounts/{fa_id}", by_id, State::On, final_account)
        .get("nec4_timer_status", "/api/v1/variations/requests/{vr_id}/nec4-timer", by_id, State::On, nec4_timer)
        .get(
            "get_contract_impact",
            "/api/v1/variations/variation-orders/{vo_id}/contract-impact",
            by_id,
            State::On,
            contract_impact,
        )
        .get(
            "list_contract_standards",
            "/api/v1/variations/contract-standards",
            Access::Permission("variations.read"),
            State::On,
            contract_standards,
        )
        .write(
            "delete_notice",
            Method::DELETE,
            "/api/v1/variations/notices/{notice_id}",
            remove,
            State::On,
            write::delete_notice,
        )
        .write(
            "delete_variation_request",
            Method::DELETE,
            "/api/v1/variations/variation-requests/{vr_id}",
            remove,
            State::On,
            write::delete_variation_request,
        )
        .write(
            "delete_variation_order",
            Method::DELETE,
            "/api/v1/variations/variation-orders/{vo_id}",
            remove,
            State::On,
            write::delete_variation_order,
        )
        .write_body(
            "update_site_measurement",
            Method::PATCH,
            "/api/v1/variations/site-measurements/{sm_id}",
            update,
            State::On,
            write::update_site_measurement,
        )
        .write(
            "delete_site_measurement",
            Method::DELETE,
            "/api/v1/variations/site-measurements/{sm_id}",
            remove,
            State::On,
            write::delete_site_measurement,
        )
        .write(
            "delete_daywork_sheet",
            Method::DELETE,
            "/api/v1/variations/daywork-sheets/{sheet_id}",
            remove,
            State::On,
            write::delete_daywork_sheet,
        )
        .write(
            "delete_disruption_claim",
            Method::DELETE,
            "/api/v1/variations/disruption-claims/{claim_id}",
            remove,
            State::On,
            write::delete_disruption_claim,
        )
        .write(
            "delete_eot_claim",
            Method::DELETE,
            "/api/v1/variations/eot-claims/{claim_id}",
            remove,
            State::On,
            write::delete_eot_claim,
        )
        .write(
            "delete_final_account",
            Method::DELETE,
            "/api/v1/variations/final-accounts/{fa_id}",
            remove,
            State::On,
            write::delete_final_account,
        )
        .write(
            "start_variation_order",
            Method::POST,
            "/api/v1/variations/variation-orders/{vo_id}/start",
            update,
            State::On,
            write::start_variation_order,
        )
        .write_body(
            "void_variation_order",
            Method::POST,
            "/api/v1/variations/variation-orders/{vo_id}/void",
            remove,
            State::On,
            write::void_variation_order,
        )
        .write_body(
            "create_cost_impact",
            Method::POST,
            "/api/v1/variations/variation-cost-impacts/",
            update,
            State::On,
            write::create_cost_impact,
        )
        .write_body(
            "update_cost_impact",
            Method::PATCH,
            "/api/v1/variations/variation-cost-impacts/{line_id}",
            update,
            State::On,
            write::update_cost_impact,
        )
        .write(
            "delete_cost_impact",
            Method::DELETE,
            "/api/v1/variations/variation-cost-impacts/{line_id}",
            update,
            State::On,
            write::delete_cost_impact,
        )
        .write_body(
            "create_schedule_impact",
            Method::POST,
            "/api/v1/variations/variation-schedule-impacts/",
            update,
            State::On,
            write::create_schedule_impact,
        )
        .write_body(
            "update_schedule_impact",
            Method::PATCH,
            "/api/v1/variations/variation-schedule-impacts/{line_id}",
            update,
            State::On,
            write::update_schedule_impact,
        )
        .write(
            "delete_schedule_impact",
            Method::DELETE,
            "/api/v1/variations/variation-schedule-impacts/{line_id}",
            update,
            State::On,
            write::delete_schedule_impact,
        )
        .write_body(
            "create_daywork_line",
            Method::POST,
            "/api/v1/variations/daywork-sheet-lines/",
            update,
            State::On,
            write::create_daywork_line,
        )
        .write_body(
            "update_daywork_line",
            Method::PATCH,
            "/api/v1/variations/daywork-sheet-lines/{line_id}",
            update,
            State::On,
            write::update_daywork_line,
        )
        .write(
            "delete_daywork_line",
            Method::DELETE,
            "/api/v1/variations/daywork-sheet-lines/{line_id}",
            update,
            State::On,
            write::delete_daywork_line,
        );
    decide::routes(events::routes(write_more::routes(module)))
}

const CHECKED: &str = "the handler checks the project of the record it changes";

/// The columns of a table, named `s`, and what follows them.
macro_rules! rows {
    ($table:literal, $columns:expr, $rest:expr) => {
        concat!(
            "SELECT s.id, s.project_id, ",
            $columns,
            ", ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM ",
            $table,
            " s WHERE ",
            $rest
        )
    };
}

/// The page, the count and one record of a table that has a status.
macro_rules! register {
    ($page:ident, $count:ident, $one:ident, $table:literal, $columns:expr) => {
        const $page: &str = rows!(
            $table,
            $columns,
            "s.project_id = $1 AND ($2::text IS NULL OR s.status = $2) ORDER BY s.created_at DESC LIMIT $3 OFFSET $4"
        );
        const $count: &str =
            concat!("SELECT count(*) FROM ", $table, " WHERE project_id = $1 AND ($2::text IS NULL OR status = $2)");
        const $one: &str = rows!($table, $columns, "s.id = $1");
    };
}

macro_rules! notice_columns {
    () => {
        "s.code, s.title, s.description, s.raised_at, s.raised_by, s.recipient_type, s.recipient_name, \
         s.target_response_date, s.response_received_at, s.response_summary, s.status, \
         s.reference_change_order_id, s.source_type, s.source_id, s.source_ref, s.ball_in_court, \
         s.response_due_date, s.metadata::text AS metadata"
    };
}

#[derive(Serialize, FromRow)]
struct Notice {
    id: Id,
    project_id: Id,
    code: String,
    title: String,
    description: String,
    raised_at: Option<String>,
    raised_by: Option<String>,
    recipient_type: String,
    recipient_name: String,
    target_response_date: Option<String>,
    response_received_at: Option<String>,
    response_summary: String,
    status: String,
    reference_change_order_id: Option<Id>,
    source_type: Option<String>,
    source_id: Option<Id>,
    source_ref: String,
    ball_in_court: Option<String>,
    response_due_date: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

register!(NOTICES, NOTICE_COUNT, NOTICE, "oe_variations_notice", notice_columns!());

const SOURCE_NOTICES: &str = rows!(
    "oe_variations_notice",
    notice_columns!(),
    "s.project_id = $1 AND s.source_type = $2 AND s.source_id = $3 ORDER BY s.created_at, s.id LIMIT $4 OFFSET $5"
);
const SOURCE_COUNT: &str =
    "SELECT count(*) FROM oe_variations_notice WHERE project_id = $1 AND source_type = $2 AND source_id = $3";

#[derive(Serialize, FromRow)]
struct Request {
    id: Id,
    project_id: Id,
    notice_id: Option<Id>,
    code: String,
    title: String,
    description: String,
    requested_by: Option<String>,
    requested_at: Option<String>,
    classification: String,
    urgency: String,
    estimated_cost_impact: String,
    estimated_schedule_days: i32,
    currency: String,
    status: String,
    submitted_at: Option<String>,
    decision_at: Option<String>,
    decision_notes: String,
    decided_by: Option<String>,
    submitted_boq_id: Option<Id>,
    submitted_boq_total: Option<String>,
    submitted_boq_snapshot_id: Option<Id>,
    agreed_cost_impact: Option<String>,
    agreed_basis: String,
    agreed_variance_note: String,
    contract_standard: String,
    contract_clause_ref: String,
    quotation_due_at: Option<String>,
    assessment_due_at: Option<String>,
    ball_in_court: Option<String>,
    response_due_date: Option<String>,
    source_document_id: Option<Id>,
    source_revision: Option<String>,
    source_page: Option<i32>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

register!(
    REQUESTS,
    REQUEST_COUNT,
    REQUEST,
    "oe_variations_request",
    "s.notice_id, s.code, s.title, s.description, s.requested_by, s.requested_at, s.classification, s.urgency, \
     s.estimated_cost_impact::text AS estimated_cost_impact, s.estimated_schedule_days, s.currency, s.status, \
     s.submitted_at, s.decision_at, s.decision_notes, s.decided_by, s.submitted_boq_id, \
     s.submitted_boq_total::text AS submitted_boq_total, s.submitted_boq_snapshot_id, \
     s.agreed_cost_impact::text AS agreed_cost_impact, s.agreed_basis, s.agreed_variance_note, \
     s.contract_standard, s.contract_clause_ref, s.quotation_due_at, s.assessment_due_at, s.ball_in_court, \
     s.response_due_date, s.source_document_id, s.source_revision, s.source_page, s.metadata::text AS metadata"
);

#[derive(Serialize, FromRow)]
struct Order {
    id: Id,
    project_id: Id,
    variation_request_id: Option<Id>,
    code: String,
    title: String,
    final_cost_impact: String,
    final_schedule_days: i32,
    currency: String,
    agreed_at: Option<String>,
    signed_by: Option<String>,
    status: String,
    reference_change_order_id: Option<Id>,
    affected_contract_id: Option<Id>,
    contract_standard: String,
    contract_clause_ref: String,
    implementation_started_at: Option<String>,
    implementation_completed_at: Option<String>,
    ball_in_court: Option<String>,
    response_due_date: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

register!(
    ORDERS,
    ORDER_COUNT,
    ORDER,
    "oe_variations_order",
    "s.variation_request_id, s.code, s.title, s.final_cost_impact::text AS final_cost_impact, \
     s.final_schedule_days, s.currency, s.agreed_at, s.signed_by, s.status, s.reference_change_order_id, \
     s.affected_contract_id, s.contract_standard, s.contract_clause_ref, s.implementation_started_at, \
     s.implementation_completed_at, s.ball_in_court, s.response_due_date, s.metadata::text AS metadata"
);

#[derive(Serialize, FromRow)]
struct Measurement {
    id: Id,
    project_id: Id,
    recorded_at: Option<String>,
    recorded_by: Option<String>,
    location: String,
    item_description: String,
    unit: String,
    measured_quantity: String,
    agreed_with_owner_at: Option<String>,
    owner_signature_ref: String,
    photos: Stored<Vec<String>>,
    notes: String,
    contract_line_id: Option<Id>,
    variation_order_id: Option<Id>,
    created_at: String,
    updated_at: String,
}

macro_rules! measurement_columns {
    () => {
        "s.recorded_at, s.recorded_by, s.location, s.item_description, s.unit, \
         s.measured_quantity::text AS measured_quantity, s.agreed_with_owner_at, s.owner_signature_ref, \
         s.photos::text AS photos, s.notes, s.contract_line_id, s.variation_order_id"
    };
}

const MEASUREMENTS: &str = rows!(
    "oe_variations_site_measurement",
    measurement_columns!(),
    "s.project_id = $1 ORDER BY s.created_at DESC LIMIT $2 OFFSET $3"
);
const MEASUREMENT: &str = rows!("oe_variations_site_measurement", measurement_columns!(), "s.id = $1");
const MEASUREMENT_COUNT: &str = "SELECT count(*) FROM oe_variations_site_measurement WHERE project_id = $1";

#[derive(Serialize, FromRow)]
struct Daywork {
    id: Id,
    project_id: Id,
    sheet_number: String,
    work_date: Option<String>,
    description: String,
    subtotal_amount: String,
    markup_percent: String,
    total_amount: String,
    currency: String,
    status: String,
    signed_by: Option<String>,
    signed_at: Option<String>,
    owner_signature_ref: String,
    supplied_via_contract_id: Option<Id>,
    created_at: String,
    updated_at: String,
}

register!(
    DAYWORK,
    DAYWORK_COUNT,
    _DAYWORK_ONE,
    "oe_variations_daywork_sheet",
    "s.sheet_number, s.work_date, s.description, s.subtotal_amount::text AS subtotal_amount, \
     s.markup_percent::text AS markup_percent, s.total_amount::text AS total_amount, s.currency, s.status, \
     s.signed_by, s.signed_at, s.owner_signature_ref, s.supplied_via_contract_id"
);

#[derive(Serialize, FromRow)]
struct Disruption {
    id: Id,
    project_id: Id,
    raised_at: Option<String>,
    raised_by: Option<String>,
    claim_period_start: Option<String>,
    claim_period_end: Option<String>,
    description: String,
    root_cause: String,
    cost_amount: String,
    schedule_days: i32,
    currency: String,
    evidence_refs: Stored<Vec<String>>,
    status: String,
    decision_at: Option<String>,
    decided_amount: Option<String>,
    notes: String,
    baseline_productivity: Option<String>,
    impacted_productivity: Option<String>,
    unit_of_measure: String,
    labour_hours_lost: Option<String>,
    created_at: String,
    updated_at: String,
}

register!(
    DISRUPTION,
    DISRUPTION_COUNT,
    _DISRUPTION_ONE,
    "oe_variations_disruption_claim",
    "s.raised_at, s.raised_by, s.claim_period_start, s.claim_period_end, s.description, s.root_cause, \
     s.cost_amount::text AS cost_amount, s.schedule_days, s.currency, s.evidence_refs::text AS evidence_refs, \
     s.status, s.decision_at, s.decided_amount::text AS decided_amount, s.notes, \
     s.baseline_productivity::text AS baseline_productivity, \
     s.impacted_productivity::text AS impacted_productivity, s.unit_of_measure, \
     s.labour_hours_lost::text AS labour_hours_lost"
);

#[derive(Serialize, FromRow)]
struct Extension {
    id: Id,
    project_id: Id,
    raised_at: Option<String>,
    raised_by: Option<String>,
    claim_period_start: Option<String>,
    claim_period_end: Option<String>,
    description: String,
    root_cause_category: String,
    requested_days: i32,
    granted_days: Option<i32>,
    critical_path_impact: bool,
    status: String,
    decision_at: Option<String>,
    decision_notes: String,
    affected_activity_ref: String,
    tia_delta_days: Option<i32>,
    tia_computed_at: Option<String>,
    created_at: String,
    updated_at: String,
}

register!(
    EXTENSIONS,
    EXTENSION_COUNT,
    _EXTENSION_ONE,
    "oe_variations_eot_claim",
    "s.raised_at, s.raised_by, s.claim_period_start, s.claim_period_end, s.description, s.root_cause_category, \
     s.requested_days, s.granted_days, s.critical_path_impact, s.status, s.decision_at, s.decision_notes, \
     s.affected_activity_ref, s.tia_delta_days, s.tia_computed_at"
);

#[derive(Serialize, FromRow)]
struct FinalAccount {
    id: Id,
    project_id: Id,
    original_contract_value: String,
    variations_total: String,
    daywork_total: String,
    claims_total: String,
    retention_held: String,
    retention_released: String,
    final_value: String,
    amount_due: String,
    currency: String,
    status: String,
    agreed_at: Option<String>,
    closed_at: Option<String>,
    created_at: String,
    updated_at: String,
}

macro_rules! account_columns {
    () => {
        "s.original_contract_value::text AS original_contract_value, \
         s.variations_total::text AS variations_total, s.daywork_total::text AS daywork_total, \
         s.claims_total::text AS claims_total, s.retention_held::text AS retention_held, \
         s.retention_released::text AS retention_released, s.final_value::text AS final_value, \
         (s.final_value - s.retention_held + s.retention_released)::text AS amount_due, \
         s.currency, s.status, s.agreed_at, s.closed_at"
    };
}

const ACCOUNTS: &str = rows!("oe_variations_final_account", account_columns!(), "s.project_id = $1 LIMIT 1");
const ACCOUNT: &str = rows!("oe_variations_final_account", account_columns!(), "s.id = $1");

/// Python writes the offset before the limit here.
#[derive(Serialize)]
struct Listed<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

/// The page of a register with a status. `most` is the largest page Python lets through.
async fn register<T>(ctx: &Ctx, most: i64, count: &'static str, page: &'static str) -> Outcome
where
    T: Serialize + Send + Unpin + for<'r> FromRow<'r, PgRow>,
{
    let PageQuery { limit, offset } = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, most)?;
    let project = ctx.project()?;
    let status = ctx.query("status");
    let total = sqlx::query_scalar(count).bind(project).bind(status).fetch_one(&ctx.pool).await?;
    let items: Vec<T> = sqlx::query_as(page)
        .bind(project)
        .bind(status)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Listed { items, total, offset, limit })
}

/// One record, for who may open its project. An unknown id is Python's: its refusal is translated.
async fn one<T>(ctx: &Ctx, user: &Principal, name: &str, sql: &'static str, project: fn(&T) -> &Id) -> Outcome
where
    T: Serialize + Send + Unpin + for<'r> FromRow<'r, PgRow>,
{
    let id = ctx.id(name)?;
    let row: Option<T> = sqlx::query_as(sql).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python translates this refusal"))?;
    projects::check(&ctx.pool, &project(&row).0, user, Rule::Shared).await?;
    Reply::json(&row)
}

async fn list_notices(ctx: Ctx, _: Principal) -> Outcome {
    register::<Notice>(&ctx, 500, NOTICE_COUNT, NOTICES).await
}

async fn notices_for_field_event(ctx: Ctx, user: Principal) -> Outcome {
    let PageQuery { limit, offset } = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 500)?;
    let (project, kind, source) = (ctx.project()?, ctx.word("source_type")?, ctx.id("source_id")?);
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    let items: Vec<Notice> = sqlx::query_as(SOURCE_NOTICES)
        .bind(project)
        .bind(kind)
        .bind(source)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let total = sqlx::query_scalar(SOURCE_COUNT).bind(project).bind(kind).bind(source).fetch_one(&ctx.pool).await?;
    Reply::json(&Listed { items, total, offset, limit })
}

async fn get_notice(ctx: Ctx, user: Principal) -> Outcome {
    one::<Notice>(&ctx, &user, "notice_id", NOTICE, |row| &row.project_id).await
}

async fn list_requests(ctx: Ctx, _: Principal) -> Outcome {
    register::<Request>(&ctx, 500, REQUEST_COUNT, REQUESTS).await
}

async fn get_request(ctx: Ctx, user: Principal) -> Outcome {
    one::<Request>(&ctx, &user, "vr_id", REQUEST, |row| &row.project_id).await
}

async fn list_orders(ctx: Ctx, _: Principal) -> Outcome {
    register::<Order>(&ctx, 200, ORDER_COUNT, ORDERS).await
}

async fn get_order(ctx: Ctx, user: Principal) -> Outcome {
    one::<Order>(&ctx, &user, "vo_id", ORDER, |row| &row.project_id).await
}

async fn measurements(ctx: Ctx, _: Principal) -> Outcome {
    let PageQuery { limit, offset } = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 200)?;
    let project = ctx.project()?;
    let total = sqlx::query_scalar(MEASUREMENT_COUNT).bind(project).fetch_one(&ctx.pool).await?;
    let items: Vec<Measurement> = sqlx::query_as(MEASUREMENTS)
        .bind(project)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Listed { items, total, offset, limit })
}

async fn daywork_sheets(ctx: Ctx, _: Principal) -> Outcome {
    register::<Daywork>(&ctx, 200, DAYWORK_COUNT, DAYWORK).await
}

async fn disruption(ctx: Ctx, _: Principal) -> Outcome {
    register::<Disruption>(&ctx, 200, DISRUPTION_COUNT, DISRUPTION).await
}

async fn eot_claims(ctx: Ctx, _: Principal) -> Outcome {
    register::<Extension>(&ctx, 200, EXTENSION_COUNT, EXTENSIONS).await
}

async fn final_accounts(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<FinalAccount> =
        sqlx::query_as(ACCOUNTS).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

async fn final_account(ctx: Ctx, user: Principal) -> Outcome {
    one::<FinalAccount>(&ctx, &user, "fa_id", ACCOUNT, |row| &row.project_id).await
}

#[derive(FromRow)]
struct Timer {
    id: Id,
    project_id: Id,
    contract_standard: String,
    contract_clause_ref: String,
    quotation_due_at: Option<String>,
    assessment_due_at: Option<String>,
    submitted_at: Option<String>,
    decision_at: Option<String>,
}

const TIMER: &str = "SELECT id, project_id, contract_standard, contract_clause_ref, quotation_due_at, \
    assessment_due_at, submitted_at, decision_at FROM oe_variations_request WHERE id = $1";

#[derive(Serialize)]
struct TimerStatus {
    request_id: Id,
    contract_standard: String,
    contract_clause_ref: String,
    quotation_due_at: Option<String>,
    assessment_due_at: Option<String>,
    quotation_overdue: bool,
    assessment_overdue: bool,
}

/// The day a stored text starts with; what is clearly no date is none, as in Python.
fn timer_day(value: Option<&str>) -> Result<Option<Date>, Stop> {
    let Some(value) = value else { return Ok(None) };
    let head: String = value.chars().take(10).collect();
    match day(&head) {
        Some(day) => Ok(Some(day)),
        None if head.chars().take(4).all(|c| c.is_ascii_digit()) => Err(Stop::Forward("a date in another spelling")),
        None => Ok(None),
    }
}

/// Today is the UTC date.
async fn nec4_timer(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Timer> =
        sqlx::query_as(TIMER).bind(ctx.id("vr_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python translates this refusal"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    let today = OffsetDateTime::now_utc().date();
    let late = |due: &Option<String>, done: &Option<String>| -> Result<bool, Stop> {
        let done = timer_day(done.as_deref())?;
        Ok(timer_day(due.as_deref())?.is_some_and(|due| today > due) && done.is_none())
    };
    Reply::json(&TimerStatus {
        quotation_overdue: late(&row.quotation_due_at, &row.submitted_at)?,
        assessment_overdue: late(&row.assessment_due_at, &row.decision_at)?,
        request_id: row.id,
        contract_standard: row.contract_standard,
        contract_clause_ref: row.contract_clause_ref,
        quotation_due_at: row.quotation_due_at,
        assessment_due_at: row.assessment_due_at,
    })
}

#[derive(Serialize, FromRow)]
struct Impact {
    variation_order_id: Id,
    #[serde(skip)]
    project_id: Id,
    affected_contract_id: Option<Id>,
    original_contract_value: String,
    this_variation: String,
    current_contract_value: String,
    applied: bool,
}

/// A zero is written "0" whatever the scale of its column: Python takes its own zero for it.
const IMPACT: &str = "SELECT o.id AS variation_order_id, o.project_id, o.affected_contract_id, \
    CASE WHEN COALESCE(c.original_contract_value, 0) = 0 THEN '0' ELSE c.original_contract_value::text END \
        AS original_contract_value, \
    CASE WHEN COALESCE(o.final_cost_impact, 0) = 0 THEN '0' ELSE o.final_cost_impact::text END AS this_variation, \
    CASE WHEN COALESCE(c.total_value, 0) <> 0 THEN c.total_value::text \
         WHEN COALESCE(c.original_contract_value, 0) <> 0 THEN c.original_contract_value::text ELSE '0' END \
        AS current_contract_value, \
    o.status = 'completed' AS applied \
    FROM oe_variations_order o LEFT JOIN oe_contracts_contract c ON c.id = o.affected_contract_id WHERE o.id = $1";

async fn contract_impact(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Impact> =
        sqlx::query_as(IMPACT).bind(ctx.id("vo_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python translates this refusal"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}

/// The sorted keys of the clause table in the Python service.
const STANDARDS: [&str; 8] = [
    "FIDIC_RED_2017",
    "FIDIC_SILVER_2017",
    "FIDIC_YELLOW_2017",
    "GENERIC",
    "JCT_SBC_2016",
    "NEC4_ECC",
    "PPC2000",
    "VOB_B",
];

#[allow(clippy::unused_async)]
async fn contract_standards(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&STANDARDS)
}
