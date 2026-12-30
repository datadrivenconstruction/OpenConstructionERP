//! Written by rust/port.py.

use oe_core::{
    Access, Module, Rule, State,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ChangeRequestOut {
    pub id: Id,
    pub document_id: Id,
    pub previous_revision_id: Option<Id>,
    pub proposed_revision_id: Id,
    pub proposed_content_hash: Option<String>,
    pub reason: String,
    pub impact: String,
    pub status: String,
    pub approval_instance_id: Option<Id>,
    pub requested_by: Option<Id>,
    pub decided_by: Option<Id>,
    pub decided_at: Option<String>,
    pub created_at: String,
}

/// The columns of [`ChangeRequestOut`], from `oe_governance_change_request t`.
macro_rules! change_request_out {
    () => {
        concat!(
            "t.id, ",
            "t.document_id, ",
            "t.previous_revision_id, ",
            "t.proposed_revision_id, ",
            "t.proposed_content_hash, ",
            "t.reason, ",
            "t.impact, ",
            "t.status, ",
            "t.approval_instance_id, ",
            "t.requested_by, ",
            "t.decided_by, ",
            oe_core::moment!("t.decided_at"),
            " AS decided_at, ",
            oe_core::moment!("t.created_at"),
            " AS created_at ",
        )
    };
}
pub(crate) use change_request_out;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct DecisionOut {
    pub id: Id,
    pub gate_id: Id,
    pub gate_code: String,
    pub attempt_no: i32,
    pub outcome: String,
    pub rationale: String,
    pub decided_by: Id,
    pub decided_at: String,
    pub snapshot: Stored<Record>,
    pub proceed_at_risk_areas: Stored<Vec<String>>,
    pub accepted_not_applicable: Stored<Vec<String>>,
    pub hold_resume_date: String,
    pub approval_instance_id: Option<Id>,
}

/// The columns of [`DecisionOut`], from `oe_governance_decision t`.
macro_rules! decision_out {
    () => {
        concat!(
            "t.id, ",
            "t.gate_id, ",
            "t.gate_code, ",
            "t.attempt_no, ",
            "t.outcome, ",
            "t.rationale, ",
            "t.decided_by, ",
            oe_core::moment!("t.decided_at"),
            " AS decided_at, ",
            "t.snapshot::text AS snapshot, ",
            "t.proceed_at_risk_areas::text AS proceed_at_risk_areas, ",
            "t.accepted_not_applicable::text AS accepted_not_applicable, ",
            "t.hold_resume_date, ",
            "t.approval_instance_id ",
        )
    };
}
pub(crate) use decision_out;

#[derive(Debug, Serialize)]
pub struct PageChangeRequestOut {
    pub items: Vec<ChangeRequestOut>,
    pub total: i64,
    pub offset: i64,
    pub limit: i64,
}

#[derive(Debug, Serialize)]
pub struct PageDecisionOut {
    pub items: Vec<DecisionOut>,
    pub total: i64,
    pub offset: i64,
    pub limit: i64,
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "list_change_requests",
            "/api/v1/project-governance/projects/{project_id}/change-requests",
            Access::Project { permission: Some("governance.read"), rule: Rule::Shared },
            State::On,
            super::list_change_requests,
        )
        .get(
            "list_gate_decisions",
            "/api/v1/project-governance/projects/{project_id}/gates/{gate_id}/decisions",
            Access::Project { permission: Some("governance.read"), rule: Rule::Shared },
            State::On,
            super::list_gate_decisions,
        )
}
