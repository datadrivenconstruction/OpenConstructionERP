//! Changes of plans, templates, inspections, non-conformances, punch items, audits and calibrations
//! that publish no event.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written,
    body::{amount, day, decimal, flag, id, list, record, stripped, whole},
    json::dumps,
    new_id,
    num::{Num, Plain},
    projects,
    stored::{Stored, failed},
};
use serde_json::{Map, Value};

use crate::generated::*;
use crate::{Action, Audit, Inspection, Ncr, PunchItem};

/// The fields the body sends, by name, with what each column gets.
pub(crate) type Sent = Vec<(&'static str, Option<String>, &'static str)>;

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("Python writes no history for this change");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

pub(crate) fn refused(status: StatusCode, detail: &str) -> Stop {
    Refusal::new(status, detail).into()
}

async fn lock(change: &mut Change, sql: &'static str, row: &str, missing: &str) -> Result<(), Stop> {
    let found: Option<String> = sqlx::query_scalar(sql).bind(row).fetch_optional(change.db()).await?;
    found.map(drop).ok_or_else(|| refused(StatusCode::NOT_FOUND, missing))
}

/// The record of the path, locked, once the user may open its project.
pub(crate) async fn of_project(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    sql: &'static str,
    row: &str,
    missing: &str,
) -> Result<(), Stop> {
    let project: Option<String> = sqlx::query_scalar(sql).bind(row).fetch_optional(change.db()).await?;
    let project = project.ok_or_else(|| refused(StatusCode::NOT_FOUND, missing))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(())
}

pub(crate) async fn store(change: &mut Change, table: &'static str, row: &str, sent: Sent) -> Result<(), Stop> {
    let mut update = Update::new(table);
    for (column, value, cast) in sent {
        update.put(column, value, cast);
    }
    update.run(row, change.db()).await?;
    Ok(())
}

async fn remove(change: &mut Change, sql: &'static str, row: &str) -> Result<(), Stop> {
    sqlx::query(sql).bind(row).execute(change.db()).await?;
    Ok(())
}

/// A field sent for a column that takes no null. Python fails on one.
pub(crate) fn needed<T>(field: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match field {
        None => Ok(None),
        Some(Some(value)) => Ok(Some(value)),
        Some(None) => Err(Stop::Forward("a null for a column that takes none")),
    }
}

/// A field the column takes as text, where a null is Python's to answer.
fn put<T>(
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
fn put_or_null<T>(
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

/// A string of one of these, as `str_strip_whitespace` and a pattern read it.
pub(crate) fn of_these<'a>(allowed: &'a [&'a str]) -> impl Fn(&Value) -> Option<String> + 'a {
    move |value| stripped(0, 100)(value).filter(|text| allowed.contains(&text.as_str()))
}

/// A UTC time written out, as `_to_utc_iso` stores it.
pub(crate) fn stored_time(value: &Value) -> Option<String> {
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
    if pieces.next().is_some() || date.len() != 10 || part.is_some_and(|part| part.len() > 6 || !digits(part)) {
        return None;
    }
    let fraction = part.map_or(String::new(), |part| format!("{part:0<6}"));
    let shown = if fraction.bytes().all(|byte| byte == b'0') { String::new() } else { format!(".{fraction}") };
    Some(format!("{date}T{clock}{shown}+00:00"))
}

fn date(value: &Value) -> Option<String> {
    day(value)?;
    value.as_str().map(str::to_owned)
}

/// `_validate_https_url`: `Some(None)` for an empty one.
fn web_address(value: &Value) -> Option<Option<String>> {
    let text = stripped(0, 2000)(value)?;
    let bare = text.trim();
    if bare.is_empty() {
        return Some(None);
    }
    let lower = bare.to_ascii_lowercase();
    (lower.starts_with("http://") || lower.starts_with("https://")).then(|| Some(bare.to_owned()))
}

pub(crate) fn records(value: &Value) -> Option<Value> {
    let items = list(0, usize::MAX, record)(value)?;
    Some(Value::Array(items.into_iter().map(Value::Object).collect()))
}

/// The number the body gives, or the default. An explicit null is Python's to refuse.
fn number(fields: &Fields, name: &str, least: i64, most: i64) -> Result<Option<i64>, Stop> {
    needed(fields.get(name, whole(least, most))?.sent())
}

// ── Templates ──

/// One item as `ITPTemplateItemSpec` dumps it.
fn item(value: &Value) -> Option<Value> {
    const POINTS: [&str; 3] = ["hold", "witness", "review"];
    let fields = value.as_object()?;
    let optional = |name: &str, most: usize| match fields.get(name) {
        None | Some(Value::Null) => Some(Value::Null),
        Some(value) => stripped(0, most)(value).map(Value::from),
    };
    let count =
        |name: &str, least: i64, most: i64, default: i64| fields.get(name).map_or(Some(default), whole(least, most));
    let point = fields.get("hold_witness_point").map_or(Some("review".to_owned()), of_these(&POINTS))?;
    let mut item = Map::new();
    item.insert("sequence".into(), count("sequence", 0, i64::from(i32::MAX), 0)?.into());
    item.insert("control_point_name".into(), stripped(1, 255)(fields.get("control_point_name")?)?.into());
    item.insert("criteria".into(), optional("criteria", 5000)?);
    item.insert("frequency".into(), optional("frequency", 100)?);
    item.insert("method".into(), optional("method", 100)?);
    item.insert("acceptance_criteria".into(), optional("acceptance_criteria", 5000)?);
    item.insert("hold_witness_point".into(), point.into());
    item.insert("responsible_role".into(), optional("responsible_role", 100)?);
    item.insert("signatories_required".into(), count("signatories_required", 1, 10, 1)?.into());
    Some(Value::Object(item))
}

fn items(value: &Value) -> Option<Value> {
    list(0, usize::MAX, item)(value).map(Value::Array)
}

/// The items of a change: `exclude_unset` reaches into the list, so only the fields sent are stored.
fn changed_items(value: &Value) -> Option<Value> {
    let sent_only = |value: &Value| {
        let (sent, mut whole) = (value.as_object()?, item(value)?);
        whole.as_object_mut()?.retain(|name, _| sent.contains_key(name));
        Some(whole)
    };
    list(0, usize::MAX, sent_only)(value).map(Value::Array)
}

pub struct NewTemplate {
    division: String,
    work_type: String,
    name: String,
    description: Option<String>,
    standard: Option<String>,
    items: Value,
    active: bool,
    version: i64,
}

impl Input for NewTemplate {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            division: fields.get("csi_division", stripped(1, 16))?.required()?,
            work_type: fields.get("work_type", stripped(1, 100))?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            description: fields.get("description", stripped(0, 5000))?.optional(),
            standard: fields.get("standard_ref", stripped(0, 64))?.optional(),
            items: needed(fields.get("items", items)?.sent())?.unwrap_or_else(|| Value::Array(Vec::new())),
            active: needed(fields.get("is_active", flag)?.sent())?.unwrap_or(true),
            version: number(fields, "version", 1, i64::from(i32::MAX))?.unwrap_or(1),
        })
    }
}

const A_TEMPLATE: &str = "SELECT id FROM oe_qms_itp_template WHERE id = $1 FOR UPDATE";

async fn template(change: &mut Change, row: &str) -> Result<Reply, Stop> {
    const SQL: &str = concat!("SELECT ", itptemplate_read!(), "FROM oe_qms_itp_template t WHERE t.id = $1");
    let row: ITPTemplateRead = sqlx::query_as(SQL).bind(row).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&row)
}

async fn create_template(_: Ctx, user: Principal, new: NewTemplate, mut change: Change) -> Result<Written, Stop> {
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_qms_itp_template (id, created_at, updated_at, csi_division, work_type, name, description, \
         standard_ref, items_json, is_active, version, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::json, $8, $9::text::integer, $10 FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(&new.division)
    .bind(&new.work_type)
    .bind(&new.name)
    .bind(&new.description)
    .bind(&new.standard)
    .bind(dumps(&new.items))
    .bind(new.active)
    .bind(new.version.to_string())
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = template(&mut change, &row).await?.ordered_as(&new.items)?.created();
    done(change, reply)
}

pub struct TemplateChange {
    sent: Sent,
    active: Option<bool>,
}

impl Input for TemplateChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Sent::new();
        let same = |text: String| text;
        put(fields, &mut sent, "name", stripped(1, 255), same, "")?;
        put_or_null(fields, &mut sent, "description", stripped(0, 5000), same, "")?;
        put_or_null(fields, &mut sent, "standard_ref", stripped(0, 64), same, "")?;
        // A null list of items is left out, as the service drops it.
        if let Some(Some(items)) = fields.get("items", changed_items)?.sent() {
            sent.push(("items_json", Some(dumps(&items)), "::text::json"));
        }
        let number = |number: i64| number.to_string();
        put(fields, &mut sent, "version", whole(1, i64::from(i32::MAX)), number, "::text::integer")?;
        Ok(Self { sent, active: needed(fields.get("is_active", flag)?.sent())? })
    }
}

async fn update_template(ctx: Ctx, _: Principal, new: TemplateChange, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("tpl_id")?;
    lock(&mut change, A_TEMPLATE, row, &format!("ITP template {row} not found")).await?;
    let mut update = Update::new("oe_qms_itp_template");
    for (column, value, cast) in new.sent {
        update.put(column, value, cast);
    }
    if let Some(active) = new.active {
        update.put("is_active", active, "");
    }
    update.run(row, change.db()).await?;
    let reply = template(&mut change, row).await?;
    done(change, reply)
}

async fn delete_template(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("tpl_id")?;
    lock(&mut change, A_TEMPLATE, row, &format!("ITP template {row} not found")).await?;
    remove(&mut change, "DELETE FROM oe_qms_itp_template WHERE id = $1", row).await?;
    done(change, Reply::nothing())
}

// ── Plans ──

pub struct NewPlan {
    project: String,
    name: String,
    work_type: String,
    wbs: Option<String>,
    status: String,
    version: i64,
}

impl Input for NewPlan {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const STATES: [&str; 4] = ["draft", "active", "superseded", "closed"];
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            work_type: fields.get("work_type", stripped(1, 100))?.required()?,
            wbs: fields.get("wbs_ref", stripped(0, 100))?.optional(),
            status: needed(fields.get("status", of_these(&STATES))?.sent())?.unwrap_or_else(|| "draft".into()),
            version: number(fields, "version", 1, i64::from(i32::MAX))?.unwrap_or(1),
        })
    }
}

async fn create_plan(_: Ctx, user: Principal, new: NewPlan, mut change: Change) -> Result<Written, Stop> {
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_qms_itp_plan (id, created_at, updated_at, project_id, name, work_type, wbs_ref, status, \
         version, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::integer, $8 FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(&new.project)
    .bind(&new.name)
    .bind(&new.work_type)
    .bind(&new.wbs)
    .bind(&new.status)
    .bind(new.version.to_string())
    .bind(&user.id)
    .execute(change.db())
    .await?;
    const SQL: &str = concat!("SELECT ", itpplan_read!(), "FROM oe_qms_itp_plan t WHERE t.id = $1");
    let made: ITPPlanRead = sqlx::query_as(SQL).bind(&row).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&made)?.created();
    done(change, reply)
}

// ── Transitions ──

/// The states a punch item or an audit may go to, in the order Python lists them.
pub(crate) fn punch_moves(from: &str) -> &'static [&'static str] {
    match from {
        "open" => &["assigned", "closed", "in_progress", "rejected"],
        "assigned" => &["in_progress", "ready_for_inspection", "rejected"],
        "in_progress" => &["ready_for_inspection", "rejected"],
        "ready_for_inspection" => &["closed", "in_progress", "rejected"],
        "rejected" => &["assigned", "in_progress"],
        _ => &[],
    }
}

pub(crate) fn audit_moves(from: &str) -> &'static [&'static str] {
    match from {
        "planned" => &["closed", "in_progress"],
        "in_progress" => &["closed", "completed"],
        "completed" => &["closed"],
        _ => &[],
    }
}

/// `_guard_transition`
pub(crate) fn guard(entity: &str, current: &str, new: &str, allowed: &[&str]) -> Result<(), Stop> {
    if new == current || allowed.contains(&new) {
        return Ok(());
    }
    let allowed = if allowed.is_empty() { "none".to_owned() } else { format!("['{}']", allowed.join("', '")) };
    let detail = format!("Illegal {entity} transition: '{current}' \u{2192} '{new}'. Allowed: {allowed}");
    Err(refused(StatusCode::BAD_REQUEST, &detail))
}

// ── Audits ──

const AUDIT_TYPES: [&str; 3] = ["internal", "external", "supplier"];
pub(crate) const AN_AUDIT: &str = "SELECT project_id FROM oe_qms_audit WHERE id = $1 FOR UPDATE";

pub(crate) async fn audit(change: &mut Change, row: &str) -> Result<Reply, Stop> {
    let row: Audit = sqlx::query_as(crate::AUDIT).bind(row).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&row)
}

pub struct NewAudit {
    project: String,
    kind: String,
    planned: Option<String>,
    auditor: Option<String>,
    scope: Option<String>,
    standard: Option<String>,
}

impl Input for NewAudit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            kind: needed(fields.get("audit_type", of_these(&AUDIT_TYPES))?.sent())?
                .unwrap_or_else(|| "internal".into()),
            planned: fields.get("planned_date", stored_time)?.optional(),
            auditor: fields.get("auditor_user_id", id)?.optional(),
            scope: fields.get("audit_scope", stripped(0, 5000))?.optional(),
            standard: fields.get("standard_ref", stripped(0, 64))?.optional(),
        })
    }
}

async fn plan_audit(_: Ctx, _: Principal, new: NewAudit, mut change: Change) -> Result<Written, Stop> {
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_qms_audit (id, created_at, updated_at, project_id, audit_type, planned_date, \
         auditor_user_id, audit_scope, standard_ref, status) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, 'planned' FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(&new.project)
    .bind(&new.kind)
    .bind(&new.planned)
    .bind(&new.auditor)
    .bind(&new.scope)
    .bind(&new.standard)
    .execute(change.db())
    .await?;
    let reply = audit(&mut change, &row).await?.created();
    done(change, reply)
}

pub struct AuditChange(Sent);

impl Input for AuditChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const STATES: [&str; 4] = ["planned", "in_progress", "completed", "closed"];
        let mut sent = Sent::new();
        let same = |text: String| text;
        put(fields, &mut sent, "audit_type", of_these(&AUDIT_TYPES), same, "")?;
        put_or_null(fields, &mut sent, "planned_date", stored_time, same, "")?;
        put_or_null(fields, &mut sent, "performed_at", stored_time, same, "")?;
        put_or_null(fields, &mut sent, "auditor_user_id", id, same, "")?;
        put_or_null(fields, &mut sent, "audit_scope", stripped(0, 5000), same, "")?;
        put_or_null(fields, &mut sent, "standard_ref", stripped(0, 64), same, "")?;
        put(fields, &mut sent, "status", of_these(&STATES), same, "")?;
        let number = |number: i64| number.to_string();
        put_or_null(fields, &mut sent, "overall_rating", whole(1, 5), number, "::text::integer")?;
        Ok(Self(sent))
    }
}

fn value_of<'a>(sent: &'a Sent, name: &str) -> Option<&'a str> {
    sent.iter().find(|(column, ..)| *column == name).and_then(|(_, value, _)| value.as_deref())
}

async fn update_audit(ctx: Ctx, user: Principal, new: AuditChange, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("audit_id")?;
    of_project(&ctx, &user, &mut change, AN_AUDIT, row, "Audit not found").await?;
    let status: String =
        sqlx::query_scalar("SELECT status FROM oe_qms_audit WHERE id = $1").bind(row).fetch_one(change.db()).await?;
    if status == "closed" && new.0.iter().any(|(name, ..)| *name != "status") {
        return Err(refused(StatusCode::BAD_REQUEST, "Cannot edit a closed audit"));
    }
    if let Some(target) = value_of(&new.0, "status")
        && target != status
    {
        guard("audit", &status, target, audit_moves(&status))?;
        if target == "completed" {
            let detail = "Use the audit 'complete' action to complete an audit";
            return Err(refused(StatusCode::BAD_REQUEST, detail));
        }
    }
    store(&mut change, "oe_qms_audit", row, new.0).await?;
    let reply = audit(&mut change, row).await?;
    done(change, reply)
}

// ── Punch items ──

pub(crate) const A_PUNCH: &str = "SELECT project_id FROM oe_qms_punch_item WHERE id = $1 FOR UPDATE";
pub(crate) const PUNCH_STATE: &str = "SELECT status FROM oe_qms_punch_item WHERE id = $1";

pub(crate) async fn punch(change: &mut Change, row: &str) -> Result<Reply, Stop> {
    let row: PunchItem = sqlx::query_as(crate::PUNCH_ITEM).bind(row).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&row)
}

pub struct PunchChange(Sent);

impl Input for PunchChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const STATES: [&str; 6] = ["open", "assigned", "in_progress", "ready_for_inspection", "closed", "rejected"];
        const SEVERITIES: [&str; 3] = ["minor", "major", "critical"];
        const CATEGORIES: [&str; 5] = ["architectural", "mechanical", "electrical", "finishes", "structure"];
        let mut sent = Sent::new();
        let same = |text: String| text;
        put(fields, &mut sent, "title", stripped(1, 500), same, "")?;
        put_or_null(fields, &mut sent, "description", stripped(0, 10000), same, "")?;
        for name in ["room_ref", "drawing_ref", "bim_element_ref"] {
            put_or_null(fields, &mut sent, name, stripped(0, 255), same, "")?;
        }
        put(fields, &mut sent, "status", of_these(&STATES), same, "")?;
        put(fields, &mut sent, "severity", of_these(&SEVERITIES), same, "")?;
        put_or_null(fields, &mut sent, "assigned_to", id, same, "")?;
        put_or_null(fields, &mut sent, "due_date", stored_time, same, "")?;
        put(fields, &mut sent, "photos_json", records, |photos| dumps(&photos), "::text::json")?;
        put_or_null(fields, &mut sent, "category", of_these(&CATEGORIES), same, "")?;
        Ok(Self(sent))
    }
}

async fn update_punch(ctx: Ctx, user: Principal, new: PunchChange, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("punch_id")?;
    of_project(&ctx, &user, &mut change, A_PUNCH, row, "Punch item not found").await?;
    let status: String = sqlx::query_scalar(PUNCH_STATE).bind(row).fetch_one(change.db()).await?;
    if status == "closed" {
        return Err(refused(StatusCode::BAD_REQUEST, "Cannot edit a closed punch item"));
    }
    if let Some(target) = value_of(&new.0, "status") {
        guard("punch", &status, target, punch_moves(&status))?;
    }
    store(&mut change, "oe_qms_punch_item", row, new.0).await?;
    let reply = punch(&mut change, row).await?;
    done(change, reply)
}

async fn assign_punch(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let to = ctx
        .query("assigned_to")
        .and_then(|text| id(&Value::from(text)))
        .ok_or(Stop::Forward("a query Python refuses"))?;
    let row = ctx.id("punch_id")?;
    of_project(&ctx, &user, &mut change, A_PUNCH, row, "Punch item not found").await?;
    let status: String = sqlx::query_scalar(PUNCH_STATE).bind(row).fetch_one(change.db()).await?;
    guard("punch", &status, "assigned", punch_moves(&status))?;
    let sent = vec![("status", Some("assigned".to_owned()), ""), ("assigned_to", Some(to), "")];
    store(&mut change, "oe_qms_punch_item", row, sent).await?;
    let reply = punch(&mut change, row).await?;
    done(change, reply)
}

// ── Calibrations ──

/// A calibration of the whole tenant has no project. Who may change one is Python's to say.
const OF_THE_TENANT: Stop = Stop::Forward("a calibration without a project");

async fn calibration_of(ctx: &Ctx, user: &Principal, change: &mut Change, row: &str) -> Result<(), Stop> {
    let project: Option<Option<String>> =
        sqlx::query_scalar("SELECT project_id FROM oe_qms_calibration WHERE id = $1 FOR UPDATE")
            .bind(row)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Calibration not found"))?;
    projects::check(&ctx.pool, &project.ok_or(OF_THE_TENANT)?, user, Rule::Shared).await?;
    Ok(())
}

fn dates_in_order(start: &str, end: &str) -> Result<(), Stop> {
    if end <= start {
        return Err(refused(StatusCode::BAD_REQUEST, "valid_until must be after calibration_date"));
    }
    Ok(())
}

async fn calibration(change: &mut Change, row: &str) -> Result<Reply, Stop> {
    let row: CalibrationRead =
        sqlx::query_as(crate::CALIBRATION).bind(row).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&row)
}

const TEXTS: [(&str, usize); 6] = [
    ("serial_number", 100),
    ("manufacturer", 255),
    ("calibrated_by", 255),
    ("reference_standard", 255),
    ("measurement_uncertainty", 255),
    ("notes", 5000),
];

pub struct NewCalibration {
    project: String,
    instrument: String,
    name: String,
    kind: String,
    on: String,
    until: String,
    certificate: Option<String>,
    owner: Option<String>,
    texts: Vec<Option<String>>,
}

impl Input for NewCalibration {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut texts = Vec::new();
        for (name, most) in TEXTS {
            texts.push(fields.get(name, stripped(0, most))?.optional());
        }
        Ok(Self {
            project: fields.get("project_id", id)?.optional().ok_or(OF_THE_TENANT)?,
            instrument: fields.get("instrument_id", stripped(1, 100))?.required()?,
            name: fields.get("instrument_name", stripped(1, 255))?.required()?,
            kind: fields.get("instrument_type", stripped(1, 100))?.required()?,
            on: fields.get("calibration_date", date)?.required()?,
            until: fields.get("valid_until", date)?.required()?,
            certificate: fields.get("certificate_url", web_address)?.optional().flatten(),
            owner: fields.get("owner_user_id", id)?.optional(),
            texts,
        })
    }
}

async fn create_calibration(
    ctx: Ctx,
    user: Principal,
    new: NewCalibration,
    mut change: Change,
) -> Result<Written, Stop> {
    projects::check(&ctx.pool, &new.project, &user, Rule::Shared).await?;
    dates_in_order(&new.on, &new.until)?;
    let row = new_id();
    let mut insert = sqlx::query(
        "INSERT INTO oe_qms_calibration (id, created_at, updated_at, project_id, instrument_id, instrument_name, \
         instrument_type, calibration_date, valid_until, certificate_url, owner_user_id, serial_number, \
         manufacturer, calibrated_by, reference_standard, measurement_uncertainty, notes, status) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::date, $7::text::date, $8, $9, $10, $11, $12, $13, $14, $15, \
         'valid' FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(&new.project)
    .bind(&new.instrument)
    .bind(&new.name)
    .bind(&new.kind)
    .bind(&new.on)
    .bind(&new.until)
    .bind(&new.certificate)
    .bind(&new.owner);
    for text in &new.texts {
        insert = insert.bind(text);
    }
    insert.execute(change.db()).await?;
    let reply = calibration(&mut change, &row).await?.created();
    done(change, reply)
}

pub struct CalibrationChange(Sent);

impl Input for CalibrationChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Sent::new();
        let same = |text: String| text;
        put(fields, &mut sent, "instrument_name", stripped(1, 255), same, "")?;
        put(fields, &mut sent, "calibration_date", date, same, "::text::date")?;
        put(fields, &mut sent, "valid_until", date, same, "::text::date")?;
        for (name, most) in TEXTS {
            put_or_null(fields, &mut sent, name, stripped(0, most), same, "")?;
        }
        if let Some(value) = fields.get("certificate_url", web_address)?.sent() {
            sent.push(("certificate_url", value.flatten(), ""));
        }
        put_or_null(fields, &mut sent, "owner_user_id", id, same, "")?;
        put(fields, &mut sent, "status", of_these(&["valid", "expired", "withdrawn"]), same, "")?;
        Ok(Self(sent))
    }
}

async fn update_calibration(
    ctx: Ctx,
    user: Principal,
    new: CalibrationChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let row = ctx.id("cal_id")?;
    calibration_of(&ctx, &user, &mut change, row).await?;
    let (on, until): (String, String) = sqlx::query_as(
        "SELECT to_char(calibration_date, 'YYYY-MM-DD'), to_char(valid_until, 'YYYY-MM-DD') \
         FROM oe_qms_calibration WHERE id = $1",
    )
    .bind(row)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let start = value_of(&new.0, "calibration_date").unwrap_or(&on);
    let end = value_of(&new.0, "valid_until").unwrap_or(&until);
    dates_in_order(start, end)?;
    store(&mut change, "oe_qms_calibration", row, new.0).await?;
    let reply = calibration(&mut change, row).await?;
    done(change, reply)
}

async fn delete_calibration(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("cal_id")?;
    calibration_of(&ctx, &user, &mut change, row).await?;
    remove(&mut change, "DELETE FROM oe_qms_calibration WHERE id = $1", row).await?;
    done(change, Reply::nothing())
}

// ── Inspections ──

pub(crate) const AN_INSPECTION: &str = "SELECT project_id FROM oe_qms_inspection WHERE id = $1 FOR UPDATE";
const INSPECTION_STATES: [&str; 5] = ["scheduled", "in_progress", "passed", "failed", "conditional"];

async fn inspection(change: &mut Change, row: &str) -> Result<Reply, Stop> {
    let row: Inspection = sqlx::query_as(crate::INSPECTION).bind(row).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&row)
}

pub struct NewInspection {
    project: String,
    item: Option<String>,
    inspector: Option<String>,
    scheduled: Option<String>,
    texts: Vec<Option<String>>,
    photos: Value,
}

impl Input for NewInspection {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut texts = Vec::new();
        for (name, most) in [("location_ref", 255), ("bim_element_ref", 255), ("drawing_ref", 255), ("notes", 10000)] {
            texts.push(fields.get(name, stripped(0, most))?.optional());
        }
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            item: fields.get("itp_item_id", id)?.optional(),
            inspector: fields.get("inspector_user_id", id)?.optional(),
            scheduled: fields.get("scheduled_at", stored_time)?.optional(),
            texts,
            photos: needed(fields.get("photos_json", records)?.sent())?.unwrap_or_else(|| Value::Array(Vec::new())),
        })
    }
}

async fn schedule_inspection(_: Ctx, _: Principal, new: NewInspection, mut change: Change) -> Result<Written, Stop> {
    if let Some(item) = &new.item {
        let found: Option<i32> = sqlx::query_scalar(
            "SELECT 1 FROM oe_qms_itp_item i JOIN oe_qms_itp_plan p ON p.id = i.itp_plan_id \
             WHERE i.id = $1 AND p.project_id = $2",
        )
        .bind(item)
        .bind(&new.project)
        .fetch_optional(change.db())
        .await?;
        if found.is_none() {
            return Err(refused(StatusCode::NOT_FOUND, "ITP item not found"));
        }
    }
    let row = new_id();
    let mut insert = sqlx::query(
        "INSERT INTO oe_qms_inspection (id, created_at, updated_at, project_id, itp_item_id, inspector_user_id, \
         scheduled_at, photos_json, location_ref, bim_element_ref, drawing_ref, notes, status, \
         attachment_document_ids) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::json, $7, $8, $9, $10, 'scheduled', '[]' \
         FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(&new.project)
    .bind(&new.item)
    .bind(&new.inspector)
    .bind(&new.scheduled)
    .bind(dumps(&new.photos));
    for text in &new.texts {
        insert = insert.bind(text);
    }
    insert.execute(change.db()).await?;
    let reply = inspection(&mut change, &row).await?.ordered_as(&new.photos)?.created();
    done(change, reply)
}

pub struct InspectionChange(Sent);

impl Input for InspectionChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Sent::new();
        let same = |text: String| text;
        put_or_null(fields, &mut sent, "location_ref", stripped(0, 255), same, "")?;
        put_or_null(fields, &mut sent, "inspector_user_id", id, same, "")?;
        put_or_null(fields, &mut sent, "scheduled_at", stored_time, same, "")?;
        put_or_null(fields, &mut sent, "performed_at", stored_time, same, "")?;
        put(fields, &mut sent, "status", of_these(&INSPECTION_STATES), same, "")?;
        put_or_null(fields, &mut sent, "bim_element_ref", stripped(0, 255), same, "")?;
        put_or_null(fields, &mut sent, "drawing_ref", stripped(0, 255), same, "")?;
        put_or_null(fields, &mut sent, "notes", stripped(0, 10000), same, "")?;
        put(fields, &mut sent, "photos_json", records, |photos| dumps(&photos), "::text::json")?;
        Ok(Self(sent))
    }
}

async fn update_inspection(
    ctx: Ctx,
    user: Principal,
    new: InspectionChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let row = ctx.id("inspection_id")?;
    of_project(&ctx, &user, &mut change, AN_INSPECTION, row, "Inspection not found").await?;
    let status: String = sqlx::query_scalar("SELECT status FROM oe_qms_inspection WHERE id = $1")
        .bind(row)
        .fetch_one(change.db())
        .await?;
    if ["passed", "failed"].contains(&status.as_str()) {
        let detail = format!("Cannot edit an inspection in terminal status '{status}'");
        return Err(refused(StatusCode::BAD_REQUEST, &detail));
    }
    if let Some(target) = value_of(&new.0, "status")
        && target != status
    {
        if ["passed", "failed", "conditional"].contains(&target) {
            let detail = "Use the inspection 'complete' action to set a result; it enforces the required sign-offs";
            return Err(refused(StatusCode::BAD_REQUEST, detail));
        }
        let allowed: &[&str] = if status == "scheduled" {
            &["conditional", "failed", "in_progress", "passed"]
        } else if status == "in_progress" {
            &["conditional", "failed", "passed"]
        } else if status == "conditional" {
            &["failed", "passed"]
        } else {
            &[]
        };
        guard("inspection", &status, target, allowed)?;
    }
    store(&mut change, "oe_qms_inspection", row, new.0).await?;
    let reply = inspection(&mut change, row).await?;
    done(change, reply)
}

// ── Corrective actions of a non-conformance ──

pub(crate) const AN_NCR: &str = "SELECT project_id FROM oe_qms_ncr WHERE id = $1 FOR UPDATE";
pub(crate) const NCR_STATE: &str = "SELECT status FROM oe_qms_ncr WHERE id = $1";
const NCR_OVER: [&str; 2] = ["closed", "cancelled"];

async fn action(change: &mut Change, row: &str) -> Result<Reply, Stop> {
    let row: Action = sqlx::query_as(crate::ACTION).bind(row).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&row)
}

async fn move_ncr(change: &mut Change, row: &str, to: &str) -> Result<(), Stop> {
    let mut update = Update::new("oe_qms_ncr");
    update.put("status", to.to_owned(), "");
    update.run(row, change.db()).await?;
    Ok(())
}

pub struct NewAction {
    description: String,
    responsible: Option<String>,
    due: Option<String>,
    method: Option<String>,
}

impl Input for NewAction {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            description: fields.get("description", stripped(1, 5000))?.required()?,
            responsible: fields.get("responsible_user_id", id)?.optional(),
            due: fields.get("due_date", stored_time)?.optional(),
            method: fields.get("verification_method", stripped(0, 255))?.optional(),
        })
    }
}

async fn add_action(ctx: Ctx, user: Principal, new: NewAction, mut change: Change) -> Result<Written, Stop> {
    let ncr = ctx.id("ncr_id")?;
    of_project(&ctx, &user, &mut change, AN_NCR, ncr, "NCR not found").await?;
    let status: String = sqlx::query_scalar(NCR_STATE).bind(ncr).fetch_one(change.db()).await?;
    if NCR_OVER.contains(&status.as_str()) {
        let detail = format!("Cannot add action to NCR in status '{status}'");
        return Err(refused(StatusCode::BAD_REQUEST, &detail));
    }
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_qms_ncr_action (id, created_at, updated_at, ncr_id, description, responsible_user_id, \
         due_date, status, verification_method) \
         SELECT $1, t, t, $2, $3, $4, $5, 'assigned', $6 FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(ncr)
    .bind(&new.description)
    .bind(&new.responsible)
    .bind(&new.due)
    .bind(&new.method)
    .execute(change.db())
    .await?;
    if status == "open" {
        move_ncr(&mut change, ncr, "action_pending").await?;
    }
    let reply = action(&mut change, &row).await?.created();
    done(change, reply)
}

async fn verify_action(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let ncr = ctx.id("ncr_id")?;
    let row = ctx.id("action_id")?;
    of_project(&ctx, &user, &mut change, AN_NCR, ncr, "NCR not found").await?;
    let state: Option<String> =
        sqlx::query_scalar("SELECT status FROM oe_qms_ncr_action WHERE id = $1 AND ncr_id = $2 FOR UPDATE")
            .bind(row)
            .bind(ncr)
            .fetch_optional(change.db())
            .await?;
    let state = state.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Corrective action not found"))?;
    if state == "done" {
        return Err(refused(StatusCode::BAD_REQUEST, "Action already verified"));
    }
    let status: String = sqlx::query_scalar(NCR_STATE).bind(ncr).fetch_one(change.db()).await?;
    if NCR_OVER.contains(&status.as_str()) {
        let detail = format!("Cannot verify an action on an NCR in status '{status}'");
        return Err(refused(StatusCode::BAD_REQUEST, &detail));
    }
    let now: String = sqlx::query_scalar(
        "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')",
    )
    .fetch_one(change.db())
    .await?;
    let sent = vec![
        ("status", Some("done".to_owned()), ""),
        ("verified_by", Some(user.id.clone()), ""),
        ("verified_at", Some(now.clone()), ""),
        ("completed_at", Some(now), ""),
    ];
    store(&mut change, "oe_qms_ncr_action", row, sent).await?;
    if status == "action_pending" {
        let open: Option<i32> =
            sqlx::query_scalar("SELECT 1 FROM oe_qms_ncr_action WHERE ncr_id = $1 AND status <> 'done' LIMIT 1")
                .bind(ncr)
                .fetch_optional(change.db())
                .await?;
        if open.is_none() {
            move_ncr(&mut change, ncr, "verifying").await?;
        }
    }
    let reply = action(&mut change, row).await?;
    done(change, reply)
}

// ── Inspection and test plan items ──

pub(crate) const A_PLAN: &str = "SELECT project_id FROM oe_qms_itp_plan WHERE id = $1 FOR UPDATE";
pub(crate) const PLAN_STATE: &str = "SELECT status FROM oe_qms_itp_plan WHERE id = $1";
const POINTS: [&str; 3] = ["hold", "witness", "review"];
const LINKS: [(&str, usize); 3] = [("csi_section_ref", 64), ("spec_drawing_ref", 255), ("bim_element_id", 255)];
const SAME_PLAN: &str = "predecessor_itp_item_id must reference an item in the same ITP plan";

async fn itp_item(change: &mut Change, row: &str) -> Result<Reply, Stop> {
    const SQL: &str = concat!("SELECT ", itpitem_read!(), "FROM oe_qms_itp_item t WHERE t.id = $1");
    let row: ITPItemRead = sqlx::query_as(SQL).bind(row).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&row)
}

/// The plan of the path takes items and links while it is a draft or active.
async fn open_plan(change: &mut Change, plan: &str, doing: &str) -> Result<(), Stop> {
    let status: String = sqlx::query_scalar(PLAN_STATE).bind(plan).fetch_one(change.db()).await?;
    if !["draft", "active"].contains(&status.as_str()) {
        let detail = format!("Cannot {doing} ITP plan in status '{status}'");
        return Err(refused(StatusCode::BAD_REQUEST, &detail));
    }
    Ok(())
}

/// A position of another project is not found. One that does not exist is taken, as Python takes it.
async fn own_position(change: &mut Change, position: &str, plan: &str) -> Result<(), Stop> {
    let foreign: Option<bool> = sqlx::query_scalar(
        "SELECT b.project_id <> (SELECT project_id FROM oe_qms_itp_plan WHERE id = $2) \
         FROM oe_boq_boq b JOIN oe_boq_position p ON p.boq_id = b.id WHERE p.id = $1",
    )
    .bind(position)
    .bind(plan)
    .fetch_optional(change.db())
    .await?;
    if foreign == Some(true) {
        return Err(refused(StatusCode::NOT_FOUND, "BOQ position not found"));
    }
    Ok(())
}

/// The predecessor of an item of this plan: `None` when it is not one, else what it depends on.
async fn predecessor(change: &mut Change, item: &str, plan: &str) -> Result<Option<Option<String>>, Stop> {
    Ok(sqlx::query_scalar(
        "SELECT predecessor_itp_item_id FROM oe_qms_itp_item WHERE id = $1 AND itp_plan_id = $2 FOR UPDATE",
    )
    .bind(item)
    .bind(plan)
    .fetch_optional(change.db())
    .await?)
}

pub struct NewItem {
    sequence: i64,
    name: String,
    texts: Vec<Option<String>>,
    point: String,
    signatories: i64,
    position: Option<String>,
    links: Vec<Option<String>>,
    after: Option<String>,
}

impl Input for NewItem {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut texts = Vec::new();
        for (name, most) in [
            ("criteria", 5000),
            ("frequency", 100),
            ("method", 100),
            ("acceptance_criteria", 5000),
            ("responsible_role", 100),
        ] {
            texts.push(fields.get(name, stripped(0, most))?.optional());
        }
        let mut links = Vec::new();
        for (name, most) in LINKS {
            links.push(fields.get(name, stripped(0, most))?.optional());
        }
        Ok(Self {
            sequence: number(fields, "sequence", 0, i64::from(i32::MAX))?.unwrap_or(0),
            name: fields.get("control_point_name", stripped(1, 255))?.required()?,
            texts,
            point: needed(fields.get("hold_witness_point", of_these(&POINTS))?.sent())?
                .unwrap_or_else(|| "review".into()),
            signatories: number(fields, "signatories_required", 1, 10)?.unwrap_or(1),
            position: fields.get("boq_position_id", id)?.optional(),
            links,
            after: fields.get("predecessor_itp_item_id", id)?.optional(),
        })
    }
}

async fn add_itp_item(ctx: Ctx, user: Principal, new: NewItem, mut change: Change) -> Result<Written, Stop> {
    let plan = ctx.id("plan_id")?;
    of_project(&ctx, &user, &mut change, A_PLAN, plan, "ITP plan not found").await?;
    open_plan(&mut change, plan, "add item to").await?;
    if let Some(after) = &new.after
        && predecessor(&mut change, after, plan).await?.is_none()
    {
        return Err(refused(StatusCode::BAD_REQUEST, SAME_PLAN));
    }
    if let Some(position) = &new.position {
        own_position(&mut change, position, plan).await?;
    }
    let row = new_id();
    let mut insert = sqlx::query(
        "INSERT INTO oe_qms_itp_item (id, created_at, updated_at, itp_plan_id, sequence, control_point_name, \
         hold_witness_point, signatories_required, boq_position_id, predecessor_itp_item_id, criteria, frequency, \
         method, acceptance_criteria, responsible_role, csi_section_ref, spec_drawing_ref, bim_element_id) \
         SELECT $1, t, t, $2, $3::text::integer, $4, $5, $6::text::integer, $7, $8, $9, $10, $11, $12, $13, $14, \
         $15, $16 FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(plan)
    .bind(new.sequence.to_string())
    .bind(&new.name)
    .bind(&new.point)
    .bind(new.signatories.to_string())
    .bind(&new.position)
    .bind(&new.after);
    for text in new.texts.iter().chain(&new.links) {
        insert = insert.bind(text);
    }
    insert.execute(change.db()).await?;
    let reply = itp_item(&mut change, &row).await?.created();
    done(change, reply)
}

/// What the body names: a null clears the link.
pub struct SpecLink(Sent);

impl Input for SpecLink {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Sent::new();
        let same = |text: String| text;
        put_or_null(fields, &mut sent, "boq_position_id", id, same, "")?;
        for (name, most) in LINKS {
            put_or_null(fields, &mut sent, name, stripped(0, most), same, "")?;
        }
        put_or_null(fields, &mut sent, "predecessor_itp_item_id", id, same, "")?;
        Ok(Self(sent))
    }
}

async fn link_spec(ctx: Ctx, user: Principal, new: SpecLink, mut change: Change) -> Result<Written, Stop> {
    let plan = ctx.id("plan_id")?;
    let item = ctx.id("item_id")?;
    of_project(&ctx, &user, &mut change, A_PLAN, plan, "ITP plan not found").await?;
    if predecessor(&mut change, item, plan).await?.is_none() {
        return Err(refused(StatusCode::NOT_FOUND, "ITP item not found"));
    }
    open_plan(&mut change, plan, "relink an item of").await?;
    if let Some(position) = value_of(&new.0, "boq_position_id") {
        own_position(&mut change, position, plan).await?;
    }
    if let Some(after) = value_of(&new.0, "predecessor_itp_item_id") {
        if after == item {
            return Err(refused(StatusCode::BAD_REQUEST, "An ITP item cannot be its own predecessor"));
        }
        let Some(before_that) = predecessor(&mut change, after, plan).await? else {
            return Err(refused(StatusCode::BAD_REQUEST, SAME_PLAN));
        };
        if before_that.as_deref() == Some(item) {
            let detail = "Circular hold-point dependency: that item already depends on this one";
            return Err(refused(StatusCode::BAD_REQUEST, detail));
        }
    }
    store(&mut change, "oe_qms_itp_item", item, new.0).await?;
    let reply = itp_item(&mut change, item).await?;
    done(change, reply)
}

// ── The audit trail of the module ──

/// `repo.append_audit` as these routes call it: no tenant, no actor, no reason.
pub(crate) async fn audit_row(
    change: &mut Change,
    entity: &str,
    row: &str,
    action: &str,
    states: (Option<&str>, Option<&str>),
    after: &Value,
    actor: Option<&str>,
) -> Result<(), Stop> {
    sqlx::query(
        "INSERT INTO oe_qms_audit_log (id, created_at, updated_at, entity_type, entity_id, action, old_status, \
         new_status, before_state, after_state, actor_user_id) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, '{}', $7::text::json, $8 FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(entity)
    .bind(row)
    .bind(action)
    .bind(states.0)
    .bind(states.1)
    .bind(dumps(after))
    .bind(actor)
    .execute(change.db())
    .await?;
    Ok(())
}

// ── Evidence of an inspection ──

pub struct NewEvidence {
    document: String,
    caption: Option<String>,
    hash: Option<String>,
}

impl Input for NewEvidence {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let hash =
            |value: &Value| stripped(64, 64)(value).filter(|text| text.bytes().all(|byte| byte.is_ascii_hexdigit()));
        Ok(Self {
            document: fields.get("document_id", id)?.required()?,
            caption: fields.get("caption", stripped(0, 500))?.optional(),
            hash: fields.get("file_hash_sha256", hash)?.optional().map(|text| text.to_ascii_lowercase()),
        })
    }
}

async fn attach_evidence(ctx: Ctx, user: Principal, new: NewEvidence, mut change: Change) -> Result<Written, Stop> {
    let inspection = ctx.id("inspection_id")?;
    of_project(&ctx, &user, &mut change, AN_INSPECTION, inspection, "Inspection not found").await?;
    let foreign: Option<bool> = sqlx::query_scalar(
        "SELECT d.project_id <> i.project_id FROM oe_documents_document d, oe_qms_inspection i \
         WHERE d.id = $1 AND i.id = $2",
    )
    .bind(&new.document)
    .bind(inspection)
    .fetch_optional(change.db())
    .await?;
    if foreign == Some(true) {
        return Err(refused(StatusCode::NOT_FOUND, "Document not found"));
    }
    let attached: Option<i32> = sqlx::query_scalar(
        "SELECT 1 FROM oe_qms_inspection_attachment WHERE inspection_id = $1 AND document_id = $2 LIMIT 1",
    )
    .bind(inspection)
    .bind(&new.document)
    .fetch_optional(change.db())
    .await?;
    if attached.is_some() {
        let detail = "This document is already attached to the inspection";
        return Err(refused(StatusCode::BAD_REQUEST, detail));
    }
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_qms_inspection_attachment (id, created_at, updated_at, inspection_id, document_id, caption, \
         file_hash_sha256, uploaded_by, attached_at) SELECT $1, t, t, $2, $3, $4, $5, $6, \
         to_char(t AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"') FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(inspection)
    .bind(&new.document)
    .bind(&new.caption)
    .bind(&new.hash)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let listed: Option<Stored<Vec<String>>> =
        sqlx::query_scalar("SELECT attachment_document_ids::text FROM oe_qms_inspection WHERE id = $1")
            .bind(inspection)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    let mut listed = listed.map(|listed| listed.0).unwrap_or_default();
    if !listed.contains(&new.document) {
        listed.push(new.document.clone());
        let listed = Value::Array(listed.into_iter().map(Value::from).collect());
        let sent = vec![("attachment_document_ids", Some(dumps(&listed)), "::text::json")];
        store(&mut change, "oe_qms_inspection", inspection, sent).await?;
    }
    let after = Value::Object(Map::from_iter([("document_id".to_owned(), Value::from(new.document))]));
    audit_row(&mut change, "inspection", inspection, "evidence_attached", (None, None), &after, None).await?;
    const SQL: &str =
        concat!("SELECT ", inspection_attachment_read!(), "FROM oe_qms_inspection_attachment t WHERE t.id = $1");
    let made: InspectionAttachmentRead = sqlx::query_as(SQL).bind(&row).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&made)?.created();
    done(change, reply)
}

// ── Non-conformances ──

const NCR_LINKS: [(&str, &str, &str); 2] = [
    (
        "linked_inspection_id",
        "SELECT 1 FROM oe_qms_inspection l JOIN oe_qms_ncr n ON n.project_id = l.project_id \
         WHERE l.id = $1 AND n.id = $2",
        "Inspection not found",
    ),
    (
        "linked_variation_id",
        "SELECT 1 FROM oe_variations_order l JOIN oe_qms_ncr n ON n.project_id = l.project_id \
         WHERE l.id = $1 AND n.id = $2",
        "Variation not found",
    ),
];

pub(crate) fn ncr_moves(from: &str) -> &'static [&'static str] {
    match from {
        "open" => &["action_pending", "cancelled"],
        "action_pending" => &["cancelled", "verifying"],
        "verifying" => &["action_pending", "closed"],
        _ => &[],
    }
}

/// An amount of `NCRUpdate`: rounded to the column, not negative and below `_MONEY_MAX`.
pub(crate) fn cost(value: &Value) -> Option<Num> {
    // Python bounds the rounded amount, which can reach the limit where the sent one does not.
    let most = Num::new(10u128.pow(15), 0);
    let below = |number: &Num| number.compare(most).is_ok_and(std::cmp::Ordering::is_lt);
    amount(value).filter(|sent| !sent.is_negative() && below(sent))?;
    decimal(18, 2)(value).filter(below)
}

pub struct NcrChange(Sent);

impl Input for NcrChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const SEVERITIES: [&str; 3] = ["minor", "major", "critical"];
        const STATES: [&str; 5] = ["open", "action_pending", "verifying", "closed", "cancelled"];
        let mut sent = Sent::new();
        let same = |text: String| text;
        put(fields, &mut sent, "title", stripped(1, 500), same, "")?;
        put(fields, &mut sent, "description", stripped(1, 10000), same, "")?;
        put(fields, &mut sent, "severity", of_these(&SEVERITIES), same, "")?;
        put_or_null(fields, &mut sent, "root_cause", stripped(0, 5000), same, "")?;
        put(fields, &mut sent, "status", of_these(&STATES), same, "")?;
        put(fields, &mut sent, "cost_impact_currency", stripped(0, 3), same, "")?;
        let shown = |number: Num| Plain(number).to_string();
        put_or_null(fields, &mut sent, "cost_impact_amount", cost, shown, "::text::numeric")?;
        for (name, ..) in NCR_LINKS {
            put_or_null(fields, &mut sent, name, id, same, "")?;
        }
        Ok(Self(sent))
    }
}

async fn update_ncr(ctx: Ctx, user: Principal, new: NcrChange, mut change: Change) -> Result<Written, Stop> {
    let ncr = ctx.id("ncr_id")?;
    of_project(&ctx, &user, &mut change, AN_NCR, ncr, "NCR not found").await?;
    let status: String = sqlx::query_scalar(NCR_STATE).bind(ncr).fetch_one(change.db()).await?;
    if NCR_OVER.contains(&status.as_str()) {
        let detail = format!("Cannot edit an NCR in status '{status}'");
        return Err(refused(StatusCode::BAD_REQUEST, &detail));
    }
    for (name, find, missing) in NCR_LINKS {
        if let Some(linked) = value_of(&new.0, name) {
            let found: Option<i32> =
                sqlx::query_scalar(find).bind(linked).bind(ncr).fetch_optional(change.db()).await?;
            if found.is_none() {
                return Err(refused(StatusCode::NOT_FOUND, missing));
            }
        }
    }
    let target = value_of(&new.0, "status").filter(|target| *target != status).map(str::to_owned);
    if let Some(target) = &target {
        if target == "closed" {
            let detail = "Use the NCR 'close' action to close an NCR; it enforces corrective-action completion";
            return Err(refused(StatusCode::BAD_REQUEST, detail));
        }
        guard("NCR", &status, target, ncr_moves(&status))?;
    }
    store(&mut change, "oe_qms_ncr", ncr, new.0).await?;
    if let Some(target) = &target {
        let states = (Some(status.as_str()), Some(target.as_str()));
        audit_row(&mut change, "ncr", ncr, "status_change", states, &Value::Object(Map::new()), None).await?;
    }
    let row: Ncr = sqlx::query_as(crate::NCR).bind(ncr).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?;
    done(change, reply)
}

// ── Routes ──

const fn holds(permission: &'static str) -> Access {
    Access::NoProject { permission: Some(permission), reason: "the handler checks the project of the record, if any" }
}

macro_rules! at {
    ($path:literal) => {
        concat!("/api/v1/qms/", $path)
    };
}

const TEMPLATES: &str = "qms.template.write";
const AUDITS: &str = "qms.audit.write";
const PUNCHES: &str = "qms.punch.write";
const CALIBRATIONS: &str = "qms.calibration.write";

pub(crate) fn declare(module: Module) -> Module {
    let template = at!("itp-templates/{tpl_id}");
    let punch = at!("punch-items/{punch_id}");
    let calibration = at!("calibrations/{cal_id}");
    let of_body = |permission| Access::ProjectInBody { permission: Some(permission), rule: Rule::Shared };
    let inspections = "qms.inspection.write";
    let ncrs = "qms.ncr.write";
    let items = at!("itp-plans/{plan_id}/items");
    let link = at!("itp-plans/{plan_id}/items/{item_id}/link-spec");
    let evidence = at!("inspections/{inspection_id}/attach-evidence");
    module
        .write_body("add_itp_item", Method::POST, items, holds("qms.itp.write"), State::On, add_itp_item)
        .write_body("link_itp_item_to_spec", Method::PATCH, link, holds("qms.itp.write"), State::On, link_spec)
        .write_body(
            "attach_inspection_evidence",
            Method::POST,
            evidence,
            holds(inspections),
            State::On,
            attach_evidence,
        )
        .write_body("update_ncr", Method::PATCH, at!("ncrs/{ncr_id}"), holds(ncrs), State::On, update_ncr)
        .write_body(
            "schedule_inspection",
            Method::POST,
            at!("inspections"),
            of_body(inspections),
            State::On,
            schedule_inspection,
        )
        .write_body(
            "update_inspection",
            Method::PATCH,
            at!("inspections/{inspection_id}"),
            holds(inspections),
            State::On,
            update_inspection,
        )
        .write_body("add_ncr_action", Method::POST, at!("ncrs/{ncr_id}/actions"), holds(ncrs), State::On, add_action)
        .write(
            "verify_ncr_action",
            Method::POST,
            at!("ncrs/{ncr_id}/actions/{action_id}/verify"),
            holds(ncrs),
            State::On,
            verify_action,
        )
        .write_body("create_itp_plan", Method::POST, at!("itp-plans"), of_body("qms.itp.write"), State::On, create_plan)
        .write_body(
            "create_itp_template",
            Method::POST,
            at!("itp-templates"),
            holds(TEMPLATES),
            State::On,
            create_template,
        )
        .write_body("update_itp_template", Method::PATCH, template, holds(TEMPLATES), State::On, update_template)
        .write(
            "delete_itp_template",
            Method::DELETE,
            template,
            holds("qms.template.delete"),
            State::On,
            delete_template,
        )
        .write_body("plan_audit", Method::POST, at!("audits"), of_body(AUDITS), State::On, plan_audit)
        .write_body("update_audit", Method::PATCH, at!("audits/{audit_id}"), holds(AUDITS), State::On, update_audit)
        .write(
            "assign_punch_item",
            Method::PATCH,
            at!("punch-items/{punch_id}/assign"),
            holds(PUNCHES),
            State::On,
            assign_punch,
        )
        .write_body("update_punch_item", Method::PATCH, punch, holds(PUNCHES), State::On, update_punch)
        .write_body(
            "create_calibration",
            Method::POST,
            at!("calibrations"),
            holds(CALIBRATIONS),
            State::On,
            create_calibration,
        )
        .write_body(
            "update_calibration",
            Method::PATCH,
            calibration,
            holds(CALIBRATIONS),
            State::On,
            update_calibration,
        )
        .write(
            "delete_calibration",
            Method::DELETE,
            calibration,
            holds("qms.calibration.delete"),
            State::On,
            delete_calibration,
        )
}
