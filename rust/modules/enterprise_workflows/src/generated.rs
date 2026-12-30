//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, State, Stop, ask,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ApprovalRequestResponse {
    pub id: Id,
    pub workflow_id: Id,
    pub entity_type: String,
    pub entity_id: String,
    pub current_step: i32,
    pub status: String,
    pub requested_by: Id,
    pub decided_by: Option<Id>,
    pub decided_at: Option<String>,
    pub decision_notes: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ApprovalRequestResponse`], from `oe_workflows_request t`.
macro_rules! approval_request_response {
    () => {
        concat!(
            "t.id, ",
            "t.workflow_id, ",
            "t.entity_type, ",
            "t.entity_id, ",
            "t.current_step, ",
            "t.status, ",
            "t.requested_by, ",
            "t.decided_by, ",
            "t.decided_at, ",
            "t.decision_notes, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use approval_request_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct WorkflowResponse {
    pub id: Id,
    pub project_id: Option<Id>,
    pub entity_type: String,
    pub name: String,
    pub description: Option<String>,
    pub steps: Stored<Vec<Record>>,
    pub is_active: bool,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`WorkflowResponse`], from `oe_workflows_approval t`.
macro_rules! workflow_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.entity_type, ",
            "t.name, ",
            "t.description, ",
            "t.steps::text AS steps, ",
            "t.is_active, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use workflow_response;

#[derive(Debug, Serialize)]
pub struct ApprovalRequestListResponse {
    pub items: Vec<ApprovalRequestResponse>,
    pub total: i64,
    pub offset: i64,
    pub limit: i64,
}

/// The query of [`super::list_approval_requests`].
#[derive(Debug)]
pub struct ListApprovalRequests<'a> {
    pub workflow_id: Option<&'a str>,
    pub entity_type: Option<&'a str>,
    pub status: Option<&'a str>,
    pub offset: i64,
    pub limit: i64,
}

impl<'a> ListApprovalRequests<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            workflow_id: ask::id(ctx, "workflow_id")?,
            entity_type: ask::text(ctx, "entity_type", 0, usize::MAX)?,
            status: ask::text(ctx, "status", 0, usize::MAX)?,
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50),
        })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "list_approval_requests",
            "/api/v1/enterprise-workflows/requests/",
            Access::Permission("enterprise_workflows.read"),
            State::On,
            super::list_approval_requests,
        )
        .get(
            "get_approval_request",
            "/api/v1/enterprise-workflows/requests/{request_id}",
            Access::NoProject {
                permission: Some("enterprise_workflows.read"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            super::get_approval_request,
        )
        .get(
            "get_workflow",
            "/api/v1/enterprise-workflows/{workflow_id}",
            Access::NoProject {
                permission: Some("enterprise_workflows.read"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            super::get_workflow,
        )
}
