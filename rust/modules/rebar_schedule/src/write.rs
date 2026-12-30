//! Deleting a bar mark or a member. Python keeps no history of either and publishes no event.

use http::StatusCode;
use oe_core::{Change, Ctx, Events, History, Principal, Refusal, Reply, Rule, Stop, Written, projects};

const SILENT: (History, Events) =
    (History::Silent("bar schedules have no history"), Events::Silent("and publish no event"));

pub async fn bar(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("entry_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id::text FROM oe_rebar_bbs_entry WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let Some(project) = project else {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Bar mark not found").into());
    };
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_rebar_bbs_entry WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::empty(), SILENT.0, SILENT.1))
}

pub async fn member(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("member_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id::text FROM oe_rebar_member WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    // Python words the refusal in the language of the reader.
    let project = project.ok_or(Stop::Forward("no such member"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    // Its bar marks stay, without a member.
    sqlx::query("UPDATE oe_rebar_bbs_entry SET member_id = NULL, updated_at = clock_timestamp() WHERE member_id = $1")
        .bind(id)
        .execute(change.db())
        .await?;
    sqlx::query("DELETE FROM oe_rebar_member WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::empty(), SILENT.0, SILENT.1))
}
