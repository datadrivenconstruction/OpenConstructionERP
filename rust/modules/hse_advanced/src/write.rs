//! The simple changes of the registers. Those that publish an event are in `events`, those that run the site rules stay in Python.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written,
    body::{flag, id, list, one_of, record, stripped, text, whole},
    json::dumps,
    new_id, projects,
    stored::{Record, Stored, failed},
    text::day,
};
use serde_json::{Map, Value};

use crate::generated::*;

const TOPIC: &str = "oe_hse_advanced_toolbox_topic";
const TEMPLATE: &str = "oe_hse_advanced_jsa_template";
const PPE: &str = "oe_hse_advanced_ppe_issue";
const CERT: &str = "oe_hse_advanced_certification";
const TALK: &str = "oe_hse_advanced_toolbox_talk";
pub(crate) const JSA: &str = "oe_hse_advanced_jsa";
pub(crate) const PTW: &str = "oe_hse_advanced_ptw";

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("Python writes no history for this change");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

pub(crate) fn refused(status: StatusCode, detail: &str) -> Stop {
    Refusal::new(status, detail).into()
}

/// The row is there and stays locked until the change is done. Its project, where it has one.
pub(crate) async fn lock(
    change: &mut Change,
    sql: &'static str,
    row: &str,
    missing: &'static str,
) -> Result<String, Stop> {
    sqlx::query_scalar(sql)
        .bind(row)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(|| refused(StatusCode::NOT_FOUND, missing))
}

macro_rules! locked {
    ($column:literal, $table:literal) => {
        concat!("SELECT ", $column, " FROM ", $table, " WHERE id = $1 FOR UPDATE")
    };
}

pub(crate) async fn remove(change: &mut Change, sql: &'static str, row: &str) -> Result<(), Stop> {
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

pub(crate) fn strings(value: &Value) -> Option<Value> {
    let items = value.as_array()?;
    let items: Option<Vec<Value>> = items.iter().map(|item| stripped(0, usize::MAX)(item).map(Value::from)).collect();
    items.map(Value::Array)
}

fn records(value: &Value) -> Option<Value> {
    let items = list(0, usize::MAX, record)(value)?;
    Some(Value::Array(items.into_iter().map(Value::Object).collect()))
}

fn number(value: &Value) -> Option<i32> {
    whole(1, i64::from(i32::MAX))(value).and_then(|number| i32::try_from(number).ok())
}

// ── Toolbox topics ──

pub struct Topic {
    title: Option<Option<String>>,
    content: Option<Option<String>>,
    category: Option<Option<String>>,
    language: Option<Option<String>>,
    duration: Option<Option<i32>>,
    version: Option<Option<String>>,
    active: Option<Option<bool>>,
}

fn minutes(value: &Value) -> Option<i32> {
    number(value).filter(|minutes| *minutes <= 240)
}

impl Input for Topic {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const CATEGORIES: [&str; 3] = ["general", "hazard_specific", "regulatory"];
        let category = |value: &Value| stripped(0, 50)(value).filter(|text| CATEGORIES.contains(&text.as_str()));
        Ok(Self {
            title: fields.get("title", stripped(1, 500))?.sent(),
            content: fields.get("content", stripped(0, 50000))?.sent(),
            category: fields.get("category", category)?.sent(),
            language: fields.get("language", stripped(0, 10))?.sent(),
            duration: fields.get("duration_minutes", minutes)?.sent(),
            version: fields.get("version", stripped(0, 20))?.sent(),
            active: fields.get("is_active", flag)?.sent(),
        })
    }
}

pub struct NewTopic {
    code: String,
    rest: Topic,
}

impl Input for NewTopic {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.get("title", stripped(1, 500))?.required()?;
        Ok(Self { code: fields.get("code", stripped(1, 50))?.required()?, rest: Topic::read(ctx, fields)? })
    }
}

async fn topic(change: &mut Change, row: &str) -> Result<Reply, Stop> {
    const SQL: &str =
        concat!("SELECT ", toolbox_topic_response!(), "FROM oe_hse_advanced_toolbox_topic t WHERE t.id = $1");
    let row: ToolboxTopicResponse = sqlx::query_as(SQL).bind(row).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&row)
}

async fn create_topic(_: Ctx, _: Principal, new: NewTopic, mut change: Change) -> Result<Written, Stop> {
    let NewTopic { code, rest } = new;
    let taken: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_hse_advanced_toolbox_topic WHERE code = $1")
        .bind(&code)
        .fetch_optional(change.db())
        .await?;
    if taken.is_some() {
        let detail = format!("A toolbox topic with code '{code}' already exists");
        return Err(refused(StatusCode::CONFLICT, &detail));
    }
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_hse_advanced_toolbox_topic (id, created_at, updated_at, code, title, content, category, \
         language, duration_minutes, version, is_active) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9 FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(&code)
    .bind(needed(rest.title)?.unwrap_or_default())
    .bind(needed(rest.content)?.unwrap_or_default())
    .bind(needed(rest.category)?.unwrap_or_else(|| "general".into()))
    .bind(needed(rest.language)?.unwrap_or_else(|| "en".into()))
    .bind(needed(rest.duration)?.unwrap_or(5))
    .bind(needed(rest.version)?.unwrap_or_else(|| "1.0".into()))
    .bind(needed(rest.active)?.unwrap_or(true))
    .execute(change.db())
    .await?;
    let reply = topic(&mut change, &row).await?.created();
    done(change, reply)
}

async fn update_topic(ctx: Ctx, _: Principal, new: Topic, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("item_id")?;
    lock(&mut change, locked!("id", "oe_hse_advanced_toolbox_topic"), row, "Toolbox topic not found").await?;
    let mut update = Update::new(TOPIC);
    for (column, field) in [
        ("title", new.title),
        ("content", new.content),
        ("category", new.category),
        ("language", new.language),
        ("version", new.version),
    ] {
        if let Some(value) = needed(field)? {
            update.put(column, value, "");
        }
    }
    if let Some(value) = needed(new.duration)? {
        update.put("duration_minutes", value, "");
    }
    if let Some(value) = needed(new.active)? {
        update.put("is_active", value, "");
    }
    update.run(row, change.db()).await?;
    let reply = topic(&mut change, row).await?;
    done(change, reply)
}

async fn delete_topic(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("item_id")?;
    remove(&mut change, "DELETE FROM oe_hse_advanced_toolbox_topic WHERE id = $1", row).await?;
    done(change, Reply::nothing())
}

// ── JSA templates ──

pub struct Template {
    name: Option<Option<String>>,
    task: Option<Option<String>>,
    hazards: Option<Option<Value>>,
    ppe: Option<Option<Value>>,
    region: Option<Option<String>>,
    active: Option<Option<bool>>,
    version: Option<Option<i32>>,
}

impl Input for Template {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.sent(),
            task: fields.get("task_description", stripped(1, 10000))?.sent(),
            hazards: fields.get("hazards", records)?.sent(),
            ppe: fields.get("required_ppe", strings)?.sent(),
            region: fields.get("region", stripped(0, 32))?.sent(),
            active: fields.get("is_active", flag)?.sent(),
            version: fields.get("version", number)?.sent(),
        })
    }
}

pub struct NewTemplate {
    trade: String,
    rest: Template,
}

impl Input for NewTemplate {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.get("name", stripped(1, 255))?.required()?;
        fields.get("task_description", stripped(1, 10000))?.required()?;
        Ok(Self { trade: fields.get("trade", stripped(1, 100))?.required()?, rest: Template::read(ctx, fields)? })
    }
}

async fn templated(change: &mut Change, row: &str) -> Result<JSATemplateResponse, Stop> {
    const SQL: &str =
        concat!("SELECT ", jsatemplate_response!(), "FROM oe_hse_advanced_jsa_template t WHERE t.id = $1");
    sqlx::query_as(SQL).bind(row).fetch_one(change.db()).await.map_err(failed)
}

async fn template(change: &mut Change, row: &str) -> Result<Reply, Stop> {
    Reply::json(&templated(change, row).await?)
}

async fn create_template(_: Ctx, user: Principal, new: NewTemplate, mut change: Change) -> Result<Written, Stop> {
    let row = new_id();
    let rest = new.rest;
    let none = || Value::Array(Vec::new());
    let hazards = needed(rest.hazards)?.unwrap_or_else(none);
    sqlx::query(
        "INSERT INTO oe_hse_advanced_jsa_template (id, created_at, updated_at, trade, name, task_description, \
         hazards_json, required_ppe_json, region, is_active, version, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5::text::json, $6::text::json, $7, $8, $9, $10 FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(&new.trade)
    .bind(needed(rest.name)?.unwrap_or_default())
    .bind(needed(rest.task)?.unwrap_or_default())
    .bind(dumps(&hazards))
    .bind(dumps(&needed(rest.ppe)?.unwrap_or_else(none)))
    .bind(rest.region.flatten())
    .bind(needed(rest.active)?.unwrap_or(true))
    .bind(needed(rest.version)?.unwrap_or(1))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let mut made = templated(&mut change, &row).await?;
    made.hazards_json = Stored::sent(hazards)?;
    let reply = Reply::json(&made)?.created();
    done(change, reply)
}

async fn update_template(ctx: Ctx, _: Principal, new: Template, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("tpl_id")?;
    lock(&mut change, locked!("id", "oe_hse_advanced_jsa_template"), row, "JSA template not found").await?;
    let mut update = Update::new(TEMPLATE);
    for (column, field) in [("name", new.name), ("task_description", new.task)] {
        if let Some(value) = needed(field)? {
            update.put(column, value, "");
        }
    }
    let hazards = new.hazards.clone().flatten();
    // A null for one of the lists is left out, as the service drops it.
    for (column, field) in [("hazards_json", new.hazards), ("required_ppe_json", new.ppe)] {
        if let Some(value) = field.flatten() {
            update.put(column, dumps(&value), "::text::json");
        }
    }
    if let Some(region) = new.region {
        update.put("region", region, "");
    }
    if let Some(value) = needed(new.active)? {
        update.put("is_active", value, "");
    }
    if let Some(value) = needed(new.version)? {
        update.put("version", value, "");
    }
    update.run(row, change.db()).await?;
    let reply = template(&mut change, row).await?.ordered_as(&hazards)?;
    done(change, reply)
}

async fn delete_template(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("tpl_id")?;
    lock(&mut change, locked!("id", "oe_hse_advanced_jsa_template"), row, "JSA template not found").await?;
    remove(&mut change, "DELETE FROM oe_hse_advanced_jsa_template WHERE id = $1", row).await?;
    done(change, Reply::nothing())
}

// ── PPE and certifications ──

/// The dates go through the site rules, which Python keeps.
fn no_dates(fields: &Fields, names: &[&str]) -> Result<(), Stop> {
    for name in names {
        if fields.get(name, |_| Some(()))?.sent().is_some() {
            return Err(Stop::Forward("a date the site rules look at"));
        }
    }
    Ok(())
}

pub struct Issue {
    size: Option<Option<String>>,
    brand: Option<Option<String>>,
    serial: Option<Option<String>>,
    status: Option<Option<String>>,
}

impl Input for Issue {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        no_dates(fields, &["returned_at", "valid_until"])?;
        Ok(Self {
            size: fields.get("size", stripped(0, 50))?.sent(),
            brand: fields.get("brand", stripped(0, 100))?.sent(),
            serial: fields.get("serial", stripped(0, 100))?.sent(),
            status: fields.get("status", one_of(&["issued", "in_use", "returned", "lost", "damaged"]))?.sent(),
        })
    }
}

const ISSUE: &str = locked!("id", "oe_hse_advanced_ppe_issue");

async fn issue(change: &mut Change, row: &str) -> Result<Reply, Stop> {
    const SQL: &str = concat!("SELECT ", ppeissue_response!(), "FROM oe_hse_advanced_ppe_issue t WHERE t.id = $1");
    let row: PPEIssueResponse = sqlx::query_as(SQL).bind(row).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&row)
}

async fn update_issue(ctx: Ctx, _: Principal, new: Issue, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("item_id")?;
    lock(&mut change, ISSUE, row, "PPE issue not found").await?;
    let mut update = Update::new(PPE);
    for (column, field) in [("size", new.size), ("brand", new.brand), ("serial", new.serial)] {
        if let Some(value) = field {
            update.put(column, value, "");
        }
    }
    if let Some(value) = needed(new.status)? {
        update.put("status", value, "");
    }
    update.run(row, change.db()).await?;
    let reply = issue(&mut change, row).await?;
    done(change, reply)
}

async fn return_issue(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("item_id")?;
    lock(&mut change, ISSUE, row, "PPE issue not found").await?;
    let now = change.now().await?;
    let mut update = Update::new(PPE);
    update.put("status", "returned", "");
    update.put("returned_at", now, "::text::timestamptz");
    update.run(row, change.db()).await?;
    let reply = issue(&mut change, row).await?;
    done(change, reply)
}

async fn delete_issue(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("item_id")?;
    lock(&mut change, ISSUE, row, "PPE issue not found").await?;
    remove(&mut change, "DELETE FROM oe_hse_advanced_ppe_issue WHERE id = $1", row).await?;
    done(change, Reply::nothing())
}

pub struct Certification {
    owner_name: Option<Option<String>>,
    owner_company: Option<Option<String>>,
    issued_by: Option<Option<String>>,
    document_url: Option<Option<String>>,
    status: Option<Option<String>>,
}

impl Input for Certification {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        no_dates(fields, &["valid_until"])?;
        Ok(Self {
            owner_name: fields.get("owner_name", stripped(0, 255))?.sent(),
            owner_company: fields.get("owner_company", stripped(0, 255))?.sent(),
            issued_by: fields.get("issued_by", stripped(0, 255))?.sent(),
            document_url: fields.get("document_url", stripped(0, 1000))?.sent(),
            status: fields.get("status", one_of(&["valid", "expired", "revoked"]))?.sent(),
        })
    }
}

const A_CERTIFICATE_ROW: &str =
    concat!("SELECT ", certification_response!(), "FROM oe_hse_advanced_certification t WHERE t.id = $1");
const CERTIFICATE: &str = locked!("id", "oe_hse_advanced_certification");

async fn update_certification(ctx: Ctx, _: Principal, new: Certification, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("item_id")?;
    lock(&mut change, CERTIFICATE, row, "Certification not found").await?;
    let mut update = Update::new(CERT);
    for (column, field) in [
        ("owner_name", new.owner_name),
        ("owner_company", new.owner_company),
        ("issued_by", new.issued_by),
        ("document_url", new.document_url),
    ] {
        if let Some(value) = field {
            update.put(column, value, "");
        }
    }
    if let Some(value) = needed(new.status)? {
        update.put("status", value, "");
    }
    update.run(row, change.db()).await?;
    let answer: CertificationResponse =
        sqlx::query_as(A_CERTIFICATE_ROW).bind(row).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&answer)?;
    done(change, reply)
}

async fn delete_certification(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("item_id")?;
    lock(&mut change, CERTIFICATE, row, "Certification not found").await?;
    remove(&mut change, "DELETE FROM oe_hse_advanced_certification WHERE id = $1", row).await?;
    done(change, Reply::nothing())
}

// ── Toolbox talks ──

/// The record of the path, locked, once the user may open its project.
pub(crate) async fn of_project(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    sql: &'static str,
    missing: &'static str,
) -> Result<String, Stop> {
    let row = ctx.id("item_id")?;
    let project = lock(change, sql, row, missing).await?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(row.to_owned())
}

const A_TALK: &str = locked!("project_id", "oe_hse_advanced_toolbox_talk");

const A_TALK_ROW: &str =
    concat!("SELECT ", toolbox_talk_response!(), "FROM oe_hse_advanced_toolbox_talk t WHERE t.id = $1");
pub struct Talk {
    topic_title: Option<Option<String>>,
    notes: Option<Option<String>>,
    language: Option<Option<String>>,
}

impl Input for Talk {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            topic_title: fields.get("topic_title", stripped(0, 500))?.sent(),
            notes: fields.get("notes", stripped(0, 10000))?.sent(),
            language: fields.get("language", stripped(0, 10))?.sent(),
        })
    }
}

async fn update_talk(ctx: Ctx, user: Principal, new: Talk, mut change: Change) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, A_TALK, "Toolbox talk not found").await?;
    let mut update = Update::new(TALK);
    for (column, field) in [("topic_title", new.topic_title), ("notes", new.notes), ("language", new.language)] {
        if let Some(value) = needed(field)? {
            update.put(column, value, "");
        }
    }
    update.run(&row, change.db()).await?;
    let answer: ToolboxTalkResponse =
        sqlx::query_as(A_TALK_ROW).bind(&row).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&answer)?;
    done(change, reply)
}

async fn delete_talk(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, A_TALK, "Toolbox talk not found").await?;
    remove(&mut change, "DELETE FROM oe_hse_advanced_toolbox_talk WHERE id = $1", &row).await?;
    done(change, Reply::nothing())
}

// ── Job safety analyses ──

pub(crate) const AN_ANALYSIS: &str = locked!("project_id", "oe_hse_advanced_jsa");
const ANALYSIS_STATE: &str = "SELECT status FROM oe_hse_advanced_jsa WHERE id = $1";

async fn analysed(change: &mut Change, row: &str) -> Result<JSAResponse, Stop> {
    const SQL: &str = concat!("SELECT ", jsaresponse!(), "FROM oe_hse_advanced_jsa t WHERE t.id = $1");
    sqlx::query_as(SQL).bind(row).fetch_one(change.db()).await.map_err(failed)
}

pub(crate) async fn analysis(change: &mut Change, row: &str) -> Result<Reply, Stop> {
    Reply::json(&analysed(change, row).await?)
}

/// One hazard as `JSAHazardEntry` dumps it, with its score.
pub(crate) fn hazard(value: &Value) -> Option<(Record, i64)> {
    let fields = value.as_object()?;
    let level = |name: &str| fields.get(name).map_or(Some(1), whole(1, 5));
    let step = text(1, 500)(fields.get("step")?)?;
    let what = text(1, 500)(fields.get("hazard")?)?;
    let (severity, likelihood) = (level("severity")?, level("likelihood")?);
    let controls = fields.get("controls").map_or(Some(String::new()), text(0, 2000))?;
    let mut entry = Map::new();
    entry.insert("step".into(), step.into());
    entry.insert("hazard".into(), what.into());
    entry.insert("severity".into(), severity.into());
    entry.insert("likelihood".into(), likelihood.into());
    entry.insert("controls".into(), controls.into());
    Some((entry, severity * likelihood))
}

pub struct NewAnalysis {
    project: String,
    task: String,
    location: Option<String>,
    work_date: String,
    prepared_by: Option<String>,
    hazards: Vec<(Record, i64)>,
    ppe: Option<Value>,
    status: String,
}

impl Input for NewAnalysis {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const STATES: [&str; 5] = ["draft", "under_review", "approved", "active", "archived"];
        let state = |value: &Value| stripped(0, 50)(value).filter(|text| STATES.contains(&text.as_str()));
        let date = |value: &Value| stripped(10, 10)(value).filter(|text| day(text).is_some());
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            task: fields.get("task_description", stripped(1, 5000))?.required()?,
            location: fields.get("location", stripped(0, 500))?.optional(),
            work_date: fields.get("work_date", date)?.required()?,
            prepared_by: fields.get("prepared_by", id)?.optional(),
            hazards: fields.get("hazards", list(0, usize::MAX, hazard))?.or(Vec::new())?,
            ppe: needed(fields.get("required_ppe", strings)?.sent())?,
            status: fields.get("status", state)?.or("draft".into())?,
        })
    }
}

async fn create_analysis(_: Ctx, user: Principal, new: NewAnalysis, mut change: Change) -> Result<Written, Stop> {
    let row = new_id();
    let risk = new.hazards.iter().map(|(_, score)| *score).max().unwrap_or(0);
    let hazards: Vec<Record> = new.hazards.into_iter().map(|(entry, _)| entry).collect();
    sqlx::query(
        "INSERT INTO oe_hse_advanced_jsa (id, created_at, updated_at, project_id, task_description, location, \
         work_date, prepared_by, status, hazards, required_ppe, risk_score, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8::text::json, $9::text::json, $10, $11 FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(&new.project)
    .bind(&new.task)
    .bind(&new.location)
    .bind(&new.work_date)
    .bind(&new.prepared_by)
    .bind(&new.status)
    .bind(dumps(&Value::Array(hazards.iter().cloned().map(Value::Object).collect())))
    .bind(dumps(&new.ppe.unwrap_or_else(|| Value::Array(Vec::new()))))
    .bind(i32::try_from(risk).unwrap_or(25))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let mut made = analysed(&mut change, &row).await?;
    // Python answers with what it stored, not with the order of `jsonb`.
    made.hazards = Stored(hazards);
    let reply = Reply::json(&made)?.created();
    done(change, reply)
}

// ── State changes ──

/// Move an analysis or a permit on, if the state it is in allows that.
struct Step {
    table: &'static str,
    state: &'static str,
    kind: &'static str,
    target: &'static str,
    from: &'static [&'static str],
}

async fn status_of(change: &mut Change, sql: &'static str, row: &str) -> Result<String, Stop> {
    sqlx::query_scalar(sql).bind(row).fetch_one(change.db()).await.map_err(failed)
}

impl Step {
    async fn take(&self, change: &mut Change, row: &str) -> Result<(), Stop> {
        let current = status_of(change, self.state, row).await?;
        if !self.from.contains(&current.as_str()) {
            let detail = format!("Invalid {} transition {current} \u{2192} {}", self.kind, self.target);
            return Err(refused(StatusCode::CONFLICT, &detail));
        }
        let mut update = Update::new(self.table);
        update.put("status", self.target, "");
        update.run(row, change.db()).await?;
        Ok(())
    }
}

const fn of_analysis(target: &'static str, from: &'static [&'static str]) -> Step {
    Step { table: JSA, state: ANALYSIS_STATE, kind: "JSA", target, from }
}

async fn move_analysis(ctx: Ctx, user: Principal, mut change: Change, step: Step) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, AN_ANALYSIS, "JSA not found").await?;
    step.take(&mut change, &row).await?;
    let reply = analysis(&mut change, &row).await?;
    done(change, reply)
}

async fn activate_analysis(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    move_analysis(ctx, user, change, of_analysis("active", &["approved"])).await
}

async fn archive_analysis(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let step = of_analysis("archived", &["draft", "under_review", "approved", "active"]);
    move_analysis(ctx, user, change, step).await
}

// ── Permits ──

pub(crate) const A_PERMIT: &str = locked!("project_id", "oe_hse_advanced_ptw");
const PERMIT_STATE: &str = "SELECT status FROM oe_hse_advanced_ptw WHERE id = $1";

const fn of_permit(target: &'static str, from: &'static [&'static str]) -> Step {
    Step { table: PTW, state: PERMIT_STATE, kind: "permit", target, from }
}

pub(crate) async fn permit(change: &mut Change, row: &str) -> Result<Reply, Stop> {
    const SQL: &str = concat!("SELECT ", permit_response!(), "FROM oe_hse_advanced_ptw t WHERE t.id = $1");
    let row: PermitResponse = sqlx::query_as(SQL).bind(row).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&row)
}

async fn move_permit(ctx: Ctx, user: Principal, mut change: Change, step: Step) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, A_PERMIT, "Permit not found").await?;
    step.take(&mut change, &row).await?;
    let reply = permit(&mut change, &row).await?;
    done(change, reply)
}

async fn suspend_permit(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    move_permit(ctx, user, change, of_permit("suspended", &["active"])).await
}

async fn cancel_permit(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let step = of_permit("cancelled", &["requested", "approved", "active", "suspended"]);
    move_permit(ctx, user, change, step).await
}

pub struct Prerequisites(Vec<(&'static str, bool)>);

impl Input for Prerequisites {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut set = Vec::new();
        for name in [
            "prereq_jsa_approved",
            "prereq_supervisor_present",
            "prereq_fire_watch_assigned",
            "prereq_extinguisher_present",
            "prereq_atmospheric_test_passed",
        ] {
            if let Some(value) = fields.get(name, flag)?.optional() {
                set.push((name, value));
            }
        }
        Ok(Self(set))
    }
}

async fn update_prerequisites(
    ctx: Ctx,
    user: Principal,
    new: Prerequisites,
    mut change: Change,
) -> Result<Written, Stop> {
    let row = of_project(&ctx, &user, &mut change, A_PERMIT, "Permit not found").await?;
    let current = status_of(&mut change, PERMIT_STATE, &row).await?;
    if !["requested", "approved", "suspended"].contains(&current.as_str()) {
        let detail = format!("Cannot update prereqs on a permit in status '{current}'");
        return Err(refused(StatusCode::CONFLICT, &detail));
    }
    let mut update = Update::new(PTW);
    for (column, value) in new.0 {
        update.put(column, value, "");
    }
    update.run(&row, change.db()).await?;
    let reply = permit(&mut change, &row).await?;
    done(change, reply)
}

// ── Routes ──

const fn holds(permission: &'static str) -> Access {
    Access::NoProject { permission: Some(permission), reason: "the record names no project" }
}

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
const TEMPLATES: &str = "hse_advanced.jsa_template.write";

pub(crate) fn declare(module: Module) -> Module {
    let topic = at!("toolbox-topics/{item_id}");
    let template = at!("jsa-templates/{tpl_id}");
    let ppe = at!("ppe-issues/{item_id}");
    let certification = at!("certifications/{item_id}");
    let talk = at!("toolbox-talks/{item_id}");
    let create = "hse_advanced.create";
    let in_body = Access::ProjectInBody { permission: Some(create), rule: Rule::Shared };
    module
        .write_body("create_topic", Method::POST, at!("toolbox-topics/"), holds(create), State::On, create_topic)
        .write_body("update_topic", Method::PATCH, topic, holds(UPDATE), State::On, update_topic)
        .write("delete_topic", Method::DELETE, topic, holds(DELETE), State::On, delete_topic)
        .write_body(
            "create_jsa_template",
            Method::POST,
            at!("jsa-templates/"),
            holds(TEMPLATES),
            State::On,
            create_template,
        )
        .write_body("update_jsa_template", Method::PATCH, template, holds(TEMPLATES), State::On, update_template)
        .write(
            "delete_jsa_template",
            Method::DELETE,
            template,
            holds("hse_advanced.jsa_template.delete"),
            State::On,
            delete_template,
        )
        .write_body("update_ppe", Method::PATCH, ppe, holds(UPDATE), State::On, update_issue)
        .write("return_ppe", Method::POST, at!("ppe-issues/{item_id}/return"), holds(UPDATE), State::On, return_issue)
        .write("delete_ppe", Method::DELETE, ppe, holds(DELETE), State::On, delete_issue)
        .write_body(
            "update_certification",
            Method::PATCH,
            certification,
            holds(UPDATE),
            State::On,
            update_certification,
        )
        .write("delete_certification", Method::DELETE, certification, holds(DELETE), State::On, delete_certification)
        .write_body("update_toolbox_talk", Method::PATCH, talk, of_record(UPDATE), State::On, update_talk)
        .write("delete_toolbox_talk", Method::DELETE, talk, of_record(DELETE), State::On, delete_talk)
        .write_body("create_jsa", Method::POST, at!("jsa/"), in_body, State::On, create_analysis)
        .write(
            "activate_jsa",
            Method::POST,
            at!("jsa/{item_id}/activate"),
            of_record(UPDATE),
            State::On,
            activate_analysis,
        )
        .write(
            "archive_jsa",
            Method::POST,
            at!("jsa/{item_id}/archive"),
            of_record(UPDATE),
            State::On,
            archive_analysis,
        )
        .write(
            "suspend_permit",
            Method::POST,
            at!("permits/{item_id}/suspend"),
            of_record(UPDATE),
            State::On,
            suspend_permit,
        )
        .write(
            "cancel_permit",
            Method::POST,
            at!("permits/{item_id}/cancel"),
            of_record(UPDATE),
            State::On,
            cancel_permit,
        )
        .write_body(
            "update_permit_prereqs",
            Method::PATCH,
            at!("permits/{item_id}/prerequisites"),
            of_record("hse_advanced.update_prereqs"),
            State::On,
            update_prerequisites,
        )
}
