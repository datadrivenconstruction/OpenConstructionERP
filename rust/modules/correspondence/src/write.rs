//! An entry of the register is filed and changed.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop,
    Update, Written,
    body::{id, list, one_of, record, stripped},
    json, new_id, projects,
    text::day,
};
use serde_json::{Map, Value, json};
use time::OffsetDateTime;

use crate::{
    Entry, ONE, ONE_LOCKED, Row,
    rules::{RULES, Subject},
};

const DIRECTIONS: &[&str] = &["incoming", "outgoing"];
const KINDS: &[&str] = &["letter", "email", "notice", "memo", "report"];
const STATUSES: &[&str] = &["open", "awaiting_response", "responded", "closed"];

pub fn declare(module: Module) -> Module {
    let of_body = Access::ProjectInBody { permission: Some("correspondence.create"), rule: Rule::Shared };
    let by_id = Access::NoProject {
        permission: Some("correspondence.update"),
        reason: "the handler checks the project the entry belongs to",
    };
    module
        .write_body("create", Method::POST, "/api/v1/correspondence/", of_body, State::On, create)
        .write_body("update", Method::PATCH, "/api/v1/correspondence/{correspondence_id}", by_id, State::On, update)
        .write(
            "delete_correspondence",
            Method::DELETE,
            "/api/v1/correspondence/{correspondence_id}",
            Access::NoProject {
                permission: Some("correspondence.delete"),
                reason: "the handler checks the project the entry belongs to",
            },
            State::On,
            delete_correspondence,
        )
}

async fn delete_correspondence(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("correspondence_id")?.to_owned();
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_correspondence_correspondence WHERE id = $1 FOR UPDATE")
            .bind(&id)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or(Stop::Forward("no such entry"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_correspondence_correspondence WHERE id = $1").bind(&id).execute(change.db()).await?;
    let events = Events::Send(vec![Event {
        name: "correspondence.deleted",
        source_module: "oe_correspondence",
        object: format!("correspondence:{id}"),
        data: json!({"project_id": project, "correspondence_id": id}),
    }]);
    Ok(done(change, Reply::nothing(), events))
}

fn done(change: Change, reply: Reply, events: Events) -> Written {
    change.done(reply, History::Silent("Python writes no history of the register"), events)
}

/// `created` and `updated` tell the same.
fn told(name: &'static str, entry: &Entry) -> Events {
    Events::Send(vec![Event {
        name,
        source_module: "oe_correspondence",
        object: format!("correspondence:{}", entry.id),
        data: json!({
            "project_id": entry.project_id,
            "correspondence_id": entry.id,
            "reference_number": entry.reference_number,
        }),
    }])
}

/// `^\d{4}-\d{2}-\d{2}$`. A day that no calendar has is Python's.
fn date(value: &Value) -> Option<String> {
    stripped(10, 10)(value).filter(|text| day(text).is_some())
}

fn any_text(value: &Value) -> Option<String> {
    stripped(0, usize::MAX)(value)
}

fn texts(value: &Value) -> Option<Vec<String>> {
    list(0, usize::MAX, any_text)(value)
}

/// `_sanitize_email_header_value`: without control characters, words one space apart.
fn subject(value: &Value) -> Option<String> {
    let text: String = stripped(1, 500)(value)?.chars().filter(|c| *c == '\t' || *c >= ' ').collect();
    Some(words(&text)).filter(|text| !text.is_empty())
}

/// `_sanitize_readable_text`: a control character becomes a space.
fn clause(value: &Value) -> Option<String> {
    let text = stripped(0, 120)(value)?;
    Some(words(&text.replace(|c: char| c < ' ' && c != '\t', " ")))
}

fn words(text: &str) -> String {
    text.split_whitespace().collect::<Vec<_>>().join(" ")
}

pub struct NewEntry {
    project: String,
    seen: Subject,
    subject: String,
    from: Option<String>,
    to: Vec<String>,
    documents: Vec<String>,
    transmittal: Option<String>,
    rfi: Option<String>,
    status: String,
    notes: Option<String>,
    metadata: Map<String, Value>,
}

impl Input for NewEntry {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            seen: Subject {
                id: String::new(),
                direction: fields.get("direction", one_of(DIRECTIONS))?.required()?,
                kind: fields.get("correspondence_type", one_of(KINDS))?.required()?,
                sent: fields.get("date_sent", date)?.optional(),
                received: fields.get("date_received", date)?.optional(),
                due: fields.get("response_required_by", date)?.optional(),
                clause: fields.get("contract_clause_ref", clause)?.optional().filter(|text| !text.is_empty()),
            },
            subject: fields.get("subject", subject)?.required()?,
            from: fields.get("from_contact_id", any_text)?.optional(),
            to: fields.get("to_contact_ids", texts)?.or(Vec::new())?,
            documents: fields.get("linked_document_ids", texts)?.or(Vec::new())?,
            transmittal: fields.get("linked_transmittal_id", any_text)?.optional(),
            rfi: fields.get("linked_rfi_id", any_text)?.optional(),
            status: fields.get("status", one_of(STATUSES))?.or("open".to_owned())?,
            notes: fields.get("notes", stripped(0, 5000))?.optional(),
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

/// The number an entry has in its project: the digits its last part begins with.
fn ordinal(reference: &str) -> Result<u64, Stop> {
    let last = reference.rsplit('-').next().unwrap_or_default();
    let digits: String = last.chars().take_while(|c| c.is_numeric()).collect();
    if digits.is_empty() {
        return Ok(0);
    }
    digits.parse().map_err(|_| Stop::Forward("a number that Python reads in another way"))
}

/// One more than the highest number in use. Of two requests at once the table refuses the second,
/// and Python then finds a number for it.
async fn next_reference(project: &str, change: &mut Change) -> Result<String, Stop> {
    let taken: Vec<String> =
        sqlx::query_scalar("SELECT reference_number FROM oe_correspondence_correspondence WHERE project_id = $1")
            .bind(project)
            .fetch_all(change.db())
            .await?;
    let mut highest = 0;
    for reference in &taken {
        highest = ordinal(reference)?.max(highest);
    }
    Ok(format!("COR-{:03}", highest.saturating_add(1)))
}

async fn create(ctx: Ctx, user: Principal, new: NewEntry, mut change: Change) -> Result<Written, Stop> {
    let metadata = Value::Object(new.metadata);
    RULES.gate(&ctx, &new.seen, None)?;
    let reference = next_reference(&new.project, &mut change).await?;
    let (id, seen) = (new_id(), new.seen);
    sqlx::query(
        "INSERT INTO oe_correspondence_correspondence (id, created_at, updated_at, project_id, reference_number, \
         direction, subject, from_contact_id, to_contact_ids, date_sent, date_received, correspondence_type, \
         linked_document_ids, linked_transmittal_id, linked_rfi_id, status, response_required_by, \
         contract_clause_ref, notes, created_by, attachments, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::json, $8, $9, $10, $11::text::json, $12, $13, $14, $15, $16, \
         $17, $18, '[]'::json, $19::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(reference)
    .bind(seen.direction)
    .bind(new.subject)
    .bind(new.from)
    .bind(json::dumps(&json!(new.to)))
    .bind(seen.sent)
    .bind(seen.received)
    .bind(seen.kind)
    .bind(json::dumps(&json!(new.documents)))
    .bind(new.transmittal)
    .bind(new.rfi)
    .bind(new.status)
    .bind(seen.due)
    .bind(seen.clause)
    .bind(new.notes)
    .bind(&user.id)
    .bind(json::dumps(&metadata))
    .execute(change.db())
    .await?;
    let entry = stored(&id, &mut change).await?;
    let (reply, events) =
        (Reply::json(&entry)?.ordered_as(&metadata)?.created(), told("correspondence.created", &entry));
    Ok(done(change, reply, events))
}

async fn stored(id: &str, change: &mut Change) -> Result<Entry, Stop> {
    let row: Row = sqlx::query_as(ONE).bind(id).fetch_one(change.db()).await?;
    Entry::new(row, OffsetDateTime::now_utc().date())
}

type Sent<T> = Option<Option<T>>;

pub struct EntryFields {
    direction: Sent<String>,
    kind: Sent<String>,
    sent: Sent<String>,
    received: Sent<String>,
    due: Sent<String>,
    clause: Sent<String>,
    subject: Sent<String>,
    status: Sent<String>,
    lists: [(&'static str, Sent<Vec<String>>); 2],
    /// Texts the rules do not look at, which take a null.
    texts: [(&'static str, Sent<String>); 4],
    metadata: Sent<Map<String, Value>>,
}

impl Input for EntryFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let text = |name: &'static str| Ok::<_, Stop>((name, fields.get(name, any_text)?.sent()));
        let several = |name: &'static str| Ok::<_, Stop>((name, fields.get(name, texts)?.sent()));
        let clause = fields.get("contract_clause_ref", clause)?.sent();
        Ok(Self {
            direction: fields.get("direction", one_of(DIRECTIONS))?.sent(),
            kind: fields.get("correspondence_type", one_of(KINDS))?.sent(),
            sent: fields.get("date_sent", date)?.sent(),
            received: fields.get("date_received", date)?.sent(),
            due: fields.get("response_required_by", date)?.sent(),
            clause: clause.map(|clause| clause.filter(|text| !text.is_empty())),
            subject: fields.get("subject", subject)?.sent(),
            status: fields.get("status", one_of(STATUSES))?.sent(),
            lists: [several("to_contact_ids")?, several("linked_document_ids")?],
            texts: [
                text("from_contact_id")?,
                text("linked_transmittal_id")?,
                text("linked_rfi_id")?,
                ("notes", fields.get("notes", stripped(0, 5000))?.sent()),
            ],
            metadata: fields.get("metadata", record)?.sent(),
        })
    }
}

/// A column that takes no null: Python fails on one, so the request is left to it.
fn given<T>(sent: Sent<T>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(Stop::Forward("a null for a column that takes none")),
        sent => Ok(sent.flatten()),
    }
}

async fn update(ctx: Ctx, user: Principal, new: EntryFields, mut change: Change) -> Result<Written, Stop> {
    let row: Option<Row> =
        sqlx::query_as(ONE_LOCKED).bind(ctx.id("correspondence_id")?).fetch_optional(change.db()).await?;
    let row = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Correspondence not found"))?;
    projects::check(&ctx.pool, &row.project_id, &user, Rule::Shared).await?;
    let before = Subject {
        id: row.id.clone(),
        direction: row.direction,
        kind: row.correspondence_type,
        sent: row.date_sent,
        received: row.date_received,
        due: row.response_required_by,
        clause: row.contract_clause_ref,
    };
    let mut after = before.clone();
    let mut update = Update::new("oe_correspondence_correspondence");
    if let Some(direction) = given(new.direction)? {
        after.direction.clone_from(&direction);
        update.put("direction", direction, "");
    }
    if let Some(kind) = given(new.kind)? {
        after.kind.clone_from(&kind);
        update.put("correspondence_type", kind, "");
    }
    for (column, seen, sent) in [
        ("date_sent", &mut after.sent, new.sent),
        ("date_received", &mut after.received, new.received),
        ("response_required_by", &mut after.due, new.due),
        ("contract_clause_ref", &mut after.clause, new.clause),
    ] {
        if let Some(value) = sent {
            seen.clone_from(&value);
            update.put(column, value, "");
        }
    }
    if update.changes() {
        RULES.gate(&ctx, &after, Some(&before))?;
    }
    if let Some(subject) = given(new.subject)? {
        update.put("subject", subject, "");
    }
    if let Some(status) = given(new.status)? {
        update.put("status", status, "");
    }
    for (column, sent) in new.lists {
        if let Some(values) = given(sent)? {
            update.put(column, json::dumps(&json!(values)), "::text::json");
        }
    }
    for (column, sent) in new.texts {
        if let Some(value) = sent {
            update.put(column, value, "");
        }
    }
    if let Some(sent) = given(new.metadata)? {
        let mut merged = json::record(&row.metadata)?;
        merged.extend(sent);
        update.put("metadata", json::dumps(&Value::Object(merged)), "::text::json");
    }
    let changed = update.changes();
    update.run(&row.id, change.db()).await?;
    let entry = stored(&row.id, &mut change).await?;
    let events =
        if changed { told("correspondence.updated", &entry) } else { Events::Silent("nothing was sent to change") };
    let reply = Reply::json(&entry)?;
    Ok(done(change, reply, events))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn numbers_count_on_from_the_last_part() {
        for (reference, number) in [("COR-007", 7), ("COR-1000", 1000), ("COR-007-A", 0), ("B-12x3", 12), ("", 0)] {
            assert_eq!(ordinal(reference).unwrap(), number, "{reference}");
        }
        assert!(ordinal("COR-²").is_err());
    }

    #[test]
    fn a_subject_has_no_line_breaks() {
        assert_eq!(subject(&json!("  Pay\r\nBcc: x\t now ")).unwrap(), "PayBcc: x now");
        assert_eq!(subject(&json!("\u{1}")), None);
        assert_eq!(clause(&json!("NEC\r\ncl. 61.3")).unwrap(), "NEC cl. 61.3");
        assert_eq!(date(&json!("2026-02-30")), None);
    }
}
