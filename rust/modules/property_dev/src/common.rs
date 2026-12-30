//! What the writes of the registers share: the readers of body fields, and locking and removing
//! one record. Every refusal is left to Python, which words it in the user's language.

use oe_core::{
    Change, Ctx, Money, Principal, Reply, Stop, Written,
    body::{amount, decimal, stripped, whole},
    num::Num,
};
use serde_json::Value;

use crate::allowed;
pub(crate) use crate::brokers::{
    REFUSED, amounted, capitals, changed, choice, dated, done, dumped, filled, meta, percent, put, put_meta, stored,
};

/// `SELECT … FOR UPDATE` of one record of a table.
macro_rules! lock {
    ($table:literal) => {
        concat!("SELECT 1 FROM ", $table, " WHERE id = $1 FOR UPDATE")
    };
}
pub(crate) use lock;

/// An `int` within the bounds of the schema.
pub(crate) fn count(least: i32, most: i32) -> impl Fn(&Value) -> Option<i32> {
    move |value| whole(i64::from(least), i64::from(most))(value).and_then(|number| i32::try_from(number).ok())
}

/// `Decimal18_2` and the like with `ge=0`.
pub(crate) fn price(digits: u32, places: u32) -> impl Fn(&Value) -> Option<Num> {
    move |value| amount(value).filter(|number| !number.is_negative()).and_then(|_| decimal(digits, places)(value))
}

/// `Decimal…` with `ge=-bound, le=bound`, which are checked on what was sent.
pub(crate) fn around(bound: u32, digits: u32, places: u32) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        let limit = Num::new(u128::from(bound), 0);
        let inside = |number: Num| number.abs().compare(limit).is_ok_and(std::cmp::Ordering::is_le);
        amount(value).filter(|number| inside(*number)).and_then(|_| decimal(digits, places)(value))
    }
}

/// A `str` of a column or a schema with this maximum.
pub(crate) fn words(most: usize) -> impl Fn(&Value) -> Option<String> {
    stripped(0, most)
}

/// The amount as the answer to a new record shows it: with the digits that were sent.
pub(crate) fn shown(number: Option<Num>) -> Result<Option<Money>, Stop> {
    number.map(amounted).transpose()
}

/// An amount for a `::text::numeric` column.
pub(crate) fn text_of(number: Option<Num>) -> Option<String> {
    number.map(|number| number.to_string())
}

/// Lock the record, which another request may have removed meanwhile.
pub(crate) async fn hold(change: &mut Change, sql: &'static str, id: &str) -> Result<(), Stop> {
    let found: Option<i32> = sqlx::query_scalar(sql).bind(id).fetch_optional(change.db()).await?;
    found.map(|_| ()).ok_or(REFUSED)
}

/// Whether a query about the record `$1` says yes.
pub(crate) async fn says(change: &mut Change, sql: &'static str, id: &str) -> Result<bool, Stop> {
    Ok(sqlx::query_scalar(sql).bind(id).fetch_one(change.db()).await?)
}

/// The id named in the path, of a record the user may reach.
pub(crate) async fn mine_at<'a>(
    ctx: &'a Ctx,
    user: &Principal,
    name: &str,
    check: &'static str,
) -> Result<&'a str, Stop> {
    let id = ctx.id(name)?;
    allowed(ctx, user, check, id).await?;
    Ok(id)
}

/// `DELETE` of one record. What hangs off it goes by the foreign keys.
pub(crate) async fn remove(
    mut change: Change,
    lock: &'static str,
    delete: &'static str,
    id: &str,
) -> Result<Written, Stop> {
    hold(&mut change, lock, id).await?;
    sqlx::query(delete).bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}
