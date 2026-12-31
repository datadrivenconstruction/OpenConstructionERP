//! One cost code catalogue per standard, for the countries of the companies and of a bundle.

use std::{collections::HashSet, sync::LazyLock};

use oe_core::{Ctx, Outcome, Principal, Reply, Rule, Stop, ask, projects};
use serde::Serialize;
use serde_json::{Map, Value};

static MARKETS: LazyLock<Map<String, Value>> = LazyLock::new(|| {
    let file: Value =
        serde_json::from_str(include_str!("../../../../backend/app/core/country_data/central_purchasing.json"))
            .expect("the file Python reads is JSON");
    file.get("markets")
        .and_then(Value::as_object)
        .map(|markets| {
            markets
                .iter()
                .filter(|(_, market)| market.is_object())
                .map(|(country, market)| (country.to_uppercase(), market.clone()))
                .collect()
        })
        .unwrap_or_default()
});

#[derive(Serialize)]
struct Catalogue {
    standard: Option<Value>,
    label: Option<Value>,
    countries: Vec<String>,
    codes: Vec<Value>,
}

fn codes_of(market: &Value) -> Option<&Value> {
    market.get("codes").filter(|codes| !codes.is_null())
}

fn catalogue(country: &str) -> Option<Catalogue> {
    let market = MARKETS.get(&oe_core::text::py_strip(country).to_uppercase())?;
    let inherited = || {
        let from = market.get("inherit").and_then(Value::as_str).filter(|from| !from.is_empty())?;
        codes_of(MARKETS.get(&from.to_uppercase())?)
    };
    Some(Catalogue {
        standard: market.get("standard").cloned(),
        label: market.get("label").cloned(),
        countries: vec![country.to_uppercase()],
        codes: codes_of(market).or_else(inherited).and_then(Value::as_array).cloned().unwrap_or_default(),
    })
}

const COMPANIES: &str = "\
    SELECT country_code FROM oe_legal_entities_entity \
     WHERE is_active IS TRUE AND country_code <> '' ORDER BY is_default DESC";

pub(crate) fn hidden() -> Stop {
    Stop::Forward("a bundle Python refuses")
}

/// The projects of a bundle the caller may open. Another company's bundle is a missing one, which Python says.
pub(crate) async fn open(
    ctx: &Ctx,
    user: &Principal,
    bundle: &str,
    creator: Option<&str>,
) -> Result<Vec<String>, Stop> {
    let members: Vec<String> = sqlx::query_scalar(MEMBERS).bind(bundle).fetch_all(&ctx.pool).await?;
    if creator != Some(user.id.as_str()) && !user.is_admin() {
        if members.is_empty() {
            return Err(hidden());
        }
        for project in &members {
            projects::check(&ctx.pool, project, user, Rule::Shared).await.map_err(|_| hidden())?;
        }
    }
    Ok(members)
}

const BUNDLE: &str = "SELECT created_by FROM oe_central_purchasing_bundle WHERE id = $1";

const MEMBERS: &str = "SELECT project_id FROM oe_central_purchasing_project WHERE bundle_id = $1";

const COUNTRIES: &str = "SELECT country_code FROM oe_projects_project WHERE id = ANY($1)";

/// The countries of a bundle's projects.
async fn of_bundle(ctx: &Ctx, user: &Principal, bundle: &str) -> Result<Vec<Option<String>>, Stop> {
    let creator: Option<Option<String>> = sqlx::query_scalar(BUNDLE).bind(bundle).fetch_optional(&ctx.pool).await?;
    let creator = creator.ok_or_else(hidden)?;
    let members = open(ctx, user, bundle, creator.as_deref()).await?;
    Ok(sqlx::query_scalar(COUNTRIES).bind(&members).fetch_all(&ctx.pool).await?)
}

pub(crate) async fn catalogues(ctx: Ctx, user: Principal) -> Outcome {
    let bundle = ask::id(&ctx, "bundle_id")?;
    let mut countries: Vec<Option<String>> = sqlx::query_scalar(COMPANIES).fetch_all(&ctx.pool).await?;
    if let Some(bundle) = bundle {
        countries.extend(of_bundle(&ctx, &user, bundle).await?);
    }
    let mut seen = HashSet::new();
    let list: Vec<Catalogue> = countries
        .iter()
        .filter_map(|country| catalogue(country.as_deref()?))
        .filter(|found| seen.insert(found.standard.as_ref().map(ToString::to_string)))
        .collect();
    Reply::json(&list)
}
