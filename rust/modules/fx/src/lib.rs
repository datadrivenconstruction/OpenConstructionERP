//! The recorded sets of exchange rates and the currency policy of a project.

mod checks;
mod rates;
mod write;

use http::{Method, StatusCode};
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Refusal, Reply, Rule, State, Stop, ask, moment,
    num::Num,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Map, Value};

#[derive(Serialize, sqlx::FromRow)]
struct RateSet {
    id: Id,
    base_currency: String,
    rate_date: String,
    source: String,
    source_ref: String,
    fetched_at: String,
    is_locked: bool,
    note: String,
    quote_count: i64,
    currencies: Vec<String>,
}

#[derive(Serialize)]
struct RateSets {
    total: i64,
    items: Vec<RateSet>,
}

#[must_use]
pub fn module() -> Module {
    let sets = Access::NoProject { permission: Some("fx.manage"), reason: "a rate set belongs to no project" };
    let of_project = Access::Project { permission: Some("fx.manage"), rule: Rule::Shared };
    Module::new("fx")
        .write_body("create_rate_set", Method::POST, "/api/v1/fx/rate-sets/", sets, State::On, write::create_rate_set)
        .write_body(
            "lock_rate_set",
            Method::POST,
            "/api/v1/fx/rate-sets/{rate_set_id}/lock/",
            sets,
            State::On,
            write::lock_rate_set,
        )
        .write(
            "delete_rate_set",
            Method::DELETE,
            "/api/v1/fx/rate-sets/{rate_set_id}/",
            sets,
            State::On,
            write::delete_rate_set,
        )
        .write_body(
            "put_fx_policy",
            Method::PUT,
            "/api/v1/fx/policies/{project_id}/",
            of_project,
            State::On,
            write::put_fx_policy,
        )
        .write(
            "delete_fx_policy",
            Method::DELETE,
            "/api/v1/fx/policies/{project_id}/",
            of_project,
            State::On,
            write::delete_fx_policy,
        )
        .get("fx_rates", "/api/v1/fx/rates/", Access::Permission("fx.read"), State::On, rates::rates)
        .write_body(
            "fx_revalue",
            Method::POST,
            "/api/v1/fx/revalue/",
            Access::NoProject { permission: Some("fx.read"), reason: "Python asks for no right to the project named" },
            State::On,
            rates::revalue,
        )
        .get("rate_sets", "/api/v1/fx/rate-sets/", Access::Permission("fx.read"), State::On, rate_sets)
        .reading(|ctx| Asked::read(ctx).map(drop))
        .get(
            "rate_set",
            "/api/v1/fx/rate-sets/{rate_set_id}/",
            Access::NoProject { permission: Some("fx.read"), reason: "an exchange rate set belongs to no project" },
            State::On,
            rate_set,
        )
        .get(
            "get_fx_policy",
            "/api/v1/fx/policies/{project_id}/",
            Access::Project { permission: Some("fx.read"), rule: Rule::Shared },
            State::On,
            policy,
        )
        .get(
            "validate_fx_policy",
            "/api/v1/fx/policies/{project_id}/validation/",
            Access::Project { permission: Some("fx.read"), rule: Rule::Shared },
            State::On,
            checks::validate,
        )
        .reading(|ctx| ask::day(ctx, "on_date").map(drop))
}

#[derive(Serialize)]
struct Policy {
    project_id: Id,
    estimating_currency: String,
    procurement_currency: String,
    reporting_currency: String,
    rate_mode: String,
    pinned_rate_set_id: Option<Id>,
    pinned_rate_set: Option<RateSet>,
    max_rate_age_days: i32,
    note: String,
}

#[derive(sqlx::FromRow)]
struct Kept {
    project_id: Id,
    estimating_currency: String,
    procurement_currency: String,
    reporting_currency: String,
    rate_mode: String,
    pinned_rate_set_id: Option<Id>,
    max_rate_age_days: i32,
    note: String,
}

async fn policy(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let kept: Option<Kept> = sqlx::query_as(
        "SELECT project_id, estimating_currency, procurement_currency, reporting_currency, rate_mode, \
         pinned_rate_set_id, max_rate_age_days, note FROM oe_fx_policy WHERE project_id = $1",
    )
    .bind(project)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let kept = kept.ok_or_else(|| {
        Refusal::new(StatusCode::NOT_FOUND, format!("No FX policy is configured for project {project}"))
    })?;
    if !matches!(kept.rate_mode.as_str(), "live" | "pinned") {
        return Err(Stop::Forward("a rate mode Python does not know"));
    }
    let pinned_rate_set = match &kept.pinned_rate_set_id {
        Some(Id(id)) => sqlx::query_as(SUMMARY).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?,
        None => None,
    };
    Reply::json(&Policy {
        project_id: kept.project_id,
        estimating_currency: kept.estimating_currency,
        procurement_currency: kept.procurement_currency,
        reporting_currency: kept.reporting_currency,
        rate_mode: kept.rate_mode,
        pinned_rate_set_id: kept.pinned_rate_set_id,
        pinned_rate_set,
        max_rate_age_days: kept.max_rate_age_days,
        note: kept.note,
    })
}

#[derive(Serialize)]
struct Detail {
    #[serde(flatten)]
    summary: RateSet,
    rates: Map<String, Value>,
}

/// A rate with six decimals, or with all it has when that would lose a digit. A stored rate has at
/// most ten decimals, so one below 1 has fewer than the twelve digits Python keeps.
fn rate_text(stored: &str) -> Result<String, Stop> {
    let rate = Num::read(stored)?.ok_or(Stop::Forward("a rate that is no number"))?;
    let six = rate.round(6)?;
    if rate.is_zero() || rate.abs().compare(Num::ONE)?.is_ge() || six.compare(rate)?.is_eq() {
        return Ok(six.to_string());
    }
    let decimals = stored.split_once('.').map_or("", |(_, decimals)| decimals);
    let zeros = u32::try_from(decimals.len() - decimals.trim_start_matches('0').len()).unwrap_or_default();
    Ok(rate.round(12 + zeros)?.to_string())
}

const SUMMARY: &str = concat!(
    "SELECT s.id, s.base_currency, to_char(s.rate_date, 'YYYY-MM-DD') AS rate_date, s.source, s.source_ref, ",
    moment!("s.fetched_at"),
    " AS fetched_at, s.is_locked, s.note, \
     (SELECT count(*) FROM oe_fx_rate_quote q WHERE q.rate_set_id = s.id) AS quote_count, \
     ARRAY(SELECT q.currency::text FROM oe_fx_rate_quote q WHERE q.rate_set_id = s.id \
           ORDER BY q.currency COLLATE \"C\") AS currencies \
     FROM oe_fx_rate_set s WHERE s.id = $1"
);
const QUOTES: &str = "SELECT upper(currency), rate::text FROM oe_fx_rate_quote WHERE rate_set_id = $1 \
     ORDER BY upper(currency) COLLATE \"C\"";

fn rates(quotes: Vec<(String, String)>) -> Result<Map<String, Value>, Stop> {
    quotes.into_iter().map(|(currency, rate)| Ok((currency, rate_text(&rate)?.into()))).collect()
}

async fn rate_set(ctx: Ctx, _: Principal) -> Outcome {
    let id = ctx.id("rate_set_id")?;
    let summary: Option<RateSet> = sqlx::query_as(SUMMARY).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let summary = summary.ok_or(Stop::Forward("no such rate set, which Python says"))?;
    let quotes: Vec<(String, String)> = sqlx::query_as(QUOTES).bind(id).fetch_all(&ctx.pool).await?;
    Reply::json(&Detail { summary, rates: rates(quotes)? })
}

struct Asked<'a> {
    base: Option<String>,
    source: Option<&'a str>,
    limit: i64,
    offset: i64,
}

impl<'a> Asked<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let base = ask::text(ctx, "base", 3, 3)?;
        if base.is_some_and(|base| !base.is_ascii()) {
            return Err(Stop::Forward("a currency that Python may write another way"));
        }
        Ok(Self {
            base: base.map(str::to_ascii_uppercase),
            source: ask::text(ctx, "source", 0, 30)?.filter(|source| !source.is_empty()),
            limit: ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50),
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
        })
    }
}

async fn rate_sets(ctx: Ctx, _: Principal) -> Outcome {
    const COUNT: &str = "SELECT count(*) FROM oe_fx_rate_set s \
         WHERE ($1::text IS NULL OR s.base_currency = $1) AND ($2::text IS NULL OR s.source = $2)";
    const SQL: &str = concat!(
        "SELECT s.id, s.base_currency, to_char(s.rate_date, 'YYYY-MM-DD') AS rate_date, s.source, s.source_ref, ",
        moment!("s.fetched_at"),
        " AS fetched_at, s.is_locked, s.note, \
         (SELECT count(*) FROM oe_fx_rate_quote q WHERE q.rate_set_id = s.id) AS quote_count, \
         ARRAY(SELECT q.currency::text FROM oe_fx_rate_quote q WHERE q.rate_set_id = s.id \
               ORDER BY q.currency COLLATE \"C\") AS currencies \
         FROM oe_fx_rate_set s \
         WHERE ($1::text IS NULL OR s.base_currency = $1) AND ($2::text IS NULL OR s.source = $2) \
         ORDER BY s.rate_date DESC, s.fetched_at DESC LIMIT $3 OFFSET $4"
    );
    let asked = Asked::read(&ctx)?;
    let total: i64 =
        sqlx::query_scalar(COUNT).bind(asked.base.as_deref()).bind(asked.source).fetch_one(&ctx.pool).await?;
    let items: Vec<RateSet> = sqlx::query_as(SQL)
        .bind(asked.base.as_deref())
        .bind(asked.source)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&RateSets { total, items })
}
