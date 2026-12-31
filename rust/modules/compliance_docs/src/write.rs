//! A compliance document is registered, changed or removed. Python keeps no history of these.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Money, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{day, decimal, id, record, stripped, whole},
    json, new_id,
    num::Num,
    projects,
    stored::{alike, failed},
};
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{Document, documents};

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("doc_id")?;
    let project: String = sqlx::query_scalar("SELECT project_id FROM oe_compliance_docs_doc WHERE id = $1 FOR UPDATE")
        .bind(id)
        .fetch_optional(change.db())
        .await?
        .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Compliance document not found."))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_compliance_docs_doc WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("Python writes none for this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("and publishes no event")))
}

const HISTORY: History = History::Silent("Python writes none for this");
const REFUSED: Stop = Stop::Forward("Python words this refusal");

const TYPES: [&str; 14] = [
    "insurance_general_liability",
    "insurance_workers_comp",
    "insurance_auto",
    "insurance_umbrella",
    "permit_building",
    "permit_electrical",
    "permit_plumbing",
    "permit_other",
    "bond_payment",
    "bond_performance",
    "bond_bid",
    "certification_safety",
    "certification_other",
    "other",
];
const STATUSES: [&str; 6] = ["active", "not_yet_effective", "expiring_soon", "expired", "cancelled", "void"];

fn kind(value: &Value) -> Option<String> {
    stripped(0, 100)(value).filter(|sent| TYPES.contains(&sent.as_str()))
}

fn state(value: &Value) -> Option<String> {
    stripped(0, 100)(value).filter(|sent| STATUSES.contains(&sent.as_str()))
}

fn date(value: &Value) -> Option<String> {
    day(value).map(|day| day.to_string())
}

fn cover(value: &Value) -> Option<Num> {
    decimal(15, 2)(value).filter(|amount| !amount.is_negative())
}

fn currency(value: &Value) -> Option<String> {
    let sent = stripped(0, 3)(value)?;
    sent.is_ascii().then(|| sent.to_ascii_uppercase())
}

/// The status the window of cover makes of the dates; `$1` start, `$2` end, `$3` days of notice.
const WINDOW: &str = "CASE WHEN (now() AT TIME ZONE 'UTC')::date > $2::text::date THEN 'expired' \
     WHEN (now() AT TIME ZONE 'UTC')::date < $1::text::date THEN 'not_yet_effective' \
     WHEN (now() AT TIME ZONE 'UTC')::date + $3::int8::int4 >= $2::text::date THEN 'expiring_soon' \
     ELSE 'active' END";

async fn window(change: &mut Change, from: &str, to: &str, notice: i64) -> Result<String, Stop> {
    sqlx::query_scalar(&*format!("SELECT {WINDOW}"))
        .bind(from)
        .bind(to)
        .bind(notice)
        .fetch_one(change.db())
        .await
        .map_err(failed)
}

/// An attached document has to be one of the project.
async fn attached(change: &mut Change, project: &str, document: &str) -> Result<(), Stop> {
    let held: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_documents_document WHERE id = $1")
        .bind(document)
        .fetch_optional(change.db())
        .await?;
    if held.as_deref() == Some(project) { Ok(()) } else { Err(REFUSED) }
}

/// The answer, with the amount as it was sent, and `_publish_expiry_alert`.
async fn finished(
    change: &mut Change,
    id: &str,
    sent: Option<Option<Num>>,
    previous: Option<&str>,
) -> Result<(Document, Events), Stop> {
    let mut row: Document = sqlx::query_as(concat!(documents!(), "WHERE t.id = $1"))
        .bind(id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    if let Some(Some(amount)) = sent {
        let kept: Money = sqlx::query_scalar("SELECT $1::text::numeric")
            .bind(amount.to_string())
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
        row.coverage_amount = Some(kept);
    }
    let alerting = ["expiring_soon", "expired"].contains(&row.status.as_str());
    let events = if alerting && previous != Some(row.status.as_str()) {
        Events::Send(vec![Event {
            name: "compliance_docs.expiry.alert",
            source_module: "compliance_docs",
            object: format!("compliance_doc:{id}"),
            data: json!({
                "doc_id": id,
                "project_id": row.project_id,
                "doc_type": row.doc_type,
                "name": row.name,
                "status": row.status,
                "expires_at": row.expires_at,
                "days_until_expiry": row.days_until_expiry,
                "notify_days_before": row.notify_days_before,
                "previous_status": previous,
            }),
        }])
    } else {
        Events::Silent("no move into an alerting status")
    };
    Ok((row, events))
}

/// `ComplianceDocCreate`.
pub(crate) struct NewDocument {
    project: String,
    kind: String,
    name: String,
    issuer: Option<String>,
    policy: Option<String>,
    amount: Option<Num>,
    currency: String,
    from: String,
    to: String,
    notice: i64,
    status: Option<String>,
    attachment: Option<String>,
    notes: String,
    metadata: Map<String, Value>,
}

impl Input for NewDocument {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let new = Self {
            project: fields.get("project_id", id)?.required()?,
            kind: fields.get("doc_type", kind)?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            issuer: fields.get("issuer", stripped(0, 255))?.optional(),
            policy: fields.get("policy_number", stripped(0, 100))?.optional(),
            amount: fields.get("coverage_amount", cover)?.optional(),
            currency: fields.get("currency", currency)?.or(String::new())?,
            from: fields.get("effective_date", date)?.required()?,
            to: fields.get("expires_at", date)?.required()?,
            notice: fields.get("notify_days_before", whole(0, 365))?.or(30)?,
            status: fields.get("status", state)?.optional(),
            attachment: fields.get("attachment_document_id", id)?.optional(),
            notes: fields.get("notes", stripped(0, 10_000))?.or(String::new())?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        };
        // Both are `YYYY-MM-DD`.
        if new.to < new.from {
            return Err(REFUSED);
        }
        Ok(new)
    }
}

pub(crate) async fn create(_: Ctx, user: Principal, new: NewDocument, mut change: Change) -> Result<Written, Stop> {
    if let Some(document) = &new.attachment {
        attached(&mut change, &new.project, document).await?;
    }
    let status = match &new.status {
        Some(status) => status.clone(),
        None => window(&mut change, &new.from, &new.to, new.notice).await?,
    };
    let id_made = new_id();
    sqlx::query(
        "INSERT INTO oe_compliance_docs_doc (id, project_id, doc_type, name, issuer, policy_number, \
         coverage_amount, currency, effective_date, expires_at, notify_days_before, status, \
         attachment_document_id, notes, metadata, created_by, created_at, updated_at) \
         SELECT $1, $2, $3, $4, $5, $6, $7::text::numeric, $8, $9::text::date, $10::text::date, $11::int8::int4, \
         $12, $13, $14, $15::text::json, $16, t, t FROM clock_timestamp() t",
    )
    .bind(&id_made)
    .bind(&new.project)
    .bind(&new.kind)
    .bind(&new.name)
    .bind(&new.issuer)
    .bind(&new.policy)
    .bind(new.amount.map(|amount| amount.to_string()))
    .bind(&new.currency)
    .bind(&new.from)
    .bind(&new.to)
    .bind(new.notice)
    .bind(&status)
    .bind(&new.attachment)
    .bind(&new.notes)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .bind(&user.id)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let (row, events) = finished(&mut change, &id_made, Some(new.amount), None).await?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(change.done(reply, HISTORY, events))
}

/// `ComplianceDocUpdate`.
pub(crate) struct DocumentChange {
    kind: Option<String>,
    name: Option<String>,
    issuer: Option<Option<String>>,
    policy: Option<Option<String>>,
    amount: Option<Option<Num>>,
    currency: Option<String>,
    from: Option<String>,
    to: Option<String>,
    notice: Option<i64>,
    status: Option<String>,
    attachment: Option<Option<String>>,
    notes: Option<String>,
    metadata: Option<Map<String, Value>>,
}

/// A field whose column takes no `null`.
fn kept<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(REFUSED),
        other => Ok(other.flatten()),
    }
}

impl Input for DocumentChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            kind: kept(fields.get("doc_type", kind)?.sent())?,
            name: kept(fields.get("name", stripped(1, 255))?.sent())?,
            issuer: fields.get("issuer", stripped(0, 255))?.sent(),
            policy: fields.get("policy_number", stripped(0, 100))?.sent(),
            amount: fields.get("coverage_amount", cover)?.sent(),
            currency: kept(fields.get("currency", currency)?.sent())?,
            from: kept(fields.get("effective_date", date)?.sent())?,
            to: kept(fields.get("expires_at", date)?.sent())?,
            notice: kept(fields.get("notify_days_before", whole(0, 365))?.sent())?,
            status: fields.get("status", state)?.optional(),
            attachment: fields.get("attachment_document_id", id)?.sent(),
            notes: kept(fields.get("notes", stripped(0, 10_000))?.sent())?,
            metadata: fields.get("metadata", record)?.optional(),
        })
    }
}

#[derive(FromRow)]
struct Held {
    project_id: String,
    status: String,
    effective_date: String,
    expires_at: String,
    notify_days_before: i32,
    metadata: Option<String>,
    now: String,
}

pub(crate) async fn update(
    ctx: Ctx,
    user: Principal,
    new: DocumentChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let doc = ctx.id("doc_id")?.to_owned();
    let held: Option<Held> = sqlx::query_as(
        "SELECT project_id, status, effective_date::text AS effective_date, expires_at::text AS expires_at, \
         notify_days_before, metadata::text AS metadata, \
         to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"') AS now \
         FROM oe_compliance_docs_doc WHERE id = $1 FOR UPDATE",
    )
    .bind(&doc)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let held = held.ok_or(REFUSED)?;
    projects::check(&ctx.pool, &held.project_id, &user, Rule::Shared).await?;
    if let Some(Some(document)) = &new.attachment {
        attached(&mut change, &held.project_id, document).await?;
    }
    let from = new.from.clone().unwrap_or_else(|| held.effective_date.clone());
    let to = new.to.clone().unwrap_or_else(|| held.expires_at.clone());
    let terminal = held.status == "cancelled" || held.status == "void";
    if to < from || (terminal && new.status.as_deref().is_some_and(|status| status != held.status)) {
        return Err(REFUSED);
    }
    let status = match new.status {
        Some(status) => status,
        None if terminal => held.status.clone(),
        None => {
            let notice = new.notice.unwrap_or_else(|| i64::from(held.notify_days_before));
            window(&mut change, &from, &to, notice).await?
        }
    };
    let stored = held.metadata.as_deref().and_then(|text| serde_json::from_str::<Value>(text).ok());
    let mut metadata = match stored {
        Some(Value::Object(map)) if map.values().all(alike) => map,
        None => Map::new(),
        _ => return Err(Stop::Forward("stored metadata of another shape")),
    };
    metadata.extend(new.metadata.unwrap_or_default());
    metadata.insert("updated_by".to_owned(), user.id.clone().into());
    metadata.insert("updated_at".to_owned(), held.now.clone().into());
    sqlx::query(
        "UPDATE oe_compliance_docs_doc SET doc_type = COALESCE($2, doc_type), name = COALESCE($3, name), \
         issuer = CASE WHEN $4 THEN $5 ELSE issuer END, \
         policy_number = CASE WHEN $6 THEN $7 ELSE policy_number END, \
         coverage_amount = CASE WHEN $8 THEN $9::text::numeric ELSE coverage_amount END, \
         currency = COALESCE($10, currency), effective_date = $11::text::date, expires_at = $12::text::date, \
         notify_days_before = COALESCE($13::int8::int4, notify_days_before), status = $14, \
         attachment_document_id = CASE WHEN $15 THEN $16 ELSE attachment_document_id END, \
         notes = COALESCE($17, notes), metadata = $18::text::json, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&doc)
    .bind(&new.kind)
    .bind(&new.name)
    .bind(new.issuer.is_some())
    .bind(new.issuer.flatten())
    .bind(new.policy.is_some())
    .bind(new.policy.flatten())
    .bind(new.amount.is_some())
    .bind(new.amount.flatten().map(|amount| amount.to_string()))
    .bind(&new.currency)
    .bind(&from)
    .bind(&to)
    .bind(new.notice)
    .bind(&status)
    .bind(new.attachment.is_some())
    .bind(new.attachment.flatten())
    .bind(&new.notes)
    .bind(json::dumps(&Value::Object(metadata)))
    .execute(change.db())
    .await
    .map_err(failed)?;
    let (row, events) = finished(&mut change, &doc, new.amount, Some(&held.status)).await?;
    Ok(change.done(Reply::json(&row)?, HISTORY, events))
}
