//! Templates of a project are written, changed and removed; a draft report and a line of its logs can be
//! deleted. None of this is in the history or told to anybody.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{flag, id, list, one_of, record, stripped},
    json::dumps,
    new_id, projects,
    stored::{Id, Record, Stored, failed},
};
use serde_json::Value;

use crate::templates::{Template, field, finished, templates};

const TABLE: &str = "oe_fieldreports_template";
pub(crate) const REPORT_TYPES: [&str; 4] = ["daily", "inspection", "safety", "concrete_pour"];

pub(crate) fn done(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("field reports keep no history of this"),
        Events::Silent("nor do they publish an event for it"),
    )
}

/// One field with all its defaults, and with the keys that were sent only. A new template stores the
/// first, a changed one the second.
struct Definition {
    full: Record,
    sent: Record,
}

fn definition(value: &Value) -> Option<Definition> {
    let raw = value.as_object()?;
    let Value::Object(full) = field(raw)? else { return None };
    let mut sent = full.clone();
    sent.retain(|key, _| raw.contains_key(key));
    Some(Definition { full, sent })
}

/// The fields a user writes. The outer `Option` says whether a field was sent, the inner one is its `null`.
pub struct Draft {
    name: Option<Option<String>>,
    description: Option<Option<String>>,
    report_type: Option<Option<String>>,
    fields: Option<Option<Vec<Definition>>>,
    is_active: Option<Option<bool>>,
    metadata: Option<Option<Record>>,
}

impl Input for Draft {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 200))?.sent(),
            description: fields.get("description", stripped(0, 2000))?.sent(),
            report_type: fields.get("report_type", one_of(&REPORT_TYPES))?.sent(),
            fields: fields.get("fields", list(0, 100, definition))?.sent(),
            is_active: fields.get("is_active", flag)?.sent(),
            metadata: fields.get("metadata", record)?.sent(),
        })
    }
}

pub struct New {
    project: String,
    draft: Draft,
}

impl Input for New {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { project: fields.get("project_id", id)?.required()?, draft: Draft::read(ctx, fields)? })
    }
}

/// A `null` where the schema of a new row takes none is refused by Python.
fn given<T>(sent: Option<Option<T>>, default: T) -> Result<T, Stop> {
    sent.map_or(Ok(default), |value| value.ok_or(Stop::Forward("a null Python refuses")))
}

fn text_of(fields: &[Record]) -> String {
    dumps(&Value::Array(fields.iter().cloned().map(Value::Object).collect()))
}

pub async fn create_template(_: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let draft = new.draft;
    let now = change.now().await?;
    let template = Template {
        id: Id(new_id()),
        project_id: Id(new.project),
        name: draft.name.flatten().ok_or(Stop::Forward("a template without a name"))?,
        description: draft.description.flatten(),
        report_type: given(draft.report_type, "daily".into())?,
        fields: Stored(given(draft.fields, Vec::new())?.into_iter().map(|definition| definition.full).collect()),
        is_active: given(draft.is_active, true)?,
        is_builtin: false,
        created_by: Some(user.id),
        metadata: Stored(given(draft.metadata, Record::new())?),
        created_at: now.clone(),
        updated_at: now,
    };
    sqlx::query(
        "INSERT INTO oe_fieldreports_template (id, created_at, updated_at, project_id, name, description, \
         report_type, fields, is_active, created_by, metadata) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7::text::json, $8, $9, \
         $10::text::json)",
    )
    .bind(&template.id.0)
    .bind(&template.created_at)
    .bind(&template.project_id.0)
    .bind(&template.name)
    .bind(&template.description)
    .bind(&template.report_type)
    .bind(text_of(&template.fields.0))
    .bind(template.is_active)
    .bind(&template.created_by)
    .bind(dumps(&Value::Object(template.metadata.0.clone())))
    .execute(change.db())
    .await?;
    let reply = Reply::json(&template)?.created();
    Ok(done(change, reply))
}

/// The template in the path, locked. Python names the built-in ones and translates the unknown ones.
async fn locked(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Template, Stop> {
    let template: Template = sqlx::query_as(templates!("id = $1 AND project_id = $2 FOR UPDATE"))
        .bind(ctx.id("template_id")?)
        .bind(ctx.project()?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or(Stop::Forward("no such template"))?;
    projects::check(&ctx.pool, &template.project_id.0, user, Rule::Shared).await?;
    Ok(template)
}

pub async fn update_template(ctx: Ctx, user: Principal, draft: Draft, mut change: Change) -> Result<Written, Stop> {
    let mut template = locked(&ctx, &user, &mut change).await?;
    // Python writes every field that was sent, also with the value it had.
    let mut update = Update::new(TABLE);
    let null = || Stop::Forward("a null for a column that takes none");
    if let Some(name) = draft.name {
        template.name = name.ok_or_else(null)?;
        update.put("name", template.name.clone(), "");
    }
    if let Some(description) = draft.description {
        template.description = description;
        update.put("description", template.description.clone(), "");
    }
    if let Some(report_type) = draft.report_type {
        template.report_type = report_type.ok_or_else(null)?;
        update.put("report_type", template.report_type.clone(), "");
    }
    if let Some(fields) = draft.fields {
        template.fields.0 = fields.ok_or_else(null)?.into_iter().map(|definition| definition.sent).collect();
        update.put("fields", text_of(&template.fields.0), "::text::json");
    }
    if let Some(is_active) = draft.is_active {
        template.is_active = is_active.ok_or_else(null)?;
        update.put("is_active", template.is_active, "");
    }
    if let Some(patch) = draft.metadata {
        template.metadata.0.extend(patch.ok_or_else(null)?);
        update.put("metadata", dumps(&Value::Object(template.metadata.0.clone())), "::text::json");
    }
    let mut template = finished(template)?;
    if let Some(updated_at) = update.run(&template.id.0, change.db()).await? {
        template.updated_at = updated_at;
    }
    let reply = Reply::json(&template)?;
    Ok(done(change, reply))
}

pub async fn delete_template(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let template = locked(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_fieldreports_template WHERE id = $1").bind(&template.id.0).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

pub(crate) fn missing(detail: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, detail).into()
}

/// The status of a report the user may open. It stays locked until the change is done.
pub(crate) async fn report(ctx: &Ctx, user: &Principal, change: &mut Change, report: &str) -> Result<String, Stop> {
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_fieldreports_report WHERE id = $1 FOR UPDATE")
            .bind(report)
            .fetch_optional(change.db())
            .await?;
    let (project, status) = found.ok_or_else(|| missing("Field report not found"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(status)
}

pub async fn delete_report(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("report_id")?;
    let status = report(&ctx, &user, &mut change, id).await?;
    if status != "draft" {
        let detail = format!("Cannot delete a report with status '{status}' - only draft reports can be deleted");
        return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
    }
    sqlx::query("DELETE FROM oe_fieldreports_report WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

/// Delete a line of a log, whose report decides who may.
async fn delete_line(
    ctx: Ctx,
    user: Principal,
    mut change: Change,
    [find, delete, unknown]: [&'static str; 3],
) -> Result<Written, Stop> {
    let id = ctx.id("entry_id")?;
    let of: Option<String> = sqlx::query_scalar(find).bind(id).fetch_optional(change.db()).await?;
    let of = of.ok_or_else(|| missing(unknown))?;
    report(&ctx, &user, &mut change, &of).await?;
    sqlx::query(delete).bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

pub async fn delete_workforce(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let sql = [
        "SELECT field_report_id FROM oe_fieldreports_workforce WHERE id = $1 FOR UPDATE",
        "DELETE FROM oe_fieldreports_workforce WHERE id = $1",
        "Workforce log entry not found",
    ];
    delete_line(ctx, user, change, sql).await
}

pub async fn delete_equipment(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let sql = [
        "SELECT field_report_id FROM oe_fieldreports_equipment WHERE id = $1 FOR UPDATE",
        "DELETE FROM oe_fieldreports_equipment WHERE id = $1",
        "Equipment log entry not found",
    ];
    delete_line(ctx, user, change, sql).await
}

pub struct LinkDocuments {
    document_ids: Vec<String>,
}

impl Input for LinkDocuments {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let ids = fields.get("document_ids", list(1, usize::MAX, stripped(0, usize::MAX)))?.required()?;
        Ok(Self { document_ids: ids })
    }
}

/// Add documents of the same project to a draft, after those it holds, each once.
pub async fn link_documents(
    ctx: Ctx,
    user: Principal,
    new: LinkDocuments,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("report_id")?;
    let status = report(&ctx, &user, &mut change, id).await?;
    if status != "draft" {
        let detail =
            format!("Cannot link documents to a report with status '{status}' - only draft reports are editable");
        return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
    }
    // Python checks nothing where no text is an id, and matches the others by their one spelling.
    let notes = new.document_ids.iter().all(|text| text.chars().filter(|c| *c != '-').count() < 32);
    if !notes && !new.document_ids.iter().all(|document| oe_core::text::is_id(document)) {
        return Err(Stop::Forward("a document id Python reads its own way"));
    }
    let foreign: bool = sqlx::query_scalar(
        "SELECT NOT $3 AND EXISTS (SELECT 1 FROM unnest($2::text[]) AS asked(id) WHERE NOT EXISTS (\
         SELECT 1 FROM oe_documents_document d WHERE d.id = asked.id AND d.project_id = (\
         SELECT project_id FROM oe_fieldreports_report WHERE id = $1)))",
    )
    .bind(id)
    .bind(&new.document_ids)
    .bind(notes)
    .fetch_one(change.db())
    .await?;
    if foreign {
        return Err(Stop::Forward("Python names the documents of another project"));
    }
    let held: String = sqlx::query_scalar(
        "SELECT COALESCE(NULLIF(document_ids::text, 'null'), '[]') FROM oe_fieldreports_report WHERE id = $1",
    )
    .bind(id)
    .fetch_one(change.db())
    .await?;
    let held: Vec<String> =
        serde_json::from_str(&held).map_err(|_| Stop::Forward("stored documents that are no list of texts"))?;
    let mut merged: Vec<String> = Vec::new();
    for document in held.into_iter().chain(new.document_ids) {
        if !merged.contains(&document) {
            merged.push(document);
        }
    }
    let merged = Value::from(merged);
    sqlx::query(
        "UPDATE oe_fieldreports_report SET document_ids = $2::text::json, updated_at = clock_timestamp() \
         WHERE id = $1",
    )
    .bind(id)
    .bind(dumps(&merged))
    .execute(change.db())
    .await?;
    let row: crate::Report = sqlx::query_as(crate::ONE).bind(id).fetch_one(change.db()).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}
