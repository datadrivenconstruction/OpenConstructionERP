//! The totals of a project's programmes, as `router.schedule_stats` counts them.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, json::one_decimal, stored::failed, text::day};
use serde::Serialize;

use crate::activity::number;

#[derive(sqlx::FromRow)]
struct Row {
    duration_days: i32,
    progress_pct: String,
    is_critical: bool,
    status: String,
    end_date: String,
    activity_type: String,
    name: String,
}

const ROWS: &str = "SELECT a.duration_days, a.progress_pct, a.is_critical, a.status, a.end_date, a.activity_type, \
    a.name FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON s.id = a.schedule_id \
    WHERE s.project_id = $1 ORDER BY a.sort_order, a.id";
const TODAY: &str = "SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD')";

#[derive(Serialize)]
struct Milestone {
    name: String,
    date: String,
}

#[derive(Default, Serialize)]
struct Stats {
    total_activities: usize,
    critical_count: i64,
    on_track: i64,
    delayed: i64,
    completed: i64,
    not_started: i64,
    in_progress: i64,
    progress_pct: f64,
    total_duration_days: i64,
    next_milestone: Option<Milestone>,
}

/// `service._effective_activity_status`: unfinished work past its end date is delayed.
fn effective<'a>(stored: &'a str, progress: f64, end: &str, today: &str) -> Result<&'a str, Stop> {
    if stored == "completed" || progress >= 100.0 {
        return Ok("completed");
    }
    if end.is_empty() {
        return Ok(stored);
    }
    let end: String = end.chars().take(10).collect();
    if day(&end).is_none() {
        return Err(Stop::Forward("an end date that Python may read otherwise"));
    }
    Ok(if end.as_str() < today { "delayed" } else { stored })
}

pub async fn stats(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Row> = sqlx::query_as(ROWS).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    let today: String = sqlx::query_scalar(TODAY).fetch_one(&ctx.pool).await.map_err(failed)?;
    let mut stats = Stats { total_activities: rows.len(), ..Stats::default() };
    let (mut weighted, mut weight) = (0.0_f64, 0_i64);
    let mut milestones = Vec::new();
    for row in rows {
        let duration = i64::from(row.duration_days);
        stats.total_duration_days += duration;
        let progress = number(&row.progress_pct)?;
        if duration > 0 {
            weighted += progress * f64::from(row.duration_days);
            weight += duration;
        }
        stats.critical_count += i64::from(row.is_critical);
        let status = effective(&row.status, progress, &row.end_date, &today)?;
        match status {
            "delayed" => stats.delayed += 1,
            "completed" => stats.completed += 1,
            "not_started" => {
                stats.not_started += 1;
                stats.on_track += 1;
            }
            "in_progress" => {
                stats.in_progress += 1;
                stats.on_track += 1;
            }
            _ => {}
        }
        if row.activity_type == "milestone" && status != "completed" && !row.end_date.is_empty() {
            milestones.push(Milestone { name: row.name, date: row.end_date.chars().take(10).collect() });
        }
    }
    if weight > 0 {
        stats.progress_pct = one_decimal(weighted / weight as f64);
    }
    // The earliest one still ahead, else the most overdue. Equal dates keep their order.
    milestones.sort_by(|a, b| a.date.cmp(&b.date));
    let next = milestones.iter().position(|milestone| milestone.date.as_str() >= today.as_str()).unwrap_or(0);
    stats.next_milestone = (!milestones.is_empty()).then(|| milestones.swap_remove(next));
    Reply::json(&stats)
}
