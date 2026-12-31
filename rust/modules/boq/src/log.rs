//! The activity of a bill, as a write of the router records it. The history of the platform is
//! another table, which the shared writer fills.

use oe_core::{Change, Principal, Stop, json::dumps, new_id};
use serde_json::{Value, json};

pub(crate) struct Entry {
    pub action: &'static str,
    pub target_type: &'static str,
    pub target_id: Option<String>,
    pub description: String,
}

/// One row of `oe_boq_activity_log`, in the project of the bill. Python swallows a failure here and
/// keeps the change; this write fails with it.
pub(crate) async fn log(change: &mut Change, user: &Principal, bill: &str, entry: Entry) -> Result<(), Stop> {
    log_changes(change, user, bill, entry, &json!({})).await
}

/// The same with the `changes` the row carries.
pub(crate) async fn log_changes(
    change: &mut Change,
    user: &Principal,
    bill: &str,
    entry: Entry,
    changes: &Value,
) -> Result<(), Stop> {
    sqlx::query(
        "INSERT INTO oe_boq_activity_log (id, created_at, updated_at, project_id, boq_id, user_id, action, \
         target_type, target_id, description, changes, metadata) \
         SELECT $1, t, t, project_id, id, $2, $3, $4, $5, $6, $8::text::json, '{}'::json \
         FROM oe_boq_boq, clock_timestamp() t WHERE id = $7",
    )
    .bind(new_id())
    .bind(&user.id)
    .bind(entry.action)
    .bind(entry.target_type)
    .bind(entry.target_id)
    .bind(entry.description)
    .bind(bill)
    .bind(dumps(changes))
    .execute(change.db())
    .await?;
    Ok(())
}
