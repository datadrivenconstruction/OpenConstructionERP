//! The result of an item, and a new issue.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{one_of, record, stripped},
    json, new_id,
    stored::failed,
};
use serde_json::{Map, Value};

use crate::{
    CRITICAL, FUNCTIONAL, Issue, Item,
    readiness::Readiness,
    rules::{self, RULES, Subject},
    write::{ISSUE, ISSUE_STATUSES, ITEM, SEVERITIES, clock, done, judge_result, let_in, one, open_item},
};

pub fn declare(module: Module) -> Module {
    let by_id = Access::NoProject { permission: Some("commissioning.write"), reason: super::OWNER };
    module
        .write_body(
            "set_item_result",
            Method::POST,
            "/api/v1/commissioning/items/{item_id}/result/",
            by_id,
            State::On,
            set_item_result,
        )
        .write_body(
            "create_issue",
            Method::POST,
            "/api/v1/commissioning/systems/{system_id}/issues/",
            by_id,
            State::On,
            create_issue,
        )
}

struct NewResult {
    status: String,
    note: Option<String>,
}

impl Input for NewResult {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            status: fields.get("status", one_of(&["pass", "fail", "na"]))?.required()?,
            note: fields.get("result_note", stripped(0, 2000))?.optional(),
        })
    }
}

async fn set_item_result(ctx: Ctx, user: Principal, new: NewResult, mut change: Change) -> Result<Written, Stop> {
    let (row, parent) = open_item(&ctx, &user, &mut change).await?;
    let note = new.note.as_ref().or(row.result_note.as_ref()).cloned();
    judge_result(&ctx, &mut change, &row.id.0, &parent, &new.status, note).await?;
    let mut update = Update::new("oe_commissioning_checklist_item");
    update.put("status", new.status, "");
    update.put("verified_by", user.id.clone(), "");
    update.put("verified_at", clock(&mut change).await?, "");
    if let Some(note) = new.note {
        update.put("result_note", note, "");
    }
    update.run(&row.id.0, change.db()).await?;
    if parent.functional {
        advance(&mut change, &parent.system).await?;
    }
    let row: Item = one(&mut change, ITEM, &row.id.0, "Checklist item not found").await?;
    let reply = Reply::json(&row)?;
    done(change, reply)
}

/// The label of the system follows its functional results, forward only.
async fn advance(change: &mut Change, system: &str) -> Result<(), Stop> {
    let status: String = sqlx::query_scalar("SELECT status FROM oe_commissioning_system WHERE id = $1")
        .bind(system)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    if status == "commissioned" {
        return Ok(());
    }
    let ids = [system.to_owned()];
    let counted: Vec<(String, String, i64)> =
        sqlx::query_as(FUNCTIONAL).bind(&ids[..]).fetch_all(change.db()).await.map_err(failed)?;
    let critical: Option<(String, i64)> =
        sqlx::query_as(CRITICAL).bind(&ids[..]).fetch_optional(change.db()).await.map_err(failed)?;
    let counted: Vec<(String, i64)> = counted.into_iter().map(|(_, status, count)| (status, count)).collect();
    let label = if Readiness::of(&counted, critical.map_or(0, |(_, count)| count)).can_commission() {
        "tests_complete"
    } else if status == "not_started" {
        "in_progress"
    } else {
        return Ok(());
    };
    if label != status {
        let mut update = Update::new("oe_commissioning_system");
        update.put("status", label.to_owned(), "");
        update.run(system, change.db()).await?;
    }
    Ok(())
}

struct NewIssue {
    description: String,
    severity: String,
    status: String,
    resolution: Option<String>,
    metadata: Map<String, Value>,
}

impl Input for NewIssue {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            description: fields.get("description", stripped(1, usize::MAX))?.required()?,
            severity: fields.get("severity", one_of(&SEVERITIES))?.or("medium".to_owned())?,
            status: fields.get("status", one_of(&ISSUE_STATUSES))?.or("open".to_owned())?,
            resolution: fields.get("resolution", stripped(0, usize::MAX))?.optional(),
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_issue(ctx: Ctx, user: Principal, new: NewIssue, mut change: Change) -> Result<Written, Stop> {
    let system = ctx.id("system_id")?;
    let_in(&ctx, &user, &mut change, system).await?;
    let closed = new.status == "closed";
    let seen =
        rules::Issue { id: String::new(), severity: new.severity.clone(), closed, resolution: new.resolution.clone() };
    RULES.gate(&ctx, &Subject::Issue(seen), None)?;
    let closed_at = if closed { Some(clock(&mut change).await?) } else { None };
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_commissioning_issue (id, created_at, updated_at, system_id, description, severity, status, \
         resolution, raised_by, closed_by, closed_at, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(system)
    .bind(&new.description)
    .bind(&new.severity)
    .bind(&new.status)
    .bind(&new.resolution)
    .bind(&user.id)
    .bind(closed.then_some(&user.id))
    .bind(&closed_at)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await
    .map_err(failed)?;
    let row: Issue = one(&mut change, ISSUE, &id, "Issue not found").await?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    done(change, reply)
}
