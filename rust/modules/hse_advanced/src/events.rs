//! The changes of analyses, permits and corrective actions that other modules hear of.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop,
    Written,
    body::{flag, id, list, stripped, text},
    json::dumps,
    new_id,
    stored::{Record, failed},
};
use serde_json::{Map, Value, json};

use crate::edit::{Sent, store};
use crate::generated::*;
use crate::write::{A_PERMIT, AN_ANALYSIS, JSA, PTW, needed, of_project, refused};

const CAPA: &str = "oe_hse_advanced_capa";
const SILENT: History = History::Silent("Python writes no history for this change");

fn told(name: &'static str, kind: &str, row: &str, data: Value) -> Events {
    Events::Send(vec![Event { name, source_module: "hse_advanced", object: format!("{kind}:{row}"), data }])
}

/// The state may move to `target`, or Python's refusal.
fn allowed(kind: &str, current: &str, target: &str, from: &[&str]) -> Result<(), Stop> {
    if from.contains(&current) {
        return Ok(());
    }
    let detail = format!("Invalid {kind} transition {current} \u{2192} {target}");
    Err(refused(StatusCode::CONFLICT, &detail))
}

fn text_of(value: impl Into<String>) -> Option<String> {
    Some(value.into())
}

// ── Job safety analyses ──

async fn read_analysis(change: &mut Change, row: &str) -> Result<JSAResponse, Stop> {
    const SQL: &str = concat!("SELECT ", jsaresponse!(), "FROM oe_hse_advanced_jsa t WHERE t.id = $1");
    sqlx::query_as(SQL).bind(row).fetch_one(change.db()).await.map_err(failed)
}

async fn submit_analysis(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, AN_ANALYSIS, "JSA not found").await?;
    let found = read_analysis(&mut change, &row).await?;
    allowed("JSA", &found.status, "under_review", &["draft"])?;
    store(&mut change, JSA, &row, vec![("status", text_of("under_review"), "")]).await?;
    let found = read_analysis(&mut change, &row).await?;
    let data = json!({"jsa_id": row, "project_id": found.project_id.0, "risk_score": found.risk_score});
    let reply = Reply::json(&found)?;
    Ok(change.done(reply, SILENT, told("hse.jsa.submitted", "jsa", &row, data)))
}

async fn approve_analysis(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, AN_ANALYSIS, "JSA not found").await?;
    let found = read_analysis(&mut change, &row).await?;
    allowed("JSA", &found.status, "approved", &["under_review"])?;
    let now = change.now().await?;
    let sent: Sent = vec![
        ("status", text_of("approved"), ""),
        ("approved_by", text_of(user.id.as_str()), ""),
        ("approved_at", Some(now), "::text::timestamptz"),
    ];
    store(&mut change, JSA, &row, sent).await?;
    let found = read_analysis(&mut change, &row).await?;
    let data = json!({"jsa_id": row, "project_id": found.project_id.0, "approver_id": user.id});
    let reply = Reply::json(&found)?;
    Ok(change.done(reply, SILENT, told("hse.jsa.approved", "jsa", &row, data)))
}

pub struct Cloning {
    project: String,
    work_date: String,
    location: Option<String>,
    prepared_by: Option<String>,
}

impl Input for Cloning {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The pattern asks for digits only, not for a day that exists.
        let date = |value: &Value| {
            stripped(10, 10)(value).filter(|text| {
                text.bytes().enumerate().all(|(at, byte)| match at {
                    4 | 7 => byte == b'-',
                    _ => byte.is_ascii_digit(),
                })
            })
        };
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            work_date: fields.get("work_date", date)?.required()?,
            location: fields.get("location", stripped(0, 500))?.optional(),
            prepared_by: fields.get("prepared_by", id)?.optional(),
        })
    }
}

/// `compute_jsa_risk` of the hazards a template holds, which nobody checked when they were stored.
fn risk(hazards: &[Record]) -> Result<i64, Stop> {
    let level = |hazard: &Record, name: &str| match hazard.get(name) {
        None | Some(Value::Null) => Ok(1),
        Some(value) => match value.as_i64() {
            Some(0) => Ok(1),
            Some(level) => Ok(level.clamp(1, 5)),
            None => Err(Stop::Forward("a level that is no whole number")),
        },
    };
    let mut worst = 0;
    for hazard in hazards {
        worst = worst.max(level(hazard, "severity")? * level(hazard, "likelihood")?);
    }
    Ok(worst)
}

async fn clone_template(ctx: Ctx, user: Principal, new: Cloning, mut change: Change) -> Result<Written, Stop> {
    const SQL: &str =
        concat!("SELECT ", jsatemplate_response!(), "FROM oe_hse_advanced_jsa_template t WHERE t.id = $1");
    let template = ctx.id("tpl_id")?;
    let found: Option<JSATemplateResponse> =
        sqlx::query_as(SQL).bind(template).fetch_optional(change.db()).await.map_err(failed)?;
    let found = found.ok_or_else(|| refused(StatusCode::NOT_FOUND, "JSA template not found"))?;
    if !found.is_active {
        return Err(refused(StatusCode::BAD_REQUEST, "Cannot clone an inactive JSA template"));
    }
    let hazards = found.hazards_json.0;
    let score = risk(&hazards)?;
    let count = hazards.len();
    let hazards = Value::Array(hazards.into_iter().map(Value::Object).collect());
    let ppe = Value::Array(found.required_ppe_json.0.into_iter().map(Value::from).collect());
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_hse_advanced_jsa (id, created_at, updated_at, project_id, task_description, location, \
         work_date, prepared_by, status, hazards, required_ppe, risk_score, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, 'draft', $7::text::json, $8::text::json, $9, $10 \
         FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(&new.project)
    .bind(&found.task_description)
    .bind(&new.location)
    .bind(&new.work_date)
    .bind(&new.prepared_by)
    .bind(dumps(&hazards))
    .bind(dumps(&ppe))
    .bind(i32::try_from(score).unwrap_or(25))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let made = read_analysis(&mut change, &row).await?;
    let data = json!({
        "template_id": template,
        "jsa_id": row,
        "project_id": made.project_id.0,
        "trade": found.trade,
        "hazards_count": count,
    });
    let reply = Reply::json(&made)?.created();
    Ok(change.done(reply, SILENT, told("hse.jsa.cloned_from_template", "jsa", &row, data)))
}

// ── Permits ──

async fn read_permit(change: &mut Change, row: &str) -> Result<PermitResponse, Stop> {
    const SQL: &str = concat!("SELECT ", permit_response!(), "FROM oe_hse_advanced_ptw t WHERE t.id = $1");
    sqlx::query_as(SQL).bind(row).fetch_one(change.db()).await.map_err(failed)
}

/// Store the fields, answer with the permit and tell of it.
async fn moved_permit(mut change: Change, name: &'static str, row: &str, sent: Sent) -> Result<Written, Stop> {
    store(&mut change, PTW, row, sent).await?;
    let found = read_permit(&mut change, row).await?;
    let data = json!({"permit_id": row, "permit_number": found.permit_number, "project_id": found.project_id.0});
    let reply = Reply::json(&found)?;
    Ok(change.done(reply, SILENT, told(name, "permit", row, data)))
}

pub struct Approval {
    conditions: String,
}

impl Input for Approval {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { conditions: needed(fields.get("conditions", text(0, 5000))?.sent())?.unwrap_or_default() })
    }
}

async fn approve_permit(ctx: Ctx, user: Principal, new: Approval, mut change: Change) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, A_PERMIT, "Permit not found").await?;
    let found = read_permit(&mut change, &row).await?;
    allowed("permit", &found.status, "approved", &["requested"])?;
    if found.applicant_id.is_some_and(|applicant| applicant.0 == user.id) {
        return Err(Stop::Forward("a refusal in the language of the user"));
    }
    let now = change.now().await?;
    let mut sent: Sent = vec![
        ("status", text_of("approved"), ""),
        ("approved_by", text_of(user.id.as_str()), ""),
        ("approved_at", Some(now), "::text::timestamptz"),
    ];
    if !new.conditions.is_empty() {
        sent.push(("conditions", Some(new.conditions), ""));
    }
    moved_permit(change, "hse.permit.approved", &row, sent).await
}

async fn activate_permit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, A_PERMIT, "Permit not found").await?;
    let found = read_permit(&mut change, &row).await?;
    allowed("permit", &found.status, "active", &["approved", "suspended"])?;
    let over: bool = sqlx::query_scalar("SELECT clock_timestamp() > work_end FROM oe_hse_advanced_ptw WHERE id = $1")
        .bind(&row)
        .fetch_one(change.db())
        .await?;
    if over {
        return Err(Stop::Forward("a refusal in the language of the user"));
    }
    let (_, missing) = crate::prerequisites(&found);
    if !missing.is_empty() {
        let detail = format!("Cannot activate permit - unmet prerequisites: {}", missing.join(", "));
        return Err(refused(StatusCode::CONFLICT, &detail));
    }
    if let Some(analysis) = &found.jsa_id {
        let state: Option<String> = sqlx::query_scalar("SELECT status FROM oe_hse_advanced_jsa WHERE id = $1")
            .bind(&analysis.0)
            .fetch_optional(change.db())
            .await?;
        if !state.is_some_and(|state| ["approved", "active"].contains(&state.as_str())) {
            let detail = "Cannot activate permit - linked JSA must be approved";
            return Err(refused(StatusCode::CONFLICT, detail));
        }
    }
    moved_permit(change, "hse.permit.activated", &row, vec![("status", text_of("active"), "")]).await
}

pub struct Closure {
    passed: bool,
    notes: String,
}

impl Input for Closure {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            passed: needed(fields.get("closure_checklist_passed", flag)?.sent())?.unwrap_or(true),
            notes: needed(fields.get("closure_notes", text(0, 5000))?.sent())?.unwrap_or_default(),
        })
    }
}

async fn close_permit(ctx: Ctx, user: Principal, new: Closure, mut change: Change) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, A_PERMIT, "Permit not found").await?;
    let found = read_permit(&mut change, &row).await?;
    allowed("permit", &found.status, "closed", &["active", "suspended"])?;
    if !new.passed {
        let detail = "Cannot close permit: closure_checklist_passed must be True";
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, detail));
    }
    let sent: Sent = vec![
        ("status", text_of("closed"), ""),
        ("closure_checklist_passed", text_of("true"), "::text::boolean"),
        ("closure_notes", Some(new.notes), ""),
    ];
    moved_permit(change, "hse.permit.closed", &row, sent).await
}

// ── Corrective actions ──

const A_CAPA: &str = "SELECT project_id FROM oe_hse_advanced_capa WHERE id = $1 FOR UPDATE";
const NO_CAPA: &str = "CAPA not found";

async fn read_capa(change: &mut Change, row: &str) -> Result<CAPAResponse, Stop> {
    const SQL: &str = concat!("SELECT ", caparesponse!(), "FROM oe_hse_advanced_capa t WHERE t.id = $1");
    sqlx::query_as(SQL).bind(row).fetch_one(change.db()).await.map_err(failed)
}

fn state_moved(row: &str, from: String, to: &str, metadata: Map<String, Value>) -> History {
    let entity_id = row.to_owned();
    let row = Activity { entity_type: "hse_capa", entity_id, action: "status_changed", module: None, metadata };
    History::Moved { row, from, to: to.to_owned() }
}

async fn escalate_capa(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, A_CAPA, NO_CAPA).await?;
    let prior = read_capa(&mut change, &row).await?.status;
    allowed("CAPA", &prior, "overdue", &["open", "in_progress"])?;
    store(&mut change, CAPA, &row, vec![("status", text_of("overdue"), "")]).await?;
    let found = read_capa(&mut change, &row).await?;
    let project = found.project_id.0.as_str();
    let events =
        told("hse.capa.escalated", "capa", &row, json!({"capa_id": row, "project_id": project, "title": found.title}));
    let about = Map::from_iter([("project_id".to_owned(), Value::from(project))]);
    let history = state_moved(&row, prior, "overdue", about);
    let reply = Reply::json(&found)?;
    Ok(change.done(reply, history, events))
}

pub struct Completion {
    notes: String,
}

impl Input for Completion {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { notes: needed(fields.get("verification_notes", text(0, 10000))?.sent())?.unwrap_or_default() })
    }
}

async fn complete_capa(ctx: Ctx, user: Principal, new: Completion, mut change: Change) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, A_CAPA, NO_CAPA).await?;
    let prior = read_capa(&mut change, &row).await?.status;
    allowed("CAPA", &prior, "completed", &["open", "in_progress", "overdue"])?;
    let noted = !new.notes.is_empty();
    let now = change.now().await?;
    let sent: Sent = vec![
        ("status", text_of("completed"), ""),
        ("completed_at", Some(now), "::text::timestamptz"),
        ("verification_notes", Some(new.notes), ""),
    ];
    store(&mut change, CAPA, &row, sent).await?;
    let found = read_capa(&mut change, &row).await?;
    let project = found.project_id.0.as_str();
    let events =
        told("hse.capa.completed", "capa", &row, json!({"capa_id": row, "project_id": project, "title": found.title}));
    let about = Map::from_iter([
        ("project_id".to_owned(), Value::from(project)),
        ("has_verification_notes".to_owned(), Value::from(noted)),
    ]);
    let history = state_moved(&row, prior, "completed", about);
    let reply = Reply::json(&found)?;
    Ok(change.done(reply, history, events))
}

pub struct Whys {
    steps: Vec<Value>,
    category: Option<String>,
}

/// One step as `FiveWhyStep` dumps it.
fn why(value: &Value) -> Option<Value> {
    let fields = value.as_object()?;
    let part = |name: &str| stripped(1, 2000)(fields.get(name)?);
    Some(json!({"why": part("why")?, "answer": part("answer")?}))
}

impl Input for Whys {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const CATEGORIES: [&str; 7] =
            ["manpower", "method", "material", "machine", "environment", "management", "other"];
        let category = |value: &Value| stripped(0, 50)(value).filter(|text| CATEGORIES.contains(&text.as_str()));
        Ok(Self {
            steps: needed(fields.get("steps", list(0, usize::MAX, why))?.sent())?.unwrap_or_default(),
            category: fields.get("root_cause_category", category)?.optional(),
        })
    }
}

async fn record_whys(ctx: Ctx, user: Principal, new: Whys, mut change: Change) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, A_CAPA, NO_CAPA).await?;
    let count = new.steps.len();
    if count < 3 {
        let detail = "5-Whys analysis must have at least 3 steps \
                      (TPS guidance: keep asking 'why' until the root cause surfaces).";
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, detail));
    }
    if count > 10 {
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "5-Whys chain capped at 10 steps"));
    }
    let status = read_capa(&mut change, &row).await?.status;
    if ["completed", "cancelled"].contains(&status.as_str()) {
        let remedy = if status == "completed" { " Record a failed effectiveness check to reopen it." } else { "" };
        let detail =
            format!("The 5-Whys of a {status} CAPA is part of its closure record and cannot be rewritten.{remedy}");
        return Err(refused(StatusCode::CONFLICT, &detail));
    }
    let mut sent: Sent = vec![("five_whys", Some(dumps(&Value::Array(new.steps))), "::text::json")];
    if let Some(category) = &new.category {
        sent.push(("root_cause_category", Some(category.clone()), ""));
    }
    store(&mut change, CAPA, &row, sent).await?;
    let found = read_capa(&mut change, &row).await?;
    let data = json!({
        "capa_id": row,
        "project_id": found.project_id.0,
        "steps_count": count,
        "category": new.category,
    });
    let reply = Reply::json(&found)?;
    Ok(change.done(reply, SILENT, told("hse.capa.root_cause_recorded", "capa", &row, data)))
}

pub struct Effect {
    effective: bool,
    notes: String,
}

impl Input for Effect {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            effective: needed(fields.get("effective", flag)?.sent())?.unwrap_or(true),
            notes: needed(fields.get("notes", stripped(0, 10000))?.sent())?.unwrap_or_default(),
        })
    }
}

async fn verify_effect(ctx: Ctx, user: Principal, new: Effect, mut change: Change) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, A_CAPA, NO_CAPA).await?;
    let found = read_capa(&mut change, &row).await?;
    if found.status != "completed" {
        let detail = "Effectiveness can only be verified on completed CAPAs";
        return Err(refused(StatusCode::CONFLICT, detail));
    }
    let now = change.now().await?;
    let mut sent: Sent = vec![
        ("effectiveness_verified_at", Some(now), "::text::timestamptz"),
        ("effectiveness_verified_by", text_of(user.id.as_str()), ""),
    ];
    let extra = match (new.effective, new.notes.as_str()) {
        (true, "") => None,
        (true, notes) => Some(format!("\n[Effective: {notes}]")),
        (false, "") => Some("\n[Effectiveness check failed]".to_owned()),
        (false, notes) => Some(format!("\n[Effectiveness check failed: {notes}]")),
    };
    if !new.effective {
        sent.push(("status", text_of("in_progress"), ""));
    }
    if let Some(extra) = extra {
        sent.push(("verification_notes", Some(format!("{}{extra}", found.verification_notes)), ""));
    }
    store(&mut change, CAPA, &row, sent).await?;
    let found = read_capa(&mut change, &row).await?;
    let data = json!({"capa_id": row, "project_id": found.project_id.0, "effective": new.effective});
    let reply = Reply::json(&found)?;
    Ok(change.done(reply, SILENT, told("hse.capa.effectiveness_verified", "capa", &row, data)))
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

pub(crate) fn declare(module: Module) -> Module {
    let update = of_record("hse_advanced.update");
    let in_body = Access::ProjectInBody { permission: Some("hse_advanced.create"), rule: Rule::Shared };
    let approve = of_record("hse_advanced.approve_permit");
    let close = of_record("hse_advanced.close_permit");
    let verify = of_record("hse_advanced.verify_effectiveness");
    module
        .write("submit_jsa", Method::POST, at!("jsa/{item_id}/submit"), update, State::On, submit_analysis)
        .write(
            "approve_jsa",
            Method::POST,
            at!("jsa/{item_id}/approve"),
            of_record("hse_advanced.approve_jsa"),
            State::On,
            approve_analysis,
        )
        .write_body(
            "clone_jsa_template",
            Method::POST,
            at!("jsa-templates/{tpl_id}/clone"),
            in_body,
            State::On,
            clone_template,
        )
        .write_body(
            "approve_permit",
            Method::POST,
            at!("permits/{item_id}/approve"),
            approve,
            State::On,
            approve_permit,
        )
        .write(
            "activate_permit",
            Method::POST,
            at!("permits/{item_id}/activate"),
            of_record("hse_advanced.activate_permit"),
            State::On,
            activate_permit,
        )
        .write_body("close_permit", Method::POST, at!("permits/{item_id}/close"), close, State::On, close_permit)
        .write(
            "escalate_capa",
            Method::POST,
            at!("capas/{item_id}/escalate"),
            of_record("hse_advanced.escalate_capa"),
            State::On,
            escalate_capa,
        )
        .write_body(
            "complete_capa",
            Method::POST,
            at!("capas/{item_id}/complete"),
            of_record("hse_advanced.close_capa"),
            State::On,
            complete_capa,
        )
        .write_body("set_five_whys", Method::POST, at!("capas/{item_id}/five-whys"), update, State::On, record_whys)
        .write_body(
            "verify_effectiveness",
            Method::POST,
            at!("capas/{item_id}/effectiveness"),
            verify,
            State::On,
            verify_effect,
        )
}
