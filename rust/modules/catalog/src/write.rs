//! The tax profile of a resource and the removal of a region. Python keeps no history of either and
//! publishes no event on these routes.

use std::cmp::Ordering;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Refusal, Reply, Stop, Written,
    body::{amount, flag, one_of, record, text},
    json, moment, new_id,
    num::Num,
    stored::failed,
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::{Resource, resources};

const SILENT: (History, Events) =
    (History::Silent("the catalogue keeps no history"), Events::Silent("and these routes publish no event"));

/// `tax_code`: stripped, a blank one is none.
fn code(value: &Value) -> Option<Option<String>> {
    let code = py_strip(value.as_str()?);
    let code = (!code.is_empty()).then(|| code.to_owned());
    code.as_deref().is_none_or(|code| text(0, 50)(&Value::from(code)).is_some()).then_some(code)
}

/// `tax_rate`: a number from 0 to 100, kept with the digits it was sent with.
fn rate(value: &Value) -> Option<Option<String>> {
    let stripped = match value.as_str() {
        Some(sent) => {
            let sent = py_strip(sent);
            if sent.is_empty() {
                return Some(None);
            }
            Value::from(sent)
        }
        None => value.clone(),
    };
    let number = amount(&stripped).filter(|number| !number.is_negative())?;
    let shown = number.to_string();
    let fits = number.compare(Num::HUNDRED).is_ok_and(Ordering::is_le) && shown.len() <= 20;
    fits.then_some(Some(shown))
}

pub struct Profile {
    code: Option<String>,
    rate: Option<String>,
    status: Option<String>,
    includes: Option<bool>,
    treatment: Option<String>,
}

impl Input for Profile {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("tax_code", code)?.optional().flatten(),
            rate: fields.get("tax_rate", rate)?.optional().flatten(),
            status: fields.get("tax_status", one_of(&["taxable", "exempt", "out_of_scope"]))?.optional(),
            includes: fields.get("price_includes_tax", flag)?.optional(),
            treatment: fields.get("input_tax_treatment", one_of(&["recoverable", "cost_incorporated"]))?.optional(),
        })
    }
}

/// Every field is written, what was not sent is cleared, and `updated_at` moves in any case.
pub async fn tax(ctx: Ctx, _: Principal, profile: Profile, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("resource_id")?;
    let done = sqlx::query(
        "UPDATE oe_catalog_resource SET tax_code = $2, tax_rate = $3, tax_status = $4, price_includes_tax = $5, \
         input_tax_treatment = $6, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .bind(&profile.code)
    .bind(&profile.rate)
    .bind(&profile.status)
    .bind(profile.includes)
    .bind(&profile.treatment)
    .execute(change.db())
    .await?;
    if done.rows_affected() == 0 {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Catalog resource not found").into());
    }
    let row: Resource =
        sqlx::query_as(resources!("WHERE t.id = $1")).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row.ready()?)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

#[derive(Serialize)]
struct Removed<'a> {
    deleted: u64,
    region: &'a str,
}

pub async fn delete_region(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let region = ctx.word("region")?;
    let done =
        sqlx::query("DELETE FROM oe_catalog_resource WHERE region = $1").bind(region).execute(change.db()).await?;
    let reply = Reply::json(&Removed { deleted: done.rows_affected(), region })?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

fn price(value: &Value) -> Option<Num> {
    amount(value).filter(|price| !price.is_negative())
}

/// `CatalogResourceCreate`.
pub struct NewResource {
    code: String,
    name: String,
    kind: String,
    category: String,
    unit: String,
    base: Num,
    least: Num,
    most: Num,
    currency: String,
    source: String,
    region: Option<String>,
    specifications: Map<String, Value>,
    metadata: Map<String, Value>,
    profile: Profile,
}

impl Input for NewResource {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let new = Self {
            code: fields.get("resource_code", text(1, 100))?.required()?,
            name: fields.get("name", text(1, 500))?.required()?,
            kind: fields.get("resource_type", text(1, 20))?.required()?,
            category: fields.get("category", text(1, 100))?.required()?,
            unit: fields.get("unit", text(1, 20))?.required()?,
            base: fields.get("base_price", price)?.required()?,
            least: fields.get("min_price", price)?.or(Num::ZERO)?,
            most: fields.get("max_price", price)?.or(Num::ZERO)?,
            currency: fields.get("currency", text(0, 10))?.or("EUR".to_owned())?,
            source: fields.get("source", text(0, 50))?.or("manual".to_owned())?,
            region: fields.get("region", text(0, 50))?.optional(),
            specifications: fields.get("specifications", record)?.or(Map::new())?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
            profile: Profile::read(ctx, fields)?,
        };
        let below = |a: Num, b: Num| a.compare(b).is_ok_and(Ordering::is_lt);
        // A band is checked only when both ends are above nought.
        if !new.least.is_zero() && !new.most.is_zero() {
            let outside = below(new.most, new.least) || below(new.base, new.least) || below(new.most, new.base);
            if outside {
                return Err(Stop::Forward("a price outside its band"));
            }
        }
        Ok(new)
    }
}

#[derive(Serialize)]
struct Sent<'a> {
    specifications: &'a Map<String, Value>,
    #[serde(rename = "metadata_")]
    metadata: &'a Map<String, Value>,
}

pub async fn create_resource(_: Ctx, _: Principal, new: NewResource, mut change: Change) -> Result<Written, Stop> {
    let id_made = new_id();
    let added = sqlx::query(
        "INSERT INTO oe_catalog_resource (id, resource_code, name, resource_type, category, unit, base_price, \
         min_price, max_price, currency, usage_count, source, region, specifications, tax_code, tax_rate, \
         tax_status, price_includes_tax, input_tax_treatment, is_active, metadata, created_at, updated_at) \
         SELECT $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, 0, $11, $12, $13::text::json, $14, $15, $16, $17, $18, \
         true, $19::text::json, t, t FROM clock_timestamp() t \
         WHERE NOT EXISTS (SELECT 1 FROM oe_catalog_resource WHERE resource_code = $2) ON CONFLICT DO NOTHING",
    )
    .bind(&id_made)
    .bind(&new.code)
    .bind(&new.name)
    .bind(&new.kind)
    .bind(&new.category)
    .bind(&new.unit)
    .bind(new.base.to_string())
    .bind(new.least.to_string())
    .bind(new.most.to_string())
    .bind(&new.currency)
    .bind(&new.source)
    .bind(&new.region)
    .bind(json::dumps(&Value::Object(new.specifications.clone())))
    .bind(&new.profile.code)
    .bind(&new.profile.rate)
    .bind(&new.profile.status)
    .bind(new.profile.includes)
    .bind(&new.profile.treatment)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await
    .map_err(failed)?;
    if added.rows_affected() == 0 {
        return Err(Stop::Forward("a code that is taken, which Python words"));
    }
    let row: Resource =
        sqlx::query_as(resources!("WHERE t.id = $1")).bind(&id_made).fetch_one(change.db()).await.map_err(failed)?;
    let events = Events::Send(vec![Event {
        name: "catalog.resource.created",
        source_module: "oe_catalog",
        object: format!("catalog_resource:{id_made}"),
        data: json!({"resource_id": id_made, "code": new.code}),
    }]);
    let written = Sent { specifications: &new.specifications, metadata: &new.metadata };
    let reply = Reply::json(&row.ready()?)?.ordered_as(&written)?.created();
    Ok(change.done(reply, SILENT.0, events))
}
