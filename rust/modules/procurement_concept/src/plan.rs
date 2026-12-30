//! What the plan of a project offers: the gates, the rules a package was checked against, and the
//! profiles bidders are judged by.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, governance,
    governance::Catalogue,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use sqlx::FromRow;

use crate::{NAMED, all, answer};

const SUBJECT: &str = "procurement";

#[derive(FromRow)]
struct Concept {
    state: String,
    governance_document_id: Option<Id>,
    release_gate_code: String,
    default_profile_id: Option<Id>,
}

async fn find(ctx: &Ctx) -> Result<Option<Concept>, Stop> {
    let sql = "SELECT state, governance_document_id, release_gate_code, default_profile_id \
                 FROM oe_procurement_concept_concept WHERE project_id = $1";
    sqlx::query_as(sql).bind(ctx.project()?).fetch_optional(&ctx.pool).await.map_err(failed)
}

async fn concept(ctx: &Ctx) -> Result<Concept, Stop> {
    find(ctx).await?.ok_or_else(|| NAMED.not_found(ctx, "concept_missing"))
}

/// The gates after which procurement may begin, and whether it may begin at once (`hosting_of`).
fn releasing(model: &Catalogue) -> (Vec<&str>, bool) {
    let enabled = |phase: &str| {
        model.phases.iter().any(|found| found.code == phase && found.enables.iter().any(|what| what == SUBJECT))
    };
    // Of two phases with one number the first in the catalogue counts, as with `min`.
    let first = model.phases.iter().min_by_key(|phase| phase.order).map(|phase| phase.code.as_str());
    let at_once = first.is_some_and(|first| enabled(first) && model.gates.iter().all(|gate| gate.to_phase != first));
    if at_once {
        return (Vec::new(), true);
    }
    let gates = model.gates.iter().filter(|gate| enabled(&gate.to_phase));
    (gates.map(|gate| gate.code.as_str()).collect(), false)
}

pub(crate) async fn gates(ctx: Ctx, _: Principal) -> Outcome {
    let concept = concept(&ctx).await?;
    let model = governance::catalogue(&ctx).await?;
    let gates = match &model {
        Some(model) => governance::gates(&ctx, model).await?,
        None => Vec::new(),
    };
    let (tagged, at_once) = model.as_deref().map(releasing).unwrap_or_default();
    let named = concept.release_gate_code.as_str();
    let is_release = |code: &str| if named.is_empty() { tagged.contains(&code) } else { code == named };
    let selected = gates.iter().position(|gate| is_release(&gate.code));
    let resolved = selected.map(|at| gates[at].code.clone());
    let items: Vec<Value> = gates
        .iter()
        .enumerate()
        .map(|(at, gate)| {
            json!({
                "code": gate.code,
                "label": gate.label,
                "from_phase": gate.from_phase,
                "to_phase": gate.to_phase,
                "status": gate.status,
                "target_date": gate.target_date.map(|day| day.to_string()),
                "sort_order": gate.order,
                "tagged_release_gate": tagged.contains(&gate.code.as_str()),
                "selected": selected == Some(at),
            })
        })
        .collect();
    let total = items.len();
    Reply::json(&json!({
        "items": items,
        "total": total,
        "offset": 0,
        "limit": total,
        "release_gate_code": named,
        "resolved_release_gate_code": resolved,
        "released_from_start": named.is_empty() && at_once,
        "gates_in_use": total > 0,
    }))
}

#[derive(FromRow)]
struct Snapshot {
    id: Id,
    package_id: Id,
    procedure_code: String,
    catalogue_source: String,
    catalogue_id: String,
    catalogue_version: i32,
    checked_on: String,
    taken_at: String,
    taken_by: Option<Id>,
    inputs: Stored<Value>,
    rules: Stored<Value>,
    result: Stored<Option<Record>>,
    digest: String,
}

const SNAPSHOTS: &str = "\
    SELECT id, package_id, procedure_code, catalogue_source, catalogue_id, catalogue_version, checked_on, taken_by, \
           inputs::text AS inputs, rules::text AS rules, result::text AS result, digest, \
           replace(to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
                   '.000000+', '+') AS taken_at \
      FROM oe_procurement_concept_rule_snapshot WHERE project_id = $1 AND package_id = $2 \
     ORDER BY created_at DESC, id";

#[derive(Serialize, FromRow)]
struct Override {
    #[serde(skip)]
    snapshot_id: Id,
    id: Id,
    rule_code: String,
    original_outcome: String,
    override_outcome: String,
    reason: String,
    overridden_by: Option<Id>,
    overridden_at: String,
}

const OVERRIDES: &str = "\
    SELECT o.snapshot_id, o.id, o.rule_code, o.original_outcome, o.override_outcome, o.reason, o.overridden_by, \
           replace(to_char(o.overridden_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
                   '.000000+', '+') AS overridden_at \
      FROM oe_procurement_concept_rule_override o \
      JOIN oe_procurement_concept_rule_snapshot s ON s.id = o.snapshot_id \
     WHERE o.project_id = $1 AND s.project_id = $1 AND s.package_id = $2 ORDER BY o.overridden_at";

/// The value with the keys of every object in order, as `json.dumps(..., sort_keys=True)` has them.
fn sorted(value: &Value) -> Value {
    match value {
        Value::Array(items) => Value::Array(items.iter().map(sorted).collect()),
        Value::Object(fields) => {
            let mut keys: Vec<&String> = fields.keys().collect();
            keys.sort_unstable();
            Value::Object(keys.into_iter().map(|key| (key.clone(), sorted(&fields[key]))).collect())
        }
        plain => plain.clone(),
    }
}

/// `digest_of`: whether a snapshot still says what it said when it was taken.
fn digest(content: &Value) -> String {
    Sha256::digest(sorted(content).to_string()).iter().map(|byte| format!("{byte:02x}")).collect()
}

fn told(shot: Snapshot, overrides: Vec<Override>) -> Value {
    let (inputs, rules) = (shot.inputs.0, shot.rules.0);
    let review = shot.result.0.as_ref().and_then(|result| result.get("catalogue_review_status").cloned());
    let result = json!(shot.result.0);
    let content = json!({
        "procedure_code": shot.procedure_code,
        "catalogue": [shot.catalogue_source, shot.catalogue_id, shot.catalogue_version],
        "checked_on": shot.checked_on,
        "inputs": inputs,
        "rules": rules,
        "result": result,
    });
    json!({
        "id": shot.id,
        "package_id": shot.package_id,
        "procedure_code": shot.procedure_code,
        "catalogue": {
            "source": shot.catalogue_source,
            "id": shot.catalogue_id,
            "version": shot.catalogue_version,
            "review_status": review,
        },
        "checked_on": shot.checked_on,
        "taken_at": shot.taken_at,
        "taken_by": shot.taken_by,
        "inputs": inputs,
        "rules": rules,
        "result": result,
        "digest": shot.digest,
        "integrity_ok": digest(&content) == shot.digest,
        "overrides": overrides,
    })
}

pub(crate) async fn snapshots(ctx: Ctx, _: Principal) -> Outcome {
    let (project, package) = (ctx.project()?, ctx.id("package_id")?);
    concept(&ctx).await?;
    let sql = "SELECT 1 FROM oe_procurement_concept_award_package WHERE id = $1 AND project_id = $2";
    let known: Option<i32> = sqlx::query_scalar(sql).bind(package).bind(project).fetch_optional(&ctx.pool).await?;
    if known.is_none() {
        return Err(NAMED.not_found(&ctx, "package_not_found"));
    }
    let shots: Vec<Snapshot> =
        sqlx::query_as(SNAPSHOTS).bind(project).bind(package).fetch_all(&ctx.pool).await.map_err(failed)?;
    let rows: Vec<Override> =
        sqlx::query_as(OVERRIDES).bind(project).bind(package).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut overrides: HashMap<String, Vec<Override>> = HashMap::new();
    for row in rows {
        overrides.entry(row.snapshot_id.0.clone()).or_default().push(row);
    }
    let with = |shot: Snapshot| {
        let mine = overrides.remove(&shot.id.0).unwrap_or_default();
        told(shot, mine)
    };
    all(shots.into_iter().map(with).collect())
}

/// Owner and deputy of the area that hosts procurement steer the plan without a further right.
async fn steers(ctx: &Ctx, user: &Principal, model: Option<&Catalogue>) -> Result<bool, Stop> {
    let Some(host) = model.and_then(|model| model.host(SUBJECT)) else { return Ok(false) };
    let sql = "SELECT 1 FROM oe_governance_area WHERE project_id = $1 AND code = $2 AND NOT retired \
                  AND (owner_user_id = $3 OR deputy_user_id = $3)";
    let query = sqlx::query_scalar::<_, i32>(sql).bind(ctx.project()?).bind(&host.area).bind(&user.id);
    Ok(query.fetch_optional(&ctx.pool).await?.is_some())
}

#[derive(FromRow)]
struct Frame {
    id: Id,
    doc_type: String,
    status: String,
    sort_order: i32,
    area: String,
}

/// `effective_state`: a submitted plan follows the document it stands in, once that binds.
async fn state<'a>(ctx: &Ctx, model: Option<&Catalogue>, concept: &'a Concept) -> Result<&'a str, Stop> {
    let submitted = matches!(concept.state.as_str(), "in_review" | "approved");
    let Some(model) = model.filter(|_| submitted) else { return Ok(&concept.state) };
    let sql = "SELECT d.id, d.doc_type, d.status, a.sort_order, a.code AS area FROM oe_governance_document d \
                 JOIN oe_governance_area a ON a.id = d.area_id \
                WHERE d.project_id = $1 AND a.project_id = $1 AND NOT a.retired";
    let mut rows: Vec<Frame> = sqlx::query_as(sql).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    rows.sort_by(|a, b| (a.sort_order, &a.area, &a.doc_type).cmp(&(b.sort_order, &b.area, &b.doc_type)));
    let hosted = model.host(SUBJECT).map(|host| host.code.as_str());
    let frame = rows.iter().find(|row| match &concept.governance_document_id {
        Some(id) => row.id.0 == id.0,
        None => Some(row.doc_type.as_str()) == hosted,
    });
    let Some(frame) = frame.filter(|frame| frame.status == "binding") else {
        return Ok(&concept.state);
    };
    let sql = "SELECT count(*) FROM oe_governance_change_request \
                WHERE project_id = $1 AND document_id = $2 AND status = 'submitted'";
    let open: i64 = sqlx::query_scalar(sql).bind(ctx.project()?).bind(&frame.id.0).fetch_one(&ctx.pool).await?;
    Ok(match concept.state.as_str() {
        _ if open == 0 => "binding",
        "approved" => "reopened",
        other => other,
    })
}

/// Why the plan cannot be changed now, by `_plan_refusal`.
async fn locked(ctx: &Ctx, model: Option<&Catalogue>, concept: &Concept) -> Result<Option<&'static str>, Stop> {
    Ok(match state(ctx, model, concept).await? {
        "binding" => Some("binding_requires_change_request"),
        "approved" | "in_review" => Some("concept_locked"),
        _ => None,
    })
}

#[derive(Serialize, FromRow)]
struct Prequal {
    id: Id,
    package_id: Option<Id>,
    name: String,
    criteria: Stored<Value>,
    pass_mark: String,
    validity_months: i32,
}

#[derive(Serialize)]
struct PrequalOut {
    #[serde(flatten)]
    row: Prequal,
    in_use: bool,
    can: Value,
}

pub(crate) async fn prequal(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let concept = find(&ctx).await?;
    let reason = if ctx.holds(&user, "procurement_concept.edit")? {
        let model = governance::catalogue(&ctx).await?;
        let model = model.as_deref();
        if !ctx.holds(&user, "procurement_concept.manage")? && !steers(&ctx, &user, model).await? {
            Some("not_procurement_owner")
        } else if let Some(concept) = &concept {
            locked(&ctx, model, concept).await?
        } else {
            Some("concept_missing")
        }
    } else {
        Some("permission_denied")
    };
    let mut used: HashSet<String> = HashSet::new();
    if let Some(concept) = concept {
        let sql = "SELECT prequal_profile_id FROM oe_procurement_concept_award_package \
                    WHERE project_id = $1 AND prequal_profile_id IS NOT NULL";
        let named: Vec<String> = sqlx::query_scalar(sql).bind(project).fetch_all(&ctx.pool).await?;
        used.extend(named);
        used.extend(concept.default_profile_id.map(|id| id.0));
    }
    let sql = "SELECT id, package_id, name, criteria::text AS criteria, pass_mark::text AS pass_mark, validity_months \
                 FROM oe_procurement_concept_prequal_profile WHERE project_id = $1";
    let rows: Vec<Prequal> = sqlx::query_as(sql).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let items: Vec<PrequalOut> = rows
        .into_iter()
        .map(|row| {
            let kept = reason.or_else(|| used.contains(&row.id.0).then_some("profile_in_use"));
            PrequalOut {
                in_use: kept == Some("profile_in_use"),
                can: json!({"edit": answer(reason), "delete": answer(kept)}),
                row,
            }
        })
        .collect();
    let total = items.len();
    let can = json!({"create": answer(reason)});
    Reply::json(&json!({"items": items, "total": total, "offset": 0, "limit": total, "can": can}))
}
