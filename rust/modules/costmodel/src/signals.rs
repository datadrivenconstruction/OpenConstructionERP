//! Removals that Python announces on its event bus. Here the event goes to the outbox in the
//! transaction of the removal.

use http::StatusCode;
use oe_core::{Change, Ctx, Event, Events, History, Principal, Refusal, Reply, Rule, Stop, Written, projects};
use serde_json::{Value, json};

fn missing(detail: &'static str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, detail).into()
}

/// The project of the row `id`, which stays locked until the change is committed.
async fn locked(change: &mut Change, sql: &'static str, id: &str, absent: &'static str) -> Result<String, Stop> {
    let found: Option<String> = sqlx::query_scalar(sql).bind(id).fetch_optional(change.db()).await?;
    found.ok_or_else(|| missing(absent))
}

async fn remove(change: &mut Change, sql: &'static str, id: &str) -> Result<(), Stop> {
    sqlx::query(sql).bind(id).execute(change.db()).await?;
    Ok(())
}

fn gone(change: Change, name: &'static str, object: String, data: Value) -> Written {
    let event = Event { name, source_module: "oe_costmodel", object, data };
    let history = History::Silent("Python logs no activity for the cost model");
    change.done(Reply::nothing(), history, Events::Send(vec![event]))
}

pub(crate) async fn delete_budget_line(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("line_id")?.to_owned();
    let of = "SELECT project_id FROM oe_costmodel_budget_line WHERE id = $1 FOR UPDATE";
    let project = locked(&mut change, of, &id, "Budget line not found").await?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    remove(&mut change, "DELETE FROM oe_costmodel_budget_line WHERE id = $1", &id).await?;
    let data = json!({"line_id": id, "project_id": project});
    Ok(gone(change, "costmodel.budget_line.deleted", format!("budget_line:{id}"), data))
}

pub(crate) async fn delete_snapshot(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("snapshot_id")?.to_owned();
    let (of, period): (String, String) =
        sqlx::query_as("SELECT project_id, period FROM oe_costmodel_snapshot WHERE id = $1 FOR UPDATE")
            .bind(&id)
            .fetch_optional(change.db())
            .await?
            .ok_or_else(|| missing("Snapshot not found"))?;
    if of != project {
        return Err(missing("Snapshot not found"));
    }
    remove(&mut change, "DELETE FROM oe_costmodel_snapshot WHERE id = $1", &id).await?;
    let data = json!({"snapshot_id": id, "project_id": of, "period": period});
    Ok(gone(change, "costmodel.snapshot.deleted", format!("snapshot:{id}"), data))
}

pub(crate) async fn delete_control_account(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("account_id")?.to_owned();
    let of = "SELECT project_id FROM oe_costmodel_control_account WHERE id = $1 FOR UPDATE";
    let project = locked(&mut change, of, &id, "Control account not found").await?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let lines: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_costmodel_cost_line WHERE control_account_id = $1")
        .bind(&id)
        .fetch_one(change.db())
        .await?;
    if lines > 0 {
        let detail =
            format!("Control account is referenced by {lines} cost line(s). Reassign or delete those lines first.");
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    remove(&mut change, "DELETE FROM oe_costmodel_control_account WHERE id = $1", &id).await?;
    let data = json!({"account_id": id, "project_id": project});
    Ok(gone(change, "costmodel.spine.account_deleted", format!("control_account:{id}"), data))
}

/// Whether anything downstream points at a cost line.
const LINKED: &str = "SELECT EXISTS (SELECT 1 FROM oe_costmodel_budget_line WHERE cost_line_id = $1) \
    OR EXISTS (SELECT 1 FROM oe_costmodel_position_allocation WHERE cost_line_id = $1) \
    OR EXISTS (SELECT 1 FROM oe_boq_position WHERE cost_line_id = $1) \
    OR EXISTS (SELECT 1 FROM oe_procurement_po_item WHERE cost_line_id = $1) \
    OR EXISTS (SELECT 1 FROM oe_procurement_req_item WHERE cost_line_id = $1) \
    OR EXISTS (SELECT 1 FROM oe_contracts_contract_line WHERE cost_line_id = $1)";

pub(crate) async fn delete_cost_line(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("line_id")?.to_owned();
    let of = "SELECT project_id FROM oe_costmodel_cost_line WHERE id = $1 FOR UPDATE";
    let project = locked(&mut change, of, &id, "Cost line not found").await?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let linked: bool = sqlx::query_scalar(LINKED).bind(&id).fetch_one(change.db()).await?;
    if linked {
        // Python says how many of each.
        return Err(Stop::Forward("a cost line that is still linked"));
    }
    remove(&mut change, "DELETE FROM oe_costmodel_cost_line WHERE id = $1", &id).await?;
    let data = json!({"cost_line_id": id, "project_id": project});
    Ok(gone(change, "costmodel.spine.cost_line_deleted", format!("cost_line:{id}"), data))
}

/// A frozen forecast stays. Python announces nothing for this one.
pub(crate) async fn delete_cost_control_snapshot(
    ctx: Ctx,
    user: Principal,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("snapshot_id")?.to_owned();
    let (project, state): (String, String) =
        sqlx::query_as("SELECT project_id, status FROM oe_costmodel_forecast_snapshot WHERE id = $1 FOR UPDATE")
            .bind(&id)
            .fetch_optional(change.db())
            .await?
            .ok_or_else(|| missing("Snapshot not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if state != "draft" {
        return Err(Stop::Forward("a frozen snapshot"));
    }
    remove(&mut change, "DELETE FROM oe_costmodel_forecast_snapshot WHERE id = $1", &id).await?;
    let history = History::Silent("Python logs no activity for the cost model");
    Ok(change.done(Reply::nothing(), history, Events::Silent("and publishes no event")))
}
