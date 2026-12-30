//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, Rule, State, Stop, ask,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct RequirementResponse {
    pub id: Id,
    pub project_id: Id,
    pub credential_type: String,
    pub applies_to: String,
    pub holder_kind: String,
    pub is_blocking: bool,
    pub grace_days: i32,
    pub description: String,
    pub is_active: bool,
    pub metadata: Stored<Record>,
    pub created_by: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`RequirementResponse`], from `oe_credentials_requirement t`.
macro_rules! requirement_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.credential_type, ",
            "t.applies_to, ",
            "t.holder_kind, ",
            "t.is_blocking, ",
            "t.grace_days, ",
            "t.description, ",
            "t.is_active, ",
            "t.metadata::text AS metadata, ",
            "t.created_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use requirement_response;

/// The query of [`super::list_requirements`].
#[derive(Debug)]
pub struct ListRequirements {
    pub include_inactive: bool,
}

impl ListRequirements {
    pub fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self { include_inactive: ask::flag(ctx, "include_inactive")?.unwrap_or(false) })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "list_requirements",
            "/api/v1/credentials/requirements/",
            Access::Project { permission: Some("credentials.read"), rule: Rule::Shared },
            State::On,
            super::list_requirements,
        )
        .reading(|ctx| ListRequirements::read(ctx).map(drop))
}
