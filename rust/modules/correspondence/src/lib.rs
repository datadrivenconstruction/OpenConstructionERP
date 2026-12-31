//! Correspondence: the register of a project and one entry.

mod files;
mod rules;
mod write;

use http::StatusCode;
use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State, Stop,
    json::{record, texts},
    moment, projects,
    text::{day, id},
};
use serde::Serialize;
use serde_json::{Map, Value};
use time::{Date, OffsetDateTime};

#[must_use]
pub fn module() -> Module {
    let permission = Some("correspondence.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project the entry belongs to" };
    let module = Module::new("correspondence")
        .get("list", "/api/v1/correspondence/", of_project, State::On, list)
        .reading(|ctx| Filter::read(ctx).map(drop))
        .get("detail", "/api/v1/correspondence/{correspondence_id}", by_id, State::On, detail);
    let change =
        Access::NoProject { permission: Some("correspondence.update"), reason: "the handler checks the project" };
    let attachments = "/api/v1/correspondence/{correspondence_id}/attachments/";
    let module = module
        .download(
            "attachment",
            "/api/v1/correspondence/{correspondence_id}/attachments/{index}",
            by_id,
            State::On,
            files::download,
        )
        .upload("attach", attachments, change, State::On, "file", files::MOST, files::upload);
    write::declare(module)
}

#[derive(sqlx::FromRow)]
struct Row {
    id: String,
    project_id: String,
    reference_number: String,
    direction: String,
    subject: String,
    from_contact_id: Option<String>,
    to_contact_ids: String,
    date_sent: Option<String>,
    date_received: Option<String>,
    correspondence_type: String,
    linked_document_ids: String,
    linked_transmittal_id: Option<String>,
    linked_rfi_id: Option<String>,
    status: String,
    response_required_by: Option<String>,
    contract_clause_ref: Option<String>,
    notes: Option<String>,
    created_by: Option<String>,
    attachments: String,
    metadata: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Entry {
    id: String,
    project_id: String,
    reference_number: String,
    direction: String,
    subject: String,
    from_contact_id: Option<String>,
    to_contact_ids: Vec<String>,
    date_sent: Option<String>,
    date_received: Option<String>,
    correspondence_type: String,
    linked_document_ids: Vec<String>,
    linked_transmittal_id: Option<String>,
    linked_rfi_id: Option<String>,
    status: String,
    response_required_by: Option<String>,
    contract_clause_ref: Option<String>,
    is_overdue: bool,
    days_until_due: Option<i64>,
    notes: Option<String>,
    created_by: Option<String>,
    attachments: Vec<String>,
    metadata: Map<String, Value>,
    created_at: String,
    updated_at: String,
}

/// Days until the deadline, below zero once it has passed. Nothing for a text without digits;
/// Python reads more ways to write a date than `YYYY-MM-DD`, so any other is left to it.
fn days_until(text: &str, today: Date) -> Result<Option<i64>, Stop> {
    if !text.bytes().any(|b| b.is_ascii_digit()) {
        return Ok(None);
    }
    let day = day(text).ok_or(Stop::Forward("a deadline written in another way"))?;
    Ok(Some((day - today).whole_days()))
}

impl Entry {
    fn new(row: Row, today: Date) -> Result<Self, Stop> {
        let days_until_due = row.response_required_by.as_deref().map_or(Ok(None), |due| days_until(due, today))?;
        Ok(Self {
            id: id(row.id)?,
            project_id: id(row.project_id)?,
            reference_number: row.reference_number,
            direction: row.direction,
            subject: row.subject,
            from_contact_id: row.from_contact_id,
            to_contact_ids: texts(&row.to_contact_ids)?,
            date_sent: row.date_sent,
            date_received: row.date_received,
            correspondence_type: row.correspondence_type,
            linked_document_ids: texts(&row.linked_document_ids)?,
            linked_transmittal_id: row.linked_transmittal_id,
            linked_rfi_id: row.linked_rfi_id,
            is_overdue: matches!(row.status.as_str(), "open" | "awaiting_response")
                && days_until_due.is_some_and(|days| days < 0),
            status: if row.status.is_empty() { "open".into() } else { row.status },
            response_required_by: row.response_required_by,
            contract_clause_ref: row.contract_clause_ref,
            days_until_due,
            notes: row.notes,
            created_by: row.created_by,
            attachments: texts(&row.attachments)?,
            metadata: record(&row.metadata)?,
            created_at: row.created_at,
            updated_at: row.updated_at,
        })
    }
}

macro_rules! rows {
    ($rest:expr) => {
        concat!(
            "SELECT c.id, c.project_id, c.reference_number, c.direction, c.subject, c.from_contact_id, ",
            "c.to_contact_ids::text AS to_contact_ids, c.date_sent, c.date_received, c.correspondence_type, ",
            "c.linked_document_ids::text AS linked_document_ids, c.linked_transmittal_id, c.linked_rfi_id, c.status, ",
            "c.response_required_by, c.contract_clause_ref, c.notes, c.created_by, ",
            "c.attachments::text AS attachments, c.metadata::text AS metadata, ",
            moment!("c.created_at"),
            " AS created_at, ",
            moment!("c.updated_at"),
            " AS updated_at FROM oe_correspondence_correspondence c WHERE ",
            $rest
        )
    };
}

macro_rules! wanted {
    () => {
        "c.project_id = $1 AND ($2::text IS NULL OR c.direction = $2) \
         AND ($3::text IS NULL OR c.correspondence_type = $3) AND ($4::text IS NULL OR c.status = $4)"
    };
}

const COUNT: &str = concat!("SELECT count(*) FROM oe_correspondence_correspondence c WHERE ", wanted!());
const ROWS: &str = rows!(concat!(wanted!(), " ORDER BY c.created_at DESC LIMIT $5 OFFSET $6"));
const ONE: &str = rows!("c.id = $1");
const ONE_LOCKED: &str = rows!("c.id = $1 FOR UPDATE");

struct Filter<'a> {
    page: PageQuery,
    direction: Option<&'a str>,
    kind: Option<&'a str>,
    status: Option<&'a str>,
}

impl<'a> Filter<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let status = ctx.query("status");
        if status.is_some_and(|status| !matches!(status, "open" | "awaiting_response" | "responded" | "closed")) {
            return Err(Stop::Forward("a filter that Python may refuse"));
        }
        Ok(Self {
            page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?,
            direction: ctx.query("direction"),
            kind: ctx.query("type"),
            status,
        })
    }
}

/// Python writes the offset before the limit here.
#[derive(Serialize)]
struct Page {
    items: Vec<Entry>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let filter = Filter::read(&ctx)?;
    let total: i64 = sqlx::query_scalar(COUNT)
        .bind(project)
        .bind(filter.direction)
        .bind(filter.kind)
        .bind(filter.status)
        .fetch_one(&ctx.pool)
        .await?;
    let rows: Vec<Row> = sqlx::query_as(ROWS)
        .bind(project)
        .bind(filter.direction)
        .bind(filter.kind)
        .bind(filter.status)
        .bind(filter.page.limit)
        .bind(filter.page.offset)
        .fetch_all(&ctx.pool)
        .await?;
    let today = OffsetDateTime::now_utc().date();
    let items = rows.into_iter().map(|row| Entry::new(row, today)).collect::<Result<_, _>>()?;
    Reply::json(&Page { items, total, offset: filter.page.offset, limit: filter.page.limit })
}

async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Row> = sqlx::query_as(ONE).bind(ctx.id("correspondence_id")?).fetch_optional(&ctx.pool).await?;
    let row = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Correspondence not found"))?;
    projects::check(&ctx.pool, &row.project_id, &user, Rule::Shared).await?;
    Reply::json(&Entry::new(row, OffsetDateTime::now_utc().date())?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn deadlines() {
        let today = day("2026-03-01").unwrap();
        for (text, days) in [("2026-02-28", Some(-1)), ("2026-03-01", Some(0)), ("2026-04-01", Some(31)), ("", None)] {
            assert_eq!(days_until(text, today).unwrap(), days, "{text}");
        }
        for other in ["2026-02-30", "20260301", "2026-03-01T10:00:00", " 2026-03-01", "0000-01-01", "1 March"] {
            assert!(days_until(other, today).is_err(), "{other}");
        }
    }
}
