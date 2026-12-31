//! The cost explorer: the state of its index of resources.

use http::Method;
use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, State, Stop};
use serde::Serialize;

mod prices;
mod works;

#[must_use]
pub fn module() -> Module {
    let access = Access::Permission("cost_explorer.read");
    Module::new("cost_explorer")
        .get("index_status", "/api/v1/cost-explorer/status", access, State::On, index_status)
        .get(
            "price_intelligence",
            "/api/v1/cost-explorer/price-intelligence/{resource_code}",
            Access::NoProject {
                permission: Some("cost_explorer.read"),
                reason: "a resource code names no project; cost items are scoped to the caller",
            },
            State::On,
            prices::price_intelligence,
        )
        .write_body(
            "by_resources",
            Method::POST,
            "/api/v1/cost-explorer/by-resources",
            access,
            State::On,
            works::by_resources,
        )
        .write_body("compare", Method::POST, "/api/v1/cost-explorer/compare", access, State::On, works::compare)
        .write_body(
            "substitute",
            Method::POST,
            "/api/v1/cost-explorer/substitute",
            access,
            State::On,
            works::substitute,
        )
}

#[derive(Serialize)]
struct Status {
    indexed_edges: i64,
    cost_items: i64,
    unindexed_regions: [(); 0],
}

const COUNTS: &str = concat!(
    "SELECT (SELECT count(*) FROM oe_cost_item_resource), (SELECT count(*) FROM oe_costs_item i WHERE ",
    oe_core::visible_costs!("i", "$1", "$2"),
    ")"
);
const LEFT_OUT: &str = concat!(
    "SELECT EXISTS (SELECT i.region FROM oe_costs_item i WHERE i.region <> '' AND ",
    oe_core::visible_costs!("i", "$1", "$2"),
    " EXCEPT SELECT region FROM oe_cost_item_resource)"
);

async fn index_status(ctx: Ctx, user: Principal) -> Outcome {
    let (indexed_edges, cost_items): (i64, i64) =
        sqlx::query_as(COUNTS).bind(&user.id).bind(user.is_admin()).fetch_one(&ctx.pool).await?;
    if indexed_edges > 0 && cost_items > 0 {
        let left_out: bool =
            sqlx::query_scalar(LEFT_OUT).bind(&user.id).bind(user.is_admin()).fetch_one(&ctx.pool).await?;
        if left_out {
            return Err(Stop::Forward("a region whose items Python has to look into"));
        }
    }
    Reply::json(&Status { indexed_edges, cost_items, unindexed_regions: [] })
}
