//! The lists of stages, demands and customs papers, and the concept as the plan reads it.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, catalogues,
    stored::{Stored, failed},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::{
    customs,
    documents::Document,
    media::{Demand, demand},
    plan::{Flag, may},
    planned,
    stages::{self, Stage},
};

const READ: &str = "site_logistics.read";
const WRITE: &str = "site_logistics.write";

macro_rules! path {
    ($tail:literal) => {
        concat!("/api/v1/site-logistics/projects/{project_id}/", $tail)
    };
}

pub(crate) fn declare(module: Module) -> Module {
    let read = Access::Project { rule: Rule::Shared, permission: Some(READ) };
    module
        .get("plan_list_stages", path!("stages"), read, State::On, list_stages)
        .get("plan_list_demands", path!("media/{media_id}/demands"), read, State::On, list_demands)
        .get("plan_list_documents", path!("customs/{case_id}/documents"), read, State::On, list_documents)
        .get("plan_get_concept", path!("concept"), read, State::On, get_concept)
}

#[derive(Serialize)]
pub(crate) struct Add {
    pub(crate) create: Flag,
}

/// `_plan_page` of a whole register.
#[derive(Serialize)]
pub(crate) struct Page<T> {
    items: Vec<T>,
    total: usize,
    offset: usize,
    limit: usize,
    can: Add,
}

pub(crate) fn page<T: Serialize>(items: Vec<T>, create: Flag) -> Outcome {
    let total = items.len();
    Reply::json(&Page { items, total, offset: 0, limit: total, can: Add { create } })
}

async fn list_stages(ctx: Ctx, user: Principal) -> Outcome {
    let write = ctx.holds(&user, WRITE)?;
    let mut rows: Vec<Stage> = sqlx::query_as(
        "SELECT id, code, title, ordinal, state, from_activity_id, to_activity_id, from_date::text AS from_date, \
                to_date::text AS to_date, plan_document_id, plan_metres_per_pixel::text AS plan_metres_per_pixel, \
                plan_origin_px::text AS plan_origin_px \
           FROM oe_site_logistics_stage WHERE project_id = $1 ORDER BY ordinal, code",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let count = i64::try_from(rows.len()).map_err(|_| Stop::Forward("more stages than can be counted"))?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    for row in &mut rows {
        stages::dates(&mut db, row).await?;
        row.allow(write, count);
    }
    page(rows, may(write))
}

async fn list_demands(ctx: Ctx, user: Principal) -> Outcome {
    let write = ctx.holds(&user, WRITE)?;
    let (project, medium) = (ctx.project()?, ctx.id("media_id")?);
    let found: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_site_logistics_media WHERE id = $1 AND project_id = $2")
            .bind(medium)
            .bind(project)
            .fetch_optional(&ctx.pool)
            .await?;
    if found.is_none() {
        return Err(planned(http::StatusCode::NOT_FOUND, "media_not_found", ctx.language));
    }
    let mut rows: Vec<Demand> =
        sqlx::query_as(demand!("WHERE project_id = $1 AND media_connection_id = $2 ORDER BY consumer"))
            .bind(project)
            .bind(medium)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    for row in &mut rows {
        row.allow(write);
    }
    page(rows, may(write))
}

async fn list_documents(ctx: Ctx, user: Principal) -> Outcome {
    let write = ctx.holds(&user, WRITE)?;
    let case = ctx.id("case_id")?;
    let state = customs::state_of(&ctx, case).await?;
    let mut rows: Vec<Document> = sqlx::query_as(
        "SELECT id, customs_case_id, kind, required, document_ref, state \
           FROM oe_site_logistics_customs_document WHERE project_id = $1 AND customs_case_id = $2 ORDER BY kind",
    )
    .bind(ctx.project()?)
    .bind(case)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    for row in &mut rows {
        row.allow(write, &state);
    }
    page(rows, crate::plan::flag(write, customs::closed_to_change(&state, true), true))
}

#[derive(Serialize)]
struct Pinning {
    edit: Flag,
    pin_catalogue: Flag,
}

#[derive(Serialize, FromRow)]
struct Concept {
    id: Option<String>,
    catalogue_source: String,
    catalogue_id: String,
    catalogue_version: i32,
    strategy: Stored<Value>,
    delivery_open: Option<String>,
    delivery_close: Option<String>,
    max_deliveries_per_hour: Option<i32>,
    rules_text: String,
    document_ref: Option<String>,
    site_timezone: Option<String>,
    updated_at: Option<String>,
    #[sqlx(skip)]
    can: Option<Pinning>,
}

async fn get_concept(ctx: Ctx, user: Principal) -> Outcome {
    let (write, approve) = (ctx.holds(&user, WRITE)?, ctx.holds(&user, "site_logistics.approve")?);
    let row: Option<Concept> = sqlx::query_as(
        "SELECT id, catalogue_source, catalogue_id, catalogue_version, strategy::text AS strategy, delivery_open, \
                delivery_close, max_deliveries_per_hour, rules_text, document_ref, site_timezone, \
                replace(to_char(updated_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
                        '.000000+', '+') AS updated_at \
           FROM oe_site_logistics_concept WHERE project_id = $1",
    )
    .bind(ctx.project()?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut concept = match row {
        Some(row) => row,
        None => {
            let pin = catalogues::default_pin(&ctx, "site_logistics").await?;
            Concept {
                id: None,
                catalogue_source: pin.catalogue_source,
                catalogue_id: pin.catalogue_id,
                catalogue_version: pin.catalogue_version,
                strategy: Stored(json!([])),
                delivery_open: None,
                delivery_close: None,
                max_deliveries_per_hour: None,
                rules_text: String::new(),
                document_ref: None,
                site_timezone: None,
                updated_at: None,
                can: None,
            }
        }
    };
    if !oe_core::json::truthy(&concept.strategy.0) {
        concept.strategy = Stored(json!([]));
    }
    concept.can = Some(Pinning { edit: may(write), pin_catalogue: may(approve) });
    Reply::json(&concept)
}
