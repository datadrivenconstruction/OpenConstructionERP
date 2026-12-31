//! Who and what was on site: the logs under one report, in the order the database keeps them.

use oe_core::{
    Ctx, Outcome, Principal, Reply,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;

use crate::check;

/// Unlike the other records, the logs show the extra fields under the name `metadata_`.
#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Workers {
    pub id: Id,
    pub field_report_id: Id,
    pub worker_type: String,
    pub company: Option<String>,
    pub headcount: i32,
    pub hours_worked: String,
    pub overtime_hours: String,
    pub wbs_id: Option<String>,
    pub cost_category: Option<String>,
    pub metadata_: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! workers {
    ($where:literal) => {
        concat!(
            "SELECT id, field_report_id, worker_type, company, headcount, hours_worked, overtime_hours, wbs_id, ",
            "cost_category, metadata::text AS metadata_, ",
            oe_core::moment!("created_at"),
            " AS created_at, ",
            oe_core::moment!("updated_at"),
            " AS updated_at FROM oe_fieldreports_workforce WHERE ",
            $where
        )
    };
}
pub(crate) use workers;

pub async fn workforce(ctx: Ctx, user: Principal) -> Outcome {
    let report = ctx.id("report_id")?;
    check(&ctx.pool, report, &user).await?;
    let rows: Vec<Workers> =
        sqlx::query_as(workers!("field_report_id = $1")).bind(report).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Machines {
    pub id: Id,
    pub field_report_id: Id,
    pub equipment_description: String,
    equipment_type: Option<String>,
    pub hours_operational: String,
    pub hours_standby: String,
    pub hours_breakdown: String,
    operator_name: Option<String>,
    metadata_: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! machines {
    ($where:literal) => {
        concat!(
            "SELECT id, field_report_id, equipment_description, equipment_type, hours_operational, hours_standby, ",
            "hours_breakdown, operator_name, metadata::text AS metadata_, ",
            oe_core::moment!("created_at"),
            " AS created_at, ",
            oe_core::moment!("updated_at"),
            " AS updated_at FROM oe_fieldreports_equipment WHERE ",
            $where
        )
    };
}
pub(crate) use machines;

pub async fn equipment(ctx: Ctx, user: Principal) -> Outcome {
    let report = ctx.id("report_id")?;
    check(&ctx.pool, report, &user).await?;
    let rows: Vec<Machines> =
        sqlx::query_as(machines!("field_report_id = $1")).bind(report).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}
