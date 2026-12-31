//! What is ordered against each bill position, and the activities a needed-by date is taken from.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    num::Num,
    stored::{Id, failed},
};
use serde::Serialize;
use sqlx::FromRow;

#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

#[derive(FromRow)]
struct Ordered {
    position: String,
    quantity: String,
    amount: String,
}

#[derive(Serialize)]
struct Committed {
    boq_position_id: String,
    committed_qty: Num,
    committed_value: Num,
}

/// A stored amount. Nothing is zero; what is no plain number is Python's to read.
pub(crate) fn stored(text: &str) -> Result<Num, Stop> {
    let unsure = || Stop::Forward("a stored amount that is no plain number");
    if text.is_empty() {
        return Ok(Num::ZERO);
    }
    if text.contains(['e', 'E']) {
        return Err(unsure());
    }
    Num::read(text)?.ok_or_else(unsure)
}

pub(crate) async fn committed(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let offset = ask::whole(&ctx, "offset", 0, i64::from(i32::MAX))?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(100);
    // A cost line with no position of its own stands for itself.
    let rows: Vec<Ordered> = sqlx::query_as(
        "SELECT COALESCE(l.boq_position_id, i.cost_line_id) AS position, i.quantity, i.amount \
         FROM oe_procurement_po_item i \
         JOIN oe_procurement_po p ON p.id = i.po_id \
         LEFT JOIN oe_costmodel_cost_line l ON l.id = i.cost_line_id \
         WHERE p.project_id = $1 AND p.status <> 'cancelled' AND i.cost_line_id IS NOT NULL \
         ORDER BY COALESCE(l.boq_position_id, i.cost_line_id) COLLATE \"C\"",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut totals: Vec<Committed> = Vec::new();
    for row in rows {
        let quantity = stored(&row.quantity)?;
        let amount = stored(&row.amount)?;
        match totals.last_mut().filter(|last| last.boq_position_id == row.position) {
            Some(last) => {
                last.committed_qty = last.committed_qty.plus(quantity)?;
                last.committed_value = last.committed_value.plus(amount)?;
            }
            None => totals.push(Committed {
                boq_position_id: row.position,
                committed_qty: Num::ZERO.plus(quantity)?,
                committed_value: Num::ZERO.plus(amount)?,
            }),
        }
    }
    let total = i64::try_from(totals.len()).map_err(|_| Stop::Forward("a number beyond counting"))?;
    let skip = usize::try_from(offset).unwrap_or(usize::MAX);
    let take = usize::try_from(limit).unwrap_or(usize::MAX);
    let items = totals.into_iter().skip(skip).take(take).collect();
    Reply::json(&Page { items, total, offset, limit })
}

#[derive(Serialize, FromRow)]
struct Activity {
    id: Id,
    name: String,
    schedule_name: Option<String>,
    start_date: String,
    end_date: Option<String>,
    activity_type: Option<String>,
}

pub(crate) async fn activities(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let offset = ask::whole(&ctx, "offset", 0, i64::from(i32::MAX))?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 1000)?.unwrap_or(500);
    let items: Vec<Activity> = sqlx::query_as(
        "SELECT a.id, a.name, s.name AS schedule_name, left(a.start_date, 10) AS start_date, \
         left(NULLIF(a.end_date, ''), 10) AS end_date, a.activity_type \
         FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON s.id = a.schedule_id \
         WHERE s.project_id = $1 ORDER BY a.start_date, a.name, a.id OFFSET $2 LIMIT $3",
    )
    .bind(project)
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON s.id = a.schedule_id \
         WHERE s.project_id = $1",
    )
    .bind(project)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Page { items, total, offset, limit })
}

#[derive(Serialize)]
struct Stats {
    total_pos: i64,
    by_status: std::collections::BTreeMap<String, i64>,
    total_committed: String,
    total_received: i64,
    pending_delivery_count: i64,
}

/// `Decimal(text)` for the texts an order holds. What is no plain number is Python's to read or skip.
fn committed(amounts: &[Option<String>]) -> Result<Num, Stop> {
    let mut total = Num::ZERO;
    for text in amounts.iter().flatten() {
        let digits = text.strip_prefix('-').unwrap_or(text);
        if digits.is_empty() || !digits.bytes().all(|byte| byte.is_ascii_digit() || byte == b'.') {
            return Err(Stop::Forward("an amount that is no plain number"));
        }
        let amount = Num::read(text)?.ok_or(Stop::Forward("an amount that is no plain number"))?;
        total = total.plus(amount)?;
    }
    Ok(total)
}

pub(crate) async fn stats(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let by_status: Vec<(String, i64)> =
        sqlx::query_as("SELECT status, count(*) FROM oe_procurement_po WHERE project_id = $1 GROUP BY status")
            .bind(project)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    let amounts: Vec<Option<String>> = sqlx::query_scalar(
        "SELECT amount_total FROM oe_procurement_po WHERE project_id = $1 AND status <> 'cancelled'",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total_received: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_procurement_goods_receipt r JOIN oe_procurement_po o ON o.id = r.po_id \
         WHERE o.project_id = $1 AND r.status = 'confirmed'",
    )
    .bind(project)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    let total_pos = by_status.iter().map(|(_, count)| count).sum();
    let count = |status: &str| by_status.iter().find(|(name, _)| name == status).map_or(0, |(_, count)| *count);
    let pending_delivery_count = count("issued") + count("partially_received");
    Reply::json(&Stats {
        total_pos,
        by_status: by_status.into_iter().collect(),
        total_committed: committed(&amounts)?.to_string(),
        total_received,
        pending_delivery_count,
    })
}
