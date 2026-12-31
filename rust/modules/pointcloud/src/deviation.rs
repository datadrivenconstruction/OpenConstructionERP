//! How far the scans of a design model are from it: the figures of each alignment and one verdict.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    stored::{Id, failed},
};
use serde::Serialize;

/// From the best to the worst, with the colour of the legend.
const VERDICTS: [(&str, &str); 4] =
    [("unknown", "#cbd5e1"), ("within", "#10b981"), ("warning", "#f59e0b"), ("over", "#ef4444")];

pub(crate) struct Asked<'a> {
    model: &'a str,
    offset: i64,
    limit: i64,
}

pub(crate) fn asked(ctx: &Ctx) -> Result<Asked<'_>, Stop> {
    Ok(Asked {
        model: ask::required(ask::text(ctx, "model_id", 1, usize::MAX)?)?,
        offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
        limit: ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50),
    })
}

/// Only the owner of the project is the tenant whose scans count. A value that is no number was
/// never measured.
const ROWS: &str = concat!(
    "SELECT m.*, (CASE WHEN rms IS NULL THEN 0 WHEN rms > tolerance THEN 3 \
          WHEN out_of_tolerance_count > 0 OR covered < 80 THEN 2 ELSE 1 END)::int AS verdict, \
          tolerance::text AS tier_tolerance_mm, rms::text AS rms_error, covered::text AS coverage_pct \
     FROM (SELECT r.id AS registration_id, r.scan_id, r.target_ref, t.accuracy_tier, \
          CASE t.accuracy_tier WHEN 'survey' THEN 6 WHEN 'standard' THEN 15 WHEN 'coarse' THEN 50 END AS tolerance, \
          nullif(r.rms_error, 'NaN') AS rms, r.out_of_tolerance_count::int8 AS out_of_tolerance_count, \
          nullif(r.coverage_pct, 'NaN') AS covered, nullif(r.hole_area, 'NaN')::text AS hole_area, \
          nullif(r.confidence, 'NaN')::text AS confidence, r.deviation_map_uri, r.created_at AS made, ",
    oe_core::moment!("r.created_at"),
    " AS created_at FROM oe_pointcloud_scan_registration r \
          JOIN oe_pointcloud_scan_dataset t ON t.id = r.scan_id \
          JOIN oe_projects_project p ON p.id = t.project_id AND p.owner_id = t.tenant_id \
         WHERE t.project_id = $1 AND r.target_ref = $2) m \
     ORDER BY made DESC LIMIT $3 OFFSET $4"
);

#[derive(sqlx::FromRow)]
struct Row {
    registration_id: Id,
    scan_id: Id,
    target_ref: String,
    accuracy_tier: String,
    tier_tolerance_mm: Option<String>,
    rms_error: Option<String>,
    out_of_tolerance_count: i64,
    coverage_pct: Option<String>,
    hole_area: Option<String>,
    confidence: Option<String>,
    deviation_map_uri: Option<String>,
    verdict: i32,
    created_at: String,
}

#[derive(Serialize)]
struct Deviation {
    registration_id: Id,
    scan_id: Id,
    target_ref: String,
    accuracy_tier: String,
    tier_tolerance_mm: Option<String>,
    rms_error: Option<String>,
    out_of_tolerance_count: i64,
    coverage_pct: Option<String>,
    hole_area: Option<String>,
    confidence: Option<String>,
    deviation_map_uri: Option<String>,
    severity: &'static str,
    severity_color: &'static str,
    created_at: String,
}

#[derive(Serialize)]
struct Summary<'a> {
    model_id: &'a str,
    project_id: &'a str,
    has_deviation: bool,
    worst_severity: &'static str,
    worst_severity_color: &'static str,
    items: Vec<Deviation>,
    total: usize,
}

fn verdict(rank: i32) -> (&'static str, &'static str) {
    usize::try_from(rank).ok().and_then(|rank| VERDICTS.get(rank).copied()).unwrap_or(VERDICTS[0])
}

pub(crate) async fn read(ctx: Ctx, _: Principal) -> Outcome {
    let Asked { model, offset, limit } = asked(&ctx)?;
    let project = ctx.project()?;
    let rows: Vec<Row> = sqlx::query_as(ROWS)
        .bind(project)
        .bind(model)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let (worst_severity, worst_severity_color) = verdict(rows.iter().map(|row| row.verdict).max().unwrap_or(0));
    let items: Vec<Deviation> = rows
        .into_iter()
        .map(|row| {
            let (severity, severity_color) = verdict(row.verdict);
            Deviation {
                registration_id: row.registration_id,
                scan_id: row.scan_id,
                target_ref: row.target_ref,
                accuracy_tier: row.accuracy_tier,
                tier_tolerance_mm: row.tier_tolerance_mm,
                rms_error: row.rms_error,
                out_of_tolerance_count: row.out_of_tolerance_count,
                coverage_pct: row.coverage_pct,
                hole_area: row.hole_area,
                confidence: row.confidence,
                deviation_map_uri: row.deviation_map_uri,
                severity,
                severity_color,
                created_at: row.created_at,
            }
        })
        .collect();
    let total = items.len();
    Reply::json(&Summary {
        model_id: model,
        project_id: project,
        has_deviation: total > 0,
        worst_severity,
        worst_severity_color,
        items,
        total,
    })
}
