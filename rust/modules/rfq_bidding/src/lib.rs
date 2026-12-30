//! Requests for quotation with their scope lines, the quotes against them and the award.
//!
//! The comparison of the quotes stays with Python.

use std::collections::HashMap;

use oe_core::{
    Access, Ctx, Db, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;

const PERMISSION: Option<&str> = Some("rfq.read");

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: PERMISSION, rule: Rule::Shared };
    let by_record = Access::NoProject { permission: PERMISSION, reason: "the handler checks the project of the RFQ" };
    Module::new("rfq_bidding")
        .get("list_rfqs", "/api/v1/rfq-bidding/", of_project, State::On, list_rfqs)
        .get("list_bids", "/api/v1/rfq-bidding/bids/", by_record, State::On, list_bids)
        .get("get_bid", "/api/v1/rfq-bidding/bids/{bid_id}", by_record, State::On, get_bid)
        .get("get_rfq", "/api/v1/rfq-bidding/{rfq_id}", by_record, State::On, get_rfq)
        .get("get_award", "/api/v1/rfq-bidding/{rfq_id}/award/", by_record, State::On, get_award)
        .get("list_lines", "/api/v1/rfq-bidding/{rfq_id}/lines/", by_record, State::On, list_lines)
}

#[derive(Serialize, FromRow)]
struct Rfq {
    id: Id,
    project_id: Id,
    rfq_number: String,
    title: String,
    description: Option<String>,
    scope_of_work: Option<String>,
    submission_deadline: Option<String>,
    currency_code: String,
    status: String,
    issued_to_contacts: Stored<Vec<String>>,
    evaluation_method: String,
    technical_weight: String,
    require_full_scope: bool,
    created_by: Option<Id>,
    metadata: Stored<Record>,
    #[sqlx(skip)]
    lines: Vec<Line>,
    #[sqlx(skip)]
    bids: Vec<Bid>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Line {
    id: Id,
    rfq_id: Id,
    line_no: i32,
    code: Option<String>,
    description: String,
    unit: String,
    quantity: String,
    is_optional: bool,
    cost_line_id: Option<Id>,
    notes: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Bid {
    id: Id,
    rfq_id: Id,
    bidder_contact_id: String,
    bid_amount: String,
    currency_code: String,
    submitted_at: Option<String>,
    validity_days: i32,
    technical_score: Option<String>,
    commercial_score: Option<String>,
    notes: Option<String>,
    is_awarded: bool,
    status: String,
    is_late: bool,
    admitted_by: Option<Id>,
    admitted_at: Option<String>,
    admission_reason: Option<String>,
    late_reason: Option<String>,
    disqualified_reason: Option<String>,
    withdrawn_at: Option<String>,
    withdrawn_reason: Option<String>,
    exchange_rate: Option<String>,
    exchange_rate_date: Option<String>,
    exchange_rate_source: Option<String>,
    #[sqlx(skip)]
    lines: Vec<BidLine>,
    #[sqlx(skip)]
    adjustments: Vec<Adjustment>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct BidLine {
    id: Id,
    bid_id: Id,
    rfq_line_id: Option<Id>,
    description: Option<String>,
    unit: String,
    quantity: String,
    unit_rate: String,
    amount: String,
    unit_conversion_factor: Option<String>,
    is_excluded: bool,
    notes: Option<String>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Adjustment {
    id: Id,
    bid_id: Id,
    kind: String,
    description: Option<String>,
    amount: String,
    currency_code: String,
    included_in_bid: bool,
    source: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Award {
    id: Id,
    rfq_id: Id,
    bid_id: Id,
    awarded_by: Option<Id>,
    awarded_at: String,
    method: String,
    reason: Option<String>,
    recommended_bid_id: Option<Id>,
    is_override: bool,
    awarded_amount: String,
    awarded_currency: String,
    basis: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! times {
    () => {
        concat!(moment!("t.created_at"), " AS created_at, ", moment!("t.updated_at"), " AS updated_at")
    };
}

macro_rules! rfqs {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, t.project_id, t.rfq_number, t.title, t.description, t.scope_of_work, \
             t.submission_deadline, t.currency_code, t.status, t.issued_to_contacts::text AS issued_to_contacts, \
             t.evaluation_method, t.technical_weight::text AS technical_weight, t.require_full_scope, \
             t.created_by, t.metadata::text AS metadata, ",
            times!(),
            " FROM oe_rfq_rfq t ",
            $tail
        )
    };
}

macro_rules! lines {
    () => {
        concat!(
            "SELECT t.id, t.rfq_id, t.line_no, t.code, t.description, t.unit, t.quantity::text AS quantity, \
             t.is_optional, t.cost_line_id, t.notes, t.metadata::text AS metadata, ",
            times!(),
            " FROM oe_rfq_line t WHERE t.rfq_id = ANY($1) ORDER BY t.line_no"
        )
    };
}

macro_rules! bids {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, t.rfq_id, t.bidder_contact_id, t.bid_amount, t.currency_code, t.submitted_at, \
             t.validity_days, t.technical_score, t.commercial_score, t.notes, t.is_awarded, t.status, \
             t.is_late, t.admitted_by, t.admitted_at, t.admission_reason, t.late_reason, \
             t.disqualified_reason, t.withdrawn_at, t.withdrawn_reason, t.exchange_rate::text AS exchange_rate, \
             t.exchange_rate_date, t.exchange_rate_source, t.metadata::text AS metadata, ",
            times!(),
            " FROM oe_rfq_bid t ",
            $tail
        )
    };
}

/// The children of each parent, in the order they were read.
fn grouped<T>(rows: Vec<T>, parent: impl Fn(&T) -> String) -> HashMap<String, Vec<T>> {
    let mut groups: HashMap<String, Vec<T>> = HashMap::new();
    for row in rows {
        groups.entry(parent(&row)).or_default().push(row);
    }
    groups
}

async fn lines_of(pool: &Db, rfqs: &[String]) -> Result<Vec<Line>, Stop> {
    sqlx::query_as(lines!()).bind(rfqs).fetch_all(pool).await.map_err(failed)
}

/// Fills in the priced lines and the adjustments of each quote.
async fn complete(pool: &Db, bids: &mut [Bid]) -> Result<(), Stop> {
    let ids: Vec<String> = bids.iter().map(|bid| bid.id.0.clone()).collect();
    let lines: Vec<BidLine> = sqlx::query_as(concat!(
        "SELECT t.id, t.bid_id, t.rfq_line_id, t.description, t.unit, t.quantity::text AS quantity, \
         t.unit_rate::text AS unit_rate, t.amount::text AS amount, \
         t.unit_conversion_factor::text AS unit_conversion_factor, t.is_excluded, t.notes, ",
        times!(),
        " FROM oe_rfq_bid_line t WHERE t.bid_id = ANY($1)"
    ))
    .bind(&ids)
    .fetch_all(pool)
    .await
    .map_err(failed)?;
    let adjustments: Vec<Adjustment> = sqlx::query_as(concat!(
        "SELECT t.id, t.bid_id, t.kind, t.description, t.amount::text AS amount, t.currency_code, \
         t.included_in_bid, t.source, ",
        times!(),
        " FROM oe_rfq_bid_adjustment t WHERE t.bid_id = ANY($1)"
    ))
    .bind(&ids)
    .fetch_all(pool)
    .await
    .map_err(failed)?;
    let mut lines = grouped(lines, |line| line.bid_id.0.clone());
    let mut adjustments = grouped(adjustments, |one| one.bid_id.0.clone());
    for bid in bids {
        bid.lines = lines.remove(&bid.id.0).unwrap_or_default();
        bid.adjustments = adjustments.remove(&bid.id.0).unwrap_or_default();
    }
    Ok(())
}

/// Fills in the scope lines and the quotes of each request.
async fn whole_rfqs(pool: &Db, rfqs: &mut [Rfq]) -> Result<(), Stop> {
    let ids: Vec<String> = rfqs.iter().map(|rfq| rfq.id.0.clone()).collect();
    let mut bids: Vec<Bid> =
        sqlx::query_as(bids!("WHERE t.rfq_id = ANY($1)")).bind(&ids).fetch_all(pool).await.map_err(failed)?;
    complete(pool, &mut bids).await?;
    let mut bids = grouped(bids, |bid| bid.rfq_id.0.clone());
    let mut lines = grouped(lines_of(pool, &ids).await?, |line| line.rfq_id.0.clone());
    for rfq in rfqs {
        rfq.lines = lines.remove(&rfq.id.0).unwrap_or_default();
        rfq.bids = bids.remove(&rfq.id.0).unwrap_or_default();
    }
    Ok(())
}

/// Offset and limit of a listing.
fn page(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::from(i32::MAX))?.unwrap_or(0);
    let limit = ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50);
    Ok((offset, limit))
}

/// Refuses an unknown request, then whoever may not see its project.
async fn pass(ctx: &Ctx, user: &Principal, rfq: &str) -> Result<(), Stop> {
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_rfq_rfq WHERE id = $1")
        .bind(rfq)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let project = project.ok_or(Stop::Forward("Python translates this refusal"))?;
    if user.is_admin() {
        return Ok(());
    }
    projects::check(&ctx.pool, &project, user, Rule::Shared).await
}

#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn list_rfqs(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let status = ctx.query("status");
    if status.is_some_and(|status| status.contains('\0')) {
        return Err(Stop::Forward("a filter the database refuses"));
    }
    let (offset, limit) = page(&ctx)?;
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_rfq_rfq WHERE project_id = $1 AND ($2::text IS NULL OR status = $2)",
    )
    .bind(project)
    .bind(status)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut items: Vec<Rfq> = sqlx::query_as(rfqs!(
        "WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) ORDER BY t.created_at DESC OFFSET $3 LIMIT $4"
    ))
    .bind(project)
    .bind(status)
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    whole_rfqs(&ctx.pool, &mut items).await?;
    Reply::json(&Page { items, total, offset, limit })
}

async fn list_bids(ctx: Ctx, user: Principal) -> Outcome {
    let rfq = ask::required(ask::id(&ctx, "rfq_id")?)?;
    let (offset, limit) = page(&ctx)?;
    pass(&ctx, &user, rfq).await?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_rfq_bid WHERE rfq_id = $1")
        .bind(rfq)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut items: Vec<Bid> =
        sqlx::query_as(bids!("WHERE t.rfq_id = $1 ORDER BY t.created_at DESC OFFSET $2 LIMIT $3"))
            .bind(rfq)
            .bind(offset)
            .bind(limit)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    complete(&ctx.pool, &mut items).await?;
    Reply::json(&Page { items, total, offset, limit })
}

async fn get_bid(ctx: Ctx, user: Principal) -> Outcome {
    let bid = ctx.id("bid_id")?;
    let mut rows: Vec<Bid> =
        sqlx::query_as(bids!("WHERE t.id = $1")).bind(bid).fetch_all(&ctx.pool).await.map_err(failed)?;
    let Some(rfq) = rows.first().map(|row| row.rfq_id.0.clone()) else {
        return Err(Stop::Forward("Python translates this refusal"));
    };
    pass(&ctx, &user, &rfq).await?;
    complete(&ctx.pool, &mut rows).await?;
    Reply::json(&rows.pop())
}

async fn get_rfq(ctx: Ctx, user: Principal) -> Outcome {
    let rfq = ctx.id("rfq_id")?;
    pass(&ctx, &user, rfq).await?;
    let mut rows: Vec<Rfq> =
        sqlx::query_as(rfqs!("WHERE t.id = $1")).bind(rfq).fetch_all(&ctx.pool).await.map_err(failed)?;
    whole_rfqs(&ctx.pool, &mut rows).await?;
    Reply::json(&rows.pop())
}

#[derive(Serialize)]
struct Lines {
    items: Vec<Line>,
    total: usize,
}

async fn list_lines(ctx: Ctx, user: Principal) -> Outcome {
    let rfq = ctx.id("rfq_id")?;
    pass(&ctx, &user, rfq).await?;
    let items = lines_of(&ctx.pool, &[rfq.to_owned()]).await?;
    let total = items.len();
    Reply::json(&Lines { items, total })
}

async fn get_award(ctx: Ctx, user: Principal) -> Outcome {
    let rfq = ctx.id("rfq_id")?;
    pass(&ctx, &user, rfq).await?;
    let award: Option<Award> = sqlx::query_as(concat!(
        "SELECT t.id, t.rfq_id, t.bid_id, t.awarded_by, t.awarded_at, t.method, t.reason, t.recommended_bid_id, \
         t.is_override, t.awarded_amount::text AS awarded_amount, t.awarded_currency, t.basis::text AS basis, ",
        times!(),
        " FROM oe_rfq_award t WHERE t.rfq_id = $1"
    ))
    .bind(rfq)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&award.ok_or(Stop::Forward("not awarded, Python words the refusal"))?)
}
