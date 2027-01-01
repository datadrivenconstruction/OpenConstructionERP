//! Changes of audits, permits, job safety analyses and corrective actions.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State,
    Stop, Update, Written,
    body::{day, decimal, flag, id, list, one_of, stripped, text},
    json::dumps,
    new_id, projects,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Map, Value};

use crate::generated::*;
use crate::write::{
    A_PERMIT, AN_ANALYSIS, analysis, hazard, lock, needed, of_project, permit, refused, remove, strings,
};

/// The fields the body sends, by name, with what each column gets.
pub(crate) type Sent = Vec<(&'static str, Option<String>, &'static str)>;

fn history(
    change: Change,
    reply: Reply,
    entity_type: &'static str,
    row: &str,
    action: &'static str,
    metadata: Map<String, Value>,
) -> Result<Written, Stop> {
    let activity = Activity { entity_type, entity_id: row.to_owned(), action, module: None, metadata };
    Ok(change.done(reply, History::Rows(vec![activity]), Events::Silent("Python publishes no event for this change")))
}

pub(crate) fn silent(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("Python writes no history for this change");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

/// What the history says of an edit, or nothing when the body sent no field.
fn edited(
    change: Change,
    reply: Reply,
    entity_type: &'static str,
    row: &str,
    mut metadata: Map<String, Value>,
    mut names: Vec<&'static str>,
) -> Result<Written, Stop> {
    if names.is_empty() {
        return silent(change, reply);
    }
    names.sort_unstable();
    metadata.insert("fields".into(), names.into());
    history(change, reply, entity_type, row, "updated", metadata)
}

pub(crate) fn about(pairs: Vec<(&str, String)>) -> Map<String, Value> {
    pairs.into_iter().map(|(name, value)| (name.to_owned(), Value::String(value))).collect()
}

pub(crate) async fn store(
    change: &mut Change,
    table: &'static str,
    row: &str,
    sent: Sent,
) -> Result<Vec<&'static str>, Stop> {
    let mut update = Update::new(table);
    let names = sent.iter().map(|(name, ..)| *name).collect();
    for (column, value, cast) in sent {
        update.put(column, value, cast);
    }
    update.run(row, change.db()).await?;
    Ok(names)
}

/// A UTC time written out, the one form that is read here.
pub(crate) fn moment(value: &Value) -> Option<String> {
    let text = value.as_str()?;
    let bare = text.strip_suffix('Z').or_else(|| text.strip_suffix("+00:00"))?;
    let (date, time) = bare.split_once('T')?;
    day(&Value::from(date))?;
    let (clock, part) = time.split_once('.').map_or((time, None), |(clock, part)| (clock, Some(part)));
    let digits = |part: &str| !part.is_empty() && part.bytes().all(|byte| byte.is_ascii_digit());
    let mut pieces = clock.split(':');
    for most in [23, 59, 59] {
        let piece = pieces.next()?;
        if piece.len() != 2 || !digits(piece) || piece.parse::<u8>().ok()? > most {
            return None;
        }
    }
    let fraction = part.is_none_or(|part| part.len() <= 6 && digits(part));
    (date.len() == 10 && pieces.next().is_none() && fraction).then(|| text.to_owned())
}

/// A field the column takes as text, where a null is Python's to answer.
pub(crate) fn put<T>(
    fields: &Fields,
    sent: &mut Sent,
    name: &'static str,
    read: impl FnOnce(&Value) -> Option<T>,
    shown: impl FnOnce(T) -> String,
    cast: &'static str,
) -> Result<(), Stop> {
    let field = fields.get(name, read)?.sent();
    if let Some(value) = needed(field)? {
        sent.push((name, Some(shown(value)), cast));
    }
    Ok(())
}

/// A field whose column takes a null.
pub(crate) fn put_or_null<T>(
    fields: &Fields,
    sent: &mut Sent,
    name: &'static str,
    read: impl FnOnce(&Value) -> Option<T>,
    shown: impl FnOnce(T) -> String,
    cast: &'static str,
) -> Result<(), Stop> {
    if let Some(value) = fields.get(name, read)?.sent() {
        sent.push((name, value.map(shown), cast));
    }
    Ok(())
}

// ── Audits ──

const AUDIT_TYPES: [&str; 4] = ["internal", "external", "regulatory", "site_walk"];
const AUDIT_STATES: [&str; 4] = ["scheduled", "in_progress", "completed", "cancelled"];

fn of_these<'a>(allowed: &'a [&'a str]) -> impl Fn(&Value) -> Option<String> + 'a {
    move |value| stripped(0, 50)(value).filter(|text| one_of(allowed)(&Value::from(text.as_str())).is_some())
}

const A_PROJECT_AUDIT: &str = "SELECT project_id FROM oe_hse_advanced_audit WHERE id = $1 FOR UPDATE";

async fn audit(change: &mut Change, row: &str) -> Result<Reply, Stop> {
    let row: AuditResponse = sqlx::query_as(AN_AUDIT).bind(row).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&row)
}

pub struct NewAudit {
    project: String,
    kind: String,
    conducted_at: String,
    conducted_by: Option<String>,
    status: String,
    summary: String,
    template: Option<String>,
}

impl Input for NewAudit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            kind: fields.get("audit_type", of_these(&AUDIT_TYPES))?.or("internal".into())?,
            conducted_at: fields.get("conducted_at", moment)?.required()?,
            conducted_by: fields.get("conducted_by", id)?.optional(),
            status: fields.get("status", of_these(&AUDIT_STATES))?.or("scheduled".into())?,
            summary: fields.get("summary", stripped(0, 10000))?.or(String::new())?,
            template: fields.get("checklist_template_ref", id)?.optional(),
        })
    }
}

async fn create_audit(_: Ctx, user: Principal, new: NewAudit, mut change: Change) -> Result<Written, Stop> {
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_hse_advanced_audit (id, created_at, updated_at, project_id, audit_type, conducted_at, \
         conducted_by, status, summary, checklist_template_ref, created_by) \
         SELECT $1, t, t, $2, $3, $4::text::timestamptz, $5, $6, $7, $8, $9 FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(&new.project)
    .bind(&new.kind)
    .bind(&new.conducted_at)
    .bind(&new.conducted_by)
    .bind(&new.status)
    .bind(&new.summary)
    .bind(&new.template)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = audit(&mut change, &row).await?.created();
    silent(change, reply)
}

pub struct AuditChange(Sent);

impl Input for AuditChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Sent::new();
        let same = |text: String| text;
        put(fields, &mut sent, "audit_type", of_these(&AUDIT_TYPES), same, "")?;
        put(fields, &mut sent, "conducted_at", moment, same, "::text::timestamptz")?;
        for name in ["score_total", "max_score"] {
            put_or_null(fields, &mut sent, name, decimal(5, 2), |number| number.to_string(), "::text::numeric")?;
        }
        put(fields, &mut sent, "status", of_these(&AUDIT_STATES), same, "")?;
        put(fields, &mut sent, "summary", stripped(0, 10000), same, "")?;
        Ok(Self(sent))
    }
}

async fn update_audit(ctx: Ctx, user: Principal, new: AuditChange, mut change: Change) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, A_PROJECT_AUDIT, "Audit not found").await?;
    let names = store(&mut change, "oe_hse_advanced_audit", &row, new.0).await?;
    let found: AuditResponse = sqlx::query_as(AN_AUDIT).bind(&row).fetch_one(change.db()).await.map_err(failed)?;
    let metadata = about(vec![("project_id", found.project_id.0.clone())]);
    let reply = Reply::json(&found)?;
    edited(change, reply, "hse_audit", &row, metadata, names)
}

const AN_AUDIT: &str = concat!("SELECT ", audit_response!(), "FROM oe_hse_advanced_audit t WHERE t.id = $1");

async fn delete_audit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, A_PROJECT_AUDIT, "Audit not found").await?;
    let (project, kind, status): (String, String, String) =
        sqlx::query_as("SELECT project_id, audit_type, status FROM oe_hse_advanced_audit WHERE id = $1")
            .bind(&row)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    remove(&mut change, "DELETE FROM oe_hse_advanced_audit WHERE id = $1", &row).await?;
    let metadata = about(vec![("project_id", project), ("audit_type", kind), ("status", status)]);
    history(change, Reply::nothing(), "hse_audit", &row, "deleted", metadata)
}

// ── Findings ──

pub struct NewFinding {
    description: String,
    category: String,
    severity: String,
    passed: bool,
    evidence: Option<String>,
}

/// `_validate_safe_url`: a web address or a path, nothing with another scheme.
pub(crate) fn address(value: &Value) -> Option<Option<String>> {
    let text = text(0, 1000)(value)?;
    let bare = stripped(0, 1000)(&Value::from(text))?;
    if bare.is_empty() {
        return Some(None);
    }
    let lower = bare.to_ascii_lowercase();
    let web = ["http://", "https://", "/"].iter().any(|start| lower.starts_with(start));
    let plain = !bare.split('/').next().is_some_and(|first| first.contains(':'));
    (web || plain).then_some(Some(bare))
}

impl Input for NewFinding {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const CATEGORIES: [&str; 7] = ["PPE", "permit", "housekeeping", "electrical", "fire", "environmental", "other"];
        Ok(Self {
            description: fields.get("item_description", text(1, 2000))?.required()?,
            category: fields.get("category", one_of(&CATEGORIES))?.or("other".into())?,
            severity: fields.get("severity", one_of(&["low", "med", "high", "critical"]))?.or("low".into())?,
            passed: fields.get("is_passed", flag)?.or(true)?,
            evidence: fields.get("evidence_url", address)?.optional().flatten(),
        })
    }
}

#[derive(Serialize, sqlx::FromRow)]
struct FindingMade {
    id: Id,
    audit_id: Id,
    item_description: String,
    category: String,
    severity: String,
    is_passed: bool,
    evidence_url: Option<String>,
    corrective_action_ref: Option<Id>,
    created_at: String,
    updated_at: String,
}

async fn create_finding(ctx: Ctx, user: Principal, new: NewFinding, mut change: Change) -> Result<Written, Stop> {
    let audit = of_project(&ctx, &user, &mut change, A_PROJECT_AUDIT, "Audit not found").await?;
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_hse_advanced_audit_finding (id, created_at, updated_at, audit_id, item_description, \
         category, severity, is_passed, evidence_url) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7 FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(&audit)
    .bind(&new.description)
    .bind(&new.category)
    .bind(&new.severity)
    .bind(new.passed)
    .bind(&new.evidence)
    .execute(change.db())
    .await?;
    const SQL: &str = concat!(
        "SELECT t.id, t.audit_id, t.item_description, t.category, t.severity, t.is_passed, t.evidence_url, ",
        "t.corrective_action_ref, ",
        oe_core::moment!("t.created_at"),
        " AS created_at, ",
        oe_core::moment!("t.updated_at"),
        " AS updated_at FROM oe_hse_advanced_audit_finding t WHERE t.id = $1"
    );
    let made: FindingMade = sqlx::query_as(SQL).bind(&row).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&made)?.created();
    silent(change, reply)
}

async fn delete_finding(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("finding_id")?;
    let project: Option<String> = sqlx::query_scalar(
        "SELECT a.project_id FROM oe_hse_advanced_audit_finding f JOIN oe_hse_advanced_audit a ON a.id = f.audit_id \
         WHERE f.id = $1 FOR UPDATE OF f",
    )
    .bind(row)
    .fetch_optional(change.db())
    .await?;
    // A finding that is not there is deleted without a word, as Python does.
    if let Some(project) = project {
        projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
        remove(&mut change, "DELETE FROM oe_hse_advanced_audit_finding WHERE id = $1", row).await?;
    }
    silent(change, Reply::nothing())
}

// ── Permits ──

pub struct PermitChange {
    sent: Sent,
}

impl Input for PermitChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // New times run the site rules, and a linked analysis is looked up, both by Python.
        for name in ["work_start", "work_end"] {
            if fields.get(name, |_| Some(()))?.sent().is_some() {
                return Err(Stop::Forward("a time the site rules look at"));
            }
        }
        if fields.get("jsa_id", |_| Some(()))?.sent().flatten().is_some() {
            return Err(Stop::Forward("an analysis Python looks up"));
        }
        let mut sent = Sent::new();
        let same = |text: String| text;
        put(fields, &mut sent, "description", stripped(0, 5000), same, "")?;
        put_or_null(fields, &mut sent, "location", stripped(0, 500), same, "")?;
        put_or_null(fields, &mut sent, "supervisor_id", id, same, "")?;
        put(fields, &mut sent, "conditions", stripped(0, 5000), same, "")?;
        if fields.get("jsa_id", |_| Some(()))?.sent().is_some() {
            sent.push(("jsa_id", None, ""));
        }
        Ok(Self { sent })
    }
}

async fn update_permit(ctx: Ctx, user: Principal, new: PermitChange, mut change: Change) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, A_PERMIT, "Permit not found").await?;
    let (status, ordered): (String, Option<bool>) =
        sqlx::query_as("SELECT status, work_end > work_start FROM oe_hse_advanced_ptw WHERE id = $1")
            .bind(&row)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    if !["requested", "approved", "suspended"].contains(&status.as_str()) {
        let detail = format!("Cannot edit a permit in status '{status}'");
        return Err(refused(StatusCode::CONFLICT, &detail));
    }
    if ordered == Some(false) {
        let detail = "work_end must be after work_start";
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    }
    let mut sent = new.sent;
    // An edit of an approved permit sends it back to be approved again.
    if !sent.is_empty() && status != "requested" {
        sent.push(("status", Some("requested".into()), ""));
        sent.push(("approved_by", None, ""));
        sent.push(("approved_at", None, "::text::timestamptz"));
    }
    let names = store(&mut change, "oe_hse_advanced_ptw", &row, sent).await?;
    let (project, number): (String, String) =
        sqlx::query_as("SELECT project_id, permit_number FROM oe_hse_advanced_ptw WHERE id = $1")
            .bind(&row)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    let metadata = about(vec![("project_id", project), ("permit_number", number)]);
    let reply = permit(&mut change, &row).await?;
    edited(change, reply, "hse_permit", &row, metadata, names)
}

async fn delete_permit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, A_PERMIT, "Permit not found").await?;
    let (project, number, status): (String, String, String) =
        sqlx::query_as("SELECT project_id, permit_number, status FROM oe_hse_advanced_ptw WHERE id = $1")
            .bind(&row)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    remove(&mut change, "DELETE FROM oe_hse_advanced_ptw WHERE id = $1", &row).await?;
    let metadata = about(vec![("project_id", project), ("permit_number", number), ("status", status)]);
    history(change, Reply::nothing(), "hse_permit", &row, "deleted", metadata)
}

// ── Job safety analyses ──

fn first(text: &str) -> String {
    text.chars().take(200).collect()
}

/// A hazard with the fields it was sent with. Python stores no default in one that is edited.
fn sent_hazard(value: &Value) -> Option<(Map<String, Value>, i64)> {
    let sent = value.as_object()?;
    let (mut entry, score) = hazard(value)?;
    entry.retain(|name, _| sent.contains_key(name));
    Some((entry, score))
}

pub struct AnalysisChange(Sent);

impl Input for AnalysisChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const STATES: [&str; 5] = ["draft", "under_review", "approved", "active", "archived"];
        let mut sent = Sent::new();
        let same = |text: String| text;
        let date = |value: &Value| stripped(10, 10)(value).filter(|text| day(&Value::from(text.as_str())).is_some());
        put(fields, &mut sent, "task_description", stripped(1, 5000), same, "")?;
        put_or_null(fields, &mut sent, "location", stripped(0, 500), same, "")?;
        put(fields, &mut sent, "work_date", date, same, "")?;
        if let Some(hazards) = needed(fields.get("hazards", list(0, usize::MAX, sent_hazard))?.sent())? {
            let risk = hazards.iter().map(|(_, score)| *score).max().unwrap_or(0);
            let entries = Value::Array(hazards.into_iter().map(|(entry, _)| Value::Object(entry)).collect());
            sent.push(("hazards", Some(dumps(&entries)), "::text::json"));
            sent.push(("risk_score", Some(risk.to_string()), "::text::integer"));
        }
        put(fields, &mut sent, "required_ppe", strings, |items| dumps(&items), "::text::json")?;
        put(fields, &mut sent, "status", of_these(&STATES), same, "")?;
        Ok(Self(sent))
    }
}

async fn update_analysis(ctx: Ctx, user: Principal, new: AnalysisChange, mut change: Change) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, AN_ANALYSIS, "JSA not found").await?;
    let status =
        lock(&mut change, "SELECT status FROM oe_hse_advanced_jsa WHERE id = $1", &row, "JSA not found").await?;
    let content = new.0.iter().any(|(name, ..)| *name != "status");
    if content && !["draft", "under_review"].contains(&status.as_str()) {
        let detail = format!("Cannot edit a JSA in status '{status}' - revert it to draft before changing content");
        return Err(refused(StatusCode::CONFLICT, &detail));
    }
    let names = store(&mut change, "oe_hse_advanced_jsa", &row, new.0).await?;
    let project = lock(&mut change, AN_ANALYSIS, &row, "JSA not found").await?;
    let reply = analysis(&mut change, &row).await?;
    edited(change, reply, "hse_jsa", &row, about(vec![("project_id", project)]), names)
}

async fn delete_analysis(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, AN_ANALYSIS, "JSA not found").await?;
    let (project, status, task): (String, String, String) =
        sqlx::query_as("SELECT project_id, status, task_description FROM oe_hse_advanced_jsa WHERE id = $1")
            .bind(&row)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    if ["approved", "active", "archived"].contains(&status.as_str()) {
        let remedy = if status == "archived" { "It is kept as the record." } else { "Archive it instead." };
        let detail = format!("An {status} JSA is the signed safety record and cannot be deleted. {remedy}");
        return Err(refused(StatusCode::CONFLICT, &detail));
    }
    remove(&mut change, "DELETE FROM oe_hse_advanced_jsa WHERE id = $1", &row).await?;
    let metadata = about(vec![("project_id", project), ("status", status), ("task_description", first(&task))]);
    history(change, Reply::nothing(), "hse_jsa", &row, "deleted", metadata)
}

// ── Corrective actions ──

const A_CAPA: &str = "SELECT project_id FROM oe_hse_advanced_capa WHERE id = $1 FOR UPDATE";
const CLOSED: [&str; 2] = ["completed", "cancelled"];

pub struct CapaChange(Sent);

impl Input for CapaChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const STATES: [&str; 5] = ["open", "in_progress", "completed", "overdue", "cancelled"];
        const CAUSES: [&str; 7] = ["manpower", "method", "material", "machine", "environment", "management", "other"];
        let mut sent = Sent::new();
        let same = |text: String| text;
        let date = |value: &Value| day(value).and_then(|_| value.as_str().map(str::to_owned));
        put(fields, &mut sent, "title", stripped(1, 500), same, "")?;
        put(fields, &mut sent, "description", stripped(0, 10000), same, "")?;
        put_or_null(fields, &mut sent, "owner_user_id", id, same, "")?;
        put(fields, &mut sent, "target_date", date, same, "::text::date")?;
        put(fields, &mut sent, "status", of_these(&STATES), same, "")?;
        put(fields, &mut sent, "verification_notes", stripped(0, 10000), same, "")?;
        put_or_null(fields, &mut sent, "root_cause_category", of_these(&CAUSES), same, "")?;
        Ok(Self(sent))
    }
}

/// `_refuse_capa_patch_past_its_actions`
fn past_its_actions(current: &str, notes: &str, cause: Option<&str>, sent: &Sent) -> Option<String> {
    let closed = CLOSED.contains(&current);
    let value = |name: &str| sent.iter().find(|(column, ..)| *column == name).map(|(_, value, _)| value.as_deref());
    if let Some(Some(target)) = value("status")
        && target != current
    {
        if closed {
            let remedy = if current == "completed" {
                "Record a failed effectiveness check to reopen it."
            } else {
                "Raise a new CAPA instead."
            };
            return Some(format!("A {current} CAPA cannot change status by an edit. {remedy}"));
        }
        let action = match target {
            "completed" => Some("complete"),
            "cancelled" => Some("cancel"),
            "overdue" => Some("escalate"),
            _ => None,
        };
        if let Some(action) = action {
            return Some(format!(
                "A CAPA is set to {target} only through the {action} action, which records it and checks the state \
                 machine."
            ));
        }
        if !matches!((current, target), ("open" | "overdue", "in_progress")) {
            return Some(format!("Invalid CAPA transition {current} \u{2192} {target}"));
        }
    }
    let rewritten = |name, stored: &str| closed && value(name).is_some_and(|new| new.unwrap_or("") != stored);
    if rewritten("verification_notes", notes) {
        return Some(format!(
            "The verification notes of a {current} CAPA are its closure record and cannot be edited."
        ));
    }
    rewritten("root_cause_category", cause.unwrap_or(""))
        .then(|| format!("The root cause of a {current} CAPA is part of its closure record and cannot be rewritten."))
}

async fn update_capa(ctx: Ctx, user: Principal, new: CapaChange, mut change: Change) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, A_CAPA, "CAPA not found").await?;
    let (status, notes, cause): (String, String, Option<String>) = sqlx::query_as(
        "SELECT status, verification_notes, root_cause_category FROM oe_hse_advanced_capa WHERE id = $1",
    )
    .bind(&row)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    if let Some(detail) = past_its_actions(&status, &notes, cause.as_deref(), &new.0) {
        return Err(refused(StatusCode::CONFLICT, &detail));
    }
    let names = store(&mut change, "oe_hse_advanced_capa", &row, new.0).await?;
    const SQL: &str = concat!("SELECT ", caparesponse!(), "FROM oe_hse_advanced_capa t WHERE t.id = $1");
    let found: CAPAResponse = sqlx::query_as(SQL).bind(&row).fetch_one(change.db()).await.map_err(failed)?;
    let metadata = about(vec![("project_id", found.project_id.0.clone())]);
    let reply = Reply::json(&found)?;
    edited(change, reply, "hse_capa", &row, metadata, names)
}

async fn delete_capa(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, A_CAPA, "CAPA not found").await?;
    let (project, title, status): (String, String, String) =
        sqlx::query_as("SELECT project_id, title, status FROM oe_hse_advanced_capa WHERE id = $1")
            .bind(&row)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    if CLOSED.contains(&status.as_str()) {
        let detail = format!("A {status} CAPA is the closure record of its finding and cannot be deleted.");
        return Err(refused(StatusCode::CONFLICT, &detail));
    }
    remove(&mut change, "DELETE FROM oe_hse_advanced_capa WHERE id = $1", &row).await?;
    let metadata = about(vec![("project_id", project), ("title", first(&title)), ("status", status)]);
    history(change, Reply::nothing(), "hse_capa", &row, "deleted", metadata)
}

// ── Routes ──

const fn of_record(permission: &'static str) -> Access {
    Access::NoProject { permission: Some(permission), reason: "the handler checks the project of the record" }
}

macro_rules! at {
    ($path:literal) => {
        concat!("/api/v1/hse-advanced/", $path)
    };
}

const UPDATE: &str = "hse_advanced.update";
const DELETE: &str = "hse_advanced.delete";

pub(crate) fn declare(module: Module) -> Module {
    let audit = at!("audits/{item_id}");
    let permit = at!("permits/{item_id}");
    let analysis = at!("jsa/{item_id}");
    let capa = at!("capas/{item_id}");
    let in_body = Access::ProjectInBody { permission: Some("hse_advanced.create"), rule: Rule::Shared };
    module
        .write_body("create_audit", Method::POST, at!("audits/"), in_body, State::On, create_audit)
        .write_body("update_audit", Method::PATCH, audit, of_record(UPDATE), State::On, update_audit)
        .write("delete_audit", Method::DELETE, audit, of_record(DELETE), State::On, delete_audit)
        .write_body(
            "create_finding",
            Method::POST,
            at!("audits/{item_id}/findings"),
            of_record("hse_advanced.conduct_audit"),
            State::On,
            create_finding,
        )
        .write(
            "delete_finding",
            Method::DELETE,
            at!("audit-findings/{finding_id}"),
            of_record(DELETE),
            State::On,
            delete_finding,
        )
        .write_body("update_permit", Method::PATCH, permit, of_record(UPDATE), State::On, update_permit)
        .write("delete_permit", Method::DELETE, permit, of_record(DELETE), State::On, delete_permit)
        .write_body("update_jsa", Method::PATCH, analysis, of_record(UPDATE), State::On, update_analysis)
        .write("delete_jsa", Method::DELETE, analysis, of_record(DELETE), State::On, delete_analysis)
        .write_body("update_capa", Method::PATCH, capa, of_record(UPDATE), State::On, update_capa)
        .write("delete_capa", Method::DELETE, capa, of_record(DELETE), State::On, delete_capa)
}
