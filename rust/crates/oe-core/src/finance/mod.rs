//! What several modules do to the books: a paid invoice reaching the budget and the cost spine, and
//! the stored values these read.

pub mod budget_sync;
pub mod cost_types;
pub mod numbering;
pub mod position;
pub mod settle;

use serde_json::Value;
use sqlx::PgConnection;

use crate::{Stop, num::Num};

pub fn dec(text: Option<&str>) -> Result<Num, Stop> {
    Ok(match text.filter(|text| !text.is_empty()) {
        Some(text) => Num::read(text)?.unwrap_or(Num::ZERO),
        None => Num::ZERO,
    })
}

/// The id a stored value names. A spelling `uuid.UUID` also reads is left to Python.
pub fn id_of(value: Option<&str>) -> Result<Option<String>, Stop> {
    let Some(value) = value.filter(|value| !value.is_empty()) else { return Ok(None) };
    let canonical = value.len() == 36
        && value.bytes().enumerate().all(|(at, b)| match at {
            8 | 13 | 18 | 23 => b == b'-',
            _ => matches!(b, b'0'..=b'9' | b'a'..=b'f'),
        });
    if canonical {
        return Ok(Some(value.to_owned()));
    }
    let bare = value.replace("urn:", "").replace("uuid:", "").replace(['{', '}', '-'], "");
    if bare.len() == 32 && bare.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(Stop::Forward("an id in another spelling"));
    }
    Ok(None)
}

pub fn json_of(text: Option<&str>) -> Result<Value, Stop> {
    match text {
        Some(text) => serde_json::from_str(text).map_err(|_| Stop::Forward("a stored value Python reads")),
        None => Ok(Value::Null),
    }
}

/// Writes of one record of this server wait for each other. A row lock would also hold back Python,
/// which takes the invoice only when it updates it, and two payments under one key could then wait
/// for each other.
pub async fn in_turn(db: &mut PgConnection, what: &str, id: &str) -> Result<(), Stop> {
    sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended('oe-finance:' || $1 || ':' || $2, 0))")
        .bind(what)
        .bind(id)
        .execute(db)
        .await?;
    Ok(())
}
