//! Quality: inspection and test plans, inspections and their hold points, non-conformances,
//! punch items, audits and calibrations.

use http::Method;
use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop, ask, projects,
    stored::{Id, Record, Stored, failed},
    text,
};
use serde::Serialize;
use sqlx::{
    Decode, FromRow, Postgres, Type,
    error::BoxDynError,
    postgres::{PgRow, PgTypeInfo, PgValueRef},
};

mod copq;
mod events;
mod export;
mod generated;
mod review;
mod write;

use generated::*;

const INSPECTION_READ: &str = "qms.inspection.read";
const NCR_READ: &str = "qms.ncr.read";

#[must_use]
pub fn module() -> Module {
    let of_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project the record belongs to",
    };
    let of_project = |permission| Access::Project { permission: Some(permission), rule: Rule::Shared };
    events::declare(write::declare(generated::declare(Module::new("qms"))))
        .get("list_inspections", "/api/v1/qms/inspections", of_project(INSPECTION_READ), State::On, list_inspections)
        .reading(|ctx| Paged::read(ctx, INSPECTION_STATES).map(drop))
        .get(
            "get_inspection",
            "/api/v1/qms/inspections/{inspection_id}",
            of_record(INSPECTION_READ),
            State::On,
            get_inspection,
        )
        .get(
            "list_inspection_signatures",
            "/api/v1/qms/inspections/{inspection_id}/signatures",
            of_record(INSPECTION_READ),
            State::On,
            list_inspection_signatures,
        )
        .get(
            "hold_point_status",
            "/api/v1/qms/inspections/{inspection_id}/hold-point-status",
            of_record(INSPECTION_READ),
            State::On,
            hold_point_status,
        )
        .get(
            "itp_item_gate_status",
            "/api/v1/qms/itp-plans/{plan_id}/items/{item_id}/gate-status",
            of_record(INSPECTION_READ),
            State::On,
            itp_item_gate_status,
        )
        .download(
            "inspection_compliance_export",
            "/api/v1/qms/inspections/{inspection_id}/compliance-export",
            of_record("qms.report.read"),
            State::On,
            export::inspection,
        )
        .download(
            "plan_compliance_export",
            "/api/v1/qms/itp-plans/{plan_id}/compliance-export",
            of_record("qms.report.read"),
            State::On,
            export::plan,
        )
        .get("list_ncrs", "/api/v1/qms/ncrs", of_project(NCR_READ), State::On, list_ncrs)
        .reading(|ctx| ncr_query(ctx).map(drop))
        .get("get_ncr", "/api/v1/qms/ncrs/{ncr_id}", of_record(NCR_READ), State::On, get_ncr)
        .get("list_ncr_actions", "/api/v1/qms/ncrs/{ncr_id}/actions", of_record(NCR_READ), State::On, list_ncr_actions)
        .get("list_punch_items", "/api/v1/qms/punch-items", of_project("qms.punch.read"), State::On, list_punch_items)
        .reading(|ctx| Paged::read(ctx, PUNCH_STATES).map(drop))
        .get("list_audits", "/api/v1/qms/audits", of_project("qms.audit.read"), State::On, list_audits)
        .reading(|ctx| Paged::read(ctx, AUDIT_STATES).map(drop))
        .get(
            "list_calibrations",
            "/api/v1/qms/calibrations",
            Access::NoProject {
                permission: Some("qms.calibration.read"),
                reason: "the handler checks the project named by the query",
            },
            State::On,
            list_calibrations,
        )
        .get(
            "first_pass_yield_report",
            "/api/v1/qms/reports/first-pass-yield",
            of_project(INSPECTION_READ),
            State::On,
            first_pass_yield_report,
        )
        .get(
            "fpy_trend_report",
            "/api/v1/qms/reports/fpy-trend",
            of_project("qms.report.read"),
            State::On,
            fpy_trend_report,
        )
        .get("copq_report", "/api/v1/qms/reports/copq", of_project(NCR_READ), State::On, copq::plain)
        .get(
            "copq_detailed_report",
            "/api/v1/qms/reports/copq-detailed",
            of_project("qms.report.read"),
            State::On,
            copq::detailed,
        )
        .write_body(
            "management_review_report",
            Method::POST,
            "/api/v1/qms/reports/management-review",
            Access::ProjectInBody { permission: Some("qms.report.read"), rule: Rule::Shared },
            State::On,
            review::read,
        )
}

/// A time stored as text, which Python reads as a time and writes again. Only the form the
/// application stores is certain to come out alike.
#[derive(Debug, Serialize)]
#[serde(transparent)]
struct Stamp(String);

/// `YYYY-MM-DDTHH:MM:SS`, an optional fraction and an optional UTC offset.
fn stamp(stored: &str) -> Option<String> {
    let bytes = stored.as_bytes();
    if bytes.len() < 19 || !stored.is_ascii() || bytes[10] != b'T' || bytes[13] != b':' || bytes[16] != b':' {
        return None;
    }
    text::day(&stored[..10])?;
    let below = |at: usize, limit: u8| {
        let pair = &bytes[at..at + 2];
        pair.iter().all(u8::is_ascii_digit) && (pair[0] - b'0') * 10 + (pair[1] - b'0') < limit
    };
    if !(below(11, 24) && below(14, 60) && below(17, 60)) {
        return None;
    }
    let rest = &stored[19..];
    let (rest, zone) = match rest.strip_suffix("+00:00").or_else(|| rest.strip_suffix('Z')) {
        Some(rest) => (rest, "Z"),
        None => (rest, ""),
    };
    let fraction = match rest.strip_prefix('.') {
        Some(digits) if (1..=6).contains(&digits.len()) && digits.bytes().all(|b| b.is_ascii_digit()) => digits,
        None if rest.is_empty() => "",
        _ => return None,
    };
    let mut written = stored[..19].to_owned();
    if fraction.bytes().any(|b| b != b'0') {
        written.push_str(&format!(".{fraction:0<6}"));
    }
    written.push_str(zone);
    Some(written)
}

impl Type<Postgres> for Stamp {
    fn type_info() -> PgTypeInfo {
        <str as Type<Postgres>>::type_info()
    }

    fn compatible(ty: &PgTypeInfo) -> bool {
        <str as Type<Postgres>>::compatible(ty)
    }
}

impl<'r> Decode<'r, Postgres> for Stamp {
    fn decode(value: PgValueRef<'r>) -> Result<Self, BoxDynError> {
        let stored = <&str as Decode<Postgres>>::decode(value)?;
        stamp(stored).map(Self).ok_or_else(|| "a time in another form".into())
    }
}

/// One row of a statement whose first parameter is an id. A missing one is Python's to word.
async fn one<T>(ctx: &Ctx, sql: &'static str, id: &str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    let row = sqlx::query_as(sql).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    row.ok_or(Stop::Forward("no such record"))
}

async fn many<T>(ctx: &Ctx, sql: &'static str, id: &str) -> Result<Vec<T>, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    sqlx::query_as(sql).bind(id).fetch_all(&ctx.pool).await.map_err(failed)
}

/// Let the user pass who may open the project of the record.
async fn open(ctx: &Ctx, user: &Principal, project: &str) -> Result<(), Stop> {
    projects::check(&ctx.pool, project, user, Rule::Shared).await
}

/// The project of the record named by the path, once the user may open it.
async fn owner(ctx: &Ctx, user: &Principal, sql: &'static str, parameter: &str) -> Result<String, Stop> {
    let id = ctx.id(parameter)?;
    let project: Option<String> = sqlx::query_scalar(sql).bind(id).fetch_optional(&ctx.pool).await?;
    let project = project.ok_or(Stop::Forward("no such record"))?;
    open(ctx, user, &project).await?;
    Ok(id.to_owned())
}

const PLAN_PROJECT: &str = "SELECT project_id FROM oe_qms_itp_plan WHERE id = $1";
const INSPECTION_PROJECT: &str = "SELECT project_id FROM oe_qms_inspection WHERE id = $1";

struct Paged<'a> {
    offset: i64,
    limit: i64,
    status: Option<&'a str>,
}

impl<'a> Paged<'a> {
    fn read(ctx: &'a Ctx, states: &[&str]) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50),
            status: ask::one_of(ctx, "status", states)?,
        })
    }
}

#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

/// A whole list, which names its own length as the limit.
fn whole<T>(items: Vec<T>) -> Page<T> {
    let total = i64::try_from(items.len()).unwrap_or(i64::MAX);
    Page { items, total, offset: 0, limit: total }
}

/// The count and one page of a register: `$1` the project, `$2` the status, then what `more` binds.
async fn register<T>(
    ctx: &Ctx,
    asked: &Paged<'_>,
    more: Option<Option<&str>>,
    count: &'static str,
    rows: &'static str,
) -> Outcome
where
    T: for<'r> FromRow<'r, PgRow> + Serialize + Send + Unpin,
{
    let project = ctx.project()?;
    let mut total = sqlx::query_scalar::<_, i64>(count).bind(project).bind(asked.status);
    let mut page = sqlx::query_as::<_, T>(rows).bind(project).bind(asked.status);
    if let Some(value) = more {
        total = total.bind(value);
        page = page.bind(value);
    }
    let total: i64 = total.fetch_one(&ctx.pool).await?;
    let items: Vec<T> = page.bind(asked.limit).bind(asked.offset).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Page { items, total, offset: asked.offset, limit: asked.limit })
}

macro_rules! register_sql {
    ($columns:expr, $table:literal) => {
        (
            concat!(
                "SELECT count(*) FROM ",
                $table,
                " t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2)"
            ),
            concat!(
                "SELECT ",
                $columns,
                " FROM ",
                $table,
                " t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) ",
                "ORDER BY t.created_at DESC LIMIT $3 OFFSET $4"
            ),
        )
    };
}

macro_rules! times {
    () => {
        concat!(
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at"
        )
    };
}

// Plans, their items and templates.

const PLANS: &str = concat!(
    "SELECT ",
    itpplan_read!(),
    "FROM oe_qms_itp_plan t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) ",
    "ORDER BY t.created_at DESC LIMIT $3 OFFSET $4"
);
const PLAN_COUNT: &str =
    "SELECT count(*) FROM oe_qms_itp_plan t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2)";

async fn list_itp_plans(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListItpPlans::read(&ctx)?;
    let project = ctx.project()?;
    let total: i64 = sqlx::query_scalar(PLAN_COUNT).bind(project).bind(asked.status).fetch_one(&ctx.pool).await?;
    let items = sqlx::query_as(PLANS)
        .bind(project)
        .bind(asked.status)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&ITPPlanListResponse { items, total, offset: asked.offset, limit: asked.limit })
}

const ITEMS: &str =
    concat!("SELECT ", itpitem_read!(), "FROM oe_qms_itp_item t WHERE t.itp_plan_id = $1 ORDER BY t.sequence");

async fn list_itp_items(ctx: Ctx, user: Principal) -> Outcome {
    let plan = owner(&ctx, &user, PLAN_PROJECT, "plan_id").await?;
    let Page { items, total, offset, limit } = whole(many(&ctx, ITEMS, &plan).await?);
    Reply::json(&ITPItemListResponse { items, total, offset, limit })
}

const TEMPLATES: &str = concat!(
    "SELECT ",
    itptemplate_read!(),
    "FROM oe_qms_itp_template t WHERE ($1::text IS NULL OR t.csi_division = $1) ",
    "AND ($2::text IS NULL OR t.work_type = $2) AND (t.is_active OR NOT $3) ",
    "ORDER BY t.csi_division, t.work_type LIMIT $4 OFFSET $5"
);

async fn list_itp_templates(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListItpTemplates::read(&ctx)?;
    let rows: Vec<ITPTemplateRead> = sqlx::query_as(TEMPLATES)
        .bind(asked.csi_division.filter(|value| !value.is_empty()))
        .bind(asked.work_type.filter(|value| !value.is_empty()))
        .bind(asked.active_only)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

// Inspections.

const INSPECTION_STATES: &[&str] = &["scheduled", "in_progress", "passed", "failed", "conditional"];

#[derive(Serialize, sqlx::FromRow)]
struct Inspection {
    id: Id,
    project_id: Id,
    itp_item_id: Option<Id>,
    location_ref: Option<String>,
    inspector_user_id: Option<Id>,
    scheduled_at: Option<Stamp>,
    performed_at: Option<Stamp>,
    status: String,
    bim_element_ref: Option<String>,
    drawing_ref: Option<String>,
    notes: Option<String>,
    photos_json: Stored<Vec<Record>>,
    attachment_document_ids: Stored<Vec<String>>,
    created_at: String,
    updated_at: String,
}

macro_rules! inspection_columns {
    () => {
        concat!(
            "t.id, t.project_id, t.itp_item_id, t.location_ref, t.inspector_user_id, t.scheduled_at, ",
            "t.performed_at, t.status, t.bim_element_ref, t.drawing_ref, t.notes, ",
            "t.photos_json::text AS photos_json, t.attachment_document_ids::text AS attachment_document_ids, ",
            times!()
        )
    };
}

const INSPECTIONS: (&str, &str) = register_sql!(inspection_columns!(), "oe_qms_inspection");
const INSPECTION: &str = concat!("SELECT ", inspection_columns!(), " FROM oe_qms_inspection t WHERE t.id = $1");

async fn list_inspections(ctx: Ctx, _: Principal) -> Outcome {
    let asked = Paged::read(&ctx, INSPECTION_STATES)?;
    register::<Inspection>(&ctx, &asked, None, INSPECTIONS.0, INSPECTIONS.1).await
}

async fn get_inspection(ctx: Ctx, user: Principal) -> Outcome {
    let row: Inspection = one(&ctx, INSPECTION, ctx.id("inspection_id")?).await?;
    open(&ctx, &user, &row.project_id.0).await?;
    Reply::json(&row)
}

const EVIDENCE: &str = concat!(
    "SELECT ",
    inspection_attachment_read!(),
    "FROM oe_qms_inspection_attachment t WHERE t.inspection_id = $1 ORDER BY t.created_at"
);

async fn list_inspection_evidence(ctx: Ctx, user: Principal) -> Outcome {
    let inspection = owner(&ctx, &user, INSPECTION_PROJECT, "inspection_id").await?;
    let Page { items, total, offset, limit } = whole(many(&ctx, EVIDENCE, &inspection).await?);
    Reply::json(&InspectionAttachmentListResponse { items, total, offset, limit })
}

const RELEASE: &str =
    concat!("SELECT ", hold_point_release_read!(), "FROM oe_qms_hold_point_release t WHERE t.inspection_id = $1");

async fn get_hold_point_release(ctx: Ctx, user: Principal) -> Outcome {
    let inspection = owner(&ctx, &user, INSPECTION_PROJECT, "inspection_id").await?;
    let row: HoldPointReleaseRead = one(&ctx, RELEASE, &inspection).await?;
    Reply::json(&row)
}

#[derive(Serialize, sqlx::FromRow)]
struct Signature {
    id: Id,
    inspection_id: Id,
    signer_user_id: Id,
    signer_role: String,
    signed_at: Option<Stamp>,
    signature_method: String,
    comments: Option<String>,
    timestamp_utc: Option<String>,
    signer_ip: Option<String>,
    signer_user_agent: Option<String>,
    created_at: String,
    updated_at: String,
}

const SIGNATURES: &str = concat!(
    "SELECT t.id, t.inspection_id, t.signer_user_id, t.signer_role, t.signed_at, t.signature_method, ",
    "t.comments, t.timestamp_utc, t.signer_ip, t.signer_user_agent, ",
    times!(),
    " FROM oe_qms_inspection_signature t WHERE t.inspection_id = $1 ORDER BY t.created_at"
);
const REQUIRED: &str = "\
    SELECT COALESCE(m.signatories_required, 1) FROM oe_qms_inspection i \
      LEFT JOIN oe_qms_itp_item m ON m.id = i.itp_item_id WHERE i.id = $1";

#[derive(Serialize)]
struct Signatures<'a> {
    inspection_id: &'a str,
    required: i32,
    collected: usize,
    signatures: Vec<Signature>,
}

async fn list_inspection_signatures(ctx: Ctx, user: Principal) -> Outcome {
    let inspection = owner(&ctx, &user, INSPECTION_PROJECT, "inspection_id").await?;
    let signatures: Vec<Signature> = many(&ctx, SIGNATURES, &inspection).await?;
    let required: i32 = sqlx::query_scalar(REQUIRED).bind(&inspection).fetch_one(&ctx.pool).await?;
    Reply::json(&Signatures { inspection_id: &inspection, required, collected: signatures.len(), signatures })
}

#[derive(sqlx::FromRow)]
struct HoldPoint {
    itp_item_id: Option<Id>,
    status: String,
    point: Option<String>,
    predecessor: Option<Id>,
    predecessor_name: Option<String>,
    predecessor_passed: bool,
    released: bool,
}

const HOLD_POINT: &str = "\
    SELECT i.itp_item_id, i.status, m.hold_witness_point AS point, m.predecessor_itp_item_id AS predecessor, \
           p.control_point_name AS predecessor_name, \
           EXISTS (SELECT 1 FROM oe_qms_inspection x \
                    WHERE x.itp_item_id = m.predecessor_itp_item_id AND x.status = 'passed') AS predecessor_passed, \
           EXISTS (SELECT 1 FROM oe_qms_hold_point_release r WHERE r.inspection_id = i.id) AS released \
      FROM oe_qms_inspection i \
      LEFT JOIN oe_qms_itp_item m ON m.id = i.itp_item_id \
      LEFT JOIN oe_qms_itp_item p ON p.id = m.predecessor_itp_item_id \
     WHERE i.id = $1";

#[derive(Serialize)]
struct HoldStatus<'a> {
    inspection_id: &'a str,
    itp_item_id: Option<Id>,
    is_hold_point: bool,
    predecessor_itp_item_id: Option<Id>,
    predecessor_passed: bool,
    blocked: bool,
    blocking_reason: Option<String>,
    released: bool,
}

async fn hold_point_status(ctx: Ctx, user: Principal) -> Outcome {
    let inspection = owner(&ctx, &user, INSPECTION_PROJECT, "inspection_id").await?;
    let row: HoldPoint = one(&ctx, HOLD_POINT, &inspection).await?;
    let passed = row.predecessor.is_none() || row.predecessor_passed;
    let reason = row.predecessor.as_ref().filter(|_| !passed).map(|id| {
        let name = row.predecessor_name.as_deref().filter(|name| !name.is_empty()).unwrap_or(&id.0);
        format!("Predecessor hold point '{name}' has not passed yet")
    });
    Reply::json(&HoldStatus {
        inspection_id: &inspection,
        itp_item_id: row.itp_item_id,
        is_hold_point: matches!(row.point.as_deref(), Some("hold" | "witness")),
        blocked: !passed && !matches!(row.status.as_str(), "passed" | "failed"),
        blocking_reason: reason,
        predecessor_itp_item_id: row.predecessor,
        predecessor_passed: passed,
        released: row.released,
    })
}

#[derive(sqlx::FromRow)]
struct Gate {
    plan: String,
    name: String,
    point: String,
    scheduled: i64,
    passed: i64,
    failed: i64,
    released: bool,
}

const GATE: &str = "\
    SELECT m.itp_plan_id AS plan, m.control_point_name AS name, m.hold_witness_point AS point, \
           count(i.id) AS scheduled, \
           count(i.id) FILTER (WHERE i.status = 'passed') AS passed, \
           count(i.id) FILTER (WHERE i.status = 'failed') AS failed, \
           COALESCE(bool_or(i.status = 'passed' AND EXISTS (SELECT 1 FROM oe_qms_hold_point_release r \
                                                             WHERE r.inspection_id = i.id)), false) AS released \
      FROM oe_qms_itp_item m LEFT JOIN oe_qms_inspection i ON i.itp_item_id = m.id \
     WHERE m.id = $1 GROUP BY m.id";

#[derive(Serialize)]
struct GateStatus<'a> {
    itp_item_id: &'a str,
    is_hold_point: bool,
    satisfied: bool,
    reason: Option<String>,
}

/// Whether the control point lets the work go on, and why not.
fn gate(row: &Gate) -> (bool, bool, Option<String>) {
    let held = |why: &str| (true, false, Some(format!("Hold point '{}' {why}", row.name)));
    match row.point.as_str() {
        "hold" | "witness" => {}
        _ => return (false, true, None),
    }
    if row.scheduled == 0 {
        held("has no inspection scheduled yet")
    } else if row.passed == 0 {
        held(if row.failed > 0 { "last inspection failed" } else { "inspection has not passed yet" })
    } else if row.point == "witness" || row.released {
        (true, true, None)
    } else {
        held("has passed but has not been released")
    }
}

async fn itp_item_gate_status(ctx: Ctx, user: Principal) -> Outcome {
    let item = ctx.id("item_id")?;
    let plan = owner(&ctx, &user, PLAN_PROJECT, "plan_id").await?;
    let row: Gate = one(&ctx, GATE, item).await?;
    if row.plan != plan {
        return Err(Stop::Forward("the item belongs to another plan"));
    }
    let (is_hold_point, satisfied, reason) = gate(&row);
    Reply::json(&GateStatus { itp_item_id: item, is_hold_point, satisfied, reason })
}

#[derive(Serialize)]
struct Yield<'a> {
    project_id: &'a str,
    inspections_total: i64,
    inspections_passed_first_time: i64,
    first_pass_yield: f64,
}

const YIELD: &str = "\
    SELECT count(*), count(*) FILTER (WHERE status = 'passed') FROM oe_qms_inspection WHERE project_id = $1";

/// The share of passed inspections, rounded as `round(x, 4)` of Python.
fn share(passed: i64, total: i64) -> Result<f64, Stop> {
    if total == 0 {
        return Ok(0.0);
    }
    let unsure = Stop::Forward("a share that cannot be computed alike");
    let (Ok(passed), Ok(total)) = (u32::try_from(passed), u32::try_from(total)) else { return Err(unsure) };
    format!("{:.4}", f64::from(passed) / f64::from(total)).parse().map_err(|_| unsure)
}

async fn first_pass_yield_report(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let (total, passed): (i64, i64) = sqlx::query_as(YIELD).bind(project).fetch_one(&ctx.pool).await?;
    Reply::json(&Yield {
        project_id: project,
        inspections_total: total,
        inspections_passed_first_time: passed,
        first_pass_yield: share(passed, total)?,
    })
}

// The yield over time.

#[derive(Serialize)]
struct Bucket {
    period_start: String,
    period_end: String,
    inspections_total: i64,
    inspections_passed_first_time: i64,
    first_pass_yield: f64,
}

#[derive(Serialize)]
struct Trend<'a> {
    project_id: &'a str,
    work_type: Option<&'a str>,
    period_days: i32,
    buckets: Vec<Bucket>,
}

/// The periods end today in UTC and go back one after the other, the oldest first. `performed_at` is
/// text, compared as Python compares it.
const PERIODS: &str = "\
    SELECT to_char(last - ($2::int - 1), 'YYYY-MM-DD'), to_char(last, 'YYYY-MM-DD'), count(q.id), \
           count(q.id) FILTER (WHERE q.status = 'passed') \
      FROM (SELECT back, (now() AT TIME ZONE 'UTC')::date - back * $2::int AS last \
              FROM generate_series(0, $3::int - 1) back) period \
      LEFT JOIN oe_qms_inspection q ON q.project_id = $1 \
       AND q.performed_at >= to_char(last - ($2::int - 1), 'YYYY-MM-DD') || 'T00:00:00+00:00' \
       AND q.performed_at < to_char(last + 1, 'YYYY-MM-DD') || 'T00:00:00+00:00' \
       AND ($4::text IS NULL OR q.itp_item_id IN (SELECT i.id FROM oe_qms_itp_item i \
            JOIN oe_qms_itp_plan p ON p.id = i.itp_plan_id WHERE p.project_id = $1 AND p.work_type = $4)) \
     GROUP BY back, last ORDER BY back DESC";

async fn fpy_trend_report(ctx: Ctx, _: Principal) -> Outcome {
    let project = ask::required(ask::id(&ctx, "project_id")?)?;
    let number = |name, most, default| {
        let asked = ask::whole(&ctx, name, 1, most)?.unwrap_or(default);
        i32::try_from(asked).map_err(|_| Stop::Forward("a number out of range"))
    };
    let (period_days, periods) = (number("period_days", 90, 7)?, number("periods", 52, 12)?);
    let work_type = ask::text(&ctx, "work_type", 0, 100)?;
    // Python answers without any period when no plan is of the kind asked for.
    let planned: bool = sqlx::query_scalar(
        "SELECT $2::text IS NULL OR EXISTS (SELECT 1 FROM oe_qms_itp_plan WHERE project_id = $1 AND work_type = $2)",
    )
    .bind(project)
    .bind(work_type)
    .fetch_one(&ctx.pool)
    .await?;
    let mut buckets = Vec::new();
    if planned {
        let rows: Vec<(String, String, i64, i64)> = sqlx::query_as(PERIODS)
            .bind(project)
            .bind(period_days)
            .bind(periods)
            .bind(work_type)
            .fetch_all(&ctx.pool)
            .await?;
        for (period_start, period_end, total, passed) in rows {
            buckets.push(Bucket {
                period_start,
                period_end,
                inspections_total: total,
                inspections_passed_first_time: passed,
                first_pass_yield: share(passed, total)?,
            });
        }
    }
    Reply::json(&Trend { project_id: project, work_type, period_days, buckets })
}

// Non-conformances.

const NCR_STATES: &[&str] = &["open", "action_pending", "verifying", "closed", "cancelled"];

#[derive(Serialize, sqlx::FromRow)]
struct Ncr {
    id: Id,
    project_id: Id,
    raised_by: Option<Id>,
    raised_at: Option<Stamp>,
    title: String,
    description: String,
    severity: String,
    root_cause: Option<String>,
    status: String,
    cost_impact_currency: String,
    cost_impact_amount: Option<Money>,
    linked_variation_id: Option<Id>,
    linked_inspection_id: Option<Id>,
    created_at: String,
    updated_at: String,
}

macro_rules! ncr_columns {
    () => {
        concat!(
            "t.id, t.project_id, t.raised_by, t.raised_at, t.title, t.description, t.severity, t.root_cause, ",
            "t.status, t.cost_impact_currency, t.cost_impact_amount, t.linked_variation_id, ",
            "t.linked_inspection_id, ",
            times!()
        )
    };
}

macro_rules! ncr_where {
    () => {
        " FROM oe_qms_ncr t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) \
         AND ($3::text IS NULL OR t.severity = $3)"
    };
}

const NCR_COUNT: &str = concat!("SELECT count(*)", ncr_where!());
const NCRS: &str = concat!("SELECT ", ncr_columns!(), ncr_where!(), " ORDER BY t.created_at DESC LIMIT $4 OFFSET $5");
const NCR: &str = concat!("SELECT ", ncr_columns!(), " FROM oe_qms_ncr t WHERE t.id = $1");
const NCR_PROJECT: &str = "SELECT project_id FROM oe_qms_ncr WHERE id = $1";

fn ncr_query(ctx: &Ctx) -> Result<(Paged<'_>, Option<&str>), Stop> {
    Ok((Paged::read(ctx, NCR_STATES)?, ask::one_of(ctx, "severity", &["minor", "major", "critical"])?))
}

async fn list_ncrs(ctx: Ctx, _: Principal) -> Outcome {
    let (asked, severity) = ncr_query(&ctx)?;
    register::<Ncr>(&ctx, &asked, Some(severity), NCR_COUNT, NCRS).await
}

async fn get_ncr(ctx: Ctx, user: Principal) -> Outcome {
    let row: Ncr = one(&ctx, NCR, ctx.id("ncr_id")?).await?;
    open(&ctx, &user, &row.project_id.0).await?;
    Reply::json(&row)
}

#[derive(Serialize, sqlx::FromRow)]
struct Action {
    id: Id,
    ncr_id: Id,
    description: String,
    responsible_user_id: Option<Id>,
    due_date: Option<Stamp>,
    status: String,
    verification_method: Option<String>,
    verified_by: Option<Id>,
    verified_at: Option<Stamp>,
    completed_at: Option<Stamp>,
    created_at: String,
    updated_at: String,
}

macro_rules! action_columns {
    () => {
        concat!(
            "SELECT t.id, t.ncr_id, t.description, t.responsible_user_id, t.due_date, t.status, ",
            "t.verification_method, t.verified_by, t.verified_at, t.completed_at, ",
            times!(),
            " FROM oe_qms_ncr_action t "
        )
    };
}

const ACTIONS: &str = concat!(action_columns!(), "WHERE t.ncr_id = $1 ORDER BY t.created_at");
const ACTION: &str = concat!(action_columns!(), "WHERE t.id = $1");

async fn list_ncr_actions(ctx: Ctx, user: Principal) -> Outcome {
    let ncr = owner(&ctx, &user, NCR_PROJECT, "ncr_id").await?;
    Reply::json(&whole::<Action>(many(&ctx, ACTIONS, &ncr).await?))
}

// Punch items and audits.

const PUNCH_STATES: &[&str] = &["open", "assigned", "in_progress", "ready_for_inspection", "closed", "rejected"];
const AUDIT_STATES: &[&str] = &["planned", "in_progress", "completed", "closed"];

#[derive(Serialize, sqlx::FromRow)]
struct PunchItem {
    id: Id,
    project_id: Id,
    raised_at: Option<Stamp>,
    raised_by: Option<Id>,
    title: String,
    description: Option<String>,
    room_ref: Option<String>,
    drawing_ref: Option<String>,
    bim_element_ref: Option<String>,
    status: String,
    severity: String,
    assigned_to: Option<Id>,
    due_date: Option<Stamp>,
    closed_at: Option<Stamp>,
    photos_json: Stored<Vec<Record>>,
    source: String,
    category: Option<String>,
    created_at: String,
    updated_at: String,
}

macro_rules! punch_columns {
    () => {
        concat!(
            "t.id, t.project_id, t.raised_at, t.raised_by, t.title, t.description, t.room_ref, t.drawing_ref, ",
            "t.bim_element_ref, t.status, t.severity, t.assigned_to, t.due_date, t.closed_at, ",
            "t.photos_json::text AS photos_json, t.source, t.category, ",
            times!()
        )
    };
}

const PUNCH: (&str, &str) = register_sql!(punch_columns!(), "oe_qms_punch_item");
const PUNCH_ITEM: &str = concat!("SELECT ", punch_columns!(), " FROM oe_qms_punch_item t WHERE t.id = $1");

async fn list_punch_items(ctx: Ctx, _: Principal) -> Outcome {
    let asked = Paged::read(&ctx, PUNCH_STATES)?;
    register::<PunchItem>(&ctx, &asked, None, PUNCH.0, PUNCH.1).await
}

#[derive(Serialize, sqlx::FromRow)]
struct Audit {
    id: Id,
    project_id: Id,
    audit_type: String,
    planned_date: Option<Stamp>,
    performed_at: Option<Stamp>,
    auditor_user_id: Option<Id>,
    audit_scope: Option<String>,
    standard_ref: Option<String>,
    status: String,
    overall_rating: Option<i32>,
    created_at: String,
    updated_at: String,
}

macro_rules! audit_columns {
    () => {
        concat!(
            "t.id, t.project_id, t.audit_type, t.planned_date, t.performed_at, t.auditor_user_id, t.audit_scope, ",
            "t.standard_ref, t.status, t.overall_rating, ",
            times!()
        )
    };
}

const AUDITS: (&str, &str) = register_sql!(audit_columns!(), "oe_qms_audit");
const AUDIT: &str = concat!("SELECT ", audit_columns!(), " FROM oe_qms_audit t WHERE t.id = $1");

#[derive(Serialize, sqlx::FromRow)]
struct AuditFinding {
    id: Id,
    audit_id: Id,
    finding_type: String,
    description: String,
    clause_ref: Option<String>,
    corrective_action_required: Option<String>,
    status: String,
    due_date: Option<Stamp>,
    closed_at: Option<Stamp>,
    created_at: String,
    updated_at: String,
}

const AUDIT_FINDING: &str = concat!(
    "SELECT t.id, t.audit_id, t.finding_type, t.description, t.clause_ref, t.corrective_action_required, t.status, ",
    "t.due_date, t.closed_at, ",
    times!(),
    " FROM oe_qms_audit_finding t WHERE t.id = $1"
);

async fn list_audits(ctx: Ctx, _: Principal) -> Outcome {
    let asked = Paged::read(&ctx, AUDIT_STATES)?;
    register::<Audit>(&ctx, &asked, None, AUDITS.0, AUDITS.1).await
}

// Calibrations.

const CALIBRATIONS: &str = concat!(
    "SELECT ",
    calibration_read!(),
    "FROM oe_qms_calibration t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.instrument_type = $2) ",
    "AND ($3::text IS NULL OR t.status = $3) ORDER BY t.valid_until LIMIT $4 OFFSET $5"
);
const CALIBRATION: &str = concat!("SELECT ", calibration_read!(), "FROM oe_qms_calibration t WHERE t.id = $1");

async fn list_calibrations(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?;
    let kind = ask::text(&ctx, "instrument_type", 0, 100)?.filter(|value| !value.is_empty());
    let status = ask::one_of(&ctx, "status", &["valid", "expired", "withdrawn"])?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(100);
    let project = ask::required(project)?;
    open(&ctx, &user, project).await?;
    let rows: Vec<CalibrationRead> = sqlx::query_as(CALIBRATIONS)
        .bind(project)
        .bind(kind)
        .bind(status)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_calibration(ctx: Ctx, user: Principal) -> Outcome {
    let row: CalibrationRead = one(&ctx, CALIBRATION, ctx.id("cal_id")?).await?;
    if let Some(project) = &row.project_id {
        open(&ctx, &user, &project.0).await?;
    }
    Reply::json(&row)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stored_times() {
        for (stored, written) in [
            ("2026-05-06T07:08:09.001200+00:00", "2026-05-06T07:08:09.001200Z"),
            ("2026-05-06T07:08:09+00:00", "2026-05-06T07:08:09Z"),
            ("2026-05-06T07:08:09.5Z", "2026-05-06T07:08:09.500000Z"),
            ("2026-05-06T07:08:09.000000", "2026-05-06T07:08:09"),
        ] {
            assert_eq!(stamp(stored).as_deref(), Some(written), "{stored}");
        }
        for other in ["", "2026-05-06", "2026-13-06T07:08:09", "2026-05-06 07:08:09", "2026-05-06T24:00:00"] {
            assert_eq!(stamp(other), None, "{other}");
        }
    }

    #[test]
    fn gates() {
        let row = |point: &str, scheduled, passed, released| Gate {
            plan: String::new(),
            name: "A".into(),
            point: point.into(),
            scheduled,
            passed,
            failed: 0,
            released,
        };
        assert_eq!(gate(&row("review", 0, 0, false)), (false, true, None));
        assert_eq!(gate(&row("witness", 1, 1, false)), (true, true, None));
        assert_eq!(gate(&row("hold", 1, 1, true)), (true, true, None));
        assert!(!gate(&row("hold", 1, 1, false)).1);
    }
}
