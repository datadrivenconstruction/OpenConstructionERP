//! Multi-year capital plans with their envelopes and scenarios, which belong to no project.
//!
//! Items, comparisons and summaries stay with Python, as do a plan that is not on file and a
//! list narrowed to a portfolio node.

use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, State, Stop, ask, moment,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;

const READ: &str = "capital_plan.read";

#[must_use]
pub fn module() -> Module {
    let portfolio = Access::NoProject { permission: Some(READ), reason: "portfolio plans, which belong to no project" };
    Module::new("capital_plan")
        .get("list_plans", "/api/v1/capital-plan/plans/", Access::Permission(READ), State::On, list_plans)
        .get("get_plan", "/api/v1/capital-plan/plans/{plan_id}/", portfolio, State::On, get_plan)
        .get("list_envelopes", "/api/v1/capital-plan/plans/{plan_id}/envelopes/", portfolio, State::On, list_envelopes)
        .get("list_scenarios", "/api/v1/capital-plan/plans/{plan_id}/scenarios/", portfolio, State::On, list_scenarios)
}

#[derive(Serialize)]
struct Page<T: Serialize> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

#[derive(Serialize, FromRow)]
struct Plan {
    id: Id,
    node_id: Option<Id>,
    name: String,
    currency: String,
    start_year: i32,
    horizon_years: i32,
    created_by: Option<Id>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Envelope {
    id: Id,
    plan_id: Id,
    year: i32,
    amount: Money,
    label: String,
}

#[derive(Serialize, FromRow)]
struct Scenario {
    id: Id,
    plan_id: Id,
    name: String,
    is_baseline: bool,
    notes: String,
    created_at: String,
    updated_at: String,
}

/// `SELECT` of plans from `t`, with what follows it.
macro_rules! plans {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, t.node_id, t.name, t.currency, t.start_year, t.horizon_years, t.created_by, \
             t.metadata::text AS metadata, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_capital_plan t ",
            $tail
        )
    };
}

/// The offset and limit asked for, the limit being `usual` when none is.
fn window(ctx: &Ctx, usual: i64, most: i64) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    Ok((offset, ask::whole(ctx, "limit", 1, most)?.unwrap_or(usual)))
}

async fn list_plans(ctx: Ctx, _: Principal) -> Outcome {
    if ctx.query("node_id").is_some() {
        return Err(Stop::Forward("plans of a portfolio node"));
    }
    let (offset, limit) = window(&ctx, 200, 500)?;
    let items: Vec<Plan> = sqlx::query_as(plans!("ORDER BY t.start_year DESC, t.name, t.id OFFSET $1 LIMIT $2"))
        .bind(offset)
        .bind(limit)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let total: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_capital_plan").fetch_one(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Page { items, total, offset, limit })
}

async fn plan(ctx: &Ctx) -> Result<Plan, Stop> {
    let id = ctx.id("plan_id")?;
    let found: Option<Plan> =
        sqlx::query_as(plans!("WHERE t.id = $1")).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    found.ok_or(Stop::Forward("no such capital plan"))
}

async fn get_plan(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&plan(&ctx).await?)
}

async fn list_envelopes(ctx: Ctx, _: Principal) -> Outcome {
    let (offset, limit) = window(&ctx, 500, 1000)?;
    plan(&ctx).await?;
    let id = ctx.id("plan_id")?;
    let items: Vec<Envelope> = sqlx::query_as(
        "SELECT t.id, t.plan_id, t.year, t.amount, t.label FROM oe_capital_plan_envelope t \
         WHERE t.plan_id = $1 ORDER BY t.year, t.label OFFSET $2 LIMIT $3",
    )
    .bind(id)
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_capital_plan_envelope WHERE plan_id = $1")
        .bind(id)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Page { items, total, offset, limit })
}

async fn list_scenarios(ctx: Ctx, _: Principal) -> Outcome {
    let (offset, limit) = window(&ctx, 200, 500)?;
    plan(&ctx).await?;
    let id = ctx.id("plan_id")?;
    let items: Vec<Scenario> = sqlx::query_as(concat!(
        "SELECT t.id, t.plan_id, t.name, t.is_baseline, t.notes, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_capital_plan_scenario t \
         WHERE t.plan_id = $1 ORDER BY t.is_baseline DESC, t.created_at OFFSET $2 LIMIT $3"
    ))
    .bind(id)
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_capital_plan_scenario WHERE plan_id = $1")
        .bind(id)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Page { items, total, offset, limit })
}
