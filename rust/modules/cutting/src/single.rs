//! One job with its pieces and stock, and one plan with its layout.

use oe_core::{
    Ctx, Money, Outcome, Principal, Reply, Rule, Stop, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::{FromRow, PgConnection};

#[derive(Serialize, FromRow)]
struct Job {
    id: Id,
    project_id: Id,
    name: String,
    kind: String,
    material: String,
    kerf_mm: Money,
    trim_mm: Money,
    min_offcut_mm: Money,
    yield_threshold_pct: Money,
    unit_mass_kg: Option<Money>,
    currency: String,
    source_type: String,
    source_ref: Option<String>,
    boq_position_id: Option<Id>,
    procurement_req_item_id: Option<Id>,
    status: String,
    notes: Option<String>,
    created_by: Option<String>,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    pieces: Vec<Piece>,
    #[sqlx(skip)]
    stocks: Vec<Stock>,
}

#[derive(Serialize, FromRow)]
struct Piece {
    id: Id,
    #[sqlx(rename = "ref")]
    r#ref: String,
    label: String,
    length_mm: Money,
    width_mm: Option<Money>,
    quantity: i32,
    rotatable: bool,
    source_ref: Option<String>,
}

#[derive(Serialize, FromRow)]
struct Stock {
    id: Id,
    #[sqlx(rename = "ref")]
    r#ref: String,
    label: String,
    length_mm: Money,
    width_mm: Option<Money>,
    unit_cost: Money,
    available: Option<i32>,
    is_offcut: bool,
    inventory_item_id: Option<Id>,
}

const JOB: &str = concat!(
    "SELECT t.id, t.project_id, t.name, t.kind, t.material, t.kerf_mm, t.trim_mm, t.min_offcut_mm, \
     t.yield_threshold_pct, t.unit_mass_kg, t.currency, t.source_type, t.source_ref, t.boq_position_id, \
     t.procurement_req_item_id, t.status, t.notes, t.created_by, ",
    moment!("t.created_at"),
    " AS created_at, ",
    moment!("t.updated_at"),
    " AS updated_at FROM oe_cutting_job t WHERE t.id = $1"
);
const PIECES: &str = "SELECT id, ref, label, length_mm, width_mm, quantity, rotatable, source_ref FROM oe_cutting_piece \
      WHERE job_id = $1 ORDER BY sort_order";
const STOCKS: &str = "SELECT id, ref, label, length_mm, width_mm, unit_cost, available, is_offcut, inventory_item_id \
       FROM oe_cutting_stock WHERE job_id = $1 ORDER BY sort_order";

pub async fn job(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("job_id")?;
    let row: Option<Job> = sqlx::query_as(JOB).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let mut job = row.ok_or(Stop::Forward("no such cutting job"))?;
    projects::check(&ctx.pool, &job.project_id.0, &user, Rule::Shared).await?;
    job.pieces = sqlx::query_as(PIECES).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    job.stocks = sqlx::query_as(STOCKS).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&job)
}

/// The job as it is inside the transaction of a write.
pub(crate) async fn written(db: &mut PgConnection, id: &str) -> Result<Reply, Stop> {
    let mut job: Job = sqlx::query_as(JOB).bind(id).fetch_one(&mut *db).await.map_err(failed)?;
    job.pieces = sqlx::query_as(PIECES).bind(id).fetch_all(&mut *db).await.map_err(failed)?;
    job.stocks = sqlx::query_as(STOCKS).bind(id).fetch_all(&mut *db).await.map_err(failed)?;
    Reply::json(&job)
}

#[derive(Serialize, FromRow)]
struct Plan {
    id: Id,
    job_id: Id,
    project_id: Id,
    kind: String,
    algorithm: String,
    stock_count: i32,
    pieces_placed: i32,
    pieces_unplaced: i32,
    stock_total: Money,
    pieces_total: Money,
    offcut_total: Money,
    scrap_total: Money,
    yield_pct: Money,
    waste_pct: Money,
    cost: Money,
    currency: String,
    exact: bool,
    proven_optimal: bool,
    elapsed_ms: i32,
    layout: Stored<Record>,
    stock_usage: Stored<Vec<Record>>,
    offcuts: Stored<Vec<Record>>,
    unplaced: Stored<Vec<Record>>,
    validation: Stored<Record>,
    settings: Stored<Record>,
    inventory_synced_at: Option<String>,
    applied_at: Option<String>,
    created_by: Option<String>,
    created_at: String,
}

pub async fn plan(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Plan> = sqlx::query_as(concat!(
        "SELECT t.id, t.job_id, t.project_id, t.kind, t.algorithm, t.stock_count, t.pieces_placed, \
         t.pieces_unplaced, t.stock_total, t.pieces_total, t.offcut_total, t.scrap_total, t.yield_pct, \
         t.waste_pct, t.cost, t.currency, t.exact, t.proven_optimal, t.elapsed_ms, t.layout::text AS layout, \
         t.stock_usage::text AS stock_usage, t.offcuts::text AS offcuts, t.unplaced::text AS unplaced, \
         t.validation::text AS validation, t.settings::text AS settings, ",
        moment!("t.inventory_synced_at"),
        " AS inventory_synced_at, ",
        moment!("t.applied_at"),
        " AS applied_at, t.created_by, ",
        moment!("t.created_at"),
        " AS created_at FROM oe_cutting_plan t WHERE t.id = $1"
    ))
    .bind(ctx.id("plan_id")?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let plan = row.ok_or(Stop::Forward("no such cutting plan"))?;
    projects::check(&ctx.pool, &plan.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&plan)
}
