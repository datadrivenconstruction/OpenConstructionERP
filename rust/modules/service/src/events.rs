//! The changes of tickets, work orders and recurring schedules that other modules hear of.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Entry, Event, Events, Fields, History, Input, Module, Principal, Refusal, Reply,
    Rule, State, Stop, Written, ask,
    body::{decimal, flag, id, list, one_of, record, stripped, text},
    json::dumps,
    new_id,
    num::{Num, Plain},
    projects,
    stored::{self, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::{
    LINES, ORDER, TICKET,
    generated::RecurringScheduleResponse,
    records::{ServiceTicketResponse, WorkOrderResponse},
    write::{
        CONTRACTS, CREATE, Kind, OF_CONTRACT, ORDER_STATUS, ORDERS, PRIORITY, RECURRING, TICKETS, UPDATE, guard,
        is_moment, locked, may_move, missing, moment, object, order_moves, row, rule, ticket_moves,
    },
};

const DISPATCH: &str = "service.dispatch";
const SILENT: History = History::Silent("Python writes no history for this change");

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    let tickets = "/api/v1/service/tickets/";
    let orders = "/api/v1/service/work-orders/";
    let post = Method::POST;
    module
        .write_body("create_ticket", post.clone(), tickets, of(CREATE), State::On, create_ticket)
        .write(
            "check_ticket_breaches",
            post.clone(),
            "/api/v1/service/tickets/check-breaches",
            of(DISPATCH),
            State::On,
            check_breaches,
        )
        .write_body(
            "dispatch_ticket",
            post.clone(),
            "/api/v1/service/tickets/{ticket_id}/dispatch",
            of(DISPATCH),
            State::On,
            dispatch_ticket,
        )
        .write(
            "resolve_ticket",
            post.clone(),
            "/api/v1/service/tickets/{ticket_id}/resolve",
            of(UPDATE),
            State::On,
            resolve_ticket,
        )
        .write(
            "close_ticket",
            post.clone(),
            "/api/v1/service/tickets/{ticket_id}/close",
            of(UPDATE),
            State::On,
            close_ticket,
        )
        .write_body("create_work_order", post.clone(), orders, of(CREATE), State::On, create_order)
        .write_body(
            "complete_work_order",
            post.clone(),
            "/api/v1/service/work-orders/{wo_id}/complete",
            of(UPDATE),
            State::On,
            complete_order,
        )
        .write(
            "bill_work_order",
            post.clone(),
            "/api/v1/service/work-orders/{wo_id}/bill",
            of("service.bill"),
            State::On,
            bill_order,
        )
        .write(
            "request_purchase",
            post.clone(),
            "/api/v1/service/work-orders/{wo_id}/items/{item_id}/request-purchase",
            of(UPDATE),
            State::On,
            request_purchase,
        )
        .write_body(
            "create_recurring_schedule",
            post,
            "/api/v1/service/recurring-schedules/",
            of(CREATE),
            State::On,
            create_recurring,
        )
}

fn event(name: &'static str, kind: &str, id: &str, data: Value) -> Event {
    Event { name, source_module: "service", object: format!("{kind}:{id}"), data }
}

fn refused(status: StatusCode, detail: impl Into<Value>) -> Stop {
    Refusal::new(status, detail).into()
}

/// The time as `datetime.now(UTC).isoformat()` writes it.
async fn stamp(change: &mut Change) -> Result<String, Stop> {
    Ok(change.now().await?.replace('Z', "+00:00"))
}

async fn state(change: &mut Change, sql: &'static str, id: &str) -> Result<String, Stop> {
    Ok(sqlx::query_scalar(sql).bind(id).fetch_one(change.db()).await?)
}

const TICKET_STATE: &str = "SELECT status FROM oe_service_ticket WHERE id = $1";
const ORDER_STATE: &str = "SELECT status FROM oe_service_work_order WHERE id = $1";

// ── Tickets ──

pub struct NewTicket {
    contract: String,
    asset: Option<String>,
    title: String,
    description: String,
    priority: String,
    reporter: Option<String>,
    assignee: Option<String>,
    source: String,
    metadata: Map<String, Value>,
}

impl Input for NewTicket {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Python rewrites a time that was sent, in the form its own parser gives it.
        if fields.get("reported_at", moment)?.optional().is_some() {
            return Err(Stop::Forward("a ticket reported at a time of its own"));
        }
        Ok(Self {
            contract: fields.get("contract_id", id)?.required()?,
            asset: fields.get("asset_id", id)?.optional(),
            title: fields.get("title", stripped(0, 500))?.or(String::new())?,
            description: fields.get("description", stripped(0, 10_000))?.or(String::new())?,
            priority: fields.get("priority", one_of(&PRIORITY))?.or("med".to_owned())?,
            reporter: fields.get("reported_by", stripped(0, 36))?.optional(),
            assignee: fields.get("assigned_to", stripped(0, 36))?.optional(),
            source: fields
                .get("source", one_of(&["manual", "portal", "email", "api", "auto_ppm"]))?
                .or("manual".to_owned())?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_ticket(ctx: Ctx, user: Principal, new: NewTicket, mut change: Change) -> Result<Written, Stop> {
    guard(&ctx, &user, OF_CONTRACT, &new.contract).await?;
    // The lock keeps two tickets of a contract from the same number.
    let found: Option<Option<String>> =
        sqlx::query_scalar("SELECT sla_definition_id FROM oe_service_contract WHERE id = $1 FOR NO KEY UPDATE")
            .bind(&new.contract)
            .fetch_optional(change.db())
            .await?;
    match found {
        None => return Err(missing(CONTRACTS.missing)),
        Some(Some(_)) => return Err(Stop::Forward("the deadlines of a service level")),
        Some(None) => {}
    }
    if let Some(asset) = &new.asset {
        let fits: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_service_asset WHERE id = $1 AND contract_id = $2")
            .bind(asset)
            .bind(&new.contract)
            .fetch_optional(change.db())
            .await?;
        if fits.is_none() {
            return Err(refused(StatusCode::BAD_REQUEST, "asset_id does not belong to this contract"));
        }
    }
    let now = stamp(&mut change).await?;
    let number: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_service_ticket WHERE contract_id = $1")
        .bind(&new.contract)
        .fetch_one(change.db())
        .await?;
    let number = format!("T-{:05}", number + 1);
    let ticket = new_id();
    let reporter = new.reporter.filter(|name| !name.is_empty()).unwrap_or_else(|| user.id.clone());
    let assigned = new.assignee.as_deref().filter(|name| !name.is_empty());
    sqlx::query(
        "INSERT INTO oe_service_ticket (id, created_at, updated_at, contract_id, asset_id, ticket_number, title, \
         description, priority, reported_at, status, source, reported_by, assigned_to, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13::text::json \
         FROM clock_timestamp() t",
    )
    .bind(&ticket)
    .bind(&new.contract)
    .bind(&new.asset)
    .bind(&number)
    .bind(&new.title)
    .bind(&new.description)
    .bind(&new.priority)
    .bind(now)
    .bind(if assigned.is_some() { "assigned" } else { "new" })
    .bind(&new.source)
    .bind(&reporter)
    .bind(&new.assignee)
    .bind(object(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let created = json!({
        "ticket_id": ticket,
        "ticket_number": number,
        "contract_id": new.contract,
        "priority": new.priority,
        "sla_due_at": null,
        "source": new.source,
        "reported_by": reporter,
    });
    let mut events = vec![event("service.ticket.created", "ticket", &ticket, created)];
    if let Some(technician) = assigned {
        let data = json!({
            "ticket_id": ticket,
            "ticket_number": number,
            "technician_id": technician,
            "scheduled_for": null,
        });
        events.push(event("service.ticket.dispatched", "ticket", &ticket, data));
    }
    let made: ServiceTicketResponse = row(&mut change, TICKET, &ticket).await?;
    let reply = Reply::json(&made)?.ordered_as(&new.metadata)?.created();
    Ok(change.done(reply, SILENT, Events::Send(events)))
}

pub struct Dispatch {
    technician: String,
    scheduled: Option<String>,
}

impl Input for Dispatch {
    /// This schema strips nothing.
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let when = |value: &Value| text(16, 40)(value).filter(|text| is_moment(text.as_bytes()));
        fields.get("notes", text(0, 2000))?.or(String::new())?;
        Ok(Self {
            technician: fields.get("technician_id", text(1, 36))?.required()?,
            scheduled: fields.get("scheduled_for", when)?.optional(),
        })
    }
}

async fn dispatch_ticket(ctx: Ctx, user: Principal, new: Dispatch, mut change: Change) -> Result<Written, Stop> {
    let ticket = locked(&ctx, &user, &mut change, TICKETS).await?;
    let from = state(&mut change, TICKET_STATE, &ticket).await?;
    may_move("ticket", &from, "assigned", ticket_moves(&from))?;
    sqlx::query(
        "UPDATE oe_service_ticket SET status = 'assigned', assigned_to = $2, updated_at = clock_timestamp() \
         WHERE id = $1",
    )
    .bind(&ticket)
    .bind(&new.technician)
    .execute(change.db())
    .await?;
    let found: ServiceTicketResponse = row(&mut change, TICKET, &ticket).await?;
    let data = json!({
        "ticket_id": ticket,
        "ticket_number": found.ticket_number,
        "technician_id": new.technician,
        "scheduled_for": new.scheduled,
    });
    let reply = Reply::json(&found)?;
    let events = vec![event("service.ticket.dispatched", "ticket", &ticket, data)];
    Ok(change.done(reply, SILENT, Events::Send(events)))
}

/// The end of the work on a ticket: the state, the statement that stores it and the event.
struct End {
    to: &'static str,
    sql: &'static str,
    reason: &'static str,
    event: &'static str,
}

const RESOLVED: End = End {
    to: "resolved",
    sql: "UPDATE oe_service_ticket SET status = 'resolved', resolved_at = $2, updated_at = clock_timestamp() \
          WHERE id = $1",
    reason: "Service ticket resolved",
    event: "service.ticket.resolved",
};
const CLOSED: End = End {
    to: "closed",
    sql: "UPDATE oe_service_ticket SET status = 'closed', closed_at = $2, updated_at = clock_timestamp() \
          WHERE id = $1",
    reason: "Service ticket closed",
    event: "service.ticket.closed",
};

async fn ended(ctx: Ctx, user: Principal, mut change: Change, end: End) -> Result<Written, Stop> {
    let ticket = locked(&ctx, &user, &mut change, TICKETS).await?;
    let from = state(&mut change, TICKET_STATE, &ticket).await?;
    may_move("ticket", &from, end.to, ticket_moves(&from))?;
    let now = stamp(&mut change).await?;
    sqlx::query(end.sql).bind(&ticket).bind(now).execute(change.db()).await?;
    let found: ServiceTicketResponse = row(&mut change, TICKET, &ticket).await?;
    let mut data = json!({"ticket_id": ticket, "ticket_number": found.ticket_number});
    if end.to == "resolved" {
        data["reported_by"] = json!(found.reported_by);
    }
    let reply = Reply::json(&found)?;
    let events = vec![event(end.event, "ticket", &ticket, data)];
    let moved = Activity {
        entity_type: "service_ticket",
        entity_id: ticket,
        action: "status_changed",
        module: Some("service"),
        metadata: Map::from_iter([("ticket_number".to_owned(), Value::String(found.ticket_number))]),
    };
    let (before, after) = (json!({"status": from}), json!({"status": end.to}));
    // Python names nobody as the one who moved the ticket.
    let history = History::Full(Box::new(Entry {
        from: Some(from),
        to: Some(end.to.to_owned()),
        reason: Some(end.reason.to_owned()),
        before: Some(before),
        after: Some(after),
        actor: Some(String::new()),
        ..Entry::of(moved)
    }));
    Ok(change.done(reply, history, Events::Send(events)))
}

async fn resolve_ticket(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    ended(ctx, user, change, RESOLVED).await
}

async fn close_ticket(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    ended(ctx, user, change, CLOSED).await
}

#[derive(Serialize)]
struct Checked {
    checked_at: String,
    newly_breached: usize,
    total_breached: i64,
    breached_ticket_ids: Vec<String>,
}

#[derive(sqlx::FromRow)]
struct Late {
    id: String,
    ticket_number: String,
    contract_id: String,
    priority: String,
    sla_due_at: Option<String>,
    assigned_to: Option<String>,
}

async fn check_breaches(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let Some(contract) = ask::id(&ctx, "contract_id")? else {
        return Err(Stop::Forward("a run over every contract"));
    };
    guard(&ctx, &user, OF_CONTRACT, contract).await?;
    let now = stamp(&mut change).await?;
    // Both are texts, and are compared as such.
    let late: Vec<Late> = sqlx::query_as(
        "SELECT id, ticket_number, contract_id, priority, sla_due_at, assigned_to FROM oe_service_ticket \
         WHERE sla_due_at < $2 AND sla_breached_at IS NULL AND status IN ('new', 'assigned', 'in_progress') \
         AND contract_id = $1 FOR UPDATE",
    )
    .bind(contract)
    .bind(&now)
    .fetch_all(change.db())
    .await?;
    let ids: Vec<String> = late.iter().map(|ticket| ticket.id.clone()).collect();
    if !ids.is_empty() {
        sqlx::query(
            "UPDATE oe_service_ticket SET sla_breached_at = $2, updated_at = clock_timestamp() WHERE id = ANY($1)",
        )
        .bind(&ids)
        .bind(&now)
        .execute(change.db())
        .await?;
    }
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_service_ticket WHERE sla_breached_at IS NOT NULL \
         AND status IN ('new', 'assigned', 'in_progress') AND contract_id = $1",
    )
    .bind(contract)
    .fetch_one(change.db())
    .await?;
    let told = |ticket: Late| {
        let data = json!({
            "ticket_id": ticket.id,
            "ticket_number": ticket.ticket_number,
            "contract_id": ticket.contract_id,
            "priority": ticket.priority,
            "sla_due_at": ticket.sla_due_at,
            "sla_breached_at": now,
            "assigned_to": ticket.assigned_to,
        });
        event("service.sla.breached", "ticket", &ticket.id, data)
    };
    let events: Vec<Event> = late.into_iter().map(told).collect();
    let reply = Reply::json(&Checked {
        checked_at: now,
        newly_breached: ids.len(),
        total_breached: total,
        breached_ticket_ids: ids,
    })?;
    Ok(change.done(reply, SILENT, Events::Send(events)))
}

// ── Work orders ──

/// A line of a new work order.
struct Line {
    kind: String,
    description: String,
    quantity: Num,
    unit: String,
    rate: Num,
    total: Num,
    metadata: Map<String, Value>,
}

const LINE_KINDS: [&str; 4] = ["labor", "material", "travel", "fee"];

fn line(value: &Value) -> Option<Line> {
    let fields = Fields::of(value)?;
    let zero = Num::default();
    let worth = |value: &Value| decimal(18, 4)(value).filter(|worth| !worth.is_negative());
    let price = |value: &Value| decimal(18, 2)(value).filter(|worth| !worth.is_negative());
    let read = || -> Result<Line, Stop> {
        let quantity = fields.get("quantity", worth)?.or(zero)?;
        let rate = fields.get("unit_rate", worth)?.or(zero)?;
        let total = match fields.get("total", price)?.optional() {
            Some(total) => total,
            None => quantity.times(rate)?.round_even(2)?,
        };
        Ok(Line {
            kind: fields.get("item_type", one_of(&LINE_KINDS))?.or("labor".to_owned())?,
            description: fields.get("description", stripped(0, 2000))?.or(String::new())?,
            quantity,
            unit: fields.get("unit", stripped(0, 20))?.or(String::new())?,
            rate,
            total,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    };
    read().ok()
}

pub struct NewOrder {
    ticket: String,
    scheduled: Option<String>,
    technician: Option<String>,
    status: String,
    lines: Vec<Line>,
    currency: String,
    metadata: Map<String, Value>,
}

impl Input for NewOrder {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            ticket: fields.get("ticket_id", id)?.required()?,
            scheduled: fields.get("scheduled_for", moment)?.optional(),
            technician: fields.get("technician_id", stripped(0, 36))?.optional(),
            status: fields.get("status", one_of(&ORDER_STATUS))?.or("scheduled".to_owned())?,
            lines: fields.get("items", list(0, usize::MAX, line))?.or(Vec::new())?,
            currency: fields.get("currency", stripped(0, 10))?.or(String::new())?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

/// The work order with its lines, both as this change leaves them.
async fn whole_order(change: &mut Change, id: &str) -> Result<WorkOrderResponse, Stop> {
    let mut order: WorkOrderResponse = row(change, ORDER, id).await?;
    order.items = sqlx::query_as(LINES).bind([id].as_slice()).fetch_all(change.db()).await.map_err(failed)?;
    Ok(order)
}

/// The sum of the lines, as `str()` of the amount writes it.
async fn sum_of_lines(change: &mut Change, id: &str) -> Result<String, Stop> {
    const SUM: &str = "SELECT COALESCE(sum(total), 0)::numeric(18, 2)::text FROM oe_service_work_order_item \
                       WHERE work_order_id = $1";
    Ok(sqlx::query_scalar(SUM).bind(id).fetch_one(change.db()).await?)
}

async fn create_order(ctx: Ctx, user: Principal, new: NewOrder, mut change: Change) -> Result<Written, Stop> {
    let Kind { project: Some(of), missing: unknown, .. } = TICKETS else {
        return Err(Stop::Forward("a ticket always hangs from a contract"));
    };
    guard(&ctx, &user, of, &new.ticket).await?;
    let found: Option<String> = sqlx::query_scalar("SELECT id FROM oe_service_ticket WHERE id = $1 FOR SHARE")
        .bind(&new.ticket)
        .fetch_optional(change.db())
        .await?;
    if found.is_none() {
        return Err(missing(unknown));
    }
    if ["billed", "cancelled"].contains(&new.status.as_str()) {
        let detail = format!(
            "A work order cannot be created in '{}' state. Allowed initial states: \
             ['completed', 'dispatched', 'in_progress', 'scheduled'].",
            new.status
        );
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, detail));
    }
    // One number after the other. One that Python gives at the same time fails on the unique index.
    sqlx::query("SELECT pg_advisory_xact_lock(hashtext('oe_service_work_order_number'))").execute(change.db()).await?;
    let number: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_service_work_order").fetch_one(change.db()).await?;
    let number = format!("WO-{:06}", number + 1);
    let order = new_id();
    sqlx::query(
        "INSERT INTO oe_service_work_order (id, created_at, updated_at, ticket_id, work_order_number, scheduled_for, \
         technician_id, status, debrief_summary, billed_amount, currency, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, '', 0, $7, $8::text::json FROM clock_timestamp() t",
    )
    .bind(&order)
    .bind(&new.ticket)
    .bind(&number)
    .bind(&new.scheduled)
    .bind(&new.technician)
    .bind(&new.status)
    .bind(&new.currency)
    .bind(object(new.metadata))
    .execute(change.db())
    .await?;
    for line in new.lines {
        sqlx::query(
            "INSERT INTO oe_service_work_order_item (id, created_at, updated_at, work_order_id, item_type, \
             description, quantity, unit, unit_rate, total, metadata) \
             SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6, $7::text::numeric, $8::text::numeric, \
             $9::text::json FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(&order)
        .bind(line.kind)
        .bind(line.description)
        .bind(Plain(line.quantity).to_string())
        .bind(line.unit)
        .bind(Plain(line.rate).to_string())
        .bind(Plain(line.total).to_string())
        .bind(object(line.metadata))
        .execute(change.db())
        .await?;
    }
    if new.status == "completed" {
        let (sum, now) = (sum_of_lines(&mut change, &order).await?, stamp(&mut change).await?);
        sqlx::query(
            "UPDATE oe_service_work_order SET billed_amount = $2::text::numeric, completed_at = $3, \
             updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(&order)
        .bind(sum)
        .bind(now)
        .execute(change.db())
        .await?;
    }
    let made = whole_order(&mut change, &order).await?;
    let data = json!({"work_order_id": order, "work_order_number": number, "ticket_id": new.ticket});
    let reply = Reply::json(&made)?.created();
    let events = vec![event("service.work_order.created", "work_order", &order, data)];
    Ok(change.done(reply, SILENT, Events::Send(events)))
}

struct Debrief {
    problem: String,
    cause: String,
    solution: String,
    category: Option<String>,
    follow_up: bool,
    metadata: Map<String, Value>,
}

fn debrief(value: &Value) -> Option<Debrief> {
    let fields = Fields::of(value)?;
    let words = |name: &str| fields.get(name, stripped(0, 10_000))?.or(String::new());
    let read = || -> Result<Debrief, Stop> {
        Ok(Debrief {
            problem: words("problem")?,
            cause: words("cause")?,
            solution: words("solution")?,
            category: fields.get("root_cause_category", stripped(0, 64))?.optional(),
            follow_up: fields.get("follow_up_required", flag)?.or(false)?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    };
    read().ok()
}

pub struct Completion {
    debrief: Debrief,
    signature: Option<String>,
}

impl Input for Completion {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            debrief: fields.get("debrief", debrief)?.required()?,
            signature: fields.get("customer_signature", text(0, 200_000))?.optional(),
        })
    }
}

async fn complete_order(ctx: Ctx, user: Principal, new: Completion, mut change: Change) -> Result<Written, Stop> {
    let order = locked(&ctx, &user, &mut change, ORDERS).await?;
    let from = state(&mut change, ORDER_STATE, &order).await?;
    may_move("work_order", &from, "completed", order_moves(&from))?;
    let (sum, now) = (sum_of_lines(&mut change, &order).await?, stamp(&mut change).await?);
    let summary: String = new.debrief.solution.chars().take(1000).collect();
    sqlx::query(
        "UPDATE oe_service_work_order SET status = 'completed', completed_at = $2, \
         billed_amount = $3::text::numeric, debrief_summary = COALESCE(NULLIF($4, ''), debrief_summary), \
         customer_signature = COALESCE($5, customer_signature), updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&order)
    .bind(now)
    .bind(&sum)
    .bind(summary)
    .bind(&new.signature)
    .execute(change.db())
    .await?;
    sqlx::query(
        "INSERT INTO oe_service_debrief (id, created_at, updated_at, work_order_id, problem, cause, solution, \
         root_cause_category, follow_up_required, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8::text::json FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(&order)
    .bind(&new.debrief.problem)
    .bind(&new.debrief.cause)
    .bind(&new.debrief.solution)
    .bind(&new.debrief.category)
    .bind(new.debrief.follow_up)
    .bind(object(new.debrief.metadata))
    .execute(change.db())
    .await?;
    let found = whole_order(&mut change, &order).await?;
    let data = json!({
        "work_order_id": order,
        "work_order_number": found.work_order_number,
        "billed_amount": sum,
        "currency": found.currency,
        "follow_up_required": new.debrief.follow_up,
    });
    let reply = Reply::json(&found)?;
    let events = vec![event("service.work_order.completed", "work_order", &order, data)];
    Ok(change.done(reply, SILENT, Events::Send(events)))
}

async fn bill_order(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let order = locked(&ctx, &user, &mut change, ORDERS).await?;
    let from = state(&mut change, ORDER_STATE, &order).await?;
    may_move("work_order", &from, "billed", order_moves(&from))?;
    let now = stamp(&mut change).await?;
    sqlx::query(
        "UPDATE oe_service_work_order SET status = 'billed', billed_at = $2, updated_at = clock_timestamp() \
         WHERE id = $1",
    )
    .bind(&order)
    .bind(now)
    .execute(change.db())
    .await?;
    let (contract, amount): (String, String) = sqlx::query_as(
        "SELECT k.contract_id, w.billed_amount::text FROM oe_service_work_order w \
         JOIN oe_service_ticket k ON k.id = w.ticket_id WHERE w.id = $1",
    )
    .bind(&order)
    .fetch_one(change.db())
    .await?;
    let found = whole_order(&mut change, &order).await?;
    let data = json!({
        "work_order_id": order,
        "work_order_number": found.work_order_number,
        "ticket_id": found.ticket_id.0,
        "contract_id": contract,
        "billed_amount": amount,
        "currency": found.currency,
    });
    let reply = Reply::json(&found)?;
    let events = vec![event("service.work_order.billed", "work_order", &order, data)];
    Ok(change.done(reply, SILENT, Events::Send(events)))
}

#[derive(sqlx::FromRow)]
struct Wanted {
    item_type: String,
    description: String,
    quantity: String,
    unit: String,
    unit_rate: String,
    metadata: String,
    work_order_number: String,
    currency: String,
    contract_id: String,
    project_id: Option<String>,
}

async fn request_purchase(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let item = ctx.id("item_id")?.to_owned();
    let order = locked(&ctx, &user, &mut change, ORDERS).await?;
    let found: Option<Wanted> = sqlx::query_as(
        "SELECT i.item_type, i.description, i.quantity::text AS quantity, i.unit, i.unit_rate::text AS unit_rate, \
         i.metadata::text AS metadata, w.work_order_number, w.currency, c.id AS contract_id, c.project_id \
         FROM oe_service_work_order_item i JOIN oe_service_work_order w ON w.id = i.work_order_id \
         JOIN oe_service_ticket k ON k.id = w.ticket_id JOIN oe_service_contract c ON c.id = k.contract_id \
         WHERE i.id = $1 AND w.id = $2",
    )
    .bind(&item)
    .bind(&order)
    .fetch_optional(change.db())
    .await?;
    let Some(found) = found else { return Err(missing("Work order item not found")) };
    if found.item_type != "material" {
        return Err(refused(StatusCode::BAD_REQUEST, "Procurement requests are only valid for material items"));
    }
    let mut metadata: Map<String, Value> = serde_json::from_str::<Value>(&found.metadata)
        .ok()
        .filter(stored::alike)
        .and_then(|value| value.as_object().cloned())
        .ok_or(Stop::Forward("stored metadata that Python may read otherwise"))?;
    metadata.insert("procurement_requested_at".to_owned(), Value::String(stamp(&mut change).await?));
    metadata.insert("procurement_requested_by".to_owned(), Value::String(user.id.clone()));
    sqlx::query(
        "UPDATE oe_service_work_order_item SET metadata = $2::text::json, updated_at = clock_timestamp() \
         WHERE id = $1",
    )
    .bind(&item)
    .bind(dumps(&Value::Object(metadata)))
    .execute(change.db())
    .await?;
    let data = json!({
        "work_order_id": order,
        "work_order_number": found.work_order_number,
        "item_id": item,
        "description": found.description,
        "quantity": found.quantity,
        "unit": found.unit,
        "unit_rate": found.unit_rate,
        "currency": found.currency,
        "project_id": found.project_id,
        "contract_id": found.contract_id,
        "requested_by": user.id,
    });
    let mut reply = Reply::json(&json!({"status": "queued", "item_id": item}))?;
    reply.status = StatusCode::ACCEPTED;
    let events = vec![event("service.work_order.material_requested", "work_order", &order, data)];
    Ok(change.done(reply, SILENT, Events::Send(events)))
}

// ── Recurring schedules ──

pub struct NewRecurring {
    name: String,
    rule: String,
    project: Option<String>,
    contract: Option<String>,
    template: Map<String, Value>,
    next: String,
    enabled: bool,
    metadata: Map<String, Value>,
}

impl Input for NewRecurring {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let next = fields.get("next_run_at", moment)?.optional();
        Ok(Self {
            name: fields.get("name", stripped(1, 200))?.required()?,
            rule: fields.get("rrule", rule)?.required()?,
            project: fields.get("project_id", id)?.optional(),
            contract: fields.get("contract_id", id)?.optional(),
            template: fields.get("template_ticket_data", record)?.or(Map::new())?,
            next: next.ok_or(Stop::Forward("a first run that follows from the recurrence rule"))?,
            enabled: fields.get("enabled", flag)?.or(true)?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_recurring(ctx: Ctx, user: Principal, new: NewRecurring, mut change: Change) -> Result<Written, Stop> {
    if let Some(project) = &new.project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let mut project = new.project;
    if let Some(contract) = &new.contract {
        guard(&ctx, &user, OF_CONTRACT, contract).await?;
        let found: Option<Option<String>> =
            sqlx::query_scalar("SELECT project_id FROM oe_service_contract WHERE id = $1 FOR SHARE")
                .bind(contract)
                .fetch_optional(change.db())
                .await?;
        let Some(of) = found else { return Err(missing(CONTRACTS.missing)) };
        project = project.or(of);
    }
    let schedule = new_id();
    sqlx::query(
        "INSERT INTO oe_service_recurring_schedule (id, created_at, updated_at, project_id, contract_id, name, rrule, \
         template_ticket_data, next_run_at, enabled, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::json, $7, $8, $9::text::json FROM clock_timestamp() t",
    )
    .bind(&schedule)
    .bind(project)
    .bind(&new.contract)
    .bind(&new.name)
    .bind(&new.rule)
    .bind(object(new.template.clone()))
    .bind(&new.next)
    .bind(new.enabled)
    .bind(object(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let made: RecurringScheduleResponse = row(&mut change, RECURRING, &schedule).await?;
    let data = json!({
        "schedule_id": schedule,
        "name": new.name,
        "rrule": new.rule,
        "next_run_at": new.next,
    });
    let reply = Reply::json(&made)?.ordered_as(&new.template)?.ordered_as(&new.metadata)?.created();
    let events = vec![event("service.recurring.created", "recurring_schedule", &schedule, data)];
    Ok(change.done(reply, SILENT, Events::Send(events)))
}
