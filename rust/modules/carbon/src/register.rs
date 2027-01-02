//! The grid factors of the catalogue, the open points of a project's latest inventory and the
//! energy of the branches.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, ask, num::Num, stored::failed};
use serde::Serialize;
use sqlx::FromRow;

use crate::{
    analysis::{Budget, budget_of},
    units::converted,
};

include!("grid.rs");

#[derive(Serialize)]
struct Grid {
    country_code: String,
    year: i64,
    requested_year: i64,
    factor_kg_co2e_per_kwh: &'static str,
    method: &'static str,
    source: &'static str,
    fallback: bool,
}

/// The year asked for, else the nearest before it, else the latest there is.
pub async fn grid_factor(ctx: Ctx, _: Principal) -> Outcome {
    let country = ask::required(ctx.query("country_code"))?;
    let year = ask::required(ask::whole(&ctx, "year", 2000, 2100)?)?;
    if !(2..=8).contains(&country.chars().count()) || !country.is_ascii() {
        return Err(Stop::Forward("a country Python reads or refuses"));
    }
    let code = country.trim().to_uppercase();
    let known = || GRID.iter().filter(|row| row.0 == code);
    let hit = known()
        .find(|row| row.1 == year)
        .or_else(|| known().filter(|row| row.1 <= year).max_by_key(|row| row.1))
        .or_else(|| known().max_by_key(|row| row.1));
    let Some(&(_, found, factor, method, source)) = hit else {
        return Err(Stop::Forward("Python words the unknown country"));
    };
    Reply::json(&Grid {
        country_code: code,
        year: found,
        requested_year: year,
        factor_kg_co2e_per_kwh: factor,
        method,
        source,
        fallback: found != year,
    })
}

// Checks.

const LATEST: &str = "SELECT id FROM oe_carbon_inventory WHERE project_id = $1 ORDER BY created_at DESC, id LIMIT 1";
const CHECKED: &str = "SELECT e.id, coalesce(e.stage, '') AS stage, e.factor_id IS NULL AS unfactored, \
     coalesce(e.factor_value_used, 0) = 0 AS unvalued, coalesce(e.quantity, 0)::text AS quantity, \
     coalesce(e.unit, '') AS unit, f.id IS NOT NULL AS found, \
     coalesce(extract(year FROM current_date)::int - f.factor_set_year > 5, false) AS outdated, \
     coalesce(f.unit_for_factor, '') AS factor_unit, coalesce(d.validity_until < current_date, false) AS expired \
     FROM oe_carbon_embodied_entry e LEFT JOIN oe_carbon_material_factor f ON f.id = e.factor_id \
     LEFT JOIN oe_carbon_epd_record d ON d.id = f.epd_id WHERE e.inventory_id = $1 ORDER BY e.ctid";

#[derive(FromRow)]
struct Checked {
    id: String,
    stage: String,
    unfactored: bool,
    unvalued: bool,
    quantity: String,
    unit: String,
    found: bool,
    outdated: bool,
    factor_unit: String,
    expired: bool,
}

#[derive(Serialize)]
struct Checks<'a> {
    project_id: &'a str,
    inventory_id: Option<String>,
    no_factor: Vec<String>,
    outdated_factor_set: Vec<String>,
    expired_epd: Vec<String>,
    unit_mismatch: Vec<String>,
    budget: Budget,
}

pub async fn checks(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let latest: Option<String> = sqlx::query_scalar(LATEST).bind(project).fetch_optional(&ctx.pool).await?;
    let mut out = Checks {
        project_id: project,
        inventory_id: latest.clone(),
        no_factor: Vec::new(),
        outdated_factor_set: Vec::new(),
        expired_epd: Vec::new(),
        unit_mismatch: Vec::new(),
        budget: budget_of(&ctx, project).await?,
    };
    let rows: Vec<Checked> = match &latest {
        Some(id) => sqlx::query_as(CHECKED).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?,
        None => Vec::new(),
    };
    for row in rows {
        if row.stage == "a1a3" && row.unfactored && row.unvalued {
            out.no_factor.push(row.id);
            continue;
        }
        if row.unfactored || !row.found {
            continue;
        }
        if row.outdated {
            out.outdated_factor_set.push(row.id.clone());
        }
        let quantity = Num::read(&row.quantity)?.ok_or(Stop::Forward("a quantity that is no number"))?;
        // A negative quantity is refused before its unit is looked at.
        if !quantity.is_negative() && converted(quantity, &row.unit, &row.factor_unit, None)?.is_none() {
            out.unit_mismatch.push(row.id.clone());
        }
        if row.expired {
            out.expired_epd.push(row.id);
        }
    }
    Reply::json(&out)
}
