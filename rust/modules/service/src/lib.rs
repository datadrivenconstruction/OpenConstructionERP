//! Service and maintenance: contracts, assets, tickets, work orders, schedules and checklists.
//!
//! Python reads every asset, ticket, work order and line of a contract along with it; here only
//! what the answer shows is read. Every paged order ends in the id.

use std::collections::HashMap;

use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop, ask,
    num::Num,
    projects,
    stored::{Id, failed},
    text::day,
};
use serde::Serialize;
use sqlx::{FromRow, postgres::PgRow};

mod events;
mod generated;
mod records;
mod write;

use generated::{
    AssetChecklistResponse, ListChecklists, ListSlas, RecurringScheduleResponse, SLADefinitionResponse,
    asset_checklist_response, recurring_schedule_response, sladefinition_response,
};
use records::{
    ServiceAssetResponse, ServiceContractResponse, ServiceScheduleResponse, ServiceTicketResponse,
    WorkOrderItemResponse, WorkOrderResponse, service_asset_response, service_contract_response,
    service_schedule_response, service_ticket_response, work_order_item_response, work_order_response,
};

const PERMISSION: Option<&str> = Some("service.read");

#[must_use]
pub fn module() -> Module {
    let checked =
        Access::NoProject { permission: PERMISSION, reason: "the handler checks the project of what is asked for" };
    let read = generated::declare(Module::new("service"))
        .get("list_contracts", "/api/v1/service/contracts/", checked, State::On, list_contracts)
        .get("get_contract", "/api/v1/service/contracts/{contract_id}", checked, State::On, get_contract)
        .get("contract_dashboard", "/api/v1/service/contracts/{contract_id}/dashboard", checked, State::On, dashboard)
        .get("list_assets", "/api/v1/service/assets/", checked, State::On, list_assets)
        .get("get_asset", "/api/v1/service/assets/{asset_id}", checked, State::On, get_asset)
        .get("list_tickets", "/api/v1/service/tickets/", checked, State::On, list_tickets)
        .get("get_ticket", "/api/v1/service/tickets/{ticket_id}", checked, State::On, get_ticket)
        .get("list_work_orders", "/api/v1/service/work-orders/", checked, State::On, list_work_orders)
        .get("get_work_order", "/api/v1/service/work-orders/{wo_id}", checked, State::On, get_work_order)
        .get("list_schedules", "/api/v1/service/schedules/", checked, State::On, list_schedules)
        .get("get_schedule", "/api/v1/service/schedules/{schedule_id}", checked, State::On, get_schedule)
        .get("list_recurring_schedules", "/api/v1/service/recurring-schedules/", checked, State::On, list_recurring);
    events::routes(write::routes(read))
}

/// The projects a list across projects covers: what the user may open and has not been archived.
/// `$1` is the user and `$2` whether they are an administrator.
macro_rules! open_projects {
    () => {
        "(SELECT j.id FROM oe_projects_project j WHERE j.status <> 'archived' AND ($2::bool OR j.owner_id = $1 \
         OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                      WHERE m.user_id = $1) \
         OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
            IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $1)))"
    };
}

/// One page of a list.
macro_rules! paged {
    ($rows:ident, $columns:ident, $from:expr, $order:literal, $limit:literal) => {
        const $rows: &str = concat!("SELECT ", $columns!(), "FROM ", $from, " ORDER BY ", $order, " LIMIT ", $limit);
    };
}

/// Count and page of one list, from the same source and conditions.
macro_rules! listed {
    ($count:ident, $rows:ident, $columns:ident, $from:expr, $order:literal, $limit:literal) => {
        const $count: &str = concat!("SELECT count(*) FROM ", $from);
        paged!($rows, $columns, $from, $order, $limit);
    };
}

// Contracts. A project in the question leaves the status filter out, as in Python.
paged!(
    OF_PROJECT,
    service_contract_response,
    "oe_service_contract t WHERE t.project_id = $1",
    "t.created_at DESC, t.id",
    "$2 OFFSET $3"
);
paged!(
    CONTRACTS,
    service_contract_response,
    concat!(
        "oe_service_contract t WHERE (t.project_id IS NULL OR t.project_id IN ",
        open_projects!(),
        ") AND ($3::text IS NULL OR t.customer_id = $3) AND ($4::text IS NULL OR t.status = $4)"
    ),
    "t.created_at DESC, t.id",
    "$5 OFFSET $6"
);
const CONTRACT: &str = concat!("SELECT ", service_contract_response!(), "FROM oe_service_contract t WHERE t.id = $1");

paged!(
    ASSETS,
    service_asset_response,
    "oe_service_asset t WHERE t.contract_id = $1 AND ($2::text IS NULL OR t.status = $2)",
    "t.created_at DESC, t.id",
    "$3 OFFSET $4"
);
const ASSET: &str = concat!("SELECT ", service_asset_response!(), "FROM oe_service_asset t WHERE t.id = $1");

listed!(
    TICKETS_OF_CONTRACT_COUNT,
    TICKETS_OF_CONTRACT,
    service_ticket_response,
    "oe_service_ticket t WHERE t.contract_id = $1 AND ($2::text IS NULL OR t.status = $2) \
     AND ($3::text IS NULL OR t.priority = $3)",
    "t.reported_at DESC, t.id",
    "$4 OFFSET $5"
);
listed!(
    TICKETS_OF_PROJECT_COUNT,
    TICKETS_OF_PROJECT,
    service_ticket_response,
    "oe_service_ticket t JOIN oe_service_contract c ON c.id = t.contract_id WHERE c.project_id = $1 \
     AND ($2::text IS NULL OR t.status = $2) AND ($3::text IS NULL OR t.priority = $3)",
    "t.reported_at DESC, t.id",
    "$4 OFFSET $5"
);
listed!(
    TICKETS_COUNT,
    TICKETS,
    service_ticket_response,
    concat!(
        "oe_service_ticket t JOIN oe_service_contract c ON c.id = t.contract_id \
         WHERE (c.project_id IS NULL OR c.project_id IN ",
        open_projects!(),
        ") AND ($3::text IS NULL OR t.status = $3) AND ($4::text IS NULL OR t.priority = $4)"
    ),
    "t.reported_at DESC, t.id",
    "$5 OFFSET $6"
);
const TICKET: &str = concat!("SELECT ", service_ticket_response!(), "FROM oe_service_ticket t WHERE t.id = $1");

listed!(
    ORDERS_OF_PROJECT_COUNT,
    ORDERS_OF_PROJECT,
    work_order_response,
    "oe_service_work_order t JOIN oe_service_ticket k ON k.id = t.ticket_id \
     JOIN oe_service_contract c ON c.id = k.contract_id WHERE c.project_id = $1 \
     AND ($2::text IS NULL OR t.status = $2) AND ($3::text IS NULL OR t.technician_id = $3)",
    "t.created_at DESC, t.id",
    "$4 OFFSET $5"
);
listed!(
    ORDERS_COUNT,
    ORDERS,
    work_order_response,
    concat!(
        "oe_service_work_order t JOIN oe_service_ticket k ON k.id = t.ticket_id \
         JOIN oe_service_contract c ON c.id = k.contract_id \
         WHERE (c.project_id IS NULL OR c.project_id IN ",
        open_projects!(),
        ") AND ($3::text IS NULL OR t.status = $3) AND ($4::text IS NULL OR t.technician_id = $4)"
    ),
    "t.created_at DESC, t.id",
    "$5 OFFSET $6"
);
const ORDER: &str = concat!("SELECT ", work_order_response!(), "FROM oe_service_work_order t WHERE t.id = $1");
/// The lines of the work orders of one page, in the order the database holds them, as in Python.
const LINES: &str = concat!(
    "SELECT ",
    work_order_item_response!(),
    "FROM oe_service_work_order_item t WHERE t.work_order_id = ANY($1) ORDER BY t.ctid"
);

const SCHEDULES: &str = concat!(
    "SELECT ",
    service_schedule_response!(),
    "FROM oe_service_schedule t WHERE t.asset_id = $1 ORDER BY t.next_due_date, t.ctid"
);
const SCHEDULE: &str = concat!("SELECT ", service_schedule_response!(), "FROM oe_service_schedule t WHERE t.id = $1");

paged!(
    RECURRING,
    recurring_schedule_response,
    "oe_service_recurring_schedule t WHERE t.project_id = $1 AND ($2::bool IS NULL OR t.enabled = $2)",
    "t.created_at DESC, t.id",
    "$3 OFFSET $4"
);
const ONE_RECURRING: &str =
    concat!("SELECT ", recurring_schedule_response!(), "FROM oe_service_recurring_schedule t WHERE t.id = $1");

const SLAS: &str = concat!(
    "SELECT ",
    sladefinition_response!(),
    "FROM oe_service_sla_definition t WHERE NOT $1 OR t.is_active ORDER BY t.name, t.id LIMIT $2 OFFSET $3"
);
const SLA: &str = concat!("SELECT ", sladefinition_response!(), "FROM oe_service_sla_definition t WHERE t.id = $1");
const CHECKLISTS: &str = concat!(
    "SELECT ",
    asset_checklist_response!(),
    "FROM oe_service_checklist t WHERE ($1::text IS NULL OR t.asset_type = $1) AND (NOT $2 OR t.is_active) \
     ORDER BY t.name, t.id LIMIT $3 OFFSET $4"
);
const CHECKLIST: &str = concat!("SELECT ", asset_checklist_response!(), "FROM oe_service_checklist t WHERE t.id = $1");

/// The project a record hangs from, if the record and its chain are there.
const PROJECT_OF_CONTRACT: &str = "SELECT project_id FROM oe_service_contract WHERE id = $1";
const PROJECT_OF_ASSET: &str = "SELECT c.project_id FROM oe_service_asset a \
    JOIN oe_service_contract c ON c.id = a.contract_id WHERE a.id = $1";
const PROJECT_OF_TICKET: &str = "SELECT c.project_id FROM oe_service_ticket k \
    JOIN oe_service_contract c ON c.id = k.contract_id WHERE k.id = $1";
const PROJECT_OF_ORDER: &str = "SELECT c.project_id FROM oe_service_work_order w \
    JOIN oe_service_ticket k ON k.id = w.ticket_id JOIN oe_service_contract c ON c.id = k.contract_id WHERE w.id = $1";
const PROJECT_OF_SCHEDULE: &str = "SELECT c.project_id FROM oe_service_schedule s \
    JOIN oe_service_asset a ON a.id = s.asset_id JOIN oe_service_contract c ON c.id = a.contract_id WHERE s.id = $1";

/// Let the user pass, or leave the refusal and its words to Python.
async fn may(ctx: &Ctx, user: &Principal, project: &str) -> Result<(), Stop> {
    projects::check(&ctx.pool, project, user, Rule::Shared)
        .await
        .map_err(|_| Stop::Forward("Python words this refusal"))
}

/// A record without a project is open to everybody with the permission. A record that is not
/// there passes as well: the handler finds that out.
async fn guard(ctx: &Ctx, user: &Principal, chain: &'static str, id: &str) -> Result<(), Stop> {
    let project: Option<Option<String>> = sqlx::query_scalar(chain).bind(id).fetch_optional(&ctx.pool).await?;
    match project.flatten() {
        Some(project) => may(ctx, user, &project).await,
        None => Ok(()),
    }
}

/// One record by its id, after the check of the project it hangs from.
async fn one<T>(ctx: &Ctx, sql: &'static str, id: &str) -> Result<T, Stop>
where
    T: Send + Unpin + for<'r> FromRow<'r, PgRow>,
{
    let row: Option<T> = sqlx::query_as(sql).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    row.ok_or(Stop::Forward("no such record, which Python says"))
}

#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

fn paging(ctx: &Ctx, default: i64, most: i64) -> Result<(i64, i64), Stop> {
    let limit = ask::whole(ctx, "limit", 1, most)?.unwrap_or(default);
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    Ok((limit, offset))
}

fn words<'a>(ctx: &'a Ctx, name: &str) -> Result<Option<&'a str>, Stop> {
    ask::text(ctx, name, 0, usize::MAX)
}

async fn list_contracts(ctx: Ctx, user: Principal) -> Outcome {
    let (customer, project) = (ask::id(&ctx, "customer_id")?, ask::id(&ctx, "project_id")?);
    let status = words(&ctx, "status")?;
    let (limit, offset) = paging(&ctx, 50, 200)?;
    let rows: Vec<ServiceContractResponse> = match (customer, project) {
        (Some(_), Some(_)) => return Err(Stop::Forward("two narrowings at once are left to Python")),
        (None, Some(project)) => {
            may(&ctx, &user, project).await?;
            sqlx::query_as(OF_PROJECT).bind(project).bind(limit).bind(offset).fetch_all(&ctx.pool).await
        }
        (customer, None) => {
            sqlx::query_as(CONTRACTS)
                .bind(&user.id)
                .bind(user.is_admin())
                .bind(customer)
                .bind(status)
                .bind(limit)
                .bind(offset)
                .fetch_all(&ctx.pool)
                .await
        }
    }
    .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_contract(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("contract_id")?;
    guard(&ctx, &user, PROJECT_OF_CONTRACT, id).await?;
    Reply::json(&one::<ServiceContractResponse>(&ctx, CONTRACT, id).await?)
}

async fn list_assets(ctx: Ctx, user: Principal) -> Outcome {
    let contract = ask::required(ask::id(&ctx, "contract_id")?)?;
    let status = words(&ctx, "status")?;
    let (limit, offset) = paging(&ctx, 100, 500)?;
    guard(&ctx, &user, PROJECT_OF_CONTRACT, contract).await?;
    let rows: Vec<ServiceAssetResponse> = sqlx::query_as(ASSETS)
        .bind(contract)
        .bind(status)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_asset(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("asset_id")?;
    guard(&ctx, &user, PROJECT_OF_ASSET, id).await?;
    Reply::json(&one::<ServiceAssetResponse>(&ctx, ASSET, id).await?)
}

async fn list_tickets(ctx: Ctx, user: Principal) -> Outcome {
    let (contract, project) = (ask::id(&ctx, "contract_id")?, ask::id(&ctx, "project_id")?);
    let (status, priority) = (words(&ctx, "status")?, words(&ctx, "priority")?);
    let (limit, offset) = paging(&ctx, 50, 200)?;
    if let Some(project) = project {
        may(&ctx, &user, project).await?;
    }
    let (total, items): (i64, Vec<ServiceTicketResponse>) = if let Some(of) = contract.or(project) {
        let (count, rows) = if contract.is_some() {
            guard(&ctx, &user, PROJECT_OF_CONTRACT, of).await?;
            (TICKETS_OF_CONTRACT_COUNT, TICKETS_OF_CONTRACT)
        } else {
            (TICKETS_OF_PROJECT_COUNT, TICKETS_OF_PROJECT)
        };
        let total = sqlx::query_scalar(count).bind(of).bind(status).bind(priority).fetch_one(&ctx.pool).await?;
        let items = sqlx::query_as(rows)
            .bind(of)
            .bind(status)
            .bind(priority)
            .bind(limit)
            .bind(offset)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
        (total, items)
    } else {
        let total = sqlx::query_scalar(TICKETS_COUNT)
            .bind(&user.id)
            .bind(user.is_admin())
            .bind(status)
            .bind(priority)
            .fetch_one(&ctx.pool)
            .await?;
        let items = sqlx::query_as(TICKETS)
            .bind(&user.id)
            .bind(user.is_admin())
            .bind(status)
            .bind(priority)
            .bind(limit)
            .bind(offset)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
        (total, items)
    };
    Reply::json(&Page { items, total, offset, limit })
}

async fn get_ticket(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("ticket_id")?;
    guard(&ctx, &user, PROJECT_OF_TICKET, id).await?;
    Reply::json(&one::<ServiceTicketResponse>(&ctx, TICKET, id).await?)
}

/// The lines of all the work orders of a page, in one query.
async fn with_lines(ctx: &Ctx, orders: &mut [WorkOrderResponse]) -> Result<(), Stop> {
    let ids: Vec<&str> = orders.iter().map(|order| order.id.0.as_str()).collect();
    if ids.is_empty() {
        return Ok(());
    }
    let lines: Vec<WorkOrderItemResponse> =
        sqlx::query_as(LINES).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut of: HashMap<String, Vec<WorkOrderItemResponse>> = HashMap::new();
    for line in lines {
        of.entry(line.work_order_id.0.clone()).or_default().push(line);
    }
    for order in orders {
        order.items = of.remove(&order.id.0).unwrap_or_default();
    }
    Ok(())
}

async fn list_work_orders(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?;
    let (status, technician) = (words(&ctx, "status")?, words(&ctx, "technician_id")?);
    let (limit, offset) = paging(&ctx, 50, 200)?;
    let (total, mut items): (i64, Vec<WorkOrderResponse>) = if let Some(project) = project {
        may(&ctx, &user, project).await?;
        let total = sqlx::query_scalar(ORDERS_OF_PROJECT_COUNT)
            .bind(project)
            .bind(status)
            .bind(technician)
            .fetch_one(&ctx.pool)
            .await?;
        let items = sqlx::query_as(ORDERS_OF_PROJECT)
            .bind(project)
            .bind(status)
            .bind(technician)
            .bind(limit)
            .bind(offset)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
        (total, items)
    } else {
        let total = sqlx::query_scalar(ORDERS_COUNT)
            .bind(&user.id)
            .bind(user.is_admin())
            .bind(status)
            .bind(technician)
            .fetch_one(&ctx.pool)
            .await?;
        let items = sqlx::query_as(ORDERS)
            .bind(&user.id)
            .bind(user.is_admin())
            .bind(status)
            .bind(technician)
            .bind(limit)
            .bind(offset)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
        (total, items)
    };
    with_lines(&ctx, &mut items).await?;
    Reply::json(&Page { items, total, offset, limit })
}

async fn get_work_order(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("wo_id")?;
    guard(&ctx, &user, PROJECT_OF_ORDER, id).await?;
    let mut order = [one::<WorkOrderResponse>(&ctx, ORDER, id).await?];
    with_lines(&ctx, &mut order).await?;
    let [order] = order;
    Reply::json(&order)
}

async fn list_schedules(ctx: Ctx, user: Principal) -> Outcome {
    let asset = ask::required(ask::id(&ctx, "asset_id")?)?;
    guard(&ctx, &user, PROJECT_OF_ASSET, asset).await?;
    let rows: Vec<ServiceScheduleResponse> =
        sqlx::query_as(SCHEDULES).bind(asset).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

async fn get_schedule(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("schedule_id")?;
    guard(&ctx, &user, PROJECT_OF_SCHEDULE, id).await?;
    Reply::json(&one::<ServiceScheduleResponse>(&ctx, SCHEDULE, id).await?)
}

async fn list_recurring(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?.ok_or(Stop::Forward("a list without a project is left to Python"))?;
    let enabled = ask::flag(&ctx, "enabled")?;
    let (limit, offset) = paging(&ctx, 100, 500)?;
    may(&ctx, &user, project).await?;
    let rows: Vec<RecurringScheduleResponse> = sqlx::query_as(RECURRING)
        .bind(project)
        .bind(enabled)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_recurring_schedule(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("schedule_id")?;
    let row: RecurringScheduleResponse = one(&ctx, ONE_RECURRING, id).await?;
    if let Some(project) = &row.project_id {
        may(&ctx, &user, &project.0).await?;
    }
    Reply::json(&row)
}

async fn list_slas(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListSlas::read(&ctx)?;
    let rows: Vec<SLADefinitionResponse> = sqlx::query_as(SLAS)
        .bind(asked.active_only)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_sla(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&one::<SLADefinitionResponse>(&ctx, SLA, ctx.id("sla_id")?).await?)
}

async fn list_checklists(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListChecklists::read(&ctx)?;
    let rows: Vec<AssetChecklistResponse> = sqlx::query_as(CHECKLISTS)
        .bind(asked.asset_type)
        .bind(asked.active_only)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_checklist(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&one::<AssetChecklistResponse>(&ctx, CHECKLIST, ctx.id("checklist_id")?).await?)
}

/// The counts of one contract. A time is compared as Python writes it, in UTC.
const COUNTS: &str = "\
    WITH k AS (SELECT id, status, sla_due_at FROM oe_service_ticket WHERE contract_id = $1), \
    w AS (SELECT w.status, w.completed_at, w.billed_amount FROM oe_service_work_order w JOIN k ON k.id = w.ticket_id), \
    d AS (SELECT now() AT TIME ZONE 'UTC' AS now), \
    done AS (SELECT w.billed_amount FROM w, d WHERE w.status IN ('completed', 'billed') \
             AND w.completed_at >= to_char(d.now - interval '30 days', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')) \
    SELECT \
      (SELECT count(*) FROM k WHERE status IN ('new', 'assigned', 'in_progress')) AS open_tickets, \
      (SELECT count(*) FROM k WHERE status = 'in_progress') AS in_progress_tickets, \
      (SELECT count(*) FROM k, d WHERE k.status IN ('new', 'assigned', 'in_progress') \
          AND k.sla_due_at < to_char(d.now, 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')) AS sla_breaches, \
      (SELECT count(*) FROM w WHERE status IN ('scheduled', 'dispatched', 'in_progress')) AS scheduled_work_orders, \
      (SELECT count(*) FROM done) AS completed, \
      (SELECT round(COALESCE(sum(billed_amount), 0), 2) FROM done) AS billed, \
      (SELECT count(*) FROM oe_service_schedule s JOIN oe_service_asset a ON a.id = s.asset_id, d \
        WHERE a.contract_id = $1 AND s.is_active \
          AND s.next_due_date <= to_char(d.now + interval '30 days', 'YYYY-MM-DD')) AS upcoming";

#[derive(FromRow)]
struct Counts {
    open_tickets: i64,
    in_progress_tickets: i64,
    sla_breaches: i64,
    scheduled_work_orders: i64,
    completed: i64,
    billed: Money,
    upcoming: i64,
}

#[derive(Serialize)]
struct Dashboard {
    contract_id: Id,
    contract_number: String,
    customer_id: Id,
    status: String,
    open_tickets: i64,
    in_progress_tickets: i64,
    sla_breaches: i64,
    scheduled_work_orders: i64,
    completed_work_orders_30d: i64,
    billed_amount_total: Money,
    monthly_revenue: Num,
    currency: String,
    upcoming_ppm_30d: i64,
}

/// The value of the contract shared over the months of its period, at least one.
fn monthly(value: &str, start: &str, end: &str) -> Result<Num, Stop> {
    let unsure = || Stop::Forward("a value or a period that Python reads its own way");
    let value = Num::read(value)?.ok_or_else(unsure)?;
    if !value.is_positive() {
        return Ok(Num::ZERO);
    }
    let start = day(start).ok_or_else(unsure)?;
    let end = day(end).ok_or_else(unsure)?;
    let months = i64::from(end.year() - start.year()) * 12 + i64::from(u8::from(end.month()))
        - i64::from(u8::from(start.month()));
    value.over(Num::new(u128::from(months.max(1).unsigned_abs()), 0))?.round_even(2)
}

async fn dashboard(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("contract_id")?;
    guard(&ctx, &user, PROJECT_OF_CONTRACT, id).await?;
    let contract: ServiceContractResponse = one(&ctx, CONTRACT, id).await?;
    let counts: Counts = sqlx::query_as(COUNTS).bind(id).fetch_one(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Dashboard {
        monthly_revenue: monthly(&contract.value.0.to_string(), &contract.period_start, &contract.period_end)?,
        contract_id: contract.id,
        contract_number: contract.contract_number,
        customer_id: contract.customer_id,
        status: contract.status,
        open_tickets: counts.open_tickets,
        in_progress_tickets: counts.in_progress_tickets,
        sla_breaches: counts.sla_breaches,
        scheduled_work_orders: counts.scheduled_work_orders,
        completed_work_orders_30d: counts.completed,
        billed_amount_total: counts.billed,
        currency: contract.currency,
        upcoming_ppm_30d: counts.upcoming,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn revenue_by_month() {
        for (value, start, end, month) in [
            ("1200.00", "2026-01-01", "2027-01-01", "100.00"),
            ("100.00", "2026-01-01", "2026-04-01", "33.33"),
            ("0.25", "2026-01-01", "2026-03-01", "0.12"),
            ("5.00", "2026-05-01", "2026-01-01", "5.00"),
            ("0.00", "not a day", "", "0"),
        ] {
            assert_eq!(monthly(value, start, end).unwrap().to_string(), month, "{value}");
        }
        assert!(monthly("1.00", "2026-01", "2026-02").is_err());
    }
}
