//! The removal of an interface and the actions that close one. An interface the user may not see,
//! and a record that is not there, are answered by Python.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    body::{day, one_of, stripped},
    new_id,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, Row};

use crate::SEEN;

macro_rules! at {
    ($path:literal) => {
        concat!("/api/v1/interface-management/projects/{project_id}/", $path)
    };
}

const UNSEEN: Stop = Stop::Forward("Python words this refusal");
const STATES: [&str; 3] = ["open", "done", "cancelled"];

/// A day, kept as it was written.
fn date(value: &Value) -> Option<String> {
    day(value)?;
    value.as_str().map(str::to_owned)
}

#[derive(Serialize, FromRow)]
struct Action {
    id: Id,
    project_id: Id,
    interface_id: Id,
    description: String,
    action_party: Option<String>,
    due_date: Option<String>,
    status: String,
    completed_date: Option<String>,
    created_by: Option<Id>,
    created_at: String,
    updated_at: String,
}

const ACTION: &str = concat!(
    "SELECT id, project_id, interface_id, description, action_party, due_date::text AS due_date, status, ",
    "completed_date::text AS completed_date, created_by, ",
    oe_core::moment!("created_at"),
    " AS created_at, ",
    oe_core::moment!("updated_at"),
    " AS updated_at FROM oe_interface_mgmt_action WHERE id = $1"
);

async fn answer(change: &mut Change, row: &str) -> Result<Reply, Stop> {
    let action: Action = sqlx::query_as(ACTION).bind(row).fetch_one(change.db()).await?;
    Reply::json(&action)
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python writes no history for this change");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

/// Refuse, by handing over, an interface the user may not see or that is not there.
async fn seen(ctx: &Ctx, user: &Principal, change: &mut Change, interface: &str) -> Result<(), Stop> {
    let found =
        sqlx::query(SEEN).bind(interface).bind(ctx.project()?).bind(&user.id).fetch_optional(change.db()).await?;
    found.map(drop).ok_or(UNSEEN)
}

async fn delete_interface(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("interface_id")?;
    seen(&ctx, &user, &mut change, row).await?;
    // Its actions and history go with it by their foreign keys.
    sqlx::query("DELETE FROM oe_interface_mgmt_interface WHERE id = $1").bind(row).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

struct NewAction {
    description: String,
    action_party: Option<String>,
    due_date: Option<String>,
    status: String,
    completed_date: Option<String>,
}

impl Input for NewAction {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            description: body.get("description", stripped(1, 20000))?.required()?,
            action_party: body.get("action_party", stripped(0, 255))?.optional(),
            due_date: body.get("due_date", date)?.optional(),
            status: body.get("status", one_of(&STATES))?.or("open".to_owned())?,
            completed_date: body.get("completed_date", date)?.optional(),
        })
    }
}

async fn create_action(ctx: Ctx, user: Principal, new: NewAction, mut change: Change) -> Result<Written, Stop> {
    let interface = ctx.id("interface_id")?;
    seen(&ctx, &user, &mut change, interface).await?;
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_interface_mgmt_action (id, created_at, updated_at, project_id, interface_id, description, \
         action_party, due_date, status, completed_date, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::date, $7, $8::text::date, $9 FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(ctx.project()?)
    .bind(interface)
    .bind(&new.description)
    .bind(&new.action_party)
    .bind(&new.due_date)
    .bind(&new.status)
    .bind(&new.completed_date)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = answer(&mut change, &row).await?.created();
    Ok(done(change, reply))
}

struct ActionChange {
    description: Option<Option<String>>,
    action_party: Option<Option<String>>,
    due_date: Option<Option<String>>,
    status: Option<Option<String>>,
    completed_date: Option<Option<String>>,
}

impl Input for ActionChange {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            description: body.get("description", stripped(1, 20000))?.sent(),
            action_party: body.get("action_party", stripped(0, 255))?.sent(),
            due_date: body.get("due_date", date)?.sent(),
            status: body.get("status", one_of(&STATES))?.sent(),
            completed_date: body.get("completed_date", date)?.sent(),
        })
    }
}

async fn update_action(ctx: Ctx, user: Principal, sent: ActionChange, mut change: Change) -> Result<Written, Stop> {
    if matches!(sent.description, Some(None)) || matches!(sent.status, Some(None)) {
        return Err(Stop::Forward("a null for a column that takes none"));
    }
    let row = ctx.id("action_id")?;
    let old = sqlx::query(
        "SELECT interface_id, description, action_party, due_date::text AS due_date, status, \
           completed_date::text AS completed_date \
           FROM oe_interface_mgmt_action WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(row)
    .bind(ctx.project()?)
    .fetch_optional(change.db())
    .await?
    .ok_or(UNSEEN)?;
    let interface: String = old.try_get("interface_id").map_err(failed)?;
    seen(&ctx, &user, &mut change, &interface).await?;
    let mut update = Update::new("oe_interface_mgmt_action");
    for (column, new) in [("description", sent.description), ("status", sent.status)] {
        if let Some(Some(new)) = new {
            update.set(column, &old.try_get::<String, _>(column).map_err(failed)?, new);
        }
    }
    if let Some(new) = sent.action_party {
        update.set("action_party", &old.try_get::<Option<String>, _>("action_party").map_err(failed)?, new);
    }
    for (column, new) in [("due_date", sent.due_date), ("completed_date", sent.completed_date)] {
        if let Some(new) = new
            && old.try_get::<Option<String>, _>(column).map_err(failed)? != new
        {
            update.put(column, new, "::text::date");
        }
    }
    update.run(row, change.db()).await?;
    let reply = answer(&mut change, row).await?;
    Ok(done(change, reply))
}

pub fn declare(module: Module) -> Module {
    let write = Access::Project { permission: Some("interface_management.write"), rule: Rule::Shared };
    let interface = at!("interfaces/{interface_id}");
    let actions = at!("interfaces/{interface_id}/actions");
    let action = at!("actions/{action_id}");
    module
        .write("delete_interface", Method::DELETE, interface, write, State::On, delete_interface)
        .write_body("create_action", Method::POST, actions, write, State::On, create_action)
        .write_body("update_action", Method::PATCH, action, write, State::On, update_action)
}
