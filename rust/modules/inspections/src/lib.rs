//! Quality inspections: the register of a project and one inspection.

mod audit;
mod edit;
mod rules;
mod write;

use http::{Method, StatusCode};
use oe_core::{
    Access, Ctx, Finding, Module, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State, Stop, ask, moment, party,
    projects,
    stored::{Id, Record, Stored, failed},
    text::guid,
};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: None, rule: Rule::Shared };
    let by_id =
        Access::NoProject { permission: None, reason: "the handler checks the project the inspection belongs to" };
    let reading = Access::NoProject {
        permission: Some("inspections.read"),
        reason: "the handler checks the project the inspection belongs to",
    };
    let updating = Access::NoProject {
        permission: Some("inspections.update"),
        reason: "the handler checks the project the inspection belongs to",
    };
    let deleting = Access::NoProject {
        permission: Some("inspections.delete"),
        reason: "the handler checks the project the inspection belongs to",
    };
    let creating = Access::ProjectInBody { permission: Some("inspections.create"), rule: Rule::Shared };
    Module::new("inspections")
        .get("merge_audit", "/api/v1/inspections/{inspection_id}/merge-audit/", reading, State::On, audit::merge_audit)
        .reading(|ctx| audit::page(ctx).map(drop))
        .write_body(
            "complete",
            Method::POST,
            "/api/v1/inspections/{inspection_id}/complete/",
            updating,
            State::On,
            write::complete,
        )
        .write("delete", Method::DELETE, "/api/v1/inspections/{inspection_id}", deleting, State::On, write::delete)
        .get("list", "/api/v1/inspections/", of_project, State::On, list)
        .reading(|ctx| Filter::read(ctx).map(drop))
        .get("detail", "/api/v1/inspections/{inspection_id}", by_id, State::On, detail)
        .write_body("create_inspection", Method::POST, "/api/v1/inspections/", creating, State::On, edit::create)
        .write_body(
            "update_inspection",
            Method::PATCH,
            "/api/v1/inspections/{inspection_id}",
            updating,
            State::On,
            edit::update,
        )
}

#[derive(Serialize, sqlx::FromRow)]
struct Inspection {
    version: i32,
    id: Id,
    project_id: Id,
    inspection_number: String,
    inspection_type: String,
    title: String,
    description: Option<String>,
    location: Option<String>,
    wbs_id: Option<String>,
    inspector_id: Option<String>,
    #[sqlx(skip)]
    inspector_name: Option<String>,
    inspection_date: Option<String>,
    status: String,
    result: Option<String>,
    checklist_data: Stored<Vec<Record>>,
    created_by: Option<String>,
    /// Filled only after a write.
    #[sqlx(skip)]
    validation_warnings: Vec<Finding>,
    location_anchor: Option<Stored<Option<Record>>>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
    location_id: Option<Id>,
}

macro_rules! rows {
    ($rest:expr) => {
        concat!(
            "SELECT COALESCE(NULLIF(i.version, 0), 1) AS version, i.id, i.project_id, i.inspection_number, ",
            "i.inspection_type, i.title, i.description, i.location, i.wbs_id, ",
            "NULLIF(i.inspector_id, '') AS inspector_id, i.inspection_date, i.status, i.result, ",
            "COALESCE(NULLIF(i.checklist_data::text, 'null'), '[]') AS checklist_data, i.created_by, ",
            "i.location_anchor::text AS location_anchor, i.metadata::text AS metadata, ",
            moment!("i.created_at"),
            " AS created_at, ",
            moment!("i.updated_at"),
            " AS updated_at, i.location_id FROM oe_inspections_inspection i WHERE ",
            $rest
        )
    };
}

macro_rules! wanted {
    () => {
        "i.project_id = $1 AND ($2::text IS NULL OR i.inspection_type = $2) AND ($3::text IS NULL OR i.status = $3) \
         AND ($4::text IS NULL OR i.location_id = $4)"
    };
}

const COUNT: &str = concat!("SELECT count(*) FROM oe_inspections_inspection i WHERE ", wanted!());
const ROWS: &str = rows!(concat!(wanted!(), " ORDER BY i.created_at DESC LIMIT $5 OFFSET $6"));
const ONE: &str = rows!("i.id = $1");
/// What a device has sent before under the same name.
const OF_OP: &str = rows!("i.project_id = $1 AND (i.metadata -> 'client_op_id')::text = $2 LIMIT 2");

struct Filter<'a> {
    page: PageQuery,
    kind: Option<&'a str>,
    status: Option<&'a str>,
    location_id: Option<&'a str>,
}

impl<'a> Filter<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?,
            kind: ctx.query("type"),
            status: ctx.query("status"),
            location_id: ask::id(ctx, "location_id")?,
        })
    }
}

/// Python writes the offset before the limit here.
#[derive(Serialize)]
struct Page {
    items: Vec<Inspection>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn named(ctx: &Ctx, mut rows: Vec<Inspection>) -> Result<Vec<Inspection>, Stop> {
    for row in &mut rows {
        row.inspector_id = row.inspector_id.take().map(guid).transpose()?;
    }
    let names = party::names(&ctx.pool, rows.iter().filter_map(|row| row.inspector_id.as_deref())).await?;
    for row in &mut rows {
        row.inspector_name = row.inspector_id.as_ref().and_then(|id| names.get(id).cloned());
    }
    Ok(rows)
}

async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let filter = Filter::read(&ctx)?;
    let total: i64 = sqlx::query_scalar(COUNT)
        .bind(project)
        .bind(filter.kind)
        .bind(filter.status)
        .bind(filter.location_id)
        .fetch_one(&ctx.pool)
        .await?;
    let rows: Vec<Inspection> = sqlx::query_as(ROWS)
        .bind(project)
        .bind(filter.kind)
        .bind(filter.status)
        .bind(filter.location_id)
        .bind(filter.page.limit)
        .bind(filter.page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let items = named(&ctx, rows).await?;
    Reply::json(&Page { items, total, offset: filter.page.offset, limit: filter.page.limit })
}

async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Inspection> =
        sqlx::query_as(ONE).bind(ctx.id("inspection_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Inspection not found"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&named(&ctx, vec![row]).await?[0])
}
