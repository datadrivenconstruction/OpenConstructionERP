//! Confirming and removing an assessment. Python keeps no history of these changes and publishes no
//! event. Whatever classifies a project again stays with Python, which owns the decision tree.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, History, Principal, Refusal, Reply, Rule, Stop, Written, projects,
    stored::{Id, failed},
};

use crate::{ASSESSMENT, generated::RouteAssessmentResponse};

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python logs no activity for route assessments");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

/// The assessment in the path and its route, locked until the change is done, if the user may open
/// its project.
async fn locked(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, String), Stop> {
    const SQL: &str = "SELECT project_id, determined_route FROM oe_project_route_assessment WHERE id = $1 FOR UPDATE";
    let id = ctx.id("assessment_id")?.to_owned();
    let found: Option<(Id, String)> =
        sqlx::query_as(SQL).bind(&id).fetch_optional(change.db()).await.map_err(failed)?;
    let (project, route) = found.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Route assessment not found."))?;
    projects::check(&ctx.pool, &project.0, user, Rule::Shared).await?;
    Ok((id, route))
}

pub(crate) async fn confirm_assessment(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, route) = locked(&ctx, &user, &mut change).await?;
    if route == "undetermined" {
        let detail = "Cannot confirm an undetermined route - classify it first.";
        return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
    }
    sqlx::query(
        "UPDATE oe_project_route_assessment SET status = 'confirmed', classified_at = t, classified_by = $2, \
         updated_at = t FROM clock_timestamp() t WHERE id = $1",
    )
    .bind(&id)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let row: RouteAssessmentResponse =
        sqlx::query_as(ASSESSMENT).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

pub(crate) async fn delete_assessment(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, _) = locked(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_project_route_assessment WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}
