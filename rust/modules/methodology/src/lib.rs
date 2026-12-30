//! Methodology: what a project may choose from, which one is active and its own masters. The templates
//! are code of Python and one methodology carries a tax rate worked out there, so what answers with
//! one, installs one or needs one stays there.

mod write;

use std::collections::HashMap;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, ask,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("methodology.read"), rule: Rule::Shared };
    let update = Some("methodology.update");
    let in_body = Access::ProjectInBody { permission: update, rule: Rule::Shared };
    let of_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the query and that the record is of it",
    };
    let changing = of_record("methodology.update");
    let removing = of_record("methodology.delete");
    Module::new("methodology")
        .shipped("list_templates", "/api/v1/methodology/templates", Access::Permission("methodology.read"))
        .get("list_methodologies", "/api/v1/methodology/", of_project, State::On, list_methodologies)
        .get("get_active_methodology", "/api/v1/methodology/active", of_project, State::On, get_active_methodology)
        .get("list_dimensions", "/api/v1/methodology/dimensions", of_project, State::On, list_dimensions)
        .get("list_funding_sources", "/api/v1/methodology/funding-sources", of_project, State::On, list_funding_sources)
        .write(
            "delete_methodology",
            Method::DELETE,
            "/api/v1/methodology/{methodology_id}",
            removing,
            State::On,
            write::delete_methodology,
        )
        .write(
            "set_active_methodology",
            Method::PUT,
            "/api/v1/methodology/active",
            changing,
            State::On,
            write::set_active_methodology,
        )
        .reading(write::active_query)
        .write(
            "delete_dimension",
            Method::DELETE,
            "/api/v1/methodology/dimensions/{dimension_id}",
            changing,
            State::On,
            write::delete_dimension,
        )
        .write_body(
            "create_funding_source",
            Method::POST,
            "/api/v1/methodology/funding-sources",
            in_body,
            State::On,
            write::create_funding_source,
        )
        .write_body(
            "update_funding_source",
            Method::PATCH,
            "/api/v1/methodology/funding-sources/{funding_source_id}",
            changing,
            State::On,
            write::update_funding_source,
        )
        .write(
            "delete_funding_source",
            Method::DELETE,
            "/api/v1/methodology/funding-sources/{funding_source_id}",
            changing,
            State::On,
            write::delete_funding_source,
        )
}

#[derive(Serialize, FromRow)]
struct Listed {
    id: Id,
    slug: String,
    scope: String,
    project_id: Option<Id>,
    country_code: Option<String>,
    industry: Option<String>,
    name: String,
    currency: String,
    is_builtin: bool,
    is_editable: bool,
}

async fn list_methodologies(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Listed> = sqlx::query_as(
        "SELECT t.id, t.slug, t.scope, t.project_id, t.country_code, t.industry, t.name, t.currency, \
         t.is_builtin, t.is_editable FROM oe_methodology t WHERE t.project_id IS NULL OR t.project_id = $1 \
         ORDER BY t.scope DESC, t.name, t.id",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

#[derive(Serialize)]
struct Active<'a> {
    project_id: &'a str,
    methodology_slug: &'a str,
}

async fn get_active_methodology(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    // Only a text that is not empty counts, anything else means the international one.
    let slug: Option<String> = sqlx::query_scalar(
        "SELECT CASE WHEN json_typeof(metadata::json -> 'methodology_slug') = 'string' \
                THEN metadata::json ->> 'methodology_slug' END \
           FROM oe_projects_project WHERE id = $1",
    )
    .bind(project)
    .fetch_one(&ctx.pool)
    .await?;
    let slug = slug.filter(|slug| !slug.is_empty());
    let methodology_slug = slug.as_deref().unwrap_or("international");
    Reply::json(&Active { project_id: project, methodology_slug })
}

#[derive(Serialize, FromRow)]
struct Value {
    id: Id,
    dimension_id: Id,
    parent_id: Option<Id>,
    code: String,
    label: String,
    sort_order: i32,
    #[serde(rename = "metadata_")]
    metadata: Stored<Record>,
}

#[derive(Serialize, FromRow)]
struct Dimension {
    id: Id,
    project_id: Option<Id>,
    methodology_slug: Option<String>,
    key: String,
    label: String,
    kind: String,
    is_required: bool,
    sort_order: i32,
    #[sqlx(skip)]
    values: Vec<Value>,
    #[serde(rename = "metadata_")]
    metadata: Stored<Record>,
}

async fn list_dimensions(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let slug = ask::text(&ctx, "methodology_slug", 0, usize::MAX)?;
    let mut rows: Vec<Dimension> = sqlx::query_as(
        "SELECT t.id, t.project_id, t.methodology_slug, t.key, t.label, t.kind, t.is_required, t.sort_order, \
         t.metadata::text AS metadata FROM oe_analytic_dimension t \
         WHERE t.project_id = $1 AND ($2::text IS NULL OR t.methodology_slug = $2) \
         ORDER BY t.sort_order, t.label, t.id",
    )
    .bind(project)
    .bind(slug)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let ids: Vec<&str> = rows.iter().map(|row| row.id.0.as_str()).collect();
    let values: Vec<Value> = sqlx::query_as(
        "SELECT t.id, t.dimension_id, t.parent_id, t.code, t.label, t.sort_order, t.metadata::text AS metadata \
         FROM oe_analytic_dimension_value t WHERE t.dimension_id = ANY($1) ORDER BY t.sort_order, t.id",
    )
    .bind(&ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut of: HashMap<String, Vec<Value>> = HashMap::new();
    for value in values {
        of.entry(value.dimension_id.0.clone()).or_default().push(value);
    }
    for row in &mut rows {
        row.values = of.remove(&row.id.0).unwrap_or_default();
    }
    Reply::json(&rows)
}

#[derive(Serialize, FromRow)]
struct FundingSource {
    id: Id,
    project_id: Option<Id>,
    code: String,
    name: String,
    sort_order: i32,
    #[serde(rename = "metadata_")]
    metadata: Stored<Record>,
}

const SOURCE: &str = "SELECT t.id, t.project_id, t.code, t.name, t.sort_order, t.metadata::text AS metadata \
     FROM oe_funding_source t WHERE t.id = $1";

async fn list_funding_sources(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<FundingSource> = sqlx::query_as(
        "SELECT t.id, t.project_id, t.code, t.name, t.sort_order, t.metadata::text AS metadata \
         FROM oe_funding_source t WHERE t.project_id = $1 ORDER BY t.sort_order, t.name, t.id",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}
