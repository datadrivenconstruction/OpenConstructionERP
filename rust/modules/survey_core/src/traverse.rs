//! Traverses and level runs with the share of the closure each leg takes.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, moment,
    num::sure,
    stored::{self, Fraction, Id, Record, failed},
};
use serde::Serialize;
use serde_json::{Map, Value};

use crate::{Sliced, sets_page};

#[derive(sqlx::FromRow)]
struct Stored {
    id: Id,
    project_id: Id,
    name: String,
    kind: String,
    method: String,
    legs: String,
    length_m: Fraction,
    f_e: Option<Fraction>,
    f_n: Option<Fraction>,
    misclosure_m: Option<Fraction>,
    ratio: Option<i32>,
    profile_ratio: Option<i32>,
    distance_km: Option<Fraction>,
    misclosure_mm: Option<Fraction>,
    k_mm: Option<Fraction>,
    allowed_mm: Option<Fraction>,
    verdict: String,
    profile_label: String,
    note: String,
    created: String,
    angle_count: Option<i32>,
    ang_misclosure_sec: Option<Fraction>,
    ang_k_sec: Option<Fraction>,
    ang_allowed_sec: Option<Fraction>,
    observations: Option<String>,
}

const TRAVERSES: &str = concat!(
    "SELECT t.id, t.project_id, t.name, t.kind, t.method, t.legs::text AS legs, t.length_m::float8 AS length_m, \
     t.f_e::float8 AS f_e, t.f_n::float8 AS f_n, t.misclosure_m::float8 AS misclosure_m, t.ratio, t.profile_ratio, \
     t.distance_km::float8 AS distance_km, t.misclosure_mm::float8 AS misclosure_mm, t.k_mm::float8 AS k_mm, \
     t.allowed_mm::float8 AS allowed_mm, t.verdict, t.profile_label, t.note, ",
    moment!("t.created_at"),
    " AS created, t.angle_count, t.ang_misclosure_sec::float8 AS ang_misclosure_sec, \
     t.ang_k_sec::float8 AS ang_k_sec, t.ang_allowed_sec::float8 AS ang_allowed_sec, \
     t.observations::text AS observations FROM oe_survey_traverse t WHERE t.project_id = $1 \
     ORDER BY t.created_at DESC, t.id LIMIT $2 OFFSET $3"
);

#[derive(Serialize)]
struct Leg {
    leg: String,
    from: String,
    to: String,
    length_m: f64,
    d_e: f64,
    d_n: f64,
    c_e: f64,
    c_n: f64,
}

#[derive(Serialize)]
struct Traverse {
    id: String,
    project_id: String,
    name: String,
    kind: String,
    method: String,
    legs: Vec<Leg>,
    length_m: f64,
    f_e: Option<Fraction>,
    f_n: Option<Fraction>,
    misclosure_m: Option<Fraction>,
    ratio: Option<i32>,
    profile_ratio: Option<i32>,
    distance_km: Option<Fraction>,
    misclosure_mm: Option<Fraction>,
    k_mm: Option<Fraction>,
    allowed_mm: Option<Fraction>,
    verdict: String,
    profile_label: String,
    note: String,
    created_at: String,
    angle_count: Option<i32>,
    ang_misclosure_sec: Option<Fraction>,
    ang_k_sec: Option<Fraction>,
    ang_allowed_sec: Option<Fraction>,
    observations: Option<Record>,
}

const ODD: Stop = Stop::Forward("a traverse leg of another shape");

/// `str(leg.get(name) or "")`.
fn label(leg: &Map<String, Value>, name: &str) -> Result<String, Stop> {
    match leg.get(name) {
        Some(Value::String(text)) => Ok(text.clone()),
        Some(value) if oe_core::json::truthy(value) => Err(ODD),
        _ => Ok(String::new()),
    }
}

/// `float(leg.get(name) or 0)`: every kind of zero becomes a plain zero.
fn number(leg: &Map<String, Value>, name: &str) -> Result<f64, Stop> {
    match leg.get(name) {
        Some(Value::Number(number)) => match number.as_f64() {
            Some(value) if value == 0.0 => Ok(0.0),
            Some(value) => sure(value),
            None => Err(ODD),
        },
        Some(value) if oe_core::json::truthy(value) => Err(ODD),
        _ => Ok(0.0),
    }
}

/// `round(value, 4)`. A value exactly between two steps is an odd number of 32nds, and is left to
/// Python. A zero keeps its sign on both sides.
fn four_places(value: f64) -> Result<f64, Stop> {
    let parts = value * 32.0;
    if parts.fract() == 0.0 && parts % 2.0 != 0.0 {
        return Err(Stop::Forward("a correction on the edge of its rounding"));
    }
    let rounded: f64 = format!("{value:.4}").parse().map_err(|_| ODD)?;
    if rounded == 0.0 { Ok(0.0_f64.copysign(value)) } else { sure(rounded) }
}

fn legs(text: &str, length: f64, f_e: f64, f_n: f64) -> Result<Vec<Leg>, Stop> {
    let stored = match serde_json::from_str(text) {
        Ok(Value::Array(items)) => items,
        Ok(Value::Null) => Vec::new(),
        _ => return Err(ODD),
    };
    stored
        .iter()
        .map(|leg| {
            let Value::Object(leg) = leg else { return Err(ODD) };
            let length_m = number(leg, "length_m")?;
            let share = if length > 0.0 { length_m / length } else { 0.0 };
            Ok(Leg {
                leg: label(leg, "leg")?,
                from: label(leg, "from")?,
                to: label(leg, "to")?,
                length_m,
                d_e: number(leg, "d_e")?,
                d_n: number(leg, "d_n")?,
                c_e: four_places(-f_e * share)?,
                c_n: four_places(-f_n * share)?,
            })
        })
        .collect()
}

fn traverse(row: Stored) -> Result<Traverse, Stop> {
    // `_f(x) or 0.0`: no value and a zero are both a plain zero.
    let or_zero = |value: Option<Fraction>| value.map_or(0.0, |v| v.0);
    let observations = match row.observations.as_deref() {
        None => None,
        Some(text) => stored::read::<Option<Record>>(text).ok_or(Stop::Forward("observations of another shape"))?,
    };
    Ok(Traverse {
        legs: legs(&row.legs, row.length_m.0, or_zero(row.f_e), or_zero(row.f_n))?,
        id: row.id.0,
        project_id: row.project_id.0,
        name: row.name,
        kind: row.kind,
        method: row.method,
        length_m: row.length_m.0,
        f_e: row.f_e,
        f_n: row.f_n,
        misclosure_m: row.misclosure_m,
        ratio: row.ratio,
        profile_ratio: row.profile_ratio,
        distance_km: row.distance_km,
        misclosure_mm: row.misclosure_mm,
        k_mm: row.k_mm,
        allowed_mm: row.allowed_mm,
        verdict: row.verdict,
        profile_label: row.profile_label,
        note: row.note,
        created_at: row.created,
        angle_count: row.angle_count,
        ang_misclosure_sec: row.ang_misclosure_sec,
        ang_k_sec: row.ang_k_sec,
        ang_allowed_sec: row.ang_allowed_sec,
        observations,
    })
}

pub(crate) async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let page = sets_page(&ctx)?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_survey_traverse WHERE project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;
    let rows: Vec<Stored> = sqlx::query_as(TRAVERSES)
        .bind(project)
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let items = rows.into_iter().map(traverse).collect::<Result<Vec<_>, _>>()?;
    Reply::json(&Sliced { items, total, offset: page.offset, limit: page.limit })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn corrections_as_python_rounds_them() {
        assert!(four_places(-0.0).unwrap().is_sign_negative());
        assert!(four_places(-0.00001).unwrap().is_sign_negative());
        assert_eq!(four_places(1.0 / 3.0).unwrap(), 0.3333);
        assert!(four_places(0.03125).is_err());
    }

    #[test]
    fn a_leg_without_length_takes_no_share() {
        let found = legs(r#"[{"leg": "1", "to": null, "length_m": 0, "d_e": -0.0}]"#, 0.0, 0.5, 0.0).unwrap();
        assert_eq!(
            serde_json::to_string(&found).unwrap(),
            r#"[{"leg":"1","from":"","to":"","length_m":0.0,"d_e":0.0,"d_n":0.0,"c_e":-0.0,"c_n":-0.0}]"#
        );
    }
}
