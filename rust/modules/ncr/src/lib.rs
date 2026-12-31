//! Non-conformance reports: the register of a project and one report.

mod write;

use http::Method;
use http::StatusCode;
use oe_core::{
    Access, Ctx, Module, Money, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State, Stop,
    json::{record, texts},
    moment, projects,
    text::{id, is_id},
};
use serde::Serialize;
use serde_json::{Map, Value};

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: None, rule: Rule::Shared };
    let by_id = Access::NoProject { permission: None, reason: "the handler checks the project the report belongs to" };
    let removal =
        Access::NoProject { permission: Some("ncr.delete"), reason: "the handler checks the project of the record" };
    let change = Access::NoProject { permission: Some("ncr.update"), reason: "the handler checks the project first" };
    Module::new("ncr")
        .get("list", "/api/v1/ncr/", of_project, State::On, list)
        .reading(|ctx| Filter::read(ctx).map(drop))
        .get("detail", "/api/v1/ncr/{ncr_id}", by_id, State::On, detail)
        .write("delete_ncr", Method::DELETE, "/api/v1/ncr/{ncr_id}", removal, State::On, write::delete)
        .write_body("update_ncr", Method::PATCH, "/api/v1/ncr/{ncr_id}", change, State::On, write::update)
        .write("close_ncr", Method::POST, "/api/v1/ncr/{ncr_id}/close/", change, State::On, write::close)
}

#[derive(sqlx::FromRow)]
struct Row {
    id: String,
    project_id: String,
    ncr_number: String,
    title: String,
    description: String,
    ncr_type: String,
    severity: String,
    root_cause: Option<String>,
    root_cause_category: Option<String>,
    corrective_action: Option<String>,
    preventive_action: Option<String>,
    status: String,
    cost_impact: Option<String>,
    schedule_impact_days: Option<i32>,
    location_description: Option<String>,
    location_lat: Option<Money>,
    location_lon: Option<Money>,
    location_accuracy_m: Option<Money>,
    linked_inspection_id: Option<String>,
    linked_document_ids: String,
    package_ref: Option<String>,
    change_order_id: Option<String>,
    document_id: Option<String>,
    file_version_id: Option<String>,
    due_date: Option<String>,
    verified_by: Option<String>,
    verified_at: Option<String>,
    created_by: Option<String>,
    location_anchor: Option<String>,
    metadata: String,
    created_at: String,
    updated_at: String,
    location_id: Option<String>,
}

#[derive(Serialize)]
struct Report {
    id: String,
    project_id: String,
    ncr_number: String,
    title: String,
    description: String,
    ncr_type: String,
    severity: String,
    root_cause: Option<String>,
    root_cause_category: Option<String>,
    corrective_action: Option<String>,
    preventive_action: Option<String>,
    status: String,
    cost_impact: Option<String>,
    schedule_impact_days: Option<i32>,
    location_description: Option<String>,
    /// Places are exact decimals written as text, like amounts.
    location_lat: Option<Money>,
    location_lon: Option<Money>,
    location_accuracy_m: Option<Money>,
    linked_inspection_id: Option<String>,
    linked_document_ids: Vec<String>,
    package_ref: Option<String>,
    change_order_id: Option<String>,
    document_id: Option<String>,
    file_version_id: Option<String>,
    due_date: Option<String>,
    verified_by: Option<String>,
    verified_at: Option<String>,
    created_by: Option<String>,
    /// Filled only after a write.
    validation_warnings: [&'static str; 0],
    location_anchor: Option<Map<String, Value>>,
    metadata: Map<String, Value>,
    created_at: String,
    updated_at: String,
    location_id: Option<String>,
}

impl Report {
    fn new(row: Row) -> Result<Self, Stop> {
        Ok(Self {
            id: id(row.id)?,
            project_id: id(row.project_id)?,
            ncr_number: row.ncr_number,
            title: row.title,
            description: row.description,
            ncr_type: row.ncr_type,
            severity: row.severity,
            root_cause: row.root_cause,
            root_cause_category: row.root_cause_category,
            corrective_action: row.corrective_action,
            preventive_action: row.preventive_action,
            status: row.status,
            cost_impact: row.cost_impact,
            schedule_impact_days: row.schedule_impact_days,
            location_description: row.location_description,
            location_lat: row.location_lat,
            location_lon: row.location_lon,
            location_accuracy_m: row.location_accuracy_m,
            linked_inspection_id: row.linked_inspection_id,
            linked_document_ids: texts(&row.linked_document_ids)?,
            package_ref: row.package_ref,
            change_order_id: row.change_order_id,
            document_id: row.document_id,
            file_version_id: row.file_version_id.map(id).transpose()?,
            due_date: row.due_date,
            verified_by: row.verified_by,
            verified_at: row.verified_at,
            created_by: row.created_by,
            validation_warnings: [],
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
            "SELECT n.id, n.project_id, n.ncr_number, n.title, n.description, n.ncr_type, n.severity, n.root_cause, ",
            "n.root_cause_category, n.corrective_action, n.preventive_action, n.status, n.cost_impact, ",
            "n.schedule_impact_days, n.location_description, n.location_lat, n.location_lon, n.location_accuracy_m, ",
            "n.linked_inspection_id, n.linked_document_ids::text AS linked_document_ids, n.package_ref, ",
            "n.change_order_id, n.document_id, n.file_version_id, to_char(n.due_date, 'YYYY-MM-DD') AS due_date, ",
            "n.verified_by, ",
            moment!("n.verified_at"),
            " AS verified_at, n.created_by, n.location_anchor::text AS location_anchor, ",
            "n.metadata::text AS metadata, ",
            moment!("n.created_at"),
            " AS created_at, ",
            moment!("n.updated_at"),
            " AS updated_at, n.location_id FROM oe_ncr_ncr n WHERE ",
            $rest
        )
    };
}

macro_rules! wanted {
    () => {
        "n.project_id = $1 AND ($2::text IS NULL OR n.ncr_type = $2) AND ($3::text IS NULL OR n.status = $3) \
         AND ($4::text IS NULL OR n.severity = $4) AND ($5::text IS NULL OR n.location_id = $5)"
    };
}

const COUNT: &str = concat!("SELECT count(*) FROM oe_ncr_ncr n WHERE ", wanted!());
const ROWS: &str = rows!(concat!(wanted!(), " ORDER BY n.created_at DESC LIMIT $6 OFFSET $7"));
const ONE: &str = rows!("n.id = $1");

struct Filter<'a> {
    page: PageQuery,
    kind: Option<&'a str>,
    status: Option<&'a str>,
    severity: Option<&'a str>,
    location_id: Option<&'a str>,
}

impl<'a> Filter<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let location_id = ctx.query("location_id");
        if location_id.is_some_and(|location| !is_id(location)) {
            return Err(Stop::Forward("a filter that Python may refuse"));
        }
        Ok(Self {
            page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?,
            kind: ctx.query("type"),
            status: ctx.query("status"),
            severity: ctx.query("severity"),
            location_id,
        })
    }
}

/// Python writes the offset before the limit here.
#[derive(Serialize)]
struct Page {
    items: Vec<Report>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let filter = Filter::read(&ctx)?;
    let total: i64 = sqlx::query_scalar(COUNT)
        .bind(project)
        .bind(filter.kind)
        .bind(filter.status)
        .bind(filter.severity)
        .bind(filter.location_id)
        .fetch_one(&ctx.pool)
        .await?;
    let rows: Vec<Row> = sqlx::query_as(ROWS)
        .bind(project)
        .bind(filter.kind)
        .bind(filter.status)
        .bind(filter.severity)
        .bind(filter.location_id)
        .bind(filter.page.limit)
        .bind(filter.page.offset)
        .fetch_all(&ctx.pool)
        .await?;
    let items = rows.into_iter().map(Report::new).collect::<Result<_, _>>()?;
    Reply::json(&Page { items, total, offset: filter.page.offset, limit: filter.page.limit })
}

async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Row> = sqlx::query_as(ONE).bind(ctx.id("ncr_id")?).fetch_optional(&ctx.pool).await?;
    let row = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "NCR not found"))?;
    projects::check(&ctx.pool, &row.project_id, &user, Rule::Shared).await?;
    Reply::json(&Report::new(row)?)
}
