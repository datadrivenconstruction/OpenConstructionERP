//! The check of a commitment against the release matrix of its project (`core/commitment_guard.py`),
//! for the projects that have nothing to check. A project that warns or blocks is left to Python,
//! whose checker counts the commitments and writes the audit row.
//!
//! Call it on the connection of the write, before anything that does not roll back with it.

use serde_json::{Value, json};
use sqlx::PgConnection;

use crate::{Stop, stored::failed};

const CHECKED: Stop = Stop::Forward("a commitment the release matrix of the project has a say on");

async fn enforcement(db: &mut PgConnection, project_id: &str) -> Result<Option<String>, Stop> {
    sqlx::query_scalar("SELECT enforcement FROM oe_commitment_matrix WHERE project_id = $1")
        .bind(project_id)
        .fetch_optional(db)
        .await
        .map_err(failed)
}

fn passes(enforcement: Option<&str>) -> bool {
    enforcement.is_none_or(|mode| mode == "off")
}

/// `enforce`: the verdict of a project without a matrix, or with one that is off.
pub async fn enforce(db: &mut PgConnection, project_id: &str) -> Result<Value, Stop> {
    if !passes(enforcement(db, project_id).await?.as_deref()) {
        return Err(CHECKED);
    }
    Ok(json!({"result": "ok", "reasons": [], "item_id": null}))
}

/// `change_threshold`: passes where there is no matrix at all, so that the constant of the caller
/// applies. A matrix that is off still names a threshold.
pub async fn no_change_threshold(db: &mut PgConnection, project_id: &str) -> Result<(), Stop> {
    match enforcement(db, project_id).await? {
        None => Ok(()),
        Some(_) => Err(CHECKED),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_project_that_enforces_is_checked() {
        for (mode, passed) in [(None, true), (Some("off"), true), (Some("warn"), false), (Some("block"), false)] {
            assert_eq!(passes(mode), passed, "{mode:?}");
        }
    }
}
