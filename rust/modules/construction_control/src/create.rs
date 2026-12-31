//! New records. One that links a model element is left to Python, which resolves the link. A number taken
//! meanwhile breaks the unique key, and Python, which retries, answers.

use oe_core::{
    Change, Ctx, Fields, Input, Principal, Reply, Stop, Written,
    body::{flag, id, stripped, whole},
    json::dumps,
    new_id,
    stored::{Stored, failed},
};
use serde_json::{Map, Value};

use crate::write::{ACCURACIES, CAPTURES, CERTIFICATES, COMPLETIONS, CRITERION_PROJECT, INSPECTION_TYPES};
use crate::write::{NO_CRITERION, PARTY_ROLES, POINTS, REGIMES, SOURCES, done, in_project, metadata, of_these};
use crate::write::{references, regime_code, window};
use crate::{
    ASBUILT, AsBuilt, HANDOVER, Handover, INSPECTION, Inspection, Linked, MATERIAL, Material, TEST, TestResult, link,
};

/// The optional text columns of a new record, in the order of its statement.
type Texts = Vec<Option<String>>;

fn texts(fields: &Fields, columns: &[(&str, usize)]) -> Result<Texts, Stop> {
    columns.iter().map(|&(name, most)| Ok(fields.get(name, stripped(0, most))?.optional())).collect()
}

fn title(fields: &Fields, name: &str) -> Result<String, Stop> {
    fields.get(name, stripped(1, 500))?.required()
}

fn choice(fields: &Fields, name: &str, allowed: &'static [&'static str], default: &str) -> Result<String, Stop> {
    fields.get(name, of_these(allowed))?.or(default.to_owned())
}

/// The element link: only a body without one is answered here.
fn unlinked(fields: &Fields) -> Result<(), Stop> {
    match fields.get("element", |value| Some(value.clone()))?.optional() {
        Some(_) => Err(Stop::Forward("a link to a model element")),
        None => Ok(()),
    }
}

fn meta(fields: &Fields) -> Result<Map<String, Value>, Stop> {
    fields.get("metadata", metadata)?.or(Map::new())
}

/// The criterion of the body. One that exists nowhere is worded differently by each service, so Python says it.
async fn criterion(change: &mut Change, criterion: Option<&str>, project: &str) -> Result<(), Stop> {
    let Some(criterion) = criterion else { return Ok(()) };
    let found: Option<String> =
        sqlx::query_scalar(CRITERION_PROJECT).bind(criterion).fetch_optional(change.db()).await?;
    if found.is_none() {
        return Err(Stop::Forward("a criterion that is not there"));
    }
    in_project(change, CRITERION_PROJECT, criterion, project, NO_CRITERION).await
}

/// The number after the highest canonical one of the project.
async fn next(change: &mut Change, sql: &'static str, project: &str, prefix: &str) -> Result<String, Stop> {
    let highest: i64 = sqlx::query_scalar(sql).bind(project).fetch_one(change.db()).await?;
    Ok(format!("{prefix}-{:03}", highest + 1))
}

macro_rules! highest {
    ($table:literal, $column:literal, $pattern:literal) => {
        concat!(
            "SELECT COALESCE(MAX(CAST(SUBSTR(",
            $column,
            ", 5) AS INTEGER)), 0)::bigint FROM ",
            $table,
            " WHERE project_id = $1 AND ",
            $column,
            " ~ '",
            $pattern,
            "'"
        )
    };
}

/// The new record, with the JSON columns in the order they were sent: Python does not read the row again.
async fn made<T: Linked>(
    ctx: &Ctx,
    mut change: Change,
    sql: &'static str,
    row: &str,
    sent: impl FnOnce(&mut T) -> Result<(), Stop>,
) -> Result<Written, Stop> {
    let found: T = sqlx::query_as(sql).bind(row).fetch_one(change.db()).await.map_err(failed)?;
    let mut rows = [found];
    link(ctx, &mut rows).await?;
    sent(&mut rows[0])?;
    let reply = Reply::json(&rows[0])?.created();
    done(change, reply)
}

// ── Inspections ──

pub struct NewInspection {
    project: String,
    kind: String,
    role: String,
    point: Option<String>,
    title: String,
    texts: Texts,
    criterion: Option<String>,
    scheduled: Option<String>,
    metadata: Map<String, Value>,
}

impl Input for NewInspection {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        unlinked(fields)?;
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            kind: fields.get("inspection_type", of_these(&INSPECTION_TYPES))?.required()?,
            role: choice(fields, "party_role", &PARTY_ROLES, "qc")?,
            point: fields.get("intervention_point", of_these(&POINTS))?.optional(),
            title: title(fields, "title")?,
            texts: texts(fields, &[("description", 10_000), ("location_description", 500), ("activity_id", 36)])?,
            criterion: fields.get("criterion_id", id)?.optional(),
            scheduled: fields.get("scheduled_at", stripped(0, 40))?.optional(),
            metadata: meta(fields)?,
        })
    }
}

pub async fn create_inspection(
    ctx: Ctx,
    user: Principal,
    new: NewInspection,
    mut change: Change,
) -> Result<Written, Stop> {
    criterion(&mut change, new.criterion.as_deref(), &new.project).await?;
    const HIGHEST: &str = highest!("oe_cc_inspection", "inspection_number", "^INS-[0-9]+$");
    let number = next(&mut change, HIGHEST, &new.project, "INS").await?;
    let row = new_id();
    let state = if new.scheduled.as_deref().is_some_and(|at| !at.is_empty()) { "scheduled" } else { "draft" };
    let sent = Value::Object(new.metadata);
    let mut insert = sqlx::query(
        "INSERT INTO oe_cc_inspection (id, created_at, updated_at, project_id, inspection_number, inspection_type, \
         party_role, intervention_point, title, description, location_description, activity_id, criterion_id, \
         status, scheduled_at, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15::text::json \
         FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(new.project)
    .bind(number)
    .bind(new.kind)
    .bind(new.role)
    .bind(new.point)
    .bind(new.title);
    for value in new.texts {
        insert = insert.bind(value);
    }
    insert
        .bind(new.criterion)
        .bind(state)
        .bind(new.scheduled)
        .bind(&user.id)
        .bind(dumps(&sent))
        .execute(change.db())
        .await?;
    made::<Inspection>(&ctx, change, INSPECTION, &row, |made| {
        made.metadata = Stored::sent(sent)?;
        Ok(())
    })
    .await
}

// ── Material records ──

pub struct NewMaterial {
    project: String,
    name: String,
    /// `material_type` to `product_code`
    product: Texts,
    certificate: Option<String>,
    /// `cert_number` to `dop_number`
    marks: Texts,
    ce: bool,
    ukca: bool,
    /// `issued_at` to `unit`
    trace: Texts,
    criterion: Option<String>,
    /// `po_id` to `gr_item_id`
    orders: Texts,
    status: String,
    received: Option<String>,
    metadata: Map<String, Value>,
}

impl Input for NewMaterial {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        unlinked(fields)?;
        let trace = texts(
            fields,
            &[
                ("issued_at", 40),
                ("valid_from", 40),
                ("valid_until", 40),
                ("batch_number", 120),
                ("heat_number", 120),
                ("lot_number", 120),
                ("quantity", 80),
                ("unit", 40),
            ],
        )?;
        window(trace[1].as_deref(), trace[2].as_deref())?;
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: title(fields, "name")?,
            product: texts(
                fields,
                &[
                    ("material_type", 80),
                    ("spec_grade", 255),
                    ("manufacturer", 255),
                    ("supplier", 255),
                    ("supplier_id", 36),
                    ("product_code", 255),
                ],
            )?,
            certificate: fields.get("cert_type", of_these(&CERTIFICATES))?.optional(),
            marks: texts(
                fields,
                &[("cert_number", 120), ("cert_issuer", 255), ("cert_document_id", 36), ("dop_number", 120)],
            )?,
            ce: fields.get("ce_marking", flag)?.or(false)?,
            ukca: fields.get("ukca_marking", flag)?.or(false)?,
            trace,
            criterion: fields.get("criterion_id", id)?.optional(),
            orders: texts(fields, &[("po_id", 36), ("gr_id", 36), ("gr_item_id", 36)])?,
            status: choice(fields, "status", &["draft", "submitted"], "draft")?,
            received: fields.get("received_at", stripped(0, 40))?.optional(),
            metadata: meta(fields)?,
        })
    }
}

pub async fn create_material(ctx: Ctx, user: Principal, new: NewMaterial, mut change: Change) -> Result<Written, Stop> {
    criterion(&mut change, new.criterion.as_deref(), &new.project).await?;
    const HIGHEST: &str = highest!("oe_cc_material_record", "record_number", "^MAT-[0-9]+$");
    let number = next(&mut change, HIGHEST, &new.project, "MAT").await?;
    let row = new_id();
    let sent = Value::Object(new.metadata);
    let mut insert = sqlx::query(
        "INSERT INTO oe_cc_material_record (id, created_at, updated_at, project_id, record_number, name, \
         material_type, spec_grade, manufacturer, supplier, supplier_id, product_code, cert_type, cert_number, \
         cert_issuer, cert_document_id, dop_number, ce_marking, ukca_marking, issued_at, valid_from, valid_until, \
         batch_number, heat_number, lot_number, quantity, unit, criterion_id, po_id, gr_id, gr_item_id, status, \
         received_at, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, $18, $19, $20, \
         $21, $22, $23, $24, $25, $26, $27, $28, $29, $30, $31, $32, $33::text::json FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(new.project)
    .bind(number)
    .bind(new.name);
    for value in new.product {
        insert = insert.bind(value);
    }
    insert = insert.bind(new.certificate);
    for value in new.marks {
        insert = insert.bind(value);
    }
    insert = insert.bind(new.ce).bind(new.ukca);
    for value in new.trace {
        insert = insert.bind(value);
    }
    insert = insert.bind(new.criterion);
    for value in new.orders {
        insert = insert.bind(value);
    }
    insert.bind(new.status).bind(new.received).bind(&user.id).bind(dumps(&sent)).execute(change.db()).await?;
    made::<Material>(&ctx, change, MATERIAL, &row, |made| {
        made.metadata = Stored::sent(sent)?;
        Ok(())
    })
    .await
}

// ── Lab tests ──

pub struct NewTest {
    project: String,
    title: String,
    description: Option<String>,
    material: Option<String>,
    inspection: Option<String>,
    criterion: Option<String>,
    /// `sample_id` to `lab_accreditation`
    lab: Texts,
    accredited: bool,
    /// `measured_value`, `unit`
    measured: Texts,
    age: Option<i32>,
    sampled: Option<String>,
    calibration: Option<String>,
    metadata: Map<String, Value>,
}

impl Input for NewTest {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        unlinked(fields)?;
        let age = fields.get("specimen_age_days", whole(0, i64::from(i32::MAX)))?.optional();
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            title: title(fields, "title")?,
            description: fields.get("description", stripped(0, 10_000))?.optional(),
            material: fields.get("material_record_id", id)?.optional(),
            inspection: fields.get("inspection_id", stripped(0, 36))?.optional(),
            criterion: fields.get("criterion_id", id)?.optional(),
            lab: texts(
                fields,
                &[("sample_id", 120), ("test_method", 255), ("lab_name", 255), ("lab_accreditation", 120)],
            )?,
            accredited: fields.get("is_accredited", flag)?.or(false)?,
            measured: texts(fields, &[("measured_value", 80), ("unit", 40)])?,
            age: age.and_then(|age| i32::try_from(age).ok()),
            sampled: fields.get("sampled_at", stripped(0, 40))?.optional(),
            calibration: fields.get("calibration_id", id)?.optional(),
            metadata: meta(fields)?,
        })
    }
}

pub async fn create_test(ctx: Ctx, user: Principal, new: NewTest, mut change: Change) -> Result<Written, Stop> {
    criterion(&mut change, new.criterion.as_deref(), &new.project).await?;
    if let Some(material) = &new.material {
        const SQL: &str = "SELECT project_id FROM oe_cc_material_record WHERE id = $1";
        let found: Option<String> = sqlx::query_scalar(SQL).bind(material).fetch_optional(change.db()).await?;
        if found.is_none() {
            return Err(Stop::Forward("a material record that is not there"));
        }
        in_project(&mut change, SQL, material, &new.project, "Material record not found in this project").await?;
    }
    const HIGHEST: &str = highest!("oe_cc_test_result", "result_number", "^TST-[0-9]+$");
    let number = next(&mut change, HIGHEST, &new.project, "TST").await?;
    let row = new_id();
    let sent = Value::Object(new.metadata);
    let mut insert = sqlx::query(
        "INSERT INTO oe_cc_test_result (id, created_at, updated_at, project_id, result_number, title, description, \
         material_record_id, inspection_id, criterion_id, sample_id, test_method, lab_name, lab_accreditation, \
         is_accredited, measured_value, unit, specimen_age_days, status, sampled_at, calibration_id, created_by, \
         metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, 'draft', $17, $18, \
         $19, $20::text::json FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(new.project)
    .bind(number)
    .bind(new.title)
    .bind(new.description)
    .bind(new.material)
    .bind(new.inspection)
    .bind(new.criterion);
    for value in new.lab {
        insert = insert.bind(value);
    }
    insert = insert.bind(new.accredited);
    for value in new.measured {
        insert = insert.bind(value);
    }
    insert
        .bind(new.age)
        .bind(new.sampled)
        .bind(new.calibration)
        .bind(&user.id)
        .bind(dumps(&sent))
        .execute(change.db())
        .await?;
    made::<TestResult>(&ctx, change, TEST, &row, |made| {
        made.metadata = Stored::sent(sent)?;
        Ok(())
    })
    .await
}

// ── As-built records ──

pub struct NewAsBuilt {
    project: String,
    location: Option<String>,
    title: String,
    /// `discipline`, `location_description`
    place: Texts,
    capture: String,
    /// `instrument`, `instrument_calibration_ref`
    instrument: Texts,
    accuracy: String,
    /// `accuracy_value` to `surveyed_by`
    survey: Texts,
    criterion: Option<String>,
    measured: Option<String>,
    source: String,
    /// `source_ref`, `deviation_map_uri`
    references: Texts,
    metadata: Map<String, Value>,
}

impl Input for NewAsBuilt {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        unlinked(fields)?;
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            location: fields.get("location_id", id)?.optional(),
            title: title(fields, "title")?,
            place: texts(fields, &[("discipline", 50), ("location_description", 500)])?,
            capture: choice(fields, "capture_method", &CAPTURES, "manual")?,
            instrument: texts(fields, &[("instrument", 255), ("instrument_calibration_ref", 120)])?,
            accuracy: choice(fields, "accuracy_class", &ACCURACIES, "standard")?,
            survey: texts(
                fields,
                &[
                    ("accuracy_value", 80),
                    ("accuracy_unit", 40),
                    ("coordinate_system", 120),
                    ("survey_date", 40),
                    ("surveyed_by", 255),
                ],
            )?,
            criterion: fields.get("criterion_id", id)?.optional(),
            measured: fields.get("measured_value", stripped(0, 80))?.optional(),
            source: choice(fields, "source_kind", &SOURCES, "manual")?,
            references: texts(fields, &[("source_ref", 36), ("deviation_map_uri", 2000)])?,
            metadata: meta(fields)?,
        })
    }
}

pub async fn create_asbuilt(ctx: Ctx, user: Principal, new: NewAsBuilt, mut change: Change) -> Result<Written, Stop> {
    criterion(&mut change, new.criterion.as_deref(), &new.project).await?;
    if let Some(location) = &new.location {
        const SQL: &str = "SELECT project_id FROM oe_locations_location WHERE id = $1";
        let found: Option<String> = sqlx::query_scalar(SQL).bind(location).fetch_optional(change.db()).await?;
        if found.as_deref() != Some(new.project.as_str()) {
            return Err(Stop::Forward("a location of another project, which Python words"));
        }
    }
    const HIGHEST: &str = highest!("oe_cc_asbuilt_record", "record_number", "^ASB-[0-9]+$");
    let number = next(&mut change, HIGHEST, &new.project, "ASB").await?;
    let row = new_id();
    let sent = Value::Object(new.metadata);
    let mut insert = sqlx::query(
        "INSERT INTO oe_cc_asbuilt_record (id, created_at, updated_at, project_id, record_number, location_id, \
         title, discipline, location_description, capture_method, instrument, instrument_calibration_ref, \
         accuracy_class, accuracy_value, accuracy_unit, coordinate_system, survey_date, surveyed_by, criterion_id, \
         measured_value, source_kind, source_ref, deviation_map_uri, status, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, $18, $19, $20, \
         $21, 'draft', $22, $23::text::json FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(new.project)
    .bind(number)
    .bind(new.location)
    .bind(new.title);
    for value in new.place {
        insert = insert.bind(value);
    }
    insert = insert.bind(new.capture);
    for value in new.instrument {
        insert = insert.bind(value);
    }
    insert = insert.bind(new.accuracy);
    for value in new.survey {
        insert = insert.bind(value);
    }
    insert = insert.bind(new.criterion).bind(new.measured).bind(new.source);
    for value in new.references {
        insert = insert.bind(value);
    }
    insert.bind(&user.id).bind(dumps(&sent)).execute(change.db()).await?;
    made::<AsBuilt>(&ctx, change, ASBUILT, &row, |made| {
        made.metadata = Stored::sent(sent)?;
        Ok(())
    })
    .await
}

// ── Handover packages ──

pub struct NewPackage {
    project: String,
    title: String,
    regime: String,
    completion: String,
    section: Option<String>,
    code: Option<String>,
    references: Value,
    metadata: Map<String, Value>,
}

impl Input for NewPackage {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        unlinked(fields)?;
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            title: title(fields, "title")?,
            regime: choice(fields, "completion_regime", &REGIMES, "taking_over")?,
            completion: choice(fields, "completion_type", &COMPLETIONS, "whole")?,
            section: fields.get("section_ref", stripped(0, 255))?.optional(),
            code: fields.get("regime_code", regime_code)?.optional(),
            // A list of null is stored as the JSON value.
            references: fields.get("package_refs", references)?.optional().unwrap_or(Value::Null),
            metadata: meta(fields)?,
        })
    }
}

pub async fn create_package(ctx: Ctx, user: Principal, new: NewPackage, mut change: Change) -> Result<Written, Stop> {
    const HIGHEST: &str = highest!("oe_cc_handover_package", "package_number", "^HOP-[0-9]+$");
    let number = next(&mut change, HIGHEST, &new.project, "HOP").await?;
    let row = new_id();
    let sent = Value::Object(new.metadata);
    sqlx::query(
        "INSERT INTO oe_cc_handover_package (id, created_at, updated_at, project_id, package_number, title, \
         completion_regime, completion_type, section_ref, regime_code, package_refs, status, gating_state, \
         open_ncr_count, unreleased_hold_count, completeness_pct, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::json, 'draft', 'blocked', 0, 0, 0, $10, \
         $11::text::json FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(new.project)
    .bind(number)
    .bind(new.title)
    .bind(new.regime)
    .bind(new.completion)
    .bind(new.section)
    .bind(new.code)
    .bind(dumps(&new.references))
    .bind(&user.id)
    .bind(dumps(&sent))
    .execute(change.db())
    .await?;
    made::<Handover>(&ctx, change, HANDOVER, &row, |made| {
        made.metadata = Stored::sent(sent)?;
        Ok(())
    })
    .await
}
