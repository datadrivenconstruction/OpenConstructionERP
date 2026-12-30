//! The checklist of a project and the removal of a source document. Python keeps no history of
//! these and publishes no event.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Field, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{flag, id, one_of, stripped},
    moment, new_id, projects,
    stored::{Id, failed},
};
use serde_json::Value;

use crate::Item;

const TABLE: &str = "oe_source_data_checklist_item";
const KINDS: [&str; 8] =
    ["permit", "survey", "geotech", "tech_conditions", "title_deed", "approval", "technical_spec", "other"];
const STATUSES: [&str; 3] = ["pending", "satisfied", "waived"];
const SILENT: (History, Events) =
    (History::Silent("source data keeps no history"), Events::Silent("and these routes publish no event"));

fn missing(what: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, what).into()
}

/// A text that is stripped and then matches one of the words.
fn word(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| stripped(0, 100)(value).filter(|text| one_of(allowed)(&Value::from(text.as_str())).is_some())
}

macro_rules! item {
    () => {
        concat!(
            "t.id, t.project_id, t.label, t.required, t.doc_type, t.satisfied_by_id, t.status, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at"
        )
    };
}

pub struct NewItem {
    project: String,
    label: String,
    required: bool,
    kind: Option<String>,
    by: Option<String>,
    status: String,
}

impl Input for NewItem {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            label: fields.get("label", stripped(1, 255))?.required()?,
            required: fields.get("required", flag)?.or(true)?,
            kind: fields.get("doc_type", word(&KINDS))?.optional(),
            by: fields.get("satisfied_by_id", id)?.optional(),
            status: fields.get("status", word(&STATUSES))?.or("pending".to_owned())?,
        })
    }
}

pub async fn create_item(_: Ctx, _: Principal, new: NewItem, mut change: Change) -> Result<Written, Stop> {
    // A document that is not there breaks the key, and Python answers that.
    let row: Item = sqlx::query_as(concat!(
        "INSERT INTO oe_source_data_checklist_item AS t \
         (id, created_at, updated_at, project_id, label, required, doc_type, satisfied_by_id, status) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7 FROM clock_timestamp() now RETURNING ",
        item!()
    ))
    .bind(new_id())
    .bind(&new.project)
    .bind(&new.label)
    .bind(new.required)
    .bind(&new.kind)
    .bind(&new.by)
    .bind(&new.status)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

/// The item in the path, locked, if the user may open its project.
async fn locked(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Item, Stop> {
    let row: Option<Item> = sqlx::query_as(concat!(
        "SELECT ",
        item!(),
        " FROM oe_source_data_checklist_item t WHERE t.id = $1 FOR UPDATE"
    ))
    .bind(ctx.id("item_id")?)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let row = row.ok_or_else(|| missing("Checklist item not found."))?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    Ok(row)
}

pub struct ItemChange {
    label: Option<String>,
    required: Option<bool>,
    kind: Option<Option<String>>,
    by: Option<Option<String>>,
    status: Option<String>,
}

fn kept<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Is(value) => Ok(Some(value)),
        Field::Absent => Ok(None),
        Field::Null => Err(Stop::Forward("a null for a column that takes none")),
    }
}

impl Input for ItemChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            label: kept(fields.get("label", stripped(1, 255))?)?,
            required: kept(fields.get("required", flag)?)?,
            kind: fields.get("doc_type", word(&KINDS))?.sent(),
            by: fields.get("satisfied_by_id", id)?.sent(),
            status: kept(fields.get("status", word(&STATUSES))?)?,
        })
    }
}

pub async fn update_item(ctx: Ctx, user: Principal, new: ItemChange, mut change: Change) -> Result<Written, Stop> {
    let mut row = locked(&ctx, &user, &mut change).await?;
    let mut update = Update::new(TABLE);
    // Naming the document that satisfies an item satisfies it, unless a status is sent too.
    let named = matches!(new.by, Some(Some(_)));
    let status = new.status.or_else(|| named.then(|| "satisfied".to_owned()));
    if let Some(label) = new.label {
        update.set("label", &row.label, label.clone());
        row.label = label;
    }
    if let Some(required) = new.required {
        update.set("required", &row.required, required);
        row.required = required;
    }
    if let Some(kind) = new.kind {
        update.set("doc_type", &row.doc_type, kind.clone());
        row.doc_type = kind;
    }
    if let Some(by) = new.by {
        if row.satisfied_by_id.as_ref().map(|id| &id.0) != by.as_ref() {
            update.put("satisfied_by_id", by.clone(), "");
        }
        row.satisfied_by_id = by.map(Id);
    }
    if let Some(status) = status {
        update.set("status", &row.status, status.clone());
        row.status = status;
    }
    if let Some(at) = update.run(&row.id.0, change.db()).await? {
        row.updated_at = at;
    }
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn delete_item(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = locked(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_source_data_checklist_item WHERE id = $1")
        .bind(&row.id.0)
        .execute(change.db())
        .await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

/// What pointed at the document loses the link in the database.
pub async fn delete_document(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("document_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id::text FROM oe_source_data_document WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or_else(|| missing("Source document not found."))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_source_data_document WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}
