//! Clause templates: written, forked from a standard form, versioned, published and archived.
//! Every refusal is left to Python.

use std::{collections::BTreeSet, sync::Arc};

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{flag, list, stripped, whole},
    new_id,
    stored::{Id, Record, Stored, failed},
};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::write::{MISSING, choice, put, stored};

const TEMPLATES: &str = "oe_contracts_template";
const RISKS: [&str; 4] = ["none", "low", "medium", "high"];
/// A text column without a limit; a longer text goes to Python.
const LONG: usize = 1_000_000;

pub(crate) fn add(module: Module) -> Module {
    let author = || Access::Permission("contracts.author_template");
    let publisher = || Access::NoProject {
        permission: Some("contracts.publish_template"),
        reason: "the templates belong to no project",
    };
    module
        .write_body(
            "create_clause_template",
            Method::POST,
            "/api/v1/contracts/contract-templates/",
            author(),
            State::On,
            create_clause_template,
        )
        .write_body(
            "fork_clause_template",
            Method::POST,
            "/api/v1/contracts/contract-templates/{template_code}/fork",
            Access::NoProject {
                permission: Some("contracts.author_template"),
                reason: "the templates belong to no project",
            },
            State::On,
            fork_clause_template,
        )
        .write(
            "open_next_clause_template_version",
            Method::POST,
            "/api/v1/contracts/contract-templates/{template_code}/versions",
            Access::NoProject {
                permission: Some("contracts.author_template"),
                reason: "the templates belong to no project",
            },
            State::On,
            open_next_clause_template_version,
        )
        .write_body(
            "update_clause_template",
            Method::PATCH,
            "/api/v1/contracts/contract-templates/{template_code}/versions/{version}",
            Access::NoProject {
                permission: Some("contracts.author_template"),
                reason: "the templates belong to no project",
            },
            State::On,
            update_clause_template,
        )
        .write_body(
            "set_clause_template_clauses",
            Method::PUT,
            "/api/v1/contracts/contract-templates/{template_code}/versions/{version}/clauses",
            Access::NoProject {
                permission: Some("contracts.author_template"),
                reason: "the templates belong to no project",
            },
            State::On,
            set_clause_template_clauses,
        )
        .write(
            "publish_clause_template",
            Method::POST,
            "/api/v1/contracts/contract-templates/{template_code}/versions/{version}/publish",
            publisher(),
            State::On,
            publish_clause_template,
        )
        .write(
            "archive_clause_template_version",
            Method::POST,
            "/api/v1/contracts/contract-templates/{template_code}/versions/{version}/archive",
            publisher(),
            State::On,
            archive_clause_template_version,
        )
}

/// A standard form as Python ships it. Its clauses are pairs of number and title.
#[derive(Deserialize)]
struct Form {
    code: String,
    name: String,
    family: String,
    retention_release_event: String,
    clauses: Vec<(String, String)>,
}

fn forms(ctx: &Ctx) -> Result<Arc<Vec<Form>>, Stop> {
    ctx.registry("tables/contract_templates.json")
}

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    code: String,
    version: i32,
    lineage_id: Id,
    name: String,
    family: String,
    description: String,
    retention_release_event: String,
    status: String,
    published_at: Option<String>,
    published_by: Option<String>,
    derived_from_builtin: Option<String>,
    metadata: Stored<Record>,
}

macro_rules! templates {
    ($rest:literal) => {
        concat!(
            "SELECT id, code, version, lineage_id, name, family, description, retention_release_event, status, \
             published_at, published_by, derived_from_builtin, metadata::text AS metadata \
             FROM oe_contracts_template WHERE ",
            $rest
        )
    };
}

#[derive(Serialize, sqlx::FromRow)]
struct Clause {
    id: Id,
    number: String,
    title: String,
    body: String,
    sort_order: i32,
    risk_level: String,
    risk_note: String,
    is_optional: bool,
}

#[derive(Serialize)]
struct Template {
    id: Id,
    code: String,
    version: i32,
    lineage_id: Id,
    name: String,
    family: String,
    description: String,
    retention_release_event: &'static str,
    status: String,
    published_at: Option<String>,
    published_by: Option<String>,
    derived_from_builtin: Option<String>,
    source: &'static str,
    editable: bool,
    metadata: Record,
    clauses: Vec<Clause>,
    clause_count: usize,
}

/// `canonical_release_event` of the words in use. Any other spelling is left to Python.
fn canonical(event: &str) -> Option<&'static str> {
    Some(match event {
        "substantial_completion" | "practical_completion" | "handover" | "taking_over" | "completion" => {
            "substantial_completion"
        }
        "final_completion" | "final_account" | "punch_list_complete" => "final_completion",
        "defects_period_end" | "performance_certificate" | "defects_liability_end" => "defects_period_end",
        _ => return None,
    })
}

fn event(value: &Value) -> Option<String> {
    value.as_str().and_then(canonical).map(str::to_owned)
}

/// The text of `isoformat()` in UTC, as an answer writes it.
fn answered(kept: &str) -> Result<String, Stop> {
    let other = || Stop::Forward("a moment in another spelling");
    let clock = kept.strip_suffix("+00:00").ok_or_else(other)?;
    let shaped = |text: &str, pattern: &str| {
        text.len() == pattern.len()
            && text.bytes().zip(pattern.bytes()).all(|(b, p)| if p == b'0' { b.is_ascii_digit() } else { b == p })
    };
    let (seconds, part) = clock.split_once('.').map_or((clock, None), |(seconds, part)| (seconds, Some(part)));
    let fraction = part.is_none_or(|part| shaped(part, "000000") && part != "000000");
    if shaped(seconds, "0000-00-00T00:00:00") && fraction { Ok(format!("{clock}Z")) } else { Err(other()) }
}

impl Template {
    fn of(row: Row, clauses: Vec<Clause>) -> Result<Self, Stop> {
        Ok(Self {
            id: row.id,
            code: row.code,
            version: row.version,
            lineage_id: row.lineage_id,
            name: row.name,
            family: row.family,
            description: row.description,
            retention_release_event: canonical(&row.retention_release_event)
                .ok_or(Stop::Forward("a release event in another spelling"))?,
            editable: row.status == "draft",
            status: row.status,
            published_at: row.published_at.as_deref().map(answered).transpose()?,
            published_by: row.published_by,
            derived_from_builtin: row.derived_from_builtin,
            source: "authored",
            metadata: row.metadata.0,
            clause_count: clauses.len(),
            clauses,
        })
    }
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python logs no activity for a clause template");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

/// The template as it is stored now, with the clauses in the order given.
async fn answer(change: &mut Change, id: &str, clauses: Vec<Clause>) -> Result<Reply, Stop> {
    let row: Row = stored(change, templates!("id = $1"), id).await?;
    Reply::json(&Template::of(row, clauses)?)
}

async fn clauses_of(change: &mut Change, template: &str) -> Result<Vec<Clause>, Stop> {
    sqlx::query_as(
        "SELECT id, number, title, body, sort_order, risk_level, risk_note, is_optional \
         FROM oe_contracts_template_clause WHERE template_id = $1 ORDER BY sort_order, number",
    )
    .bind(template)
    .fetch_all(change.db())
    .await
    .map_err(failed)
}

/// The version in the path, locked.
async fn version(ctx: &Ctx, change: &mut Change) -> Result<Row, Stop> {
    let written = ctx.word("version")?;
    // Python's `int` also reads a sign, spaces and other digits.
    let plain = !written.is_empty() && written.bytes().all(|b| b.is_ascii_digit());
    let number: i32 = written.parse().ok().filter(|_| plain).ok_or(Stop::Forward("a version written another way"))?;
    let row: Option<Row> = sqlx::query_as(templates!("code = $1 AND version = $2 FOR UPDATE"))
        .bind(ctx.word("template_code")?)
        .bind(number)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    row.ok_or(MISSING)
}

async fn draft(ctx: &Ctx, change: &mut Change) -> Result<Row, Stop> {
    let row = version(ctx, change).await?;
    if row.status == "draft" { Ok(row) } else { Err(MISSING) }
}

/// A clause as it is sent. The place is that in the list when none is given.
struct Sent {
    number: String,
    title: String,
    body: String,
    order: Option<i32>,
    risk: String,
    note: String,
    optional: bool,
}

fn clause(value: &Value) -> Option<Sent> {
    let fields = Fields::of(value)?;
    let read = || -> Result<Sent, Stop> {
        let order = |value: &Value| whole(0, i64::from(i32::MAX))(value).and_then(|at| i32::try_from(at).ok());
        Ok(Sent {
            number: fields.get("number", stripped(1, 40))?.required()?,
            title: fields.get("title", stripped(0, 500))?.or(String::new())?,
            body: fields.get("body", stripped(0, LONG))?.or(String::new())?,
            order: fields.get("sort_order", order)?.optional(),
            risk: fields.get("risk_level", choice(&RISKS))?.or("none".into())?,
            note: fields.get("risk_note", stripped(0, LONG))?.or(String::new())?,
            optional: fields.get("is_optional", flag)?.or(false)?,
        })
    };
    read().ok()
}

fn sent_clauses(fields: &Fields) -> Result<Vec<Sent>, Stop> {
    fields.get("clauses", list(0, 2000, clause))?.or(Vec::new())
}

fn placed(sent: Vec<Sent>) -> Result<Vec<Clause>, Stop> {
    let mut seen = BTreeSet::new();
    if !sent.iter().all(|clause| seen.insert(clause.number.clone())) {
        return Err(MISSING);
    }
    let rows = (0..).zip(sent).map(|(at, clause)| Clause {
        id: Id(new_id()),
        number: clause.number,
        title: clause.title,
        body: clause.body,
        sort_order: clause.order.unwrap_or(at),
        risk_level: clause.risk,
        risk_note: clause.note,
        is_optional: clause.optional,
    });
    Ok(rows.collect())
}

/// Write the clauses of a version and give them back in their order.
async fn write_clauses(change: &mut Change, template: &str, mut rows: Vec<Clause>) -> Result<Vec<Clause>, Stop> {
    for clause in &rows {
        sqlx::query(
            "INSERT INTO oe_contracts_template_clause (id, created_at, updated_at, template_id, number, title, body, \
             sort_order, risk_level, risk_note, is_optional) \
             SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9 FROM clock_timestamp() t",
        )
        .bind(&clause.id.0)
        .bind(template)
        .bind(&clause.number)
        .bind(&clause.title)
        .bind(&clause.body)
        .bind(clause.sort_order)
        .bind(&clause.risk_level)
        .bind(&clause.risk_note)
        .bind(clause.is_optional)
        .execute(change.db())
        .await?;
    }
    rows.sort_by(|a, b| (a.sort_order, &a.number).cmp(&(b.sort_order, &b.number)));
    Ok(rows)
}

struct Head {
    id: String,
    code: String,
    version: i32,
    lineage: String,
    name: String,
    family: String,
    description: String,
    event: String,
    derived_from: Option<String>,
}

async fn open(mut change: Change, user: &Principal, head: Head, clauses: Vec<Clause>) -> Result<Written, Stop> {
    sqlx::query(
        "INSERT INTO oe_contracts_template (id, created_at, updated_at, code, version, lineage_id, name, family, \
         description, retention_release_event, status, derived_from_builtin, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, 'draft', $9, $10, '{}'::json FROM clock_timestamp() t",
    )
    .bind(&head.id)
    .bind(&head.code)
    .bind(head.version)
    .bind(&head.lineage)
    .bind(&head.name)
    .bind(&head.family)
    .bind(&head.description)
    .bind(&head.event)
    .bind(&head.derived_from)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let clauses = write_clauses(&mut change, &head.id, clauses).await?;
    let reply = answer(&mut change, &head.id, clauses).await?.created();
    Ok(done(change, reply))
}

/// Neither a standard form nor another template goes by this code.
async fn free(ctx: &Ctx, change: &mut Change, code: &str) -> Result<(), Stop> {
    let taken: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_contracts_template WHERE code = $1)")
        .bind(code)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    if taken || forms(ctx)?.iter().any(|form| form.code == code) { Err(MISSING) } else { Ok(()) }
}

pub struct New {
    code: String,
    name: String,
    family: String,
    description: String,
    event: String,
    clauses: Vec<Sent>,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", stripped(1, 80))?.required()?,
            name: fields.get("name", stripped(1, 500))?.required()?,
            family: fields.get("family", stripped(0, 40))?.or(String::new())?,
            description: fields.get("description", stripped(0, LONG))?.or(String::new())?,
            event: fields.get("retention_release_event", event)?.or("substantial_completion".into())?,
            clauses: sent_clauses(fields)?,
        })
    }
}

async fn create_clause_template(ctx: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    free(&ctx, &mut change, &new.code).await?;
    let id = new_id();
    let head = Head {
        lineage: id.clone(),
        id,
        code: new.code,
        version: 1,
        name: new.name,
        family: new.family,
        description: new.description,
        event: new.event,
        derived_from: None,
    };
    open(change, &user, head, placed(new.clauses)?).await
}

pub struct Fork {
    code: String,
    name: Option<String>,
}

impl Input for Fork {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("new_code", stripped(1, 80))?.required()?,
            name: fields.get("new_name", stripped(0, 500))?.optional().filter(|name| !name.is_empty()),
        })
    }
}

async fn fork_clause_template(ctx: Ctx, user: Principal, sent: Fork, mut change: Change) -> Result<Written, Stop> {
    let forms = forms(&ctx)?;
    let code = ctx.word("template_code")?;
    let form = forms.iter().find(|form| form.code == code).ok_or(MISSING)?;
    free(&ctx, &mut change, &sent.code).await?;
    let id = new_id();
    let head = Head {
        lineage: id.clone(),
        id,
        code: sent.code,
        version: 1,
        name: sent.name.unwrap_or_else(|| format!("{} (adapted)", form.name)),
        family: form.family.clone(),
        description: String::new(),
        event: form.retention_release_event.clone(),
        derived_from: Some(form.code.clone()),
    };
    let clauses = form.clauses.iter().map(|(number, title)| Sent {
        number: number.trim().to_owned(),
        title: title.clone(),
        body: String::new(),
        order: None,
        risk: "none".into(),
        note: String::new(),
        optional: false,
    });
    open(change, &user, head, placed(clauses.collect())?).await
}

async fn open_next_clause_template_version(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let versions: Vec<Row> = sqlx::query_as(templates!("code = $1 ORDER BY version DESC FOR UPDATE"))
        .bind(ctx.word("template_code")?)
        .fetch_all(change.db())
        .await
        .map_err(failed)?;
    if versions.iter().any(|row| row.status == "draft") {
        return Err(MISSING);
    }
    let latest = versions.first().ok_or(MISSING)?;
    let next = latest.version.checked_add(1).ok_or(Stop::Forward("no version after this one"))?;
    // The published version is the source, or the newest one once all are archived.
    let source = versions.iter().find(|row| row.status == "published").unwrap_or(latest);
    let mut clauses = clauses_of(&mut change, &source.id.0).await?;
    for clause in &mut clauses {
        clause.id = Id(new_id());
    }
    let head = Head {
        id: new_id(),
        code: source.code.clone(),
        version: next,
        lineage: source.lineage_id.0.clone(),
        name: source.name.clone(),
        family: source.family.clone(),
        description: source.description.clone(),
        event: source.retention_release_event.clone(),
        derived_from: source.derived_from_builtin.clone(),
    };
    open(change, &user, head, clauses).await
}

pub struct Edit {
    name: Option<String>,
    family: Option<String>,
    description: Option<String>,
    event: Option<String>,
}

impl Input for Edit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 500))?.optional(),
            family: fields.get("family", stripped(0, 40))?.optional(),
            description: fields.get("description", stripped(0, LONG))?.optional(),
            event: fields.get("retention_release_event", event)?.optional(),
        })
    }
}

async fn update_clause_template(ctx: Ctx, _: Principal, sent: Edit, mut change: Change) -> Result<Written, Stop> {
    let row = draft(&ctx, &mut change).await?;
    let mut update = Update::new(TEMPLATES);
    put(&mut update, "name", sent.name, "");
    put(&mut update, "family", sent.family, "");
    put(&mut update, "description", sent.description, "");
    put(&mut update, "retention_release_event", sent.event, "");
    update.run(&row.id.0, change.db()).await?;
    let clauses = clauses_of(&mut change, &row.id.0).await?;
    let reply = answer(&mut change, &row.id.0, clauses).await?;
    Ok(done(change, reply))
}

pub struct Clauses(Vec<Sent>);

impl Input for Clauses {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        sent_clauses(fields).map(Self)
    }
}

async fn set_clause_template_clauses(
    ctx: Ctx,
    _: Principal,
    sent: Clauses,
    mut change: Change,
) -> Result<Written, Stop> {
    let row = draft(&ctx, &mut change).await?;
    let rows = placed(sent.0)?;
    sqlx::query("DELETE FROM oe_contracts_template_clause WHERE template_id = $1")
        .bind(&row.id.0)
        .execute(change.db())
        .await?;
    let clauses = write_clauses(&mut change, &row.id.0, rows).await?;
    let reply = answer(&mut change, &row.id.0, clauses).await?;
    Ok(done(change, reply))
}

async fn publish_clause_template(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = draft(&ctx, &mut change).await?;
    let clauses = clauses_of(&mut change, &row.id.0).await?;
    if clauses.is_empty() {
        return Err(MISSING);
    }
    let now = change.now().await?.replace('Z', "+00:00");
    let mut update = Update::new(TEMPLATES);
    put(&mut update, "status", Some("published"), "");
    put(&mut update, "published_at", Some(now), "");
    put(&mut update, "published_by", Some(user.id.clone()), "");
    update.run(&row.id.0, change.db()).await?;
    let reply = answer(&mut change, &row.id.0, clauses).await?;
    Ok(done(change, reply))
}

async fn archive_clause_template_version(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = version(&ctx, &mut change).await?;
    let mut update = Update::new(TEMPLATES);
    put(&mut update, "status", Some("archived"), "");
    update.run(&row.id.0, change.db()).await?;
    let clauses = clauses_of(&mut change, &row.id.0).await?;
    let reply = answer(&mut change, &row.id.0, clauses).await?;
    Ok(done(change, reply))
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::{answered, canonical, clause, placed};

    #[test]
    fn moments_and_events() {
        assert_eq!(answered("2026-05-01T08:09:10.120000+00:00").unwrap(), "2026-05-01T08:09:10.120000Z");
        assert!(answered("2026-05-01T08:09:10").is_err());
        assert_eq!(canonical("completion"), Some("substantial_completion"));
        assert_eq!(canonical(" Handover"), None);
    }

    #[test]
    fn a_number_is_used_once_and_the_place_is_that_in_the_list() {
        let read = |numbers: &[&str]| {
            numbers.iter().map(|number| clause(&json!({"number": number})).unwrap()).collect::<Vec<_>>()
        };
        assert!(placed(read(&["1.1", " 1.1 "])).is_err());
        let rows = placed(read(&["2", "1"])).unwrap();
        assert_eq!(rows.iter().map(|row| row.sort_order).collect::<Vec<_>>(), [0, 1]);
        assert!(clause(&json!({"number": " "})).is_none());
    }
}
