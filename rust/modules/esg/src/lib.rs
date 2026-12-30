//! Environmental, social and governance readings of a project.

mod catalogue;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;

const READ: &str = "esg.read";

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let by_id =
        Access::NoProject { permission: Some(READ), reason: "the handler checks the project the record belongs to" };
    let anyone = Access::Permission("esg.read");
    Module::new("esg")
        .get("metrics", "/api/v1/esg/metrics/", anyone, State::On, catalogue::definitions)
        .get("metrics_bare", "/api/v1/esg/metrics", anyone, State::On, catalogue::definitions)
        .get("summary", "/api/v1/esg/summary/", of_project, State::On, catalogue::summary)
        .get("summary_bare", "/api/v1/esg/summary", of_project, State::On, catalogue::summary)
        .get("list_entries", "/api/v1/esg/entries/", of_project, State::On, entries)
        .get("list_entries_bare", "/api/v1/esg/entries", of_project, State::On, entries)
        .get("get_entry", "/api/v1/esg/entries/{entry_id}", by_id, State::On, entry)
        .write_body(
            "update_entry",
            Method::PATCH,
            "/api/v1/esg/entries/{entry_id}",
            Access::NoProject { permission: Some("esg.write"), reason: "the handler checks the project of the record" },
            State::On,
            write::update_entry,
        )
}

#[derive(Serialize, FromRow)]
struct Entry {
    id: Id,
    project_id: Id,
    metric_key: String,
    period: String,
    value: String,
    target: Option<String>,
    note: Option<String>,
    created_by: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! entry_rows {
    ($rest:literal) => {
        concat!(
            "SELECT s.id, s.project_id, s.metric_key, s.period, s.value::text AS value, s.target::text AS target, ",
            "s.note, s.created_by, s.metadata::text AS metadata, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM oe_esg_entry s WHERE ",
            $rest
        )
    };
}

const ENTRIES: &str = entry_rows!(
    "s.project_id = $1 AND ($2::text IS NULL OR s.metric_key = $2) \
     ORDER BY s.period DESC, s.metric_key LIMIT $3 OFFSET $4"
);
const ENTRY: &str = entry_rows!("s.id = $1");

async fn entries(ctx: Ctx, _: Principal) -> Outcome {
    let PageQuery { limit, offset } = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 100, 500)?;
    let rows: Vec<Entry> = sqlx::query_as(ENTRIES)
        .bind(ctx.project()?)
        .bind(ctx.query("metric"))
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn entry(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Entry> =
        sqlx::query_as(ENTRY).bind(ctx.id("entry_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python words this refusal"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}

// Last, so that the macros above are in scope.
mod write;
