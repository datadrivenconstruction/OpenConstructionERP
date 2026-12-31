//! The resource catalogue: one resource and the cost items that use it. Reference data of
//! everybody. The list, the regions and the counts are answered without sign-in too, which leaves
//! the server no refusal to know them by, so they stay with Python.

mod write;

use http::Method;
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
    let writes =
        |permission| Access::NoProject { permission: Some(permission), reason: "the catalogue belongs to no project" };
    let (tax, region) = ("/api/v1/catalog/{resource_id}/tax/", "/api/v1/catalog/region/{region}");
    let (create, delete) = (writes("catalog.create"), writes("catalog.delete"));
    Module::new("catalog")
        .get("used_by", "/api/v1/catalog/{resource_id}/used-by/", any, State::On, used_by)
        .get("get_resource", "/api/v1/catalog/{resource_id}", any, State::On, get_resource)
        .write_body("update_catalog_resource_tax", Method::PATCH, tax, create, State::On, write::tax)
        .write("delete_catalog_region", Method::DELETE, region, delete, State::On, write::delete_region)
        .write_body(
            "create_catalog_resource",
            Method::POST,
            "/api/v1/catalog/",
            create,
            State::On,
            write::create_resource,
        )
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

use resources;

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
    ($user:literal, $admin:literal) => {
        concat!(
            "FROM oe_costs_item t WHERE (t.components::text ILIKE $1 OR t.components::text ILIKE $2) AND ",
            oe_core::visible_costs!("t", $user, $admin),
            " "
        )
    };
}

async fn used_by(ctx: Ctx, user: Principal) -> Outcome {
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
    let total: i64 = sqlx::query_scalar(concat!("SELECT count(*) ", using!("$3", "$4")))
        .bind(&spaced)
        .bind(&compact)
        .bind(&user.id)
        .bind(user.is_admin())
        .fetch_one(&ctx.pool)
        .await?;
    let mut items: Vec<Using> = sqlx::query_as(concat!(
        "SELECT t.id, t.code, t.description, t.unit, t.rate, t.currency, t.region, t.components::text AS components ",
        using!("$5", "$6"),
        "ORDER BY t.code, t.id LIMIT $3 OFFSET $4"
    ))
    .bind(&spaced)
    .bind(&compact)
    .bind(limit)
    .bind(offset)
    .bind(&user.id)
    .bind(user.is_admin())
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
