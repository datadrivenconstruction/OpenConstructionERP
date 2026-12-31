//! What several writes of the plan need: bounded decimals, the first rows of a plan and the day on the site.

use std::cmp::Ordering;

use oe_core::{Change, Ctx, Stop, body::amount, catalogues, new_id, num::Num};
use serde_json::Value;

/// A `Decimal` with `ge=0`, `max_digits` and `decimal_places`. What has more decimals is left to Python.
pub(crate) fn bounded(digits: u32, places: u32) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        let limit = Num::new(10u128.pow(digits - places), 0);
        amount(value).filter(|number| {
            !number.is_negative() && number.places() <= places && number.compare(limit).is_ok_and(Ordering::is_lt)
        })
    }
}

/// Whether the value held and the value sent are one number, so that nothing is written.
pub(crate) fn same_number(held: Option<&str>, sent: Option<&str>) -> Result<bool, Stop> {
    let (Some(held), Some(sent)) = (held, sent) else { return Ok(held.is_none() && sent.is_none()) };
    let (Some(held), Some(sent)) = (Num::read(held)?, Num::read(sent)?) else {
        return Err(Stop::Forward("a stored number that is none"));
    };
    Ok(held.compare(sent)? == Ordering::Equal)
}

/// `_start`: the first write of a plan makes its concept, pinned as a new project starts, and a first stage.
pub(crate) async fn start(ctx: &Ctx, change: &mut Change) -> Result<(), Stop> {
    let project = ctx.project()?;
    let concept: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_site_logistics_concept WHERE project_id = $1)")
            .bind(project)
            .fetch_one(change.db())
            .await?;
    if !concept {
        let pin = catalogues::default_pin(ctx, "site_logistics").await?;
        sqlx::query(
            "INSERT INTO oe_site_logistics_concept (id, created_at, updated_at, project_id, catalogue_source, \
             catalogue_id, catalogue_version, strategy, rules_text) \
             VALUES ($1, clock_timestamp(), clock_timestamp(), $2, $3, $4, $5, '[]'::json, '') \
             ON CONFLICT DO NOTHING",
        )
        .bind(new_id())
        .bind(project)
        .bind(pin.catalogue_source)
        .bind(pin.catalogue_id)
        .bind(pin.catalogue_version)
        .execute(change.db())
        .await?;
    }
    sqlx::query(
        "INSERT INTO oe_site_logistics_stage (id, created_at, updated_at, project_id, code, title, ordinal, state) \
         SELECT $1, clock_timestamp(), clock_timestamp(), $2, 'stage_0', '', 0, 'planned' \
          WHERE NOT EXISTS (SELECT 1 FROM oe_site_logistics_stage WHERE project_id = $2) \
         ON CONFLICT DO NOTHING",
    )
    .bind(new_id())
    .bind(project)
    .execute(change.db())
    .await?;
    Ok(())
}

/// Today on the site clock: the time zone of the concept, UTC where none or an unknown one is set.
pub(crate) async fn site_today(change: &mut Change, project: &str) -> Result<String, Stop> {
    Ok(sqlx::query_scalar(
        "SELECT (now() AT TIME ZONE coalesce( \
             (SELECT z.name FROM pg_timezone_names z JOIN oe_site_logistics_concept c ON c.site_timezone = z.name \
               WHERE c.project_id = $1), 'UTC'))::date::text",
    )
    .bind(project)
    .fetch_one(change.db())
    .await?)
}
