//! Price index: the series, the regional factors and the reference tables of the resource-index method.
//! Reference data of everybody, so a sign-in is all it takes.

mod escalate;
mod points;
mod resource_estimate;
mod resource_index;
mod rules;
mod write;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;

use points::{add_point, update_point};
use write::*;

#[must_use]
pub fn module() -> Module {
    let by_id = Access::NoProject { permission: None, reason: "a series belongs to no project" };
    Module::new("price_index")
        .get("list_series", "/api/v1/price-index/series/", Access::SignedIn, State::On, list_series)
        .get("get_series", "/api/v1/price-index/series/{series_id}/", by_id, State::On, get_series)
        .get(
            "list_location_factors",
            "/api/v1/price-index/location-factors/",
            Access::SignedIn,
            State::On,
            list_location_factors,
        )
        .get("list_indices", "/api/v1/price-index/resource-index/indices/", Access::SignedIn, State::On, list_indices)
        .get("list_norms", "/api/v1/price-index/resource-index/norms/", Access::SignedIn, State::On, list_norms)
        .get(
            "get_settings",
            "/api/v1/price-index/resource-index/boqs/{boq_id}/settings/",
            Access::NoProject { permission: None, reason: "the project is that of the BOQ" },
            State::On,
            get_settings,
        )
        .write_body(
            "escalate_preview",
            Method::POST,
            "/api/v1/price-index/escalate-preview/",
            Access::NoProject { permission: None, reason: "the handler checks the project it is asked for" },
            State::On,
            escalate::escalate_preview,
        )
        .write_body(
            "create_series",
            Method::POST,
            "/api/v1/price-index/series/",
            may("a series belongs to no project"),
            State::On,
            create_series,
        )
        .write_body(
            "update_series",
            Method::PATCH,
            "/api/v1/price-index/series/{series_id}/",
            may("a series belongs to no project"),
            State::On,
            update_series,
        )
        .write(
            "delete_series",
            Method::DELETE,
            "/api/v1/price-index/series/{series_id}/",
            may("a series belongs to no project"),
            State::On,
            delete_series,
        )
        .write_body(
            "add_point",
            Method::POST,
            "/api/v1/price-index/series/{series_id}/points/",
            may("a series belongs to no project"),
            State::On,
            add_point,
        )
        .write_body(
            "update_point",
            Method::PATCH,
            "/api/v1/price-index/series/{series_id}/points/{point_id}/",
            may("a series belongs to no project"),
            State::On,
            update_point,
        )
        .write(
            "delete_point",
            Method::DELETE,
            "/api/v1/price-index/series/{series_id}/points/{point_id}/",
            may("a series belongs to no project"),
            State::On,
            delete_point,
        )
        .write_body(
            "create_location_factor",
            Method::POST,
            "/api/v1/price-index/location-factors/",
            may("a regional factor belongs to no project"),
            State::On,
            create_location_factor,
        )
        .write_body(
            "update_location_factor",
            Method::PATCH,
            "/api/v1/price-index/location-factors/{factor_id}/",
            may("a regional factor belongs to no project"),
            State::On,
            update_location_factor,
        )
        .write(
            "delete_location_factor",
            Method::DELETE,
            "/api/v1/price-index/location-factors/{factor_id}/",
            may("a regional factor belongs to no project"),
            State::On,
            delete_location_factor,
        )
        .write_body(
            "create_index",
            Method::POST,
            "/api/v1/price-index/resource-index/indices/",
            may("an index belongs to no project"),
            State::On,
            create_index,
        )
        .write_body(
            "update_index",
            Method::PATCH,
            "/api/v1/price-index/resource-index/indices/{index_id}/",
            may("an index belongs to no project"),
            State::On,
            update_index,
        )
        .write(
            "delete_index",
            Method::DELETE,
            "/api/v1/price-index/resource-index/indices/{index_id}/",
            may("an index belongs to no project"),
            State::On,
            delete_index,
        )
        .write_body(
            "create_norm",
            Method::POST,
            "/api/v1/price-index/resource-index/norms/",
            may("a norm belongs to no project"),
            State::On,
            create_norm,
        )
        .write_body(
            "update_norm",
            Method::PATCH,
            "/api/v1/price-index/resource-index/norms/{norm_id}/",
            may("a norm belongs to no project"),
            State::On,
            update_norm,
        )
        .write(
            "delete_norm",
            Method::DELETE,
            "/api/v1/price-index/resource-index/norms/{norm_id}/",
            may("a norm belongs to no project"),
            State::On,
            delete_norm,
        )
        .write_body(
            "compute",
            Method::POST,
            "/api/v1/price-index/resource-index/compute/",
            Access::SignedIn,
            State::On,
            resource_index::compute,
        )
        .write_body(
            "compute_boq",
            Method::POST,
            "/api/v1/price-index/resource-index/boqs/{boq_id}/compute/",
            Access::NoProject { permission: None, reason: "the project is that of the BOQ" },
            State::On,
            resource_index::compute_boq,
        )
        .write_body(
            "put_settings",
            Method::PUT,
            "/api/v1/price-index/resource-index/boqs/{boq_id}/settings/",
            Access::NoProject { permission: Some("boq.update"), reason: "the project is that of the BOQ" },
            State::On,
            resource_index::put_settings,
        )
}

/// Every write asks for the same right.
fn may(reason: &'static str) -> Access {
    Access::NoProject { permission: Some("price_index.manage"), reason }
}

#[derive(Serialize, FromRow)]
struct Series {
    id: Id,
    name: String,
    description: String,
    source_attribution: String,
    source_url: String,
    point_count: i64,
    created_at: String,
    updated_at: String,
}

macro_rules! series {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.name, t.description, t.source_attribution, t.source_url, ",
            "(SELECT count(*) FROM oe_price_index_point p WHERE p.series_id = t.id) AS point_count, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_price_index_series t ",
            $rest
        )
    };
}

async fn list_series(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Series> =
        sqlx::query_as(series!("ORDER BY t.name, t.id")).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

#[derive(Serialize, FromRow)]
struct Point {
    id: Id,
    series_id: Id,
    period: String,
    factor: Money,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    validation_warnings: Vec<Value>,
}

#[derive(Serialize)]
struct SeriesDetail {
    #[serde(flatten)]
    series: Series,
    points: Vec<Point>,
}

async fn get_series(ctx: Ctx, _: Principal) -> Outcome {
    let id = ctx.id("series_id")?;
    let series: Option<Series> =
        sqlx::query_as(series!("WHERE t.id = $1")).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let series = series.ok_or(Stop::Forward("no such series"))?;
    let points: Vec<Point> = sqlx::query_as(concat!(
        "SELECT t.id, t.series_id, t.period, t.factor, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_price_index_point t WHERE t.series_id = $1 ORDER BY t.period"
    ))
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&SeriesDetail { series, points })
}

#[derive(Serialize, FromRow)]
struct LocationFactor {
    id: Id,
    region_code: String,
    label: String,
    factor: Money,
    created_at: String,
    updated_at: String,
}

async fn list_location_factors(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<LocationFactor> = sqlx::query_as(concat!(
        "SELECT t.id, t.region_code, t.label, t.factor, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_price_index_location_factor t ORDER BY t.region_code"
    ))
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

#[derive(Serialize, FromRow)]
struct IndexValue {
    id: Id,
    region_code: String,
    quarter: String,
    resource_group: String,
    index_value: Money,
    source: String,
    is_sample: bool,
    created_at: String,
    updated_at: String,
}

/// `YYYY-Qn`, as Python reads a quarter. What it refuses, it words itself.
fn quarter(raw: &str) -> Result<String, Stop> {
    let text = py_strip(raw).to_uppercase();
    let bytes = text.as_bytes();
    let formed = bytes.len() == 7
        && bytes[..4].iter().all(u8::is_ascii_digit)
        && &bytes[4..6] == b"-Q"
        && (b'1'..=b'4').contains(&bytes[6]);
    if formed { Ok(text) } else { Err(Stop::Forward("a quarter Python refuses or reads otherwise")) }
}

async fn list_indices(ctx: Ctx, _: Principal) -> Outcome {
    let region = ask::text(&ctx, "region_code", 0, 64)?
        .filter(|code| !code.is_empty())
        .map(|code| py_strip(code).to_uppercase());
    let quarter = ask::text(&ctx, "quarter", 0, 7)?.filter(|text| !text.is_empty()).map(quarter).transpose()?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 1000)?.unwrap_or(1000);
    let items: Vec<IndexValue> = sqlx::query_as(concat!(
        "SELECT t.id, t.region_code, t.quarter, t.resource_group, t.index_value, t.source, t.is_sample, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_price_index_resource_index t WHERE ($1::text IS NULL OR t.region_code = $1) \
         AND ($2::text IS NULL OR t.quarter = $2) \
         ORDER BY t.region_code, t.quarter DESC, t.resource_group, t.id LIMIT $3 OFFSET $4"
    ))
    .bind(&region)
    .bind(&quarter)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_price_index_resource_index t WHERE ($1::text IS NULL OR t.region_code = $1) \
         AND ($2::text IS NULL OR t.quarter = $2)",
    )
    .bind(&region)
    .bind(&quarter)
    .fetch_one(&ctx.pool)
    .await?;
    Reply::json(&Page { items, total, offset, limit })
}

#[derive(Serialize, FromRow)]
struct Norm {
    id: Id,
    work_type_code: String,
    label: String,
    nr_pct: Money,
    sp_pct: Money,
    source: String,
    is_sample: bool,
    created_at: String,
    updated_at: String,
}

async fn list_norms(ctx: Ctx, _: Principal) -> Outcome {
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 1000)?.unwrap_or(1000);
    let items: Vec<Norm> = sqlx::query_as(concat!(
        "SELECT t.id, t.work_type_code, t.label, t.nr_pct, t.sp_pct, t.source, t.is_sample, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_price_index_overhead_norm t ORDER BY t.work_type_code, t.id LIMIT $1 OFFSET $2"
    ))
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 =
        sqlx::query_scalar("SELECT count(id) FROM oe_price_index_overhead_norm").fetch_one(&ctx.pool).await?;
    Reply::json(&Page { items, total, offset, limit })
}

/// The index settings a BOQ keeps in its metadata.
#[derive(Serialize, Default)]
struct BoqSettings {
    region_code: String,
    quarter: String,
    default_work_type: String,
    work_types: Map<String, Value>,
    resources_at_base_prices: bool,
}

/// The stored settings, when Python would answer them as they stand. What it trims, converts or
/// throws away it answers itself.
fn boq_settings(stored: &Map<String, Value>) -> Option<BoqSettings> {
    let trimmed = |value: &Value, longest: usize| {
        value.as_str().filter(|text| py_strip(text) == *text && text.chars().count() <= longest).map(str::to_owned)
    };
    let text = |name: &str, longest: usize| stored.get(name).map_or(Some(String::new()), |v| trimmed(v, longest));
    let period = text("quarter", 7)?;
    if !period.is_empty() && quarter(&period).ok()? != period {
        return None;
    }
    let work_types = match stored.get("work_types") {
        None => Map::new(),
        Some(value) => value.as_object()?.clone(),
    };
    let clean = |(key, code): (&String, &Value)| {
        !key.is_empty() && py_strip(key) == key && trimmed(code, 64).is_some_and(|code| !code.is_empty())
    };
    if work_types.len() > 20000 || !work_types.iter().all(clean) {
        return None;
    }
    Some(BoqSettings {
        region_code: text("region_code", 64)?,
        quarter: period,
        default_work_type: text("default_work_type", 64)?,
        work_types,
        resources_at_base_prices: stored.get("resources_at_base_prices").map_or(Some(false), Value::as_bool)?,
    })
}

async fn get_settings(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<(String, Option<Stored<Value>>)> =
        sqlx::query_as("SELECT t.project_id, t.metadata::text FROM oe_boq_boq t WHERE t.id = $1")
            .bind(ctx.id("boq_id")?)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let (project, metadata) = row.ok_or(Stop::Forward("no such BOQ"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let metadata = metadata.map(|stored| stored.0);
    let settings = match metadata.as_ref().and_then(|meta| meta.get("ru_resource_index")).and_then(Value::as_object) {
        Some(stored) => boq_settings(stored).ok_or(Stop::Forward("stored settings that Python rewrites"))?,
        None => BoqSettings::default(),
    };
    Reply::json(&settings)
}
