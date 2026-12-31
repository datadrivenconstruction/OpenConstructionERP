//! The changes of plans, hold points, non-conformances, punch items and audits that other modules hear of.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Money, Principal, Reply, Rule, State, Stop,
    Update, Written, ask,
    body::{id, stripped},
    json::dumps,
    new_id,
    num::{Num, Plain},
    stored::{Record, failed},
};
use serde_json::{Value, json};

use crate::generated::*;
use crate::write::{
    A_PLAN, A_PUNCH, AN_AUDIT, AN_INSPECTION, AN_NCR, NCR_STATE, PLAN_STATE, PUNCH_STATE, audit, audit_moves,
    audit_row, cost, guard, ncr_moves, needed, of_project, of_these, punch, punch_moves, records, refused, store,
    stored_time,
};
use crate::{AuditFinding, Ncr, PunchItem};

const SILENT: History = History::Silent("Python writes no history for this change");
const SEVERITIES: [&str; 3] = ["minor", "major", "critical"];

fn told(name: &'static str, kind: &str, row: &str, data: Value) -> Events {
    Events::Send(vec![Event { name, source_module: "qms", object: format!("{kind}:{row}"), data }])
}

fn bad(detail: &str) -> Stop {
    refused(StatusCode::BAD_REQUEST, detail)
}

/// The time as `_utc_now_iso` stores it.
async fn stamp(change: &mut Change) -> Result<String, Stop> {
    const NOW: &str = "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')";
    Ok(sqlx::query_scalar(NOW).fetch_one(change.db()).await?)
}

async fn state(change: &mut Change, sql: &'static str, row: &str) -> Result<String, Stop> {
    Ok(sqlx::query_scalar(sql).bind(row).fetch_one(change.db()).await?)
}

/// A severity or a kind the body may leave out, with its default.
fn choice(fields: &Fields, name: &str, allowed: &[&str], default: &str) -> Result<String, Stop> {
    Ok(needed(fields.get(name, of_these(allowed))?.sent())?.unwrap_or_else(|| default.to_owned()))
}

// ── Inspection and test plans ──

async fn read_plan(change: &mut Change, row: &str) -> Result<ITPPlanRead, Stop> {
    const SQL: &str = concat!("SELECT ", itpplan_read!(), "FROM oe_qms_itp_plan t WHERE t.id = $1");
    sqlx::query_as(SQL).bind(row).fetch_one(change.db()).await.map_err(failed)
}

async fn activate_plan(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let plan = ctx.id("plan_id")?;
    of_project(&ctx, &user, &mut change, A_PLAN, plan, "ITP plan not found").await?;
    let status = state(&mut change, PLAN_STATE, plan).await?;
    let moves: &[&str] = match status.as_str() {
        "draft" => &["active", "closed"],
        "active" => &["closed", "superseded"],
        "superseded" => &["closed"],
        _ => &[],
    };
    guard("ITP", &status, "active", moves)?;
    let item: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_qms_itp_item WHERE itp_plan_id = $1 LIMIT 1")
        .bind(plan)
        .fetch_optional(change.db())
        .await?;
    if item.is_none() {
        return Err(bad("Cannot activate an ITP plan with no items"));
    }
    store(&mut change, "oe_qms_itp_plan", plan, vec![("status", Some("active".to_owned()), "")]).await?;
    let found = read_plan(&mut change, plan).await?;
    let data = json!({
        "itp_plan_id": plan,
        "project_id": found.project_id.0,
        "name": found.name,
        "work_type": found.work_type,
    });
    let reply = Reply::json(&found)?;
    Ok(change.done(reply, SILENT, told("qms.itp.activated", "itp_plan", plan, data)))
}

pub struct Cloning {
    project: String,
    wbs: Option<String>,
    name: Option<String>,
}

impl Input for Cloning {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            wbs: fields.get("wbs_ref", stripped(0, 100))?.optional(),
            name: fields.get("name_override", stripped(0, 255))?.optional(),
        })
    }
}

/// An item of a template. What it holds was stored as it came, so anything odd is Python's to read.
struct Point {
    sequence: i64,
    name: String,
    kind: String,
    signatories: i64,
    texts: Vec<Option<String>>,
}

const ODD: Stop = Stop::Forward("an item in a form Python has to read");

impl Point {
    fn read(item: &Record) -> Result<Self, Stop> {
        let text = |name: &str| match item.get(name) {
            None | Some(Value::Null) => Ok(None),
            Some(Value::String(text)) => Ok(Some(text.clone())),
            Some(_) => Err(ODD),
        };
        let number = |name: &str| match item.get(name) {
            None | Some(Value::Null) => Ok(0),
            Some(value) => value.as_i64().ok_or(ODD),
        };
        let mut texts = Vec::new();
        for name in ["criteria", "frequency", "method", "acceptance_criteria", "responsible_role"] {
            texts.push(text(name)?);
        }
        let signatories = number("signatories_required")?;
        Ok(Self {
            sequence: number("sequence")?,
            name: text("control_point_name")?.ok_or(ODD)?,
            kind: text("hold_witness_point")?.filter(|kind| !kind.is_empty()).unwrap_or_else(|| "review".to_owned()),
            signatories: if signatories == 0 { 1 } else { signatories },
            texts,
        })
    }
}

async fn clone_template(ctx: Ctx, user: Principal, new: Cloning, mut change: Change) -> Result<Written, Stop> {
    const SQL: &str = concat!("SELECT ", itptemplate_read!(), "FROM oe_qms_itp_template t WHERE t.id = $1");
    let template = ctx.id("tpl_id")?;
    let found: Option<ITPTemplateRead> =
        sqlx::query_as(SQL).bind(template).fetch_optional(change.db()).await.map_err(failed)?;
    let Some(found) = found else {
        return Err(refused(StatusCode::NOT_FOUND, &format!("ITP template {template} not found")));
    };
    if !found.is_active {
        return Err(bad("Cannot clone an inactive ITP template"));
    }
    let points = found.items_json.0.iter().map(Point::read).collect::<Result<Vec<_>, _>>()?;
    let plan = new_id();
    sqlx::query(
        "INSERT INTO oe_qms_itp_plan (id, created_at, updated_at, project_id, name, work_type, wbs_ref, status, \
         version, created_by) SELECT $1, t, t, $2, $3, $4, $5, 'draft', $6, $7 FROM clock_timestamp() t",
    )
    .bind(&plan)
    .bind(&new.project)
    .bind(new.name.filter(|name| !name.is_empty()).unwrap_or(found.name))
    .bind(&found.work_type)
    .bind(&new.wbs)
    .bind(found.version)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    for point in &points {
        let mut insert = sqlx::query(
            "INSERT INTO oe_qms_itp_item (id, created_at, updated_at, itp_plan_id, sequence, control_point_name, \
             hold_witness_point, signatories_required, criteria, frequency, method, acceptance_criteria, \
             responsible_role) SELECT $1, t, t, $2, $3::text::integer, $4, $5, $6::text::integer, $7, $8, $9, $10, \
             $11 FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(&plan)
        .bind(point.sequence.to_string())
        .bind(&point.name)
        .bind(&point.kind)
        .bind(point.signatories.to_string());
        for text in &point.texts {
            insert = insert.bind(text);
        }
        insert.execute(change.db()).await?;
    }
    let made = read_plan(&mut change, &plan).await?;
    let data = json!({
        "template_id": template,
        "itp_plan_id": plan,
        "project_id": made.project_id.0,
        "work_type": made.work_type,
        "items_count": points.len(),
    });
    let reply = Reply::json(&made)?.created();
    Ok(change.done(reply, SILENT, told("qms.itp.cloned_from_template", "itp_plan", &plan, data)))
}

// ── Hold points ──

pub struct Release {
    justification: String,
    route: Option<String>,
}

impl Input for Release {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            justification: fields.get("justification", stripped(1, 2000))?.required()?,
            route: fields.get("approval_route_id", id)?.optional(),
        })
    }
}

#[derive(sqlx::FromRow)]
struct Held {
    project_id: String,
    status: String,
    itp_item_id: Option<String>,
    hold_witness_point: Option<String>,
    control_point_name: Option<String>,
}

async fn release_point(ctx: Ctx, user: Principal, new: Release, mut change: Change) -> Result<Written, Stop> {
    let inspection = ctx.id("inspection_id")?;
    of_project(&ctx, &user, &mut change, AN_INSPECTION, inspection, "Inspection not found").await?;
    let held: Held = sqlx::query_as(
        "SELECT i.project_id, i.status, i.itp_item_id, t.hold_witness_point, t.control_point_name \
         FROM oe_qms_inspection i LEFT JOIN oe_qms_itp_item t ON t.id = i.itp_item_id WHERE i.id = $1",
    )
    .bind(inspection)
    .fetch_one(change.db())
    .await?;
    let Some(item) = held.itp_item_id else {
        return Err(bad("Inspection is not linked to an ITP control point"));
    };
    if !held.hold_witness_point.is_some_and(|kind| ["hold", "witness"].contains(&kind.as_str())) {
        return Err(bad("Only hold or witness control points can be released"));
    }
    if held.status != "passed" {
        let detail =
            format!("Cannot release a hold point from status '{}'; the inspection must have passed first", held.status);
        return Err(bad(&detail));
    }
    let released: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_qms_hold_point_release WHERE inspection_id = $1 LIMIT 1")
            .bind(inspection)
            .fetch_optional(change.db())
            .await?;
    if released.is_some() {
        return Err(refused(StatusCode::CONFLICT, "This hold point has already been released"));
    }
    let now = stamp(&mut change).await?;
    sqlx::query(
        "INSERT INTO oe_qms_hold_point_release (id, created_at, updated_at, inspection_id, released_by, released_at, \
         justification, approval_route_id) SELECT $1, t, t, $2, $3, $4, $5, $6 FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(inspection)
    .bind(&user.id)
    .bind(now)
    .bind(&new.justification)
    .bind(&new.route)
    .execute(change.db())
    .await?;
    let after = json!({"justification": new.justification});
    let actor = Some(user.id.as_str());
    audit_row(&mut change, "inspection", inspection, "hold_point_released", (None, None), &after, actor).await?;
    let made: HoldPointReleaseRead =
        sqlx::query_as(crate::RELEASE).bind(inspection).fetch_one(change.db()).await.map_err(failed)?;
    let data = json!({
        "inspection_id": inspection,
        "project_id": held.project_id,
        "itp_item_id": item,
        "control_point_name": held.control_point_name,
        "released_by": user.id,
        "justification": new.justification,
    });
    let reply = Reply::json(&made)?.created();
    Ok(change.done(reply, SILENT, told("qms.inspection.hold_point_released", "inspection", inspection, data)))
}

// ── Non-conformances ──

pub struct NewNcr {
    project: String,
    title: String,
    description: String,
    severity: String,
    cause: Option<String>,
    currency: String,
    amount: Option<Num>,
    inspection: Option<String>,
}

impl Input for NewNcr {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            title: fields.get("title", stripped(1, 500))?.required()?,
            description: fields.get("description", stripped(1, 10000))?.required()?,
            severity: choice(fields, "severity", &SEVERITIES, "minor")?,
            cause: fields.get("root_cause", stripped(0, 5000))?.optional(),
            currency: needed(fields.get("cost_impact_currency", stripped(0, 3))?.sent())?.unwrap_or_default(),
            amount: fields.get("cost_impact_amount", cost)?.optional(),
            inspection: fields.get("linked_inspection_id", id)?.optional(),
        })
    }
}

async fn read_ncr(change: &mut Change, row: &str) -> Result<Ncr, Stop> {
    sqlx::query_as(crate::NCR).bind(row).fetch_one(change.db()).await.map_err(failed)
}

async fn raise_ncr(_: Ctx, user: Principal, new: NewNcr, mut change: Change) -> Result<Written, Stop> {
    if new.amount.is_some_and(Num::is_positive) && new.currency.is_empty() {
        return Err(bad("cost_impact_currency is required when cost_impact_amount is provided"));
    }
    if let Some(inspection) = &new.inspection {
        let found: Option<i32> =
            sqlx::query_scalar("SELECT 1 FROM oe_qms_inspection WHERE id = $1 AND project_id = $2")
                .bind(inspection)
                .bind(&new.project)
                .fetch_optional(change.db())
                .await?;
        if found.is_none() {
            return Err(refused(StatusCode::NOT_FOUND, "Inspection not found"));
        }
    }
    let row = new_id();
    let now = stamp(&mut change).await?;
    let amount = new.amount.map(|amount| Plain(amount).to_string());
    sqlx::query(
        "INSERT INTO oe_qms_ncr (id, created_at, updated_at, project_id, raised_by, raised_at, title, description, \
         severity, root_cause, status, cost_impact_currency, cost_impact_amount, linked_inspection_id) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, 'open', $9, $10::text::numeric, $11 FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(&new.project)
    .bind(&user.id)
    .bind(now)
    .bind(&new.title)
    .bind(&new.description)
    .bind(&new.severity)
    .bind(&new.cause)
    .bind(&new.currency)
    .bind(&amount)
    .bind(&new.inspection)
    .execute(change.db())
    .await?;
    let after = json!({"severity": new.severity, "title": new.title});
    let actor = Some(user.id.as_str());
    audit_row(&mut change, "ncr", &row, "created", (None, Some("open")), &after, actor).await?;
    let mut made = read_ncr(&mut change, &row).await?;
    if amount.is_some() {
        // Python answers with the amount as it was sent, not with the two decimals of the column.
        let sent: Money = sqlx::query_scalar("SELECT $1::text::numeric")
            .bind(&amount)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
        made.cost_impact_amount = Some(sent);
    }
    let data = json!({
        "ncr_id": row,
        "project_id": made.project_id.0,
        "title": made.title,
        "severity": made.severity,
        "cost_impact_amount": amount,
        "cost_impact_currency": made.cost_impact_currency,
    });
    let reply = Reply::json(&made)?.created();
    Ok(change.done(reply, SILENT, told("qms.ncr.raised", "ncr", &row, data)))
}

async fn close_ncr(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let ncr = ctx.id("ncr_id")?;
    of_project(&ctx, &user, &mut change, AN_NCR, ncr, "NCR not found").await?;
    let status = state(&mut change, NCR_STATE, ncr).await?;
    match status.as_str() {
        "closed" => return Err(bad("NCR already closed")),
        "cancelled" => return Err(bad("Cannot close a cancelled NCR")),
        _ => {}
    }
    let (steps, done): (i64, i64) = sqlx::query_as(
        "SELECT count(*), count(*) FILTER (WHERE status = 'done') FROM oe_qms_ncr_action WHERE ncr_id = $1",
    )
    .bind(ncr)
    .fetch_one(change.db())
    .await?;
    if steps == 0 || done < steps {
        return Err(bad("Cannot close NCR until every corrective action is verified"));
    }
    guard("NCR", &status, "closed", ncr_moves(&status))?;
    store(&mut change, "oe_qms_ncr", ncr, vec![("status", Some("closed".to_owned()), "")]).await?;
    let states = (Some(status.as_str()), Some("closed"));
    audit_row(&mut change, "ncr", ncr, "closed", states, &json!({"actions_verified": steps}), None).await?;
    let found = read_ncr(&mut change, ncr).await?;
    let data = json!({
        "ncr_id": ncr,
        "project_id": found.project_id.0,
        "title": found.title,
        "severity": found.severity,
    });
    let reply = Reply::json(&found)?;
    Ok(change.done(reply, SILENT, told("qms.ncr.closed", "ncr", ncr, data)))
}

// ── Punch items ──

pub struct NewPunch {
    project: String,
    title: String,
    severity: String,
    assigned: Option<String>,
    due: Option<String>,
    photos: Value,
    source: String,
    category: Option<String>,
    texts: Vec<Option<String>>,
}

impl Input for NewPunch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const SOURCES: [&str; 3] = ["manual", "inspection", "walkthrough"];
        const CATEGORIES: [&str; 5] = ["architectural", "mechanical", "electrical", "finishes", "structure"];
        let mut texts = Vec::new();
        for (name, most) in [("description", 10000), ("room_ref", 255), ("drawing_ref", 255), ("bim_element_ref", 255)]
        {
            texts.push(fields.get(name, stripped(0, most))?.optional());
        }
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            title: fields.get("title", stripped(1, 500))?.required()?,
            severity: choice(fields, "severity", &SEVERITIES, "minor")?,
            assigned: fields.get("assigned_to", id)?.optional(),
            due: fields.get("due_date", stored_time)?.optional(),
            photos: needed(fields.get("photos_json", records)?.sent())?.unwrap_or_else(|| Value::Array(Vec::new())),
            source: choice(fields, "source", &SOURCES, "manual")?,
            category: fields.get("category", of_these(&CATEGORIES))?.optional(),
            texts,
        })
    }
}

async fn read_punch(change: &mut Change, row: &str) -> Result<PunchItem, Stop> {
    sqlx::query_as(crate::PUNCH_ITEM).bind(row).fetch_one(change.db()).await.map_err(failed)
}

async fn add_punch(_: Ctx, user: Principal, new: NewPunch, mut change: Change) -> Result<Written, Stop> {
    let row = new_id();
    let now = stamp(&mut change).await?;
    let mut insert = sqlx::query(
        "INSERT INTO oe_qms_punch_item (id, created_at, updated_at, project_id, raised_at, raised_by, title, status, \
         severity, assigned_to, due_date, photos_json, source, category, description, room_ref, drawing_ref, \
         bim_element_ref) SELECT $1, t, t, $2, $3, $4, $5, 'open', $6, $7, $8, $9::text::json, $10, $11, $12, $13, \
         $14, $15 FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(&new.project)
    .bind(now)
    .bind(&user.id)
    .bind(&new.title)
    .bind(&new.severity)
    .bind(&new.assigned)
    .bind(&new.due)
    .bind(dumps(&new.photos))
    .bind(&new.source)
    .bind(&new.category);
    for text in &new.texts {
        insert = insert.bind(text);
    }
    insert.execute(change.db()).await?;
    let made = read_punch(&mut change, &row).await?;
    let data = json!({
        "punch_id": row,
        "project_id": made.project_id.0,
        "title": made.title,
        "severity": made.severity,
    });
    let reply = Reply::json(&made)?.ordered_as(&new.photos)?.created();
    Ok(change.done(reply, SILENT, told("qms.punch.created", "punch", &row, data)))
}

async fn close_punch(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("punch_id")?;
    of_project(&ctx, &user, &mut change, A_PUNCH, row, "Punch item not found").await?;
    let status = state(&mut change, PUNCH_STATE, row).await?;
    guard("punch", &status, "closed", punch_moves(&status))?;
    let now = stamp(&mut change).await?;
    let sent = vec![("status", Some("closed".to_owned()), ""), ("closed_at", Some(now), "")];
    store(&mut change, "oe_qms_punch_item", row, sent).await?;
    let project = state(&mut change, A_PUNCH, row).await?;
    let reply = punch(&mut change, row).await?;
    let data = json!({"punch_id": row, "project_id": project});
    Ok(change.done(reply, SILENT, told("qms.punch.closed", "punch", row, data)))
}

// ── Audits ──

const AUDIT_STATE: &str = "SELECT status FROM oe_qms_audit WHERE id = $1";

pub struct NewFinding {
    kind: String,
    description: String,
    clause: Option<String>,
    corrective: Option<String>,
    due: Option<String>,
}

impl Input for NewFinding {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const KINDS: [&str; 4] = ["observation", "minor", "major", "critical"];
        Ok(Self {
            kind: choice(fields, "finding_type", &KINDS, "observation")?,
            description: fields.get("description", stripped(1, 5000))?.required()?,
            clause: fields.get("clause_ref", stripped(0, 64))?.optional(),
            corrective: fields.get("corrective_action_required", stripped(0, 5000))?.optional(),
            due: fields.get("due_date", stored_time)?.optional(),
        })
    }
}

async fn add_finding(ctx: Ctx, user: Principal, new: NewFinding, mut change: Change) -> Result<Written, Stop> {
    let audit = ctx.id("audit_id")?;
    of_project(&ctx, &user, &mut change, AN_AUDIT, audit, "Audit not found").await?;
    if state(&mut change, AUDIT_STATE, audit).await? == "closed" {
        return Err(bad("Cannot add finding to a closed audit"));
    }
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_qms_audit_finding (id, created_at, updated_at, audit_id, finding_type, description, \
         clause_ref, corrective_action_required, status, due_date) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, 'open', $7 FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(audit)
    .bind(&new.kind)
    .bind(&new.description)
    .bind(&new.clause)
    .bind(&new.corrective)
    .bind(&new.due)
    .execute(change.db())
    .await?;
    let project = state(&mut change, AN_AUDIT, audit).await?;
    let made: AuditFinding =
        sqlx::query_as(crate::AUDIT_FINDING).bind(&row).fetch_one(change.db()).await.map_err(failed)?;
    let data = json!({"finding_id": row, "audit_id": audit, "project_id": project, "finding_type": new.kind});
    let reply = Reply::json(&made)?.created();
    Ok(change.done(reply, SILENT, told("qms.audit.finding_raised", "audit", audit, data)))
}

async fn complete_audit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let rating = ask::whole(&ctx, "overall_rating", 1, 5)?.and_then(|rating| i32::try_from(rating).ok());
    let row = ctx.id("audit_id")?;
    of_project(&ctx, &user, &mut change, AN_AUDIT, row, "Audit not found").await?;
    let status = state(&mut change, AUDIT_STATE, row).await?;
    guard("audit", &status, "completed", audit_moves(&status))?;
    let now = stamp(&mut change).await?;
    let mut update = Update::new("oe_qms_audit");
    update.put("status", "completed", "");
    update.put("performed_at", now, "");
    if let Some(rating) = rating {
        update.put("overall_rating", rating, "");
    }
    update.run(row, change.db()).await?;
    let project = state(&mut change, AN_AUDIT, row).await?;
    let reply = audit(&mut change, row).await?;
    let data = json!({"audit_id": row, "project_id": project, "overall_rating": rating});
    Ok(change.done(reply, SILENT, told("qms.audit.completed", "audit", row, data)))
}

async fn link_audit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let subcontractor = ask::required(ask::id(&ctx, "subcontractor_id")?)?;
    let delta = match ctx.query("rating_delta") {
        None => 0,
        Some(text) => text
            .parse::<i64>()
            .ok()
            .filter(|delta| (-5..=5).contains(delta) && delta.to_string() == text)
            .ok_or(Stop::Forward("a query Python refuses"))?,
    };
    let row = ctx.id("audit_id")?;
    of_project(&ctx, &user, &mut change, AN_AUDIT, row, "Audit not found").await?;
    let (project, kind, rating): (String, String, Option<i32>) =
        sqlx::query_as("SELECT project_id, audit_type, overall_rating FROM oe_qms_audit WHERE id = $1")
            .bind(row)
            .fetch_one(change.db())
            .await?;
    if kind != "supplier" {
        return Err(bad("Only supplier audits can be linked to a subcontractor"));
    }
    let data = json!({
        "audit_id": row,
        "project_id": project,
        "subcontractor_id": subcontractor,
        "rating_delta": delta,
        "overall_rating": rating,
    });
    let reply = Reply::json(&json!({"audit_id": row, "subcontractor_id": subcontractor, "rating_delta": delta}))?;
    Ok(change.done(reply, SILENT, told("qms.audit.linked_to_subcontractor", "audit", row, data)))
}

// ── Routes ──

const fn of_record(permission: &'static str) -> Access {
    Access::NoProject { permission: Some(permission), reason: "the handler checks the project of the record" }
}

macro_rules! at {
    ($path:literal) => {
        concat!("/api/v1/qms/", $path)
    };
}

pub(crate) fn declare(module: Module) -> Module {
    let of_body = |permission| Access::ProjectInBody { permission: Some(permission), rule: Rule::Shared };
    let plans = "qms.itp.write";
    let ncrs = "qms.ncr.write";
    let punches = "qms.punch.write";
    let audits = "qms.audit.write";
    module
        .write(
            "activate_itp_plan",
            Method::POST,
            at!("itp-plans/{plan_id}/activate"),
            of_record(plans),
            State::On,
            activate_plan,
        )
        .write_body(
            "clone_itp_template",
            Method::POST,
            at!("itp-templates/{tpl_id}/clone"),
            of_body(plans),
            State::On,
            clone_template,
        )
        .write_body(
            "release_hold_point",
            Method::POST,
            at!("inspections/{inspection_id}/release"),
            of_record("qms.inspection.release_hold"),
            State::On,
            release_point,
        )
        .write_body("raise_ncr", Method::POST, at!("ncrs"), of_body(ncrs), State::On, raise_ncr)
        .write("close_ncr", Method::POST, at!("ncrs/{ncr_id}/close"), of_record(ncrs), State::On, close_ncr)
        .write_body("add_punch_item", Method::POST, at!("punch-items"), of_body(punches), State::On, add_punch)
        .write(
            "close_punch_item",
            Method::POST,
            at!("punch-items/{punch_id}/close"),
            of_record(punches),
            State::On,
            close_punch,
        )
        .write_body(
            "add_audit_finding",
            Method::POST,
            at!("audits/{audit_id}/findings"),
            of_record(audits),
            State::On,
            add_finding,
        )
        .write(
            "complete_audit",
            Method::POST,
            at!("audits/{audit_id}/complete"),
            of_record(audits),
            State::On,
            complete_audit,
        )
        .write(
            "link_audit_to_subcontractor",
            Method::POST,
            at!("audits/{audit_id}/link-subcontractor"),
            of_record(audits),
            State::On,
            link_audit,
        )
}
