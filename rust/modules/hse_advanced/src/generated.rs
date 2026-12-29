//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, Money, Rule, State, Stop, ask,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct AuditResponse {
    pub id: Id,
    pub project_id: Id,
    pub audit_type: String,
    pub conducted_at: String,
    pub conducted_by: Option<Id>,
    pub score_total: Option<Money>,
    pub max_score: Option<Money>,
    pub status: String,
    pub summary: String,
    pub checklist_template_ref: Option<Id>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`AuditResponse`], from `oe_hse_advanced_audit t`.
macro_rules! audit_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.audit_type, ",
            oe_core::moment!("t.conducted_at"),
            " AS conducted_at, ",
            "t.conducted_by, ",
            "t.score_total, ",
            "t.max_score, ",
            "t.status, ",
            "t.summary, ",
            "t.checklist_template_ref, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use audit_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct CAPAResponse {
    pub id: Id,
    pub project_id: Id,
    pub source_type: String,
    pub source_ref: Option<Id>,
    pub title: String,
    pub description: String,
    pub owner_user_id: Option<Id>,
    pub target_date: String,
    pub status: String,
    pub completed_at: Option<String>,
    pub verification_notes: String,
    pub root_cause_category: Option<String>,
    pub five_whys: Option<Stored<Option<Vec<Record>>>>,
    pub effectiveness_verified_at: Option<String>,
    pub effectiveness_verified_by: Option<Id>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`CAPAResponse`], from `oe_hse_advanced_capa t`.
macro_rules! caparesponse {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.source_type, ",
            "t.source_ref, ",
            "t.title, ",
            "t.description, ",
            "t.owner_user_id, ",
            "to_char(t.target_date, 'YYYY-MM-DD') AS target_date, ",
            "t.status, ",
            oe_core::moment!("t.completed_at"),
            " AS completed_at, ",
            "t.verification_notes, ",
            "t.root_cause_category, ",
            "t.five_whys::text AS five_whys, ",
            oe_core::moment!("t.effectiveness_verified_at"),
            " AS effectiveness_verified_at, ",
            "t.effectiveness_verified_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use caparesponse;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct CertificationResponse {
    pub id: Id,
    pub owner_user_id: Option<Id>,
    pub owner_name: Option<String>,
    pub owner_company: Option<String>,
    pub cert_type: String,
    pub issued_by: Option<String>,
    pub issue_date: String,
    pub valid_until: String,
    pub document_url: Option<String>,
    pub status: String,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`CertificationResponse`], from `oe_hse_advanced_certification t`.
macro_rules! certification_response {
    () => {
        concat!(
            "t.id, ",
            "t.owner_user_id, ",
            "t.owner_name, ",
            "t.owner_company, ",
            "t.cert_type, ",
            "t.issued_by, ",
            "to_char(t.issue_date, 'YYYY-MM-DD') AS issue_date, ",
            "to_char(t.valid_until, 'YYYY-MM-DD') AS valid_until, ",
            "t.document_url, ",
            "t.status, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use certification_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct JSATemplateResponse {
    pub id: Id,
    pub trade: String,
    pub name: String,
    pub task_description: String,
    pub hazards_json: Stored<Vec<Record>>,
    pub required_ppe_json: Stored<Vec<String>>,
    pub region: Option<String>,
    pub is_active: bool,
    pub version: i32,
    pub created_by: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`JSATemplateResponse`], from `oe_hse_advanced_jsa_template t`.
macro_rules! jsatemplate_response {
    () => {
        concat!(
            "t.id, ",
            "t.trade, ",
            "t.name, ",
            "t.task_description, ",
            "t.hazards_json::text AS hazards_json, ",
            "t.required_ppe_json::text AS required_ppe_json, ",
            "t.region, ",
            "t.is_active, ",
            "t.version, ",
            "t.created_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use jsatemplate_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct JSAResponse {
    pub id: Id,
    pub project_id: Id,
    pub task_description: String,
    pub location: Option<String>,
    pub work_date: String,
    pub prepared_by: Option<Id>,
    pub approved_by: Option<Id>,
    pub approved_at: Option<String>,
    pub status: String,
    pub hazards: Stored<Vec<Record>>,
    pub required_ppe: Stored<Vec<String>>,
    pub risk_score: i32,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`JSAResponse`], from `oe_hse_advanced_jsa t`.
macro_rules! jsaresponse {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.task_description, ",
            "t.location, ",
            "t.work_date, ",
            "t.prepared_by, ",
            "t.approved_by, ",
            oe_core::moment!("t.approved_at"),
            " AS approved_at, ",
            "t.status, ",
            "t.hazards::text AS hazards, ",
            "t.required_ppe::text AS required_ppe, ",
            "t.risk_score, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use jsaresponse;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct PermitResponse {
    pub id: Id,
    pub project_id: Id,
    pub permit_number: String,
    pub permit_type: String,
    pub description: String,
    pub location: Option<String>,
    pub work_start: String,
    pub work_end: String,
    pub applicant_id: Option<Id>,
    pub supervisor_id: Option<Id>,
    pub jsa_id: Option<Id>,
    pub status: String,
    pub approved_at: Option<String>,
    pub approved_by: Option<Id>,
    pub conditions: String,
    pub closure_checklist_passed: bool,
    pub closure_notes: String,
    pub prereq_jsa_approved: bool,
    pub prereq_supervisor_present: bool,
    pub prereq_fire_watch_assigned: bool,
    pub prereq_extinguisher_present: bool,
    pub prereq_atmospheric_test_passed: bool,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`PermitResponse`], from `oe_hse_advanced_ptw t`.
macro_rules! permit_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.permit_number, ",
            "t.permit_type, ",
            "t.description, ",
            "t.location, ",
            oe_core::moment!("t.work_start"),
            " AS work_start, ",
            oe_core::moment!("t.work_end"),
            " AS work_end, ",
            "t.applicant_id, ",
            "t.supervisor_id, ",
            "t.jsa_id, ",
            "t.status, ",
            oe_core::moment!("t.approved_at"),
            " AS approved_at, ",
            "t.approved_by, ",
            "t.conditions, ",
            "t.closure_checklist_passed, ",
            "t.closure_notes, ",
            "t.prereq_jsa_approved, ",
            "t.prereq_supervisor_present, ",
            "t.prereq_fire_watch_assigned, ",
            "t.prereq_extinguisher_present, ",
            "t.prereq_atmospheric_test_passed, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use permit_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct PPEIssueResponse {
    pub id: Id,
    pub recipient_user_id: Option<Id>,
    pub recipient_name: Option<String>,
    pub recipient_company: Option<String>,
    pub issued_at: String,
    pub issued_by: Option<Id>,
    pub ppe_type: String,
    pub size: Option<String>,
    pub brand: Option<String>,
    pub serial: Option<String>,
    pub valid_until: Option<String>,
    pub returned_at: Option<String>,
    pub status: String,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`PPEIssueResponse`], from `oe_hse_advanced_ppe_issue t`.
macro_rules! ppeissue_response {
    () => {
        concat!(
            "t.id, ",
            "t.recipient_user_id, ",
            "t.recipient_name, ",
            "t.recipient_company, ",
            oe_core::moment!("t.issued_at"),
            " AS issued_at, ",
            "t.issued_by, ",
            "t.ppe_type, ",
            "t.size, ",
            "t.brand, ",
            "t.serial, ",
            "to_char(t.valid_until, 'YYYY-MM-DD') AS valid_until, ",
            oe_core::moment!("t.returned_at"),
            " AS returned_at, ",
            "t.status, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use ppeissue_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ToolboxTalkResponse {
    pub id: Id,
    pub project_id: Id,
    pub topic_code: String,
    pub topic_title: String,
    pub conducted_at: String,
    pub conducted_by: Option<Id>,
    pub language: String,
    pub attendance_count: i32,
    pub notes: String,
    pub library_topic_ref: Option<Id>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ToolboxTalkResponse`], from `oe_hse_advanced_toolbox_talk t`.
macro_rules! toolbox_talk_response {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.topic_code, ",
            "t.topic_title, ",
            oe_core::moment!("t.conducted_at"),
            " AS conducted_at, ",
            "t.conducted_by, ",
            "t.language, ",
            "t.attendance_count, ",
            "t.notes, ",
            "t.library_topic_ref, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use toolbox_talk_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ToolboxTopicResponse {
    pub id: Id,
    pub code: String,
    pub title: String,
    pub content: String,
    pub category: String,
    pub language: String,
    pub duration_minutes: i32,
    pub version: String,
    pub is_active: bool,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ToolboxTopicResponse`], from `oe_hse_advanced_toolbox_topic t`.
macro_rules! toolbox_topic_response {
    () => {
        concat!(
            "t.id, ",
            "t.code, ",
            "t.title, ",
            "t.content, ",
            "t.category, ",
            "t.language, ",
            "t.duration_minutes, ",
            "t.version, ",
            "t.is_active, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use toolbox_topic_response;

/// The query of [`super::list_audits`].
#[derive(Debug)]
pub struct ListAudits<'a> {
    pub offset: i64,
    pub limit: i64,
    pub status: Option<&'a str>,
}

impl<'a> ListAudits<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50),
            status: ask::text(ctx, "status", 0, usize::MAX)?,
        })
    }
}

/// The query of [`super::list_capas`].
#[derive(Debug)]
pub struct ListCapas<'a> {
    pub offset: i64,
    pub limit: i64,
    pub status: Option<&'a str>,
}

impl<'a> ListCapas<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50),
            status: ask::text(ctx, "status", 0, usize::MAX)?,
        })
    }
}

/// The query of [`super::list_certifications`].
#[derive(Debug)]
pub struct ListCertifications<'a> {
    pub offset: i64,
    pub limit: i64,
    pub owner_user_id: Option<&'a str>,
    pub status: Option<&'a str>,
}

impl<'a> ListCertifications<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50),
            owner_user_id: ask::id(ctx, "owner_user_id")?,
            status: ask::text(ctx, "status", 0, usize::MAX)?,
        })
    }
}

/// The query of [`super::list_jsa_templates`].
#[derive(Debug)]
pub struct ListJsaTemplates<'a> {
    pub trade: Option<&'a str>,
    pub region: Option<&'a str>,
    pub is_active: bool,
    pub offset: i64,
    pub limit: i64,
}

impl<'a> ListJsaTemplates<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            trade: ask::text(ctx, "trade", 0, 100)?,
            region: ask::text(ctx, "region", 0, 32)?,
            is_active: ask::flag(ctx, "is_active")?.unwrap_or(true),
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 500)?.unwrap_or(100),
        })
    }
}

/// The query of [`super::list_jsa`].
#[derive(Debug)]
pub struct ListJsa<'a> {
    pub offset: i64,
    pub limit: i64,
    pub status: Option<&'a str>,
}

impl<'a> ListJsa<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50),
            status: ask::text(ctx, "status", 0, usize::MAX)?,
        })
    }
}

/// The query of [`super::list_permits`].
#[derive(Debug)]
pub struct ListPermits<'a> {
    pub offset: i64,
    pub limit: i64,
    pub status: Option<&'a str>,
    pub r#type: Option<&'a str>,
}

impl<'a> ListPermits<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50),
            status: ask::text(ctx, "status", 0, usize::MAX)?,
            r#type: ask::text(ctx, "type", 0, usize::MAX)?,
        })
    }
}

/// The query of [`super::list_ppe`].
#[derive(Debug)]
pub struct ListPpe<'a> {
    pub offset: i64,
    pub limit: i64,
    pub recipient_user_id: Option<&'a str>,
    pub status: Option<&'a str>,
}

impl<'a> ListPpe<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50),
            recipient_user_id: ask::id(ctx, "recipient_user_id")?,
            status: ask::text(ctx, "status", 0, usize::MAX)?,
        })
    }
}

/// The query of [`super::list_toolbox_talks`].
#[derive(Debug)]
pub struct ListToolboxTalks {
    pub offset: i64,
    pub limit: i64,
}

impl ListToolboxTalks {
    pub fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50),
        })
    }
}

/// The query of [`super::list_topics`].
#[derive(Debug)]
pub struct ListTopics<'a> {
    pub offset: i64,
    pub limit: i64,
    pub is_active: bool,
    pub language: Option<&'a str>,
}

impl<'a> ListTopics<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 500)?.unwrap_or(100),
            is_active: ask::flag(ctx, "is_active")?.unwrap_or(true),
            language: ask::text(ctx, "language", 0, usize::MAX)?,
        })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "list_audits",
            "/api/v1/hse-advanced/audits/",
            Access::Project { permission: Some("hse_advanced.read"), rule: Rule::Shared },
            State::On,
            super::list_audits,
        )
        .reading(|ctx| ListAudits::read(ctx).map(drop))
        .get(
            "list_capas",
            "/api/v1/hse-advanced/capas/",
            Access::Project { permission: Some("hse_advanced.read"), rule: Rule::Shared },
            State::On,
            super::list_capas,
        )
        .reading(|ctx| ListCapas::read(ctx).map(drop))
        .get(
            "list_certifications",
            "/api/v1/hse-advanced/certifications/",
            Access::Permission("hse_advanced.read"),
            State::On,
            super::list_certifications,
        )
        .get(
            "get_certification",
            "/api/v1/hse-advanced/certifications/{item_id}",
            Access::NoProject { permission: Some("hse_advanced.read"), reason: "the record belongs to no project" },
            State::On,
            super::get_certification,
        )
        .get(
            "list_jsa_templates",
            "/api/v1/hse-advanced/jsa-templates/",
            Access::Permission("hse_advanced.jsa_template.read"),
            State::On,
            super::list_jsa_templates,
        )
        .get(
            "list_jsa",
            "/api/v1/hse-advanced/jsa/",
            Access::Project { permission: Some("hse_advanced.read"), rule: Rule::Shared },
            State::On,
            super::list_jsa,
        )
        .reading(|ctx| ListJsa::read(ctx).map(drop))
        .get(
            "list_permits",
            "/api/v1/hse-advanced/permits/",
            Access::Project { permission: Some("hse_advanced.read"), rule: Rule::Shared },
            State::On,
            super::list_permits,
        )
        .reading(|ctx| ListPermits::read(ctx).map(drop))
        .get(
            "list_ppe",
            "/api/v1/hse-advanced/ppe-issues/",
            Access::Permission("hse_advanced.read"),
            State::On,
            super::list_ppe,
        )
        .get(
            "get_ppe",
            "/api/v1/hse-advanced/ppe-issues/{item_id}",
            Access::NoProject { permission: Some("hse_advanced.read"), reason: "the record belongs to no project" },
            State::On,
            super::get_ppe,
        )
        .get(
            "list_toolbox_talks",
            "/api/v1/hse-advanced/toolbox-talks/",
            Access::Project { permission: Some("hse_advanced.read"), rule: Rule::Shared },
            State::On,
            super::list_toolbox_talks,
        )
        .reading(|ctx| ListToolboxTalks::read(ctx).map(drop))
        .get(
            "list_topics",
            "/api/v1/hse-advanced/toolbox-topics/",
            Access::Permission("hse_advanced.read"),
            State::On,
            super::list_topics,
        )
}
