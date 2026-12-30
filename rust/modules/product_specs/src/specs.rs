//! The product specs of a project, each with its candidates, their evidence and what evidence is
//! still missing today, `product_specs/router.py` `_out`.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop, json, moment, projects,
    stored::{Id, alike, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, PgConnection};

macro_rules! spec_sql {
    ($tail:literal) => {
        concat!(
            "SELECT id, project_id, code, name, classification_ref, spec_type, unit, \
             required_params::text AS required_params, benchmark_unit_rate::text AS benchmark_unit_rate, \
             currency, rate_source, status, approved_item_id, approved_candidate_id, \
             approved_unit_rate::text AS approved_unit_rate, approved_by, ",
            moment!("approved_at"),
            " AS approved, override_reason, submittal_id, notes, allowance_id, \
             derived_rules::text AS derived_rules, client_approval, client_approval_ref, ",
            moment!("created_at"),
            " AS created, ",
            moment!("updated_at"),
            " AS updated_at FROM oe_product_specs_spec s ",
            $tail
        )
    };
}

#[derive(FromRow)]
pub(crate) struct SpecRow {
    id: String,
    project_id: String,
    code: String,
    name: String,
    classification_ref: Option<String>,
    spec_type: String,
    unit: String,
    required_params: String,
    benchmark_unit_rate: Option<String>,
    currency: String,
    rate_source: Option<String>,
    status: String,
    approved_item_id: Option<Id>,
    approved_candidate_id: Option<Id>,
    approved_unit_rate: Option<String>,
    approved_by: Option<String>,
    approved: Option<String>,
    override_reason: Option<String>,
    submittal_id: Option<Id>,
    notes: Option<String>,
    allowance_id: Option<Id>,
    derived_rules: String,
    client_approval: Option<String>,
    client_approval_ref: Option<String>,
    created: String,
    updated_at: String,
}

#[derive(Serialize)]
pub(crate) struct Spec {
    id: String,
    project_id: String,
    code: String,
    name: String,
    classification_ref: Option<String>,
    spec_type: String,
    unit: String,
    required_params: Value,
    benchmark_unit_rate: Option<String>,
    currency: String,
    rate_source: Option<String>,
    status: String,
    approved_item_id: Option<Id>,
    approved_candidate_id: Option<Id>,
    approved_unit_rate: Option<String>,
    approved_by: Option<String>,
    approved_at: Option<String>,
    override_reason: Option<String>,
    submittal_id: Option<Id>,
    notes: Option<String>,
    position_ids: Vec<String>,
    candidates: Vec<Candidate>,
    allowance_id: Option<Id>,
    derived_rules: Value,
    client_approval: Option<String>,
    client_approval_ref: Option<String>,
    created_at: String,
    updated_at: String,
}

#[derive(FromRow)]
struct CandidateRow {
    id: String,
    spec_id: String,
    catalog_item_id: Option<Id>,
    item_sku: String,
    item_name: String,
    unit_rate: Option<String>,
    currency: String,
    compliance: String,
    confidence: Option<String>,
    added_by: Option<String>,
    decision: String,
    decision_reason: Option<String>,
    decided_by: Option<String>,
    decided_at: Option<String>,
    created_at: String,
}

#[derive(Serialize)]
struct Candidate {
    id: String,
    spec_id: String,
    catalog_item_id: Option<Id>,
    item_sku: String,
    item_name: String,
    unit_rate: Option<String>,
    currency: String,
    compliance: Value,
    confidence: Option<String>,
    added_by: Option<String>,
    decision: String,
    decision_reason: Option<String>,
    decided_by: Option<String>,
    decided_at: Option<String>,
    evidence: Vec<Evidence>,
    missing_evidence: Vec<String>,
    created_at: String,
}

#[derive(FromRow, Serialize)]
struct Evidence {
    id: Id,
    candidate_id: String,
    evidence_type: String,
    #[sqlx(rename = "reference")]
    r#ref: String,
    issuer: Option<String>,
    valid_until: Option<String>,
    attachment_id: Option<Id>,
    created_at: String,
    /// Not expired as of today, in UTC.
    #[serde(skip)]
    valid: bool,
}

#[derive(Serialize)]
struct Page {
    items: Vec<Spec>,
    total: usize,
    offset: u8,
    limit: usize,
}

/// A stored JSON value that both sides write alike.
fn stored(text: &str) -> Result<Value, Stop> {
    let value: Value = serde_json::from_str(text).map_err(|_| Stop::Forward("a stored value of another shape"))?;
    if alike(&value) { Ok(value) } else { Err(Stop::Forward("a stored value Python writes otherwise")) }
}

/// The evidence types a mandatory parameter asks for that no unexpired row covers.
fn missing(params: &Value, evidence: &[Evidence]) -> Result<Vec<String>, Stop> {
    let kind = |text: &str| text.trim().to_lowercase();
    let mut wanted: Vec<String> = Vec::new();
    let Some(params) = params.as_array() else { return Err(Stop::Forward("parameters that are not a list")) };
    for param in params {
        let Some(param) = param.as_object() else { return Err(Stop::Forward("a parameter of another shape")) };
        let asked = match param.get("evidence_type") {
            Some(Value::String(text)) => kind(text),
            Some(other) if json::truthy(other) => return Err(Stop::Forward("an evidence type that is no text")),
            _ => continue,
        };
        let mandatory = param.get("mandatory").is_none_or(json::truthy);
        let held = evidence.iter().any(|row| row.valid && kind(&row.evidence_type) == asked);
        if !asked.is_empty() && mandatory && !held && !wanted.contains(&asked) {
            wanted.push(asked);
        }
    }
    Ok(wanted)
}

async fn assemble(db: &mut PgConnection, rows: Vec<SpecRow>) -> Result<Vec<Spec>, Stop> {
    let ids: Vec<&str> = rows.iter().map(|row| row.id.as_str()).collect();
    let links: Vec<(String, String)> =
        sqlx::query_as("SELECT spec_id, boq_position_id FROM oe_product_specs_position_link WHERE spec_id = ANY($1)")
            .bind(&ids)
            .fetch_all(&mut *db)
            .await
            .map_err(failed)?;
    let sql = concat!(
        "SELECT id, spec_id, catalog_item_id, item_sku, item_name, unit_rate::text AS unit_rate, currency, \
         compliance::text AS compliance, confidence::text AS confidence, added_by, decision, decision_reason, \
         decided_by, ",
        moment!("decided_at"),
        " AS decided_at, ",
        moment!("c.created_at"),
        " AS created_at FROM oe_product_specs_candidate c WHERE spec_id = ANY($1) ORDER BY c.created_at"
    );
    let candidates: Vec<CandidateRow> = sqlx::query_as(sql).bind(&ids).fetch_all(&mut *db).await.map_err(failed)?;
    let owners: Vec<&str> = candidates.iter().map(|row| row.id.as_str()).collect();
    let sql = concat!(
        "SELECT id, candidate_id, evidence_type, ref AS reference, issuer, \
         to_char(valid_until, 'YYYY-MM-DD') AS valid_until, attachment_id, ",
        moment!("e.created_at"),
        " AS created_at, COALESCE(valid_until >= (now() AT TIME ZONE 'UTC')::date, TRUE) AS valid \
         FROM oe_product_specs_evidence e WHERE candidate_id = ANY($1) ORDER BY e.created_at"
    );
    let mut evidence: Vec<Evidence> = sqlx::query_as(sql).bind(&owners).fetch_all(&mut *db).await.map_err(failed)?;
    let mut candidates = candidates;
    let mut specs = Vec::with_capacity(rows.len());
    for row in rows {
        let params = stored(&row.required_params)?;
        let (own, rest): (Vec<_>, Vec<_>) = candidates.into_iter().partition(|candidate| candidate.spec_id == row.id);
        candidates = rest;
        let own = own
            .into_iter()
            .map(|candidate| {
                let (held, rest): (Vec<_>, Vec<_>) =
                    std::mem::take(&mut evidence).into_iter().partition(|item| item.candidate_id == candidate.id);
                evidence = rest;
                Ok(Candidate {
                    missing_evidence: missing(&params, &held)?,
                    compliance: stored(&candidate.compliance)?,
                    evidence: held,
                    id: candidate.id,
                    spec_id: candidate.spec_id,
                    catalog_item_id: candidate.catalog_item_id,
                    item_sku: candidate.item_sku,
                    item_name: candidate.item_name,
                    unit_rate: candidate.unit_rate,
                    currency: candidate.currency,
                    confidence: candidate.confidence,
                    added_by: candidate.added_by,
                    decision: candidate.decision,
                    decision_reason: candidate.decision_reason,
                    decided_by: candidate.decided_by,
                    decided_at: candidate.decided_at,
                    created_at: candidate.created_at,
                })
            })
            .collect::<Result<Vec<_>, Stop>>()?;
        specs.push(Spec {
            position_ids: links.iter().filter(|link| link.0 == row.id).map(|link| link.1.clone()).collect(),
            candidates: own,
            required_params: params,
            derived_rules: stored(&row.derived_rules)?,
            id: row.id,
            project_id: row.project_id,
            code: row.code,
            name: row.name,
            classification_ref: row.classification_ref,
            spec_type: row.spec_type,
            unit: row.unit,
            benchmark_unit_rate: row.benchmark_unit_rate,
            currency: row.currency,
            rate_source: row.rate_source,
            status: row.status,
            approved_item_id: row.approved_item_id,
            approved_candidate_id: row.approved_candidate_id,
            approved_unit_rate: row.approved_unit_rate,
            approved_by: row.approved_by,
            approved_at: row.approved,
            override_reason: row.override_reason,
            submittal_id: row.submittal_id,
            notes: row.notes,
            allowance_id: row.allowance_id,
            client_approval: row.client_approval,
            client_approval_ref: row.client_approval_ref,
            created_at: row.created,
            updated_at: row.updated_at,
        });
    }
    Ok(specs)
}

pub(crate) async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let status = ctx.query("status").filter(|status| !status.is_empty());
    let rows: Vec<SpecRow> =
        sqlx::query_as(spec_sql!("WHERE project_id = $1 AND ($2::text IS NULL OR status = $2) ORDER BY s.code"))
            .bind(ctx.project()?)
            .bind(status)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    let items = assemble(&mut *ctx.pool.acquire().await?, rows).await?;
    let total = items.len();
    Reply::json(&Page { items, total, offset: 0, limit: total })
}

pub(crate) async fn one(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<SpecRow> = sqlx::query_as(spec_sql!("WHERE id = $1"))
        .bind(ctx.id("spec_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python translates this refusal"))?;
    projects::check(&ctx.pool, &row.project_id, &user, Rule::Shared).await?;
    Reply::json(&assemble(&mut *ctx.pool.acquire().await?, vec![row]).await?.pop())
}

/// The spec a write answers with, as its transaction has left it.
pub(crate) async fn written(db: &mut PgConnection, id: &str) -> Result<Option<Spec>, Stop> {
    let rows: Vec<SpecRow> =
        sqlx::query_as(spec_sql!("WHERE id = $1")).bind(id).fetch_all(&mut *db).await.map_err(failed)?;
    Ok(assemble(db, rows).await?.pop())
}
