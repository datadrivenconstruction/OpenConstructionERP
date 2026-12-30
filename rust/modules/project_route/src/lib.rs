//! The delivery route of a project: the recorded assessments.

mod generated;

use generated::{ListAssessments, RouteAssessmentResponse, route_assessment_response};
use oe_core::{Ctx, Module, Outcome, Principal, Reply, Rule, Stop, projects, stored::failed};

#[must_use]
pub fn module() -> Module {
    generated::declare(Module::new("project_route"))
}

async fn list_assessments(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListAssessments::read(&ctx)?;
    let rows: Vec<RouteAssessmentResponse> = oe_core::ask::Select::new(concat!(
        "SELECT ",
        route_assessment_response!(),
        "FROM oe_project_route_assessment t"
    ))
    .only("t.project_id =", Some(ctx.project()?))
    .only("t.status =", asked.status)
    .only("t.work_type =", asked.work_type)
    .page("t.created_at DESC", i64::MAX, 0)
    .build_query_as()
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_assessment(ctx: Ctx, user: Principal) -> Outcome {
    const SQL: &str =
        concat!("SELECT ", route_assessment_response!(), "FROM oe_project_route_assessment t WHERE t.id = $1");
    let found: Option<RouteAssessmentResponse> =
        sqlx::query_as(SQL).bind(ctx.id("assessment_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let found = found.ok_or(Stop::Forward("no such assessment, which Python says"))?;
    projects::check(&ctx.pool, &found.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&found)
}
