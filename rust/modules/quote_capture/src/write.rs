//! Removing quotes. What Python refuses is left to Python, which words the refusal.

use http::Method;
use oe_core::{Access, Change, Ctx, Events, History, Module, Principal, Reply, Rule, State, Stop, Written, projects};

const REFUSED: Stop = Stop::Forward("Python words this refusal");

pub(crate) fn routes(module: Module) -> Module {
    let of = Access::NoProject {
        permission: Some("quote_capture.write"),
        reason: "the handler checks the project of the record",
    };
    module.write("delete_quote", Method::DELETE, "/api/v1/quote-capture/quotes/{quote_id}", of, State::On, delete)
}

async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("quote_id")?;
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_quote_capture_quote WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, status) = found.ok_or(REFUSED)?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status == "confirmed" {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_quote_capture_quote WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("Python keeps no history of this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("nor does it publish an event")))
}
