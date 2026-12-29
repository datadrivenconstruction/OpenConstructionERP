//! The pins of the global map: every project of the user that has a place, from its anchor or
//! from the coordinates on its address.

use oe_core::{
    Ctx, Money, Outcome, Principal, Reply, Stop, ask,
    stored::{Id, failed},
    text,
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;

#[derive(FromRow)]
struct Found {
    project_id: Id,
    project_name: String,
    project_type: Option<String>,
    status: Option<String>,
    project_address: Option<String>,
    anchor_id: Option<Id>,
    lat: Option<Money>,
    lon: Option<Money>,
    alt: Option<Money>,
    region_code: Option<String>,
    address: Option<String>,
}

#[derive(Serialize)]
struct Pin {
    project_id: Id,
    project_name: String,
    anchor_id: Option<Id>,
    lat: String,
    lon: String,
    alt: String,
    region_code: Option<String>,
    address: Option<String>,
    project_type: Option<String>,
    status: Option<String>,
    project_address_text: Option<String>,
}

/// `$1` is the user, `$2` whether that is an administrator. A project without a company
/// belongs to the default one.
const PINS: &str = "\
    SELECT p.id AS project_id, p.name AS project_name, p.project_type, p.status, p.address::text AS project_address, \
           a.id AS anchor_id, a.lat, a.lon, a.alt, a.region_code, a.address \
      FROM oe_projects_project p LEFT JOIN oe_geo_hub_anchor a ON a.project_id = p.id \
     WHERE p.status != 'archived' \
       AND ($2 OR p.owner_id = $1 \
            OR p.id IN (SELECT t.project_id FROM oe_teams_team t \
                          JOIN oe_teams_membership m ON m.team_id = t.id WHERE m.user_id = $1) \
            OR EXISTS (SELECT 1 FROM oe_legal_entities_member c WHERE c.user_id = $1 \
                        AND c.legal_entity_id = COALESCE(p.legal_entity_id, \
                            (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)))) \
       AND (a.id IS NOT NULL \
            OR (p.address ->> 'lat' IS NOT NULL AND (p.address ->> 'lng' IS NOT NULL OR p.address ->> 'lon' IS NOT NULL))) \
     ORDER BY p.created_at DESC, p.id DESC LIMIT $3";

pub(crate) async fn list_anchored_projects(ctx: Ctx, user: Principal) -> Outcome {
    let limit = ask::whole(&ctx, "limit", 1, 50_000)?.unwrap_or(1000);
    let found: Vec<Found> = sqlx::query_as(PINS)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(limit)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut pins = Vec::with_capacity(found.len());
    for row in found {
        pins.extend(pin(row)?);
    }
    Reply::json(&pins)
}

fn pin(row: Found) -> Result<Option<Pin>, Stop> {
    let stored: Value = match &row.project_address {
        Some(text) => serde_json::from_str(text).map_err(|_| Stop::Forward("an address of another shape"))?,
        None => Value::Null,
    };
    let fields = stored.as_object();
    let project_address_text = fields.map(line).unwrap_or_default();
    let (lat, lon, alt, region_code, address) = match (&row.anchor_id, row.lat, row.lon, row.alt) {
        (Some(_), Some(lat), Some(lon), Some(alt)) => {
            (lat.to_string(), lon.to_string(), alt.to_string(), row.region_code, row.address)
        }
        _ => {
            let Some(fields) = fields else { return Ok(None) };
            let Some((lat, lon)) = place(fields)? else { return Ok(None) };
            (lat, lon, "0".to_owned(), region(fields)?, None)
        }
    };
    Ok(Some(Pin {
        project_id: row.project_id,
        project_name: row.project_name,
        anchor_id: row.anchor_id,
        lat,
        lon,
        alt,
        region_code,
        address,
        project_type: row.project_type,
        status: row.status,
        project_address_text,
    }))
}

/// The address in one line, as Python joins it.
fn line(fields: &Map<String, Value>) -> Option<String> {
    let either = |first: &str, second: &str| {
        fields.get(first).filter(|value| oe_core::json::truthy(value)).or_else(|| fields.get(second))
    };
    let parts = [
        fields.get("street"),
        either("house_number", "houseNumber"),
        either("postal_code", "postcode"),
        fields.get("city"),
        fields.get("state"),
        fields.get("country"),
    ];
    let line: Vec<&str> =
        parts.into_iter().filter_map(|part| part?.as_str()).filter(|part| !text::py_strip(part).is_empty()).collect();
    Some(line.join(", ")).filter(|line| !line.is_empty())
}

/// `lat` and `lng` or `lon` of an address, in the digits of `Decimal(str(value))`. Nothing for
/// a missing or impossible one; a spelling that is not certain goes to Python.
fn place(fields: &Map<String, Value>) -> Result<Option<(String, String)>, Stop> {
    let given = |name: &str| fields.get(name).filter(|value| !value.is_null());
    let (Some(lat), Some(lon)) = (given("lat"), given("lng").or_else(|| given("lon"))) else { return Ok(None) };
    let (lat, lon) = (digits(lat)?, digits(lon)?);
    let within = |written: &str, most: f64| written.parse::<f64>().is_ok_and(|number| number.abs() <= most);
    Ok((within(&lat, 90.0) && within(&lon, 180.0)).then_some((lat, lon)))
}

fn digits(value: &Value) -> Result<String, Stop> {
    let unsure = Stop::Forward("a coordinate that Python may write differently");
    let written = match value {
        Value::Number(number) if oe_core::stored::alike(value) => number.to_string(),
        Value::String(written) => written.clone(),
        _ => return Err(unsure),
    };
    let unsigned = written.strip_prefix('-').unwrap_or(&written);
    let (whole, part) = unsigned.split_once('.').map_or((unsigned, None), |(whole, part)| (whole, Some(part)));
    let number = |text: &str| !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit());
    let plain = number(whole)
        && (whole == "0" || !whole.starts_with('0'))
        && part.is_none_or(number)
        // Exactly on a limit a float cannot tell the digits behind it, and Decimal turns
        // to an exponent below 0.000001.
        && written.len() <= 15
        && !(whole == "0" && part.is_some_and(|part| part.starts_with("000000")));
    if plain { Ok(written) } else { Err(unsure) }
}

fn region(fields: &Map<String, Value>) -> Result<Option<String>, Stop> {
    match fields.get("country_code").and_then(Value::as_str) {
        Some(code) if !text::py_strip(code).is_empty() => {
            if code.is_ascii() {
                Ok(Some(code.to_ascii_uppercase()))
            } else {
                Err(Stop::Forward("a country code Python may capitalise differently"))
            }
        }
        _ => Ok(None),
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn placed(address: Value) -> Option<(String, String)> {
        place(address.as_object().unwrap()).unwrap()
    }

    #[test]
    fn coordinates_keep_their_digits() {
        let both = |lat: &str, lon: &str| Some((lat.to_owned(), lon.to_owned()));
        assert_eq!(placed(json!({"lat": 48.1, "lng": 11})), both("48.1", "11"));
        assert_eq!(placed(json!({"lat": "48.10", "lng": null, "lon": "-0.0"})), both("48.10", "-0.0"));
        assert_eq!(placed(json!({"lat": 90.5, "lng": 1})), None);
        assert_eq!(placed(json!({"lat": 1})), None);
        for other in ["1e5", " 48", "048", "NaN", "0.0000001", "90.0000000000000001"] {
            assert!(place(json!({"lat": other, "lng": 1}).as_object().unwrap()).is_err(), "{other}");
        }
    }

    #[test]
    fn one_line_of_an_address() {
        let address = json!({"street": "Weg", "house_number": "", "houseNumber": "7", "city": " ", "country": "DE"});
        assert_eq!(line(address.as_object().unwrap()).as_deref(), Some("Weg, 7, DE"));
    }
}
