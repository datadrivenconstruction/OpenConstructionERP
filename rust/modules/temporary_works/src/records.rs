//! The answers of Python's schemas and the columns they come from.

use oe_core::stored::Id;
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct TemporaryWorksItemResponse {
    pub id: Id,
    pub project_id: Id,
    pub reference: String,
    pub title: String,
    pub description: Option<String>,
    pub tw_type: String,
    pub design_check_category: Option<String>,
    pub designer_name: Option<String>,
    pub checker_name: Option<String>,
    pub twc_name: Option<String>,
    pub twc_user_id: Option<Id>,
    pub status: String,
    pub required_load_date: Option<String>,
    pub required_strike_date: Option<String>,
    pub design_due_date: Option<String>,
    pub location: Option<String>,
    pub sort_order: i32,
    pub notes: Option<String>,
    pub formwork_assignment_id: Option<Id>,
    pub design_document_id: Option<Id>,
    pub check_certificate_document_id: Option<Id>,
    pub schedule_activity_id: Option<Id>,
    pub created_by: Option<Id>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`TemporaryWorksItemResponse`], from `oe_temp_works_item t`.
macro_rules! temporary_works_item_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.reference, ",
            "t.title, ",
            "t.description, ",
            "t.tw_type, ",
            "t.design_check_category, ",
            "t.designer_name, ",
            "t.checker_name, ",
            "t.twc_name, ",
            "t.twc_user_id, ",
            "t.status, ",
            "to_char(t.required_load_date, 'YYYY-MM-DD') AS required_load_date, ",
            "to_char(t.required_strike_date, 'YYYY-MM-DD') AS required_strike_date, ",
            "to_char(t.design_due_date, 'YYYY-MM-DD') AS design_due_date, ",
            "t.location, ",
            "t.sort_order, ",
            "t.notes, ",
            "t.formwork_assignment_id, ",
            "t.design_document_id, ",
            "t.check_certificate_document_id, ",
            "t.schedule_activity_id, ",
            "t.created_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use temporary_works_item_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct TemporaryWorksPermitResponse {
    pub id: Id,
    pub project_id: Id,
    pub item_id: Id,
    pub permit_number: String,
    pub permit_type: String,
    pub status: String,
    pub issued_by: Option<String>,
    pub issued_at: Option<String>,
    pub valid_from: Option<String>,
    pub valid_to: Option<String>,
    pub closed_at: Option<String>,
    pub closed_by: Option<Id>,
    pub inspection_id: Option<String>,
    pub prereq_design_check_accepted: bool,
    pub prereq_inspection_passed: bool,
    pub conditions: Option<String>,
    pub created_by: Option<Id>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`TemporaryWorksPermitResponse`], from `oe_temp_works_permit t`.
macro_rules! temporary_works_permit_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.item_id, ",
            "t.permit_number, ",
            "t.permit_type, ",
            "t.status, ",
            "t.issued_by, ",
            "to_char(t.issued_at, 'YYYY-MM-DD') AS issued_at, ",
            "to_char(t.valid_from, 'YYYY-MM-DD') AS valid_from, ",
            "to_char(t.valid_to, 'YYYY-MM-DD') AS valid_to, ",
            "to_char(t.closed_at, 'YYYY-MM-DD') AS closed_at, ",
            "t.closed_by, ",
            "t.inspection_id, ",
            "t.prereq_design_check_accepted, ",
            "t.prereq_inspection_passed, ",
            "t.conditions, ",
            "t.created_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use temporary_works_permit_response;
