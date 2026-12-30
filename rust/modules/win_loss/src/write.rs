//! Removing bid outcomes. What Python refuses is left to Python, which words the refusal.

use http::Method;
use oe_core::{Access, Change, Ctx, Events, History, Module, Principal, Reply, Rule, State, Stop, Written, projects};

const REFUSED: Stop = Stop::Forward("Python words this refusal");

pub(crate) fn routes(module: Module) -> Module {
    let of = Access::NoProject {
        permission: Some("win_loss.delete"),
        reason: "the handler checks the project of the record",
    };
    module.write("delete_entry", Method::DELETE, "/api/v1/win-loss/{entry_id}", of, State::On, delete)
}

async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("entry_id")?;
    let found: Option<(Option<String>, Option<String>)> =
        sqlx::query_as("SELECT project_id, solicitation_id FROM oe_win_loss_entry WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, solicitation) = found.ok_or(REFUSED)?;
    if let Some(project) = project {
        projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    }
    if solicitation.is_some() {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_win_loss_entry WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("Python keeps no history of this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("nor does it publish an event")))
}
