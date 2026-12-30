//! The cost explorer: the state of its index of resources.

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, State, Stop};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let access = Access::Permission("cost_explorer.read");
    Module::new("cost_explorer").get("index_status", "/api/v1/cost-explorer/status", access, State::On, index_status)
}

#[derive(Serialize)]
struct Status {
    indexed_edges: i64,
    cost_items: i64,
    unindexed_regions: [(); 0],
}

const COUNTS: &str = "SELECT (SELECT count(*) FROM oe_cost_item_resource), (SELECT count(*) FROM oe_costs_item)";
const LEFT_OUT: &str = "SELECT EXISTS (SELECT region FROM oe_costs_item WHERE region <> '' \
     EXCEPT SELECT region FROM oe_cost_item_resource)";

async fn index_status(ctx: Ctx, _: Principal) -> Outcome {
    let (indexed_edges, cost_items): (i64, i64) = sqlx::query_as(COUNTS).fetch_one(&ctx.pool).await?;
    if indexed_edges > 0 && cost_items > 0 {
        let left_out: bool = sqlx::query_scalar(LEFT_OUT).fetch_one(&ctx.pool).await?;
        if left_out {
            return Err(Stop::Forward("a region whose items Python has to look into"));
        }
    }
    Reply::json(&Status { indexed_edges, cost_items, unindexed_regions: [] })
}
