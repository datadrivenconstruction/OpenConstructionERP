//! Removing phone logs. What Python refuses is left to Python, which words the refusal.

use http::Method;
use oe_core::{Access, Change, Ctx, Events, History, Module, Principal, Reply, Rule, State, Stop, Written, projects};

const REFUSED: Stop = Stop::Forward("Python words this refusal");

pub(crate) fn routes(module: Module) -> Module {
    let of = Access::NoProject {
        permission: Some("phonelog.delete"),
        reason: "the handler checks the project of the record",
    };
    module.write("delete_phone_log", Method::DELETE, "/api/v1/phonelog/{phone_log_id}", of, State::On, delete)
}

async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("phone_log_id")?;
    let found: Option<(String, Option<String>)> =
        sqlx::query_as("SELECT project_id, audio_storage_key FROM oe_phonelog_phone_log WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, recording) = found.ok_or(REFUSED)?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if recording.is_some_and(|key| !key.is_empty()) {
        return Err(Stop::Forward("a recording, which Python removes from storage"));
    }
    sqlx::query("DELETE FROM oe_phonelog_phone_log WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("Python keeps no history of this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("nor does it publish an event")))
}
