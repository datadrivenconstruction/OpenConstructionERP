//! Removals that are plain SQL: a plan item, a body, an engagement event, and the archive of a party.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Events, History, Module, Principal, Refusal, Reply, Rule, State, Stop, Written,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{Row, postgres::PgRow};

macro_rules! at {
    ($path:literal) => {
        concat!("/api/v1/stakeholders/projects/{project_id}/", $path)
    };
}

pub(crate) fn refuse<T>(ctx: &Ctx, status: StatusCode, code: &str) -> Result<T, Stop> {
    let key = format!("stakeholders.errors.{code}");
    let message = ctx.texts("modules/stakeholders/messages")?.say(&key, &[])?;
    Err(Refusal::new(status, json!({"code": code, "message_key": key, "message": message})).into())
}

/// The record of the project the path names, locked, or the 404.
async fn locked(ctx: &Ctx, change: &mut Change, sql: &'static str, row: &str, missing: &str) -> Result<PgRow, Stop> {
    let found = sqlx::query(sql).bind(row).bind(ctx.project()?).fetch_optional(change.db()).await?;
    match found {
        Some(found) => Ok(found),
        None => refuse(ctx, StatusCode::NOT_FOUND, missing),
    }
}

/// One row of the history with these details.
pub(crate) fn logged(
    entity_type: &'static str,
    row: &str,
    action: &'static str,
    metadata: Map<String, Value>,
) -> History {
    History::Rows(vec![Activity {
        entity_type,
        entity_id: row.to_owned(),
        action,
        module: Some("stakeholders"),
        metadata,
    }])
}

fn history(entity_type: &'static str, row: &str, action: &'static str, named: Option<(&str, String)>) -> History {
    let mut metadata = Map::new();
    if let Some((name, value)) = named {
        metadata.insert(name.to_owned(), Value::from(value));
    }
    logged(entity_type, row, action, metadata)
}

pub(crate) fn done(change: Change, reply: Reply, history: History) -> Written {
    change.done(reply, history, Events::Silent("stakeholders publishes nothing for these changes"))
}

async fn delete_plan_item(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("item_id")?;
    let found = locked(
        &ctx,
        &mut change,
        "SELECT title FROM oe_stakeholders_plan_item WHERE id = $1 AND project_id = $2 FOR UPDATE",
        row,
        "plan_item_not_found",
    )
    .await?;
    let title: String = found.try_get("title").map_err(failed)?;
    sqlx::query("DELETE FROM oe_stakeholders_plan_item WHERE id = $1").bind(row).execute(change.db()).await?;
    let history = history("stakeholder_plan_item", row, "deleted", Some(("title", title)));
    Ok(done(change, Reply::empty(), history))
}

#[derive(Serialize)]
struct Archived {
    id: Id,
    status: &'static str,
}

async fn archive_stakeholder(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("stakeholder_id")?;
    let found = locked(
        &ctx,
        &mut change,
        "SELECT id, status FROM oe_stakeholders_stakeholder WHERE id = $1 AND project_id = $2 FOR UPDATE",
        row,
        "stakeholder_not_found",
    )
    .await?;
    let reply = Reply::json(&Archived { id: found.try_get("id").map_err(failed)?, status: "archived" })?;
    let status: String = found.try_get("status").map_err(failed)?;
    if status == "archived" {
        return Ok(done(change, reply, History::Silent("the party was archived before")));
    }
    sqlx::query(
        "UPDATE oe_stakeholders_stakeholder SET status = 'archived', updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(row)
    .execute(change.db())
    .await?;
    let history = history("stakeholder", row, "archived", None);
    Ok(done(change, reply, history))
}

async fn delete_body(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("body_id")?;
    let found = locked(
        &ctx,
        &mut change,
        "SELECT code FROM oe_stakeholders_body WHERE id = $1 AND project_id = $2 FOR UPDATE",
        row,
        "body_not_found",
    )
    .await?;
    let code: String = found.try_get("code").map_err(failed)?;
    let in_use: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_stakeholders_mandate \
          WHERE project_id = $1 AND holder_kind = 'body' AND holder_code = $2)",
    )
    .bind(ctx.project()?)
    .bind(&code)
    .fetch_one(change.db())
    .await?;
    if in_use {
        return refuse(&ctx, StatusCode::CONFLICT, "body_in_use");
    }
    sqlx::query("DELETE FROM oe_stakeholders_body WHERE id = $1").bind(row).execute(change.db()).await?;
    let history = history("stakeholder_body", row, "deleted", Some(("code", code)));
    Ok(done(change, Reply::empty(), history))
}

async fn delete_event(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("event_id")?;
    let found = locked(
        &ctx,
        &mut change,
        "SELECT title, plan_item_id, deleted_at IS NOT NULL AS gone FROM oe_stakeholders_event \
          WHERE id = $1 AND project_id = $2 FOR UPDATE",
        row,
        "event_not_found",
    )
    .await?;
    if found.try_get::<bool, _>("gone").map_err(failed)? {
        return refuse(&ctx, StatusCode::NOT_FOUND, "event_not_found");
    }
    if found.try_get::<Option<String>, _>("plan_item_id").map_err(failed)?.is_some() {
        return Err(Stop::Forward("the next date of a plan item is worked out anew"));
    }
    let title: String = found.try_get("title").map_err(failed)?;
    sqlx::query(
        "UPDATE oe_stakeholders_event SET deleted_at = t, updated_at = t FROM clock_timestamp() t WHERE id = $1",
    )
    .bind(row)
    .execute(change.db())
    .await?;
    let history = history("stakeholder_event", row, "deleted", Some(("title", title)));
    Ok(done(change, Reply::empty(), history))
}

pub fn declare(module: Module) -> Module {
    let edit = Access::Project { permission: Some("stakeholders.edit"), rule: Rule::Shared };
    let organise = Access::Project { permission: Some("organisation.manage"), rule: Rule::Shared };
    let (body, event) = (at!("organisation/bodies/{body_id}"), at!("events/{event_id}"));
    module
        .write("delete_plan_item", Method::DELETE, at!("plan-items/{item_id}"), edit, State::On, delete_plan_item)
        .write(
            "archive_stakeholder",
            Method::DELETE,
            at!("stakeholders/{stakeholder_id}"),
            edit,
            State::On,
            archive_stakeholder,
        )
        .write("delete_body", Method::DELETE, body, organise, State::On, delete_body)
        .write("delete_event", Method::DELETE, event, edit, State::On, delete_event)
}
