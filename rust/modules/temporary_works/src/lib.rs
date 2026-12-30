//! Temporary works: the items of a project and the permits issued against them.

mod records;

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, stored::failed};
use records::{
    TemporaryWorksItemResponse, TemporaryWorksPermitResponse, temporary_works_item_response,
    temporary_works_permit_response,
};

const TYPES: &[&str] = &[
    "falsework",
    "formwork",
    "propping",
    "excavation_support",
    "scaffold",
    "facade_retention",
    "crane_base",
    "edge_protection",
    "dewatering",
    "hoarding",
    "other",
];
const ITEM_STATUSES: &[&str] = &[
    "identified",
    "design_brief",
    "design_submitted",
    "design_checked",
    "approved_to_load",
    "loaded",
    "in_use",
    "approved_to_strike",
    "struck",
    "removed",
    "on_hold",
];
const CHECK_CATEGORIES: &[&str] = &["0", "1", "2", "3"];
const PERMIT_STATUSES: &[&str] = &["draft", "issued", "active", "expired", "closed"];

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("temporary_works.read"), rule: Rule::Shared };
    Module::new("temporary_works")
        .get("items", "/api/v1/temporary-works/projects/{project_id}/items", of_project, State::On, items)
        .reading(|ctx| item_filters(ctx).map(drop))
        .get("item", "/api/v1/temporary-works/projects/{project_id}/items/{item_id}", of_project, State::On, item)
        .get("permits", "/api/v1/temporary-works/projects/{project_id}/permits", of_project, State::On, permits)
        .reading(|ctx| permit_filters(ctx).map(drop))
}

type ItemFilters<'a> = (Option<&'a str>, Option<&'a str>, Option<&'a str>);

fn item_filters(ctx: &Ctx) -> Result<ItemFilters<'_>, Stop> {
    Ok((
        ask::one_of(ctx, "tw_type", TYPES)?,
        ask::one_of(ctx, "status", ITEM_STATUSES)?,
        ask::one_of(ctx, "category", CHECK_CATEGORIES)?,
    ))
}

async fn items(ctx: Ctx, _: Principal) -> Outcome {
    let (kind, status, category) = item_filters(&ctx)?;
    let rows: Vec<TemporaryWorksItemResponse> =
        ask::Select::new(concat!("SELECT ", temporary_works_item_response!(), "FROM oe_temp_works_item t"))
            .only("t.project_id =", Some(ctx.project()?))
            .only("t.tw_type =", kind)
            .only("t.status =", status)
            .only("t.design_check_category =", category)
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
        temporary_works_item_response!(),
        "FROM oe_temp_works_item t WHERE t.id = $1 AND t.project_id = $2"
    );
    let found: Option<TemporaryWorksItemResponse> = sqlx::query_as(SQL)
        .bind(ctx.id("item_id")?)
        .bind(ctx.project()?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&found.ok_or(Stop::Forward("no such item, which Python says"))?)
}

fn permit_filters(ctx: &Ctx) -> Result<(Option<&str>, Option<&str>), Stop> {
    Ok((ask::id(ctx, "item_id")?, ask::one_of(ctx, "status", PERMIT_STATUSES)?))
}

async fn permits(ctx: Ctx, _: Principal) -> Outcome {
    let (item, status) = permit_filters(&ctx)?;
    let project = ctx.project()?;
    if let Some(item) = item {
        let here: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_temp_works_item WHERE id = $1 AND project_id = $2)")
                .bind(item)
                .bind(project)
                .fetch_one(&ctx.pool)
                .await?;
        if !here {
            return Err(Stop::Forward("an item of another project, which Python says"));
        }
    }
    let rows: Vec<TemporaryWorksPermitResponse> =
        ask::Select::new(concat!("SELECT ", temporary_works_permit_response!(), "FROM oe_temp_works_permit t"))
            .only("t.project_id =", Some(project))
            .only("t.item_id =", item)
            .only("t.status =", status)
            .page("t.created_at", i64::MAX, 0)
            .build_query_as()
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    Reply::json(&rows)
}
