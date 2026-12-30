//! Removing a comment from a markup. Its author may, and so may the owner of the project. No history
//! is kept and no event published. Refusals are Python's to word.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, History, Module, Principal, Reply, Rule, State, Stop, Written, projects,
};

const MISSING: Stop = Stop::Forward("Python words this refusal");

pub(crate) fn routes(module: Module) -> Module {
    module.write(
        "delete_markup_comment",
        Method::DELETE,
        "/api/v1/markups/{markup_id}/comments/{comment_id}/",
        Access::NoProject { permission: None, reason: "the project is that of the markup" },
        State::On,
        delete_markup_comment,
    )
}

async fn delete_markup_comment(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (markup, comment) = (ctx.id("markup_id")?, ctx.id("comment_id")?);
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_markups_markup WHERE id = $1")
        .bind(markup)
        .fetch_optional(change.db())
        .await?;
    let project = project.ok_or(MISSING)?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let author: Option<String> =
        sqlx::query_scalar("SELECT user_id FROM oe_markups_comment WHERE id = $1 AND markup_id = $2 FOR UPDATE")
            .bind(comment)
            .bind(markup)
            .fetch_optional(change.db())
            .await?;
    let author = author.ok_or(MISSING)?;
    if author != user.id {
        let owns: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_projects_project WHERE id = $1 AND owner_id = $2)")
                .bind(&project)
                .bind(&user.id)
                .fetch_one(change.db())
                .await?;
        if !owns {
            return Err(MISSING);
        }
    }
    sqlx::query("DELETE FROM oe_markups_comment WHERE id = $1").bind(comment).execute(change.db()).await?;
    let history = History::Silent("a removed comment keeps no history");
    Ok(change.done(Reply::nothing(), history, Events::Silent("and publishes no event")))
}
