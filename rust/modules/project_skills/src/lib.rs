//! Project skills: one skill and its history. What asks the registry of providers stays in Python.

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, Stop, projects, stored::failed};

mod generated;

use generated::{SkillOut, SkillVersionListResponse, SkillVersionOut, SkillVersions, skill_out, skill_version_out};

#[must_use]
pub fn module() -> Module {
    generated::declare(Module::new("project_skills")).shipped(
        "list_presets",
        "/api/v1/project-skills/presets",
        Access::Permission("project_skills.read"),
    )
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
