//! Costs: how many priced items each region holds.

use std::time::Duration;

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, State};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    Module::new("costs")
        // Off until a comparison shows it to be at least as fast as the cached answer of Python.
        .get("region_stats", "/api/v1/costs/regions/stats/", Access::SignedIn, State::Off, region_stats)
        // The cost search takes its totals from the cache this read fills.
        .warming(Duration::from_secs(30))
}

#[derive(Serialize, sqlx::FromRow)]
struct RegionCount {
    region: String,
    count: i64,
}

/// Shared rows, rows of the caller's own catalogues, and every row for an administrator.
/// `__xlate_` regions are the scratch space of a language change.
const REGION_STATS: &str = r#"
    SELECT region, count(*) AS count FROM oe_costs_item
     WHERE is_active AND region <> '' AND NOT starts_with(region, '__xlate_')
       AND (catalog_id IS NULL OR $2
            OR catalog_id IN (SELECT id FROM oe_costs_catalog WHERE created_by = $1))
     GROUP BY region ORDER BY count(*) DESC, region COLLATE "C""#;

async fn region_stats(ctx: Ctx, user: Principal) -> Outcome {
    let rows: Vec<RegionCount> =
        sqlx::query_as(REGION_STATS).bind(&user.id).bind(user.is_admin()).fetch_all(&ctx.pool).await?;
    Reply::json(&rows)
}
