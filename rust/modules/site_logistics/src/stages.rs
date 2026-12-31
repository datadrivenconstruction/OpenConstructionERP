//! Writing the stages of the site.

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Entry, Events, Fields, History, Input, Principal, Reply, Stop, Update, Written,
    body::{id, stripped, whole},
    json::dumps,
    new_id,
    num::Num,
    stored::{Id, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{
    NAME,
    plan::{Flag, Machine, Moves, flag, may, moves},
    planned,
    registers::{audit, code, date, some},
    values::{bounded, same_number, start},
};

const STAGE: Machine = &[("planned", &["active"]), ("active", &["closed"]), ("closed", &[])];

#[derive(Serialize)]
struct Steps {
    edit: Flag,
    delete: Flag,
    transitions: Moves,
}

#[derive(Serialize, FromRow)]
pub(crate) struct Stage {
    id: Id,
    code: String,
    title: String,
    ordinal: i32,
    state: String,
    from_activity_id: Option<Id>,
    to_activity_id: Option<Id>,
    from_date: Option<String>,
    to_date: Option<String>,
    #[sqlx(skip)]
    start: Option<String>,
    #[sqlx(skip)]
    end: Option<String>,
    plan_document_id: Option<Id>,
    plan_metres_per_pixel: Option<String>,
    plan_origin_px: Option<Stored<Value>>,
    #[sqlx(skip)]
    can: Option<Steps>,
}

impl Stage {
    /// What the caller may do with the stage. `stages` is how many the project has.
    pub(crate) fn allow(&mut self, write: bool, stages: i64) {
        let kept = if self.state == "active" { Some("stage_active") } else { (stages <= 1).then_some("last_stage") };
        self.can = Some(Steps {
            edit: may(write),
            delete: flag(write, kept, true),
            transitions: moves(STAGE, &self.state, write, |_| None),
        });
    }
}

async fn count(ctx: &Ctx, change: &mut Change) -> Result<i64, Stop> {
    Ok(sqlx::query_scalar("SELECT count(*) FROM oe_site_logistics_stage WHERE project_id = $1")
        .bind(ctx.project()?)
        .fetch_one(change.db())
        .await?)
}

/// `[x, y]` of the metre origin, as the floats Python stores.
fn origin(value: &Value) -> Option<Value> {
    let [x, y] = value.as_array()?.as_slice() else { return None };
    let number = |value: &Value| value.as_f64().filter(|number| number.abs() < 1e15);
    Some(json!([number(x)?, number(y)?]))
}

/// The fields of a stage. The outer `Option` says whether a field was sent, the inner one is its `null`.
pub struct StageFields {
    code: Option<Option<String>>,
    title: Option<Option<String>>,
    ordinal: Option<Option<i64>>,
    from_activity_id: Option<Option<String>>,
    to_activity_id: Option<Option<String>>,
    from_date: Option<Option<String>>,
    to_date: Option<Option<String>>,
    plan_document_id: Option<Option<String>>,
    plan_metres_per_pixel: Option<Option<Num>>,
    plan_origin_px: Option<Option<Value>>,
}

impl Input for StageFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "code",
            "title",
            "ordinal",
            "from_activity_id",
            "to_activity_id",
            "from_date",
            "to_date",
            "plan_document_id",
            "plan_metres_per_pixel",
            "plan_origin_px",
        ])?;
        let scale = |value: &Value| bounded(12, 6)(value).filter(|number| !number.is_zero());
        Ok(Self {
            code: fields.get("code", code)?.sent(),
            title: fields.get("title", stripped(0, 255))?.sent(),
            ordinal: fields.get("ordinal", whole(0, 999))?.sent(),
            from_activity_id: fields.get("from_activity_id", id)?.sent(),
            to_activity_id: fields.get("to_activity_id", id)?.sent(),
            from_date: fields.get("from_date", date)?.sent(),
            to_date: fields.get("to_date", date)?.sent(),
            plan_document_id: fields.get("plan_document_id", id)?.sent(),
            plan_metres_per_pixel: fields.get("plan_metres_per_pixel", scale)?.sent(),
            plan_origin_px: fields.get("plan_origin_px", origin)?.sent(),
        })
    }
}

const ACTIVITY_PROJECT: &str = "SELECT s.project_id FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON s.id = a.schedule_id \
      WHERE a.id = $1";
const DOCUMENT_PROJECT: &str = "SELECT project_id FROM oe_documents_document WHERE id = $1";

/// `_stage_links`: an activity or a drawing has to be of the same project.
async fn links(ctx: &Ctx, change: &mut Change, fields: &StageFields) -> Result<(), Stop> {
    for (sent, find, missing) in [
        (&fields.from_activity_id, ACTIVITY_PROJECT, "activity_not_found"),
        (&fields.to_activity_id, ACTIVITY_PROJECT, "activity_not_found"),
        (&fields.plan_document_id, DOCUMENT_PROJECT, "plan_document_not_found"),
    ] {
        let Some(Some(link)) = sent else { continue };
        let owner: Option<String> = sqlx::query_scalar(find).bind(link).fetch_optional(change.db()).await?;
        if owner.as_deref() != Some(ctx.project()?) {
            return Err(planned(StatusCode::NOT_FOUND, missing, ctx.language));
        }
    }
    Ok(())
}

async fn free_code(ctx: &Ctx, change: &mut Change, code: &str, own: &str) -> Result<(), Stop> {
    let other: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_site_logistics_stage WHERE project_id = $1 AND code = $2")
            .bind(ctx.project()?)
            .bind(code)
            .fetch_optional(change.db())
            .await?;
    match other {
        Some(other) if other != own => Err(planned(StatusCode::CONFLICT, "code_taken", ctx.language)),
        _ => Ok(()),
    }
}

/// A scale or an origin without the drawing it is of.
fn calibrated(ctx: &Ctx, row: &Stage) -> Result<(), Stop> {
    let origin = row.plan_origin_px.as_ref().is_some_and(|origin| !origin.0.is_null());
    if row.plan_document_id.is_none() && (row.plan_metres_per_pixel.is_some() || origin) {
        return Err(planned(StatusCode::UNPROCESSABLE_ENTITY, "plan_calibration_without_image", ctx.language));
    }
    Ok(())
}

fn ordinal(value: i64) -> Result<i32, Stop> {
    i32::try_from(value).map_err(|_| Stop::Forward("an ordinal out of range"))
}

pub async fn create_stage(ctx: Ctx, _: Principal, fields: StageFields, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    start(&ctx, &mut change).await?;
    links(&ctx, &mut change, &fields).await?;
    if matches!(fields.plan_origin_px, Some(None)) {
        return Err(Stop::Forward("Python writes a JSON null here"));
    }
    let from_date = fields.from_date.flatten();
    let to_date = fields.to_date.flatten();
    let mut row = Stage {
        id: Id(new_id()),
        code: fields.code.flatten().ok_or(Stop::Forward("Python says that a code is required"))?,
        title: fields.title.map_or(Ok(String::new()), some)?,
        ordinal: ordinal(fields.ordinal.map_or(Ok(0), some)?)?,
        state: "planned".to_owned(),
        from_activity_id: fields.from_activity_id.flatten().map(Id),
        to_activity_id: fields.to_activity_id.flatten().map(Id),
        start: from_date.clone(),
        end: to_date.clone(),
        from_date,
        to_date,
        plan_document_id: fields.plan_document_id.flatten().map(Id),
        plan_metres_per_pixel: fields.plan_metres_per_pixel.flatten().map(|number| number.to_string()),
        plan_origin_px: fields.plan_origin_px.flatten().map(Stored),
        can: None,
    };
    calibrated(&ctx, &row)?;
    free_code(&ctx, &mut change, &row.code, &row.id.0).await?;
    sqlx::query(
        "INSERT INTO oe_site_logistics_stage (id, created_at, updated_at, project_id, code, title, ordinal, state, \
         from_activity_id, to_activity_id, from_date, to_date, plan_document_id, plan_metres_per_pixel, \
         plan_origin_px) \
         VALUES ($1, clock_timestamp(), clock_timestamp(), $2, $3, $4, $5, $6, $7, $8, $9::text::date, \
         $10::text::date, $11, $12::text::numeric, $13::text::json)",
    )
    .bind(&row.id.0)
    .bind(project)
    .bind(&row.code)
    .bind(&row.title)
    .bind(row.ordinal)
    .bind(&row.state)
    .bind(row.from_activity_id.as_ref().map(|v| &v.0))
    .bind(row.to_activity_id.as_ref().map(|v| &v.0))
    .bind(&row.from_date)
    .bind(&row.to_date)
    .bind(row.plan_document_id.as_ref().map(|v| &v.0))
    .bind(&row.plan_metres_per_pixel)
    .bind(row.plan_origin_px.as_ref().map(|origin| dumps(&origin.0)))
    .execute(change.db())
    .await?;
    let stages = count(&ctx, &mut change).await?;
    row.allow(true, stages);
    let metadata = Map::from_iter([("code".to_owned(), json!(row.code))]);
    let history = audit("logistics_stage", &row.id.0, "stage_created", metadata);
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, history, Events::Silent("a stage publishes no event")))
}

/// The stage of the path, locked until the change is done.
async fn stage(ctx: &Ctx, change: &mut Change) -> Result<Stage, Stop> {
    sqlx::query_as(
        "SELECT id, code, title, ordinal, state, from_activity_id, to_activity_id, from_date::text AS from_date, \
                to_date::text AS to_date, plan_document_id, plan_metres_per_pixel::text AS plan_metres_per_pixel, \
                plan_origin_px::text AS plan_origin_px \
           FROM oe_site_logistics_stage WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(ctx.id("stage_id")?)
    .bind(ctx.project()?)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?
    .ok_or_else(|| planned(StatusCode::NOT_FOUND, "stage_not_found", ctx.language))
}

/// `stage_dates`: a date of the linked activity stands before the date of the stage.
async fn activity_day(
    db: &mut PgConnection,
    find: &'static str,
    activity: Option<&Id>,
    own: Option<&String>,
) -> Result<Option<String>, Stop> {
    let Some(activity) = activity else { return Ok(own.cloned()) };
    let found: Option<Option<String>> = sqlx::query_scalar(find).bind(&activity.0).fetch_optional(db).await?;
    match found.flatten() {
        Some(text) if !text.is_empty() => {
            let day = Value::String(text);
            date(&day).map(Some).ok_or(Stop::Forward("a date of an activity that Python reads"))
        }
        _ => Ok(own.cloned()),
    }
}

pub async fn update_stage(ctx: Ctx, _: Principal, fields: StageFields, mut change: Change) -> Result<Written, Stop> {
    let mut row = stage(&ctx, &mut change).await?;
    links(&ctx, &mut change, &fields).await?;
    let id = row.id.0.clone();
    if let Some(code) = &fields.code {
        let code = code.as_deref().ok_or(Stop::Forward("Python says that a code is required"))?;
        free_code(&ctx, &mut change, code, &id).await?;
    }
    let mut update = Update::new("oe_site_logistics_stage");
    let mut changed = Map::new();
    for (column, value, held) in [("code", fields.code, &mut row.code), ("title", fields.title, &mut row.title)] {
        if let Some(value) = value {
            let value = some(value)?;
            changed.insert(column.to_owned(), json!(value));
            update.set(column, held, value.clone());
            *held = value;
        }
    }
    if let Some(value) = fields.ordinal {
        let value = ordinal(some(value)?)?;
        changed.insert("ordinal".to_owned(), json!(value));
        update.set("ordinal", &row.ordinal, value);
        row.ordinal = value;
    }
    for (column, value, held) in [
        ("from_activity_id", fields.from_activity_id, &mut row.from_activity_id),
        ("to_activity_id", fields.to_activity_id, &mut row.to_activity_id),
        ("plan_document_id", fields.plan_document_id, &mut row.plan_document_id),
    ] {
        if let Some(value) = value {
            changed.insert(column.to_owned(), json!(value));
            if value.as_ref() != held.as_ref().map(|link| &link.0) {
                update.put(column, value.clone(), "");
            }
            *held = value.map(Id);
        }
    }
    for (column, value, held) in
        [("from_date", fields.from_date, &mut row.from_date), ("to_date", fields.to_date, &mut row.to_date)]
    {
        if let Some(value) = value {
            changed.insert(column.to_owned(), json!(value));
            if value != *held {
                update.put(column, value.clone(), "::text::date");
                *held = value;
            }
        }
    }
    if let Some(value) = fields.plan_metres_per_pixel {
        let value = value.map(|number| number.to_string());
        changed.insert("plan_metres_per_pixel".to_owned(), json!(value));
        if !same_number(row.plan_metres_per_pixel.as_deref(), value.as_deref())? {
            update.put("plan_metres_per_pixel", value.clone(), "::text::numeric");
        }
        row.plan_metres_per_pixel = value;
    }
    if let Some(value) = fields.plan_origin_px {
        let value = value.ok_or(Stop::Forward("Python writes a JSON null here"))?;
        changed.insert("plan_origin_px".to_owned(), value.clone());
        if row.plan_origin_px.as_ref().map(|held| &held.0) != Some(&value) {
            update.put("plan_origin_px", dumps(&value), "::text::json");
        }
        row.plan_origin_px = Some(Stored(value));
    }
    calibrated(&ctx, &row)?;
    update.run(&id, change.db()).await?;
    row.start = activity_day(
        change.db(),
        "SELECT start_date FROM oe_schedule_activity WHERE id = $1",
        row.from_activity_id.as_ref(),
        row.from_date.as_ref(),
    )
    .await?;
    row.end = activity_day(
        change.db(),
        "SELECT end_date FROM oe_schedule_activity WHERE id = $1",
        row.to_activity_id.as_ref(),
        row.to_date.as_ref(),
    )
    .await?;
    let stages = count(&ctx, &mut change).await?;
    row.allow(true, stages);
    let history = audit("logistics_stage", &id, "stage_updated", changed);
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, history, Events::Silent("a stage publishes no event")))
}

pub struct Target(String);

impl Input for Target {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["target"])?;
        Ok(Self(fields.get("target", stripped(1, 30))?.required()?))
    }
}

pub async fn transition_stage(ctx: Ctx, _: Principal, to: Target, mut change: Change) -> Result<Written, Stop> {
    let mut row = stage(&ctx, &mut change).await?;
    let action = match (row.state.as_str(), to.0.as_str()) {
        ("planned", "active") => "stage_active",
        ("active", "closed") => "stage_closed",
        _ => return Err(Stop::Forward("Python says that the state cannot be reached")),
    };
    row.state = to.0;
    sqlx::query("UPDATE oe_site_logistics_stage SET state = $2, updated_at = clock_timestamp() WHERE id = $1")
        .bind(&row.id.0)
        .bind(&row.state)
        .execute(change.db())
        .await?;
    // This answer shows the dates of the stage, not those of its activities.
    row.start.clone_from(&row.from_date);
    row.end.clone_from(&row.to_date);
    let stages = count(&ctx, &mut change).await?;
    row.allow(true, stages);
    let entry = Entry {
        to: Some(row.state.clone()),
        ..Entry::of(Activity {
            entity_type: "logistics_stage",
            entity_id: row.id.0.clone(),
            action,
            module: Some(NAME),
            metadata: Map::new(),
        })
    };
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, History::Full(Box::new(entry)), Events::Silent("a stage publishes no event")))
}

/// `stage_dates` as a list reads it.
pub(crate) async fn dates(db: &mut PgConnection, row: &mut Stage) -> Result<(), Stop> {
    const START: &str = "SELECT start_date FROM oe_schedule_activity WHERE id = $1";
    const END: &str = "SELECT end_date FROM oe_schedule_activity WHERE id = $1";
    row.start = activity_day(db, START, row.from_activity_id.as_ref(), row.from_date.as_ref()).await?;
    row.end = activity_day(db, END, row.to_activity_id.as_ref(), row.to_date.as_ref()).await?;
    Ok(())
}
