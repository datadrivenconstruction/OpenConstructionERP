//! Removing a rate of a project. Bill lines keep their price and the link in their metadata.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, History, Module, Principal, Reply, Rule, State, Stop, Written, projects,
    stored::failed,
};

pub fn declare(module: Module) -> Module {
    let of_item = Access::NoProject {
        permission: Some("project_catalogue.write"),
        reason: "the handler checks the project of the rate",
    };
    module.write(
        "delete_item",
        Method::DELETE,
        "/api/v1/project-catalogue/items/{item_id}",
        of_item,
        State::On,
        delete_item,
    )
}

async fn delete_item(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("item_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_project_catalogue_item WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let project = project.ok_or(Stop::Forward("Python words this refusal"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_project_catalogue_item WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("a removed rate has no history");
    Ok(change.done(Reply::nothing(), history, Events::Silent("and publishes no event")))
}
