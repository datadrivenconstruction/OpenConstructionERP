//! RFQs and their quotes as stored: the list, one RFQ, its scope lines, its quotes and the award.
//! The comparison, the rule check, the BOQ picker and the workspace stay in Python.
//!
//! The quotes of an RFQ and the lines of a quote have no order in Python and are read without one.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment,
    page::PageQuery,
    projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::{FromRow, postgres::PgRow};

#[must_use]
pub fn module() -> Module {
    let read = "rfq.read";
    let of_project = Access::Project { permission: Some(read), rule: Rule::Shared };
    let by_record = Access::NoProject { permission: Some(read), reason: "the handler checks the project of the RFQ" };
    Module::new("rfq_bidding")
        .get("list_rfqs", "/api/v1/rfq-bidding/", of_project, State::On, rfqs)
        .get("list_bids", "/api/v1/rfq-bidding/bids/", by_record, State::On, bids)
        .get("get_bid", "/api/v1/rfq-bidding/bids/{bid_id}", by_record, State::On, bid)
        .get("get_rfq", "/api/v1/rfq-bidding/{rfq_id}", by_record, State::On, rfq)
        .get("list_rfq_lines", "/api/v1/rfq-bidding/{rfq_id}/lines/", by_record, State::On, lines)
        .get("get_rfq_award", "/api/v1/rfq-bidding/{rfq_id}/award/", by_record, State::On, award)
}

macro_rules! rfq_sql {
    ($tail:literal) => {
        concat!(
            "SELECT id, project_id, rfq_number, title, description, scope_of_work, submission_deadline, \
             currency_code, status, issued_to_contacts::text AS issued_to_contacts, evaluation_method, \
             technical_weight::text AS technical_weight, require_full_scope, created_by, \
             metadata::text AS metadata, ",
            moment!("created_at"),
            " AS created, ",
            moment!("updated_at"),
            " AS updated_at FROM oe_rfq_rfq r ",
            $tail
        )
    };
}

macro_rules! bid_sql {
    ($tail:literal) => {
        concat!(
            "SELECT id, rfq_id, bidder_contact_id, bid_amount, currency_code, submitted_at, validity_days, \
             technical_score, commercial_score, notes, is_awarded, status, is_late, admitted_by, admitted_at, \
             admission_reason, late_reason, disqualified_reason, withdrawn_at, withdrawn_reason, \
             exchange_rate::text AS exchange_rate, exchange_rate_date, exchange_rate_source, \
             metadata::text AS metadata, ",
            moment!("created_at"),
            " AS created, ",
            moment!("updated_at"),
            " AS updated_at FROM oe_rfq_bid b ",
            $tail
        )
    };
}

#[derive(FromRow, Serialize)]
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

#[derive(FromRow, Serialize)]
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

#[derive(FromRow, Serialize)]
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

#[derive(FromRow, Serialize)]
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
    #[sqlx(rename = "created")]
    created_at: String,
    updated_at: String,
}

#[derive(FromRow, Serialize)]
struct Request {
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
    #[sqlx(rename = "created")]
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Paged<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

#[derive(Serialize)]
struct Lines {
    items: Vec<Line>,
    total: usize,
}

/// The row under the id in the path. A missing one is refused by Python in its own words.
async fn one<T>(ctx: &Ctx, id: &str, sql: &'static str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    let row = sqlx::query_as(sql).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    row.ok_or(Stop::Forward("Python translates this refusal"))
}

/// The RFQ under an id, once the caller may read its project.
async fn request(ctx: &Ctx, user: &Principal, id: &str) -> Result<Request, Stop> {
    let row: Request = one(ctx, id, rfq_sql!("WHERE id = $1")).await?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    Ok(row)
}

async fn with_parts(ctx: &Ctx, mut bids: Vec<Bid>) -> Result<Vec<Bid>, Stop> {
    let ids: Vec<String> = bids.iter().map(|bid| bid.id.0.clone()).collect();
    let sql = concat!(
        "SELECT id, bid_id, rfq_line_id, description, unit, quantity::text AS quantity, \
         unit_rate::text AS unit_rate, amount::text AS amount, \
         unit_conversion_factor::text AS unit_conversion_factor, is_excluded, notes, ",
        moment!("created_at"),
        " AS created_at, ",
        moment!("updated_at"),
        " AS updated_at FROM oe_rfq_bid_line WHERE bid_id = ANY($1)"
    );
    let lines: Vec<BidLine> = sqlx::query_as(sql).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    let sql = concat!(
        "SELECT id, bid_id, kind, description, amount::text AS amount, currency_code, included_in_bid, source, ",
        moment!("created_at"),
        " AS created_at, ",
        moment!("updated_at"),
        " AS updated_at FROM oe_rfq_bid_adjustment WHERE bid_id = ANY($1)"
    );
    let adjustments: Vec<Adjustment> = sqlx::query_as(sql).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    for line in lines {
        if let Some(bid) = bids.iter_mut().find(|bid| bid.id.0 == line.bid_id.0) {
            bid.lines.push(line);
        }
    }
    for adjustment in adjustments {
        if let Some(bid) = bids.iter_mut().find(|bid| bid.id.0 == adjustment.bid_id.0) {
            bid.adjustments.push(adjustment);
        }
    }
    Ok(bids)
}

async fn scope(ctx: &Ctx, ids: &[String]) -> Result<Vec<Line>, Stop> {
    let sql = concat!(
        "SELECT id, rfq_id, line_no, code, description, unit, quantity::text AS quantity, is_optional, \
         cost_line_id, notes, metadata::text AS metadata, ",
        moment!("created_at"),
        " AS created_at, ",
        moment!("updated_at"),
        " AS updated_at FROM oe_rfq_line l WHERE rfq_id = ANY($1) ORDER BY line_no"
    );
    sqlx::query_as(sql).bind(ids).fetch_all(&ctx.pool).await.map_err(failed)
}

/// The RFQs with their scope lines and their quotes.
async fn whole(ctx: &Ctx, mut rows: Vec<Request>) -> Result<Vec<Request>, Stop> {
    let ids: Vec<String> = rows.iter().map(|row| row.id.0.clone()).collect();
    let lines = scope(ctx, &ids).await?;
    let bids: Vec<Bid> =
        sqlx::query_as(bid_sql!("WHERE rfq_id = ANY($1)")).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    let bids = with_parts(ctx, bids).await?;
    for line in lines {
        if let Some(row) = rows.iter_mut().find(|row| row.id.0 == line.rfq_id.0) {
            row.lines.push(line);
        }
    }
    for bid in bids {
        if let Some(row) = rows.iter_mut().find(|row| row.id.0 == bid.rfq_id.0) {
            row.bids.push(bid);
        }
    }
    Ok(rows)
}

async fn rfqs(ctx: Ctx, _: Principal) -> Outcome {
    let status = ask::text(&ctx, "status", 0, 1000)?;
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?;
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_rfq_rfq WHERE project_id = $1 AND ($2::text IS NULL OR status = $2)",
    )
    .bind(ctx.project()?)
    .bind(status)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    let rows: Vec<Request> = sqlx::query_as(rfq_sql!(
        "WHERE project_id = $1 AND ($2::text IS NULL OR status = $2) ORDER BY r.created_at DESC OFFSET $3 LIMIT $4"
    ))
    .bind(ctx.project()?)
    .bind(status)
    .bind(page.offset)
    .bind(page.limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Paged { items: whole(&ctx, rows).await?, total, offset: page.offset, limit: page.limit })
}

async fn rfq(ctx: Ctx, user: Principal) -> Outcome {
    let row = request(&ctx, &user, ctx.id("rfq_id")?).await?;
    Reply::json(&whole(&ctx, vec![row]).await?.pop())
}

async fn lines(ctx: Ctx, user: Principal) -> Outcome {
    let row = request(&ctx, &user, ctx.id("rfq_id")?).await?;
    let items = scope(&ctx, &[row.id.0]).await?;
    let total = items.len();
    Reply::json(&Lines { items, total })
}

async fn bids(ctx: Ctx, user: Principal) -> Outcome {
    let id = ask::required(ask::id(&ctx, "rfq_id")?)?;
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?;
    let row = request(&ctx, &user, id).await?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_rfq_bid WHERE rfq_id = $1")
        .bind(&row.id.0)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let rows: Vec<Bid> = sqlx::query_as(bid_sql!("WHERE rfq_id = $1 ORDER BY b.created_at DESC OFFSET $2 LIMIT $3"))
        .bind(&row.id.0)
        .bind(page.offset)
        .bind(page.limit)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Paged { items: with_parts(&ctx, rows).await?, total, offset: page.offset, limit: page.limit })
}

async fn bid(ctx: Ctx, user: Principal) -> Outcome {
    let row: Bid = one(&ctx, ctx.id("bid_id")?, bid_sql!("WHERE id = $1")).await?;
    request(&ctx, &user, &row.rfq_id.0).await?;
    Reply::json(&with_parts(&ctx, vec![row]).await?.pop())
}

#[derive(FromRow, Serialize)]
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

async fn award(ctx: Ctx, user: Principal) -> Outcome {
    let row = request(&ctx, &user, ctx.id("rfq_id")?).await?;
    let sql = concat!(
        "SELECT id, rfq_id, bid_id, awarded_by, awarded_at, method, reason, recommended_bid_id, is_override, \
         awarded_amount::text AS awarded_amount, awarded_currency, basis::text AS basis, ",
        moment!("created_at"),
        " AS created_at, ",
        moment!("updated_at"),
        " AS updated_at FROM oe_rfq_award WHERE rfq_id = $1"
    );
    let found: Award = one(&ctx, &row.id.0, sql).await?;
    Reply::json(&found)
}
