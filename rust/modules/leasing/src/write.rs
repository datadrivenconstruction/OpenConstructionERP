//! Removing a draft lease. Its events, schedule and document links go with it by the foreign keys.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, History, Module, Principal, Refusal, Reply, Rule, State, Stop, Written, projects,
    stored::failed,
};

pub fn declare(module: Module) -> Module {
    let by_id =
        Access::NoProject { permission: Some("leasing.delete"), reason: "the handler checks the project of the lease" };
    module.write("delete_lease", Method::DELETE, "/api/v1/leasing/{lease_id}", by_id, State::On, delete_lease)
}

async fn delete_lease(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("lease_id")?;
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_leasing_lease WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let (project, status) = found.ok_or(Stop::Forward("Python words this refusal"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status != "draft" {
        return Err(Refusal::new(StatusCode::CONFLICT, "Only a draft lease can be deleted").into());
    }
    sqlx::query("DELETE FROM oe_leasing_lease WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("a removed draft has no history");
    Ok(change.done(Reply::empty(), history, Events::Silent("and publishes no event")))
}
