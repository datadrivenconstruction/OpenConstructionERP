//! Construction control: inspections, materials, test results, as-built records, gates and
//! handover packages, each with the model elements it is linked to.

use std::collections::HashMap;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, projects,
    stored::{Id, Record, Stored, failed},
    text,
};
use serde::Serialize;
use sqlx::{FromRow, Postgres, postgres::PgRow, types::time::OffsetDateTime};

mod create;
mod generated;

use generated::*;

#[derive(Serialize, sqlx::FromRow)]
struct Element {
    id: Id,
    owner_type: String,
    owner_id: String,
    project_id: Id,
    bim_element_id: Option<Id>,
    model_id: Option<Id>,
    stable_id: Option<String>,
    source_format: Option<String>,
    ifc_global_id: Option<String>,
    native_id: Option<String>,
    model_version: Option<String>,
    element_name: Option<String>,
    element_type: Option<String>,
    bbox: Stored<Option<Record>>,
    viewpoint: Stored<Option<Record>>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

const ELEMENTS: &str = concat!(
    "SELECT ",
    "t.id, ",
    "t.owner_type, ",
    "t.owner_id, ",
    "t.project_id, ",
    "t.bim_element_id, ",
    "t.model_id, ",
    "t.stable_id, ",
    "t.source_format, ",
    "t.ifc_global_id, ",
    "t.native_id, ",
    "t.model_version, ",
    "t.element_name, ",
    "t.element_type, ",
    "COALESCE(t.bbox::text, 'null') AS bbox, ",
    "COALESCE(t.viewpoint::text, 'null') AS viewpoint, ",
    "t.metadata::text AS metadata, ",
    oe_core::moment!("t.created_at"),
    " AS created_at, ",
    oe_core::moment!("t.updated_at"),
    " AS updated_at",
    " FROM oe_cc_element_ref t WHERE t.owner_type = $1 AND t.owner_id = ANY($2) ORDER BY t.created_at"
);

#[derive(Serialize, sqlx::FromRow)]
struct Inspection {
    id: Id,
    project_id: Id,
    inspection_number: String,
    inspection_type: String,
    party_role: String,
    intervention_point: Option<String>,
    title: String,
    description: Option<String>,
    location_description: Option<String>,
    activity_id: Option<String>,
    criterion_id: Option<String>,
    status: String,
    result: Option<String>,
    measured_value: Option<String>,
    result_notes: Option<String>,
    raised_ncr_id: Option<String>,
    scheduled_at: Option<String>,
    performed_at: Option<String>,
    performed_by: Option<String>,
    created_by: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    elements: Vec<Element>,
}

macro_rules! inspection_columns {
    () => {
        concat!(
            "SELECT ",
            "t.id, ",
            "t.project_id, ",
            "t.inspection_number, ",
            "t.inspection_type, ",
            "t.party_role, ",
            "t.intervention_point, ",
            "t.title, ",
            "t.description, ",
            "t.location_description, ",
            "t.activity_id, ",
            "t.criterion_id, ",
            "t.status, ",
            "t.result, ",
            "t.measured_value, ",
            "t.result_notes, ",
            "t.raised_ncr_id, ",
            "t.scheduled_at, ",
            "t.performed_at, ",
            "t.performed_by, ",
            "t.created_by, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at",
            " FROM oe_cc_inspection t"
        )
    };
}

impl Linked for Inspection {
    const OWNER: &'static str = "inspection";

    fn parts(&mut self) -> (&str, &str, &mut Vec<Element>) {
        (&self.id.0, &self.project_id.0, &mut self.elements)
    }
}

#[derive(Serialize, sqlx::FromRow)]
struct Material {
    id: Id,
    project_id: Id,
    record_number: String,
    name: String,
    material_type: Option<String>,
    spec_grade: Option<String>,
    manufacturer: Option<String>,
    supplier: Option<String>,
    supplier_id: Option<String>,
    product_code: Option<String>,
    cert_type: Option<String>,
    cert_number: Option<String>,
    cert_issuer: Option<String>,
    cert_document_id: Option<String>,
    dop_number: Option<String>,
    ce_marking: bool,
    ukca_marking: bool,
    issued_at: Option<String>,
    valid_from: Option<String>,
    valid_until: Option<String>,
    batch_number: Option<String>,
    heat_number: Option<String>,
    lot_number: Option<String>,
    quantity: Option<String>,
    unit: Option<String>,
    criterion_id: Option<String>,
    po_id: Option<String>,
    gr_id: Option<String>,
    gr_item_id: Option<String>,
    status: String,
    review_notes: Option<String>,
    raised_ncr_id: Option<String>,
    received_at: Option<String>,
    received_by: Option<String>,
    reviewed_at: Option<String>,
    reviewed_by: Option<String>,
    created_by: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    is_expired: bool,
    #[sqlx(skip)]
    elements: Vec<Element>,
}

macro_rules! material_columns {
    () => {
        concat!(
            "SELECT ",
            "t.id, ",
            "t.project_id, ",
            "t.record_number, ",
            "t.name, ",
            "t.material_type, ",
            "t.spec_grade, ",
            "t.manufacturer, ",
            "t.supplier, ",
            "t.supplier_id, ",
            "t.product_code, ",
            "t.cert_type, ",
            "t.cert_number, ",
            "t.cert_issuer, ",
            "t.cert_document_id, ",
            "t.dop_number, ",
            "t.ce_marking, ",
            "t.ukca_marking, ",
            "t.issued_at, ",
            "t.valid_from, ",
            "t.valid_until, ",
            "t.batch_number, ",
            "t.heat_number, ",
            "t.lot_number, ",
            "t.quantity, ",
            "t.unit, ",
            "t.criterion_id, ",
            "t.po_id, ",
            "t.gr_id, ",
            "t.gr_item_id, ",
            "t.status, ",
            "t.review_notes, ",
            "t.raised_ncr_id, ",
            "t.received_at, ",
            "t.received_by, ",
            "t.reviewed_at, ",
            "t.reviewed_by, ",
            "t.created_by, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at",
            " FROM oe_cc_material_record t"
        )
    };
}

impl Linked for Material {
    const OWNER: &'static str = "material_record";

    fn parts(&mut self) -> (&str, &str, &mut Vec<Element>) {
        (&self.id.0, &self.project_id.0, &mut self.elements)
    }

    fn finish(&mut self) -> Result<(), Stop> {
        self.is_expired = lapsed(self.valid_until.as_deref())?;
        Ok(())
    }
}

#[derive(Serialize, sqlx::FromRow)]
struct TestResult {
    id: Id,
    project_id: Id,
    result_number: String,
    title: String,
    description: Option<String>,
    material_record_id: Option<String>,
    inspection_id: Option<String>,
    criterion_id: Option<String>,
    sample_id: Option<String>,
    test_method: Option<String>,
    lab_name: Option<String>,
    lab_accreditation: Option<String>,
    is_accredited: bool,
    measured_value: Option<String>,
    unit: Option<String>,
    specimen_age_days: Option<i32>,
    status: String,
    result: Option<String>,
    result_notes: Option<String>,
    raised_ncr_id: Option<String>,
    calibration_id: Option<String>,
    sampled_at: Option<String>,
    tested_at: Option<String>,
    performed_by: Option<String>,
    created_by: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    elements: Vec<Element>,
}

macro_rules! test_columns {
    () => {
        concat!(
            "SELECT ",
            "t.id, ",
            "t.project_id, ",
            "t.result_number, ",
            "t.title, ",
            "t.description, ",
            "t.material_record_id, ",
            "t.inspection_id, ",
            "t.criterion_id, ",
            "t.sample_id, ",
            "t.test_method, ",
            "t.lab_name, ",
            "t.lab_accreditation, ",
            "t.is_accredited, ",
            "t.measured_value, ",
            "t.unit, ",
            "t.specimen_age_days, ",
            "t.status, ",
            "t.result, ",
            "t.result_notes, ",
            "t.raised_ncr_id, ",
            "t.calibration_id, ",
            "t.sampled_at, ",
            "t.tested_at, ",
            "t.performed_by, ",
            "t.created_by, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at",
            " FROM oe_cc_test_result t"
        )
    };
}

impl Linked for TestResult {
    const OWNER: &'static str = "test_result";

    fn parts(&mut self) -> (&str, &str, &mut Vec<Element>) {
        (&self.id.0, &self.project_id.0, &mut self.elements)
    }
}

#[derive(Serialize, sqlx::FromRow)]
struct AsBuilt {
    id: Id,
    project_id: Id,
    record_number: String,
    title: String,
    discipline: Option<String>,
    location_description: Option<String>,
    capture_method: String,
    instrument: Option<String>,
    instrument_calibration_ref: Option<String>,
    accuracy_class: String,
    accuracy_value: Option<String>,
    accuracy_unit: Option<String>,
    coordinate_system: Option<String>,
    survey_date: Option<String>,
    surveyed_by: Option<String>,
    criterion_id: Option<String>,
    measured_value: Option<String>,
    deviation_value: Option<String>,
    tolerance_result: Option<String>,
    valid_for_legal_record: bool,
    validity_signed_by: Option<String>,
    validity_signed_at: Option<String>,
    validity_signature_ip: Option<String>,
    validity_signature_sha256: Option<String>,
    source_kind: String,
    source_ref: Option<String>,
    deviation_map_uri: Option<String>,
    status: String,
    raised_ncr_id: Option<String>,
    created_by: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    elements: Vec<Element>,
    location_id: Option<Id>,
}

macro_rules! asbuilt_columns {
    () => {
        concat!(
            "SELECT ",
            "t.id, ",
            "t.project_id, ",
            "t.record_number, ",
            "t.title, ",
            "t.discipline, ",
            "t.location_description, ",
            "t.capture_method, ",
            "t.instrument, ",
            "t.instrument_calibration_ref, ",
            "t.accuracy_class, ",
            "t.accuracy_value, ",
            "t.accuracy_unit, ",
            "t.coordinate_system, ",
            "t.survey_date, ",
            "t.surveyed_by, ",
            "t.criterion_id, ",
            "t.measured_value, ",
            "t.deviation_value, ",
            "t.tolerance_result, ",
            "t.valid_for_legal_record, ",
            "t.validity_signed_by, ",
            "t.validity_signed_at, ",
            "t.validity_signature_ip, ",
            "t.validity_signature_sha256, ",
            "t.source_kind, ",
            "t.source_ref, ",
            "t.deviation_map_uri, ",
            "t.status, ",
            "t.raised_ncr_id, ",
            "t.created_by, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at, ",
            "t.location_id",
            " FROM oe_cc_asbuilt_record t"
        )
    };
}

impl Linked for AsBuilt {
    const OWNER: &'static str = "asbuilt";

    fn parts(&mut self) -> (&str, &str, &mut Vec<Element>) {
        (&self.id.0, &self.project_id.0, &mut self.elements)
    }
}

#[derive(Serialize, sqlx::FromRow)]
struct Handover {
    id: Id,
    project_id: Id,
    package_number: String,
    title: String,
    completion_regime: String,
    completion_type: String,
    section_ref: Option<String>,
    regime_code: Option<String>,
    package_refs: Stored<Option<Vec<String>>>,
    status: String,
    gating_state: String,
    open_ncr_count: i32,
    unreleased_hold_count: i32,
    completeness_pct: i32,
    gating_override_by: Option<String>,
    gating_override_reason: Option<String>,
    certificate_no: Option<String>,
    issued_at: Option<String>,
    issued_by: Option<String>,
    issue_signature_ip: Option<String>,
    issue_signature_sha256: Option<String>,
    closeout_package_id: Option<String>,
    dossier_key: Option<String>,
    dossier_built_at: Option<String>,
    assembled_at: Option<String>,
    approval_instance_id: Option<String>,
    created_by: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    elements: Vec<Element>,
}

macro_rules! handover_columns {
    () => {
        concat!(
            "SELECT ",
            "t.id, ",
            "t.project_id, ",
            "t.package_number, ",
            "t.title, ",
            "t.completion_regime, ",
            "t.completion_type, ",
            "t.section_ref, ",
            "t.regime_code, ",
            "COALESCE(t.package_refs::text, 'null') AS package_refs, ",
            "t.status, ",
            "t.gating_state, ",
            "t.open_ncr_count, ",
            "t.unreleased_hold_count, ",
            "t.completeness_pct, ",
            "t.gating_override_by, ",
            "t.gating_override_reason, ",
            "t.certificate_no, ",
            "t.issued_at, ",
            "t.issued_by, ",
            "t.issue_signature_ip, ",
            "t.issue_signature_sha256, ",
            "t.closeout_package_id, ",
            "t.dossier_key, ",
            "t.dossier_built_at, ",
            "t.assembled_at, ",
            "t.approval_instance_id, ",
            "t.created_by, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at",
            " FROM oe_cc_handover_package t"
        )
    };
}

impl Linked for Handover {
    const OWNER: &'static str = "handover_package";

    fn parts(&mut self) -> (&str, &str, &mut Vec<Element>) {
        (&self.id.0, &self.project_id.0, &mut self.elements)
    }
}

const OF_RECORD: &str = "the handler checks the project of the record";

#[must_use]
pub fn module() -> Module {
    let of_project = || Access::Project { permission: None, rule: Rule::Shared };
    let of_record = || Access::NoProject { permission: None, reason: OF_RECORD };
    write::declare(generated::declare(Module::new("construction_control")))
        .get("list_inspections", "/api/v1/construction-control/inspections", of_project(), State::On, list_inspections)
        .reading(|ctx| Paging::read(ctx).map(drop))
        .get(
            "get_inspection",
            "/api/v1/construction-control/inspections/{inspection_id}",
            of_record(),
            State::On,
            get_inspection,
        )
        .get("list_materials", "/api/v1/construction-control/materials", of_project(), State::On, list_materials)
        .reading(|ctx| Paging::read(ctx).map(drop))
        .get(
            "get_material",
            "/api/v1/construction-control/materials/{material_id}",
            of_record(),
            State::On,
            get_material,
        )
        .get("list_test_results", "/api/v1/construction-control/test-results", of_project(), State::On, list_tests)
        .reading(|ctx| Paging::read(ctx).map(drop))
        .get(
            "get_test_result",
            "/api/v1/construction-control/test-results/{result_id}",
            of_record(),
            State::On,
            get_test,
        )
        .get("list_asbuilt", "/api/v1/construction-control/asbuilt", of_project(), State::On, list_asbuilt)
        .reading(|ctx| {
            Paging::read(ctx)?;
            ask::id(ctx, "location_id").map(drop)
        })
        .get("get_asbuilt", "/api/v1/construction-control/asbuilt/{record_id}", of_record(), State::On, get_asbuilt)
        .get("gate_can_proceed", "/api/v1/construction-control/gates/can-proceed", of_project(), State::On, can_proceed)
        .reading(|ctx| asked_about(ctx).map(drop))
        .get("list_handover_packages", "/api/v1/construction-control/handover", of_project(), State::On, list_handover)
        .reading(|ctx| Paging::read(ctx).map(drop))
        .get(
            "get_handover_package",
            "/api/v1/construction-control/handover/{package_id}",
            of_record(),
            State::On,
            get_handover,
        )
}

/// A record that model elements may be linked to.
trait Linked: for<'r> FromRow<'r, PgRow> + Serialize + Send + Unpin {
    /// The `owner_type` of its element links.
    const OWNER: &'static str;

    /// Its id, its project and the place for its elements.
    fn parts(&mut self) -> (&str, &str, &mut Vec<Element>);

    /// Fill in what is computed from the stored values.
    fn finish(&mut self) -> Result<(), Stop> {
        Ok(())
    }
}

/// Give every record its elements, read in one statement.
async fn link<T: Linked>(ctx: &Ctx, rows: &mut [T]) -> Result<(), Stop> {
    if rows.is_empty() {
        return Ok(());
    }
    let ids: Vec<String> = rows.iter_mut().map(|row| row.parts().0.to_owned()).collect();
    let found: Vec<Element> =
        sqlx::query_as(ELEMENTS).bind(T::OWNER).bind(ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut grouped: HashMap<String, Vec<Element>> = HashMap::new();
    for element in found {
        grouped.entry(element.owner_id.clone()).or_default().push(element);
    }
    for row in rows {
        row.finish()?;
        let (id, _, elements) = row.parts();
        *elements = grouped.remove(id).unwrap_or_default();
    }
    Ok(())
}

struct Paging {
    offset: i64,
    limit: i64,
}

impl Paging {
    fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50),
        })
    }
}

fn filter<'a>(ctx: &'a Ctx, name: &'static str) -> Result<Option<&'a str>, Stop> {
    ask::text(ctx, name, 0, usize::MAX)
}

/// One page of a project: `$1` the project, then the filters, the limit and the offset.
async fn page<T: Linked>(ctx: &Ctx, sql: &'static str, filters: &[Option<&str>]) -> Outcome {
    let paging = Paging::read(ctx)?;
    let mut query = sqlx::query_as::<Postgres, T>(sql).bind(ctx.project()?);
    for value in filters {
        query = query.bind(*value);
    }
    let mut rows = query.bind(paging.limit).bind(paging.offset).fetch_all(&ctx.pool).await.map_err(failed)?;
    link(ctx, &mut rows).await?;
    Reply::json(&rows)
}

/// The record named by the path, once the user may open its project.
async fn record<T: Linked>(ctx: &Ctx, user: &Principal, sql: &'static str, parameter: &str) -> Outcome {
    let id = ctx.id(parameter)?;
    let row: Option<T> = sqlx::query_as(sql).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let mut rows = vec![row.ok_or(Stop::Forward("no such record"))?];
    projects::check(&ctx.pool, rows[0].parts().1, user, Rule::Shared).await?;
    link(ctx, &mut rows).await?;
    Reply::json(&rows[0])
}

/// Whether a certificate has run out. Python reads more forms of a date than are read here.
fn lapsed(valid_until: Option<&str>) -> Result<bool, Stop> {
    let value = valid_until.unwrap_or_default().trim();
    if !value.bytes().take(4).all(|byte| byte.is_ascii_digit()) || value.len() < 4 {
        return Ok(false);
    }
    let day = value.get(..10).and_then(text::day).ok_or(Stop::Forward("a date in another form"))?;
    Ok(day < OffsetDateTime::now_utc().date())
}

const INSPECTIONS: &str = concat!(
    inspection_columns!(),
    " WHERE t.project_id = $1 AND ($2::text IS NULL OR t.inspection_type = $2) ",
    "AND ($3::text IS NULL OR t.status = $3) AND ($4::text IS NULL OR t.party_role = $4) ",
    "ORDER BY t.created_at DESC LIMIT $5 OFFSET $6"
);
const INSPECTION: &str = concat!(inspection_columns!(), " WHERE t.id = $1");

async fn list_inspections(ctx: Ctx, _: Principal) -> Outcome {
    let filters = [filter(&ctx, "type")?, filter(&ctx, "status")?, filter(&ctx, "party_role")?];
    page::<Inspection>(&ctx, INSPECTIONS, &filters).await
}

async fn get_inspection(ctx: Ctx, user: Principal) -> Outcome {
    record::<Inspection>(&ctx, &user, INSPECTION, "inspection_id").await
}

const MATERIALS: &str = concat!(
    material_columns!(),
    " WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) ",
    "AND ($3::text IS NULL OR t.material_type = $3) AND ($4::text IS NULL OR t.gr_id = $4) ",
    "ORDER BY t.created_at DESC LIMIT $5 OFFSET $6"
);
const MATERIAL: &str = concat!(material_columns!(), " WHERE t.id = $1");

async fn list_materials(ctx: Ctx, _: Principal) -> Outcome {
    let filters = [filter(&ctx, "status")?, filter(&ctx, "material_type")?, filter(&ctx, "gr_id")?];
    page::<Material>(&ctx, MATERIALS, &filters).await
}

async fn get_material(ctx: Ctx, user: Principal) -> Outcome {
    record::<Material>(&ctx, &user, MATERIAL, "material_id").await
}

const TESTS: &str = concat!(
    test_columns!(),
    " WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) ",
    "AND ($3::text IS NULL OR t.result = $3) AND ($4::text IS NULL OR t.material_record_id = $4) ",
    "ORDER BY t.created_at DESC LIMIT $5 OFFSET $6"
);
const TEST: &str = concat!(test_columns!(), " WHERE t.id = $1");

async fn list_tests(ctx: Ctx, _: Principal) -> Outcome {
    let filters = [filter(&ctx, "status")?, filter(&ctx, "result")?, filter(&ctx, "material_record_id")?];
    page::<TestResult>(&ctx, TESTS, &filters).await
}

async fn get_test(ctx: Ctx, user: Principal) -> Outcome {
    record::<TestResult>(&ctx, &user, TEST, "result_id").await
}

const ASBUILTS: &str = concat!(
    asbuilt_columns!(),
    " WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) ",
    "AND ($3::text IS NULL OR t.discipline = $3) AND ($4::text IS NULL OR t.source_kind = $4) ",
    "AND ($5::text IS NULL OR t.location_id = $5) ORDER BY t.created_at DESC LIMIT $6 OFFSET $7"
);
const ASBUILT: &str = concat!(asbuilt_columns!(), " WHERE t.id = $1");

async fn list_asbuilt(ctx: Ctx, _: Principal) -> Outcome {
    let filters = [
        filter(&ctx, "status")?,
        filter(&ctx, "discipline")?,
        filter(&ctx, "source_kind")?,
        ask::id(&ctx, "location_id")?,
    ];
    page::<AsBuilt>(&ctx, ASBUILTS, &filters).await
}

async fn get_asbuilt(ctx: Ctx, user: Principal) -> Outcome {
    record::<AsBuilt>(&ctx, &user, ASBUILT, "record_id").await
}

const HANDOVERS: &str = concat!(
    handover_columns!(),
    " WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) ",
    "AND ($3::text IS NULL OR t.completion_regime = $3) AND ($4::text IS NULL OR t.completion_type = $4) ",
    "ORDER BY t.created_at DESC LIMIT $5 OFFSET $6"
);
const HANDOVER: &str = concat!(handover_columns!(), " WHERE t.id = $1");

async fn list_handover(ctx: Ctx, _: Principal) -> Outcome {
    let filters = [filter(&ctx, "status")?, filter(&ctx, "completion_regime")?, filter(&ctx, "completion_type")?];
    page::<Handover>(&ctx, HANDOVERS, &filters).await
}

async fn get_handover(ctx: Ctx, user: Principal) -> Outcome {
    record::<Handover>(&ctx, &user, HANDOVER, "package_id").await
}

// Criteria and gates.

const CRITERIA: &str = concat!(
    "SELECT ",
    acceptance_criterion_response!(),
    "FROM oe_cc_acceptance_criterion t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.category = $2) ",
    "AND ($3::bool IS NULL OR t.is_active = $3) ORDER BY t.created_at DESC LIMIT $4 OFFSET $5"
);
const CRITERION: &str =
    concat!("SELECT ", acceptance_criterion_response!(), "FROM oe_cc_acceptance_criterion t WHERE t.id = $1");

async fn list_criteria(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListCriteria::read(&ctx)?;
    let rows: Vec<AcceptanceCriterionResponse> = sqlx::query_as(CRITERIA)
        .bind(ctx.project()?)
        .bind(asked.category)
        .bind(asked.is_active)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_criterion(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("criterion_id")?;
    let row: Option<AcceptanceCriterionResponse> =
        sqlx::query_as(CRITERION).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such record"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}

const GATES: &str = concat!(
    "SELECT ",
    hold_gate_response!(),
    "FROM oe_cc_hold_gate t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) ",
    "AND ($3::text IS NULL OR t.point_type = $3) AND ($4::text IS NULL OR t.attached_kind = $4) ",
    "AND ($5::text IS NULL OR t.attached_id = $5) ORDER BY t.created_at DESC LIMIT $6 OFFSET $7"
);
const GATE: &str = concat!("SELECT ", hold_gate_response!(), "FROM oe_cc_hold_gate t WHERE t.id = $1");

async fn list_gates(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListGates::read(&ctx)?;
    let rows: Vec<HoldGateResponse> = sqlx::query_as(GATES)
        .bind(ctx.project()?)
        .bind(asked.status)
        .bind(asked.point_type)
        .bind(asked.attached_kind)
        .bind(asked.attached_id)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_gate(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("gate_id")?;
    let row: Option<HoldGateResponse> =
        sqlx::query_as(GATE).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such record"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}

const BLOCKING: &str = "\
    SELECT gate_number, id FROM oe_cc_hold_gate \
     WHERE project_id = $1 AND attached_kind = $2 AND attached_id = $3 AND blocks_progress AND status = 'pending' \
     ORDER BY created_at";

#[derive(Serialize)]
struct Proceed<'a> {
    project_id: &'a str,
    attached_kind: &'a str,
    attached_id: &'a str,
    can_proceed: bool,
    blocking_gate_numbers: Vec<String>,
    blocking_gate_ids: Vec<String>,
}

/// The kind and the id of what the gates are attached to, both required.
fn asked_about(ctx: &Ctx) -> Result<(&str, &str), Stop> {
    let (kind, id) = (filter(ctx, "kind")?, filter(ctx, "id")?);
    Ok((ask::required(kind)?, ask::required(id)?))
}

async fn can_proceed(ctx: Ctx, _: Principal) -> Outcome {
    let (kind, id) = asked_about(&ctx)?;
    let project = ctx.project()?;
    let blocking: Vec<(String, Id)> =
        sqlx::query_as(BLOCKING).bind(project).bind(kind).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let (numbers, ids): (Vec<String>, Vec<Id>) = blocking.into_iter().unzip();
    Reply::json(&Proceed {
        project_id: project,
        attached_kind: kind,
        attached_id: id,
        can_proceed: numbers.is_empty(),
        blocking_gate_numbers: numbers,
        blocking_gate_ids: ids.into_iter().map(|id| id.0).collect(),
    })
}

mod write;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn certificates() {
        assert!(matches!(lapsed(Some("2020-01-01")), Ok(true)));
        assert!(matches!(lapsed(Some(" 2999-01-01T00:00 ")), Ok(false)));
        assert!(matches!(lapsed(Some("unknown")), Ok(false)));
        assert!(matches!(lapsed(None), Ok(false)));
        assert!(lapsed(Some("20200101")).is_err());
    }
}
