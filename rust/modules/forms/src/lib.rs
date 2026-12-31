//! Forms: the template library, the categories and the filled-in submissions.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{Postgres, QueryBuilder};

/// Every category with its label, in the order Python lists them.
const CATEGORIES: &[(&str, &str)] = &[
    ("safety", "Safety"),
    ("quality", "Quality & acceptance"),
    ("handover", "Handover"),
    ("inspection", "Inspection"),
    ("commissioning", "Commissioning"),
    ("custom", "Custom"),
];

macro_rules! template {
    () => {
        concat!(
            "SELECT t.id, t.project_id, t.name, t.description, t.category, t.status, t.version, \
             t.fields_data::text AS fields, t.tags::text AS tags, t.is_seed, t.created_by, \
             t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at FROM oe_forms_template t "
        )
    };
}

macro_rules! submission {
    () => {
        concat!(
            "SELECT t.id, t.project_id, t.template_id, t.submission_number, t.template_name, t.template_category, \
             t.template_version, t.template_snapshot::text AS template_snapshot, t.title, t.location, \
             t.answers_data::text AS answers, t.status, t.result, t.completed_at, t.completed_by, \
             t.linked_inspection_id, t.linked_ncr_id, t.created_by, t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at FROM oe_forms_submission t "
        )
    };
}

#[derive(Serialize, sqlx::FromRow)]
struct Template {
    id: Id,
    project_id: Option<Id>,
    name: String,
    description: Option<String>,
    category: String,
    status: String,
    version: i32,
    fields: Stored<Vec<Record>>,
    tags: Stored<Vec<String>>,
    is_seed: bool,
    created_by: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct TemplateSummary {
    id: Id,
    project_id: Option<Id>,
    name: String,
    description: Option<String>,
    category: String,
    status: String,
    version: i32,
    field_count: usize,
    tags: Stored<Vec<String>>,
    is_seed: bool,
    updated_at: String,
}

impl From<Template> for TemplateSummary {
    fn from(t: Template) -> Self {
        // A section structures the form and is never filled in.
        let fillable = |field: &&Record| field.get("type").and_then(Value::as_str) != Some("section");
        Self {
            field_count: t.fields.0.iter().filter(fillable).count(),
            id: t.id,
            project_id: t.project_id,
            name: t.name,
            description: t.description,
            category: t.category,
            status: t.status,
            version: t.version,
            tags: t.tags,
            is_seed: t.is_seed,
            updated_at: t.updated_at,
        }
    }
}

#[derive(Serialize, sqlx::FromRow)]
struct Submission {
    id: Id,
    project_id: Id,
    template_id: Option<Id>,
    submission_number: String,
    template_name: String,
    template_category: String,
    template_version: i32,
    template_snapshot: Stored<Vec<Record>>,
    title: Option<String>,
    location: Option<String>,
    answers: Stored<Record>,
    status: String,
    result: Option<String>,
    completed_at: Option<String>,
    completed_by: Option<String>,
    linked_inspection_id: Option<String>,
    linked_ncr_id: Option<String>,
    created_by: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct SubmissionSummary {
    id: Id,
    project_id: Id,
    submission_number: String,
    template_name: String,
    template_category: String,
    title: Option<String>,
    location: Option<String>,
    status: String,
    result: Option<String>,
    completed_at: Option<String>,
    created_by: Option<String>,
    created_at: String,
    updated_at: String,
}

impl From<Submission> for SubmissionSummary {
    fn from(s: Submission) -> Self {
        Self {
            id: s.id,
            project_id: s.project_id,
            submission_number: s.submission_number,
            template_name: s.template_name,
            template_category: s.template_category,
            title: s.title,
            location: s.location,
            status: s.status,
            result: s.result,
            completed_at: s.completed_at,
            created_by: s.created_by,
            created_at: s.created_at,
            updated_at: s.updated_at,
        }
    }
}

#[derive(Serialize)]
struct Category {
    key: &'static str,
    label: &'static str,
    template_count: i64,
}

mod write;
mod write_more;

#[must_use]
pub fn module() -> Module {
    let permission = Some("forms.read");
    let library = Access::NoProject { permission, reason: "the handler checks the project the query names" };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project of the record" };
    let of_project = Access::Project { permission, rule: Rule::Shared };
    write_more::declare(write::declare(Module::new("forms")))
        .get("templates", "/api/v1/forms/templates", library, State::On, templates)
        .reading(|ctx| TemplateFilter::read(ctx).map(drop))
        .get("categories", "/api/v1/forms/categories", library, State::On, categories)
        .reading(|ctx| ask::id(ctx, "project_id").map(drop))
        .get("template", "/api/v1/forms/templates/{template_id}", by_id, State::On, template)
        .get("submissions", "/api/v1/forms/submissions", of_project, State::On, submissions)
        .reading(|ctx| SubmissionFilter::read(ctx).map(drop))
        .get("submission", "/api/v1/forms/submissions/{submission_id}", by_id, State::On, submission)
}

/// A text of the query that filters when it is there, an empty one too.
fn text<'a>(ctx: &'a Ctx, name: &str) -> Result<Option<&'a str>, Stop> {
    ask::text(ctx, name, 0, usize::MAX)
}

struct TemplateFilter<'a> {
    project: Option<&'a str>,
    category: Option<&'a str>,
    status: Option<&'a str>,
    pattern: Option<String>,
    offset: i64,
    limit: i64,
}

impl<'a> TemplateFilter<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let search = text(ctx, "q")?.filter(|q| !q.is_empty());
        if search.is_some_and(|q| q.contains('\\')) {
            return Err(Stop::Forward("a search that the database may refuse"));
        }
        Ok(Self {
            project: ask::id(ctx, "project_id")?,
            category: text(ctx, "category")?,
            status: text(ctx, "status")?,
            pattern: search.map(|q| format!("%{}%", oe_core::text::py_strip(q).to_lowercase())),
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 200)?.unwrap_or(100),
        })
    }
}

/// The templates of everybody, and those of the project when one is named.
fn library(sql: &mut QueryBuilder<Postgres>, project: Option<&str>) {
    sql.push(" WHERE (t.project_id IS NULL");
    if let Some(project) = project {
        sql.push(" OR t.project_id = ").push_bind(project.to_owned());
    }
    sql.push(")");
}

async fn let_in(ctx: &Ctx, user: &Principal, project: Option<&str>) -> Result<(), Stop> {
    match project {
        Some(project) => projects::check(&ctx.pool, project, user, Rule::Shared).await,
        None => Ok(()),
    }
}

async fn templates(ctx: Ctx, user: Principal) -> Outcome {
    let filter = TemplateFilter::read(&ctx)?;
    let_in(&ctx, &user, filter.project).await?;
    let mut sql = QueryBuilder::new(template!());
    library(&mut sql, filter.project);
    if let Some(category) = filter.category {
        sql.push(" AND t.category = ").push_bind(category.to_owned());
    }
    if let Some(status) = filter.status {
        sql.push(" AND t.status = ").push_bind(status.to_owned());
    }
    if let Some(pattern) = &filter.pattern {
        sql.push(" AND (lower(t.name) LIKE ").push_bind(pattern.clone());
        sql.push(" OR lower(coalesce(t.description, '')) LIKE ").push_bind(pattern.clone()).push(")");
    }
    sql.push(" ORDER BY t.category, t.name LIMIT ").push_bind(filter.limit).push(" OFFSET ").push_bind(filter.offset);
    let rows: Vec<Template> = sql.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows.into_iter().map(TemplateSummary::from).collect::<Vec<_>>())
}

async fn categories(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?;
    let_in(&ctx, &user, project).await?;
    let mut sql = QueryBuilder::new("SELECT t.category, count(*) FROM oe_forms_template t");
    library(&mut sql, project);
    sql.push(" GROUP BY t.category");
    let counts: Vec<(String, i64)> = sql.build_query_as().fetch_all(&ctx.pool).await?;
    let listed: Vec<Category> = CATEGORIES
        .iter()
        .map(|&(key, label)| Category {
            key,
            label,
            template_count: counts.iter().find(|(name, _)| name == key).map_or(0, |(_, count)| *count),
        })
        .collect();
    Reply::json(&listed)
}

async fn template(ctx: Ctx, user: Principal) -> Outcome {
    let found: Option<Template> = sqlx::query_as(concat!(template!(), "WHERE t.id = $1"))
        .bind(ctx.id("template_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let found = found.ok_or(Stop::Forward("no such template, which Python says"))?;
    let_in(&ctx, &user, found.project_id.as_ref().map(|id| id.0.as_str())).await?;
    Reply::json(&found)
}

struct SubmissionFilter<'a> {
    status: Option<&'a str>,
    category: Option<&'a str>,
    template: Option<&'a str>,
    offset: i64,
    limit: i64,
}

impl<'a> SubmissionFilter<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            status: text(ctx, "status")?,
            category: text(ctx, "category")?,
            template: ask::id(ctx, "template_id")?,
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50),
        })
    }
}

async fn submissions(ctx: Ctx, _: Principal) -> Outcome {
    let filter = SubmissionFilter::read(&ctx)?;
    let mut sql = QueryBuilder::new(submission!());
    sql.push(" WHERE t.project_id = ").push_bind(ctx.project()?.to_owned());
    if let Some(status) = filter.status {
        sql.push(" AND t.status = ").push_bind(status.to_owned());
    }
    if let Some(category) = filter.category {
        sql.push(" AND t.template_category = ").push_bind(category.to_owned());
    }
    if let Some(template) = filter.template {
        sql.push(" AND t.template_id = ").push_bind(template.to_owned());
    }
    sql.push(" ORDER BY t.created_at DESC LIMIT ").push_bind(filter.limit).push(" OFFSET ").push_bind(filter.offset);
    let rows: Vec<Submission> = sql.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows.into_iter().map(SubmissionSummary::from).collect::<Vec<_>>())
}

async fn submission(ctx: Ctx, user: Principal) -> Outcome {
    let found: Option<Submission> = sqlx::query_as(concat!(submission!(), "WHERE t.id = $1"))
        .bind(ctx.id("submission_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let found = found.ok_or(Stop::Forward("no such submission, which Python says"))?;
    projects::check(&ctx.pool, &found.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&found)
}
