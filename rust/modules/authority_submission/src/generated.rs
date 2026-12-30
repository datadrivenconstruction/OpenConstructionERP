//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, Rule, State, Stop, ask,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct SubmissionProfileResponse {
    pub id: Id,
    pub name: String,
    pub jurisdiction: Option<String>,
    pub format_key: String,
    pub schema_version: String,
    pub root_element: String,
    pub field_spec: Stored<Vec<Record>>,
    pub description: String,
    pub is_builtin: bool,
    pub created_by: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`SubmissionProfileResponse`], from `oe_authority_submission_profile t`.
macro_rules! submission_profile_response {
    () => {
        concat!(
            "t.id, ",
            "t.name, ",
            "t.jurisdiction, ",
            "t.format_key, ",
            "t.schema_version, ",
            "t.root_element, ",
            "t.field_spec::text AS field_spec, ",
            "t.description, ",
            "t.is_builtin, ",
            "t.created_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use submission_profile_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct SubmissionResponse {
    pub id: Id,
    pub project_id: Id,
    pub profile_id: Id,
    pub title: String,
    pub payload: Stored<Record>,
    pub status: String,
    pub generated_xml: Option<String>,
    pub validation_report: Option<Stored<Option<Record>>>,
    pub submitted_at: Option<String>,
    pub metadata: Stored<Record>,
    pub created_by: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`SubmissionResponse`], from `oe_authority_submission_submission t`.
macro_rules! submission_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.profile_id, ",
            "t.title, ",
            "t.payload::text AS payload, ",
            "t.status, ",
            "t.generated_xml, ",
            "t.validation_report::text AS validation_report, ",
            oe_core::moment!("t.submitted_at"),
            " AS submitted_at, ",
            "t.metadata::text AS metadata, ",
            "t.created_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use submission_response;

/// The query of [`super::list_submissions`].
#[derive(Debug)]
pub struct ListSubmissions<'a> {
    pub status: Option<&'a str>,
    pub profile_id: Option<&'a str>,
}

impl<'a> ListSubmissions<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self { status: ask::text(ctx, "status", 0, usize::MAX)?, profile_id: ask::id(ctx, "profile_id")? })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "get_profile",
            "/api/v1/authority-submission/profiles/{profile_id}/",
            Access::NoProject {
                permission: Some("authority_submission.read"),
                reason: "the record belongs to no project",
            },
            State::On,
            super::get_profile,
        )
        .get(
            "list_submissions",
            "/api/v1/authority-submission/submissions/",
            Access::Project { permission: Some("authority_submission.read"), rule: Rule::Shared },
            State::On,
            super::list_submissions,
        )
        .reading(|ctx| ListSubmissions::read(ctx).map(drop))
        .get(
            "get_submission",
            "/api/v1/authority-submission/submissions/{submission_id}/",
            Access::NoProject {
                permission: Some("authority_submission.read"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            super::get_submission,
        )
}
