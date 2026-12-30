//! The alerts of a forecast and the removal of a measurement. These routes are for the owner of the
//! project and administrators; every refusal is worded by Python.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, State, Stop, Written,
    body::whole,
    json::merged,
    moment,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::{FromRow, Row};

macro_rules! at {
    ($path:literal) => {
        concat!("/api/v1/full-evm/", $path)
    };
}

const UNSEEN: Stop = Stop::Forward("Python words this refusal");

/// `_verify_project_access` of this module: no team member passes it.
async fn owned(change: &mut Change, user: &Principal, project: &str) -> Result<(), Stop> {
    let may: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_projects_project p WHERE p.id = $1 AND (p.owner_id = $2 \
         OR EXISTS (SELECT 1 FROM oe_users_user u WHERE u.id = $2 AND u.role = 'admin')))",
    )
    .bind(project)
    .bind(&user.id)
    .fetch_one(change.db())
    .await?;
    may.then_some(()).ok_or(UNSEEN)
}

#[derive(Serialize, FromRow)]
struct Forecast {
    id: Id,
    project_id: Id,
    forecast_date: String,
    etc: String,
    eac: String,
    vac: String,
    tcpi: String,
    forecast_method: String,
    confidence_range_low: Option<String>,
    confidence_range_high: Option<String>,
    notes: Option<String>,
    alert_status: Option<String>,
    triggered_at: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

const FORECAST: &str = concat!(
    "SELECT id, project_id, forecast_date, etc, eac, vac, tcpi, forecast_method, confidence_range_low, ",
    "confidence_range_high, notes, alert_status, ",
    moment!("triggered_at"),
    " AS triggered_at, metadata::text AS metadata, ",
    moment!("created_at"),
    " AS created_at, ",
    moment!("updated_at"),
    " AS updated_at FROM oe_evm_forecast WHERE id = $1"
);

/// The forecast the path names, locked: its alert state and its metadata.
async fn forecast(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(Option<String>, String), Stop> {
    let row = sqlx::query(
        "SELECT project_id, alert_status, metadata::text AS metadata FROM oe_evm_forecast WHERE id = $1 FOR UPDATE",
    )
    .bind(ctx.id("forecast_id")?)
    .fetch_optional(change.db())
    .await?
    .ok_or(UNSEEN)?;
    let project: String = row.try_get("project_id").map_err(failed)?;
    owned(change, user, &project).await?;
    Ok((row.try_get("alert_status").map_err(failed)?, row.try_get("metadata").map_err(failed)?))
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python writes no history for this change");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

async fn answer(change: &mut Change, row: &str) -> Result<Reply, Stop> {
    let forecast: Forecast = sqlx::query_as(FORECAST).bind(row).fetch_one(change.db()).await?;
    Reply::json(&forecast)
}

async fn acknowledge(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (status, _) = forecast(&ctx, &user, &mut change).await?;
    let row = ctx.id("forecast_id")?;
    if status.as_deref() != Some("acknowledged") {
        sqlx::query(
            "UPDATE oe_evm_forecast SET alert_status = 'acknowledged', updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(row)
        .execute(change.db())
        .await?;
    }
    let reply = answer(&mut change, row).await?;
    Ok(done(change, reply))
}

struct Snooze {
    hours: i64,
}

impl Input for Snooze {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        Ok(Self { hours: body.get("hours", whole(1, 8760))?.or(24)? })
    }
}

async fn snooze(ctx: Ctx, user: Principal, sent: Snooze, mut change: Change) -> Result<Written, Stop> {
    let (_, stored) = forecast(&ctx, &user, &mut change).await?;
    let row = ctx.id("forecast_id")?;
    // As `datetime.isoformat` writes a moment in UTC.
    let until: String = sqlx::query_scalar(
        "SELECT to_char((clock_timestamp() + make_interval(hours => $1)) AT TIME ZONE 'UTC', \
         'YYYY-MM-DD\"T\"HH24:MI:SS.US') || '+00:00'",
    )
    .bind(sent.hours as i32)
    .fetch_one(change.db())
    .await?;
    let metadata = merged(&stored, Map::from_iter([("snoozed_until".to_owned(), Value::String(until))]))?;
    sqlx::query(
        "UPDATE oe_evm_forecast SET alert_status = 'snoozed', metadata = $2::text::json, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(row)
    .bind(metadata)
    .execute(change.db())
    .await?;
    let reply = answer(&mut change, row).await?;
    Ok(done(change, reply))
}

async fn delete_measure(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("measure_id")?;
    let project: String = sqlx::query_scalar("SELECT project_id FROM oe_full_evm_measure WHERE id = $1 FOR UPDATE")
        .bind(row)
        .fetch_optional(change.db())
        .await?
        .ok_or(UNSEEN)?;
    owned(&mut change, &user, &project).await?;
    sqlx::query("DELETE FROM oe_full_evm_measure WHERE id = $1").bind(row).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

async fn delete_baseline(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("baseline_id")?;
    let (project, status): (Option<String>, String) =
        sqlx::query_as("SELECT project_id, status FROM oe_full_evm_baseline WHERE id = $1 FOR UPDATE")
            .bind(row)
            .fetch_optional(change.db())
            .await?
            .ok_or(UNSEEN)?;
    if let Some(project) = project {
        owned(&mut change, &user, &project).await?;
    }
    if status == "approved" {
        let detail = "An approved baseline cannot be deleted. Supersede or archive it instead.";
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    sqlx::query("DELETE FROM oe_full_evm_baseline WHERE id = $1").bind(row).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

pub fn declare(module: Module) -> Module {
    let update = Access::NoProject {
        permission: Some("full_evm.update"),
        reason: "the handler checks the project of the forecast",
    };
    let delete = Access::NoProject {
        permission: Some("full_evm.delete"),
        reason: "the handler checks the project of the record",
    };
    let acknowledged = at!("forecasts/{forecast_id}/acknowledge/");
    let snoozed = at!("forecasts/{forecast_id}/snooze/");
    let measure = at!("measures/{measure_id}/");
    let baseline = at!("baselines/{baseline_id}/");
    module
        .write("acknowledge_forecast_alert", Method::POST, acknowledged, update, State::On, acknowledge)
        .write_body("snooze_forecast_alert", Method::POST, snoozed, update, State::On, snooze)
        .write("delete_measure", Method::DELETE, measure, delete, State::On, delete_measure)
        .write("delete_baseline", Method::DELETE, baseline, delete, State::On, delete_baseline)
}
