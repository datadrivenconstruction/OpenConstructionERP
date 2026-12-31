//! Investigations and incident actions, which hang off an incident of the safety module, attendance
//! added to a talk, and the cancelling of a corrective action.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule, State,
    Stop, Written, ask,
    body::{day, id, one_of, stripped, text},
    moment, new_id, projects,
    stored::{Id, failed},
};
use serde::Serialize;
use sqlx::FromRow;

use crate::edit::{Sent, about, address, moment as instant, put, put_or_null, silent, store};
use crate::generated::*;
use crate::write::{lock, of_project, refused};

/// The guard of a row that names an incident and no project. An incident that is not there is not
/// checked, as in Python.
async fn may_open(ctx: &Ctx, user: &Principal, change: &mut Change, incident: &str) -> Result<(), Stop> {
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_safety_incident WHERE id = $1")
        .bind(incident)
        .fetch_optional(change.db())
        .await?;
    if let Some(project) = project {
        projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    }
    Ok(())
}

fn moved(
    change: Change,
    reply: Reply,
    entity_type: &'static str,
    row: &str,
    states: (String, &'static str),
    metadata: (&str, String),
) -> Written {
    let activity = Activity {
        entity_type,
        entity_id: row.to_owned(),
        action: "status_changed",
        module: None,
        metadata: about(vec![metadata]),
    };
    let history = History::Moved { row: activity, from: states.0, to: states.1.to_owned() };
    change.done(reply, history, Events::Silent("Python publishes no event for this change"))
}

// ── Investigations ──

const INVESTIGATION: &str = "oe_hse_advanced_incident_investigation";
const METHODS: [&str; 4] = ["5_whys", "fishbone", "timeline", "swot"];
const PROGRESS: [&str; 3] = ["in_progress", "completed", "abandoned"];

fn among(allowed: &'static [&'static str]) -> impl Fn(&serde_json::Value) -> Option<String> {
    move |value| stripped(0, 50)(value).filter(|text| allowed.contains(&text.as_str()))
}

#[derive(Serialize, FromRow)]
struct Investigation {
    id: Id,
    incident_ref: Id,
    investigation_lead: Option<Id>,
    started_at: String,
    completed_at: Option<String>,
    method: String,
    findings: String,
    recommendations: String,
    status: String,
    report_url: Option<String>,
    created_at: String,
    updated_at: String,
}

async fn investigation(change: &mut Change, row: &str) -> Result<Investigation, Stop> {
    const SQL: &str = concat!(
        "SELECT t.id, t.incident_ref, t.investigation_lead, ",
        moment!("t.started_at"),
        " AS started_at, ",
        moment!("t.completed_at"),
        " AS completed_at, t.method, t.findings, t.recommendations, t.status, t.report_url, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_hse_advanced_incident_investigation t WHERE t.id = $1"
    );
    sqlx::query_as(SQL).bind(row).fetch_one(change.db()).await.map_err(failed)
}

/// The investigation of the path, locked, once the user may open its incident's project.
async fn of_incident(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, Investigation), Stop> {
    let row = ctx.id("item_id")?;
    let incident = lock(
        change,
        "SELECT incident_ref FROM oe_hse_advanced_incident_investigation WHERE id = $1 FOR UPDATE",
        row,
        "Investigation not found",
    )
    .await?;
    may_open(ctx, user, change, &incident).await?;
    let found = investigation(change, row).await?;
    Ok((row.to_owned(), found))
}

pub struct NewInvestigation {
    incident: String,
    lead: Option<String>,
    started_at: String,
    method: String,
    findings: String,
    recommendations: String,
    status: String,
    report_url: Option<String>,
}

impl Input for NewInvestigation {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            incident: fields.get("incident_ref", id)?.required()?,
            lead: fields.get("investigation_lead", id)?.optional(),
            started_at: fields.get("started_at", instant)?.required()?,
            method: fields.get("method", among(&METHODS))?.or("5_whys".into())?,
            findings: fields.get("findings", stripped(0, 20000))?.or(String::new())?,
            recommendations: fields.get("recommendations", stripped(0, 20000))?.or(String::new())?,
            status: fields.get("status", among(&PROGRESS))?.or("in_progress".into())?,
            report_url: fields.get("report_url", address)?.optional().flatten(),
        })
    }
}

async fn create_investigation(
    ctx: Ctx,
    user: Principal,
    new: NewInvestigation,
    mut change: Change,
) -> Result<Written, Stop> {
    may_open(&ctx, &user, &mut change, &new.incident).await?;
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_hse_advanced_incident_investigation (id, created_at, updated_at, incident_ref, \
         investigation_lead, started_at, method, findings, recommendations, status, report_url, created_by) \
         SELECT $1, t, t, $2, $3, $4::text::timestamptz, $5, $6, $7, $8, $9, $10 FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(&new.incident)
    .bind(&new.lead)
    .bind(&new.started_at)
    .bind(&new.method)
    .bind(&new.findings)
    .bind(&new.recommendations)
    .bind(&new.status)
    .bind(&new.report_url)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&investigation(&mut change, &row).await?)?.created();
    silent(change, reply)
}

pub struct InvestigationChange(Sent);

impl Input for InvestigationChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Sent::new();
        let same = |text: String| text;
        put_or_null(fields, &mut sent, "investigation_lead", id, same, "")?;
        put_or_null(fields, &mut sent, "completed_at", instant, same, "::text::timestamptz")?;
        put(fields, &mut sent, "method", among(&METHODS), same, "")?;
        put(fields, &mut sent, "findings", stripped(0, 20000), same, "")?;
        put(fields, &mut sent, "recommendations", stripped(0, 20000), same, "")?;
        put(fields, &mut sent, "status", among(&PROGRESS), same, "")?;
        put_or_null(fields, &mut sent, "report_url", stripped(0, 1000), same, "")?;
        Ok(Self(sent))
    }
}

async fn update_investigation(
    ctx: Ctx,
    user: Principal,
    new: InvestigationChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let (row, found) = of_incident(&ctx, &user, &mut change).await?;
    let content = new.0.iter().any(|(name, ..)| *name != "status");
    if content && ["completed", "abandoned"].contains(&found.status.as_str()) {
        let detail = format!(
            "Cannot edit a {} investigation - regulatory records (RIDDOR / OSHA) are immutable. Re-open it \
             explicitly to amend.",
            found.status
        );
        return Err(refused(StatusCode::CONFLICT, &detail));
    }
    store(&mut change, INVESTIGATION, &row, new.0).await?;
    let reply = Reply::json(&investigation(&mut change, &row).await?)?;
    silent(change, reply)
}

/// End an investigation that is in progress.
async fn end_investigation(
    ctx: Ctx,
    user: Principal,
    mut change: Change,
    target: &'static str,
    verb: &str,
) -> Result<Written, Stop> {
    let (row, found) = of_incident(&ctx, &user, &mut change).await?;
    if found.status != "in_progress" {
        let detail = format!("Cannot {verb} an investigation in status '{}'", found.status);
        return Err(refused(StatusCode::CONFLICT, &detail));
    }
    let now = change.now().await?;
    let sent = vec![("status", Some(target.to_owned()), ""), ("completed_at", Some(now), "::text::timestamptz")];
    store(&mut change, INVESTIGATION, &row, sent).await?;
    let ended = investigation(&mut change, &row).await?;
    let incident = ("incident_ref", ended.incident_ref.0.clone());
    let reply = Reply::json(&ended)?;
    Ok(moved(change, reply, "hse_investigation", &row, (found.status, target), incident))
}

async fn complete_investigation(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    end_investigation(ctx, user, change, "completed", "complete").await
}

async fn abandon_investigation(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    end_investigation(ctx, user, change, "abandoned", "abandon").await
}

// ── Incident actions, a table of the safety module ──

#[derive(Serialize, FromRow)]
struct IncidentAction {
    id: Id,
    incident_id: Id,
    description: String,
    assigned_to_user_id: Option<Id>,
    due_date: Option<String>,
    status: String,
    verified_by_user_id: Option<Id>,
    verified_at: Option<String>,
    verification_notes: Option<String>,
    created_at: String,
    updated_at: String,
}

/// The actions of one incident, else of every incident of a project. Python checks no project for the
/// first of these.
pub(crate) async fn list_actions(ctx: Ctx, user: Principal) -> Outcome {
    const SQL: &str = concat!(
        "SELECT t.id, t.incident_id, t.description, t.assigned_to_user_id, t.due_date::text AS due_date, t.status, ",
        "t.verified_by_user_id, ",
        moment!("t.verified_at"),
        " AS verified_at, t.verification_notes, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_hse_corrective_action t WHERE t.incident_id = ANY($1) \
         AND ($2::text IS NULL OR t.status = $2) OFFSET $3 LIMIT $4"
    );
    let project = ask::id(&ctx, "project_id")?;
    let incident = ask::id(&ctx, "incident_id")?;
    let status = ctx.query("status");
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 200)?.unwrap_or(50);
    let incidents: Vec<String> = match (incident, project) {
        (Some(incident), _) => vec![incident.to_owned()],
        (None, Some(project)) => {
            projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
            sqlx::query_scalar("SELECT id::text FROM oe_safety_incident WHERE project_id = $1")
                .bind(project)
                .fetch_all(&ctx.pool)
                .await?
        }
        (None, None) => Vec::new(),
    };
    let rows: Vec<IncidentAction> = if incidents.is_empty() {
        Vec::new()
    } else {
        sqlx::query_as(SQL)
            .bind(&incidents)
            .bind(status)
            .bind(offset)
            .bind(limit)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?
    };
    Reply::json(&rows)
}

pub struct NewAction {
    incident: String,
    description: String,
    assigned_to: Option<String>,
    due_date: Option<String>,
}

impl Input for NewAction {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const STATES: [&str; 4] = ["pending", "in_progress", "verified", "closed"];
        let date = |value: &serde_json::Value| day(value).and_then(|_| value.as_str().map(str::to_owned));
        // Checked and then ignored: the service opens every action as pending.
        fields.get("status", among(&STATES))?.or("pending".into())?;
        Ok(Self {
            incident: fields.get("incident_id", id)?.required()?,
            description: fields.get("description", stripped(1, 10000))?.required()?,
            assigned_to: fields.get("assigned_to_user_id", id)?.optional(),
            due_date: fields.get("due_date", date)?.optional(),
        })
    }
}

async fn create_action(ctx: Ctx, user: Principal, new: NewAction, mut change: Change) -> Result<Written, Stop> {
    may_open(&ctx, &user, &mut change, &new.incident).await?;
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_hse_corrective_action (id, created_at, updated_at, incident_id, description, \
         assigned_to_user_id, due_date, status) \
         SELECT $1, t, t, $2, $3, $4, $5::text::date, 'pending' FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(&new.incident)
    .bind(&new.description)
    .bind(&new.assigned_to)
    .bind(&new.due_date)
    .execute(change.db())
    .await?;
    const SQL: &str = concat!(
        "SELECT t.id, t.incident_id, t.description, t.assigned_to_user_id, t.due_date::text AS due_date, t.status, ",
        "t.verified_by_user_id, ",
        moment!("t.verified_at"),
        " AS verified_at, t.verification_notes, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_hse_corrective_action t WHERE t.id = $1"
    );
    let made: IncidentAction = sqlx::query_as(SQL).bind(&row).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&made)?.created();
    silent(change, reply)
}

// ── Attendance ──

pub struct Attendee {
    name: String,
    company: Option<String>,
    role: String,
    signature: Option<String>,
    signed_at: Option<String>,
    status: String,
}

impl Input for Attendee {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("attendee_name", text(1, 255))?.required()?,
            company: fields.get("attendee_company", text(0, 255))?.optional(),
            role: fields.get("attendee_role", one_of(&["worker", "foreman", "visitor"]))?.or("worker".into())?,
            signature: fields.get("signature_ref", text(0, 500))?.optional(),
            signed_at: fields.get("signed_at", instant)?.optional(),
            status: fields.get("attendance_status", one_of(&["present", "absent", "late"]))?.or("present".into())?,
        })
    }
}

#[derive(Serialize, FromRow)]
struct Attendance {
    id: Id,
    toolbox_talk_id: Id,
    attendee_name: String,
    attendee_company: Option<String>,
    attendee_role: String,
    signature_ref: Option<String>,
    signed_at: Option<String>,
    attendance_status: String,
    created_at: String,
    updated_at: String,
}

async fn add_attendance(ctx: Ctx, user: Principal, rows: Vec<Attendee>, mut change: Change) -> Result<Written, Stop> {
    const TALK: &str = "SELECT project_id FROM oe_hse_advanced_toolbox_talk WHERE id = $1 FOR UPDATE";
    let talk = of_project(&ctx, &user, &mut change, TALK, "Toolbox talk not found").await?;
    const SQL: &str = concat!(
        "SELECT t.id, t.toolbox_talk_id, t.attendee_name, t.attendee_company, t.attendee_role, t.signature_ref, ",
        moment!("t.signed_at"),
        " AS signed_at, t.attendance_status, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_hse_advanced_toolbox_attendance t WHERE t.id = $1"
    );
    let attended = i32::try_from(rows.iter().filter(|row| row.status != "absent").count())
        .map_err(|_| Stop::Forward("more attendees than the column counts"))?;
    let mut added: Vec<Attendance> = Vec::with_capacity(rows.len());
    for attendee in rows {
        let row = new_id();
        sqlx::query(
            "INSERT INTO oe_hse_advanced_toolbox_attendance (id, created_at, updated_at, toolbox_talk_id, \
             attendee_name, attendee_company, attendee_role, signature_ref, signed_at, attendance_status) \
             SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::timestamptz, $8 FROM clock_timestamp() t",
        )
        .bind(&row)
        .bind(&talk)
        .bind(&attendee.name)
        .bind(&attendee.company)
        .bind(&attendee.role)
        .bind(&attendee.signature)
        .bind(&attendee.signed_at)
        .bind(&attendee.status)
        .execute(change.db())
        .await?;
        added.push(sqlx::query_as(SQL).bind(&row).fetch_one(change.db()).await.map_err(failed)?);
    }
    // Python writes the count even when nothing was added, which moves `updated_at`.
    sqlx::query(
        "UPDATE oe_hse_advanced_toolbox_talk SET attendance_count = attendance_count + $2, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&talk)
    .bind(attended)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&added)?;
    silent(change, reply)
}

// ── Corrective actions ──

async fn cancel_capa(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    const CAPA: &str = "SELECT project_id FROM oe_hse_advanced_capa WHERE id = $1 FOR UPDATE";
    let row = of_project(&ctx, &user, &mut change, CAPA, "CAPA not found").await?;
    let prior: String = sqlx::query_scalar("SELECT status FROM oe_hse_advanced_capa WHERE id = $1")
        .bind(&row)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    if !["open", "in_progress", "overdue"].contains(&prior.as_str()) {
        let detail = format!("Invalid CAPA transition {prior} \u{2192} cancelled");
        return Err(refused(StatusCode::CONFLICT, &detail));
    }
    store(&mut change, "oe_hse_advanced_capa", &row, vec![("status", Some("cancelled".into()), "")]).await?;
    const SQL: &str = concat!("SELECT ", caparesponse!(), "FROM oe_hse_advanced_capa t WHERE t.id = $1");
    let found: CAPAResponse = sqlx::query_as(SQL).bind(&row).fetch_one(change.db()).await.map_err(failed)?;
    let project = ("project_id", found.project_id.0.clone());
    let reply = Reply::json(&found)?;
    Ok(moved(change, reply, "hse_capa", &row, (prior, "cancelled"), project))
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
    let create = of_record("hse_advanced.create");
    let update = of_record("hse_advanced.update");
    let close = of_record("hse_advanced.close_investigation");
    let read =
        Access::NoProject { permission: Some("hse_advanced.read"), reason: "the handler checks the project asked for" };
    module
        .get("list_corrective_actions", at!("corrective-actions/"), read, State::On, list_actions)
        .write_body(
            "create_investigation",
            Method::POST,
            at!("investigations/"),
            create,
            State::On,
            create_investigation,
        )
        .write_body(
            "update_investigation",
            Method::PATCH,
            at!("investigations/{item_id}"),
            update,
            State::On,
            update_investigation,
        )
        .write(
            "complete_investigation",
            Method::POST,
            at!("investigations/{item_id}/complete"),
            close,
            State::On,
            complete_investigation,
        )
        .write(
            "abandon_investigation",
            Method::POST,
            at!("investigations/{item_id}/abandon"),
            close,
            State::On,
            abandon_investigation,
        )
        .write_body(
            "create_corrective_action",
            Method::POST,
            at!("corrective-actions/"),
            create,
            State::On,
            create_action,
        )
        .write_rows(
            "add_attendance",
            Method::POST,
            at!("toolbox-talks/{item_id}/attendance"),
            update,
            State::On,
            add_attendance,
        )
        .write("cancel_capa", Method::POST, at!("capas/{item_id}/cancel"), update, State::On, cancel_capa)
}
