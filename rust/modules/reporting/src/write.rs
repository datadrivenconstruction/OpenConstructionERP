//! Releasing a report to the portal, taking it back and deleting it. A missing report is left to
//! Python to word.

use oe_core::{Change, Ctx, Events, History, Principal, Reply, Rule, Stop, Written, projects, stored::failed};

use crate::generated::{GeneratedReportResponse, generated_report_response};

const SILENT: (History, Events) = (History::Silent("Python keeps none"), Events::Silent("and publishes no event"));

/// The id of the report in the path, locked, if the user may open its project.
async fn report<'c>(ctx: &'c Ctx, user: &Principal, change: &mut Change) -> Result<&'c str, Stop> {
    let id = ctx.id("report_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_reporting_generated WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or(Stop::Forward("no such report"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(id)
}

async fn answer(id: &str, mut change: Change) -> Result<Written, Stop> {
    let row: GeneratedReportResponse = sqlx::query_as(concat!(
        "SELECT ",
        generated_report_response!(),
        "FROM oe_reporting_generated t WHERE t.id = $1"
    ))
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn publish_report(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = report(&ctx, &user, &mut change).await?;
    // The first release keeps its time.
    sqlx::query(
        "UPDATE oe_reporting_generated SET published_at = clock_timestamp(), published_by = $2, \
         updated_at = clock_timestamp() WHERE id = $1 AND published_at IS NULL",
    )
    .bind(id)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    answer(id, change).await
}

pub async fn unpublish_report(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = report(&ctx, &user, &mut change).await?;
    sqlx::query(
        "UPDATE oe_reporting_generated SET published_at = NULL, published_by = NULL, \
         updated_at = clock_timestamp() WHERE id = $1 AND (published_at IS NOT NULL OR published_by IS NOT NULL)",
    )
    .bind(id)
    .execute(change.db())
    .await?;
    answer(id, change).await
}

pub async fn delete_report(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = report(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_reporting_generated WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}
