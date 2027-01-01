//! The volume calculations: the list, one with its drawing data, and confirming a draft. A result in
//! a declared coordinate system is left to Python, which names the system from its library.

use std::collections::BTreeSet;

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Refusal, Reply, Rule,
    Severity, State, Stop, Written, ask,
    body::{list, text},
    json::dumps,
    moment, new_id, projects,
    stored::{Fraction, Id, alike, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{page, round, rules};

pub(crate) fn declare(module: Module) -> Module {
    let read = Access::Project { permission: Some("survey.read"), rule: Rule::Shared };
    let by_record =
        Access::NoProject { permission: Some("survey.read"), reason: "the handler checks the project of the record" };
    let confirm =
        Access::NoProject { permission: Some("survey.write"), reason: "the handler checks the project of the record" };
    module
        .get("list_volumes", "/api/v1/surfaces-volumes/projects/{project_id}/volumes", read, State::On, listed)
        .get("get_volume", "/api/v1/surfaces-volumes/volumes/{volume_id}", by_record, State::On, one)
        .write_body(
            "confirm_volume",
            Method::POST,
            "/api/v1/surfaces-volumes/volumes/{volume_id}/confirm",
            confirm,
            State::On,
            confirm_volume,
        )
}

#[derive(Serialize)]
struct Finding {
    rule_id: String,
    severity: Severity,
    message: String,
    suggestion: Option<String>,
    element_ref: String,
}

#[derive(FromRow)]
struct Row {
    id: Id,
    project_id: Id,
    code: String,
    name: String,
    base_surface_id: Option<Id>,
    compare_surface_id: Option<Id>,
    base_name: String,
    compare_name: String,
    method: String,
    cell_size_m: Option<f64>,
    cell_auto: bool,
    boundary: Option<String>,
    material: String,
    swell_factor: f64,
    shrink_factor: f64,
    cut_m3: f64,
    fill_m3: f64,
    net_m3: f64,
    calc_area_m2: f64,
    covered_area_m2: f64,
    coverage_pct: f64,
    confidence: Option<Fraction>,
    crs_epsg: Option<i32>,
    accuracy_tier: Option<String>,
    status: String,
    confirmed_by: Option<Id>,
    confirmed_by_name: String,
    confirmed_at: Option<String>,
    override_reason: String,
    duplicated_from_id: Option<Id>,
    boq_position_id: Option<Id>,
    computed_at: Option<String>,
    created_at: Option<String>,
    heat: Option<String>,
    sections: Option<String>,
}

/// The volumes of which `$clause` is true; `$drawing` are the two columns only one volume shows.
macro_rules! volumes {
    ($drawing:literal, $clause:literal) => {
        concat!(
            "SELECT v.id, v.project_id, v.code, v.name, v.base_surface_id, v.compare_surface_id, v.base_name, ",
            "v.compare_name, v.method, v.cell_size_m::float8 AS cell_size_m, v.cell_auto, ",
            "v.boundary::text AS boundary, v.material, v.swell_factor::float8 AS swell_factor, ",
            "v.shrink_factor::float8 AS shrink_factor, v.cut_m3::float8 AS cut_m3, v.fill_m3::float8 AS fill_m3, ",
            "v.net_m3::float8 AS net_m3, v.calc_area_m2::float8 AS calc_area_m2, ",
            "v.covered_area_m2::float8 AS covered_area_m2, v.coverage_pct::float8 AS coverage_pct, v.confidence, ",
            "v.crs_epsg, v.accuracy_tier, v.status, v.confirmed_by, v.confirmed_by_name, ",
            moment!("v.confirmed_at"),
            " AS confirmed_at, v.override_reason, v.duplicated_from_id, v.boq_position_id, ",
            moment!("v.computed_at"),
            " AS computed_at, ",
            moment!("v.created_at"),
            " AS created_at, ",
            $drawing,
            " FROM oe_survey_volume v WHERE ",
            $clause
        )
    };
}

#[derive(Serialize)]
struct Volume {
    id: Id,
    project_id: Id,
    code: String,
    name: String,
    base_surface_id: Option<Id>,
    compare_surface_id: Option<Id>,
    base_name: String,
    compare_name: String,
    method: String,
    cell_size_m: Option<f64>,
    cell_auto: bool,
    boundary: Option<Vec<Vec<f64>>>,
    material: String,
    swell_factor: f64,
    shrink_factor: f64,
    cut_m3: f64,
    fill_m3: f64,
    net_m3: f64,
    loose_cut_m3: f64,
    fill_bank_m3: f64,
    calc_area_m2: f64,
    covered_area_m2: f64,
    coverage_pct: f64,
    confidence: Option<Fraction>,
    crs_epsg: Option<i32>,
    crs_name: &'static str,
    accuracy_tier: Option<String>,
    status: String,
    confirmed_by: Option<Id>,
    confirmed_by_name: String,
    confirmed_at: Option<String>,
    override_reason: String,
    duplicated_from_id: Option<Id>,
    boq_position_id: Option<Id>,
    computed_at: Option<String>,
    created_at: Option<String>,
    findings: Vec<Finding>,
}

#[derive(Serialize)]
struct Detail {
    #[serde(flatten)]
    volume: Volume,
    heat: Option<Value>,
    sections: Option<Value>,
}

/// The coverage a volume of the project has to reach: the project's own profile, else the workspace's.
async fn floor(db: &mut PgConnection, project: &str) -> Result<Option<f64>, Stop> {
    let profile: Option<Option<f64>> = sqlx::query_scalar(
        "SELECT coverage_min_pct::float8 FROM oe_survey_profile WHERE project_id = $1 OR project_id IS NULL \
         ORDER BY project_id NULLS LAST LIMIT 1",
    )
    .bind(project)
    .fetch_optional(db)
    .await
    .map_err(failed)?;
    Ok(profile.flatten())
}

async fn findings(
    ctx: &Ctx,
    db: &mut PgConnection,
    row: &Row,
    floor: Option<f64>,
    locale: &str,
) -> Result<Vec<Finding>, Stop> {
    let sent: Option<Option<String>> = sqlx::query_scalar(
        "SELECT details ->> 'quantity_kind' FROM oe_survey_volume_event \
         WHERE volume_id = $1 AND action = 'sent_boq' ORDER BY created_at DESC, id DESC LIMIT 1",
    )
    .bind(&row.id.0)
    .fetch_optional(db)
    .await
    .map_err(failed)?;
    let subject = rules::Subject {
        code: row.code.clone(),
        coverage_pct: row.coverage_pct,
        coverage_min_pct: floor,
        accuracy_tier: row.accuracy_tier.clone(),
        override_reason: row.override_reason.clone(),
        last_sent: sent.flatten().unwrap_or_default(),
    };
    Ok(rules::RULES
        .report(ctx, locale, &subject)?
        .into_iter()
        .map(|finding| Finding {
            rule_id: finding.rule_id,
            severity: finding.severity,
            message: finding.message,
            suggestion: finding.suggestion,
            element_ref: finding.element_ref,
        })
        .collect())
}

fn parsed<T: serde::de::DeserializeOwned>(text: Option<&str>) -> Result<Option<T>, Stop> {
    let Some(text) = text.filter(|text| *text != "null") else { return Ok(None) };
    serde_json::from_str(text).map(Some).map_err(|_| Stop::Forward("a stored drawing of another shape"))
}

/// `_out`
async fn shown(ctx: &Ctx, db: &mut PgConnection, row: Row, floor: Option<f64>, locale: &str) -> Result<Volume, Stop> {
    if row.crs_epsg.is_some_and(|code| code != 0) {
        return Err(Stop::Forward("the name of a coordinate system comes from the library"));
    }
    let findings = findings(ctx, db, &row, floor, locale).await?;
    let or_one = |factor: f64| if factor == 0.0 { 1.0 } else { factor };
    Ok(Volume {
        boundary: parsed(row.boundary.as_deref())?,
        loose_cut_m3: round(row.cut_m3 * or_one(row.swell_factor), 3)?,
        fill_bank_m3: round(row.fill_m3 / or_one(row.shrink_factor), 3)?,
        swell_factor: or_one(row.swell_factor),
        shrink_factor: or_one(row.shrink_factor),
        crs_name: "",
        findings,
        id: row.id,
        project_id: row.project_id,
        code: row.code,
        name: row.name,
        base_surface_id: row.base_surface_id,
        compare_surface_id: row.compare_surface_id,
        base_name: row.base_name,
        compare_name: row.compare_name,
        method: row.method,
        cell_size_m: row.cell_size_m,
        cell_auto: row.cell_auto,
        material: row.material,
        cut_m3: row.cut_m3,
        fill_m3: row.fill_m3,
        net_m3: row.net_m3,
        calc_area_m2: row.calc_area_m2,
        covered_area_m2: row.covered_area_m2,
        coverage_pct: row.coverage_pct,
        confidence: row.confidence,
        crs_epsg: row.crs_epsg,
        accuracy_tier: row.accuracy_tier,
        status: row.status,
        confirmed_by: row.confirmed_by,
        confirmed_by_name: row.confirmed_by_name,
        confirmed_at: row.confirmed_at,
        override_reason: row.override_reason,
        duplicated_from_id: row.duplicated_from_id,
        boq_position_id: row.boq_position_id,
        computed_at: row.computed_at,
        created_at: row.created_at,
    })
}

async fn detail(ctx: &Ctx, db: &mut PgConnection, id: &str, locale: &str) -> Result<Detail, Stop> {
    let row: Row = sqlx::query_as(volumes!("v.heat::text AS heat, v.sections::text AS sections", "v.id = $1"))
        .bind(id)
        .fetch_one(&mut *db)
        .await
        .map_err(failed)?;
    let drawing = |text: Option<&str>| -> Result<Option<Value>, Stop> {
        let value: Option<Value> = parsed(text)?;
        if value.as_ref().is_some_and(|value| !alike(value)) {
            return Err(Stop::Forward("a stored drawing with numbers Python may write in another form"));
        }
        Ok(value)
    };
    let heat = drawing(row.heat.as_deref())?;
    let sections = drawing(row.sections.as_deref())?;
    let floor = floor(db, &row.project_id.0).await?;
    Ok(Detail { volume: shown(ctx, db, row, floor, locale).await?, heat, sections })
}

fn locale(ctx: &Ctx) -> Result<&str, Stop> {
    Ok(ask::text(ctx, "locale", 0, 10)?.unwrap_or("en"))
}

async fn listed(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let locale = locale(&ctx)?;
    let mut db = ctx.pool.acquire().await?;
    let rows: Vec<Row> =
        sqlx::query_as(volumes!("NULL::text AS heat, NULL::text AS sections", "v.project_id = $1 ORDER BY v.code"))
            .bind(project)
            .fetch_all(&mut *db)
            .await
            .map_err(failed)?;
    let floor = floor(&mut db, project).await?;
    let mut volumes = Vec::with_capacity(rows.len());
    for row in rows {
        volumes.push(shown(&ctx, &mut db, row, floor, locale).await?);
    }
    page(&ctx, volumes)
}

/// The project of the volume in the path, if the user may open it.
async fn project_of(ctx: &Ctx, user: &Principal, db: &mut PgConnection, lock: &'static str) -> Result<String, Stop> {
    let project: Option<String> =
        sqlx::query_scalar(lock).bind(ctx.id("volume_id")?).fetch_optional(db).await.map_err(failed)?;
    let project = project.ok_or(Stop::Forward("Python translates this refusal"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(project)
}

async fn one(ctx: Ctx, user: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    project_of(&ctx, &user, &mut db, "SELECT project_id FROM oe_survey_volume WHERE id = $1").await?;
    let detail = detail(&ctx, &mut db, ctx.id("volume_id")?, locale(&ctx)?).await?;
    Reply::json(&detail)
}

struct Acknowledge(Vec<String>);

impl Input for Acknowledge {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("acknowledge", list(0, 20, text(0, usize::MAX)))?.or(Vec::new())?))
    }
}

#[derive(FromRow)]
struct Figures {
    method: String,
    cell_size_m: Option<f64>,
    cell_auto: bool,
    swell_factor: f64,
    shrink_factor: f64,
    boundary: bool,
    cut_m3: f64,
    fill_m3: f64,
    coverage_pct: f64,
}

async fn confirm_volume(ctx: Ctx, user: Principal, new: Acknowledge, mut change: Change) -> Result<Written, Stop> {
    if !ctx.holds(&user, "survey.confirm")? {
        return Err(Stop::Forward("who may confirm is for Python to say"));
    }
    let sql = "SELECT project_id FROM oe_survey_volume WHERE id = $1 FOR NO KEY UPDATE";
    let project = project_of(&ctx, &user, change.db(), sql).await?;
    let id = ctx.id("volume_id")?;
    let locale = locale(&ctx)?;
    let row: Row = sqlx::query_as(volumes!("NULL::text AS heat, NULL::text AS sections", "v.id = $1"))
        .bind(id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    if row.status != "draft" {
        let text = "A confirmed result is locked: duplicate it to change anything";
        return Err(Refusal::new(StatusCode::CONFLICT, text).into());
    }
    let coverage_floor = floor(change.db(), &project).await?;
    let found = findings(&ctx, change.db(), &row, coverage_floor, locale).await?;
    let errors: Vec<&str> =
        found.iter().filter(|f| f.severity == Severity::Error).map(|f| f.rule_id.as_str()).collect();
    if !errors.is_empty() {
        let text = format!("Fix {} before confirming", errors.join(", "));
        return Err(Refusal::new(StatusCode::CONFLICT, text).into());
    }
    let warnings: BTreeSet<&str> =
        found.iter().filter(|f| f.severity == Severity::Warning).map(|f| f.rule_id.as_str()).collect();
    let missing: Vec<&str> = warnings.iter().copied().filter(|rule| !new.0.iter().any(|given| given == rule)).collect();
    if !missing.is_empty() {
        let text = format!("Acknowledge {} before confirming", missing.join(", "));
        return Err(Refusal::new(StatusCode::CONFLICT, text).into());
    }
    let acknowledged = json!(warnings);
    // Python looks the name up between the two, which writes the first half.
    sqlx::query(
        "UPDATE oe_survey_volume SET status = 'confirmed', confirmed_by = $2, updated_at = clock_timestamp() \
         WHERE id = $1",
    )
    .bind(id)
    .bind(&user.id)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let name: Option<String> =
        sqlx::query_scalar("SELECT COALESCE(NULLIF(full_name, ''), email, '') FROM oe_users_user WHERE id = $1")
            .bind(&user.id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let name = name.unwrap_or_default();
    sqlx::query(
        "UPDATE oe_survey_volume SET confirmed_by_name = $2, confirmed_at = clock_timestamp(), \
         acknowledged = $3::text::json, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .bind(&name)
    .bind(dumps(&acknowledged))
    .execute(change.db())
    .await
    .map_err(failed)?;
    sqlx::query(
        "INSERT INTO oe_survey_volume_event (id, created_at, updated_at, project_id, volume_id, action, \
         target_type, target_id, quantity, details, user_id, user_name) SELECT $1, t, t, $2, $3, 'confirmed', '', \
         '', (SELECT cut_m3 FROM oe_survey_volume WHERE id = $3), $4::text::json, $5, $6 FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(&project)
    .bind(id)
    .bind(dumps(&json!({ "acknowledged": acknowledged })))
    .bind(&user.id)
    .bind(&name)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let figures: Figures = sqlx::query_as(
        "SELECT method, cell_size_m::float8 AS cell_size_m, cell_auto, swell_factor::float8 AS swell_factor, \
         shrink_factor::float8 AS shrink_factor, COALESCE(boundary::text NOT IN ('null', '[]'), false) AS boundary, \
         cut_m3::float8 AS cut_m3, fill_m3::float8 AS fill_m3, coverage_pct::float8 AS coverage_pct \
         FROM oe_survey_volume WHERE id = $1",
    )
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let details: Map<String, Value> = json!({
        "code": row.code, "project_id": project, "acknowledged": acknowledged, "method": figures.method,
        "cell_size_m": figures.cell_size_m, "cell_auto": figures.cell_auto, "swell_factor": figures.swell_factor,
        "shrink_factor": figures.shrink_factor, "boundary": figures.boundary, "cut_m3": figures.cut_m3,
        "fill_m3": figures.fill_m3, "coverage_pct": figures.coverage_pct,
    })
    .as_object()
    .cloned()
    .unwrap_or_default();
    let audit = approve(&mut change, &user, id.to_owned(), details).await?;
    let reply = Reply::json(&detail(&ctx, change.db(), id, locale).await?)?;
    Ok(change.done(reply, History::Rows(vec![audit]), Events::Silent("confirming publishes nothing")))
}

/// The audit row Python writes for it, which the history shows too.
async fn approve(
    change: &mut Change,
    user: &Principal,
    id: String,
    details: Map<String, Value>,
) -> Result<Activity, Stop> {
    sqlx::query(
        "INSERT INTO oe_core_audit_log (id, created_at, updated_at, action, entity_type, entity_id, user_id, details) \
         SELECT $1, now, now, 'approve', 'survey_volume', $2, $3, $4::text::json FROM clock_timestamp() now",
    )
    .bind(new_id())
    .bind(&id)
    .bind(&user.id)
    .bind(dumps(&Value::Object(details.clone())))
    .execute(change.db())
    .await
    .map_err(failed)?;
    Ok(Activity {
        entity_type: "survey_volume",
        entity_id: id,
        action: "approve",
        module: Some("audit_legacy_shim"),
        metadata: details,
    })
}
