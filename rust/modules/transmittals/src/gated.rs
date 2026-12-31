//! A transmittal is drafted, changed with its recipients and items, and issued. A refusal that no rule
//! makes is left to Python to word.

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Entry, Event, Events, Fields, History, Input, Module, Principal, Reply, Rule, State,
    Stop, Update, Written,
    body::{id, list, one_of, record, stripped, text},
    json, new_id,
    records::{Kind, missing},
    stored::{Id, alike, failed},
    text::{day, py_strip},
};
use serde_json::{Map, Value, json};
use time::Duration;

use crate::{
    drafted,
    rules::{RULES, Sending, Subject},
    write::{NewRecipient, ROOT, SILENT, unlocked},
};

const PURPOSES: &[&str] =
    &["for_approval", "for_review", "for_information", "for_construction", "for_tender", "for_record"];

pub(crate) fn routes(module: Module) -> Module {
    let update = Access::NoProject { permission: Some("transmittals.update"), reason: ROOT };
    let create = Access::ProjectInBody { permission: Some("transmittals.create"), rule: Rule::Shared };
    module
        .write_body("create_transmittal", Method::POST, "/api/v1/transmittals/", create, State::On, create_transmittal)
        .write_body(
            "update_transmittal",
            Method::PATCH,
            "/api/v1/transmittals/{transmittal_id}",
            update,
            State::On,
            update_transmittal,
        )
        // It tells the recipients, and waits for the proof of the way events take.
        .write(
            "issue_transmittal",
            Method::POST,
            "/api/v1/transmittals/{transmittal_id}/issue/",
            update,
            State::Off,
            issue_transmittal,
        )
}

type Sent<T> = Option<Option<T>>;

struct Draft {
    subject: Option<String>,
    purpose: Option<String>,
    sender: Sent<String>,
    issued: Sent<String>,
    due: Sent<String>,
    note: Sent<String>,
    metadata: Option<Map<String, Value>>,
    recipients: Option<Vec<NewRecipient>>,
    items: Option<Vec<NewItem>>,
}

struct NewItem {
    document: Option<String>,
    revision: Option<String>,
    number: i32,
    description: Option<String>,
    notes: Option<String>,
}

fn recipient(value: &Value) -> Option<NewRecipient> {
    NewRecipient::of(&Fields::of(value)?).ok()
}

fn item(value: &Value) -> Option<NewItem> {
    let number = |value: &Value| value.as_i64().and_then(|n| i32::try_from(n).ok()).filter(|n| *n >= 1);
    let read = |fields: Fields| {
        Ok::<_, Stop>(NewItem {
            document: fields.get("document_id", id)?.optional(),
            revision: fields.get("revision_id", id)?.optional(),
            number: fields.get("item_number", number)?.required()?,
            description: fields.get("description", text(0, 500))?.optional(),
            notes: fields.get("notes", text(0, 5000))?.optional(),
        })
    };
    read(Fields::of(value)?).ok()
}

fn date(value: &Value) -> Option<String> {
    stripped(10, 10)(value).filter(|text| day(text).is_some())
}

/// A column that takes no null: Python fails on one, so the request is left to it.
fn given<T>(sent: Sent<T>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(Stop::Forward("a null for a column that takes none")),
        sent => Ok(sent.flatten()),
    }
}

impl Input for Draft {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            subject: given(fields.get("subject", stripped(1, 500))?.sent())?,
            purpose: given(fields.get("purpose_code", one_of(PURPOSES))?.sent())?,
            sender: fields.get("sender_org_id", id)?.sent(),
            issued: fields.get("issued_date", date)?.sent(),
            due: fields.get("response_due_date", date)?.sent(),
            note: fields.get("cover_note", stripped(0, 5000))?.sent(),
            metadata: given(fields.get("metadata", record)?.sent())?,
            recipients: fields.get("recipients", list(0, usize::MAX, recipient))?.optional(),
            items: fields.get("items", list(0, usize::MAX, item))?.optional(),
        })
    }
}

/// `response_due_error`: an answer is not due before the transmittal is sent.
fn due_in_time(issued: Option<&str>, due: Option<&str>) -> Result<(), Stop> {
    let read = |text: Option<&str>| match text {
        None | Some("") => Ok(None),
        Some(text) => day(text).map(Some).ok_or(Stop::Forward("a stored day Python may refuse")),
    };
    match (read(issued)?, read(due)?) {
        (Some(issued), Some(due)) if due < issued => Err(Stop::Forward("due before it is sent")),
        _ => Ok(()),
    }
}

/// `check_item_scope`: what the items name is in the project.
async fn in_the_project(project: &str, items: &[NewItem], change: &mut Change) -> Result<(), Stop> {
    let documents: Vec<&str> = items.iter().filter_map(|item| item.document.as_deref()).collect();
    let revisions: Vec<&str> = items.iter().filter_map(|item| item.revision.as_deref()).collect();
    let all = missing(change.db(), project, Kind::Document, &documents).await?.is_empty()
        && missing(change.db(), project, Kind::CdeRevision, &revisions).await?.is_empty();
    if all { Ok(()) } else { Err(Stop::Forward("an item of another project")) }
}

async fn add_recipients(transmittal: &str, new: &[NewRecipient], change: &mut Change) -> Result<(), Stop> {
    if new.is_empty() {
        return Ok(());
    }
    let column = |of: fn(&NewRecipient) -> Option<&String>| new.iter().map(of).collect::<Vec<_>>();
    sqlx::query(
        "INSERT INTO oe_transmittals_recipient (id, created_at, updated_at, transmittal_id, recipient_org_id, \
         recipient_user_id, recipient_name, recipient_email, action_required) \
         SELECT r.id, now, now, $1, r.organisation, r.person, r.name, r.email, r.action \
         FROM clock_timestamp() now, unnest($2::text[], $3::text[], $4::text[], $5::text[], $6::text[], $7::text[]) \
         AS r(id, organisation, person, name, email, action)",
    )
    .bind(transmittal)
    .bind(new.iter().map(|_| new_id()).collect::<Vec<_>>())
    .bind(column(|new| new.organisation.as_ref()))
    .bind(column(|new| new.user.as_ref()))
    .bind(column(|new| new.name.as_ref()))
    .bind(column(|new| new.email.as_ref()))
    .bind(column(|new| new.action.as_ref()))
    .execute(change.db())
    .await?;
    Ok(())
}

async fn add_items(transmittal: &str, new: &[NewItem], change: &mut Change) -> Result<(), Stop> {
    if new.is_empty() {
        return Ok(());
    }
    let column = |of: fn(&NewItem) -> Option<&String>| new.iter().map(of).collect::<Vec<_>>();
    sqlx::query(
        "INSERT INTO oe_transmittals_item (id, created_at, updated_at, transmittal_id, document_id, revision_id, \
         item_number, description, notes) \
         SELECT i.id, now, now, $1, i.document, i.revision, i.number, i.description, i.notes \
         FROM clock_timestamp() now, unnest($2::text[], $3::text[], $4::text[], $5::int[], $6::text[], $7::text[]) \
         AS i(id, document, revision, number, description, notes)",
    )
    .bind(transmittal)
    .bind(new.iter().map(|_| new_id()).collect::<Vec<_>>())
    .bind(column(|new| new.document.as_ref()))
    .bind(column(|new| new.revision.as_ref()))
    .bind(new.iter().map(|new| new.number).collect::<Vec<_>>())
    .bind(column(|new| new.description.as_ref()))
    .bind(column(|new| new.notes.as_ref()))
    .execute(change.db())
    .await?;
    Ok(())
}

#[derive(sqlx::FromRow)]
struct Stored {
    project_id: String,
    issued_date: Option<String>,
    response_due_date: Option<String>,
    metadata: Option<String>,
    numbers: Vec<i32>,
}

/// `merge_metadata` of the stored record and the sent one.
fn merged(stored: Option<&str>, sent: Map<String, Value>) -> Result<Map<String, Value>, Stop> {
    let mut record = match stored.map(serde_json::from_str::<Value>) {
        None | Some(Ok(Value::Null)) => Map::new(),
        Some(Ok(Value::Object(fields))) if fields.values().all(alike) => fields,
        _ => return Err(Stop::Forward("a stored record of another shape")),
    };
    record.extend(sent);
    Ok(record)
}

async fn update_transmittal(ctx: Ctx, user: Principal, new: Draft, mut change: Change) -> Result<Written, Stop> {
    let transmittal = unlocked(&ctx, &user, &mut change).await?;
    let old: Stored = sqlx::query_as(
        "SELECT s.project_id, s.issued_date, s.response_due_date, s.metadata::text AS metadata, \
         ARRAY(SELECT i.item_number FROM oe_transmittals_item i WHERE i.transmittal_id = s.id) AS numbers \
         FROM oe_transmittals_transmittal s WHERE s.id = $1",
    )
    .bind(transmittal)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    due_in_time(
        new.issued.as_ref().unwrap_or(&old.issued_date).as_deref(),
        new.due.as_ref().unwrap_or(&old.response_due_date).as_deref(),
    )?;
    if let Some(items) = &new.items {
        in_the_project(&old.project_id, items, &mut change).await?;
    }
    let before = Subject { id: transmittal.to_owned(), numbers: old.numbers, sending: None };
    let numbers = match &new.items {
        Some(items) => items.iter().map(|item| item.number).collect(),
        None => before.numbers.clone(),
    };
    RULES.gate(&ctx, &Subject { id: before.id.clone(), numbers, sending: None }, Some(&before))?;

    let mut update = Update::new("oe_transmittals_transmittal");
    if let Some(subject) = new.subject {
        update.put("subject", subject, "");
    }
    if let Some(purpose) = new.purpose {
        update.put("purpose_code", purpose, "");
    }
    for (column, sent) in [
        ("sender_org_id", new.sender),
        ("issued_date", new.issued),
        ("response_due_date", new.due),
        ("cover_note", new.note),
    ] {
        if let Some(value) = sent {
            update.put(column, value, "");
        }
    }
    if let Some(sent) = new.metadata {
        let record = merged(old.metadata.as_deref(), sent)?;
        update.put("metadata", json::dumps(&Value::Object(record)), "::text::json");
    }
    update.run(transmittal, change.db()).await?;
    if let Some(recipients) = &new.recipients {
        let clear = "DELETE FROM oe_transmittals_recipient WHERE transmittal_id = $1";
        sqlx::query(clear).bind(transmittal).execute(change.db()).await?;
        add_recipients(transmittal, recipients, &mut change).await?;
    }
    if let Some(items) = &new.items {
        let clear = "DELETE FROM oe_transmittals_item WHERE transmittal_id = $1";
        sqlx::query(clear).bind(transmittal).execute(change.db()).await?;
        add_items(transmittal, items, &mut change).await?;
    }
    let reply = Reply::json(&drafted(transmittal, change.db()).await?)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

struct New {
    project: String,
    subject: String,
    purpose: String,
    sender: Option<String>,
    issued: Option<String>,
    due: Option<String>,
    note: Option<String>,
    metadata: Map<String, Value>,
    recipients: Vec<NewRecipient>,
    items: Vec<NewItem>,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let new = Self {
            project: fields.get("project_id", id)?.required()?,
            subject: fields.get("subject", stripped(1, 500))?.required()?,
            purpose: fields.get("purpose_code", one_of(PURPOSES))?.required()?,
            sender: fields.get("sender_org_id", id)?.optional(),
            issued: fields.get("issued_date", date)?.optional(),
            due: fields.get("response_due_date", date)?.optional(),
            note: fields.get("cover_note", stripped(0, 5000))?.optional(),
            metadata: fields.get("metadata", record)?.or(Map::new())?,
            recipients: fields.get("recipients", list(0, usize::MAX, recipient))?.or(Vec::new())?,
            items: fields.get("items", list(0, usize::MAX, item))?.or(Vec::new())?,
        };
        due_in_time(new.issued.as_deref(), new.due.as_deref())?;
        Ok(new)
    }
}

/// `_resolve_response_due_date`: the day sent, or so many days after the issue as the metadata says.
fn due_date(new: &New) -> Result<Option<String>, Stop> {
    if new.due.is_some() {
        return Ok(new.due.clone());
    }
    let (Some(issued), Some(period)) = (&new.issued, new.metadata.get("response_period_days")) else {
        return Ok(None);
    };
    let days = match period {
        Value::Number(days) if !days.is_f64() => days.as_i64().filter(|days| (0..=100_000).contains(days)),
        Value::Bool(_) => None,
        _ => return Ok(None),
    };
    let due = day(issued).zip(days).and_then(|(issued, days)| issued.checked_add(Duration::days(days)));
    due.filter(|due| due.year() <= 9999)
        .map(|due| Some(due.to_string()))
        .ok_or(Stop::Forward("a period Python may refuse"))
}

/// The prefix of the numbers of a project and the width of their counter, `_numbering_config`.
fn numbering(metadata: &Map<String, Value>) -> Result<(&str, usize), Stop> {
    let prefix = metadata.get("numbering_prefix").and_then(Value::as_str).map(py_strip).filter(|text| !text.is_empty());
    let width = match metadata.get("numbering_pad") {
        Some(Value::Bool(_)) => return Err(Stop::Forward("a width that is a yes or a no")),
        Some(Value::Number(width)) if !width.is_f64() => match width.as_i64() {
            Some(width @ 1..=50) => usize::try_from(width).unwrap_or(3),
            Some(..=0) => 3,
            _ => return Err(Stop::Forward("a number too long for its column")),
        },
        _ => 3,
    };
    Ok((prefix.unwrap_or("TR"), width))
}

/// The number after the highest one of the shape `<prefix>-<digits>`.
fn next_number(numbers: &[String], prefix: &str, width: usize) -> Result<String, Stop> {
    let mut highest = 0_u64;
    for number in numbers {
        let counter = py_strip(number).strip_prefix(prefix).and_then(|rest| rest.strip_prefix('-'));
        if let Some(digits) = counter.filter(|text| !text.is_empty() && text.chars().all(char::is_numeric)) {
            highest = highest.max(digits.parse().map_err(|_| Stop::Forward("a number out of the ordinary"))?);
        }
    }
    let next = highest.checked_add(1).ok_or(Stop::Forward("a number out of the ordinary"))?;
    Ok(format!("{prefix}-{next:0width$}"))
}

/// `org_of_user`: the organisation the user acts for in the project.
async fn sender(project: &str, user: &Principal, change: &mut Change) -> Result<Option<(Id, String, String)>, Stop> {
    sqlx::query_as(
        "SELECT o.id, o.code, o.name FROM oe_cde_project_org o JOIN oe_teams_membership m ON m.team_id = o.team_id \
         WHERE o.project_id = $1 AND o.status IN ('invited', 'active') AND m.user_id = $2 \
         ORDER BY o.id COLLATE \"C\" LIMIT 1",
    )
    .bind(project)
    .bind(&user.id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)
}

async fn create_transmittal(ctx: Ctx, user: Principal, mut new: New, mut change: Change) -> Result<Written, Stop> {
    let due = due_date(&new)?;
    in_the_project(&new.project, &new.items, &mut change).await?;
    let numbers = new.items.iter().map(|item| item.number).collect();
    RULES.gate(&ctx, &Subject { id: String::new(), numbers, sending: None }, None)?;

    let numbers: Vec<String> =
        sqlx::query_scalar("SELECT transmittal_number FROM oe_transmittals_transmittal WHERE project_id = $1")
            .bind(&new.project)
            .fetch_all(change.db())
            .await?;
    let (prefix, width) = numbering(&new.metadata)?;
    let number = next_number(&numbers, prefix, width)?;
    if new.sender.is_none()
        && let Some((organisation, code, name)) = sender(&new.project, &user, &mut change).await?
    {
        new.sender = Some(organisation.0);
        new.metadata.insert("originator_code".into(), code.into());
        new.metadata.insert("sender_org_name".into(), name.into());
    }
    let id = new_id();
    // A number somebody else takes at the same time breaks the unique key, and Python tries again.
    sqlx::query(
        "INSERT INTO oe_transmittals_transmittal (id, created_at, updated_at, project_id, transmittal_number, subject, \
         sender_org_id, purpose_code, issued_date, response_due_date, status, cover_note, is_locked, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, 'draft', $9, false, $10, $11::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(number)
    .bind(new.subject)
    .bind(new.sender)
    .bind(new.purpose)
    .bind(new.issued)
    .bind(due)
    .bind(new.note)
    .bind(&user.id)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await?;
    add_recipients(&id, &new.recipients, &mut change).await?;
    add_items(&id, &new.items, &mut change).await?;
    let reply = Reply::json(&drafted(&id, change.db()).await?)?.ordered_as(&new.metadata)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

#[derive(sqlx::FromRow)]
struct Issued {
    project_id: Id,
    transmittal_number: String,
    subject: String,
    status: String,
    response_due_date: Option<String>,
    created_by: Option<Id>,
}

#[derive(sqlx::FromRow)]
struct Line {
    item_number: i32,
    revision: bool,
    document: bool,
    description: Option<String>,
}

#[derive(sqlx::FromRow)]
struct Addressee {
    recipient_user_id: Option<Id>,
    organisation: bool,
    recipient_name: Option<String>,
    recipient_email: Option<String>,
    action_required: Option<String>,
}

fn filled(text: Option<&String>) -> bool {
    text.is_some_and(|text| !py_strip(text).is_empty())
}

async fn issue_transmittal(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let transmittal = unlocked(&ctx, &user, &mut change).await?;
    let old: Issued = sqlx::query_as(
        "SELECT project_id, transmittal_number, subject, status, response_due_date, created_by \
         FROM oe_transmittals_transmittal WHERE id = $1",
    )
    .bind(transmittal)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let items: Vec<Line> = sqlx::query_as(
        "SELECT item_number, revision_id IS NOT NULL AS revision, document_id IS NOT NULL AS document, description \
         FROM oe_transmittals_item WHERE transmittal_id = $1",
    )
    .bind(transmittal)
    .fetch_all(change.db())
    .await?;
    let recipients: Vec<Addressee> = sqlx::query_as(
        "SELECT recipient_user_id, recipient_org_id IS NOT NULL AS organisation, recipient_name, recipient_email, \
         action_required FROM oe_transmittals_recipient WHERE transmittal_id = $1",
    )
    .bind(transmittal)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    if items.is_empty() || recipients.is_empty() {
        return Err(Stop::Forward("nothing to send, or nobody to send it to"));
    }
    if items.iter().any(|item| item.revision) {
        return Err(Stop::Forward("revisions that other modules have a say in"));
    }
    let bare = items.iter().filter(|item| !item.document && !filled(item.description.as_ref()));
    let reached = |to: &Addressee| {
        to.organisation
            || to.recipient_user_id.is_some()
            || filled(to.recipient_email.as_ref())
            || filled(to.recipient_name.as_ref())
    };
    let sending = Sending {
        bare: bare.map(|item| item.item_number).collect(),
        unnamed: recipients.iter().filter(|to| !reached(to)).count(),
        asked: recipients.iter().filter(|to| filled(to.action_required.as_ref())).count(),
        due: filled(old.response_due_date.as_ref()),
    };
    let numbers = items.iter().map(|item| item.item_number).collect();
    RULES.gate(&ctx, &Subject { id: transmittal.to_owned(), numbers, sending: Some(sending) }, None)?;

    let mut update = Update::new("oe_transmittals_transmittal");
    update.put("status", "issued", "");
    update.put("is_locked", true, "");
    update.put("issued_date", change.now().await?.replace('Z', "+00:00"), "");
    update.run(transmittal, change.db()).await?;

    let people: Vec<String> = recipients.into_iter().filter_map(|to| to.recipient_user_id).map(|id| id.0).collect();
    let mut metadata = Map::new();
    metadata.insert("transmittal_number".into(), old.transmittal_number.as_str().into());
    metadata.insert("recipient_count".into(), people.len().into());
    let row = Activity {
        entity_type: "transmittal",
        entity_id: transmittal.to_owned(),
        action: "status_changed",
        module: Some("transmittals"),
        metadata,
    };
    let history = History::Full(Box::new(Entry {
        before: Some(json!({"status": old.status, "is_locked": false})),
        after: Some(json!({"status": "issued", "is_locked": true})),
        from: Some(old.status),
        to: Some("issued".into()),
        reason: Some("Transmittal issued".into()),
        parent: Some(("project", old.project_id.0.clone())),
        // Python names who drafted it.
        actor: old.created_by.map(|id| id.0),
        ..Entry::of(row)
    }));
    let told = |person: String| Event {
        name: "transmittal.issued",
        source_module: "oe_transmittals",
        object: format!("transmittal:{transmittal}"),
        data: json!({
            "transmittal_id": transmittal,
            "project_id": old.project_id.0,
            "recipient_user_id": person,
            "code": old.transmittal_number,
            "title": old.subject,
        }),
    };
    let events = if people.is_empty() {
        Events::Silent("no recipient is a user")
    } else {
        Events::Send(people.into_iter().map(told).collect())
    };
    let reply = Reply::json(&drafted(transmittal, change.db()).await?)?;
    Ok(change.done(reply, history, events))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn new(change: Value) -> New {
        let mut sent = json!({
            "project_id": "7a2e0000-0000-4000-800c-000000000001", "subject": "S", "purpose_code": "for_review",
        });
        sent.as_object_mut().unwrap().extend(change.as_object().unwrap().clone());
        let fields = Fields::of(&sent).unwrap();
        New {
            project: String::new(),
            subject: String::new(),
            purpose: String::new(),
            sender: None,
            issued: fields.get("issued_date", date).unwrap().optional(),
            due: fields.get("response_due_date", date).unwrap().optional(),
            note: None,
            metadata: fields.get("metadata", record).unwrap().or(Map::new()).unwrap(),
            recipients: Vec::new(),
            items: Vec::new(),
        }
    }

    #[test]
    fn an_answer_is_due_a_period_after_the_issue() {
        let due = |days: Value| {
            due_date(&new(json!({"issued_date": "2026-02-20", "metadata": {"response_period_days": days}})))
        };
        assert_eq!(due(json!(10)).unwrap().unwrap(), "2026-03-02");
        assert_eq!(due(json!(0)).unwrap().unwrap(), "2026-02-20");
        assert_eq!(due(json!("10")).unwrap(), None);
        assert!(due(json!(-1)).is_err() && due(json!(true)).is_err());
        assert_eq!(due_date(&new(json!({"metadata": {"response_period_days": -1}}))).unwrap(), None);
        let both = json!({"response_due_date": "2026-05-06", "metadata": {"response_period_days": 1}});
        assert_eq!(due_date(&new(both)).unwrap().unwrap(), "2026-05-06");
    }

    #[test]
    fn a_number_follows_the_highest_of_its_kind() {
        let numbers = ["TR-002", "TR-999", "TR-2026-003", "X-7", "TR-", " TR-10 "].map(str::to_owned);
        assert_eq!(next_number(&numbers, "TR", 3).unwrap(), "TR-1000");
        assert_eq!(next_number(&numbers, "X", 5).unwrap(), "X-00008");
        assert_eq!(next_number(&[], "TR", 3).unwrap(), "TR-001");
    }

    #[test]
    fn a_project_may_number_its_own_way() {
        let read =
            |metadata: Value| numbering(metadata.as_object().unwrap()).map(|(prefix, pad)| (prefix.to_owned(), pad));
        assert_eq!(read(json!({})).unwrap(), ("TR".to_owned(), 3));
        assert_eq!(read(json!({"numbering_prefix": " P1 ", "numbering_pad": 5})).unwrap(), ("P1".to_owned(), 5));
        assert_eq!(read(json!({"numbering_prefix": " ", "numbering_pad": 0})).unwrap(), ("TR".to_owned(), 3));
        assert!(read(json!({"numbering_pad": true})).is_err());
    }

    #[test]
    fn an_answer_is_not_due_before_the_sending() {
        assert!(due_in_time(Some("2026-05-06"), Some("2026-05-06")).is_ok());
        assert!(due_in_time(None, Some("2026-05-06")).is_ok());
        assert!(due_in_time(Some("2026-05-06"), Some("2026-05-05")).is_err());
        assert!(due_in_time(Some("soon"), None).is_err());
    }

    #[test]
    fn an_item_has_a_number_from_one_on() {
        assert_eq!(item(&json!({"item_number": 2, "notes": " a "})).unwrap().notes.unwrap(), " a ");
        for wrong in [json!({}), json!({"item_number": 0}), json!({"item_number": 3_000_000_000_i64}), json!([])] {
            assert!(item(&wrong).is_none(), "{wrong}");
        }
    }
}
