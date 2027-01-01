//! Changes of scales, stamp templates and comments.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written,
    body::{flag, id, one_of, record, stripped, whole},
    json::dumps,
    new_id, projects,
    stored::{alike, plain},
};
use serde_json::{Map, Value, json};

use crate::Stamp;

const REFUSED: Stop = Stop::Forward("Python words this refusal");
const NULL: Stop = Stop::Forward("a null that Python answers itself");
const CATEGORIES: [&str; 2] = ["predefined", "custom"];
/// Units the scale rule accepts for certain; any other one is judged by Python.
const LENGTHS: [&str; 7] = ["m", "mm", "cm", "km", "ft", "in", "yd"];

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission, reason| Access::NoProject { permission, reason };
    let scales = "/api/v1/markups/scales/";
    let scale = "/api/v1/markups/scales/{config_id}";
    let stamps = "/api/v1/markups/stamps/templates/";
    let stamp = "/api/v1/markups/stamps/templates/{template_id}";
    let comments = "/api/v1/markups/{markup_id}/comments/";
    let calibrate = Access::Permission("markups.create");
    let stamped = of(Some("markups.create"), "Python only stores the project a template names");
    let unscale = of(Some("markups.delete"), "a scale belongs to the person who calibrated it");
    let restamp = of(Some("markups.update"), "the handler checks the project or the owner of the template");
    let unstamp = of(Some("markups.delete"), "the handler checks the project or the owner of the template");
    let remark = of(None, "the handler checks the project of the markup");
    module
        .write_body("create_scale", Method::POST, scales, calibrate, State::On, create_scale)
        .write("delete_scale", Method::DELETE, scale, unscale, State::On, delete_scale)
        .write_body("create_stamp_template", Method::POST, stamps, stamped, State::On, create_stamp)
        .write_body("update_stamp_template", Method::PATCH, stamp, restamp, State::On, update_stamp)
        .write("delete_stamp_template", Method::DELETE, stamp, unstamp, State::On, delete_stamp)
        .write_body("create_markup_comment", Method::POST, comments, remark, State::On, create_comment)
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("markups keep no history of this");
    Ok(change.done(reply, history, Events::Silent("nor do they publish an event")))
}

fn valued<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(NULL),
        sent => Ok(sent.flatten()),
    }
}

// ── Scales ───────────────────────────────────────────────────────────────────

/// `float` with `gt=0, le=1e9`, and the text Python writes it as, which the column keeps whole.
fn length(value: &Value) -> Option<String> {
    let number = value.as_f64().filter(|number| *number > 0.0 && *number <= 1e9 && plain(*number))?;
    let text = format!("{number:?}");
    text.split_once('.').is_some_and(|(_, part)| part.len() <= 6).then_some(text)
}

struct Scale {
    document_id: String,
    page: i64,
    pixels_per_unit: String,
    unit_label: String,
    calibration_points: Value,
    real_distance: String,
}

impl Input for Scale {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let anything = |value: &Value| alike(value).then(|| value.clone());
        Ok(Self {
            document_id: fields.get("document_id", stripped(0, 255))?.required()?,
            page: fields.get("page", whole(1, 100_000))?.or(1)?,
            pixels_per_unit: fields.get("pixels_per_unit", length)?.required()?,
            unit_label: fields.get("unit_label", stripped(0, 20))?.or("m".to_owned())?,
            // `Any`: a sent `null` is a value of its own, which is left to Python.
            calibration_points: valued(fields.get("calibration_points", anything)?.sent())?
                .unwrap_or_else(|| Value::Object(Map::new())),
            real_distance: fields.get("real_distance", length)?.required()?,
        })
    }
}

async fn create_scale(_: Ctx, user: Principal, new: Scale, mut change: Change) -> Result<Written, Stop> {
    if !LENGTHS.contains(&new.unit_label.as_str()) {
        return Err(REFUSED);
    }
    let id = new_id();
    let page = i32::try_from(new.page).map_err(|_| REFUSED)?;
    let (created, updated): (String, String) = sqlx::query_as(concat!(
        "INSERT INTO oe_markups_scale_config (id, created_at, updated_at, document_id, page, pixels_per_unit, \
         unit_label, calibration_points, real_distance, created_by) SELECT $1, t, t, $2, $3, $4::text::numeric, $5, \
         $6::text::json, $7::text::numeric, $8 FROM clock_timestamp() t RETURNING ",
        oe_core::moment!("created_at"),
        ", ",
        oe_core::moment!("updated_at"),
    ))
    .bind(&id)
    .bind(&new.document_id)
    .bind(page)
    .bind(&new.pixels_per_unit)
    .bind(&new.unit_label)
    .bind(dumps(&new.calibration_points))
    .bind(&new.real_distance)
    .bind(&user.id)
    .fetch_one(change.db())
    .await?;
    let reply = Reply::json(&json!({
        "id": id,
        "document_id": new.document_id,
        "page": new.page,
        "pixels_per_unit": new.pixels_per_unit,
        "unit_label": new.unit_label,
        "calibration_points": new.calibration_points,
        "real_distance": new.real_distance,
        "created_by": user.id,
        "created_at": created,
        "updated_at": updated,
    }))?;
    done(change, reply.created())
}

async fn delete_scale(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let removed = sqlx::query("DELETE FROM oe_markups_scale_config WHERE id = $1 AND created_by = $2")
        .bind(ctx.id("config_id")?)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    if removed.rows_affected() == 0 {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Scale config not found").into());
    }
    done(change, Reply::nothing())
}

// ── Stamp templates ──────────────────────────────────────────────────────────

/// `dict[str, Any]` whose keys pydantic would not strip.
fn metadata(value: &Value) -> Option<Map<String, Value>> {
    record(value).filter(|fields| fields.keys().all(|key| key.trim() == key))
}

async fn shown(id: &str, change: &mut Change) -> Result<Stamp, Stop> {
    Ok(sqlx::query_as(stamp!("WHERE t.id = $1")).bind(id).fetch_one(change.db()).await?)
}

struct NewStamp {
    project_id: Option<String>,
    name: String,
    category: String,
    text: String,
    color: String,
    background_color: Option<String>,
    icon: Option<String>,
    include_date: bool,
    include_name: bool,
    metadata: Map<String, Value>,
}

impl Input for NewStamp {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project_id: fields.get("project_id", id)?.optional(),
            name: fields.get("name", stripped(1, 255))?.required()?,
            category: fields.get("category", one_of(&CATEGORIES))?.or("custom".to_owned())?,
            text: fields.get("text", stripped(1, 500))?.required()?,
            color: fields.get("color", stripped(0, 20))?.or("#22c55e".to_owned())?,
            background_color: fields.get("background_color", stripped(0, 20))?.optional(),
            icon: fields.get("icon", stripped(0, 100))?.optional(),
            include_date: fields.get("include_date", flag)?.or(true)?,
            include_name: fields.get("include_name", flag)?.or(true)?,
            metadata: fields.get("metadata", metadata)?.or(Map::new())?,
        })
    }
}

async fn create_stamp(_: Ctx, user: Principal, new: NewStamp, mut change: Change) -> Result<Written, Stop> {
    if let Some(project) = &new.project_id {
        let known: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_projects_project WHERE id = $1)")
            .bind(project)
            .fetch_one(change.db())
            .await?;
        if !known {
            return Err(REFUSED);
        }
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_markups_stamp_template (id, created_at, updated_at, project_id, owner_id, name, category, \
         text, color, background_color, icon, include_date, include_name, is_active, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, true, $12::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.project_id)
    .bind(&user.id)
    .bind(&new.name)
    .bind(&new.category)
    .bind(&new.text)
    .bind(&new.color)
    .bind(&new.background_color)
    .bind(&new.icon)
    .bind(new.include_date)
    .bind(new.include_name)
    .bind(dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await?;
    let stamp = shown(&id, &mut change).await?;
    let reply = Reply::json(&stamp)?;
    done(change, reply.ordered_as(&new.metadata)?.created())
}

/// The template of the path, locked, if the user may change it: its stored metadata.
async fn own_stamp(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<String, Stop> {
    let found: Option<(Option<String>, String, String)> = sqlx::query_as(
        "SELECT project_id, owner_id, metadata::text FROM oe_markups_stamp_template WHERE id = $1 FOR UPDATE",
    )
    .bind(ctx.id("template_id")?)
    .fetch_optional(change.db())
    .await?;
    let (project, owner, metadata) = found.ok_or(REFUSED)?;
    match project {
        Some(project) => projects::check(&ctx.pool, &project, user, Rule::Shared).await?,
        None if owner.is_empty() || owner != user.id => return Err(REFUSED),
        None => {}
    }
    Ok(metadata)
}

struct StampChange {
    name: Option<String>,
    category: Option<String>,
    text: Option<String>,
    color: Option<String>,
    background_color: Option<Option<String>>,
    icon: Option<Option<String>>,
    include_date: Option<bool>,
    include_name: Option<bool>,
    is_active: Option<bool>,
    metadata: Option<Map<String, Value>>,
}

impl Input for StampChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: valued(fields.get("name", stripped(1, 255))?.sent())?,
            category: valued(fields.get("category", one_of(&CATEGORIES))?.sent())?,
            text: valued(fields.get("text", stripped(1, 500))?.sent())?,
            color: valued(fields.get("color", stripped(0, 20))?.sent())?,
            background_color: fields.get("background_color", stripped(0, 20))?.sent(),
            icon: fields.get("icon", stripped(0, 100))?.sent(),
            include_date: valued(fields.get("include_date", flag)?.sent())?,
            include_name: valued(fields.get("include_name", flag)?.sent())?,
            is_active: valued(fields.get("is_active", flag)?.sent())?,
            metadata: valued(fields.get("metadata", metadata)?.sent())?,
        })
    }
}

async fn update_stamp(ctx: Ctx, user: Principal, new: StampChange, mut change: Change) -> Result<Written, Stop> {
    let held = own_stamp(&ctx, &user, &mut change).await?;
    let id = ctx.id("template_id")?;
    // Every field that was sent is written, changed or not.
    let mut update = Update::new("oe_markups_stamp_template");
    for (column, value) in [("name", new.name), ("category", new.category), ("text", new.text), ("color", new.color)] {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    for (column, value) in [("background_color", new.background_color), ("icon", new.icon)] {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    let flags = [("include_date", new.include_date), ("include_name", new.include_name), ("is_active", new.is_active)];
    for (column, value) in flags {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    if let Some(incoming) = new.metadata {
        let Ok(Value::Object(mut merged)) = serde_json::from_str(&held) else {
            return Err(Stop::Forward("stored metadata that is no object"));
        };
        merged.extend(incoming);
        update.put("metadata", dumps(&Value::Object(merged)), "::text::json");
    }
    update.run(id, change.db()).await?;
    let stamp = shown(id, &mut change).await?;
    let reply = Reply::json(&stamp)?;
    done(change, reply)
}

async fn delete_stamp(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    own_stamp(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_markups_stamp_template WHERE id = $1")
        .bind(ctx.id("template_id")?)
        .execute(change.db())
        .await?;
    done(change, Reply::nothing())
}

// ── Comments ─────────────────────────────────────────────────────────────────

struct Comment(String);

impl Input for Comment {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("body", stripped(1, 10_000))?.required()?))
    }
}

async fn create_comment(ctx: Ctx, user: Principal, new: Comment, mut change: Change) -> Result<Written, Stop> {
    let markup = ctx.id("markup_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_markups_markup WHERE id = $1 FOR SHARE")
            .bind(markup)
            .fetch_optional(change.db())
            .await?;
    projects::check(&ctx.pool, &project.ok_or(REFUSED)?, &user, Rule::Shared).await?;
    let id = new_id();
    let (created, updated): (String, String) = sqlx::query_as(concat!(
        "INSERT INTO oe_markups_comment (id, created_at, updated_at, markup_id, user_id, body) \
         SELECT $1, t, t, $2, $3, $4 FROM clock_timestamp() t RETURNING ",
        oe_core::moment!("created_at"),
        ", ",
        oe_core::moment!("updated_at"),
    ))
    .bind(&id)
    .bind(markup)
    .bind(&user.id)
    .bind(&new.0)
    .fetch_one(change.db())
    .await?;
    let reply = Reply::json(&json!({
        "id": id,
        "markup_id": markup,
        "user_id": user.id,
        "body": new.0,
        "created_at": created,
        "updated_at": updated,
    }))?;
    done(change, reply.created())
}
