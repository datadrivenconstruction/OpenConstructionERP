//! Authority submissions: a profile and the submissions of a project. Listing the profiles writes the
//! built-in ones and stays in Python. Of the changes, everything on a submission is here.

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, projects, stored::failed};

mod generated;
mod render;
mod write;

use generated::{
    ListSubmissions, SubmissionProfileResponse, SubmissionResponse, submission_profile_response, submission_response,
};

#[must_use]
pub fn module() -> Module {
    let read = "authority_submission.read";
    let module = generated::declare(Module::new("authority_submission"))
        .get("get_meta", "/api/v1/authority-submission/meta", Access::Permission(read), State::On, render::meta)
        .get(
            "render_submission",
            "/api/v1/authority-submission/submissions/{submission_id}/render",
            Access::NoProject { permission: Some(read), reason: "the handler checks the project of the record" },
            State::On,
            render::read,
        );
    write::routes(module)
}

async fn get_profile(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<SubmissionProfileResponse> = sqlx::query_as(concat!(
        "SELECT ",
        submission_profile_response!(),
        "FROM oe_authority_submission_profile t WHERE t.id = $1"
    ))
    .bind(ctx.id("profile_id")?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such profile"))?)
}

async fn list_submissions(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListSubmissions::read(&ctx)?;
    let rows: Vec<SubmissionResponse> = sqlx::query_as(concat!(
        "SELECT ",
        submission_response!(),
        "FROM oe_authority_submission_submission t WHERE t.project_id = $1 \
         AND ($2::text IS NULL OR t.status = $2) AND ($3::text IS NULL OR t.profile_id = $3) \
         ORDER BY t.created_at DESC, t.id"
    ))
    .bind(ctx.project()?)
    .bind(asked.status)
    .bind(asked.profile_id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_submission(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<SubmissionResponse> = sqlx::query_as(concat!(
        "SELECT ",
        submission_response!(),
        "FROM oe_authority_submission_submission t WHERE t.id = $1"
    ))
    .bind(ctx.id("submission_id")?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such submission"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}
