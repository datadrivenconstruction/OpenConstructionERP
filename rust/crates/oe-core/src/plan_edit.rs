//! One revision of a record edited on the survey plan: `survey_core.plan_service.record_edit`.
//! Every module whose records are drawn on the plan writes it.

use serde_json::{Map, Value, json};

use crate::{Change, Principal, Stop, json::dumps, new_id, stored::failed, write::Activity};

/// A change of one record, as the history of the plan keeps it.
pub struct Edit<'a> {
    pub project: &'a str,
    /// `work_zone`, and how the trail names it: `survey_work_zone`.
    pub kind: &'static str,
    pub logged_as: &'static str,
    pub entity_id: &'a str,
    /// `create` or `update`, and the action of the trail: `plan_create`.
    pub op: &'static str,
    pub action: &'static str,
    pub before: Value,
    pub after: Value,
}

/// Write the revision and its audit entry, and return the row for the activity history.
/// `base_rev` is the revision the caller read; a stale one is Python's to refuse.
pub async fn record(
    change: &mut Change,
    user: &Principal,
    edit: Edit<'_>,
    base_rev: Option<i64>,
) -> Result<Activity, Stop> {
    let rev: Option<i32> = sqlx::query_scalar(
        "SELECT max(rev) FROM oe_survey_edit WHERE project_id = $1 AND entity_type = $2 AND entity_id = $3",
    )
    .bind(edit.project)
    .bind(edit.kind)
    .bind(edit.entity_id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let rev = rev.unwrap_or(0);
    if base_rev.is_some_and(|base| base != i64::from(rev)) {
        return Err(Stop::Forward("Python words the stale revision"));
    }
    sqlx::query(
        "INSERT INTO oe_survey_edit (id, project_id, entity_type, entity_id, rev, op, before, after, author, \
         author_name, note, created_at, updated_at) SELECT $1, $2, $3, $4, $5, $6, $7::text::json, $8::text::json, \
         $9, coalesce((SELECT coalesce(nullif(full_name, ''), email) FROM oe_users_user WHERE id = $9), ''), '', \
         t, t FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(edit.project)
    .bind(edit.kind)
    .bind(edit.entity_id)
    .bind(rev + 1)
    .bind(edit.op)
    .bind(dumps(&edit.before))
    .bind(dumps(&edit.after))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let details = json!({ "project_id": edit.project, "rev": rev + 1, "note": "" });
    sqlx::query(
        "INSERT INTO oe_core_audit_log (id, action, entity_type, entity_id, user_id, details, created_at, \
         updated_at) SELECT $1, $2, $3, $4, $5, $6::text::json, t, t FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(edit.action)
    .bind(edit.logged_as)
    .bind(edit.entity_id)
    .bind(&user.id)
    .bind(dumps(&details))
    .execute(change.db())
    .await?;
    let metadata = match details {
        Value::Object(fields) => fields,
        _ => Map::new(),
    };
    Ok(Activity {
        entity_type: edit.logged_as,
        entity_id: edit.entity_id.to_owned(),
        action: edit.action,
        module: Some("audit_legacy_shim"),
        metadata,
    })
}
