//! Who and what was on site: the logs under one report, in the order the database keeps them.

use oe_core::{
    Ctx, Outcome, Principal, Reply, moment,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;

use crate::check;

/// Unlike the other records, the logs show the extra fields under the name `metadata_`.
#[derive(Serialize, sqlx::FromRow)]
struct Workers {
    id: Id,
    field_report_id: Id,
    worker_type: String,
    company: Option<String>,
    headcount: i32,
    hours_worked: String,
    overtime_hours: String,
    wbs_id: Option<String>,
    cost_category: Option<String>,
    metadata_: Stored<Record>,
    created_at: String,
    updated_at: String,
}

const WORKERS: &str = concat!(
    "SELECT id, field_report_id, worker_type, company, headcount, hours_worked, overtime_hours, wbs_id, ",
    "cost_category, metadata::text AS metadata_, ",
    moment!("created_at"),
    " AS created_at, ",
    moment!("updated_at"),
    " AS updated_at FROM oe_fieldreports_workforce WHERE field_report_id = $1",
);

pub async fn workforce(ctx: Ctx, user: Principal) -> Outcome {
    let report = ctx.id("report_id")?;
    check(&ctx.pool, report, &user).await?;
    let rows: Vec<Workers> = sqlx::query_as(WORKERS).bind(report).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

#[derive(Serialize, sqlx::FromRow)]
struct Machines {
    id: Id,
    field_report_id: Id,
    equipment_description: String,
    equipment_type: Option<String>,
    hours_operational: String,
    hours_standby: String,
    hours_breakdown: String,
    operator_name: Option<String>,
    metadata_: Stored<Record>,
    created_at: String,
    updated_at: String,
}

const MACHINES: &str = concat!(
    "SELECT id, field_report_id, equipment_description, equipment_type, hours_operational, hours_standby, ",
    "hours_breakdown, operator_name, metadata::text AS metadata_, ",
    moment!("created_at"),
    " AS created_at, ",
    moment!("updated_at"),
    " AS updated_at FROM oe_fieldreports_equipment WHERE field_report_id = $1",
);

pub async fn equipment(ctx: Ctx, user: Principal) -> Outcome {
    let report = ctx.id("report_id")?;
    check(&ctx.pool, report, &user).await?;
    let rows: Vec<Machines> = sqlx::query_as(MACHINES).bind(report).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}
