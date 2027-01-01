//! A meeting is recorded, alone or as the first of a series, and changed.

use oe_core::{
    Audit, Change, Ctx, Event, Events, Fields, History, Input, Principal, Reply, Rule, Stop, Update, Written,
    body::{id, list, record, stripped},
    json::dumps,
    new_id, projects,
    stored::{self, Record, failed},
    text::{self, is_id},
};
use serde_json::{Map, Value, json};

use crate::{Meeting, ONE};

const TABLE: &str = "oe_meetings_meeting";
const TYPES: [&str; 7] = ["progress", "design", "safety", "subcontractor", "kickoff", "closeout", "commercial"];
const STATUSES: [&str; 5] = ["draft", "scheduled", "in_progress", "completed", "cancelled"];

/// What Python words, or reads in its own way.
const PYTHON: Stop = Stop::Forward("a meeting Python refuses or reads its own way");

// ── Entries, as `model_dump` writes them ─────────────────────────────────────

/// `str | None` with a `max_length`: the text, or null when it is left out or null.
fn may(entry: &Record, key: &str, most: usize) -> Option<Value> {
    match entry.get(key) {
        None | Some(Value::Null) => Some(Value::Null),
        Some(Value::String(text)) if text.chars().count() <= most => Some(Value::from(text.as_str())),
        Some(_) => None,
    }
}

fn must(entry: &Record, key: &str, most: usize) -> Option<Value> {
    let text = entry.get(key)?.as_str()?;
    (1..=most).contains(&text.chars().count()).then(|| Value::from(text))
}

fn state(entry: &Record, allowed: &[&str]) -> Option<Value> {
    match entry.get("status") {
        None => Some(Value::from(allowed[0])),
        Some(Value::String(text)) if allowed.contains(&text.as_str()) => Some(Value::from(text.as_str())),
        Some(_) => None,
    }
}

fn dumped<const N: usize>(fields: [(&str, Value); N]) -> Value {
    Value::Object(fields.into_iter().map(|(key, value)| (key.to_owned(), value)).collect())
}

fn attendee(value: &Value) -> Option<Value> {
    let entry = value.as_object()?;
    Some(dumped([
        ("user_id", may(entry, "user_id", usize::MAX)?),
        ("name", must(entry, "name", 200)?),
        ("company", may(entry, "company", 200)?),
        ("status", state(entry, &["present", "absent", "excused"])?),
    ]))
}

/// The entry with the keys the request has: `model_dump(exclude_unset=True)` of a change.
fn as_sent(read: fn(&Value) -> Option<Value>) -> impl Fn(&Value) -> Option<Value> {
    move |value| {
        let sent = value.as_object()?;
        let mut entry = read(value)?;
        entry.as_object_mut()?.retain(|name, _| sent.contains_key(name));
        Some(entry)
    }
}

fn topic(value: &Value) -> Option<Value> {
    let entry = value.as_object()?;
    Some(dumped([
        ("number", may(entry, "number", 10)?),
        ("topic", must(entry, "topic", 500)?),
        ("presenter", may(entry, "presenter", 200)?),
        ("entity_type", may(entry, "entity_type", 50)?),
        ("entity_id", may(entry, "entity_id", 36)?),
        ("notes", may(entry, "notes", 5000)?),
    ]))
}

fn action(value: &Value) -> Option<Value> {
    let entry = value.as_object()?;
    let due = may(entry, "due_date", 20)?;
    // Only the shape of a day; one that is no day, which Python takes too, goes there.
    if due.as_str().is_some_and(|due| text::day(due).is_none()) {
        return None;
    }
    Some(dumped([
        ("description", must(entry, "description", 1000)?),
        ("owner_id", may(entry, "owner_id", 36)?),
        ("due_date", due),
        ("status", state(entry, &["open", "completed", "cancelled"])?),
    ]))
}

fn date(value: &Value) -> Option<String> {
    stripped(10, 10)(value).filter(|day| text::day(day).is_some())
}

fn kind(value: &Value) -> Option<String> {
    value.as_str().filter(|kind| TYPES.contains(kind)).map(str::to_owned)
}

fn status(value: &Value) -> Option<String> {
    value.as_str().filter(|status| STATUSES.contains(status)).map(str::to_owned)
}

/// `^FREQ=(DAILY|WEEKLY|MONTHLY)(;[A-Z]+=[A-Z0-9,]+)*$`
fn rule(value: &Value) -> Option<String> {
    let text = stripped(5, 200)(value)?;
    let mut parts = text.split(';');
    let first = matches!(parts.next(), Some("FREQ=DAILY" | "FREQ=WEEKLY" | "FREQ=MONTHLY"));
    let rest = parts.all(|part| {
        part.split_once('=').is_some_and(|(key, value)| {
            !key.is_empty()
                && key.bytes().all(|b| b.is_ascii_uppercase())
                && !value.is_empty()
                && value.bytes().all(|b| b.is_ascii_uppercase() || b.is_ascii_digit() || b == b',')
        })
    });
    (first && rest).then_some(text)
}

// ── Who is told ──────────────────────────────────────────────────────────────

/// The attendees who are users of the platform, each once, as `uuid.UUID` writes their ids.
fn invited(attendees: &[Record]) -> Result<Vec<String>, Stop> {
    let mut ids: Vec<String> = Vec::new();
    for attendee in attendees {
        let raw = match attendee.get("user_id") {
            None | Some(Value::Null) => continue,
            Some(Value::String(raw)) => text::py_strip(raw),
            Some(_) => return Err(PYTHON),
        };
        if raw.contains('_') {
            return Err(PYTHON);
        }
        let bare = raw.replace("urn:", "").replace("uuid:", "");
        let hex = bare.trim_matches(['{', '}']).replace('-', "").to_ascii_lowercase();
        if hex.len() != 32 || !hex.bytes().all(|b| b.is_ascii_hexdigit()) {
            continue;
        }
        let id = format!("{}-{}-{}-{}-{}", &hex[..8], &hex[8..12], &hex[12..16], &hex[16..20], &hex[20..]);
        if !ids.contains(&id) {
            ids.push(id);
        }
    }
    Ok(ids)
}

fn announced(meeting: &Meeting, user: &str) -> Result<Events, Stop> {
    let attendees = invited(&meeting.attendees.0)?;
    if meeting.status != "scheduled" || attendees.is_empty() {
        return Ok(Events::Silent("nobody is told of a meeting that is not scheduled with users"));
    }
    Ok(Events::Send(vec![Event {
        name: "meeting.scheduled",
        source_module: "meetings",
        object: format!("meeting:{}", meeting.id.0),
        data: json!({
            "project_id": meeting.project_id.0,
            "meeting_id": meeting.id.0,
            "meeting_number": meeting.meeting_number,
            "title": meeting.title,
            "meeting_date": meeting.meeting_date,
            "attendee_user_ids": attendees,
            "scheduled_by": user,
        }),
    }]))
}

/// Every document named has to be one of the project.
async fn own_documents(change: &mut Change, project: &str, ids: &[String]) -> Result<(), Stop> {
    if ids.is_empty() {
        return Ok(());
    }
    let foreign: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM unnest($1::text[]) AS named(id) WHERE NOT EXISTS \
         (SELECT 1 FROM oe_documents_document d WHERE d.id = named.id AND d.project_id = $2))",
    )
    .bind(ids)
    .bind(project)
    .fetch_one(change.db())
    .await?;
    if foreign { Err(PYTHON) } else { Ok(()) }
}

async fn read(change: &mut Change, meeting: &str) -> Result<Meeting, Stop> {
    sqlx::query_as(ONE).bind(meeting).fetch_one(change.db()).await.map_err(failed)
}

// ── A new meeting ────────────────────────────────────────────────────────────

pub struct New {
    project: String,
    kind: String,
    title: String,
    date: String,
    location: Option<String>,
    chair: Option<String>,
    attendees: Vec<Value>,
    agenda: Vec<Value>,
    actions: Vec<Value>,
    minutes: Option<String>,
    status: String,
    documents: Vec<String>,
    metadata: Map<String, Value>,
}

impl New {
    fn fields(fields: &Fields, unsaid: &str) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            kind: fields.get("meeting_type", kind)?.required()?,
            title: fields.get("title", stripped(1, 500))?.required()?,
            date: fields.get("meeting_date", date)?.required()?,
            location: fields.get("location", stripped(0, 500))?.optional(),
            chair: fields.get("chairperson_id", id)?.optional(),
            attendees: fields.get("attendees", list(0, usize::MAX, attendee))?.or(Vec::new())?,
            agenda: fields.get("agenda_items", list(0, usize::MAX, topic))?.or(Vec::new())?,
            actions: fields.get("action_items", list(0, usize::MAX, action))?.or(Vec::new())?,
            minutes: fields.get("minutes", stripped(0, 50_000))?.optional(),
            status: fields.get("status", status)?.or(unsaid.to_owned())?,
            documents: fields.get("document_ids", list(0, usize::MAX, id))?.or(Vec::new())?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Self::fields(fields, "draft")
    }
}

/// `create_meeting`: the number, the row and its history. Returns the id and the number.
async fn insert(change: &mut Change, user: &Principal, new: &New) -> Result<(String, String), Stop> {
    own_documents(change, &new.project, &new.documents).await?;
    let last: i64 = sqlx::query_scalar(
        "SELECT COALESCE(max(substr(meeting_number, 5)::int), 0)::bigint FROM oe_meetings_meeting \
          WHERE project_id = $1 AND meeting_number ~ '^MTG-[0-9]+$'",
    )
    .bind(&new.project)
    .fetch_one(change.db())
    .await?;
    let (id, number) = (new_id(), format!("MTG-{:03}", last + 1));
    sqlx::query(
        "INSERT INTO oe_meetings_meeting (id, created_at, updated_at, project_id, meeting_number, meeting_type, \
         title, meeting_date, location, chairperson_id, attendees, agenda_items, action_items, minutes, status, \
         document_ids, is_series_master, created_by, metadata) VALUES ($1, now(), now(), $2, $3, $4, $5, $6, $7, \
         $8, $9::text::json, $10::text::json, $11::text::json, $12, $13, $14::text::json, false, $15, $16::text::json)",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&number)
    .bind(&new.kind)
    .bind(&new.title)
    .bind(&new.date)
    .bind(&new.location)
    .bind(&new.chair)
    .bind(dumps(&Value::Array(new.attendees.clone())))
    .bind(dumps(&Value::Array(new.agenda.clone())))
    .bind(dumps(&Value::Array(new.actions.clone())))
    .bind(&new.minutes)
    .bind(&new.status)
    .bind(dumps(&json!(new.documents)))
    .bind(&user.id)
    .bind(dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await?;
    let details = [
        ("title", new.title.as_str()),
        ("meeting_number", number.as_str()),
        ("meeting_type", new.kind.as_str()),
        ("project_id", new.project.as_str()),
    ];
    change
        .audit(&Audit {
            action: "create",
            entity_type: "meeting",
            entity_id: Some(id.clone()),
            user_id: Some(user.id.clone()),
            ip_address: None,
            details: details.into_iter().map(|(key, value)| (key.to_owned(), Value::from(value))).collect(),
        })
        .await?;
    Ok((id, number))
}

const AUDITED: &str = "the audit entry writes the history";

pub async fn create(_: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let (id, _) = insert(&mut change, &user, &new).await?;
    let meeting = read(&mut change, &id).await?;
    let events = announced(&meeting, &user.id)?;
    let reply = Reply::json(&meeting)?
        .ordered_as(&new.attendees)?
        .ordered_as(&new.agenda)?
        .ordered_as(&new.actions)?
        .ordered_as(&new.metadata)?
        .created();
    Ok(change.done(reply, History::Silent(AUDITED), events))
}

// ── A series ─────────────────────────────────────────────────────────────────

pub struct Series {
    first: New,
    rule: String,
}

impl Input for Series {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The dates after the first one are worked out by `dateutil`.
        if fields.get("materialize_until", |value| Some(value.clone()))?.optional().is_some() {
            return Err(PYTHON);
        }
        Ok(Self { first: New::fields(fields, "scheduled")?, rule: fields.get("recurrence_rule", rule)?.required()? })
    }
}

pub async fn create_series(_: Ctx, user: Principal, series: Series, mut change: Change) -> Result<Written, Stop> {
    let (id, _) = insert(&mut change, &user, &series.first).await?;
    sqlx::query(
        "UPDATE oe_meetings_meeting SET series_id = $1, recurrence_rule = $2, is_series_master = true, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&id)
    .bind(&series.rule)
    .execute(change.db())
    .await?;
    let meeting = read(&mut change, &id).await?;
    let events = announced(&meeting, &user.id)?;
    let occurrences: [Value; 0] = [];
    let reply = Reply::json(&json!({"series_id": id, "master": meeting, "occurrences": occurrences}))?.created();
    Ok(change.done(reply, History::Silent(AUDITED), events))
}

// ── A change ─────────────────────────────────────────────────────────────────

pub struct Changes {
    /// Columns in the order of the schema, each with its value as bound and the cast that follows it.
    columns: Vec<(&'static str, Option<String>, &'static str)>,
    status: Option<String>,
    documents: Option<Vec<String>>,
    metadata: Option<Map<String, Value>>,
}

/// A field that may be left out, but whose column takes no null.
fn kept<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(PYTHON),
        sent => Ok(sent.flatten()),
    }
}

impl Input for Changes {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut columns: Vec<(&'static str, Option<String>, &'static str)> = Vec::new();
        for (column, value) in [
            ("meeting_type", kept(fields.get("meeting_type", kind)?.sent())?),
            ("title", kept(fields.get("title", stripped(1, 500))?.sent())?),
            ("meeting_date", kept(fields.get("meeting_date", date)?.sent())?),
        ] {
            if let Some(value) = value {
                columns.push((column, Some(value), ""));
            }
        }
        for (column, sent) in [
            ("location", fields.get("location", stripped(0, 500))?.sent()),
            ("chairperson_id", fields.get("chairperson_id", id)?.sent()),
        ] {
            if let Some(value) = sent {
                columns.push((column, value, ""));
            }
        }
        for (column, value) in [
            ("attendees", kept(fields.get("attendees", list(0, usize::MAX, as_sent(attendee)))?.sent())?),
            ("agenda_items", kept(fields.get("agenda_items", list(0, usize::MAX, as_sent(topic)))?.sent())?),
            ("action_items", kept(fields.get("action_items", list(0, usize::MAX, as_sent(action)))?.sent())?),
        ] {
            if let Some(entries) = value {
                columns.push((column, Some(dumps(&Value::Array(entries))), "::text::json"));
            }
        }
        if let Some(minutes) = fields.get("minutes", stripped(0, 50_000))?.sent() {
            columns.push(("minutes", minutes, ""));
        }
        let status = kept(fields.get("status", status)?.sent())?;
        let mut documents = kept(fields.get("document_ids", list(0, usize::MAX, id))?.sent())?;
        if let Some(documents) = &mut documents {
            let mut seen = std::collections::HashSet::new();
            documents.retain(|document| seen.insert(document.clone()));
        }
        let metadata = kept(fields.get("metadata", record)?.sent())?;
        Ok(Self { columns, status, documents, metadata })
    }
}

/// `_MEETING_STATUS_TRANSITIONS`, without the statuses that nothing can be changed in.
fn may_become(from: &str, to: &str) -> bool {
    from == to
        || matches!(
            (from, to),
            ("draft", "scheduled" | "cancelled")
                | ("scheduled", "in_progress" | "cancelled" | "draft")
                | ("in_progress", "completed" | "cancelled")
        )
}

pub async fn update(ctx: Ctx, user: Principal, asked: Changes, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("meeting_id")?;
    if !is_id(id) {
        return Err(PYTHON);
    }
    let found: Option<(String, String, String, String)> = sqlx::query_as(
        "SELECT project_id, status, meeting_date, COALESCE(metadata::text, '{}') FROM oe_meetings_meeting \
          WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let (project, before, day, metadata) = found.ok_or(PYTHON)?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let closed = matches!(before.as_str(), "completed" | "cancelled");
    if closed || asked.status.as_ref().is_some_and(|to| !may_become(&before, to)) {
        return Err(PYTHON);
    }
    let mut update = Update::new(TABLE);
    for (column, value, cast) in asked.columns {
        update.put(column, value, cast);
    }
    if let Some(status) = asked.status {
        update.put("status", status, "");
    }
    if let Some(documents) = &asked.documents {
        own_documents(&mut change, &project, documents).await?;
        update.put("document_ids", dumps(&json!(documents)), "::text::json");
    }
    if let Some(incoming) = asked.metadata {
        let mut merged: Map<String, Value> = serde_json::from_str::<Value>(&metadata)
            .ok()
            .filter(stored::alike)
            .and_then(|value| value.as_object().cloned())
            .ok_or(PYTHON)?;
        merged.extend(incoming);
        update.put("metadata", dumps(&Value::Object(merged)), "::text::json");
    }
    update.run(id, change.db()).await?;
    let meeting = read(&mut change, id).await?;
    let moved = meeting.status != before || meeting.meeting_date != day;
    let events = if moved { announced(&meeting, &user.id)? } else { Events::Silent("neither status nor day moved") };
    let reply = Reply::json(&meeting)?;
    Ok(change.done(reply, History::Silent("Python writes none for a change"), events))
}
