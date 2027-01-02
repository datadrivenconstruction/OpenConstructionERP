//! The boundary points of a project, each shared by the parcels that have it as a corner
//! (`cadastre.boundary_point_register`).

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, markets};
use serde::Serialize;

use crate::read;

/// `cadastre.SAME_POINT_M`.
const SAME_POINT_M: f64 = 0.005;

#[derive(Serialize)]
struct Row {
    point_no: String,
    e: f64,
    n: f64,
    mark: String,
    monumented: Option<bool>,
    accuracy_m: Option<f64>,
    corner_status: String,
    parcels: Vec<String>,
    mark_conflict: bool,
    position_spread_m: f64,
}

#[derive(Serialize)]
struct Register {
    items: Vec<Row>,
    total: usize,
    monumented: usize,
    unmarked: usize,
    conflicts: usize,
}

pub(crate) async fn boundary_points(ctx: Ctx, user: Principal) -> Outcome {
    let markets = markets::active(&ctx, &user).await?;
    let mut db = ctx.pool.acquire().await?;
    let register = read::register(&ctx, &mut db, &markets, ctx.project()?).await?;
    let mut rows: Vec<Row> = Vec::new();
    let mut named = std::collections::HashMap::new();
    for parcel in register.parcels.iter().filter(|p| !p.superseded) {
        for point in register.points(&parcel.id.0) {
            let (e, n) = (point.e.float()?, point.n.float()?);
            let label = oe_core::text::py_strip(&point.label);
            let away = |row: &Row| (row.e - e).hypot(row.n - n);
            let found = named.get(label).copied().or_else(|| rows.iter().position(|row| away(row) <= SAME_POINT_M));
            let at = if let Some(at) = found {
                let row = &mut rows[at];
                if !point.mark.is_empty() && !row.mark.is_empty() && point.mark != row.mark {
                    row.mark_conflict = true;
                }
                if row.mark.is_empty() {
                    row.mark.clone_from(&point.mark);
                }
                row.position_spread_m = row.position_spread_m.max(away(row));
                if row.point_no.is_empty() && !label.is_empty() {
                    label.clone_into(&mut row.point_no);
                    named.insert(label, at);
                }
                at
            } else {
                rows.push(Row {
                    point_no: label.to_owned(),
                    e,
                    n,
                    mark: point.mark.clone(),
                    monumented: None,
                    accuracy_m: point.accuracy_m.map(|a| a.float()).transpose()?,
                    corner_status: point.corner_status.clone(),
                    parcels: Vec::new(),
                    mark_conflict: false,
                    position_spread_m: 0.0,
                });
                if !label.is_empty() {
                    named.insert(label, rows.len() - 1);
                }
                rows.len() - 1
            };
            if !rows[at].parcels.contains(&parcel.parcel_ref) {
                rows[at].parcels.push(parcel.parcel_ref.clone());
            }
        }
    }
    for (i, row) in rows.iter_mut().enumerate() {
        if row.point_no.is_empty() {
            row.point_no = format!("#{}", i + 1);
        }
        row.monumented = register.profile.marks.iter().find(|m| m.key == row.mark).map(|m| m.monumented);
        row.position_spread_m = format!("{:.4}", row.position_spread_m)
            .parse()
            .map_err(|_| Stop::Forward("a number that cannot be rounded"))?;
    }
    let total = rows.len();
    let monumented = rows.iter().filter(|r| r.monumented == Some(true)).count();
    let unmarked = rows.iter().filter(|r| r.monumented == Some(false) || r.mark.is_empty()).count();
    let conflicts = rows.iter().filter(|r| r.mark_conflict).count();
    Reply::json(&Register { items: rows, total, monumented, unmarked, conflicts })
}
