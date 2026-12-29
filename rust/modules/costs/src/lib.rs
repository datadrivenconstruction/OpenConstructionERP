//! Costs: how many priced items each region holds.

use std::time::Duration;

use oe_core::{Access, Cache, Ctx, Module, Outcome, Principal, Reply, State};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    Module::new("costs")
        // Off until a comparison shows it to be at least as fast as the cached answer of Python.
        .get("region_stats", "/api/v1/costs/regions/stats/", Access::SignedIn, State::Off, region_stats)
        // The cost search takes its totals from the cache this read fills.
        .warming(Duration::from_secs(30))
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, sqlx::FromRow)]
struct RegionCount {
    region: String,
    count: i64,
}

/// The shared rows of all regions. Python holds them for an hour and drops them when it writes. A
/// write that does not pass through this server, such as a background import, shows after this time.
static SHARED: Cache<Vec<RegionCount>> = Cache::new(Duration::from_secs(5));

/// `__xlate_` regions are the scratch space of a language change.
macro_rules! counts {
    ($scope:literal) => {
        concat!(
            "SELECT region, count(*) AS count FROM oe_costs_item ",
            "WHERE is_active AND region <> '' AND NOT starts_with(region, '__xlate_') AND ",
            $scope,
            " GROUP BY region"
        )
    };
}

const OF_ALL: &str = counts!("catalog_id IS NULL");
const OF_CATALOGUES: &str = counts!("catalog_id IS NOT NULL");
const OF_OWN_CATALOGUES: &str = counts!("catalog_id IN (SELECT id FROM oe_costs_catalog WHERE created_by = $1)");

/// Largest first, then by code point.
fn merge(shared: &[RegionCount], own: Vec<RegionCount>) -> Vec<RegionCount> {
    let mut all = shared.to_vec();
    for row in own {
        match all.iter_mut().find(|known| known.region == row.region) {
            Some(known) => known.count += row.count,
            None => all.push(row),
        }
    }
    all.sort_by(|a, b| b.count.cmp(&a.count).then_with(|| a.region.cmp(&b.region)));
    all
}

async fn region_stats(ctx: Ctx, user: Principal) -> Outcome {
    let load = async { Ok(sqlx::query_as(OF_ALL).fetch_all(&ctx.pool).await?) };
    let shared = SHARED.get(ctx.writes, load).await?;
    let own = if user.is_admin() {
        sqlx::query_as(OF_CATALOGUES).fetch_all(&ctx.pool).await?
    } else {
        sqlx::query_as(OF_OWN_CATALOGUES).bind(&user.id).fetch_all(&ctx.pool).await?
    };
    Reply::json(&merge(&shared, own))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn adds_the_own_rows() {
        let rows = |rows: &[(&str, i64)]| -> Vec<RegionCount> {
            rows.iter().map(|&(region, count)| RegionCount { region: region.into(), count }).collect()
        };
        assert_eq!(
            merge(&rows(&[("a", 2), ("B", 2), ("c", 5)]), rows(&[("a", 4), ("d", 2)])),
            rows(&[("a", 6), ("c", 5), ("B", 2), ("d", 2)])
        );
        assert!(merge(&[], Vec::new()).is_empty());
    }
}
