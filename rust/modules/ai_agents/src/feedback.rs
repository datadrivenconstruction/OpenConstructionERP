//! How often the caller found an AI output right, per surface.

use std::collections::BTreeMap;

use oe_core::{Ctx, Outcome, Principal, Reply, ask, text::py_strip};
use serde::Serialize;

#[derive(Serialize)]
struct Surface {
    surface: String,
    total: i64,
    correct: i64,
    incorrect: i64,
    correct_rate: Option<f64>,
}

#[derive(Serialize)]
struct Summary {
    total: i64,
    correct: i64,
    incorrect: i64,
    correct_rate: Option<f64>,
    by_surface: Vec<Surface>,
}

/// `round(correct / total, 4)`, nothing where there is nothing to divide.
#[allow(clippy::cast_precision_loss)]
fn rate(correct: i64, total: i64) -> Option<f64> {
    (total > 0).then(|| format!("{:.4}", correct as f64 / total as f64).parse().unwrap_or_default())
}

pub(crate) async fn summary(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?;
    let surface =
        ctx.query("surface").filter(|s| !s.is_empty()).map(|s| py_strip(s).chars().take(40).collect::<String>());
    let rows: Vec<(String, i64, i64)> = sqlx::query_as(
        "SELECT surface, count(*) FILTER (WHERE correct), count(*) FROM oe_ai_feedback \
         WHERE user_id = $1 AND ($2::text IS NULL OR project_id = $2) AND ($3::text IS NULL OR surface = $3) \
         GROUP BY surface",
    )
    .bind(&user.id)
    .bind(project)
    .bind(surface)
    .fetch_all(&ctx.pool)
    .await?;
    let sorted: BTreeMap<String, (i64, i64)> = rows.into_iter().map(|(name, hit, all)| (name, (hit, all))).collect();
    let (correct, total) = sorted.values().fold((0, 0), |sum, (hit, all)| (sum.0 + hit, sum.1 + all));
    let by_surface = sorted
        .into_iter()
        .map(|(surface, (hit, all))| Surface {
            surface,
            total: all,
            correct: hit,
            incorrect: all - hit,
            correct_rate: rate(hit, all),
        })
        .collect();
    Reply::json(&Summary { total, correct, incorrect: total - correct, correct_rate: rate(correct, total), by_surface })
}
