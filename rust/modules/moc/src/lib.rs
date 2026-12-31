//! Management of change: the entries of a project and their impacts.

mod rules;
mod write;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop, ask, projects,
    rules::Finding,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;

const READ: &str = "moc.read";

#[must_use]
pub fn module() -> Module {
    let listed = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let of_entry = Access::NoProject { permission: Some(READ), reason: "the handler checks the project of the entry" };
    let delete =
        Access::NoProject { permission: Some("moc.delete"), reason: "the handler checks the project of the entry" };
    let update =
        Access::NoProject { permission: Some("moc.update"), reason: "the handler checks the project of the entry" };
    let step = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the entry",
    };
    let new = Access::ProjectInBody { permission: Some("moc.create"), rule: Rule::Shared };
    Module::new("moc")
        .write_body("create_moc_entry", Method::POST, "/api/v1/moc/", new, State::On, write::create_moc_entry)
        .write_body(
            "review_moc_entry",
            Method::POST,
            "/api/v1/moc/{entry_id}/review",
            step("moc.review"),
            State::On,
            write::review_moc_entry,
        )
        .write_body(
            "accept_moc_entry",
            Method::POST,
            "/api/v1/moc/{entry_id}/accept",
            step("moc.approve"),
            State::On,
            write::accept_moc_entry,
        )
        .write_body(
            "decline_moc_entry",
            Method::POST,
            "/api/v1/moc/{entry_id}/decline",
            step("moc.approve"),
            State::On,
            write::decline_moc_entry,
        )
        .write_body(
            "implement_moc_entry",
            Method::POST,
            "/api/v1/moc/{entry_id}/implement",
            step("moc.implement"),
            State::On,
            write::implement_moc_entry,
        )
        .write("delete_moc_entry", Method::DELETE, "/api/v1/moc/{entry_id}", delete, State::On, write::delete_moc_entry)
        .write(
            "delete_moc_impact",
            Method::DELETE,
            "/api/v1/moc/{entry_id}/impacts/{impact_id}",
            update,
            State::On,
            write::delete_moc_impact,
        )
        .get("list_moc_entries", "/api/v1/moc/", listed, State::On, list_moc_entries)
        .get("get_moc_entry", "/api/v1/moc/{entry_id}", of_entry, State::On, get_moc_entry)
        .get("list_moc_impacts", "/api/v1/moc/{entry_id}/impacts", of_entry, State::On, list_moc_impacts)
}

#[derive(Debug, Serialize, sqlx::FromRow)]
struct Impact {
    id: Id,
    moc_entry_id: Id,
    impact_area: String,
    description: String,
    severity: String,
    cost_impact: Money,
    schedule_delta_days: i32,
    currency: String,
    mitigation: String,
    /// Findings of a write. A read has none.
    #[sqlx(skip)]
    validation_warnings: [(); 0],
}

#[derive(Debug, Serialize, sqlx::FromRow)]
struct Entry {
    id: Id,
    project_id: Id,
    code: String,
    title: String,
    description: String,
    change_category: String,
    risk_level: String,
    proposed_by: Option<String>,
    proposed_at: Option<String>,
    reviewed_by: Option<String>,
    reviewed_at: Option<String>,
    review_notes: String,
    decided_by: Option<String>,
    decided_at: Option<String>,
    decision_notes: String,
    implemented_by: Option<String>,
    implemented_at: Option<String>,
    cost_impact: Money,
    schedule_delta_days: i32,
    currency: String,
    status: String,
    variation_request_id: Option<Id>,
    variation_order_id: Option<Id>,
    change_order_id: Option<Id>,
    ball_in_court: Option<String>,
    response_due_date: Option<String>,
    metadata: Stored<Record>,
    #[sqlx(skip)]
    impacts: Vec<Impact>,
    #[sqlx(skip)]
    validation_warnings: Vec<Finding>,
}

macro_rules! entries {
    () => {
        "SELECT t.id, t.project_id, t.code, t.title, t.description, t.change_category, t.risk_level, t.proposed_by, t.proposed_at, t.reviewed_by, t.reviewed_at, t.review_notes, t.decided_by, t.decided_at, t.decision_notes, t.implemented_by, t.implemented_at, t.cost_impact, t.schedule_delta_days, t.currency, t.status, t.variation_request_id, t.variation_order_id, t.change_order_id, t.ball_in_court, t.response_due_date, \
         CASE WHEN json_typeof(t.metadata::json) = 'object' THEN t.metadata::text ELSE '{}' END AS metadata \
         FROM oe_moc_entry t "
    };
}

const LIST: &str = concat!(
    entries!(),
    "WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) ORDER BY t.created_at DESC, t.id LIMIT $3 OFFSET $4"
);
const ENTRY: &str = concat!(entries!(), "WHERE t.id = $1");
/// Impacts come in the order the database holds them, as in Python, which names none.
const IMPACTS: &str = "SELECT t.id, t.moc_entry_id, t.impact_area, t.description, t.severity, t.cost_impact, \
     t.schedule_delta_days, t.currency, t.mitigation FROM oe_moc_impact t WHERE t.moc_entry_id = ANY($1) ORDER BY t.ctid";

/// Give every entry its impacts, read at once.
async fn fill(ctx: &Ctx, entries: &mut [Entry]) -> Result<(), Stop> {
    let ids: Vec<&str> = entries.iter().map(|entry| entry.id.0.as_str()).collect();
    let impacts: Vec<Impact> = sqlx::query_as(IMPACTS).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    for impact in impacts {
        if let Some(entry) = entries.iter_mut().find(|entry| entry.id.0 == impact.moc_entry_id.0) {
            entry.impacts.push(impact);
        }
    }
    Ok(())
}

async fn list_moc_entries(ctx: Ctx, _: Principal) -> Outcome {
    let status = ask::text(&ctx, "status", 0, usize::MAX)?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 200)?.unwrap_or(50);
    let mut rows: Vec<Entry> = sqlx::query_as(LIST)
        .bind(ctx.project()?)
        .bind(status)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    fill(&ctx, &mut rows).await?;
    Reply::json(&rows)
}

/// The entry of the path, if the user may open its project.
async fn entry(ctx: &Ctx, user: &Principal) -> Result<Entry, Stop> {
    let row: Option<Entry> =
        sqlx::query_as(ENTRY).bind(ctx.id("entry_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such entry"))?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared)
        .await
        .map_err(|_| Stop::Forward("Python words this refusal"))?;
    Ok(row)
}

async fn get_moc_entry(ctx: Ctx, user: Principal) -> Outcome {
    let mut rows = [entry(&ctx, &user).await?];
    fill(&ctx, &mut rows).await?;
    Reply::json(&rows[0])
}

async fn list_moc_impacts(ctx: Ctx, user: Principal) -> Outcome {
    let entry = entry(&ctx, &user).await?;
    let impacts: Vec<Impact> =
        sqlx::query_as(IMPACTS).bind([entry.id.0.as_str()]).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&impacts)
}
