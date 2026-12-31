//! A new source profile and a requirement linked to an article by hand or by proposal.
//!
//! Every refusal is translated by Python and is left to it.

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop,
    Written,
    body::{id, one_of, text},
    json, new_id,
    stored::alike,
    text::py_strip,
};
use serde_json::{Map, Value, json};

const MISSING: Stop = Stop::Forward("Python translates this refusal");
const SOURCE_KINDS: [&str; 5] = ["document", "model", "import", "manual", "boq"];
const ELEMENT_SCHEMES: [&str; 3] = ["element_key", "ifc", "any"];
const SELECTOR_KINDS: [&str; 4] = ["element_key", "ifc_class", "ifc_guid", "any"];
const LINK_SOURCES: [&str; 3] = ["manual", "extracted", "ai"];
const SOURCE_FIELDS: &[&str] = &[
    "entity",
    "attribute",
    "constraint_type",
    "constraint_value",
    "unit",
    "category",
    "priority",
    "verification_method",
    "originator",
    "rationale",
    "source_ref",
];

pub(crate) fn routes(module: Module) -> Module {
    let edit = Access::Project { permission: Some("requirement_spec.edit"), rule: Rule::Shared };
    module
        .write_body(
            "record_verification",
            Method::POST,
            "/api/v1/requirement-spec/projects/{project_id}/articles/{article_id}/verifications",
            edit,
            State::On,
            record_verification,
        )
        .write_body(
            "create_profile",
            Method::POST,
            "/api/v1/requirement-spec/projects/{project_id}/profiles",
            edit,
            State::On,
            create_profile,
        )
        .write_body(
            "link_target",
            Method::POST,
            "/api/v1/requirement-spec/projects/{project_id}/articles/{article_id}/targets",
            edit,
            State::On,
            link_target,
        )
}

fn created(change: Change, reply: Reply, entity_type: &'static str, entity_id: String) -> Written {
    let row =
        Activity { entity_type, entity_id, action: "create", module: Some("requirement_spec"), metadata: Map::new() };
    change.done(reply, History::Rows(vec![row]), Events::Silent("Python publishes no event"))
}

pub struct NewProfile {
    code: String,
    name: String,
    source_kind: String,
    element_scheme: String,
    mapping: Map<String, Value>,
}

/// A mapping whose `columns`, when it has any, name fields a source can carry.
fn mapping(value: &Value) -> Option<Map<String, Value>> {
    let mapping = value.as_object()?;
    let known = match mapping.get("columns") {
        Some(columns) if json::truthy(columns) => {
            columns.as_object()?.keys().all(|key| SOURCE_FIELDS.contains(&key.as_str()))
        }
        _ => true,
    };
    (known && alike(value)).then(|| mapping.clone())
}

impl Input for NewProfile {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", text(1, 40))?.required()?,
            name: fields.get("name", text(0, 255))?.or(String::new())?,
            source_kind: fields.get("source_kind", one_of(&SOURCE_KINDS))?.or("document".to_owned())?,
            element_scheme: fields.get("element_scheme", one_of(&ELEMENT_SCHEMES))?.or("any".to_owned())?,
            mapping: fields.get("mapping", mapping)?.or(Map::new())?,
        })
    }
}

async fn create_profile(ctx: Ctx, user: Principal, new: NewProfile, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let code = py_strip(&new.code);
    let name = if new.name.is_empty() { &new.code } else { &new.name };
    let profile = new_id();
    let mapping = Value::Object(new.mapping);
    // A code taken in the project breaks the insert, which Python then words.
    sqlx::query(
        "INSERT INTO oe_reqspec_profile (id, created_at, updated_at, project_id, code, name, source_kind, \
         element_scheme, mapping, is_active, created_by) SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::json, \
         TRUE, $8 FROM clock_timestamp() t",
    )
    .bind(&profile)
    .bind(project)
    .bind(code)
    .bind(name)
    .bind(&new.source_kind)
    .bind(&new.element_scheme)
    .bind(json::dumps(&mapping))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&json!({
        "id": profile, "code": code, "name": name, "source_kind": new.source_kind,
        "element_scheme": new.element_scheme, "mapping": mapping, "is_active": true,
    }))?
    .created();
    Ok(created(change, reply, "requirement_spec_profile", profile))
}

pub struct NewTarget {
    requirement: String,
    selector_kind: String,
    selector_ref: String,
    link_source: String,
    confidence: Option<f64>,
}

/// `confidence` from 0 to 1, with no more places than the column keeps, so both round nothing.
fn confidence(value: &Value) -> Option<f64> {
    let kept = oe_core::body::amount(value).is_some_and(|number| number.places() <= 3);
    value.as_f64().filter(|number| kept && (0.0..=1.0).contains(number))
}

impl Input for NewTarget {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            requirement: fields.get("requirement_id", id)?.required()?,
            selector_kind: fields.get("selector_kind", one_of(&SELECTOR_KINDS))?.or("any".to_owned())?,
            selector_ref: fields.get("selector_ref", text(0, 255))?.or(String::new())?,
            link_source: fields.get("link_source", one_of(&LINK_SOURCES))?.or("manual".to_owned())?,
            confidence: fields.get("confidence", confidence)?.optional(),
        })
    }
}

async fn link_target(ctx: Ctx, user: Principal, new: NewTarget, mut change: Change) -> Result<Written, Stop> {
    let (project, article) = (ctx.project()?, ctx.id("article_id")?);
    let stripped = py_strip(&new.selector_ref);
    let any = new.selector_kind == "any";
    if !any && stripped.is_empty() {
        return Err(MISSING);
    }
    let found: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_reqspec_article WHERE id = $1 AND project_id = $2) AND EXISTS \
         (SELECT 1 FROM oe_requirements_item i JOIN oe_requirements_set s ON s.id = i.requirement_set_id \
         WHERE i.id = $3 AND s.project_id = $2)",
    )
    .bind(article)
    .bind(project)
    .bind(&new.requirement)
    .fetch_one(change.db())
    .await?;
    if !found {
        return Err(MISSING);
    }
    let reference = if any { "" } else { stripped };
    let manual = new.link_source == "manual";
    let confidence = if manual { None } else { new.confidence };
    let target = new_id();
    // A link that is there already breaks the insert, which Python then words.
    sqlx::query(
        "INSERT INTO oe_reqspec_target (id, created_at, updated_at, project_id, article_id, requirement_id, \
         selector_kind, selector_ref, link_source, confidence, confirmed_by, confirmed_at) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8::text::numeric, $9, CASE WHEN $10 THEN t END \
         FROM clock_timestamp() t",
    )
    .bind(&target)
    .bind(project)
    .bind(article)
    .bind(&new.requirement)
    .bind(&new.selector_kind)
    .bind(reference)
    .bind(&new.link_source)
    .bind(confidence.map(|number| number.to_string()))
    .bind(manual.then_some(&user.id))
    .bind(manual)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&json!({
        "id": target, "article_id": article, "requirement_id": new.requirement,
        "selector_kind": new.selector_kind, "selector_ref": reference, "link_source": new.link_source,
        "confidence": confidence, "confirmed": manual,
    }))?
    .created();
    Ok(created(change, reply, "requirement_spec_target", target))
}

// ── Verification records ───────────────────────────────────────────────────

/// `requirements.lifecycle.VERIFICATION_METHODS`.
const METHODS: [&str; 6] = ["inspection", "analysis", "demonstration", "test", "document_review", "model_check"];
const OUTCOMES: [&str; 4] = ["pass", "fail", "waived", "pending"];

pub struct NewVerification {
    requirement: String,
    method: String,
    outcome: String,
    actual: String,
    evidence: String,
    note: String,
}

impl Input for NewVerification {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            requirement: fields.get("requirement_id", id)?.required()?,
            method: fields.get("method", one_of(&METHODS))?.required()?,
            outcome: fields.get("outcome", one_of(&OUTCOMES))?.required()?,
            actual: fields.get("actual_value", text(0, usize::MAX))?.or(String::new())?,
            evidence: fields.get("evidence_ref", text(0, usize::MAX))?.or(String::new())?,
            note: fields.get("note", text(0, usize::MAX))?.or(String::new())?,
        })
    }
}

/// Proof for a requirement of the article's current release.
async fn record_verification(
    ctx: Ctx,
    user: Principal,
    new: NewVerification,
    mut change: Change,
) -> Result<Written, Stop> {
    let (project, article) = (ctx.project()?, ctx.id("article_id")?);
    // No article, no current release and a requirement outside it are all worded by Python.
    let release: Option<(String, bool)> = sqlx::query_as(
        "SELECT r.id, EXISTS (SELECT 1 FROM json_array_elements(r.snapshot::json -> 'lines') line \
         WHERE line ->> 'requirement_id' = $3) FROM oe_reqspec_article a \
         JOIN oe_reqspec_release r ON r.article_id = a.id AND r.status = 'current' \
         WHERE a.id = $1 AND a.project_id = $2 ORDER BY r.version_no DESC LIMIT 1",
    )
    .bind(article)
    .bind(project)
    .bind(&new.requirement)
    .fetch_optional(change.db())
    .await?;
    let Some((release, true)) = release else {
        return Err(Stop::Forward("Python words this refusal"));
    };
    let verification = new_id();
    let actual: String = new.actual.chars().take(500).collect();
    let evidence: String = new.evidence.chars().take(500).collect();
    let verified_at: String = sqlx::query_scalar(
        "INSERT INTO oe_reqspec_verification (id, created_at, updated_at, project_id, article_id, release_id, \
         requirement_id, method, outcome, actual_value, evidence_ref, note, verified_by, verified_at) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, t FROM clock_timestamp() t \
         RETURNING to_char(verified_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')",
    )
    .bind(&verification)
    .bind(project)
    .bind(article)
    .bind(&release)
    .bind(&new.requirement)
    .bind(&new.method)
    .bind(&new.outcome)
    .bind(&actual)
    .bind(&evidence)
    .bind(&new.note)
    .bind(&user.id)
    .fetch_one(change.db())
    .await?;
    let data = json!({
        "project_id": project,
        "article_id": article,
        "requirement_id": new.requirement,
        "outcome": new.outcome,
    });
    let reply = Reply::json(&json!({
        "id": verification,
        "article_id": article,
        "release_id": release,
        "requirement_id": new.requirement,
        "method": new.method,
        "outcome": new.outcome,
        "actual_value": actual,
        "evidence_ref": evidence,
        "note": new.note,
        "verified_at": verified_at,
    }))?
    .created();
    let row = Activity {
        entity_type: "requirement_spec_verification",
        entity_id: verification,
        action: "create",
        module: Some("requirement_spec"),
        metadata: Map::new(),
    };
    let event = Event {
        name: "requirement_spec.verification.recorded",
        source_module: "requirement_spec",
        object: format!("article:{article}"),
        data,
    };
    Ok(change.done(reply, History::Rows(vec![row]), Events::Send(vec![event])))
}
