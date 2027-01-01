//! The registry of norms and standards: documents, their clauses and the drafts of an import.
//!
//! A token that names a tenant is left to Python by the sign-in, so what is visible here is what
//! belongs to no tenant.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask,
    stored::{Fraction, Id, Record, Stored},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

const READ: &str = "norms_registry.read";

#[must_use]
pub fn module() -> Module {
    let all = Access::Permission(READ);
    let of_project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let one = Access::NoProject { permission: Some(READ), reason: "norms belong to no project" };
    let narrowed =
        Access::NoProject { permission: Some(READ), reason: "the handler checks the project the query names" };
    let module = Module::new("norms_registry")
        .get("stats", "/api/v1/norms-registry/stats", all, State::On, stats)
        .get("list_documents", "/api/v1/norms-registry/documents", all, State::On, list_documents)
        .reading(|ctx| Documents::read(ctx).map(drop))
        .get("get_document", "/api/v1/norms-registry/documents/{document_id}", one, State::On, get_document)
        .get("clause_tree", "/api/v1/norms-registry/documents/{document_id}/clauses", one, State::On, clause_tree)
        .get("get_clause", "/api/v1/norms-registry/clauses/{clause_id}", one, State::On, get_clause)
        .get("cite_clause", "/api/v1/norms-registry/clauses/{clause_id}/cite", one, State::On, cite_clause)
        .get("list_drafts", "/api/v1/norms-registry/drafts", all, State::On, list_drafts)
        .reading(|ctx| Drafts::read(ctx).map(drop))
        .get("get_draft", "/api/v1/norms-registry/drafts/{draft_id}", one, State::On, get_draft)
        .get("search", "/api/v1/norms-registry/search", narrowed, State::On, find::search)
        .reading(|ctx| find::Search::read(ctx).map(drop))
        .get("list_links", "/api/v1/norms-registry/links", narrowed, State::On, find::list_links)
        .reading(|ctx| find::Links::read(ctx).map(drop))
        .get("list_presets", "/api/v1/norms-registry/presets", all, State::On, find::list_presets)
        .get(
            "get_applicability",
            "/api/v1/norms-registry/projects/{project_id}/applicability",
            of_project,
            State::On,
            find::applicability,
        )
        .get(
            "validate_project",
            "/api/v1/norms-registry/projects/{project_id}/validation",
            of_project,
            State::On,
            checks::validate,
        );
    write::declare(module)
}

mod write;

#[derive(Debug, Serialize, FromRow)]
struct Stats {
    documents: i64,
    clauses: i64,
    countries: i64,
    superseded: i64,
    links: i64,
    pending_drafts: i64,
}

async fn stats(ctx: Ctx, _user: Principal) -> Outcome {
    let row: Stats = sqlx::query_as(
        "SELECT count(*) AS documents, \
         (SELECT count(*) FROM oe_norms_registry_clause c JOIN oe_norms_registry_document d \
          ON d.id = c.document_id WHERE d.tenant_id IS NULL) AS clauses, \
         count(DISTINCT country) AS countries, \
         count(*) FILTER (WHERE status IN ('superseded', 'withdrawn')) AS superseded, \
         (SELECT count(*) FROM oe_norms_registry_clause_link) AS links, \
         (SELECT count(*) FROM oe_norms_registry_import_draft WHERE tenant_id IS NULL AND status = 'pending') \
          AS pending_drafts \
         FROM oe_norms_registry_document WHERE tenant_id IS NULL",
    )
    .fetch_one(&ctx.pool)
    .await?;
    Reply::json(&row)
}

macro_rules! document {
    () => {
        concat!(
            "SELECT t.id, t.country, t.jurisdiction, t.issuing_body, t.code, t.title, t.edition, ",
            "t.effective_from::text AS effective_from, t.effective_to::text AS effective_to, t.status, ",
            "t.superseded_by_id, t.language, t.licence_mode, t.licence_note, t.source_url, ",
            "COALESCE(NULLIF(t.disciplines::text, 'null'), '[]') AS disciplines, t.preset_key, t.verification, ",
            "true AS is_shared, ",
            "(SELECT count(*) FROM oe_norms_registry_clause c WHERE c.document_id = t.id) AS clause_count, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at FROM oe_norms_registry_document t WHERE t.tenant_id IS NULL "
        )
    };
}

/// The filters of the list, the same for the page and for its total.
macro_rules! filtered {
    () => {
        concat!(
            "AND ($1::text[] IS NULL OR t.country = ANY($1)) AND ($2::text IS NULL OR t.status = $2) ",
            "AND ($3::text IS NULL OR t.disciplines::varchar LIKE $3) ",
            "AND ($4::text IS NULL OR lower(t.code) LIKE $4 OR lower(t.title) LIKE $4 ",
            "OR t.code LIKE $5 OR t.title LIKE $5) "
        )
    };
}

#[derive(Debug, Serialize, FromRow)]
struct Document {
    id: Id,
    country: String,
    jurisdiction: String,
    issuing_body: String,
    code: String,
    title: String,
    edition: String,
    effective_from: Option<String>,
    effective_to: Option<String>,
    status: String,
    superseded_by_id: Option<Id>,
    language: String,
    licence_mode: String,
    licence_note: String,
    source_url: String,
    disciplines: Stored<Vec<String>>,
    preset_key: Option<String>,
    verification: String,
    is_shared: bool,
    clause_count: i64,
    created_at: String,
    updated_at: String,
}

struct Documents {
    countries: Option<Vec<String>>,
    status: Option<String>,
    discipline: Option<String>,
    lower: Option<String>,
    exact: Option<String>,
    offset: i64,
    limit: i64,
}

impl Documents {
    fn read(ctx: &Ctx) -> Result<Self, Stop> {
        let given = |name, longest| ask::text(ctx, name, 0, longest).map(|text| text.filter(|text| !text.is_empty()));
        let q = given("q", 200)?;
        Ok(Self {
            countries: given("country", 200)?.map(|list| {
                list.split(',').map(str::trim).filter(|code| !code.is_empty()).map(str::to_uppercase).collect()
            }),
            status: given("status", 20)?.map(str::to_owned),
            discipline: given("discipline", 60)?.map(|name| format!("%\"{name}\"%")),
            lower: q.map(|q| format!("%{}%", q.trim().to_lowercase())),
            exact: q.map(|q| format!("%{}%", q.trim())),
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 1000)?.unwrap_or(200),
        })
    }
}

async fn list_documents(ctx: Ctx, _user: Principal) -> Outcome {
    let asked = Documents::read(&ctx)?;
    let rows: Vec<Document> =
        sqlx::query_as(concat!(document!(), filtered!(), "ORDER BY t.country, t.code, t.edition LIMIT $6 OFFSET $7"))
            .bind(&asked.countries)
            .bind(&asked.status)
            .bind(&asked.discipline)
            .bind(&asked.lower)
            .bind(&asked.exact)
            .bind(asked.limit)
            .bind(asked.offset)
            .fetch_all(&ctx.pool)
            .await?;
    let total: i64 = sqlx::query_scalar(concat!(
        "SELECT count(*) FROM oe_norms_registry_document t WHERE t.tenant_id IS NULL ",
        filtered!()
    ))
    .bind(&asked.countries)
    .bind(&asked.status)
    .bind(&asked.discipline)
    .bind(&asked.lower)
    .bind(&asked.exact)
    .fetch_one(&ctx.pool)
    .await?;
    Reply::json(&json!({ "items": rows, "total": total, "offset": asked.offset, "limit": asked.limit }))
}

async fn document(ctx: &Ctx) -> Result<Document, Stop> {
    let row: Option<Document> = sqlx::query_as(concat!(document!(), "AND t.id = $1"))
        .bind(ctx.id("document_id")?)
        .fetch_optional(&ctx.pool)
        .await?;
    row.ok_or(Stop::Forward("no such record"))
}

async fn get_document(ctx: Ctx, _user: Principal) -> Outcome {
    Reply::json(&document(&ctx).await?)
}

#[derive(Debug, Serialize, FromRow)]
struct Node {
    id: Id,
    parent_id: Option<Id>,
    number: String,
    title: String,
    depth: i32,
    discipline: String,
    has_text: bool,
}

async fn clause_tree(ctx: Ctx, _user: Principal) -> Outcome {
    let document = document(&ctx).await?;
    let rows: Vec<Node> = sqlx::query_as(
        "SELECT t.id, t.parent_id, t.number, t.title, t.depth, t.discipline, t.body IS NOT NULL AS has_text \
         FROM oe_norms_registry_clause t WHERE t.document_id = $1 ORDER BY t.sort_key",
    )
    .bind(&document.id.0)
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&rows)
}

macro_rules! found {
    () => {
        concat!(
            "SELECT t.id, d.id AS document_id, t.parent_id, t.number, t.title, t.body, t.summary, t.discipline, ",
            "COALESCE(NULLIF(t.tags::text, 'null'), '[]') AS tags, ",
            "COALESCE(NULLIF(t.tables_refs::text, 'null'), '[]') AS tables_refs, ",
            "COALESCE(NULLIF(t.figures_refs::text, 'null'), '[]') AS figures_refs, ",
            "d.code, d.edition, d.title AS document_title, d.status AS document_status, d.country ",
            "FROM oe_norms_registry_clause t JOIN oe_norms_registry_document d ON d.id = t.document_id ",
            "WHERE d.tenant_id IS NULL "
        )
    };
}

/// One visible document by its id, and one visible clause.
pub(crate) const ONE_DOCUMENT: &str = concat!(document!(), "AND t.id = $1");
pub(crate) const ONE_CLAUSE: &str = concat!(found!(), "AND t.id = $1");

mod checks;
mod find;
mod fold;

#[derive(Debug, FromRow)]
struct Found {
    id: Id,
    document_id: Id,
    parent_id: Option<Id>,
    number: String,
    title: String,
    body: Option<String>,
    summary: Option<String>,
    discipline: String,
    tags: Stored<Vec<String>>,
    tables_refs: Stored<Vec<String>>,
    figures_refs: Stored<Vec<String>>,
    code: String,
    edition: String,
    document_title: String,
    document_status: String,
    country: String,
}

async fn found(ctx: &Ctx) -> Result<Found, Stop> {
    let row: Option<Found> =
        sqlx::query_as(concat!(found!(), "AND t.id = $1")).bind(ctx.id("clause_id")?).fetch_optional(&ctx.pool).await?;
    row.ok_or(Stop::Forward("no such record"))
}

/// How each country cites a clause, the file Python reads.
const CITATIONS: &str = include_str!("../../../../backend/app/core/country_data/norm_citation.json");

/// The citation in the style of the document's country.
fn citation(clause: &Found) -> Result<String, Stop> {
    let unreadable = || Stop::Forward("Python writes this citation");
    let formats: Value = serde_json::from_str(CITATIONS).map_err(|_| unreadable())?;
    let spec = formats.get(clause.country.to_uppercase()).unwrap_or(&formats["default"]);
    let pattern = if clause.edition.is_empty() { &spec["pattern_no_edition"] } else { &spec["pattern"] };
    let mut rest = pattern.as_str().ok_or_else(unreadable)?;
    let mut written = String::new();
    while let Some(start) = rest.find('{') {
        written.push_str(&rest[..start]);
        let (name, after) = rest[start + 1..].split_once('}').ok_or_else(unreadable)?;
        written.push_str(match name {
            "code" => &clause.code,
            "edition" => &clause.edition,
            "number" => &clause.number,
            "title" => &clause.title,
            _ => return Err(unreadable()),
        });
        rest = after;
    }
    written.push_str(rest);
    Ok(written.trim().to_owned())
}

fn clause(found: Found) -> Result<Clause, Stop> {
    let written = citation(&found)?;
    let link = format!("/norms-registry?document={}&clause={}", found.document_id.0, found.id.0);
    Ok(Clause {
        citation: written,
        deep_link: link,
        id: found.id,
        document_id: found.document_id,
        parent_id: found.parent_id,
        number: found.number,
        title: found.title,
        text: found.body,
        summary: found.summary,
        discipline: found.discipline,
        tags: found.tags,
        tables_refs: found.tables_refs,
        figures_refs: found.figures_refs,
        document_code: found.code,
        document_title: found.document_title,
        document_status: found.document_status,
        country: found.country,
    })
}

async fn get_clause(ctx: Ctx, _user: Principal) -> Outcome {
    Reply::json(&clause(found(&ctx).await?)?)
}

#[derive(Debug, Serialize)]
struct Clause {
    id: Id,
    document_id: Id,
    parent_id: Option<Id>,
    number: String,
    title: String,
    text: Option<String>,
    summary: Option<String>,
    discipline: String,
    tags: Stored<Vec<String>>,
    tables_refs: Stored<Vec<String>>,
    figures_refs: Stored<Vec<String>>,
    citation: String,
    deep_link: String,
    document_code: String,
    document_title: String,
    document_status: String,
    country: String,
}

async fn cite_clause(ctx: Ctx, _user: Principal) -> Outcome {
    let clause = found(&ctx).await?;
    Reply::json(&json!({ "citation": citation(&clause)? }))
}

macro_rules! draft {
    () => {
        concat!(
            "SELECT t.id, t.source_filename, COALESCE(NULLIF(t.payload::text, 'null'), '{}') AS payload, ",
            "t.confidence::float8 AS confidence, t.engine, t.status, t.reviewed_at, t.review_note, ",
            "t.applied_record_id, ",
            oe_core::moment!("t.created_at"),
            " AS created_at FROM oe_norms_registry_import_draft t WHERE t.tenant_id IS NULL "
        )
    };
}

#[derive(Debug, Serialize, FromRow)]
struct Draft {
    id: Id,
    source_filename: String,
    payload: Stored<Record>,
    confidence: Fraction,
    engine: String,
    status: String,
    reviewed_at: Option<String>,
    review_note: Option<String>,
    applied_record_id: Option<String>,
    created_at: String,
}

struct Drafts<'a> {
    status: Option<&'a str>,
    offset: i64,
    limit: i64,
}

impl<'a> Drafts<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            status: ask::text(ctx, "status", 0, 20)?.filter(|text| !text.is_empty()),
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 200)?.unwrap_or(200),
        })
    }
}

/// The newest two hundred drafts are paged, and the total counts no more than those.
async fn list_drafts(ctx: Ctx, _user: Principal) -> Outcome {
    let asked = Drafts::read(&ctx)?;
    let rows: Vec<Draft> = sqlx::query_as(concat!(
        draft!(),
        "AND ($1::text IS NULL OR t.status = $1) ORDER BY t.created_at DESC LIMIT 200"
    ))
    .bind(asked.status)
    .fetch_all(&ctx.pool)
    .await?;
    let total = rows.len();
    let skipped = usize::try_from(asked.offset).unwrap_or(usize::MAX);
    let taken = usize::try_from(asked.limit).unwrap_or(usize::MAX);
    let items: Vec<Draft> = rows.into_iter().skip(skipped).take(taken).collect();
    Reply::json(&json!({ "items": items, "total": total, "offset": asked.offset, "limit": asked.limit }))
}

async fn get_draft(ctx: Ctx, _user: Principal) -> Outcome {
    let row: Option<Draft> =
        sqlx::query_as(concat!(draft!(), "AND t.id = $1")).bind(ctx.id("draft_id")?).fetch_optional(&ctx.pool).await?;
    Reply::json(&row.ok_or(Stop::Forward("no such record"))?)
}
