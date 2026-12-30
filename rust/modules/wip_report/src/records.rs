//! The answers of Python's schemas and the columns they come from.

use oe_core::{
    Money,
    stored::{Id, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct WipPeriodResponse {
    pub currency: String,
    pub original_contract_value: Money,
    pub approved_changes: Money,
    pub contract_value: Money,
    pub estimated_cost: Money,
    pub cost_to_date: Money,
    pub percent_complete: Money,
    pub earned_revenue: Money,
    pub billed_to_date: Money,
    pub over_billing: Money,
    pub under_billing: Money,
    pub projected_gross_profit: Money,
    pub previous_gross_profit: Option<Money>,
    pub fade: Option<Money>,
    pub backlog: Money,
    pub loss_job: bool,
    pub flags: Stored<Vec<String>>,
    pub id: Id,
    pub project_id: Id,
    pub period: String,
    pub as_of: String,
    pub notes: Option<String>,
    pub closed_by: Option<String>,
    pub created_at: Option<String>,
}

/// The columns of [`WipPeriodResponse`], from `oe_wip_report_period t`.
macro_rules! wip_period_response {
    () => {
        concat!(
            "t.currency, ",
            "t.original_contract_value, ",
            "t.approved_changes, ",
            "t.contract_value, ",
            "t.estimated_cost, ",
            "t.cost_to_date, ",
            "t.percent_complete, ",
            "t.earned_revenue, ",
            "t.billed_to_date, ",
            "t.over_billing, ",
            "t.under_billing, ",
            "t.projected_gross_profit, ",
            "t.previous_gross_profit, ",
            "t.fade, ",
            "t.backlog, ",
            "t.loss_job, ",
            "t.flags::text AS flags, ",
            "t.id, ",
            "t.project_id, ",
            "t.period, ",
            "to_char(t.as_of, 'YYYY-MM-DD') AS as_of, ",
            "t.notes, ",
            "t.closed_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at ",
        )
    };
}
pub(crate) use wip_period_response;
