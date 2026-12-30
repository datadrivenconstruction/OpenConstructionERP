//! The answers of Python's schemas and the columns they come from.

use oe_core::stored::{Fraction, Id, Stored};
use serde::Serialize;
use serde_json::Value;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct AssessmentResponse {
    pub id: Id,
    pub project_id: Id,
    pub inspection_id: Option<String>,
    pub asset_kind: String,
    pub asset_ref: Option<String>,
    pub element_name: String,
    pub element_code: Option<String>,
    pub area: Option<String>,
    pub scale_key: String,
    pub rating: i32,
    pub suggested_rating: Option<i32>,
    pub suggestion_confidence: Option<Fraction>,
    pub severity: Option<i32>,
    pub extent_pct: Option<Fraction>,
    pub intensity: Option<i32>,
    pub defect_description: Option<String>,
    pub recommended_action: Option<String>,
    pub quantity: Option<String>,
    pub unit: Option<String>,
    pub unit_cost: Option<String>,
    pub currency: Option<String>,
    pub assessed_at: Option<String>,
    pub assessed_by: Option<String>,
    pub photos: Stored<Vec<Value>>,
    pub notes: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`AssessmentResponse`], from `oe_condition_assessment t`.
macro_rules! assessment_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.inspection_id, ",
            "t.asset_kind, ",
            "t.asset_ref, ",
            "t.element_name, ",
            "t.element_code, ",
            "t.area, ",
            "t.scale_key, ",
            "t.rating, ",
            "t.suggested_rating, ",
            "t.suggestion_confidence, ",
            "t.severity, ",
            "t.extent_pct, ",
            "t.intensity, ",
            "t.defect_description, ",
            "t.recommended_action, ",
            "trim_scale(t.quantity)::text AS quantity, ",
            "t.unit, ",
            "trim_scale(t.unit_cost)::text AS unit_cost, ",
            "t.currency, ",
            "to_char(t.assessed_at, 'YYYY-MM-DD') AS assessed_at, ",
            "t.assessed_by, ",
            "t.photos::text AS photos, ",
            "t.notes, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use assessment_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ActionResponse {
    pub id: Id,
    pub project_id: Id,
    pub assessment_id: Option<Id>,
    pub asset_kind: String,
    pub asset_ref: Option<String>,
    pub element_name: String,
    pub area: Option<String>,
    pub action_type: String,
    pub description: String,
    pub first_year: i32,
    pub interval_years: Option<i32>,
    pub quantity: Option<String>,
    pub unit: Option<String>,
    pub unit_cost: Option<String>,
    pub currency: Option<String>,
    pub priority: i32,
    pub status: String,
    pub source: String,
    pub confidence: Option<Fraction>,
    pub decided_by: Option<String>,
    pub notes: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ActionResponse`], from `oe_condition_action t`.
macro_rules! action_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.assessment_id, ",
            "t.asset_kind, ",
            "t.asset_ref, ",
            "t.element_name, ",
            "t.area, ",
            "t.action_type, ",
            "t.description, ",
            "t.first_year, ",
            "t.interval_years, ",
            "trim_scale(t.quantity)::text AS quantity, ",
            "t.unit, ",
            "trim_scale(t.unit_cost)::text AS unit_cost, ",
            "t.currency, ",
            "t.priority, ",
            "t.status, ",
            "t.source, ",
            "t.confidence, ",
            "t.decided_by, ",
            "t.notes, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use action_response;
