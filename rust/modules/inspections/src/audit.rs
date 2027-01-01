//! What offline merges changed on one inspection, field by field.

use http::StatusCode;
use oe_core::{
    Ctx, Outcome, Principal, Refusal, Reply, Rule, Stop, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    created: String,
    metadata: Stored<Option<Record>>,
    before_state: Stored<Option<Record>>,
    after_state: Stored<Option<Record>>,
    actor_id: Option<Id>,
}

#[derive(Serialize)]
struct Entry {
    id: Id,
    created_at: String,
    field: Option<String>,
    side: Option<String>,
    old_value: Value,
    new_value: Value,
    actor_id: Option<Id>,
    device_id: Option<String>,
    base_version: Option<i64>,
    version: Option<i64>,
}

#[derive(Serialize)]
struct Entries {
    items: Vec<Entry>,
    total: i64,
    offset: i64,
    limit: i64,
}

const PROJECT: &str = "SELECT project_id FROM oe_inspections_inspection WHERE id = $1";
const COUNT: &str = "SELECT count(*) FROM oe_activity_log t \
     WHERE t.entity_type = 'quality_inspection' AND t.entity_id = $1 AND t.action = 'offline_merge'";
const ROWS: &str = concat!(
    "SELECT t.id, ",
    moment!("t.created_at"),
    " AS created, coalesce(t.metadata::text, 'null') AS metadata, coalesce(t.before_state::text, 'null') AS before_state, \
     coalesce(t.after_state::text, 'null') AS after_state, t.actor_id FROM oe_activity_log t \
     WHERE t.entity_type = 'quality_inspection' AND t.entity_id = $1 AND t.action = 'offline_merge' \
     ORDER BY t.created_at, t.ctid LIMIT $2 OFFSET $3"
);
const OTHER: Stop = Stop::Forward("a merge note of another shape");

pub fn page(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    Ok((offset, ask::whole(ctx, "limit", 1, 1000)?.unwrap_or(1000)))
}

fn word(note: &Record, name: &str) -> Result<Option<String>, Stop> {
    match note.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(OTHER),
    }
}

fn number(note: &Record, name: &str) -> Result<Option<i64>, Stop> {
    match note.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(value) => value.as_i64().map(Some).ok_or(OTHER),
    }
}

fn entry(row: Row) -> Result<Entry, Stop> {
    let note = row.metadata.0.unwrap_or_default();
    let field = word(&note, "field")?;
    let value = |state: Option<Record>| state?.remove(field.as_deref()?);
    Ok(Entry {
        id: row.id,
        created_at: row.created.replace('Z', "+00:00"),
        side: word(&note, "side")?,
        old_value: value(row.before_state.0).unwrap_or_default(),
        new_value: value(row.after_state.0).unwrap_or_default(),
        actor_id: row.actor_id,
        device_id: word(&note, "device_id")?,
        base_version: number(&note, "base_version")?,
        version: number(&note, "version")?,
        field,
    })
}

pub async fn merge_audit(ctx: Ctx, user: Principal) -> Outcome {
    let (offset, limit) = page(&ctx)?;
    let item = ctx.id("inspection_id")?;
    let project: Option<String> = sqlx::query_scalar(PROJECT).bind(item).fetch_optional(&ctx.pool).await?;
    let project = project.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Inspection not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let total = sqlx::query_scalar(COUNT).bind(item).fetch_one(&ctx.pool).await?;
    let rows: Vec<Row> =
        sqlx::query_as(ROWS).bind(item).bind(limit).bind(offset).fetch_all(&ctx.pool).await.map_err(failed)?;
    let items = rows.into_iter().map(entry).collect::<Result<_, _>>()?;
    Reply::json(&Entries { items, total, offset, limit })
}
