//! The changes to visits and entries. Neither keeps a history nor tells anybody.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Field, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{day, id, list, one_of, record, stripped},
    json, new_id, projects,
    stored::failed,
};
use serde_json::{Map, Number, Value};
use sqlx::types::time::{Date, OffsetDateTime};

use crate::{ENTRY, VISIT, generated::*};

const VISITS_TABLE: &str = "oe_site_supervision_visit";
const ENTRIES_TABLE: &str = "oe_site_supervision_entry";
const DISCIPLINES: [&str; 6] = ["architecture", "structure", "mep", "geotech", "general", "other"];
const VISIT_STATUSES: [&str; 3] = ["planned", "conducted", "reported"];
const CATEGORIES: [&str; 5] = ["conformance", "deviation", "hidden_works", "instruction", "motivated_refusal"];
const ENTRY_STATUSES: [&str; 4] = ["open", "addressed", "refused_motivated", "closed"];
const REFUSED: &str = "refused_motivated";

fn refusal(status: StatusCode, detail: &'static str) -> Stop {
    Refusal::new(status, detail).into()
}

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("Python keeps none"), Events::Silent("nor publishes an event"))
}

/// A visit as stored, locked until the change is done.
#[derive(sqlx::FromRow)]
struct Visit {
    project_id: String,
    planned_date: Option<Date>,
    actual_date: Option<Date>,
    visitor: String,
    discipline: String,
    status: String,
    summary: String,
    photo_refs: String,
    metadata: String,
}

/// The visit, once the caller may open its project.
async fn visit(ctx: &Ctx, user: &Principal, change: &mut Change, visit: &str) -> Result<Visit, Stop> {
    let row: Option<Visit> = sqlx::query_as(
        "SELECT project_id, planned_date, actual_date, visitor, discipline, status, summary, \
         photo_refs::text AS photo_refs, metadata::text AS metadata \
         FROM oe_site_supervision_visit WHERE id = $1 FOR UPDATE",
    )
    .bind(visit)
    .fetch_optional(change.db())
    .await?;
    let row = row.ok_or_else(|| refusal(StatusCode::NOT_FOUND, "Supervision visit not found."))?;
    projects::check(&ctx.pool, &row.project_id, user, Rule::Shared).await?;
    Ok(row)
}

/// An entry as stored, locked until the change is done.
#[derive(sqlx::FromRow)]
struct Entry {
    project_id: String,
    ordinal: String,
    observation: String,
    category: String,
    structured_fields: String,
    links_to_change_ref: Option<String>,
    status: String,
    resolved: bool,
}

async fn entry(ctx: &Ctx, user: &Principal, change: &mut Change, entry: &str) -> Result<Entry, Stop> {
    let row: Option<Entry> = sqlx::query_as(
        "SELECT project_id, ordinal, observation, category, structured_fields::text AS structured_fields, \
         links_to_change_ref, status, resolved_at IS NOT NULL AS resolved \
         FROM oe_site_supervision_entry WHERE id = $1 FOR UPDATE",
    )
    .bind(entry)
    .fetch_optional(change.db())
    .await?;
    let row = row.ok_or_else(|| refusal(StatusCode::NOT_FOUND, "Supervision entry not found."))?;
    projects::check(&ctx.pool, &row.project_id, user, Rule::Shared).await?;
    Ok(row)
}

async fn visit_as_left(change: &mut Change, visit: &str) -> Result<SupervisionVisitResponse, Stop> {
    sqlx::query_as(VISIT).bind(visit).fetch_one(change.db()).await.map_err(failed)
}

async fn entry_as_left(change: &mut Change, entry: &str) -> Result<SupervisionEntryResponse, Stop> {
    sqlx::query_as(ENTRY).bind(entry).fetch_one(change.db()).await.map_err(failed)
}

async fn answer_with_visit(mut change: Change, update: Update, visit: &str) -> Result<Written, Stop> {
    update.run(visit, change.db()).await?;
    let reply = Reply::json(&visit_as_left(&mut change, visit).await?)?;
    Ok(done(change, reply))
}

async fn answer_with_entry(mut change: Change, update: Update, entry: &str) -> Result<Written, Stop> {
    update.run(entry, change.db()).await?;
    let reply = Reply::json(&entry_as_left(&mut change, entry).await?)?;
    Ok(done(change, reply))
}

async fn time_now(change: &mut Change) -> Result<OffsetDateTime, Stop> {
    Ok(sqlx::query_scalar("SELECT clock_timestamp()").fetch_one(change.db()).await?)
}

/// Whether Python holds two values of a JSON column for equal, in which case it writes nothing.
fn equal_in_python(a: &Value, b: &Value) -> bool {
    let number = |value: &Value| match value {
        Value::Bool(value) => Some(Number::from(u8::from(*value))),
        Value::Number(value) => Some(value.clone()),
        _ => None,
    };
    match (a, b) {
        (Value::Array(a), Value::Array(b)) => a.len() == b.len() && a.iter().zip(b).all(|(a, b)| equal_in_python(a, b)),
        (Value::Object(a), Value::Object(b)) => {
            a.len() == b.len() && a.iter().all(|(key, a)| b.get(key).is_some_and(|b| equal_in_python(a, b)))
        }
        _ => match (number(a), number(b)) {
            (Some(a), Some(b)) => match (a.as_i64(), b.as_i64()) {
                (Some(a), Some(b)) => a == b,
                _ => a.as_f64() == b.as_f64(),
            },
            _ => a == b,
        },
    }
}

/// Put a JSON column when Python would see another value in it.
fn put_json(update: &mut Update, column: &'static str, old: &Value, new: &Value) {
    if !equal_in_python(old, new) {
        update.put(column, json::dumps(new), "::text::json");
    }
}

/// `list[str]` of a schema that strips its texts.
fn texts(value: &Value) -> Option<Vec<String>> {
    list(0, usize::MAX, stripped(0, usize::MAX))(value)
}

fn as_json(texts: Vec<String>) -> Value {
    Value::Array(texts.into_iter().map(Value::String).collect())
}

/// A field that may be left out but that takes no `null`.
fn kept<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Absent => Ok(None),
        Field::Is(value) => Ok(Some(value)),
        Field::Null => Err(Stop::Forward("a null for a column that takes none")),
    }
}

pub(crate) struct NewVisit {
    project: String,
    planned: Option<Date>,
    actual: Option<Date>,
    visitor: String,
    discipline: String,
    status: String,
    summary: String,
    photos: Vec<String>,
    metadata: Map<String, Value>,
}

impl Input for NewVisit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            planned: fields.get("planned_date", day)?.optional(),
            actual: fields.get("actual_date", day)?.optional(),
            visitor: fields.get("visitor", stripped(0, 255))?.or(String::new())?,
            discipline: fields.get("discipline", one_of(&DISCIPLINES))?.or("general".to_owned())?,
            status: fields.get("status", one_of(&VISIT_STATUSES))?.or("planned".to_owned())?,
            summary: fields.get("summary", stripped(0, 20000))?.or(String::new())?,
            photos: fields.get("photo_refs", texts)?.or(Vec::new())?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

pub(crate) async fn create_visit(_: Ctx, user: Principal, new: NewVisit, mut change: Change) -> Result<Written, Stop> {
    let visit = new_id();
    sqlx::query(
        "INSERT INTO oe_site_supervision_visit (id, created_at, updated_at, project_id, planned_date, actual_date, \
         visitor, discipline, status, summary, photo_refs, metadata, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::json, $10::text::json, $11 \
         FROM clock_timestamp() t",
    )
    .bind(&visit)
    .bind(&new.project)
    .bind(new.planned)
    .bind(new.actual)
    .bind(&new.visitor)
    .bind(&new.discipline)
    .bind(&new.status)
    .bind(&new.summary)
    .bind(json::dumps(&as_json(new.photos)))
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&visit_as_left(&mut change, &visit).await?)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

pub(crate) struct VisitChange {
    planned: Option<Option<Date>>,
    actual: Option<Option<Date>>,
    visitor: Option<String>,
    discipline: Option<String>,
    status: Option<String>,
    summary: Option<String>,
    photos: Option<Vec<String>>,
    metadata: Option<Map<String, Value>>,
}

impl Input for VisitChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            planned: fields.get("planned_date", day)?.sent(),
            actual: fields.get("actual_date", day)?.sent(),
            visitor: kept(fields.get("visitor", stripped(0, 255))?)?,
            discipline: kept(fields.get("discipline", one_of(&DISCIPLINES))?)?,
            status: kept(fields.get("status", one_of(&VISIT_STATUSES))?)?,
            summary: kept(fields.get("summary", stripped(0, 20000))?)?,
            photos: kept(fields.get("photo_refs", texts)?)?,
            metadata: kept(fields.get("metadata", record)?)?,
        })
    }
}

pub(crate) async fn update_visit(
    ctx: Ctx,
    user: Principal,
    new: VisitChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("visit_id")?;
    let old = visit(&ctx, &user, &mut change, id).await?;
    if new.status.is_some_and(|status| status != old.status) {
        let detail = "A visit's status changes through the conduct and report actions.";
        return Err(refusal(StatusCode::BAD_REQUEST, detail));
    }
    let mut update = Update::new(VISITS_TABLE);
    if let Some(planned) = new.planned {
        update.set("planned_date", &old.planned_date, planned);
    }
    if let Some(actual) = new.actual {
        update.set("actual_date", &old.actual_date, actual);
    }
    if let Some(visitor) = new.visitor {
        update.set("visitor", &old.visitor, visitor);
    }
    if let Some(discipline) = new.discipline {
        update.set("discipline", &old.discipline, discipline);
    }
    if let Some(summary) = new.summary {
        update.set("summary", &old.summary, summary);
    }
    if let Some(photos) = new.photos {
        let stored = Value::Array(json::list(&old.photo_refs)?);
        put_json(&mut update, "photo_refs", &stored, &as_json(photos));
    }
    if let Some(metadata) = new.metadata {
        let stored = json::record(&old.metadata)?;
        let mut merged = stored.clone();
        merged.extend(metadata);
        put_json(&mut update, "metadata", &Value::Object(stored), &Value::Object(merged));
    }
    answer_with_visit(change, update, id).await
}

pub(crate) async fn delete_visit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("visit_id")?;
    visit(&ctx, &user, &mut change, id).await?;
    // The entries go with it, as the database is told to.
    sqlx::query("DELETE FROM oe_site_supervision_visit WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

pub(crate) async fn conduct_visit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("visit_id")?;
    let old = visit(&ctx, &user, &mut change, id).await?;
    if old.status == "reported" {
        return Err(refusal(StatusCode::BAD_REQUEST, "A reported visit cannot be re-opened for conducting."));
    }
    let mut update = Update::new(VISITS_TABLE);
    if old.actual_date.is_none() {
        update.put("actual_date", OffsetDateTime::now_utc().date(), "");
    }
    update.set("status", &old.status, "conducted".to_owned());
    answer_with_visit(change, update, id).await
}

pub(crate) async fn report_visit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("visit_id")?;
    let old = visit(&ctx, &user, &mut change, id).await?;
    if old.status != "conducted" {
        return Err(refusal(StatusCode::BAD_REQUEST, "Only a conducted visit can be reported."));
    }
    let mut update = Update::new(VISITS_TABLE);
    update.put("status", "reported", "");
    answer_with_visit(change, update, id).await
}

pub(crate) struct NewEntry {
    visit: String,
    ordinal: String,
    observation: String,
    category: String,
    structured: Map<String, Value>,
    change_ref: Option<String>,
    status: String,
}

impl Input for NewEntry {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            visit: fields.get("visit_id", id)?.required()?,
            ordinal: fields.get("ordinal", stripped(0, 32))?.or(String::new())?,
            observation: fields.get("observation", stripped(0, 20000))?.or(String::new())?,
            category: fields.get("category", one_of(&CATEGORIES))?.or("conformance".to_owned())?,
            structured: fields.get("structured_fields", record)?.or(Map::new())?,
            change_ref: fields.get("links_to_change_ref", stripped(0, 64))?.optional(),
            status: fields.get("status", one_of(&ENTRY_STATUSES))?.or("open".to_owned())?,
        })
    }
}

pub(crate) async fn create_entry(
    ctx: Ctx,
    user: Principal,
    new: NewEntry,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = visit(&ctx, &user, &mut change, &new.visit).await?.project_id;
    let entry = new_id();
    let structured = Value::Object(new.structured);
    sqlx::query(
        "INSERT INTO oe_site_supervision_entry (id, created_at, updated_at, visit_id, project_id, ordinal, \
         observation, category, structured_fields, links_to_change_ref, status, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::json, $8, $9, $10 FROM clock_timestamp() t",
    )
    .bind(&entry)
    .bind(&new.visit)
    .bind(&project)
    .bind(&new.ordinal)
    .bind(&new.observation)
    .bind(&new.category)
    .bind(json::dumps(&structured))
    .bind(&new.change_ref)
    .bind(&new.status)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&entry_as_left(&mut change, &entry).await?)?.ordered_as(&structured)?.created();
    Ok(done(change, reply))
}

pub(crate) struct EntryChange {
    ordinal: Option<String>,
    observation: Option<String>,
    category: Option<String>,
    structured: Option<Map<String, Value>>,
    change_ref: Option<Option<String>>,
    status: Option<String>,
}

impl Input for EntryChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            ordinal: kept(fields.get("ordinal", stripped(0, 32))?)?,
            observation: kept(fields.get("observation", stripped(0, 20000))?)?,
            category: kept(fields.get("category", one_of(&CATEGORIES))?)?,
            structured: kept(fields.get("structured_fields", record)?)?,
            change_ref: fields.get("links_to_change_ref", stripped(0, 64))?.sent(),
            status: kept(fields.get("status", one_of(&ENTRY_STATUSES))?)?,
        })
    }
}

pub(crate) async fn update_entry(
    ctx: Ctx,
    user: Principal,
    new: EntryChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("entry_id")?;
    let old = entry(&ctx, &user, &mut change, id).await?;
    let mut update = Update::new(ENTRIES_TABLE);
    if let Some(status) = new.status {
        if status == REFUSED && old.status != REFUSED {
            let detail = "A motivated refusal needs a reason: use the refuse action.";
            return Err(refusal(StatusCode::BAD_REQUEST, detail));
        }
        if matches!(status.as_str(), "addressed" | "closed") && !old.resolved {
            update.put("resolved_at", time_now(&mut change).await?, "");
        } else if status == "open" && old.resolved {
            update.put("resolved_at", None::<OffsetDateTime>, "");
        }
        update.set("status", &old.status, status);
    }
    if let Some(ordinal) = new.ordinal {
        update.set("ordinal", &old.ordinal, ordinal);
    }
    if let Some(observation) = new.observation {
        update.set("observation", &old.observation, observation);
    }
    if let Some(category) = new.category {
        update.set("category", &old.category, category);
    }
    if let Some(structured) = new.structured {
        let stored = Value::Object(json::record(&old.structured_fields)?);
        put_json(&mut update, "structured_fields", &stored, &Value::Object(structured));
    }
    if let Some(change_ref) = new.change_ref {
        update.set("links_to_change_ref", &old.links_to_change_ref, change_ref);
    }
    answer_with_entry(change, update, id).await
}

pub(crate) struct Reason(String);

impl Input for Reason {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("reason", stripped(1, 20000))?.required()?))
    }
}

pub(crate) async fn refuse_entry(ctx: Ctx, user: Principal, new: Reason, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("entry_id")?;
    let old = entry(&ctx, &user, &mut change, id).await?;
    let stored = json::record(&old.structured_fields)?;
    let mut fields = stored.clone();
    fields.insert("refusal_reason".to_owned(), Value::String(new.0));
    let mut update = Update::new(ENTRIES_TABLE);
    put_json(&mut update, "structured_fields", &Value::Object(stored), &Value::Object(fields));
    update.set("status", &old.status, REFUSED.to_owned());
    update.put("resolved_at", time_now(&mut change).await?, "");
    answer_with_entry(change, update, id).await
}

pub(crate) async fn delete_entry(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("entry_id")?;
    entry(&ctx, &user, &mut change, id).await?;
    sqlx::query("DELETE FROM oe_site_supervision_entry WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}
