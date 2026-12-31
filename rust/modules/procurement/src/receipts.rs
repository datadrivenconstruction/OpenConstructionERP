//! Goods receipts, of a project or of one order, and the two figures above the register.

use std::collections::HashMap;

use oe_core::{
    Change, Ctx, Events, History, Outcome, Principal, Reply, Rule, Stop, Written, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use rust_decimal::Decimal;
use serde::{Serialize, Serializer, ser::SerializeMap};
use sqlx::{PgConnection, Postgres, QueryBuilder};

use crate::{
    money,
    orders::{Listed, missing, page},
};

#[derive(Serialize, sqlx::FromRow)]
struct Certificate {
    id: Id,
    receipt_id: Id,
    gr_item_id: Id,
    certificate_type: String,
    certificate_number: String,
    issuer: Option<String>,
    issue_date: Option<String>,
    document_id: Option<Id>,
    batch_number: Option<String>,
    source: String,
    created_at: String,
}

#[derive(Serialize, sqlx::FromRow)]
struct Item {
    id: Id,
    receipt_id: Id,
    po_item_id: Option<Id>,
    quantity_ordered: String,
    quantity_received: String,
    quantity_rejected: String,
    rejection_reason: Option<String>,
    batch_lot: Option<String>,
    serial_numbers: Option<Stored<Option<Vec<String>>>>,
    #[sqlx(skip)]
    certificates: Vec<Certificate>,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(rename = "updated")]
    updated_at: String,
}

#[derive(Serialize, sqlx::FromRow)]
struct Receipt {
    id: Id,
    po_id: Id,
    receipt_date: String,
    received_by_id: Option<Id>,
    delivery_note_number: Option<String>,
    status: String,
    notes: Option<String>,
    metadata: Stored<Record>,
    #[sqlx(skip)]
    items: Vec<Item>,
    source: String,
    portal_user_id: Option<Id>,
    approval_instance_id: Option<Id>,
    inspection_id: Option<Id>,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(rename = "updated")]
    updated_at: String,
    po_number: String,
}

/// The answer repeats two stored fields under other names and adds up the lines.
struct Shown {
    receipt: Receipt,
    received: Decimal,
    ordered: Decimal,
}

impl Serialize for Shown {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let r = &self.receipt;
        let mut map = serializer.serialize_map(None)?;
        map.serialize_entry("id", &r.id)?;
        map.serialize_entry("po_id", &r.po_id)?;
        map.serialize_entry("receipt_date", &r.receipt_date)?;
        map.serialize_entry("received_by_id", &r.received_by_id)?;
        map.serialize_entry("delivery_note_number", &r.delivery_note_number)?;
        map.serialize_entry("status", &r.status)?;
        map.serialize_entry("notes", &r.notes)?;
        map.serialize_entry("metadata", &r.metadata)?;
        map.serialize_entry("items", &r.items)?;
        map.serialize_entry("source", &r.source)?;
        map.serialize_entry("portal_user_id", &r.portal_user_id)?;
        map.serialize_entry("approval_instance_id", &r.approval_instance_id)?;
        map.serialize_entry("inspection_id", &r.inspection_id)?;
        map.serialize_entry("created_at", &r.created_at)?;
        map.serialize_entry("updated_at", &r.updated_at)?;
        map.serialize_entry("gr_reference", &r.delivery_note_number)?;
        map.serialize_entry("po_number", &r.po_number)?;
        map.serialize_entry("received_qty", &self.received.to_string())?;
        map.serialize_entry("ordered_qty", &self.ordered.to_string())?;
        map.serialize_entry("description", &r.notes)?;
        map.end()
    }
}

macro_rules! receipts {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.po_id, t.receipt_date, t.received_by_id, t.delivery_note_number, t.status, t.notes, ",
            "t.metadata::text AS metadata, t.source, t.portal_user_id, t.approval_instance_id, t.inspection_id, ",
            moment!("t.created_at"),
            " AS created, ",
            moment!("t.updated_at"),
            " AS updated, o.po_number FROM oe_procurement_goods_receipt t ",
            "JOIN oe_procurement_po o ON o.id = t.po_id WHERE ",
            $rest
        )
    };
}

const ITEMS: &str = concat!(
    "SELECT id, receipt_id, po_item_id, quantity_ordered, quantity_received, quantity_rejected, rejection_reason, ",
    "batch_lot, serial_numbers::text AS serial_numbers, ",
    moment!("created_at"),
    " AS created, ",
    moment!("updated_at"),
    " AS updated FROM oe_procurement_gr_item WHERE receipt_id = ANY($1)",
);

const CERTIFICATES: &str = concat!(
    "SELECT id, receipt_id, gr_item_id, certificate_type, certificate_number, issuer, issue_date, document_id, ",
    "batch_number, source, ",
    moment!("t.created_at"),
    " AS created_at FROM oe_procurement_gr_cert t WHERE gr_item_id = ANY($1) ORDER BY t.created_at",
);

/// A quantity Python cannot read does not count there; here it is left to Python.
fn quantity(text: &str) -> Result<Decimal, Stop> {
    if text.is_empty() { Ok(Decimal::ZERO) } else { money::plain(text) }
}

async fn finished(db: &mut PgConnection, receipts: Vec<Receipt>) -> Result<Vec<Shown>, Stop> {
    let ids: Vec<&str> = receipts.iter().map(|receipt| receipt.id.0.as_str()).collect();
    let items: Vec<Item> = sqlx::query_as(ITEMS).bind(ids).fetch_all(&mut *db).await.map_err(failed)?;
    let ids: Vec<&str> = items.iter().map(|item| item.id.0.as_str()).collect();
    let certificates: Vec<Certificate> =
        sqlx::query_as(CERTIFICATES).bind(ids).fetch_all(&mut *db).await.map_err(failed)?;
    let mut by_item: HashMap<String, Vec<Certificate>> = HashMap::new();
    for certificate in certificates {
        by_item.entry(certificate.gr_item_id.0.clone()).or_default().push(certificate);
    }
    let mut by_receipt: HashMap<String, Vec<Item>> = HashMap::new();
    for mut item in items {
        item.certificates = by_item.remove(&item.id.0).unwrap_or_default();
        by_receipt.entry(item.receipt_id.0.clone()).or_default().push(item);
    }
    let mut shown = Vec::with_capacity(receipts.len());
    for mut receipt in receipts {
        receipt.items = by_receipt.remove(&receipt.id.0).unwrap_or_default();
        let (mut received, mut ordered) = (Decimal::ZERO, Decimal::ZERO);
        for item in &receipt.items {
            received = money::add(received, quantity(&item.quantity_received)?)?;
            ordered = money::add(ordered, quantity(&item.quantity_ordered)?)?;
        }
        shown.push(Shown { receipt, received, ordered });
    }
    Ok(shown)
}

const OF_PROJECT: &str = receipts!("o.project_id = ");
const OF_ORDER: &str = receipts!("t.po_id = ");

/// With a project the order is not looked at, as in Python.
pub(crate) async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let page = page(&ctx)?;
    let order = ask::id(&ctx, "po_id")?;
    let project = ask::id(&ctx, "project_id")?;
    let status = ask::text(&ctx, "status", 0, 10_000)?;
    let (select, column, scope) = if let Some(project) = project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
        (OF_PROJECT, "o.project_id = ", project)
    } else {
        let order = order.ok_or(Stop::Forward("Python refuses a list without a scope"))?;
        let of: Option<Id> = sqlx::query_scalar("SELECT project_id FROM oe_procurement_po WHERE id = $1")
            .bind(order)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
        projects::check(&ctx.pool, &of.ok_or_else(missing)?.0, &user, Rule::Shared).await?;
        (OF_ORDER, "t.po_id = ", order)
    };
    let mut counted = QueryBuilder::<Postgres>::new(
        "SELECT count(*) FROM oe_procurement_goods_receipt t JOIN oe_procurement_po o ON o.id = t.po_id WHERE ",
    );
    counted.push(column);
    let mut query = QueryBuilder::<Postgres>::new(select);
    for builder in [&mut counted, &mut query] {
        builder.push_bind(scope);
        if let Some(status) = status {
            builder.push(" AND t.status = ").push_bind(status);
        }
    }
    query.push(" ORDER BY t.created_at DESC LIMIT ").push_bind(page.limit);
    query.push(" OFFSET ").push_bind(page.offset);
    let total: i64 = counted.build_query_scalar().fetch_one(&ctx.pool).await.map_err(failed)?;
    let rows: Vec<Receipt> = query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    let items = finished(&mut db, rows).await?;
    Reply::json(&Listed { items, total, offset: page.offset, limit: page.limit })
}

const OF_ID: &str = receipts!("t.id = $1");

/// A certificate is taken off a receipt that is still a draft.
pub(crate) async fn delete_certificate(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let receipt = ctx.id("gr_id")?;
    let certificate = ctx.id("certificate_id")?;
    let held: Option<(String, Id)> = sqlx::query_as(
        "SELECT t.status, o.project_id FROM oe_procurement_goods_receipt t \
         JOIN oe_procurement_po o ON o.id = t.po_id WHERE t.id = $1 FOR NO KEY UPDATE OF t",
    )
    .bind(receipt)
    .fetch_optional(change.db())
    .await?;
    let (status, project) = held.ok_or(Stop::Forward("no such receipt"))?;
    projects::check(&ctx.pool, &project.0, &user, Rule::Shared).await?;
    if status != "draft" {
        return Err(Stop::Forward("Python refuses a receipt that is no draft"));
    }
    let gone = sqlx::query("DELETE FROM oe_procurement_gr_cert WHERE id = $1 AND receipt_id = $2")
        .bind(certificate)
        .bind(receipt)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(Stop::Forward("no such certificate"));
    }
    let rows: Vec<Receipt> = sqlx::query_as(OF_ID).bind(receipt).fetch_all(change.db()).await?;
    let shown = finished(change.db(), rows).await?.pop().ok_or(Stop::Forward("no such receipt"))?;
    let reply = Reply::json(&shown)?;
    let history = History::Silent("Python writes no history for a certificate");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}
