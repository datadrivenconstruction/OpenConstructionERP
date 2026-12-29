//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, Rule, State, Stop, ask,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct CalibrationRead {
    pub id: Id,
    pub project_id: Option<Id>,
    pub instrument_id: String,
    pub instrument_name: String,
    pub instrument_type: String,
    pub serial_number: Option<String>,
    pub manufacturer: Option<String>,
    pub calibration_date: String,
    pub valid_until: String,
    pub calibrated_by: Option<String>,
    pub certificate_url: Option<String>,
    pub reference_standard: Option<String>,
    pub measurement_uncertainty: Option<String>,
    pub owner_user_id: Option<Id>,
    pub status: String,
    pub notes: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`CalibrationRead`], from `oe_qms_calibration t`.
macro_rules! calibration_read {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.instrument_id, ",
            "t.instrument_name, ",
            "t.instrument_type, ",
            "t.serial_number, ",
            "t.manufacturer, ",
            "to_char(t.calibration_date, 'YYYY-MM-DD') AS calibration_date, ",
            "to_char(t.valid_until, 'YYYY-MM-DD') AS valid_until, ",
            "t.calibrated_by, ",
            "t.certificate_url, ",
            "t.reference_standard, ",
            "t.measurement_uncertainty, ",
            "t.owner_user_id, ",
            "t.status, ",
            "t.notes, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use calibration_read;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct InspectionAttachmentRead {
    pub id: Id,
    pub inspection_id: Id,
    pub document_id: Id,
    pub caption: Option<String>,
    pub file_hash_sha256: Option<String>,
    pub uploaded_by: Option<Id>,
    pub attached_at: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`InspectionAttachmentRead`], from `oe_qms_inspection_attachment t`.
macro_rules! inspection_attachment_read {
    () => {
        concat!(
            "t.id, ",
            "t.inspection_id, ",
            "t.document_id, ",
            "t.caption, ",
            "t.file_hash_sha256, ",
            "t.uploaded_by, ",
            "t.attached_at, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use inspection_attachment_read;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct HoldPointReleaseRead {
    pub id: Id,
    pub inspection_id: Id,
    pub released_by: Option<Id>,
    pub released_at: Option<String>,
    pub justification: Option<String>,
    pub approval_route_id: Option<Id>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`HoldPointReleaseRead`], from `oe_qms_hold_point_release t`.
macro_rules! hold_point_release_read {
    () => {
        concat!(
            "t.id, ",
            "t.inspection_id, ",
            "t.released_by, ",
            "t.released_at, ",
            "t.justification, ",
            "t.approval_route_id, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use hold_point_release_read;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ITPPlanRead {
    pub id: Id,
    pub project_id: Id,
    pub name: String,
    pub work_type: String,
    pub wbs_ref: Option<String>,
    pub status: String,
    pub version: i32,
    pub created_by: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ITPPlanRead`], from `oe_qms_itp_plan t`.
macro_rules! itpplan_read {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.name, ",
            "t.work_type, ",
            "t.wbs_ref, ",
            "t.status, ",
            "t.version, ",
            "t.created_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use itpplan_read;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ITPItemRead {
    pub id: Id,
    pub itp_plan_id: Id,
    pub sequence: i32,
    pub control_point_name: String,
    pub criteria: Option<String>,
    pub frequency: Option<String>,
    pub method: Option<String>,
    pub acceptance_criteria: Option<String>,
    pub hold_witness_point: String,
    pub responsible_role: Option<String>,
    pub signatories_required: i32,
    pub boq_position_id: Option<Id>,
    pub csi_section_ref: Option<String>,
    pub spec_drawing_ref: Option<String>,
    pub bim_element_id: Option<String>,
    pub predecessor_itp_item_id: Option<Id>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ITPItemRead`], from `oe_qms_itp_item t`.
macro_rules! itpitem_read {
    () => {
        concat!(
            "t.id, ",
            "t.itp_plan_id, ",
            "t.sequence, ",
            "t.control_point_name, ",
            "t.criteria, ",
            "t.frequency, ",
            "t.method, ",
            "t.acceptance_criteria, ",
            "t.hold_witness_point, ",
            "t.responsible_role, ",
            "t.signatories_required, ",
            "t.boq_position_id, ",
            "t.csi_section_ref, ",
            "t.spec_drawing_ref, ",
            "t.bim_element_id, ",
            "t.predecessor_itp_item_id, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use itpitem_read;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ITPTemplateRead {
    pub id: Id,
    pub csi_division: String,
    pub work_type: String,
    pub name: String,
    pub description: Option<String>,
    pub standard_ref: Option<String>,
    pub items_json: Stored<Vec<Record>>,
    pub is_active: bool,
    pub version: i32,
    pub created_by: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ITPTemplateRead`], from `oe_qms_itp_template t`.
macro_rules! itptemplate_read {
    () => {
        concat!(
            "t.id, ",
            "t.csi_division, ",
            "t.work_type, ",
            "t.name, ",
            "t.description, ",
            "t.standard_ref, ",
            "t.items_json::text AS items_json, ",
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
pub(crate) use itptemplate_read;

#[derive(Debug, Serialize)]
pub struct InspectionAttachmentListResponse {
    pub items: Vec<InspectionAttachmentRead>,
    pub total: i64,
    pub offset: i64,
    pub limit: i64,
}

#[derive(Debug, Serialize)]
pub struct ITPPlanListResponse {
    pub items: Vec<ITPPlanRead>,
    pub total: i64,
    pub offset: i64,
    pub limit: i64,
}

#[derive(Debug, Serialize)]
pub struct ITPItemListResponse {
    pub items: Vec<ITPItemRead>,
    pub total: i64,
    pub offset: i64,
    pub limit: i64,
}

/// The query of [`super::list_itp_plans`].
#[derive(Debug)]
pub struct ListItpPlans<'a> {
    pub offset: i64,
    pub limit: i64,
    pub status: Option<&'a str>,
}

impl<'a> ListItpPlans<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50),
            status: ask::one_of(ctx, "status", &["draft", "active", "superseded", "closed"])?,
        })
    }
}

/// The query of [`super::list_itp_templates`].
#[derive(Debug)]
pub struct ListItpTemplates<'a> {
    pub csi_division: Option<&'a str>,
    pub work_type: Option<&'a str>,
    pub active_only: bool,
    pub offset: i64,
    pub limit: i64,
}

impl<'a> ListItpTemplates<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            csi_division: ask::text(ctx, "csi_division", 0, 16)?,
            work_type: ask::text(ctx, "work_type", 0, 100)?,
            active_only: ask::flag(ctx, "active_only")?.unwrap_or(true),
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 500)?.unwrap_or(100),
        })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "get_calibration",
            "/api/v1/qms/calibrations/{cal_id}",
            Access::NoProject {
                permission: Some("qms.calibration.read"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            super::get_calibration,
        )
        .get(
            "list_inspection_evidence",
            "/api/v1/qms/inspections/{inspection_id}/evidence",
            Access::NoProject {
                permission: Some("qms.inspection.read"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            super::list_inspection_evidence,
        )
        .get(
            "get_hold_point_release",
            "/api/v1/qms/inspections/{inspection_id}/release",
            Access::NoProject {
                permission: Some("qms.inspection.read"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            super::get_hold_point_release,
        )
        .get(
            "list_itp_plans",
            "/api/v1/qms/itp-plans",
            Access::Project { permission: Some("qms.itp.read"), rule: Rule::Shared },
            State::On,
            super::list_itp_plans,
        )
        .reading(|ctx| ListItpPlans::read(ctx).map(drop))
        .get(
            "list_itp_items",
            "/api/v1/qms/itp-plans/{plan_id}/items",
            Access::NoProject {
                permission: Some("qms.itp.read"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            super::list_itp_items,
        )
        .get(
            "list_itp_templates",
            "/api/v1/qms/itp-templates",
            Access::Permission("qms.template.read"),
            State::On,
            super::list_itp_templates,
        )
}
