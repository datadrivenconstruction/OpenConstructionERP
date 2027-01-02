//! New rows of the brief, its schedule and its review. A refusal is left to Python, which words it.

use std::collections::HashSet;

use http::Method;
use http::StatusCode;
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule,
    State, Stop, Update, Written,
    body::{day, flag, id, list, one_of, stripped, whole},
    new_id,
    num::Num,
    stored::{Id, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;
use time::Date;

use crate::{
    Concept,
    load::{self, Brief},
    page,
    programme::{Line, quantity},
    rules::{self, Catalogue},
    views::{self, EDIT},
    write::{CONCLUSIONS, STUDY_KINDS, Study, kept, open},
};

const NAME: &str = "engineering_brief";
const BRIEF: &str = "engineering_brief";
const MILESTONE: &str = "engineering_brief_milestone";
const MESSAGES: &str = "modules/engineering_brief/messages";
const LEAD_DAYS: i64 = 3650;

macro_rules! at {
    ($tail:literal) => {
        concat!("/api/v1/engineering-brief/projects/{project_id}", $tail)
    };
}

pub fn declare(module: Module) -> Module {
    let read = Access::Project { permission: Some("engineering_brief.read"), rule: Rule::Shared };
    let edit = Access::Project { permission: Some(EDIT), rule: Rule::Shared };
    module
        .get("get_brief", at!("/brief"), read, State::On, views::header)
        .get("brief_findings", at!("/brief/findings"), read, State::On, views::findings)
        .get("validation", at!("/validation"), read, State::On, views::validation)
        .get("readiness", at!("/readiness"), read, State::On, views::readiness)
        .get("list_milestones", at!("/milestones"), read, State::On, views::milestones)
        .get("list_studies", at!("/studies"), read, State::On, studies)
        .write_body("create_study", Method::POST, at!("/studies"), edit, State::On, create_study)
        .write_body("create_concept", Method::POST, at!("/concept"), edit, State::On, create_concept)
        .write("concepts_from_catalogue", Method::POST, at!("/concept/from-catalogue"), edit, State::On, concepts)
        .write_body("create_programme", Method::POST, at!("/programme"), edit, State::On, create_line)
        .write_body("create_milestone", Method::POST, at!("/milestones"), edit, State::On, create_milestone)
        .write_body(
            "update_milestone",
            Method::PATCH,
            at!("/milestones/{milestone_id}"),
            edit,
            State::On,
            update_milestone,
        )
        .write_body("backplan", Method::POST, at!("/milestones/backplan"), edit, State::On, backplan)
        .write("milestones_from_gates", Method::POST, at!("/milestones/from-gates"), edit, State::On, from_gates)
        .write_body(
            "milestones_from_catalogue",
            Method::POST,
            at!("/milestones/from-catalogue"),
            edit,
            State::On,
            from_catalogue,
        )
        .write_body("patch_brief", Method::PATCH, at!("/brief"), edit, State::On, patch_brief)
        .write("submit_brief", Method::POST, at!("/brief/submit"), edit, State::On, submit)
        .write("return_brief", Method::POST, at!("/brief/return"), edit, State::On, send_back)
        .write(
            "delete_requirement",
            Method::DELETE,
            at!("/requirements/{requirement_id}"),
            edit,
            State::On,
            delete_requirement,
        )
}

fn row(entity_type: &'static str, entity_id: &str, action: &'static str, metadata: Value) -> History {
    let metadata = match metadata {
        Value::Object(map) => map,
        _ => Map::new(),
    };
    History::Rows(vec![Activity { entity_type, entity_id: entity_id.to_owned(), action, module: Some(NAME), metadata }])
}

fn quiet(change: Change, reply: Reply, history: History) -> Result<Written, Stop> {
    Ok(change.done(reply, history, Events::Silent("Python publishes none for this change")))
}

/// `_next_code`
fn next_code(prefix: &str, existing: &[String]) -> String {
    let number = |code: &String| -> Option<u32> {
        let digits = code.strip_prefix(prefix)?.strip_prefix('-')?;
        digits.bytes().all(|byte| byte.is_ascii_digit()).then(|| digits.parse::<u32>().ok())?
    };
    format!("{prefix}-{:03}", existing.iter().filter_map(number).max().unwrap_or(0) + 1)
}

/// The codes a project has of one kind of row; the new row stands after them.
async fn codes(ctx: &Ctx, change: &mut Change, sql: &'static str) -> Result<(Vec<String>, i32), Stop> {
    let found: Vec<String> =
        sqlx::query_scalar(sql).bind(ctx.project()?).fetch_all(change.db()).await.map_err(failed)?;
    let order = i32::try_from(found.len()).map_err(|_| Stop::Forward("too many rows"))?;
    Ok((found, order))
}

#[derive(Serialize, FromRow)]
struct Listed {
    #[sqlx(flatten)]
    #[serde(flatten)]
    study: Study,
    document_name: String,
}

async fn studies(ctx: Ctx, _: Principal) -> Outcome {
    let sql = "SELECT s.id, s.code, s.kind, s.title, s.scope, s.author, s.study_date::text AS study_date, s.result, \
               s.conclusion, s.document_id, COALESCE(d.name, '') AS document_name FROM oe_engbrief_study s \
               LEFT JOIN oe_documents_document d ON d.id = s.document_id \
               WHERE s.project_id = $1 ORDER BY s.sort_order, s.code";
    let rows: Vec<Listed> = sqlx::query_as(sql).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    page(rows)
}

struct NewStudy {
    kind: String,
    title: String,
    scope: String,
    author: String,
    date: Option<String>,
    result: String,
    conclusion: String,
    document: Option<String>,
}

fn when(value: Option<Date>) -> Option<String> {
    value.map(|day| day.to_string())
}

impl Input for NewStudy {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "kind",
            "title",
            "scope",
            "author",
            "study_date",
            "result",
            "conclusion",
            "document_id",
        ])?;
        Ok(Self {
            kind: fields.get("kind", one_of(&STUDY_KINDS))?.required()?,
            title: fields.get("title", stripped(1, 255))?.required()?,
            scope: fields.get("scope", stripped(0, 20_000))?.or(String::new())?,
            author: fields.get("author", stripped(0, 255))?.or(String::new())?,
            date: when(fields.get("study_date", day)?.optional()),
            result: fields.get("result", stripped(0, 20_000))?.or(String::new())?,
            conclusion: fields.get("conclusion", one_of(&CONCLUSIONS))?.or("open".to_owned())?,
            document: fields.get("document_id", id)?.optional(),
        })
    }
}

async fn create_study(ctx: Ctx, _: Principal, new: NewStudy, mut change: Change) -> Result<Written, Stop> {
    let brief = load::required(&ctx, change.db(), true).await?;
    if let Some(document) = &new.document {
        let sql = "SELECT EXISTS (SELECT 1 FROM oe_documents_document WHERE id = $1 AND project_id = $2)";
        let there: bool =
            sqlx::query_scalar(sql).bind(document).bind(ctx.project()?).fetch_one(change.db()).await.map_err(failed)?;
        if !there {
            return Err(Stop::Forward("a document that is not of the project"));
        }
    }
    let (existing, order) =
        codes(&ctx, &mut change, "SELECT code FROM oe_engbrief_study WHERE project_id = $1").await?;
    let code = next_code("STU", &existing);
    let study = new_id();
    sqlx::query(
        "INSERT INTO oe_engbrief_study (id, created_at, updated_at, project_id, brief_id, code, kind, title, scope, \
         author, study_date, result, conclusion, document_id, sort_order) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::date, $10, $11, $12, $13 FROM clock_timestamp() t",
    )
    .bind(&study)
    .bind(ctx.project()?)
    .bind(&brief.id)
    .bind(&code)
    .bind(&new.kind)
    .bind(&new.title)
    .bind(&new.scope)
    .bind(&new.author)
    .bind(&new.date)
    .bind(&new.result)
    .bind(&new.conclusion)
    .bind(&new.document)
    .bind(order)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let history = row("engineering_brief_study", &study, "study_added", json!({"code": code}));
    let reply = Reply::json(&Study {
        id: Id(study),
        code,
        kind: new.kind,
        title: new.title,
        scope: new.scope,
        author: new.author,
        study_date: new.date,
        result: new.result,
        conclusion: new.conclusion,
        document_id: new.document.map(Id),
    })?;
    quiet(change, reply.created(), history)
}

struct NewConcept {
    topic: String,
    title: String,
    description: String,
    decision: String,
    requirements: Vec<String>,
}

impl Input for NewConcept {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["topic_code", "title", "description", "decision", "requirement_ids"])?;
        Ok(Self {
            topic: fields.get("topic_code", stripped(1, 64))?.required()?,
            title: fields.get("title", stripped(1, 255))?.required()?,
            description: fields.get("description", stripped(0, 20_000))?.or(String::new())?,
            decision: fields.get("decision", stripped(0, 20_000))?.or(String::new())?,
            requirements: fields.get("requirement_ids", list(0, 500, id))?.or(Vec::new())?,
        })
    }
}

/// The brief of a change that adds to it, with its catalogue.
async fn edited(ctx: &Ctx, change: &mut Change) -> Result<(Brief, Catalogue), Stop> {
    open(ctx, change).await?;
    let brief = load::required(ctx, change.db(), false).await?;
    let catalogue = load::catalogue(ctx, &brief)?;
    Ok((brief, catalogue))
}

async fn insert_concept(
    ctx: &Ctx,
    change: &mut Change,
    brief: &Brief,
    concept: &Concept,
    order: i32,
) -> Result<(), Stop> {
    let requirements = Value::from(concept.requirement_ids.0.clone());
    sqlx::query(
        "INSERT INTO oe_engbrief_concept (id, created_at, updated_at, project_id, brief_id, code, topic_code, title, \
         description, decision, status, requirement_ids, sort_order) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10::text::json, $11 FROM clock_timestamp() t",
    )
    .bind(&concept.id.0)
    .bind(ctx.project()?)
    .bind(&brief.id)
    .bind(&concept.code)
    .bind(&concept.topic_code)
    .bind(&concept.title)
    .bind(&concept.description)
    .bind(&concept.decision)
    .bind(&concept.status)
    .bind(oe_core::json::dumps(&requirements))
    .bind(order)
    .execute(change.db())
    .await
    .map_err(failed)?;
    Ok(())
}

const CONCEPT_CODES: &str = "SELECT code FROM oe_engbrief_concept WHERE project_id = $1";

async fn create_concept(ctx: Ctx, _: Principal, new: NewConcept, mut change: Change) -> Result<Written, Stop> {
    let (brief, catalogue) = edited(&ctx, &mut change).await?;
    if catalogue.topic(&new.topic).is_none() {
        return Err(Stop::Forward("a topic the catalogue does not have"));
    }
    let (existing, order) = codes(&ctx, &mut change, CONCEPT_CODES).await?;
    let mut wanted: Vec<String> = Vec::with_capacity(new.requirements.len());
    for requirement in new.requirements {
        if !wanted.contains(&requirement) {
            wanted.push(requirement);
        }
    }
    let known = load::requirements(change.db(), &brief).await?;
    let known: HashSet<String> = known.iter().map(|one| one.ruled().id).collect();
    if !wanted.iter().all(|one| known.contains(one)) {
        return Err(Stop::Forward("a requirement that is not of the brief"));
    }
    let status = if new.decision.trim().is_empty() { "open" } else { "agreed" };
    let concept = Concept {
        id: Id(new_id()),
        code: next_code("CON", &existing),
        topic_code: new.topic,
        title: new.title,
        description: new.description,
        decision: new.decision,
        status: status.to_owned(),
        requirement_ids: Stored(wanted),
    };
    insert_concept(&ctx, &mut change, &brief, &concept, order).await?;
    let history = row("engineering_brief_concept", &concept.id.0, "concept_added", json!({"code": concept.code}));
    let reply = Reply::json(&concept)?.created();
    quiet(change, reply, history)
}

#[derive(Serialize)]
struct Paged<T> {
    items: Vec<T>,
    total: usize,
    offset: usize,
    limit: usize,
}

fn made<T: Serialize>(items: Vec<T>) -> Result<Reply, Stop> {
    let total = items.len();
    Ok(Reply::json(&Paged { items, total, offset: 0, limit: total })?.created())
}

async fn concepts(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let (brief, catalogue) = edited(&ctx, &mut change).await?;
    let sql = "SELECT topic_code FROM oe_engbrief_concept WHERE project_id = $1";
    let have: Vec<String> =
        sqlx::query_scalar(sql).bind(ctx.project()?).fetch_all(change.db()).await.map_err(failed)?;
    let (mut existing, mut order) = codes(&ctx, &mut change, CONCEPT_CODES).await?;
    let english = ctx.texts_in(MESSAGES, "en")?;
    let mut items = Vec::new();
    let missing: Vec<&rules::Topic> =
        catalogue.concept_topics.iter().filter(|topic| topic.required && !have.contains(&topic.code)).collect();
    for topic in missing {
        let code = next_code("CON", &existing);
        let concept = Concept {
            id: Id(new_id()),
            code: code.clone(),
            topic_code: topic.code.clone(),
            title: english.say(&topic.name_key, &[])?,
            description: String::new(),
            decision: String::new(),
            status: "open".to_owned(),
            requirement_ids: Stored(Vec::new()),
        };
        insert_concept(&ctx, &mut change, &brief, &concept, order).await?;
        existing.push(code);
        order += 1;
        items.push(concept);
    }
    let history = if items.is_empty() {
        History::Rows(Vec::new())
    } else {
        row(BRIEF, &brief.id, "concepts_from_catalogue", json!({"count": items.len()}))
    };
    let reply = made(items)?;
    quiet(change, reply, history)
}

struct NewLine {
    kind: String,
    label: String,
    unit: String,
    quantity: Num,
    basis: String,
}

impl Input for NewLine {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["kind_code", "label", "unit", "quantity", "basis"])?;
        Ok(Self {
            kind: fields.get("kind_code", stripped(1, 64))?.required()?,
            label: fields.get("label", stripped(1, 255))?.required()?,
            unit: fields.get("unit", stripped(1, 20))?.required()?,
            quantity: fields.get("quantity", quantity)?.required()?,
            basis: fields.get("basis", stripped(0, 5000))?.or(String::new())?,
        })
    }
}

async fn create_line(ctx: Ctx, _: Principal, new: NewLine, mut change: Change) -> Result<Written, Stop> {
    let (brief, catalogue) = edited(&ctx, &mut change).await?;
    if catalogue.programme_kind(&new.kind).is_none() {
        return Err(Stop::Forward("a kind the catalogue does not have"));
    }
    let sql = "SELECT code FROM oe_engbrief_programme WHERE project_id = $1";
    let (existing, order) = codes(&ctx, &mut change, sql).await?;
    let line = Line {
        id: Id(new_id()),
        code: next_code("PRG", &existing),
        kind_code: new.kind,
        label: new.label,
        unit: new.unit,
        quantity: new.quantity.to_string(),
        basis: new.basis,
    };
    sqlx::query(
        "INSERT INTO oe_engbrief_programme (id, created_at, updated_at, project_id, brief_id, code, kind_code, \
         label, unit, quantity, basis, sort_order) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8::text::numeric, $9, $10 FROM clock_timestamp() t",
    )
    .bind(&line.id.0)
    .bind(ctx.project()?)
    .bind(&brief.id)
    .bind(&line.code)
    .bind(&line.kind_code)
    .bind(&line.label)
    .bind(&line.unit)
    .bind(&line.quantity)
    .bind(&line.basis)
    .bind(order)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let history = row("engineering_brief_programme", &line.id.0, "programme_added", json!({"code": line.code}));
    let reply = Reply::json(&line)?.created();
    quiet(change, reply, history)
}

#[derive(Default)]
struct Values {
    kind: String,
    name: String,
    planned: Option<String>,
    lead_days: i32,
    successor: Option<String>,
    gate: Option<String>,
    permit: Option<String>,
    notes: String,
}

fn days(value: &Value) -> Option<i32> {
    i32::try_from(whole(0, LEAD_DAYS)(value)?).ok()
}

const FIELDS: [&str; 8] =
    ["kind_code", "name", "planned_date", "lead_days", "successor_id", "gate_code", "permit_requirement_id", "notes"];

impl Input for Values {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&FIELDS)?;
        Ok(Self {
            kind: fields.get("kind_code", stripped(1, 64))?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            planned: when(fields.get("planned_date", day)?.optional()),
            lead_days: fields.get("lead_days", days)?.or(0)?,
            successor: fields.get("successor_id", id)?.optional(),
            gate: fields.get("gate_code", stripped(0, 64))?.optional(),
            permit: fields.get("permit_requirement_id", id)?.optional(),
            notes: fields.get("notes", stripped(0, 5000))?.or(String::new())?,
        })
    }
}

/// `_check_milestone`. The state of a permit requirement is the permits module's to tell.
async fn check(
    ctx: &Ctx,
    change: &mut Change,
    catalogue: &Catalogue,
    values: &Values,
    own: Option<&str>,
) -> Result<(), Stop> {
    let kind = catalogue.milestone_kind(&values.kind).ok_or(Stop::Forward("a kind the catalogue does not have"))?;
    if let Some(code) = values.gate.as_deref().filter(|code| !code.is_empty())
        && (!kind.gate || !load::gates(ctx).await?.iter().any(|gate| gate.code == code))
    {
        return Err(Stop::Forward("a gate this milestone cannot stand for"));
    }
    if let Some(successor) = &values.successor {
        let sql = "SELECT EXISTS (SELECT 1 FROM oe_engbrief_milestone WHERE project_id = $1 AND id = $2)";
        let there: bool = sqlx::query_scalar(sql)
            .bind(ctx.project()?)
            .bind(successor)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
        if own == Some(successor.as_str()) || !there {
            return Err(Stop::Forward("a successor it cannot have"));
        }
    }
    if values.permit.is_some() {
        return Err(Stop::Forward("the state of a permit requirement"));
    }
    Ok(())
}

async fn operation_proof(change: &mut Change, brief: &str, day: Option<&str>) -> Result<(), Stop> {
    let sql = "UPDATE oe_engbrief_brief SET operation_proof_date = $2::date, version = version + 1, updated_at = clock_timestamp() \
               WHERE id = $1 AND operation_proof_date IS DISTINCT FROM $2::date";
    sqlx::query(sql).bind(brief).bind(day).execute(change.db()).await.map_err(failed)?;
    Ok(())
}

/// The row is versioned: each flush of a change in Python moves the number by one.
async fn bump(change: &mut Change, brief: &str, by: i32) -> Result<(), Stop> {
    let sql = "UPDATE oe_engbrief_brief SET version = version + $2 WHERE id = $1";
    sqlx::query(sql).bind(brief).bind(by).execute(change.db()).await.map_err(failed)?;
    Ok(())
}

struct Inserted<'a> {
    brief: &'a str,
    code: &'a str,
    values: &'a Values,
    order: i32,
}

async fn insert_milestone(ctx: &Ctx, change: &mut Change, new: Inserted<'_>) -> Result<String, Stop> {
    let milestone = new_id();
    sqlx::query(
        "INSERT INTO oe_engbrief_milestone (id, created_at, updated_at, project_id, brief_id, code, kind_code, name, \
         planned_date, lead_days, successor_id, gate_code, permit_requirement_id, notes, sort_order) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::date, $8, $9, $10, $11, $12, $13 FROM clock_timestamp() t",
    )
    .bind(&milestone)
    .bind(ctx.project()?)
    .bind(new.brief)
    .bind(new.code)
    .bind(&new.values.kind)
    .bind(&new.values.name)
    .bind(&new.values.planned)
    .bind(new.values.lead_days)
    .bind(&new.values.successor)
    .bind(&new.values.gate)
    .bind(&new.values.permit)
    .bind(&new.values.notes)
    .bind(new.order)
    .execute(change.db())
    .await
    .map_err(failed)?;
    Ok(milestone)
}

const MILESTONE_CODES: &str = "SELECT code FROM oe_engbrief_milestone WHERE project_id = $1";

async fn view_of(ctx: &Ctx, change: &mut Change, id: &str) -> Result<Value, Stop> {
    let brief = load::required(ctx, change.db(), false).await?;
    let found = views::milestone_views(ctx, change.db(), &brief, Some(&[id.to_owned()])).await?;
    found.into_iter().next().ok_or(Stop::Forward("a milestone that is gone"))
}

async fn create_milestone(ctx: Ctx, _: Principal, mut new: Values, mut change: Change) -> Result<Written, Stop> {
    let (brief, catalogue) = edited(&ctx, &mut change).await?;
    check(&ctx, &mut change, &catalogue, &new, None).await?;
    let (existing, order) = codes(&ctx, &mut change, MILESTONE_CODES).await?;
    if Some(new.kind.as_str()) == catalogue.anchor_kind() {
        let sql = "SELECT EXISTS (SELECT 1 FROM oe_engbrief_milestone WHERE project_id = $1 AND kind_code = $2)";
        let there: bool = sqlx::query_scalar(sql)
            .bind(ctx.project()?)
            .bind(&new.kind)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
        if there {
            return Err(Stop::Forward("a second anchor"));
        }
        new.planned = new.planned.or_else(|| brief.operation_proof_date.clone());
        operation_proof(&mut change, &brief.id, new.planned.as_deref()).await?;
    }
    let code = next_code("MS", &existing);
    let inserted = Inserted { brief: &brief.id, code: &code, values: &new, order };
    let milestone = insert_milestone(&ctx, &mut change, inserted).await?;
    let history = row(MILESTONE, &milestone, "milestone_added", json!({"code": code}));
    let reply = Reply::json(&view_of(&ctx, &mut change, &milestone).await?)?.created();
    quiet(change, reply, history)
}

struct Patched {
    kind: Option<String>,
    name: Option<String>,
    planned: Option<Option<String>>,
    lead_days: Option<i32>,
    successor: Option<Option<String>>,
    gate: Option<Option<String>>,
    permit: Option<Option<String>>,
    notes: Option<String>,
}

impl Input for Patched {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&FIELDS)?;
        Ok(Self {
            kind: kept(fields, "kind_code", stripped(1, 64))?,
            name: kept(fields, "name", stripped(1, 255))?,
            planned: fields.get("planned_date", day)?.sent().map(when),
            lead_days: kept(fields, "lead_days", days)?,
            successor: fields.get("successor_id", id)?.sent(),
            gate: fields.get("gate_code", stripped(0, 64))?.sent(),
            permit: fields.get("permit_requirement_id", id)?.sent(),
            notes: kept(fields, "notes", stripped(0, 5000))?,
        })
    }
}

#[derive(FromRow)]
struct Held {
    kind_code: String,
    name: String,
    planned_date: Option<String>,
    lead_days: i32,
    successor_id: Option<String>,
    gate_code: Option<String>,
    permit_requirement_id: Option<String>,
    notes: String,
}

async fn update_milestone(ctx: Ctx, _: Principal, new: Patched, mut change: Change) -> Result<Written, Stop> {
    let (brief, catalogue) = edited(&ctx, &mut change).await?;
    let row_id = ctx.id("milestone_id")?;
    let sql = "SELECT kind_code, name, planned_date::text AS planned_date, lead_days, successor_id, gate_code, \
               permit_requirement_id, notes FROM oe_engbrief_milestone \
               WHERE project_id = $1 AND id = $2 FOR UPDATE";
    let held: Option<Held> =
        sqlx::query_as(sql).bind(ctx.project()?).bind(row_id).fetch_optional(change.db()).await.map_err(failed)?;
    let held = held.ok_or(Stop::Forward("no such milestone"))?;
    let dated = new.planned.is_some();
    let merged = Values {
        kind: new.kind.unwrap_or_else(|| held.kind_code.clone()),
        name: new.name.unwrap_or_else(|| held.name.clone()),
        planned: new.planned.unwrap_or_else(|| held.planned_date.clone()),
        lead_days: new.lead_days.unwrap_or(held.lead_days),
        successor: new.successor.unwrap_or_else(|| held.successor_id.clone()),
        gate: new.gate.unwrap_or_else(|| held.gate_code.clone()),
        permit: new.permit.unwrap_or_else(|| held.permit_requirement_id.clone()),
        notes: new.notes.unwrap_or_else(|| held.notes.clone()),
    };
    check(&ctx, &mut change, &catalogue, &merged, Some(row_id)).await?;
    let anchor = catalogue.anchor_kind();
    if merged.kind != held.kind_code && Some(held.kind_code.as_str()) == anchor {
        return Err(Stop::Forward("the anchor keeps its kind"));
    }
    let mut update = Update::new("oe_engbrief_milestone");
    update.set("kind_code", &held.kind_code, merged.kind.clone());
    update.set("name", &held.name, merged.name);
    if merged.planned != held.planned_date {
        update.put("planned_date", merged.planned.clone(), "::date");
    }
    update.set("lead_days", &held.lead_days, merged.lead_days);
    update.set("successor_id", &held.successor_id, merged.successor);
    update.set("gate_code", &held.gate_code, merged.gate);
    update.set("notes", &held.notes, merged.notes);
    update.run(row_id, change.db()).await?;
    if dated && Some(merged.kind.as_str()) == anchor {
        operation_proof(&mut change, &brief.id, merged.planned.as_deref()).await?;
    }
    let rows = load::milestones(&ctx, change.db()).await?;
    if !rules::cycles(&load::ruled(&rows)?).is_empty() {
        return Err(Stop::Forward("a chain that comes back on itself"));
    }
    let reply = Reply::json(&view_of(&ctx, &mut change, row_id).await?)?;
    let history = row(MILESTONE, row_id, "milestone_updated", Value::Null);
    quiet(change, reply, history)
}

struct Apply(bool);

impl Input for Apply {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["apply"])?;
        Ok(Self(fields.get("apply", flag)?.or(false)?))
    }
}

async fn backplan(ctx: Ctx, _: Principal, new: Apply, mut change: Change) -> Result<Written, Stop> {
    let brief = load::required(&ctx, change.db(), false).await?;
    let catalogue = load::catalogue(&ctx, &brief)?;
    let rows = load::milestones(&ctx, change.db()).await?;
    let (changes, unreached) = rules::backplan(&load::ruled(&rows)?, catalogue.anchor_kind(), catalogue.gate_kind())?;
    let mut history = History::Rows(Vec::new());
    if new.0 {
        open(&ctx, &mut change).await?;
        for moved in changes.iter().filter(|moved| moved.changed) {
            let mut update = Update::new("oe_engbrief_milestone");
            update.put("planned_date", moved.to.as_str(), "::date");
            update.run(&moved.id, change.db()).await?;
        }
        let moved = changes.iter().filter(|moved| moved.changed).count();
        history = row(BRIEF, &brief.id, "schedule_backplanned", json!({"moved": moved}));
    }
    let reply = Reply::json(&json!({"applied": new.0, "changes": changes, "unreached": unreached}))?;
    quiet(change, reply, history)
}

async fn from_gates(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let (brief, catalogue) = edited(&ctx, &mut change).await?;
    let kind = catalogue.gate_kind().ok_or(Stop::Forward("a catalogue without a kind for gates"))?;
    let sql = "SELECT gate_code FROM oe_engbrief_milestone WHERE project_id = $1 AND gate_code <> ''";
    let bound: Vec<String> =
        sqlx::query_scalar(sql).bind(ctx.project()?).fetch_all(change.db()).await.map_err(failed)?;
    let (mut existing, mut order) = codes(&ctx, &mut change, MILESTONE_CODES).await?;
    let prefix = ctx.texts(MESSAGES)?.say("engineering_brief.gate_milestone_prefix", &[])?;
    let mut ids = Vec::new();
    let mut gates = load::gates(&ctx).await?;
    gates.retain(|gate| !bound.contains(&gate.code));
    for gate in gates {
        let written = match &gate.label.text {
            None => None,
            Some(texts) => {
                let own = texts.get(ctx.language).or_else(|| texts.get("en"));
                let found = own.and_then(Value::as_str).filter(|text| !text.is_empty());
                Some(found.ok_or(Stop::Forward("a gate without a name in this language or English"))?)
            }
        };
        let name = written.map_or_else(|| gate.code.replace('_', " "), str::to_owned);
        let name =
            if name.starts_with(&prefix) { name } else { oe_core::text::py_strip(&format!("{prefix} {name}")).into() };
        let values = Values {
            kind: kind.to_owned(),
            name,
            planned: when(gate.target_date),
            gate: Some(gate.code),
            ..Values::default()
        };
        let code = next_code("MS", &existing);
        let inserted = Inserted { brief: &brief.id, code: &code, values: &values, order };
        ids.push(insert_milestone(&ctx, &mut change, inserted).await?);
        existing.push(code);
        order += 1;
    }
    let history = row(BRIEF, &brief.id, "milestones_from_gates", json!({"count": ids.len()}));
    let items = views::milestone_views(&ctx, change.db(), &brief, Some(&ids)).await?;
    let reply = made(items)?;
    quiet(change, reply, history)
}

struct Templates(Option<Vec<String>>);

impl Input for Templates {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["codes"])?;
        let text = |value: &Value| value.as_str().map(|text| text.trim().to_owned());
        Ok(Self(fields.get("codes", list(0, 100, text))?.optional()))
    }
}

async fn from_catalogue(ctx: Ctx, _: Principal, new: Templates, mut change: Change) -> Result<Written, Stop> {
    let (brief, catalogue) = edited(&ctx, &mut change).await?;
    let proof = load::date(brief.operation_proof_date.as_deref())?
        .ok_or_else(|| views::refuse(&ctx, StatusCode::UNPROCESSABLE_ENTITY, "operation_proof_missing", Vec::new()))?;
    let all = &catalogue.milestone_templates;
    if new.0.iter().flatten().any(|code| !all.iter().any(|template| template.code == *code)) {
        return Err(Stop::Forward("a template the catalogue does not have"));
    }
    let mut pending: Vec<&rules::Template> =
        all.iter().filter(|one| new.0.as_ref().is_none_or(|codes| codes.contains(&one.code))).collect();
    // Successors first, so that a successor exists before what leads to it.
    let mut order: Vec<&rules::Template> = Vec::new();
    let mut placed: HashSet<&str> = HashSet::new();
    let mut guard = pending.len() + 1;
    while !pending.is_empty() && guard > 0 {
        guard -= 1;
        for one in pending.clone() {
            let waits = one
                .successor
                .as_deref()
                .is_some_and(|next| !placed.contains(next) && pending.iter().any(|other| other.code == next));
            if !waits {
                order.push(one);
                placed.insert(&one.code);
                pending.retain(|other| other.code != one.code);
            }
        }
    }
    let existing = load::milestones(&ctx, change.db()).await?;
    // Code to id and planned day.
    let mut by_code: Vec<(String, String, Option<Date>)> = Vec::new();
    for one in &existing {
        by_code.push((one.code.clone(), one.id.clone(), load::date(one.planned_date.as_deref())?));
    }
    let mut next = i32::try_from(existing.len()).map_err(|_| Stop::Forward("too many rows"))?;
    let have: HashSet<&str> = existing.iter().map(|one| one.kind_code.as_str()).collect();
    let anchor = catalogue.anchor_kind();
    let english = ctx.texts_in(MESSAGES, "en")?;
    let mut ids = Vec::new();
    for template in order {
        let code = format!("T-{}", template.code);
        let is_anchor = Some(template.kind.as_str()) == anchor;
        if by_code.iter().any(|one| one.0 == code) || (is_anchor && have.contains(template.kind.as_str())) {
            continue;
        }
        if template.labels.is_some() {
            return Err(Stop::Forward("a template that carries its own names"));
        }
        let successor = template.successor.as_ref().and_then(|successor| {
            let wanted = format!("T-{successor}");
            by_code.iter().find(|one| one.0 == wanted)
        });
        let planned = match successor.and_then(|one| one.2) {
            _ if is_anchor => Some(proof),
            Some(then) => Some(rules::earlier(then, template.lead_days)?),
            None => None,
        };
        let values = Values {
            kind: template.kind.clone(),
            name: english.say(&template.name_key, &[])?,
            planned: when(planned),
            lead_days: template.lead_days,
            successor: successor.map(|one| one.1.clone()),
            ..Values::default()
        };
        let inserted = Inserted { brief: &brief.id, code: &code, values: &values, order: next };
        let milestone = insert_milestone(&ctx, &mut change, inserted).await?;
        by_code.push((code, milestone.clone(), planned));
        ids.push(milestone);
        next += 1;
    }
    let history = row(BRIEF, &brief.id, "milestones_from_catalogue", json!({"count": ids.len()}));
    let items = views::milestone_views(&ctx, change.db(), &brief, Some(&ids)).await?;
    let reply = made(items)?;
    quiet(change, reply, history)
}

struct Header {
    title: Option<String>,
    summary: Option<String>,
    proof: Option<Option<String>>,
}

impl Input for Header {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["title", "summary", "operation_proof_date"])?;
        Ok(Self {
            title: kept(fields, "title", stripped(0, 255))?,
            summary: kept(fields, "summary", stripped(0, 20_000))?,
            proof: fields.get("operation_proof_date", day)?.sent().map(when),
        })
    }
}

async fn patch_brief(ctx: Ctx, user: Principal, new: Header, mut change: Change) -> Result<Written, Stop> {
    let brief = load::required(&ctx, change.db(), true).await?;
    let title = new.title.filter(|title| *title != brief.title);
    let summary = new.summary.filter(|summary| *summary != brief.summary);
    let proof = new.proof.filter(|proof| *proof != brief.operation_proof_date);
    let mut history = History::Rows(Vec::new());
    if title.is_some() || summary.is_some() || proof.is_some() {
        open(&ctx, &mut change).await?;
        let mut told = Map::new();
        let mut update = Update::new("oe_engbrief_brief");
        if let Some(title) = title {
            told.insert("title".to_owned(), Value::from(title.clone()));
            update.put("title", title, "");
        }
        if let Some(summary) = summary {
            update.put("summary", summary, "");
        }
        if let Some(proof) = &proof {
            told.insert("operation_proof_date".to_owned(), Value::from(proof.clone()));
            update.put("operation_proof_date", proof.clone(), "::date");
        }
        update.run(&brief.id, change.db()).await?;
        bump(&mut change, &brief.id, 1).await?;
        if let Some(proof) = proof {
            let catalogue = load::catalogue(&ctx, &brief)?;
            let sql = "UPDATE oe_engbrief_milestone SET planned_date = $3::date, updated_at = clock_timestamp() \
                       WHERE project_id = $1 AND kind_code = $2 AND planned_date IS DISTINCT FROM $3::date";
            sqlx::query(sql)
                .bind(ctx.project()?)
                .bind(catalogue.anchor_kind())
                .bind(proof)
                .execute(change.db())
                .await
                .map_err(failed)?;
        }
        history = row(BRIEF, &brief.id, "brief_updated", Value::Object(told));
    }
    let reply = Reply::json(&views::brief_view(&ctx, &user, change.db(), false).await?)?;
    quiet(change, reply, history)
}

/// The move of the brief to another state, as the state machine logs it, and the act itself.
fn moved(ctx: &Ctx, brief: &Brief, to: &str, description: &str, action: &'static str) -> Result<History, Stop> {
    let mut metadata = Map::new();
    metadata.insert("transition_description".to_owned(), Value::from(description));
    metadata.insert("project_id".to_owned(), Value::from(ctx.project()?));
    let state = History::Moved {
        row: Activity {
            entity_type: BRIEF,
            entity_id: brief.id.clone(),
            action: "status_changed",
            module: None,
            metadata,
        },
        from: brief.status.clone(),
        to: to.to_owned(),
    };
    Ok(History::Several(vec![state, row(BRIEF, &brief.id, action, Value::Null)]))
}

async fn submit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let brief = load::required(&ctx, change.db(), true).await?;
    let document = views::frame_document(&ctx, change.db()).await?;
    let gates = !load::gates(&ctx).await?.is_empty();
    if let Some(code) = views::action_refusal("submit", &brief.status, document.is_some(), gates) {
        return Err(views::refuse(&ctx, StatusCode::CONFLICT, code, Vec::new()));
    }
    let loaded = load::inputs(&ctx, change.db(), &brief).await?;
    let mut missing = rules::findings(&loaded.catalogue, &loaded.inputs)?;
    missing.retain(|one| one.severity == "error");
    if let Some(first) = missing.first() {
        let violations = missing.iter().map(serde_json::to_value).collect::<Result<Vec<_>, _>>();
        let violations = violations.map_err(|_| Stop::Forward("a finding Rust cannot write"))?;
        return Err(views::refuse(&ctx, StatusCode::UNPROCESSABLE_ENTITY, first.code, violations));
    }
    let description = if brief.status == "draft" { "brief submitted" } else { "revision submitted" };
    let history = moved(&ctx, &brief, "in_review", description, "brief_submitted")?;
    let mut update = Update::new("oe_engbrief_brief");
    update.put("status", "in_review", "");
    update.put("governance_document_id", document.map(|(id, _)| id), "");
    update.put("submitted_by", user.id.as_str(), "");
    let now = change.now().await?;
    update.put("submitted_at", now, "::text::timestamptz");
    update.run(&brief.id, change.db()).await?;
    // The move and the signature are two flushes.
    bump(&mut change, &brief.id, 2).await?;
    let reply = Reply::json(&views::brief_view(&ctx, &user, change.db(), true).await?)?;
    let event = Event {
        name: "engineering_brief.brief.submitted",
        source_module: NAME,
        object: format!("engineering_brief:{}", brief.id),
        data: json!({"project_id": ctx.project()?, "brief_id": brief.id}),
    };
    Ok(change.done(reply, history, Events::Send(vec![event])))
}

async fn send_back(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let brief = load::required(&ctx, change.db(), true).await?;
    if brief.status != "in_review" {
        return Err(views::refuse(&ctx, StatusCode::CONFLICT, "brief_not_in_review", Vec::new()));
    }
    let history = moved(&ctx, &brief, "draft", "brief returned", "brief_returned")?;
    let mut update = Update::new("oe_engbrief_brief");
    update.put("status", "draft", "");
    update.run(&brief.id, change.db()).await?;
    bump(&mut change, &brief.id, 1).await?;
    let reply = Reply::json(&views::brief_view(&ctx, &user, change.db(), true).await?)?;
    quiet(change, reply, history)
}

/// A concept item must not keep answering a requirement that is gone.
async fn delete_requirement(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let set = open(&ctx, &mut change).await?.ok_or(Stop::Forward("a brief without a set of requirements"))?;
    let requirement = ctx.id("requirement_id")?;
    let sql = "DELETE FROM oe_requirements_item WHERE requirement_set_id = $1 AND id = $2";
    let gone = sqlx::query(sql).bind(&set).bind(requirement).execute(change.db()).await.map_err(failed)?;
    if gone.rows_affected() == 0 {
        return Err(Stop::Forward("a requirement that is not of the brief"));
    }
    let sql = "SELECT id, COALESCE(NULLIF(requirement_ids::text, 'null'), '[]') \
                 FROM oe_engbrief_concept WHERE project_id = $1 FOR UPDATE";
    let items: Vec<(String, Stored<Vec<String>>)> =
        sqlx::query_as(sql).bind(ctx.project()?).fetch_all(change.db()).await.map_err(failed)?;
    for (item, Stored(mut answered)) in items {
        if answered.iter().any(|one| one == requirement) {
            answered.retain(|one| one != requirement);
            let mut update = Update::new("oe_engbrief_concept");
            update.put("requirement_ids", oe_core::json::dumps(&Value::from(answered)), "::text::json");
            update.run(&item, change.db()).await?;
        }
    }
    let history = row("engineering_brief_requirement", requirement, "requirement_deleted", Value::Null);
    let event = Event {
        name: "requirements.requirement.deleted",
        source_module: "oe_requirements",
        object: format!("requirement:{requirement}"),
        data: json!({"requirement_id": requirement, "requirement_set_id": set}),
    };
    Ok(change.done(Reply::empty(), history, Events::Send(vec![event])))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_next_code_follows_the_highest() {
        let codes = ["MS-002", "MS-010", "T-end", "MS-x"].map(str::to_owned);
        assert_eq!(next_code("MS", &codes), "MS-011");
        assert_eq!(next_code("PRG", &codes), "PRG-001");
    }
}
