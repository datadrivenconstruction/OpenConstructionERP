//! Changes of checklists, items and issues. The result of an item and the state of an issue go through
//! the rules of the module.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written,
    body::{one_of, record, stripped, whole},
    json, moment, new_id, projects,
    stored::{self, failed},
};
use serde_json::{Map, Value};
use sqlx::{FromRow, postgres::PgRow};

use super::{
    Checklist, Issue, Item,
    rules::{self, Outcome, RULES, Subject},
};

const KINDS: [&str; 2] = ["prefunctional", "functional"];
const ITEM_STATUSES: [&str; 4] = ["pending", "pass", "fail", "na"];
pub const ISSUE_STATUSES: [&str; 2] = ["open", "closed"];
pub const SEVERITIES: [&str; 4] = ["low", "medium", "high", "critical"];

pub fn declare(module: Module) -> Module {
    let by_id = Access::NoProject { permission: Some("commissioning.write"), reason: super::OWNER };
    module
        .write_body(
            "update_checklist",
            Method::PATCH,
            "/api/v1/commissioning/checklists/{checklist_id}",
            by_id,
            State::On,
            update_checklist,
        )
        .write(
            "delete_checklist",
            Method::DELETE,
            "/api/v1/commissioning/checklists/{checklist_id}",
            by_id,
            State::On,
            delete_checklist,
        )
        .write_body(
            "create_item",
            Method::POST,
            "/api/v1/commissioning/checklists/{checklist_id}/items/",
            by_id,
            State::On,
            create_item,
        )
        .write_body(
            "update_item",
            Method::PATCH,
            "/api/v1/commissioning/items/{item_id}",
            by_id,
            State::On,
            update_item,
        )
        .write("delete_item", Method::DELETE, "/api/v1/commissioning/items/{item_id}", by_id, State::On, delete_item)
        .write_body(
            "update_issue",
            Method::PATCH,
            "/api/v1/commissioning/issues/{issue_id}",
            by_id,
            State::On,
            update_issue,
        )
        .write(
            "delete_issue",
            Method::DELETE,
            "/api/v1/commissioning/issues/{issue_id}",
            by_id,
            State::On,
            delete_issue,
        )
}

pub fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("Python writes no history for commissioning");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

fn missing(detail: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, detail).into()
}

/// `datetime.now(UTC).isoformat()`
pub async fn clock(change: &mut Change) -> Result<String, Stop> {
    Ok(change.now().await?.replace('Z', "+00:00"))
}

/// A row by its id, or the refusal Python makes of its absence.
pub async fn one<T>(change: &mut Change, query: &'static str, id: &str, absent: &str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    let row: Option<T> = sqlx::query_as(query).bind(id).fetch_optional(change.db()).await.map_err(failed)?;
    row.ok_or_else(|| missing(absent))
}

/// The caller is let into the project of the system.
pub async fn let_in(ctx: &Ctx, user: &Principal, change: &mut Change, system: &str) -> Result<(), Stop> {
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_commissioning_system WHERE id = $1")
        .bind(system)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let project = project.ok_or_else(|| missing("System not found"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(())
}

const CHECKLIST: &str = checklist_rows!("c.id = $1");
const CHECKLIST_LOCKED: &str = checklist_rows!("c.id = $1 FOR UPDATE");
pub const ITEM: &str = item_rows!("i.id = $1");
const ITEM_LOCKED: &str = item_rows!("i.id = $1 FOR UPDATE");
pub const ISSUE: &str = issue_rows!("i.id = $1");
const ISSUE_LOCKED: &str = issue_rows!("i.id = $1 FOR UPDATE");

async fn open_checklist(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Checklist, Stop> {
    let row: Checklist = one(change, CHECKLIST_LOCKED, ctx.id("checklist_id")?, "Checklist not found").await?;
    let_in(ctx, user, change, &row.system_id.0).await?;
    Ok(row)
}

/// The checklist of an item, as far as its result asks for it.
pub struct Parent {
    pub system: String,
    pub functional: bool,
}

pub async fn open_item(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(Item, Parent), Stop> {
    let row: Item = one(change, ITEM_LOCKED, ctx.id("item_id")?, "Checklist item not found").await?;
    let checklist: Option<(String, String)> =
        sqlx::query_as("SELECT system_id, kind FROM oe_commissioning_checklist WHERE id = $1")
            .bind(&row.checklist_id.0)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let (system, kind) = checklist.ok_or_else(|| missing("Checklist not found"))?;
    let_in(ctx, user, change, &system).await?;
    Ok((row, Parent { system, functional: kind == "functional" }))
}

/// How many pre-functional items of a system failed, and how many are open.
const PREFUNCTIONAL: &str = "SELECT count(*) FILTER (WHERE i.status = 'fail'), \
    count(*) FILTER (WHERE i.status = 'pending') FROM oe_commissioning_checklist_item i \
    JOIN oe_commissioning_checklist c ON c.id = i.checklist_id WHERE c.system_id = $1 AND c.kind = 'prefunctional'";

/// The rules over the result an item is given, `_gate_result` in Python.
pub async fn judge_result(
    ctx: &Ctx,
    change: &mut Change,
    item: &str,
    parent: &Parent,
    status: &str,
    note: Option<String>,
) -> Result<(), Stop> {
    let (failed_checks, pending): (i64, i64) = if parent.functional && status == "pass" {
        sqlx::query_as(PREFUNCTIONAL).bind(&parent.system).fetch_one(change.db()).await.map_err(failed)?
    } else {
        (0, 0)
    };
    let outcome = Outcome {
        item: item.to_owned(),
        functional: parent.functional,
        status: status.to_owned(),
        note,
        failed: failed_checks,
        pending,
    };
    RULES.gate(ctx, &Subject::Outcome(outcome), None)?;
    Ok(())
}

async fn open_issue(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Issue, Stop> {
    let row: Issue = one(change, ISSUE_LOCKED, ctx.id("issue_id")?, "Issue not found").await?;
    let_in(ctx, user, change, &row.system_id.0).await?;
    Ok(row)
}

/// `merge_metadata` of the stored record and the sent one, as the text of the column.
async fn merged(change: &mut Change, query: &'static str, id: &str, sent: Map<String, Value>) -> Result<String, Stop> {
    let text: Option<String> = sqlx::query_scalar(query).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let kept = match text.as_deref().map(serde_json::from_str::<Value>) {
        None | Some(Ok(Value::Null)) => Value::Object(Map::new()),
        Some(Ok(value @ Value::Object(_))) if stored::alike(&value) => value,
        _ => return Err(Stop::Forward("a stored record of another shape")),
    };
    let mut record = match kept {
        Value::Object(map) => map,
        _ => Map::new(),
    };
    record.extend(sent);
    Ok(json::dumps(&Value::Object(record)))
}

/// A field whose column takes no `null`: Python fails on one, so the request is left to it.
fn kept<T>(field: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match field {
        Some(None) => Err(Stop::Forward("a null for a column that takes none")),
        other => Ok(other.flatten()),
    }
}

// ── Checklists ──

struct ChecklistPatch {
    kind: Option<String>,
    title: Option<String>,
    description: Option<Option<String>>,
    metadata: Option<Map<String, Value>>,
}

impl Input for ChecklistPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let kind = |value: &Value| stripped(0, 100)(value).filter(|text| KINDS.contains(&text.as_str()));
        Ok(Self {
            kind: kept(fields.get("kind", kind)?.sent())?,
            title: kept(fields.get("title", stripped(1, 255))?.sent())?,
            description: fields.get("description", stripped(0, usize::MAX))?.sent(),
            metadata: kept(fields.get("metadata", record)?.sent())?,
        })
    }
}

async fn update_checklist(ctx: Ctx, user: Principal, new: ChecklistPatch, mut change: Change) -> Result<Written, Stop> {
    let row = open_checklist(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_commissioning_checklist");
    if let Some(kind) = new.kind {
        update.put("kind", kind, "");
    }
    if let Some(title) = new.title {
        update.put("title", title, "");
    }
    if let Some(description) = new.description {
        update.put("description", description, "");
    }
    if let Some(sent) = new.metadata {
        let query = "SELECT metadata::text FROM oe_commissioning_checklist WHERE id = $1";
        let record = merged(&mut change, query, &row.id.0, sent).await?;
        update.put("metadata", record, "::text::json");
    }
    update.run(&row.id.0, change.db()).await?;
    let row: Checklist = one(&mut change, CHECKLIST, &row.id.0, "Checklist not found").await?;
    let reply = Reply::json(&row)?;
    done(change, reply)
}

async fn delete_checklist(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = open_checklist(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_commissioning_checklist WHERE id = $1")
        .bind(&row.id.0)
        .execute(change.db())
        .await
        .map_err(failed)?;
    done(change, Reply::nothing())
}

// ── Items ──

struct NewItem {
    description: String,
    sequence: i32,
    status: String,
    result_note: Option<String>,
    metadata: Map<String, Value>,
}

fn item_status(value: &Value) -> Option<String> {
    stripped(0, 100)(value).filter(|text| ITEM_STATUSES.contains(&text.as_str()))
}

fn sequence(value: &Value) -> Option<i32> {
    whole(0, i64::from(i32::MAX))(value).and_then(|number| i32::try_from(number).ok())
}

impl Input for NewItem {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            description: fields.get("description", stripped(1, usize::MAX))?.required()?,
            sequence: fields.get("sequence", sequence)?.or(0)?,
            status: fields.get("status", item_status)?.or("pending".to_owned())?,
            result_note: fields.get("result_note", stripped(0, usize::MAX))?.optional(),
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_item(ctx: Ctx, user: Principal, new: NewItem, mut change: Change) -> Result<Written, Stop> {
    let parent = open_checklist(&ctx, &user, &mut change).await?;
    let id = new_id();
    if new.status == "pass" || new.status == "fail" {
        let list = Parent { system: parent.system_id.0.clone(), functional: parent.kind == "functional" };
        judge_result(&ctx, &mut change, &id, &list, &new.status, new.result_note.clone()).await?;
    }
    let verified_at = if new.status == "pending" { None } else { Some(clock(&mut change).await?) };
    let verified_by = verified_at.as_ref().map(|_| user.id.clone());
    sqlx::query(
        "INSERT INTO oe_commissioning_checklist_item (id, created_at, updated_at, checklist_id, sequence, \
         description, status, result_note, verified_by, verified_at, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&parent.id.0)
    .bind(new.sequence)
    .bind(&new.description)
    .bind(&new.status)
    .bind(&new.result_note)
    .bind(&verified_by)
    .bind(&verified_at)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await
    .map_err(failed)?;
    let row: Item = one(&mut change, ITEM, &id, "Checklist item not found").await?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    done(change, reply)
}

struct ItemPatch {
    status: Option<String>,
    description: Option<String>,
    sequence: Option<i32>,
    result_note: Option<Option<String>>,
    metadata: Option<Map<String, Value>>,
}

impl Input for ItemPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            status: kept(fields.get("status", item_status)?.sent())?,
            description: kept(fields.get("description", stripped(1, usize::MAX))?.sent())?,
            sequence: kept(fields.get("sequence", sequence)?.sent())?,
            result_note: fields.get("result_note", stripped(0, usize::MAX))?.sent(),
            metadata: kept(fields.get("metadata", record)?.sent())?,
        })
    }
}

async fn update_item(ctx: Ctx, user: Principal, new: ItemPatch, mut change: Change) -> Result<Written, Stop> {
    let (row, parent) = open_item(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_commissioning_checklist_item");
    if let Some(status) = new.status {
        let note = new.result_note.clone().unwrap_or_else(|| row.result_note.clone());
        judge_result(&ctx, &mut change, &row.id.0, &parent, &status, note).await?;
        if status == "pending" {
            update.put("verified_at", None::<String>, "");
            update.put("verified_by", None::<String>, "");
        } else {
            update.put("verified_at", clock(&mut change).await?, "");
        }
        update.put("status", status, "");
    }
    if let Some(description) = new.description {
        update.put("description", description, "");
    }
    if let Some(sequence) = new.sequence {
        update.put("sequence", sequence, "");
    }
    if let Some(note) = new.result_note {
        update.put("result_note", note, "");
    }
    if let Some(sent) = new.metadata {
        let query = "SELECT metadata::text FROM oe_commissioning_checklist_item WHERE id = $1";
        let record = merged(&mut change, query, &row.id.0, sent).await?;
        update.put("metadata", record, "::text::json");
    }
    update.run(&row.id.0, change.db()).await?;
    let row: Item = one(&mut change, ITEM, &row.id.0, "Checklist item not found").await?;
    let reply = Reply::json(&row)?;
    done(change, reply)
}

async fn delete_item(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (row, _) = open_item(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_commissioning_checklist_item WHERE id = $1")
        .bind(&row.id.0)
        .execute(change.db())
        .await
        .map_err(failed)?;
    done(change, Reply::nothing())
}

// ── Issues ──

struct IssuePatch {
    description: Option<String>,
    severity: Option<String>,
    status: Option<String>,
    resolution: Option<Option<String>>,
    metadata: Option<Map<String, Value>>,
}

impl Input for IssuePatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            description: kept(fields.get("description", stripped(1, usize::MAX))?.sent())?,
            severity: kept(fields.get("severity", one_of(&SEVERITIES))?.sent())?,
            status: kept(fields.get("status", one_of(&ISSUE_STATUSES))?.sent())?,
            resolution: fields.get("resolution", stripped(0, usize::MAX))?.sent(),
            metadata: kept(fields.get("metadata", record)?.sent())?,
        })
    }
}

async fn update_issue(ctx: Ctx, user: Principal, new: IssuePatch, mut change: Change) -> Result<Written, Stop> {
    let row = open_issue(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_commissioning_issue");
    if new.severity.is_some() || new.status.is_some() || new.resolution.is_some() {
        let after = rules::Issue {
            id: row.id.0.clone(),
            severity: new.severity.clone().unwrap_or_else(|| row.severity.clone()),
            closed: new.status.as_ref().unwrap_or(&row.status) == "closed",
            resolution: new.resolution.clone().unwrap_or_else(|| row.resolution.clone()),
        };
        RULES.gate(&ctx, &Subject::Issue(after), None)?;
    }
    if let Some(severity) = new.severity {
        update.put("severity", severity, "");
    }
    if let Some(status) = new.status {
        if status == "closed" && row.status != "closed" {
            update.put("closed_at", clock(&mut change).await?, "");
            update.put("closed_by", user.id.clone(), "");
        } else if status == "open" && row.status == "closed" {
            update.put("closed_at", None::<String>, "");
            update.put("closed_by", None::<String>, "");
        }
        update.put("status", status, "");
    }
    if let Some(resolution) = new.resolution {
        update.put("resolution", resolution, "");
    }
    if let Some(description) = new.description {
        update.put("description", description, "");
    }
    if let Some(sent) = new.metadata {
        let query = "SELECT metadata::text FROM oe_commissioning_issue WHERE id = $1";
        let record = merged(&mut change, query, &row.id.0, sent).await?;
        update.put("metadata", record, "::text::json");
    }
    update.run(&row.id.0, change.db()).await?;
    let row: Issue = one(&mut change, ISSUE, &row.id.0, "Issue not found").await?;
    let reply = Reply::json(&row)?;
    done(change, reply)
}

async fn delete_issue(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = open_issue(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_commissioning_issue WHERE id = $1")
        .bind(&row.id.0)
        .execute(change.db())
        .await
        .map_err(failed)?;
    done(change, Reply::nothing())
}
