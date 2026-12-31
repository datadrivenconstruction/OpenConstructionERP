//! The figures worked out of the bookings: actual hours, the feed of them, the labour budget, the
//! suggestion for a new booking, the saved levelling scenarios and the view of one resource.

use std::collections::BTreeMap;

use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop, ask, body, moment, projects,
    stored::{Id, Record, Stored, failed},
    text::py_strip,
};
use rust_decimal::{Decimal, RoundingStrategy};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::reads::{
    ASSIGNMENTS, Assignment, CERTIFICATIONS, Certification, RESOURCES, Resource, ResourceSkill, SKILLS_OF,
    moment_asked, one,
};

include!(concat!(env!("OUT_DIR"), "/minor_units.rs"));

const READ: &str = "resources.read";

pub(crate) fn declare(module: Module) -> Module {
    let company = Access::NoProject { permission: Some(READ), reason: "bookings are narrowed to reachable projects" };
    let record = Access::NoProject { permission: Some(READ), reason: "the handler checks the project" };
    module
        .get(
            "get_assignment_actual_hours",
            "/api/v1/resources/assignments/{assignment_id}/actual-hours",
            record,
            State::On,
            actual_hours,
        )
        .get("effort_suggestion", "/api/v1/resources/assignments/effort-suggestion", company, State::On, suggestion)
        .get("assignments_feed", "/api/v1/resources/portfolio/feed/assignments", company, State::On, feed)
        .get("portfolio_labour_budget", "/api/v1/resources/portfolio/labour-budget", record, State::On, budget)
        .get("levelling_scenarios", "/api/v1/resources/portfolio/leveling/scenarios", company, State::On, scenarios)
        .get("resource_dashboard", "/api/v1/resources/resources/{resource_id}/dashboard", company, State::On, board)
}

/// `accessible_project_ids`: `$1` is the user, `$2` whether an administrator.
macro_rules! reachable {
    () => {
        "SELECT j.id::text FROM oe_projects_project j WHERE j.owner_id::text = $1 \
         OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                     WHERE m.user_id::text = $1) \
         OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
            IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id::text = $1)"
    };
}

/// `actual_hours_by_assignment` for one booking `a`: the approved lines `h`.
macro_rules! field_time {
    () => {
        "LATERAL (SELECT sum(l.hours) AS total, count(*) AS lines FROM oe_field_time_line l \
         JOIN oe_field_time_timesheet s ON s.id = l.timesheet_id WHERE s.status = 'approved' \
         AND s.project_id = a.project_id AND l.resource_id = a.resource_id \
         AND s.date::text >= to_char(a.start_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') \
         AND s.date::text <= to_char(a.end_at AT TIME ZONE 'UTC', 'YYYY-MM-DD')) h"
    };
}

/// `resolve_actual_hours`: the override, else the field time, else nothing.
macro_rules! actual {
    () => {
        "COALESCE(a.actual_override_h, NULLIF(h.total, 0), 0)"
    };
}

// ── Actual hours of one booking ──────────────────────────────────────────────

#[derive(FromRow, Serialize)]
struct Hours {
    assignment_id: Id,
    field_time_h: Money,
    override_h: Option<Money>,
    actual_h: Money,
    source: String,
    #[serde(skip)]
    project_id: Option<Id>,
}

async fn actual_hours(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Hours> = sqlx::query_as(concat!(
        "SELECT a.id AS assignment_id, COALESCE(h.total, 0) AS field_time_h, a.actual_override_h AS override_h, ",
        actual!(),
        " AS actual_h, CASE WHEN a.actual_override_h IS NOT NULL THEN 'manual' WHEN h.lines > 0 THEN 'field_time' \
         ELSE 'none' END AS source, a.project_id FROM oe_resources_assignment a, ",
        field_time!(),
        " WHERE a.id::text = $1"
    ))
    .bind(ctx.id("assignment_id")?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python words this refusal"))?;
    if let Some(project) = &row.project_id {
        projects::check(&ctx.pool, &project.0, &user, Rule::Shared).await?;
    }
    Reply::json(&row)
}

// ── Suggested effort ─────────────────────────────────────────────────────────

/// One completed booking: its actual hours, its length in days and what was planned.
#[derive(FromRow)]
struct Sample {
    actual: Decimal,
    days: i32,
    planned: Option<Decimal>,
}

const SAMPLES: &str = concat!(
    "SELECT ",
    actual!(),
    " AS actual, GREATEST((a.end_at AT TIME ZONE 'UTC')::date - (a.start_at AT TIME ZONE 'UTC')::date + 1, 1) AS days, \
     a.planned_effort_h AS planned FROM oe_resources_assignment a, ",
    field_time!(),
    " WHERE a.resource_id IN (SELECT r.id FROM oe_resources_resource r WHERE CASE WHEN $4 THEN r.id::text = $3 \
     ELSE r.resource_type = (SELECT resource_type FROM oe_resources_resource WHERE id::text = $3) END) \
     AND a.status = 'completed' AND ($2::bool OR a.project_id::text IN (",
    reachable!(),
    ")) ORDER BY a.end_at DESC LIMIT 200"
);

#[derive(Debug, Default, PartialEq, Serialize)]
struct Suggestion {
    sample_size: usize,
    confidence: &'static str,
    hours_per_day: Option<String>,
    suggested_effort_h: Option<String>,
    overrun_factor: Option<String>,
    basis: &'static str,
}

/// `Decimal.quantize(Decimal("0.01"))`, half to even. A value that only looks like a half goes to
/// Python, whose last digits may differ.
fn cents(value: Decimal) -> Result<String, Stop> {
    let off = ((value * Decimal::ONE_HUNDRED).fract().abs() - Decimal::new(5, 1)).abs();
    if !off.is_zero() && off < Decimal::new(1, 15) {
        return Err(Stop::Forward("a quotient next to a half"));
    }
    let mut rounded = value.round_dp_with_strategy(2, RoundingStrategy::MidpointNearestEven);
    rounded.rescale(2);
    Ok(rounded.to_string())
}

/// `statistics.median`.
fn median(mut values: Vec<Decimal>) -> Decimal {
    values.sort_unstable();
    let middle = values.len() / 2;
    if values.len() % 2 == 1 { values[middle] } else { (values[middle - 1] + values[middle]) / Decimal::TWO }
}

/// `effort_history.suggest`, without the basis.
fn suggest(samples: &[Sample], days: i64) -> Result<Suggestion, Stop> {
    let worked = |sample: &&Sample| sample.actual > Decimal::ZERO;
    let rates: Vec<Decimal> =
        samples.iter().filter(worked).filter(|s| s.days > 0).map(|s| s.actual / Decimal::from(s.days)).collect();
    if rates.len() < 3 {
        return Ok(Suggestion { sample_size: rates.len(), confidence: "none", ..Suggestion::default() });
    }
    let ratios: Vec<Decimal> = samples
        .iter()
        .filter(worked)
        .filter_map(|s| s.planned.filter(|planned| *planned > Decimal::ZERO).map(|planned| s.actual / planned))
        .collect();
    let overrun_factor = if ratios.len() >= 3 { Some(cents(median(ratios))?) } else { None };
    let size = rates.len();
    let rate = median(rates);
    let effort = rate.checked_mul(Decimal::from(days)).ok_or(Stop::Forward("hours beyond counting"))?;
    Ok(Suggestion {
        sample_size: size,
        confidence: if size >= 10 { "high" } else { "medium" },
        hours_per_day: Some(cents(rate)?),
        suggested_effort_h: Some(cents(effort)?),
        overrun_factor,
        basis: "",
    })
}

/// The history of the resource itself, or else of every resource of its type.
async fn samples(ctx: &Ctx, user: &Principal, resource: &str, own: bool) -> Result<Vec<Sample>, Stop> {
    sqlx::query_as(SAMPLES)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(resource)
        .bind(own)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)
}

async fn suggestion(ctx: Ctx, user: Principal) -> Outcome {
    let resource = ask::required(ask::id(&ctx, "resource_id")?)?;
    let days = ask::whole(&ctx, "days", 1, 3650)?.unwrap_or(5);
    let found: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_resources_resource WHERE id::text = $1")
        .bind(resource)
        .fetch_optional(&ctx.pool)
        .await?;
    if found.is_none() {
        return Err(Stop::Forward("no such resource, which Python says in its own words"));
    }
    let mut out = suggest(&samples(&ctx, &user, resource, true).await?, days)?;
    out.basis = "resource";
    if out.confidence == "none" {
        out = suggest(&samples(&ctx, &user, resource, false).await?, days)?;
        out.basis = "resource_type";
    }
    Reply::json(&out)
}

// ── Feed ─────────────────────────────────────────────────────────────────────

/// `FEED_LIMIT`.
const PAGE: usize = 1000;

#[derive(FromRow, Serialize)]
struct FeedRow {
    id: Id,
    project_id: Option<Id>,
    resource_id: Id,
    activity_id: Option<Id>,
    status: String,
    priority: i32,
    start_at: String,
    end_at: String,
    allocation_percent: i32,
    planned_effort_h: Option<String>,
    remaining_effort_h: Option<String>,
    actual_h: String,
    cost_rate: String,
    currency: String,
    updated_at: String,
    #[serde(skip)]
    stamp: String,
}

const FEED: &str = concat!(
    "SELECT a.id, a.project_id, a.resource_id, a.activity_id, a.status, a.priority, ",
    moment!("a.start_at"),
    " AS start_at, ",
    moment!("a.end_at"),
    " AS end_at, a.allocation_percent, a.planned_effort_h::text AS planned_effort_h, \
     a.remaining_effort_h::text AS remaining_effort_h, (",
    actual!(),
    ")::text AS actual_h, a.cost_rate::text AS cost_rate, a.currency, ",
    moment!("a.updated_at"),
    " AS updated_at, replace(to_char(a.updated_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US'), \
     '.000000', '') || '+00:00' AS stamp FROM oe_resources_assignment a, ",
    field_time!(),
    " WHERE a.project_id IS NOT NULL AND ($2::bool OR a.project_id::text IN (",
    reachable!(),
    ")) AND ($3::text IS NULL OR a.updated_at >= $3::timestamptz) \
     AND ($4::text IS NULL OR (a.updated_at, a.id::text) > ($4::timestamptz, $5::text)) \
     ORDER BY a.updated_at, a.id LIMIT 1001"
);

/// The cursor as this server and Python write it. Python also reads other spellings.
fn position(cursor: &str) -> Result<(&str, &str), Stop> {
    let unsure = Stop::Forward("a cursor written another way");
    let Some((moment, id)) = cursor.split_once('|') else { return Err(unsure) };
    let clock = moment.strip_suffix("+00:00").filter(|clock| matches!(clock.len(), 19 | 26));
    let real = clock.is_some() && body::moment(&Value::from(moment)).is_some();
    let lower = id.len() == 36 && body::id(&Value::from(id)).is_some() && !id.bytes().any(|b| b.is_ascii_uppercase());
    if real && lower { Ok((moment, id)) } else { Err(unsure) }
}

async fn feed(ctx: Ctx, user: Principal) -> Outcome {
    let since = moment_asked(&ctx, "updated_since")?;
    let after = ctx.query("cursor").filter(|text| !text.is_empty()).map(position).transpose()?;
    let mut rows: Vec<FeedRow> = sqlx::query_as(FEED)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(since)
        .bind(after.map(|(moment, _)| moment))
        .bind(after.map(|(_, id)| id))
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let more = rows.len() > PAGE;
    rows.truncate(PAGE);
    let next_cursor = rows.last().filter(|_| more).map(|last| format!("{}|{}", last.stamp, last.id.0));
    #[derive(Serialize)]
    struct Feed {
        rows: Vec<FeedRow>,
        next_cursor: Option<String>,
    }
    Reply::json(&Feed { rows, next_cursor })
}

// ── Labour budget ────────────────────────────────────────────────────────────

/// One live booking as `labour_budget.Line` has it, with what its project says.
#[derive(FromRow)]
struct Line {
    project_id: String,
    currency: String,
    rate: Decimal,
    planned_h: Decimal,
    actual_h: Decimal,
    etc_h: Option<Decimal>,
    project_name: String,
    own_currency: String,
    budget: Option<String>,
}

const LINES: &str = concat!(
    "SELECT a.project_id::text AS project_id, COALESCE(NULLIF(a.currency, ''), p.currency, '') AS currency, \
     COALESCE(NULLIF(a.cost_rate, 0), 0) AS rate, COALESCE(NULLIF(a.planned_effort_h, 0), 0) AS planned_h, ",
    actual!(),
    " AS actual_h, CASE WHEN a.remaining_effort_h IS NULL AND a.status = 'completed' THEN 0 \
     ELSE a.remaining_effort_h END AS etc_h, COALESCE(p.name, '') AS project_name, \
     COALESCE(p.currency, '') AS own_currency, (p.metadata::jsonb -> 'labour_budget')::text AS budget \
     FROM oe_resources_assignment a LEFT JOIN oe_projects_project p ON p.id = a.project_id, ",
    field_time!(),
    " WHERE a.status IN ('proposed', 'confirmed', 'in_progress', 'completed') AND a.project_id IS NOT NULL \
     AND CASE WHEN $3::text IS NOT NULL THEN a.project_id::text = $3 ELSE $2::bool OR a.project_id::text IN (",
    reachable!(),
    ") END"
);

/// `parse_budget` of the stored JSON. Anything but a plain number or a blank goes to Python.
fn parse_budget(stored: Option<&str>) -> Result<Option<Decimal>, Stop> {
    let unsure = Stop::Forward("a budget Python reads its own way");
    let value: Value = match stored {
        None => return Ok(None),
        Some(text) => serde_json::from_str(text).map_err(|_| Stop::Forward("a budget that is no JSON"))?,
    };
    let text = match &value {
        Value::Null => return Ok(None),
        Value::String(text) => py_strip(text).to_owned(),
        Value::Number(number) if number.is_u64() => number.to_string(),
        _ => return Err(unsure),
    };
    if text.is_empty() {
        return Ok(None);
    }
    if !text.bytes().all(|b| b.is_ascii_digit() || b == b'.') {
        return Err(unsure);
    }
    Decimal::from_str_exact(&text).map(Some).map_err(|_| unsure)
}

/// `value.quantize(money_quantum(currency), ROUND_HALF_UP)`.
fn money(value: Decimal, currency: &str) -> String {
    let places = listed(&py_strip(currency).to_uppercase());
    let mut rounded = value.round_dp_with_strategy(places, RoundingStrategy::MidpointAwayFromZero);
    rounded.rescale(places);
    rounded.to_string()
}

#[derive(Serialize)]
struct Budgeted {
    project_id: String,
    project_name: String,
    currency: String,
    planned_h: String,
    actual_h: String,
    etc_h: Option<String>,
    not_estimated: usize,
    planned_cost: String,
    actual_cost: String,
    etc_cost: Option<String>,
    eac_cost: Option<String>,
    budget: Option<String>,
    variance: Option<String>,
    status: &'static str,
}

/// `budget_status`.
fn spent(eac: Decimal, budget: Option<Decimal>) -> &'static str {
    match budget {
        None => "no_budget",
        Some(budget) if eac > budget => "over",
        Some(budget) if budget > Decimal::ZERO && eac >= budget * Decimal::new(9, 1) => "at_risk",
        Some(_) => "ok",
    }
}

/// `labour_budget.summarise`, one group of one project and currency.
fn summed(currency: String, lines: &[Line]) -> Result<Budgeted, Stop> {
    let first = lines.first().ok_or(Stop::Forward("a group without bookings"))?;
    let total = |values: &mut dyn Iterator<Item = Decimal>| values.fold(Decimal::ZERO, |sum, value| sum + value);
    let planned = total(&mut lines.iter().map(|l| l.planned_h * l.rate));
    let actual = total(&mut lines.iter().map(|l| l.actual_h * l.rate));
    let remaining = total(&mut lines.iter().filter_map(|l| l.etc_h.map(|etc| etc * l.rate)));
    let not_estimated = lines.iter().filter(|l| l.etc_h.is_none()).count();
    let etc = (not_estimated == 0).then_some(remaining);
    let eac = etc.map(|etc| actual + etc);
    let known = actual + remaining;
    let own = currency == first.own_currency || first.own_currency.is_empty();
    let budget = if own { parse_budget(first.budget.as_deref())? } else { None };
    let status = match (eac, budget) {
        (None, Some(budget)) if known <= budget => "not_estimated",
        _ => spent(eac.unwrap_or(known), budget),
    };
    let cost = |value: Decimal| money(value, &currency);
    Ok(Budgeted {
        project_id: first.project_id.clone(),
        project_name: first.project_name.clone(),
        planned_h: total(&mut lines.iter().map(|l| l.planned_h)).to_string(),
        actual_h: total(&mut lines.iter().map(|l| l.actual_h)).to_string(),
        etc_h: (not_estimated == 0).then(|| total(&mut lines.iter().filter_map(|l| l.etc_h)).to_string()),
        not_estimated,
        planned_cost: cost(planned),
        actual_cost: cost(actual),
        etc_cost: etc.map(cost),
        eac_cost: eac.map(cost),
        budget: budget.map(cost),
        variance: budget.zip(eac).map(|(budget, eac)| cost(budget - eac)),
        status,
        currency,
    })
}

async fn budget(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?;
    if let Some(project) = project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let lines: Vec<Line> = sqlx::query_as(LINES)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(project)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut groups: BTreeMap<(String, String), Vec<Line>> = BTreeMap::new();
    for line in lines {
        groups.entry((line.project_id.clone(), line.currency.clone())).or_default().push(line);
    }
    let rows = groups.into_iter().map(|((_, currency), lines)| summed(currency, &lines));
    #[derive(Serialize)]
    struct Budget {
        rows: Vec<Budgeted>,
    }
    Reply::json(&Budget { rows: rows.collect::<Result<_, _>>()? })
}

// ── Levelling scenarios ──────────────────────────────────────────────────────

#[derive(FromRow, Serialize)]
struct Scenario {
    id: Id,
    name: String,
    status: String,
    params: Stored<Record>,
    base_hash: String,
    created_by: Option<String>,
    created_at: String,
    applied_by: Option<String>,
    applied_at: Option<String>,
    undone_by: Option<String>,
    undone_at: Option<String>,
}

/// The scenarios the caller sees: those pinned to no project or to one within reach.
macro_rules! pinned {
    () => {
        "FROM oe_resources_levelling_scenario t WHERE ($2::bool OR COALESCE(t.params::jsonb ->> 'project_id', '') = '' \
         OR t.params::jsonb ->> 'project_id' IN ("
    };
}

const SCENARIOS: &str = concat!(
    "SELECT t.id, t.name, t.status, t.params::text AS params, t.base_hash, t.created_by, ",
    moment!("t.created_at"),
    " AS created_at, t.applied_by, ",
    moment!("t.applied_at"),
    " AS applied_at, t.undone_by, ",
    moment!("t.undone_at"),
    " AS undone_at ",
    pinned!(),
    reachable!(),
    ")) ORDER BY t.created_at DESC OFFSET $3 LIMIT $4"
);

const SCENARIO_COUNT: &str = concat!("SELECT count(*) ", pinned!(), reachable!(), "))");

async fn scenarios(ctx: Ctx, user: Principal) -> Outcome {
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(100);
    let total: i64 =
        sqlx::query_scalar(SCENARIO_COUNT).bind(&user.id).bind(user.is_admin()).fetch_one(&ctx.pool).await?;
    let items: Vec<Scenario> = sqlx::query_as(SCENARIOS)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(offset)
        .bind(limit)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    #[derive(Serialize)]
    struct Listed {
        items: Vec<Scenario>,
        total: i64,
        offset: i64,
        limit: i64,
    }
    Reply::json(&Listed { items, total, offset, limit })
}

// ── One resource ─────────────────────────────────────────────────────────────

/// How one of the last 500 bookings counts, in the order of the list.
#[derive(FromRow)]
struct Standing {
    seen: bool,
    active: bool,
    upcoming: bool,
    overlap: Option<f64>,
    allocation_percent: i32,
}

/// `$3` is the moment the whole answer is worked out at.
const STANDING: &str = concat!(
    "SELECT ($2::bool OR a.project_id IS NULL OR a.project_id::text IN (",
    reachable!(),
    ")) AS seen, a.status IN ('proposed', 'confirmed', 'in_progress') AND a.start_at <= $3::timestamptz \
     AND $3::timestamptz <= a.end_at AS active, a.status IN ('proposed', 'confirmed') \
     AND a.start_at > $3::timestamptz AS upcoming, CASE WHEN a.status NOT IN ('cancelled', 'proposed') \
     THEN extract(epoch FROM LEAST($3::timestamptz, a.end_at) \
     - GREATEST($3::timestamptz - interval '720 hours', a.start_at))::float8 END AS overlap, \
     a.allocation_percent FROM oe_resources_assignment a WHERE a.resource_id::text = $4 \
     ORDER BY a.start_at DESC, a.id LIMIT 500"
);

#[derive(Serialize)]
struct Utilization<'a> {
    resource_id: &'a str,
    period_start: String,
    period_end: String,
    utilization_percent: f64,
    hours_assigned: f64,
    hours_available: f64,
}

/// `round(value, 2)`.
fn two_places(value: f64) -> Result<f64, Stop> {
    format!("{value:.2}").parse().map_err(|_| Stop::Forward("hours that are no number"))
}

/// `compute_resource_utilization` over the thirty days, the sums in Python's order.
fn assigned(bookings: &[Standing]) -> f64 {
    let mut hours = 0.0;
    for booking in bookings {
        if let Some(seconds) = booking.overlap.filter(|seconds| *seconds > 0.0) {
            hours += seconds / 86400.0 * 8.0 * (f64::from(booking.allocation_percent) / 100.0);
        }
    }
    hours
}

async fn board(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("resource_id")?;
    let resource: Resource = one(&ctx, RESOURCES, "resource_id").await?;
    let (now, before): (String, String) = sqlx::query_as(concat!(
        "SELECT ",
        moment!("t.now"),
        ", ",
        moment!("(t.now - interval '720 hours')"),
        " FROM (SELECT now() AS now) t"
    ))
    .fetch_one(&ctx.pool)
    .await?;
    let standing: Vec<Standing> = sqlx::query_as(STANDING)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(&now)
        .bind(id)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut query = sqlx::QueryBuilder::new(ASSIGNMENTS);
    query.push("WHERE t.resource_id = ").push_bind(id.to_owned()).push(" ORDER BY t.start_at DESC, t.id LIMIT 500");
    let listed: Vec<Assignment> = query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    let (mut active, mut upcoming) = (Vec::new(), Vec::new());
    for (booking, standing) in listed.into_iter().zip(&standing) {
        if standing.seen && standing.active {
            active.push(booking);
        } else if standing.seen && standing.upcoming && upcoming.len() < 50 {
            upcoming.push(booking);
        }
    }
    let certifications: Vec<Certification> = {
        let mut query = sqlx::QueryBuilder::new(CERTIFICATIONS);
        query.push("WHERE t.resource_id = ").push_bind(id.to_owned());
        query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?
    };
    let expiring: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_resources_certification WHERE resource_id::text = $1 AND status = 'valid' \
         AND valid_until <> '' AND valid_until COLLATE \"C\" BETWEEN to_char($2::timestamptz AT TIME ZONE 'UTC', \
         'YYYY-MM-DD') AND to_char(($2::timestamptz AT TIME ZONE 'UTC') + interval '60 days', 'YYYY-MM-DD')",
    )
    .bind(id)
    .bind(&now)
    .fetch_one(&ctx.pool)
    .await?;
    let skills: Vec<ResourceSkill> = sqlx::query_as(SKILLS_OF).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let hours = assigned(&standing);
    #[derive(Serialize)]
    struct Dashboard<'a> {
        resource: Resource,
        active_assignments: Vec<Assignment>,
        upcoming_assignments: Vec<Assignment>,
        certifications: Vec<Certification>,
        skills: Vec<ResourceSkill>,
        expiring_certifications_count: i64,
        utilization_30d: Utilization<'a>,
    }
    Reply::json(&Dashboard {
        resource,
        active_assignments: active,
        upcoming_assignments: upcoming,
        certifications,
        skills,
        expiring_certifications_count: expiring,
        utilization_30d: Utilization {
            resource_id: id,
            period_start: before,
            period_end: now,
            utilization_percent: two_places(hours / 240.0 * 100.0)?,
            hours_assigned: two_places(hours)?,
            hours_available: 240.0,
        },
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample(actual: i64, days: i32, planned: i64) -> Sample {
        Sample { actual: Decimal::from(actual), days, planned: Some(Decimal::from(planned)) }
    }

    /// Values of `effort_history.suggest([(8, 1, 10), (10, 3, 10), (30, 4, 25), (9, 2, 0)], 5)`:
    /// rates 8, 3.33.., 7.5 and 4.5 have the median 6; ratios 0.8, 1, 1.2 have the median 1.
    #[test]
    fn suggests_the_median() {
        let samples = [sample(8, 1, 10), sample(10, 3, 10), sample(30, 4, 25), sample(9, 2, 0)];
        let out = suggest(&samples, 5).ok().unwrap_or_default();
        assert_eq!((out.sample_size, out.confidence), (4, "medium"));
        assert_eq!(out.hours_per_day.as_deref(), Some("6.00"));
        assert_eq!(out.suggested_effort_h.as_deref(), Some("30.00"));
        assert_eq!(out.overrun_factor.as_deref(), Some("1.00"));
    }
}
