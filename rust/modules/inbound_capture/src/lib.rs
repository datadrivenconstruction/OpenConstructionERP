//! The messages a project has captured, newest first. The gateways themselves stay in Python.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop,
    ask::whole,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("inbound.read"), rule: Rule::Shared };
    Module::new("inbound_capture")
        .get("captured", "/api/v1/inbound-capture/projects/{project_id}/captured", of_project, State::On, captured)
        .reading(|ctx| page(ctx).map(drop))
}

#[derive(Serialize)]
struct Attachment {
    filename: String,
    content_type: String,
    size_bytes: i64,
    storage_hint: Option<String>,
}

#[derive(Serialize)]
struct Message {
    correspondence_id: Id,
    project_id: String,
    reference_number: String,
    channel: String,
    external_message_id: String,
    idempotency_key: String,
    direction: &'static str,
    sender: String,
    recipients: Vec<String>,
    sent_at: String,
    subject: String,
    body: String,
    in_reply_to: Option<String>,
    attachments: Vec<Attachment>,
    raw_refs: Vec<String>,
    deduplicated: bool,
}

#[derive(Serialize)]
struct Captured {
    items: Vec<Message>,
    total: i64,
}

#[derive(sqlx::FromRow)]
struct Row {
    total: i64,
    id: Option<Id>,
    reference_number: Option<String>,
    subject: Option<String>,
    notes: Option<String>,
    envelope: Option<Stored<Record>>,
    tied: Option<bool>,
}

/// One row even for an empty page, as the total is always answered.
const CAPTURED: &str = "WITH captured AS MATERIALIZED (\
    SELECT id, metadata::jsonb -> 'inbound_capture' AS envelope, created_at, \
    count(*) OVER (PARTITION BY created_at) > 1 AS tied FROM oe_correspondence_correspondence \
    WHERE project_id = $1 AND direction = 'incoming' \
    AND jsonb_typeof(metadata::jsonb -> 'inbound_capture') = 'object' \
    AND metadata::jsonb -> 'inbound_capture' <> '{}'), \
    page AS (SELECT * FROM captured ORDER BY created_at DESC LIMIT $2 OFFSET $3) \
    SELECT (SELECT count(*) FROM captured) AS total, c.id, c.reference_number, c.subject, c.notes, \
    page.envelope::text AS envelope, page.tied \
    FROM (SELECT 1) AS always LEFT JOIN page ON true \
    LEFT JOIN oe_correspondence_correspondence c ON c.id = page.id ORDER BY page.created_at DESC";

fn page(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    Ok((whole(ctx, "limit", 1, 200)?.unwrap_or(50), whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0)))
}

fn odd() -> Stop {
    Stop::Forward("a stored message of another shape")
}

/// `value or None` for a text.
fn word(fields: &mut Record, name: &str) -> Result<Option<String>, Stop> {
    match fields.remove(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok((!text.is_empty()).then_some(text)),
        Some(_) => Err(odd()),
    }
}

fn items(fields: &mut Record, name: &str) -> Vec<Value> {
    match fields.remove(name) {
        Some(Value::Array(items)) => items,
        _ => Vec::new(),
    }
}

fn texts(fields: &mut Record, name: &str) -> Result<Vec<String>, Stop> {
    let text = |item| if let Value::String(text) = item { Ok(text) } else { Err(odd()) };
    items(fields, name).into_iter().map(text).collect()
}

fn attachment(mut fields: Record) -> Result<Attachment, Stop> {
    let size_bytes = match fields.get("size_bytes") {
        None | Some(Value::Null) => 0,
        Some(size) => size.as_i64().ok_or_else(odd)?,
    };
    Ok(Attachment {
        filename: word(&mut fields, "filename")?.unwrap_or_default(),
        content_type: word(&mut fields, "content_type")?.unwrap_or_default(),
        size_bytes,
        storage_hint: word(&mut fields, "storage_hint")?,
    })
}

fn message(project: &str, id: Id, row: Row) -> Result<Message, Stop> {
    if row.tied == Some(true) {
        return Err(Stop::Forward("messages of one moment have no order"));
    }
    let mut envelope = row.envelope.ok_or_else(odd)?.0;
    let mut text = |name| word(&mut envelope, name).map(Option::unwrap_or_default);
    let (channel, external_message_id) = (text("channel")?, text("external_message_id")?);
    let (idempotency_key, sender, sent_at) = (text("idempotency_key")?, text("sender")?, text("sent_at")?);
    let files = items(&mut envelope, "attachments").into_iter().filter_map(|item| match item {
        Value::Object(fields) => Some(attachment(fields)),
        _ => None,
    });
    Ok(Message {
        correspondence_id: id,
        project_id: project.to_owned(),
        reference_number: row.reference_number.unwrap_or_default(),
        channel,
        external_message_id,
        idempotency_key,
        direction: "incoming",
        sender,
        attachments: files.collect::<Result<_, _>>()?,
        recipients: texts(&mut envelope, "recipients")?,
        sent_at,
        subject: row.subject.unwrap_or_default(),
        body: row.notes.unwrap_or_default(),
        in_reply_to: word(&mut envelope, "in_reply_to")?,
        raw_refs: texts(&mut envelope, "raw_refs")?,
        deduplicated: false,
    })
}

async fn captured(ctx: Ctx, _: Principal) -> Outcome {
    let (project, (limit, offset)) = (ctx.project()?, page(&ctx)?);
    let rows: Vec<Row> =
        sqlx::query_as(CAPTURED).bind(project).bind(limit).bind(offset).fetch_all(&ctx.pool).await.map_err(failed)?;
    let total = rows.first().map_or(0, |row| row.total);
    let mut items = Vec::with_capacity(rows.len());
    for mut row in rows {
        if let Some(id) = row.id.take() {
            items.push(message(project, id, row)?);
        }
    }
    Reply::json(&Captured { items, total })
}
