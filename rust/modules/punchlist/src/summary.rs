//! The figures above the punch list.

use oe_core::{Ctx, Outcome, Principal, Reply, json::one_decimal};
use serde::{Serialize, Serializer};

/// Counts by name, in the order the database groups them.
struct Counts(Vec<(String, i64)>);

impl Serialize for Counts {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.collect_map(self.0.iter().map(|(name, count)| (name, count)))
    }
}

#[derive(Serialize)]
struct Summary {
    total: i64,
    by_status: Counts,
    by_priority: Counts,
    overdue: i64,
    avg_days_to_close: Option<f64>,
    urgent_open: i64,
    closed_last_7_days: i64,
    avg_open_age_days: Option<f64>,
}

const BY_STATUS: &str = "SELECT status, count(*) FROM oe_punchlist_item WHERE project_id = $1 GROUP BY status";
const BY_PRIORITY: &str = "SELECT priority, count(*) FROM oe_punchlist_item WHERE project_id = $1 GROUP BY priority";
const COUNTED: &str = "SELECT \
     count(*) FILTER (WHERE due_date < date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC' \
                      AND status NOT IN ('verified', 'closed')), \
     count(*) FILTER (WHERE status IN ('open', 'in_progress') AND priority IN ('critical', 'high')), \
     count(*) FILTER (WHERE status IN ('closed', 'verified') \
                      AND coalesce(verified_at, resolved_at, updated_at) >= now() - interval '7 days') \
     FROM oe_punchlist_item WHERE project_id = $1";
/// Whether the item is closed, and how many microseconds it took or has been open.
const SPANS: &str = "SELECT status IN ('closed', 'verified') AS closed, \
     (extract(epoch FROM CASE WHEN status IN ('closed', 'verified') THEN coalesce(verified_at, resolved_at, updated_at) \
                              ELSE now() END - created_at) * 1000000)::bigint AS span \
     FROM oe_punchlist_item \
     WHERE project_id = $1 AND status IN ('closed', 'verified', 'open', 'in_progress')";

#[expect(clippy::cast_precision_loss, reason = "a span in microseconds stays far below 2^53")]
fn mean_days(spans: impl Iterator<Item = i64>) -> Option<f64> {
    let (mut sum, mut count) = (0.0, 0_i64);
    for span in spans {
        sum += span as f64 / 1e6 / 86400.0;
        count += 1;
    }
    (count > 0).then(|| one_decimal(sum / count as f64))
}

pub async fn summary(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let by_status: Vec<(String, i64)> = sqlx::query_as(BY_STATUS).bind(project).fetch_all(&ctx.pool).await?;
    let by_priority = sqlx::query_as(BY_PRIORITY).bind(project).fetch_all(&ctx.pool).await?;
    let (overdue, urgent_open, closed_last_7_days) = sqlx::query_as(COUNTED).bind(project).fetch_one(&ctx.pool).await?;
    let spans: Vec<(bool, i64)> = sqlx::query_as(SPANS).bind(project).fetch_all(&ctx.pool).await?;
    let closed = spans.iter().filter(|(closed, span)| *closed && *span >= 0).map(|(_, span)| *span);
    let open = spans.iter().filter(|(closed, _)| !closed).map(|(_, span)| (*span).max(0));
    Reply::json(&Summary {
        total: by_status.iter().map(|(_, count)| count).sum(),
        by_status: Counts(by_status),
        by_priority: Counts(by_priority),
        overdue,
        avg_days_to_close: mean_days(closed),
        urgent_open,
        closed_last_7_days,
        avg_open_age_days: mean_days(open),
    })
}
