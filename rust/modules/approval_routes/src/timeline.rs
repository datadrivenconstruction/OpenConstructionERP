//! How long each step of one approval was held, `approval_routes/timeline.py`.

use oe_core::{Ctx, Outcome, Principal, Reply, Rule, Stop, moment, projects, stored::failed};
use serde::Serialize;
use sqlx::FromRow;

#[derive(FromRow)]
struct Instance {
    route_id: String,
    status: String,
    started_us: i64,
    started_at: String,
    completed_us: Option<i64>,
    completed_at: Option<String>,
    now_us: i64,
}

#[derive(FromRow)]
struct Step {
    ordinal: i32,
    sla_hours: Option<i32>,
    decided_us: Option<i64>,
    decided_at: Option<String>,
}

#[derive(Serialize)]
struct Held {
    ordinal: i32,
    decided_at: Option<String>,
    held_hours: i64,
    held_days: f64,
    sla_hours: Option<i32>,
    overdue: bool,
}

#[derive(Serialize)]
struct Timeline {
    status: String,
    started_at: String,
    completed_at: Option<String>,
    total_hours: i64,
    total_days: f64,
    open_hours: i64,
    breached_steps: usize,
    steps: Vec<Held>,
}

/// Whole hours between two moments in microseconds, never negative.
pub(crate) fn hours(from: i64, to: i64) -> i64 {
    (to - from).max(0) / 3_600_000_000
}

#[allow(clippy::cast_precision_loss)]
pub(crate) fn days(hours: i64) -> Result<f64, Stop> {
    format!("{:.1}", hours as f64 / 24.0).parse().map_err(|_| Stop::Forward("a number that does not round"))
}

pub(crate) async fn read(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("instance_id")?;
    // Python writes these times with its own isoformat, "+00:00" rather than "Z".
    let sql = concat!(
        "SELECT route_id, status, (extract(epoch FROM started_at) * 1000000)::bigint AS started_us, replace(",
        moment!("started_at"),
        ", 'Z', '+00:00') AS started_at, (extract(epoch FROM completed_at) * 1000000)::bigint AS completed_us, \
         replace(",
        moment!("completed_at"),
        ", 'Z', '+00:00') AS completed_at, (extract(epoch FROM now()) * 1000000)::bigint AS now_us \
         FROM oe_approval_routes_instance i WHERE id = $1"
    );
    let row: Option<Instance> = sqlx::query_as(sql).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python translates this refusal"))?;
    let project: Option<Option<String>> =
        sqlx::query_scalar("SELECT project_id FROM oe_approval_routes_route WHERE id = $1")
            .bind(&row.route_id)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    if let Some(project) = project.ok_or(Stop::Forward("Python translates this refusal"))? {
        projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    }
    // A step is decided at the last decision on any step of its ordinal.
    let sql = concat!(
        "SELECT s.ordinal, s.sla_hours, (extract(epoch FROM d.at) * 1000000)::bigint AS decided_us, replace(",
        moment!("d.at"),
        ", 'Z', '+00:00') AS decided_at FROM oe_approval_routes_step s LEFT JOIN \
         (SELECT p.ordinal, max(t.decided_at) AS at FROM oe_approval_routes_step_state t \
          JOIN oe_approval_routes_step p ON p.id = t.step_id AND p.route_id = $1 \
          WHERE t.instance_id = $2 GROUP BY p.ordinal) d ON d.ordinal = s.ordinal \
         WHERE s.route_id = $1 ORDER BY s.ordinal"
    );
    let rows: Vec<Step> =
        sqlx::query_as(sql).bind(&row.route_id).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    // Two steps of one ordinal share the window of the later one.
    let mut limits = std::collections::HashMap::new();
    for step in &rows {
        limits.insert(step.ordinal, step.sla_hours);
    }
    let mut start = row.started_us;
    let mut steps = Vec::with_capacity(rows.len());
    for step in rows {
        let held = hours(start, step.decided_us.unwrap_or(row.now_us));
        let limit = limits.get(&step.ordinal).copied().flatten();
        steps.push(Held {
            ordinal: step.ordinal,
            decided_at: step.decided_at,
            held_hours: held,
            held_days: days(held)?,
            sla_hours: limit,
            overdue: limit.is_some_and(|limit| held > i64::from(limit)),
        });
        start = step.decided_us.unwrap_or(start);
    }
    let total = hours(row.started_us, row.completed_us.unwrap_or(row.now_us));
    Reply::json(&Timeline {
        status: row.status,
        started_at: row.started_at,
        total_hours: total,
        total_days: days(total)?,
        open_hours: if row.completed_at.is_some() { 0 } else { total },
        completed_at: row.completed_at,
        breached_steps: steps.iter().filter(|step| step.overdue).count(),
        steps,
    })
}
