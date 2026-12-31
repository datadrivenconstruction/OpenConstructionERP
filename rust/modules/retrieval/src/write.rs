//! Counting a use of a saved search and deleting one. A search is private to its owner.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, History, Module, Principal, Refusal, Reply, State, Stop, Written, moment,
    stored::{Id, failed},
};
use serde::Serialize;

use crate::Facets;

pub(crate) fn routes(module: Module) -> Module {
    let own = Access::NoProject { permission: None, reason: "a saved search belongs to the person who pinned it" };
    module
        .write(
            "record_saved_search_use",
            Method::POST,
            "/api/v1/retrieval/saved-searches/{saved_id}/use",
            own,
            State::On,
            record_use,
        )
        .write(
            "delete_saved_search",
            Method::DELETE,
            "/api/v1/retrieval/saved-searches/{saved_id}",
            own,
            State::On,
            delete,
        )
}

const SILENT: (History, Events) =
    (History::Silent("saved searches have no history"), Events::Silent("and publish no event"));

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    project_id: Id,
    label: String,
    #[sqlx(flatten)]
    query: Facets,
    signature: String,
    use_count: i32,
    created: String,
    validation_status: String,
    /// Whether findings are stored, which Python rebuilds field by field.
    findings: bool,
}

#[derive(Serialize)]
struct Saved {
    id: Id,
    project_id: Id,
    label: String,
    query: Facets,
    signature: String,
    use_count: i32,
    last_used_at: String,
    created_at: String,
    updated_at: String,
    validation_status: String,
    validation_findings: [(); 0],
}

fn missing() -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, "Saved search not found").into()
}

async fn record_use(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("saved_id")?;
    let row: Row = sqlx::query_as(concat!(
        "SELECT id, project_id, label, text, party, record_type, date_from, date_to, entity, signature, use_count, ",
        moment!("created_at"),
        " AS created, validation_status, coalesce(validation_findings::text, 'null') NOT IN ('[]', 'null') AS findings \
         FROM oe_retrieval_saved_search WHERE id = $1 AND user_id = $2 FOR UPDATE"
    ))
    .bind(id)
    .bind(&user.id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?
    .ok_or_else(missing)?;
    if row.findings {
        return Err(Stop::Forward("a saved search with findings"));
    }
    let (used, at): (String, String) = sqlx::query_as(concat!(
        "UPDATE oe_retrieval_saved_search SET use_count = use_count + 1, last_used_at = clock_timestamp(), \
         updated_at = clock_timestamp() WHERE id = $1 RETURNING ",
        moment!("last_used_at"),
        ", ",
        moment!("updated_at")
    ))
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&Saved {
        id: row.id,
        project_id: row.project_id,
        label: row.label,
        query: row.query,
        signature: row.signature,
        use_count: row.use_count.saturating_add(1),
        last_used_at: used,
        created_at: row.created,
        updated_at: at,
        validation_status: row.validation_status,
        validation_findings: [],
    })?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let gone = sqlx::query("DELETE FROM oe_retrieval_saved_search WHERE id = $1 AND user_id = $2")
        .bind(ctx.id("saved_id")?)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(missing());
    }
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}
