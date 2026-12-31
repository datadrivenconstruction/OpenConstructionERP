//! Purchase orders that are raised, corrected, approved, issued, cancelled and deleted, and retention
//! that is paid out.

use std::collections::HashMap;

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Entry, Event, Events, Fail, Fields, Found, History, Input, Module, Money, Principal,
    Refusal, Reply, Rule, RuleSet, State, Stop, Update, Written,
    body::{self, id, stripped},
    json::dumps,
    new_id,
    num::Num,
    projects,
    registry::Currencies,
    text::{is_id, py_strip},
};
use serde::Deserialize;
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::{
    decisions::{conflict, fresh, moment, not_negative, note, refresh, unless},
    money,
    orders::{Item, Order, invoices_of, missing, one, release},
    requests::load_without,
};

type Meta = Map<String, Value>;

/// The order of the path, locked, for who may open its project.
async fn opened(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Order, Stop> {
    let id = ctx.id("po_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_procurement_po WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    projects::check(&ctx.pool, &project.ok_or_else(missing)?, user, Rule::Shared).await?;
    one(change.db(), id).await
}

fn order_update() -> Update {
    Update::new("oe_procurement_po")
}

fn event(name: &'static str, order: &str, data: Value) -> Event {
    Event { name, source_module: "oe_procurement", object: format!("purchase_order:{order}"), data }
}

fn logged(order: &Order, action: &'static str, metadata: Meta) -> Entry {
    Entry::of(Activity { entity_type: "purchase_order", entity_id: order.id.0.clone(), action, module: None, metadata })
}

fn moved(order: &Order, (from, to): (&str, &str), reason: &str, actor: Option<&str>) -> History {
    let metadata = Meta::from_iter([("po_number".to_owned(), json!(order.po_number))]);
    History::Full(Box::new(Entry {
        from: Some(from.to_owned()),
        to: Some(to.to_owned()),
        reason: Some(reason.to_owned()),
        actor: actor.map(str::to_owned),
        ..logged(order, "status_changed", metadata)
    }))
}

/// `_holders_conflict`
fn held(code: &str, message: String, remediation: &str, holders: &[(&str, i64)]) -> Stop {
    let holders: Vec<Value> = holders.iter().map(|(kind, count)| json!({"kind": kind, "count": count})).collect();
    conflict(json!({"code": code, "message": message, "remediation": remediation, "holders": holders}))
}

const COMMITTED: [&str; 3] = ["approved", "issued", "partially_received"];

/// Requisitions converted into the order need to be ordered again: `release_requisitions_for_po`.
async fn let_go(db: &mut PgConnection, order: &str, action: &str) -> Result<Vec<Event>, Stop> {
    let mut sent = Vec::new();
    for id in linked(db, order).await? {
        let loaded = load_without(db, &id, Some(order)).await?;
        let request = &loaded.request;
        let mut update = fresh();
        let status = refresh(db, &loaded, &mut update).await?.unwrap_or(&request.status);
        let extras = Meta::from_iter([
            ("previous".to_owned(), json!(request.status)),
            ("status".to_owned(), json!(status)),
            ("reason".to_owned(), json!(action)),
            ("po_id".to_owned(), json!(order)),
        ]);
        note(db, request, request.meta()?, update, ("released", status, None), extras).await?;
        let data = json!({
            "requisition_id": request.id.0,
            "req_number": request.req_number,
            "project_id": request.project_id.0,
            "status": status,
            "previous_status": request.status,
            "actor_id": null,
            "po_id": order,
            "reason": action,
        });
        sent.push(crate::decisions::event("procurement.requisition.released", request, data));
    }
    Ok(sent)
}

/// `_requisitions_linked_to_po`
async fn linked(db: &mut PgConnection, order: &str) -> Result<Vec<String>, Stop> {
    Ok(sqlx::query_scalar(
        "SELECT r.id FROM oe_procurement_requisition r WHERE r.status IN ('approved', 'ordered') AND (r.po_id = $1 \
         OR r.id IN (SELECT i.requisition_id FROM oe_procurement_req_item i JOIN oe_procurement_po_item l \
                        ON l.requisition_item_id = i.id WHERE l.po_id = $1)) \
         ORDER BY r.req_number, r.id FOR UPDATE",
    )
    .bind(order)
    .fetch_all(db)
    .await?)
}

/// A changed line can leave something to order again, or nothing: `sync_requisitions_for_po`.
async fn follow(db: &mut PgConnection, order: &str) -> Result<(), Stop> {
    for id in linked(db, order).await? {
        let loaded = load_without(db, &id, None).await?;
        let request = &loaded.request;
        let mut update = fresh();
        let Some(status) = refresh(db, &loaded, &mut update).await? else {
            update.run(&id, db).await?;
            continue;
        };
        let extras = Meta::from_iter([
            ("previous".to_owned(), json!(request.status)),
            ("status".to_owned(), json!(status)),
            ("po_id".to_owned(), json!(order)),
        ]);
        note(db, request, request.meta()?, update, ("order_changed", status, None), extras).await?;
    }
    Ok(())
}

/// `_refuse_if_po_is_held`: what still refers to the order keeps it, a requisition lets it go.
async fn released(db: &mut PgConnection, order: &Order, cancel: bool) -> Result<Vec<Event>, Stop> {
    let id = &order.id.0;
    let sent = let_go(db, id, if cancel { "po_cancel" } else { "po_delete" }).await?;
    let invoices = invoices_of(db, order).await?;
    let (receipts, releases, requisitions): (i64, i64, i64) = sqlx::query_as(
        "SELECT (SELECT count(*) FROM oe_procurement_goods_receipt WHERE po_id = $1), \
                (SELECT count(*) FROM oe_procurement_po_retainage_release WHERE po_id = $1), \
                (SELECT count(*) FROM oe_procurement_requisition WHERE po_id = $1)",
    )
    .bind(id)
    .fetch_one(db)
    .await?;
    let holders: Vec<(&str, i64)> = [
        ("goods_receipt", receipts),
        ("payable_invoice", invoices),
        ("retainage_release", releases),
        ("requisition", requisitions),
    ]
    .into_iter()
    .filter(|(_, count)| *count > 0)
    .collect();
    if holders.is_empty() {
        return Ok(sent);
    }
    let message = still_held(&order.po_number, cancel, &holders);
    let remediation = "Reverse or detach those records first, or close the purchase order short so the register keeps \
                       what was actually ordered and received.";
    Err(held("purchase_order_has_dependents", message, remediation, &holders))
}

fn still_held(number: &str, cancel: bool, holders: &[(&str, i64)]) -> String {
    let words = |(kind, count): &(&str, i64)| {
        let label = match *kind {
            "requisition" => "material requisition".to_owned(),
            kind => kind.replace('_', " "),
        };
        format!("{count} {label}{}", if *count == 1 { "" } else { "s" })
    };
    let described = holders.iter().map(words).collect::<Vec<_>>().join(", ");
    let verb = if holders.iter().map(|(_, count)| count).sum::<i64>() == 1 { "refers" } else { "refer" };
    let done = if cancel { "cancelled" } else { "deleted" };
    format!("Purchase order {number} cannot be {done}: {described} still {verb} to it.")
}

fn allowed(from: &str) -> &'static [&'static str] {
    match from {
        "draft" => &["approved", "cancelled"],
        "approved" => &["cancelled", "draft", "issued"],
        "issued" => &["cancelled", "completed", "partially_received"],
        "partially_received" => &["cancelled", "completed"],
        "cancelled" => &["draft"],
        _ => &[],
    }
}

struct Reason(Option<String>);

impl Input for Reason {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("reason", stripped(0, 1000))?.optional()))
    }
}

async fn cancel(ctx: Ctx, user: Principal, Reason(reason): Reason, mut change: Change) -> Result<Written, Stop> {
    let order = opened(&ctx, &user, &mut change).await?;
    let (number, prior) = (&order.po_number, order.status.as_str());
    if prior == "cancelled" {
        let message = format!("Purchase order {number} is already cancelled.");
        return Err(held("purchase_order_already_cancelled", message, "Nothing to do.", &[]));
    }
    if !allowed(prior).contains(&"cancelled") {
        let message = format!(
            "Purchase order {number} is in status '{prior}' and cannot be cancelled; a completed order records what \
             was actually bought."
        );
        let remediation = "Raise a credit note or a variation against it instead.";
        return Err(held("purchase_order_not_cancellable", message, remediation, &[]));
    }
    let mut sent = released(change.db(), &order, true).await?;
    let reason = reason.unwrap_or_default();
    let mut meta = order.metadata.0.clone();
    let cancellation = json!({
        "reason": reason,
        "cancelled_at": moment(change.db()).await?,
        "cancelled_by": user.id,
        "prior_status": prior,
    });
    meta.insert("cancellation".into(), cancellation);
    let mut update = order_update();
    update.put("status", "cancelled", "");
    update.put("metadata", dumps(&Value::Object(meta)), "::text::json");
    update.run(&order.id.0, change.db()).await?;
    let data = json!({
        "po_id": order.id.0,
        "project_id": order.project_id.0,
        "po_number": number,
        "amount_total": order.amount_total,
        "currency_code": order.currency_code,
        "prior_status": prior,
        "status": "cancelled",
    });
    let name = if COMMITTED.contains(&prior) { "procurement.po.cancelled" } else { "procurement.po.updated" };
    sent.push(event(name, &order.id.0, data));
    let why = if reason.is_empty() { "PO cancelled via cancel_po()" } else { reason.as_str() };
    let history = moved(&order, (prior, "cancelled"), why, None);
    let reply = Reply::json(&one(change.db(), &order.id.0).await?)?;
    Ok(change.done(reply, history, Events::Send(sent)))
}

async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    const KEPT: &str = "Cancel it instead - the row survives and the number stays out of circulation.";
    let order = opened(&ctx, &user, &mut change).await?;
    let (id, number) = (&order.id.0, &order.po_number);
    if order.status != "draft" {
        let message = format!(
            "Purchase order {number} is in status '{}' and cannot be deleted; a purchase order that has been approved \
             or issued keeps its record and its number.",
            order.status
        );
        return Err(held("purchase_order_not_deletable", message, KEPT, &[]));
    }
    let left: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_activity_log WHERE entity_type = 'purchase_order' AND entity_id = $1 \
         AND to_status IN ('approved', 'issued', 'partially_received', 'completed'))",
    )
    .bind(id)
    .fetch_one(change.db())
    .await?;
    if left {
        let message = format!(
            "Purchase order {number} has been approved or issued before and cannot be deleted, even though it is back \
             in draft."
        );
        return Err(held("purchase_order_not_deletable", message, KEPT, &[]));
    }
    let mut sent = released(change.db(), &order, false).await?;
    sqlx::query("DELETE FROM oe_procurement_po WHERE id = $1").bind(id).execute(change.db()).await?;
    let data = json!({"po_id": id, "project_id": order.project_id.0, "po_number": number});
    sent.push(event("procurement.po.deleted", id, data));
    let history = History::Silent("only an order nobody has approved can be deleted, and the event tells of it");
    Ok(change.done(Reply::nothing(), history, Events::Send(sent)))
}

/// `parse_money(a) - parse_money(b)` within a cent.
fn within_a_cent(left: Num, right: Num) -> Result<bool, Stop> {
    Ok(!left.minus(right)?.abs().compare(Num::new(1, 2))?.is_gt())
}

fn amount(text: &str) -> Result<Num, Stop> {
    Ok(Num::read(text)?.unwrap_or(Num::ZERO))
}

fn lines_hold(order: &Order, holds: impl Fn(&Item) -> Result<bool, Stop>) -> Found {
    for line in &order.items {
        if !holds(line)? {
            return unless(false);
        }
    }
    unless(true)
}

fn line_amount(line: &Item) -> Result<bool, Stop> {
    let read = (Num::read(&line.quantity)?, Num::read(&line.unit_rate)?, Num::read(&line.amount)?);
    let (Some(quantity), Some(rate), Some(amount)) = read else { return Ok(false) };
    within_a_cent(quantity.times(rate)?, amount)
}

fn line_not_negative(line: &Item) -> Result<bool, Stop> {
    let quantity = Num::read(&line.quantity)?.is_none_or(Num::is_positive);
    Ok(quantity && Num::read(&line.unit_rate)?.is_none_or(|rate| rate.is_zero() || !rate.is_negative()))
}

fn subtotal(order: &Order) -> Found {
    let mut sum = Num::ZERO;
    for line in &order.items {
        sum = sum.plus(amount(&line.amount)?)?;
    }
    unless(order.items.is_empty() || within_a_cent(sum, amount(&order.amount_subtotal)?)?)
}

fn total(order: &Order) -> Found {
    let sum = amount(&order.amount_subtotal)?.plus(amount(&order.tax_amount)?)?;
    unless(within_a_cent(sum, amount(&order.amount_total)?)?)
}

fn retention(order: &Order) -> Found {
    let percent = order.retention_percent.0;
    unless(!percent.is_sign_negative() && percent <= rust_decimal::Decimal::from(50))
}

const RULES: RuleSet<Order> = RuleSet {
    name: "procurement",
    checks: &[
        ("procurement.po_has_lines", |order| unless(!order.items.is_empty())),
        ("procurement.po_line_amount", |order| lines_hold(order, line_amount)),
        ("procurement.po_subtotal_matches_lines", subtotal),
        ("procurement.po_total_matches_subtotal", total),
        ("procurement.po_no_negative_line", |order| lines_hold(order, line_not_negative)),
        ("procurement.po_currency_set", |order| unless(!py_strip(&order.currency_code).is_empty())),
        ("procurement.po_vendor_assigned", |order| {
            unless(!py_strip(order.vendor_contact_id.as_deref().unwrap_or_default()).is_empty())
        }),
        ("procurement.po_retention_within_bounds", retention),
    ],
};

/// The release check of a commitment matrix, which most projects do not have.
async fn guarded(db: &mut PgConnection, order: &Order) -> Result<(), Stop> {
    let watched: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_commitment_matrix WHERE project_id = $1 AND enforcement <> 'off')",
    )
    .bind(&order.project_id.0)
    .fetch_one(db)
    .await?;
    if watched { Err(Stop::Forward("a commitment matrix releases the order")) } else { Ok(()) }
}

/// Only a contact that is a subcontractor as well can be blocked or lack its documents.
async fn vendor_gate(db: &mut PgConnection, vendor: Option<&str>) -> Result<(), Stop> {
    let Some(vendor) = vendor.filter(|vendor| !vendor.is_empty()) else { return Ok(()) };
    if !is_id(vendor) {
        return Err(Stop::Forward("a vendor id in another form"));
    }
    let known: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_subcontractors_subcontractor WHERE contact_id = $1 AND is_active)",
    )
    .bind(vendor)
    .fetch_one(db)
    .await?;
    if known { Err(Stop::Forward("the documents of a subcontractor decide on the order")) } else { Ok(()) }
}

fn amounts_of(order: &Order) -> Meta {
    let Value::Object(data) = json!({
        "po_id": order.id.0,
        "project_id": order.project_id.0,
        "po_number": order.po_number,
        "amount_total": order.amount_total,
        "amount_subtotal": order.amount_subtotal,
        "currency_code": order.currency_code,
    }) else {
        unreachable!("the macro writes a record")
    };
    data
}

fn approved(order: &Order, approver: &str) -> Event {
    let mut data = amounts_of(order);
    data.insert("approver_id".into(), approver.into());
    event("procurement.po.approved", &order.id.0, Value::Object(data))
}

async fn approve(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let order = opened(&ctx, &user, &mut change).await?;
    if order.status == "approved" {
        let silent = "Python answers a repeated approval without a trace";
        return Ok(change.done(Reply::json(&order)?, History::Silent(silent), Events::Silent(silent)));
    }
    if order.status != "draft" {
        return Err(conflict(format!("Cannot approve PO in status '{}'", order.status)));
    }
    RULES.passes(&ctx, &order)?;
    guarded(change.db(), &order).await?;
    let after = to_status(change.db(), &order, "approved").await?;
    let history = moved(&order, ("draft", "approved"), "PO approved via approve_po()", None);
    let sent = vec![approved(&after, &user.id)];
    Ok(change.done(Reply::json(&after)?, history, Events::Send(sent)))
}

async fn to_status(db: &mut PgConnection, order: &Order, status: &'static str) -> Result<Order, Stop> {
    let mut update = order_update();
    update.put("status", status, "");
    update.run(&order.id.0, db).await?;
    one(db, &order.id.0).await
}

async fn issue(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let order = opened(&ctx, &user, &mut change).await?;
    if order.status != "approved" {
        let detail = format!(
            "Cannot issue PO in status '{}'; a purchase order must be approved before it is issued",
            order.status
        );
        return Err(conflict(detail));
    }
    vendor_gate(change.db(), order.vendor_contact_id.as_deref()).await?;
    guarded(change.db(), &order).await?;
    let after = to_status(change.db(), &order, "issued").await?;
    // Python names nobody here.
    let history = moved(&order, ("approved", "issued"), "PO issued via issue_po()", Some(""));
    let sent = vec![event("procurement.po.issued", &order.id.0, Value::Object(amounts_of(&after)))];
    Ok(change.done(Reply::json(&after)?, history, Events::Send(sent)))
}

struct Payout {
    amount: Num,
    reason: Option<String>,
}

impl Input for Payout {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let positive = |value: &Value| not_negative(value).filter(|amount| amount.is_positive());
        Ok(Self {
            amount: fields.get("amount", positive)?.required()?,
            reason: fields.get("reason", stripped(0, 255))?.optional(),
        })
    }
}

async fn pay_out(ctx: Ctx, user: Principal, sent: Payout, mut change: Change) -> Result<Written, Stop> {
    let order = opened(&ctx, &user, &mut change).await?;
    if !["issued", "partially_received", "completed"].contains(&order.status.as_str()) {
        let detail = format!(
            "Cannot release retainage from a PO in status '{}'. Allowed: issued, partially_received, completed.",
            order.status
        );
        return Err(conflict(detail));
    }
    let released = &order.retainage_released_amount;
    let (_, held) = money::retainage(&order.amount_total, order.retention_percent.0, released)?;
    let held = amount(&Money(held).to_string())?;
    if sent.amount.compare(held)?.is_gt() {
        let detail = format!("Release amount {} exceeds held retainage {held}", sent.amount);
        return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
    }
    let sum = if released.is_empty() { sent.amount } else { amount(released)?.plus(sent.amount)? };
    let mut update = order_update();
    update.put("retainage_released_amount", sum.to_string(), "");
    update.run(&order.id.0, change.db()).await?;
    let id = new_id();
    let day = moment(change.db()).await?;
    sqlx::query(
        "INSERT INTO oe_procurement_po_retainage_release (id, created_at, updated_at, po_id, release_date, \
         release_amount, release_reason, released_by_id, metadata) \
         SELECT $1, t, t, $2, $3, $4::text::numeric, $5, $6, '{}' FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&order.id.0)
    .bind(day)
    .bind(sent.amount.to_string())
    .bind(&sent.reason)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let metadata = Meta::from_iter([
        ("po_number".to_owned(), json!(order.po_number)),
        ("release_amount".to_owned(), json!(sent.amount.to_string())),
        ("currency_code".to_owned(), json!(order.currency_code)),
        ("retainage_released_total".to_owned(), json!(sum.to_string())),
    ]);
    let why = sent.reason.clone().filter(|reason| !reason.is_empty());
    let entry = Entry {
        reason: Some(why.unwrap_or_else(|| "Retainage released via release_po_retainage()".to_owned())),
        ..logged(&order, "retainage_released", metadata)
    };
    let data = json!({
        "po_id": order.id.0,
        "project_id": order.project_id.0,
        "po_number": order.po_number,
        "release_amount": sent.amount.to_string(),
        "currency_code": order.currency_code,
        "released_by": user.id,
        "release_reason": sent.reason,
        "retainage_released_total": sum.to_string(),
    });
    let reply = Reply::json(&release(change.db(), &id).await?)?.created();
    let sent = event("procurement.po.retainage_released", &order.id.0, data);
    Ok(change.done(reply, History::Full(Box::new(entry)), Events::Send(vec![sent])))
}

/// A line as sent. The amount is worked out from quantity and rate.
struct Sent {
    description: String,
    quantity: String,
    unit: Option<String>,
    unit_rate: String,
    wbs: Option<String>,
    category: Option<String>,
    position: Option<String>,
    cost_line: Option<String>,
    budget_line: Option<String>,
    requisition_line: Option<String>,
    sort_order: i32,
    certificate: Option<String>,
    inspected: bool,
}

#[derive(Deserialize)]
struct Certificate {
    code: String,
}

/// The codes of the certificate catalogue.
pub(crate) struct Known(Vec<String>);

impl Known {
    pub fn read(ctx: &Ctx) -> Result<Self, Stop> {
        let kinds = ctx.registry::<Vec<Certificate>>("tables/certificate_types.json")?;
        Ok(Self(kinds.iter().map(|kind| kind.code.clone()).collect()))
    }

    /// `_validate_certificate_type`: a blank one is none.
    pub fn code(&self, value: &Value) -> Option<Option<String>> {
        let text = stripped(0, 40)(value)?;
        (text.is_empty() || self.0.contains(&text)).then(|| Some(text).filter(|text| !text.is_empty()))
    }
}

/// A number of the schema that is kept as it was written.
pub(crate) fn written(value: &Value) -> Option<String> {
    not_negative(value)?;
    stripped(0, 50)(value)
}

/// `YYYY-MM-DD` by its shape only.
pub(crate) fn dated(value: &Value) -> Option<String> {
    stripped(10, 10)(value).filter(|text| {
        text.bytes().enumerate().all(|(at, b)| if at == 4 || at == 7 { b == b'-' } else { b.is_ascii_digit() })
    })
}

/// The id of a link that is sent as a text of up to 36 characters. A blank one is none.
fn link(value: &Value) -> Option<Option<String>> {
    let text = stripped(0, 36)(value)?;
    (text.is_empty() || is_id(&text)).then(|| Some(text).filter(|text| !text.is_empty()))
}

/// A percentage or a tolerance kept as text, where an empty text is none.
fn allowance(most: usize, percent: bool) -> impl Fn(&Value) -> Option<Option<String>> {
    move |value| {
        let text = stripped(0, most)(value)?;
        if text.is_empty() {
            return Some(None);
        }
        let number = not_negative(value)?;
        (!percent || number.compare(Num::HUNDRED).is_ok_and(std::cmp::Ordering::is_le)).then_some(Some(text))
    }
}

fn line(value: &Value, known: &Known) -> Option<Sent> {
    let fields = Fields::of(value)?;
    let text = |name: &str, most: usize| Some(fields.get(name, stripped(0, most)).ok()?.optional());
    let number = |name: &str, default: &str| fields.get(name, written).ok()?.or(default.to_owned()).ok();
    number("amount", "0")?;
    Some(Sent {
        description: fields.get("description", stripped(1, 500)).ok()?.required().ok()?,
        quantity: number("quantity", "1")?,
        unit: text("unit", 20)?,
        unit_rate: number("unit_rate", "0")?,
        wbs: text("wbs_id", 36)?,
        category: text("cost_category", 100)?,
        position: fields.get("boq_position_id", link).ok()?.optional().flatten(),
        cost_line: fields.get("cost_line_id", link).ok()?.optional().flatten(),
        budget_line: fields.get("budget_line_id", id).ok()?.optional(),
        requisition_line: fields.get("requisition_item_id", id).ok()?.optional(),
        sort_order: i32::try_from(fields.get("sort_order", body::whole(0, i64::from(i32::MAX))).ok()?.or(0).ok()?)
            .ok()?,
        certificate: fields.get("required_certificate_type", |value| known.code(value)).ok()?.optional().flatten(),
        inspected: fields.get("requires_inspection", body::flag).ok()?.or(false).ok()?,
    })
}

fn sent_lines(value: &Value, known: &Known) -> Option<Vec<Sent>> {
    value.as_array()?.iter().map(|value| line(value, known)).collect()
}

/// `_po_line_amount`
fn worth(line: &Sent, places: u32) -> Result<Num, Stop> {
    amount(&line.quantity)?.times(amount(&line.unit_rate)?)?.round(places)
}

/// `_po_tax_from_rate`
fn tax(subtotal: Num, rate: Num, places: u32) -> Result<Num, Stop> {
    subtotal.times(rate)?.over(Num::HUNDRED)?.round(places)
}

fn places(ctx: &Ctx, currency: &str) -> Result<u32, Stop> {
    Ok(ctx.registry::<Currencies>(Currencies::FILE)?.minor_units(currency))
}

/// The cost line of each line, taken from its bill position where none is named: `resolve_cost_line_ids`.
async fn cost_lines(db: &mut PgConnection, project: &str, lines: &[Sent]) -> Result<Vec<Option<String>>, Stop> {
    let positions: Vec<&str> = lines.iter().filter_map(|line| line.position.as_deref()).collect();
    let mut by_position: HashMap<String, Option<String>> = HashMap::new();
    if !positions.is_empty() {
        let rows: Vec<(String, Option<String>)> = sqlx::query_as(
            "SELECT p.id, p.cost_line_id FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id \
              WHERE p.id = ANY($1) AND b.project_id = $2",
        )
        .bind(&positions)
        .bind(project)
        .fetch_all(&mut *db)
        .await?;
        by_position.extend(rows);
        if positions.iter().any(|id| !by_position.contains_key(*id)) {
            return Err(Stop::Forward("a bill position Python refuses in its own words"));
        }
    }
    let named = lines.iter().filter_map(|line| line.cost_line.as_deref());
    let wanted: Vec<&str> = named.clone().chain(by_position.values().filter_map(Option::as_deref)).collect();
    let known: Vec<String> = if wanted.is_empty() {
        Vec::new()
    } else {
        sqlx::query_scalar("SELECT id FROM oe_costmodel_cost_line WHERE project_id = $1 AND id = ANY($2)")
            .bind(project)
            .bind(&wanted)
            .fetch_all(db)
            .await?
    };
    let known = |id: &&str| known.iter().any(|one| one == id);
    let mut foreign: Vec<&str> = named.filter(|id| !known(id)).collect();
    if !foreign.is_empty() {
        foreign.sort_unstable();
        foreign.dedup();
        let detail = format!("Cost line not found in this project: {}", foreign.join(", "));
        return Err(Refusal::new(StatusCode::NOT_FOUND, detail).into());
    }
    let of = |line: &Sent| match (&line.cost_line, &line.position) {
        (Some(id), _) => Some(id.clone()),
        (None, Some(position)) => by_position[position].as_deref().filter(|id| known(id)).map(str::to_owned),
        (None, None) => None,
    };
    Ok(lines.iter().map(of).collect())
}

/// `_refuse_foreign_budget_lines`
async fn budget_lines(db: &mut PgConnection, project: &str, lines: &[Sent]) -> Result<(), Stop> {
    let mut wanted: Vec<&str> = lines.iter().filter_map(|line| line.budget_line.as_deref()).collect();
    wanted.sort_unstable();
    wanted.dedup();
    if wanted.is_empty() {
        return Ok(());
    }
    let found: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_costmodel_budget_line WHERE project_id = $1 AND id = ANY($2)")
            .bind(project)
            .bind(&wanted)
            .fetch_one(db)
            .await?;
    if usize::try_from(found).is_ok_and(|found| found == wanted.len()) {
        return Ok(());
    }
    let detail = "The budget line must be a budget line on the same project as the order.";
    Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into())
}

/// Write the lines and return the sum of their amounts.
async fn add_lines(
    db: &mut PgConnection,
    order: &str,
    lines: &[Sent],
    cost_lines: Vec<Option<String>>,
    places: u32,
) -> Result<Num, Stop> {
    let mut sum = Num::ZERO;
    for (at, (line, cost_line)) in lines.iter().zip(cost_lines).enumerate() {
        let worth = worth(line, places)?;
        sum = sum.plus(worth)?;
        let at = i32::try_from(at).map_err(|_| Stop::Forward("more lines than an order has"))?;
        sqlx::query(
            "INSERT INTO oe_procurement_po_item (id, created_at, updated_at, po_id, description, quantity, unit, \
             unit_rate, amount, wbs_id, cost_category, cost_line_id, budget_line_id, requisition_item_id, sort_order, \
             required_certificate_type, requires_inspection) \
             SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15 FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(order)
        .bind(&line.description)
        .bind(&line.quantity)
        .bind(&line.unit)
        .bind(&line.unit_rate)
        .bind(worth.to_string())
        .bind(&line.wbs)
        .bind(&line.category)
        .bind(cost_line)
        .bind(&line.budget_line)
        .bind(&line.requisition_line)
        .bind(if line.sort_order == 0 { at } else { line.sort_order })
        .bind(&line.certificate)
        .bind(line.inspected)
        .execute(&mut *db)
        .await?;
    }
    Ok(sum)
}

struct New {
    project: String,
    vendor: Option<String>,
    number: Option<String>,
    kind: String,
    issued: Option<String>,
    delivery: Option<String>,
    currency: String,
    subtotal: String,
    /// `None` when it was not sent.
    tax: Option<String>,
    rate: Option<String>,
    status: String,
    terms: Option<String>,
    address: Option<String>,
    notes: Option<String>,
    lines: Vec<Sent>,
    metadata: Meta,
    percent: Option<String>,
    absolute: Option<String>,
}

impl Input for New {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let known = Known::read(ctx)?;
        let text = |name: &str, most: usize| Ok::<_, Stop>(fields.get(name, stripped(0, most))?.optional());
        fields.get("amount_total", written)?.or(String::new())?;
        let tax = match fields.get("tax_amount", written)?.sent() {
            Some(None) => return Err(Stop::Forward("a tax Python refuses")),
            tax => tax.flatten(),
        };
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            vendor: text("vendor_contact_id", 36)?,
            number: text("po_number", 50)?.filter(|number| !number.is_empty()),
            kind: fields.get("po_type", stripped(0, 50))?.or("standard".to_owned())?,
            issued: fields.get("issue_date", dated)?.optional(),
            delivery: fields.get("delivery_date", dated)?.optional(),
            currency: fields.get("currency_code", stripped(0, 10))?.or(String::new())?,
            subtotal: fields.get("amount_subtotal", written)?.or("0".to_owned())?,
            tax,
            rate: fields.get("tax_rate_pct", allowance(20, true))?.optional().flatten(),
            status: fields.get("status", stripped(0, 50))?.or("draft".to_owned())?,
            terms: text("payment_terms", 100)?,
            address: text("delivery_address", 500)?,
            notes: text("notes", 5000)?,
            lines: fields.get("items", |value| sent_lines(value, &known))?.or(Vec::new())?,
            metadata: fields.get("metadata", body::record)?.or(Meta::new())?,
            percent: fields.get("invoice_tolerance_pct", allowance(20, true))?.optional().flatten(),
            absolute: fields.get("invoice_tolerance_abs", allowance(50, false))?.optional().flatten(),
        })
    }
}

/// `_project_default_vat_rate`, with the currency of the project.
async fn defaults(db: &mut PgConnection, project: &str) -> Result<(String, Option<String>), Stop> {
    let (currency, rate): (Option<String>, Option<String>) =
        sqlx::query_as("SELECT currency, default_vat_rate::text FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_one(db)
            .await?;
    let rate = rate.map(|rate| py_strip(&rate).to_owned()).filter(|rate| !rate.is_empty());
    let valid = match rate.as_deref().map(Num::read).transpose()?.flatten() {
        Some(number) => !number.is_negative() && !number.compare(Num::HUNDRED)?.is_gt(),
        None => false,
    };
    Ok((currency.unwrap_or_default(), rate.filter(|_| valid)))
}

async fn create(ctx: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    if new.status != "draft" {
        let detail = format!(
            "A purchase order must be created in 'draft' status, not '{}'. Use the approve and issue actions to \
             advance it through the workflow.",
            new.status
        );
        return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
    }
    if new.lines.iter().any(|line| line.requisition_line.is_some()) {
        let detail = "A new purchase order cannot name requisition lines. Convert the approved requisitions into an \
                      order instead.";
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    }
    vendor_gate(change.db(), new.vendor.as_deref()).await?;
    let (of_project, usual_rate) = defaults(change.db(), &new.project).await?;
    let currency = if new.currency.is_empty() { of_project } else { new.currency };
    let places = places(&ctx, &currency)?;
    let mut subtotal = new.subtotal;
    if !new.lines.is_empty() {
        let mut sum = Num::ZERO;
        for line in &new.lines {
            sum = sum.plus(worth(line, places)?)?;
        }
        subtotal = sum.to_string();
    }
    let rate = if new.rate.is_none() && new.tax.is_none() { usual_rate } else { new.rate };
    let tax = match &rate {
        Some(rate) => tax(amount(&subtotal)?, amount(rate)?, places)?.to_string(),
        None => new.tax.unwrap_or_else(|| "0".to_owned()),
    };
    let total = amount(&subtotal)?.plus(amount(&tax)?)?;
    let cost_lines = cost_lines(change.db(), &new.project, &new.lines).await?;
    budget_lines(change.db(), &new.project, &new.lines).await?;
    let number = match new.number {
        Some(number) => number,
        None => crate::next_free(change.db(), &new.project).await?,
    };
    let id = new_id();
    // A number that is taken is refused by the table, and Python has the words for it.
    sqlx::query(
        "INSERT INTO oe_procurement_po (id, created_at, updated_at, project_id, vendor_contact_id, po_number, \
         po_type, issue_date, delivery_date, currency_code, amount_subtotal, tax_amount, amount_total, tax_rate_pct, \
         status, payment_terms, delivery_address, notes, invoice_tolerance_pct, invoice_tolerance_abs, created_by, \
         metadata, retention_percent, retain_on_receipt, retainage_released_amount) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, 'draft', $13, $14, $15, $16, $17, $18, \
         $19::text::json, 0, false, '0' FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.vendor)
    .bind(number)
    .bind(new.kind)
    .bind(new.issued)
    .bind(new.delivery)
    .bind(currency)
    .bind(subtotal)
    .bind(tax)
    .bind(total.to_string())
    .bind(rate)
    .bind(new.terms)
    .bind(new.address)
    .bind(new.notes)
    .bind(new.percent)
    .bind(new.absolute)
    .bind(&user.id)
    .bind(dumps(&Value::Object(new.metadata)))
    .execute(change.db())
    .await?;
    add_lines(change.db(), &id, &new.lines, cost_lines, places).await?;
    let order = one(change.db(), &id).await?;
    let data = json!({
        "po_id": id,
        "project_id": new.project,
        "po_number": order.po_number,
        "po_type": order.po_type,
        "status": "draft",
        "vendor_contact_id": new.vendor.filter(|vendor| !vendor.is_empty()),
        "amount_total": order.amount_total,
        "amount_subtotal": order.amount_subtotal,
        "currency_code": order.currency_code,
        "item_count": new.lines.len(),
    });
    let sent = vec![event("procurement.po.created", &id, data)];
    let history = History::Silent("Python logs a new order from its approval on");
    Ok(change.done(Reply::json(&order)?.created(), history, Events::Send(sent)))
}

/// What a correction sets, in the order Python names the fields to its listeners.
struct Patch {
    names: Vec<&'static str>,
    texts: HashMap<&'static str, Option<String>>,
    metadata: Option<Meta>,
    lines: Option<Vec<Sent>>,
}

impl Patch {
    fn has(&self, name: &str) -> bool {
        self.names.contains(&name)
    }

    /// The text sent for a field, where neither a missing nor an empty one counts.
    fn text(&self, name: &str) -> Option<&str> {
        self.texts.get(name)?.as_deref().filter(|text| !text.is_empty())
    }

    fn put(&mut self, name: &'static str, value: Option<String>) {
        if !self.has(name) {
            self.names.push(name);
        }
        self.texts.insert(name, value);
    }

    fn drop(&mut self, name: &str) {
        self.names.retain(|one| *one != name);
        self.texts.remove(name);
    }
}

impl Input for Patch {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let known = Known::read(ctx)?;
        let mut patch = Self { names: Vec::new(), texts: HashMap::new(), metadata: None, lines: None };
        let date = |value: &Value| if value.as_str() == Some("") { Some(String::new()) } else { dated(value) };
        let mut take = |name: &'static str, sent: Option<Option<String>>, nullable: bool| match sent {
            None => Ok(()),
            Some(None) if !nullable => Err(Stop::Forward("a field Python does not set to nothing")),
            Some(value) => {
                patch.put(name, value);
                Ok(())
            }
        };
        let flat = |sent: Option<Option<Option<String>>>| sent.map(Option::flatten);
        take("vendor_contact_id", fields.get("vendor_contact_id", stripped(0, 36))?.sent(), true)?;
        take("po_type", fields.get("po_type", stripped(0, 50))?.sent(), false)?;
        take("issue_date", fields.get("issue_date", date)?.sent(), true)?;
        take("delivery_date", fields.get("delivery_date", date)?.sent(), true)?;
        take("currency_code", fields.get("currency_code", stripped(0, 10))?.sent(), false)?;
        take("amount_subtotal", fields.get("amount_subtotal", written)?.sent(), false)?;
        take("tax_amount", fields.get("tax_amount", written)?.sent(), false)?;
        take("amount_total", fields.get("amount_total", written)?.sent(), false)?;
        take("tax_rate_pct", flat(fields.get("tax_rate_pct", allowance(20, true))?.sent()), true)?;
        take("status", fields.get("status", stripped(0, 50))?.sent(), false)?;
        // Without a number the order keeps the one it has.
        let number = fields.get("po_number", stripped(1, 50))?.optional();
        take("po_number", number.map(Some), false)?;
        take("payment_terms", fields.get("payment_terms", stripped(0, 100))?.sent(), true)?;
        take("delivery_address", fields.get("delivery_address", stripped(0, 500))?.sent(), true)?;
        take("notes", fields.get("notes", stripped(0, 5000))?.sent(), true)?;
        let percent = fields.get("invoice_tolerance_pct", allowance(20, true))?.sent();
        take("invoice_tolerance_pct", flat(percent), true)?;
        let absolute = fields.get("invoice_tolerance_abs", allowance(50, false))?.sent();
        take("invoice_tolerance_abs", flat(absolute), true)?;
        patch.metadata = match fields.get("metadata", body::record)?.sent() {
            Some(None) => return Err(Stop::Forward("a field Python does not set to nothing")),
            metadata => metadata.flatten(),
        };
        if patch.metadata.is_some() {
            patch.names.push("metadata_");
        }
        patch.lines = fields.get("items", |value| sent_lines(value, &known))?.optional();
        Ok(patch)
    }
}

/// The checks of a sent status, before anything else is looked at.
fn assert_may(from: &str, to: &str) -> Result<(), Stop> {
    const ALL: [&str; 6] = ["approved", "cancelled", "completed", "draft", "issued", "partially_received"];
    let detail = if !ALL.contains(&to) {
        format!("Invalid PO status: '{to}'. Allowed: {}", ALL.join(", "))
    } else if to != from && !allowed(from).contains(&to) {
        let next = if allowed(from).is_empty() { "none".to_owned() } else { allowed(from).join(", ") };
        format!("Cannot transition PO from '{from}' to '{to}'. Allowed transitions: {next}")
    } else if to == "issued" && from != "issued" {
        return Err(conflict(
            "A purchase order is issued through its issue action, which re-checks the vendor and records the issue. \
             Use that action instead of changing the status directly.",
        ));
    } else {
        return Ok(());
    };
    Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into())
}

/// `_frozen_po_changes` without the lines.
fn frozen(order: &Order, patch: &Patch, places: u32) -> Result<Vec<&'static str>, Stop> {
    let mut changed = Vec::new();
    let stored = [
        ("amount_subtotal", &order.amount_subtotal),
        ("tax_amount", &order.tax_amount),
        ("amount_total", &order.amount_total),
    ];
    for (name, old) in stored {
        if patch.has(name) {
            let new = amount(patch.text(name).unwrap_or("0"))?.round(places)?;
            if !new.compare(amount(old)?.round(places)?)?.is_eq() {
                changed.push("amounts");
                break;
            }
        }
    }
    if patch.has("tax_rate_pct") {
        let same = match (patch.text("tax_rate_pct"), order.tax_rate_pct.as_deref()) {
            (None, None) => true,
            (Some(new), Some(old)) => amount(new)?.compare(amount(old)?)?.is_eq(),
            _ => false,
        };
        if !same {
            changed.push("VAT rate");
        }
    }
    let code = |text: &str| py_strip(text).to_uppercase();
    if patch.has("currency_code") && code(patch.text("currency_code").unwrap_or_default()) != code(&order.currency_code)
    {
        changed.push("currency");
    }
    let vendor = |text: Option<&str>| py_strip(text.unwrap_or_default()).to_lowercase();
    if patch.has("vendor_contact_id")
        && vendor(patch.text("vendor_contact_id")) != vendor(order.vendor_contact_id.as_deref())
    {
        changed.push("vendor");
    }
    Ok(changed)
}

fn stays(order: &Order, changed: &[&str]) -> Stop {
    let what = match changed {
        [only] => (*only).to_owned(),
        [first @ .., last] => format!("{} and {last}", first.join(", ")),
        [] => String::new(),
    };
    let remedy = match order.status.as_str() {
        "approved" => "Return it to draft to correct it (in the same request if you like) and approve it again.",
        "issued" => {
            "Cancel it and reopen it as a draft to correct it, or raise a separate purchase order for the difference \
             if deliveries or invoices already refer to it."
        }
        "partially_received" | "completed" => "Raise a separate purchase order for the difference.",
        "cancelled" => "Reopen it as a draft to correct it, in the same request if you like.",
        _ => "",
    };
    let status = order.status.replace('_', " ");
    let text = format!(
        "Purchase order {} is {status}, so its {what} can no longer change in place. {remedy}",
        order.po_number
    );
    conflict(py_strip(&text).to_owned())
}

/// The questions about the lines that replace the old ones.
async fn new_lines(db: &mut PgConnection, order: &Order, lines: &[Sent]) -> Result<Vec<Option<String>>, Stop> {
    let received: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_procurement_goods_receipt WHERE po_id = $1)")
            .bind(&order.id.0)
            .fetch_one(&mut *db)
            .await?;
    if received {
        return Err(conflict(
            "Cannot replace line items on a purchase order that already has goods receipts; the received quantities \
             are linked to the existing line items.",
        ));
    }
    let cost_lines = cost_lines(db, &order.project_id.0, lines).await?;
    let wanted: Vec<&str> = lines.iter().filter_map(|line| line.requisition_line.as_deref()).collect();
    if !wanted.is_empty() {
        let carried: Vec<String> = sqlx::query_scalar(
            "SELECT i.id FROM oe_procurement_req_item i JOIN oe_procurement_requisition r ON r.id = i.requisition_id \
              WHERE i.id = ANY($1) AND r.po_id = $2 \
             UNION SELECT requisition_item_id FROM oe_procurement_po_item \
              WHERE po_id = $2 AND requisition_item_id = ANY($1)",
        )
        .bind(&wanted)
        .bind(&order.id.0)
        .fetch_all(&mut *db)
        .await?;
        let mut foreign: Vec<&str> = wanted.into_iter().filter(|id| !carried.iter().any(|one| one == id)).collect();
        if !foreign.is_empty() {
            foreign.sort_unstable();
            foreign.dedup();
            let detail = format!(
                "Some lines name a requisition line that was not converted into this purchase order: {}.",
                foreign.join(", ")
            );
            return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
        }
    }
    budget_lines(db, &order.project_id.0, lines).await?;
    Ok(cost_lines)
}

/// Replace the lines of a draft, and let the header follow them.
async fn replace(
    db: &mut PgConnection,
    order: &Order,
    patch: &Patch,
    (lines, cost_lines): (&[Sent], Vec<Option<String>>),
    places: u32,
) -> Result<(), Stop> {
    let id = &order.id.0;
    sqlx::query("DELETE FROM oe_procurement_po_item WHERE po_id = $1").bind(id).execute(&mut *db).await?;
    let subtotal = add_lines(db, id, lines, cost_lines, places).await?;
    let rate = if patch.has("tax_rate_pct") { patch.text("tax_rate_pct") } else { order.tax_rate_pct.as_deref() };
    let tax = match rate {
        Some(rate) => tax(subtotal, amount(rate)?, places)?.to_string(),
        None => {
            patch.text("tax_amount").or(Some(&order.tax_amount)).filter(|tax| !tax.is_empty()).unwrap_or("0").into()
        }
    };
    let mut update = order_update();
    update.put("amount_subtotal", subtotal.to_string(), "");
    update.put("amount_total", subtotal.plus(amount(&tax)?)?.to_string(), "");
    update.put("tax_amount", tax, "");
    update.run(id, db).await?;
    if order.items.iter().any(|line| line.requisition_item_id.is_some())
        || lines.iter().any(|line| line.requisition_line.is_some())
    {
        follow(db, id).await?;
    }
    Ok(())
}

async fn patch(ctx: Ctx, user: Principal, mut patch: Patch, mut change: Change) -> Result<Written, Stop> {
    let order = opened(&ctx, &user, &mut change).await?;
    let (id, prior) = (&order.id.0, order.status.as_str());
    if let Some(number) = patch.text("po_number") {
        if number == order.po_number {
            patch.drop("po_number");
        } else if prior != "draft" {
            return Err(Stop::Forward("Python words why the number stays"));
        } else {
            // Python refuses a taken number before it judges anything else that was sent.
            let taken: bool = sqlx::query_scalar(
                "SELECT EXISTS (SELECT 1 FROM oe_procurement_po WHERE project_id = $1 AND po_number = $2 AND id <> $3)",
            )
            .bind(&order.project_id.0)
            .bind(number)
            .bind(id)
            .fetch_one(change.db())
            .await?;
            if taken {
                return Err(Stop::Forward("Python words that the number is taken"));
            }
        }
    }
    if patch.has("vendor_contact_id") {
        vendor_gate(change.db(), patch.text("vendor_contact_id")).await?;
    }
    let mut sent = Vec::new();
    let status = patch.texts.get("status").cloned().flatten();
    if let Some(status) = &status {
        assert_may(prior, status)?;
        if status == "cancelled" && prior != "cancelled" {
            sent = released(change.db(), &order, true).await?;
        }
    }
    let after = status.unwrap_or_else(|| prior.to_owned());
    let editable = prior == "draft" || after == "draft";
    let lines = patch.lines.take();
    let cost_lines = match &lines {
        Some(lines) => new_lines(change.db(), &order, lines).await?,
        None => Vec::new(),
    };
    if lines.is_some() {
        if !editable {
            return Err(Stop::Forward("lines sent again for an order that left draft"));
        }
        patch.drop("amount_subtotal");
    }
    let currency = patch.text("currency_code").unwrap_or(&order.currency_code).to_owned();
    let places = places(&ctx, &currency)?;
    if patch.has("tax_amount") && !patch.has("tax_rate_pct") && order.tax_rate_pct.is_some() {
        patch.put("tax_rate_pct", None);
    }
    let rate = if patch.has("tax_rate_pct") { patch.text("tax_rate_pct") } else { order.tax_rate_pct.as_deref() };
    if let Some(rate) = rate
        && lines.is_none()
        && (patch.has("tax_rate_pct") || patch.has("amount_subtotal"))
    {
        let subtotal = patch.text("amount_subtotal").unwrap_or(&order.amount_subtotal);
        let tax = tax(amount(subtotal)?, amount(rate)?, places)?.to_string();
        patch.put("tax_amount", Some(tax));
    }
    if !editable {
        let own = self::places(&ctx, &order.currency_code)?;
        let changed = frozen(&order, &patch, own)?;
        if !changed.is_empty() {
            return Err(stays(&order, &changed));
        }
    }
    if patch.has("amount_subtotal") || patch.has("tax_amount") {
        let subtotal = patch.text("amount_subtotal").unwrap_or(&order.amount_subtotal);
        let tax = patch.text("tax_amount").unwrap_or(&order.tax_amount);
        let total = amount(subtotal)?.plus(amount(tax)?)?.to_string();
        patch.put("amount_total", Some(total));
    }
    let mut update = order_update();
    for name in &patch.names {
        if *name == "metadata_" {
            let mut meta = order.metadata.0.clone();
            meta.extend(patch.metadata.clone().unwrap_or_default());
            update.put("metadata", dumps(&Value::Object(meta)), "::text::json");
        } else {
            update.put(*name, patch.texts[name].clone(), "");
        }
    }
    update.run(id, change.db()).await?;
    if patch.has("delivery_date") {
        sqlx::query(
            "UPDATE oe_procurement_requisition SET estimated_delivery_date = $2, updated_at = clock_timestamp() \
              WHERE po_id = $1",
        )
        .bind(id)
        .bind(&patch.texts["delivery_date"])
        .execute(change.db())
        .await?;
    }
    if let Some(lines) = &lines {
        replace(change.db(), &order, &patch, (lines, cost_lines), places).await?;
    }
    let now = one(change.db(), id).await?;
    let approving = prior != "approved" && now.status == "approved";
    if approving {
        RULES.passes(&ctx, &now)?;
    }
    let data = json!({
        "po_id": id, "project_id": now.project_id.0, "updated_fields": patch.names, "status": now.status,
    });
    sent.push(event("procurement.po.updated", id, data));
    let mut history = History::Silent("Python logs the approval of an order, not its corrections");
    if approving {
        // Python names nobody here.
        history = moved(&now, (prior, "approved"), "PO approved via update_po()", Some(""));
        sent.push(approved(&now, ""));
    }
    if COMMITTED.contains(&prior) && now.status != prior {
        let mut data = amounts_of(&now);
        data.insert("prior_status".into(), prior.into());
        data.insert("status".into(), now.status.as_str().into());
        let name = match now.status.as_str() {
            "cancelled" => Some("procurement.po.cancelled"),
            "draft" => Some("procurement.po.reverted"),
            _ => None,
        };
        sent.extend(name.map(|name| event(name, id, Value::Object(data))));
    }
    Ok(change.done(Reply::json(&now)?, history, Events::Send(sent)))
}

pub(crate) fn declare(module: Module) -> Module {
    let holding = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the order",
    };
    let in_body = Access::ProjectInBody { permission: Some("procurement.create"), rule: Rule::Shared };
    module
        .write_body("create", Method::POST, "/api/v1/procurement/", in_body, State::On, create)
        .write_body(
            "update",
            Method::PATCH,
            "/api/v1/procurement/{po_id}",
            holding("procurement.update"),
            State::On,
            patch,
        )
        .write(
            "delete",
            Method::DELETE,
            "/api/v1/procurement/{po_id}",
            holding("procurement.delete"),
            State::On,
            delete,
        )
        .write(
            "approve",
            Method::POST,
            "/api/v1/procurement/{po_id}/approve/",
            holding("procurement.approve"),
            State::On,
            approve,
        )
        .write(
            "issue",
            Method::POST,
            "/api/v1/procurement/{po_id}/issue/",
            holding("procurement.issue"),
            State::On,
            issue,
        )
        .write_body(
            "cancel",
            Method::POST,
            "/api/v1/procurement/{po_id}/cancel/",
            holding("procurement.cancel"),
            State::On,
            cancel,
        )
        .write_body(
            "release_retainage",
            Method::POST,
            "/api/v1/procurement/{po_id}/release-retainage/",
            holding("procurement.approve"),
            State::On,
            pay_out,
        )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn what_still_holds_an_order() {
        assert_eq!(
            still_held("PO-1", true, &[("requisition", 1)]),
            "Purchase order PO-1 cannot be cancelled: 1 material requisition still refers to it."
        );
        assert_eq!(
            still_held("PO-1", false, &[("goods_receipt", 2), ("payable_invoice", 1)]),
            "Purchase order PO-1 cannot be deleted: 2 goods receipts, 1 payable invoice still refer to it."
        );
    }

    #[test]
    fn statuses_of_a_correction() {
        assert!(assert_may("draft", "draft").is_ok() && assert_may("cancelled", "draft").is_ok());
        for (from, to) in [("draft", "issued"), ("approved", "issued"), ("completed", "draft"), ("draft", "x")] {
            assert!(assert_may(from, to).is_err(), "{from} {to}");
        }
    }

    #[test]
    fn tax_follows_the_rate() {
        let of = |subtotal: &str, rate: &str, places| {
            tax(amount(subtotal).unwrap(), amount(rate).unwrap(), places).unwrap().to_string()
        };
        assert_eq!(of("1000.00", "19", 2), "190.00");
        assert_eq!(of("0.50", "7", 2), "0.04");
        assert_eq!(of("1005", "10", 0), "101");
        assert_eq!(of("0", "19", 2), "0.00");
    }

    #[test]
    fn dates_and_allowances() {
        assert_eq!(dated(&json!(" 2026-99-01 ")).as_deref(), Some("2026-99-01"));
        assert!(dated(&json!("2026/01/01")).is_none());
        assert_eq!(allowance(20, true)(&json!("")), Some(None));
        assert_eq!(allowance(20, true)(&json!("100.0")), Some(Some("100.0".to_owned())));
        assert!(allowance(20, true)(&json!("100.1")).is_none() && allowance(20, false)(&json!("-1")).is_none());
        assert!(within_a_cent(amount("1.01").unwrap(), amount("1").unwrap()).unwrap());
        assert!(!within_a_cent(amount("1.011").unwrap(), amount("1").unwrap()).unwrap());
    }
}
