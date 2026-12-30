//! The planned figure of one zone in one period. Python keeps no history of it and publishes no
//! event.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::{id, stripped},
    new_id, stored,
};
use serde::Serialize;
use serde_json::Value;

pub struct Planned {
    project_id: String,
    location_id: String,
    period_label: String,
    planned_pct: f64,
}

fn percent(value: &Value) -> Option<f64> {
    value.as_f64().filter(|number| (0.0..=100.0).contains(number))
}

impl Input for Planned {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project_id: fields.get("project_id", id)?.required()?,
            location_id: fields.get("location_id", id)?.required()?,
            period_label: fields.get("period_label", stripped(1, 20))?.required()?,
            planned_pct: fields.get("planned_pct", percent)?.required()?,
        })
    }
}

#[derive(Serialize)]
struct Plan {
    id: String,
    project_id: String,
    location_id: String,
    period_label: String,
    planned_pct: f64,
}

pub async fn zone_plan(_: Ctx, _: Principal, new: Planned, mut change: Change) -> Result<Written, Stop> {
    if !stored::plain(new.planned_pct) {
        return Err(Stop::Forward("a number Python writes with an exponent"));
    }
    let place: Option<String> = sqlx::query_scalar("SELECT project_id::text FROM oe_locations_location WHERE id = $1")
        .bind(&new.location_id)
        .fetch_optional(change.db())
        .await?;
    if place.as_deref() != Some(new.project_id.as_str()) {
        return Err(Stop::Forward("a location of another project"));
    }
    let found: Vec<String> = sqlx::query_scalar(
        "SELECT id::text FROM oe_progress_plan WHERE project_id = $1 AND location_id = $2 AND period_label = $3 \
         FOR UPDATE",
    )
    .bind(&new.project_id)
    .bind(&new.location_id)
    .bind(&new.period_label)
    .fetch_all(change.db())
    .await?;
    if found.len() > 1 {
        return Err(Stop::Forward("two figures for one zone and period"));
    }
    // Every digit of the float, so that the column rounds the value Python would give it.
    let figure = format!("{:.60}", new.planned_pct);
    let id = match found.into_iter().next() {
        Some(id) => {
            // Python leaves the row alone when the stored decimal equals the float exactly, which a
            // figure of at most three places can only do in eighths.
            sqlx::query(
                "UPDATE oe_progress_plan SET planned_pct = $2::text::numeric, updated_at = clock_timestamp() \
                 WHERE id = $1 AND NOT (planned_pct::float8 = $3 AND $3 * 8 = trunc($3 * 8))",
            )
            .bind(&id)
            .bind(&figure)
            .bind(new.planned_pct)
            .execute(change.db())
            .await?;
            id
        }
        None => {
            let id = new_id();
            sqlx::query(
                "INSERT INTO oe_progress_plan (id, created_at, updated_at, project_id, location_id, period_label, \
                 planned_pct) SELECT $1, now, now, $2, $3, $4, $5::text::numeric FROM clock_timestamp() now",
            )
            .bind(&id)
            .bind(&new.project_id)
            .bind(&new.location_id)
            .bind(&new.period_label)
            .bind(&figure)
            .execute(change.db())
            .await?;
            id
        }
    };
    let reply = Reply::json(&Plan {
        id,
        project_id: new.project_id,
        location_id: new.location_id,
        period_label: new.period_label,
        planned_pct: new.planned_pct,
    })?;
    let history = History::Silent("the plan has no history");
    Ok(change.done(reply, history, Events::Silent("and publishes no event")))
}
