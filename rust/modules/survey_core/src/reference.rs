//! The code library and the drawing conventions of a project, from its own rows and the shipped
//! country data. The scale factor needs a coordinate library, so a project that has one to show is
//! answered by Python.

use std::sync::LazyLock;

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Outcome, Principal, Reply, Stop, Update, Written,
    json::{dumps, record},
    new_id,
    stored::Record,
};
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
    let stored: Option<String> =
        sqlx::query_scalar("SELECT conventions::text FROM oe_survey_plan_settings WHERE project_id = $1")
            .bind(project)
            .fetch_optional(&ctx.pool)
            .await?;
    let stored = stored.filter(|text| text != "null").map(|text| record(&text)).transpose()?;
    answer(country, &clean(stored.as_ref()))
}

/// The settings of a project whose country and own conventions are these.
fn answer(country: Option<String>, own: &Record) -> Outcome {
    let (defaults, source) = defaults(country.as_deref());
    let own = own.clone();
    let source = if own.is_empty() { source } else { "project" };
    let mut conventions = defaults.clone();
    conventions.extend(own);
    Reply::json(&Settings { conventions, defaults, source, country, csf: None })
}

pub struct Conventions(Record);

impl Input for Conventions {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let sent = fields.get("conventions", |value| value.as_object().cloned())?.optional().unwrap_or_default();
        // Python finds `2.0` and `true` among the allowed decimals.
        if sent.get("angleDecimals").is_some_and(|value| value.as_u64().is_none()) {
            return Err(Stop::Forward("decimals that are no whole number"));
        }
        Ok(Self(clean(Some(&sent))))
    }
}

/// A project's own conventions. Nothing of its own removes the row.
pub(crate) async fn put_settings(
    ctx: Ctx,
    user: Principal,
    new: Conventions,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let factor: bool = sqlx::query_scalar(HAS_FACTOR).bind(&project).fetch_one(change.db()).await?;
    if factor {
        return Err(Stop::Forward("the scale factor needs the coordinate library"));
    }
    let kept: Option<(String, String, Option<String>)> = sqlx::query_as(
        "SELECT id, conventions::text, updated_by FROM oe_survey_plan_settings WHERE project_id = $1 FOR UPDATE",
    )
    .bind(&project)
    .fetch_optional(change.db())
    .await?;
    let Conventions(own) = new;
    let written = dumps(&Value::Object(own.clone()));
    match kept {
        Some((id, ..)) if own.is_empty() => {
            sqlx::query("DELETE FROM oe_survey_plan_settings WHERE id = $1").bind(id).execute(change.db()).await?;
        }
        Some((id, stored, by)) => {
            // Python writes the columns that differ, and nothing when none does.
            let mut update = Update::new("oe_survey_plan_settings");
            if record(&stored)? != own {
                update.put("conventions", written, "::text::json");
            }
            if by.as_deref() != Some(user.id.as_str()) {
                update.put("updated_by", user.id.clone(), "");
            }
            update.run(&id, change.db()).await?;
        }
        None if own.is_empty() => {}
        None => {
            sqlx::query(
                "INSERT INTO oe_survey_plan_settings (id, created_at, updated_at, project_id, conventions, updated_by) \
                 SELECT $1, t, t, $2, $3::text::json, $4 FROM clock_timestamp() t",
            )
            .bind(new_id())
            .bind(&project)
            .bind(written)
            .bind(&user.id)
            .execute(change.db())
            .await?;
        }
    }
    let country = country(&ctx, &project).await?;
    let reply = answer(country, &own)?;
    let history = History::Silent("Python logs no activity for this");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

#[derive(Serialize)]
struct View {
    kind: &'static str,
    epsg: Option<i32>,
    crs_name: String,
    e0: f64,
    n0: f64,
    s: f64,
    lon: [f64; 0],
    lat: [f64; 0],
    lon0: f64,
    lat0: f64,
    q: f64,
    e: [f64; 0],
    n: [f64; 0],
    residual_mm: f64,
    grid_north_bearing: f64,
    extent: Option<[f64; 4]>,
}

/// The view transform of a local grid. A projected system is fitted by Python.
pub(crate) async fn view_transform(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let crs: Option<(Option<String>, bool, Option<i32>)> = sqlx::query_as(
        "SELECT horizontal_name, is_local_grid, horizontal_epsg FROM oe_survey_project_crs WHERE project_id = $1",
    )
    .bind(project)
    .fetch_optional(&ctx.pool)
    .await?;
    if crs.as_ref().is_some_and(|(_, local, epsg)| !local && epsg.is_some_and(|epsg| epsg != 0)) {
        return Err(Stop::Forward("the view of a projected system needs the coordinate library"));
    }
    let extent: (Option<f64>, Option<f64>, Option<f64>, Option<f64>) = sqlx::query_as(
        "SELECT min(e)::float8, min(n)::float8, max(e)::float8, max(n)::float8 \
           FROM oe_survey_point WHERE project_id = $1",
    )
    .bind(project)
    .fetch_one(&ctx.pool)
    .await?;
    let extent = match extent {
        (Some(west), Some(south), Some(east), Some(north)) => Some([west, south, east, north]),
        _ => None,
    };
    let (e0, n0) = extent
        .map_or((0.0, 0.0), |[west, south, east, north]| (f64::midpoint(west, east), f64::midpoint(south, north)));
    Reply::json(&View {
        kind: "local",
        epsg: None,
        crs_name: crs.and_then(|(name, ..)| name).unwrap_or_default(),
        e0,
        n0,
        s: 1.0,
        lon: [],
        lat: [],
        lon0: 0.0,
        lat0: 0.0,
        q: 1.0,
        e: [],
        n: [],
        residual_mm: 0.0,
        grid_north_bearing: 0.0,
        extent,
    })
}
