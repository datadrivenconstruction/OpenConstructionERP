//! Removal of a change entry and of an impact line.
//!
//! Python keeps no history of these and publishes no event. Every refusal is left to Python. The
//! writes that run the rules of the module stay there too.

use oe_core::{
    Change, Ctx, Events, History, Principal, Reply, Rule, Stop, Written, projects,
    stored::{Id, failed},
};

const MISSING: Stop = Stop::Forward("Python words this refusal");

fn done(change: Change) -> Written {
    change.done(
        Reply::nothing(),
        History::Silent("Python logs no activity for these"),
        Events::Silent("and publishes no event"),
    )
}

/// The entry in the path, locked, of a project the caller can reach. Returns its status.
async fn entry(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, String), Stop> {
    let entry_id = ctx.id("entry_id")?.to_owned();
    let found: Option<(Id, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_moc_entry WHERE id = $1 FOR UPDATE")
            .bind(&entry_id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let (project, status) = found.ok_or(MISSING)?;
    projects::check(&ctx.pool, &project.0, user, Rule::Shared).await.map_err(|_| MISSING)?;
    Ok((entry_id, status))
}

pub(crate) async fn delete_moc_entry(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (entry_id, status) = entry(&ctx, &user, &mut change).await?;
    if status != "proposed" {
        return Err(MISSING);
    }
    sqlx::query("DELETE FROM oe_moc_impact WHERE moc_entry_id = $1").bind(&entry_id).execute(change.db()).await?;
    sqlx::query("DELETE FROM oe_moc_entry WHERE id = $1").bind(&entry_id).execute(change.db()).await?;
    Ok(done(change))
}

pub(crate) async fn delete_moc_impact(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (entry_id, _) = entry(&ctx, &user, &mut change).await?;
    let gone = sqlx::query("DELETE FROM oe_moc_impact WHERE id = $1 AND moc_entry_id = $2")
        .bind(ctx.id("impact_id")?)
        .bind(&entry_id)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(MISSING);
    }
    Ok(done(change))
}
