//! A monitoring point that is added to a project or taken away. A new one has no readings yet, so its
//! answer needs no threshold profile.

use http::StatusCode;
use oe_core::{
    Audit, Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{one_of, stripped},
    new_id, projects,
    stored::failed,
};
use serde::Serialize;
use serde_json::{Map, Value, json};

const TYPES: [&str; 4] = ["prism", "settlement_pin", "convergence_chord", "inclinometer"];
const AXES: [&str; 4] = ["z", "horizontal", "3d", "value"];

/// How a type of point is usually read.
fn usual_axis(point_type: &str) -> &'static str {
    match point_type {
        "prism" => "3d",
        "settlement_pin" => "z",
        _ => "value",
    }
}

/// In the order of the schema, in which the audit entry keeps what was sent.
#[derive(Serialize)]
pub(crate) struct NewPoint {
    code: String,
    name: String,
    point_type: String,
    axis: Option<String>,
    location: String,
}

impl Input for NewPoint {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", stripped(1, 64))?.required()?,
            name: fields.get("name", stripped(0, 255))?.or(String::new())?,
            point_type: fields.get("point_type", one_of(&TYPES))?.or("settlement_pin".to_owned())?,
            axis: fields.get("axis", one_of(&AXES))?.optional(),
            location: fields.get("location", stripped(0, 255))?.or(String::new())?,
        })
    }
}

#[derive(Serialize)]
struct Point {
    id: String,
    project_id: String,
    code: String,
    name: String,
    point_type: String,
    axis: String,
    location: String,
    epochs: u8,
    baseline_at: Option<String>,
    latest_at: Option<String>,
    baseline_value: Option<f64>,
    latest_value: Option<f64>,
    displacement_mm: Option<f64>,
    rate_mm_day: Option<f64>,
    level: &'static str,
    ack_state: &'static str,
    forecast_level: &'static str,
    forecast_days: Option<f64>,
    forecast_rate_mm_day: Option<f64>,
    forecast_approaching: bool,
    forecast_epochs: u8,
    forecast_levels: [u8; 0],
}

async fn noted(
    change: &mut Change,
    user: &Principal,
    action: &'static str,
    id: &str,
    details: Map<String, Value>,
) -> Result<(), Stop> {
    change
        .audit(&Audit {
            action,
            entity_type: "monitoring",
            entity_id: Some(id.to_owned()),
            user_id: Some(user.id.clone()),
            ip_address: None,
            details,
        })
        .await
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("the audit entry is its history");
    change.done(reply, history, Events::Silent("Python publishes none"))
}

pub(crate) async fn create(ctx: Ctx, user: Principal, new: NewPoint, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let taken: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_monitoring_point WHERE project_id = $1 AND code = $2)")
            .bind(project)
            .bind(&new.code)
            .fetch_one(change.db())
            .await?;
    if taken {
        return Err(Refusal::new(StatusCode::CONFLICT, "A monitoring point with this id already exists").into());
    }
    let id = new_id();
    let axis = new.axis.clone().unwrap_or_else(|| usual_axis(&new.point_type).to_owned());
    sqlx::query(
        "INSERT INTO oe_monitoring_point (id, created_at, updated_at, project_id, code, name, point_type, axis, \
         location, created_by) SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(&new.code)
    .bind(&new.name)
    .bind(&new.point_type)
    .bind(&axis)
    .bind(&new.location)
    .bind(&user.id)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let mut details = Map::new();
    details.insert("point".to_owned(), json!(new));
    noted(&mut change, &user, "create", &id, details).await?;
    let reply = Reply::json(&Point {
        id,
        project_id: project.to_owned(),
        code: new.code,
        name: new.name,
        point_type: new.point_type,
        axis,
        location: new.location,
        epochs: 0,
        baseline_at: None,
        latest_at: None,
        baseline_value: None,
        latest_value: None,
        displacement_mm: None,
        rate_mm_day: None,
        level: "none",
        ack_state: "none",
        forecast_level: "",
        forecast_days: None,
        forecast_rate_mm_day: None,
        forecast_approaching: false,
        forecast_epochs: 0,
        forecast_levels: [],
    })?
    .created();
    Ok(done(change, reply))
}

/// Its alerts and readings go with it; the rounds of readings stay.
pub(crate) async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("point_id")?;
    let point: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, code FROM oe_monitoring_point WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, code) = point.ok_or_else(|| Stop::from(Refusal::new(StatusCode::NOT_FOUND, "Not found")))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let mut details = Map::new();
    details.insert("code".to_owned(), Value::String(code));
    noted(&mut change, &user, "delete", id, details).await?;
    for sql in [
        "DELETE FROM oe_monitoring_alert WHERE point_id = $1",
        "DELETE FROM oe_monitoring_reading WHERE point_id = $1",
        "DELETE FROM oe_monitoring_point WHERE id = $1",
    ] {
        sqlx::query(sql).bind(id).execute(change.db()).await?;
    }
    Ok(done(change, Reply::empty()))
}
