//! The stored record of an item: nothing here is computed from other modules.

use oe_core::{
    Ctx, Money, Outcome, Principal, Reply, Stop, moment,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;

#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: usize,
    offset: usize,
    limit: usize,
}

fn page<T: Serialize>(items: Vec<T>) -> Outcome {
    let total = items.len();
    Reply::json(&Page { items, total, offset: 0, limit: total })
}

#[derive(Serialize)]
struct Flag {
    allowed: bool,
    reason: Option<&'static str>,
}

fn flag(reason: Option<&'static str>) -> Flag {
    Flag { allowed: reason.is_none(), reason }
}

#[derive(Serialize)]
struct Can {
    manage: Flag,
    add_item: Flag,
    save_scenario: Flag,
}

#[derive(Serialize)]
struct Capabilities {
    matrix_exists: bool,
    can: Can,
}

pub async fn capabilities(ctx: Ctx, user: Principal) -> Outcome {
    let matrix_exists: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_commitment_matrix WHERE project_id = $1)")
            .bind(ctx.project()?)
            .fetch_one(&ctx.pool)
            .await
            .map_err(failed)?;
    let edit = (!ctx.holds(&user, "commitment.edit")?).then_some("edit_required");
    let working = if matrix_exists { edit } else { Some("matrix_missing") };
    let manage = (!ctx.holds(&user, "commitment.manage")?).then_some("manage_required");
    let can = Can { manage: flag(manage), add_item: flag(working), save_scenario: flag(working) };
    Reply::json(&Capabilities { matrix_exists, can })
}

/// The item of the path, which must be one of the project's.
async fn item(ctx: &Ctx) -> Result<&str, Stop> {
    let id = ctx.id("item_id")?;
    let there: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_commitment_item WHERE project_id = $1 AND id = $2)")
            .bind(ctx.project()?)
            .bind(id)
            .fetch_one(&ctx.pool)
            .await
            .map_err(failed)?;
    if there { Ok(id) } else { Err(Stop::Forward("Python words the refusal")) }
}

#[derive(Serialize, FromRow)]
struct Release {
    id: Id,
    item_id: Id,
    attempt: i32,
    purpose: String,
    requested_amount: Money,
    currency: String,
    schedule_currency: String,
    amount_in_schedule_currency: Money,
    fx_rate_used: String,
    fx_rate_date: Option<String>,
    fx_source: String,
    evaluated_amount: Money,
    cumulative_after: Money,
    required_tier: Option<String>,
    escalate_outside: bool,
    external_approval_ref: String,
    schedule_source: String,
    schedule_id: String,
    schedule_version: i32,
    approval_instance_id: Option<Id>,
    outcome: String,
    requested_by: Option<Id>,
    decided_by: Option<Id>,
    on_behalf_of: Option<Id>,
    decided_at: Option<String>,
    snapshot: Stored<Record>,
    tranche_note: String,
    conditions: String,
    rationale: String,
    valid_until: Option<String>,
    created_at: String,
}

pub async fn releases(ctx: Ctx, _: Principal) -> Outcome {
    let item = item(&ctx).await?;
    let items: Vec<Release> = sqlx::query_as(concat!(
        "SELECT t.id, t.item_id, t.attempt, t.purpose, t.requested_amount, t.currency, t.schedule_currency, ",
        "t.amount_in_schedule_currency, t.fx_rate_used, t.fx_rate_date, t.fx_source, t.evaluated_amount, ",
        "t.cumulative_after, t.required_tier, t.escalate_outside, t.external_approval_ref, t.schedule_source, ",
        "t.schedule_id, t.schedule_version, t.approval_instance_id, t.outcome, t.requested_by, t.decided_by, ",
        "t.on_behalf_of, ",
        moment!("t.decided_at"),
        " AS decided_at, t.snapshot::text AS snapshot, t.tranche_note, t.conditions, t.rationale, ",
        "t.valid_until, ",
        moment!("t.created_at"),
        " AS created_at FROM oe_commitment_release t WHERE t.project_id = $1 AND t.item_id = $2 ",
        "ORDER BY t.attempt"
    ))
    .bind(ctx.project()?)
    .bind(item)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    page(items)
}

#[derive(Serialize, FromRow)]
struct Terms {
    id: Id,
    item_id: Id,
    scope: String,
    basis_code: Option<String>,
    basis_source: String,
    basis_version: Option<i32>,
    cancellation_schedule: Stored<Vec<Record>>,
    parameters: Stored<Record>,
    transferable: String,
    transfer_value_estimate: Option<Money>,
    salvage_value_estimate: Option<Money>,
    saved_cost_estimate: Option<Money>,
    other_charge_estimate: Option<Money>,
    progress_pct: Option<Money>,
    notice_days: Option<i32>,
    source_note: String,
    entered_by: Option<Id>,
    entered_at: Option<String>,
}

pub async fn abort_terms(ctx: Ctx, _: Principal) -> Outcome {
    let item = item(&ctx).await?;
    // Unordered, as Python reads them.
    let items: Vec<Terms> = sqlx::query_as(concat!(
        "SELECT t.id, t.item_id, t.scope, t.basis_code, t.basis_source, t.basis_version, ",
        "t.cancellation_schedule::text AS cancellation_schedule, t.parameters::text AS parameters, ",
        "t.transferable, t.transfer_value_estimate, t.salvage_value_estimate, t.saved_cost_estimate, ",
        "t.other_charge_estimate, t.progress_pct, t.notice_days, t.source_note, t.entered_by, ",
        moment!("t.entered_at"),
        " AS entered_at FROM oe_commitment_abort_terms t WHERE t.project_id = $1 AND t.item_id = $2"
    ))
    .bind(ctx.project()?)
    .bind(item)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    page(items)
}

#[derive(Serialize, FromRow)]
struct Scenario {
    id: Id,
    as_of: String,
    label: String,
    payload: Stored<Record>,
}

pub async fn scenarios(ctx: Ctx, _: Principal) -> Outcome {
    let items: Vec<Scenario> = sqlx::query_as(
        "SELECT id, as_of, label, payload::text AS payload FROM oe_commitment_scenario \
          WHERE project_id = $1 ORDER BY created_at DESC",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    page(items)
}
