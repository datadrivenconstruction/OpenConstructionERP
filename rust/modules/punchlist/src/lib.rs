//! The punch list: the items of a project, one item, its merge audit, the summary of a project and the
//! photo rules. Items are raised, changed, moved and deleted here too.

use http::StatusCode;
use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State, Stop, ask, moment, party,
    projects,
    stored::{Fraction, Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;

mod audit;
mod summary;
mod validate;

#[must_use]
pub fn module() -> Module {
    let permission = Some("punchlist.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project the item belongs to" };
    write::routes(Module::new("punchlist"))
        .get("list", "/api/v1/punchlist/items/", of_project, State::On, list)
        .reading(|ctx| Filter::read(ctx).map(drop))
        .get("list_alias", "/api/v1/punchlist/", of_project, State::On, list)
        .reading(|ctx| Filter::read(ctx).map(drop))
        .get("detail", "/api/v1/punchlist/items/{item_id}", by_id, State::On, detail)
        .get("summary", "/api/v1/punchlist/summary/", of_project, State::On, summary::summary)
        .get("validate_punchlist", "/api/v1/punchlist/validate/", of_project, State::On, validate::validate)
        .get("merge_audit", "/api/v1/punchlist/items/{item_id}/merge-audit/", by_id, State::On, audit::merge_audit)
        .reading(|ctx| audit::page(ctx).map(drop))
}

#[derive(Serialize, sqlx::FromRow)]
struct Item {
    version: i32,
    id: Id,
    project_id: Id,
    contract_id: Option<Id>,
    title: String,
    description: String,
    document_id: Option<String>,
    file_version_id: Option<Id>,
    page: Option<i32>,
    location_x: Option<Fraction>,
    location_y: Option<Fraction>,
    priority: String,
    status: String,
    assigned_to: Option<String>,
    #[sqlx(skip)]
    assigned_to_name: Option<String>,
    due_date: Option<String>,
    category: Option<String>,
    trade: Option<String>,
    area: Option<String>,
    asset_kind: Option<String>,
    asset_ref: Option<String>,
    asset_label: Option<String>,
    photos: Stored<Vec<String>>,
    /// One entry for every photo, in the same order.
    #[sqlx(skip)]
    photo_evidence: Vec<Option<Record>>,
    geo_lat: Option<Fraction>,
    geo_lon: Option<Fraction>,
    rework_cost: Option<String>,
    rework_cost_currency: String,
    resolution_notes: Option<String>,
    resolved_at: Option<String>,
    verified_at: Option<String>,
    verified_by: Option<String>,
    #[sqlx(skip)]
    verified_by_name: Option<String>,
    created_by: Option<String>,
    location_anchor: Option<Stored<Option<Record>>>,
    metadata: Stored<Record>,
    reopen_history: Stored<Vec<Record>>,
    created_at: String,
    updated_at: String,
    location_id: Option<Id>,
}

/// Stands for a due date that may be an old midnight in the time zone of the Python server,
/// which then shows the local day.
const UNSURE: &str = "unsure";

macro_rules! rows {
    ($rest:expr) => {
        concat!(
            "SELECT COALESCE(NULLIF(p.version, 0), 1) AS version, p.id, p.project_id, p.contract_id, p.title, ",
            "p.description, p.document_id, p.file_version_id, p.page, p.location_x, p.location_y, p.priority, ",
            "p.status, p.assigned_to, CASE WHEN extract(epoch FROM p.due_date) % 86400 <> 0 ",
            "AND extract(epoch FROM p.due_date) % 900 = 0 THEN 'unsure' ",
            "ELSE to_char(p.due_date AT TIME ZONE 'UTC', 'YYYY-MM-DD') END AS due_date, ",
            "p.category, p.trade, p.area, p.asset_kind, p.asset_ref, p.asset_label, ",
            "COALESCE(NULLIF(p.photos::text, 'null'), '[]') AS photos, p.geo_lat, p.geo_lon, p.rework_cost, ",
            "COALESCE(NULLIF(p.rework_cost_currency, ''), 'USD') AS rework_cost_currency, p.resolution_notes, ",
            moment!("p.resolved_at"),
            " AS resolved_at, ",
            moment!("p.verified_at"),
            " AS verified_at, p.verified_by, p.created_by, p.location_anchor::text AS location_anchor, ",
            "p.metadata::text AS metadata, ",
            "COALESCE(NULLIF(p.reopen_history::text, 'null'), '[]') AS reopen_history, ",
            moment!("p.created_at"),
            " AS created_at, ",
            moment!("p.updated_at"),
            " AS updated_at, p.location_id FROM oe_punchlist_item p WHERE ",
            $rest
        )
    };
}

macro_rules! wanted {
    () => {
        "p.project_id = $1 AND ($2::text IS NULL OR p.status = $2) AND ($3::text IS NULL OR p.priority = $3) \
         AND ($4::text IS NULL OR p.assigned_to = $4) AND ($5::text IS NULL OR p.category = $5) \
         AND ($6::text IS NULL OR p.trade = $6) AND ($7::text IS NULL OR p.area = $7) \
         AND ($8::text IS NULL OR p.asset_ref = $8) AND ($9::text IS NULL OR p.location_id = $9)"
    };
}

const COUNT: &str = concat!("SELECT count(*) FROM oe_punchlist_item p WHERE ", wanted!());
const ROWS: &str = rows!(concat!(wanted!(), " ORDER BY p.created_at DESC LIMIT $10 OFFSET $11"));
const ONE: &str = rows!("p.id = $1");

struct Filter<'a> {
    page: PageQuery,
    /// In the order of the placeholders, from the second on.
    texts: [Option<&'a str>; 8],
}

impl<'a> Filter<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?,
            texts: [
                ctx.query("status"),
                ctx.query("priority"),
                ctx.query("assigned_to"),
                ctx.query("category"),
                ctx.query("trade"),
                ask::text(ctx, "area", 0, 255)?,
                ask::text(ctx, "asset_ref", 0, 100)?,
                ask::id(ctx, "location_id")?,
            ],
        })
    }
}

/// Python writes the offset before the limit here.
#[derive(Serialize)]
struct Page {
    items: Vec<Item>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn finished(ctx: &Ctx, mut rows: Vec<Item>) -> Result<Vec<Item>, Stop> {
    let people = rows.iter().flat_map(|row| [&row.assigned_to, &row.verified_by]).filter_map(Option::as_deref);
    let names = party::names(&ctx.pool, people).await?;
    let name = |id: &Option<String>| id.as_ref().and_then(|id| names.get(id).cloned());
    for row in &mut rows {
        if row.due_date.as_deref() == Some(UNSURE) {
            return Err(Stop::Forward("a due date that is no midnight"));
        }
        row.assigned_to_name = name(&row.assigned_to);
        row.verified_by_name = name(&row.verified_by);
        let records = row.metadata.0.get("photo_evidence").and_then(Value::as_object);
        let evidence = |photo: &String| records?.get(photo)?.as_object().cloned();
        row.photo_evidence = row.photos.0.iter().map(evidence).collect();
    }
    Ok(rows)
}

async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let Filter { page, texts } = Filter::read(&ctx)?;
    let mut count = sqlx::query_scalar(COUNT).bind(project);
    let mut rows = sqlx::query_as(ROWS).bind(project);
    for text in texts {
        count = count.bind(text);
        rows = rows.bind(text);
    }
    let total: i64 = count.fetch_one(&ctx.pool).await?;
    let rows = rows.bind(page.limit).bind(page.offset).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Page { items: finished(&ctx, rows).await?, total, offset: page.offset, limit: page.limit })
}

async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Item> =
        sqlx::query_as(ONE).bind(ctx.id("item_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Punch item not found"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&finished(&ctx, vec![row]).await?[0])
}

// Last, so that the macros above are in scope.
mod write;
