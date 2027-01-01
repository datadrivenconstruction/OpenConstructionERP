//! Comparing the bids of a package: the header, the table, the plugs and the line matrix.

use oe_core::{
    Ctx, Money, Outcome, PageQuery, Principal, Reply, Stop, moment,
    stored::{Record, read},
    text::id,
};
use rust_decimal::Decimal;
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::PgConnection;

use crate::{
    compared, opened,
    records::{Bidder, Line, OF_SUBMISSIONS, SubmissionLine, bidders_of, lines_of},
};

#[derive(sqlx::FromRow)]
pub(crate) struct HeaderRow {
    id: String,
    package_id: String,
    computed_at: Option<String>,
    normalized_low: Money,
    normalized_high: Money,
    technical_scoring_rule: String,
    commercial_weight_pct: i32,
    technical_weight_pct: i32,
    recommended_bidder_id: Option<String>,
    recommended_reason: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
pub(crate) struct Header {
    id: String,
    package_id: String,
    computed_at: Option<String>,
    normalized_low: Money,
    normalized_high: Money,
    technical_scoring_rule: Map<String, Value>,
    commercial_weight_pct: i32,
    technical_weight_pct: i32,
    recommended_bidder_id: Option<String>,
    recommended_reason: String,
    created_at: String,
    updated_at: String,
}

pub(crate) const HEADER: &str = concat!(
    "SELECT c.id, c.package_id, c.computed_at, c.normalized_low, c.normalized_high, ",
    "c.technical_scoring_rule::text AS technical_scoring_rule, c.commercial_weight_pct, c.technical_weight_pct, ",
    "c.recommended_bidder_id, c.recommended_reason, ",
    moment!("c.created_at"),
    " AS created_at, ",
    moment!("c.updated_at"),
    " AS updated_at FROM oe_bid_management_comparison c WHERE c.package_id = $1"
);

pub(crate) async fn comparison(ctx: Ctx, user: Principal) -> Outcome {
    let package = ctx.id("package_id")?;
    opened(&ctx, &user, package).await?;
    let row: Option<HeaderRow> = sqlx::query_as(HEADER).bind(package).fetch_optional(&ctx.pool).await?;
    Reply::json(&row.map(Header::new).transpose()?)
}

/// The comparison of a package as the transaction of a write has left it.
pub(crate) async fn reread(db: &mut PgConnection, package: &str) -> Outcome {
    let row: HeaderRow = sqlx::query_as(HEADER).bind(package).fetch_one(db).await?;
    Reply::json(&Header::new(row)?)
}

/// The same right after it was made.
pub(crate) async fn unlevelled(db: &mut PgConnection, package: &str) -> Outcome {
    let row: HeaderRow = sqlx::query_as(HEADER).bind(package).fetch_one(db).await?;
    let none = || Money(Decimal::ZERO);
    Reply::json(&Header { normalized_low: none(), normalized_high: none(), ..Header::new(row)? })
}

impl Header {
    pub(crate) fn new(row: HeaderRow) -> Result<Self, Stop> {
        Ok(Self {
            id: id(row.id)?,
            package_id: id(row.package_id)?,
            computed_at: row.computed_at,
            normalized_low: row.normalized_low,
            normalized_high: row.normalized_high,
            technical_scoring_rule: read::<Record>(&row.technical_scoring_rule)
                .ok_or(Stop::Forward("a stored record of another shape"))?,
            commercial_weight_pct: row.commercial_weight_pct,
            technical_weight_pct: row.technical_weight_pct,
            recommended_bidder_id: row.recommended_bidder_id.map(id).transpose()?,
            recommended_reason: row.recommended_reason,
            created_at: row.created_at,
            updated_at: row.updated_at,
        })
    }
}

#[derive(sqlx::FromRow, Serialize)]
struct Level {
    id: String,
    comparison_id: String,
    bidder_id: String,
    raw_total: Money,
    normalized_total: Money,
    commercial_score: Money,
    technical_score: Money,
    total_score: Money,
    rank: i32,
    manual_adjustment: Money,
    manual_adjustment_reason: String,
    plug_total: Money,
    plugged_total: Money,
    gap_lines: i32,
    unpriced_gap_lines: i32,
    created_at: String,
    updated_at: String,
}

const LEVELS: &str = concat!(
    "SELECT v.id, v.comparison_id, v.bidder_id, v.raw_total, v.normalized_total, v.commercial_score, ",
    "v.technical_score, v.total_score, v.rank, v.manual_adjustment, v.manual_adjustment_reason, v.plug_total, ",
    "v.plugged_total, v.gap_lines, v.unpriced_gap_lines, ",
    moment!("v.created_at"),
    " AS created_at, ",
    moment!("v.updated_at"),
    " AS updated_at FROM oe_bid_management_leveling v WHERE v.comparison_id = $1 ",
    "ORDER BY v.rank, v.normalized_total"
);

#[derive(Serialize)]
struct Table {
    comparison_id: String,
    package_id: String,
    computed_at: Option<String>,
    rows: Vec<Level>,
    recommended_bidder_id: Option<String>,
    recommended_reason: String,
}

pub(crate) async fn table(ctx: Ctx, user: Principal) -> Outcome {
    let comparison = ctx.id("comparison_id")?;
    let package = compared(&ctx, &user, comparison).await?;
    let header: HeaderRow = sqlx::query_as(HEADER).bind(&package).fetch_one(&ctx.pool).await?;
    let rows: Vec<Level> = sqlx::query_as(LEVELS).bind(comparison).fetch_all(&ctx.pool).await?;
    Reply::json(&Table {
        comparison_id: comparison.to_owned(),
        package_id: id(package)?,
        computed_at: header.computed_at,
        rows,
        recommended_bidder_id: header.recommended_bidder_id.map(id).transpose()?,
        recommended_reason: header.recommended_reason,
    })
}

pub(crate) fn page(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 1000, 5000)
}

#[derive(sqlx::FromRow, Serialize)]
struct Plug {
    id: String,
    comparison_id: String,
    bidder_id: String,
    line_item_id: String,
    amount: Money,
    source: String,
    reason: String,
    note: String,
}

#[derive(Serialize)]
struct Plugs {
    items: Vec<Plug>,
    total: i64,
    offset: i64,
    limit: i64,
}

pub(crate) async fn plugs(ctx: Ctx, user: Principal) -> Outcome {
    let comparison = ctx.id("comparison_id")?;
    let page = page(&ctx)?;
    compared(&ctx, &user, comparison).await?;
    let total: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_bid_management_leveling_plug WHERE comparison_id = $1")
            .bind(comparison)
            .fetch_one(&ctx.pool)
            .await?;
    let items: Vec<Plug> = sqlx::query_as(
        "SELECT id, comparison_id, bidder_id, line_item_id, amount, source, reason, note \
         FROM oe_bid_management_leveling_plug WHERE comparison_id = $1 \
         ORDER BY bidder_id, line_item_id LIMIT $2 OFFSET $3",
    )
    .bind(comparison)
    .bind(page.limit)
    .bind(page.offset)
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&Plugs { items, total, offset: page.offset, limit: page.limit })
}

/// The unit as a reader writes it, `display_unit_for` of `core/unit_conversion.py` in metric.
fn unit_label(unit: &str) -> String {
    const METRIC: [(&str, &str); 19] = [
        ("m", "m"),
        ("m2", "m²"),
        ("m3", "m³"),
        ("m²", "m²"),
        ("m³", "m³"),
        ("kg", "kg"),
        ("km", "km"),
        ("cm", "cm"),
        ("mm", "mm"),
        ("t", "t"),
        ("lm", "l.m"),
        ("mm2", "mm²"),
        ("cm2", "cm²"),
        ("dm2", "dm²"),
        ("mm²", "mm²"),
        ("cm²", "cm²"),
        ("dm²", "dm²"),
        ("ha", "ha"),
        ("l", "l"),
    ];
    const IMPERIAL: [(&str, &str); 17] = [
        ("ft", "ft"),
        ("ft2", "sq ft"),
        ("ft3", "cu ft"),
        ("lb", "lb"),
        ("mi", "mi"),
        ("in", "in"),
        ("in2", "sq in"),
        ("ton", "ton"),
        ("ton_us", "ton"),
        ("lft", "l.ft"),
        ("ac", "ac"),
        ("gal", "gal"),
        ("cy", "cu yd"),
        ("yd3", "cu yd"),
        ("bdft", "bd ft"),
        ("yd2", "sq yd"),
        ("sq", "sq"),
    ];
    let key = oe_core::text::py_strip(unit);
    let lower = key.to_lowercase();
    let in_table = |table: &[(&str, &'static str)], key: &str| {
        table.iter().find(|(name, _)| *name == key).map(|(_, label)| *label)
    };
    in_table(&METRIC, key)
        .or_else(|| in_table(&METRIC, &lower))
        .or_else(|| in_table(&IMPERIAL, key))
        .or_else(|| in_table(&IMPERIAL, &lower))
        .unwrap_or(key)
        .to_owned()
}

#[derive(Serialize)]
pub(crate) struct Cell {
    pub bidder_id: String,
    pub company_name: String,
    pub unit_price: Money,
    pub quantity_priced: Money,
    pub total_price: Money,
    pub inclusion_status: String,
    pub alternative_offered: bool,
    pub comment: String,
    pub prevailing_wage_applicable: bool,
    pub is_low: bool,
}

#[derive(Serialize)]
pub(crate) struct MatrixRow {
    pub line_item_id: String,
    pub line_item_code: String,
    pub description: String,
    pub unit: String,
    pub unit_label: String,
    pub quantity: Money,
    pub is_mandatory: bool,
    pub cells: Vec<Cell>,
    pub excluded_count: usize,
    pub clarification_count: usize,
}

#[derive(Serialize)]
struct Matrix {
    package_id: String,
    bidder_ids: Vec<String>,
    bidder_names: Vec<String>,
    rows: Vec<MatrixRow>,
}

const ZERO: Money = Money(Decimal::ZERO);

/// A cell for a bidder without a price on the line.
fn unpriced(bidder: &Bidder, comment: &str) -> Cell {
    Cell {
        bidder_id: bidder.id.clone(),
        company_name: bidder.company_name.clone(),
        unit_price: ZERO,
        quantity_priced: ZERO,
        total_price: ZERO,
        inclusion_status: "excluded".into(),
        alternative_offered: false,
        comment: comment.into(),
        prevailing_wage_applicable: false,
        is_low: false,
    }
}

fn competes(cell: &Cell) -> bool {
    matches!(cell.inclusion_status.as_str(), "included" | "alternative" | "noted")
}

fn mark_lowest(cells: &mut [Cell]) {
    let low = cells.iter().filter(|cell| competes(cell) && cell.total_price > ZERO).map(|c| c.total_price);
    if let Some(low) = low.min() {
        for cell in cells {
            cell.is_low = competes(cell) && cell.total_price == low;
        }
    }
}

fn row(line: Line, bidders: &[Bidder], priced: &[Option<&[SubmissionLine]>]) -> Result<MatrixRow, Stop> {
    let mut cells = Vec::with_capacity(bidders.len());
    for (bidder, submitted) in bidders.iter().zip(priced) {
        let Some(submitted) = submitted else {
            cells.push(unpriced(bidder, "No submission"));
            continue;
        };
        let Some(price) = submitted.iter().find(|price| price.line_item_id.as_ref() == Some(&line.id)) else {
            cells.push(unpriced(bidder, "Line not priced"));
            continue;
        };
        let status = &price.inclusion_status;
        cells.push(Cell {
            bidder_id: bidder.id.clone(),
            company_name: bidder.company_name.clone(),
            unit_price: price.unit_price,
            quantity_priced: price.quantity_priced,
            total_price: price.total_price,
            inclusion_status: if status.is_empty() { "included".into() } else { status.clone() },
            alternative_offered: price.alternative_offered,
            comment: price.comment.clone(),
            prevailing_wage_applicable: price.prevailing_wage_applicable,
            is_low: false,
        });
    }
    let excluded_count = cells.iter().filter(|cell| cell.inclusion_status == "excluded").count();
    let clarification_count = cells.iter().filter(|cell| cell.inclusion_status == "clarification_needed").count();
    mark_lowest(&mut cells);
    Ok(MatrixRow {
        line_item_id: id(line.id)?,
        line_item_code: line.code,
        unit_label: unit_label(&line.unit),
        description: line.description,
        unit: line.unit,
        quantity: line.quantity,
        is_mandatory: line.is_mandatory,
        cells,
        excluded_count,
        clarification_count,
    })
}

/// The rows of the matrix and the active bidders that are its columns.
pub(crate) async fn built(ctx: &Ctx, package: &str) -> Result<(Vec<Bidder>, Vec<MatrixRow>), Stop> {
    let lines = lines_of(ctx, package).await?;
    let mut bidders = bidders_of(ctx, package).await?;
    bidders.retain(|bidder| bidder.status == "active");
    let submissions: Vec<(String, String)> = sqlx::query_as(
        "SELECT s.id, s.bidder_id FROM oe_bid_management_submission s \
         JOIN oe_bid_management_invitation i ON i.id = s.invitation_id WHERE i.package_id = $1 AND s.is_valid",
    )
    .bind(package)
    .fetch_all(&ctx.pool)
    .await?;
    let ids: Vec<&str> = submissions.iter().map(|(submission, _)| submission.as_str()).collect();
    let mut prices: Vec<SubmissionLine> = sqlx::query_as(OF_SUBMISSIONS).bind(&ids).fetch_all(&ctx.pool).await?;
    // Stable, so the lines of one submission keep the order the database gave them.
    prices.sort_by(|a, b| a.submission_id.cmp(&b.submission_id));
    let priced: Vec<Option<&[SubmissionLine]>> = bidders
        .iter()
        .map(|bidder| {
            // The last submission of a bidder counts.
            let (submission, _) = submissions.iter().rev().find(|(_, of)| *of == bidder.id)?;
            let start = prices.partition_point(|price| price.submission_id < *submission);
            let end = prices.partition_point(|price| price.submission_id <= *submission);
            Some(&prices[start..end])
        })
        .collect();
    let rows = lines.into_iter().map(|line| row(line, &bidders, &priced)).collect::<Result<_, _>>()?;
    Ok((bidders, rows))
}

pub(crate) async fn matrix(ctx: Ctx, user: Principal) -> Outcome {
    let package = ctx.id("package_id")?;
    opened(&ctx, &user, package).await?;
    let (bidders, rows) = built(&ctx, package).await?;
    Reply::json(&Matrix {
        package_id: package.to_owned(),
        bidder_ids: bidders.iter().map(|bidder| id(bidder.id.clone())).collect::<Result<_, _>>()?,
        bidder_names: bidders.into_iter().map(|bidder| bidder.company_name).collect(),
        rows,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn units() {
        for (unit, label) in [("m2", "m²"), (" M3 ", "m³"), ("FT2", "sq ft"), ("lm", "l.m"), ("L", "l"), ("pcs", "pcs")]
        {
            assert_eq!(unit_label(unit), label, "{unit}");
        }
    }
}
