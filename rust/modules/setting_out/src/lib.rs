//! Setting out: the settings of a project, its requests with their stakes, what was measured on a
//! stake, alignments of roads and the counts of the project.

mod csv;
mod design;
mod geometry;
mod landxml;
mod measure;
mod road;
mod write;
mod write_more;
mod xml;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, projects,
    stored::{Fraction, Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::{FromRow, PgConnection};

#[must_use]
pub fn module() -> Module {
    let read = Access::Project { permission: Some("survey.read"), rule: Rule::Shared };
    let one = Access::NoProject { permission: Some("survey.read"), reason: "the project is that of the row" };
    let writing = Access::Project { permission: Some("survey.write"), rule: Rule::Shared };
    let by_record =
        Access::NoProject { permission: Some("survey.write"), reason: "the handler checks the project of the request" };
    measure::routes(write_more::routes(Module::new("setting_out")))
        .write_body(
            "create_profile",
            Method::POST,
            "/api/v1/setting-out/projects/{project_id}/profiles",
            writing,
            State::On,
            write::create_profile,
        )
        .write_body(
            "set_settings",
            Method::PUT,
            "/api/v1/setting-out/projects/{project_id}/settings",
            writing,
            State::On,
            write::set_settings,
        )
        .write(
            "delete_request",
            Method::DELETE,
            "/api/v1/setting-out/requests/{request_id}",
            by_record,
            State::On,
            write::delete_request,
        )
        .get("get_settings", "/api/v1/setting-out/projects/{project_id}/settings", read, State::On, get_settings)
        .get("list_requests", "/api/v1/setting-out/projects/{project_id}/requests", read, State::On, list_requests)
        .reading(|ctx| page(ctx).map(drop))
        .get("summary", "/api/v1/setting-out/projects/{project_id}/summary", read, State::On, summary)
        .get("get_request", "/api/v1/setting-out/requests/{request_id}", one, State::On, get_request)
        .get("history", "/api/v1/setting-out/stakes/{stake_id}/records", one, State::On, history)
}

#[derive(Serialize, FromRow)]
struct Settings {
    default_tolerance_key: String,
    auto_ncr: bool,
}

async fn get_settings(ctx: Ctx, _: Principal) -> Outcome {
    let kept: Option<Settings> = sqlx::query_as(
        "SELECT t.default_tolerance_key, t.auto_ncr FROM oe_setting_out_settings t WHERE t.project_id = $1",
    )
    .bind(ctx.project()?)
    .fetch_optional(&ctx.pool)
    .await?;
    Reply::json(&kept.unwrap_or(Settings { default_tolerance_key: String::new(), auto_ncr: false }))
}

#[derive(Serialize, FromRow)]
struct Request {
    id: Id,
    project_id: Id,
    code: String,
    name: String,
    item_type: String,
    tolerance_key: String,
    tolerance_label: String,
    tolerance_source: String,
    tolerance_reference: String,
    tol_h_mm: Option<Fraction>,
    tol_v_mm: Option<Fraction>,
    element_ref_type: String,
    element_ref_id: String,
    element_ref_label: String,
    alignment: Option<Stored<Option<Record>>>,
    instrument: String,
    control_ref: String,
    source_filename: String,
    note: String,
    created_at: String,
    point_count: i64,
    open_count: i64,
    pass_count: i64,
    fail_count: i64,
}

/// A request with the counts of its stakes. A stake stands as its latest record says.
macro_rules! requests {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.project_id, t.code, t.name, t.item_type, t.tolerance_key, t.tolerance_label, ",
            "t.tolerance_source, t.tolerance_reference, t.tol_h_mm::float8 AS tol_h_mm, ",
            "t.tol_v_mm::float8 AS tol_v_mm, t.element_ref_type, t.element_ref_id, t.element_ref_label, ",
            "t.alignment::text AS alignment, t.instrument, t.control_ref, t.source_filename, t.note, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, c.point_count, c.open_count, c.pass_count, c.fail_count ",
            "FROM oe_setting_out_request t CROSS JOIN LATERAL (SELECT count(*) AS point_count, ",
            "count(*) FILTER (WHERE COALESCE(l.verdict, 'open') = 'open') AS open_count, ",
            "count(*) FILTER (WHERE l.verdict = 'pass') AS pass_count, ",
            "count(*) FILTER (WHERE l.verdict = 'fail') AS fail_count FROM oe_setting_out_point p ",
            "LEFT JOIN LATERAL (SELECT r.verdict FROM oe_setting_out_record r ",
            "WHERE r.point_id = p.id AND r.request_id = t.id ",
            "ORDER BY r.measured_at DESC, r.created_at DESC, r.id DESC LIMIT 1) l ON true ",
            "WHERE p.request_id = t.id) c ",
            $rest
        )
    };
}
pub(crate) use requests;

#[derive(Serialize)]
struct Listing<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

fn page(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(ctx, "limit", 1, 5000)?.unwrap_or(1000);
    Ok((offset, limit))
}

async fn list_requests(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let (offset, limit) = page(&ctx)?;
    let items: Vec<Request> =
        sqlx::query_as(requests!("WHERE t.project_id = $1 ORDER BY t.code, t.id LIMIT $2 OFFSET $3"))
            .bind(project)
            .bind(limit)
            .bind(offset)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_setting_out_request t WHERE t.project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;
    Reply::json(&Listing { items, total, offset, limit })
}

#[derive(Serialize, FromRow)]
struct Summary {
    requests: i64,
    open: i64,
    passed: i64,
    failed: i64,
    ncr_drafts: i64,
}

async fn summary(ctx: Ctx, _: Principal) -> Outcome {
    let counts: Summary = sqlx::query_as(
        "WITH asked AS (SELECT t.id FROM oe_setting_out_request t WHERE t.project_id = $1), \
         latest AS (SELECT DISTINCT ON (r.point_id) r.point_id, r.verdict, r.ncr_id FROM oe_setting_out_record r \
         WHERE r.request_id IN (SELECT id FROM asked) \
         ORDER BY r.point_id, r.measured_at DESC, r.created_at DESC, r.id DESC) \
         SELECT (SELECT count(*) FROM asked) AS requests, \
         count(*) FILTER (WHERE COALESCE(l.verdict, 'open') = 'open') AS open, \
         count(*) FILTER (WHERE l.verdict = 'pass') AS passed, \
         count(*) FILTER (WHERE l.verdict = 'fail') AS failed, \
         (SELECT count(*) FROM latest WHERE COALESCE(latest.ncr_id, '') <> '') AS ncr_drafts \
         FROM oe_setting_out_point p LEFT JOIN latest l ON l.point_id = p.id \
         WHERE p.request_id IN (SELECT id FROM asked)",
    )
    .bind(ctx.project()?)
    .fetch_one(&ctx.pool)
    .await?;
    Reply::json(&counts)
}

#[derive(Serialize, FromRow)]
struct Measured {
    id: Id,
    point_id: Id,
    measured_e: Fraction,
    measured_n: Fraction,
    measured_z: Option<Fraction>,
    de_mm: Fraction,
    dn_mm: Fraction,
    d_mm: Fraction,
    dz_mm: Option<Fraction>,
    tol_h_mm: Option<Fraction>,
    tol_v_mm: Option<Fraction>,
    verdict: String,
    instrument: String,
    control_ref: String,
    measured_by: String,
    measured_at: String,
    note: String,
    ncr_id: Option<String>,
    deviation_accepted_at: Option<String>,
    deviation_accepted_by: String,
    deviation_note: String,
}

macro_rules! records {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.point_id, t.measured_e::float8 AS measured_e, t.measured_n::float8 AS measured_n, ",
            "t.measured_z::float8 AS measured_z, t.de_mm::float8 AS de_mm, t.dn_mm::float8 AS dn_mm, ",
            "t.d_mm::float8 AS d_mm, t.dz_mm::float8 AS dz_mm, t.tol_h_mm::float8 AS tol_h_mm, ",
            "t.tol_v_mm::float8 AS tol_v_mm, t.verdict, t.instrument, t.control_ref, t.measured_by, ",
            oe_core::moment!("t.measured_at"),
            " AS measured_at, t.note, t.ncr_id, ",
            oe_core::moment!("t.deviation_accepted_at"),
            " AS deviation_accepted_at, t.deviation_accepted_by, t.deviation_note ",
            "FROM oe_setting_out_record t ",
            $rest
        )
    };
}
pub(crate) use records;

#[derive(Serialize, FromRow)]
struct Stake {
    id: Id,
    point_id: String,
    design_e: Fraction,
    design_n: Fraction,
    design_z: Option<Fraction>,
    chainage: Option<Fraction>,
    offset_m: Option<Fraction>,
    code: String,
    #[sqlx(skip)]
    verdict: String,
    #[sqlx(skip)]
    latest: Option<Measured>,
    #[sqlx(skip)]
    record_count: usize,
}

#[derive(Serialize)]
struct Detail {
    #[serde(flatten)]
    request: Request,
    stakes: Vec<Stake>,
}

/// The project of a row, checked as Python checks it. A row that is not there is Python's to word.
async fn owned(ctx: &Ctx, user: &Principal, sql: &'static str, id: &str) -> Result<(), Stop> {
    let project: Option<String> = sqlx::query_scalar(sql).bind(id).fetch_optional(&ctx.pool).await?;
    let project = project.ok_or(Stop::Forward("no such row"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await
}

async fn get_request(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("request_id")?;
    owned(&ctx, &user, "SELECT t.project_id FROM oe_setting_out_request t WHERE t.id = $1", id).await?;
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&detail(&mut db, id).await?)
}

/// A request with its stakes, each with its latest record.
async fn detail(db: &mut PgConnection, id: &str) -> Result<Detail, Stop> {
    let request: Request =
        sqlx::query_as(requests!("WHERE t.id = $1")).bind(id).fetch_one(&mut *db).await.map_err(failed)?;
    let mut stakes: Vec<Stake> = sqlx::query_as(
        "SELECT t.id, t.point_id, t.design_e::float8 AS design_e, t.design_n::float8 AS design_n, \
         t.design_z::float8 AS design_z, t.chainage::float8 AS chainage, t.offset_m::float8 AS offset_m, t.code \
         FROM oe_setting_out_point t WHERE t.request_id = $1 ORDER BY t.sort_order, t.point_id",
    )
    .bind(id)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let records: Vec<Measured> =
        sqlx::query_as(records!("WHERE t.request_id = $1 ORDER BY t.measured_at, t.created_at, t.id"))
            .bind(id)
            .fetch_all(&mut *db)
            .await
            .map_err(failed)?;
    let mut latest = std::collections::HashMap::new();
    for record in records {
        let (count, last) = latest.entry(record.point_id.0.clone()).or_insert((0, None));
        *count += 1;
        *last = Some(record);
    }
    for stake in &mut stakes {
        let (count, last) = latest.remove(&stake.id.0).unwrap_or((0, None));
        stake.verdict = last.as_ref().map_or_else(|| "open".to_owned(), |record: &Measured| record.verdict.clone());
        stake.latest = last;
        stake.record_count = count;
    }
    Ok(Detail { request, stakes })
}

async fn history(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("stake_id")?;
    owned(&ctx, &user, "SELECT t.project_id FROM oe_setting_out_point t WHERE t.id = $1", id).await?;
    let (offset, limit) = page(&ctx)?;
    let items: Vec<Measured> = sqlx::query_as(records!(
        "WHERE t.point_id = $1 ORDER BY t.measured_at DESC, t.created_at DESC, t.id DESC LIMIT $2 OFFSET $3"
    ))
    .bind(id)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_setting_out_record t WHERE t.point_id = $1")
        .bind(id)
        .fetch_one(&ctx.pool)
        .await?;
    Reply::json(&Listing { items, total, offset, limit })
}
