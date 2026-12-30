//! Removing surfaces. What Python refuses is left to Python, which words the refusal.

use http::Method;
use oe_core::{Access, Change, Ctx, Events, History, Module, Principal, Reply, Rule, State, Stop, Written, projects};

const REFUSED: Stop = Stop::Forward("Python words this refusal");

pub(crate) fn routes(module: Module) -> Module {
    let of =
        Access::NoProject { permission: Some("survey.write"), reason: "the handler checks the project of the record" };
    module.write(
        "delete_surface",
        Method::DELETE,
        "/api/v1/surfaces-volumes/surfaces/{surface_id}",
        of,
        State::On,
        delete,
    )
}

async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("surface_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_survey_surface WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    projects::check(&ctx.pool, &project.ok_or(REFUSED)?, &user, Rule::Shared).await?;
    let used: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_survey_volume WHERE (base_surface_id = $1 OR compare_surface_id = $1) \
         AND status <> 'draft')",
    )
    .bind(id)
    .fetch_one(change.db())
    .await?;
    if used {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_survey_surface WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("Python keeps no history of this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("nor does it publish an event")))
}
