//! A draft is changed, and its recipients and items replaced. A refusal that no rule makes is left to
//! Python to word.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{id, list, one_of, record, stripped, text},
    json, new_id,
    stored::{alike, failed},
    text::day,
};
use serde_json::{Map, Value};

use crate::{
    drafted,
    rules::{RULES, Subject},
    write::{NewRecipient, ROOT, SILENT, unlocked},
};

const PURPOSES: &[&str] =
    &["for_approval", "for_review", "for_information", "for_construction", "for_tender", "for_record"];

pub(crate) fn routes(module: Module) -> Module {
    let update = Access::NoProject { permission: Some("transmittals.update"), reason: ROOT };
    module.write_body(
        "update_transmittal",
        Method::PATCH,
        "/api/v1/transmittals/{transmittal_id}",
        update,
        State::On,
        update_transmittal,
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
    if documents.is_empty() && revisions.is_empty() {
        return Ok(());
    }
    let all: bool = sqlx::query_scalar(
        "SELECT NOT EXISTS (SELECT 1 FROM unnest($2::text[]) AS n(id) WHERE NOT EXISTS \
         (SELECT 1 FROM oe_documents_document d WHERE d.id = n.id AND d.project_id = $1)) \
         AND NOT EXISTS (SELECT 1 FROM unnest($3::text[]) AS n(id) WHERE NOT EXISTS \
         (SELECT 1 FROM oe_cde_revision r JOIN oe_cde_container c ON c.id = r.container_id \
          WHERE r.id = n.id AND c.project_id = $1))",
    )
    .bind(project)
    .bind(documents)
    .bind(revisions)
    .fetch_one(change.db())
    .await?;
    if all { Ok(()) } else { Err(Stop::Forward("an item of another project")) }
}

async fn replace_recipients(transmittal: &str, new: &[NewRecipient], change: &mut Change) -> Result<(), Stop> {
    sqlx::query("DELETE FROM oe_transmittals_recipient WHERE transmittal_id = $1")
        .bind(transmittal)
        .execute(change.db())
        .await?;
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

async fn replace_items(transmittal: &str, new: &[NewItem], change: &mut Change) -> Result<(), Stop> {
    sqlx::query("DELETE FROM oe_transmittals_item WHERE transmittal_id = $1")
        .bind(transmittal)
        .execute(change.db())
        .await?;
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
    let before = Subject { id: transmittal.to_owned(), numbers: old.numbers };
    let numbers = match &new.items {
        Some(items) => items.iter().map(|item| item.number).collect(),
        None => before.numbers.clone(),
    };
    RULES.gate(&ctx, &Subject { id: before.id.clone(), numbers }, Some(&before))?;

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
        replace_recipients(transmittal, recipients, &mut change).await?;
    }
    if let Some(items) = &new.items {
        replace_items(transmittal, items, &mut change).await?;
    }
    let reply = Reply::json(&drafted(transmittal, change.db()).await?)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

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
