//! The delivery board: gates, laydown zones, the figures above them and what a user may add.

use std::{collections::HashMap, sync::Arc};

use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop,
    catalogues::{self, Named},
    moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use sqlx::FromRow;

const READ: &str = "site_logistics.read";
const KIND: &str = "site_logistics";
const NAMED: Named = Named { module: "site_logistics", prefix: "site_logistics.errors" };
const RECORD: &str = "the project is that of the record, checked by the handler";

pub(crate) fn declare(module: Module) -> Module {
    let project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let record = Access::NoProject { permission: Some(READ), reason: RECORD };
    module
        .get(
            "plan_catalogue",
            "/api/v1/site-logistics/projects/{project_id}/catalogue",
            project,
            State::On,
            plan_catalogue,
        )
        .get("bill_coverage", "/api/v1/site-logistics/bill-coverage/", project, State::On, crate::bill::coverage)
        .get("bill_coverage_bare", "/api/v1/site-logistics/bill-coverage", project, State::On, crate::bill::coverage)
        .get("list_gates", "/api/v1/site-logistics/gates/", project, State::On, list_gates)
        .get("list_gates_bare", "/api/v1/site-logistics/gates", project, State::On, list_gates)
        .get("get_gate", "/api/v1/site-logistics/gates/{gate_id}", record, State::On, get_gate)
        .get("list_zones", "/api/v1/site-logistics/laydown-zones/", project, State::On, list_zones)
        .get("list_zones_bare", "/api/v1/site-logistics/laydown-zones", project, State::On, list_zones)
        .get("get_zone", "/api/v1/site-logistics/laydown-zones/{zone_id}", record, State::On, get_zone)
        .get("board_can", "/api/v1/site-logistics/can/", project, State::On, board_can)
        .get("stats", "/api/v1/site-logistics/stats/", project, State::On, stats)
        .get("stats_bare", "/api/v1/site-logistics/stats", project, State::On, stats)
}

/// A shipped catalogue with those it extends merged in, `registry_export.py`.
#[derive(Deserialize)]
pub(crate) struct Merged {
    pub(crate) body: Record,
    pub(crate) resolved_thresholds: Record,
}

/// The catalogue the logistics concept pins, before there is one that of the country.
async fn plan_catalogue(ctx: Ctx, _: Principal) -> Outcome {
    let pin = match catalogues::pin(&ctx, "oe_site_logistics_concept").await? {
        Some(pin) => pin,
        None => catalogues::default_pin(&ctx, KIND).await?,
    };
    catalogues::pinned(&ctx, KIND, &pin, NAMED)?;
    let merged: Arc<HashMap<String, Merged>> = ctx.registry("tables/site_logistics_catalogues.json")?;
    let found = merged.get(&pin.catalogue_id).ok_or(Stop::Forward("a catalogue that was not exported"))?;
    let mut body = found.body.clone();
    let named = json!({"source": pin.catalogue_source, "id": pin.catalogue_id, "version": pin.catalogue_version});
    body.insert("pin".to_owned(), named);
    body.insert("resolved_thresholds".to_owned(), Value::Object(found.resolved_thresholds.clone()));
    catalogues::answer(&body)
}

/// Whether an action exists for the caller, as the plan of the site says it.
#[derive(Debug, Clone, Copy, Serialize)]
struct Flag {
    allowed: bool,
    applies: bool,
    reason: Option<&'static str>,
}

fn flag(permitted: bool) -> Flag {
    Flag { allowed: permitted, applies: true, reason: (!permitted).then_some("permission_denied") }
}

#[derive(Debug, Clone, Copy, Serialize)]
struct Changes {
    edit: Flag,
    delete: Flag,
}

fn changes(ctx: &Ctx, user: &Principal) -> Result<Changes, Stop> {
    let write = flag(ctx.holds(user, "site_logistics.write")?);
    Ok(Changes { edit: write, delete: write })
}

#[derive(Debug, Serialize, FromRow)]
struct Gate {
    #[sqlx(skip)]
    can: Option<Changes>,
    id: Id,
    project_id: Id,
    name: String,
    open_time: String,
    close_time: String,
    capacity_per_slot: i32,
    notes: Option<String>,
    access_kind: Option<String>,
    max_axle_load_t: Option<Money>,
    max_gross_t: Option<Money>,
    max_height_m: Option<Money>,
    max_width_m: Option<Money>,
    max_length_m: Option<Money>,
    turning_radius_m: Option<Money>,
    created_by: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Debug, Serialize, FromRow)]
struct Zone {
    #[sqlx(skip)]
    can: Option<Changes>,
    id: Id,
    project_id: Id,
    name: String,
    capacity_desc: Option<String>,
    usage_note: Option<String>,
    site_area_id: Option<Id>,
    created_by: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! gates {
    ($condition:literal) => {
        concat!(
            "SELECT t.id, t.project_id, t.name, t.open_time, t.close_time, t.capacity_per_slot, t.notes, \
             t.access_kind, t.max_axle_load_t, t.max_gross_t, t.max_height_m, t.max_width_m, t.max_length_m, \
             t.turning_radius_m, t.created_by, t.metadata::text AS metadata, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_site_logistics_gate t ",
            $condition
        )
    };
}

macro_rules! zones {
    ($condition:literal) => {
        concat!(
            "SELECT t.id, t.project_id, t.name, t.capacity_desc, t.usage_note, t.site_area_id, t.created_by, \
             t.metadata::text AS metadata, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_site_logistics_laydown_zone t ",
            $condition
        )
    };
}

async fn list_gates(ctx: Ctx, user: Principal) -> Outcome {
    let can = changes(&ctx, &user)?;
    let mut rows: Vec<Gate> = sqlx::query_as(gates!("WHERE t.project_id = $1 ORDER BY t.name"))
        .bind(ctx.project()?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    rows.iter_mut().for_each(|row| row.can = Some(can));
    Reply::json(&rows)
}

async fn get_gate(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Gate> = sqlx::query_as(gates!("WHERE t.id = $1"))
        .bind(ctx.id("gate_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut row = row.ok_or(Stop::Forward("no such gate"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    row.can = Some(changes(&ctx, &user)?);
    Reply::json(&row)
}

async fn list_zones(ctx: Ctx, user: Principal) -> Outcome {
    let can = changes(&ctx, &user)?;
    let mut rows: Vec<Zone> = sqlx::query_as(zones!("WHERE t.project_id = $1 ORDER BY t.name"))
        .bind(ctx.project()?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    rows.iter_mut().for_each(|row| row.can = Some(can));
    Reply::json(&rows)
}

async fn get_zone(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Zone> = sqlx::query_as(zones!("WHERE t.id = $1"))
        .bind(ctx.id("zone_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut row = row.ok_or(Stop::Forward("no such zone"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    row.can = Some(changes(&ctx, &user)?);
    Reply::json(&row)
}

#[derive(Serialize)]
struct Add {
    create: Flag,
}

#[derive(Serialize)]
struct Board {
    gate: Add,
    zone: Add,
    delivery: Add,
}

async fn board_can(ctx: Ctx, user: Principal) -> Outcome {
    let create = flag(ctx.holds(&user, "site_logistics.write")?);
    Reply::json(&Board { gate: Add { create }, zone: Add { create }, delivery: Add { create } })
}

#[derive(Serialize)]
struct Stats {
    total_deliveries: i64,
    by_status: Map<String, Value>,
    gate_count: i64,
    laydown_zone_count: i64,
    upcoming_approved: i64,
    deliveries_linked_to_bill: i64,
    positions_covered: i64,
}

/// Every figure but the counts by status, in one query.
const FIGURES: &str = "\
    SELECT (SELECT count(*) FROM oe_site_logistics_gate WHERE project_id = $1), \
           (SELECT count(*) FROM oe_site_logistics_laydown_zone WHERE project_id = $1), \
           (SELECT count(*) FROM oe_site_logistics_delivery WHERE project_id = $1 AND status = 'approved' \
                                                             AND window_start >= now()), \
           count(DISTINCT l.delivery_id), count(DISTINCT l.boq_position_id) \
      FROM oe_site_logistics_delivery_line l \
      JOIN oe_site_logistics_delivery d ON d.id = l.delivery_id \
     WHERE d.project_id = $1 AND l.boq_position_id IS NOT NULL";

async fn stats(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    // The same statement as Python's, so that the statuses come in the same order.
    let by_status: Vec<(String, i64)> =
        sqlx::query_as("SELECT status, count(*) FROM oe_site_logistics_delivery WHERE project_id = $1 GROUP BY status")
            .bind(project)
            .fetch_all(&ctx.pool)
            .await?;
    let (gates, zones, upcoming, linked, covered): (i64, i64, i64, i64, i64) =
        sqlx::query_as(FIGURES).bind(project).fetch_one(&ctx.pool).await?;
    let total_deliveries = by_status.iter().map(|(_, count)| count).sum();
    let by_status = by_status.into_iter().map(|(status, count)| (status, Value::from(count))).collect();
    Reply::json(&Stats {
        total_deliveries,
        by_status,
        gate_count: gates,
        laydown_zone_count: zones,
        upcoming_approved: upcoming,
        deliveries_linked_to_bill: linked,
        positions_covered: covered,
    })
}
