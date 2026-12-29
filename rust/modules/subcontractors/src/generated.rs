//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, Money, State, Stop, ask,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct SubcontractorResponse {
    pub id: Id,
    pub contact_id: Option<Id>,
    pub legal_name: String,
    pub trade_name: Option<String>,
    pub party_kind: Option<String>,
    pub tax_id: Option<String>,
    pub trade_categories: Stored<Vec<String>>,
    pub prequalification_status: String,
    pub rating_score: Money,
    pub country: Option<String>,
    pub address: Option<Stored<Option<Record>>>,
    pub website: Option<String>,
    pub notes: Option<String>,
    pub is_active: bool,
    pub prequal_score: Option<i32>,
    pub insurance_expiry_date: Option<String>,
    pub insurance_doc_id: Option<Id>,
    pub prequal_questionnaire: Option<Stored<Option<Record>>>,
    pub prequal_completed_at: Option<String>,
    pub blocked_reason: Option<String>,
    pub is_blocked: bool,
    pub created_by: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`SubcontractorResponse`], from `oe_subcontractors_subcontractor t`.
macro_rules! subcontractor_response {
    () => {
        concat!(
            "t.id, ",
            "t.contact_id, ",
            "t.legal_name, ",
            "t.trade_name, ",
            "t.party_kind, ",
            "t.tax_id, ",
            "t.trade_categories::text AS trade_categories, ",
            "t.prequalification_status, ",
            "t.rating_score, ",
            "t.country, ",
            "t.address::text AS address, ",
            "t.website, ",
            "t.notes, ",
            "t.is_active, ",
            "t.prequal_score, ",
            "to_char(t.insurance_expiry_date, 'YYYY-MM-DD') AS insurance_expiry_date, ",
            "t.insurance_doc_id, ",
            "t.prequal_questionnaire::text AS prequal_questionnaire, ",
            oe_core::moment!("t.prequal_completed_at"),
            " AS prequal_completed_at, ",
            "t.blocked_reason, ",
            "t.is_blocked, ",
            "t.created_by, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use subcontractor_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct PrequalificationResponse {
    pub id: Id,
    pub subcontractor_id: Id,
    pub submitted_at: Option<String>,
    pub status: String,
    pub answers: Stored<Record>,
    pub reviewer_id: Option<String>,
    pub decision_at: Option<String>,
    pub decision_notes: Option<String>,
    pub created_by: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`PrequalificationResponse`], from `oe_subcontractors_prequalification t`.
macro_rules! prequalification_response {
    () => {
        concat!(
            "t.id, ",
            "t.subcontractor_id, ",
            oe_core::moment!("t.submitted_at"),
            " AS submitted_at, ",
            "t.status, ",
            "t.answers::text AS answers, ",
            "t.reviewer_id, ",
            oe_core::moment!("t.decision_at"),
            " AS decision_at, ",
            "t.decision_notes, ",
            "t.created_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use prequalification_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct SubcontractorContactResponse {
    pub id: Id,
    pub subcontractor_id: Id,
    pub contact_id: Option<Id>,
    pub name: String,
    pub role: Option<String>,
    pub email: Option<String>,
    pub phone: Option<String>,
    pub primary: bool,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`SubcontractorContactResponse`], from `oe_subcontractors_subcontractor_contact t`.
macro_rules! subcontractor_contact_response {
    () => {
        concat!(
            "t.id, ",
            "t.subcontractor_id, ",
            "t.contact_id, ",
            "t.name, ",
            "t.role, ",
            "t.email, ",
            "t.phone, ",
            "t.primary, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use subcontractor_contact_response;

#[derive(Debug, Serialize)]
pub struct SubcontractorListResponse {
    pub items: Vec<SubcontractorResponse>,
    pub total: i64,
    pub offset: i64,
    pub limit: i64,
}

/// The query of [`super::list_subcontractors`].
#[derive(Debug)]
pub struct ListSubcontractors<'a> {
    pub offset: i64,
    pub limit: i64,
    pub prequalification_status: Option<&'a str>,
    pub trade_category: Option<&'a str>,
    pub active_only: bool,
}

impl<'a> ListSubcontractors<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50),
            prequalification_status: ask::text(ctx, "prequalification_status", 0, usize::MAX)?,
            trade_category: ask::text(ctx, "trade_category", 0, usize::MAX)?,
            active_only: ask::flag(ctx, "active_only")?.unwrap_or(true),
        })
    }
}

/// The query of [`super::list_prequalifications`].
#[derive(Debug)]
pub struct ListPrequalifications<'a> {
    pub subcontractor_id: Option<&'a str>,
    pub status: Option<&'a str>,
}

impl<'a> ListPrequalifications<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            subcontractor_id: ask::id(ctx, "subcontractor_id")?,
            status: ask::text(ctx, "status", 0, usize::MAX)?,
        })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "list_subcontractors",
            "/api/v1/subcontractors/subcontractors/",
            Access::Permission("subcontractors.read"),
            State::On,
            super::list_subcontractors,
        )
        .get(
            "get_subcontractor",
            "/api/v1/subcontractors/subcontractors/{sub_id}",
            Access::NoProject { permission: Some("subcontractors.read"), reason: "the record belongs to no project" },
            State::On,
            super::get_subcontractor,
        )
        .get(
            "list_prequalifications",
            "/api/v1/subcontractors/prequalifications/",
            Access::Permission("subcontractors.read"),
            State::On,
            super::list_prequalifications,
        )
        .get(
            "list_subcontractor_contacts",
            "/api/v1/subcontractors/subcontractors/{sub_id}/contacts",
            Access::NoProject { permission: Some("subcontractors.read"), reason: "the record belongs to no project" },
            State::On,
            super::list_subcontractor_contacts,
        )
}
