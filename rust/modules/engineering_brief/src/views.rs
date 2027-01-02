//! What is read of a brief: the header, the milestones, the findings and what a gate asks.

use std::collections::{BTreeMap, HashSet};

use http::StatusCode;
use oe_core::{Ctx, Outcome, Principal, Refusal, Reply, Stop, governance, stored::failed, text::py_strip};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::PgConnection;

use crate::{
    load::{self, Brief, Milestone},
    page,
    rules::{self, Finding},
    specification,
};

pub const EDIT: &str = "engineering_brief.edit";
pub const MANAGE: &str = "engineering_brief.manage";

pub(crate) async fn findings(ctx: Ctx, _: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    let brief = load::required(&ctx, &mut db, false).await?;
    let loaded = load::inputs(&ctx, &mut db, &brief).await?;
    page(rules::findings(&loaded.catalogue, &loaded.inputs)?)
}

#[derive(Serialize)]
struct GateOf<'a> {
    code: &'a str,
    label: &'a governance::Label,
    status: &'a str,
    target_date: Option<String>,
    bound_to_schedule: bool,
}

#[derive(Serialize)]
struct MilestoneView<'a> {
    #[serde(flatten)]
    milestone: &'a Milestone,
    gate: Option<GateOf<'a>>,
    permit_state: Option<String>,
    published: bool,
    findings: Vec<&'a Finding>,
}

/// `milestone_views`, of all milestones or of the ones named.
pub async fn milestone_views(
    ctx: &Ctx,
    db: &mut PgConnection,
    brief: &Brief,
    only: Option<&[String]>,
) -> Result<Vec<Value>, Stop> {
    let loaded = load::inputs(ctx, db, brief).await?;
    let mut found = rules::findings(&loaded.catalogue, &loaded.inputs)?;
    // The codes of the schedule alone: the others speak of other rows and never name a milestone.
    found.retain(|one| loaded.rows.iter().any(|row| row.id == one.about));
    let named: Option<HashSet<&str>> = only.map(|ids| ids.iter().map(String::as_str).collect());
    let view = |row: &Milestone| {
        let code = row.gate_code.as_deref().filter(|code| !code.is_empty());
        let gate = code.and_then(|code| loaded.gates.iter().find(|gate| gate.code == code));
        let activity = row.activity_id.as_deref();
        serde_json::to_value(MilestoneView {
            milestone: row,
            gate: gate.map(|gate| GateOf {
                code: &gate.code,
                label: &gate.label,
                status: &gate.status,
                target_date: gate.target_date.map(|day| day.to_string()),
                bound_to_schedule: activity
                    .is_some_and(|id| gate.schedule_activity_id.as_ref().is_some_and(|other| other.0 == id)),
            }),
            permit_state: None,
            published: activity.is_some_and(|id| loaded.inputs.activities.contains_key(id)),
            findings: found.iter().filter(|one| one.about == row.id).collect(),
        })
        .map_err(|_| Stop::Forward("a milestone that is no JSON"))
    };
    loaded.rows.iter().filter(|row| named.as_ref().is_none_or(|ids| ids.contains(row.id.as_str()))).map(view).collect()
}

pub(crate) async fn milestones(ctx: Ctx, _: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    let brief = load::required(&ctx, &mut db, false).await?;
    page(milestone_views(&ctx, &mut db, &brief, None).await?)
}

/// The rules of `validators.py`: the key, whether it only warns and the codes it reports.
const RULES: [(&str, bool, &[&str]); 11] = [
    ("requirements_present", false, &["no_requirements"]),
    ("categories_covered", false, &["category_uncovered"]),
    (
        "requirements_verifiable",
        true,
        &["requirement_unverifiable", "requirement_without_origin", "requirement_category_unknown"],
    ),
    ("concept_covers_topics", false, &["topic_missing", "topic_undecided", "concept_topic_unknown"]),
    ("concept_traceable", false, &["concept_requirement_missing", "requirement_unanswered"]),
    (
        "programme_complete",
        false,
        &["programme_missing", "programme_kind_unknown", "programme_unit_missing", "programme_quantity_invalid"],
    ),
    ("schedule_anchored", false, &["operation_proof_missing", "anchor_milestone_missing", "anchor_date_differs"]),
    (
        "schedule_backward_consistent",
        false,
        &[
            "milestone_date_missing",
            "milestone_kind_unknown",
            "milestone_too_late",
            "milestone_unchained",
            "successor_cycle",
            "successor_unknown",
        ],
    ),
    (
        "gates_bound",
        false,
        &[
            "gate_without_milestone",
            "gate_milestone_duplicate",
            "gate_unknown",
            "gate_code_on_wrong_kind",
            "gate_milestone_without_gate",
            "gates_out_of_order",
            "gate_date_differs",
            "gate_not_bound_to_schedule",
        ],
    ),
    ("schedule_published_in_sync", true, &["activity_missing", "schedule_out_of_sync"]),
    ("permit_link_resolves", false, &["permit_requirement_unknown"]),
];

#[derive(Serialize)]
struct Checked {
    rule_id: String,
    passed: bool,
    severity: &'static str,
    message: String,
    element_ref: String,
    suggestion: Option<String>,
}

pub(crate) async fn validation(ctx: Ctx, _: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    let brief = load::required(&ctx, &mut db, false).await?;
    let loaded = load::inputs(&ctx, &mut db, &brief).await?;
    let found = rules::findings(&loaded.catalogue, &loaded.inputs)?;
    let current = specification::hash(&mut load::requirements(&mut db, &brief).await?)?;
    let texts = ctx.texts("modules/engineering_brief/messages")?;
    let result = |key: &str, passed: bool, severity: &'static str, about: &str| -> Result<Checked, Stop> {
        let base = format!("engineering_brief.rules.{key}");
        let message = if passed {
            texts.say("engineering_brief.rules.ok", &[])?
        } else {
            texts.say(&format!("{base}.fail"), &[("ref", about)])?
        };
        let suggestion = if passed { None } else { Some(texts.say(&format!("{base}.suggestion"), &[])?) };
        Ok(Checked {
            rule_id: format!("engineering_brief.{key}"),
            passed,
            severity,
            message,
            element_ref: about.to_owned(),
            suggestion,
        })
    };
    let mut out = Vec::new();
    for (key, warns, codes) in RULES {
        let own = if warns { "warning" } else { "error" };
        let mut mine = found.iter().filter(|one| codes.contains(&one.code)).peekable();
        if mine.peek().is_none() {
            out.push(result(key, true, own, "project")?);
        }
        for one in mine {
            out.push(result(key, false, one.severity, &one.about)?);
        }
    }
    let unchanged = brief.bound_requirements_hash.as_ref().is_none_or(|bound| *bound == current);
    out.push(result("requirements_unchanged_since_bound", unchanged, "warning", "requirements")?);
    page(out)
}

/// The document that carries the brief: the gates it is required at. `None` when there is none.
pub(crate) async fn frame_document(ctx: &Ctx, db: &mut PgConnection) -> Result<Option<(String, Vec<String>)>, Stop> {
    let Some(model) = governance::catalogue(ctx).await? else { return Ok(None) };
    let Some(host) = model.host("engineering_brief") else { return Ok(None) };
    let sql = "SELECT d.id, COALESCE(NULLIF(d.required_at_gates::text, 'null'), '[]') FROM oe_governance_document d \
                 JOIN oe_governance_area a ON a.id = d.area_id AND a.project_id = d.project_id \
                WHERE d.project_id = $1 AND d.doc_type = $2 AND NOT a.retired LIMIT 1";
    let found: Option<(String, String)> =
        sqlx::query_as(sql).bind(ctx.project()?).bind(&host.code).fetch_optional(db).await.map_err(failed)?;
    let read = |(id, gates): (String, String)| {
        let gates = serde_json::from_str(&gates).map_err(|_| Stop::Forward("gates in another form"))?;
        Ok((id, gates))
    };
    found.map(read).transpose()
}

pub(crate) async fn readiness(ctx: Ctx, _: Principal) -> Outcome {
    let code = ctx.query("gate_code").filter(|code| code.chars().count() <= 64);
    let code = code.ok_or(Stop::Forward("a gate code that Python refuses"))?.to_owned();
    let mut db = ctx.pool.acquire().await?;
    let Some(brief) = load::brief(&ctx, &mut db, false).await? else {
        return Reply::json(&json!({"in_use": false}));
    };
    if !load::gates(&ctx).await?.iter().any(|gate| gate.code == code) {
        return Err(refuse(&ctx, StatusCode::NOT_FOUND, "gate_not_found", Vec::new()));
    }
    let loaded = load::inputs(&ctx, &mut db, &brief).await?;
    let mut errors = rules::findings(&loaded.catalogue, &loaded.inputs)?;
    errors.retain(|one| one.severity == "error");
    let frame = frame_document(&ctx, &mut db).await?;
    let sql = "SELECT code, kind, conclusion, result, document_id IS NOT NULL FROM oe_engbrief_study \
                WHERE project_id = $1";
    let rows: Vec<(String, String, String, String, bool)> =
        sqlx::query_as(sql).bind(ctx.project()?).fetch_all(&mut *db).await.map_err(failed)?;
    let studies: Vec<_> = rows
        .into_iter()
        .map(|(code, kind, conclusion, result, documented)| {
            (code, kind, conclusion != "open" && !py_strip(&result).is_empty(), documented)
        })
        .collect();
    let sql = "SELECT version_no, requirements_hash FROM oe_engbrief_issue WHERE project_id = $1";
    let issues: BTreeMap<i32, String> = sqlx::query_as::<_, (i32, String)>(sql)
        .bind(ctx.project()?)
        .fetch_all(&mut *db)
        .await
        .map_err(failed)?
        .into_iter()
        .collect();
    let current = specification::hash(&mut load::requirements(&mut db, &brief).await?)?;
    let issued = match issues.last_key_value() {
        None => ("not_met", "not_issued".to_owned()),
        Some((version, hash)) if *hash != current => ("not_met", format!("stale_since_v{version}")),
        Some((version, _)) => ("met", format!("v{version}")),
    };
    let mine = loaded.inputs.milestones.iter().zip(&loaded.rows).find(|(_, row)| row.gate_code.as_ref() == Some(&code));
    let bound = brief.bound_snapshot != "null" && brief.bound_snapshot != "{}";
    let submitted =
        matches!(brief.status.as_str(), "in_review" | "approved" | "binding") || (brief.status == "revising" && bound);
    Reply::json(&json!({
        "in_use": true,
        "status": brief.status,
        "submitted": submitted,
        "frame_document_missing": frame.is_none(),
        "frame_required": frame.is_some_and(|(_, gates)| gates.contains(&code)),
        "gate_milestone": mine.is_some(),
        "gate_dated": mine.is_some_and(|(milestone, _)| milestone.planned.is_some()),
        "site_analysis": rules::study_state("site_analysis", &studies),
        "suitability": rules::study_state("suitability", &studies),
        "specification": issued,
        "errors": errors,
    }))
}

#[derive(Serialize)]
struct Can {
    allowed: bool,
    reason: Option<&'static str>,
    applies: bool,
}

/// `capability`: why it is refused to this person, and why to anybody.
fn can(refused: Option<&'static str>, by_state: Option<&'static str>) -> Can {
    let never = ["already_in_state", "invalid_transition", "brief_not_editable", "brief_not_in_review", BY_GATE];
    Can { allowed: refused.is_none(), reason: refused, applies: by_state.is_none_or(|why| !never.contains(&why)) }
}

const BY_GATE: &str = "approved_by_gate_decision";

/// `brief_action_refusal` for somebody who may edit.
pub(crate) fn action_refusal(action: &str, status: &str, has_frame: bool, gates: bool) -> Option<&'static str> {
    match action {
        "submit" if status != "draft" && status != "revising" => Some("brief_not_editable"),
        "submit" => (!has_frame && gates).then_some("frame_document_missing"),
        "return" => (status != "in_review").then_some("brief_not_in_review"),
        _ => (status == "in_review").then_some("brief_in_review"),
    }
}

/// `brief_approval_refusal`.
fn approval_refusal(status: &str, manage: bool, gates: bool, four_eyes: bool, mine: bool) -> Option<&'static str> {
    if gates {
        return Some(BY_GATE);
    }
    if status != "in_review" {
        return Some("brief_not_in_review");
    }
    if !manage {
        return Some("approval_permission_required");
    }
    (four_eyes && mine).then_some("approver_is_submitter")
}

/// `fresh`: the brief was submitted by this request, so no decision can have ended its review.
pub(crate) async fn brief_view(ctx: &Ctx, user: &Principal, db: &mut PgConnection, fresh: bool) -> Result<Value, Stop> {
    let project = ctx.project()?;
    let brief = load::required(ctx, db, false).await?;
    if !fresh && brief.status == "in_review" && brief.governance_document_id.is_some() {
        return Err(Stop::Forward("a review that a decision of governance may have ended"));
    }
    let (edit, manage) = (ctx.holds(user, EDIT)?, ctx.holds(user, MANAGE)?);
    let has_frame = frame_document(ctx, db).await?.is_some();
    let gates = !load::gates(ctx).await?.is_empty();
    let sql = "SELECT four_eyes FROM oe_governance_model WHERE project_id = $1";
    let four_eyes: Option<bool> =
        sqlx::query_scalar(sql).bind(project).fetch_optional(&mut *db).await.map_err(failed)?;
    let four_eyes = four_eyes.unwrap_or(true);
    let action = |name: &str| {
        let by_state = action_refusal(name, &brief.status, has_frame, gates);
        can(if edit { by_state } else { Some("edit_permission_required") }, by_state)
    };
    let mine = brief.submitted_by.as_deref() == Some(user.id.as_str());
    let approve = can(
        approval_refusal(&brief.status, manage, gates, four_eyes, mine),
        approval_refusal(&brief.status, true, gates, four_eyes, false),
    );
    let right = || {
        let refused = (!manage).then_some("manage_permission_required");
        can(refused, refused)
    };
    let mut requirements = load::requirements(db, &brief).await?;
    let count = requirements.len();
    let current = specification::hash(&mut requirements)?;
    let snapshot: Value =
        serde_json::from_str(&brief.bound_snapshot).map_err(|_| Stop::Forward("a snapshot that is no JSON"))?;
    let kept = match &snapshot {
        Value::Null => false,
        Value::Object(map) => !map.is_empty(),
        _ => return Err(Stop::Forward("a snapshot in another form")),
    };
    Ok(json!({
        "id": brief.id,
        "project_id": project,
        "catalogue_source": brief.catalogue_source,
        "catalogue_id": brief.catalogue_id,
        "catalogue_version": brief.catalogue_version,
        "status": brief.status,
        "title": brief.title,
        "summary": brief.summary,
        "requirement_set_id": brief.requirement_set_id,
        "schedule_id": brief.schedule_id,
        "operation_proof_date": brief.operation_proof_date,
        "governance_document_id": brief.governance_document_id,
        "submitted_by": brief.submitted_by,
        "submitted_at": brief.submitted_at,
        "approved_by": brief.approved_by,
        "approved_at": brief.approved_at,
        "approval_source": brief.approval_source,
        "has_bound_snapshot": kept,
        "bound_snapshot": if kept { snapshot } else { Value::Null },
        "requirements_changed": brief.bound_requirements_hash.as_ref().is_some_and(|bound| *bound != current),
        "requirement_count": count,
        "gates_in_use": gates,
        "can": {
            "manage": right(),
            "submit": action("submit"),
            "return": action("return"),
            "approve": approve,
            "edit": action("edit"),
            "publish": right(),
        },
    }))
}

pub(crate) async fn header(ctx: Ctx, user: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&brief_view(&ctx, &user, &mut db, false).await?)
}

/// `EngineeringBriefError`, worded in the language of the request.
pub(crate) fn refuse(ctx: &Ctx, status: StatusCode, code: &str, violations: Vec<Value>) -> Stop {
    let key = format!("engineering_brief.errors.{code}");
    let said = ctx.texts("modules/engineering_brief/messages").and_then(|texts| texts.say(&key, &[]));
    let message = match said {
        Ok(message) => message,
        Err(stop) => return stop,
    };
    let mut detail = json!({"code": code, "message_key": key, "message": message});
    if !violations.is_empty() {
        detail["violations"] = violations.into();
    }
    Refusal::new(status, detail).into()
}
