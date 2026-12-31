//! The changes to funding sources, the removal of methodologies and dimensions and the choice of the
//! active one. Python keeps no history of them and publishes no event. A record that is not there is
//! Python's to refuse.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Field, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written, ask,
    body::{id, record, stripped, whole},
    json, new_id, projects,
    stored::failed,
    text::py_strip,
};
use serde_json::{Map, Value, json};

use crate::{FundingSource, SOURCE};

const SOURCES: &str = "oe_funding_source";
const PROJECTS: &str = "oe_projects_project";
const POINTER: &str = "methodology_slug";

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("Python keeps none"), Events::Silent("nor publishes an event"))
}

/// The project of the query, once the caller may open it.
async fn opened<'a>(ctx: &'a Ctx, user: &Principal) -> Result<&'a str, Stop> {
    let project = ctx.project()?;
    projects::check(&ctx.pool, project, user, Rule::Shared).await?;
    Ok(project)
}

fn gone() -> Stop {
    Stop::Forward("Python translates this refusal")
}

/// A field that may be left out but that takes no `null`.
fn kept<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Absent => Ok(None),
        Field::Is(value) => Ok(Some(value)),
        Field::Null => Err(Stop::Forward("a null for a column that takes none")),
    }
}

/// `dict[str, Any]` of a schema that strips its texts. A key that stripping would change is Python's.
fn extra(value: &Value) -> Option<Map<String, Value>> {
    record(value).filter(|fields| fields.keys().all(|key| key.trim() == key && py_strip(key) == key))
}

fn order(value: &Value) -> Option<i32> {
    whole(i64::from(i32::MIN), i64::from(i32::MAX))(value).and_then(|number| i32::try_from(number).ok())
}

/// Set or take away the pointer on the metadata of the project, which the caller has locked.
async fn point(change: &mut Change, project: &str, slug: Option<&str>, stored: &str) -> Result<(), Stop> {
    let mut metadata = json::record(stored)?;
    match slug {
        Some(slug) => {
            if metadata.get(POINTER).and_then(Value::as_str) == Some(slug) {
                return Ok(());
            }
            metadata.insert(POINTER.to_owned(), json!(slug));
        }
        None => {
            metadata.shift_remove(POINTER);
        }
    }
    let mut update = Update::new(PROJECTS);
    update.put("metadata", json::dumps(&Value::Object(metadata)), "::text::json");
    update.run(project, change.db()).await?;
    Ok(())
}

#[derive(sqlx::FromRow)]
struct Pointed {
    metadata: String,
    slug: Option<String>,
}

async fn pointed(change: &mut Change, project: &str) -> Result<Option<Pointed>, Stop> {
    let row = sqlx::query_as(
        "SELECT COALESCE(NULLIF(metadata::text, 'null'), '{}') AS metadata, \
         CASE WHEN json_typeof(metadata::json -> 'methodology_slug') = 'string' \
              THEN metadata::json ->> 'methodology_slug' END AS slug \
         FROM oe_projects_project WHERE id = $1 FOR UPDATE",
    )
    .bind(project)
    .fetch_optional(change.db())
    .await?;
    Ok(row)
}

pub(crate) async fn delete_methodology(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = opened(&ctx, &user).await?;
    let methodology = ctx.id("methodology_id")?;
    let row: Option<(String, Option<String>, bool)> =
        sqlx::query_as("SELECT slug, project_id, is_builtin FROM oe_methodology WHERE id = $1 FOR UPDATE")
            .bind(methodology)
            .fetch_optional(change.db())
            .await?;
    let (slug, owner, builtin) = row.ok_or_else(gone)?;
    if owner.as_deref().is_some_and(|owner| owner != project) {
        return Err(gone());
    }
    if builtin || owner.is_none() {
        let detail = "Built-in methodologies cannot be deleted.";
        return Err(Refusal::new(StatusCode::FORBIDDEN, detail).into());
    }
    sqlx::query("DELETE FROM oe_methodology WHERE id = $1").bind(methodology).execute(change.db()).await?;
    if let Some(row) = pointed(&mut change, project).await?
        && row.slug.as_deref() == Some(slug.as_str())
    {
        point(&mut change, project, None, &row.metadata).await?;
    }
    Ok(done(change, Reply::nothing()))
}

/// What the query must hold before the project is looked at.
pub(crate) fn active_query(ctx: &Ctx) -> Result<(), Stop> {
    ask::required(ask::id(ctx, "project_id")?)?;
    ask::required(ask::text(ctx, "slug", 0, usize::MAX)?).map(drop)
}

pub(crate) async fn set_active_methodology(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = opened(&ctx, &user).await?;
    let slug = ask::required(ask::text(&ctx, "slug", 0, usize::MAX)?)?;
    // A built-in template that was never installed is code of Python, so is the refusal.
    let visible: Option<i32> = sqlx::query_scalar(
        "SELECT 1 FROM oe_methodology WHERE slug = $1 AND (project_id IS NULL OR project_id = $2) LIMIT 1",
    )
    .bind(slug)
    .bind(project)
    .fetch_optional(change.db())
    .await?;
    if visible.is_none() {
        return Err(Stop::Forward("a slug that only Python can judge"));
    }
    let row = pointed(&mut change, project).await?.ok_or_else(gone)?;
    point(&mut change, project, Some(slug), &row.metadata).await?;
    let reply = Reply::json(&json!({ "project_id": project, "methodology_slug": slug }))?;
    Ok(done(change, reply))
}

/// Lock a record of the project, or leave the refusal to Python.
async fn held(change: &mut Change, sql: &'static str, ident: &str, project: &str) -> Result<(), Stop> {
    let owner: Option<Option<String>> = sqlx::query_scalar(sql).bind(ident).fetch_optional(change.db()).await?;
    if owner.flatten().as_deref() == Some(project) { Ok(()) } else { Err(gone()) }
}

const DIMENSION_OWNER: &str = "SELECT project_id FROM oe_analytic_dimension WHERE id = $1 FOR UPDATE";
const SOURCE_OWNER: &str = "SELECT project_id FROM oe_funding_source WHERE id = $1 FOR UPDATE";

pub(crate) async fn delete_dimension(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = opened(&ctx, &user).await?;
    let dimension = ctx.id("dimension_id")?;
    held(&mut change, DIMENSION_OWNER, dimension, project).await?;
    // Its values and what positions carry of them go with it, as the database is told to.
    sqlx::query("DELETE FROM oe_analytic_dimension WHERE id = $1").bind(dimension).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

pub(crate) struct NewSource {
    project: String,
    code: String,
    name: String,
    sort_order: i32,
    metadata: Map<String, Value>,
}

impl Input for NewSource {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            code: fields.get("code", stripped(1, 80))?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            sort_order: fields.get("sort_order", order)?.or(0)?,
            metadata: fields.get("metadata", extra)?.or(Map::new())?,
        })
    }
}

async fn source_as_left(change: &mut Change, source: &str) -> Result<Reply, Stop> {
    let row: FundingSource = sqlx::query_as(SOURCE).bind(source).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&row)
}

pub(crate) async fn create_funding_source(
    _: Ctx,
    _: Principal,
    new: NewSource,
    mut change: Change,
) -> Result<Written, Stop> {
    let source = new_id();
    sqlx::query(
        "INSERT INTO oe_funding_source (id, created_at, updated_at, project_id, code, name, sort_order, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::json FROM clock_timestamp() t",
    )
    .bind(&source)
    .bind(&new.project)
    .bind(&new.code)
    .bind(&new.name)
    .bind(new.sort_order)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await?;
    let reply = source_as_left(&mut change, &source).await?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

pub(crate) struct SourceChange {
    code: Option<String>,
    name: Option<String>,
    sort_order: Option<i32>,
    metadata: Option<Map<String, Value>>,
}

impl Input for SourceChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: kept(fields.get("code", stripped(1, 80))?)?,
            name: kept(fields.get("name", stripped(1, 255))?)?,
            sort_order: kept(fields.get("sort_order", order)?)?,
            // A `null` changes nothing.
            metadata: fields.get("metadata", extra)?.optional(),
        })
    }
}

#[derive(sqlx::FromRow)]
struct StoredSource {
    code: String,
    name: String,
    sort_order: i32,
    metadata: String,
}

pub(crate) async fn update_funding_source(
    ctx: Ctx,
    user: Principal,
    new: SourceChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = opened(&ctx, &user).await?;
    let source = ctx.id("funding_source_id")?;
    held(&mut change, SOURCE_OWNER, source, project).await?;
    let old: StoredSource = sqlx::query_as(
        "SELECT code, name, sort_order, COALESCE(NULLIF(metadata::text, 'null'), '{}') AS metadata \
         FROM oe_funding_source WHERE id = $1",
    )
    .bind(source)
    .fetch_one(change.db())
    .await?;
    let mut update = Update::new(SOURCES);
    if let Some(code) = new.code {
        update.set("code", &old.code, code);
    }
    if let Some(name) = new.name {
        update.set("name", &old.name, name);
    }
    if let Some(sort_order) = new.sort_order {
        update.set("sort_order", &old.sort_order, sort_order);
    }
    let mut written = None;
    if let Some(sent) = new.metadata {
        let stored = json::record(&old.metadata)?;
        let mut merged = stored.clone();
        merged.extend(sent);
        if merged != stored {
            update.put("metadata", json::dumps(&Value::Object(merged.clone())), "::text::json");
            written = Some(merged);
        }
    }
    update.run(source, change.db()).await?;
    let reply = source_as_left(&mut change, source).await?.ordered_as(&written)?;
    Ok(done(change, reply))
}

pub(crate) async fn delete_funding_source(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = opened(&ctx, &user).await?;
    let source = ctx.id("funding_source_id")?;
    held(&mut change, SOURCE_OWNER, source, project).await?;
    sqlx::query("DELETE FROM oe_funding_source WHERE id = $1").bind(source).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}
