//! The code library and the drawing conventions of a project, from its own rows and the shipped
//! country data. The scale factor needs a coordinate library, so a project that has one to show is
//! answered by Python.

use std::sync::LazyLock;

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, json::record, stored::Record};
use serde::Serialize;
use serde_json::{Value, json};

static PLAN: LazyLock<Value> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../../backend/app/core/country_data/survey_plan.json")).unwrap_or_default()
});

static COUNTRIES: LazyLock<Value> = LazyLock::new(|| {
    serde_json::from_str::<Value>(include_str!("../../../../backend/app/core/country_data/survey_reference.json"))
        .unwrap_or_default()["countries"]
        .take()
});

async fn country(ctx: &Ctx, project: &str) -> Result<Option<String>, Stop> {
    let code: Option<Option<String>> = sqlx::query_scalar("SELECT country_code FROM oe_projects_project WHERE id = $1")
        .bind(project)
        .fetch_optional(&ctx.pool)
        .await?;
    Ok(code.flatten().filter(|code| !code.is_empty()))
}

/// The key of a country in the data files.
fn key(country: Option<&str>) -> String {
    country.unwrap_or_default().trim().to_uppercase()
}

#[derive(Serialize)]
struct Library {
    items: Vec<Record>,
    source: &'static str,
    countries: Vec<String>,
}

fn records(value: &Value) -> Result<Vec<Record>, Stop> {
    let items = value.as_array().ok_or(Stop::Forward("the code library has another shape"))?;
    let item = |item: &Value| item.as_object().cloned().filter(|_| oe_core::json::exact(item));
    items.iter().map(item).collect::<Option<_>>().ok_or(Stop::Forward("the code library has another shape"))
}

pub(crate) async fn codes(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let own: Option<String> =
        sqlx::query_scalar("SELECT codes::text FROM oe_survey_code_library WHERE project_id = $1")
            .bind(project)
            .fetch_optional(&ctx.pool)
            .await?;
    if let Some(stored) = own {
        let stored: Value =
            serde_json::from_str(&stored).map_err(|_| Stop::Forward("a stored list of another shape"))?;
        let items = if stored.is_null() { Vec::new() } else { records(&stored)? };
        return Reply::json(&Library { items, source: "project", countries: Vec::new() });
    }
    let code = key(country(&ctx, project).await?.as_deref());
    let listed = PLAN["countries"][&code]["codes"].as_array().is_some_and(|codes| !codes.is_empty());
    if listed {
        return Err(Stop::Forward("the active markets of the caller decide which library applies"));
    }
    Reply::json(&Library { items: records(&PLAN["neutral"]["codes"])?, source: "neutral", countries: Vec::new() })
}

/// `CONVENTION_VALUES`.
fn allowed(name: &str, value: &Value) -> bool {
    let words: &[&str] = match name {
        "angleUnit" => &["dms", "deg", "gon"],
        "directionFormat" => &["azimuth", "quadrant"],
        "azimuthZero" => &["north", "south"],
        "axis" => &["EN", "NE", "XY", "YX"],
        "linearUnit" => &["m", "ft", "ftUS"],
        "areaUnit" => &["m2", "ha", "acre", "ft2"],
        "precision" => &["mm", "cm", "0.01ft", "0.001ft"],
        "chainage" => &["metric", "imperial", "km"],
        "distanceInput" => &["grid", "ground"],
        "angleDecimals" => return matches!(value.as_u64(), Some(0..=2)),
        _ => return false,
    };
    value.as_str().is_some_and(|word| words.contains(&word))
}

/// `clean_conventions`.
fn clean(raw: Option<&Record>) -> Record {
    let kept = raw.into_iter().flatten().filter(|(name, value)| allowed(name, value));
    kept.map(|(name, value)| (name.clone(), value.clone())).collect()
}

/// `country_conventions`.
fn defaults(country: Option<&str>) -> (Record, &'static str) {
    let mut conventions = Record::new();
    conventions.insert("angleUnit".into(), json!("dms"));
    conventions.insert("linearUnit".into(), json!("m"));
    for (name, value) in PLAN["neutral"]["conventions"].as_object().into_iter().flatten() {
        conventions.insert(name.clone(), value.clone());
    }
    let code = key(country);
    let reference = COUNTRIES[&code].as_object().filter(|fields| !fields.is_empty());
    let entry = PLAN["countries"][&code].as_object().filter(|fields| !fields.is_empty());
    if reference.is_none() && entry.is_none() {
        return (clean(Some(&conventions)), "neutral");
    }
    for (name, from) in [("angleUnit", "angle_unit"), ("linearUnit", "linear_unit")] {
        if let Some(value) = reference.and_then(|r| r.get(from)).filter(|value| allowed(name, value)) {
            conventions.insert(name.into(), value.clone());
        }
    }
    let of_entry = entry.and_then(|e| e.get("conventions")).and_then(Value::as_object);
    conventions.extend(clean(of_entry));
    let metric = |value: Option<&Value>| matches!(value.and_then(Value::as_str), Some("mm" | "cm"));
    if conventions.get("linearUnit").and_then(Value::as_str) != Some("m")
        && metric(conventions.get("precision"))
        && !of_entry.is_some_and(|own| own.contains_key("precision"))
    {
        conventions.insert("precision".into(), json!("0.01ft"));
    }
    (conventions, "country")
}

#[derive(Serialize)]
struct Settings {
    conventions: Record,
    defaults: Record,
    source: &'static str,
    country: Option<String>,
    csf: Option<f64>,
}

/// Whether `_csf` would compute a factor.
const HAS_FACTOR: &str = "SELECT EXISTS (SELECT 1 FROM oe_survey_project_crs \
    WHERE project_id = $1 AND NOT is_local_grid AND horizontal_epsg <> 0) \
    AND EXISTS (SELECT 1 FROM oe_survey_point WHERE project_id = $1)";

pub(crate) async fn settings(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let factor: bool = sqlx::query_scalar(HAS_FACTOR).bind(project).fetch_one(&ctx.pool).await?;
    if factor {
        return Err(Stop::Forward("the scale factor needs the coordinate library"));
    }
    let country = country(&ctx, project).await?;
    let (defaults, source) = defaults(country.as_deref());
    let stored: Option<String> =
        sqlx::query_scalar("SELECT conventions::text FROM oe_survey_plan_settings WHERE project_id = $1")
            .bind(project)
            .fetch_optional(&ctx.pool)
            .await?;
    let stored = stored.filter(|text| text != "null").map(|text| record(&text)).transpose()?;
    let own = clean(stored.as_ref());
    let source = if own.is_empty() { source } else { "project" };
    let mut conventions = defaults.clone();
    conventions.extend(own);
    Reply::json(&Settings { conventions, defaults, source, country, csf: None })
}
