//! Value: the hours given back on a project and the minute factors behind them. The value
//! summaries are composed from other modules' figures and stay in Python.

use std::collections::{BTreeMap, HashMap};

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, num::Num};
use serde::Serialize;
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let read = Access::Project { permission: Some("value.read"), rule: Rule::Shared };
    let admin = Access::NoProject { permission: None, reason: "the factors hold for every project" };
    Module::new("value")
        .get("get_hours_saved", "/api/v1/value/projects/{project_id}/hours-saved", read, State::On, hours_saved)
        .get("get_time_factors", "/api/v1/value/admin/time-factors", admin, State::On, time_factors)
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

/// The default minutes of a pair and the ones its tenant has set.
#[derive(Default, Clone, Copy)]
struct Factor {
    default: Option<Num>,
    own: Option<Num>,
}

impl Factor {
    fn minutes(self) -> Option<Num> {
        self.own.or(self.default)
    }
}

/// Every pair with a factor, in the order Python sorts them. The tenant of a token without a
/// tenant claim is its user, and only such a token is answered here.
async fn factors(ctx: &Ctx, user: &Principal) -> Result<BTreeMap<(String, String), Factor>, Stop> {
    let mut known: BTreeMap<(String, String), Factor> = DEFAULTS
        .into_iter()
        .map(|(module, action, minutes)| {
            let factor = Factor { default: Some(Num::new(minutes, 0)), own: None };
            ((module.to_owned(), action.to_owned()), factor)
        })
        .collect();
    let own: Vec<(String, String, String)> =
        sqlx::query_as("SELECT t.module, t.action, t.minutes::text FROM oe_value_time_factor t WHERE t.tenant_id = $1")
            .bind(&user.id)
            .fetch_all(&ctx.pool)
            .await?;
    for (module, action, minutes) in own {
        known.entry((module, action)).or_default().own = Num::read(&minutes)?;
    }
    Ok(known)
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
fn buckets(rows: Vec<Counted>, factors: &BTreeMap<(String, String), Factor>) -> Result<(Vec<Bucket>, Num, i64), Stop> {
    let mut grouped: HashMap<String, (i64, Num)> = HashMap::new();
    let (mut total, mut events) = (Num::ZERO, 0);
    for row in rows {
        let bucket = grouped.entry(row.key).or_insert((0, Num::ZERO));
        bucket.0 += row.events;
        events += row.events;
        let Some(factor) = factors.get(&(row.module, row.action)).and_then(|factor| factor.minutes()) else {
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
    let by = match ctx.query("by") {
        Some(by @ ("user" | "project" | "period")) => by,
        _ => "feature",
    };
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

#[derive(Serialize)]
struct FactorRow {
    module: String,
    action: String,
    minutes: Num,
    default_minutes: Option<Num>,
    is_override: bool,
}

#[derive(Serialize)]
struct Factors {
    factors: Vec<FactorRow>,
}

async fn time_factors(ctx: Ctx, user: Principal) -> Outcome {
    if !user.is_admin() {
        return Err(Stop::Forward("who is no administrator, Python refuses in its own words"));
    }
    let listed = factors(&ctx, &user)
        .await?
        .into_iter()
        .filter_map(|((module, action), factor)| {
            let minutes = factor.minutes()?;
            Some(FactorRow {
                module,
                action,
                minutes,
                default_minutes: factor.default,
                is_override: factor.own.is_some(),
            })
        })
        .collect();
    Reply::json(&Factors { factors: listed })
}
