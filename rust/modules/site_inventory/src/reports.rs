//! What is on hand and what was wasted, summed over the material ledger.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    num::Num,
    stored::{Id, failed},
};
use serde::Serialize;
use sqlx::FromRow;

#[derive(Serialize, FromRow)]
struct OnHand {
    item_id: Id,
    name: String,
    unit: String,
    on_hand: String,
}

#[derive(Serialize)]
struct Stock<'a> {
    project_id: &'a str,
    location_id: Option<&'a str>,
    item_count: usize,
    rows: Vec<OnHand>,
}

// Every item of the ledger with its balance, in the whole project or at one place of it.
const ON_HAND: &str = "SELECT m.item_id, COALESCE(i.name, '') AS name, COALESCE(i.unit, '') AS unit, \
    round(sum(CASE \
        WHEN $2::text IS NULL THEN m.quantity * \
            CASE m.movement_type WHEN 'INBOUND' THEN 1 WHEN 'CONSUMPTION' THEN -1 WHEN 'WASTE' THEN -1 ELSE 0 END \
        WHEN m.movement_type = 'TRANSFER' THEN \
            CASE WHEN m.to_location_id = $2 THEN m.quantity ELSE 0 END \
            - CASE WHEN m.location_id = $2 THEN m.quantity ELSE 0 END \
        WHEN m.location_id = $2 THEN m.quantity * \
            CASE m.movement_type WHEN 'INBOUND' THEN 1 WHEN 'CONSUMPTION' THEN -1 WHEN 'WASTE' THEN -1 ELSE 0 END \
        ELSE 0 END), 4)::text AS on_hand \
    FROM oe_site_inventory_movement m \
    LEFT JOIN oe_site_inventory_item i ON i.id = m.item_id AND i.project_id = m.project_id \
    WHERE m.project_id = $1 AND ($2::text IS NULL OR m.location_id = $2 OR m.to_location_id = $2) \
    GROUP BY m.item_id, i.name, i.unit ORDER BY m.item_id COLLATE \"C\"";

pub(crate) async fn stock_on_hand(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let location = ask::id(&ctx, "location_id")?;
    if let Some(location) = location {
        let known: Option<i32> =
            sqlx::query_scalar("SELECT 1 FROM oe_site_inventory_location WHERE project_id = $1 AND id = $2")
                .bind(project)
                .bind(location)
                .fetch_optional(&ctx.pool)
                .await
                .map_err(failed)?;
        known.ok_or(Stop::Forward("Python translates this refusal"))?;
    }
    let rows: Vec<OnHand> =
        sqlx::query_as(ON_HAND).bind(project).bind(location).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Stock { project_id: project, location_id: location, item_count: rows.len(), rows })
}

#[derive(FromRow)]
struct Sums {
    received: String,
    consumed: String,
    wasted: String,
    on_hand: String,
    movements: i64,
    micros: Option<i64>,
}

const SUMS: &str = "SELECT \
    COALESCE(sum(quantity) FILTER (WHERE movement_type = 'INBOUND'), 0)::text AS received, \
    COALESCE(sum(quantity) FILTER (WHERE movement_type = 'CONSUMPTION'), 0)::text AS consumed, \
    COALESCE(sum(quantity) FILTER (WHERE movement_type = 'WASTE'), 0)::text AS wasted, \
    COALESCE(sum(quantity * CASE movement_type WHEN 'INBOUND' THEN 1 WHEN 'CONSUMPTION' THEN -1 \
        WHEN 'WASTE' THEN -1 ELSE 0 END), 0)::text AS on_hand, \
    count(*) AS movements, \
    (EXTRACT(EPOCH FROM max(occurred_at) - min(occurred_at)) * 1000000)::bigint AS micros \
    FROM oe_site_inventory_movement WHERE project_id = $1";

#[derive(Serialize)]
struct Waste<'a> {
    project_id: &'a str,
    total_inbound: Num,
    total_consumed: Num,
    total_wasted: Num,
    stock_on_hand: Num,
    waste_ratio: Option<Num>,
    average_inventory: Num,
    inventory_turnover: Option<Num>,
    days_on_hand: Option<Num>,
    period_days: Option<Num>,
}

fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a number Python words or refuses"))
}

fn asked(ctx: &Ctx, name: &str) -> Result<Option<Num>, Stop> {
    ctx.query(name).map(number).transpose()
}

pub(crate) async fn waste(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let opening = asked(&ctx, "opening_stock")?.unwrap_or(Num::ZERO);
    let period = asked(&ctx, "period_days")?;
    let sums: Sums = sqlx::query_as(SUMS).bind(project).fetch_one(&ctx.pool).await.map_err(failed)?;
    let consumed = number(&sums.consumed)?;
    let wasted = number(&sums.wasted)?;
    let on_hand = number(&sums.on_hand)?;
    let span = match (period, sums.micros) {
        (Some(period), _) => Some(period),
        (None, Some(micros)) if sums.movements > 1 => {
            #[expect(clippy::cast_precision_loss, reason = "as total_seconds() of Python")]
            let seconds = micros as f64 / 1e6;
            Some(Num::of_float(seconds)?.over(Num::new(86400, 0))?)
        }
        _ => None,
    };
    let average = opening.plus(on_hand)?.over(Num::new(2, 0))?;
    let turnover = if average.is_positive() { Some(consumed.over(average)?) } else { None };
    let days = match span {
        Some(span) if consumed.is_positive() && span.is_positive() => Some(average.times(span)?.over(consumed)?),
        _ => None,
    };
    let ratio = if consumed.is_zero() { None } else { Some(wasted.over(consumed)?) };
    let to = |value: Option<Num>, places| value.map(|value| value.round_even(places)).transpose();
    Reply::json(&Waste {
        project_id: project,
        total_inbound: number(&sums.received)?.round_even(4)?,
        total_consumed: consumed.round_even(4)?,
        total_wasted: wasted.round_even(4)?,
        stock_on_hand: on_hand.round_even(4)?,
        waste_ratio: to(ratio, 6)?,
        average_inventory: average.round_even(4)?,
        inventory_turnover: to(turnover, 6)?,
        days_on_hand: to(days, 2)?,
        period_days: to(span, 2)?,
    })
}
