//! Control points with their check shots.

use std::collections::HashMap;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    json::one_decimal,
    moment,
    num::sure,
    stored::{Fraction, Id, failed},
};
use serde::Serialize;

use crate::{POINT, Point, profile};

#[derive(sqlx::FromRow)]
pub(crate) struct Shot {
    id: Id,
    control_point_id: Id,
    measured_point_id: Option<Id>,
    e: Fraction,
    n: Fraction,
    z: Option<Fraction>,
    note: String,
    created: String,
}

const SHOTS: &str = concat!(
    "SELECT t.id, t.control_point_id, t.measured_point_id, t.e::float8 AS e, t.n::float8 AS n, \
     t.z::float8 AS z, t.note, ",
    moment!("t.created_at"),
    " AS created FROM oe_survey_control_check t WHERE t.project_id = $1 ORDER BY t.created_at DESC, t.id"
);

#[derive(Clone, Serialize)]
pub(crate) struct Check {
    pub(crate) id: String,
    control_point_id: String,
    measured_point_id: Option<String>,
    e: f64,
    n: f64,
    z: Option<f64>,
    de_mm: f64,
    dn_mm: f64,
    dz_mm: Option<f64>,
    d2d_mm: f64,
    verdict: &'static str,
    note: String,
    created_at: String,
}

#[derive(Serialize)]
struct Row {
    point: Point,
    checks: Vec<Check>,
    latest: Option<Check>,
}

#[derive(Serialize)]
struct Listing {
    items: Vec<Row>,
    total: usize,
    tolerance_mm: Option<Fraction>,
    profile_label: String,
    failing: usize,
}

/// `round(value, 1)` of a number both sides write alike. A zero keeps its sign, as in Python.
fn tenth(value: f64) -> Result<f64, Stop> {
    let rounded = one_decimal(value);
    if rounded == 0.0 { Ok(rounded) } else { sure(rounded) }
}

/// `math.hypot` of Python is not the one of the C library, and they may differ in the last bit. That
/// shows only where the length lies on the edge between two tenths.
fn distance(de: f64, dn: f64) -> Result<f64, Stop> {
    let length = de.hypot(dn);
    if ((length * 10.0).fract() - 0.5).abs() < 1e-6 {
        return Err(Stop::Forward("a distance on the edge of its rounding"));
    }
    tenth(length)
}

/// Measured minus known, in mm.
pub(crate) fn check(shot: Shot, known: &Point, tolerance: Option<Fraction>) -> Result<Check, Stop> {
    let de = (shot.e.0 - known.e.0) * 1000.0;
    let dn = (shot.n.0 - known.n.0) * 1000.0;
    let dz = shot.z.zip(known.z).map(|(measured, known)| (measured.0 - known.0) * 1000.0);
    let d2d_mm = distance(de, dn)?;
    let verdict = match tolerance {
        Some(Fraction(limit)) if limit != 0.0 => {
            if d2d_mm <= limit {
                "pass"
            } else {
                "fail"
            }
        }
        _ => "no_tolerance",
    };
    Ok(Check {
        id: shot.id.0,
        control_point_id: shot.control_point_id.0,
        measured_point_id: shot.measured_point_id.map(|id| id.0),
        e: shot.e.0,
        n: shot.n.0,
        z: shot.z.map(|z| z.0),
        de_mm: tenth(de)?,
        dn_mm: tenth(dn)?,
        dz_mm: dz.map(tenth).transpose()?,
        d2d_mm,
        verdict,
        note: shot.note,
        created_at: shot.created,
    })
}

pub(crate) async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let limits = profile(&ctx.pool, Some(project)).await?;
    let points = format!("{POINT} WHERE project_id = $1 AND kind IN ('control', 'benchmark') ORDER BY point_id, id");
    let points: Vec<Point> =
        sqlx::query_as(sqlx::AssertSqlSafe(points)).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let shots: Vec<Shot> = sqlx::query_as(SHOTS).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut by_point: HashMap<String, Vec<Shot>> = HashMap::new();
    for shot in shots {
        by_point.entry(shot.control_point_id.0.clone()).or_default().push(shot);
    }
    let mut items = Vec::with_capacity(points.len());
    for point in points {
        let shots = by_point.remove(&point.id.0).unwrap_or_default();
        let checks =
            shots.into_iter().map(|shot| check(shot, &point, limits.control_tol_mm)).collect::<Result<Vec<_>, _>>()?;
        let latest = checks.first().cloned();
        items.push(Row { point, checks, latest });
    }
    let failing = items.iter().filter(|row| row.latest.as_ref().is_some_and(|c| c.verdict == "fail")).count();
    let total = items.len();
    Reply::json(&Listing { items, total, tolerance_mm: limits.control_tol_mm, profile_label: limits.label, failing })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn distances() {
        assert_eq!(distance(3.0, 4.0).unwrap(), 5.0);
        assert!(distance(0.15, 0.2).is_err());
        assert!(tenth(-0.04).unwrap().is_sign_negative());
    }
}
