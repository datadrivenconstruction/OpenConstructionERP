//! The requests for quotation under `/tenders/rfq`: the records, the award and the ranking.
//!
//! A path id may be the id of the canonical copy of a record, which Python translates; an id
//! that names no request here is therefore left to Python.

use http::StatusCode;
use oe_core::{
    Ctx, Money, Outcome, PageQuery, Principal, Refusal, Reply, Rule, Stop, ask,
    json::{list as stored_list, record},
    moment, projects,
    text::id,
};
use serde::{Serialize, Serializer};
use serde_json::{Map, Value};

use crate::rfq_compare::compare;

/// A decimal written in full, Python's `format(value, "f")`.
#[derive(Debug, Clone, Copy)]
pub(crate) struct Plain(pub Money);

impl Serialize for Plain {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.collect_str(&self.0.0)
    }
}

#[derive(sqlx::FromRow)]
pub(crate) struct LineRow {
    pub id: String,
    pub rfq_id: String,
    pub line_no: i32,
    pub code: Option<String>,
    pub description: String,
    pub unit: String,
    pub quantity: Money,
    pub is_optional: bool,
    cost_line_id: Option<String>,
    notes: Option<String>,
    pub metadata: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Line {
    id: String,
    rfq_id: String,
    line_no: i32,
    code: Option<String>,
    description: String,
    unit: String,
    quantity: Plain,
    is_optional: bool,
    cost_line_id: Option<String>,
    notes: Option<String>,
    metadata: Map<String, Value>,
    created_at: String,
    updated_at: String,
}

impl Line {
    fn new(row: LineRow) -> Result<Self, Stop> {
        Ok(Self {
            id: id(row.id)?,
            rfq_id: id(row.rfq_id)?,
            line_no: row.line_no,
            code: row.code,
            description: row.description,
            unit: row.unit,
            quantity: Plain(row.quantity),
            is_optional: row.is_optional,
            cost_line_id: row.cost_line_id.map(id).transpose()?,
            notes: row.notes,
            metadata: record(&row.metadata)?,
            created_at: row.created_at,
            updated_at: row.updated_at,
        })
    }
}

#[derive(sqlx::FromRow)]
pub(crate) struct PriceRow {
    pub id: String,
    pub bid_id: String,
    pub rfq_line_id: Option<String>,
    description: Option<String>,
    pub unit: String,
    quantity: Money,
    unit_rate: Money,
    pub amount: Money,
    pub unit_conversion_factor: Option<Money>,
    pub is_excluded: bool,
    notes: Option<String>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Price {
    id: String,
    bid_id: String,
    rfq_line_id: Option<String>,
    description: Option<String>,
    unit: String,
    quantity: Plain,
    unit_rate: Plain,
    amount: Plain,
    unit_conversion_factor: Option<Plain>,
    is_excluded: bool,
    notes: Option<String>,
    created_at: String,
    updated_at: String,
}

impl Price {
    fn new(row: PriceRow) -> Result<Self, Stop> {
        Ok(Self {
            id: id(row.id)?,
            bid_id: id(row.bid_id)?,
            rfq_line_id: row.rfq_line_id.map(id).transpose()?,
            description: row.description,
            unit: row.unit,
            quantity: Plain(row.quantity),
            unit_rate: Plain(row.unit_rate),
            amount: Plain(row.amount),
            unit_conversion_factor: row.unit_conversion_factor.map(Plain),
            is_excluded: row.is_excluded,
            notes: row.notes,
            created_at: row.created_at,
            updated_at: row.updated_at,
        })
    }
}

#[derive(sqlx::FromRow)]
pub(crate) struct AdjustmentRow {
    id: String,
    pub bid_id: String,
    kind: String,
    description: Option<String>,
    pub amount: Money,
    pub currency_code: String,
    pub included_in_bid: bool,
    source: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Adjustment {
    id: String,
    bid_id: String,
    kind: String,
    description: Option<String>,
    amount: Plain,
    currency_code: String,
    included_in_bid: bool,
    source: String,
    created_at: String,
    updated_at: String,
}

impl Adjustment {
    fn new(row: AdjustmentRow) -> Result<Self, Stop> {
        Ok(Self {
            id: id(row.id)?,
            bid_id: id(row.bid_id)?,
            kind: row.kind,
            description: row.description,
            amount: Plain(row.amount),
            currency_code: row.currency_code,
            included_in_bid: row.included_in_bid,
            source: row.source,
            created_at: row.created_at,
            updated_at: row.updated_at,
        })
    }
}

#[derive(sqlx::FromRow)]
pub(crate) struct BidRow {
    pub id: String,
    pub rfq_id: String,
    pub bidder_contact_id: String,
    pub bid_amount: String,
    pub currency_code: String,
    pub submitted_at: Option<String>,
    pub validity_days: i32,
    pub technical_score: Option<String>,
    commercial_score: Option<String>,
    notes: Option<String>,
    is_awarded: bool,
    pub status: String,
    pub is_late: bool,
    admitted_by: Option<String>,
    pub admitted_at: Option<String>,
    admission_reason: Option<String>,
    late_reason: Option<String>,
    disqualified_reason: Option<String>,
    withdrawn_at: Option<String>,
    withdrawn_reason: Option<String>,
    pub exchange_rate: Option<Money>,
    exchange_rate_date: Option<String>,
    exchange_rate_source: Option<String>,
    pub metadata: String,
    created_at: String,
    updated_at: String,
}

/// A quote with the prices and adjustments stored under it.
pub(crate) struct Quote {
    pub bid: BidRow,
    pub prices: Vec<PriceRow>,
    pub adjustments: Vec<AdjustmentRow>,
}

#[derive(Serialize)]
struct Bid {
    id: String,
    rfq_id: String,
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
    admitted_by: Option<String>,
    admitted_at: Option<String>,
    admission_reason: Option<String>,
    late_reason: Option<String>,
    disqualified_reason: Option<String>,
    withdrawn_at: Option<String>,
    withdrawn_reason: Option<String>,
    exchange_rate: Option<Plain>,
    exchange_rate_date: Option<String>,
    exchange_rate_source: Option<String>,
    lines: Vec<Price>,
    adjustments: Vec<Adjustment>,
    metadata: Map<String, Value>,
    created_at: String,
    updated_at: String,
}

impl Bid {
    fn new(quote: Quote) -> Result<Self, Stop> {
        let row = quote.bid;
        Ok(Self {
            id: id(row.id)?,
            rfq_id: id(row.rfq_id)?,
            bidder_contact_id: row.bidder_contact_id,
            bid_amount: row.bid_amount,
            currency_code: row.currency_code,
            submitted_at: row.submitted_at,
            validity_days: row.validity_days,
            technical_score: row.technical_score,
            commercial_score: row.commercial_score,
            notes: row.notes,
            is_awarded: row.is_awarded,
            status: row.status,
            is_late: row.is_late,
            admitted_by: row.admitted_by.map(id).transpose()?,
            admitted_at: row.admitted_at,
            admission_reason: row.admission_reason,
            late_reason: row.late_reason,
            disqualified_reason: row.disqualified_reason,
            withdrawn_at: row.withdrawn_at,
            withdrawn_reason: row.withdrawn_reason,
            exchange_rate: row.exchange_rate.map(Plain),
            exchange_rate_date: row.exchange_rate_date,
            exchange_rate_source: row.exchange_rate_source,
            lines: quote.prices.into_iter().map(Price::new).collect::<Result<_, _>>()?,
            adjustments: quote.adjustments.into_iter().map(Adjustment::new).collect::<Result<_, _>>()?,
            metadata: record(&row.metadata)?,
            created_at: row.created_at,
            updated_at: row.updated_at,
        })
    }
}

#[derive(sqlx::FromRow)]
pub(crate) struct RfqRow {
    pub id: String,
    project_id: String,
    pub rfq_number: String,
    title: String,
    description: Option<String>,
    scope_of_work: Option<String>,
    submission_deadline: Option<String>,
    pub currency_code: String,
    status: String,
    issued_to_contacts: String,
    pub evaluation_method: String,
    pub technical_weight: Money,
    pub require_full_scope: bool,
    created_by: Option<String>,
    metadata: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Rfq {
    id: String,
    project_id: String,
    rfq_number: String,
    title: String,
    description: Option<String>,
    scope_of_work: Option<String>,
    submission_deadline: Option<String>,
    currency_code: String,
    status: String,
    issued_to_contacts: Vec<String>,
    evaluation_method: String,
    technical_weight: Plain,
    require_full_scope: bool,
    created_by: Option<String>,
    metadata: Map<String, Value>,
    lines: Vec<Line>,
    bids: Vec<Bid>,
    created_at: String,
    updated_at: String,
}

impl Rfq {
    fn new(row: RfqRow, lines: Vec<LineRow>, quotes: Vec<Quote>) -> Result<Self, Stop> {
        let contacts = stored_list(&row.issued_to_contacts)?
            .into_iter()
            .map(|contact| match contact {
                Value::String(contact) => Ok(contact),
                _ => Err(Stop::Forward("a contact that is no text")),
            })
            .collect::<Result<_, _>>()?;
        Ok(Self {
            id: id(row.id)?,
            project_id: id(row.project_id)?,
            rfq_number: row.rfq_number,
            title: row.title,
            description: row.description,
            scope_of_work: row.scope_of_work,
            submission_deadline: row.submission_deadline,
            currency_code: row.currency_code,
            status: row.status,
            issued_to_contacts: contacts,
            evaluation_method: row.evaluation_method,
            technical_weight: Plain(row.technical_weight),
            require_full_scope: row.require_full_scope,
            created_by: row.created_by.map(id).transpose()?,
            metadata: record(&row.metadata)?,
            lines: lines.into_iter().map(Line::new).collect::<Result<_, _>>()?,
            bids: quotes.into_iter().map(Bid::new).collect::<Result<_, _>>()?,
            created_at: row.created_at,
            updated_at: row.updated_at,
        })
    }
}

macro_rules! timed {
    ($columns:literal, $rest:literal) => {
        concat!(
            "SELECT ",
            $columns,
            ", ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM ",
            $rest
        )
    };
}

macro_rules! requests {
    ($rest:literal) => {
        timed!(
            "t.id, t.project_id, t.rfq_number, t.title, t.description, t.scope_of_work, t.submission_deadline, \
             t.currency_code, t.status, t.issued_to_contacts::text AS issued_to_contacts, t.evaluation_method, \
             t.technical_weight, t.require_full_scope, t.created_by, t.metadata::text AS metadata",
            $rest
        )
    };
}

macro_rules! quotes {
    ($rest:literal) => {
        timed!(
            "t.id, t.rfq_id, t.bidder_contact_id, t.bid_amount, t.currency_code, t.submitted_at, t.validity_days, \
             t.technical_score, t.commercial_score, t.notes, t.is_awarded, t.status, t.is_late, t.admitted_by, \
             t.admitted_at, t.admission_reason, t.late_reason, t.disqualified_reason, t.withdrawn_at, \
             t.withdrawn_reason, t.exchange_rate, t.exchange_rate_date, t.exchange_rate_source, \
             t.metadata::text AS metadata",
            $rest
        )
    };
}

const OF_PROJECT: &str = requests!(
    "oe_rfq_rfq t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) \
     ORDER BY t.created_at DESC LIMIT $3 OFFSET $4"
);
const ONE: &str = requests!("oe_rfq_rfq t WHERE t.id = $1");
const LINES: &str = timed!(
    "t.id, t.rfq_id, t.line_no, t.code, t.description, t.unit, t.quantity, t.is_optional, t.cost_line_id, \
     t.notes, t.metadata::text AS metadata",
    "oe_rfq_line t WHERE t.rfq_id = ANY($1) ORDER BY t.line_no"
);
const QUOTES_OF: &str = quotes!("oe_rfq_bid t WHERE t.rfq_id = ANY($1)");
const QUOTE: &str = quotes!("oe_rfq_bid t WHERE t.id = $1");
const PAGE_OF_QUOTES: &str = quotes!("oe_rfq_bid t WHERE t.rfq_id = $1 ORDER BY t.created_at DESC LIMIT $2 OFFSET $3");
const PRICES: &str = timed!(
    "t.id, t.bid_id, t.rfq_line_id, t.description, t.unit, t.quantity, t.unit_rate, t.amount, \
     t.unit_conversion_factor, t.is_excluded, t.notes",
    "oe_rfq_bid_line t WHERE t.bid_id = ANY($1)"
);
const ADJUSTMENTS: &str = timed!(
    "t.id, t.bid_id, t.kind, t.description, t.amount, t.currency_code, t.included_in_bid, t.source",
    "oe_rfq_bid_adjustment t WHERE t.bid_id = ANY($1)"
);

/// The items under each of `parents`, keeping the order the database gave them.
fn under<T>(parents: &[String], items: Vec<T>, parent: impl Fn(&T) -> &str) -> Vec<Vec<T>> {
    let mut groups: Vec<Vec<T>> = parents.iter().map(|_| Vec::new()).collect();
    let place: std::collections::HashMap<&str, usize> =
        parents.iter().enumerate().map(|(at, id)| (id.as_str(), at)).collect();
    for item in items {
        if let Some(at) = place.get(parent(&item)) {
            groups[*at].push(item);
        }
    }
    groups
}

/// Each quote with what is stored under it.
async fn filled(ctx: &Ctx, bids: Vec<BidRow>) -> Result<Vec<Quote>, Stop> {
    let ids: Vec<String> = bids.iter().map(|bid| bid.id.clone()).collect();
    let prices: Vec<PriceRow> = sqlx::query_as(PRICES).bind(&ids).fetch_all(&ctx.pool).await?;
    let adjustments: Vec<AdjustmentRow> = sqlx::query_as(ADJUSTMENTS).bind(&ids).fetch_all(&ctx.pool).await?;
    let prices = under(&ids, prices, |price| &price.bid_id);
    let adjustments = under(&ids, adjustments, |adjustment| &adjustment.bid_id);
    Ok(bids
        .into_iter()
        .zip(prices)
        .zip(adjustments)
        .map(|((bid, prices), adjustments)| Quote { bid, prices, adjustments })
        .collect())
}

async fn lines_under(ctx: &Ctx, requests: &[String]) -> Result<Vec<LineRow>, Stop> {
    Ok(sqlx::query_as(LINES).bind(requests).fetch_all(&ctx.pool).await?)
}

async fn quotes_under(ctx: &Ctx, requests: &[String]) -> Result<Vec<Quote>, Stop> {
    let bids: Vec<BidRow> = sqlx::query_as(QUOTES_OF).bind(requests).fetch_all(&ctx.pool).await?;
    filled(ctx, bids).await
}

/// The request, if the caller may open its project.
async fn opened(ctx: &Ctx, user: &Principal, request: &str) -> Result<(), Stop> {
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_rfq_rfq WHERE id = $1")
        .bind(request)
        .fetch_optional(&ctx.pool)
        .await?;
    let project = project.ok_or(Stop::Forward("an id that may be an older one"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(())
}

pub(crate) struct Filter<'a> {
    page: PageQuery,
    status: Option<&'a str>,
}

impl<'a> Filter<'a> {
    pub(crate) fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let status = ctx.query("status");
        if status.is_some_and(|status| status.contains('\0')) {
            return Err(Stop::Forward("a filter that the database refuses"));
        }
        Ok(Self { page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?, status })
    }
}

#[derive(Serialize)]
struct Items<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

pub(crate) async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let filter = Filter::read(&ctx)?;
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_rfq_rfq WHERE project_id = $1 AND ($2::text IS NULL OR status = $2)",
    )
    .bind(project)
    .bind(filter.status)
    .fetch_one(&ctx.pool)
    .await?;
    let rows: Vec<RfqRow> = sqlx::query_as(OF_PROJECT)
        .bind(project)
        .bind(filter.status)
        .bind(filter.page.limit)
        .bind(filter.page.offset)
        .fetch_all(&ctx.pool)
        .await?;
    let ids: Vec<String> = rows.iter().map(|row| row.id.clone()).collect();
    let lines = under(&ids, lines_under(&ctx, &ids).await?, |line| &line.rfq_id);
    let quotes = under(&ids, quotes_under(&ctx, &ids).await?, |quote| &quote.bid.rfq_id);
    let items = rows
        .into_iter()
        .zip(lines)
        .zip(quotes)
        .map(|((row, lines), quotes)| Rfq::new(row, lines, quotes))
        .collect::<Result<_, _>>()?;
    Reply::json(&Items { items, total, offset: filter.page.offset, limit: filter.page.limit })
}

/// The request of the path with its scope and its quotes.
async fn whole(ctx: &Ctx, user: &Principal) -> Result<(RfqRow, Vec<LineRow>, Vec<Quote>), Stop> {
    let request = ctx.id("rfq_id")?;
    opened(ctx, user, request).await?;
    let row: RfqRow = sqlx::query_as(ONE).bind(request).fetch_one(&ctx.pool).await?;
    let ids = [row.id.clone()];
    let lines = lines_under(ctx, &ids).await?;
    let quotes = quotes_under(ctx, &ids).await?;
    Ok((row, lines, quotes))
}

pub(crate) async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let (row, lines, quotes) = whole(&ctx, &user).await?;
    Reply::json(&Rfq::new(row, lines, quotes)?)
}

pub(crate) async fn comparison(ctx: Ctx, user: Principal) -> Outcome {
    let (row, lines, quotes) = whole(&ctx, &user).await?;
    Reply::json(&compare(&row, &lines, &quotes)?)
}

#[derive(Serialize)]
struct Lines {
    items: Vec<Line>,
    total: usize,
}

pub(crate) async fn lines(ctx: Ctx, user: Principal) -> Outcome {
    let request = ctx.id("rfq_id")?;
    opened(&ctx, &user, request).await?;
    let rows = lines_under(&ctx, &[request.to_owned()]).await?;
    let items: Vec<Line> = rows.into_iter().map(Line::new).collect::<Result<_, _>>()?;
    Reply::json(&Lines { total: items.len(), items })
}

pub(crate) async fn bids(ctx: Ctx, user: Principal) -> Outcome {
    let request = ask::required(ask::id(&ctx, "rfq_id")?)?;
    let page = bid_page(&ctx)?;
    opened(&ctx, &user, request).await?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_rfq_bid WHERE rfq_id = $1")
        .bind(request)
        .fetch_one(&ctx.pool)
        .await?;
    let rows: Vec<BidRow> =
        sqlx::query_as(PAGE_OF_QUOTES).bind(request).bind(page.limit).bind(page.offset).fetch_all(&ctx.pool).await?;
    let items = filled(&ctx, rows).await?.into_iter().map(Bid::new).collect::<Result<_, _>>()?;
    Reply::json(&Items { items, total, offset: page.offset, limit: page.limit })
}

pub(crate) fn bid_page(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)
}

pub(crate) async fn bid(ctx: Ctx, user: Principal) -> Outcome {
    let bid = ctx.id("bid_id")?;
    let row: Option<BidRow> = sqlx::query_as(QUOTE).bind(bid).fetch_optional(&ctx.pool).await?;
    let row = row.ok_or(Stop::Forward("an id that may be an older one"))?;
    opened(&ctx, &user, &row.rfq_id).await?;
    let quote = filled(&ctx, vec![row]).await?.pop().ok_or(Stop::Forward("a quote that went away"))?;
    Reply::json(&Bid::new(quote)?)
}

#[derive(sqlx::FromRow)]
struct AwardRow {
    id: String,
    rfq_id: String,
    bid_id: String,
    awarded_by: Option<String>,
    awarded_at: String,
    method: String,
    reason: Option<String>,
    recommended_bid_id: Option<String>,
    is_override: bool,
    awarded_amount: Money,
    awarded_currency: String,
    basis: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Award {
    id: String,
    rfq_id: String,
    bid_id: String,
    awarded_by: Option<String>,
    awarded_at: String,
    method: String,
    reason: Option<String>,
    recommended_bid_id: Option<String>,
    is_override: bool,
    awarded_amount: Plain,
    awarded_currency: String,
    basis: Map<String, Value>,
    created_at: String,
    updated_at: String,
}

const AWARD: &str = timed!(
    "t.id, t.rfq_id, t.bid_id, t.awarded_by, t.awarded_at, t.method, t.reason, t.recommended_bid_id, \
     t.is_override, t.awarded_amount, t.awarded_currency, t.basis::text AS basis",
    "oe_rfq_award t WHERE t.rfq_id = $1"
);

pub(crate) async fn award(ctx: Ctx, user: Principal) -> Outcome {
    let request = ctx.id("rfq_id")?;
    opened(&ctx, &user, request).await?;
    let row: Option<AwardRow> = sqlx::query_as(AWARD).bind(request).fetch_optional(&ctx.pool).await?;
    let row = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "This RFQ has not been awarded"))?;
    Reply::json(&Award {
        id: id(row.id)?,
        rfq_id: id(row.rfq_id)?,
        bid_id: id(row.bid_id)?,
        awarded_by: row.awarded_by.map(id).transpose()?,
        awarded_at: row.awarded_at,
        method: row.method,
        reason: row.reason,
        recommended_bid_id: row.recommended_bid_id.map(id).transpose()?,
        is_override: row.is_override,
        awarded_amount: Plain(row.awarded_amount),
        awarded_currency: row.awarded_currency,
        basis: record(&row.basis)?,
        created_at: row.created_at,
        updated_at: row.updated_at,
    })
}
