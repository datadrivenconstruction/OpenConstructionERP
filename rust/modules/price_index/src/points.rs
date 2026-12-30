//! A value of a series is added and changed, with the rules of the module.

use oe_core::{
    Change, Ctx, Fields, Finding, Input, Principal, Reply, Stop, Update, Written,
    body::stripped,
    moment, new_id,
    num::{Num, Plain},
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::{
    rules::{Point, RULES, Subject},
    write::{SILENT, absent, differs, factor},
};

/// `YYYY-MM`
fn period(value: &Value) -> Option<String> {
    stripped(7, 7)(value).filter(|text| {
        let bytes = text.as_bytes();
        bytes.len() == 7
            && bytes[..4].iter().all(u8::is_ascii_digit)
            && bytes[4] == b'-'
            && matches!(&bytes[5..], [b'0', b'1'..=b'9'] | [b'1', b'0'..=b'2'])
    })
}

pub struct NewPoint {
    period: String,
    factor: Num,
}

impl Input for NewPoint {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            period: fields.get("period", period)?.required()?,
            factor: fields.get("factor", factor)?.required()?,
        })
    }
}

pub struct PointPatch {
    period: Option<String>,
    factor: Option<Num>,
}

impl Input for PointPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // A null is sent and ignored.
        Ok(Self { period: fields.get("period", period)?.optional(), factor: fields.get("factor", factor)?.optional() })
    }
}

#[derive(FromRow)]
struct StoredPoint {
    id: Id,
    period: String,
    factor: Num,
    created_at: String,
    updated_at: String,
}

/// A factor just written is echoed as it was sent, not as the column keeps it.
#[derive(Serialize)]
struct WrittenPoint {
    id: Id,
    series_id: String,
    period: String,
    factor: String,
    created_at: String,
    updated_at: String,
    validation_warnings: Vec<Finding>,
}

/// The points of a series by period, or none when there is no such series. The lock on the series
/// orders the changes to its points.
async fn points_of(change: &mut Change, series: &str) -> Result<Option<Vec<StoredPoint>>, Stop> {
    let found: Option<String> = sqlx::query_scalar("SELECT id FROM oe_price_index_series WHERE id = $1 FOR UPDATE")
        .bind(series)
        .fetch_optional(change.db())
        .await?;
    if found.is_none() {
        return Ok(None);
    }
    let points = sqlx::query_as(concat!(
        "SELECT t.id, t.period, t.factor::text AS factor, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_price_index_point t WHERE t.series_id = $1 ORDER BY t.period"
    ))
    .bind(series)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    Ok(Some(points))
}

fn subject(series: &str, points: &[StoredPoint]) -> Subject {
    let point = |row: &StoredPoint| Point { id: row.id.0.clone(), period: row.period.clone(), factor: row.factor };
    Subject { series: series.to_owned(), points: points.iter().map(point).collect() }
}

pub async fn add_point(ctx: Ctx, _: Principal, new: NewPoint, mut change: Change) -> Result<Written, Stop> {
    let series = ctx.id("series_id")?;
    let points = points_of(&mut change, series).await?.ok_or_else(|| absent("Cost-index series not found"))?;
    let (before, mut after) = (subject(series, &points), subject(series, &points));
    after.points.push(Point { id: String::new(), period: new.period.clone(), factor: new.factor });
    let warnings = RULES.gate_money(&ctx, "add_point", &after, Some(&before))?;
    let id = new_id();
    let (created_at, updated_at): (String, String) = sqlx::query_as(concat!(
        "INSERT INTO oe_price_index_point AS t (id, created_at, updated_at, series_id, period, factor) \
         SELECT $1, c, c, $2, $3, $4::text::numeric FROM clock_timestamp() c RETURNING ",
        moment!("t.created_at"),
        ", ",
        moment!("t.updated_at")
    ))
    .bind(&id)
    .bind(series)
    .bind(&new.period)
    .bind(new.factor.to_string())
    .fetch_one(change.db())
    .await?;
    let reply = Reply::json(&WrittenPoint {
        id: Id(id),
        series_id: series.to_owned(),
        period: new.period,
        factor: Plain(new.factor).to_string(),
        created_at,
        updated_at,
        validation_warnings: warnings,
    })?
    .created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn update_point(ctx: Ctx, _: Principal, patch: PointPatch, mut change: Change) -> Result<Written, Stop> {
    let (series, id) = (ctx.id("series_id")?, ctx.id("point_id")?);
    let mut points = points_of(&mut change, series).await?.unwrap_or_default();
    let at = points.iter().position(|point| point.id.0 == id);
    let at = at.ok_or_else(|| absent("Cost-index point not found"))?;
    let (before, mut after) = (subject(series, &points), subject(series, &points));
    let old = points.swap_remove(at);
    let period = patch.period.unwrap_or_else(|| old.period.clone());
    let factor = patch.factor.unwrap_or(old.factor);
    after.points[at] = Point { id: id.to_owned(), period: period.clone(), factor };
    let warnings = RULES.gate_money(&ctx, "update_point", &after, Some(&before))?;

    let mut update = Update::new("oe_price_index_point");
    update.set("period", &old.period, period.clone());
    if differs(old.factor, factor)? {
        update.put("factor", factor.to_string(), "::text::numeric");
    }
    let updated_at = update.run(id, change.db()).await?;
    let reply = Reply::json(&WrittenPoint {
        id: old.id,
        series_id: series.to_owned(),
        period,
        factor: Plain(factor).to_string(),
        created_at: old.created_at,
        updated_at: updated_at.unwrap_or(old.updated_at),
        validation_warnings: warnings,
    })?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}
