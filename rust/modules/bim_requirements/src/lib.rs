//! Information requirements for models: the sets of a project, one set with its requirements and
//! deleting a set.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, History, Module, Outcome, Principal, Refusal, Reply, Rule, State, Stop, Written, ask,
    moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;

const READ: &str = "bim_requirements.read";

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let of_set = Access::NoProject { permission: Some(READ), reason: "the handler checks the project of the set" };
    let remove = Access::NoProject {
        permission: Some("bim_requirements.delete"),
        reason: "the handler checks the project of the set",
    };
    Module::new("bim_requirements")
        .get("list_sets", "/api/v1/bim-requirements/sets/", of_project, State::On, list_sets)
        .reading(|ctx| page(ctx).map(drop))
        .get("get_set", "/api/v1/bim-requirements/sets/{set_id}/", of_set, State::On, get_set)
        .write("delete_set", Method::DELETE, "/api/v1/bim-requirements/sets/{set_id}/", remove, State::On, delete_set)
}

async fn delete_set(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("set_id")?;
    let project: Option<Option<String>> =
        sqlx::query_scalar("SELECT project_id::text FROM oe_bim_requirement_set WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let Some(project) = project else {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "BIM requirement set not found").into());
    };
    let project = project.ok_or(Stop::Forward("a set of no project"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    // The requirements go with their set, by the foreign key.
    sqlx::query("DELETE FROM oe_bim_requirement_set WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("requirement sets have no history");
    Ok(change.done(Reply::nothing(), history, Events::Silent("and publish no event")))
}

fn page(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50);
    Ok((offset, limit))
}

#[derive(Serialize, sqlx::FromRow)]
struct Requirement {
    id: Id,
    requirement_set_id: Id,
    element_filter: Stored<Record>,
    property_group: Option<String>,
    property_name: String,
    constraint_def: Stored<Record>,
    context: Stored<Option<Record>>,
    source_format: String,
    source_ref: String,
    is_active: bool,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(rename = "updated")]
    updated_at: String,
}

#[derive(Serialize, sqlx::FromRow)]
struct Set {
    id: Id,
    project_id: Id,
    name: String,
    description: String,
    source_format: String,
    source_filename: String,
    created_by: String,
    metadata: Stored<Record>,
    /// Only shown for a single set.
    #[sqlx(skip)]
    #[serde(skip_serializing_if = "Option::is_none")]
    requirements: Option<Vec<Requirement>>,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(rename = "updated")]
    updated_at: String,
}

macro_rules! sets {
    () => {
        concat!(
            "SELECT t.id, t.project_id, t.name, t.description, t.source_format, t.source_filename, t.created_by, \
             t.metadata::text AS metadata, ",
            moment!("t.created_at"),
            " AS created, ",
            moment!("t.updated_at"),
            " AS updated FROM oe_bim_requirement_set t WHERE "
        )
    };
}

const LIST: &str = concat!(sets!(), "t.project_id = $1 ORDER BY t.created_at DESC, t.id LIMIT $2 OFFSET $3");
const SET: &str = concat!(sets!(), "t.id = $1");
const REQUIREMENTS: &str = concat!(
    "SELECT t.id, t.requirement_set_id, t.element_filter::text AS element_filter, t.property_group, t.property_name, \
     t.constraint_def::text AS constraint_def, coalesce(t.context::text, 'null') AS context, t.source_format, \
     t.source_ref, t.is_active, ",
    moment!("t.created_at"),
    " AS created, ",
    moment!("t.updated_at"),
    " AS updated FROM oe_bim_requirement t WHERE t.requirement_set_id = $1 ORDER BY t.created_at, t.ctid"
);

async fn list_sets(ctx: Ctx, _: Principal) -> Outcome {
    let (offset, limit) = page(&ctx)?;
    let rows = sqlx::query_as(LIST).bind(ctx.project()?).bind(limit).bind(offset).fetch_all(&ctx.pool);
    let rows: Vec<Set> = rows.await.map_err(failed)?;
    Reply::json(&rows)
}

async fn get_set(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("set_id")?;
    let set: Option<Set> = sqlx::query_as(SET).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let mut set = set.ok_or(Stop::Forward("no such set"))?;
    projects::check(&ctx.pool, &set.project_id.0, &user, Rule::Shared)
        .await
        .map_err(|_| Stop::Forward("Python words this refusal"))?;
    set.requirements = Some(sqlx::query_as(REQUIREMENTS).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?);
    Reply::json(&set)
}
