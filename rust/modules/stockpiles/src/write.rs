//! A survey that is not booked is removed. Python notes it in the audit log, which it also mirrors
//! into the history.

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Events, History, Principal, Refusal, Reply, Rule, Stop, Written, new_id, projects,
};
use serde_json::{Map, Value};

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("survey_id")?.to_owned();
    let (project, status): (String, String) =
        sqlx::query_as("SELECT project_id, status FROM oe_stockpile_survey WHERE id = $1 FOR UPDATE")
            .bind(&id)
            .fetch_optional(change.db())
            .await?
            .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Survey not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status == "booked" {
        let detail = "This survey is booked in the inventory and cannot change";
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let details = Map::from_iter([("project_id".to_owned(), Value::String(project))]);
    sqlx::query(
        "INSERT INTO oe_core_audit_log (id, created_at, updated_at, action, entity_type, entity_id, user_id, details) \
         SELECT $1, now, now, 'delete', 'stockpile_survey', $2, $3, $4::text::json FROM clock_timestamp() now",
    )
    .bind(new_id())
    .bind(&id)
    .bind(&user.id)
    .bind(oe_core::json::dumps(&Value::Object(details.clone())))
    .execute(change.db())
    .await?;
    sqlx::query("DELETE FROM oe_stockpile_survey WHERE id = $1").bind(&id).execute(change.db()).await?;
    let entry = Activity {
        entity_type: "stockpile_survey",
        entity_id: id,
        action: "delete",
        module: Some("audit_legacy_shim"),
        metadata: details,
    };
    Ok(change.done(Reply::empty(), History::Rows(vec![entry]), Events::Silent("and publishes no event")))
}
