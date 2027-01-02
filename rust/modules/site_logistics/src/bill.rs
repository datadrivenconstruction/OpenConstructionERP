//! The bill of a project read against the deliveries booked and arrived.

use std::collections::HashMap;

use oe_core::{
    Ctx, Outcome, PageQuery, Principal, Reply, Stop, ask,
    num::{Num, Plain},
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use sqlx::FromRow;

/// The positions a delivery can name: no section heading, nothing that has positions below it.
macro_rules! deliverable {
    () => {
        "FROM oe_boq_position p JOIN oe_boq_boq b ON p.boq_id = b.id \
         WHERE b.project_id = $1 AND p.unit != 'section' AND p.id NOT IN ( \
             SELECT c.parent_id FROM oe_boq_position c JOIN oe_boq_boq o ON c.boq_id = o.id \
             WHERE o.project_id = $1 AND c.parent_id IS NOT NULL) \
         AND ($2::text IS NULL OR p.boq_id = $2) \
         AND ($3::text IS NULL OR p.ordinal ILIKE $3 OR p.description ILIKE $3)"
    };
}

const COUNT: &str = concat!("SELECT count(*) ", deliverable!());
const POSITIONS: &str = concat!(
    "SELECT p.id, p.boq_id, p.ordinal, p.description, p.unit, p.quantity, p.unit_rate ",
    deliverable!(),
    " ORDER BY p.boq_id, p.sort_order LIMIT $4"
);

#[derive(FromRow)]
struct Position {
    id: Id,
    boq_id: Id,
    ordinal: Option<String>,
    description: Option<String>,
    unit: Option<String>,
    quantity: Option<String>,
    unit_rate: Option<String>,
}

#[derive(Serialize)]
struct Line {
    position_id: Id,
    boq_id: Id,
    ordinal: String,
    description: String,
    unit: String,
    bill_quantity: String,
    unit_rate: String,
    bill_total: String,
    delivered_quantity: String,
    booked_quantity: String,
    outstanding_quantity: String,
    delivered_value: String,
    delivery_line_count: i64,
    over_delivered: bool,
}

#[derive(Serialize)]
struct Coverage {
    rows: Vec<Line>,
    total: i64,
    truncated: bool,
    currency: String,
    linked_position_count: i64,
    delivered_value_total: String,
    detached_line_count: i64,
}

#[derive(Clone, Copy, Default)]
struct Sum {
    delivered: Num,
    booked: Num,
    lines: i64,
}

/// `to_decimal`: what cannot be read counts as nothing. Python also reads words such as `NaN`
/// and exponents, and writes them back in its own way.
fn number(text: Option<&str>) -> Result<Num, Stop> {
    let text = text.unwrap_or_default();
    let number = Num::read(text)?;
    if text.chars().any(|c| c.is_ascii_alphabetic()) {
        let word = py_strip(text).trim_start_matches(['+', '-']).to_ascii_lowercase();
        if number.is_some() || ["inf", "nan", "snan"].iter().any(|special| word.starts_with(special)) {
            return Err(Stop::Forward("a number in another spelling"));
        }
    }
    Ok(number.unwrap_or(Num::ZERO))
}

fn written(value: Num) -> String {
    Plain(value).to_string()
}

pub(crate) async fn coverage(ctx: Ctx, _: Principal) -> Outcome {
    let limit = PageQuery::read(ctx.query("limit"), None, 200, 200)?.limit;
    let boq = ask::id(&ctx, "boq_id")?;
    let search = ask::text(&ctx, "search", 0, 120)?.filter(|term| !term.is_empty());
    let search = search.map(|term| format!("%{}%", py_strip(term)));
    let project = ctx.project()?;

    let positions: Vec<Position> = sqlx::query_as(POSITIONS)
        .bind(project)
        .bind(boq)
        .bind(&search)
        .bind(limit)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let total: i64 = sqlx::query_scalar(COUNT).bind(project).bind(boq).bind(&search).fetch_one(&ctx.pool).await?;

    let facts: Vec<(String, Option<String>, String)> = sqlx::query_as(
        "SELECT l.boq_position_id::text, l.quantity::text, d.status::text FROM oe_site_logistics_delivery_line l \
         JOIN oe_site_logistics_delivery d ON l.delivery_id = d.id \
         WHERE d.project_id = $1 AND l.boq_position_id IS NOT NULL",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let detached: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_site_logistics_delivery_line l \
         JOIN oe_site_logistics_delivery d ON l.delivery_id = d.id \
         WHERE d.project_id = $1 AND l.boq_position_id IS NULL AND l.position_ordinal IS NOT NULL",
    )
    .bind(project)
    .fetch_one(&ctx.pool)
    .await?;
    let currency: Option<String> = sqlx::query_scalar("SELECT currency FROM oe_projects_project WHERE id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;

    let mut sums: HashMap<&str, Sum> = HashMap::new();
    for (position, quantity, status) in &facts {
        let quantity = number(quantity.as_deref())?;
        let sum = sums.entry(position).or_default();
        match status.as_str() {
            "arrived" | "completed" => sum.delivered = sum.delivered.plus(quantity)?,
            "requested" | "approved" => sum.booked = sum.booked.plus(quantity)?,
            _ => {}
        }
        sum.lines += 1;
    }

    let mut value_total = Num::ZERO;
    let mut rows = Vec::with_capacity(positions.len());
    for position in positions {
        let quantity = number(position.quantity.as_deref())?;
        let rate = number(position.unit_rate.as_deref())?;
        let sum = sums.get(position.id.0.as_str()).copied().unwrap_or_default();
        let value = sum.delivered.times(rate)?;
        value_total = value_total.plus(value)?;
        rows.push(Line {
            ordinal: position.ordinal.unwrap_or_default(),
            description: position.description.unwrap_or_default(),
            unit: position.unit.unwrap_or_default(),
            bill_quantity: written(quantity),
            unit_rate: written(rate),
            bill_total: written(quantity.times(rate)?),
            delivered_quantity: written(sum.delivered),
            booked_quantity: written(sum.booked),
            outstanding_quantity: written(quantity.minus(sum.delivered)?.minus(sum.booked)?),
            delivered_value: written(value),
            delivery_line_count: sum.lines,
            over_delivered: sum.delivered.compare(quantity)?.is_gt(),
            position_id: position.id,
            boq_id: position.boq_id,
        });
    }
    let truncated = usize::try_from(total).is_ok_and(|total| total > rows.len());
    // The positions with a line, whether or not the filter shows them.
    let linked_position_count = i64::try_from(sums.len()).unwrap_or(i64::MAX);
    Reply::json(&Coverage {
        rows,
        total,
        truncated,
        currency: currency.unwrap_or_default(),
        linked_position_count,
        delivered_value_total: written(value_total),
        detached_line_count: detached,
    })
}
