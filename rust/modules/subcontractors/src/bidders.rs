//! Firms for a trade, the preferred ones first and then the nearest to the site.

use std::{
    cmp::Ordering,
    collections::{HashMap, HashSet},
};

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask,
    json::one_decimal,
    num::Num,
    stored::{Id, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::of_project;

const RULES: &str = "bidder_search";

pub(crate) fn routes(module: Module) -> Module {
    module.get(
        "bidder_search",
        "/api/v1/subcontractors/bidder-search",
        Access::NoProject {
            permission: Some("subcontractors.read"),
            reason: "the handler checks the project named in the query",
        },
        State::On,
        search,
    )
}

#[derive(FromRow)]
struct Firm {
    id: Id,
    legal_name: String,
    trade_name: Option<String>,
    trade_categories: Stored<Vec<String>>,
    prequalification_status: String,
    address: Option<Stored<Value>>,
    is_blocked: bool,
}

#[derive(Serialize)]
struct Row {
    id: Id,
    legal_name: String,
    trade_name: Option<String>,
    trade_categories: Vec<String>,
    prequalification_status: String,
    city: Option<String>,
    has_coordinates: bool,
    distance_km: Option<Num>,
    within_radius: Option<bool>,
    is_favourite: bool,
}

/// A validation result, flattened.
#[derive(Serialize)]
pub(crate) struct Judged {
    pub rule_id: &'static str,
    pub severity: &'static str,
    pub passed: bool,
    pub message: String,
    pub element_ref: Option<String>,
    pub suggestion: Option<String>,
}

#[derive(Serialize)]
struct Found {
    items: Vec<Row>,
    total: usize,
    radius_km: Option<Num>,
    site_has_coordinates: bool,
    without_coordinates: usize,
    hidden_blocked: usize,
    validation: Vec<Judged>,
}

/// A number of a query that Python certainly reads alike.
pub(crate) fn amount(ctx: &Ctx, name: &str) -> Result<Option<Num>, Stop> {
    const ODD: Stop = Stop::Forward("a number in a query that Python may refuse");
    let Some(text) = ctx.query(name) else { return Ok(None) };
    let digit = |b: Option<&u8>| b.is_some_and(u8::is_ascii_digit);
    let plain = text.bytes().all(|b| b.is_ascii_digit() || b == b'.');
    if !plain || text.len() > 20 || !digit(text.as_bytes().first()) || !digit(text.as_bytes().last()) {
        return Err(ODD);
    }
    Num::read(text)?.map(Some).ok_or(ODD)
}

/// `distance_km`: kilometres along the surface between two points in degrees.
fn distance(from: (f64, f64), to: (f64, f64)) -> f64 {
    let [lat1, lon1, lat2, lon2] = [from.0, from.1, to.0, to.1].map(f64::to_radians);
    let (up, over) = (((lat2 - lat1) / 2.0).sin(), ((lon2 - lon1) / 2.0).sin());
    let h = up * up + lat1.cos() * lat2.cos() * (over * over);
    2.0 * 6371.0088 * h.sqrt().min(1.0).asin()
}

async fn site(ctx: &Ctx, project: &str) -> Result<Option<(f64, f64)>, Stop> {
    let sql = "SELECT lat::float8, lon::float8 FROM oe_geo_hub_anchor WHERE project_id = $1";
    let found: Option<(f64, f64)> = sqlx::query_as(sql).bind(project).fetch_optional(&ctx.pool).await?;
    Ok(found.filter(|(lat, lon)| *lat != 0.0 || *lon != 0.0))
}

fn city(address: Option<Stored<Value>>) -> Result<Option<String>, Stop> {
    let Some(Stored(Value::Object(mut address))) = address else { return Ok(None) };
    match address.remove("city") {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(city)) => Ok(Some(city).filter(|city| !city.is_empty())),
        Some(_) => Err(Stop::Forward("a city that is no text")),
    }
}

async fn search(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?;
    let trade = ask::text(&ctx, "trade", 0, 120)?.filter(|trade| !trade.is_empty());
    let radius = amount(&ctx, "radius_km")?;
    let preferred = ask::flag(&ctx, "favourites_only")?.unwrap_or(false);
    let all = ask::flag(&ctx, "include_outside")?.unwrap_or(false);
    let needle = ask::text(&ctx, "search", 0, 200)?.map(|text| py_strip(text).to_lowercase());
    if let Some(radius) = radius
        && (!radius.is_positive() || radius.compare(Num::new(20000, 0))? == Ordering::Greater)
    {
        return Err(Stop::Forward("a radius that Python refuses"));
    }
    if let Some(project) = project {
        of_project(&ctx, &user, project).await?;
    }
    let mut firms: Vec<Firm> = sqlx::query_as(
        "SELECT t.id, t.legal_name, t.trade_name, \
                COALESCE(NULLIF(t.trade_categories::text, 'null'), '[]') AS trade_categories, \
                t.prequalification_status, NULLIF(t.address::text, 'null') AS address, t.is_blocked \
           FROM oe_subcontractors_subcontractor t WHERE t.is_active ORDER BY t.legal_name, t.id LIMIT 2000",
    )
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let listed = firms.len();
    firms.retain(|firm| !firm.is_blocked);
    let hidden_blocked = listed - firms.len();
    let sql = "SELECT subcontractor_id::text FROM oe_subcontractors_favourite WHERE $1::text IS NULL OR trade = $1";
    let favourites: Vec<String> = sqlx::query_scalar(sql).bind(trade).fetch_all(&ctx.pool).await?;
    let favourites: HashSet<String> = favourites.into_iter().collect();
    firms.retain(|firm| {
        let trades = &firm.trade_categories.0;
        let has = |text: &str, needle: &str| text.to_lowercase().contains(needle);
        let named = |needle: &String| {
            has(&firm.legal_name, needle)
                || has(firm.trade_name.as_deref().unwrap_or(""), needle)
                || trades.iter().any(|one| has(one, needle))
        };
        trade.is_none_or(|trade| trades.iter().any(|one| one == trade))
            && needle.as_ref().is_none_or(named)
            && (!preferred || favourites.contains(&firm.id.0))
    });
    let ids: Vec<&str> = firms.iter().map(|firm| firm.id.0.as_str()).collect();
    let places: Vec<(String, f64, f64)> = sqlx::query_as(
        "SELECT subcontractor_id::text, lat::float8, lon::float8 FROM oe_subcontractors_firm_location \
          WHERE subcontractor_id = ANY($1)",
    )
    .bind(&ids)
    .fetch_all(&ctx.pool)
    .await?;
    let places: HashMap<String, (f64, f64)> = places.into_iter().map(|(id, lat, lon)| (id, (lat, lon))).collect();
    let site = match project {
        Some(project) => site(&ctx, project).await?,
        None => None,
    };

    let (mut items, mut outside) = (Vec::new(), Vec::new());
    for firm in firms {
        let place = places.get(&firm.id.0);
        let away = match (place, site) {
            (Some(place), Some(site)) => Some(Num::of_float(one_decimal(distance(site, *place)))?),
            _ => None,
        };
        let within = match (away, radius) {
            (Some(away), Some(radius)) => Some(away.compare(radius)?.is_le()),
            _ => None,
        };
        if let (Some(away), Some(false)) = (away, within) {
            outside.push((firm.legal_name.clone(), firm.id.0.clone(), away));
            if !all {
                continue;
            }
        }
        items.push(Row {
            is_favourite: favourites.contains(&firm.id.0),
            id: firm.id,
            legal_name: firm.legal_name,
            trade_name: firm.trade_name,
            trade_categories: firm.trade_categories.0,
            prequalification_status: firm.prequalification_status,
            city: city(firm.address)?,
            has_coordinates: place.is_some(),
            distance_km: away,
            within_radius: within,
        });
    }
    // Distances have one decimal each, so they compare as floats do.
    let mut keyed = Vec::with_capacity(items.len());
    for row in items {
        let away = row.distance_km.map(Num::float).transpose()?;
        keyed.push(((!row.is_favourite, away.is_none()), away.unwrap_or(0.0), row.legal_name.to_lowercase(), row));
    }
    keyed.sort_by(|a, b| a.0.cmp(&b.0).then(a.1.total_cmp(&b.1)).then_with(|| a.2.cmp(&b.2)));
    let items: Vec<Row> = keyed.into_iter().map(|(.., row)| row).collect();

    let mut validation = Vec::new();
    if let Some(radius) = radius.filter(|_| all && !outside.is_empty()) {
        const RULE: &str = "tender.recipient_outside_radius";
        ctx.state.runs_as_shipped(RULES)?;
        let texts = ctx.texts("core/validation/messages")?;
        let limit = radius.round_even(0)?.to_string();
        for (name, id, away) in outside {
            let away = away.round_even(0)?.to_string();
            validation.push(Judged {
                rule_id: RULE,
                severity: "info",
                passed: false,
                message: texts.say(&format!("{RULE}.fail"), &[("distance", &away), ("radius", &limit)])?,
                element_ref: Some(if name.is_empty() { id } else { name }),
                suggestion: Some(texts.say(&format!("{RULE}.suggestion"), &[])?),
            });
        }
    }
    Reply::json(&Found {
        total: items.len(),
        radius_km: radius,
        site_has_coordinates: site.is_some(),
        without_coordinates: items.iter().filter(|row| !row.has_coordinates).count(),
        hidden_blocked,
        validation,
        items,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Values of the Python function.
    #[test]
    fn kilometres() {
        let munich = (48.137_43, 11.575_49);
        assert_eq!(one_decimal(distance(munich, munich)), 0.0);
        assert_eq!(one_decimal(distance((0.0, 0.0), (0.0, 1.0))), 111.2);
        assert_eq!(one_decimal(distance((90.0, 0.0), (-90.0, 0.0))), 20015.1);
    }
}
