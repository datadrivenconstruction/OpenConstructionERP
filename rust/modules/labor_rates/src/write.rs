//! Removing a saved crew. Python keeps no history of it and publishes no event.

use oe_core::{Change, Ctx, Events, History, Principal, Reply, Stop, Written};

/// An administrator removes the crew, everyone else their own rows of it. Python answers 204 also
/// when there was nothing to remove.
pub async fn delete_crew(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    sqlx::query("DELETE FROM oe_labor_rates_crew_member WHERE crew_id = $1 AND ($3::bool OR owner_id = $2)")
        .bind(ctx.id("crew_id")?)
        .bind(&user.id)
        .bind(user.is_admin())
        .execute(change.db())
        .await?;
    let silent = (History::Silent("crews have no history"), Events::Silent("and publish no event"));
    Ok(change.done(Reply::nothing(), silent.0, silent.1))
}
