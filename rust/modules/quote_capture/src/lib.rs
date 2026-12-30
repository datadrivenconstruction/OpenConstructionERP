//! Captured quotes: the list of a project.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment,
    stored::{Id, failed},
};
use serde::Serialize;

mod write;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("quote_capture.read"), rule: Rule::Shared };
    let path = "/api/v1/quote-capture/projects/{project_id}/quotes";
    let module = Module::new("quote_capture")
        .get("list_quotes", path, of_project, State::On, list_quotes)
        .reading(|ctx| Filter::read(ctx).map(drop));
    write::routes(module)
}

struct Filter<'a> {
    package_id: Option<&'a str>,
    offset: i64,
    limit: i64,
}

impl<'a> Filter<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            package_id: ask::id(ctx, "package_id")?,
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50),
        })
    }
}

#[derive(Serialize, sqlx::FromRow)]
struct Quote {
    id: Id,
    project_id: Id,
    package_id: Option<Id>,
    supplier_name: String,
    status: String,
    source_kind: String,
    original_filename: String,
    extraction_engine: String,
    currency: String,
    quote_total: String,
    #[sqlx(rename = "created")]
    created_at: String,
    line_count: i32,
    /// Counted for a single quote only.
    #[sqlx(skip)]
    open_findings: i32,
}

#[derive(Serialize)]
struct Quotes {
    items: Vec<Quote>,
    total: i64,
    offset: i64,
    limit: i64,
}

const COUNT: &str = "SELECT count(*) FROM oe_quote_capture_quote t \
     WHERE t.project_id = $1 AND ($2::text IS NULL OR t.package_id = $2)";
const LIST: &str = concat!(
    "SELECT t.id, t.project_id, t.package_id, t.supplier_name, t.status, t.source_kind, t.original_filename, \
     t.extraction_engine, t.currency, t.quote_total, \
     CASE json_typeof(t.lines::json) WHEN 'array' THEN json_array_length(t.lines::json) WHEN 'null' THEN 0 END \
          AS line_count, ",
    moment!("t.created_at"),
    " AS created FROM oe_quote_capture_quote t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.package_id = $2) \
     ORDER BY t.created_at DESC, t.id LIMIT $3 OFFSET $4"
);

async fn list_quotes(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let Filter { package_id, offset, limit } = Filter::read(&ctx)?;
    let total = sqlx::query_scalar(COUNT).bind(project).bind(package_id).fetch_one(&ctx.pool);
    let items = sqlx::query_as(LIST).bind(project).bind(package_id).bind(limit).bind(offset).fetch_all(&ctx.pool);
    let (total, items) = (total.await.map_err(failed)?, items.await.map_err(failed)?);
    Reply::json(&Quotes { items, total, offset, limit })
}
