//! A material requisition as the API shows it, with what was ordered and received of its lines.

use std::collections::HashMap;

use http::StatusCode;
use oe_core::{
    Money, Principal, Refusal, Reply, Stop,
    json::{record, texts},
    moment,
    num::{Num, Plain},
    permissions,
    stored::{Id, failed},
    text::{day, guid, is_id, py_strip},
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::{FromRow, PgConnection};
use time::Duration;

/// Where the metadata keep the approvers somebody chose, and what the value of the requisition added.
pub(crate) const BASE_CHAIN: &str = "approval_base_chain";
pub(crate) const BY_VALUE: &str = "approval_value";
pub(crate) const ROUND: &str = "approval_round";
const OTHER: Stop = Stop::Forward("a requisition with metadata of another shape");

#[derive(FromRow)]
pub(crate) struct Request {
    pub id: Id,
    pub project_id: Id,
    pub req_number: Option<String>,
    pub status: String,
    title: Option<String>,
    pub required_date: Option<String>,
    lead_time_days: i32,
    pub estimated_delivery_date: Option<String>,
    pub requester_id: Option<String>,
    approver_id: Option<String>,
    pub submitted_by: Option<String>,
    decided_at: Option<String>,
    decision_comment: Option<String>,
    pub vendor_id: Option<Id>,
    pub po_id: Option<Id>,
    notes: Option<String>,
    pub order_owner: Option<String>,
    pub approval_chain: Option<String>,
    approval_step: Option<i32>,
    pub row_version: Option<i32>,
    client_request_id: Option<String>,
    metadata: Option<String>,
    created: String,
    updated: String,
}

const REQUEST: &str = concat!(
    "SELECT id, project_id, req_number, status, title, required_date, lead_time_days, estimated_delivery_date, ",
    "requester_id, approver_id, submitted_by, decided_at, decision_comment, vendor_id, po_id, notes, order_owner, ",
    "approval_chain::text AS approval_chain, approval_step, row_version, client_request_id, ",
    "metadata::text AS metadata, ",
    moment!("created_at"),
    " AS created, ",
    moment!("updated_at"),
    " AS updated FROM oe_procurement_requisition WHERE id = $1"
);

/// One approval of the round that is under way.
pub(crate) struct Decision {
    pub user: Option<String>,
    at: Option<String>,
    comment: Option<String>,
    step: i64,
}

/// The role a step is for, or nothing for a step of a person.
pub(crate) fn role_of(step: &str) -> Option<&str> {
    step.strip_prefix("role:")
}

impl Request {
    pub fn meta(&self) -> Result<Map<String, Value>, Stop> {
        match self.metadata.as_deref() {
            None | Some("null") => Ok(Map::new()),
            Some(text) => record(text),
        }
    }

    /// The designated approvers in their order.
    pub fn chain(&self) -> Result<Vec<String>, Stop> {
        self.approval_chain.as_deref().map_or(Ok(Vec::new()), texts)
    }

    pub fn step(&self) -> Result<usize, Stop> {
        usize::try_from(self.approval_step.unwrap_or(0)).map_err(|_| OTHER)
    }

    pub fn external(&self) -> bool {
        self.order_owner.as_deref() == Some("external")
    }

    pub fn round(&self) -> Result<Vec<Decision>, Stop> {
        let meta = self.meta()?;
        let text = |entry: &Map<String, Value>, key: &str| match entry.get(key) {
            None | Some(Value::Null) => Ok(None),
            Some(Value::String(text)) => Ok(Some(text.clone())),
            Some(_) => Err(OTHER),
        };
        match meta.get(ROUND) {
            None | Some(Value::Null) => Ok(Vec::new()),
            Some(Value::Array(entries)) => entries
                .iter()
                .filter_map(Value::as_object)
                .map(|entry| {
                    Ok(Decision {
                        user: text(entry, "user_id")?,
                        at: text(entry, "at")?,
                        comment: text(entry, "comment")?,
                        step: match entry.get("step") {
                            None | Some(Value::Null) => 0,
                            Some(step) => step.as_i64().ok_or(OTHER)?,
                        },
                    })
                })
                .collect(),
            Some(_) => Err(OTHER),
        }
    }

    /// Who may not decide what they handed in.
    pub fn submitter(&self) -> &str {
        let named = |person: &'_ Option<String>| person.as_deref().is_some_and(|person| !person.is_empty());
        let person = if named(&self.submitted_by) { &self.submitted_by } else { &self.requester_id };
        person.as_deref().unwrap_or_default()
    }

    /// `decision_block`: why this user may not decide the step that is next.
    pub fn block(&self, user: &str, role: Option<&str>) -> Result<Option<&'static str>, Stop> {
        if self.submitter() == user {
            return Ok(Some("own_submission"));
        }
        let chain = self.chain()?;
        let expected = chain.get(self.step()?);
        let Some(wanted) = expected.and_then(|step| role_of(step)) else {
            return Ok(expected.filter(|person| *person != user).map(|_| "not_designated"));
        };
        Ok(if self.requester_id.as_deref() == Some(user) {
            Some("requester")
        } else if self.round()?.iter().any(|decision| decision.user.as_deref() == Some(user)) {
            Some("decided")
        } else if !permissions::meets(role.unwrap_or_default(), wanted) {
            Some("role")
        } else {
            None
        })
    }
}

#[derive(FromRow)]
pub(crate) struct Item {
    pub id: Id,
    pub description: String,
    pub unit: Option<String>,
    pub quantity_requested: String,
    quantity_ordered: String,
    quantity_received: String,
    quantity_consumed: String,
    unit_cost: Money,
    pub extended_cost: Money,
    pub currency_code: String,
    catalog_item_id: Option<Id>,
    cost_line_id: Option<Id>,
    sort_order: i32,
    pub suggested_vendor_id: Option<Id>,
    pub required_date: Option<String>,
    schedule_activity_id: Option<Id>,
    schedule_buffer_days: Option<i32>,
    schedule_anchor_date: Option<String>,
    over_allocation_reason: Option<String>,
}

const ITEMS: &str = "\
    SELECT id, description, unit, quantity_requested, quantity_ordered, quantity_received, quantity_consumed, \
           unit_cost, extended_cost, currency_code, catalog_item_id, cost_line_id, sort_order, suggested_vendor_id, \
           required_date, schedule_activity_id, schedule_buffer_days, schedule_anchor_date, over_allocation_reason \
      FROM oe_procurement_req_item WHERE requisition_id = $1 ORDER BY sort_order, ctid";

#[derive(FromRow)]
pub(crate) struct Source {
    id: Id,
    item_id: String,
    boq_position_id: Option<Id>,
    resource_key: Option<String>,
    pub quantity: String,
    pub unit: Option<String>,
    cost_line_id: Option<Id>,
    pub suggested_vendor_id: Option<Id>,
}

/// A line of a purchase order that came from a line of the requisition.
#[derive(FromRow)]
struct OrderLine {
    id: Id,
    item_id: String,
    po_id: Id,
    po_number: Option<String>,
    po_status: Option<String>,
    quantity: String,
    unit: Option<String>,
    delivery_date: Option<String>,
    confirmed_date: Option<String>,
    received: Option<f64>,
}

/// Receipts add up as floats in Python too.
const ORDER_LINES: &str = "\
    SELECT l.id, l.requisition_item_id AS item_id, l.po_id, o.po_number, o.status AS po_status, l.quantity, l.unit, \
           o.delivery_date, o.supplier_confirmed_delivery_date AS confirmed_date, \
           (SELECT sum(greatest( \
                CASE WHEN g.quantity_received ~ '^\\s*[-+]?[0-9]+(\\.[0-9]+)?([eE][-+]?[0-9]+)?\\s*$' \
                     THEN g.quantity_received::double precision ELSE 0 END \
              - CASE WHEN g.quantity_rejected ~ '^\\s*[-+]?[0-9]+(\\.[0-9]+)?([eE][-+]?[0-9]+)?\\s*$' \
                     THEN g.quantity_rejected::double precision ELSE 0 END, 0)) \
              FROM oe_procurement_gr_item g JOIN oe_procurement_goods_receipt r ON r.id = g.receipt_id \
             WHERE r.status = 'confirmed' AND g.po_item_id = l.id) AS received \
      FROM oe_procurement_po_item l JOIN oe_procurement_po o ON o.id = l.po_id \
     WHERE l.requisition_item_id = ANY($1) ORDER BY o.created_at, l.sort_order";

/// What another purchasing system told of an order it placed for a line.
#[derive(FromRow, Serialize)]
struct External {
    id: Id,
    external_system: String,
    external_order_number: String,
    external_line_ref: String,
    status: String,
    quantity_ordered: String,
    quantity_received: String,
    unit: Option<String>,
    expected_delivery_date: Option<String>,
    confirmed_delivery_date: Option<String>,
    /// Lines in another unit are left to Python.
    #[sqlx(skip)]
    unit_mismatch: bool,
    updated_at: String,
    #[serde(skip)]
    item_id: String,
}

const EXTERNAL: &str = concat!(
    "SELECT e.id, e.external_system, e.external_order_number, e.external_line_ref, e.status, e.quantity_ordered, ",
    "e.quantity_received, e.unit, e.expected_delivery_date, e.confirmed_delivery_date, ",
    moment!("e.updated_at"),
    " AS updated_at, e.requisition_item_id AS item_id FROM oe_procurement_req_ext_line e ",
    "WHERE e.requisition_item_id = ANY($1) ",
    "ORDER BY e.external_system, e.external_order_number, e.external_line_ref"
);

pub(crate) struct Line {
    pub item: Item,
    pub sources: Vec<Source>,
    orders: Vec<(OrderLine, Num, Num)>,
    external: Vec<External>,
    pub requested: Num,
    pub ordered: Num,
    pub received: Num,
}

/// A stored quantity. What is no finite number counts as nothing.
pub(crate) fn quantity(text: &str) -> Result<Num, Stop> {
    Ok(Num::read(text)?.unwrap_or(Num::ZERO))
}

pub(crate) fn unit_key(unit: Option<&str>) -> String {
    py_strip(unit.unwrap_or_default()).to_lowercase()
}

/// `max(value, Decimal("0"))`, which keeps the decimals of a zero.
pub(crate) fn at_least_nothing(value: Num) -> Num {
    if value.is_negative() && !value.is_zero() { Num::ZERO } else { value }
}

impl Line {
    fn to_order(&self) -> Result<Num, Stop> {
        Ok(at_least_nothing(self.requested.minus(self.ordered)?))
    }

    /// The order that holds the line, of those that were not cancelled, newest last.
    fn live_orders(&self) -> impl Iterator<Item = &str> {
        let live = |(line, ..): &&(OrderLine, Num, Num)| line.po_status.as_deref() != Some("cancelled");
        self.orders.iter().filter(live).map(|(line, ..)| line.po_id.0.as_str())
    }

    pub fn cached(&self) -> (&str, &str) {
        (&self.item.quantity_ordered, &self.item.quantity_received)
    }

    fn add(&mut self, unit: Option<&str>, ordered: Num, received: Num, counts: bool) -> Result<(), Stop> {
        if unit_key(unit) != unit_key(self.item.unit.as_deref()) {
            return Err(Stop::Forward("an order in another unit than the requisition"));
        }
        if counts {
            self.ordered = self.ordered.plus(ordered)?;
            self.received = self.received.plus(received)?;
        }
        Ok(())
    }
}

/// A requisition with its lines and what became of them.
pub(crate) struct Loaded {
    pub request: Request,
    pub lines: Vec<Line>,
}

pub(crate) async fn load(db: &mut PgConnection, id: &str) -> Result<Loaded, Stop> {
    load_without(db, id, None).await
}

/// The same as if the order `left_out` did not exist.
pub(crate) async fn load_without(db: &mut PgConnection, id: &str, left_out: Option<&str>) -> Result<Loaded, Stop> {
    let request: Request = sqlx::query_as(REQUEST).bind(id).fetch_one(&mut *db).await.map_err(failed)?;
    let items: Vec<Item> = sqlx::query_as(ITEMS).bind(id).fetch_all(&mut *db).await.map_err(failed)?;
    let ids: Vec<String> = items.iter().map(|item| item.id.0.clone()).collect();
    let mut lines = Vec::with_capacity(items.len());
    for item in items {
        lines.push(Line {
            requested: quantity(&item.quantity_requested)?,
            item,
            sources: Vec::new(),
            orders: Vec::new(),
            external: Vec::new(),
            ordered: Num::ZERO,
            received: Num::ZERO,
        });
    }
    let at: HashMap<&str, usize> = ids.iter().enumerate().map(|(at, id)| (id.as_str(), at)).collect();
    let sources: Vec<Source> = sqlx::query_as(
        "SELECT id, item_id, boq_position_id, resource_key, quantity, unit, cost_line_id, suggested_vendor_id \
         FROM oe_procurement_req_item_source WHERE item_id = ANY($1) ORDER BY sort_order",
    )
    .bind(&ids)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    for source in sources {
        lines[at[source.item_id.as_str()]].sources.push(source);
    }
    let orders: Vec<OrderLine> = sqlx::query_as(ORDER_LINES).bind(&ids).fetch_all(&mut *db).await.map_err(failed)?;
    for order in orders.into_iter().filter(|order| Some(order.po_id.0.as_str()) != left_out) {
        let line = &mut lines[at[order.item_id.as_str()]];
        let ordered = quantity(&order.quantity)?;
        let received = order.received.map_or(Ok(Num::ZERO), Num::of_float)?;
        line.add(order.unit.as_deref(), ordered, received, order.po_status.as_deref() != Some("cancelled"))?;
        line.orders.push((order, ordered, received));
    }
    let external: Vec<External> = sqlx::query_as(EXTERNAL).bind(&ids).fetch_all(db).await.map_err(failed)?;
    for order in external {
        let line = &mut lines[at[order.item_id.as_str()]];
        let (ordered, received) = (quantity(&order.quantity_ordered)?, quantity(&order.quantity_received)?);
        line.add(order.unit.as_deref(), ordered, received, order.status != "cancelled")?;
        line.external.push(order);
    }
    Ok(Loaded { request, lines })
}

impl Loaded {
    /// `none`, `partial` or `full`.
    pub fn progress(&self) -> Result<&'static str, Stop> {
        let mut full = !self.lines.is_empty();
        for line in &self.lines {
            full &= line.to_order()?.is_zero() && line.requested.is_positive();
        }
        let some = self.lines.iter().any(|line| line.ordered.is_positive());
        Ok(if full {
            "full"
        } else if some {
            "partial"
        } else {
            "none"
        })
    }

    /// The order the requisition points at: the last one that was not cancelled.
    pub fn newest_order(&self) -> Option<&str> {
        self.lines.iter().flat_map(Line::live_orders).last()
    }

    fn sum(&self, of: impl Fn(&Line) -> Result<Num, Stop>) -> Result<Num, Stop> {
        self.lines.iter().try_fold(Num::ZERO, |sum, line| sum.plus(of(line)?))
    }
}

#[derive(Serialize)]
struct VendorRef {
    id: Id,
    name: Option<String>,
    status: Option<String>,
}

#[derive(Serialize)]
struct SourceShown<'a> {
    id: &'a Id,
    boq_position_id: &'a Option<Id>,
    resource_key: &'a Option<String>,
    quantity: &'a str,
    unit: &'a Option<String>,
    cost_line_id: &'a Option<Id>,
    suggested_vendor_id: &'a Option<Id>,
    suggested_vendor_name: Option<&'a str>,
}

#[derive(Serialize)]
struct OrderShown<'a> {
    po_item_id: &'a Id,
    po_id: &'a Id,
    po_number: &'a Option<String>,
    po_status: &'a Option<String>,
    quantity: Plain,
    unit: &'a Option<String>,
    po_delivery_date: &'a Option<String>,
    supplier_confirmed_delivery_date: &'a Option<String>,
    quantity_received: Plain,
    unit_mismatch: bool,
}

#[derive(Serialize)]
struct ItemShown<'a> {
    id: &'a Id,
    description: &'a str,
    unit: &'a Option<String>,
    quantity_requested: &'a str,
    quantity_ordered: Plain,
    quantity_received: Plain,
    quantity_consumed: &'a str,
    quantity_outstanding: Plain,
    unit_cost: Money,
    extended_cost: Money,
    currency_code: &'a str,
    catalog_item_id: &'a Option<Id>,
    cost_line_id: &'a Option<Id>,
    sort_order: i32,
    suggested_vendor_id: &'a Option<Id>,
    suggested_vendor_name: Option<&'a str>,
    suggested_vendor_status: Option<&'a str>,
    source_suggested_vendors: Vec<VendorRef>,
    suggestion_conflict: bool,
    required_date: &'a Option<String>,
    effective_required_date: Option<&'a str>,
    required_date_source: Option<&'static str>,
    latest_order_date: Option<String>,
    schedule_activity_id: &'a Option<Id>,
    schedule_activity_name: Option<&'a str>,
    schedule_buffer_days: Option<i32>,
    schedule_anchor_date: &'a Option<String>,
    schedule_activity_start: Option<&'a str>,
    schedule_moved: bool,
    over_allocation_reason: &'a Option<String>,
    sources: Vec<SourceShown<'a>>,
    po_items: Vec<OrderShown<'a>>,
    external_orders: &'a [External],
    quantity_to_order: Plain,
    over_ordered: bool,
}

#[derive(Serialize)]
struct OrderRef<'a> {
    po_id: &'a Id,
    po_number: &'a Option<String>,
    status: &'a Option<String>,
}

#[derive(Serialize)]
struct Step<'a> {
    user_id: &'a str,
    name: Option<&'a str>,
    state: &'static str,
    decided_at: Option<&'a str>,
    comment: Option<&'a str>,
    band_from: Option<String>,
    band_currency: Option<String>,
    role: Option<&'a str>,
    can_decide: Option<bool>,
    decide_reason: Option<&'static str>,
}

#[derive(Serialize)]
struct Totals {
    requested: Plain,
    ordered: Plain,
    received: Plain,
    consumed: Plain,
    to_order: Plain,
    undelivered: Plain,
    unconsumed: Plain,
    outstanding: Plain,
}

#[derive(Serialize)]
struct Shown<'a> {
    id: &'a Id,
    project_id: &'a Id,
    req_number: &'a Option<String>,
    status: &'a str,
    title: &'a Option<String>,
    required_date: &'a Option<String>,
    lead_time_days: i32,
    latest_order_date: Option<String>,
    estimated_delivery_date: &'a Option<String>,
    requester_id: &'a Option<String>,
    approver_id: &'a Option<String>,
    approver_name: Option<&'a str>,
    submitted_by: &'a Option<String>,
    decided_at: &'a Option<String>,
    decision_comment: &'a Option<String>,
    vendor_id: &'a Option<Id>,
    vendor_name: Option<&'a str>,
    vendor_status: Option<&'a str>,
    suggested_vendors: Vec<VendorRef>,
    po_id: &'a Option<Id>,
    po_number: Option<String>,
    notes: &'a Option<String>,
    order_owner: &'static str,
    order_progress: &'static str,
    purchase_orders: Vec<OrderRef<'a>>,
    approval_chain: Vec<Step<'a>>,
    approval_step: usize,
    next_approver_id: Option<&'a str>,
    next_approver_role: Option<&'a str>,
    row_version: i32,
    client_request_id: &'a Option<String>,
    items: Vec<ItemShown<'a>>,
    reconciliation: Totals,
    history: Vec<Value>,
    created_at: &'a str,
    updated_at: &'a str,
}

/// The last day to order and still have it in time.
fn latest_order(needed: Option<&str>, lead: i32) -> Result<Option<String>, Stop> {
    let Some(needed) = needed.filter(|needed| !needed.is_empty() && lead > 0) else { return Ok(None) };
    let needed = day(needed).ok_or(Stop::Forward("a date in another form"))?;
    let last = needed.checked_sub(Duration::days(lead.into())).filter(|last| last.year() > 0);
    last.map(|last| Some(last.to_string())).ok_or(Stop::Forward("a date before all dates"))
}

pub(crate) fn day_of(text: &str) -> &str {
    text.char_indices().nth(10).map_or(text, |(end, _)| &text[..end])
}

/// The first of each kind, in the order given.
fn distinct<'a>(ids: impl Iterator<Item = &'a Id>) -> Vec<&'a str> {
    let mut seen: Vec<&str> = Vec::new();
    for id in ids {
        if !seen.contains(&id.0.as_str()) {
            seen.push(&id.0);
        }
    }
    seen
}

pub(crate) type Vendors = HashMap<String, (String, String)>;

/// Name and status of entries of the vendor directory.
pub(crate) async fn vendors(db: &mut PgConnection, ids: Vec<&str>) -> Result<Vendors, Stop> {
    let rows: Vec<(String, String, String)> =
        sqlx::query_as("SELECT id, name, status FROM oe_supplier_catalogs_vendor WHERE id = ANY($1)")
            .bind(ids)
            .fetch_all(db)
            .await
            .map_err(failed)?;
    Ok(rows.into_iter().map(|(id, name, status)| (id, (name, status))).collect())
}

/// Display names, for those of the texts that are ids of users with a name.
async fn people(db: &mut PgConnection, wanted: Vec<&str>) -> Result<HashMap<String, String>, Stop> {
    let mut ids = Vec::new();
    for person in wanted {
        if is_id(person) {
            ids.push(person);
        } else {
            guid(person.to_owned())?;
        }
    }
    let rows: Vec<(String, Option<String>)> =
        sqlx::query_as("SELECT id, full_name FROM oe_users_user WHERE id = ANY($1)")
            .bind(ids)
            .fetch_all(db)
            .await
            .map_err(failed)?;
    Ok(rows.into_iter().filter_map(|(id, name)| Some((id, name.filter(|name| !name.is_empty())?))).collect())
}

pub(crate) async fn role(db: &mut PgConnection, user: &str) -> Result<Option<String>, Stop> {
    sqlx::query_scalar("SELECT role FROM oe_users_user WHERE id = $1")
        .bind(user)
        .fetch_optional(db)
        .await
        .map_err(failed)
}

/// What the approval by value left in the metadata: the currency, and the band behind each approver.
fn by_value(meta: &Map<String, Value>) -> Result<(Option<String>, HashMap<String, String>), Stop> {
    let Some(routed) = meta.get(BY_VALUE).and_then(Value::as_object) else { return Ok((None, HashMap::new())) };
    let currency = match routed.get("currency") {
        None | Some(Value::Null) => None,
        Some(Value::String(code)) => Some(code.clone()).filter(|code| !code.is_empty()),
        Some(_) => return Err(OTHER),
    };
    let added = match routed.get("added") {
        None | Some(Value::Null) => HashMap::new(),
        Some(Value::Object(added)) => added
            .iter()
            .map(|(person, start)| Ok((person.clone(), start.as_str().ok_or(OTHER)?.to_owned())))
            .collect::<Result<_, Stop>>()?,
        Some(_) => return Err(OTHER),
    };
    Ok((currency, added))
}

/// Each designated approver and where they stand in this round.
fn steps<'a>(
    request: &'a Request,
    chain: &'a [String],
    round: &'a [Decision],
    names: &'a HashMap<String, String>,
    block: Option<&'static str>,
) -> Result<Vec<Step<'a>>, Stop> {
    let at = request.step()?;
    let (currency, bands) = by_value(&request.meta()?)?;
    let open = request.status == "submitted";
    let mut shown = Vec::with_capacity(chain.len());
    for (index, approver) in chain.iter().enumerate() {
        let role = role_of(approver);
        let decided = round.iter().rfind(|decision| match role {
            Some(_) => usize::try_from(decision.step).is_ok_and(|step| step == index + 1),
            None => decision.user.as_deref() == Some(approver),
        });
        let decided = decided.filter(|_| index < at);
        let next = index == at && open;
        let person: &str = match decided {
            Some(decision) if role.is_some() => decision.user.as_deref().unwrap_or_default(),
            _ => approver,
        };
        shown.push(Step {
            user_id: approver,
            name: names.get(person).map(String::as_str),
            state: if index < at {
                "approved"
            } else if next {
                "next"
            } else {
                "waiting"
            },
            decided_at: decided.and_then(|decision| decision.at.as_deref()),
            comment: decided.and_then(|decision| decision.comment.as_deref()),
            band_from: bands.get(approver).cloned(),
            band_currency: currency.clone().filter(|_| bands.contains_key(approver)),
            role,
            can_decide: next.then_some(block.is_none()),
            decide_reason: block.filter(|_| next),
        });
    }
    Ok(shown)
}

fn named<'a>(vendors: &'a Vendors, id: &Option<Id>) -> (Option<&'a str>, Option<&'a str>) {
    id.as_ref().and_then(|id| vendors.get(&id.0)).map(|(name, status)| (name.as_str(), status.as_str())).unzip()
}

fn reference(vendors: &Vendors, id: &str) -> VendorRef {
    let (name, status) = vendors.get(id).cloned().unzip();
    VendorRef { id: Id(id.to_owned()), name, status }
}

impl Line {
    fn shown<'a>(
        &'a self,
        request: &'a Request,
        vendors: &'a Vendors,
        activities: &'a HashMap<String, (String, String)>,
    ) -> Result<ItemShown<'a>, Stop> {
        let item = &self.item;
        let offered = distinct(self.sources.iter().filter_map(|source| source.suggested_vendor_id.as_ref()));
        let (suggested_vendor_name, suggested_vendor_status) = named(vendors, &item.suggested_vendor_id);
        let own = item.required_date.as_deref().filter(|date| !date.is_empty());
        let of_header = request.required_date.as_deref().filter(|date| !date.is_empty());
        let (needed, from) = match (own, of_header) {
            (Some(date), _) if item.schedule_activity_id.is_some() => (Some(date), Some("schedule")),
            (Some(date), _) => (Some(date), Some("line")),
            (None, Some(date)) => (Some(date), Some("requisition")),
            (None, None) => (None, None),
        };
        let activity = item.schedule_activity_id.as_ref().and_then(|id| activities.get(&id.0));
        let start = activity.map(|(_, start)| start.as_str());
        let anchor = item.schedule_anchor_date.as_deref().filter(|date| !date.is_empty());
        let moved = matches!((start, anchor), (Some(start), Some(anchor))
            if !start.is_empty() && day_of(start) != day_of(anchor));
        Ok(ItemShown {
            id: &item.id,
            description: &item.description,
            unit: &item.unit,
            quantity_requested: &item.quantity_requested,
            quantity_ordered: Plain(self.ordered),
            quantity_received: Plain(self.received),
            quantity_consumed: &item.quantity_consumed,
            quantity_outstanding: Plain(self.requested.minus(self.received)?),
            unit_cost: item.unit_cost,
            extended_cost: item.extended_cost,
            currency_code: &item.currency_code,
            catalog_item_id: &item.catalog_item_id,
            cost_line_id: &item.cost_line_id,
            sort_order: item.sort_order,
            suggested_vendor_id: &item.suggested_vendor_id,
            suggested_vendor_name,
            suggested_vendor_status,
            suggestion_conflict: offered.len() > 1,
            source_suggested_vendors: offered.into_iter().map(|id| reference(vendors, id)).collect(),
            required_date: &item.required_date,
            effective_required_date: needed,
            required_date_source: from,
            latest_order_date: latest_order(needed, request.lead_time_days)?,
            schedule_activity_id: &item.schedule_activity_id,
            schedule_activity_name: activity.map(|(name, _)| name.as_str()),
            schedule_buffer_days: item.schedule_buffer_days,
            schedule_anchor_date: &item.schedule_anchor_date,
            schedule_activity_start: start,
            schedule_moved: moved,
            over_allocation_reason: &item.over_allocation_reason,
            sources: self
                .sources
                .iter()
                .map(|source| SourceShown {
                    id: &source.id,
                    boq_position_id: &source.boq_position_id,
                    resource_key: &source.resource_key,
                    quantity: &source.quantity,
                    unit: &source.unit,
                    cost_line_id: &source.cost_line_id,
                    suggested_vendor_id: &source.suggested_vendor_id,
                    suggested_vendor_name: named(vendors, &source.suggested_vendor_id).0,
                })
                .collect(),
            po_items: self
                .orders
                .iter()
                .map(|(order, ordered, received)| OrderShown {
                    po_item_id: &order.id,
                    po_id: &order.po_id,
                    po_number: &order.po_number,
                    po_status: &order.po_status,
                    quantity: Plain(*ordered),
                    unit: &order.unit,
                    po_delivery_date: &order.delivery_date,
                    supplier_confirmed_delivery_date: &order.confirmed_date,
                    quantity_received: Plain(*received),
                    unit_mismatch: false,
                })
                .collect(),
            external_orders: &self.external,
            quantity_to_order: Plain(self.to_order()?),
            over_ordered: self.ordered.compare(self.requested)?.is_gt(),
        })
    }
}

/// Name and first day of the activities the lines are tied to, as far as they are of the project.
async fn activities(db: &mut PgConnection, loaded: &Loaded) -> Result<HashMap<String, (String, String)>, Stop> {
    let ids = distinct(loaded.lines.iter().filter_map(|line| line.item.schedule_activity_id.as_ref()));
    if ids.is_empty() {
        return Ok(HashMap::new());
    }
    let rows: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT a.id, a.name, left(a.start_date::text, 10) FROM oe_schedule_activity a \
         JOIN oe_schedule_schedule s ON s.id = a.schedule_id WHERE s.project_id = $1 AND a.id = ANY($2)",
    )
    .bind(&loaded.request.project_id.0)
    .bind(ids)
    .fetch_all(db)
    .await
    .map_err(failed)?;
    Ok(rows.into_iter().map(|(id, name, start)| (id, (name, start))).collect())
}

/// `requisition_to_response` for the user who asks.
pub(crate) async fn answer(db: &mut PgConnection, loaded: &Loaded, user: &Principal) -> Result<Reply, Stop> {
    let Loaded { request, lines } = loaded;
    let suggested = lines.iter().flat_map(|line| {
        line.item.suggested_vendor_id.iter().chain(line.sources.iter().filter_map(|s| s.suggested_vendor_id.as_ref()))
    });
    let vendors = vendors(db, distinct(request.vendor_id.iter().chain(suggested))).await?;
    let po_number: Option<String> = match &request.po_id {
        Some(order) => sqlx::query_scalar("SELECT po_number FROM oe_procurement_po WHERE id = $1")
            .bind(&order.0)
            .fetch_optional(&mut *db)
            .await
            .map_err(failed)?,
        None => None,
    };
    let (chain, round, at) = (request.chain()?, request.round()?, request.step()?);
    let approver = request.approver_id.as_deref().filter(|id| !id.is_empty());
    let decided = round.iter().filter_map(|decision| decision.user.as_deref());
    let names =
        people(db, approver.into_iter().chain(chain.iter().map(String::as_str)).chain(decided).collect()).await?;
    let activities = activities(db, loaded).await?;
    let open = request.status == "submitted";
    let block = if open { request.block(&user.id, role(db, &user.id).await?.as_deref())? } else { None };
    let mut orders: Vec<OrderRef> = Vec::new();
    for (line, ..) in lines.iter().flat_map(|line| &line.orders) {
        if !orders.iter().any(|order| order.po_id.0 == line.po_id.0) {
            orders.push(OrderRef { po_id: &line.po_id, po_number: &line.po_number, status: &line.po_status });
        }
    }
    let next = chain.get(at).filter(|_| open);
    let next_approver_role = next.and_then(|step| role_of(step));
    let (requested, ordered) = (loaded.sum(|line| Ok(line.requested))?, loaded.sum(|line| Ok(line.ordered))?);
    let received = loaded.sum(|line| Ok(line.received))?;
    let consumed = loaded.sum(|line| quantity(&line.item.quantity_consumed))?;
    let (vendor_name, vendor_status) = named(&vendors, &request.vendor_id);
    let suggested = distinct(lines.iter().filter_map(|line| line.item.suggested_vendor_id.as_ref()));
    let history = match request.meta()?.shift_remove("history") {
        Some(Value::Array(entries)) if entries.iter().all(Value::is_object) => entries,
        Some(Value::Array(_)) => return Err(OTHER),
        _ => Vec::new(),
    };
    Reply::json(&Shown {
        id: &request.id,
        project_id: &request.project_id,
        req_number: &request.req_number,
        status: &request.status,
        title: &request.title,
        required_date: &request.required_date,
        lead_time_days: request.lead_time_days,
        latest_order_date: latest_order(request.required_date.as_deref(), request.lead_time_days)?,
        estimated_delivery_date: &request.estimated_delivery_date,
        requester_id: &request.requester_id,
        approver_id: &request.approver_id,
        approver_name: approver.and_then(|id| names.get(id)).map(String::as_str),
        submitted_by: &request.submitted_by,
        decided_at: &request.decided_at,
        decision_comment: &request.decision_comment,
        vendor_id: &request.vendor_id,
        vendor_name,
        vendor_status,
        suggested_vendors: suggested.into_iter().map(|id| reference(&vendors, id)).collect(),
        po_id: &request.po_id,
        po_number,
        notes: &request.notes,
        order_owner: if request.external() { "external" } else { "ocerp" },
        order_progress: loaded.progress()?,
        purchase_orders: orders,
        approval_chain: steps(request, &chain, &round, &names, block)?,
        approval_step: at,
        next_approver_id: next.map(String::as_str).filter(|_| next_approver_role.is_none()),
        next_approver_role,
        row_version: request.row_version.unwrap_or(0),
        client_request_id: &request.client_request_id,
        items: lines.iter().map(|line| line.shown(request, &vendors, &activities)).collect::<Result<_, _>>()?,
        reconciliation: Totals {
            requested: Plain(requested),
            ordered: Plain(ordered),
            received: Plain(received),
            consumed: Plain(consumed),
            to_order: Plain(loaded.sum(Line::to_order)?),
            undelivered: Plain(at_least_nothing(ordered.minus(received)?)),
            unconsumed: Plain(at_least_nothing(received.minus(consumed)?)),
            outstanding: Plain(requested.minus(received)?),
        },
        history,
        created_at: &request.created,
        updated_at: &request.updated,
    })
}

pub(crate) fn unknown(id: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, format!("MaterialRequisition {id} not found.")).into()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_last_day_to_order() {
        assert_eq!(latest_order(Some("2026-03-10"), 10).unwrap().as_deref(), Some("2026-02-28"));
        for (needed, lead) in [(None, 3), (Some(""), 3), (Some("2026-03-10"), 0)] {
            assert_eq!(latest_order(needed, lead).unwrap(), None);
        }
        assert!(latest_order(Some("20260310"), 1).is_err());
    }

    #[test]
    fn a_surplus_leaves_nothing_to_order() {
        let of = |text: &str| Plain(at_least_nothing(Num::read(text).unwrap().unwrap())).to_string();
        assert_eq!([of("-2.50"), of("0.00"), of("1.5")], ["0", "0.00", "1.5"]);
    }

    #[test]
    fn units_are_compared_without_case() {
        assert_eq!(unit_key(Some(" M3 ")), unit_key(Some("m3")));
        assert_eq!(unit_key(None), "");
    }
}
