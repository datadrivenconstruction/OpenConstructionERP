//! The checklist of a project and the source documents. Python keeps no history of these; only a
//! document that starts to run out or has run out is announced.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Field, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{flag, id, one_of, record, stripped, whole},
    json, moment, new_id, projects,
    stored::{Id, Record, Stored, failed},
    text,
};
use serde_json::{Value, json};

use crate::{Document, Item};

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
    let row: Option<Item> =
        sqlx::query_as(concat!("SELECT ", item!(), " FROM oe_source_data_checklist_item t WHERE t.id = $1 FOR UPDATE"))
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
    sqlx::query("DELETE FROM oe_source_data_checklist_item WHERE id = $1").bind(&row.id.0).execute(change.db()).await?;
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

// Documents.

const MANUAL: [&str; 4] = ["requested", "received", "verified", "superseded"];
const BAD_ORDER: &str = "valid_until must be on or after issued_at.";

fn refused(detail: &'static str) -> Stop {
    Refusal::new(StatusCode::BAD_REQUEST, detail).into()
}

/// `date`, kept as written.
fn date(value: &Value) -> Option<String> {
    value.as_str().filter(|sent| text::day(sent).is_some()).map(str::to_owned)
}

fn days_valid(value: &Value) -> Option<i64> {
    whole(0, 36500)(value)
}

/// `recompute_status`: what the window of validity makes of a status. `days` is what is left of it.
fn status_of(current: &str, days: Option<i32>, notice: i32) -> String {
    if current == "superseded" || current == "requested" {
        return current.to_owned();
    }
    let base = if current == "verified" { "verified" } else { "received" };
    match days {
        Some(days) if days < 0 => "expired",
        Some(days) if days <= notice.max(0) => "expiring_soon",
        _ => base,
    }
    .to_owned()
}

async fn days_left(change: &mut Change, until: Option<&str>) -> Result<Option<i32>, Stop> {
    Ok(sqlx::query_scalar("SELECT $1::text::date - (now() AT TIME ZONE 'UTC')::date")
        .bind(until)
        .fetch_one(change.db())
        .await?)
}

/// `source_data.expiry.alert`, only on the step into one of the two states.
fn alert(row: &Document, previous: Option<&str>) -> Events {
    let alerting = row.status == "expiring_soon" || row.status == "expired";
    if !alerting || previous == Some(row.status.as_str()) {
        return Events::Silent("nothing has newly started to run out");
    }
    let data = json!({
        "document_id": row.id.0, "project_id": row.project_id.0, "doc_type": row.doc_type, "name": row.name,
        "owner": row.owner, "authority": row.authority, "status": row.status,
        "blocks_schedule": row.blocks_schedule, "valid_until": row.valid_until,
        "days_until_expiry": row.days_until_expiry.unwrap_or(0), "notify_days_before": row.notify_days_before,
        "previous_status": previous,
    });
    Events::Send(vec![Event {
        name: "source_data.expiry.alert",
        source_module: "source_data",
        object: format!("source_data_document:{}", row.id.0),
        data,
    }])
}

async fn read_document(change: &mut Change, id: &str) -> Result<Document, Stop> {
    sqlx::query_as(documents!("t.id = $1")).bind(id).fetch_one(change.db()).await.map_err(failed)
}

pub struct NewDocument {
    project: String,
    name: String,
    kind: String,
    owner: Option<String>,
    authority: Option<String>,
    identifier: Option<String>,
    issued: Option<String>,
    until: Option<String>,
    shelf: Option<i64>,
    notice: i64,
    blocks: bool,
    superseded_by: Option<String>,
    status: String,
    notes: String,
    metadata: Record,
}

impl Input for NewDocument {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let new = Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            kind: fields.get("doc_type", word(&KINDS))?.required()?,
            owner: fields.get("owner", stripped(0, 255))?.optional(),
            authority: fields.get("authority", stripped(0, 255))?.optional(),
            identifier: fields.get("identifier", stripped(0, 120))?.optional(),
            issued: fields.get("issued_at", date)?.optional(),
            until: fields.get("valid_until", date)?.optional(),
            shelf: fields.get("shelf_life_days", days_valid)?.optional(),
            notice: fields.get("notify_days_before", whole(0, 365))?.or(30)?,
            blocks: fields.get("blocks_schedule", flag)?.or(false)?,
            superseded_by: fields.get("superseded_by_id", id)?.optional(),
            status: fields.get("status", word(&MANUAL))?.optional().unwrap_or_else(|| "requested".to_owned()),
            notes: fields.get("notes", stripped(0, 10_000))?.or(String::new())?,
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        };
        // Written `YYYY-MM-DD`, days compare as texts.
        match (&new.issued, &new.until) {
            (Some(issued), Some(until)) if until < issued => Err(Stop::Forward("Python writes the 422 of the model")),
            _ => Ok(new),
        }
    }
}

pub async fn create_document(_: Ctx, user: Principal, new: NewDocument, mut change: Change) -> Result<Written, Stop> {
    let notice = i32::try_from(new.notice).map_err(|_| Stop::Forward("a number out of range"))?;
    let days = days_left(&mut change, new.until.as_deref()).await?;
    let status = status_of(&new.status, days, notice);
    let id = new_id();
    // A document that is named and not there breaks the key, and Python answers that.
    sqlx::query(
        "INSERT INTO oe_source_data_document (id, created_at, updated_at, project_id, name, doc_type, owner, \
         authority, identifier, issued_at, valid_until, shelf_life_days, notify_days_before, blocks_schedule, \
         superseded_by_id, status, notes, metadata, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8::text::date, $9::text::date, $10, $11, $12, $13, $14, $15, \
         $16::text::json, $17 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.name)
    .bind(&new.kind)
    .bind(&new.owner)
    .bind(&new.authority)
    .bind(&new.identifier)
    .bind(&new.issued)
    .bind(&new.until)
    .bind(new.shelf.and_then(|days| i32::try_from(days).ok()))
    .bind(notice)
    .bind(new.blocks)
    .bind(&new.superseded_by)
    .bind(&status)
    .bind(&new.notes)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let mut row = read_document(&mut change, &id).await?;
    // Python does not refresh the row, so the record keeps the order it was sent in.
    row.metadata = Stored::sent(Value::Object(new.metadata))?;
    let events = alert(&row, None);
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, SILENT.0, events))
}

/// The document in the path, locked, if the user may open its project.
async fn locked_document(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Document, Stop> {
    let id = ctx.id("document_id")?;
    let row: Option<Document> = sqlx::query_as(documents!("t.id = $1 FOR UPDATE"))
        .bind(id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let row = row.ok_or_else(|| missing("Source document not found."))?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    Ok(row)
}

#[derive(Default)]
pub struct DocumentChange {
    name: Option<String>,
    kind: Option<String>,
    owner: Option<Option<String>>,
    authority: Option<Option<String>>,
    identifier: Option<Option<String>>,
    issued: Option<Option<String>>,
    until: Option<Option<String>>,
    shelf: Option<Option<i64>>,
    notice: Option<i64>,
    blocks: Option<bool>,
    superseded_by: Option<Option<String>>,
    status: Option<String>,
    notes: Option<String>,
    metadata: Option<Record>,
}

impl Input for DocumentChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: kept(fields.get("name", stripped(1, 255))?)?,
            kind: kept(fields.get("doc_type", word(&KINDS))?)?,
            owner: fields.get("owner", stripped(0, 255))?.sent(),
            authority: fields.get("authority", stripped(0, 255))?.sent(),
            identifier: fields.get("identifier", stripped(0, 120))?.sent(),
            issued: fields.get("issued_at", date)?.sent(),
            until: fields.get("valid_until", date)?.sent(),
            shelf: fields.get("shelf_life_days", days_valid)?.sent(),
            notice: kept(fields.get("notify_days_before", whole(0, 365))?)?,
            blocks: kept(fields.get("blocks_schedule", flag)?)?,
            superseded_by: fields.get("superseded_by_id", id)?.sent(),
            // A status that is null is worked out from the stored one, as one not sent.
            status: fields.get("status", word(&MANUAL))?.optional(),
            notes: kept(fields.get("notes", stripped(0, 10_000))?)?,
            // A record that is null keeps the stored one.
            metadata: fields.get("metadata", record)?.optional(),
        })
    }
}

async fn apply(mut row: Document, sent: DocumentChange, user: &Principal, mut change: Change) -> Result<Written, Stop> {
    let previous = row.status.clone();
    if let Some(issued) = sent.issued {
        row.issued_at = issued;
    }
    if let Some(until) = sent.until {
        row.valid_until = until;
    }
    if matches!((&row.issued_at, &row.valid_until), (Some(issued), Some(until)) if until < issued) {
        return Err(refused(BAD_ORDER));
    }
    if sent.status.as_ref().is_some_and(|status| previous == "superseded" && *status != previous) {
        return Err(refused("Cannot transition out of a terminal status."));
    }
    if let Some(notice) = sent.notice {
        row.notify_days_before = i32::try_from(notice).map_err(|_| Stop::Forward("a number out of range"))?;
    }
    let days = days_left(&mut change, row.valid_until.as_deref()).await?;
    row.status = status_of(sent.status.as_deref().unwrap_or(&previous), days, row.notify_days_before);
    if let Some(name) = sent.name {
        row.name = name;
    }
    if let Some(kind) = sent.kind {
        row.doc_type = kind;
    }
    if let Some(owner) = sent.owner {
        row.owner = owner;
    }
    if let Some(authority) = sent.authority {
        row.authority = authority;
    }
    if let Some(identifier) = sent.identifier {
        row.identifier = identifier;
    }
    if let Some(shelf) = sent.shelf {
        row.shelf_life_days = shelf.and_then(|days| i32::try_from(days).ok());
    }
    if let Some(blocks) = sent.blocks {
        row.blocks_schedule = blocks;
    }
    if let Some(by) = sent.superseded_by {
        row.superseded_by_id = by.map(Id);
    }
    if let Some(notes) = sent.notes {
        row.notes = notes;
    }
    let mut metadata = row.metadata.0.clone();
    metadata.extend(sent.metadata.unwrap_or_default());
    metadata.insert("updated_by".to_owned(), Value::from(user.id.as_str()));
    let now = change.now().await?.replace('Z', "+00:00");
    metadata.insert("updated_at".to_owned(), Value::from(now));
    sqlx::query(
        "UPDATE oe_source_data_document SET name = $2, doc_type = $3, owner = $4, authority = $5, identifier = $6, \
         issued_at = $7::text::date, valid_until = $8::text::date, shelf_life_days = $9, notify_days_before = $10, \
         blocks_schedule = $11, superseded_by_id = $12, status = $13, notes = $14, metadata = $15::text::json, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&row.id.0)
    .bind(&row.name)
    .bind(&row.doc_type)
    .bind(&row.owner)
    .bind(&row.authority)
    .bind(&row.identifier)
    .bind(&row.issued_at)
    .bind(&row.valid_until)
    .bind(row.shelf_life_days)
    .bind(row.notify_days_before)
    .bind(row.blocks_schedule)
    .bind(row.superseded_by_id.as_ref().map(|id| &id.0))
    .bind(&row.status)
    .bind(&row.notes)
    .bind(json::dumps(&Value::Object(metadata)))
    .execute(change.db())
    .await?;
    let row = read_document(&mut change, &row.id.0).await?;
    let events = alert(&row, Some(&previous));
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, SILENT.0, events))
}

pub async fn update_document(
    ctx: Ctx,
    user: Principal,
    sent: DocumentChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let row = locked_document(&ctx, &user, &mut change).await?;
    apply(row, sent, &user, change).await
}

pub async fn verify_document(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = locked_document(&ctx, &user, &mut change).await?;
    if row.status == "superseded" {
        return Err(refused("Cannot verify a superseded document."));
    }
    let sent = DocumentChange { status: Some("verified".to_owned()), ..DocumentChange::default() };
    apply(row, sent, &user, change).await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_window_governs_the_status() {
        let cases = [
            ("superseded", Some(-1), "superseded"),
            ("requested", Some(-1), "requested"),
            ("verified", None, "verified"),
            ("expired", None, "received"),
            ("received", Some(-1), "expired"),
            ("verified", Some(30), "expiring_soon"),
            ("verified", Some(31), "verified"),
        ];
        for (current, days, expected) in cases {
            assert_eq!(status_of(current, days, 30), expected, "{current} {days:?}");
        }
    }
}
