//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, Rule, State, Stop, ask,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct AcceptanceCriterionResponse {
    pub id: Id,
    pub project_id: Id,
    pub code: String,
    pub title: String,
    pub description: Option<String>,
    pub standard_ref: Option<String>,
    pub discipline: Option<String>,
    pub category: Option<String>,
    pub characteristic: Option<String>,
    pub method: Option<String>,
    pub unit: Option<String>,
    pub acceptance_rule: String,
    pub nominal_value: Option<String>,
    pub tolerance_lower: Option<String>,
    pub tolerance_upper: Option<String>,
    pub is_active: bool,
    pub created_by: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`AcceptanceCriterionResponse`], from `oe_cc_acceptance_criterion t`.
macro_rules! acceptance_criterion_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.code, ",
            "t.title, ",
            "t.description, ",
            "t.standard_ref, ",
            "t.discipline, ",
            "t.category, ",
            "t.characteristic, ",
            "t.method, ",
            "t.unit, ",
            "t.acceptance_rule, ",
            "t.nominal_value, ",
            "t.tolerance_lower, ",
            "t.tolerance_upper, ",
            "t.is_active, ",
            "t.created_by, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use acceptance_criterion_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct HoldGateResponse {
    pub id: Id,
    pub project_id: Id,
    pub gate_number: String,
    pub point_type: String,
    pub title: String,
    pub description: Option<String>,
    pub required_party_role: String,
    pub inspection_id: Option<String>,
    pub criterion_id: Option<String>,
    pub attached_kind: Option<String>,
    pub attached_id: Option<String>,
    pub package_ref: Option<String>,
    pub blocks_progress: bool,
    pub status: String,
    pub released_by: Option<String>,
    pub released_party_role: Option<String>,
    pub released_at: Option<String>,
    pub release_justification: Option<String>,
    pub release_signature_ip: Option<String>,
    pub release_signature_sha256: Option<String>,
    pub waived_by: Option<String>,
    pub waived_reason: Option<String>,
    pub approval_instance_id: Option<String>,
    pub created_by: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`HoldGateResponse`], from `oe_cc_hold_gate t`.
macro_rules! hold_gate_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.gate_number, ",
            "t.point_type, ",
            "t.title, ",
            "t.description, ",
            "t.required_party_role, ",
            "t.inspection_id, ",
            "t.criterion_id, ",
            "t.attached_kind, ",
            "t.attached_id, ",
            "t.package_ref, ",
            "t.blocks_progress, ",
            "t.status, ",
            "t.released_by, ",
            "t.released_party_role, ",
            "t.released_at, ",
            "t.release_justification, ",
            "t.release_signature_ip, ",
            "t.release_signature_sha256, ",
            "t.waived_by, ",
            "t.waived_reason, ",
            "t.approval_instance_id, ",
            "t.created_by, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use hold_gate_response;

/// The query of [`super::list_criteria`].
#[derive(Debug)]
pub struct ListCriteria<'a> {
    pub offset: i64,
    pub limit: i64,
    pub category: Option<&'a str>,
    pub is_active: Option<bool>,
}

impl<'a> ListCriteria<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50),
            category: ask::text(ctx, "category", 0, usize::MAX)?,
            is_active: ask::flag(ctx, "is_active")?,
        })
    }
}

/// The query of [`super::list_gates`].
#[derive(Debug)]
pub struct ListGates<'a> {
    pub offset: i64,
    pub limit: i64,
    pub status: Option<&'a str>,
    pub point_type: Option<&'a str>,
    pub attached_kind: Option<&'a str>,
    pub attached_id: Option<&'a str>,
}

impl<'a> ListGates<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50),
            status: ask::text(ctx, "status", 0, usize::MAX)?,
            point_type: ask::text(ctx, "point_type", 0, usize::MAX)?,
            attached_kind: ask::text(ctx, "attached_kind", 0, usize::MAX)?,
            attached_id: ask::text(ctx, "attached_id", 0, usize::MAX)?,
        })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "list_criteria",
            "/api/v1/construction-control/criteria",
            Access::Project { permission: None, rule: Rule::Shared },
            State::On,
            super::list_criteria,
        )
        .reading(|ctx| ListCriteria::read(ctx).map(drop))
        .get(
            "get_criterion",
            "/api/v1/construction-control/criteria/{criterion_id}",
            Access::NoProject { permission: None, reason: "the handler checks the project of the record" },
            State::On,
            super::get_criterion,
        )
        .get(
            "list_gates",
            "/api/v1/construction-control/gates",
            Access::Project { permission: None, rule: Rule::Shared },
            State::On,
            super::list_gates,
        )
        .reading(|ctx| ListGates::read(ctx).map(drop))
        .get(
            "get_gate",
            "/api/v1/construction-control/gates/{gate_id}",
            Access::NoProject { permission: None, reason: "the handler checks the project of the record" },
            State::On,
            super::get_gate,
        )
}
