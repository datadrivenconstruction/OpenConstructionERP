//! The document list, the saved measurements and what an AI run found.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask,
    json::truthy,
    moment,
    num::sure,
    projects,
    stored::{Id, Record, Stored, failed},
    text::is_id,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::READ;

const MISSING: Stop = Stop::Forward("Python words this refusal");

pub(crate) fn routes(module: Module) -> Module {
    let by = Access::NoProject {
        permission: Some(READ),
        reason: "the handler checks the project of the record or of the query",
    };
    let of_project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    module
        .get("list_documents", "/api/v1/takeoff/documents/", by, State::On, documents)
        .get("list_measurements", "/api/v1/takeoff/measurements/", of_project, State::On, measurements)
        .get("measurement_summary", "/api/v1/takeoff/measurements/summary/", of_project, State::On, summary)
        .get("get_measurement", "/api/v1/takeoff/measurements/{measurement_id}", by, State::On, measurement)
        .get("get_run", "/api/v1/takeoff/ai-takeoff/runs/{run_id}", by, State::On, pipeline_run)
        .get("list_candidates", "/api/v1/takeoff/ai-takeoff/runs/{run_id}/candidates/", by, State::On, candidates)
        .get("plan_read_get_run", "/api/v1/takeoff/plan-read/runs/{run_id}", by, State::On, plan_run)
        .get("plan_read_proposals", "/api/v1/takeoff/plan-read/runs/{run_id}/proposals", by, State::On, proposals)
}

#[derive(FromRow)]
struct Document {
    id: Id,
    filename: String,
    pages: i32,
    size_bytes: i32,
    status: String,
    page_data: Stored<Vec<Value>>,
    metadata: Stored<Record>,
    uploaded_at: Option<String>,
}

/// `$1` the named project; without one `$2` the caller and `$3` whether an administrator.
const DOCUMENTS: &str = concat!(
    "SELECT d.id, d.filename, d.pages, d.size_bytes, d.status, ",
    "COALESCE(NULLIF(d.page_data::text, 'null'), '[]') AS page_data, ",
    "COALESCE(NULLIF(d.metadata::text, 'null'), '{}') AS metadata, ",
    // `datetime.isoformat()`.
    "replace(",
    moment!("d.created_at"),
    ", 'Z', '+00:00') AS uploaded_at FROM oe_takeoff_document d ",
    "WHERE CASE WHEN $1::text IS NOT NULL THEN d.project_id = $1 ELSE d.owner_id = $2 OR d.project_id IN ",
    "(SELECT j.id FROM oe_projects_project j WHERE j.status <> 'archived' AND ($3 OR j.owner_id = $2 ",
    "OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id ",
    "WHERE m.user_id = $2) ",
    "OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) ",
    "IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $2))) END ",
    "ORDER BY d.created_at DESC, d.id LIMIT 50"
);

const SHAPE: Stop = Stop::Forward("page records that Python reads its own way");

fn number(value: &Value) -> Result<i64, Stop> {
    value.as_i64().ok_or(SHAPE)
}

/// `no_text_layer_info`.
fn without_text(pages: &[Value], meta: &Record) -> Result<(i64, Vec<i64>), Stop> {
    let mut missing = Vec::new();
    for (at, page) in pages.iter().enumerate() {
        let Some(page) = page.as_object() else { continue };
        let has_text = match (page.get("has_text"), page.get("text")) {
            (Some(flag), _) => truthy(flag),
            (None, None) => false,
            (None, Some(Value::String(text))) => !text.trim().is_empty(),
            (None, Some(_)) => return Err(SHAPE),
        };
        if !has_text {
            missing.push(match page.get("page") {
                Some(value) => number(value)?,
                None => i64::try_from(at + 1).map_err(|_| SHAPE)?,
            });
        }
    }
    if !missing.is_empty() {
        return Ok((i64::try_from(missing.len()).map_err(|_| SHAPE)?, missing));
    }
    if let Some(Value::Array(list)) = meta.get("pages_without_text_list")
        && !list.is_empty()
    {
        let numbers = list.iter().filter(|n| n.is_number()).map(number).collect::<Result<Vec<_>, _>>()?;
        return Ok((i64::try_from(numbers.len()).map_err(|_| SHAPE)?, numbers));
    }
    match meta.get("pages_without_text") {
        Some(count @ Value::Number(_)) => {
            let count = number(count)?;
            Ok((count.max(0), Vec::new()))
        }
        _ => Ok((0, Vec::new())),
    }
}

async fn documents(ctx: Ctx, user: Principal) -> Outcome {
    let project = match ctx.query("project_id") {
        None | Some("") => None,
        Some(_) => ask::id(&ctx, "project_id")?,
    };
    if let Some(project) = project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let found: Vec<Document> = sqlx::query_as(DOCUMENTS)
        .bind(project)
        .bind(&user.id)
        .bind(user.is_admin())
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut rows = Vec::with_capacity(found.len());
    for doc in found {
        // Whether a parse is queued or has died is known to the Python process.
        if doc.status == "processing" {
            return Err(Stop::Forward("a parse under way is followed by Python"));
        }
        let meta = &doc.metadata.0;
        let of = |key: &str| meta.get(key).cloned().unwrap_or(Value::Null);
        let started = meta.get("parse_started_at").filter(|v| truthy(v)).cloned();
        let (count, list) = without_text(&doc.page_data.0, meta)?;
        rows.push(json!({
            "id": doc.id,
            "filename": doc.filename,
            "pages": doc.pages,
            "size_bytes": doc.size_bytes,
            "status": doc.status,
            "stage": of("stage"),
            "processing_started_at": started.unwrap_or_else(|| of("processing_started_at")),
            "queue_ahead": null,
            "error_code": of("error_code"),
            "uploaded_at": doc.uploaded_at,
            "pages_without_text": count,
            "pages_without_text_list": list,
        }));
    }
    Reply::json(&rows)
}

#[derive(Serialize, FromRow)]
struct Measurement {
    id: Id,
    project_id: Id,
    document_id: Option<String>,
    page: i32,
    r#type: String,
    group_name: String,
    group_color: Option<String>,
    annotation: Option<String>,
    points: Stored<Vec<Record>>,
    measurement_value: Option<f64>,
    measurement_unit: String,
    depth: Option<f64>,
    volume: Option<f64>,
    perimeter: Option<f64>,
    count_value: Option<i32>,
    scale_pixels_per_unit: Option<f64>,
    scale_source: Option<String>,
    scale_id: Option<String>,
    version: i32,
    linked_boq_position_id: Option<String>,
    drawing_document_id: Option<String>,
    drawing_sheet_id: Option<String>,
    drawing_number: Option<String>,
    drawing_title: Option<String>,
    drawing_revision: Option<String>,
    is_deduction: bool,
    source: Option<String>,
    review_status: Option<String>,
    confidence: Option<f64>,
    metadata: Stored<Record>,
    created_by: String,
    created_at: String,
    updated_at: String,
}

impl Measurement {
    /// Every number is one that both sides write alike.
    fn checked(self) -> Result<Self, Stop> {
        for number in [
            self.measurement_value,
            self.depth,
            self.volume,
            self.perimeter,
            self.scale_pixels_per_unit,
            self.confidence,
        ]
        .into_iter()
        .flatten()
        {
            sure(number)?;
        }
        Ok(self)
    }
}

macro_rules! select_measurements {
    ($rest:literal) => {
        concat!(
            "SELECT m.id, m.project_id, m.document_id, m.page, m.type, m.group_name, m.group_color, m.annotation, ",
            "COALESCE(NULLIF(m.points::text, 'null'), '[]') AS points, ",
            "m.measurement_value::float8 AS measurement_value, m.measurement_unit, m.depth::float8 AS depth, ",
            "m.volume::float8 AS volume, m.perimeter::float8 AS perimeter, m.count_value, ",
            "m.scale_pixels_per_unit::float8 AS scale_pixels_per_unit, m.scale_source, m.scale_id, ",
            "COALESCE(NULLIF(m.version, 0), 1) AS version, m.linked_boq_position_id, m.drawing_document_id, ",
            "m.drawing_sheet_id, m.drawing_number, m.drawing_title, m.drawing_revision, ",
            "COALESCE(m.is_deduction, false) AS is_deduction, m.source, m.review_status, ",
            "m.confidence::float8 AS confidence, COALESCE(NULLIF(m.metadata::text, 'null'), '{}') AS metadata, ",
            "m.created_by, ",
            moment!("m.created_at"),
            " AS created_at, ",
            moment!("m.updated_at"),
            " AS updated_at FROM oe_takeoff_measurement m ",
            $rest
        )
    };
}

const LIST: &str = select_measurements!(
    "WHERE m.project_id = $1 AND m.review_status <> 'rejected' AND ($2::text IS NULL OR m.document_id = $2) \
     AND ($3::bigint IS NULL OR m.page = $3) AND ($4::text IS NULL OR m.group_name = $4) \
     AND ($5::text IS NULL OR m.type = $5) ORDER BY m.created_at DESC, m.id LIMIT $6 OFFSET $7"
);
const ONE: &str = select_measurements!("WHERE m.id = $1");
const OF_RUN: &str =
    select_measurements!("WHERE m.metadata::json ->> 'ai_takeoff_run_id' = $1 ORDER BY m.created_at DESC, m.id");

fn checked(rows: Vec<Measurement>) -> Result<Vec<Measurement>, Stop> {
    rows.into_iter().map(Measurement::checked).collect()
}

async fn measurements(ctx: Ctx, _: Principal) -> Outcome {
    let page = ask::whole(&ctx, "page", 1, i64::from(i32::MAX))?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(200);
    let rows: Vec<Measurement> = sqlx::query_as(LIST)
        .bind(ctx.project()?)
        .bind(ctx.query("document_id"))
        .bind(page)
        .bind(ctx.query("group"))
        .bind(ctx.query("type"))
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&checked(rows)?)
}

/// Counts one more under this name. The names stay in the order of the rows, as in a `dict`.
fn count(counts: &mut Map<String, Value>, name: String) {
    let so_far = counts.get(&name).and_then(Value::as_u64).unwrap_or(0);
    counts.insert(name, (so_far + 1).into());
}

async fn summary(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<(String, String, i32)> = sqlx::query_as(
        "SELECT type, group_name, page FROM oe_takeoff_measurement \
         WHERE project_id = $1 AND review_status = 'confirmed'",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let (mut types, mut groups, mut pages) = (Map::new(), Map::new(), Map::new());
    let total = rows.len();
    for (kind, group, page) in rows {
        count(&mut types, kind);
        count(&mut groups, group);
        count(&mut pages, page.to_string());
    }
    Reply::json(&json!({ "total_measurements": total, "by_type": types, "by_group": groups, "by_page": pages }))
}

async fn measurement(ctx: Ctx, user: Principal) -> Outcome {
    let row: Measurement = sqlx::query_as(ONE)
        .bind(ctx.id("measurement_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?
        .ok_or(MISSING)?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row.checked()?)
}

#[derive(Serialize, FromRow)]
struct Run {
    id: Id,
    status: String,
    project_id: Id,
    document_id: Option<String>,
    page: i32,
    mode: String,
    provider: Option<String>,
    model_used: Option<String>,
    total_tokens: i32,
    #[sqlx(skip)]
    cost_usd_estimate: String,
    duration_ms: i32,
    proposal_count: i32,
    accepted_count: i32,
    validation_report: Stored<Option<Record>>,
    failure_reason: Option<String>,
    created_at: Option<String>,
    #[serde(skip)]
    cost: f64,
    #[serde(skip)]
    metadata: Stored<Record>,
}

const RUN: &str = concat!(
    "SELECT r.id, r.status, r.project_id, r.document_id, r.page, r.mode, r.provider, r.model_used, r.total_tokens, ",
    "r.duration_ms, r.proposal_count, r.accepted_count, ",
    "COALESCE(r.validation_report::text, 'null') AS validation_report, r.failure_reason, ",
    moment!("r.created_at"),
    " AS created_at, COALESCE(r.cost_usd_estimate, 0)::float8 AS cost, ",
    "COALESCE(NULLIF(r.metadata::text, 'null'), '{}') AS metadata FROM oe_ai_takeoff_run r WHERE r.id = $1"
);

/// The run of the path, for a caller who may open its project.
async fn run(ctx: &Ctx, user: &Principal) -> Result<Run, Stop> {
    let mut run: Run =
        sqlx::query_as(RUN).bind(ctx.id("run_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?.ok_or(MISSING)?;
    projects::check(&ctx.pool, &run.project_id.0, user, Rule::Shared).await?;
    run.cost = sure(run.cost)?;
    // Python's `str` of the float, which is what its `Decimal` keeps.
    run.cost_usd_estimate = format!("{:?}", run.cost);
    Ok(run)
}

async fn pipeline_run(ctx: Ctx, user: Principal) -> Outcome {
    let run = run(&ctx, &user).await?;
    if run.mode != "pipeline" {
        return Err(MISSING);
    }
    let meta = &run.metadata.0;
    let of = |key: &str| meta.get(key).cloned().unwrap_or(Value::Null);
    let or = |key: &str, empty: Value| meta.get(key).filter(|v| truthy(v)).cloned().unwrap_or(empty);
    let filter = or("filter", json!({}));
    let units = filter.as_object().ok_or(Stop::Forward("a filter of another shape"))?;
    let units = units.get("unit_system").cloned().unwrap_or_else(|| json!("metric"));
    Reply::json(&json!({
        "id": run.id,
        "status": run.status,
        "project_id": run.project_id,
        "document_id": run.document_id,
        "page": run.page,
        "profile_key": of("profile_key"),
        "pipeline": of("pipeline"),
        "quality": of("quality"),
        "stages": or("stages", json!([])),
        "legend": or("legend", json!([])),
        "notes": or("notes", json!([])),
        "unsure_count": meta.get("unsure_count").cloned().unwrap_or_else(|| json!(0)),
        "filter": of("filter"),
        "unit_system": units,
        "provider": run.provider,
        "model_used": run.model_used,
        "provider_source": of("provider_source"),
        "total_tokens": run.total_tokens,
        "cost_usd_estimate": run.cost,
        "duration_ms": run.duration_ms,
        "proposal_count": run.proposal_count,
        "accepted_count": run.accepted_count,
        "failure_reason": run.failure_reason,
        "overrides": or("overrides", json!({})),
        "scale_source": of("scale_source"),
    }))
}

async fn found(ctx: &Ctx, run: &Run) -> Result<Vec<Measurement>, Stop> {
    let rows: Vec<Measurement> = sqlx::query_as(OF_RUN).bind(&run.id.0).fetch_all(&ctx.pool).await.map_err(failed)?;
    checked(rows)
}

async fn candidates(ctx: Ctx, user: Principal) -> Outcome {
    let run = run(&ctx, &user).await?;
    if run.mode != "pipeline" {
        return Err(MISSING);
    }
    let mut rows = Vec::new();
    for item in found(&ctx, &run).await? {
        let meta = &item.metadata.0;
        let of = |key: &str| meta.get(key).cloned().unwrap_or(Value::Null);
        rows.push(json!({
            "id": item.id,
            "type": item.r#type,
            "page": item.page,
            "points": item.points,
            "value": item.measurement_value,
            "unit": item.measurement_unit,
            "count": item.count_value,
            "annotation": item.annotation,
            "group_name": item.group_name,
            "confidence": item.confidence,
            "review_status": item.review_status,
            "class_key": of("class_key"),
            "legend_label": of("legend_label"),
            "match": of("match"),
            "stage": of("stage"),
            "reason": of("reason"),
            "unsure": meta.get("unsure").is_some_and(truthy),
            "unsure_reasons": meta.get("unsure_reasons").filter(|v| truthy(v)).cloned().unwrap_or_else(|| json!([])),
            "depth_m": of("depth_m"),
            "volume_m3": of("volume_m3"),
            "review": of("review"),
            "provenance": of("provenance"),
            "boq_section": of("boq_section"),
            "linked_boq_position_id": item.linked_boq_position_id,
        }));
    }
    Reply::json(&json!({ "candidates": rows }))
}

async fn plan_run(ctx: Ctx, user: Principal) -> Outcome {
    let run = run(&ctx, &user).await?;
    if run.document_id.as_deref().is_some_and(|d| !d.is_empty() && !is_id(d)) {
        return Err(Stop::Forward("a document id in another spelling"));
    }
    Reply::json(&run)
}

async fn proposals(ctx: Ctx, user: Principal) -> Outcome {
    let run = run(&ctx, &user).await?;
    Reply::json(&found(&ctx, &run).await?)
}
