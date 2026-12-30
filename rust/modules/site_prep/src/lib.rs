//! Mobilisation before construction: the plan of a project and its readiness items.

mod readiness;
mod records;
mod write;

use http::Method;
use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, stored::failed};
use readiness::Item;
use records::{SitePrepItemResponse, SitePrepPlanResponse, site_prep_item_response, site_prep_plan_response};
use time::{Date, OffsetDateTime};

const CATEGORIES: &[&str] = &[
    "access",
    "accommodation_welfare",
    "temporary_utilities",
    "security_hoarding",
    "temporary_works",
    "environmental_controls",
    "logistics_laydown",
    "permits_consents",
    "inductions_training",
    "other",
];
const STATUSES: &[&str] = &["not_started", "in_progress", "ready", "blocked", "not_applicable"];

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("site_prep.read"), rule: Rule::Shared };
    let write = Access::Project { permission: Some("site_prep.write"), rule: Rule::Shared };
    Module::new("site_prep")
        .get("plan", "/api/v1/site-prep/projects/{project_id}/plan", of_project, State::On, plan)
        .get("items", "/api/v1/site-prep/projects/{project_id}/items", of_project, State::On, items)
        .reading(|ctx| filters(ctx).map(drop))
        .get("item", "/api/v1/site-prep/projects/{project_id}/items/{item_id}", of_project, State::On, item)
        .get("readiness", "/api/v1/site-prep/projects/{project_id}/readiness", of_project, State::On, report)
        .reading(|ctx| ask::day(ctx, "as_of").map(drop))
        .get("gate_status", "/api/v1/site-prep/projects/{project_id}/gate-status", of_project, State::On, gate_status)
        .reading(|ctx| ask::day(ctx, "as_of").map(drop))
        .write_body(
            "update_plan",
            Method::PATCH,
            "/api/v1/site-prep/projects/{project_id}/plan",
            write,
            State::On,
            write::update_plan,
        )
        .write_body(
            "create_item",
            Method::POST,
            "/api/v1/site-prep/projects/{project_id}/items",
            write,
            State::On,
            write::create_item,
        )
        .write_body(
            "update_item",
            Method::PATCH,
            "/api/v1/site-prep/projects/{project_id}/items/{item_id}",
            write,
            State::On,
            write::update_item,
        )
        .write(
            "delete_item",
            Method::DELETE,
            "/api/v1/site-prep/projects/{project_id}/items/{item_id}",
            write,
            State::On,
            write::delete_item,
        )
}

/// The plan and one item, each by its id within its project.
const PLAN: &str =
    concat!("SELECT ", site_prep_plan_response!(), "FROM oe_site_prep_plan t WHERE t.id = $1 AND t.project_id = $2");
const ITEM: &str =
    concat!("SELECT ", site_prep_item_response!(), "FROM oe_site_prep_item t WHERE t.id = $1 AND t.project_id = $2");

/// The items in their order, the planned start and the day the question is about.
async fn facts(ctx: &Ctx) -> Result<(Vec<Item>, Option<Date>, Date), Stop> {
    let as_of = ask::day(ctx, "as_of")?.unwrap_or_else(|| OffsetDateTime::now_utc().date());
    let project = ctx.project()?;
    let target: Option<Option<Date>> =
        sqlx::query_scalar("SELECT target_start_date FROM oe_site_prep_plan WHERE project_id = $1")
            .bind(project)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let items: Vec<Item> = sqlx::query_as(
        "SELECT id, category, status, title, is_gate, due_date FROM oe_site_prep_item \
         WHERE project_id = $1 ORDER BY sort_order, created_at",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Ok((items, target.flatten(), as_of))
}

async fn report(ctx: Ctx, _: Principal) -> Outcome {
    let (items, target, as_of) = facts(&ctx).await?;
    Reply::json(&readiness::report(ctx.project()?, &items, target, as_of)?)
}

async fn gate_status(ctx: Ctx, _: Principal) -> Outcome {
    let (items, target, as_of) = facts(&ctx).await?;
    Reply::json(&readiness::gates(ctx.project()?, &items, target, as_of))
}

async fn plan(ctx: Ctx, _: Principal) -> Outcome {
    const SQL: &str =
        concat!("SELECT ", site_prep_plan_response!(), "FROM oe_site_prep_plan t WHERE t.project_id = $1");
    let found: Option<SitePrepPlanResponse> =
        sqlx::query_as(SQL).bind(ctx.project()?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&found.ok_or(Stop::Forward("no plan, which Python says"))?)
}

type Filters<'a> = (Option<&'a str>, Option<&'a str>);

fn filters(ctx: &Ctx) -> Result<Filters<'_>, Stop> {
    Ok((ask::one_of(ctx, "category", CATEGORIES)?, ask::one_of(ctx, "status", STATUSES)?))
}

async fn items(ctx: Ctx, _: Principal) -> Outcome {
    let (category, status) = filters(&ctx)?;
    let rows: Vec<SitePrepItemResponse> =
        ask::Select::new(concat!("SELECT ", site_prep_item_response!(), "FROM oe_site_prep_item t"))
            .only("t.project_id =", Some(ctx.project()?))
            .only("t.category =", category)
            .only("t.status =", status)
            .page("t.sort_order, t.created_at", i64::MAX, 0)
            .build_query_as()
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    Reply::json(&rows)
}

async fn item(ctx: Ctx, _: Principal) -> Outcome {
    let found: Option<SitePrepItemResponse> = sqlx::query_as(ITEM)
        .bind(ctx.id("item_id")?)
        .bind(ctx.project()?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&found.ok_or(Stop::Forward("no such item, which Python says"))?)
}
