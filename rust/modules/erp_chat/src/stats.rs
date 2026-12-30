//! What the administrators see of the assistant's use: counts, ratings and tokens over a window.

use std::collections::BTreeMap;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    stored::{Id, failed},
};
use serde::Serialize;
use sqlx::FromRow;
use time::{Duration, OffsetDateTime};

/// Answers of the assistant since `$1`.
macro_rules! answers {
    () => {
        "m.role = 'assistant' AND m.created_at >= $1"
    };
}

#[derive(FromRow)]
struct Totals {
    messages: i64,
    tokens_in: i64,
    tokens_out: i64,
    cache_hits: i64,
    cache_known: i64,
}

const TOTALS: &str = concat!(
    "SELECT count(m.id) AS messages, COALESCE(sum(m.tokens_input), 0)::int8 AS tokens_in, ",
    "COALESCE(sum(m.tokens_output), 0)::int8 AS tokens_out, ",
    "count(*) FILTER (WHERE m.cache_hit IS TRUE) AS cache_hits, count(m.cache_hit) AS cache_known ",
    "FROM oe_erp_chat_message m WHERE ",
    answers!()
);

const RATINGS: &str = concat!(
    "SELECT count(*) FILTER (WHERE f.rating = 1), count(*) FILTER (WHERE f.rating = -1), ",
    "count(DISTINCT f.message_id) FROM oe_erp_chat_turn_feedback f ",
    "JOIN oe_erp_chat_message m ON f.message_id = m.id WHERE ",
    answers!()
);

const NEGATIVE: &str = concat!(
    "SELECT m.id, d.downs, (SELECT q.content FROM oe_erp_chat_message q ",
    "WHERE q.session_id = m.session_id AND q.role = 'user' AND q.created_at <= m.created_at ",
    "ORDER BY q.created_at DESC LIMIT 1) AS prompt FROM oe_erp_chat_message m JOIN (",
    "SELECT message_id, count(id) AS downs FROM oe_erp_chat_turn_feedback WHERE rating = -1 ",
    "GROUP BY message_id) d ON d.message_id = m.id WHERE ",
    answers!(),
    " ORDER BY d.downs DESC, m.created_at DESC LIMIT 5"
);

const DAILY: &str = concat!(
    "SELECT to_char(m.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD'), count(*), ",
    "sum(COALESCE(m.tokens_input, 0) + COALESCE(m.tokens_output, 0))::int8 FROM oe_erp_chat_message m WHERE ",
    answers!(),
    " GROUP BY 1"
);

const DAILY_RATINGS: &str = concat!(
    "SELECT to_char(m.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD'), count(*) FILTER (WHERE f.rating = 1), ",
    "count(*) FILTER (WHERE f.rating = -1) FROM oe_erp_chat_message m ",
    "JOIN oe_erp_chat_turn_feedback f ON f.message_id = m.id WHERE ",
    answers!(),
    " GROUP BY 1"
);

#[derive(Serialize)]
struct Snippet {
    snippet: String,
    thumbs_down: i64,
    message_id: Id,
}

#[derive(Serialize, Default)]
struct Counted {
    messages: i64,
    thumbs_up: i64,
    thumbs_down: i64,
    tokens: i64,
}

#[derive(Serialize)]
struct Day {
    date: String,
    #[serde(flatten)]
    counted: Counted,
}

#[derive(Serialize)]
struct Stats {
    window_days: i64,
    total_messages: i64,
    total_thumbs_up: i64,
    total_thumbs_down: i64,
    feedback_rate_pct: f64,
    total_tokens_input: i64,
    total_tokens_output: i64,
    cache_hit_rate_pct: f64,
    top_negative_prompts: Vec<Snippet>,
    daily_breakdown: Vec<Day>,
}

/// `round(100.0 * part / whole, 2)`, nothing over nothing being zero.
#[expect(clippy::cast_precision_loss, reason = "counts are far below what a float keeps exactly")]
fn percent(part: i64, whole: i64) -> f64 {
    if whole == 0 {
        return 0.0;
    }
    // Both languages round the exact binary value, halves to even.
    format!("{:.2}", 100.0 * part as f64 / whole as f64).parse().unwrap_or(0.0)
}

fn first_words(prompt: Option<&str>) -> String {
    // Python also takes the four separator controls for blank space.
    let text = prompt.unwrap_or_default().trim_matches(|c: char| c.is_whitespace() || ('\x1c'..='\x1f').contains(&c));
    let snippet: String = text.chars().take(120).collect();
    if snippet.is_empty() { "(no prompt text)".into() } else { snippet }
}

pub(crate) fn window(ctx: &Ctx) -> Result<i64, Stop> {
    Ok(ask::whole(ctx, "window_days", 1, 365)?.unwrap_or(30))
}

pub(crate) async fn admin(ctx: Ctx, _: Principal) -> Outcome {
    let window = window(&ctx)?;
    let now = OffsetDateTime::now_utc();
    let cutoff = now - Duration::days(window);
    let totals: Totals = sqlx::query_as(TOTALS).bind(cutoff).fetch_one(&ctx.pool).await.map_err(failed)?;
    let (up, down, rated): (i64, i64, i64) =
        sqlx::query_as(RATINGS).bind(cutoff).fetch_one(&ctx.pool).await.map_err(failed)?;
    let negative: Vec<(Id, i64, Option<String>)> =
        sqlx::query_as(NEGATIVE).bind(cutoff).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut days: BTreeMap<String, Counted> =
        (0..window).map(|back| ((now - Duration::days(back)).date().to_string(), Counted::default())).collect();
    let messages: Vec<(String, i64, i64)> = sqlx::query_as(DAILY).bind(cutoff).fetch_all(&ctx.pool).await?;
    for (day, count, tokens) in messages {
        let counted = days.entry(day).or_default();
        (counted.messages, counted.tokens) = (count, tokens);
    }
    let ratings: Vec<(String, i64, i64)> = sqlx::query_as(DAILY_RATINGS).bind(cutoff).fetch_all(&ctx.pool).await?;
    for (day, thumbs_up, thumbs_down) in ratings {
        let counted = days.entry(day).or_default();
        (counted.thumbs_up, counted.thumbs_down) = (thumbs_up, thumbs_down);
    }
    Reply::json(&Stats {
        window_days: window,
        total_messages: totals.messages,
        total_thumbs_up: up,
        total_thumbs_down: down,
        feedback_rate_pct: percent(rated, totals.messages),
        total_tokens_input: totals.tokens_in,
        total_tokens_output: totals.tokens_out,
        cache_hit_rate_pct: percent(totals.cache_hits, totals.cache_known),
        top_negative_prompts: negative
            .into_iter()
            .map(|(message_id, thumbs_down, prompt)| Snippet {
                snippet: first_words(prompt.as_deref()),
                thumbs_down,
                message_id,
            })
            .collect(),
        daily_breakdown: days.into_iter().map(|(date, counted)| Day { date, counted }).collect(),
    })
}
