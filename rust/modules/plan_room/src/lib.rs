//! The issued drawings of a project, and placing and deleting a pin on a plan page. Every refusal of a
//! pin is left to Python to word.

mod drawings;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Written,
    body::{record, stripped, whole},
    json, moment, new_id, projects, stored,
};
use serde::Serialize;
use serde_json::{Map, Value};

const PERMISSION: Option<&str> = Some("plan_room.write");
const SILENT: (History, Events) = (History::Silent("Python keeps none"), Events::Silent("and publishes no event"));

#[must_use]
pub fn module() -> Module {
    let pin = Access::NoProject { permission: PERMISSION, reason: "the handler checks the project of the pin" };
    let sheet = Access::NoProject { permission: PERMISSION, reason: "the handler checks the project of the document" };
    drawings::routes(Module::new("plan_room"))
        .write_body(
            "create_pin",
            Method::POST,
            "/api/v1/plan-room/{document_id}/pages/{page}/pins",
            sheet,
            State::On,
            create_pin,
        )
        .write("delete_pin", Method::DELETE, "/api/v1/plan-room/pins/{pin_id}", pin, State::On, delete_pin)
}

/// A place on the page, from 0 to 1.
fn share(value: &Value) -> Option<f64> {
    value.as_f64().filter(|number| (0.0..=1.0).contains(number) && stored::plain(*number))
}

struct NewPin {
    page: i64,
    x: f64,
    y: f64,
    note: Option<String>,
    photo_ref: Option<String>,
    file_version_id: Option<String>,
    metadata: Map<String, Value>,
}

impl Input for NewPin {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let metadata = fields.get("metadata", record)?.or(Map::new())?;
        if metadata.keys().any(|key| key.trim() != key) {
            return Err(Stop::Forward("a key Python may strip"));
        }
        Ok(Self {
            page: fields.get("page", whole(1, i64::from(i32::MAX)))?.required()?,
            x: fields.get("x", share)?.required()?,
            y: fields.get("y", share)?.required()?,
            note: fields.get("note", stripped(0, usize::MAX))?.optional(),
            photo_ref: fields.get("photo_ref", stripped(0, 500))?.optional(),
            file_version_id: fields.get("file_version_id", stripped(0, 36))?.optional(),
            metadata,
        })
    }
}

#[derive(Serialize)]
struct Pin {
    id: String,
    project_id: String,
    document_id: String,
    page: i64,
    x: f64,
    y: f64,
    note: Option<String>,
    photo_ref: Option<String>,
    file_version_id: Option<String>,
    created_by: String,
    metadata: Map<String, Value>,
    created_at: String,
    updated_at: String,
}

async fn create_pin(ctx: Ctx, user: Principal, new: NewPin, mut change: Change) -> Result<Written, Stop> {
    let document = ctx.id("document_id")?;
    let row: Option<(String, bool)> =
        sqlx::query_as("SELECT project_id, is_current_revision FROM oe_documents_document WHERE id = $1")
            .bind(document)
            .fetch_optional(change.db())
            .await?;
    let (project, current) = row.ok_or(Stop::Forward("no such document"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if !current || ctx.word("page")? != new.page.to_string() {
        return Err(Stop::Forward("an older revision, or another page than the path"));
    }
    let id = new_id();
    let (created_at, updated_at): (String, String) = sqlx::query_as(concat!(
        "INSERT INTO oe_plan_pin AS t \
         (id, created_at, updated_at, project_id, document_id, page, x, y, note, photo_ref, file_version_id, \
          created_by, metadata) \
         SELECT $1, now, now, $2, $3, $4::int, $5, $6, $7, $8, $9, $10, $11::text::json FROM clock_timestamp() now \
         RETURNING ",
        moment!("t.created_at"),
        ", ",
        moment!("t.updated_at")
    ))
    .bind(&id)
    .bind(&project)
    .bind(document)
    .bind(new.page)
    .bind(new.x)
    .bind(new.y)
    .bind(&new.note)
    .bind(&new.photo_ref)
    .bind(&new.file_version_id)
    .bind(&user.id)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .fetch_one(change.db())
    .await?;
    let pin = Pin {
        id,
        project_id: project,
        document_id: document.to_owned(),
        page: new.page,
        x: new.x,
        y: new.y,
        note: new.note,
        photo_ref: new.photo_ref,
        file_version_id: new.file_version_id,
        created_by: user.id.clone(),
        metadata: new.metadata,
        created_at,
        updated_at,
    };
    let reply = Reply::json(&pin)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

async fn delete_pin(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("pin_id")?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_plan_pin WHERE id = $1 FOR UPDATE")
        .bind(id)
        .fetch_optional(change.db())
        .await?;
    let project = project.ok_or(Stop::Forward("no such pin"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_plan_pin WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}
