//! One package with its bids, the bids alone, and the files of a package. A sealed package is
//! left to Python, which redacts it and records who read it.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, moment, stored, stored::Fraction};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;

use crate::packages::{Package, Row, object, opened, select_packages};

const SEALED: Stop = Stop::Forward("a sealed package is redacted and its readers recorded by Python");

#[derive(FromRow)]
pub(crate) struct StoredBid {
    id: String,
    package_id: String,
    company_name: String,
    contact_email: String,
    total_amount: String,
    currency: String,
    submitted_at: Option<String>,
    status: String,
    notes: String,
    line_items: String,
    metadata: String,
    created_at: String,
    updated_at: String,
    contact_id: Option<String>,
    contact_match_method: Option<String>,
    contact_match_confidence: Option<Fraction>,
}

#[derive(Serialize)]
pub(crate) struct Bid {
    id: String,
    package_id: String,
    company_name: String,
    contact_email: String,
    total_amount: String,
    currency: String,
    submitted_at: Option<String>,
    status: String,
    notes: String,
    line_items: Vec<Value>,
    pub(crate) metadata: Map<String, Value>,
    created_at: String,
    updated_at: String,
    sealed: bool,
    contact_id: Option<String>,
    contact_match_method: Option<String>,
    contact_match_confidence: Option<Fraction>,
}

macro_rules! select_bids {
    ($filter:literal) => {
        concat!(
            "SELECT id, package_id, company_name, contact_email, total_amount, currency, submitted_at, status, notes, \
             line_items::text AS line_items, metadata::text AS metadata, ",
            moment!("created_at"),
            " AS created_at, ",
            moment!("updated_at"),
            " AS updated_at, contact_id, contact_match_method, contact_match_confidence FROM oe_tendering_bid \
             ",
            $filter
        )
    };
}
const LIST: &str = select_bids!(" WHERE package_id = $1 ORDER BY oe_tendering_bid.created_at DESC, company_name, id");
/// With their package Python loads the bids in no order of its own.
const WITH_PACKAGE: &str = select_bids!(" WHERE package_id = $1");

/// One bid by its id.
macro_rules! select_bid {
    () => {
        select_bids!(" WHERE id = $1")
    };
}
pub(crate) use {select_bid, select_bids};

async fn bids_of(ctx: &Ctx, select: &'static str) -> Result<Vec<Bid>, Stop> {
    let id = ctx.id("package_id")?;
    let sealed: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_tendering_sealing WHERE package_id = $1)")
        .bind(id)
        .fetch_one(&ctx.pool)
        .await?;
    if sealed {
        return Err(SEALED);
    }
    let rows: Vec<StoredBid> = sqlx::query_as(select).bind(id).fetch_all(&ctx.pool).await?;
    rows.into_iter().map(bid).collect()
}

pub(crate) fn bid(row: StoredBid) -> Result<Bid, Stop> {
    let line_items = match serde_json::from_str::<Value>(&row.line_items) {
        Ok(Value::Array(items)) if items.iter().all(|item| item.is_object() && stored::alike(item)) => items,
        _ => return Err(Stop::Forward("a stored value of another shape")),
    };
    Ok(Bid {
        id: row.id,
        package_id: row.package_id,
        company_name: row.company_name,
        contact_email: row.contact_email,
        total_amount: row.total_amount,
        currency: row.currency,
        submitted_at: row.submitted_at,
        status: row.status,
        notes: row.notes,
        line_items,
        metadata: object(&row.metadata)?,
        created_at: row.created_at,
        updated_at: row.updated_at,
        sealed: false,
        contact_id: row.contact_id,
        contact_match_method: row.contact_match_method,
        contact_match_confidence: row.contact_match_confidence,
    })
}

#[derive(Serialize)]
struct WithBids {
    #[serde(flatten)]
    package: Package,
    bids: Vec<Bid>,
}

pub(crate) async fn get_package(ctx: Ctx, user: Principal) -> Outcome {
    opened(&ctx, &user).await?;
    let bids = bids_of(&ctx, WITH_PACKAGE).await?;
    let row: Row = sqlx::query_as(concat!(select_packages!(), "WHERE p.id = $1"))
        .bind(ctx.id("package_id")?)
        .fetch_one(&ctx.pool)
        .await?;
    Reply::json(&WithBids { package: Package::new(row)?, bids })
}

pub(crate) async fn bids(ctx: Ctx, user: Principal) -> Outcome {
    opened(&ctx, &user).await?;
    Reply::json(&bids_of(&ctx, LIST).await?)
}

/// `PackageDocumentListResponse` and `BidFileListResponse`: everything in one page.
#[derive(Serialize)]
struct Listed<T> {
    items: Vec<T>,
    total: usize,
    offset: usize,
    limit: usize,
}

fn listed<T: Serialize>(items: Vec<T>) -> Outcome {
    let total = items.len();
    Reply::json(&Listed { items, total, offset: 0, limit: total.max(1) })
}

#[derive(Serialize, FromRow)]
struct Document {
    id: String,
    document_id: String,
    name: String,
    file_size: i32,
    mime_type: String,
    category: String,
    revision_code: Option<String>,
    added_at: String,
}

pub(crate) async fn documents(ctx: Ctx, user: Principal) -> Outcome {
    let package = opened(&ctx, &user).await?;
    let rows: Vec<Document> = sqlx::query_as(concat!(
        "SELECT l.id, d.id AS document_id, d.name, coalesce(d.file_size, 0) AS file_size, ",
        "coalesce(d.mime_type, '') AS mime_type, coalesce(d.category, '') AS category, d.revision_code, ",
        moment!("l.created_at"),
        " AS added_at FROM oe_tendering_package_document l ",
        "JOIN oe_documents_document d ON d.id = l.document_id AND d.project_id = $2 ",
        "WHERE l.package_id = $1 ORDER BY l.created_at, l.id"
    ))
    .bind(ctx.id("package_id")?)
    .bind(&package.project_id)
    .fetch_all(&ctx.pool)
    .await?;
    listed(rows)
}

#[derive(Serialize, FromRow)]
struct BidFile {
    id: String,
    kind: String,
    file_name: String,
    file_size: i32,
    sha256: String,
    uploaded_at: String,
    invitation_id: Option<String>,
    recipient_id: String,
    company_name: String,
    bid_id: Option<String>,
    mime_type: String,
    document_id: Option<String>,
}

pub(crate) async fn bid_files(ctx: Ctx, user: Principal) -> Outcome {
    opened(&ctx, &user).await?;
    let rows: Vec<BidFile> = sqlx::query_as(concat!(
        "SELECT id, kind, file_name, file_size, sha256, ",
        moment!("uploaded_at"),
        " AS uploaded_at, invitation_id, recipient_id, company_name, bid_id, mime_type, document_id ",
        "FROM oe_tendering_bid_file WHERE package_id = $1 ORDER BY oe_tendering_bid_file.uploaded_at DESC, id"
    ))
    .bind(ctx.id("package_id")?)
    .fetch_all(&ctx.pool)
    .await?;
    listed(rows)
}
