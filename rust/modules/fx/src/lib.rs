//! The recorded sets of exchange rates.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask, moment,
    stored::{Id, failed},
};
use serde::Serialize;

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
