//! What stands between a write and a bill: its lock and the version of a line.

use http::StatusCode;
use oe_core::{Change, Refusal, Stop};

/// Python words the refusal of a locked bill in the reader's language.
fn open(locked: Option<bool>) -> Result<(), Stop> {
    match locked {
        Some(false) => Ok(()),
        _ => Err(Stop::Forward("a bill that is locked or gone")),
    }
}

/// Stop before a locked bill is changed. The row stays locked until the write ends.
pub(crate) async fn writable(change: &mut Change, bill: &str) -> Result<(), Stop> {
    let locked: Option<bool> = sqlx::query_scalar("SELECT is_locked FROM oe_boq_boq WHERE id = $1 FOR NO KEY UPDATE")
        .bind(bill)
        .fetch_optional(change.db())
        .await?;
    open(locked)
}

/// Hold a bill until the write ends, locked or not.
pub(crate) async fn locked(change: &mut Change, bill: &str) -> Result<(), Stop> {
    sqlx::query("SELECT 1 FROM oe_boq_boq WHERE id = $1 FOR UPDATE").bind(bill).fetch_optional(change.db()).await?;
    Ok(())
}

/// The version a changed line gets. `sent` is the one the client read; without it nothing is checked.
/// The handler holds the row `FOR UPDATE`.
#[cfg_attr(not(test), expect(dead_code, reason = "for the position writes, which publish events"))]
pub(crate) fn next_version(held: i64, sent: Option<i64>) -> Result<i64, Stop> {
    match sent {
        Some(sent) if sent != held => {
            let detail = format!(
                "Position was modified by another writer (server version {held}, client supplied {sent}). \
                 Reload and retry."
            );
            Err(Refusal::new(StatusCode::CONFLICT, detail).into())
        }
        _ => held.checked_add(1).ok_or(Stop::Forward("a version that cannot grow")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_an_open_bill_is_written() {
        assert!(open(Some(false)).is_ok());
        for locked in [Some(true), None] {
            assert!(matches!(open(locked), Err(Stop::Forward(_))));
        }
    }

    #[test]
    fn versions() {
        assert_eq!(next_version(7, None).unwrap(), 8);
        assert_eq!(next_version(7, Some(7)).unwrap(), 8);
        let Err(Stop::Refuse(refusal)) = next_version(7, Some(6)) else { panic!("an old version passed") };
        assert_eq!(refusal.status, StatusCode::CONFLICT);
        assert_eq!(
            refusal.detail,
            "Position was modified by another writer (server version 7, client supplied 6). Reload and retry."
        );
    }
}
