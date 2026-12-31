//! Purchase orders: the register of a project, one order, and what was released of its retention.

use std::collections::HashMap;

use http::StatusCode;
use oe_core::{
    Ctx, Money, Outcome, PageQuery, Principal, Refusal, Reply, Rule, Stop, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
    text::{is_id, py_strip},
};
use rust_decimal::Decimal;
use serde::Serialize;
use serde_json::Value;
use sqlx::{PgConnection, PgExecutor, Postgres, QueryBuilder};

use crate::money;

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Order {
    pub id: Id,
    pub project_id: Id,
    pub vendor_contact_id: Option<String>,
    #[sqlx(skip)]
    pub vendor_name: Option<String>,
    pub po_number: String,
    pub po_type: String,
    pub issue_date: Option<String>,
    pub delivery_date: Option<String>,
    pub currency_code: String,
    pub amount_subtotal: String,
    pub tax_amount: String,
    pub amount_total: String,
    pub tax_rate_pct: Option<String>,
    pub status: String,
    pub supplier_acknowledged_at: Option<String>,
    pub supplier_acknowledged_by: Option<String>,
    pub supplier_reference: Option<String>,
    pub supplier_confirmed_delivery_date: Option<String>,
    pub invoice_tolerance_pct: Option<String>,
    pub invoice_tolerance_abs: Option<String>,
    pub payment_terms: Option<String>,
    pub delivery_address: Option<String>,
    pub notes: Option<String>,
    pub created_by: Option<Id>,
    pub metadata: Stored<Record>,
    #[sqlx(skip)]
    pub items: Vec<Item>,
    pub retention_percent: Money,
    pub retain_on_receipt: bool,
    #[serde(skip)]
    pub retainage_released_amount: String,
    #[sqlx(skip)]
    pub retainage_amount: Option<Money>,
    #[sqlx(skip)]
    pub retainage_held: Option<Money>,
    /// Only a write finds something here.
    #[sqlx(skip)]
    pub vendor_warnings: Vec<String>,
    #[sqlx(skip)]
    pub invoiced_net: Option<Money>,
    #[sqlx(skip)]
    pub invoice_count: i64,
    #[sqlx(rename = "created")]
    pub created_at: String,
    #[sqlx(rename = "updated")]
    pub updated_at: String,
}

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Item {
    pub id: Id,
    pub po_id: Id,
    pub description: String,
    pub quantity: String,
    pub unit: Option<String>,
    pub unit_rate: String,
    pub amount: String,
    pub wbs_id: Option<String>,
    pub cost_category: Option<String>,
    pub budget_line_id: Option<Id>,
    pub cost_line_id: Option<Id>,
    pub boq_position_id: Option<Id>,
    pub requisition_item_id: Option<Id>,
    pub sort_order: i32,
    pub required_certificate_type: Option<String>,
    pub requires_inspection: bool,
    #[sqlx(rename = "created")]
    pub created_at: String,
    #[sqlx(rename = "updated")]
    pub updated_at: String,
}

macro_rules! orders {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.project_id, t.vendor_contact_id, t.po_number, t.po_type, t.issue_date, t.delivery_date, ",
            "t.currency_code, t.amount_subtotal, t.tax_amount, t.amount_total, t.tax_rate_pct, t.status, ",
            "t.supplier_acknowledged_at, t.supplier_acknowledged_by, t.supplier_reference, ",
            "t.supplier_confirmed_delivery_date, t.invoice_tolerance_pct, t.invoice_tolerance_abs, ",
            "t.payment_terms, t.delivery_address, t.notes, t.created_by, t.metadata::text AS metadata, ",
            "t.retention_percent, t.retain_on_receipt, t.retainage_released_amount, ",
            moment!("t.created_at"),
            " AS created, ",
            moment!("t.updated_at"),
            " AS updated FROM oe_procurement_po t WHERE ",
            $rest
        )
    };
}

/// The position of each line is asked beside it, which keeps the lines in the order of their table.
const ITEMS: &str = concat!(
    "SELECT i.id, i.po_id, i.description, i.quantity, i.unit, i.unit_rate, i.amount, i.wbs_id, i.cost_category, ",
    "i.budget_line_id, i.cost_line_id, ",
    "(SELECT l.boq_position_id FROM oe_costmodel_cost_line l WHERE l.id = i.cost_line_id) AS boq_position_id, ",
    "i.requisition_item_id, i.sort_order, i.required_certificate_type, i.requires_inspection, ",
    moment!("i.created_at"),
    " AS created, ",
    moment!("i.updated_at"),
    " AS updated FROM oe_procurement_po_item i WHERE i.po_id = ANY($1)",
);

#[derive(sqlx::FromRow)]
struct Vendor {
    id: String,
    company_name: Option<String>,
    legal_name: Option<String>,
    first_name: Option<String>,
    last_name: Option<String>,
    primary_email: Option<String>,
}

impl Vendor {
    /// Company, then the person, then the registered name, then the address; empty for none of them.
    fn name(&self) -> String {
        let part = |text: &Option<String>| Some(py_strip(text.as_deref()?).to_owned()).filter(|text| !text.is_empty());
        let person: Vec<String> = [&self.first_name, &self.last_name].into_iter().filter_map(part).collect();
        part(&self.company_name)
            .or_else(|| Some(person.join(" ")).filter(|text| !text.is_empty()))
            .or_else(|| part(&self.legal_name))
            .or_else(|| part(&self.primary_email))
            .unwrap_or_default()
    }
}

pub(crate) async fn vendor_names(db: impl PgExecutor<'_>, ids: Vec<&str>) -> Result<HashMap<String, String>, Stop> {
    if ids.iter().any(|id| !is_id(id)) {
        return Err(Stop::Forward("a vendor id in another form"));
    }
    if ids.is_empty() {
        return Ok(HashMap::new());
    }
    let rows: Vec<Vendor> = sqlx::query_as(
        "SELECT id, company_name, legal_name, first_name, last_name, primary_email \
           FROM oe_contacts_contact WHERE id = ANY($1)",
    )
    .bind(ids)
    .fetch_all(db)
    .await?;
    Ok(rows.into_iter().map(|row| (row.id.clone(), row.name())).collect())
}

#[derive(sqlx::FromRow)]
pub(crate) struct Invoice {
    purchase_order_id: Option<Id>,
    metadata: Stored<Option<Value>>,
    currency_code: String,
    amount_subtotal: Money,
}

const INVOICES: &str = "\
    SELECT purchase_order_id, metadata::text AS metadata, currency_code, amount_subtotal \
      FROM oe_finance_invoice \
     WHERE project_id = $1 AND invoice_direction = 'payable' AND status IN ('pending', 'approved', 'sent', 'paid')";

/// The codes of a document that lowers what a supplier is owed.
const CREDIT: [&str; 11] = ["381", "81", "83", "261", "262", "296", "308", "396", "420", "458", "532"];

fn is_credit_note(metadata: &Value) -> Result<bool, Stop> {
    let block = metadata.get("einvoice").filter(|block| block.is_object());
    let code = match block.and_then(|block| block.get("type_code")) {
        Some(Value::String(text)) => py_strip(text).to_owned(),
        Some(Value::Number(number)) if number.is_i64() => number.to_string(),
        None | Some(Value::Null | Value::Bool(_)) => String::new(),
        Some(_) => return Err(Stop::Forward("a document type in another form")),
    };
    let flagged = |source: &Value| {
        ["credit_note", "is_credit_note"].iter().any(|key| source.get(key) == Some(&Value::Bool(true)))
    };
    Ok(CREDIT.contains(&code.as_str()) || block.is_some_and(flagged) || flagged(metadata))
}

/// The order an invoice names: its column, else the older stamp in its metadata.
fn linked<'a>(invoice: &'a Invoice, metadata: &'a Value) -> Result<Option<&'a str>, Stop> {
    if let Some(id) = &invoice.purchase_order_id {
        return Ok(Some(&id.0));
    }
    match metadata.get("po_id") {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) if text.is_empty() => Ok(None),
        Some(Value::String(text)) if is_id(text) => Ok(Some(text)),
        Some(_) => Err(Stop::Forward("an order link in another form")),
    }
}

/// What the supplier has invoiced against each order, in the order's currency.
async fn add_invoiced(db: impl PgExecutor<'_>, project: &str, orders: &mut [Order]) -> Result<(), Stop> {
    let mut sums: HashMap<String, (String, Decimal, i64)> = orders
        .iter()
        .map(|order| (order.id.0.clone(), (py_strip(&order.currency_code).to_uppercase(), Decimal::ZERO, 0)))
        .collect();
    if sums.is_empty() {
        return Ok(());
    }
    let invoices: Vec<Invoice> = sqlx::query_as(INVOICES).bind(project).fetch_all(db).await.map_err(failed)?;
    for invoice in &invoices {
        let metadata = invoice.metadata.0.as_ref().filter(|m| m.is_object()).unwrap_or(&Value::Null);
        let Some(order) = linked(invoice, metadata)? else { continue };
        let Some((wanted, net, count)) = sums.get_mut(order) else { continue };
        let currency = py_strip(&invoice.currency_code).to_uppercase();
        if !currency.is_empty() && currency != *wanted {
            continue;
        }
        let amount = invoice.amount_subtotal.0;
        let signed = if is_credit_note(metadata)? { -amount.abs() } else { amount };
        *net = money::add(*net, signed)?;
        *count += 1;
    }
    for order in orders {
        if let Some((_, net, count)) = sums.get(&order.id.0) {
            order.invoiced_net = Some(Money(*net));
            order.invoice_count = *count;
        }
    }
    Ok(())
}

/// The lines, the vendor's name, the retention and the invoiced amount of orders of one project.
async fn finished(db: &mut PgConnection, project: &str, mut orders: Vec<Order>) -> Result<Vec<Order>, Stop> {
    let ids: Vec<&str> = orders.iter().map(|order| order.id.0.as_str()).collect();
    let items: Vec<Item> = sqlx::query_as(ITEMS).bind(ids).fetch_all(&mut *db).await.map_err(failed)?;
    let vendors = orders.iter().filter_map(|order| order.vendor_contact_id.as_deref()).filter(|id| !id.is_empty());
    let names = vendor_names(&mut *db, vendors.collect()).await?;
    add_invoiced(db, project, &mut orders).await?;
    let mut lines: HashMap<String, Vec<Item>> = HashMap::new();
    for item in items {
        lines.entry(item.po_id.0.clone()).or_default().push(item);
    }
    for order in &mut orders {
        order.items = lines.remove(&order.id.0).unwrap_or_default();
        order.vendor_name = order.vendor_contact_id.as_ref().and_then(|id| names.get(id).cloned());
        if order.vendor_name.as_deref().is_none_or(str::is_empty)
            && let Some(Value::String(supplier)) = order.metadata.0.get("supplier_name")
            && !py_strip(supplier).is_empty()
        {
            order.vendor_name = Some(py_strip(supplier).to_owned());
        }
        let (withheld, held) =
            money::retainage(&order.amount_total, order.retention_percent.0, &order.retainage_released_amount)?;
        order.retainage_amount = Some(Money(withheld));
        order.retainage_held = Some(Money(held));
    }
    Ok(orders)
}

/// Python writes the offset before the limit here.
#[derive(Serialize)]
pub(crate) struct Listed<T> {
    pub items: Vec<T>,
    pub total: i64,
    pub offset: i64,
    pub limit: i64,
}

pub(crate) fn page(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)
}

/// The text of the search box, at most 100 characters as Python allows.
pub(crate) fn search(ctx: &Ctx) -> Result<Option<String>, Stop> {
    let needle = ask::text(ctx, "search", 0, 100)?.map(py_strip).filter(|text| !text.is_empty());
    Ok(needle.map(|text| format!("%{}%", text.replace('\\', "\\\\").replace('%', "\\%").replace('_', "\\_"))))
}

const ORDERS: &str = orders!("t.project_id = ");
const ORDER: &str = orders!("t.id = $1");

pub(crate) async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let page = page(&ctx)?;
    let like = search(&ctx)?;
    let project = ctx.project()?;
    let status = ask::text(&ctx, "status", 0, 10_000)?;
    let vendor = ask::text(&ctx, "vendor_contact_id", 0, 10_000)?;
    let mut counted = QueryBuilder::<Postgres>::new("SELECT count(*) FROM oe_procurement_po t WHERE t.project_id = ");
    let mut query = QueryBuilder::<Postgres>::new(ORDERS);
    for builder in [&mut counted, &mut query] {
        builder.push_bind(project);
        if let Some(status) = status {
            builder.push(" AND t.status = ").push_bind(status);
        }
        if let Some(vendor) = vendor {
            builder.push(" AND t.vendor_contact_id = ").push_bind(vendor);
        }
        if let Some(like) = &like {
            builder.push(" AND (t.po_number ILIKE ").push_bind(like.clone()).push(" ESCAPE '\\'");
            builder.push(" OR t.vendor_contact_id IN (SELECT c.id FROM oe_contacts_contact c WHERE ");
            builder.push("c.company_name ILIKE ").push_bind(like.clone()).push(" ESCAPE '\\'");
            builder.push(" OR c.legal_name ILIKE ").push_bind(like.clone()).push(" ESCAPE '\\'");
            builder.push(" OR c.first_name ILIKE ").push_bind(like.clone()).push(" ESCAPE '\\'");
            builder.push(" OR c.last_name ILIKE ").push_bind(like.clone()).push(" ESCAPE '\\'))");
        }
    }
    query.push(" ORDER BY t.created_at DESC LIMIT ").push_bind(page.limit);
    query.push(" OFFSET ").push_bind(page.offset);
    let total: i64 = counted.build_query_scalar().fetch_one(&ctx.pool).await.map_err(failed)?;
    let rows: Vec<Order> = query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    let items = finished(&mut *ctx.pool.acquire().await?, project, rows).await?;
    Reply::json(&Listed { items, total, offset: page.offset, limit: page.limit })
}

pub(crate) fn missing() -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, "Purchase order not found").into()
}

/// The order as it stands in this transaction, with what the answer adds to it.
pub(crate) async fn one(db: &mut PgConnection, id: &str) -> Result<Order, Stop> {
    let row: Option<Order> = sqlx::query_as(ORDER).bind(id).fetch_optional(&mut *db).await.map_err(failed)?;
    let row = row.ok_or_else(missing)?;
    let project = row.project_id.0.clone();
    Ok(finished(db, &project, vec![row]).await?.remove(0))
}

/// How many payable invoices of any status name the order.
pub(crate) async fn invoices_of(db: &mut PgConnection, order: &Order) -> Result<i64, Stop> {
    const ALL: &str = "SELECT purchase_order_id, metadata::text AS metadata, currency_code, amount_subtotal \
                         FROM oe_finance_invoice WHERE project_id = $1 AND invoice_direction = 'payable'";
    let invoices: Vec<Invoice> = sqlx::query_as(ALL).bind(&order.project_id.0).fetch_all(db).await.map_err(failed)?;
    let mut count = 0;
    for invoice in &invoices {
        let metadata = invoice.metadata.0.as_ref().filter(|m| m.is_object()).unwrap_or(&Value::Null);
        count += i64::from(linked(invoice, metadata)? == Some(order.id.0.as_str()));
    }
    Ok(count)
}

pub(crate) async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Order> =
        sqlx::query_as(ORDER).bind(ctx.id("po_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or_else(missing)?;
    let project = row.project_id.0.clone();
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    Reply::json(&finished(&mut *ctx.pool.acquire().await?, &project, vec![row]).await?.remove(0))
}

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Release {
    id: Id,
    po_id: Id,
    release_date: String,
    release_amount: Money,
    release_reason: Option<String>,
    released_by_id: Option<Id>,
    created_at: String,
}

const RELEASES: &str = concat!(
    "SELECT id, po_id, release_date, release_amount, release_reason, released_by_id, ",
    moment!("created_at"),
    " AS created_at FROM oe_procurement_po_retainage_release WHERE po_id = $1 ",
    "ORDER BY release_date DESC LIMIT $2 OFFSET $3",
);

pub(crate) async fn release(db: &mut PgConnection, id: &str) -> Result<Release, Stop> {
    const ONE: &str = concat!(
        "SELECT id, po_id, release_date, release_amount, release_reason, released_by_id, ",
        moment!("created_at"),
        " AS created_at FROM oe_procurement_po_retainage_release WHERE id = $1",
    );
    sqlx::query_as(ONE).bind(id).fetch_one(db).await.map_err(failed)
}

pub(crate) fn release_page(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 100, 500)
}

pub(crate) async fn releases(ctx: Ctx, user: Principal) -> Outcome {
    let page = release_page(&ctx)?;
    let id = ctx.id("po_id")?;
    let project: Option<Id> = sqlx::query_scalar("SELECT project_id FROM oe_procurement_po WHERE id = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    projects::check(&ctx.pool, &project.ok_or_else(missing)?.0, &user, Rule::Shared).await?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_procurement_po_retainage_release WHERE po_id = $1")
        .bind(id)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let items: Vec<Release> = sqlx::query_as(RELEASES)
        .bind(id)
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Listed { items, total, offset: page.offset, limit: page.limit })
}
