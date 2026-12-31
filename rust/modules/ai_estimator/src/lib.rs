//! The AI estimator: a run, its work groups and its timeline, as stored, and a person's edit of a
//! group. Everything that asks a model or matches stays with Python.

use std::collections::BTreeMap;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Fraction, Id, Record, Stored, failed, plain},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

const UNSURE: Stop = Stop::Forward("Python words or reads this");

#[must_use]
pub fn module() -> Module {
    let read = Access::NoProject {
        permission: Some("ai_estimator.read"),
        reason: "the handler checks the project the run belongs to",
    };
    let listed = Access::NoProject {
        permission: Some("ai_estimator.read"),
        reason: "the handler checks the project asked for, or lists only those of the user",
    };
    Module::new("ai_estimator")
        .shipped("get_meta", "/api/v1/ai-estimator/meta", Access::Permission("ai_estimator.read"))
        .shipped("list_catalogues", "/api/v1/ai-estimator/catalogues", Access::Permission("ai_estimator.read"))
        .shipped("list_project_types", "/api/v1/ai-estimator/project-types", Access::Permission("ai_estimator.read"))
        .get("list_runs", "/api/v1/ai-estimator/runs", listed, State::On, list_runs)
        .reading(|ctx| runs_asked(ctx).map(drop))
        .get("get_run", "/api/v1/ai-estimator/runs/{run_id}", read, State::On, get_run)
        .get("list_groups", "/api/v1/ai-estimator/runs/{run_id}/groups", read, State::On, list_groups)
        .get("get_group", "/api/v1/ai-estimator/runs/{run_id}/groups/{group_id}", read, State::On, get_group)
        .get("get_steps", "/api/v1/ai-estimator/runs/{run_id}/steps", read, State::On, get_steps)
        .write_body(
            "update_group",
            Method::PATCH,
            "/api/v1/ai-estimator/runs/{run_id}/groups/{group_id}",
            Access::NoProject {
                permission: Some("ai_estimator.run"),
                reason: "the handler checks the project the run belongs to",
            },
            State::On,
            write::group,
        )
}

/// The run of the path, after its project is checked.
async fn run_of<'a>(ctx: &'a Ctx, user: &Principal) -> Result<&'a str, Stop> {
    let run = ctx.id("run_id")?;
    let project: Option<Id> = sqlx::query_scalar("SELECT project_id FROM oe_ai_estimator_run WHERE id = $1")
        .bind(run)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let project = project.ok_or(UNSURE)?;
    projects::check(&ctx.pool, &project.0, user, Rule::Shared).await?;
    Ok(run)
}

/// A decimal in the one spelling `format(Decimal(text), "f")` gives back unchanged.
fn plain_decimal(text: &str) -> bool {
    let digits = text.strip_prefix('-').unwrap_or(text);
    let (whole, fraction) = digits.split_once('.').map_or((digits, None), |(w, f)| (w, Some(f)));
    let all_digits = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
    all_digits(whole)
        && (whole == "0" || !whole.starts_with('0'))
        && fraction.is_none_or(all_digits)
        && !(text.starts_with('-') && digits.bytes().all(|b| b == b'0' || b == b'.'))
        && digits.len() <= 27
}

fn above_zero(text: &str) -> bool {
    !text.starts_with('-') && text.bytes().any(|b| matches!(b, b'1'..=b'9'))
}

/// The number as Python writes a `float` it keeps.
fn written(number: f64) -> Result<String, Stop> {
    if !plain(number) {
        return Err(UNSURE);
    }
    serde_json::to_string(&number).map_err(|_| UNSURE)
}

#[derive(Serialize, FromRow)]
struct Run {
    id: Id,
    project_id: Id,
    user_id: Id,
    name: Option<String>,
    agent_name: Option<String>,
    status: String,
    current_stage: String,
    checkpoints: Stored<Record>,
    source_inputs: Stored<Record>,
    detected_source: Stored<Record>,
    suggested_config: Stored<Record>,
    catalogue_id: Option<String>,
    region: Option<String>,
    currency: Option<String>,
    group_by: Stored<Vec<String>>,
    construction_stage: Option<String>,
    provider: Option<String>,
    model_used: Option<String>,
    total_tokens: i32,
    #[sqlx(skip)]
    cost_usd_estimate: String,
    #[serde(skip)]
    cost: f64,
    duration_ms: i32,
    validation_report: Option<Stored<Option<Record>>>,
    grand_total: Option<String>,
    currency_subtotals: Stored<Record>,
    completeness_score: Option<Fraction>,
    boq_id: Option<Id>,
    failure_reason: Option<String>,
    created_at: String,
    updated_at: String,
}

macro_rules! or_empty {
    ($column:literal, $empty:literal) => {
        concat!("COALESCE(NULLIF(r.", $column, "::text, 'null'), '", $empty, "') AS ", $column, ", ")
    };
}

const RUN: &str = concat!(
    "SELECT r.id, r.project_id, r.user_id, r.name, r.agent_name, r.status, r.current_stage, ",
    or_empty!("checkpoints", "{}"),
    or_empty!("source_inputs", "{}"),
    or_empty!("detected_source", "{}"),
    or_empty!("suggested_config", "{}"),
    or_empty!("group_by", "[]"),
    or_empty!("currency_subtotals", "{}"),
    "r.catalogue_id, r.region, r.currency, r.construction_stage, r.provider, r.model_used, r.total_tokens, ",
    "r.cost_usd_estimate::float8 AS cost, r.duration_ms, r.validation_report::text AS validation_report, ",
    "r.grand_total, r.completeness_score::float8 AS completeness_score, r.boq_id, r.failure_reason, ",
    moment!("r.created_at"),
    " AS created_at, ",
    moment!("r.updated_at"),
    " AS updated_at FROM oe_ai_estimator_run r WHERE r.id = $1"
);

async fn get_run(ctx: Ctx, user: Principal) -> Outcome {
    let id = run_of(&ctx, &user).await?;
    let mut run: Run = sqlx::query_as(RUN).bind(id).fetch_one(&ctx.pool).await.map_err(failed)?;
    run.cost_usd_estimate = written(run.cost)?;
    run.grand_total = run.grand_total.filter(|total| !total.is_empty());
    let readable =
        run.grand_total.as_deref().is_none_or(plain_decimal) && run.currency_subtotals.0.values().all(Value::is_string);
    if !readable {
        return Err(UNSURE);
    }
    Reply::json(&run)
}

// ── The list of runs ─────────────────────────────────────────────────────────

/// The statuses that count as decided by a person.
const RUN_COUNTS: &str = "SELECT count(*) AS groups, \
     count(*) FILTER (WHERE g.status IN ('confirmed', 'overridden', 'applied')) AS confirmed, \
     count(*) FILTER (WHERE g.status = 'applied') AS applied \
     FROM oe_ai_estimator_group g WHERE g.run_id = r.id";

const SOURCES: [&str; 10] = ["text", "excel", "gaeb", "bim", "dwg", "pdf", "photo", "documents", "takeoff", "boq"];

/// The project asked for, or without one the projects the user owns, or is in by team or company.
const IN_SCOPE: &str = "CASE WHEN $1::text IS NOT NULL THEN r.project_id = $1 ELSE r.project_id IN ( \
     SELECT j.id FROM oe_projects_project j WHERE j.owner_id = $2 \
     OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                  WHERE m.user_id = $2) \
     OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
        IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $2)) END";

#[derive(Serialize, FromRow)]
struct Listed {
    id: Id,
    project_id: Id,
    name: Option<String>,
    #[sqlx(skip)]
    source: Option<String>,
    #[serde(skip)]
    source_inputs: Stored<Record>,
    status: String,
    current_stage: String,
    #[serde(rename = "group_count")]
    groups: i64,
    #[serde(rename = "confirmed_count")]
    confirmed: i64,
    #[serde(rename = "applied_count")]
    applied: i64,
    model_used: Option<String>,
    grand_total: Option<String>,
    currency: Option<String>,
    boq_id: Option<Id>,
    created_at: String,
    updated_at: String,
}

fn runs_asked<'a>(ctx: &'a Ctx) -> Result<(Option<&'a str>, i64, i64), Stop> {
    let project = ask::id(ctx, "project_id")?;
    let limit = ask::whole(ctx, "limit", 1, 1000)?.unwrap_or(50);
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    Ok((project, limit, offset))
}

#[derive(Serialize)]
struct Runs {
    total: i64,
    runs: Vec<Listed>,
}

async fn list_runs(ctx: Ctx, user: Principal) -> Outcome {
    let (project, limit, offset) = runs_asked(&ctx)?;
    if let Some(project) = project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let total: i64 =
        sqlx::query_scalar(sqlx::AssertSqlSafe(format!("SELECT count(*) FROM oe_ai_estimator_run r WHERE {IN_SCOPE}")))
            .bind(project)
            .bind(&user.id)
            .fetch_one(&ctx.pool)
            .await
            .map_err(failed)?;
    let page = format!(
        "SELECT r.id, r.project_id, r.name, {} r.status, r.current_stage, c.groups, c.confirmed, c.applied, \
         r.model_used, NULLIF(r.grand_total, '') AS grand_total, r.currency, r.boq_id, {} AS created_at, \
         {} AS updated_at FROM oe_ai_estimator_run r CROSS JOIN LATERAL ({RUN_COUNTS}) c \
         WHERE {IN_SCOPE} ORDER BY r.created_at DESC LIMIT $3 OFFSET $4",
        or_empty!("source_inputs", "{}"),
        moment!("r.created_at"),
        moment!("r.updated_at"),
    );
    let mut runs: Vec<Listed> = sqlx::query_as(sqlx::AssertSqlSafe(page))
        .bind(project)
        .bind(&user.id)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    for run in &mut runs {
        run.source = match run.source_inputs.0.get("source") {
            None | Some(Value::Null) => None,
            Some(Value::String(source)) if SOURCES.contains(&source.as_str()) => Some(source.clone()),
            Some(_) => return Err(UNSURE),
        };
        if !run.grand_total.as_deref().is_none_or(plain_decimal) {
            return Err(UNSURE);
        }
    }
    Reply::json(&Runs { total, runs })
}

#[derive(FromRow)]
struct Group {
    id: Id,
    run_id: Id,
    group_key: String,
    description: Option<String>,
    trade: Option<String>,
    signature: Option<String>,
    element_count: i32,
    quantities: Stored<Record>,
    chosen_unit: Option<String>,
    chosen_code: Option<String>,
    unit_rate: Option<String>,
    currency: Option<String>,
    score: Option<Fraction>,
    confidence: Option<Fraction>,
    confidence_band: Option<String>,
    match_method: Option<String>,
    status: String,
    boq_position_id: Option<Id>,
    sort_order: i32,
    element_ids: Stored<Vec<String>>,
    envelope: Stored<Record>,
    resources: Stored<Vec<Value>>,
    candidates: Stored<Vec<Value>>,
    confirmed_by: Option<Id>,
    confirmed_at: Option<String>,
    notes: Option<String>,
    metadata: Stored<Record>,
}

macro_rules! groups {
    ($rest:literal) => {
        concat!(
            "SELECT r.id, r.run_id, r.group_key, r.description, r.trade, r.signature, r.element_count, ",
            or_empty!("quantities", "{}"),
            or_empty!("element_ids", "[]"),
            or_empty!("envelope", "{}"),
            or_empty!("resources", "[]"),
            or_empty!("candidates", "[]"),
            "COALESCE(NULLIF(r.metadata::text, 'null'), '{}') AS metadata, ",
            "r.chosen_unit, r.chosen_code, r.unit_rate, r.currency, r.score::float8 AS score, ",
            "r.confidence::float8 AS confidence, r.confidence_band, r.match_method, r.status, ",
            "r.boq_position_id, r.sort_order, r.confirmed_by, ",
            moment!("r.confirmed_at"),
            " AS confirmed_at, r.notes FROM oe_ai_estimator_group r WHERE ",
            $rest
        )
    };
}

// Below the macros it uses.
mod write;

#[derive(Serialize)]
struct Summary {
    id: Id,
    group_key: String,
    description: Option<String>,
    trade: Option<String>,
    signature: Option<String>,
    element_count: i32,
    quantities: BTreeMap<String, f64>,
    chosen_unit: String,
    primary_quantity: f64,
    chosen_code: Option<String>,
    unit_rate: Option<String>,
    currency: Option<String>,
    score: Option<Fraction>,
    confidence: Option<Fraction>,
    confidence_band: String,
    match_method: Option<String>,
    status: String,
    boq_position_id: Option<Id>,
    sort_order: i32,
}

/// A JSON number as `float()` reads it and both sides write it.
fn float(value: &Value) -> Result<f64, Stop> {
    value.as_f64().ok_or(UNSURE)
}

fn summary(group: &mut Group) -> Result<Summary, Stop> {
    let quantities =
        group.quantities.0.iter().map(|(k, v)| Ok((k.clone(), float(v)?))).collect::<Result<BTreeMap<_, _>, Stop>>()?;
    let unit = group.chosen_unit.take().filter(|u| !u.is_empty()).unwrap_or_else(|| "pcs".to_owned());
    let of = |key: &str| quantities.get(key).copied().unwrap_or(0.0);
    let primary = match unit.as_str() {
        "m3" => of("volume_m3"),
        "m2" => of("area_m2"),
        "m" => of("length_m"),
        "kg" => of("mass_kg"),
        "t" => of("mass_kg") / 1000.0,
        _ => of("count"),
    };
    // `or 0.0` turns a negative zero into zero.
    let primary = if primary == 0.0 { 0.0 } else { primary };
    if !(primary == 0.0 || plain(primary)) {
        return Err(UNSURE);
    }
    let rate = group.unit_rate.take().filter(|r| !r.is_empty());
    if rate.as_deref().is_some_and(|r| !plain_decimal(r)) {
        return Err(UNSURE);
    }
    Ok(Summary {
        id: std::mem::take(&mut group.id),
        group_key: std::mem::take(&mut group.group_key),
        description: group.description.take(),
        trade: group.trade.take(),
        signature: group.signature.take(),
        element_count: group.element_count,
        quantities,
        chosen_unit: unit,
        primary_quantity: primary,
        chosen_code: group.chosen_code.take(),
        unit_rate: rate.filter(|r| above_zero(r)),
        currency: group.currency.take(),
        score: group.score,
        confidence: group.confidence,
        confidence_band: group.confidence_band.take().filter(|b| !b.is_empty()).unwrap_or_else(|| "none".to_owned()),
        match_method: group.match_method.take(),
        status: std::mem::take(&mut group.status),
        boq_position_id: group.boq_position_id.take(),
        sort_order: group.sort_order,
    })
}

async fn list_groups(ctx: Ctx, user: Principal) -> Outcome {
    let run = run_of(&ctx, &user).await?;
    let statuses = ctx.queries("status");
    let wanted = (!statuses.is_empty()).then_some(statuses);
    let mut groups: Vec<Group> = sqlx::query_as(groups!(
        "r.run_id = $1 AND ($2::text[] IS NULL OR r.status = ANY($2)) \
         ORDER BY r.sort_order ASC, r.element_count DESC"
    ))
    .bind(run)
    .bind(wanted)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let summaries = groups.iter_mut().map(summary).collect::<Result<Vec<_>, _>>()?;
    let counted: Vec<(String, i64)> =
        sqlx::query_as("SELECT status, count(*) FROM oe_ai_estimator_group WHERE run_id = $1 GROUP BY status")
            .bind(run)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    Reply::json(&json!({
        "run_id": run,
        "total": summaries.len(),
        "groups": summaries,
        "summary": counted.into_iter().collect::<BTreeMap<_, _>>(),
        "confidence_high_threshold": 0.78,
        "confidence_medium_threshold": 0.62,
    }))
}

/// `str(value or "")`, for a text or nothing.
fn words(of: &Record, key: &str) -> Result<String, Stop> {
    match of.get(key) {
        None | Some(Value::Null) => Ok(String::new()),
        Some(Value::String(text)) => Ok(text.clone()),
        Some(_) => Err(UNSURE),
    }
}

/// `float(value or 0.0)`, for a number or nothing.
fn measure(of: &Record, key: &str) -> Result<f64, Stop> {
    match of.get(key) {
        None | Some(Value::Null) => Ok(0.0),
        Some(value) => float(value).map(|n| if n == 0.0 { 0.0 } else { n }),
    }
}

/// `_dec(value)` written out, `None` where the stored value is empty.
fn money(of: &Record, key: &str) -> Result<Option<String>, Stop> {
    let text = match of.get(key) {
        None | Some(Value::Null) => return Ok(None),
        Some(Value::String(text)) if text.is_empty() => return Ok(None),
        Some(Value::String(text)) => text.clone(),
        Some(Value::Number(number)) => number.to_string(),
        Some(_) => return Err(UNSURE),
    };
    if plain_decimal(&text) { Ok(Some(text)) } else { Err(UNSURE) }
}

#[derive(Serialize)]
struct Resource {
    name: String,
    code: String,
    unit: String,
    factor: f64,
    quantity: f64,
    unit_rate: String,
    r#type: String,
}

fn resource(of: &Record) -> Result<Resource, Stop> {
    // `_dec("")` is zero, like a missing rate.
    Ok(Resource {
        name: words(of, "name")?,
        code: words(of, "code")?,
        unit: words(of, "unit")?,
        factor: measure(of, "factor")?,
        quantity: measure(of, "quantity")?,
        unit_rate: money(of, "unit_rate")?.unwrap_or_else(|| "0".to_owned()),
        r#type: Some(words(of, "type")?).filter(|t| !t.is_empty()).unwrap_or_else(|| "other".to_owned()),
    })
}

#[derive(Serialize)]
struct Candidate {
    candidate_id: Option<String>,
    code: String,
    description: String,
    unit: String,
    unit_rate: Option<String>,
    currency: String,
    score: f64,
    confidence_band: String,
    rate_outlier: bool,
}

fn candidate(of: &Record) -> Result<Candidate, Stop> {
    let id = match of.get("candidate_id") {
        None | Some(Value::Null) => None,
        Some(Value::String(text)) => Some(text.clone()),
        Some(_) => return Err(UNSURE),
    };
    let band = Some(words(of, "confidence_band")?).filter(|b| !b.is_empty()).unwrap_or_else(|| "low".to_owned());
    if !["high", "medium", "low", "none"].contains(&band.as_str()) {
        return Err(UNSURE);
    }
    let outlier = match of.get("rate_outlier") {
        None | Some(Value::Null) => false,
        Some(Value::Bool(flag)) => *flag,
        Some(_) => return Err(UNSURE),
    };
    Ok(Candidate {
        candidate_id: id,
        code: words(of, "code")?,
        description: words(of, "description")?,
        unit: words(of, "unit")?,
        unit_rate: money(of, "unit_rate")?.filter(|r| above_zero(r)),
        currency: words(of, "currency")?,
        score: measure(of, "score")?,
        confidence_band: band,
        rate_outlier: outlier,
    })
}

#[derive(Serialize)]
struct Pass {
    pass: String,
    kept: i64,
    dropped: i64,
    notes: String,
    benchmark: (),
}

#[derive(Serialize)]
struct Trace {
    passes: Vec<Pass>,
    final_method: Option<String>,
    needs_human_reason: Option<String>,
}

/// The trace of the matcher, in the shape the matcher writes it. Anything else, and a pass with a
/// benchmark, is left to Python's model.
fn trace(raw: Option<&Value>) -> Result<Option<Trace>, Stop> {
    let Some(Value::Object(fields)) = raw else { return Ok(None) };
    if fields.is_empty() {
        return Ok(None);
    }
    let text = |of: &Record, key: &str| match of.get(key) {
        None => Ok(String::new()),
        Some(Value::String(text)) => Ok(text.clone()),
        Some(_) => Err(UNSURE),
    };
    let optional = |key: &str| match fields.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(UNSURE),
    };
    let count = |of: &Record, key: &str| of.get(key).map_or(Ok(0), |v| v.as_i64().ok_or(UNSURE));
    let pass = |value: &Value| {
        let of = value.as_object().filter(|of| !of.contains_key("pass_")).ok_or(UNSURE)?;
        if of.get("benchmark").is_some_and(|b| !b.is_null()) {
            return Err(UNSURE);
        }
        Ok(Pass {
            pass: text(of, "pass")?,
            kept: count(of, "kept")?,
            dropped: count(of, "dropped")?,
            notes: text(of, "notes")?,
            benchmark: (),
        })
    };
    let passes = match fields.get("passes") {
        None => Vec::new(),
        Some(Value::Array(items)) => items.iter().map(pass).collect::<Result<_, Stop>>()?,
        Some(_) => return Err(UNSURE),
    };
    Ok(Some(Trace {
        passes,
        final_method: optional("final_method")?,
        needs_human_reason: optional("needs_human_reason")?,
    }))
}

/// `str(meta[key]) if meta.get(key) else None`, for a text or nothing.
fn told(meta: &Record, key: &str) -> Result<Option<String>, Stop> {
    words(meta, key).map(|text| Some(text).filter(|t| !t.is_empty()))
}

#[derive(Serialize)]
struct Detail {
    #[serde(flatten)]
    summary: Summary,
    run_id: Id,
    element_ids: Vec<String>,
    envelope: Record,
    resources: Vec<Resource>,
    candidates: Vec<Candidate>,
    confirmed_by: Option<Id>,
    confirmed_at: Option<String>,
    notes: Option<String>,
    source: Option<String>,
    derivation: Option<String>,
    assumptions: Vec<String>,
    mapping_trace: Option<Trace>,
}

async fn get_group(ctx: Ctx, user: Principal) -> Outcome {
    let run = run_of(&ctx, &user).await?;
    let group: Group = sqlx::query_as(groups!("r.id = $1 AND r.run_id = $2"))
        .bind(ctx.id("group_id")?)
        .bind(run)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?
        .ok_or(UNSURE)?;
    detail(group)
}

fn detail(mut group: Group) -> Result<Reply, Stop> {
    let meta = std::mem::take(&mut group.metadata.0);
    let assumptions = match meta.get("assumptions") {
        Some(Value::Array(items)) => {
            items.iter().map(|a| a.as_str().map(str::to_owned).ok_or(UNSURE)).collect::<Result<_, _>>()?
        }
        _ => Vec::new(),
    };
    let summary = summary(&mut group)?;
    Reply::json(&Detail {
        summary,
        run_id: group.run_id,
        element_ids: group.element_ids.0,
        envelope: group.envelope.0,
        resources: group.resources.0.iter().filter_map(Value::as_object).map(resource).collect::<Result<_, _>>()?,
        candidates: group.candidates.0.iter().filter_map(Value::as_object).map(candidate).collect::<Result<_, _>>()?,
        confirmed_by: group.confirmed_by,
        confirmed_at: group.confirmed_at,
        notes: group.notes,
        source: told(&meta, "source")?,
        derivation: told(&meta, "derivation")?,
        assumptions,
        mapping_trace: trace(meta.get("mapping_trace"))?,
    })
}

#[derive(Serialize, FromRow)]
struct Step {
    id: Id,
    stage: String,
    step_idx: i32,
    role: String,
    content: Option<Stored<Value>>,
    token_count: i32,
    took_ms: Option<i32>,
    created_at: String,
}

const STEPS: &str = concat!(
    "SELECT s.id, s.stage, s.step_idx, s.role, s.content::text AS content, s.token_count, s.took_ms, ",
    moment!("s.created_at"),
    " AS created_at FROM oe_ai_estimator_step s WHERE s.run_id = $1 ORDER BY s.step_idx ASC LIMIT $2"
);

async fn get_steps(ctx: Ctx, user: Principal) -> Outcome {
    let run = run_of(&ctx, &user).await?;
    let limit = ask::whole(&ctx, "limit", 1, 2000)?.unwrap_or(200);
    let steps: Vec<Step> = sqlx::query_as(STEPS).bind(run).bind(limit).fetch_all(&ctx.pool).await.map_err(failed)?;
    let shaped = |content: &Stored<Value>| !matches!(content.0, Value::Number(_) | Value::Bool(_));
    if !steps.iter().all(|step| step.content.as_ref().is_none_or(shaped)) {
        return Err(UNSURE);
    }
    Reply::json(&steps)
}
