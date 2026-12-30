//! The stored rows, with amounts written as they are stored.

use oe_core::{
    Ctx, Money, Outcome, Principal, Reply, Rule, Stop, ask, projects,
    stored::{Id, failed},
};
use serde::Serialize;

macro_rules! system {
    () => {
        concat!(
            "SELECT s.id, s.name, s.system_type, s.supplier, s.material, s.reuses_max, s.unit_rate, ",
            "s.erect_strike_rate, s.strip_time_days, s.rate_basis, s.typical_reuses, s.cycle_days, s.currency, ",
            "s.notes, s.tenant_id, ",
            oe_core::moment!("s.created_at"),
            " AS created_at, ",
            oe_core::moment!("s.updated_at"),
            " AS updated_at FROM oe_formwork_system s "
        )
    };
}

macro_rules! assignment {
    () => {
        concat!(
            "SELECT a.id, a.project_id, a.boq_position_id, a.formwork_system_id, a.area_m2, a.reuse_count, ",
            "a.waste_pct, a.computed_unit_cost, a.material_unit_cost, a.labour_unit_cost, a.computed_total, ",
            "a.notes, a.tenant_id, ",
            oe_core::moment!("a.created_at"),
            " AS created_at, ",
            oe_core::moment!("a.updated_at"),
            " AS updated_at, s.name AS system_name, s.system_type, s.material, s.supplier, s.reuses_max, ",
            "s.unit_rate AS system_unit_rate, s.erect_strike_rate, s.strip_time_days, s.rate_basis, ",
            "s.typical_reuses, s.cycle_days, s.currency, ",
            "(SELECT count(*) FROM oe_formwork_schedule_line l WHERE l.assignment_id = a.id) AS schedule_line_count ",
            "FROM oe_formwork_assignment a JOIN oe_formwork_system s ON s.id = a.formwork_system_id "
        )
    };
}

#[derive(sqlx::FromRow, Serialize)]
struct System {
    id: Id,
    name: String,
    system_type: String,
    supplier: Option<String>,
    material: String,
    reuses_max: i32,
    unit_rate: Money,
    erect_strike_rate: Money,
    strip_time_days: i32,
    rate_basis: String,
    typical_reuses: Option<i32>,
    cycle_days: Money,
    currency: String,
    notes: Option<String>,
    tenant_id: Option<Id>,
    created_at: String,
    updated_at: String,
}

#[derive(sqlx::FromRow, Serialize)]
struct Assignment {
    id: Id,
    project_id: Id,
    boq_position_id: Option<Id>,
    formwork_system_id: Id,
    area_m2: Money,
    reuse_count: i32,
    waste_pct: Money,
    computed_unit_cost: Money,
    material_unit_cost: Money,
    labour_unit_cost: Money,
    computed_total: Money,
    notes: Option<String>,
    tenant_id: Option<Id>,
    created_at: String,
    updated_at: String,
    system_name: String,
    system_type: String,
    material: String,
    supplier: Option<String>,
    reuses_max: i32,
    system_unit_rate: Money,
    erect_strike_rate: Money,
    strip_time_days: i32,
    rate_basis: String,
    typical_reuses: Option<i32>,
    cycle_days: Money,
    currency: String,
    schedule_line_count: i64,
}

#[derive(sqlx::FromRow, Serialize)]
struct Line {
    id: Id,
    project_id: Id,
    assignment_id: Id,
    pour_no: i32,
    pour_date: Option<String>,
    level_label: String,
    area_m2: Money,
    notes: Option<String>,
    created_at: String,
    updated_at: String,
}

fn paging(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(ctx, "limit", 1, 500)?.unwrap_or(100);
    Ok((offset, limit))
}

pub async fn list_systems(ctx: Ctx, _: Principal) -> Outcome {
    let (offset, limit) = paging(&ctx)?;
    let filled = |name| ctx.query(name).filter(|value| !value.is_empty());
    let rows: Vec<System> = sqlx::query_as(concat!(
        system!(),
        "WHERE ($1::text IS NULL OR s.system_type = $1) AND ($2::text IS NULL OR s.material = $2) ",
        "AND ($3::text IS NULL OR s.supplier = $3) ORDER BY s.name OFFSET $4 LIMIT $5"
    ))
    .bind(filled("system_type"))
    .bind(filled("material"))
    .bind(filled("supplier"))
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

pub async fn get_system(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<System> = sqlx::query_as(concat!(system!(), "WHERE s.id::text = $1"))
        .bind(ctx.id("system_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such system, which Python says"))?)
}

pub async fn list_assignments(ctx: Ctx, _: Principal) -> Outcome {
    let (offset, limit) = paging(&ctx)?;
    let rows: Vec<Assignment> = sqlx::query_as(concat!(
        assignment!(),
        "WHERE a.project_id::text = $1 ORDER BY a.created_at DESC OFFSET $2 LIMIT $3"
    ))
    .bind(ctx.project()?)
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

/// The assignment named in the path, after the check of its project.
pub async fn open<'a>(ctx: &'a Ctx, user: &Principal) -> Result<&'a str, Stop> {
    let id = ctx.id("assignment_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id::text FROM oe_formwork_assignment WHERE id::text = $1")
            .bind(id)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let project = project.ok_or(Stop::Forward("no such assignment, which Python says"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(id)
}

pub async fn get_assignment(ctx: Ctx, user: Principal) -> Outcome {
    let id = open(&ctx, &user).await?;
    let row: Option<Assignment> = sqlx::query_as(concat!(assignment!(), "WHERE a.id::text = $1"))
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("an assignment that is gone"))?)
}

pub async fn list_schedule_lines(ctx: Ctx, user: Principal) -> Outcome {
    let id = open(&ctx, &user).await?;
    let rows: Vec<Line> = sqlx::query_as(concat!(
        "SELECT l.id, l.project_id, l.assignment_id, l.pour_no, l.pour_date::text AS pour_date, l.level_label, ",
        "l.area_m2, l.notes, ",
        oe_core::moment!("l.created_at"),
        " AS created_at, ",
        oe_core::moment!("l.updated_at"),
        " AS updated_at FROM oe_formwork_schedule_line l WHERE l.assignment_id::text = $1 ORDER BY l.pour_no"
    ))
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}
