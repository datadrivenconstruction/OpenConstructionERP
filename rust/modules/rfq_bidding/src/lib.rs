//! Deleting a draft request for quotation, or one of its lines. Every refusal is left to Python to
//! word.

use http::Method;
use oe_core::{Access, Change, Ctx, Events, History, Module, Principal, Reply, Rule, State, Stop, Written, projects};

const SILENT: (History, Events) = (History::Silent("Python keeps none"), Events::Silent("and publishes no event"));
const REASON: &str = "the handler checks the project of the request";

#[must_use]
pub fn module() -> Module {
    Module::new("rfq_bidding")
        .write(
            "delete_rfq",
            Method::DELETE,
            "/api/v1/rfq-bidding/{rfq_id}",
            Access::NoProject { permission: Some("rfq.delete"), reason: REASON },
            State::On,
            delete_rfq,
        )
        .write(
            "delete_rfq_line",
            Method::DELETE,
            "/api/v1/rfq-bidding/{rfq_id}/lines/{line_id}",
            Access::NoProject { permission: Some("rfq.update"), reason: REASON },
            State::On,
            delete_rfq_line,
        )
}

/// The id of the request in the path, locked, if the user may open its project and it is a draft.
async fn draft<'c>(ctx: &'c Ctx, user: &Principal, change: &mut Change) -> Result<&'c str, Stop> {
    let id = ctx.id("rfq_id")?;
    let row: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_rfq_rfq WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, status) = row.ok_or(Stop::Forward("no such request"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    if status == "draft" { Ok(id) } else { Err(Stop::Forward("a request that has gone out")) }
}

async fn delete_rfq(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = draft(&ctx, &user, &mut change).await?;
    // Its lines, bids and award go with it, by their foreign keys.
    sqlx::query("DELETE FROM oe_rfq_rfq WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

async fn delete_rfq_line(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = draft(&ctx, &user, &mut change).await?;
    let done = sqlx::query("DELETE FROM oe_rfq_line WHERE id = $1 AND rfq_id = $2")
        .bind(ctx.id("line_id")?)
        .bind(id)
        .execute(change.db())
        .await?;
    if done.rows_affected() == 0 {
        return Err(Stop::Forward("no such line on this request"));
    }
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}
