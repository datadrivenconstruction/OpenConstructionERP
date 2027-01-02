//! Plant and long-lead register: the catalogue, the settings and the information-technology services
//! of a project, and what hangs on one item.

use std::sync::Arc;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop,
    catalogues::{self, Named},
    governance,
    num::Num,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, postgres::PgRow};

/// The columns of [`Spare`], from `oe_plant_spare_part s`.
macro_rules! spare_columns {
    () => {
        "s.id, s.plant_item_id, s.category, s.description, s.quantity::text AS quantity, s.unit, s.supply_by, \
         s.supply_package_id, s.handover_target, s.waiver_reason, s.status"
    };
}

/// The columns of [`ItService`], from `oe_plant_it_service s`.
macro_rules! service_columns {
    () => {
        "s.id, s.kind, s.description, s.responsible_party, s.needed_from::text AS needed_from, \
         s.needed_until::text AS needed_until, s.needed_from_activity_id, s.access_roles::text AS access_roles, \
         s.cde_container_id, s.status"
    };
}

mod checks;
mod items;
mod parts;
mod plan;
mod positions;
mod views;
mod write;

const KIND: &str = "plant_register";
const NAMED: Named = Named { module: "plant_register", prefix: "plant.errors" };

/// The pinned catalogue; the neutral one when the project pinned nothing yet.
async fn catalogue_of(ctx: &Ctx) -> Result<Arc<Record>, Stop> {
    match catalogues::pin(ctx, "oe_plant_settings").await? {
        Some(pin) => catalogues::pinned(ctx, KIND, &pin, NAMED),
        None => catalogues::body(ctx, KIND, "neutral", None)?.ok_or(Stop::Forward("no neutral catalogue")),
    }
}

async fn catalogue(ctx: Ctx, _: Principal) -> Outcome {
    catalogues::answer(catalogue_of(&ctx).await?.as_ref())
}

/// Whether the user owns the area that hosts the plant in the phase model of the project, or stands in.
async fn owns_area(ctx: &Ctx, user: &Principal) -> Result<bool, Stop> {
    let Some(model) = governance::catalogue(ctx).await? else { return Ok(false) };
    let Some(host) = model.host("plant") else { return Ok(false) };
    let sql = "SELECT EXISTS (SELECT 1 FROM oe_governance_area WHERE project_id = $1 AND code = $2 AND NOT retired \
                AND $3 IN (owner_user_id, deputy_user_id))";
    Ok(sqlx::query_scalar(sql).bind(ctx.project()?).bind(&host.area).bind(&user.id).fetch_one(&ctx.pool).await?)
}

/// An action every project has, and why the caller may not take it.
fn action(reason: Option<&str>) -> Value {
    json!({"applies": true, "allowed": reason.is_none(), "reason": reason, "violations": []})
}

/// What the project has pinned and what the caller may do.
async fn settings(ctx: Ctx, user: Principal) -> Outcome {
    let manages = ctx.holds(&user, "plant.manage")?;
    let edit = if !ctx.holds(&user, "plant.edit")? {
        Some("edit_permission_required")
    } else if manages || owns_area(&ctx, &user).await? {
        None
    } else {
        Some("not_equipment_owner")
    };
    let pin = catalogues::pin(&ctx, "oe_plant_settings").await?;
    Reply::json(&json!({
        "catalogue_source": pin.as_ref().map_or("shipped", |pin| pin.catalogue_source.as_str()),
        "catalogue_id": pin.as_ref().map_or("neutral", |pin| pin.catalogue_id.as_str()),
        "catalogue_version": pin.as_ref().map(|pin| pin.catalogue_version),
        "pinned": pin.is_some(),
        "can": {"edit": action(edit), "manage": action((!manages).then_some("manage_required"))},
    }))
}

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("plant.read"), rule: Rule::Shared };
    let module = Module::new("plant_register")
        .get(
            "limit_matrix",
            "/api/v1/plant-register/projects/{project_id}/delivery-limits",
            of_project,
            State::On,
            matrix,
        )
        .get(
            "get_catalogue",
            "/api/v1/plant-register/projects/{project_id}/catalogue",
            of_project,
            State::On,
            catalogue,
        )
        .get("get_settings", "/api/v1/plant-register/projects/{project_id}/settings", of_project, State::On, settings)
        .get(
            "list_quotes",
            "/api/v1/plant-register/projects/{project_id}/items/{item_id}/quotes",
            of_project,
            State::On,
            quotes,
        )
        .get(
            "list_slots",
            "/api/v1/plant-register/projects/{project_id}/items/{item_id}/slot",
            of_project,
            State::On,
            slots,
        )
        .get(
            "list_limits",
            "/api/v1/plant-register/projects/{project_id}/items/{item_id}/delivery-limits",
            of_project,
            State::On,
            limits,
        )
        .get(
            "list_spares",
            "/api/v1/plant-register/projects/{project_id}/items/{item_id}/spares",
            of_project,
            State::On,
            spares,
        )
        .get(
            "list_papers",
            "/api/v1/plant-register/projects/{project_id}/items/{item_id}/decision-paper",
            of_project,
            State::On,
            papers,
        )
        .get(
            "list_it_services",
            "/api/v1/plant-register/projects/{project_id}/it-services",
            of_project,
            State::On,
            it_services,
        );
    positions::declare(parts::declare(items::declare(checks::declare(write::declare(module)))))
}

/// A list that was not paged: the limit is the number of rows.
#[derive(Serialize)]
struct All<T> {
    items: Vec<T>,
    total: usize,
    offset: usize,
    limit: usize,
}

fn all<T: Serialize>(items: Vec<T>) -> Outcome {
    let count = items.len();
    Reply::json(&All { items, total: count, offset: 0, limit: count })
}

/// The rows of one item. Python words the refusal of an item that is not in the project.
async fn of_item<T>(ctx: &Ctx, sql: &'static str) -> Result<Vec<T>, Stop>
where
    T: for<'row> FromRow<'row, PgRow> + Send + Unpin,
{
    let (project, item) = (ctx.project()?, ctx.id("item_id")?);
    let known: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_plant_item WHERE id = $1 AND project_id = $2)")
            .bind(item)
            .bind(project)
            .fetch_one(&ctx.pool)
            .await?;
    if !known {
        return Err(Stop::Forward("Python words this refusal"));
    }
    sqlx::query_as(sql).bind(project).bind(item).fetch_all(&ctx.pool).await.map_err(failed)
}

macro_rules! of_item {
    ($columns:expr, $table:literal, $order:literal) => {
        concat!(
            "SELECT ",
            $columns,
            " FROM ",
            $table,
            " s WHERE s.project_id = $1 AND s.plant_item_id = $2 ORDER BY ",
            $order
        )
    };
}

#[derive(Serialize, FromRow)]
struct Quote {
    id: Id,
    plant_item_id: Id,
    source: String,
    vendor_id: Option<Id>,
    source_name: String,
    enquiry_date: String,
    response_date: Option<String>,
    lead_weeks_min: i32,
    lead_weeks_max: i32,
    lead_basis: String,
    valid_until: Option<String>,
    document_ref: String,
    catalogue_entry_id: Option<Id>,
    is_basis: bool,
    superseded_by: Option<Id>,
    note: String,
    created_by: Option<Id>,
    created_at: String,
}

macro_rules! quote_columns {
    () => {
        concat!(
            "s.id, s.plant_item_id, s.source, s.vendor_id, s.source_name, s.enquiry_date::text AS enquiry_date, ",
            "s.response_date::text AS response_date, s.lead_weeks_min, s.lead_weeks_max, s.lead_basis, ",
            "s.valid_until::text AS valid_until, s.document_ref, s.catalogue_entry_id, s.is_basis, s.superseded_by, ",
            "s.note, s.created_by, ",
            oe_core::moment!("s.created_at"),
            " AS created_at"
        )
    };
}
pub(crate) use quote_columns;

const QUOTES: &str = of_item!(quote_columns!(), "oe_plant_lead_time_quote", "s.created_at");

async fn quotes(ctx: Ctx, _: Principal) -> Outcome {
    all(of_item::<Quote>(&ctx, QUOTES).await?)
}

#[derive(Serialize, FromRow)]
struct Slot {
    id: Id,
    plant_item_id: Id,
    vendor_id: Option<Id>,
    vendor_name: String,
    slot_from: Option<String>,
    slot_to: Option<String>,
    reservation_fee: Option<String>,
    currency: String,
    fee_refundable: String,
    fee_credited_to_order: bool,
    convert_by_date: Option<String>,
    terms: String,
    commitment_item_id: Option<Id>,
    document_ref: String,
    status: String,
    created_at: String,
}

macro_rules! slot_columns {
    () => {
        concat!(
            "s.id, s.plant_item_id, s.vendor_id, s.vendor_name, s.slot_from::text AS slot_from, ",
            "s.slot_to::text AS slot_to, s.reservation_fee::text AS reservation_fee, s.currency, s.fee_refundable, ",
            "s.fee_credited_to_order, s.convert_by_date::text AS convert_by_date, s.terms, s.commitment_item_id, ",
            "s.document_ref, s.status, ",
            oe_core::moment!("s.created_at"),
            " AS created_at"
        )
    };
}
pub(crate) use slot_columns;

const SLOTS: &str = of_item!(slot_columns!(), "oe_plant_slot_reservation", "s.created_at");

async fn slots(ctx: Ctx, _: Principal) -> Outcome {
    all(of_item::<Slot>(&ctx, SLOTS).await?)
}

#[derive(Serialize, FromRow)]
struct Limit {
    step: String,
    party: String,
    contract_package_id: Option<Id>,
    note: String,
}

const LIMITS: &str = of_item!("s.step, s.party, s.contract_package_id, s.note", "oe_plant_delivery_limit", "s.step");

async fn limits(ctx: Ctx, _: Principal) -> Outcome {
    all(of_item::<Limit>(&ctx, LIMITS).await?)
}

#[derive(FromRow)]
struct Cell {
    plant_item_id: String,
    step: String,
    party: String,
    contract_package_id: Option<Id>,
}

/// The party of every step for every item of the project.
async fn matrix(ctx: Ctx, _: Principal) -> Outcome {
    let steps = write::steps(catalogue_of(&ctx).await?.as_ref());
    let project = ctx.project()?;
    let items: Vec<(String, String, String, String)> =
        sqlx::query_as("SELECT id, code, title, item_class FROM oe_plant_item WHERE project_id = $1 ORDER BY code")
            .bind(project)
            .fetch_all(&ctx.pool)
            .await?;
    let cells: Vec<Cell> = sqlx::query_as(
        "SELECT plant_item_id, step, party, contract_package_id FROM oe_plant_delivery_limit WHERE project_id = $1 \
          ORDER BY step",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let row = |(id, code, title, item_class): (String, String, String, String)| {
        let of_item = cells.iter().filter(|cell| cell.plant_item_id == id).map(|cell| {
            (cell.step.clone(), json!({"party": cell.party, "contract_package_id": cell.contract_package_id}))
        });
        let of_item: Map<String, Value> = of_item.collect();
        json!({"item_id": id, "code": code, "title": title, "item_class": item_class, "cells": of_item})
    };
    let rows: Vec<Value> = items.into_iter().map(row).collect();
    Reply::json(&json!({"steps": steps, "rows": rows}))
}

#[derive(Serialize, FromRow)]
struct Spare {
    id: Id,
    plant_item_id: Id,
    category: String,
    description: String,
    quantity: String,
    unit: String,
    supply_by: String,
    supply_package_id: Option<Id>,
    handover_target: String,
    waiver_reason: String,
    status: String,
}

const SPARES: &str = of_item!(spare_columns!(), "oe_plant_spare_part", "s.created_at");

async fn spares(ctx: Ctx, _: Principal) -> Outcome {
    all(of_item::<Spare>(&ctx, SPARES).await?)
}

#[derive(Serialize, FromRow)]
struct Paper {
    id: Id,
    plant_item_id: Id,
    question: String,
    options: Stored<Vec<Record>>,
    criteria: Stored<Vec<Record>>,
    #[sqlx(skip)]
    scores: Map<String, Value>,
    recommendation: String,
    rationale: String,
    approval_instance_id: Option<Id>,
    status: String,
    snapshot: Option<Stored<Option<Record>>>,
    supersedes_id: Option<Id>,
    submitted_by: Option<Id>,
    decided_at: Option<String>,
    created_at: String,
}

macro_rules! paper_columns {
    () => {
        concat!(
            "s.id, s.plant_item_id, s.question, s.options::text AS options, s.criteria::text AS criteria, ",
            "s.recommendation, s.rationale, s.approval_instance_id, s.status, s.snapshot::text AS snapshot, ",
            "s.supersedes_id, s.submitted_by, ",
            oe_core::moment!("s.decided_at"),
            " AS decided_at, ",
            oe_core::moment!("s.created_at"),
            " AS created_at"
        )
    };
}
pub(crate) use paper_columns;

const PAPERS: &str = of_item!(paper_columns!(), "oe_plant_decision_paper", "s.created_at");

macro_rules! of_project {
    ($columns:expr, $table:literal) => {
        concat!("SELECT ", $columns, " FROM ", $table, " s WHERE s.project_id = $1 ORDER BY s.created_at")
    };
}
const QUOTES_OF_PROJECT: &str = of_project!(quote_columns!(), "oe_plant_lead_time_quote");
const SLOTS_OF_PROJECT: &str = of_project!(slot_columns!(), "oe_plant_slot_reservation");
const PAPERS_OF_PROJECT: &str = of_project!(paper_columns!(), "oe_plant_decision_paper");
const SPARES_OF_PROJECT: &str = of_project!(spare_columns!(), "oe_plant_spare_part");

const ODD_SCORES: Stop = Stop::Forward("weights or scores Python reads its own way");

fn number(value: Option<&Value>, missing: Num) -> Result<Num, Stop> {
    match value {
        None => Ok(missing),
        Some(Value::String(text)) => Num::read(text)?.ok_or(ODD_SCORES),
        Some(Value::Number(number)) if number.is_i64() => Num::read(&number.to_string())?.ok_or(ODD_SCORES),
        Some(_) => Err(ODD_SCORES),
    }
}

fn code(value: Option<&Value>) -> Result<Option<&str>, Stop> {
    match value {
        None => Ok(None),
        Some(Value::String(text)) => Ok(Some(text)),
        Some(_) => Err(ODD_SCORES),
    }
}

/// The weighted mean score per option code, to four places (`calc.weighted_scores`).
fn weighted(options: &[Record], criteria: &[Record]) -> Result<Map<String, Value>, Stop> {
    let mut weights: Vec<(&str, Num)> = Vec::new();
    for criterion in criteria {
        let Some(name) = code(criterion.get("code"))?.filter(|name| !name.is_empty()) else { continue };
        let weight = number(criterion.get("weight"), Num::ONE)?;
        match weights.iter_mut().find(|(known, _)| *known == name) {
            Some(known) => known.1 = weight,
            None => weights.push((name, weight)),
        }
    }
    let mut total = Num::ZERO;
    for (_, weight) in &weights {
        total = total.plus(*weight)?;
    }
    let mut out = Map::new();
    for option in options {
        let scores = match option.get("scores") {
            None | Some(Value::Null) => None,
            Some(Value::Object(scores)) => Some(scores),
            Some(_) => return Err(ODD_SCORES),
        };
        let mut sum = Num::ZERO;
        for (name, weight) in &weights {
            let score = number(scores.and_then(|scores| scores.get(*name)), Num::ZERO)?;
            sum = sum.plus(weight.times(score)?)?;
        }
        let mean = if total.is_zero() { Num::ZERO } else { sum.over(total)?.round_even(4)? };
        let name = code(option.get("code"))?.unwrap_or("None");
        out.insert(name.to_owned(), Value::String(mean.to_string()));
    }
    Ok(out)
}

async fn papers(ctx: Ctx, _: Principal) -> Outcome {
    let mut rows = of_item::<Paper>(&ctx, PAPERS).await?;
    for row in &mut rows {
        row.scores = weighted(&row.options.0, &row.criteria.0)?;
    }
    all(rows)
}

#[derive(Serialize, FromRow)]
struct ItService {
    id: Id,
    kind: String,
    description: String,
    responsible_party: String,
    needed_from: Option<String>,
    needed_until: Option<String>,
    needed_from_activity_id: Option<Id>,
    access_roles: Stored<Vec<String>>,
    cde_container_id: Option<Id>,
    status: String,
}

const IT_SERVICES: &str =
    concat!("SELECT ", service_columns!(), " FROM oe_plant_it_service s WHERE s.project_id = $1 ORDER BY s.created_at");

async fn it_services(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<ItService> =
        sqlx::query_as(IT_SERVICES).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    all(rows)
}
