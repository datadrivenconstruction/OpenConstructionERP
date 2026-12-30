//! The raw and the hourly readings of one device. A window in time stays in Python.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop, projects,
    stored::{Fraction, Id, failed},
};
use serde::Serialize;
use sqlx::FromRow;

use crate::iso;

/// The device asked for, once the caller may see its project.
pub(crate) async fn device(ctx: &Ctx, user: &Principal) -> Result<String, Stop> {
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT id, project_id FROM oe_site_sensors_device WHERE id = $1")
            .bind(ctx.id("device_id")?)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let (device, project) = found.ok_or(Stop::Forward("Python translates this refusal"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(device)
}

#[derive(FromRow, Serialize)]
struct Raw {
    t: String,
    v: Fraction,
    source: String,
    entered_by: Option<Id>,
    entered_by_name: String,
    note: String,
}

#[derive(FromRow, Serialize)]
struct Hourly {
    hour: String,
    n: i32,
    min: Fraction,
    max: Fraction,
    avg: Fraction,
}

#[derive(Serialize)]
struct Readings {
    raw: Vec<Raw>,
    hourly: Vec<Hourly>,
}

pub(crate) async fn read(ctx: Ctx, user: Principal) -> Outcome {
    if ctx.query("since").is_some() || ctx.query("until").is_some() {
        return Err(Stop::Forward("Python reads the window in time"));
    }
    let device = device(&ctx, &user).await?;
    // The latest 5000, oldest first.
    let sql = concat!(
        "SELECT ",
        iso!("r.recorded_at"),
        " AS t, r.value AS v, r.source, r.entered_by, \
         COALESCE(NULLIF(u.full_name, ''), u.email, '') AS entered_by_name, r.note \
         FROM (SELECT * FROM oe_site_sensors_reading WHERE device_id = $1 ORDER BY recorded_at DESC LIMIT 5000) r \
         LEFT JOIN oe_users_user u ON u.id = r.entered_by ORDER BY r.recorded_at"
    );
    let raw: Vec<Raw> = sqlx::query_as(sql).bind(&device).fetch_all(&ctx.pool).await.map_err(failed)?;
    let sql = concat!(
        "SELECT ",
        iso!("h.hour"),
        " AS hour, h.n, h.v_min AS min, h.v_max AS max, h.v_avg AS avg \
         FROM (SELECT * FROM oe_site_sensors_reading_hourly WHERE device_id = $1 ORDER BY hour DESC LIMIT 5000) h \
         ORDER BY h.hour"
    );
    let hourly: Vec<Hourly> = sqlx::query_as(sql).bind(&device).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Readings { raw, hourly })
}

#[derive(Serialize)]
struct Log {
    items: [(); 0],
    total: u8,
    offset: u8,
    limit: u8,
}

/// The change log of the hand-entered readings. Only the empty one is answered here: an entry
/// goes to Python until its answer for one can be compared.
pub(crate) async fn audit(ctx: Ctx, user: Principal) -> Outcome {
    let device = device(&ctx, &user).await?;
    let entry: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_site_sensors_reading_audit WHERE device_id = $1 LIMIT 1")
            .bind(&device)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    if entry.is_some() {
        return Err(Stop::Forward("a change log with entries"));
    }
    Reply::json(&Log { items: [], total: 0, offset: 0, limit: 200 })
}
