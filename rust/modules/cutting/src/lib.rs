//! The cutting jobs of a project, the plans computed for them, what a plan would write and the
//! cut lists as they are edited.
//!
//! The imports and the exports stay with Python.

use http::Method;
use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, failed},
};
use serde::Serialize;
use sqlx::FromRow;

mod offcuts;
mod proposal;
mod single;
mod validate;
mod write;

const READ: &str = "cutting.read";
const WRITE: Option<&str> = Some("cutting.write");
const JOB: &str = "/api/v1/cutting/jobs/{job_id}";

#[must_use]
pub fn module() -> Module {
    let project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let job = Access::NoProject { permission: Some(READ), reason: "the handler checks the project of the job" };
    let plan = Access::NoProject { permission: Some(READ), reason: "the handler checks the project of the plan" };
    let new = Access::ProjectInBody { permission: WRITE, rule: Rule::Shared };
    let edit = Access::NoProject { permission: WRITE, reason: "the handler checks the project of the job" };
    Module::new("cutting")
        .write_body("create_job", Method::POST, "/api/v1/cutting/jobs/", new, State::On, write::create_job)
        .write_body("update_job", Method::PATCH, JOB, edit, State::On, write::update_job)
        .write("delete_job", Method::DELETE, JOB, edit, State::On, write::delete_job)
        .write_body(
            "replace_pieces",
            Method::PUT,
            "/api/v1/cutting/jobs/{job_id}/pieces",
            edit,
            State::On,
            write::replace_pieces,
        )
        .write_body(
            "replace_stocks",
            Method::PUT,
            "/api/v1/cutting/jobs/{job_id}/stocks",
            edit,
            State::On,
            write::replace_stocks,
        )
        .get("list_jobs", "/api/v1/cutting/jobs/", project, State::On, jobs)
        .get("get_job", "/api/v1/cutting/jobs/{job_id}", job, State::On, single::job)
        .get("list_plans", "/api/v1/cutting/jobs/{job_id}/plans", job, State::On, plans)
        .get("validate_job", "/api/v1/cutting/jobs/{job_id}/validate", job, State::On, validate::validate)
        .get("get_plan", "/api/v1/cutting/plans/{plan_id}", plan, State::On, single::plan)
        .get("inventory_offcuts", "/api/v1/cutting/inventory-offcuts/", project, State::On, offcuts::offcuts)
        .reading(|ctx| offcuts::wanted(ctx).map(drop))
        .get("plan_proposal", "/api/v1/cutting/plans/{plan_id}/proposal", plan, State::On, proposal::proposal)
}

#[derive(Serialize)]
struct Page<T: Serialize> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

#[derive(Serialize, FromRow)]
struct Job {
    id: Id,
    project_id: Id,
    name: String,
    kind: String,
    material: String,
    status: String,
    source_type: String,
    piece_count: i64,
    stock_count: i64,
    latest_plan_id: Option<Id>,
    latest_yield_pct: Option<Money>,
    latest_waste_pct: Option<Money>,
    latest_cost: Option<Money>,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Plan {
    id: Id,
    algorithm: String,
    stock_count: i32,
    pieces_unplaced: i32,
    yield_pct: Money,
    waste_pct: Money,
    cost: Money,
    currency: String,
    proven_optimal: bool,
    applied_at: Option<String>,
    inventory_synced_at: Option<String>,
    created_at: String,
}

async fn jobs(ctx: Ctx, _: Principal) -> Outcome {
    let kind = ask::one_of(&ctx, "kind", &["linear", "sheet"])?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 200)?.unwrap_or(50);
    let project = ctx.project()?;
    let items: Vec<Job> = sqlx::query_as(concat!(
        "SELECT t.id, t.project_id, t.name, t.kind, t.material, t.status, t.source_type, \
         (SELECT coalesce(sum(p.quantity), 0)::bigint FROM oe_cutting_piece p WHERE p.job_id = t.id) AS piece_count, \
         (SELECT count(*) FROM oe_cutting_stock s WHERE s.job_id = t.id) AS stock_count, \
         l.id AS latest_plan_id, l.yield_pct AS latest_yield_pct, l.waste_pct AS latest_waste_pct, \
         l.cost AS latest_cost, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_cutting_job t LEFT JOIN LATERAL (SELECT id, yield_pct, waste_pct, cost \
         FROM oe_cutting_plan WHERE job_id = t.id ORDER BY created_at DESC LIMIT 1) l ON true \
         WHERE t.project_id = $1 AND ($2::text IS NULL OR t.kind = $2) \
         ORDER BY t.updated_at DESC OFFSET $3 LIMIT $4"
    ))
    .bind(project)
    .bind(kind)
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_cutting_job t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.kind = $2)",
    )
    .bind(project)
    .bind(kind)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Page { items, total, offset, limit })
}

async fn plans(ctx: Ctx, user: Principal) -> Outcome {
    let job = ctx.id("job_id")?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_cutting_job WHERE id = $1")
        .bind(job)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let project = project.ok_or(Stop::Forward("no such cutting job"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let items: Vec<Plan> = sqlx::query_as(concat!(
        "SELECT t.id, t.algorithm, t.stock_count, t.pieces_unplaced, t.yield_pct, t.waste_pct, t.cost, \
         t.currency, t.proven_optimal, ",
        moment!("t.applied_at"),
        " AS applied_at, ",
        moment!("t.inventory_synced_at"),
        " AS inventory_synced_at, ",
        moment!("t.created_at"),
        " AS created_at FROM oe_cutting_plan t WHERE t.job_id = $1 ORDER BY t.created_at DESC LIMIT 50"
    ))
    .bind(job)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total = items.len() as i64;
    Reply::json(&Page { items, total, offset: 0, limit: total })
}
