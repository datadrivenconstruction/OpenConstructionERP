//! Recorded progress and the plan it is held against, and the planned figure of one zone.

mod rollup;
mod write;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop, ask, projects,
    stored::{Fraction, Id, Record, Stored},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: None, rule: Rule::Shared };
    let of_readers = Access::Project { permission: Some("progress.read"), rule: Rule::Shared };
    let of_planners = Access::ProjectInBody { permission: Some("progress.plan_edit"), rule: Rule::Shared };
    let of_record = Access::NoProject { permission: None, reason: "the handler checks the project" };
    Module::new("progress")
        .get("list_entries", "/api/v1/progress/entries/", of_project, State::On, list_entries)
        .reading(|ctx| Entries::read(ctx).map(drop))
        .get("get_entry", "/api/v1/progress/entries/{entry_id}", of_record, State::On, get_entry)
        .get("get_cumulative", "/api/v1/progress/cumulative/", of_project, State::On, rollup::cumulative)
        .reading(|ctx| ask::id(ctx, "boq_position_id").map(drop))
        .get(
            "get_position_summary",
            "/api/v1/progress/position/{position_id}/summary",
            of_record,
            State::On,
            rollup::position_summary,
        )
        .reading(|ctx| ask::required(ask::id(ctx, "project_id")?).map(drop))
        .get("get_s_curve", "/api/v1/progress/s-curve/", of_project, State::On, rollup::s_curve)
        .get(
            "get_quantity_variance",
            "/api/v1/progress/quantity-variance/",
            of_readers,
            State::On,
            rollup::quantity_variance,
        )
        .get("list_recordable_positions", "/api/v1/progress/positions/", of_readers, State::On, rollup::recordable)
        .reading(|ctx| rollup::picker(ctx).map(drop))
        .get("list_plan", "/api/v1/progress/plan/", of_project, State::On, list_plan)
        .write_body(
            "upsert_zone_plan",
            Method::POST,
            "/api/v1/progress/zones/plan",
            of_planners,
            State::On,
            write::zone_plan,
        )
        .get("list_zone_plan", "/api/v1/progress/zones/plan", of_readers, State::On, list_zone_plan)
        .reading(|ctx| page(ctx).map(drop))
        .get("zone_entries", "/api/v1/progress/zones/entries", of_readers, State::On, zone_entries)
        .reading(|ctx| ask::required(ask::id(ctx, "location_id")?).and(page(ctx)).map(drop))
}

macro_rules! entry {
    () => {
        concat!(
            "SELECT t.id, t.project_id, t.boq_position_id, t.period_label, ",
            "t.percent_complete::float8 AS percent_complete, t.notes, t.recorded_by, ",
            oe_core::moment!("t.recorded_at"),
            " AS recorded_at, t.geo_lat::float8 AS geo_lat, t.geo_lon::float8 AS geo_lon, ",
            "COALESCE(NULLIF(t.photos::text, 'null'), '[]') AS photos, ",
            "COALESCE(NULLIF(t.metadata::text, 'null'), '{}') AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at, t.location_id, t.activity_id, t.work_package, t.quantity_done ",
            "FROM oe_progress_entry t "
        )
    };
}

#[derive(Debug, Serialize, FromRow)]
struct Entry {
    id: Id,
    project_id: Id,
    boq_position_id: Option<Id>,
    period_label: String,
    percent_complete: Fraction,
    notes: Option<String>,
    recorded_by: Option<String>,
    recorded_at: String,
    geo_lat: Option<Fraction>,
    geo_lon: Option<Fraction>,
    photos: Stored<Vec<String>>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
    /// Findings of a write, so a read has none.
    #[sqlx(skip)]
    validation_warnings: [Value; 0],
    location_id: Option<Id>,
    activity_id: Option<Id>,
    work_package: Option<String>,
    quantity_done: Option<Money>,
}

#[derive(Debug, Serialize)]
struct Paged<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

struct Entries<'a> {
    position: Option<&'a str>,
    period: Option<&'a str>,
    offset: i64,
    limit: i64,
}

impl<'a> Entries<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            position: ask::id(ctx, "boq_position_id")?,
            period: ctx.query("period_label"),
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 500)?.unwrap_or(100),
        })
    }
}

/// `offset` and `limit` of the zone lists.
fn page(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    Ok((offset, ask::whole(ctx, "limit", 1, 500)?.unwrap_or(500)))
}

async fn list_entries(ctx: Ctx, _user: Principal) -> Outcome {
    let asked = Entries::read(&ctx)?;
    let rows: Vec<Entry> = sqlx::query_as(concat!(
        entry!(),
        "WHERE t.project_id = $1 AND ($2::text IS NULL OR t.boq_position_id = $2) ",
        "AND ($3::text IS NULL OR t.period_label = $3) ORDER BY t.recorded_at, t.seq LIMIT $4 OFFSET $5"
    ))
    .bind(ctx.project()?)
    .bind(asked.position)
    .bind(asked.period)
    .bind(asked.limit)
    .bind(asked.offset)
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&rows)
}

async fn get_entry(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Entry> = sqlx::query_as(concat!(entry!(), "WHERE t.id = $1"))
        .bind(ctx.id("entry_id")?)
        .fetch_optional(&ctx.pool)
        .await?;
    let row = row.ok_or(Stop::Forward("no such record"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}

#[derive(Debug, Serialize, FromRow)]
struct Plan {
    id: Id,
    project_id: Id,
    period_label: String,
    planned_pct: Fraction,
    notes: Option<String>,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    validation_warnings: [Value; 0],
}

async fn list_plan(ctx: Ctx, _user: Principal) -> Outcome {
    let rows: Vec<Plan> = sqlx::query_as(concat!(
        "SELECT t.id, t.project_id, t.period_label, t.planned_pct::float8 AS planned_pct, t.notes, ",
        oe_core::moment!("t.created_at"),
        " AS created_at, ",
        oe_core::moment!("t.updated_at"),
        " AS updated_at FROM oe_progress_plan t WHERE t.project_id = $1 AND t.location_id IS NULL ",
        "ORDER BY t.period_label"
    ))
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&rows)
}

#[derive(Debug, Serialize, FromRow)]
struct ZonePlan {
    id: Id,
    project_id: Id,
    location_id: Option<Id>,
    period_label: String,
    planned_pct: Fraction,
}

async fn list_zone_plan(ctx: Ctx, _user: Principal) -> Outcome {
    let (offset, limit) = page(&ctx)?;
    let project = ctx.project()?;
    let rows: Vec<ZonePlan> = sqlx::query_as(
        "SELECT t.id, t.project_id, t.location_id, t.period_label, t.planned_pct::float8 AS planned_pct \
         FROM oe_progress_plan t WHERE t.project_id = $1 AND t.location_id IS NOT NULL \
         ORDER BY t.location_id, t.period_label LIMIT $2 OFFSET $3",
    )
    .bind(project)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await?;
    let total: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_progress_plan WHERE project_id = $1 AND location_id IS NOT NULL")
            .bind(project)
            .fetch_one(&ctx.pool)
            .await?;
    Reply::json(&Paged { items: rows, total, offset, limit })
}

async fn zone_entries(ctx: Ctx, _user: Principal) -> Outcome {
    let location = ask::required(ask::id(&ctx, "location_id")?)?;
    let (offset, limit) = page(&ctx)?;
    let project = ctx.project()?;
    let rows: Vec<Entry> = sqlx::query_as(concat!(
        entry!(),
        "WHERE t.project_id = $1 AND t.location_id = $2 ORDER BY t.seq DESC LIMIT $3 OFFSET $4"
    ))
    .bind(project)
    .bind(location)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await?;
    let total: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_progress_entry WHERE project_id = $1 AND location_id = $2")
            .bind(project)
            .bind(location)
            .fetch_one(&ctx.pool)
            .await?;
    Reply::json(&Paged { items: rows, total, offset, limit })
}
