//! Costs: what the cost bases hold, one item of them, and how far its rate can be trusted.

mod browse;
mod catalogs;
mod hazards;
mod item;
mod jobs;
mod number;
mod rates;
mod saved;
mod usage;
mod words;

use std::time::Duration;

use http::{Method, StatusCode};
use oe_core::{Access, Cache, Ctx, Module, Outcome, Principal, Refusal, Reply, State};
use serde::Serialize;
use serde_json::Value;

#[must_use]
pub fn module() -> Module {
    Module::new("costs")
        .shipped("list_available_databases", "/api/v1/costs/available-databases/", Access::SignedIn)
        .or_anonymous()
        .get(
            "read_pricelist_job",
            "/api/v1/costs/import/pricelist/jobs/{job_id}",
            Access::NoProject { permission: Some("costs.create"), reason: "only a job of the signed-in user is read" },
            State::On,
            jobs::pricelist,
        )
        .get("region_stats", "/api/v1/costs/regions/stats/", Access::SignedIn, State::On, region_stats)
        // The cost search takes its totals from the cache this read fills.
        .warming(Duration::from_secs(30))
        .get("regions", "/api/v1/costs/regions/", Access::SignedIn, State::On, browse::regions)
        .get("categories", "/api/v1/costs/categories/", Access::SignedIn, State::On, browse::categories)
        .get("category_tree", "/api/v1/costs/category-tree/", Access::SignedIn, State::On, browse::category_tree)
        .get("catalogs", "/api/v1/costs/catalogs/", Access::Permission("costs.list"), State::On, browse::catalogs)
        .write_body(
            "create_catalog",
            Method::POST,
            "/api/v1/costs/catalogs/",
            Access::NoProject { permission: Some("costs.create"), reason: "a catalogue belongs to a person" },
            State::On,
            catalogs::create,
        )
        .write_body(
            "update_catalog",
            Method::PATCH,
            "/api/v1/costs/catalogs/{catalog_id}",
            Access::NoProject { permission: Some("costs.update"), reason: "a catalogue belongs to a person" },
            State::On,
            catalogs::update,
        )
        .write_body(
            "create_cost_item",
            Method::POST,
            "/api/v1/costs/",
            Access::NoProject {
                permission: Some("costs.create"),
                reason: "the handler checks the owner of the catalogue",
            },
            State::On,
            saved::create,
        )
        .write_body(
            "create_cost_item_from_boq_position",
            Method::POST,
            "/api/v1/costs/from-boq-position/{position_id}/",
            Access::NoProject {
                permission: Some("costs.create"),
                reason: "the handler checks the project of the line",
            },
            State::On,
            saved::from_position,
        )
        .get("item", "/api/v1/costs/{item_id}", ITEM, State::On, item::item)
        .or_anonymous()
        .get("certainty", "/api/v1/costs/{item_id}/certainty/", ITEM, State::On, rates::certainty)
        .or_anonymous()
        .write_body(
            "get_cost_item_certainty_batch",
            Method::POST,
            "/api/v1/costs/certainty/batch/",
            Access::NoProject { permission: None, reason: "Python checks no owner of the items" },
            State::On,
            usage::badges,
        )
        .or_anonymous()
        .write_body(
            "record_cost_item_usage",
            Method::POST,
            "/api/v1/costs/{item_id}/record-usage/",
            Access::NoProject { permission: Some("costs.read"), reason: "the handler checks the project of the body" },
            State::On,
            usage::record,
        )
        .get("regional_adjust", "/api/v1/costs/regional-adjust/", Access::SignedIn, State::On, rates::regional_adjust)
        .or_anonymous()
        .get(
            "regional_indices",
            "/api/v1/costs/regional-indices/",
            Access::SignedIn,
            State::On,
            rates::regional_indices,
        )
        .or_anonymous()
}

const ITEM: Access = Access::NoProject {
    permission: None,
    reason: "a cost item belongs to everybody or to the owner of its catalogue, which its query checks",
};

fn not_found(detail: impl Into<Value>) -> Refusal {
    Refusal::new(StatusCode::NOT_FOUND, detail)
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
