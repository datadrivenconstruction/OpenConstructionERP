//! The day a permit is expected as a milestone of the programme, which a user asks for: `push_milestone`.

use oe_core::{Change, Ctx, Events, History, Principal, Reply, Stop, Written, workdays::Workdays};
use serde::Serialize;
use serde_json::json;
use time::OffsetDateTime;

use crate::{
    outlook::{snapshot, timeline},
    requirement::held,
    requirements::row,
    types::types,
};

const REFUSED: Stop = Stop::Forward("a milestone that Python refuses");

#[derive(Serialize)]
struct Pushed<'a> {
    requirement_id: &'a str,
    schedule_activity_id: &'a str,
    date: &'a str,
}

pub(crate) async fn push(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let (project, id) = (ctx.project()?, ctx.id("requirement_id")?);
    let types = types(&ctx).await?.ok_or(REFUSED)?;
    let days = Workdays::of_project(&ctx).await?;
    let need = held(change.db(), project, id).await?;
    let snapshot = snapshot(change.db(), project).await?;
    let today = OffsetDateTime::now_utc().date();
    let rows = timeline(change.db(), project, (&types, &days), &snapshot, today).await?;
    let line = rows.iter().find(|row| row.requirement_id == id).ok_or(REFUSED)?;
    let when = line.forecast_decision.or(line.latest_decision).ok_or(REFUSED)?;
    if need.schedule_activity_id.is_some() {
        return Err(Stop::Forward("a change of an activity, which the programme still does in Python"));
    }
    let schedule: Option<String> = sqlx::query_scalar(
        "SELECT id::text FROM oe_schedule_schedule WHERE project_id = $1 AND status <> 'archived' \
          ORDER BY created_at DESC LIMIT 1",
    )
    .bind(project)
    .fetch_optional(change.db())
    .await?;
    let schedule = schedule.ok_or(REFUSED)?;
    let name: String = if need.title.is_empty() { need.permit_type_code } else { need.title };
    // The programme counts with the holidays of the whole country only.
    let length = days.of_country().between(when, when)?;
    let (activity, event) = oe_mod_schedule::new_milestone(&mut change, &schedule, name.trim(), when, length).await?;
    sqlx::query(
        "UPDATE oe_permits_requirement SET schedule_activity_id = $1, updated_at = clock_timestamp() WHERE id = $2",
    )
    .bind(&activity)
    .bind(id)
    .execute(change.db())
    .await?;
    let when = when.to_string();
    let history = History::Rows(vec![row(id, "milestone_created", json!({"date": when}))]);
    let reply = Reply::json(&Pushed { requirement_id: id, schedule_activity_id: &activity, date: &when })?;
    Ok(change.done(reply, history, Events::Send(vec![event])))
}
