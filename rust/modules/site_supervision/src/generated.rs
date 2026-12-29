//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, Rule, State, Stop, ask,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct SupervisionEntryResponse {
    pub id: Id,
    pub visit_id: Id,
    pub project_id: Id,
    pub ordinal: String,
    pub observation: String,
    pub category: String,
    pub structured_fields: Stored<Record>,
    pub links_to_change_ref: Option<String>,
    pub status: String,
    pub resolved_at: Option<String>,
    pub created_by: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`SupervisionEntryResponse`], from `oe_site_supervision_entry t`.
macro_rules! supervision_entry_response {
    () => {
        concat!(
            "t.id, ",
            "t.visit_id, ",
            "t.project_id, ",
            "t.ordinal, ",
            "t.observation, ",
            "t.category, ",
            "t.structured_fields::text AS structured_fields, ",
            "t.links_to_change_ref, ",
            "t.status, ",
            oe_core::moment!("t.resolved_at"),
            " AS resolved_at, ",
            "t.created_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use supervision_entry_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct SupervisionVisitResponse {
    pub id: Id,
    pub project_id: Id,
    pub planned_date: Option<String>,
    pub actual_date: Option<String>,
    pub visitor: String,
    pub discipline: String,
    pub status: String,
    pub summary: String,
    pub photo_refs: Stored<Vec<String>>,
    pub metadata: Stored<Record>,
    pub created_by: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`SupervisionVisitResponse`], from `oe_site_supervision_visit t`.
macro_rules! supervision_visit_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "to_char(t.planned_date, 'YYYY-MM-DD') AS planned_date, ",
            "to_char(t.actual_date, 'YYYY-MM-DD') AS actual_date, ",
            "t.visitor, ",
            "t.discipline, ",
            "t.status, ",
            "t.summary, ",
            "t.photo_refs::text AS photo_refs, ",
            "t.metadata::text AS metadata, ",
            "t.created_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use supervision_visit_response;

/// The query of [`super::list_visits`].
#[derive(Debug)]
pub struct ListVisits<'a> {
    pub status: Option<&'a str>,
    pub discipline: Option<&'a str>,
}

impl<'a> ListVisits<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            status: ask::text(ctx, "status", 0, usize::MAX)?,
            discipline: ask::text(ctx, "discipline", 0, usize::MAX)?,
        })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "get_entry",
            "/api/v1/site-supervision/entries/{entry_id}/",
            Access::NoProject {
                permission: Some("site_supervision.read"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            super::get_entry,
        )
        .get(
            "get_visit",
            "/api/v1/site-supervision/visits/{visit_id}/",
            Access::NoProject {
                permission: Some("site_supervision.read"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            super::get_visit,
        )
        .get(
            "list_visits",
            "/api/v1/site-supervision/visits/",
            Access::Project { permission: Some("site_supervision.read"), rule: Rule::Shared },
            State::On,
            super::list_visits,
        )
        .reading(|ctx| ListVisits::read(ctx).map(drop))
        .get(
            "list_visit_entries",
            "/api/v1/site-supervision/visits/{visit_id}/entries/",
            Access::NoProject {
                permission: Some("site_supervision.read"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            super::list_visit_entries,
        )
}
