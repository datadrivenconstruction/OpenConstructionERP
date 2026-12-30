//! Mobilisation before construction: the plan of a project and its readiness items.

mod records;

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, stored::failed};
use records::{SitePrepItemResponse, SitePrepPlanResponse, site_prep_item_response, site_prep_plan_response};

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
    Module::new("site_prep")
        .get("plan", "/api/v1/site-prep/projects/{project_id}/plan", of_project, State::On, plan)
        .get("items", "/api/v1/site-prep/projects/{project_id}/items", of_project, State::On, items)
        .reading(|ctx| filters(ctx).map(drop))
        .get("item", "/api/v1/site-prep/projects/{project_id}/items/{item_id}", of_project, State::On, item)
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
    const SQL: &str = concat!(
        "SELECT ",
        site_prep_item_response!(),
        "FROM oe_site_prep_item t WHERE t.id = $1 AND t.project_id = $2"
    );
    let found: Option<SitePrepItemResponse> = sqlx::query_as(SQL)
        .bind(ctx.id("item_id")?)
        .bind(ctx.project()?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&found.ok_or(Stop::Forward("no such item, which Python says"))?)
}
