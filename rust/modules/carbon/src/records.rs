//! Written with the record writer of rust/port.py.

use oe_core::stored::{Id, Record, Stored};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct SustainabilityReportResponse {
    pub id: Id,
    pub project_id: Id,
    pub inventory_id: Option<Id>,
    pub period_start: String,
    pub period_end: String,
    pub framework: String,
    pub totals: Stored<Record>,
    pub narrative: Option<String>,
    pub generated_at: Option<String>,
    pub generated_by: Option<Id>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`SustainabilityReportResponse`], from `oe_carbon_report t`.
macro_rules! sustainability_report_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.inventory_id, ",
            "to_char(t.period_start, 'YYYY-MM-DD') AS period_start, ",
            "to_char(t.period_end, 'YYYY-MM-DD') AS period_end, ",
            "t.framework, ",
            "t.totals::text AS totals, ",
            "t.narrative, ",
            "to_char(t.generated_at, 'YYYY-MM-DD') AS generated_at, ",
            "t.generated_by, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use sustainability_report_response;
