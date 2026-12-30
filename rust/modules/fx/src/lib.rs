//! The recorded sets of exchange rates.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask, moment,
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
    Module::new("fx")
        .get("rate_sets", "/api/v1/fx/rate-sets/", Access::Permission("fx.read"), State::On, rate_sets)
        .reading(|ctx| Asked::read(ctx).map(drop))
        .get(
            "rate_set",
            "/api/v1/fx/rate-sets/{rate_set_id}/",
            Access::NoProject { permission: Some("fx.read"), reason: "an exchange rate set belongs to no project" },
            State::On,
            rate_set,
        )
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

async fn rate_set(ctx: Ctx, _: Principal) -> Outcome {
    const SQL: &str = concat!(
        "SELECT s.id, s.base_currency, to_char(s.rate_date, 'YYYY-MM-DD') AS rate_date, s.source, s.source_ref, ",
        moment!("s.fetched_at"),
        " AS fetched_at, s.is_locked, s.note, \
         (SELECT count(*) FROM oe_fx_rate_quote q WHERE q.rate_set_id = s.id) AS quote_count, \
         ARRAY(SELECT q.currency::text FROM oe_fx_rate_quote q WHERE q.rate_set_id = s.id \
               ORDER BY q.currency COLLATE \"C\") AS currencies \
         FROM oe_fx_rate_set s WHERE s.id = $1"
    );
    let id = ctx.id("rate_set_id")?;
    let summary: Option<RateSet> = sqlx::query_as(SQL).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let summary = summary.ok_or(Stop::Forward("no such rate set, which Python says"))?;
    let quotes: Vec<(String, String)> = sqlx::query_as(
        "SELECT upper(currency), rate::text FROM oe_fx_rate_quote WHERE rate_set_id = $1 \
         ORDER BY upper(currency) COLLATE \"C\"",
    )
    .bind(id)
    .fetch_all(&ctx.pool)
    .await?;
    let rates = quotes
        .into_iter()
        .map(|(currency, rate)| Ok((currency, rate_text(&rate)?.into())))
        .collect::<Result<_, Stop>>()?;
    Reply::json(&Detail { summary, rates })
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
