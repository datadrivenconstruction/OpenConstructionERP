//! A topic is raised, changed and removed. BCF keeps no history of it and tells nobody. A topic
//! that is not found, one whose snapshots lie in storage and federated references stay in Python.

use oe_core::{
    Change, Ctx, Events, Field, Fields, History, Input, Principal, Reply, Stop, Update, Written,
    body::{self, Moment, list, text},
    json as python_json, moment, new_id,
};
use serde_json::{Value, json};

use crate::{TOPIC, plain};

/// What both bodies hold. A field that was not sent is `None`, one sent as `null` is `Some(None)`.
pub(crate) struct Sent {
    title: Option<String>,
    description: Option<Option<String>>,
    topic_type: Option<Option<String>>,
    topic_status: Option<String>,
    priority: Option<Option<String>>,
    stage: Option<Option<String>>,
    assigned_to: Option<Option<String>>,
    labels: Option<Vec<String>>,
    reference_links: Option<Vec<String>>,
    due_date: Option<Option<Moment>>,
}

/// A field Python does not let be cleared.
fn kept<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Is(value) => Ok(Some(value)),
        Field::Absent => Ok(None),
        Field::Null => Err(Stop::Forward("Python says that the field cannot be cleared")),
    }
}

impl Sent {
    fn read(fields: &Fields, least_status: usize) -> Result<Self, Stop> {
        let words = || list(0, usize::MAX, text(0, usize::MAX));
        Ok(Self {
            title: kept(fields.get("title", text(1, 500))?)?,
            description: fields.get("description", text(0, usize::MAX))?.sent(),
            topic_type: fields.get("topic_type", text(0, 100))?.sent(),
            topic_status: kept(fields.get("topic_status", text(least_status, 100))?)?,
            priority: fields.get("priority", text(0, 100))?.sent(),
            stage: fields.get("stage", text(0, 100))?.sent(),
            assigned_to: fields.get("assigned_to", text(0, 255))?.sent(),
            labels: kept(fields.get("labels", words())?)?,
            reference_links: kept(fields.get("reference_links", words())?)?,
            due_date: fields.get("due_date", body::moment)?.sent(),
        })
    }
}

pub(crate) struct NewTopic {
    title: String,
    model: Option<String>,
    sent: Sent,
}

impl Input for NewTopic {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // `federation_context` is a free record. An empty one is not stored.
        let federated = |value: &Value| value.as_object().filter(|record| record.is_empty()).map(drop);
        fields.get("federation_context", federated)?;
        let sent = Sent::read(fields, 0)?;
        Ok(Self {
            title: sent.title.clone().ok_or(Stop::Forward("Python asks for a title"))?,
            model: fields.get("bim_model_id", text(0, 36))?.optional(),
            sent,
        })
    }
}

pub(crate) struct Patch(Sent);

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(Sent::read(fields, 1)?))
    }
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("BCF keeps no history of a topic");
    change.done(reply, history, Events::Silent("nor does it publish an event"))
}

fn stored(words: &[String]) -> String {
    python_json::dumps(&json!(words))
}

/// The topic as Python answers with it. A due date that was just sent keeps the zone it came with.
async fn answer(ctx: &Ctx, change: &mut Change, id: &str, due: Option<&Moment>) -> Result<Value, Stop> {
    let row: (String, bool) = sqlx::query_as(sqlx::AssertSqlSafe(format!("{TOPIC} AND t.id = $2")))
        .bind(ctx.id("project_id")?)
        .bind(id)
        .fetch_one(change.db())
        .await?;
    let mut body = plain(row)?;
    if let Some(due) = due {
        body["due_date"] = Value::from(due.shown());
    }
    Ok(body)
}

pub(crate) async fn create_topic(
    ctx: Ctx,
    user: Principal,
    new: NewTopic,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = new_id();
    let due = new.sent.due_date.flatten();
    let status = new.sent.topic_status.filter(|status| !status.is_empty()).unwrap_or_else(|| "Open".to_string());
    sqlx::query(concat!(
        "INSERT INTO oe_bcf_topic (id, created_at, updated_at, guid, project_id, bim_model_id, title, description, ",
        "topic_type, topic_status, priority, stage, assigned_to, due_date, labels, reference_links, ",
        "creation_author, creation_date, modified_author, modified_date, created_by, metadata) ",
        "SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12::text::timestamptz, $13::text::json, ",
        "$14::text::json, $15, t, $15, t, $15, '{}'::json FROM clock_timestamp() t",
    ))
    .bind(&id)
    .bind(new_id())
    .bind(ctx.id("project_id")?)
    .bind(new.model)
    .bind(new.title)
    .bind(new.sent.description.flatten())
    .bind(new.sent.topic_type.flatten())
    .bind(status)
    .bind(new.sent.priority.flatten())
    .bind(new.sent.stage.flatten())
    .bind(new.sent.assigned_to.flatten())
    .bind(due.as_ref().map(Moment::stored))
    .bind(stored(&new.sent.labels.unwrap_or_default()))
    .bind(stored(&new.sent.reference_links.unwrap_or_default()))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let body = answer(&ctx, &mut change, &id, due.as_ref()).await?;
    Ok(done(change, Reply::json(&body)?.created()))
}

/// The topic of this project with that id or GUID, locked.
async fn locked(ctx: &Ctx, change: &mut Change) -> Result<String, Stop> {
    let found: Option<String> = sqlx::query_scalar(
        "SELECT id FROM oe_bcf_topic WHERE project_id = $1 AND (id = $2 OR guid = $2) \
         ORDER BY id = $2 DESC LIMIT 1 FOR UPDATE",
    )
    .bind(ctx.id("project_id")?)
    .bind(ctx.word("topic_id")?)
    .fetch_optional(change.db())
    .await?;
    found.ok_or(Stop::Forward("no topic found by that id or GUID"))
}

pub(crate) async fn update_topic(ctx: Ctx, user: Principal, patch: Patch, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &mut change).await?;
    let sent = patch.0;
    let mut update = Update::new("oe_bcf_topic");
    if let Some(title) = sent.title {
        update.put("title", title, "");
    }
    for (column, value) in [
        ("description", sent.description),
        ("topic_type", sent.topic_type),
        ("priority", sent.priority),
        ("stage", sent.stage),
        ("assigned_to", sent.assigned_to),
    ] {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    if let Some(status) = sent.topic_status {
        update.put("topic_status", status, "");
    }
    if let Some(labels) = sent.labels {
        update.put("labels", stored(&labels), "::text::json");
    }
    if let Some(links) = sent.reference_links {
        update.put("reference_links", stored(&links), "::text::json");
    }
    let due = sent.due_date.as_ref().and_then(Option::as_ref);
    if let Some(sent_due) = &sent.due_date {
        update.put("due_date", sent_due.as_ref().map(Moment::stored), "::text::timestamptz");
    }
    let now = change.now().await?;
    update.put("modified_author", user.id.clone(), "");
    update.put("modified_date", now, "::text::timestamptz");
    update.run(&id, change.db()).await?;
    let body = answer(&ctx, &mut change, &id, due).await?;
    Ok(done(change, Reply::json(&body)?))
}

pub(crate) async fn delete_topic(ctx: Ctx, _user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &mut change).await?;
    let filed: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_bcf_viewpoint WHERE topic_id = $1 AND snapshot_key <> '')")
            .bind(&id)
            .fetch_one(change.db())
            .await?;
    if filed {
        return Err(Stop::Forward("Python removes the snapshots from storage"));
    }
    sqlx::query("DELETE FROM oe_bcf_topic WHERE id = $1").bind(&id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}
