//! The answers of Python's schemas and the columns they come from.

use oe_core::stored::Id;
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct SitePrepPlanResponse {
    pub id: Id,
    pub project_id: Id,
    pub target_start_date: Option<String>,
    pub status: String,
    pub notes: Option<String>,
    pub created_by: Option<Id>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`SitePrepPlanResponse`], from `oe_site_prep_plan t`.
macro_rules! site_prep_plan_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "to_char(t.target_start_date, 'YYYY-MM-DD') AS target_start_date, ",
            "t.status, ",
            "t.notes, ",
            "t.created_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use site_prep_plan_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct SitePrepItemResponse {
    pub id: Id,
    pub project_id: Id,
    pub plan_id: Option<Id>,
    pub category: String,
    pub title: String,
    pub description: Option<String>,
    pub status: String,
    pub responsible_party: Option<String>,
    pub due_date: Option<String>,
    pub completed_date: Option<String>,
    pub is_gate: bool,
    pub sort_order: i32,
    pub notes: Option<String>,
    pub created_by: Option<Id>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`SitePrepItemResponse`], from `oe_site_prep_item t`.
macro_rules! site_prep_item_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.plan_id, ",
            "t.category, ",
            "t.title, ",
            "t.description, ",
            "t.status, ",
            "t.responsible_party, ",
            "to_char(t.due_date, 'YYYY-MM-DD') AS due_date, ",
            "to_char(t.completed_date, 'YYYY-MM-DD') AS completed_date, ",
            "t.is_gate, ",
            "t.sort_order, ",
            "t.notes, ",
            "t.created_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use site_prep_item_response;
