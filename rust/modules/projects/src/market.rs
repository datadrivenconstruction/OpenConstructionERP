//! What follows from the country of a project. The tables are Python's own files.

use std::{
    collections::{HashMap, HashSet},
    sync::LazyLock,
};

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, text::py_strip};
use serde::{Deserialize, Serialize};

use crate::stored::Record;

const UNITS: &str = include_str!("../../../../backend/app/core/country_data/unit_systems.json");
const SUBDIVISIONS: &str = include_str!("../../../../backend/app/core/country_data/subdivisions.json");
const RESOLVER: &str = include_str!("../../../../backend/app/core/country_resolver.py");

#[derive(Deserialize)]
struct Units {
    imperial: Vec<String>,
}

static IMPERIAL: LazyLock<HashSet<String>> = LazyLock::new(|| {
    let units: Units = serde_json::from_str(UNITS).expect("unit_systems.json is checked by a test");
    units.imperial.iter().map(|code| py_strip(code).to_uppercase()).collect()
});

#[derive(Deserialize, Serialize)]
struct Subdivision {
    code: String,
    name: String,
}

#[derive(Deserialize)]
struct Subdivisions {
    countries: HashMap<String, Vec<Subdivision>>,
}

static PARTS: LazyLock<HashMap<String, Vec<Subdivision>>> = LazyLock::new(|| {
    let table: Subdivisions = serde_json::from_str(SUBDIVISIONS).expect("subdivisions.json is checked by a test");
    table.countries.into_iter().map(|(country, parts)| (py_strip(&country).to_uppercase(), parts)).collect()
});

/// The entries of `_RAW_NAME_TO_CODE`: one `"name": "XX",` per line, with JSON's escapes.
fn names() -> impl Iterator<Item = &'static str> {
    let (_, table) = RESOLVER.split_once("_RAW_NAME_TO_CODE: dict[str, str] = {").unwrap_or_default();
    table.lines().map(str::trim).take_while(|line| *line != "}").filter(|line| line.starts_with('"'))
}

fn name_and_code(line: &str) -> Option<(String, &str)> {
    let mut read = serde_json::Deserializer::from_str(line).into_iter::<String>();
    let name = read.next()?.ok()?;
    let code = line[read.byte_offset()..].strip_prefix(": \"")?.split('"').next()?;
    Some((name.to_lowercase(), code))
}

static COUNTRIES: LazyLock<HashMap<String, &str>> = LazyLock::new(|| names().filter_map(name_and_code).collect());

/// The country a region label names.
fn from_region(region: &str) -> Option<String> {
    let text = py_strip(region);
    if text.len() == 2 && text.bytes().all(|b| b.is_ascii_alphabetic()) {
        let code = text.to_ascii_uppercase();
        return Some(if code == "UK" { "GB".into() } else { code });
    }
    COUNTRIES.get(py_strip(&text.to_lowercase())).map(|code| (*code).to_owned())
}

/// The country a request names, by code or else by region.
fn asked(ctx: &Ctx) -> Result<Option<String>, Stop> {
    let text = |name: &str, longest: usize| match ctx.query(name) {
        Some(value) if value.chars().count() > longest => Err(Stop::Forward("a longer text than allowed")),
        value => Ok(value.unwrap_or_default()),
    };
    let (code, region) = (text("country_code", 8)?, text("region", 100)?);
    let code = py_strip(code).to_uppercase();
    Ok(if code.is_empty() { from_region(region) } else { Some(code) })
}

#[derive(Serialize)]
struct UnitSystem {
    unit_system: &'static str,
}

pub async fn unit_system_default(ctx: Ctx, _: Principal) -> Outcome {
    let imperial = asked(&ctx)?.is_some_and(|country| IMPERIAL.contains(&country));
    Reply::json(&UnitSystem { unit_system: if imperial { "imperial" } else { "metric" } })
}

#[derive(Serialize)]
struct Parts<'a> {
    country_code: Option<&'a str>,
    subdivisions: &'a [Subdivision],
}

pub async fn subdivisions(ctx: Ctx, _: Principal) -> Outcome {
    let country = asked(&ctx)?;
    let parts = country.as_ref().and_then(|country| PARTS.get(country)).map_or(&[][..], Vec::as_slice);
    Reply::json(&Parts { country_code: country.as_deref(), subdivisions: parts })
}

/// The one payment form a pack supplies, see `us_pack/billing_forms.py`.
pub const PAYMENT_FORM: &str = "aia-application";

fn form_country(name: &str) -> Option<String> {
    let name = py_strip(name);
    let code = name.to_uppercase();
    if code.chars().count() == 2 && code.chars().all(char::is_alphabetic) {
        return Some(code);
    }
    let known = match name.to_lowercase().as_str() {
        "usa" | "u.s." | "u.s.a." | "united states" | "united states of america" => "US",
        "can" | "canada" => "CA",
        "aus" | "australia" => "AU",
        _ => return None,
    };
    Some(known.to_owned())
}

/// Whether the project may use [`PAYMENT_FORM`]: by its country, else by the one in its address.
pub fn uses_payment_form(country: Option<&str>, address: Option<&Record>) -> Result<bool, Stop> {
    let mut found = country.and_then(form_country);
    if found.is_none() {
        found = match address.and_then(|address| address.get("country")) {
            Some(serde_json::Value::String(name)) => form_country(name),
            Some(other) if oe_core::json::truthy(other) => return Err(Stop::Forward("a country that is no text")),
            _ => None,
        };
    }
    Ok(found.is_some_and(|code| ["US", "CA", "AU"].contains(&code.as_str())))
}

/// Whether the country has a standard layout of the Turkish payment certificate.
pub fn has_certificate(country: Option<&str>) -> bool {
    country.is_some_and(|country| py_strip(country).to_uppercase() == "TR")
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn the_tables_of_python_are_readable() {
        assert!(IMPERIAL.contains("US") && !IMPERIAL.contains("DE"));
        assert!(PARTS["US"].iter().any(|part| part.code == "US-CA" && part.name == "California"));
        assert!(names().count() > 300);
        for line in names() {
            let (name, code) = name_and_code(line).unwrap_or_else(|| panic!("{line}"));
            assert!(!name.is_empty() && code.len() == 2, "{line}");
        }
    }

    #[test]
    fn regions() {
        for (region, country) in [
            ("Deutschland", Some("DE")),
            (" germany ", Some("DE")),
            ("ドイツ", Some("DE")),
            ("uk", Some("GB")),
            ("xx", Some("XX")),
            ("DACH", None),
            ("", None),
            ("Ü1", None),
        ] {
            assert_eq!(from_region(region).as_deref(), country, "{region}");
        }
    }

    #[test]
    fn who_uses_the_payment_form() {
        let ask = |country, address: serde_json::Value| uses_payment_form(country, address.as_object()).unwrap();
        assert!(ask(Some("us"), json!(null)));
        assert!(ask(None, json!({"country": " United States "})));
        assert!(ask(Some(""), json!({"country": "AU"})));
        assert!(!ask(Some("DE"), json!({"country": "USA"})));
        assert!(!ask(None, json!({"country": null})) && !ask(None, json!({})) && !ask(None, json!(null)));
        assert!(uses_payment_form(None, json!({"country": 5}).as_object()).is_err());
    }

    #[test]
    fn only_one_pack_supplies_a_form() {
        let modules = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../backend/app/modules");
        let mut packs: Vec<_> = std::fs::read_dir(modules)
            .unwrap()
            .map(|entry| entry.unwrap().path())
            .filter(|path| path.join("billing_forms.py").is_file())
            .collect();
        assert_eq!(packs.len(), 1);
        assert!(packs.pop().unwrap().ends_with("us_pack"));
        let layouts = std::fs::read_to_string(format!("{modules}/contracts/hakedis_layout.py")).unwrap();
        assert!(layouts.contains(r#"= {"TR": _TR_STANDARD}"#), "another country has a certificate now");
    }
}
