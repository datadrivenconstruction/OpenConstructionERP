//! The tax profile of a resource and the removal of a region. Python keeps no history of either and
//! publishes no event on these routes.

use std::cmp::Ordering;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Stop, Written,
    body::{amount, flag, one_of, text},
    moment,
    num::Num,
    stored::failed,
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;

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
    let row: Resource = sqlx::query_as(resources!("WHERE t.id = $1"))
        .bind(id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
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
