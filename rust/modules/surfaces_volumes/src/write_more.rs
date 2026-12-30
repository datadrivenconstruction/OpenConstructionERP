//! Removing a calculation that is still a draft. What Python refuses is left to Python, which words
//! the refusal.

use http::Method;
use oe_core::{Access, Change, Ctx, Events, History, Module, Principal, Reply, Rule, State, Stop, Written, projects};

const REFUSED: Stop = Stop::Forward("Python words this refusal");

pub(crate) fn routes(module: Module) -> Module {
    let of =
        Access::NoProject { permission: Some("survey.write"), reason: "the handler checks the project of the record" };
    module.write(
        "delete_volume",
        Method::DELETE,
        "/api/v1/surfaces-volumes/volumes/{volume_id}",
        of,
        State::On,
        delete_volume,
    )
}

/// The history rows of the calculation go with it, by the foreign key.
async fn delete_volume(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("volume_id")?;
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_survey_volume WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, status) = found.ok_or(REFUSED)?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status != "draft" {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_survey_volume WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("Python keeps no history of this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("nor does it publish an event")))
}
