//! Removing the overrides of letters. What Python refuses is left to Python, which words the refusal.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, History, Module, Principal, Reply, Rule, State, Stop, Written, ask, projects,
};

const REFUSED: Stop = Stop::Forward("Python words this refusal");

pub(crate) fn routes(module: Module) -> Module {
    let of = Access::NoProject {
        permission: Some("letter_templates.edit"),
        reason: "a letter belongs to no project, and the handler checks the one that is asked for",
    };
    module.write("reset_template", Method::DELETE, "/api/v1/letter-templates/{key}", of, State::On, delete)
}

async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let language = ask::required(ctx.query("language"))?;
    let project = ask::id(&ctx, "project_id")?;
    if let Some(project) = project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let removed = sqlx::query(
        "DELETE FROM oe_letter_templates_override WHERE template_key = $1 AND language = $2 \
         AND project_id IS NOT DISTINCT FROM $3",
    )
    .bind(ctx.word("key")?)
    .bind(language)
    .bind(project)
    .execute(change.db())
    .await?;
    // With nothing stored under these very words, Python decides what the key and the language mean.
    if removed.rows_affected() == 0 {
        return Err(REFUSED);
    }
    let history = History::Silent("Python keeps no history of this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("nor does it publish an event")))
}
