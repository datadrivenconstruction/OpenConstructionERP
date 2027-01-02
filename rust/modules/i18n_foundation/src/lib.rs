//! Reference data: countries, work calendars, tax rates and exchange rates.

mod write;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask, json, moment,
    stored::{Id, Record, Stored, failed},
    text,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

const ROOT: &str = "shared reference data, which belongs to no project";

#[must_use]
pub fn module() -> Module {
    let record = Access::NoProject { permission: None, reason: ROOT };
    let list = Access::SignedIn;
    let one = |permission| Access::NoProject { permission: Some(permission), reason: ROOT };
    Module::new("i18n_foundation")
        .get("list_exchange_rates", "/api/v1/i18n-foundation/exchange-rates/", list, State::On, rates)
        .or_anonymous()
        .get("get_exchange_rate", "/api/v1/i18n-foundation/exchange-rates/{rate_id}", record, State::On, rate)
        .or_anonymous()
        .get("list_countries", "/api/v1/i18n-foundation/countries/", list, State::On, countries)
        .or_anonymous()
        .get("get_country", "/api/v1/i18n-foundation/countries/{iso_code}", record, State::On, country)
        .or_anonymous()
        .get("list_work_calendars", "/api/v1/i18n-foundation/work-calendars/", list, State::On, calendars)
        .or_anonymous()
        .get("get_work_calendar", "/api/v1/i18n-foundation/work-calendars/{calendar_id}", record, State::On, calendar)
        .or_anonymous()
        .get("list_tax_configs", "/api/v1/i18n-foundation/tax-configs/", list, State::On, taxes)
        .or_anonymous()
        .get(
            "get_active_taxes_for_country",
            "/api/v1/i18n-foundation/tax-configs/by-country/{country_code}",
            record,
            State::On,
            active_taxes,
        )
        .or_anonymous()
        .get(
            "resolve_tax_rate",
            "/api/v1/i18n-foundation/tax-configs/resolve/{country_code}",
            record,
            State::On,
            tax_rate,
        )
        .or_anonymous()
        .get("list_subdivisions", "/api/v1/i18n-foundation/subdivisions/{country_code}", record, State::On, places)
        .or_anonymous()
        .get("convert_currency", "/api/v1/i18n-foundation/exchange-rates/convert/", list, State::On, convert)
        .or_anonymous()
        .get(
            "calculate_working_days",
            "/api/v1/i18n-foundation/work-calendars/working-days/",
            list,
            State::On,
            working_days,
        )
        .or_anonymous()
        .get("get_tax_config", "/api/v1/i18n-foundation/tax-configs/{config_id}", record, State::On, tax)
        .or_anonymous()
        .write_body(
            "create_exchange_rate",
            Method::POST,
            "/api/v1/i18n-foundation/exchange-rates/",
            Access::Permission("i18n_foundation.exchange_rates.create"),
            State::On,
            write::create_exchange_rate,
        )
        .write_body(
            "update_exchange_rate",
            Method::PATCH,
            "/api/v1/i18n-foundation/exchange-rates/{rate_id}",
            one("i18n_foundation.exchange_rates.update"),
            State::On,
            write::update_exchange_rate,
        )
        .write(
            "delete_exchange_rate",
            Method::DELETE,
            "/api/v1/i18n-foundation/exchange-rates/{rate_id}",
            one("i18n_foundation.exchange_rates.delete"),
            State::On,
            write::delete_exchange_rate,
        )
        .write_body(
            "create_work_calendar",
            Method::POST,
            "/api/v1/i18n-foundation/work-calendars/",
            Access::Permission("i18n_foundation.work_calendars.create"),
            State::On,
            write::create_work_calendar,
        )
        .write_body(
            "update_work_calendar",
            Method::PATCH,
            "/api/v1/i18n-foundation/work-calendars/{calendar_id}",
            one("i18n_foundation.work_calendars.update"),
            State::On,
            write::update_work_calendar,
        )
        .write_body(
            "confirm_tax_config",
            Method::POST,
            "/api/v1/i18n-foundation/tax-configs/{config_id}/confirm",
            one("i18n_foundation.tax_configs.confirm"),
            State::On,
            confirm::tax_config,
        )
}

#[derive(Serialize)]
struct Listed<T> {
    items: Vec<T>,
    total: i64,
}

fn listed<T: Serialize>(items: Vec<T>) -> Outcome {
    let total = i64::try_from(items.len()).unwrap_or(i64::MAX);
    Reply::json(&Listed { items, total })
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
struct Country {
    id: Id,
    iso_code: String,
    iso_code_3: Option<String>,
    name_en: String,
    name_translations: Stored<Record>,
    currency_default: Option<String>,
    measurement_default: Option<String>,
    phone_code: Option<String>,
    address_format_template: Option<Stored<Value>>,
    region_group: Option<String>,
    is_active: bool,
    #[serde(rename = "metadata_")]
    metadata: Stored<Record>,
    created_at: String,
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

macro_rules! countries {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, t.iso_code, t.iso_code_3, t.name_en, t.name_translations::text AS name_translations, \
             t.currency_default, t.measurement_default, t.phone_code, \
             t.address_format_template::text AS address_format_template, t.region_group, t.is_active, \
             t.metadata::text AS metadata, ",
            moment!("t.created_at"),
            " AS created_at FROM oe_i18n_country t ",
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

const RATE: &str = rates!("WHERE t.id = $1");
const CALENDAR: &str = calendars!("WHERE t.id = $1");
const TAX: &str = taxes!("WHERE t.id = $1");

// After the macros, which they use.
mod confirm;
mod figures;
mod resolve;

pub use figures::combined_rate;
use figures::{convert, places, tax_rate, working_days};

/// The filters of the rate list, the same for the page and for the count.
macro_rules! rate_filter {
    () => {
        "WHERE ($1::text IS NULL OR from_currency = $1) AND ($2::text IS NULL OR to_currency = $2) \
         AND ($3::text IS NULL OR rate_date >= $3) AND ($4::text IS NULL OR rate_date <= $4)"
    };
}

async fn rates(ctx: Ctx, _: Principal) -> Outcome {
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 1000)?.unwrap_or(100);
    let from = ctx.query("from_currency").map(str::to_uppercase);
    let to = ctx.query("to_currency").map(str::to_uppercase);
    let (since, until) = (ctx.query("date_from"), ctx.query("date_to"));
    const PAGE: &str = concat!(rates!(""), rate_filter!(), " ORDER BY t.rate_date DESC OFFSET $5 LIMIT $6");
    const COUNT: &str = concat!("SELECT count(*) FROM oe_i18n_exchange_rate ", rate_filter!());
    let items: Vec<Rate> = sqlx::query_as(PAGE)
        .bind(&from)
        .bind(&to)
        .bind(since)
        .bind(until)
        .bind(offset)
        .bind(limit)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let total: i64 =
        sqlx::query_scalar(COUNT).bind(&from).bind(&to).bind(since).bind(until).fetch_one(&ctx.pool).await?;
    Reply::json(&Listed { items, total })
}

async fn rate(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<Rate> =
        sqlx::query_as(RATE).bind(ctx.id("rate_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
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

async fn country(ctx: Ctx, _: Principal) -> Outcome {
    let code = ctx.word("iso_code")?.to_uppercase();
    let row: Option<Country> = sqlx::query_as(countries!("WHERE t.iso_code = $1"))
        .bind(code)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such country"))?)
}

async fn calendars(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Calendar> = sqlx::query_as(calendars!(
        "WHERE ($1::text IS NULL OR t.country_code = $1) AND ($2::text IS NULL OR t.year = $2) \
         ORDER BY t.country_code, t.year"
    ))
    .bind(ctx.query("country_code").map(str::to_uppercase))
    .bind(ctx.query("year"))
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    listed(rows)
}

async fn calendar(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<Calendar> =
        sqlx::query_as(CALENDAR).bind(ctx.id("calendar_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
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

/// Whether the rate is marked for a local confirmation that has not happened.
fn awaiting_confirmation(metadata: &Record) -> bool {
    metadata.get("local_confirmation").and_then(Value::as_object).is_some_and(|block| {
        block.get("required").is_some_and(json::truthy)
            && block.get("status").and_then(Value::as_str) != Some("confirmed")
    })
}

async fn active_taxes(ctx: Ctx, _: Principal) -> Outcome {
    let code = ctx.word("country_code")?.to_uppercase();
    let mut rows: Vec<Tax> = sqlx::query_as(taxes!(
        "WHERE t.country_code = $1 \
         AND (t.effective_from IS NULL OR t.effective_from <= to_char(current_date, 'YYYY-MM-DD')) \
         AND (t.effective_to IS NULL OR t.effective_to >= to_char(current_date, 'YYYY-MM-DD')) \
         ORDER BY t.tax_name"
    ))
    .bind(code)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    rows.retain(|row| !awaiting_confirmation(&row.metadata.0));
    listed(rows)
}

async fn tax(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<Tax> =
        sqlx::query_as(TAX).bind(ctx.id("config_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such tax configuration"))?)
}
