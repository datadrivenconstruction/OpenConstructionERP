//! What changes the work breakdown and the milestones of a project. Python keeps no history of
//! these changes and publishes no event.
//!
//! A project with a design setup checks its breakdown against that module's rules, so a node of such
//! a project is left to Python.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written,
    body::{amount, id, record, stripped, whole},
    json::dumps,
    new_id,
};
use serde_json::{Map, Value};

use crate::parts;

const STATUSES: [&str; 4] = ["pending", "in_progress", "completed", "cancelled"];

pub fn routes(module: Module) -> Module {
    // The owner of the project or an administrator, as `_verify_project_owner`.
    let owner = Access::Project { permission: None, rule: Rule::Owner };
    let nodes = "/api/v1/projects/{project_id}/wbs/";
    let node = "/api/v1/projects/{project_id}/wbs/{wbs_id}";
    let milestones = "/api/v1/projects/{project_id}/milestones/";
    let milestone = "/api/v1/projects/{project_id}/milestones/{milestone_id}";
    module
        .write_body("create_wbs_node", Method::POST, nodes, owner, State::On, create_node)
        .write_body("update_wbs_node", Method::PATCH, node, owner, State::On, update_node)
        .write("delete_wbs_node", Method::DELETE, node, owner, State::On, delete_node)
        .write_body("create_milestone", Method::POST, milestones, owner, State::On, create_milestone)
        .write_body("update_milestone", Method::PATCH, milestone, owner, State::On, update_milestone)
        .write("delete_milestone", Method::DELETE, milestone, owner, State::On, delete_milestone)
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python keeps no history of this change");
    change.done(reply, history, Events::Silent("nor does it publish an event"))
}

fn bad(detail: impl Into<Value>) -> Stop {
    Refusal::new(StatusCode::BAD_REQUEST, detail).into()
}

fn missing(what: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, what).into()
}

/// A field of a column that takes no null, which Python would fail on in its own way.
fn filled<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(Stop::Forward("a null for a column that takes none")),
        sent => Ok(sent.flatten()),
    }
}

fn put<'t, T>(update: &mut Update, column: &'static str, value: Option<T>)
where
    T: sqlx::Encode<'t, sqlx::Postgres> + sqlx::Type<sqlx::Postgres>,
{
    if let Some(value) = value {
        update.put(column, value, "");
    }
}

fn json_text(value: Map<String, Value>) -> String {
    dumps(&Value::Object(value))
}

/// `dict[str, str]` in a schema that strips: a text that needs it is left to Python.
fn names(value: &Value) -> Option<Map<String, Value>> {
    let plain = |text: &str| stripped(0, usize::MAX)(&Value::String(text.to_owned())).is_some_and(|kept| kept == text);
    record(value).filter(|names| names.iter().all(|(key, name)| plain(key) && name.as_str().is_some_and(plain)))
}

fn count(value: &Value) -> Option<i64> {
    whole(0, i64::from(i32::MAX))(value)
}

// Work breakdown.

pub struct NewNode {
    parent: Option<String>,
    code: String,
    name: String,
    translations: Option<Map<String, Value>>,
    level: i64,
    order: i64,
    kind: String,
    cost: Option<String>,
    hours: Option<String>,
    metadata: Map<String, Value>,
}

impl Input for NewNode {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            parent: fields.get("parent_id", id)?.optional(),
            code: fields.get("code", stripped(1, 50))?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            translations: fields.get("name_translations", names)?.optional(),
            level: fields.get("level", count)?.or(0)?,
            order: fields.get("sort_order", count)?.or(0)?,
            kind: fields.get("wbs_type", stripped(0, 50))?.or("cost".to_owned())?,
            cost: fields.get("planned_cost", stripped(0, 50))?.optional(),
            hours: fields.get("planned_hours", stripped(0, 50))?.optional(),
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn unchecked(change: &mut Change, project: &str) -> Result<(), Stop> {
    let checked: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_design_setup WHERE project_id = $1)")
        .bind(project)
        .fetch_one(change.db())
        .await?;
    if checked {
        return Err(Stop::Forward("the breakdown is checked by the rules of design management"));
    }
    Ok(())
}

async fn check_parent(change: &mut Change, project: &str, parent: &str) -> Result<(), Stop> {
    let of: Option<String> =
        sqlx::query_scalar("SELECT project_id::text FROM oe_projects_wbs WHERE id = $1 FOR KEY SHARE")
            .bind(parent)
            .fetch_optional(change.db())
            .await?;
    match of {
        None => Err(bad("Parent WBS node not found")),
        Some(of) if of != project => Err(bad("Parent WBS node belongs to a different project")),
        Some(_) => Ok(()),
    }
}

async fn create_node(ctx: Ctx, _: Principal, new: NewNode, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    if let Some(parent) = &new.parent {
        check_parent(&mut change, project, parent).await?;
    }
    unchecked(&mut change, project).await?;
    let id = new_id();
    // Python stores a missing translation as the JSON value null.
    let translations = new.translations.map_or_else(|| "null".to_owned(), json_text);
    sqlx::query(
        "INSERT INTO oe_projects_wbs (id, created_at, updated_at, project_id, parent_id, code, name, \
         name_translations, level, sort_order, wbs_type, planned_cost, planned_hours, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::json, $7, $8, $9, $10, $11, $12::text::json \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(new.parent)
    .bind(new.code)
    .bind(new.name)
    .bind(translations)
    .bind(new.level)
    .bind(new.order)
    .bind(new.kind)
    .bind(new.cost)
    .bind(new.hours)
    .bind(json_text(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let reply = parts::node(change.db(), &id).await?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

pub struct NodeSets {
    parent: Option<Option<String>>,
    code: Option<String>,
    name: Option<String>,
    translations: Option<Option<Map<String, Value>>>,
    level: Option<i64>,
    order: Option<i64>,
    kind: Option<String>,
    cost: Option<Option<String>>,
    hours: Option<Option<String>>,
    metadata: Option<Map<String, Value>>,
}

impl NodeSets {
    const fn changes(&self) -> bool {
        self.parent.is_some()
            || self.code.is_some()
            || self.name.is_some()
            || self.translations.is_some()
            || self.level.is_some()
            || self.order.is_some()
            || self.kind.is_some()
            || self.cost.is_some()
            || self.hours.is_some()
            || self.metadata.is_some()
    }
}

impl Input for NodeSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            parent: fields.get("parent_id", id)?.sent(),
            code: filled(fields.get("code", stripped(1, 50))?.sent())?,
            name: filled(fields.get("name", stripped(1, 255))?.sent())?,
            translations: fields.get("name_translations", names)?.sent(),
            level: filled(fields.get("level", count)?.sent())?,
            order: filled(fields.get("sort_order", count)?.sent())?,
            kind: filled(fields.get("wbs_type", stripped(0, 50))?.sent())?,
            cost: fields.get("planned_cost", stripped(0, 50))?.sent(),
            hours: fields.get("planned_hours", stripped(0, 50))?.sent(),
            metadata: filled(fields.get("metadata", record)?.sent())?,
        })
    }
}

async fn update_node(ctx: Ctx, _: Principal, new: NodeSets, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("wbs_id")?;
    if let Some(Some(parent)) = &new.parent {
        if parent == id {
            return Err(bad("A WBS node cannot be its own parent"));
        }
        check_parent(&mut change, project, parent).await?;
    }
    if new.changes() {
        unchecked(&mut change, project).await?;
    }
    let found: Option<String> =
        sqlx::query_scalar("SELECT id::text FROM oe_projects_wbs WHERE id = $1 AND project_id = $2 FOR UPDATE")
            .bind(id)
            .bind(project)
            .fetch_optional(change.db())
            .await?;
    if found.is_none() {
        return Err(missing("WBS node not found"));
    }
    let mut update = Update::new("oe_projects_wbs");
    put(&mut update, "parent_id", new.parent);
    put(&mut update, "code", new.code);
    put(&mut update, "name", new.name);
    if let Some(translations) = new.translations {
        update.put("name_translations", translations.map_or_else(|| "null".to_owned(), json_text), "::text::json");
    }
    put(&mut update, "level", new.level);
    put(&mut update, "sort_order", new.order);
    put(&mut update, "wbs_type", new.kind);
    put(&mut update, "planned_cost", new.cost);
    put(&mut update, "planned_hours", new.hours);
    if let Some(metadata) = new.metadata {
        update.put("metadata", json_text(metadata), "::text::json");
    }
    update.run(id, change.db()).await?;
    let reply = parts::node(change.db(), id).await?;
    Ok(done(change, reply))
}

/// Python answers 204 whether there was such a node or not.
async fn delete_node(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    sqlx::query("DELETE FROM oe_projects_wbs WHERE id = $1 AND project_id = $2")
        .bind(ctx.id("wbs_id")?)
        .bind(ctx.project()?)
        .execute(change.db())
        .await?;
    Ok(done(change, Reply::nothing()))
}

// Milestones.

/// A date written with all its digits. Python takes or refuses every other form itself.
fn date(value: &Value) -> Option<String> {
    stripped(10, 10)(value).filter(|text| parts::day(Some(text)).is_ok_and(|day| day.is_some()))
}

fn status(value: &Value) -> Option<String> {
    stripped(0, 50)(value).filter(|text| STATUSES.contains(&text.as_str()))
}

/// A percentage from 0 to 100, or blank, which Python stores as nothing.
fn percentage(value: &Value) -> Option<String> {
    let text = stripped(0, 10)(value)?;
    let plain = text.is_empty()
        || (!text.starts_with('-')
            && amount(&Value::String(text.clone()))
                .is_some_and(|share| share.compare(oe_core::num::Num::HUNDRED).is_ok_and(std::cmp::Ordering::is_le)));
    plain.then_some(text)
}

pub struct NewMilestone {
    name: String,
    kind: String,
    planned: Option<String>,
    actual: Option<String>,
    status: String,
    share: Option<String>,
    metadata: Map<String, Value>,
}

impl Input for NewMilestone {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            kind: fields.get("milestone_type", stripped(0, 50))?.or("general".to_owned())?,
            planned: fields.get("planned_date", date)?.optional(),
            actual: fields.get("actual_date", date)?.optional(),
            status: fields.get("status", status)?.or("pending".to_owned())?,
            share: fields.get("linked_payment_pct", percentage)?.optional().filter(|share| !share.is_empty()),
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_milestone(ctx: Ctx, _: Principal, new: NewMilestone, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_projects_milestone (id, created_at, updated_at, project_id, name, milestone_type, \
         planned_date, actual_date, status, linked_payment_pct, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(ctx.project()?)
    .bind(new.name)
    .bind(new.kind)
    .bind(new.planned)
    .bind(new.actual)
    .bind(new.status)
    .bind(new.share)
    .bind(json_text(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let reply = parts::milestone(change.db(), &id).await?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

pub struct MilestoneSets {
    name: Option<String>,
    kind: Option<String>,
    planned: Option<Option<String>>,
    actual: Option<Option<String>>,
    status: Option<String>,
    share: Option<Option<String>>,
    metadata: Option<Map<String, Value>>,
}

impl Input for MilestoneSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", stripped(1, 255))?.sent())?,
            kind: filled(fields.get("milestone_type", stripped(0, 50))?.sent())?,
            planned: fields.get("planned_date", date)?.sent(),
            actual: fields.get("actual_date", date)?.sent(),
            status: filled(fields.get("status", status)?.sent())?,
            share: fields
                .get("linked_payment_pct", percentage)?
                .sent()
                .map(|share| share.filter(|share| !share.is_empty())),
            metadata: filled(fields.get("metadata", record)?.sent())?,
        })
    }
}

/// `_MILESTONE_TRANSITIONS`, each list sorted as Python writes it.
fn allowed(status: &str) -> &'static [&'static str] {
    match status {
        "pending" => &["cancelled", "in_progress"],
        "in_progress" => &["cancelled", "completed", "pending"],
        "completed" => &["in_progress"],
        "cancelled" => &["pending"],
        _ => &[],
    }
}

async fn update_milestone(ctx: Ctx, _: Principal, new: MilestoneSets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("milestone_id")?;
    let current: Option<String> = sqlx::query_scalar(
        "SELECT status::text FROM oe_projects_milestone WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(id)
    .bind(ctx.project()?)
    .fetch_optional(change.db())
    .await?;
    let current = current.ok_or_else(|| missing("Milestone not found"))?;
    if let Some(target) = new.status.as_deref().filter(|target| *target != current) {
        let allowed = allowed(&current);
        if !allowed.contains(&target) {
            if !STATUSES.contains(&current.as_str()) {
                return Err(Stop::Forward("a status no rule knows, which Python writes its own way"));
            }
            let listed: Vec<String> = allowed.iter().map(|status| format!("'{status}'")).collect();
            return Err(bad(format!(
                "Invalid status transition: '{current}' -> '{target}'. Allowed transitions from '{current}': [{}]",
                listed.join(", ")
            )));
        }
    }
    let mut update = Update::new("oe_projects_milestone");
    put(&mut update, "name", new.name);
    put(&mut update, "milestone_type", new.kind);
    put(&mut update, "planned_date", new.planned);
    put(&mut update, "actual_date", new.actual);
    put(&mut update, "status", new.status);
    put(&mut update, "linked_payment_pct", new.share);
    let written = new.metadata.clone();
    if let Some(metadata) = new.metadata {
        update.put("metadata", json_text(metadata), "::text::json");
    }
    update.run(id, change.db()).await?;
    let reply = parts::milestone(change.db(), id).await?.ordered_as(&written)?;
    Ok(done(change, reply))
}

/// Python answers 204 whether there was such a milestone or not.
async fn delete_milestone(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    sqlx::query("DELETE FROM oe_projects_milestone WHERE id = $1 AND project_id = $2")
        .bind(ctx.id("milestone_id")?)
        .bind(ctx.project()?)
        .execute(change.db())
        .await?;
    Ok(done(change, Reply::nothing()))
}
