//! Goods receipts, of a project or of one order, and the two figures above the register.

use std::collections::HashMap;

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Outcome, Principal, Refusal, Reply, Rule,
    State, Stop, Written, ask,
    body::{self, id, stripped},
    json::dumps,
    moment, new_id,
    num::Num,
    projects,
    stored::{Id, Record, Stored, failed},
};
use rust_decimal::Decimal;
use serde::{Serialize, Serializer, ser::SerializeMap};
use serde_json::{Map, Value, json};
use sqlx::{PgConnection, Postgres, QueryBuilder};

use crate::{
    decisions::not_negative,
    money,
    order_writes::{Known, dated, written},
    orders::{Listed, missing, page},
    requests::{at_least_nothing, quantity as counted},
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
    /// The answer to a new receipt leaves it out.
    po_number: Option<String>,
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
    let certificates: Vec<Certificate> = sqlx::query_as(CERTIFICATES).bind(ids).fetch_all(db).await.map_err(failed)?;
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

/// A receipt just written, in this transaction.
pub(crate) async fn fresh(db: &mut PgConnection, id: &str) -> Outcome {
    let mut row: Receipt = sqlx::query_as(receipts!("t.id = $1")).bind(id).fetch_one(&mut *db).await.map_err(failed)?;
    row.po_number = None;
    Reply::json(&finished(db, vec![row]).await?.remove(0))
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
    let items = finished(&mut *ctx.pool.acquire().await?, rows).await?;
    Reply::json(&Listed { items, total, offset: page.offset, limit: page.limit })
}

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
    let rows: Vec<Receipt> = sqlx::query_as(receipts!("t.id = $1")).bind(receipt).fetch_all(change.db()).await?;
    let mut shown = finished(change.db(), rows).await?.pop().ok_or(Stop::Forward("no such receipt"))?;
    shown.receipt.po_number = None;
    let reply = Reply::json(&shown)?;
    let history = History::Silent("Python writes no history for a certificate");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

struct Paper {
    kind: String,
    number: String,
    issuer: Option<String>,
    issued: Option<String>,
    document: Option<String>,
    batch: Option<String>,
}

struct Delivered {
    line: Option<String>,
    ordered: String,
    received: String,
    rejected: String,
    reason: Option<String>,
    batch: Option<String>,
    serials: Option<Vec<String>>,
    papers: Vec<Paper>,
}

fn paper(value: &Value, known: &Known) -> Option<Paper> {
    let fields = Fields::of(value)?;
    let text = |name: &str, most: usize| Some(fields.get(name, stripped(0, most)).ok()?.optional());
    Some(Paper {
        kind: fields.get("certificate_type", |value| known.code(value)).ok()?.required().ok()??,
        number: fields.get("certificate_number", stripped(0, 100)).ok()?.or(String::new()).ok()?,
        issuer: text("issuer", 255)?,
        issued: fields.get("issue_date", dated).ok()?.optional(),
        document: fields.get("document_id", id).ok()?.optional(),
        batch: text("batch_number", 100)?,
    })
}

/// Serial numbers are not blank, no two are the same, and there are no more of them than units.
fn serials(value: &Value, received: Num) -> Option<Vec<String>> {
    let numbers = body::list(0, 10_000, stripped(1, 100))(value)?;
    let mut distinct: Vec<&String> = numbers.iter().collect();
    distinct.sort_unstable();
    distinct.dedup();
    let fits = Num::new(numbers.len() as u128, 0).compare(received).is_ok_and(std::cmp::Ordering::is_le);
    (numbers.is_empty() || (fits && distinct.len() == numbers.len())).then_some(numbers)
}

fn delivered(value: &Value, known: &Known) -> Option<Delivered> {
    let fields = Fields::of(value)?;
    let number = |name: &str| fields.get(name, written).ok()?.or("0".to_owned()).ok();
    let (received, rejected) = (number("quantity_received")?, number("quantity_rejected")?);
    let got = not_negative(&json!(received))?;
    if not_negative(&json!(rejected))?.compare(got).ok()?.is_gt() {
        return None;
    }
    let papers = |value: &Value| {
        let papers = value.as_array().filter(|papers| papers.len() <= 50)?;
        papers.iter().map(|value| paper(value, known)).collect::<Option<Vec<_>>>()
    };
    Some(Delivered {
        line: fields.get("po_item_id", id).ok()?.optional(),
        ordered: number("quantity_ordered")?,
        received,
        rejected,
        reason: fields.get("rejection_reason", stripped(0, usize::MAX)).ok()?.optional(),
        batch: fields.get("batch_lot", stripped(0, 100)).ok()?.optional(),
        serials: fields.get("serial_numbers", |value| serials(value, got)).ok()?.optional(),
        papers: fields.get("certificates", papers).ok()?.or(Vec::new()).ok()?,
    })
}

struct New {
    order: String,
    day: String,
    by: Option<String>,
    note: Option<String>,
    status: String,
    notes: Option<String>,
    lines: Vec<Delivered>,
    metadata: Map<String, Value>,
}

impl Input for New {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let known = Known::read(ctx)?;
        let lines =
            |value: &Value| value.as_array()?.iter().map(|value| delivered(value, &known)).collect::<Option<Vec<_>>>();
        Ok(Self {
            order: fields.get("po_id", id)?.required()?,
            day: fields.get("receipt_date", dated)?.required()?,
            by: fields.get("received_by_id", id)?.optional(),
            note: fields.get("delivery_note_number", stripped(0, 100))?.optional(),
            status: fields.get("status", stripped(0, 50))?.or("draft".to_owned())?,
            notes: fields.get("notes", stripped(0, 5000))?.optional(),
            lines: fields.get("items", lines)?.or(Vec::new())?,
            metadata: fields.get("metadata", body::record)?.or(Map::new())?,
        })
    }
}

fn refused(detail: String) -> Stop {
    Refusal::new(StatusCode::BAD_REQUEST, detail).into()
}

/// What earlier confirmed receipts have accepted on each line, added up as floats as Python does.
const ACCEPTED: &str = "\
    SELECT g.po_item_id, sum(greatest( \
                CASE WHEN g.quantity_received ~ '^\\s*[-+]?[0-9]+(\\.[0-9]+)?([eE][-+]?[0-9]+)?\\s*$' \
                     THEN g.quantity_received::double precision ELSE 0 END \
              - CASE WHEN g.quantity_rejected ~ '^\\s*[-+]?[0-9]+(\\.[0-9]+)?([eE][-+]?[0-9]+)?\\s*$' \
                     THEN g.quantity_rejected::double precision ELSE 0 END, 0)) \
      FROM oe_procurement_gr_item g JOIN oe_procurement_goods_receipt r ON r.id = g.receipt_id \
     WHERE r.status = 'confirmed' AND g.po_item_id = ANY($1) GROUP BY g.po_item_id";

/// No line may take in more than was ordered, all confirmed receipts together.
async fn within_order(db: &mut PgConnection, order: &str, lines: &[Delivered]) -> Result<(), Stop> {
    let ordered: Vec<(String, String, String)> =
        sqlx::query_as("SELECT id, quantity, description FROM oe_procurement_po_item WHERE po_id = $1")
            .bind(order)
            .fetch_all(&mut *db)
            .await?;
    let ordered: HashMap<String, (String, String)> =
        ordered.into_iter().map(|(id, quantity, description)| (id, (quantity, description))).collect();
    let named: Vec<&str> = lines.iter().filter_map(|line| line.line.as_deref()).collect();
    let accepted: Vec<(String, f64)> = sqlx::query_as(ACCEPTED).bind(named).fetch_all(db).await?;
    let accepted: HashMap<String, f64> = accepted.into_iter().collect();
    for line in lines {
        let Some(id) = &line.line else { continue };
        let Some((quantity, description)) = ordered.get(id) else {
            return Err(refused(format!("PO item {id} not found in purchase order {order}")));
        };
        let Some(quantity) = Num::read(quantity)? else { continue };
        let taken = at_least_nothing(counted(&line.received)?.minus(counted(&line.rejected)?)?);
        let sum = accepted.get(id).map_or(Ok(Num::ZERO), |sum| Num::of_float(*sum))?.plus(taken)?;
        if sum.compare(quantity.plus(Num::new(1, 3))?)?.is_gt() {
            return Err(refused(format!(
                "Received quantity ({sum}) exceeds ordered quantity ({quantity}) for PO item '{description}'"
            )));
        }
    }
    Ok(())
}

async fn known_documents(db: &mut PgConnection, project: &str, lines: &[Delivered]) -> Result<(), Stop> {
    let mut wanted: Vec<&str> =
        lines.iter().flat_map(|line| &line.papers).filter_map(|paper| paper.document.as_deref()).collect();
    wanted.sort_unstable();
    wanted.dedup();
    if wanted.is_empty() {
        return Ok(());
    }
    let found: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_documents_document WHERE project_id = $1 AND id = ANY($2)")
            .bind(project)
            .bind(&wanted)
            .fetch_one(db)
            .await?;
    if usize::try_from(found).is_ok_and(|found| found == wanted.len()) {
        return Ok(());
    }
    let detail = json!({
        "code": "document_not_in_project",
        "message": "An attached document does not belong to this project.",
    });
    Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into())
}

async fn add(db: &mut PgConnection, receipt: &str, line: &Delivered, user: &str) -> Result<(), Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_procurement_gr_item (id, created_at, updated_at, receipt_id, po_item_id, quantity_ordered, \
         quantity_received, quantity_rejected, rejection_reason, batch_lot, serial_numbers) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(receipt)
    .bind(&line.line)
    .bind(&line.ordered)
    .bind(&line.received)
    .bind(&line.rejected)
    .bind(&line.reason)
    .bind(&line.batch)
    .bind(dumps(&json!(line.serials)))
    .execute(&mut *db)
    .await?;
    for paper in &line.papers {
        sqlx::query(
            "INSERT INTO oe_procurement_gr_cert (id, created_at, updated_at, receipt_id, gr_item_id, \
             certificate_type, certificate_number, issuer, issue_date, document_id, batch_number, source, created_by) \
             SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, 'site', $10 FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(receipt)
        .bind(&id)
        .bind(&paper.kind)
        .bind(&paper.number)
        .bind(&paper.issuer)
        .bind(&paper.issued)
        .bind(&paper.document)
        .bind(&paper.batch)
        .bind(user)
        .execute(&mut *db)
        .await?;
    }
    Ok(())
}

async fn create(ctx: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let order: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_procurement_po WHERE id = $1 FOR UPDATE")
            .bind(&new.order)
            .fetch_optional(change.db())
            .await?;
    let (project, status) = order.ok_or_else(missing)?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if new.status != "draft" {
        return Err(refused(format!(
            "A goods receipt must be created in 'draft' status, not '{}'. Use the confirm action to advance it.",
            new.status
        )));
    }
    if !["issued", "partially_received"].contains(&status.as_str()) {
        return Err(refused(format!(
            "Cannot create goods receipt for PO in status '{status}'. PO must be issued or partially_received."
        )));
    }
    within_order(change.db(), &new.order, &new.lines).await?;
    known_documents(change.db(), &project, &new.lines).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_procurement_goods_receipt (id, created_at, updated_at, po_id, receipt_date, received_by_id, \
         delivery_note_number, status, notes, source, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, 'draft', $6, 'site', $7::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.order)
    .bind(&new.day)
    .bind(new.by.as_deref().unwrap_or(&user.id))
    .bind(&new.note)
    .bind(&new.notes)
    .bind(dumps(&Value::Object(new.metadata)))
    .execute(change.db())
    .await?;
    for line in &new.lines {
        add(change.db(), &id, line, &user.id).await?;
    }
    let data = json!({
        "gr_id": id,
        "po_id": new.order,
        "project_id": project,
        "status": "draft",
        "item_count": new.lines.len(),
        "source": "site",
    });
    let object = format!("goods_receipt:{id}");
    let sent = vec![Event { name: "procurement.gr.created", source_module: "oe_procurement", object, data }];
    let reply = fresh(change.db(), &id).await?.created();
    Ok(change.done(reply, History::Silent("Python logs no receipt before it is confirmed"), Events::Send(sent)))
}

pub(crate) fn declare(module: Module) -> Module {
    let access = Access::NoProject {
        permission: Some("procurement.create"),
        reason: "the handler checks the project of the order in the body",
    };
    module.write_body("receive", Method::POST, "/api/v1/procurement/goods-receipts/", access, State::On, create)
}
