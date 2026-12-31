//! Submittals: the register of a project and one submittal, with what follows from their dates today.

mod one;
mod summary;
mod tracking;
mod validate;
mod write;

use std::collections::HashMap;

use http::StatusCode;
use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State, Stop, ask, moment, party,
    projects,
    stored::{Id, Record, Stored, failed},
    text::{guid, is_id, py_strip},
};
use serde::Serialize;
use serde_json::Value;
use time::{Date, OffsetDateTime};
use tracking::{Facts, Tracking};

#[must_use]
pub fn module() -> Module {
    let permission = Some("submittals.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project the submittal belongs to" };
    let reads = Module::new("submittals")
        .get("list", "/api/v1/submittals/", of_project, State::On, list)
        .reading(|ctx| Filter::read(ctx).map(drop))
        .get("detail", "/api/v1/submittals/{submittal_id}", by_id, State::On, detail)
        .get("summary", "/api/v1/submittals/summary/", of_project, State::On, register_summary)
        .get("attachments", "/api/v1/submittals/{submittal_id}/attachments/", by_id, State::On, attachments)
        .get("validate", "/api/v1/submittals/{submittal_id}/validate/", by_id, State::On, validate::report);
    one::declare(write::declare(reads))
}

async fn register_summary(ctx: Ctx, _: Principal) -> Outcome {
    let today = OffsetDateTime::now_utc().date();
    Reply::json(&summary::read(&ctx.pool, ctx.project()?, today, EVERY_ROW).await?)
}

/// A file linked to a submittal, as its metadata keeps it.
#[derive(Serialize)]
struct Attachment {
    document_id: String,
    label: String,
    added_by: String,
    added_at: String,
    downloadable: bool,
    size_bytes: Option<i64>,
}

/// The entries Python lists, or none of them when one is of a shape it would rewrite.
fn attached(metadata: &Record) -> Result<Vec<Attachment>, Stop> {
    const UNSURE: Stop = Stop::Forward("an attachment of another shape");
    let Some(Value::Array(entries)) = metadata.get("attachments") else { return Ok(Vec::new()) };
    let text = |entry: &Record, key: &str| match entry.get(key) {
        None => Ok(String::new()),
        Some(Value::String(text)) => Ok(text.clone()),
        Some(_) => Err(UNSURE),
    };
    entries
        .iter()
        .filter_map(Value::as_object)
        .map(|entry| {
            let document_id = text(entry, "document_id")?;
            if !is_id(&document_id) {
                return Err(UNSURE);
            }
            let size_bytes = match entry.get("size_bytes") {
                Some(Value::Bool(_)) => return Err(UNSURE),
                Some(Value::Number(number)) if !number.is_f64() => Some(number.as_i64().ok_or(UNSURE)?),
                _ => None,
            };
            let downloadable = match entry.get("path") {
                None | Some(Value::Null) => false,
                Some(Value::String(path)) => !path.is_empty(),
                Some(_) => return Err(UNSURE),
            };
            Ok(Attachment {
                document_id,
                label: text(entry, "label")?,
                added_by: text(entry, "added_by")?,
                added_at: text(entry, "added_at")?,
                downloadable,
                size_bytes,
            })
        })
        .collect()
}

async fn attachments(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<(String, Stored<Record>)> = sqlx::query_as(
        "SELECT project_id, COALESCE(NULLIF(metadata::text, 'null'), '{}') FROM oe_submittals_submittal \
         WHERE id = $1",
    )
    .bind(ctx.id("submittal_id")?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let (project, metadata) = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Submittal not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    Reply::json(&attached(&metadata.0)?)
}

const TYPES: [&str; 9] = [
    "shop_drawing",
    "product_data",
    "sample",
    "mock_up",
    "test_report",
    "calculation",
    "method_statement",
    "certificate",
    "warranty",
];
/// What Python reads at most when it has to look at every row.
const EVERY_ROW: i64 = 50_000;

macro_rules! ordered {
    ($order:expr) => {
        concat!(
            "SELECT s.id, s.status, s.date_submitted, s.review_outcome, s.review_period_days, ",
            "s.required_on_site_date, s.lead_time_weeks FROM oe_submittals_submittal s ",
            "WHERE s.project_id = $1 AND ($2::text IS NULL OR s.status = $2) ",
            "AND ($3::text IS NULL OR s.submittal_type = $3) AND ($4::text IS NULL OR s.discipline = $4) ",
            "AND ($5::text IS NULL OR s.review_outcome = $5 OR (s.review_outcome IS NULL AND s.status = $5)) ",
            "AND ($6::text IS NULL OR s.review_code = $6) AND ($7::bool IS NULL OR s.long_lead = $7) ",
            "ORDER BY s.",
            $order,
            " NULLS LAST, s.id LIMIT $8 OFFSET $9"
        )
    };
}

/// A sort name with the query that goes down and the one that goes up.
macro_rules! sorts {
    ($($column:literal),+) => {
        [$(($column, ordered!(concat!($column, " DESC")), ordered!(concat!($column, " ASC")))),+]
    };
}

static SORTS: [(&str, &str, &str); 13] = sorts![
    "created_at",
    "submittal_number",
    "title",
    "submittal_type",
    "discipline",
    "status",
    "review_outcome",
    "manufacturer",
    "date_submitted",
    "date_required",
    "date_returned",
    "required_on_site_date",
    "lead_time_weeks"
];

macro_rules! rows {
    ($rest:literal) => {
        concat!(
            "SELECT s.id, s.project_id, s.submittal_number, s.title, s.spec_section, s.submittal_type, s.status, ",
            "NULLIF(s.ball_in_court, '') AS ball_in_court, s.current_revision, s.submitted_by_org, ",
            "NULLIF(s.reviewer_id, '') AS reviewer_id, NULLIF(s.approver_id, '') AS approver_id, ",
            "s.date_submitted, s.date_required, s.date_returned, ",
            "COALESCE(NULLIF(s.linked_boq_item_ids::text, 'null'), '[]') AS linked_boq_item_ids, s.created_by, ",
            "COALESCE(NULLIF(s.metadata::text, 'null'), '{}') AS metadata, s.discipline, s.manufacturer, ",
            "s.model_reference, s.country_of_origin, s.supplier, s.review_period_days, s.required_on_site_date, ",
            "s.long_lead, s.lead_time_weeks, ",
            "COALESCE(NULLIF(s.linked_drawing_ids::text, 'null'), '[]') AS linked_drawing_ids, ",
            "COALESCE(NULLIF(s.distribution_list::text, 'null'), '[]') AS distribution_list, ",
            "COALESCE(NULLIF(s.review_history::text, 'null'), '[]') AS review_history, s.review_outcome, ",
            "s.review_code, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM oe_submittals_submittal s WHERE ",
            $rest
        )
    };
}

const SOME: &str = rows!("s.id = ANY($1) ORDER BY array_position($1, s.id::text)");
const ONE: &str = rows!("s.id = $1");
const USERS: &str = "SELECT id, full_name, email FROM oe_users_user WHERE id = ANY($1)";

#[derive(Serialize, sqlx::FromRow)]
struct Submittal {
    id: Id,
    project_id: Id,
    submittal_number: String,
    title: String,
    spec_section: Option<String>,
    submittal_type: String,
    status: String,
    ball_in_court: Option<String>,
    #[sqlx(skip)]
    ball_in_court_name: Option<String>,
    current_revision: i32,
    submitted_by_org: Option<String>,
    reviewer_id: Option<String>,
    approver_id: Option<String>,
    date_submitted: Option<String>,
    date_required: Option<String>,
    date_returned: Option<String>,
    linked_boq_item_ids: Stored<Vec<String>>,
    created_by: Option<String>,
    metadata: Stored<Record>,
    /// These two are kept in the metadata.
    #[sqlx(skip)]
    description: Option<String>,
    #[sqlx(skip)]
    review_notes: Option<String>,
    discipline: Option<String>,
    manufacturer: Option<String>,
    model_reference: Option<String>,
    country_of_origin: Option<String>,
    supplier: Option<String>,
    #[sqlx(skip)]
    supplier_name: Option<String>,
    review_period_days: Option<i32>,
    required_on_site_date: Option<String>,
    long_lead: bool,
    lead_time_weeks: Option<i32>,
    linked_drawing_ids: Stored<Vec<String>>,
    distribution_list: Stored<Vec<String>>,
    #[sqlx(skip)]
    distribution_names: Vec<String>,
    review_history: Stored<Vec<Value>>,
    /// Stored, and replaced by what [`Tracking`] makes of them.
    #[serde(skip)]
    review_outcome: Option<String>,
    #[serde(skip)]
    review_code: Option<String>,
    #[sqlx(skip)]
    #[serde(flatten)]
    tracking: Tracking,
    created_at: String,
    updated_at: String,
}

#[derive(sqlx::FromRow)]
struct Brief {
    id: Id,
    status: String,
    date_submitted: Option<String>,
    review_outcome: Option<String>,
    review_period_days: Option<i32>,
    required_on_site_date: Option<String>,
    lead_time_weeks: Option<i32>,
}

impl Brief {
    /// Whether the review is overdue, and whether the approval comes too late for the site.
    fn late(&self, today: Date) -> Result<(bool, bool), Stop> {
        let tracking = Tracking::of(
            &Facts {
                status: &self.status,
                outcome: self.review_outcome.as_deref(),
                submitted: self.date_submitted.as_deref(),
                period: self.review_period_days,
                on_site: self.required_on_site_date.as_deref(),
                weeks: self.lead_time_weeks,
                ..Facts::default()
            },
            today,
        )?;
        Ok((tracking.review_overdue(), tracking.approval_late()))
    }
}

struct Filter<'a> {
    page: PageQuery,
    status: Option<&'a str>,
    kind: Option<&'a str>,
    discipline: Option<&'a str>,
    outcome: Option<&'a str>,
    code: Option<&'a str>,
    long_lead: Option<bool>,
    overdue: Option<bool>,
    late: Option<bool>,
    ordered: &'static str,
}

fn discipline(ctx: &Ctx) -> Result<Option<&str>, Stop> {
    let Some(text) = ask::text(ctx, "discipline", 1, 50)? else { return Ok(None) };
    let code = text.starts_with(|c: char| c.is_ascii_lowercase())
        && text.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_');
    if code { Ok(Some(text)) } else { Err(Stop::Forward("a discipline that Python refuses")) }
}

impl<'a> Filter<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let sort = match ctx.query("sort") {
            None => None,
            Some(name) => {
                let found = SORTS.iter().find(|sort| sort.0 == name);
                Some(found.ok_or(Stop::Forward("a sort name that Python refuses"))?)
            }
        };
        let ascending = ask::one_of(ctx, "order", &["asc", "desc"])? == Some("asc");
        Ok(Self {
            page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?,
            status: ctx.query("status"),
            kind: ask::one_of(ctx, "type", &TYPES)?,
            discipline: discipline(ctx)?,
            outcome: ask::one_of(ctx, "outcome", &tracking::OUTCOMES)?,
            code: ask::text(ctx, "review_code", 0, 20)?,
            long_lead: ask::flag(ctx, "long_lead")?,
            overdue: ask::flag(ctx, "review_overdue")?,
            late: ask::flag(ctx, "approval_late")?,
            // Without a sort name the direction is ignored.
            ordered: match sort {
                None => SORTS[0].1,
                Some(sort) if ascending => sort.2,
                Some(sort) => sort.1,
            },
        })
    }
}

/// The names behind the ids. A user reads differently here than in the shared lookup, which
/// serves the suppliers and wins where both know an id.
async fn names(ctx: &Ctx, rows: &[Submittal]) -> Result<HashMap<String, String>, Stop> {
    let mut wanted = Vec::new();
    for value in rows.iter().flat_map(|row| row.ball_in_court.iter().chain(&row.distribution_list.0)) {
        if is_id(value) {
            wanted.push(value.as_str());
        } else {
            guid(value.clone())?;
        }
    }
    let mut names = HashMap::new();
    if !wanted.is_empty() {
        let users: Vec<(String, Option<String>, Option<String>)> =
            sqlx::query_as(USERS).bind(wanted).fetch_all(&ctx.pool).await?;
        for (id, full_name, email) in users {
            let full_name = py_strip(full_name.as_deref().unwrap_or_default());
            let email = email.as_deref().unwrap_or_default().split('@').next().unwrap_or_default();
            let name = if full_name.is_empty() { email } else { full_name };
            if !name.is_empty() {
                names.insert(id, name.to_owned());
            }
        }
    }
    names.extend(party::names(&ctx.pool, rows.iter().filter_map(|row| row.supplier.as_deref())).await?);
    Ok(names)
}

fn note(metadata: &Record, key: &str) -> Result<Option<String>, Stop> {
    match metadata.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(Stop::Forward("a note that is no text")),
    }
}

async fn finished(ctx: &Ctx, mut rows: Vec<Submittal>, today: Date) -> Result<Vec<Submittal>, Stop> {
    let names = names(ctx, &rows).await?;
    for row in &mut rows {
        for id in [&mut row.ball_in_court, &mut row.reviewer_id, &mut row.approver_id] {
            *id = id.take().map(guid).transpose()?;
        }
        row.ball_in_court_name = row.ball_in_court.as_ref().and_then(|id| names.get(id).cloned());
        row.description = note(&row.metadata.0, "description")?;
        row.review_notes = note(&row.metadata.0, "review_notes")?;
        let supplier = py_strip(row.supplier.as_deref().unwrap_or_default());
        let typed = || (!supplier.is_empty() && !is_id(supplier)).then(|| supplier.to_owned());
        row.supplier_name = names.get(supplier).cloned().or_else(typed);
        row.distribution_names = row.distribution_list.0.iter().filter_map(|id| names.get(id).cloned()).collect();
        row.review_history.0.retain(Value::is_object);
        row.tracking = Tracking::of(
            &Facts {
                status: &row.status,
                outcome: row.review_outcome.as_deref(),
                code: row.review_code.as_deref(),
                submitted: row.date_submitted.as_deref(),
                returned: row.date_returned.as_deref(),
                period: row.review_period_days,
                on_site: row.required_on_site_date.as_deref(),
                weeks: row.lead_time_weeks,
                revision: row.current_revision,
                history: &row.review_history.0,
            },
            today,
        )?;
    }
    Ok(rows)
}

async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let filter = Filter::read(&ctx)?;
    let today = OffsetDateTime::now_utc().date();
    let by_date = filter.overdue.is_some() || filter.late.is_some();
    let (limit, offset) = if by_date { (EVERY_ROW, 0) } else { (filter.page.limit, filter.page.offset) };
    let briefs: Vec<Brief> = sqlx::query_as(filter.ordered)
        .bind(project)
        .bind(filter.status)
        .bind(filter.kind)
        .bind(filter.discipline)
        .bind(filter.outcome)
        .bind(filter.code)
        .bind(filter.long_lead)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut ids: Vec<String> = Vec::new();
    for brief in briefs {
        if by_date {
            let (overdue, late) = brief.late(today)?;
            if filter.overdue.is_some_and(|wanted| wanted != overdue)
                || filter.late.is_some_and(|wanted| wanted != late)
            {
                continue;
            }
        }
        ids.push(brief.id.0);
    }
    if by_date {
        let skipped = usize::try_from(filter.page.offset).unwrap_or(usize::MAX);
        let taken = usize::try_from(filter.page.limit).unwrap_or(usize::MAX);
        ids = ids.into_iter().skip(skipped).take(taken).collect();
    }
    let rows: Vec<Submittal> = sqlx::query_as(SOME).bind(ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&finished(&ctx, rows, today).await?)
}

async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Submittal> =
        sqlx::query_as(ONE).bind(ctx.id("submittal_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Submittal not found"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&finished(&ctx, vec![row], OffsetDateTime::now_utc().date()).await?[0])
}
