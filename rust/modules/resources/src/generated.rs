//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, State, Stop, ask,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct CertificationResponse {
    pub id: Id,
    pub resource_id: Id,
    pub cert_type: String,
    pub cert_number: Option<String>,
    pub issued_by: Option<String>,
    pub issue_date: Option<String>,
    pub valid_until: Option<String>,
    pub document_url: Option<String>,
    pub status: String,
    pub notes: String,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`CertificationResponse`], from `oe_resources_certification t`.
macro_rules! certification_response {
    () => {
        concat!(
            "t.id, ",
            "t.resource_id, ",
            "t.cert_type, ",
            "t.cert_number, ",
            "t.issued_by, ",
            "t.issue_date, ",
            "t.valid_until, ",
            "t.document_url, ",
            "t.status, ",
            "t.notes, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use certification_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ResourceLinkResponse {
    pub id: Id,
    pub primary_resource_id: Id,
    pub secondary_resource_id: Id,
    pub link_type: String,
    pub notes: String,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ResourceLinkResponse`], from `oe_resources_resource_link t`.
macro_rules! resource_link_response {
    () => {
        concat!(
            "t.id, ",
            "t.primary_resource_id, ",
            "t.secondary_resource_id, ",
            "t.link_type, ",
            "t.notes, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use resource_link_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct SkillResponse {
    pub id: Id,
    pub code: String,
    pub name: String,
    pub category: String,
    pub description: String,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`SkillResponse`], from `oe_resources_skill t`.
macro_rules! skill_response {
    () => {
        concat!(
            "t.id, ",
            "t.code, ",
            "t.name, ",
            "t.category, ",
            "t.description, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use skill_response;

/// The query of [`super::list_certifications_for_resource`].
#[derive(Debug)]
pub struct ListCertificationsForResource<'a> {
    pub resource_id: &'a str,
}

impl<'a> ListCertificationsForResource<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self { resource_id: ask::required(ask::id(ctx, "resource_id")?)? })
    }
}

/// The query of [`super::list_expiring_certifications`].
#[derive(Debug)]
pub struct ListExpiringCertifications {
    pub days: i64,
}

impl ListExpiringCertifications {
    pub fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self { days: ask::whole(ctx, "days", 1, 365)?.unwrap_or(60) })
    }
}

/// The query of [`super::list_links_for_resource`].
#[derive(Debug)]
pub struct ListLinksForResource<'a> {
    pub resource_id: &'a str,
}

impl<'a> ListLinksForResource<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self { resource_id: ask::required(ask::id(ctx, "resource_id")?)? })
    }
}

/// The query of [`super::list_skills`].
#[derive(Debug)]
pub struct ListSkills<'a> {
    pub offset: i64,
    pub limit: i64,
    pub category: Option<&'a str>,
}

impl<'a> ListSkills<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 1000)?.unwrap_or(200),
            category: ask::text(ctx, "category", 0, usize::MAX)?,
        })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "list_certifications_for_resource",
            "/api/v1/resources/certifications/",
            Access::Permission("resources.read"),
            State::On,
            super::list_certifications_for_resource,
        )
        .get(
            "list_expiring_certifications",
            "/api/v1/resources/certifications/expiring",
            Access::Permission("resources.read"),
            State::On,
            super::list_expiring_certifications,
        )
        .get(
            "list_links_for_resource",
            "/api/v1/resources/links/",
            Access::Permission("resources.read"),
            State::On,
            super::list_links_for_resource,
        )
        .get(
            "list_skills",
            "/api/v1/resources/skills/",
            Access::Permission("resources.read"),
            State::On,
            super::list_skills,
        )
        .get(
            "get_skill",
            "/api/v1/resources/skills/{skill_id}",
            Access::NoProject { permission: Some("resources.read"), reason: "the record belongs to no project" },
            State::On,
            super::get_skill,
        )
}
