//! Changes of the portfolio tree and of the places projects have in it. Python keeps no history of
//! these and publishes no event.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written,
    body::{id, one_of, record, stripped, whole},
    json, moment, new_id, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value};

const NODE_TYPES: [&str; 3] = ["portfolio", "programme", "subprogramme"];
const NO_NODE: &str = "Portfolio node not found";

pub fn declare(module: Module) -> Module {
    let manage = "portfolio.manage";
    let by_id = Access::NoProject { permission: Some(manage), reason: "the handler checks who owns the record" };
    let attach = Access::NoProject { permission: Some(manage), reason: "the handler checks the project of the body" };
    module
        .write_body(
            "create_node",
            Method::POST,
            "/api/v1/portfolio/nodes/",
            Access::Permission(manage),
            State::On,
            create_node,
        )
        .write_body("patch_node", Method::PATCH, "/api/v1/portfolio/nodes/{node_id}/", by_id, State::On, patch_node)
        .write("delete_node", Method::DELETE, "/api/v1/portfolio/nodes/{node_id}/", by_id, State::On, delete_node)
        .write_body(
            "attach_project",
            Method::POST,
            "/api/v1/portfolio/nodes/{node_id}/projects/",
            attach,
            State::On,
            attach_project,
        )
        .write_body(
            "create_cross_link",
            Method::POST,
            "/api/v1/portfolio/cross-links/",
            Access::NoProject { permission: Some(manage), reason: "the handler checks the projects of both schedules" },
            State::On,
            create_cross_link,
        )
        .write(
            "delete_cross_link",
            Method::DELETE,
            "/api/v1/portfolio/cross-links/{link_id}/",
            by_id,
            State::On,
            delete_cross_link,
        )
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("Python writes no history for the portfolio");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

fn refused(status: StatusCode, detail: &str) -> Stop {
    Refusal::new(status, detail).into()
}

#[derive(sqlx::FromRow, Serialize)]
struct Node {
    id: Id,
    parent_id: Option<Id>,
    node_type: String,
    name: String,
    code: String,
    owner_id: Option<Id>,
    sort_order: i32,
    #[serde(rename = "metadata_")]
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

const NODE: &str = concat!(
    "SELECT t.id, t.parent_id, t.node_type, t.name, t.code, t.owner_id, t.sort_order, t.metadata::text AS metadata, ",
    moment!("t.created_at"),
    " AS created_at, ",
    moment!("t.updated_at"),
    " AS updated_at FROM oe_portfolio_node t WHERE t.id = $1 FOR UPDATE"
);

async fn node(change: &mut Change, id: &str) -> Result<Node, Stop> {
    let row: Option<Node> = sqlx::query_as(NODE).bind(id).fetch_optional(change.db()).await.map_err(failed)?;
    row.ok_or_else(|| refused(StatusCode::NOT_FOUND, NO_NODE))
}

/// `_require_manageable`: the node of another owner is told to be none.
fn manageable(row: &Node, user: &Principal) -> Result<(), Stop> {
    if user.is_admin() || row.owner_id.as_ref().is_some_and(|owner| owner.0 == user.id) {
        return Ok(());
    }
    Err(refused(StatusCode::NOT_FOUND, NO_NODE))
}

fn node_type(value: &Value) -> Option<String> {
    value.as_str().filter(|text| NODE_TYPES.contains(text)).map(str::to_owned)
}

fn order(value: &Value) -> Option<i32> {
    whole(0, i64::from(i32::MAX))(value).and_then(|number| i32::try_from(number).ok())
}

struct NewNode {
    name: String,
    node_type: String,
    code: String,
    parent: Option<String>,
    sort_order: i32,
    metadata: Map<String, Value>,
}

impl Input for NewNode {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["name", "node_type", "code", "parent_id", "sort_order", "metadata"])?;
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            node_type: fields.get("node_type", node_type)?.or("programme".to_owned())?,
            code: fields.get("code", stripped(0, 50))?.or(String::new())?,
            parent: fields.get("parent_id", id)?.optional(),
            sort_order: fields.get("sort_order", order)?.or(0)?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_node(_: Ctx, user: Principal, new: NewNode, mut change: Change) -> Result<Written, Stop> {
    if let Some(parent) = &new.parent {
        node(&mut change, parent).await?;
    }
    let row_id = new_id();
    sqlx::query(
        "INSERT INTO oe_portfolio_node (id, created_at, updated_at, parent_id, node_type, name, code, owner_id, \
         sort_order, metadata) SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8::text::json FROM clock_timestamp() t",
    )
    .bind(&row_id)
    .bind(&new.parent)
    .bind(&new.node_type)
    .bind(&new.name)
    .bind(&new.code)
    .bind(&user.id)
    .bind(new.sort_order)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&node(&mut change, &row_id).await?)?.ordered_as(&new.metadata)?.created();
    done(change, reply)
}

struct NodePatch {
    name: Option<String>,
    node_type: Option<String>,
    code: Option<String>,
    parent: Option<Option<String>>,
    sort_order: Option<i32>,
}

impl Input for NodePatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["name", "node_type", "code", "parent_id", "sort_order"])?;
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.optional(),
            node_type: fields.get("node_type", node_type)?.optional(),
            code: fields.get("code", stripped(0, 50))?.optional(),
            parent: fields.get("parent_id", id)?.sent(),
            sort_order: fields.get("sort_order", order)?.optional(),
        })
    }
}

/// Whether the node is the new parent or stands above it. `UNION` ends a loop that is stored already.
const ABOVE: &str = "WITH RECURSIVE up (id, parent_id) AS ( \
    SELECT id, parent_id FROM oe_portfolio_node WHERE id = $1 \
    UNION SELECT n.id, n.parent_id FROM oe_portfolio_node n JOIN up ON n.id = up.parent_id) \
    SELECT EXISTS (SELECT 1 FROM up WHERE id = $2)";

async fn patch_node(ctx: Ctx, user: Principal, new: NodePatch, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("node_id")?;
    let row = node(&mut change, id).await?;
    manageable(&row, &user)?;
    let mut update = Update::new("oe_portfolio_node");
    if let Some(parent) = new.parent {
        if let Some(parent) = &parent {
            if parent == id {
                return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "A node cannot be its own parent"));
            }
            let cycle: bool =
                sqlx::query_scalar(ABOVE).bind(parent).bind(id).fetch_one(change.db()).await.map_err(failed)?;
            if cycle {
                return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "Reparenting would create a cycle"));
            }
            node(&mut change, parent).await?;
        }
        if row.parent_id.as_ref().map(|id| id.0.as_str()) != parent.as_deref() {
            update.put("parent_id", parent, "");
        }
    }
    if let Some(name) = new.name {
        update.set("name", &row.name, name);
    }
    if let Some(kind) = new.node_type {
        update.set("node_type", &row.node_type, kind);
    }
    if let Some(code) = new.code {
        update.set("code", &row.code, code);
    }
    if let Some(sort_order) = new.sort_order {
        update.set("sort_order", &row.sort_order, sort_order);
    }
    update.run(id, change.db()).await?;
    let reply = Reply::json(&node(&mut change, id).await?)?;
    done(change, reply)
}

/// The memberships go with the node and its children move to the root, by the foreign keys.
async fn delete_node(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("node_id")?;
    manageable(&node(&mut change, id).await?, &user)?;
    sqlx::query("DELETE FROM oe_portfolio_node WHERE id = $1").bind(id).execute(change.db()).await.map_err(failed)?;
    done(change, Reply::empty())
}

struct Attach {
    project: String,
}

impl Input for Attach {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["project_id"])?;
        Ok(Self { project: fields.get("project_id", id)?.required()? })
    }
}

async fn attach_project(ctx: Ctx, user: Principal, new: Attach, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("node_id")?;
    node(&mut change, id).await?;
    projects::check(&ctx.pool, &new.project, &user, Rule::Shared).await?;
    let placed: Option<(String, String)> =
        sqlx::query_as("SELECT id, node_id FROM oe_portfolio_membership WHERE project_id = $1 FOR UPDATE")
            .bind(&new.project)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    match placed {
        Some((row, at)) => {
            let mut update = Update::new("oe_portfolio_membership");
            update.set("node_id", &at, id.to_owned());
            update.run(&row, change.db()).await?;
        }
        None => {
            sqlx::query(
                "INSERT INTO oe_portfolio_membership (id, created_at, updated_at, node_id, project_id, metadata) \
                 SELECT $1, t, t, $2, $3, '{}'::json FROM clock_timestamp() t",
            )
            .bind(new_id())
            .bind(id)
            .bind(&new.project)
            .execute(change.db())
            .await
            .map_err(failed)?;
        }
    }
    done(change, Reply::empty())
}

async fn delete_cross_link(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("link_id")?;
    let ends: Option<(String, String)> = sqlx::query_as(
        "SELECT predecessor_schedule_id, successor_schedule_id FROM oe_portfolio_cross_link WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let (before, after) = ends.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Cross-link not found"))?;
    for schedule in [before, after] {
        let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_schedule_schedule WHERE id = $1")
            .bind(schedule)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
        if let Some(project) = project {
            projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
            break;
        }
    }
    sqlx::query("DELETE FROM oe_portfolio_cross_link WHERE id = $1")
        .bind(id)
        .execute(change.db())
        .await
        .map_err(failed)?;
    done(change, Reply::empty())
}

struct NewLink {
    before: (String, String),
    after: (String, String),
    dep_type: String,
    lag_days: i32,
}

fn lag(value: &Value) -> Option<i32> {
    value.as_i64().and_then(|days| i32::try_from(days).ok())
}

impl Input for NewLink {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "predecessor_schedule_id",
            "predecessor_activity_id",
            "successor_schedule_id",
            "successor_activity_id",
            "dep_type",
            "lag_days",
        ])?;
        let needed = |name: &'static str| -> Result<String, Stop> { fields.get(name, id)?.required() };
        Ok(Self {
            before: (needed("predecessor_schedule_id")?, needed("predecessor_activity_id")?),
            after: (needed("successor_schedule_id")?, needed("successor_activity_id")?),
            dep_type: fields.get("dep_type", one_of(&["FS", "SS", "FF", "SF"]))?.or("FS".to_owned())?,
            lag_days: fields.get("lag_days", lag)?.or(0)?,
        })
    }
}

/// A new link, whose answer names none of its ends: the four names are null, as in Python.
#[derive(Serialize)]
struct NewlyLinked {
    id: String,
    predecessor_schedule_id: String,
    predecessor_activity_id: String,
    predecessor_schedule_name: Option<String>,
    predecessor_activity_name: Option<String>,
    successor_schedule_id: String,
    successor_activity_id: String,
    successor_schedule_name: Option<String>,
    successor_activity_name: Option<String>,
    dep_type: String,
    lag_days: i32,
    created_at: String,
    updated_at: String,
}

/// Both schedules are looked up before either project is checked, and the activities come last.
async fn create_cross_link(ctx: Ctx, user: Principal, new: NewLink, mut change: Change) -> Result<Written, Stop> {
    let mut of = Vec::new();
    for (schedule, _) in [&new.before, &new.after] {
        let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_schedule_schedule WHERE id = $1")
            .bind(schedule)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
        of.push(project.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Schedule not found"))?);
    }
    for project in &of {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    for (side, (schedule, activity)) in [("predecessor", &new.before), ("successor", &new.after)] {
        let there: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_schedule_activity WHERE id = $1 AND schedule_id = $2)")
                .bind(activity)
                .bind(schedule)
                .fetch_one(change.db())
                .await?;
        if !there {
            let detail = format!("{side}_activity_id does not belong to {side}_schedule_id");
            return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, &detail));
        }
    }
    let (row_id, now) = (new_id(), change.now().await?);
    sqlx::query(
        "INSERT INTO oe_portfolio_cross_link (id, created_at, updated_at, predecessor_schedule_id, \
         predecessor_activity_id, successor_schedule_id, successor_activity_id, dep_type, lag_days, metadata) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8, '{}')",
    )
    .bind(&row_id)
    .bind(&now)
    .bind(&new.before.0)
    .bind(&new.before.1)
    .bind(&new.after.0)
    .bind(&new.after.1)
    .bind(&new.dep_type)
    .bind(new.lag_days)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&NewlyLinked {
        id: row_id,
        predecessor_schedule_id: new.before.0,
        predecessor_activity_id: new.before.1,
        predecessor_schedule_name: None,
        predecessor_activity_name: None,
        successor_schedule_id: new.after.0,
        successor_activity_id: new.after.1,
        successor_schedule_name: None,
        successor_activity_name: None,
        dep_type: new.dep_type,
        lag_days: new.lag_days,
        created_at: now.clone(),
        updated_at: now,
    })?
    .created();
    done(change, reply)
}
