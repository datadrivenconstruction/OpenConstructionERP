//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, Rule, State, Stop, ask,
    stored::{Fraction, Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct RouteAssessmentResponse {
    pub id: Id,
    pub project_id: Id,
    pub work_type: String,
    pub criteria: Stored<Record>,
    pub determined_route: String,
    pub rationale: String,
    pub confidence: Fraction,
    pub status: String,
    pub classified_at: Option<String>,
    pub classified_by: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`RouteAssessmentResponse`], from `oe_project_route_assessment t`.
macro_rules! route_assessment_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.work_type, ",
            "t.criteria::text AS criteria, ",
            "t.determined_route, ",
            "t.rationale, ",
            "t.confidence, ",
            "t.status, ",
            oe_core::moment!("t.classified_at"),
            " AS classified_at, ",
            "t.classified_by, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use route_assessment_response;

/// The query of [`super::list_assessments`].
#[derive(Debug)]
pub struct ListAssessments<'a> {
    pub status: Option<&'a str>,
    pub work_type: Option<&'a str>,
}

impl<'a> ListAssessments<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            status: ask::text(ctx, "status", 0, usize::MAX)?,
            work_type: ask::text(ctx, "work_type", 0, usize::MAX)?,
        })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "list_assessments",
            "/api/v1/project-route/assessments",
            Access::Project { permission: Some("project_route.read"), rule: Rule::Shared },
            State::On,
            super::list_assessments,
        )
        .reading(|ctx| ListAssessments::read(ctx).map(drop))
        .get(
            "get_assessment",
            "/api/v1/project-route/assessments/{assessment_id}",
            Access::NoProject {
                permission: Some("project_route.read"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            super::get_assessment,
        )
}
