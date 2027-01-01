//! What changes the register without a word to other modules; `events.rs` has the changes they hear of.
//!
//! Python writes every field that was sent, also with the value it has, and `updated_at` with it.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written,
    body::{decimal, flag, id, list, one_of, record, stripped, whole},
    json::dumps,
    new_id,
    num::Num,
    projects,
    stored::{self, failed},
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::{FromRow, postgres::PgRow};

use crate::{
    ASSET, CONTRACT, ORDER, TICKET,
    generated::{
        AssetChecklistResponse, RecurringScheduleResponse, SLADefinitionResponse, asset_checklist_response,
        recurring_schedule_response, sladefinition_response,
    },
    records::{
        ServiceAssetResponse, ServiceContractResponse, ServiceScheduleResponse, ServiceTicketResponse,
        WorkOrderResponse, service_schedule_response,
    },
    with_lines,
};

pub(crate) const CREATE: &str = "service.create";
pub(crate) const UPDATE: &str = "service.update";
const DELETE: &str = "service.delete";

const SCHEDULE: &str = concat!("SELECT ", service_schedule_response!(), "FROM oe_service_schedule t WHERE t.id = $1");
pub(crate) const RECURRING: &str =
    concat!("SELECT ", recurring_schedule_response!(), "FROM oe_service_recurring_schedule t WHERE t.id = $1");
const SLA: &str = concat!("SELECT ", sladefinition_response!(), "FROM oe_service_sla_definition t WHERE t.id = $1");
const CHECKLIST: &str = concat!("SELECT ", asset_checklist_response!(), "FROM oe_service_checklist t WHERE t.id = $1");

/// A record that is changed or removed: its table, its parameter, its refusal when it is not there
/// and the statement that says which project it belongs to.
#[derive(Clone, Copy)]
pub(crate) struct Kind {
    table: &'static str,
    param: &'static str,
    pub(crate) missing: &'static str,
    lock: &'static str,
    pub(crate) project: Option<&'static str>,
}

macro_rules! kind {
    ($table:literal, $param:literal, $missing:literal, $project:expr) => {
        Kind {
            table: $table,
            param: $param,
            missing: $missing,
            lock: concat!("SELECT id FROM ", $table, " WHERE id = $1 FOR UPDATE"),
            project: $project,
        }
    };
}

pub(crate) const OF_CONTRACT: &str = "SELECT project_id FROM oe_service_contract WHERE id = $1";
const OF_ASSET: &str = "SELECT c.project_id FROM oe_service_asset a \
    JOIN oe_service_contract c ON c.id = a.contract_id WHERE a.id = $1";

pub(crate) const CONTRACTS: Kind =
    kind!("oe_service_contract", "contract_id", "Service contract not found", Some(OF_CONTRACT));
const ASSETS: Kind = kind!("oe_service_asset", "asset_id", "Service asset not found", Some(OF_ASSET));
pub(crate) const TICKETS: Kind = kind!(
    "oe_service_ticket",
    "ticket_id",
    "Service ticket not found",
    Some(
        "SELECT c.project_id FROM oe_service_ticket k JOIN oe_service_contract c ON c.id = k.contract_id \
         WHERE k.id = $1"
    )
);
pub(crate) const ORDERS: Kind = kind!(
    "oe_service_work_order",
    "wo_id",
    "Work order not found",
    Some(
        "SELECT c.project_id FROM oe_service_work_order w JOIN oe_service_ticket k ON k.id = w.ticket_id \
         JOIN oe_service_contract c ON c.id = k.contract_id WHERE w.id = $1"
    )
);
const SCHEDULES: Kind = kind!(
    "oe_service_schedule",
    "schedule_id",
    "Service schedule not found",
    Some(
        "SELECT c.project_id FROM oe_service_schedule s JOIN oe_service_asset a ON a.id = s.asset_id \
         JOIN oe_service_contract c ON c.id = a.contract_id WHERE s.id = $1"
    )
);
const RECURRINGS: Kind = kind!(
    "oe_service_recurring_schedule",
    "schedule_id",
    "Recurring schedule not found",
    Some("SELECT project_id FROM oe_service_recurring_schedule WHERE id = $1")
);
const SLAS: Kind = kind!("oe_service_sla_definition", "sla_id", "SLA definition not found", None);
const CHECKLISTS: Kind = kind!("oe_service_checklist", "checklist_id", "Checklist not found", None);

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    let free = |permission| Access::NoProject { permission: Some(permission), reason: "the list has no project" };
    let make = Access::Permission(CREATE);
    let contract = "/api/v1/service/contracts/{contract_id}";
    let asset = "/api/v1/service/assets/{asset_id}";
    let ticket = "/api/v1/service/tickets/{ticket_id}";
    let order = "/api/v1/service/work-orders/{wo_id}";
    let schedule = "/api/v1/service/schedules/{schedule_id}";
    let recurring = "/api/v1/service/recurring-schedules/{schedule_id}";
    let sla = "/api/v1/service/sla-definitions/{sla_id}";
    let checklist = "/api/v1/service/checklists/{checklist_id}";
    module
        .write_body("update_contract", Method::PATCH, contract, of(UPDATE), State::On, update_contract)
        .write("delete_contract", Method::DELETE, contract, of(DELETE), State::On, delete_contract)
        .write_body("create_asset", Method::POST, "/api/v1/service/assets/", of(CREATE), State::On, create_asset)
        .write_body("update_asset", Method::PATCH, asset, of(UPDATE), State::On, update_asset)
        .write("delete_asset", Method::DELETE, asset, of(DELETE), State::On, delete_asset)
        .write_body("update_ticket", Method::PATCH, ticket, of(UPDATE), State::On, update_ticket)
        .write("delete_ticket", Method::DELETE, ticket, of(DELETE), State::On, delete_ticket)
        .write_body("update_work_order", Method::PATCH, order, of(UPDATE), State::On, update_order)
        .write("delete_work_order", Method::DELETE, order, of(DELETE), State::On, delete_order)
        .write_body(
            "create_schedule",
            Method::POST,
            "/api/v1/service/schedules/",
            of(CREATE),
            State::On,
            create_schedule,
        )
        .write_body("update_schedule", Method::PATCH, schedule, of(UPDATE), State::On, update_schedule)
        .write("delete_schedule", Method::DELETE, schedule, of(DELETE), State::On, delete_schedule)
        .write_body("update_recurring_schedule", Method::PATCH, recurring, of(UPDATE), State::On, update_recurring)
        .write("delete_recurring_schedule", Method::DELETE, recurring, of(DELETE), State::On, delete_recurring)
        .write_body("create_sla", Method::POST, "/api/v1/service/sla-definitions/", make, State::On, create_sla)
        .write_body("update_sla", Method::PATCH, sla, free(UPDATE), State::On, update_sla)
        .write("delete_sla", Method::DELETE, sla, free(DELETE), State::On, delete_sla)
        .write_body("create_checklist", Method::POST, "/api/v1/service/checklists/", make, State::On, create_checklist)
        .write_body("update_checklist", Method::PATCH, checklist, free(UPDATE), State::On, update_checklist)
        .write("delete_checklist", Method::DELETE, checklist, free(DELETE), State::On, delete_checklist)
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("the register keeps no history");
    Ok(change.done(reply, history, Events::Silent("nor does this change publish an event")))
}

pub(crate) fn missing(what: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, what).into()
}

/// May the user change what belongs to the project this statement finds? A record without a project
/// is open to everybody with the permission, and one that is not there is refused by its own lock.
pub(crate) async fn guard(ctx: &Ctx, user: &Principal, of: &'static str, id: &str) -> Result<(), Stop> {
    let project: Option<Option<String>> = sqlx::query_scalar(of).bind(id).fetch_optional(&ctx.pool).await?;
    match project.flatten() {
        Some(project) => projects::check(&ctx.pool, &project, user, Rule::Shared).await,
        None => Ok(()),
    }
}

/// The record in the path, locked until the change is done, if the user may change it.
pub(crate) async fn locked(ctx: &Ctx, user: &Principal, change: &mut Change, kind: Kind) -> Result<String, Stop> {
    let id = ctx.id(kind.param)?;
    if let Some(of) = kind.project {
        guard(ctx, user, of, id).await?;
    }
    let found: Option<String> = sqlx::query_scalar(kind.lock).bind(id).fetch_optional(change.db()).await?;
    found.ok_or_else(|| missing(kind.missing))
}

/// Children go with the record through the foreign keys, which is what Python's cascade leaves.
async fn remove(ctx: Ctx, user: Principal, mut change: Change, kind: Kind) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, kind).await?;
    drop_row(change, kind, &id).await
}

async fn drop_row(mut change: Change, kind: Kind, id: &str) -> Result<Written, Stop> {
    let sql = format!("DELETE FROM {} WHERE id = $1", kind.table);
    sqlx::query(sqlx::AssertSqlSafe(sql)).bind(id).execute(change.db()).await?;
    done(change, Reply::nothing())
}

async fn delete_contract(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, CONTRACTS).await?;
    // The assets go first in Python, so a deleted ticket no longer names one.
    sqlx::query(
        "UPDATE oe_service_ticket SET asset_id = NULL WHERE contract_id = $1 \
         AND asset_id IN (SELECT id FROM oe_service_asset WHERE contract_id = $1)",
    )
    .bind(&id)
    .execute(change.db())
    .await?;
    drop_row(change, CONTRACTS, &id).await
}

async fn delete_asset(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    remove(ctx, user, change, ASSETS).await
}

async fn delete_ticket(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    remove(ctx, user, change, TICKETS).await
}

async fn delete_order(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    remove(ctx, user, change, ORDERS).await
}

async fn delete_schedule(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    remove(ctx, user, change, SCHEDULES).await
}

async fn delete_recurring(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    remove(ctx, user, change, RECURRINGS).await
}

async fn delete_sla(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    remove(ctx, user, change, SLAS).await
}

async fn delete_checklist(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    remove(ctx, user, change, CHECKLISTS).await
}

/// A value of a column that a change writes.
enum Cell {
    Text(Option<String>),
    Number(Option<Num>),
    Whole(Option<i64>),
    Flag(Option<bool>),
    Json(String),
}

/// The columns of a change, those that were sent.
#[derive(Default)]
struct Sets {
    cells: Vec<(&'static str, Cell)>,
    /// Keys to lay over the stored metadata.
    metadata: Option<Map<String, Value>>,
}

impl Sets {
    /// `null` says whether the column takes one; where it does not, Python fails in its own way.
    fn add<'a, T>(
        &mut self,
        fields: &Fields<'a>,
        name: &'static str,
        read: impl FnOnce(&'a Value) -> Option<T>,
        cell: fn(Option<T>) -> Cell,
        null: bool,
    ) -> Result<(), Stop> {
        match fields.get(name, read)?.sent() {
            Some(None) if !null => return Err(Stop::Forward("a null for a column that takes none")),
            Some(value) => self.cells.push((name, cell(value))),
            None => {}
        }
        Ok(())
    }

    fn merged(&mut self, fields: &Fields) -> Result<(), Stop> {
        match fields.get("metadata", record)?.sent() {
            Some(None) => return Err(Stop::Forward("a null for a column that takes none")),
            sent => self.metadata = sent.flatten(),
        }
        Ok(())
    }

    fn sent(&self, name: &str) -> Option<&str> {
        self.cells.iter().find_map(|(column, cell)| match cell {
            Cell::Text(value) if *column == name => value.as_deref(),
            _ => None,
        })
    }

    async fn run(self, table: &'static str, id: &str, change: &mut Change) -> Result<(), Stop> {
        let mut cells = self.cells;
        if let Some(sent) = self.metadata {
            let sql = format!("SELECT metadata::text FROM {table} WHERE id = $1");
            let text: String = sqlx::query_scalar(sqlx::AssertSqlSafe(sql)).bind(id).fetch_one(change.db()).await?;
            let mut metadata: Map<String, Value> = serde_json::from_str::<Value>(&text)
                .ok()
                .filter(stored::alike)
                .and_then(|value| value.as_object().cloned())
                .ok_or(Stop::Forward("stored metadata that Python may read otherwise"))?;
            metadata.extend(sent);
            cells.push(("metadata", Cell::Json(dumps(&Value::Object(metadata)))));
        }
        let mut update = Update::new(table);
        for (column, cell) in cells {
            match cell {
                Cell::Text(value) => update.put(column, value, ""),
                Cell::Number(value) => update.put(column, value.map(|number| number.to_string()), "::text::numeric"),
                Cell::Whole(value) => update.put(column, value, ""),
                Cell::Flag(value) => update.put(column, value, ""),
                Cell::Json(value) => update.put(column, value, "::text::json"),
            }
        }
        update.run(id, change.db()).await?;
        Ok(())
    }
}

/// The row as the database holds it now.
pub(crate) async fn row<T>(change: &mut Change, sql: &'static str, id: &str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    sqlx::query_as(sql).bind(id).fetch_one(change.db()).await.map_err(failed)
}

async fn shown<T>(mut change: Change, sql: &'static str, id: &str) -> Result<Written, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Serialize + Send + Unpin,
{
    let found: T = row(&mut change, sql, id).await?;
    let reply = Reply::json(&found)?;
    done(change, reply)
}

/// The shape `\d{4}-\d{2}-\d{2}`, where "0" stands for a digit.
fn shaped(text: &[u8], shape: &str) -> bool {
    text.len() == shape.len()
        && text.iter().zip(shape.bytes()).all(|(&b, want)| if want == b'0' { b.is_ascii_digit() } else { b == want })
}

/// Python does not ask whether the day exists.
fn day(value: &Value) -> Option<String> {
    stripped(10, 10)(value).filter(|text| shaped(text.as_bytes(), "0000-00-00"))
}

/// The pattern of a moment in the schemas of this module.
pub(crate) fn moment(value: &Value) -> Option<String> {
    stripped(16, 40)(value).filter(|text| is_moment(text.as_bytes()))
}

pub(crate) fn is_moment(text: &[u8]) -> bool {
    let Some((head, mut rest)) = text.split_at_checked(16) else { return false };
    let mut head = head.to_vec();
    if head[10] == b' ' {
        head[10] = b'T';
    }
    if !shaped(&head, "0000-00-00T00:00") {
        return false;
    }
    if let Some((seconds, after)) = rest.split_at_checked(3)
        && shaped(seconds, ":00")
    {
        rest = after;
        if let Some(fraction) = rest.strip_prefix(b".") {
            let digits = fraction.iter().take_while(|b| b.is_ascii_digit()).count();
            if digits == 0 {
                return false;
            }
            rest = &fraction[digits..];
        }
    }
    match rest {
        [] | [b'Z'] => true,
        [b'+' | b'-', zone @ ..] => shaped(zone, "0000") || shaped(zone, "00:00"),
        _ => false,
    }
}

/// The pattern of a recurrence rule.
pub(crate) fn rule(value: &Value) -> Option<String> {
    stripped(3, 200)(value).filter(|text| {
        text.starts_with(|c: char| c.is_ascii_uppercase())
            && text.bytes().all(|b| b.is_ascii_uppercase() || b.is_ascii_digit() || b"=;,+-:/ ".contains(&b))
    })
}

fn amount(value: &Value) -> Option<Num> {
    decimal(18, 2)(value).filter(|amount| !amount.is_negative())
}

fn minutes(value: &Value) -> Option<i64> {
    whole(1, i64::from(i32::MAX))(value)
}

pub(crate) fn object(map: Map<String, Value>) -> String {
    dumps(&Value::Object(map))
}

fn objects(items: Vec<Map<String, Value>>) -> String {
    dumps(&Value::Array(items.into_iter().map(Value::Object).collect()))
}

fn listed_items(value: &Value) -> Option<String> {
    list(0, usize::MAX, record)(value).map(objects)
}

fn json_object(value: Option<Map<String, Value>>) -> Cell {
    Cell::Json(object(value.unwrap_or_default()))
}

const CONTRACT_STATUS: [&str; 4] = ["draft", "active", "expired", "terminated"];
const ASSET_STATUS: [&str; 3] = ["active", "decommissioned", "maintenance"];
pub(crate) const ORDER_STATUS: [&str; 6] =
    ["scheduled", "dispatched", "in_progress", "completed", "billed", "cancelled"];
const FREQUENCY: [&str; 5] = ["weekly", "monthly", "quarterly", "semiannual", "annual"];

/// The states a contract may move to, in the order Python names them.
fn contract_moves(from: &str) -> &'static [&'static str] {
    match from {
        "draft" | "expired" => &["active", "terminated"],
        "active" => &["expired", "terminated"],
        _ => &[],
    }
}

pub(crate) fn order_moves(from: &str) -> &'static [&'static str] {
    match from {
        "scheduled" => &["cancelled", "dispatched"],
        "dispatched" => &["cancelled", "in_progress"],
        "in_progress" => &["cancelled", "completed"],
        "completed" => &["billed", "verified"],
        "verified" => &["billed", "closed"],
        "billed" => &["closed"],
        "cancelled" => &["scheduled"],
        _ => &[],
    }
}

pub(crate) fn may_move(machine: &str, from: &str, to: &str, allowed: &[&str]) -> Result<(), Stop> {
    if from == to || allowed.contains(&to) {
        return Ok(());
    }
    let named =
        if allowed.is_empty() { "none (terminal state)".to_owned() } else { format!("['{}']", allowed.join("', '")) };
    let detail = format!("Invalid {machine} transition: '{from}' \u{2192} '{to}'. Allowed: {named}");
    Err(Refusal::new(StatusCode::CONFLICT, detail).into())
}

pub struct ContractSets {
    /// The project the contract is moved to, which has to be the user's as well.
    project: Option<String>,
    sets: Sets,
}

impl Input for ContractSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        let project = fields.get("project_id", id)?.sent().flatten();
        sets.add(fields, "project_id", id, Cell::Text, true)?;
        sets.add(fields, "title", stripped(0, 255), Cell::Text, false)?;
        sets.add(fields, "description", stripped(0, 10_000), Cell::Text, false)?;
        sets.add(fields, "period_start", day, Cell::Text, false)?;
        sets.add(fields, "period_end", day, Cell::Text, false)?;
        sets.add(fields, "sla_definition_id", id, Cell::Text, true)?;
        sets.add(fields, "sla_tier", stripped(0, 50), Cell::Text, false)?;
        sets.add(fields, "status", one_of(&CONTRACT_STATUS), Cell::Text, false)?;
        sets.add(fields, "value", amount, Cell::Number, false)?;
        sets.add(fields, "currency", stripped(0, 10), Cell::Text, false)?;
        sets.add(fields, "auto_renew", flag, Cell::Flag, false)?;
        sets.merged(fields)?;
        Ok(Self { project, sets })
    }
}

async fn update_contract(ctx: Ctx, user: Principal, new: ContractSets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("contract_id")?;
    guard(&ctx, &user, OF_CONTRACT, id).await?;
    if let Some(project) = &new.project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let id = locked(&ctx, &user, &mut change, CONTRACTS).await?;
    let (status, start, end): (String, String, String) =
        sqlx::query_as("SELECT status, period_start, period_end FROM oe_service_contract WHERE id = $1")
            .bind(&id)
            .fetch_one(change.db())
            .await?;
    if let Some(to) = new.sets.sent("status") {
        may_move("contract", &status, to, contract_moves(&status))?;
    }
    let (from, until) = (new.sets.sent("period_start"), new.sets.sent("period_end"));
    if (from.is_some() || until.is_some()) && until.unwrap_or(&end) < from.unwrap_or(&start) {
        let detail = "period_end must be on or after period_start.";
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    }
    new.sets.run("oe_service_contract", &id, &mut change).await?;
    shown::<ServiceContractResponse>(change, CONTRACT, &id).await
}

pub struct NewAsset {
    contract: String,
    tag: Option<String>,
    kind: String,
    name: String,
    location: Option<String>,
    manufacturer: Option<String>,
    model: Option<String>,
    serial: Option<String>,
    installed: Option<String>,
    warranty: Option<String>,
    status: String,
    metadata: Map<String, Value>,
}

impl Input for NewAsset {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            contract: fields.get("contract_id", id)?.required()?,
            tag: fields.get("asset_tag", stripped(0, 64))?.optional(),
            kind: fields.get("asset_type", stripped(1, 64))?.required()?,
            name: fields.get("name", stripped(0, 255))?.or(String::new())?,
            location: fields.get("location", stripped(0, 500))?.optional(),
            manufacturer: fields.get("manufacturer", stripped(0, 255))?.optional(),
            model: fields.get("model", stripped(0, 255))?.optional(),
            serial: fields.get("serial", stripped(0, 255))?.optional(),
            installed: fields.get("install_date", day)?.optional(),
            warranty: fields.get("warranty_until", day)?.optional(),
            status: fields.get("status", one_of(&ASSET_STATUS))?.or("active".to_owned())?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_asset(ctx: Ctx, user: Principal, new: NewAsset, mut change: Change) -> Result<Written, Stop> {
    guard(&ctx, &user, OF_CONTRACT, &new.contract).await?;
    let found: Option<String> = sqlx::query_scalar("SELECT id FROM oe_service_contract WHERE id = $1 FOR SHARE")
        .bind(&new.contract)
        .fetch_optional(change.db())
        .await?;
    if found.is_none() {
        return Err(missing(CONTRACTS.missing));
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_service_asset (id, created_at, updated_at, contract_id, asset_tag, asset_type, name, \
         location, manufacturer, model, serial, install_date, warranty_until, status, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.contract)
    .bind(&new.tag)
    .bind(&new.kind)
    .bind(&new.name)
    .bind(&new.location)
    .bind(&new.manufacturer)
    .bind(&new.model)
    .bind(&new.serial)
    .bind(&new.installed)
    .bind(&new.warranty)
    .bind(&new.status)
    .bind(object(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let found: ServiceAssetResponse = row(&mut change, ASSET, &id).await?;
    let reply = Reply::json(&found)?.ordered_as(&new.metadata)?.created();
    done(change, reply)
}

pub struct AssetSets(Sets);

impl Input for AssetSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.add(fields, "asset_tag", stripped(0, 64), Cell::Text, true)?;
        sets.add(fields, "asset_type", stripped(0, 64), Cell::Text, false)?;
        sets.add(fields, "name", stripped(0, 255), Cell::Text, false)?;
        sets.add(fields, "location", stripped(0, 500), Cell::Text, true)?;
        sets.add(fields, "manufacturer", stripped(0, 255), Cell::Text, true)?;
        sets.add(fields, "model", stripped(0, 255), Cell::Text, true)?;
        sets.add(fields, "serial", stripped(0, 255), Cell::Text, true)?;
        sets.add(fields, "install_date", day, Cell::Text, true)?;
        sets.add(fields, "warranty_until", day, Cell::Text, true)?;
        sets.add(fields, "status", one_of(&ASSET_STATUS), Cell::Text, false)?;
        sets.merged(fields)?;
        Ok(Self(sets))
    }
}

async fn update_asset(ctx: Ctx, user: Principal, new: AssetSets, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, ASSETS).await?;
    new.0.run("oe_service_asset", &id, &mut change).await?;
    shown::<ServiceAssetResponse>(change, ASSET, &id).await
}

pub(crate) const PRIORITY: [&str; 4] = ["low", "med", "high", "critical"];
/// `awaiting_customer` is a state a ticket can be in, and the schema does not take it from a change.
const TICKET_STATUS: [&str; 6] = ["new", "assigned", "in_progress", "resolved", "closed", "cancelled"];
/// What needs `service.dispatch` among the fields a change takes, sorted.
const DISPATCH_ONLY: [&str; 2] = ["assigned_to", "sla_due_at"];

pub(crate) fn ticket_moves(from: &str) -> &'static [&'static str] {
    match from {
        "new" => &["assigned", "cancelled", "in_progress"],
        "assigned" => &["awaiting_customer", "cancelled", "in_progress", "new"],
        "in_progress" => &["awaiting_customer", "cancelled", "resolved"],
        "awaiting_customer" => &["cancelled", "in_progress"],
        "resolved" => &["closed", "in_progress"],
        "closed" => &["in_progress"],
        _ => &[],
    }
}

pub struct TicketSets {
    asset: Option<String>,
    sets: Sets,
}

impl Input for TicketSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        let asset = fields.get("asset_id", id)?.sent().flatten();
        sets.add(fields, "asset_id", id, Cell::Text, true)?;
        sets.add(fields, "title", stripped(0, 500), Cell::Text, false)?;
        sets.add(fields, "description", stripped(0, 10_000), Cell::Text, false)?;
        sets.add(fields, "priority", one_of(&PRIORITY), Cell::Text, false)?;
        sets.add(fields, "status", one_of(&TICKET_STATUS), Cell::Text, false)?;
        sets.add(fields, "assigned_to", stripped(0, 36), Cell::Text, true)?;
        sets.add(fields, "sla_due_at", moment, Cell::Text, true)?;
        sets.merged(fields)?;
        Ok(Self { asset, sets })
    }
}

async fn update_ticket(ctx: Ctx, user: Principal, new: TicketSets, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, TICKETS).await?;
    let mut sets = new.sets;
    // A field sent as `null` clears the column, so it counts as much as one with a value.
    let guarded: Vec<&str> =
        DISPATCH_ONLY.into_iter().filter(|name| sets.cells.iter().any(|(column, _)| column == name)).collect();
    if !guarded.is_empty() && !ctx.holds(&user, "service.dispatch")? {
        let detail =
            format!("Missing permission: service.dispatch (required to mutate ['{}'] via PATCH)", guarded.join("', '"));
        return Err(Refusal::new(StatusCode::FORBIDDEN, detail).into());
    }
    if let Some(asset) = &new.asset {
        let fits: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_service_asset a \
             JOIN oe_service_ticket k ON k.contract_id = a.contract_id WHERE a.id = $1 AND k.id = $2)",
        )
        .bind(asset)
        .bind(&id)
        .fetch_one(change.db())
        .await?;
        if !fits {
            let detail = "asset_id does not belong to this ticket's contract";
            return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
        }
    }
    if let Some(to) = sets.sent("status").map(str::to_owned) {
        let (from, resolved, closed): (String, Option<String>, Option<String>) =
            sqlx::query_as("SELECT status, resolved_at, closed_at FROM oe_service_ticket WHERE id = $1")
                .bind(&id)
                .fetch_one(change.db())
                .await?;
        may_move("ticket", &from, &to, ticket_moves(&from))?;
        let stamped = match to.as_str() {
            "resolved" if from != to && resolved.is_none() => Some("resolved_at"),
            "closed" if from != to && closed.is_none() => Some("closed_at"),
            _ => None,
        };
        if let Some(column) = stamped {
            let now = change.now().await?.replace('Z', "+00:00");
            sets.cells.push((column, Cell::Text(Some(now))));
        }
    }
    sets.run("oe_service_ticket", &id, &mut change).await?;
    shown::<ServiceTicketResponse>(change, TICKET, &id).await
}

pub struct OrderSets(Sets);

impl Input for OrderSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.add(fields, "scheduled_for", moment, Cell::Text, true)?;
        sets.add(fields, "technician_id", stripped(0, 36), Cell::Text, true)?;
        sets.add(fields, "status", one_of(&ORDER_STATUS), Cell::Text, false)?;
        sets.add(fields, "debrief_summary", stripped(0, 10_000), Cell::Text, false)?;
        sets.add(fields, "currency", stripped(0, 10), Cell::Text, false)?;
        sets.merged(fields)?;
        Ok(Self(sets))
    }
}

async fn update_order(ctx: Ctx, user: Principal, new: OrderSets, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, ORDERS).await?;
    if let Some(to) = new.0.sent("status") {
        let from: String = sqlx::query_scalar("SELECT status FROM oe_service_work_order WHERE id = $1")
            .bind(&id)
            .fetch_one(change.db())
            .await?;
        may_move("work_order", &from, to, order_moves(&from))?;
    }
    new.0.run("oe_service_work_order", &id, &mut change).await?;
    let mut orders: [WorkOrderResponse; 1] = [row(&mut change, ORDER, &id).await?];
    with_lines(&ctx, &mut orders).await?;
    let reply = Reply::json(&orders[0])?;
    done(change, reply)
}

pub struct NewSchedule {
    asset: String,
    frequency: String,
    due: String,
    checklist: Option<String>,
    active: bool,
    metadata: Map<String, Value>,
}

impl Input for NewSchedule {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            asset: fields.get("asset_id", id)?.required()?,
            frequency: fields.get("frequency", one_of(&FREQUENCY))?.or("quarterly".to_owned())?,
            due: fields.get("next_due_date", day)?.required()?,
            checklist: fields.get("checklist_template_id", id)?.optional(),
            active: fields.get("is_active", flag)?.or(true)?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_schedule(ctx: Ctx, user: Principal, new: NewSchedule, mut change: Change) -> Result<Written, Stop> {
    guard(&ctx, &user, OF_ASSET, &new.asset).await?;
    let found: Option<String> = sqlx::query_scalar("SELECT id FROM oe_service_asset WHERE id = $1 FOR SHARE")
        .bind(&new.asset)
        .fetch_optional(change.db())
        .await?;
    if found.is_none() {
        return Err(missing(ASSETS.missing));
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_service_schedule (id, created_at, updated_at, asset_id, frequency, next_due_date, \
         checklist_template_id, is_active, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.asset)
    .bind(&new.frequency)
    .bind(&new.due)
    .bind(&new.checklist)
    .bind(new.active)
    .bind(object(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let found: ServiceScheduleResponse = row(&mut change, SCHEDULE, &id).await?;
    let reply = Reply::json(&found)?.ordered_as(&new.metadata)?.created();
    done(change, reply)
}

pub struct ScheduleSets(Sets);

impl Input for ScheduleSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.add(fields, "frequency", one_of(&FREQUENCY), Cell::Text, false)?;
        sets.add(fields, "next_due_date", day, Cell::Text, false)?;
        sets.add(fields, "last_completed_at", moment, Cell::Text, true)?;
        sets.add(fields, "checklist_template_id", id, Cell::Text, true)?;
        sets.add(fields, "is_active", flag, Cell::Flag, false)?;
        sets.merged(fields)?;
        Ok(Self(sets))
    }
}

async fn update_schedule(ctx: Ctx, user: Principal, new: ScheduleSets, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, SCHEDULES).await?;
    new.0.run("oe_service_schedule", &id, &mut change).await?;
    shown::<ServiceScheduleResponse>(change, SCHEDULE, &id).await
}

pub struct RecurringSets {
    project: Option<String>,
    sets: Sets,
}

impl Input for RecurringSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        let project = fields.get("project_id", id)?.sent().flatten();
        sets.add(fields, "name", stripped(0, 200), Cell::Text, false)?;
        sets.add(fields, "rrule", rule, Cell::Text, false)?;
        sets.add(fields, "project_id", id, Cell::Text, true)?;
        sets.add(fields, "contract_id", id, Cell::Text, true)?;
        sets.add(fields, "template_ticket_data", record, json_object, false)?;
        sets.add(fields, "next_run_at", moment, Cell::Text, true)?;
        sets.add(fields, "enabled", flag, Cell::Flag, false)?;
        sets.add(fields, "metadata", record, json_object, false)?;
        Ok(Self { project, sets })
    }
}

async fn update_recurring(ctx: Ctx, user: Principal, new: RecurringSets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("schedule_id")?;
    guard(&ctx, &user, "SELECT project_id FROM oe_service_recurring_schedule WHERE id = $1", id).await?;
    if let Some(project) = &new.project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let id = locked(&ctx, &user, &mut change, RECURRINGS).await?;
    new.sets.run("oe_service_recurring_schedule", &id, &mut change).await?;
    shown::<RecurringScheduleResponse>(change, RECURRING, &id).await
}

pub struct NewSla {
    name: String,
    description: String,
    response: i64,
    resolution: i64,
    severity: Map<String, Value>,
    active: bool,
    metadata: Map<String, Value>,
}

impl Input for NewSla {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 120))?.required()?,
            description: fields.get("description", stripped(0, 2000))?.or(String::new())?,
            response: fields.get("response_time_minutes", minutes)?.or(240)?,
            resolution: fields.get("resolution_time_minutes", minutes)?.or(1440)?,
            severity: fields.get("severity_levels", record)?.or(Map::new())?,
            active: fields.get("is_active", flag)?.or(true)?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_sla(_: Ctx, _: Principal, new: NewSla, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_service_sla_definition (id, created_at, updated_at, name, description, \
         response_time_minutes, resolution_time_minutes, severity_levels, is_active, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::json, $7, $8::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.name)
    .bind(&new.description)
    .bind(new.response)
    .bind(new.resolution)
    .bind(object(new.severity))
    .bind(new.active)
    .bind(object(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let found: SLADefinitionResponse = row(&mut change, SLA, &id).await?;
    let reply = Reply::json(&found)?.ordered_as(&new.metadata)?.created();
    done(change, reply)
}

pub struct SlaSets(Sets);

impl Input for SlaSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.add(fields, "name", stripped(0, 120), Cell::Text, false)?;
        sets.add(fields, "description", stripped(0, 2000), Cell::Text, false)?;
        sets.add(fields, "response_time_minutes", minutes, Cell::Whole, false)?;
        sets.add(fields, "resolution_time_minutes", minutes, Cell::Whole, false)?;
        sets.add(fields, "severity_levels", record, json_object, false)?;
        sets.add(fields, "is_active", flag, Cell::Flag, false)?;
        sets.merged(fields)?;
        Ok(Self(sets))
    }
}

async fn update_sla(ctx: Ctx, user: Principal, new: SlaSets, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, SLAS).await?;
    new.0.run("oe_service_sla_definition", &id, &mut change).await?;
    shown::<SLADefinitionResponse>(change, SLA, &id).await
}

pub struct NewChecklist {
    name: String,
    description: String,
    kind: Option<String>,
    items: Vec<Map<String, Value>>,
    active: bool,
    metadata: Map<String, Value>,
}

impl Input for NewChecklist {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            description: fields.get("description", stripped(0, 2000))?.or(String::new())?,
            kind: fields.get("asset_type", stripped(0, 64))?.optional(),
            items: fields.get("items", list(0, usize::MAX, record))?.or(Vec::new())?,
            active: fields.get("is_active", flag)?.or(true)?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_checklist(_: Ctx, _: Principal, new: NewChecklist, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_service_checklist (id, created_at, updated_at, name, description, asset_type, items, \
         is_active, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5::text::json, $6, $7::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.name)
    .bind(&new.description)
    .bind(&new.kind)
    .bind(objects(new.items))
    .bind(new.active)
    .bind(object(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let found: AssetChecklistResponse = row(&mut change, CHECKLIST, &id).await?;
    let reply = Reply::json(&found)?.ordered_as(&new.metadata)?.created();
    done(change, reply)
}

pub struct ChecklistSets(Sets);

impl Input for ChecklistSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.add(fields, "name", stripped(0, 255), Cell::Text, false)?;
        sets.add(fields, "description", stripped(0, 2000), Cell::Text, false)?;
        sets.add(fields, "asset_type", stripped(0, 64), Cell::Text, true)?;
        sets.add(fields, "items", listed_items, |text| Cell::Json(text.unwrap_or_default()), false)?;
        sets.add(fields, "is_active", flag, Cell::Flag, false)?;
        sets.add(fields, "metadata", record, json_object, false)?;
        Ok(Self(sets))
    }
}

async fn update_checklist(ctx: Ctx, user: Principal, new: ChecklistSets, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, CHECKLISTS).await?;
    new.0.run("oe_service_checklist", &id, &mut change).await?;
    shown::<AssetChecklistResponse>(change, CHECKLIST, &id).await
}

#[cfg(test)]
mod tests {
    use super::is_moment;

    #[test]
    fn a_moment_as_the_pattern_reads_it() {
        for good in ["2026-01-02T03:04", "2026-01-02 03:04:05.5Z", "2026-01-02T03:04:05+0100"] {
            assert!(is_moment(good.as_bytes()), "{good}");
        }
        for bad in ["2026-01-02", "2026-01-02T03:04:5", "2026-01-02T03:04:05.", "2026-01-02T03:04x"] {
            assert!(!is_moment(bad.as_bytes()), "{bad}");
        }
    }
}
