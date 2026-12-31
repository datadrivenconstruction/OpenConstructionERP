//! Changes of systems and new checklists. A state the rule engine has a say in and a link to a plant
//! item stay with Python.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written,
    body::{id, record, stripped},
    json::dumps,
    new_id, projects,
    stored::{self, failed},
};
use serde_json::{Map, Value};

use super::{CHECKLISTS, Checklist, SYSTEM, System, readiness};

const SYSTEM_TYPES: [&str; 9] =
    ["hvac", "electrical", "fire", "plumbing", "mechanical", "controls", "elevator", "security", "other"];
const SYSTEM_STATUSES: [&str; 4] = ["not_started", "in_progress", "tests_complete", "commissioned"];

pub fn declare(module: Module) -> Module {
    let by_id = Access::NoProject { permission: Some("commissioning.write"), reason: super::OWNER };
    let in_body = Access::NoProject {
        permission: Some("commissioning.write"),
        reason: "the handler checks the project the body names",
    };
    let systems = "/api/v1/commissioning/systems/";
    let system = "/api/v1/commissioning/systems/{system_id}";
    let checklists = "/api/v1/commissioning/systems/{system_id}/checklists/";
    module
        .write_body("create_system", Method::POST, systems, in_body, State::On, create_system)
        .write_body("update_system", Method::PATCH, system, by_id, State::On, update_system)
        .write("delete_system", Method::DELETE, system, by_id, State::On, delete_system)
        .write_body("create_checklist", Method::POST, checklists, by_id, State::On, create_checklist)
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python writes no history for commissioning");
    change.done(reply, history, Events::Silent("nor does it publish an event"))
}

/// A field of a column that takes no null, which Python would fail on in its own way.
fn filled<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(Stop::Forward("a null for a column that takes none")),
        sent => Ok(sent.flatten()),
    }
}

fn system_type(value: &Value) -> Option<String> {
    stripped(0, 100)(value).filter(|text| SYSTEM_TYPES.contains(&text.as_str()))
}

fn system_status(value: &Value) -> Option<String> {
    stripped(0, 100)(value).filter(|text| SYSTEM_STATUSES.contains(&text.as_str()))
}

/// The caller is let into the project of the system, whose row is held.
async fn open(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<String, Stop> {
    let id = ctx.id("system_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id::text FROM oe_commissioning_system WHERE id = $1 FOR NO KEY UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let project = project.ok_or_else(|| Stop::from(Refusal::new(StatusCode::NOT_FOUND, "System not found")))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(id.to_owned())
}

/// The system as it now is, with its readiness, which counts rows this change leaves alone.
async fn answer(ctx: &Ctx, change: &mut Change, id: &str) -> Result<Reply, Stop> {
    let mut row: System = sqlx::query_as(SYSTEM).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    row.readiness = readiness(ctx, std::slice::from_ref(&row.id.0)).await?.pop();
    Reply::json(&row)
}

struct NewSystem {
    project: String,
    name: String,
    kind: String,
    tag: Option<String>,
    location: Option<String>,
    description: Option<String>,
    status: String,
    metadata: Map<String, Value>,
}

impl Input for NewSystem {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("plant_item_id", stripped(0, 36))?.optional().is_some() {
            return Err(Stop::Forward("the plant register confirms the item"));
        }
        let status = fields.get("status", system_status)?.or("not_started".to_owned())?;
        if status == "tests_complete" {
            return Err(Stop::Forward("this state goes through the rule engine"));
        }
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            kind: fields.get("system_type", system_type)?.or("hvac".to_owned())?,
            tag: fields.get("tag", stripped(0, 100))?.optional(),
            location: fields.get("location", stripped(0, 255))?.optional(),
            description: fields.get("description", stripped(0, usize::MAX))?.optional(),
            status,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_system(ctx: Ctx, user: Principal, new: NewSystem, mut change: Change) -> Result<Written, Stop> {
    projects::check(&ctx.pool, &new.project, &user, Rule::Shared).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_commissioning_system (id, created_at, updated_at, project_id, name, system_type, tag, \
         location, description, status, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(new.project)
    .bind(new.name)
    .bind(new.kind)
    .bind(new.tag)
    .bind(new.location)
    .bind(new.description)
    .bind(new.status)
    .bind(&user.id)
    .bind(dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await
    .map_err(failed)?;
    let reply = answer(&ctx, &mut change, &id).await?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

struct SystemSets {
    name: Option<String>,
    kind: Option<String>,
    tag: Option<Option<String>>,
    plant_item: Option<Option<String>>,
    location: Option<Option<String>>,
    description: Option<Option<String>>,
    status: Option<String>,
    metadata: Option<Map<String, Value>>,
}

impl Input for SystemSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", stripped(1, 255))?.sent())?,
            kind: filled(fields.get("system_type", system_type)?.sent())?,
            tag: fields.get("tag", stripped(0, 100))?.sent(),
            plant_item: fields.get("plant_item_id", stripped(0, 36))?.sent(),
            location: fields.get("location", stripped(0, 255))?.sent(),
            description: fields.get("description", stripped(0, usize::MAX))?.sent(),
            status: filled(fields.get("status", system_status)?.sent())?,
            metadata: filled(fields.get("metadata", record)?.sent())?,
        })
    }
}

/// `merge_metadata` of the stored record and the sent one, as the text of the column.
async fn merged(change: &mut Change, id: &str, sent: Map<String, Value>) -> Result<String, Stop> {
    let text: Option<String> = sqlx::query_scalar("SELECT metadata::text FROM oe_commissioning_system WHERE id = $1")
        .bind(id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let mut kept = match text.as_deref().map(serde_json::from_str::<Value>) {
        None | Some(Ok(Value::Null)) => Map::new(),
        Some(Ok(value)) if value.is_object() && stored::alike(&value) => value.as_object().cloned().unwrap_or_default(),
        _ => return Err(Stop::Forward("a stored record of another shape")),
    };
    kept.extend(sent);
    Ok(dumps(&Value::Object(kept)))
}

async fn update_system(ctx: Ctx, user: Principal, new: SystemSets, mut change: Change) -> Result<Written, Stop> {
    // Python also fails on a null for the record, which the column does not take.
    let id = open(&ctx, &user, &mut change).await?;
    match new.status.as_deref() {
        Some("commissioned") => {
            let detail = "Use the commission action to commission a system";
            return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
        }
        Some("tests_complete") => return Err(Stop::Forward("this state goes through the rule engine")),
        _ => {}
    }
    if matches!(new.plant_item, Some(Some(_))) {
        return Err(Stop::Forward("the plant register confirms the item"));
    }
    let mut update = Update::new("oe_commissioning_system");
    for (column, value) in [("name", new.name), ("system_type", new.kind), ("status", new.status)] {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    for (column, value) in [
        ("tag", new.tag),
        ("plant_item_id", new.plant_item),
        ("location", new.location),
        ("description", new.description),
    ] {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    if let Some(sent) = new.metadata {
        let record = merged(&mut change, &id, sent).await?;
        update.put("metadata", record, "::text::json");
    }
    update.run(&id, change.db()).await?;
    let reply = answer(&ctx, &mut change, &id).await?;
    Ok(done(change, reply))
}

/// The checklists, items and issues go with the system.
async fn delete_system(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = open(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_commissioning_system WHERE id = $1")
        .bind(&id)
        .execute(change.db())
        .await
        .map_err(failed)?;
    Ok(done(change, Reply::nothing()))
}

struct NewChecklist {
    kind: String,
    title: String,
    stage: Option<String>,
    description: Option<String>,
    metadata: Map<String, Value>,
}

impl Input for NewChecklist {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let kind = |value: &Value| {
            stripped(0, 100)(value).filter(|text| ["prefunctional", "functional"].contains(&text.as_str()))
        };
        Ok(Self {
            kind: fields.get("kind", kind)?.or("prefunctional".to_owned())?,
            title: fields.get("title", stripped(1, 255))?.required()?,
            stage: fields.get("stage_code", stripped(0, 40))?.optional(),
            description: fields.get("description", stripped(0, usize::MAX))?.optional(),
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_checklist(ctx: Ctx, user: Principal, new: NewChecklist, mut change: Change) -> Result<Written, Stop> {
    let system = open(&ctx, &user, &mut change).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_commissioning_checklist (id, created_at, updated_at, system_id, kind, title, stage_code, \
         description, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&system)
    .bind(new.kind)
    .bind(new.title)
    .bind(new.stage)
    .bind(new.description)
    .bind(&user.id)
    .bind(dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await
    .map_err(failed)?;
    let rows: Vec<Checklist> =
        sqlx::query_as(CHECKLISTS).bind(&system).bind(None::<&str>).fetch_all(change.db()).await.map_err(failed)?;
    let row = rows.iter().find(|row| row.id.0 == id).ok_or(Stop::Forward("the new checklist is not there"))?;
    let reply = Reply::json(row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}
