//! Requests for information: the register of a project, one request and the totals.

mod approval;
mod clock;
mod generated;
mod one;
mod presets;
mod stats;
mod types;
mod write;

use http::{Method, StatusCode};
use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State, Stop,
    json::{record, texts},
    moment, projects,
    text::{guid, id, is_id, search},
};
use serde::Serialize;
use serde_json::{Map, Value};
use time::OffsetDateTime;

#[must_use]
pub fn module() -> Module {
    let permission = Some("rfi.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project the request belongs to" };
    let writing = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the projects of the records",
    };
    one::routes(generated::declare(Module::new("rfi")))
        .get("list_request_types", "/api/v1/rfi/types/", of_project, State::On, types::list)
        .shipped("list_request_type_presets", "/api/v1/rfi/types/presets/", Access::Permission("rfi.read"))
        .write(
            "delete_type",
            Method::DELETE,
            "/api/v1/rfi/types/{type_id}",
            writing("rfi.types.manage"),
            State::On,
            write::delete_type,
        )
        .write(
            "load_request_type_preset",
            Method::POST,
            "/api/v1/rfi/types/presets/{preset_code}/load/",
            Access::NoProject {
                permission: Some("rfi.types.manage"),
                reason: "the handler checks the project the query names",
            },
            State::On,
            presets::load,
        )
        .write_body(
            "respond_to_rfi",
            Method::POST,
            "/api/v1/rfi/{rfi_id}/respond/",
            writing("rfi.respond"),
            State::On,
            write::respond,
        )
        .write_body(
            "delete_many",
            Method::POST,
            "/api/v1/rfi/batch/delete/",
            writing("rfi.delete"),
            State::On,
            write::delete_many,
        )
        .write_body(
            "move_many",
            Method::PATCH,
            "/api/v1/rfi/batch/status/",
            writing("rfi.update"),
            State::On,
            write::move_many,
        )
        .get("list", "/api/v1/rfi/", of_project, State::On, list)
        .reading(|ctx| Filter::read(ctx).map(drop))
        .get("stats", "/api/v1/rfi/stats/", of_project, State::On, stats::stats)
        .get("detail", "/api/v1/rfi/{rfi_id}", by_id, State::On, detail)
        .get("get_rfi_approval", "/api/v1/rfi/{rfi_id}/route/", by_id, State::On, approval::latest)
}

async fn get_rfi_activity(ctx: Ctx, user: Principal) -> Outcome {
    const SQL: &str = concat!(
        "SELECT ",
        generated::rfiactivity_entry!(),
        "FROM oe_activity_log t WHERE t.entity_type = 'rfi' AND t.entity_id = $1 \
         ORDER BY t.created_at LIMIT $2 OFFSET $3"
    );
    let asked = generated::GetRfiActivity::read(&ctx)?;
    let id = ctx.id("rfi_id")?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_rfi_rfi WHERE id = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await?;
    let project = project.ok_or(Stop::Forward("no such request, which Python says"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let total: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_activity_log WHERE entity_type = 'rfi' AND entity_id = $1")
            .bind(id)
            .fetch_one(&ctx.pool)
            .await?;
    let items: Vec<generated::RFIActivityEntry> = sqlx::query_as(SQL)
        .bind(id)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(oe_core::stored::failed)?;
    Reply::json(&generated::RFIActivityListResponse { items, total, offset: asked.offset, limit: asked.limit })
}

/// The type of a request that names none.
const DEFAULT_TYPE: &str = "RFI";

#[derive(sqlx::FromRow)]
struct Row {
    id: String,
    project_id: String,
    rfi_number: String,
    request_type: String,
    subject: String,
    question: String,
    raised_by: String,
    assigned_to: Option<String>,
    status: String,
    ball_in_court: Option<String>,
    official_response: Option<String>,
    responded_by: Option<String>,
    responded_at: Option<String>,
    cost_impact: bool,
    cost_impact_value: Option<String>,
    schedule_impact: bool,
    schedule_impact_days: Option<i32>,
    date_required: Option<String>,
    response_due_date: Option<String>,
    linked_drawing_ids: String,
    attachments: String,
    change_order_id: Option<String>,
    document_id: Option<String>,
    file_version_id: Option<String>,
    created_by: Option<String>,
    priority: Option<String>,
    discipline: Option<String>,
    location_anchor: Option<String>,
    metadata: String,
    created: OffsetDateTime,
    created_at: String,
    updated_at: String,
    location_id: Option<String>,
}

#[derive(Serialize)]
struct Request {
    id: String,
    project_id: String,
    rfi_number: String,
    request_type: String,
    subject: String,
    question: String,
    raised_by: String,
    assigned_to: Option<String>,
    status: String,
    ball_in_court: Option<String>,
    official_response: Option<String>,
    responded_by: Option<String>,
    responded_at: Option<String>,
    cost_impact: bool,
    cost_impact_value: Option<String>,
    schedule_impact: bool,
    schedule_impact_days: Option<i32>,
    date_required: Option<String>,
    response_due_date: Option<String>,
    linked_drawing_ids: Vec<String>,
    attachments: Vec<String>,
    change_order_id: Option<String>,
    document_id: Option<String>,
    file_version_id: Option<String>,
    created_by: Option<String>,
    priority: Option<String>,
    discipline: Option<String>,
    location_anchor: Option<Map<String, Value>>,
    metadata: Map<String, Value>,
    created_at: String,
    updated_at: String,
    is_overdue: bool,
    days_open: i64,
    location_id: Option<String>,
}

/// Whether the deadline of a request that waits for its answer has passed.
fn overdue(status: &str, due: Option<&str>, now: OffsetDateTime) -> Result<bool, Stop> {
    match due {
        Some(due) if matches!(status, "draft" | "open") => clock::is_past_due(due, now),
        _ => Ok(false),
    }
}

/// When a request was answered, if it was and says so.
fn answered(status: &str, responded_at: Option<&str>) -> Result<Option<OffsetDateTime>, Stop> {
    match responded_at {
        Some(at) if matches!(status, "answered" | "closed") => clock::moment(at),
        _ => Ok(None),
    }
}

const DAY: i128 = 86_400_000_000;

/// Whole days from the creation to the answer, or until now.
fn days_open(row: &Row, now: OffsetDateTime) -> Result<i64, Stop> {
    let end = answered(&row.status, row.responded_at.as_deref())?.unwrap_or(now);
    let days = (end - row.created).whole_microseconds().div_euclid(DAY).max(0);
    i64::try_from(days).map_err(|_| Stop::Forward("a request of another age"))
}

impl Request {
    fn new(row: Row, now: OffsetDateTime) -> Result<Self, Stop> {
        let known = |value: Option<String>| value.filter(|value| !value.is_empty()).map(guid).transpose();
        Ok(Self {
            days_open: days_open(&row, now)?,
            is_overdue: overdue(&row.status, row.response_due_date.as_deref(), now)?,
            id: id(row.id)?,
            project_id: id(row.project_id)?,
            rfi_number: row.rfi_number,
            request_type: if row.request_type.is_empty() { DEFAULT_TYPE.into() } else { row.request_type },
            subject: row.subject,
            question: row.question,
            raised_by: id(row.raised_by)?,
            assigned_to: known(row.assigned_to)?,
            status: row.status,
            ball_in_court: known(row.ball_in_court)?,
            official_response: row.official_response,
            responded_by: known(row.responded_by)?,
            responded_at: row.responded_at,
            cost_impact: row.cost_impact,
            cost_impact_value: row.cost_impact_value,
            schedule_impact: row.schedule_impact,
            schedule_impact_days: row.schedule_impact_days,
            date_required: row.date_required,
            response_due_date: row.response_due_date,
            linked_drawing_ids: texts(&row.linked_drawing_ids)?,
            attachments: texts(&row.attachments)?,
            change_order_id: row.change_order_id,
            document_id: row.document_id,
            file_version_id: row.file_version_id.map(id).transpose()?,
            created_by: row.created_by,
            priority: row.priority,
            discipline: row.discipline,
            location_anchor: row.location_anchor.filter(|text| text != "null").as_deref().map(record).transpose()?,
            metadata: record(&row.metadata)?,
            created_at: row.created_at,
            updated_at: row.updated_at,
            location_id: row.location_id.map(id).transpose()?,
        })
    }
}

macro_rules! rows {
    ($rest:expr) => {
        concat!(
            "SELECT r.id, r.project_id, r.rfi_number, r.request_type, r.subject, r.question, r.raised_by, ",
            "r.assigned_to, r.status, r.ball_in_court, r.official_response, r.responded_by, r.responded_at, ",
            "r.cost_impact, r.cost_impact_value, r.schedule_impact, r.schedule_impact_days, r.date_required, ",
            "r.response_due_date, r.linked_drawing_ids::text AS linked_drawing_ids, ",
            "r.attachments::text AS attachments, r.change_order_id, r.document_id, r.file_version_id, r.created_by, ",
            "r.priority, r.discipline, r.location_anchor::text AS location_anchor, r.metadata::text AS metadata, ",
            "r.created_at AS created, ",
            moment!("r.created_at"),
            " AS created_at, ",
            moment!("r.updated_at"),
            " AS updated_at, r.location_id FROM oe_rfi_rfi r WHERE ",
            $rest
        )
    };
}

macro_rules! wanted {
    () => {
        "r.project_id = $1 AND ($2::text IS NULL OR r.status = $2) AND ($3::text IS NULL OR r.request_type = $3) \
         AND ($4::text IS NULL OR r.location_id = $4) \
         AND ($5::text IS NULL OR r.subject ILIKE $5 OR r.question ILIKE $5 OR r.official_response ILIKE $5 \
              OR r.rfi_number ILIKE $5)"
    };
}

const COUNT: &str = concat!("SELECT count(*) FROM oe_rfi_rfi r WHERE ", wanted!());
const ROWS: &str = rows!(concat!(wanted!(), " ORDER BY r.created_at DESC LIMIT $6 OFFSET $7"));
const ONE: &str = rows!("r.id = $1");

struct Filter<'a> {
    page: PageQuery,
    status: Option<&'a str>,
    request_type: Option<String>,
    location_id: Option<&'a str>,
    search: Option<String>,
}

impl<'a> Filter<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let status = ctx.query("status");
        let location_id = ctx.query("location_id");
        if status.is_some_and(|status| !matches!(status, "draft" | "open" | "answered" | "closed" | "void"))
            || location_id.is_some_and(|location| !is_id(location))
            || ctx.query("request_type").is_some_and(|code| !is_code(code))
        {
            return Err(Stop::Forward("a filter that Python may refuse"));
        }
        Ok(Self {
            page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?,
            status,
            request_type: ctx.query("request_type").map(str::to_ascii_uppercase),
            location_id,
            search: search(ctx.query("search"))?,
        })
    }
}

fn is_code(text: &str) -> bool {
    text.len() <= 32
        && text.starts_with(|c: char| c.is_ascii_alphabetic())
        && text.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
}

/// Python writes the offset before the limit here.
#[derive(Serialize)]
struct Page {
    items: Vec<Request>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let filter = Filter::read(&ctx)?;
    let total: i64 = sqlx::query_scalar(COUNT)
        .bind(project)
        .bind(filter.status)
        .bind(&filter.request_type)
        .bind(filter.location_id)
        .bind(&filter.search)
        .fetch_one(&ctx.pool)
        .await?;
    let rows: Vec<Row> = sqlx::query_as(ROWS)
        .bind(project)
        .bind(filter.status)
        .bind(&filter.request_type)
        .bind(filter.location_id)
        .bind(&filter.search)
        .bind(filter.page.limit)
        .bind(filter.page.offset)
        .fetch_all(&ctx.pool)
        .await?;
    let now = OffsetDateTime::now_utc();
    let items = rows.into_iter().map(|row| Request::new(row, now)).collect::<Result<_, _>>()?;
    Reply::json(&Page { items, total, offset: filter.page.offset, limit: filter.page.limit })
}

async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Row> = sqlx::query_as(ONE).bind(ctx.id("rfi_id")?).fetch_optional(&ctx.pool).await?;
    let row = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "RFI not found"))?;
    projects::check(&ctx.pool, &row.project_id, &user, Rule::Shared).await?;
    Reply::json(&Request::new(row, OffsetDateTime::now_utc())?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn codes() {
        assert!(is_code("RFI") && is_code("t_1") && is_code(&"A".repeat(32)));
        for bad in ["", "1A", "_A", "A-B", "\u{dc}", &"A".repeat(33)] {
            assert!(!is_code(bad), "{bad}");
        }
    }

    #[test]
    fn only_waiting_requests_are_late() {
        let now = OffsetDateTime::now_utc();
        let old = Some("2020-01-01");
        assert!(overdue("open", old, now).unwrap() && overdue("draft", old, now).unwrap());
        assert!(!overdue("answered", old, now).unwrap() && !overdue("open", None, now).unwrap());
        assert!(answered("open", old).unwrap().is_none() && answered("closed", old).unwrap().is_some());
    }
}
