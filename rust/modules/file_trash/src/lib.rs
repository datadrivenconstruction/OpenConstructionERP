//! Forgetting one entry of the file trash, confirmed by its token. Every refusal is left to Python
//! to word. The routes that touch stored files stay in Python.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Written,
    body::stripped, projects,
};

#[must_use]
pub fn module() -> Module {
    let entry = Access::NoProject {
        permission: Some("file_trash.purge"),
        reason: "the handler checks the project of the entry",
    };
    Module::new("file_trash").write_body(
        "purge_trash",
        Method::DELETE,
        "/api/v1/file-trash/{trash_id}",
        entry,
        State::On,
        purge_trash,
    )
}

struct Confirm {
    token: String,
}

impl Input for Confirm {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { token: fields.get("confirm_token", stripped(1, 64))?.required()? })
    }
}

async fn purge_trash(ctx: Ctx, user: Principal, confirm: Confirm, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("trash_id")?;
    let row: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, restore_token FROM oe_file_trash WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, token) = row.ok_or(Stop::Forward("no such entry"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if token != confirm.token {
        return Err(Stop::Forward("another token"));
    }
    sqlx::query("DELETE FROM oe_file_trash WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), History::Silent("Python keeps none"), Events::Silent("and publishes no event")))
}
