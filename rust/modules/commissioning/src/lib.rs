//! Commissioning: the systems of a project with their readiness, checklists, items and issues.

mod gated;
mod readiness;
mod write_more;
mod rules;

use std::collections::HashMap;

use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use readiness::{Readiness, percent_sum};
use serde::{Serialize, Serializer};
use sqlx::{FromRow, postgres::PgRow};

const OWNER: &str = "the handler checks the project the record belongs to";

#[must_use]
pub fn module() -> Module {
    let permission = Some("commissioning.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: OWNER };
    let module = write_more::declare(Module::new("commissioning"))
        .get("stats", "/api/v1/commissioning/stats", of_project, State::On, stats)
        .get("stats_slash", "/api/v1/commissioning/stats/", of_project, State::On, stats)
        .get("systems", "/api/v1/commissioning/systems", of_project, State::On, systems)
        .reading(|ctx| window(ctx).map(drop))
        .get("systems_slash", "/api/v1/commissioning/systems/", of_project, State::On, systems)
        .reading(|ctx| window(ctx).map(drop))
        .get("system", "/api/v1/commissioning/systems/{system_id}", by_id, State::On, system)
        .get("readiness", "/api/v1/commissioning/systems/{system_id}/readiness/", by_id, State::On, readiness_of)
        .get("checklists", "/api/v1/commissioning/systems/{system_id}/checklists/", by_id, State::On, checklists)
        .get("items", "/api/v1/commissioning/checklists/{checklist_id}/items/", by_id, State::On, items)
        .get("issues", "/api/v1/commissioning/systems/{system_id}/issues/", by_id, State::On, issues);
    gated::declare(write::declare(module))
}

#[derive(Serialize, FromRow)]
struct System {
    id: Id,
    project_id: Id,
    name: String,
    system_type: String,
    tag: Option<String>,
    plant_item_id: Option<String>,
    location: Option<String>,
    description: Option<String>,
    status: String,
    commissioned_at: Option<String>,
    commissioned_by: Option<String>,
    created_by: Option<String>,
    metadata: Stored<Record>,
    #[sqlx(skip)]
    readiness: Option<Readiness>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Checklist {
    id: Id,
    system_id: Id,
    kind: String,
    title: String,
    stage_code: Option<String>,
    description: Option<String>,
    created_by: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Item {
    id: Id,
    checklist_id: Id,
    sequence: i32,
    description: String,
    status: String,
    result_note: Option<String>,
    verified_by: Option<String>,
    verified_at: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Issue {
    id: Id,
    system_id: Id,
    description: String,
    severity: String,
    status: String,
    resolution: Option<String>,
    raised_by: Option<String>,
    closed_by: Option<String>,
    closed_at: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! system_rows {
    ($rest:expr) => {
        concat!(
            "SELECT s.id, s.project_id, s.name, s.system_type, s.tag, s.plant_item_id, s.location, s.description, ",
            "s.status, s.commissioned_at, s.commissioned_by, s.created_by, s.metadata::text AS metadata, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM oe_commissioning_system s WHERE ",
            $rest
        )
    };
}

/// $1 the project, $2 the status or nothing, $3 the type or nothing.
const SYSTEMS: &str = system_rows!(
    "s.project_id = $1 AND ($2::text IS NULL OR s.status = $2) AND ($3::text IS NULL OR s.system_type = $3) \
     ORDER BY s.name LIMIT $4 OFFSET $5"
);
const SYSTEM: &str = system_rows!("s.id = $1");

macro_rules! checklist_rows {
    ($rest:expr) => {
        concat!(
            "SELECT c.id, c.system_id, c.kind, c.title, c.stage_code, c.description, c.created_by, ",
            "c.metadata::text AS metadata, ",
            moment!("c.created_at"),
            " AS created_at, ",
            moment!("c.updated_at"),
            " AS updated_at FROM oe_commissioning_checklist c WHERE ",
            $rest
        )
    };
}

const CHECKLISTS: &str =
    checklist_rows!("c.system_id = $1 AND ($2::text IS NULL OR c.kind = $2) ORDER BY c.kind, c.created_at");

macro_rules! item_rows {
    ($rest:expr) => {
        concat!(
            "SELECT i.id, i.checklist_id, i.sequence, i.description, i.status, i.result_note, i.verified_by, ",
            "i.verified_at, i.metadata::text AS metadata, ",
            moment!("i.created_at"),
            " AS created_at, ",
            moment!("i.updated_at"),
            " AS updated_at FROM oe_commissioning_checklist_item i WHERE ",
            $rest
        )
    };
}

const ITEMS: &str = item_rows!("i.checklist_id = $1 ORDER BY i.sequence, i.created_at");

macro_rules! issue_rows {
    ($rest:expr) => {
        concat!(
            "SELECT i.id, i.system_id, i.description, i.severity, i.status, i.resolution, i.raised_by, i.closed_by, ",
            "i.closed_at, i.metadata::text AS metadata, ",
            moment!("i.created_at"),
            " AS created_at, ",
            moment!("i.updated_at"),
            " AS updated_at FROM oe_commissioning_issue i WHERE ",
            $rest
        )
    };
}

const ISSUES: &str =
    issue_rows!("i.system_id = $1 AND ($2::text IS NULL OR i.status = $2) ORDER BY i.status, i.created_at DESC");

mod write;

/// The statuses of the functional items of some systems, counted.
const FUNCTIONAL: &str = "SELECT c.system_id, i.status, count(*) FROM oe_commissioning_checklist_item i \
    JOIN oe_commissioning_checklist c ON i.checklist_id = c.id \
    WHERE c.system_id = ANY($1) AND c.kind = 'functional' GROUP BY c.system_id, i.status";

const CRITICAL: &str = "SELECT system_id, count(*) FROM oe_commissioning_issue \
    WHERE system_id = ANY($1) AND severity = 'critical' AND status = 'open' GROUP BY system_id";

fn window(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)
}

/// The readiness of each system, in the order asked.
async fn readiness(ctx: &Ctx, ids: &[String]) -> Result<Vec<Readiness>, Stop> {
    if ids.is_empty() {
        return Ok(Vec::new());
    }
    let counted: Vec<(String, String, i64)> =
        sqlx::query_as(FUNCTIONAL).bind(ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    let critical: Vec<(String, i64)> = sqlx::query_as(CRITICAL).bind(ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    let critical: HashMap<String, i64> = critical.into_iter().collect();
    let mut statuses: HashMap<String, Vec<(String, i64)>> = HashMap::new();
    for (system, status, count) in counted {
        statuses.entry(system).or_default().push((status, count));
    }
    Ok(ids
        .iter()
        .map(|id| {
            let counted = statuses.get(id).map_or(&[][..], Vec::as_slice);
            Readiness::of(counted, critical.get(id).copied().unwrap_or(0))
        })
        .collect())
}

async fn systems(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let page = window(&ctx)?;
    let mut rows: Vec<System> = sqlx::query_as(SYSTEMS)
        .bind(project)
        .bind(ctx.query("status"))
        .bind(ctx.query("type"))
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let ids: Vec<String> = rows.iter().map(|row| row.id.0.clone()).collect();
    for (row, ready) in rows.iter_mut().zip(readiness(&ctx, &ids).await?) {
        row.readiness = Some(ready);
    }
    Reply::json(&rows)
}

/// The system a path names, once the caller is let into its project. An unknown id is Python's to refuse.
async fn owned(ctx: &Ctx, user: &Principal, id: &str) -> Result<System, Stop> {
    let row: Option<System> = sqlx::query_as(SYSTEM).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python translates this refusal"))?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    Ok(row)
}

async fn system(ctx: Ctx, user: Principal) -> Outcome {
    let mut row = owned(&ctx, &user, ctx.id("system_id")?).await?;
    row.readiness = readiness(&ctx, std::slice::from_ref(&row.id.0)).await?.pop();
    Reply::json(&row)
}

async fn readiness_of(ctx: Ctx, user: Principal) -> Outcome {
    let row = owned(&ctx, &user, ctx.id("system_id")?).await?;
    let ready = readiness(&ctx, std::slice::from_ref(&row.id.0)).await?.pop();
    Reply::json(&ready)
}

/// The records of one parent, narrowed by one optional word of the query.
async fn narrowed<T>(ctx: &Ctx, query: &'static str, parent: &str, word: Option<&str>) -> Outcome
where
    T: for<'r> FromRow<'r, PgRow> + Serialize + Send + Unpin,
{
    let rows: Vec<T> = sqlx::query_as(query).bind(parent).bind(word).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

async fn checklists(ctx: Ctx, user: Principal) -> Outcome {
    let system = owned(&ctx, &user, ctx.id("system_id")?).await?;
    narrowed::<Checklist>(&ctx, CHECKLISTS, &system.id.0, ctx.query("kind")).await
}

async fn issues(ctx: Ctx, user: Principal) -> Outcome {
    let system = owned(&ctx, &user, ctx.id("system_id")?).await?;
    narrowed::<Issue>(&ctx, ISSUES, &system.id.0, ctx.query("status")).await
}

async fn items(ctx: Ctx, user: Principal) -> Outcome {
    let checklist = ctx.id("checklist_id")?;
    let system: Option<String> = sqlx::query_scalar("SELECT system_id FROM oe_commissioning_checklist WHERE id = $1")
        .bind(checklist)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let system = system.ok_or(Stop::Forward("Python translates this refusal"))?;
    owned(&ctx, &user, &system).await?;
    let rows: Vec<Item> = sqlx::query_as(ITEMS).bind(checklist).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

/// Keys in the order the database gave them.
struct Counts(Vec<(String, i64)>);

impl Serialize for Counts {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.collect_map(self.0.iter().map(|(name, count)| (name, count)))
    }
}

#[derive(Serialize)]
struct Stats {
    total_systems: i64,
    by_status: Counts,
    by_type: Counts,
    commissioned: i64,
    open_issues: i64,
    open_critical_issues: i64,
    average_readiness_pct: f64,
}

const BY_STATUS: &str = "SELECT status, count(*) FROM oe_commissioning_system WHERE project_id = $1 GROUP BY status";
const BY_TYPE: &str =
    "SELECT system_type, count(*) FROM oe_commissioning_system WHERE project_id = $1 GROUP BY system_type";
const OPEN: &str = "SELECT count(*), count(*) FILTER (WHERE i.severity = 'critical') FROM oe_commissioning_issue i \
    JOIN oe_commissioning_system s ON i.system_id = s.id WHERE s.project_id = $1 AND i.status = 'open'";
/// The systems the average covers, in the order Python adds them.
const AVERAGED: &str = "SELECT id FROM oe_commissioning_system WHERE project_id = $1 ORDER BY name LIMIT 10000";

async fn stats(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let by_status: Vec<(String, i64)> =
        sqlx::query_as(BY_STATUS).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let by_type: Vec<(String, i64)> =
        sqlx::query_as(BY_TYPE).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let (open_issues, open_critical_issues): (i64, i64) =
        sqlx::query_as(OPEN).bind(project).fetch_one(&ctx.pool).await.map_err(failed)?;
    let ids: Vec<String> = sqlx::query_scalar(AVERAGED).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let ready = readiness(&ctx, &ids).await?;
    let percents: Vec<f64> = ready.iter().map(Readiness::percent).collect();
    Reply::json(&Stats {
        total_systems: by_status.iter().map(|(_, count)| count).sum(),
        commissioned: by_status.iter().find(|(name, _)| name == "commissioned").map_or(0, |(_, count)| *count),
        by_status: Counts(by_status),
        by_type: Counts(by_type),
        open_issues,
        open_critical_issues,
        average_readiness_pct: percent_sum(&percents),
    })
}
