//! Payroll batches with their entries, how their hours agree with the site records, and the periods of a project.

mod agreement;
mod batches;
mod building;
mod closing;
mod deductions;
mod export;
mod generate;
mod labour;
mod pay;
mod period;

use std::collections::HashMap;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask,
    json::truthy,
    moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;

const READ: &str = "payroll.read";
const NO_BATCH: Stop = Stop::Forward("no such batch, which Python says");

#[must_use]
pub fn module() -> Module {
    let batch = Access::NoProject { permission: Some(READ), reason: "the handler checks the project of the batch" };
    let named = Access::NoProject { permission: Some(READ), reason: "the handler checks the project named" };
    let project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    Module::new("payroll")
        .get("get_batch", "/api/v1/payroll/batches/{batch_id}", batch, State::On, get_batch)
        .get(
            "reconcile_batch",
            "/api/v1/payroll/batches/{batch_id}/reconcile/",
            batch,
            State::On,
            agreement::reconcile_batch,
        )
        .get("period_dashboard", "/api/v1/payroll/dashboard/", named, State::On, period_dashboard)
        .get("list_batches", "/api/v1/payroll/projects/{project_id}/batches/", project, State::On, list_batches)
        .reading(|ctx| batch_page(ctx).map(drop))
        .get("list_periods", "/api/v1/payroll/projects/{project_id}/periods/", project, State::On, list_periods)
        .reading(|ctx| period_page(ctx).map(drop))
        .get(
            "get_period",
            "/api/v1/payroll/periods/{period_id}",
            Access::NoProject { permission: Some(READ), reason: "the handler checks the project of the period" },
            State::On,
            period::get_period,
        )
        .write(
            "remove_deduction",
            Method::DELETE,
            "/api/v1/payroll/batches/{batch_id}/entries/{entry_id}/deductions/{deduction_id}/",
            Access::NoProject {
                permission: Some("payroll.manage"),
                reason: "the handler checks the project of the batch",
            },
            State::On,
            deductions::remove,
        )
        .write_body(
            "add_deduction",
            Method::POST,
            "/api/v1/payroll/batches/{batch_id}/entries/{entry_id}/deductions/",
            Access::NoProject {
                permission: Some("payroll.manage"),
                reason: "the handler checks the project of the batch",
            },
            State::On,
            deductions::add,
        )
        .write(
            "submit_batch",
            Method::PATCH,
            "/api/v1/payroll/batches/{batch_id}/submit/",
            Access::NoProject {
                permission: Some("payroll.manage"),
                reason: "the handler checks the project of the batch",
            },
            State::On,
            batches::submit_batch,
        )
        .write(
            "finalize_batch",
            Method::PATCH,
            "/api/v1/payroll/batches/{batch_id}/finalize/",
            Access::NoProject {
                permission: Some("payroll.finalize"),
                reason: "the handler checks the project of the batch",
            },
            State::On,
            batches::finalize_batch,
        )
        .write(
            "post_batch",
            Method::PATCH,
            "/api/v1/payroll/batches/{batch_id}/post/",
            Access::NoProject {
                permission: Some("payroll.post"),
                reason: "the handler checks the project of the batch",
            },
            State::On,
            batches::post_batch,
        )
        .write(
            "lock_period",
            Method::POST,
            "/api/v1/payroll/periods/{period_id}/lock/",
            Access::NoProject {
                permission: Some("payroll.manage"),
                reason: "the handler checks the project of the period",
            },
            State::On,
            closing::lock_period,
        )
        .write_body(
            "reopen_period",
            Method::POST,
            "/api/v1/payroll/periods/{period_id}/reopen/",
            Access::NoProject {
                permission: Some("payroll.manage"),
                reason: "the handler checks the project of the period",
            },
            State::On,
            closing::reopen_period,
        )
        .write(
            "post_period_costs",
            Method::POST,
            "/api/v1/payroll/periods/{period_id}/post-costs/",
            Access::NoProject {
                permission: Some("payroll.manage"),
                reason: "the handler checks the project of the period",
            },
            State::On,
            closing::post_period_costs,
        )
        .download("export_batch_json", "/api/v1/payroll/batches/{batch_id}/export.json", batch, State::On, export::json)
        .download("export_batch_csv", "/api/v1/payroll/batches/{batch_id}/export.csv", batch, State::On, export::csv)
        .get(
            "get_labour_cost",
            "/api/v1/payroll/projects/{project_id}/labour-cost/",
            project,
            State::On,
            generate::labour_cost,
        )
        .reading(|ctx| generate::span(ctx).map(drop))
        .write_body(
            "generate_batch",
            Method::POST,
            "/api/v1/payroll/projects/{project_id}/batches/",
            Access::Project { permission: Some("payroll.manage"), rule: Rule::Shared },
            State::On,
            generate::generate_batch,
        )
        .write_body(
            "create_period",
            Method::POST,
            "/api/v1/payroll/projects/{project_id}/periods/",
            Access::Project { permission: Some("payroll.manage"), rule: Rule::Shared },
            State::On,
            building::create_period,
        )
        .write(
            "rebuild_period",
            Method::POST,
            "/api/v1/payroll/periods/{period_id}/rebuild/",
            Access::NoProject {
                permission: Some("payroll.manage"),
                reason: "the handler checks the project of the period",
            },
            State::On,
            building::rebuild_period,
        )
        .shipped("rule_profiles", "/api/v1/payroll/rule-profiles/", Access::Permission(READ))
}

#[derive(FromRow, Serialize)]
struct Deduction {
    id: Id,
    entry_id: Id,
    label: String,
    deduction_type: String,
    mode: String,
    value: String,
    base_amount: String,
    amount: String,
    currency: String,
    ordinal: i32,
    metadata_: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(FromRow, Serialize)]
struct Entry {
    id: Id,
    batch_id: Id,
    resource_id: Option<Id>,
    worker: String,
    work_date: Option<String>,
    hours: String,
    rate: String,
    amount: String,
    net_amount: String,
    currency: String,
    source: String,
    metadata_: Stored<Record>,
    #[sqlx(skip)]
    deductions: Vec<Deduction>,
    created_at: String,
    updated_at: String,
}

#[derive(FromRow, Serialize)]
struct Batch {
    id: Id,
    project_id: Id,
    period_label: String,
    period_start: Option<String>,
    period_end: Option<String>,
    status: String,
    currency: String,
    total_hours: String,
    total_amount: String,
    total_deductions: String,
    total_net: String,
    entry_count: i32,
    notes: String,
    created_by: Option<Id>,
    submitted_at: Option<String>,
    submitted_by: Option<Id>,
    approved_at: Option<String>,
    approved_by: Option<Id>,
    posted_at: Option<String>,
    posted_by: Option<Id>,
    gl_transaction_ref: Option<String>,
    metadata_: Stored<Record>,
    created_at: String,
    updated_at: String,
    /// Not in a list of batches.
    #[sqlx(skip)]
    #[serde(skip_serializing_if = "Option::is_none")]
    entries: Option<Vec<Entry>>,
}

macro_rules! batches {
    ($tail:literal) => {
        concat!(
            "SELECT b.id, b.project_id, b.period_label, b.period_start, b.period_end, b.status, b.currency, ",
            "b.total_hours, b.total_amount, b.total_deductions, b.total_net, b.entry_count, b.notes, b.created_by, ",
            moment!("b.submitted_at"),
            " AS submitted_at, b.submitted_by, ",
            moment!("b.approved_at"),
            " AS approved_at, b.approved_by, ",
            moment!("b.posted_at"),
            " AS posted_at, b.posted_by, b.gl_transaction_ref, b.metadata::text AS metadata_, ",
            moment!("b.created_at"),
            " AS created_at, ",
            moment!("b.updated_at"),
            " AS updated_at FROM oe_payroll_batch b WHERE ",
            $tail
        )
    };
}

const BATCH: &str = batches!("b.id = $1");

const ENTRIES: &str = concat!(
    "SELECT e.id, e.batch_id, e.resource_id, e.worker, e.work_date, e.hours, e.rate, e.amount, e.net_amount, ",
    "e.currency, e.source, e.metadata::text AS metadata_, ",
    moment!("e.created_at"),
    " AS created_at, ",
    moment!("e.updated_at"),
    " AS updated_at FROM oe_payroll_entry e WHERE e.batch_id = $1 ORDER BY e.work_date, e.worker"
);

const DEDUCTIONS: &str = concat!(
    "SELECT d.id, d.entry_id, d.label, d.deduction_type, d.mode, d.value, d.base_amount, d.amount, d.currency, ",
    "d.ordinal, d.metadata::text AS metadata_, ",
    moment!("d.created_at"),
    " AS created_at, ",
    moment!("d.updated_at"),
    " AS updated_at FROM oe_payroll_deduction d JOIN oe_payroll_entry e ON e.id = d.entry_id ",
    "WHERE e.batch_id = $1 ORDER BY d.ordinal, d.created_at"
);

/// The batch, once its project is known to be open to the caller.
async fn opened(ctx: &Ctx, user: &Principal) -> Result<Batch, Stop> {
    let batch: Option<Batch> =
        sqlx::query_as(BATCH).bind(ctx.id("batch_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let batch = batch.ok_or(NO_BATCH)?;
    projects::check(&ctx.pool, &batch.project_id.0, user, Rule::Shared).await?;
    Ok(batch)
}

/// The batch as the detail shows it: each entry with its deductions.
fn detailed(batch: Batch, mut entries: Vec<Entry>, deductions: Vec<Deduction>) -> Batch {
    let mut by_entry: HashMap<String, Vec<Deduction>> = HashMap::new();
    for deduction in deductions {
        by_entry.entry(deduction.entry_id.0.clone()).or_default().push(deduction);
    }
    for entry in &mut entries {
        entry.deductions = by_entry.remove(&entry.id.0).unwrap_or_default();
    }
    Batch { entries: Some(entries), ..batch }
}

async fn get_batch(ctx: Ctx, user: Principal) -> Outcome {
    let batch = opened(&ctx, &user).await?;
    let entries: Vec<Entry> = sqlx::query_as(ENTRIES).bind(&batch.id.0).fetch_all(&ctx.pool).await.map_err(failed)?;
    let deductions: Vec<Deduction> =
        sqlx::query_as(DEDUCTIONS).bind(&batch.id.0).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&detailed(batch, entries, deductions))
}

fn batch_page(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    Ok((offset, ask::whole(ctx, "limit", 1, 500)?.unwrap_or(100)))
}

async fn list_batches(ctx: Ctx, _: Principal) -> Outcome {
    let (offset, limit) = batch_page(&ctx)?;
    let batches: Vec<Batch> =
        sqlx::query_as(batches!("b.project_id = $1 ORDER BY b.created_at DESC OFFSET $2 LIMIT $3"))
            .bind(ctx.project()?)
            .bind(offset)
            .bind(limit)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    Reply::json(&batches)
}

macro_rules! periods {
    ($tail:literal) => {
        concat!(
            "SELECT p.id, p.project_id, p.label, p.period_start::text AS period_start, ",
            "p.period_end::text AS period_end, p.country, p.rule_profile, p.status, p.currency, ",
            "p.total_hours::text AS total_hours, p.total_gross::text AS total_gross, ",
            "p.total_burden::text AS total_burden, p.metadata::text AS metadata, ",
            moment!("p.locked_at"),
            " AS locked_at, ",
            moment!("p.exported_at"),
            " AS exported_at, p.posted_ref FROM oe_payroll_period p WHERE ",
            $tail
        )
    };
}

const PERIOD: &str = periods!("p.id = $1");
const PERIOD_HELD: &str = periods!("p.id = $1 FOR UPDATE");

#[derive(FromRow)]
struct Period {
    id: Id,
    project_id: Id,
    label: String,
    period_start: String,
    period_end: String,
    country: String,
    rule_profile: String,
    status: String,
    currency: String,
    total_hours: String,
    total_gross: String,
    total_burden: String,
    metadata: Stored<Value>,
    locked_at: Option<String>,
    exported_at: Option<String>,
    posted_ref: Option<String>,
}

#[derive(Serialize)]
struct Header {
    id: Id,
    project_id: Id,
    label: String,
    period_start: String,
    period_end: String,
    country: String,
    rule_profile: String,
    status: String,
    currency: String,
    total_hours: String,
    total_gross: String,
    total_burden: String,
    flags: Value,
}

#[derive(Serialize)]
struct Dashboard {
    periods: usize,
    by_status: Map<String, Value>,
    latest: Option<Header>,
    latest_totals_by_type: Value,
}

/// `(metadata or {}).get(key) or {}`.
fn inside(metadata: &Value, key: &str) -> Result<Value, Stop> {
    match metadata {
        Value::Object(fields) => Ok(fields.get(key).filter(|value| truthy(value)).cloned()),
        other if !truthy(other) => Ok(None),
        _ => Err(Stop::Forward("a stored value of another shape")),
    }
    .map(|value| value.unwrap_or_else(|| Value::Object(Map::new())))
}

/// The periods of a project, the latest first.
async fn periods(ctx: &Ctx, project: &str) -> Result<Vec<Period>, Stop> {
    sqlx::query_as(periods!("p.project_id = $1 ORDER BY p.period_start DESC"))
        .bind(project)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)
}

#[derive(Serialize)]
struct Periods {
    items: Vec<Header>,
    total: usize,
    offset: usize,
    limit: usize,
}

fn period_page(ctx: &Ctx) -> Result<(usize, usize), Stop> {
    let whole = |name, least, most, usual| -> Result<usize, Stop> {
        let asked = ask::whole(ctx, name, least, most)?.map(usize::try_from);
        asked.transpose().map_err(|_| Stop::Forward("a page out of reach")).map(|number| number.unwrap_or(usual))
    };
    Ok((whole("offset", 0, i64::MAX, 0)?, whole("limit", 1, 100, 50)?))
}

async fn list_periods(ctx: Ctx, _: Principal) -> Outcome {
    let (offset, limit) = period_page(&ctx)?;
    let rows = periods(&ctx, ctx.project()?).await?;
    let total = rows.len();
    let items = rows.into_iter().skip(offset).take(limit).map(header).collect::<Result<_, _>>()?;
    Reply::json(&Periods { items, total, offset, limit })
}

async fn period_dashboard(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?.ok_or(Stop::Forward("the figures without a project"))?;
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    let periods = periods(&ctx, project).await?;
    let mut by_status = Map::new();
    for period in &periods {
        let count = by_status.get(&period.status).and_then(Value::as_u64).unwrap_or(0) + 1;
        by_status.insert(period.status.clone(), count.into());
    }
    let count = periods.len();
    let latest = periods.into_iter().next();
    let latest_totals_by_type =
        inside(latest.as_ref().map_or(&Value::Null, |period| &period.metadata.0), "totals_by_type")?;
    let latest = latest.map(header).transpose()?;
    Reply::json(&Dashboard { periods: count, by_status, latest, latest_totals_by_type })
}

fn header(period: Period) -> Result<Header, Stop> {
    Ok(Header {
        flags: inside(&period.metadata.0, "flags")?,
        id: period.id,
        project_id: period.project_id,
        label: period.label,
        period_start: period.period_start,
        period_end: period.period_end,
        country: period.country,
        rule_profile: period.rule_profile,
        status: period.status,
        currency: period.currency,
        total_hours: period.total_hours,
        total_gross: period.total_gross,
        total_burden: period.total_burden,
    })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn what_is_inside() {
        assert_eq!(inside(&json!({"flags": {"a": true}}), "flags").unwrap(), json!({"a": true}));
        for empty in [json!(null), json!({}), json!({"flags": null}), json!({"flags": []})] {
            assert_eq!(inside(&empty, "flags").unwrap(), json!({}));
        }
        assert!(inside(&json!("text"), "flags").is_err());
    }
}
