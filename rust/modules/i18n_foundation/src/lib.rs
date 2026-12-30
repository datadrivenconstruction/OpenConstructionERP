//! Reference data by id: one work calendar, tax rate or exchange rate.
//!
//! The lists stay in Python. It answers them without sign-in, and a route that answers an anonymous
//! call with no question asked is never confirmed as present, so it is not answered here.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, moment,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

const ROOT: &str = "shared reference data, which belongs to no project";

#[must_use]
pub fn module() -> Module {
    let record = Access::NoProject { permission: None, reason: ROOT };
    Module::new("i18n_foundation")
        .get("get_exchange_rate", "/api/v1/i18n-foundation/exchange-rates/{rate_id}", record, State::On, rate)
        .or_anonymous()
        .get("get_work_calendar", "/api/v1/i18n-foundation/work-calendars/{calendar_id}", record, State::On, calendar)
        .or_anonymous()
        .get("get_tax_config", "/api/v1/i18n-foundation/tax-configs/{config_id}", record, State::On, tax)
        .or_anonymous()
}

#[derive(Serialize, FromRow)]
struct Rate {
    id: Id,
    from_currency: String,
    to_currency: String,
    rate: String,
    rate_date: String,
    source: String,
    is_manual: bool,
    #[serde(rename = "metadata_")]
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Calendar {
    id: Id,
    country_code: String,
    name: String,
    name_translations: Option<Stored<Value>>,
    year: String,
    work_hours_per_day: String,
    work_days: Stored<Value>,
    exceptions: Stored<Vec<Record>>,
    #[serde(rename = "metadata_")]
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Tax {
    id: Id,
    country_code: String,
    tax_name: String,
    tax_name_translations: Option<Stored<Value>>,
    tax_code: Option<String>,
    rate_pct: String,
    tax_type: String,
    combination: String,
    subdivision_code: Option<String>,
    effective_from: Option<String>,
    effective_to: Option<String>,
    is_default: bool,
    #[serde(rename = "metadata_")]
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! rates {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, t.from_currency, t.to_currency, t.rate, t.rate_date, t.source, t.is_manual, \
             t.metadata::text AS metadata, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_i18n_exchange_rate t ",
            $tail
        )
    };
}

macro_rules! calendars {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, t.country_code, t.name, t.name_translations::text AS name_translations, t.year, \
             t.work_hours_per_day, t.work_days::text AS work_days, t.exceptions::text AS exceptions, \
             t.metadata::text AS metadata, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_i18n_work_calendar t ",
            $tail
        )
    };
}

macro_rules! taxes {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, t.country_code, t.tax_name, t.tax_name_translations::text AS tax_name_translations, \
             t.tax_code, t.rate_pct, t.tax_type, t.combination, t.subdivision_code, t.effective_from, \
             t.effective_to, t.is_default, t.metadata::text AS metadata, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_i18n_tax_config t ",
            $tail
        )
    };
}

async fn rate(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<Rate> = sqlx::query_as(rates!("WHERE t.id = $1"))
        .bind(ctx.id("rate_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such rate"))?)
}

async fn countries(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Country> = sqlx::query_as(countries!(
        "WHERE t.is_active AND ($1::text IS NULL OR t.region_group = $1) ORDER BY t.name_en"
    ))
    .bind(ctx.query("region"))
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    listed(rows)
}

async fn calendar(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<Calendar> = sqlx::query_as(calendars!("WHERE t.id = $1"))
        .bind(ctx.id("calendar_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such calendar"))?)
}

async fn taxes(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Tax> = sqlx::query_as(taxes!(
        "WHERE ($1::text IS NULL OR t.country_code = $1) AND ($2::text IS NULL OR t.tax_type = $2) \
         AND ($3::text IS NULL OR t.subdivision_code = $3) ORDER BY t.country_code, t.tax_name"
    ))
    .bind(ctx.query("country_code").map(str::to_uppercase))
    .bind(ctx.query("tax_type"))
    .bind(ctx.query("subdivision_code").map(|code| text::py_strip(code).to_uppercase()))
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    listed(rows)
}

async fn tax(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<Tax> = sqlx::query_as(taxes!("WHERE t.id = $1"))
        .bind(ctx.id("config_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such tax configuration"))?)
}
