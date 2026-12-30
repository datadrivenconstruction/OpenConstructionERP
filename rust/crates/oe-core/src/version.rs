//! `app/core/optimistic_lock.py`: records that count their changes. A request with `If-Match` never
//! gets here, so only the version in the body counts.

use http::StatusCode;
use serde::Serialize;
use serde_json::json;

use crate::{Refusal, Stop};

/// Refuse a change of another version than the stored one, and show what is stored. Without a
/// version the last writer wins.
pub fn check<T: Serialize>(current: i32, expected: Option<i64>, row: &T) -> Result<(), Stop> {
    let Some(expected) = expected.filter(|expected| *expected != i64::from(current)) else { return Ok(()) };
    let detail = json!({
        "code": "version_conflict",
        "message": format!(
            "This record was changed by someone else (you edited version {expected}, the current version is \
             {current}). Review the current values and merge your changes."
        ),
        "current_version": current,
        "current": row,
    });
    Err(Refusal::new(StatusCode::CONFLICT, detail).into())
}

/// The version after a change. Python counts a stored 0 as 1.
#[must_use]
pub const fn next(current: i32) -> i32 {
    if current == 0 { 2 } else { current.saturating_add(1) }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn versions() {
        assert!(check(3, None, &1).is_ok() && check(3, Some(3), &1).is_ok());
        let Err(Stop::Refuse(refusal)) = check(3, Some(2), &json!({"b": 1, "a": 2})) else { panic!("no refusal") };
        assert_eq!(refusal.status, StatusCode::CONFLICT);
        assert!(refusal.detail.to_string().ends_with(r#""current_version":3,"current":{"b":1,"a":2}}"#));
        assert_eq!([next(0), next(1), next(7)], [2, 2, 8]);
    }
}
