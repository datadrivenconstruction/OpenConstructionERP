//! The documents a project waits for before work may start, and its checklist of them.

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;

macro_rules! documents {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.project_id, t.name, t.doc_type, t.owner, t.authority, t.identifier, \
             t.issued_at::text AS issued_at, t.valid_until::text AS valid_until, t.shelf_life_days, \
             t.notify_days_before, t.blocks_schedule, t.status, t.superseded_by_id, t.notes, \
             t.metadata::text AS metadata, t.created_by, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at, t.valid_until - (now() AT TIME ZONE 'UTC')::date AS days_until_expiry \
             FROM oe_source_data_document t WHERE ",
            $rest
        )
    };
}

mod words;
mod write;

const READ: &str = "source_data.read";

#[must_use]
pub fn module() -> Module {
    let project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let record = Access::NoProject { permission: Some(READ), reason: "the handler checks the project of the document" };
    let by_id = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    let create = Access::ProjectInBody { permission: Some("source_data.create"), rule: Rule::Shared };
    Module::new("source_data")
        .get("get_meta", "/api/v1/source-data/meta", Access::Permission(READ), State::On, meta)
        .get("list_documents", "/api/v1/source-data/documents", project, State::On, documents)
        .get("list_expiring_soon", "/api/v1/source-data/expiring-soon", project, State::On, expiring)
        .reading(|ctx| limit(ctx).map(|_| ()))
        .get("list_blocking_schedule", "/api/v1/source-data/blocking-schedule", project, State::On, blocking)
        .get("get_defective_inputs_notice", "/api/v1/source-data/defective-inputs-notice", project, State::On, notice)
        .get("get_document", "/api/v1/source-data/documents/{document_id}", record, State::On, document)
        .get("get_checklist_summary", "/api/v1/source-data/checklist/summary", project, State::On, summary)
        .get("list_checklist", "/api/v1/source-data/checklist", project, State::On, checklist)
        .write_body(
            "create_checklist_item",
            Method::POST,
            "/api/v1/source-data/checklist",
            create,
            State::On,
            write::create_item,
        )
        .write_body(
            "update_checklist_item",
            Method::PATCH,
            "/api/v1/source-data/checklist/{item_id}",
            by_id("source_data.update"),
            State::On,
            write::update_item,
        )
        .write(
            "delete_checklist_item",
            Method::DELETE,
            "/api/v1/source-data/checklist/{item_id}",
            by_id("source_data.delete"),
            State::On,
            write::delete_item,
        )
        .write_body(
            "create_document",
            Method::POST,
            "/api/v1/source-data/documents",
            Access::ProjectInBody { permission: Some("source_data.create"), rule: Rule::Shared },
            State::On,
            write::create_document,
        )
        .write_body(
            "update_document",
            Method::PATCH,
            "/api/v1/source-data/documents/{document_id}",
            by_id("source_data.update"),
            State::On,
            write::update_document,
        )
        .write(
            "verify_document",
            Method::POST,
            "/api/v1/source-data/documents/{document_id}/verify",
            by_id("source_data.update"),
            State::On,
            write::verify_document,
        )
        .write(
            "delete_document",
            Method::DELETE,
            "/api/v1/source-data/documents/{document_id}",
            by_id("source_data.delete"),
            State::On,
            write::delete_document,
        )
}

#[derive(Serialize)]
struct Choice {
    code: &'static str,
    label: &'static str,
}

#[derive(Serialize)]
struct Meta {
    doc_types: Vec<Choice>,
    statuses: Vec<Choice>,
    checklist_statuses: [&'static str; 3],
}

async fn meta(ctx: Ctx, _: Principal) -> Outcome {
    let language = words::language(ctx.query("locale"), ctx.accept_language.as_deref());
    let choices = |words: &'static [words::Word]| {
        words.iter().map(|word| Choice { code: word.code, label: word.label(language) }).collect()
    };
    Reply::json(&Meta {
        doc_types: choices(&words::TYPES),
        statuses: choices(&words::STATUSES),
        checklist_statuses: ["pending", "satisfied", "waived"],
    })
}

#[derive(Serialize, FromRow)]
struct Document {
    id: Id,
    project_id: Id,
    name: String,
    doc_type: String,
    owner: Option<String>,
    authority: Option<String>,
    identifier: Option<String>,
    issued_at: Option<String>,
    valid_until: Option<String>,
    shelf_life_days: Option<i32>,
    notify_days_before: i32,
    blocks_schedule: bool,
    status: String,
    superseded_by_id: Option<Id>,
    notes: String,
    metadata: Stored<Record>,
    created_by: Option<String>,
    created_at: String,
    updated_at: String,
    days_until_expiry: Option<i32>,
}

async fn documents(ctx: Ctx, _: Principal) -> Outcome {
    let status = ask::text(&ctx, "status", 0, 10_000)?;
    let kind = ask::text(&ctx, "doc_type", 0, 10_000)?;
    let rows: Vec<Document> = sqlx::query_as(documents!(
        "t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) AND ($3::text IS NULL OR t.doc_type = $3) \
         ORDER BY t.valid_until IS NULL, t.valid_until"
    ))
    .bind(ctx.project()?)
    .bind(status)
    .bind(kind)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

fn limit(ctx: &Ctx) -> Result<i64, Stop> {
    Ok(ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50))
}

async fn expiring(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Document> = sqlx::query_as(documents!(
        "t.project_id = $1 AND t.status IN ('expiring_soon', 'expired') ORDER BY t.valid_until LIMIT $2"
    ))
    .bind(ctx.project()?)
    .bind(limit(&ctx)?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

async fn blocking(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Document> = sqlx::query_as(documents!(
        "t.project_id = $1 AND t.blocks_schedule AND t.status = 'expired' ORDER BY t.valid_until"
    ))
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

async fn document(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Document> = sqlx::query_as(documents!("t.id = $1"))
        .bind(ctx.id("document_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such source document"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}

#[derive(Serialize, FromRow)]
struct Item {
    id: Id,
    project_id: Id,
    label: String,
    required: bool,
    doc_type: Option<String>,
    satisfied_by_id: Option<Id>,
    status: String,
    created_at: String,
    updated_at: String,
}

async fn items(ctx: &Ctx) -> Result<Vec<Item>, Stop> {
    sqlx::query_as(concat!(
        "SELECT t.id, t.project_id, t.label, t.required, t.doc_type, t.satisfied_by_id, t.status, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_source_data_checklist_item t WHERE t.project_id = $1 \
         ORDER BY t.required DESC, t.label"
    ))
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)
}

async fn checklist(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&items(&ctx).await?)
}

#[derive(Serialize)]
struct Summary {
    total: usize,
    required: usize,
    satisfied: usize,
    waived: usize,
    pending: usize,
    complete: bool,
    missing_required: Vec<String>,
}

fn missing(items: &[Item]) -> Vec<String> {
    let open = |item: &&Item| item.required && item.status != "satisfied" && item.status != "waived";
    items.iter().filter(open).map(|item| item.label.clone()).collect()
}

async fn summary(ctx: Ctx, _: Principal) -> Outcome {
    let items = items(&ctx).await?;
    let count = |status: &str| items.iter().filter(|item| item.status == status).count();
    let missing_required = missing(&items);
    Reply::json(&Summary {
        total: items.len(),
        required: items.iter().filter(|item| item.required).count(),
        satisfied: count("satisfied"),
        waived: count("waived"),
        pending: count("pending"),
        complete: missing_required.is_empty(),
        missing_required,
    })
}

#[derive(Serialize, FromRow)]
struct Expired {
    document_id: Id,
    name: String,
    doc_type: String,
    owner: Option<String>,
    authority: Option<String>,
    valid_until: Option<String>,
    blocks_schedule: bool,
}

#[derive(Serialize)]
struct Notice<'a> {
    project_id: &'a str,
    recipient: Option<&'a str>,
    missing_items: Vec<String>,
    expired_documents: &'a [Expired],
    summary: String,
    has_defects: bool,
}

/// The owner named most often, the first one of several.
fn recipient(expired: &[Expired]) -> Option<&str> {
    let mut counts: Vec<(&str, usize)> = Vec::new();
    for owner in expired.iter().filter_map(|row| row.owner.as_deref()).filter(|owner| !owner.is_empty()) {
        match counts.iter_mut().find(|(name, _)| *name == owner) {
            Some((_, count)) => *count += 1,
            None => counts.push((owner, 1)),
        }
    }
    let most = counts.iter().map(|(_, count)| *count).max()?;
    counts.into_iter().find(|(_, count)| *count == most).map(|(name, _)| name)
}

async fn notice(ctx: Ctx, _: Principal) -> Outcome {
    let missing_items = missing(&items(&ctx).await?);
    let expired: Vec<Expired> = sqlx::query_as(
        "SELECT t.id AS document_id, t.name, t.doc_type, t.owner, t.authority, t.valid_until::text AS valid_until, \
         t.blocks_schedule FROM oe_source_data_document t WHERE t.project_id = $1 AND t.status = 'expired' \
         ORDER BY t.valid_until IS NULL, t.valid_until",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let has_defects = !missing_items.is_empty() || !expired.is_empty();
    let summary = if has_defects {
        format!(
            "{} missing prerequisite(s) and {} expired document(s) require attention before the schedule can proceed.",
            missing_items.len(),
            expired.len()
        )
    } else {
        "All required source data is present and in date.".to_owned()
    };
    Reply::json(&Notice {
        project_id: ctx.project()?,
        recipient: recipient(&expired),
        missing_items,
        expired_documents: &expired,
        summary,
        has_defects,
    })
}
