//! The handing over of a unit: the handover, its documents and the snags found.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{flag, id, stripped},
    new_id,
    num::Num,
    stored::Record,
};
use serde_json::Value;

use crate::{
    allowed,
    common::*,
    of, record,
    records::*,
    registers::{HANDOVER, SNAG},
};

const DOCUMENT_TYPES: [&str; 10] = [
    "warranty",
    "manual",
    "key_receipt",
    "hs_file",
    "epc",
    "nhbc",
    "inspection_cert",
    "certificate_completion",
    "insurance",
    "other",
];
const SNAG_CATEGORIES: [&str; 10] = [
    "cosmetic",
    "functional",
    "structural",
    "mechanical",
    "electrical",
    "plumbing",
    "finishing",
    "exterior",
    "general",
    "safety",
];
const SEVERITIES: [&str; 4] = ["cosmetic", "minor", "major", "safety"];
const SNAG_STATUSES: [&str; 4] = ["open", "in_progress", "fixed", "wont_fix"];
const DOCUMENT: &str =
    concat!("SELECT ", handover_doc_response!(), "FROM oe_property_dev_handover_doc t WHERE t.id = $1");

pub fn declare(module: Module) -> Module {
    let (hand, fix) = ("property_dev.handover", "property_dev.fix_snag");
    let owned = "property_dev.owner_scoped_delete";
    module
        .write_body(
            "create_handover_doc",
            Method::POST,
            "/api/v1/property-dev/handover-docs/",
            Access::Permission(hand),
            State::On,
            create_document,
        )
        .write_body(
            "update_handover_doc",
            Method::PATCH,
            "/api/v1/property-dev/handover-docs/{doc_id}",
            record(hand),
            State::On,
            update_document,
        )
        .write(
            "delete_handover_doc",
            Method::DELETE,
            "/api/v1/property-dev/handover-docs/{doc_id}",
            record(owned),
            State::On,
            delete_document,
        )
        .write_body(
            "create_handover",
            Method::POST,
            "/api/v1/property-dev/handovers/",
            Access::Permission(hand),
            State::On,
            create_handover,
        )
        .write_body(
            "update_handover",
            Method::PATCH,
            "/api/v1/property-dev/handovers/{h_id}",
            record(hand),
            State::On,
            update_handover,
        )
        .write(
            "delete_handover",
            Method::DELETE,
            "/api/v1/property-dev/handovers/{h_id}",
            record(owned),
            State::On,
            delete_handover,
        )
        .write_body(
            "update_snag",
            Method::PATCH,
            "/api/v1/property-dev/snags/{s_id}",
            record(fix),
            State::On,
            update_snag,
        )
        .write(
            "delete_snag",
            Method::DELETE,
            "/api/v1/property-dev/snags/{s_id}",
            record(owned),
            State::On,
            delete_snag,
        )
        .write_body("fix_snag", Method::POST, "/api/v1/property-dev/snags/{s_id}/fix", record(fix), State::On, fix_snag)
        .write_body(
            "wont_fix_snag",
            Method::POST,
            "/api/v1/property-dev/snags/{s_id}/wont-fix",
            record(fix),
            State::On,
            wont_fix_snag,
        )
}

/// `datetime.now(UTC).date().isoformat()`
async fn today(change: &mut Change) -> Result<String, Stop> {
    Ok(change.now().await?.chars().take(10).collect())
}

// Documents.

struct NewDocument {
    handover: String,
    kind: String,
    title: String,
    file: Option<String>,
    required: bool,
    delivered: bool,
    metadata: Record,
}

impl Input for NewDocument {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            handover: fields.get("handover_id", id)?.required()?,
            kind: fields.get("doc_type", choice(&DOCUMENT_TYPES))?.required()?,
            title: fields.get("title", words(255))?.or(String::new())?,
            file: fields.get("file_url", words(1024))?.optional(),
            required: fields.get("is_required", flag)?.or(false)?,
            delivered: fields.get("is_delivered", flag)?.or(false)?,
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

async fn create_document(ctx: Ctx, user: Principal, new: NewDocument, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::HANDOVER, &new.handover).await?;
    let delivered_at = if new.delivered { Some(today(&mut change).await?) } else { None };
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_handover_doc (id, created_at, updated_at, handover_id, doc_type, title, \
         file_url, is_required, is_delivered, delivered_at, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.handover)
    .bind(&new.kind)
    .bind(&new.title)
    .bind(&new.file)
    .bind(new.required)
    .bind(new.delivered)
    .bind(delivered_at)
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let row: HandoverDocResponse = stored(&mut change, DOCUMENT, &id).await?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

struct DocumentChange {
    title: Option<String>,
    file: Option<Option<String>>,
    required: Option<bool>,
    delivered: Option<bool>,
    metadata: Option<Record>,
}

impl Input for DocumentChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            title: filled(fields.get("title", words(255))?)?,
            file: fields.get("file_url", words(1024))?.sent(),
            required: filled(fields.get("is_required", flag)?)?,
            delivered: filled(fields.get("is_delivered", flag)?)?,
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

async fn update_document(ctx: Ctx, user: Principal, sent: DocumentChange, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "doc_id", of::HANDOVER_DOC).await?;
    hold(&mut change, lock!("oe_property_dev_handover_doc"), id).await?;
    let before: HandoverDocResponse = stored(&mut change, DOCUMENT, id).await?;
    let delivered_at = match sent.delivered {
        Some(true) if !before.is_delivered => Some(Some(today(&mut change).await?)),
        Some(false) => Some(None),
        _ => None,
    };
    let mut update = Update::new("oe_property_dev_handover_doc");
    put(&mut update, "title", sent.title, "");
    put(&mut update, "file_url", sent.file, "");
    put(&mut update, "is_required", sent.required, "");
    put(&mut update, "is_delivered", sent.delivered, "");
    put(&mut update, "delivered_at", delivered_at, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<HandoverDocResponse>(change, update, DOCUMENT, id).await
}

async fn delete_document(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "doc_id", of::HANDOVER_DOC).await?;
    let lock = lock!("oe_property_dev_handover_doc");
    remove(change, lock, "DELETE FROM oe_property_dev_handover_doc WHERE id = $1", id).await
}

// Handovers.

struct NewHandover {
    plot: String,
    scheduled: Option<String>,
    notes: Option<String>,
    metadata: Record,
}

impl Input for NewHandover {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            plot: fields.get("plot_id", id)?.required()?,
            scheduled: fields.get("scheduled_at", dated)?.optional(),
            notes: fields.get("notes", words(usize::MAX))?.optional(),
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

async fn create_handover(ctx: Ctx, user: Principal, new: NewHandover, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::PLOT, &new.plot).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_handover (id, created_at, updated_at, plot_id, scheduled_at, \
         snag_count_at_handover, final_check_passed, notes, metadata) \
         SELECT $1, t, t, $2, $3, 0, FALSE, $4, $5::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.plot)
    .bind(&new.scheduled)
    .bind(&new.notes)
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let row: HandoverResponse = stored(&mut change, HANDOVER, &id).await?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

struct HandoverChange {
    scheduled: Option<Option<String>>,
    completed: Option<Option<String>>,
    snags: Option<i32>,
    passed: Option<bool>,
    keys: Option<Option<String>>,
    signature: Option<Option<String>>,
    notes: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for HandoverChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            scheduled: fields.get("scheduled_at", dated)?.sent(),
            completed: fields.get("completed_at", dated)?.sent(),
            snags: filled(fields.get("snag_count_at_handover", count(0, i32::MAX))?)?,
            passed: filled(fields.get("final_check_passed", flag)?)?,
            keys: fields.get("keys_handed_over_at", dated)?.sent(),
            signature: fields.get("customer_signature_ref", words(255))?.sent(),
            notes: fields.get("notes", words(usize::MAX))?.sent(),
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

async fn update_handover(ctx: Ctx, user: Principal, sent: HandoverChange, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "h_id", of::HANDOVER).await?;
    hold(&mut change, lock!("oe_property_dev_handover"), id).await?;
    let before: HandoverResponse = stored(&mut change, HANDOVER, id).await?;
    let mut update = Update::new("oe_property_dev_handover");
    put(&mut update, "scheduled_at", sent.scheduled, "");
    put(&mut update, "completed_at", sent.completed, "");
    put(&mut update, "snag_count_at_handover", sent.snags, "");
    put(&mut update, "final_check_passed", sent.passed, "");
    put(&mut update, "keys_handed_over_at", sent.keys, "");
    put(&mut update, "customer_signature_ref", sent.signature, "");
    put(&mut update, "notes", sent.notes, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<HandoverResponse>(change, update, HANDOVER, id).await
}

async fn delete_handover(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "h_id", of::HANDOVER).await?;
    let lock = lock!("oe_property_dev_handover");
    remove(change, lock, "DELETE FROM oe_property_dev_handover WHERE id = $1", id).await
}

// Snags.

struct SnagChange {
    category: Option<String>,
    location: Option<Option<String>>,
    severity: Option<String>,
    description: Option<String>,
    status: Option<String>,
    fixed: Option<Option<String>>,
    notes: Option<Option<String>>,
    cost: Option<Num>,
    metadata: Option<Record>,
}

impl Input for SnagChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            category: filled(fields.get("category", choice(&SNAG_CATEGORIES))?)?,
            location: fields.get("location_in_plot", words(255))?.sent(),
            severity: filled(fields.get("severity", choice(&SEVERITIES))?)?,
            description: filled(fields.get("description", stripped(1, usize::MAX))?)?,
            status: filled(fields.get("status", choice(&SNAG_STATUSES))?)?,
            fixed: fields.get("fixed_at", dated)?.sent(),
            notes: fields.get("fix_notes", words(usize::MAX))?.sent(),
            cost: filled(fields.get("cost_impact", price(18, 2))?)?,
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

/// The snag in the path, locked, as it is stored.
async fn own_snag<'a>(ctx: &'a Ctx, user: &Principal, change: &mut Change) -> Result<(&'a str, SnagResponse), Stop> {
    let id = mine_at(ctx, user, "s_id", of::SNAG).await?;
    hold(change, lock!("oe_property_dev_snag"), id).await?;
    Ok((id, stored(change, SNAG, id).await?))
}

async fn update_snag(ctx: Ctx, user: Principal, sent: SnagChange, mut change: Change) -> Result<Written, Stop> {
    let (id, before) = own_snag(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_property_dev_snag");
    put(&mut update, "category", sent.category, "");
    put(&mut update, "location_in_plot", sent.location, "");
    put(&mut update, "severity", sent.severity, "");
    put(&mut update, "description", sent.description, "");
    put(&mut update, "status", sent.status, "");
    put(&mut update, "fixed_at", sent.fixed, "");
    put(&mut update, "fix_notes", sent.notes, "");
    put(&mut update, "cost_impact", text_of(sent.cost), "::text::numeric");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<SnagResponse>(change, update, SNAG, id).await
}

async fn delete_snag(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "s_id", of::SNAG).await?;
    remove(change, lock!("oe_property_dev_snag"), "DELETE FROM oe_property_dev_snag WHERE id = $1", id).await
}

/// `fix_notes` of a plain `dict` body, which is not stripped.
struct Notes(Option<String>);

impl Input for Notes {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let text = |value: &Value| value.as_str().map(str::to_owned);
        Ok(Self(fields.get("fix_notes", text)?.optional()))
    }
}

async fn fix_snag(ctx: Ctx, user: Principal, Notes(notes): Notes, mut change: Change) -> Result<Written, Stop> {
    let (id, before) = own_snag(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_property_dev_snag");
    // A snag that is fixed already is answered as it is, notes and day untouched.
    if before.status != "fixed" {
        update.put("status", "fixed", "");
        update.put("fixed_at", today(&mut change).await?, "");
        update.put("fix_notes", notes, "");
    }
    changed::<SnagResponse>(change, update, SNAG, id).await
}

async fn wont_fix_snag(ctx: Ctx, user: Principal, Notes(notes): Notes, mut change: Change) -> Result<Written, Stop> {
    let (id, _) = own_snag(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_property_dev_snag");
    update.put("status", "wont_fix", "");
    update.put("fix_notes", notes, "");
    changed::<SnagResponse>(change, update, SNAG, id).await
}
