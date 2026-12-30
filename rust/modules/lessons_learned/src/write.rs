//! Removing lessons. What Python refuses is left to Python, which words the refusal.

use http::Method;
use oe_core::{Access, Change, Ctx, Events, History, Module, Principal, Reply, Rule, State, Stop, Written, projects};

const REFUSED: Stop = Stop::Forward("Python words this refusal");

pub(crate) fn routes(module: Module) -> Module {
    let of = Access::NoProject {
        permission: Some("lessons_learned.delete"),
        reason: "the handler checks the project of the record",
    };
    module.write("delete_lesson", Method::DELETE, "/api/v1/lessons-learned/{lesson_id}", of, State::On, delete)
}

async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("lesson_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_lessons_learned_lesson WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    projects::check(&ctx.pool, &project.ok_or(REFUSED)?, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_lessons_learned_lesson WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("Python keeps no history of this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("nor does it publish an event")))
}
