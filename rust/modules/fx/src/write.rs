//! Changes of the recorded rate sets and of the currency policy of a project.
//!
//! Python keeps no history of these and publishes no event. Every refusal is left to Python.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Update, Written,
    body::{amount, day, flag, id, one_of, text, whole},
    new_id,
    num::Num,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::Value;

use crate::{Detail, QUOTES, RateSet, SUMMARY, rates};

const MISSING: Stop = Stop::Forward("Python words this refusal");

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("Python logs no activity for these"), Events::Silent("and publishes no event"))
}

/// Three letters, trimmed and in capitals. Python takes other alphabets too, so those are its own.
fn code(sent: &str) -> Option<String> {
    let code = sent.trim();
    (code.len() == 3 && code.bytes().all(|byte| byte.is_ascii_alphabetic())).then(|| code.to_ascii_uppercase())
}

fn currency(value: &Value) -> Option<String> {
    text(3, 3)(value).and_then(|sent| code(&sent))
}

/// Above zero and within what the column holds.
fn rate(value: &Value) -> Option<String> {
    let rate = amount(value)?;
    let most = Num::new(9_999_999_999, 0);
    let held = !rate.is_negative() && !rate.is_zero() && rate.compare(most).is_ok_and(std::cmp::Ordering::is_le);
    held.then(|| rate.to_string())
}

/// The currencies and their rates as sent. A later spelling of one code wins.
fn quoted(value: &Value) -> Option<Vec<(String, String)>> {
    let sent = value.as_object().filter(|sent| !sent.is_empty())?;
    let mut quotes: Vec<(String, String)> = Vec::new();
    for (name, value) in sent {
        let (name, rate) = (code(name)?, rate(value)?);
        match quotes.iter_mut().find(|(known, _)| *known == name) {
            Some(quote) => quote.1 = rate,
            None => quotes.push((name, rate)),
        }
    }
    Some(quotes)
}

/// `RateSetCreateRequest`.
pub(crate) struct NewRateSet {
    base_currency: String,
    rate_date: String,
    rates: Vec<(String, String)>,
    source: String,
    source_ref: String,
    note: String,
    lock: bool,
}

impl Input for NewRateSet {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            base_currency: fields.get("base_currency", currency)?.or("EUR".to_owned())?,
            rate_date: fields.get("rate_date", day)?.required()?.to_string(),
            rates: fields.get("rates", quoted)?.required()?,
            source: fields.get("source", text(0, 30))?.or("manual".to_owned())?,
            source_ref: fields.get("source_ref", text(0, 500))?.or(String::new())?,
            note: fields.get("note", text(0, 500))?.or(String::new())?,
            lock: fields.get("lock", flag)?.or(false)?,
        })
    }
}

async fn shown(change: &mut Change, rate_set_id: &str) -> Result<Detail, Stop> {
    let summary: RateSet = sqlx::query_as(SUMMARY).bind(rate_set_id).fetch_one(change.db()).await.map_err(failed)?;
    let quotes: Vec<(String, String)> = sqlx::query_as(QUOTES).bind(rate_set_id).fetch_all(change.db()).await?;
    Ok(Detail { summary, rates: rates(quotes)? })
}

pub(crate) async fn create_rate_set(
    _: Ctx,
    _: Principal,
    new: NewRateSet,
    mut change: Change,
) -> Result<Written, Stop> {
    let mut rate_set_id = new_id();
    let added = sqlx::query(
        "INSERT INTO oe_fx_rate_set (id, base_currency, rate_date, source, source_ref, note, is_locked, fetched_at, \
         created_at, updated_at) SELECT $1, $2, $3::text::date, $4, $5, $6, $7, t, t, t FROM clock_timestamp() t \
         ON CONFLICT DO NOTHING",
    )
    .bind(&rate_set_id)
    .bind(&new.base_currency)
    .bind(&new.rate_date)
    .bind(&new.source)
    .bind(&new.source_ref)
    .bind(&new.note)
    .bind(new.lock)
    .execute(change.db())
    .await?;
    if added.rows_affected() == 0 {
        // The set of this base, date and source is on file: its quotes are replaced.
        let (found, source_ref, note, is_locked): (Id, String, String, bool) = sqlx::query_as(
            "SELECT id, source_ref, note, is_locked FROM oe_fx_rate_set \
             WHERE base_currency = $1 AND rate_date = $2::text::date AND source = $3 FOR UPDATE",
        )
        .bind(&new.base_currency)
        .bind(&new.rate_date)
        .bind(&new.source)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
        if is_locked {
            return Err(MISSING);
        }
        rate_set_id = found.0;
        let mut update = Update::new("oe_fx_rate_set");
        update.set("source_ref", &source_ref, new.source_ref);
        update.set("note", &note, new.note);
        if new.lock {
            update.put("is_locked", true, "");
        }
        update.run(&rate_set_id, change.db()).await?;
        sqlx::query("DELETE FROM oe_fx_rate_quote WHERE rate_set_id = $1")
            .bind(&rate_set_id)
            .execute(change.db())
            .await?;
    }
    // The base is 1 without saying so.
    let (currencies, values): (Vec<String>, Vec<String>) =
        new.rates.into_iter().filter(|(name, _)| *name != new.base_currency).unzip();
    let ids: Vec<String> = currencies.iter().map(|_| new_id()).collect();
    sqlx::query(
        "INSERT INTO oe_fx_rate_quote (id, rate_set_id, currency, rate, created_at, updated_at) \
         SELECT q.id, $2, q.currency, q.rate::numeric, t, t \
         FROM unnest($1::text[], $3::text[], $4::text[]) AS q(id, currency, rate), clock_timestamp() t",
    )
    .bind(ids)
    .bind(&rate_set_id)
    .bind(currencies)
    .bind(values)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&shown(&mut change, &rate_set_id).await?)?.created();
    Ok(done(change, reply))
}

/// `RateSetLockRequest`.
pub(crate) struct Lock {
    locked: bool,
}

impl Input for Lock {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { locked: fields.get("locked", flag)?.required()? })
    }
}

/// The rate set in the path, locked for this change, and whether it is locked for good.
async fn held(ctx: &Ctx, change: &mut Change) -> Result<(String, bool), Stop> {
    let rate_set_id = ctx.id("rate_set_id")?.to_owned();
    let found: Option<bool> = sqlx::query_scalar("SELECT is_locked FROM oe_fx_rate_set WHERE id = $1 FOR UPDATE")
        .bind(&rate_set_id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    Ok((rate_set_id, found.ok_or(MISSING)?))
}

pub(crate) async fn lock_rate_set(ctx: Ctx, _: Principal, new: Lock, mut change: Change) -> Result<Written, Stop> {
    let (rate_set_id, is_locked) = held(&ctx, &mut change).await?;
    let mut update = Update::new("oe_fx_rate_set");
    update.set("is_locked", &is_locked, new.locked);
    update.run(&rate_set_id, change.db()).await?;
    let reply = Reply::json(&shown(&mut change, &rate_set_id).await?)?;
    Ok(done(change, reply))
}

pub(crate) async fn delete_rate_set(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let (rate_set_id, is_locked) = held(&ctx, &mut change).await?;
    if is_locked {
        return Err(MISSING);
    }
    sqlx::query("DELETE FROM oe_fx_rate_quote WHERE rate_set_id = $1").bind(&rate_set_id).execute(change.db()).await?;
    // The database takes the set off the policies that pin it.
    sqlx::query("DELETE FROM oe_fx_rate_set WHERE id = $1").bind(&rate_set_id).execute(change.db()).await?;
    Ok(done(change, Reply::empty()))
}

/// `FxPolicyRequest`.
pub(crate) struct NewPolicy {
    estimating: String,
    procurement: String,
    reporting: String,
    rate_mode: String,
    pinned: Option<String>,
    max_rate_age_days: i32,
    note: String,
}

impl Input for NewPolicy {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let of = |name| fields.get(name, currency)?.or("EUR".to_owned());
        let age = |value: &Value| whole(0, 3650)(value).and_then(|days| i32::try_from(days).ok());
        Ok(Self {
            estimating: of("estimating_currency")?,
            procurement: of("procurement_currency")?,
            reporting: of("reporting_currency")?,
            rate_mode: fields.get("rate_mode", one_of(&["live", "pinned"]))?.or("live".to_owned())?,
            pinned: fields.get("pinned_rate_set_id", id)?.optional(),
            max_rate_age_days: fields.get("max_rate_age_days", age)?.or(30)?,
            note: fields.get("note", text(0, 500))?.or(String::new())?,
        })
    }
}

#[derive(Serialize)]
struct Policy {
    project_id: String,
    estimating_currency: String,
    procurement_currency: String,
    reporting_currency: String,
    rate_mode: String,
    pinned_rate_set_id: Option<String>,
    pinned_rate_set: Option<RateSet>,
    max_rate_age_days: i32,
    note: String,
}

const CHANGE_POLICY: &str = "UPDATE oe_fx_policy SET estimating_currency = $2, procurement_currency = $3, \
    reporting_currency = $4, rate_mode = $5, pinned_rate_set_id = $6, max_rate_age_days = $7, note = $8, \
    updated_at = clock_timestamp() WHERE project_id = $1 AND (estimating_currency, procurement_currency, \
    reporting_currency, rate_mode, pinned_rate_set_id, max_rate_age_days, note) \
    IS DISTINCT FROM ($2, $3, $4, $5, $6, $7, $8)";

const ADD_POLICY: &str = "INSERT INTO oe_fx_policy (project_id, estimating_currency, procurement_currency, \
    reporting_currency, rate_mode, pinned_rate_set_id, max_rate_age_days, note, id, created_at, updated_at) \
    SELECT $1, $2, $3, $4, $5, $6, $7, $8, $9, t, t FROM clock_timestamp() t ON CONFLICT DO NOTHING";

pub(crate) async fn put_fx_policy(
    ctx: Ctx,
    _: Principal,
    new: NewPolicy,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let pinned_rate_set = match &new.pinned {
        // A set that is not on file is refused, or breaks the key of the column.
        Some(pinned) => Some(
            sqlx::query_as::<_, RateSet>(SUMMARY)
                .bind(pinned)
                .fetch_optional(change.db())
                .await
                .map_err(failed)?
                .ok_or(MISSING)?,
        ),
        None if new.rate_mode == "pinned" => return Err(MISSING),
        None => None,
    };
    let added = sqlx::query(ADD_POLICY)
        .bind(&project)
        .bind(&new.estimating)
        .bind(&new.procurement)
        .bind(&new.reporting)
        .bind(&new.rate_mode)
        .bind(&new.pinned)
        .bind(new.max_rate_age_days)
        .bind(&new.note)
        .bind(new_id())
        .execute(change.db())
        .await?;
    if added.rows_affected() == 0 {
        sqlx::query(CHANGE_POLICY)
            .bind(&project)
            .bind(&new.estimating)
            .bind(&new.procurement)
            .bind(&new.reporting)
            .bind(&new.rate_mode)
            .bind(&new.pinned)
            .bind(new.max_rate_age_days)
            .bind(&new.note)
            .execute(change.db())
            .await?;
    }
    let reply = Reply::json(&Policy {
        project_id: project,
        estimating_currency: new.estimating,
        procurement_currency: new.procurement,
        reporting_currency: new.reporting,
        rate_mode: new.rate_mode,
        pinned_rate_set_id: new.pinned,
        pinned_rate_set,
        max_rate_age_days: new.max_rate_age_days,
        note: new.note,
    })?;
    Ok(done(change, reply))
}

pub(crate) async fn delete_fx_policy(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let gone = sqlx::query("DELETE FROM oe_fx_policy WHERE project_id = $1")
        .bind(ctx.project()?)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(MISSING);
    }
    Ok(done(change, Reply::empty()))
}
