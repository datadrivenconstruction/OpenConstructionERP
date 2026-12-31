//! Linking a document to a submittal and taking the link off again. Both rewrite the list kept in
//! the metadata of the submittal.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State,
    Stop, Written,
    body::{id, stripped},
    json::merged,
    permissions, projects,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use time::OffsetDateTime;

use crate::{ONE, Submittal, finished};

const UNSURE: Stop = Stop::Forward("a list of attachments of another shape");

/// The submittal of the path, locked, for who may open its project: the text of its metadata and
/// the entries of its list.
async fn linked(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, String, Vec<Value>), Stop> {
    let row: Option<(String, String)> = sqlx::query_as(
        "SELECT project_id, COALESCE(NULLIF(metadata::text, 'null'), '{}') FROM oe_submittals_submittal \
          WHERE id = $1 FOR UPDATE",
    )
    .bind(ctx.id("submittal_id")?)
    .fetch_optional(change.db())
    .await?;
    let (project, stored) = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Submittal not found"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    let metadata: Map<String, Value> = serde_json::from_str(&stored).map_err(|_| UNSURE)?;
    let entries = match metadata.get("attachments") {
        None | Some(Value::Null) => Vec::new(),
        Some(Value::Array(entries)) => entries.clone(),
        Some(_) => return Err(UNSURE),
    };
    Ok((project, stored, entries))
}

async fn store(ctx: &Ctx, change: &mut Change, stored: &str, entries: Vec<Value>) -> Result<(), Stop> {
    let metadata = merged(stored, Map::from_iter([("attachments".to_owned(), Value::Array(entries))]))?;
    sqlx::query(
        "UPDATE oe_submittals_submittal SET metadata = $2::text::json, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(ctx.id("submittal_id")?)
    .bind(metadata)
    .execute(change.db())
    .await?;
    Ok(())
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python writes no history for a link");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

fn is_document(entry: &Value, document: &str) -> Result<bool, Stop> {
    let entry = entry.as_object().ok_or(UNSURE)?;
    match entry.get("document_id") {
        None => Ok(false),
        Some(Value::String(text)) => Ok(text == document),
        Some(_) => Err(UNSURE),
    }
}

struct Link {
    document: String,
    label: String,
}

impl Input for Link {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            document: body.get("document_id", id)?.required()?,
            label: body.get("label", stripped(0, 255))?.or(String::new())?,
        })
    }
}

#[derive(Serialize)]
struct Added<'a> {
    document_id: &'a str,
    label: &'a str,
    added_by: &'a str,
    added_at: &'a str,
    downloadable: bool,
    size_bytes: Option<i64>,
}

async fn add_attachment(ctx: Ctx, user: Principal, sent: Link, mut change: Change) -> Result<Written, Stop> {
    let document: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, name FROM oe_documents_document WHERE id = $1")
            .bind(&sent.document)
            .fetch_optional(change.db())
            .await?;
    let (of_project, name) = document.ok_or(Stop::Forward("Python words this refusal"))?;
    let (project, stored, mut entries) = linked(&ctx, &user, &mut change).await?;
    if of_project != project {
        return Err(Stop::Forward("a document of another project"));
    }
    // Entries that are no object are passed over here, as Python passes over them.
    for entry in entries.iter().filter(|entry| entry.is_object()) {
        if is_document(entry, &sent.document)? {
            let detail = "Document already attached to this submittal";
            return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
        }
    }
    let label = if sent.label.is_empty() { name } else { sent.label };
    // As `datetime.isoformat` writes a moment in UTC.
    let now: String = sqlx::query_scalar(
        "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US') || '+00:00'",
    )
    .fetch_one(change.db())
    .await?;
    entries.push(json!({"document_id": sent.document, "label": label, "added_by": user.id, "added_at": now}));
    store(&ctx, &mut change, &stored, entries).await?;
    let reply = Reply::json(&Added {
        document_id: &sent.document,
        label: &label,
        added_by: &user.id,
        added_at: &now,
        downloadable: false,
        size_bytes: None,
    })?;
    Ok(done(change, reply.created()))
}

async fn remove_attachment(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let document = ctx.id("document_id")?;
    let (_, stored, entries) = linked(&ctx, &user, &mut change).await?;
    let before = entries.len();
    let mut kept = Vec::with_capacity(before);
    for entry in entries {
        if !is_document(&entry, document)? {
            kept.push(entry);
        }
    }
    if kept.len() == before {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Attachment not found").into());
    }
    store(&ctx, &mut change, &stored, kept).await?;
    Ok(done(change, Reply::nothing()))
}

/// Closing takes a manager and then the permission, in that order.
async fn close(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    permissions::manager(&user.role, ctx.language)?;
    if !ctx.holds(&user, "submittals.update")? {
        return Err(Stop::Forward("Python words this refusal"));
    }
    let submittal = ctx.id("submittal_id")?;
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_submittals_submittal WHERE id = $1 FOR UPDATE")
            .bind(submittal)
            .fetch_optional(change.db())
            .await?;
    let (project, status) = found.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Submittal not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let closed = status == "closed";
    if !closed {
        if !matches!(status.as_str(), "approved" | "approved_as_noted" | "rejected") {
            let detail = format!("Cannot close submittal with status '{status}'");
            return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
        }
        sqlx::query(
            "UPDATE oe_submittals_submittal SET status = 'closed', ball_in_court = NULL, \
             updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(submittal)
        .execute(change.db())
        .await?;
    }
    let row: Submittal = sqlx::query_as(ONE).bind(submittal).fetch_one(change.db()).await?;
    let rows = finished(&ctx, vec![row], OffsetDateTime::now_utc().date()).await?;
    let reply = Reply::json(&rows[0])?;
    let events = Events::Silent("Python publishes no event");
    // Closing what is closed changes nothing.
    if closed {
        return Ok(change.done(reply, History::Silent("nothing changed"), events));
    }
    let row = Activity {
        entity_type: "submittal",
        entity_id: submittal.to_owned(),
        action: "status_changed",
        module: Some("submittals"),
        metadata: Map::new(),
    };
    let history = History::Moved { row, from: status.clone(), to: "closed".into() }
        .under("project", project)
        .because("Submittal closed via close_submittal()")
        .between(Some(json!({"status": status})), Some(json!({"status": "closed", "ball_in_court": null})));
    Ok(change.done(reply, history, events))
}

pub fn declare(module: Module) -> Module {
    let update = Access::NoProject {
        permission: Some("submittals.update"),
        reason: "the handler checks the project the submittal belongs to",
    };
    let by_role = Access::NoProject {
        permission: None,
        reason: "the handler asks for the role before the permission, and then checks the project",
    };
    module
        .write("close_submittal", Method::POST, "/api/v1/submittals/{submittal_id}/close/", by_role, State::On, close)
        .write_body(
            "add_submittal_attachment",
            Method::POST,
            "/api/v1/submittals/{submittal_id}/attachments/",
            update,
            State::On,
            add_attachment,
        )
        .write(
            "remove_submittal_attachment",
            Method::DELETE,
            "/api/v1/submittals/{submittal_id}/attachments/{document_id}",
            update,
            State::On,
            remove_attachment,
        )
}
