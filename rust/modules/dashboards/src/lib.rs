//! Dashboards: the registers of data snapshots and saved presets. What reads the data files of a
//! snapshot stays in Python.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

// Every row belongs to a tenant, which today is the user who made it. A token that names another
// tenant is one this server does not accept, so the tenant is always the user's own id.
#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: None, rule: Rule::Shared };
    let own = Access::NoProject { permission: None, reason: "only rows of the caller's own tenant are read" };
    Module::new("dashboards")
        .get("list_snapshots", "/api/v1/dashboards/projects/{project_id}/snapshots", of_project, State::On, snapshots)
        .reading(|ctx| page(ctx, 100, 500).map(drop))
        .get("get_snapshot_timeline", "/api/v1/dashboards/snapshots/timeline", of_project, State::On, timeline)
        .reading(|ctx| timeline_limit(ctx).map(drop))
        .get("get_snapshot", "/api/v1/dashboards/snapshots/{snapshot_id}", own, State::On, snapshot)
        .get("list_presets", "/api/v1/dashboards/presets", own, State::On, presets)
        .reading(|ctx| Visible::read(ctx).map(drop))
        .get("get_preset", "/api/v1/dashboards/presets/{preset_id}", own, State::On, preset)
}

fn page(ctx: &Ctx, default: i64, most: i64) -> Result<(i64, i64), Stop> {
    let limit = ask::whole(ctx, "limit", 1, most)?.unwrap_or(default);
    Ok((limit, ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0)))
}

/// A cursor is a date and time in any form Python's validator takes, which is left to it.
fn timeline_limit(ctx: &Ctx) -> Result<i64, Stop> {
    if ctx.query("before").is_some() {
        return Err(Stop::Forward("a timeline cursor"));
    }
    Ok(ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50))
}

#[derive(Serialize)]
struct Listed<T> {
    total: i64,
    items: Vec<T>,
}

macro_rules! summary_columns {
    () => {
        concat!(
            "t.id, t.project_id, t.label, t.total_entities, t.total_categories, ",
            "t.summary_stats::text AS summary_stats, t.created_by_user_id, ",
            moment!("t.created_at"),
            " AS created_at"
        )
    };
}

#[derive(Serialize, FromRow)]
struct Summary {
    id: Id,
    project_id: Id,
    label: String,
    total_entities: i32,
    total_categories: i32,
    summary_stats: Stored<Record>,
    created_by_user_id: Id,
    created_at: String,
}

impl Summary {
    /// Python promises whole numbers here and makes them out of other things, or refuses.
    fn check(self) -> Result<Self, Stop> {
        let whole = |value: &Value| value.is_i64();
        if self.summary_stats.0.values().all(whole) {
            Ok(self)
        } else {
            Err(Stop::Forward("statistics in another form"))
        }
    }
}

async fn snapshots(ctx: Ctx, user: Principal) -> Outcome {
    let (limit, offset) = page(&ctx, 100, 500)?;
    let project = ctx.project()?;
    let total: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_dashboards_snapshot WHERE project_id = $1 AND tenant_id = $2")
            .bind(project)
            .bind(&user.id)
            .fetch_one(&ctx.pool)
            .await
            .map_err(failed)?;
    let rows: Vec<Summary> = sqlx::query_as(concat!(
        "SELECT ",
        summary_columns!(),
        " FROM oe_dashboards_snapshot t WHERE t.project_id = $1 AND t.tenant_id = $2 ",
        "ORDER BY t.created_at DESC LIMIT $3 OFFSET $4"
    ))
    .bind(project)
    .bind(&user.id)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let items = rows.into_iter().map(Summary::check).collect::<Result<_, _>>()?;
    Reply::json(&Listed { total, items })
}

#[derive(Serialize, FromRow)]
struct Moment {
    id: Id,
    project_id: Id,
    label: String,
    created_at: String,
    created_by_user_id: Id,
    parent_snapshot_id: Option<Id>,
    total_entities: i32,
    total_categories: i32,
    source_file_count: i32,
    schema_hash: Option<String>,
    completeness_score: Option<i32>,
}

#[derive(Serialize)]
struct Timeline {
    project_id: String,
    items: Vec<Moment>,
    next_before: Option<String>,
}

async fn timeline(ctx: Ctx, user: Principal) -> Outcome {
    let limit = timeline_limit(&ctx)?;
    let project = ctx.project()?;
    // The navigator never has a hash or a score at hand, so both are always empty.
    let items: Vec<Moment> = sqlx::query_as(concat!(
        "SELECT t.id, t.project_id, t.label, ",
        moment!("t.created_at"),
        " AS created_at, t.created_by_user_id, t.parent_snapshot_id, t.total_entities, t.total_categories, ",
        "CASE WHEN json_typeof(t.source_files_json::json) = 'array' ",
        "THEN json_array_length(t.source_files_json::json) END AS source_file_count, ",
        "NULL::text AS schema_hash, NULL::int4 AS completeness_score ",
        "FROM oe_dashboards_snapshot t WHERE t.project_id = $1 AND t.tenant_id = $2 ",
        "ORDER BY t.created_at DESC LIMIT $3"
    ))
    .bind(project)
    .bind(&user.id)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let full = i64::try_from(items.len()).is_ok_and(|count| count >= limit);
    let next_before = items.last().filter(|_| full).map(|last| last.created_at.clone());
    Reply::json(&Timeline { project_id: project.to_owned(), items, next_before })
}

#[derive(Serialize, FromRow)]
struct SourceFile {
    id: Id,
    original_name: String,
    format: String,
    discipline: Option<String>,
    entity_count: i32,
    bytes_size: i64,
    converter_notes: Stored<Record>,
}

#[derive(Serialize, FromRow)]
struct Detail {
    #[serde(flatten)]
    #[sqlx(flatten)]
    summary: Summary,
    parquet_dir: String,
    parent_snapshot_id: Option<Id>,
    #[sqlx(skip)]
    source_files: Vec<SourceFile>,
}

async fn snapshot(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("snapshot_id")?;
    let found: Option<Detail> = sqlx::query_as(concat!(
        "SELECT ",
        summary_columns!(),
        ", t.parquet_dir, t.parent_snapshot_id FROM oe_dashboards_snapshot t WHERE t.id = $1 AND t.tenant_id = $2"
    ))
    .bind(id)
    .bind(&user.id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut found = found.ok_or(Stop::Forward("Python words the refusal"))?;
    found.summary = found.summary.check()?;
    found.source_files = sqlx::query_as(
        "SELECT id, original_name, format, discipline, entity_count, bytes_size::int8 AS bytes_size, \
                converter_notes::text AS converter_notes \
           FROM oe_dashboards_source_file WHERE snapshot_id = $1 ORDER BY created_at",
    )
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&found)
}

macro_rules! preset_columns {
    () => {
        concat!(
            "SELECT t.id, t.tenant_id, t.project_id, t.owner_id, t.name, t.description, t.kind, ",
            "t.config_json::text AS config_json, t.shared_with_project, t.sync_status, ",
            moment!("t.last_sync_check_at"),
            " AS last_sync_check_at, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_dashboards_preset t "
        )
    };
}

const KINDS: [&str; 2] = ["preset", "collection"];
const SYNC: [&str; 3] = ["synced", "stale", "needs_review"];

#[derive(Serialize, FromRow)]
struct Preset {
    id: Id,
    tenant_id: Option<String>,
    project_id: Option<Id>,
    owner_id: Id,
    name: String,
    description: Option<String>,
    kind: String,
    config_json: Stored<Record>,
    shared_with_project: bool,
    sync_status: String,
    last_sync_check_at: Option<String>,
    created_at: String,
    updated_at: String,
}

impl Preset {
    fn check(self) -> Result<Self, Stop> {
        let known = KINDS.contains(&self.kind.as_str()) && SYNC.contains(&self.sync_status.as_str());
        if known { Ok(self) } else { Err(Stop::Forward("a preset that Python refuses")) }
    }
}

struct Visible<'a> {
    project: Option<&'a str>,
    kind: Option<&'a str>,
    limit: i64,
    offset: i64,
}

impl<'a> Visible<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let (limit, offset) = page(ctx, 100, 500)?;
        Ok(Self { project: ask::id(ctx, "project_id")?, kind: ask::one_of(ctx, "kind", &KINDS)?, limit, offset })
    }
}

// Own rows, and the collections shared with a project. A named project narrows both.
macro_rules! visible {
    () => {
        "WHERE (t.owner_id = $1 OR (t.kind = 'collection' AND t.shared_with_project \
                 AND ($2::text IS NULL OR t.project_id = $2))) \
           AND t.tenant_id = $1 AND ($2::text IS NULL OR t.project_id = $2 OR t.project_id IS NULL) \
           AND ($3::text IS NULL OR t.kind = $3) "
    };
}

async fn presets(ctx: Ctx, user: Principal) -> Outcome {
    let ask = Visible::read(&ctx)?;
    let total: i64 = sqlx::query_scalar(concat!("SELECT count(*) FROM oe_dashboards_preset t ", visible!()))
        .bind(&user.id)
        .bind(ask.project)
        .bind(ask.kind)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let rows: Vec<Preset> =
        sqlx::query_as(concat!(preset_columns!(), visible!(), "ORDER BY t.created_at DESC LIMIT $4 OFFSET $5"))
            .bind(&user.id)
            .bind(ask.project)
            .bind(ask.kind)
            .bind(ask.limit)
            .bind(ask.offset)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    let items = rows.into_iter().map(Preset::check).collect::<Result<_, _>>()?;
    Reply::json(&Listed { total, items })
}

async fn preset(ctx: Ctx, user: Principal) -> Outcome {
    let found: Option<Preset> = sqlx::query_as(concat!(
        preset_columns!(),
        "WHERE t.id = $1 AND t.tenant_id = $2 ",
        "AND (t.owner_id = $2 OR (t.kind = 'collection' AND t.shared_with_project))"
    ))
    .bind(ctx.id("preset_id")?)
    .bind(&user.id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&found.ok_or(Stop::Forward("Python words the refusal"))?.check()?)
}
