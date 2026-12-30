//! The resource catalogue: the list with its filters, the counts, one resource and the cost items
//! that use it. Reference data of everybody. A search text is Python's, which knows its synonyms.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask, moment,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let any = Access::NoProject { permission: None, reason: "the catalogue belongs to no project" };
    Module::new("catalog")
        .get("list_regions", "/api/v1/catalog/regions/", Access::SignedIn, State::On, list_regions)
        .or_anonymous()
        .get("search", "/api/v1/catalog/", Access::SignedIn, State::On, search)
        .or_anonymous()
        .get("stats", "/api/v1/catalog/stats/", Access::SignedIn, State::On, stats)
        .or_anonymous()
        .get("used_by", "/api/v1/catalog/{resource_id}/used-by/", any, State::On, used_by)
        .get("get_resource", "/api/v1/catalog/{resource_id}", any, State::On, get_resource)
}

#[derive(Serialize, FromRow)]
struct Region {
    region: String,
    count: i64,
}

async fn list_regions(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Region> = sqlx::query_as(
        "SELECT t.region, count(*) AS count FROM oe_catalog_resource t \
         WHERE t.is_active AND t.region IS NOT NULL GROUP BY t.region ORDER BY count(*) DESC, t.region",
    )
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&rows)
}

#[derive(Serialize, FromRow)]
struct Resource {
    id: Id,
    resource_code: String,
    name: String,
    resource_type: String,
    category: String,
    unit: String,
    base_price: String,
    min_price: String,
    max_price: String,
    currency: String,
    usage_count: i32,
    #[sqlx(skip)]
    used_in_cost_items: i64,
    source: String,
    region: Option<String>,
    specifications: Stored<Record>,
    tax_code: Option<String>,
    tax_rate: Option<String>,
    tax_status: Option<String>,
    price_includes_tax: Option<bool>,
    input_tax_treatment: Option<String>,
    is_active: bool,
    /// Python writes the field by its alias.
    #[serde(rename = "metadata_")]
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

/// Whether Python writes this stored amount back as it stands.
fn as_written(text: &str) -> bool {
    let digits = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
    let unsigned = text.strip_prefix('-').unwrap_or(text);
    let (whole, part) = unsigned.split_once('.').map_or((unsigned, None), |(whole, part)| (whole, Some(part)));
    text.len() <= 30 && digits(whole) && (whole == "0" || !whole.starts_with('0')) && part.is_none_or(digits)
}

impl Resource {
    fn ready(mut self) -> Result<Self, Stop> {
        if ![&self.base_price, &self.min_price, &self.max_price].into_iter().all(|price| as_written(price)) {
            return Err(Stop::Forward("a price Python rewrites"));
        }
        let kept = i64::from(self.usage_count);
        self.used_in_cost_items = match self.specifications.0.get("used_in_work_items") {
            None | Some(Value::Null) => kept,
            Some(value) => value.as_i64().ok_or(Stop::Forward("a count Python converts"))?,
        };
        Ok(self)
    }
}

macro_rules! resources {
    ($($rest:expr),+) => {
        concat!(
            "SELECT t.id, t.resource_code, t.name, t.resource_type, t.category, t.unit, t.base_price, ",
            "t.min_price, t.max_price, t.currency, t.usage_count, t.source, t.region, ",
            "t.specifications::text AS specifications, t.tax_code, t.tax_rate, t.tax_status, ",
            "t.price_includes_tax, t.input_tax_treatment, t.is_active, t.metadata::text AS metadata, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_catalog_resource t ",
            $($rest),+
        )
    };
}

macro_rules! filtered {
    () => {
        "WHERE t.is_active AND ($1::text IS NULL OR t.resource_type = $1) AND ($2::text IS NULL OR t.category = $2) \
         AND ($3::text IS NULL OR t.region = $3) AND ($4::text IS NULL OR t.unit = $4) "
    };
}

#[derive(Serialize)]
struct Found {
    items: Vec<Resource>,
    total: i64,
    limit: i64,
    offset: i64,
    search_mode: &'static str,
}

const LONGEST: usize = 2000;

async fn search(ctx: Ctx, _: Principal) -> Outcome {
    if ctx.query("q").is_some_and(|q| !q.is_empty()) {
        return Err(Stop::Forward("a search text is widened by the synonyms Python keeps"));
    }
    if ["min_price", "max_price", "semantic"].iter().any(|name| ctx.query(name).is_some()) {
        return Err(Stop::Forward("a filter Python reads itself"));
    }
    let asked = |name| Ok::<_, Stop>(ask::text(&ctx, name, 0, LONGEST)?.filter(|text| !text.is_empty()));
    let (kind, category) = (asked("resource_type")?, asked("category")?);
    let (region, unit) = (asked("region")?, asked("unit")?);
    let limit = ask::whole(&ctx, "limit", 1, 100)?.unwrap_or(50);
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let rows: Vec<Resource> =
        sqlx::query_as(resources!(filtered!(), "ORDER BY t.usage_count DESC, t.id LIMIT $5 OFFSET $6"))
            .bind(kind)
            .bind(category)
            .bind(region)
            .bind(unit)
            .bind(limit)
            .bind(offset)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    let total: i64 = sqlx::query_scalar(concat!("SELECT count(*) FROM oe_catalog_resource t ", filtered!()))
        .bind(kind)
        .bind(category)
        .bind(region)
        .bind(unit)
        .fetch_one(&ctx.pool)
        .await?;
    let items = rows.into_iter().map(Resource::ready).collect::<Result<_, _>>()?;
    Reply::json(&Found { items, total, limit, offset, search_mode: "text" })
}

#[derive(Serialize, FromRow)]
struct OfType {
    resource_type: String,
    count: i64,
}

#[derive(Serialize, FromRow)]
struct OfCategory {
    category: String,
    count: i64,
}

#[derive(Serialize)]
struct Stats {
    total: i64,
    by_type: Vec<OfType>,
    by_category: Vec<OfCategory>,
}

async fn stats(ctx: Ctx, _: Principal) -> Outcome {
    let region = ask::text(&ctx, "region", 0, LONGEST)?.filter(|text| !text.is_empty());
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_catalog_resource t WHERE t.is_active AND ($1::text IS NULL OR t.region = $1)",
    )
    .bind(region)
    .fetch_one(&ctx.pool)
    .await?;
    let by_type: Vec<OfType> = sqlx::query_as(
        "SELECT t.resource_type, count(*) AS count FROM oe_catalog_resource t \
         WHERE t.is_active AND ($1::text IS NULL OR t.region = $1) \
         GROUP BY t.resource_type ORDER BY count(*) DESC, t.resource_type",
    )
    .bind(region)
    .fetch_all(&ctx.pool)
    .await?;
    let by_category: Vec<OfCategory> = sqlx::query_as(
        "SELECT t.category, count(*) AS count FROM oe_catalog_resource t \
         WHERE t.is_active AND ($1::text IS NULL OR t.region = $1) \
         GROUP BY t.category ORDER BY count(*) DESC, t.category",
    )
    .bind(region)
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&Stats { total, by_type, by_category })
}

#[derive(Serialize, FromRow)]
struct Using {
    id: Id,
    code: String,
    description: String,
    unit: String,
    rate: String,
    currency: String,
    region: Option<String>,
    #[sqlx(rename = "components")]
    #[serde(skip)]
    components: Stored<Value>,
    #[sqlx(skip)]
    component: Option<Value>,
}

#[derive(Serialize)]
struct Usage {
    resource_code: String,
    items: Vec<Using>,
    total: i64,
    limit: i64,
    offset: i64,
}

macro_rules! using {
    () => {
        "FROM oe_costs_item t WHERE (t.components::text ILIKE $1 OR t.components::text ILIKE $2) "
    };
}

async fn used_by(ctx: Ctx, _: Principal) -> Outcome {
    let id = ctx.id("resource_id")?;
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(50);
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let code: Option<String> = sqlx::query_scalar("SELECT t.resource_code FROM oe_catalog_resource t WHERE t.id = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await?;
    let code = code.ok_or(Stop::Forward("no such resource"))?;
    // The same two patterns as Python, the code unescaped in both.
    let spaced = format!("%\"code\": \"{code}\"%");
    let compact = format!("%\"code\":\"{code}\"%");
    let total: i64 = sqlx::query_scalar(concat!("SELECT count(*) ", using!()))
        .bind(&spaced)
        .bind(&compact)
        .fetch_one(&ctx.pool)
        .await?;
    let mut items: Vec<Using> = sqlx::query_as(concat!(
        "SELECT t.id, t.code, t.description, t.unit, t.rate, t.currency, t.region, t.components::text AS components ",
        using!(),
        "ORDER BY t.code, t.id LIMIT $3 OFFSET $4"
    ))
    .bind(&spaced)
    .bind(&compact)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    for item in &mut items {
        let parts = item.components.0.as_array();
        item.component = parts.and_then(|parts| {
            parts.iter().find(|part| part.get("code").and_then(Value::as_str) == Some(code.as_str())).cloned()
        });
    }
    Reply::json(&Usage { resource_code: code, items, total, limit, offset })
}

async fn get_resource(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<Resource> = sqlx::query_as(resources!("WHERE t.id = $1"))
        .bind(ctx.id("resource_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such resource"))?.ready()?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_price_python_rewrites_is_left_to_it() {
        for text in ["0", "0.00", "12.5", "-0", "1000"] {
            assert!(as_written(text), "{text}");
        }
        for text in ["007", "1e3", " 1", ".5", "1.", "NaN", ""] {
            assert!(!as_written(text), "{text}");
        }
    }
}
