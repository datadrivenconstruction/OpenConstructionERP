//! Value: the hours given back on a project, the value summaries, and how far a team has got.

mod adoption;
mod summary;

use std::collections::{BTreeMap, HashMap};

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, num::Num};
use serde::Serialize;
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let read = Access::Project { permission: Some("value.read"), rule: Rule::Shared };
    let several = Access::Permission("value.read");
    Module::new("value")
        .get("get_hours_saved", "/api/v1/value/projects/{project_id}/hours-saved", read, State::On, hours_saved)
        .get("get_value_summary", "/api/v1/value/projects/{project_id}/summary", read, State::On, summary::of_project)
        .get("get_portfolio_summary", "/api/v1/value/portfolio/summary", several, State::On, summary::of_portfolio)
        .get("get_adoption_benchmark", "/api/v1/value/adoption-benchmark", several, State::On, adoption::benchmark)
        .get(
            "get_adoption_checklist",
            "/api/v1/value/projects/{project_id}/adoption-checklist",
            read,
            State::On,
            adoption::checklist,
        )
        .get("get_time_factors", "/api/v1/value/admin/time-factors", Access::Admin, State::On, time_factors)
}

/// The minutes one assisted action displaces, as the Python server ships them, by module and action.
const DEFAULTS: [(&str, &str, u128); 9] = [
    ("ai_estimator", "ai_estimate_produced", 40),
    ("change_intelligence", "change_request_clarified", 15),
    ("change_intelligence", "comms_digest_generated", 30),
    ("change_intelligence", "delay_detected", 20),
    ("changeorders", "change_order_logged", 20),
    ("changeorders", "change_order_updated", 10),
    ("claims_evidence", "evidence_pack_assembled", 45),
    ("rfi", "rfi_answered", 25),
    ("takeoff", "takeoff_parsed", 35),
];

/// The minutes by module and action.
type Factors = HashMap<(String, String), Num>;

/// What the tenant has set. The tenant of a token without a tenant claim is its user, and only
/// such a token is answered here.
async fn own_factors(ctx: &Ctx, user: &Principal) -> Result<Vec<((String, String), Num)>, Stop> {
    let own: Vec<(String, String, String)> =
        sqlx::query_as("SELECT t.module, t.action, t.minutes::text FROM oe_value_time_factor t WHERE t.tenant_id = $1")
            .bind(&user.id)
            .fetch_all(&ctx.pool)
            .await?;
    own.into_iter()
        .map(|(module, action, minutes)| {
            let minutes = Num::read(&minutes)?.ok_or(Stop::Forward("minutes that are no number"))?;
            Ok(((module, action), minutes))
        })
        .collect()
}

fn defaults() -> impl Iterator<Item = ((String, String), Num)> {
    DEFAULTS.into_iter().map(|(module, action, minutes)| ((module.to_owned(), action.to_owned()), Num::new(minutes, 0)))
}

/// The defaults with what the tenant has set over them.
async fn factors(ctx: &Ctx, user: &Principal) -> Result<Factors, Stop> {
    let mut known: Factors = defaults().collect();
    known.extend(own_factors(ctx, user).await?);
    Ok(known)
}

#[derive(Serialize)]
struct Factor {
    module: String,
    action: String,
    minutes: Num,
    default_minutes: Option<Num>,
    is_override: bool,
}

async fn time_factors(ctx: Ctx, user: Principal) -> Outcome {
    let mut known: BTreeMap<_, _> = defaults().map(|(key, minutes)| (key, (minutes, Some(minutes), false))).collect();
    for (key, minutes) in own_factors(&ctx, &user).await? {
        let usual = known.get(&key).and_then(|(_, usual, _)| *usual);
        known.insert(key, (minutes, usual, true));
    }
    let factors: Vec<Factor> = known
        .into_iter()
        .map(|((module, action), (minutes, default_minutes, is_override))| Factor {
            module,
            action,
            minutes,
            default_minutes,
            is_override,
        })
        .collect();
    Reply::json(&serde_json::json!({ "factors": factors }))
}

/// Minutes as hours with two decimals, half away from zero.
fn hours(minutes: Num) -> Result<Num, Stop> {
    minutes.over(Num::new(60, 0))?.round(2)
}

/// The events of a project by bucket, module and action.
macro_rules! counted {
    ($key:literal) => {
        concat!(
            "SELECT ",
            $key,
            " AS key, COALESCE(t.module, '') AS module, COALESCE(t.action, '') AS action, count(*) AS events ",
            "FROM oe_activity_log t WHERE t.parent_entity_id = $1 OR t.entity_id = $1 GROUP BY 1, 2, 3"
        )
    };
}

#[derive(FromRow)]
struct Counted {
    key: String,
    module: String,
    action: String,
    events: i64,
}

#[derive(Serialize)]
struct Bucket {
    key: String,
    event_count: i64,
    unit_count: i64,
    minutes: Num,
    hours: Num,
}

#[derive(Serialize)]
struct HoursSaved<'a> {
    project_id: &'a str,
    by: &'a str,
    total_hours: Num,
    event_count: i64,
    buckets: Vec<Bucket>,
}

/// The buckets with the most hours first, equal ones by key.
fn buckets(rows: Vec<Counted>, factors: &Factors) -> Result<(Vec<Bucket>, Num, i64), Stop> {
    let mut grouped: HashMap<String, (i64, Num)> = HashMap::new();
    let (mut total, mut events) = (Num::ZERO, 0);
    for row in rows {
        let bucket = grouped.entry(row.key).or_insert((0, Num::ZERO));
        bucket.0 += row.events;
        events += row.events;
        let Some(factor) = factors.get(&(row.module, row.action)).copied() else {
            continue;
        };
        let count = u128::try_from(row.events).map_err(|_| Stop::Forward("a count below zero"))?;
        let saved = factor.times(Num::new(count, 0))?;
        bucket.1 = bucket.1.plus(saved)?;
        total = total.plus(saved)?;
    }
    let mut listed = Vec::with_capacity(grouped.len());
    for (key, (count, minutes)) in grouped {
        listed.push(Bucket { key, event_count: count, unit_count: count, minutes, hours: hours(minutes)? });
    }
    let mut unordered = false;
    listed.sort_by(|a, b| {
        let by_hours = b.hours.compare(a.hours).unwrap_or_else(|_| {
            unordered = true;
            std::cmp::Ordering::Equal
        });
        by_hours.then_with(|| a.key.cmp(&b.key))
    });
    if unordered {
        return Err(Stop::Forward("hours that are not compared here"));
    }
    Ok((listed, hours(total)?, events))
}

async fn hours_saved(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    // An axis or period Python does not know falls back, like a missing one.
    let asked = ctx.query("by").filter(|by| matches!(*by, "user" | "project" | "period"));
    let by = asked.unwrap_or("feature");
    let month = ctx.query("period") == Some("month");
    let sql = match by {
        "user" => counted!("COALESCE(t.actor_id::text, 'unknown')"),
        "project" => counted!("$1::text"),
        "period" if month => counted!("to_char(t.created_at AT TIME ZONE 'UTC', 'YYYY-MM')"),
        "period" => counted!(r#"to_char(t.created_at AT TIME ZONE 'UTC', 'IYYY-"W"IW')"#),
        _ => counted!("COALESCE(t.module, '') || '/' || COALESCE(t.action, '')"),
    };
    let rows: Vec<Counted> = sqlx::query_as(sql).bind(project).fetch_all(&ctx.pool).await?;
    let (buckets, total_hours, event_count) = buckets(rows, &factors(&ctx, &user).await?)?;
    Reply::json(&HoursSaved { project_id: project, by, total_hours, event_count, buckets })
}
