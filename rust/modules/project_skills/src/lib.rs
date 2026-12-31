//! Project skills: one skill and its history. What asks the registry of providers stays in Python.

use http::Method;
use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, projects, stored::failed};

mod context;
mod generated;

use generated::{SkillOut, SkillVersionListResponse, SkillVersionOut, SkillVersions, skill_out, skill_version_out};

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("project_skills.read"), rule: Rule::Shared };
    let permission = Some("project_skills.write");
    let in_project = Access::ProjectInBody { permission, rule: Rule::Shared };
    let skill = Access::NoProject { permission, reason: "the handler checks the project of the skill" };
    let path = "/api/v1/project-skills/{skill_id}";
    generated::declare(Module::new("project_skills"))
        .shipped("list_presets", "/api/v1/project-skills/presets", Access::Permission("project_skills.read"))
        .get("preview_context", "/api/v1/project-skills/context", of_project, State::On, context::read)
        .reading(|ctx| context::Asked::read(ctx).map(drop))
        .write_body("create_skill", Method::POST, "/api/v1/project-skills/", in_project, State::On, write::create_skill)
        .write_body("update_skill", Method::PATCH, path, skill, State::On, write::update_skill)
        .write("delete_skill", Method::DELETE, path, skill, State::On, write::delete_skill)
}

async fn in_reach(ctx: &Ctx, user: &Principal) -> Result<SkillOut, Stop> {
    let row: Option<SkillOut> =
        sqlx::query_as(concat!("SELECT ", skill_out!(), "FROM oe_project_skills_skill t WHERE t.id = $1"))
            .bind(ctx.id("skill_id")?)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such skill"))?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    Ok(row)
}

async fn get_skill(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&in_reach(&ctx, &user).await?)
}

async fn skill_versions(ctx: Ctx, user: Principal) -> Outcome {
    let asked = SkillVersions::read(&ctx)?;
    let skill = in_reach(&ctx, &user).await?;
    let items: Vec<SkillVersionOut> = sqlx::query_as(concat!(
        "SELECT ",
        skill_version_out!(),
        "FROM oe_project_skills_version t WHERE t.skill_id = $1 ORDER BY t.version DESC, t.id LIMIT $2 OFFSET $3"
    ))
    .bind(&skill.id.0)
    .bind(asked.limit)
    .bind(asked.offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_project_skills_version WHERE skill_id = $1")
        .bind(&skill.id.0)
        .fetch_one(&ctx.pool)
        .await?;
    Reply::json(&SkillVersionListResponse { items, total, offset: asked.offset, limit: asked.limit })
}

// Last, so that the macros above are in scope.
mod write;
