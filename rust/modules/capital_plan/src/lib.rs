//! Multi-year capital plans with their envelopes and scenarios, which belong to no project, and
//! the writes of all of them and of their items.
//!
//! Summaries, the copy of a scenario and the import of projects stay with Python, as do a
//! plan or a scenario that is not on file and a list narrowed to a portfolio node.

mod compare;
mod funding;
mod write;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, State, Stop, ask, moment,
    num::Num,
    stored::{Id, Record, Shape, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

const READ: &str = "capital_plan.read";
const WRITE: &str = "capital_plan.write";

#[must_use]
pub fn module() -> Module {
    let portfolio = Access::NoProject { permission: Some(READ), reason: "portfolio plans, which belong to no project" };
    let of_items =
        Access::NoProject { permission: Some(READ), reason: "the handler leaves out items of other projects" };
    let author = Access::Permission(WRITE);
    // An item of a project the caller cannot open is checked by the handlers, not the plan.
    let manages = Access::NoProject { permission: Some(WRITE), reason: "a plan belongs to no project" };
    Module::new("capital_plan")
        .get("list_plans", "/api/v1/capital-plan/plans/", Access::Permission(READ), State::On, list_plans)
        .get("get_plan", "/api/v1/capital-plan/plans/{plan_id}/", portfolio, State::On, get_plan)
        .get("list_envelopes", "/api/v1/capital-plan/plans/{plan_id}/envelopes/", portfolio, State::On, list_envelopes)
        .get("list_scenarios", "/api/v1/capital-plan/plans/{plan_id}/scenarios/", portfolio, State::On, list_scenarios)
        .get("list_items", "/api/v1/capital-plan/scenarios/{scenario_id}/items/", of_items, State::On, list_items)
        .get("compare", "/api/v1/capital-plan/plans/{plan_id}/compare/", portfolio, State::On, compare::read)
        .get(
            "get_summary",
            "/api/v1/capital-plan/scenarios/{scenario_id}/summary/",
            of_items,
            State::On,
            funding::summary,
        )
        .write(
            "autofund",
            Method::POST,
            "/api/v1/capital-plan/scenarios/{scenario_id}/autofund/",
            of_items,
            State::On,
            funding::suggest,
        )
        .write_body("create_plan", Method::POST, "/api/v1/capital-plan/plans/", author, State::On, write::create_plan)
        .write_body(
            "patch_plan",
            Method::PATCH,
            "/api/v1/capital-plan/plans/{plan_id}/",
            manages,
            State::On,
            write::patch_plan,
        )
        .write(
            "delete_plan",
            Method::DELETE,
            "/api/v1/capital-plan/plans/{plan_id}/",
            manages,
            State::On,
            write::delete_plan,
        )
        .write_body(
            "replace_envelopes",
            Method::PUT,
            "/api/v1/capital-plan/plans/{plan_id}/envelopes/",
            manages,
            State::On,
            write::replace_envelopes,
        )
        .write_body(
            "create_scenario",
            Method::POST,
            "/api/v1/capital-plan/plans/{plan_id}/scenarios/",
            manages,
            State::On,
            write::create_scenario,
        )
        .write_body(
            "patch_scenario",
            Method::PATCH,
            "/api/v1/capital-plan/plans/{plan_id}/scenarios/{scenario_id}/",
            manages,
            State::On,
            write::patch_scenario,
        )
        .write(
            "delete_scenario",
            Method::DELETE,
            "/api/v1/capital-plan/plans/{plan_id}/scenarios/{scenario_id}/",
            manages,
            State::On,
            write::delete_scenario,
        )
        .write_body(
            "create_item",
            Method::POST,
            "/api/v1/capital-plan/scenarios/{scenario_id}/items/",
            manages,
            State::On,
            write::create_item,
        )
        .write_body(
            "apply_statuses",
            Method::PATCH,
            "/api/v1/capital-plan/scenarios/{scenario_id}/items/",
            manages,
            State::On,
            write::apply_statuses,
        )
        .write_body(
            "patch_item",
            Method::PATCH,
            "/api/v1/capital-plan/items/{item_id}/",
            manages,
            State::On,
            write::patch_item,
        )
        .write(
            "delete_item",
            Method::DELETE,
            "/api/v1/capital-plan/items/{item_id}/",
            manages,
            State::On,
            write::delete_item,
        )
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

#[derive(Serialize, FromRow)]
struct Item {
    id: Id,
    scenario_id: Id,
    project_id: Option<Id>,
    title: String,
    priority: i32,
    start_year: i32,
    duration_years: i32,
    total_cost: Money,
    phasing: Stored<Vec<Share>>,
    status: String,
    score: Option<i32>,
}

/// The cost of one year, which is stored as a text.
#[derive(Serialize)]
#[serde(transparent)]
struct Share(Num);

impl Shape for Share {
    fn read(value: Value) -> Option<Self> {
        value.as_str().and_then(|text| Num::read(text).ok().flatten()).map(Self)
    }
}

/// Whether the user `$2` sees the item `t`, or an administrator, which `$3` says.
macro_rules! seen_as {
    () => {
        "($3::bool OR t.project_id IS NULL \
             OR t.project_id IN (SELECT j.id FROM oe_projects_project j WHERE j.owner_id = $2 \
             OR j.id IN (SELECT g.project_id FROM oe_teams_membership m JOIN oe_teams_team g ON g.id = m.team_id \
                         WHERE m.user_id = $2) \
             OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
                IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $2)))"
    };
}

pub(crate) use seen_as;

/// The items of the scenario `$1` that the user sees.
macro_rules! seen {
    ($what:literal, $tail:literal) => {
        concat!("SELECT ", $what, " FROM oe_capital_plan_item t WHERE t.scenario_id = $1 AND ", seen_as!(), " ", $tail)
    };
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

pub(crate) use plans;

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

async fn list_items(ctx: Ctx, user: Principal) -> Outcome {
    let (offset, limit) = window(&ctx, 1000, 5000)?;
    let id = ctx.id("scenario_id")?;
    let known: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_capital_plan_scenario WHERE id = $1)")
        .bind(id)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    if !known {
        return Err(Stop::Forward("no such scenario"));
    }
    let items: Vec<Item> = sqlx::query_as(seen!(
        "t.id, t.scenario_id, t.project_id, t.title, t.priority, t.start_year, t.duration_years, t.total_cost, \
         t.phasing_json::text AS phasing, t.status, t.score",
        "ORDER BY t.priority, t.start_year, t.title, t.id OFFSET $4 LIMIT $5"
    ))
    .bind(id)
    .bind(&user.id)
    .bind(user.is_admin())
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar(seen!("count(*)", ""))
        .bind(id)
        .bind(&user.id)
        .bind(user.is_admin())
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Page { items, total, offset, limit })
}
