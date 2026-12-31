//! The transmittals of a project and one of them, with recipients and items, and the writes on
//! drafts, up to the issue. The covering sheet stays with Python.

mod answers;
mod gated;
mod rules;
mod write;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask,
    ask::Select,
    moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::{FromRow, PgConnection};

#[must_use]
pub fn module() -> Module {
    let by_id = Access::NoProject {
        permission: Some("transmittals.read"),
        reason: "the handler checks the project of the transmittal",
    };
    let of_project = Access::Project { permission: Some("transmittals.read"), rule: Rule::Shared };
    let module = Module::new("transmittals")
        .get("list_transmittals", "/api/v1/transmittals/", of_project, State::On, list)
        .get("get_transmittal", "/api/v1/transmittals/{transmittal_id}", by_id, State::On, transmittal);
    answers::routes(gated::routes(write::routes(module)))
}

#[derive(Serialize, FromRow)]
struct Transmittal {
    id: Id,
    project_id: Id,
    transmittal_number: String,
    subject: String,
    sender_org_id: Option<Id>,
    purpose_code: String,
    issued_date: Option<String>,
    response_due_date: Option<String>,
    status: String,
    cover_note: Option<String>,
    is_locked: bool,
    created_by: Option<Id>,
    metadata: Stored<Record>,
    #[sqlx(skip)]
    recipients: Vec<Recipient>,
    #[sqlx(skip)]
    items: Vec<Item>,
    created_at: String,
    updated_at: String,
}

macro_rules! transmittals {
    ($rest:literal) => {
        concat!(
            "SELECT s.id, s.project_id, s.transmittal_number, s.subject, s.sender_org_id, s.purpose_code, ",
            "s.issued_date, s.response_due_date, s.status, s.cover_note, s.is_locked, s.created_by, ",
            "s.metadata::text AS metadata, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM oe_transmittals_transmittal s",
            $rest
        )
    };
}

#[derive(Serialize, FromRow)]
pub(crate) struct Recipient {
    id: Id,
    transmittal_id: Id,
    recipient_org_id: Option<Id>,
    recipient_user_id: Option<Id>,
    recipient_name: Option<String>,
    recipient_email: Option<String>,
    action_required: Option<String>,
    acknowledged_at: Option<String>,
    response: Option<String>,
    responded_at: Option<String>,
    created_at: String,
    updated_at: String,
}

macro_rules! recipients {
    ($of:literal) => {
        concat!(
            "SELECT s.id, s.transmittal_id, s.recipient_org_id, s.recipient_user_id, s.recipient_name, ",
            "s.recipient_email, s.action_required, ",
            moment!("s.acknowledged_at"),
            " AS acknowledged_at, s.response, ",
            moment!("s.responded_at"),
            " AS responded_at, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM oe_transmittals_recipient s WHERE s.transmittal_id ",
            $of
        )
    };
}

#[derive(Serialize, FromRow)]
struct Item {
    id: Id,
    transmittal_id: Id,
    document_id: Option<Id>,
    revision_id: Option<Id>,
    item_number: i32,
    description: Option<String>,
    notes: Option<String>,
    created_at: String,
    updated_at: String,
}

macro_rules! lines {
    ($of:literal) => {
        concat!(
            "SELECT s.id, s.transmittal_id, s.document_id, s.revision_id, s.item_number, s.description, s.notes, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM oe_transmittals_item s WHERE s.transmittal_id ",
            $of
        )
    };
}

#[derive(Serialize)]
struct Listed {
    items: Vec<Transmittal>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let project = ask::required(ask::id(&ctx, "project_id")?)?;
    let status = ctx.query("status");
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 100)?.unwrap_or(50);
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_transmittals_transmittal WHERE project_id = $1 AND ($2::text IS NULL OR status = $2)",
    )
    .bind(project)
    .bind(status)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut items: Vec<Transmittal> = Select::new(transmittals!(""))
        .only("s.project_id =", Some(project))
        .only("s.status =", status)
        .page("s.created_at DESC, s.id DESC", limit, offset)
        .build_query_as()
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let ids: Vec<String> = items.iter().map(|found| found.id.0.clone()).collect();
    let recipients: Vec<Recipient> =
        sqlx::query_as(recipients!("= ANY($1)")).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    let lines: Vec<Item> = sqlx::query_as(lines!("= ANY($1)")).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    for recipient in recipients {
        if let Some(found) = items.iter_mut().find(|found| found.id.0 == recipient.transmittal_id.0) {
            found.recipients.push(recipient);
        }
    }
    for line in lines {
        if let Some(found) = items.iter_mut().find(|found| found.id.0 == line.transmittal_id.0) {
            found.items.push(line);
        }
    }
    Reply::json(&Listed { items, total, offset, limit })
}

async fn transmittal(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("transmittal_id")?;
    let found: Option<Transmittal> =
        sqlx::query_as(transmittals!(" WHERE s.id = $1")).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let mut found = found.ok_or(Stop::Forward("no such transmittal, which Python says"))?;
    projects::check(&ctx.pool, &found.project_id.0, &user, Rule::Shared).await?;
    found.recipients = sqlx::query_as(recipients!("= $1")).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    found.items = sqlx::query_as(lines!("= $1")).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&found)
}

/// The same inside a change, for the answer to it.
async fn drafted(id: &str, db: &mut PgConnection) -> Result<Transmittal, Stop> {
    let mut found: Transmittal =
        sqlx::query_as(transmittals!(" WHERE s.id = $1")).bind(id).fetch_one(&mut *db).await.map_err(failed)?;
    found.recipients = sqlx::query_as(recipients!("= $1")).bind(id).fetch_all(&mut *db).await.map_err(failed)?;
    found.items = sqlx::query_as(lines!("= $1")).bind(id).fetch_all(db).await.map_err(failed)?;
    Ok(found)
}
