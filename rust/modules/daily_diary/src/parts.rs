//! What the changes of this module share.

use std::cmp::Ordering;

use http::StatusCode;
use oe_core::{
    Change, Events, Field, History, Refusal, Reply, Stop, Update, Written,
    body::{Moment, amount, decimal, whole},
    json,
    num::Num,
    stored::{Fraction, Id, plain},
};
use serde::Serialize;
use serde_json::{Value, json};

pub const NO_HISTORY: History = History::Silent("the diary writes no activity log");

/// Whether a field was sent, and inside its `null`.
pub type Sent<T> = Option<Option<T>>;

/// A field that may be left out, while its `null` fails in the database.
pub fn unless_null<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Absent => Ok(None),
        Field::Null => Err(Stop::Forward("a null for a column that takes none")),
        Field::Is(value) => Ok(Some(value)),
    }
}

/// `int` for a column of 32 bits.
pub fn count(most: i64) -> impl Fn(&Value) -> Option<i32> {
    move |value| whole(0, most)(value).and_then(|number| i32::try_from(number).ok())
}

pub fn degrees(most: f64) -> impl Fn(&Value) -> Option<Fraction> {
    move |value| value.as_f64().filter(|number| plain(*number) && number.abs() <= most).map(Fraction)
}

/// `DecimalN_2` between two bounds, which count before and after rounding.
pub fn between(digits: u32, below: u128, above: u128) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        let within = |number: Num| {
            let bound = Num::new(if number.is_negative() { below } else { above }, 0);
            number.abs().compare(bound).is_ok_and(Ordering::is_le)
        };
        decimal(digits, 2)(value).filter(|number| within(*number) && amount(value).is_some_and(within))
    }
}

pub fn json_text<T: Serialize>(value: &T) -> String {
    json::dumps(&json!(value))
}

pub fn digits(number: Option<Num>) -> Option<String> {
    number.map(|number| number.to_string())
}

pub fn put_text(update: &mut Update, column: &'static str, old: &mut Option<String>, new: Sent<String>) {
    if let Some(new) = new {
        update.put(column, new.clone(), "");
        *old = new;
    }
}

pub fn put_id(update: &mut Update, column: &'static str, old: &mut Option<Id>, new: Sent<String>) {
    if let Some(new) = new {
        update.put(column, new.clone(), "");
        *old = new.map(Id);
    }
}

pub fn put_number(update: &mut Update, column: &'static str, old: &mut Option<Num>, new: Sent<Num>) {
    if let Some(new) = new {
        update.put(column, digits(new), "::text::numeric");
        *old = new;
    }
}

pub fn put_moment(update: &mut Update, column: &'static str, old: &mut String, new: Option<&Moment>) {
    if let Some(new) = new {
        update.put(column, new.stored(), "::text::timestamptz");
        *old = new.shown();
    }
}

/// Run the update of a record and show it.
pub async fn changed<T: Serialize>(
    mut change: Change,
    update: Update,
    id: &str,
    mut record: T,
    stamp: impl FnOnce(&mut T, String),
) -> Result<Written, Stop> {
    if let Some(at) = update.run(id, change.db()).await? {
        stamp(&mut record, at);
    }
    let reply = Reply::json(&record)?;
    Ok(change.done(reply, NO_HISTORY, Events::Silent("only new records are announced")))
}

pub async fn deleted(mut change: Change, sql: &'static str, id: &str) -> Result<Written, Stop> {
    sqlx::query(sql).bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), NO_HISTORY, Events::Silent("only new records are announced")))
}

/// The signature of a sealed diary covers its photos. The diary stays as it is until the change is
/// done. Says whether there is one.
pub async fn may_change(change: &mut Change, diary: &str) -> Result<bool, Stop> {
    let status: Option<String> = sqlx::query_scalar("SELECT status FROM oe_daily_diary_diary WHERE id = $1 FOR SHARE")
        .bind(diary)
        .fetch_optional(change.db())
        .await?;
    let Some(status) = status else { return Ok(false) };
    unsealed(&status, diary)?;
    Ok(true)
}

/// `_entry_signed_immutable_detail`
pub fn unsealed(status: &str, diary: &str) -> Result<(), Stop> {
    if status != "signed" && status != "archived" {
        return Ok(());
    }
    // Python writes these braces as they are.
    let message = format!("Cannot modify entries of a {status} diary - the signed snapshot would be invalidated. ")
        + "Use POST /diaries/{diary_id}/unlock (manager+) first.";
    let detail = json!({"code": "entry_signed_immutable", "message": message, "diary_id": diary, "status": status});
    Err(Refusal::new(StatusCode::CONFLICT, detail).into())
}

/// Python allows a moment one day ahead. It judges those close to that or later itself.
pub async fn is_past(change: &mut Change, moment: &str) -> Result<(), Stop> {
    let past: bool = sqlx::query_scalar("SELECT $1::text::timestamptz < clock_timestamp() + interval '23 hours'")
        .bind(moment)
        .fetch_one(change.db())
        .await?;
    if past { Ok(()) } else { Err(Stop::Forward("a moment in the future")) }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn numbers_between_bounds() {
        let height = between(10, 12_000, 10_000);
        for (sent, kept) in [("-12000", "-12000"), ("10000.00", "10000.00"), ("0.005", "0.01"), ("-0.10", "-0.10")] {
            assert_eq!(height(&json!(sent)).unwrap().to_string(), kept);
        }
        for other in ["-12000.001", "10000.001", "10000.01"] {
            assert!(height(&json!(other)).is_none(), "{other}");
        }
        assert!(between(14, 0, 100_000_000)(&json!("-0.01")).is_none());
    }

    #[test]
    fn places_on_earth() {
        assert_eq!(degrees(90.0)(&json!(52)), Some(Fraction(52.0)));
        assert!(degrees(90.0)(&json!(90.1)).is_none() && degrees(90.0)(&json!("52")).is_none());
    }
}
