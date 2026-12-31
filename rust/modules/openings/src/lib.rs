//! Openings: the requests of a project, their counts, the approved register and the market presets.

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask,
    json::one_decimal,
    moment, projects,
    stored::{Fraction, Id, Record, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;
use time::OffsetDateTime;

#[must_use]
pub fn module() -> Module {
    let read = Access::Project { permission: Some("openings.read"), rule: Rule::Shared };
    let all = Access::Permission("openings.read");
    let one = Access::NoProject { permission: Some("openings.read"), reason: "the project is that of the opening" };
    Module::new("openings")
        .get("list_openings", "/api/v1/openings/", read, State::On, list_openings)
        .reading(|ctx| page(ctx, 50).map(drop))
        .get("opening_stats", "/api/v1/openings/stats/", read, State::On, opening_stats)
        .get("approved_register", "/api/v1/openings/register/", read, State::On, approved_register)
        .reading(|ctx| page(ctx, 500).map(drop))
        .get("presets", "/api/v1/openings/presets/", all, State::On, presets)
        .get("get_settings", "/api/v1/openings/settings/", read, State::On, get_settings)
        .get("get_opening", "/api/v1/openings/{opening_id}", one, State::On, get_opening)
        .write_body(
            "create_opening",
            Method::POST,
            "/api/v1/openings/",
            Access::NoProject { permission: Some("openings.create"), reason: "the handler checks the project named" },
            State::On,
            gated::create_opening,
        )
        .write(
            "delete_opening",
            Method::DELETE,
            "/api/v1/openings/{opening_id}",
            Access::NoProject { permission: Some("openings.delete"), reason: "the project is that of the opening" },
            State::On,
            write::delete_opening,
        )
        .write_body(
            "update_opening",
            Method::PATCH,
            "/api/v1/openings/{opening_id}",
            Access::NoProject { permission: Some("openings.update"), reason: "the project is that of the opening" },
            State::On,
            gated::update_opening,
        )
        // It publishes an event, and waits for the proof of the way events take.
        .write_body(
            "transition_opening",
            Method::POST,
            "/api/v1/openings/{opening_id}/transition/",
            one,
            State::Off,
            transition::transition_opening,
        )
}

#[derive(Serialize, FromRow)]
struct Opening {
    id: Id,
    project_id: Id,
    number: String,
    title: String,
    description: String,
    status: String,
    requesting_discipline: String,
    host_discipline: String,
    host_model_id: Option<String>,
    host_element_id: Option<String>,
    host_stable_id: Option<String>,
    host_element_name: Option<String>,
    host_element_type: Option<String>,
    host_thickness_mm: Option<String>,
    host_fire_rating: Option<String>,
    penetrating_model_id: Option<String>,
    penetrating_stable_id: Option<String>,
    penetrating_element_name: Option<String>,
    penetrating_system: String,
    shape: String,
    width_mm: Option<String>,
    height_mm: Option<String>,
    diameter_mm: Option<String>,
    clearance_mm: Option<String>,
    fire_rating_required: Option<String>,
    seal_system: Option<String>,
    sleeve_required: bool,
    firestop_required: bool,
    level: Option<String>,
    elevation_m: Option<String>,
    x: Option<Fraction>,
    y: Option<Fraction>,
    z: Option<Fraction>,
    document_id: Option<String>,
    page: Option<i32>,
    sheet_x: Option<Fraction>,
    sheet_y: Option<Fraction>,
    source_kind: String,
    source_id: Option<String>,
    clash_result_id: Option<String>,
    clash_issue_id: Option<String>,
    clash_resolved_run_id: Option<String>,
    clash_resolved_at: Option<String>,
    reviewer_id: Option<String>,
    due_date: Option<String>,
    submitted_at: Option<String>,
    decided_at: Option<String>,
    decided_by: Option<String>,
    decision_note: Option<String>,
    built_at: Option<String>,
    verified_at: Option<String>,
    verified_by: Option<String>,
    inspection_id: Option<String>,
    punch_item_id: Option<String>,
    revision: i32,
    history: Stored<Vec<Record>>,
    created_by: Option<String>,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    allowed_transitions: &'static [&'static str],
    #[sqlx(skip)]
    validation_warnings: Vec<Value>,
    #[serde(skip)]
    seq: i32,
}

/// The statuses a request may move to, in the order Python sorts them.
fn transitions(status: &str) -> &'static [&'static str] {
    match status {
        "draft" => &["submitted", "withdrawn"],
        "submitted" => &["draft", "under_review", "withdrawn"],
        "under_review" => &["approved", "approved_with_changes", "rejected"],
        "approved" | "approved_with_changes" => &["built"],
        "rejected" => &["draft", "withdrawn"],
        "built" => &["verified"],
        _ => &[],
    }
}

impl Opening {
    fn ready(mut self) -> Self {
        self.allowed_transitions = transitions(&self.status);
        self
    }
}

macro_rules! openings {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.project_id, t.number, t.title, t.description, t.status, t.requesting_discipline, ",
            "t.host_discipline, t.host_model_id, t.host_element_id, t.host_stable_id, t.host_element_name, ",
            "t.host_element_type, trim_scale(t.host_thickness_mm)::text AS host_thickness_mm, t.host_fire_rating, ",
            "t.penetrating_model_id, t.penetrating_stable_id, t.penetrating_element_name, t.penetrating_system, ",
            "t.shape, trim_scale(t.width_mm)::text AS width_mm, trim_scale(t.height_mm)::text AS height_mm, ",
            "trim_scale(t.diameter_mm)::text AS diameter_mm, trim_scale(t.clearance_mm)::text AS clearance_mm, ",
            "t.fire_rating_required, t.seal_system, t.sleeve_required, t.firestop_required, t.level, ",
            "trim_scale(t.elevation_m)::text AS elevation_m, t.x, t.y, t.z, t.document_id, t.page, t.sheet_x, ",
            "t.sheet_y, t.source_kind, t.source_id, t.clash_result_id, t.clash_issue_id, t.clash_resolved_run_id, ",
            moment!("t.clash_resolved_at"),
            " AS clash_resolved_at, t.reviewer_id, t.due_date::text AS due_date, ",
            moment!("t.submitted_at"),
            " AS submitted_at, ",
            moment!("t.decided_at"),
            " AS decided_at, t.decided_by, t.decision_note, ",
            moment!("t.built_at"),
            " AS built_at, ",
            moment!("t.verified_at"),
            " AS verified_at, t.verified_by, t.inspection_id, t.punch_item_id, t.revision, ",
            "t.history::text AS history, t.created_by, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at, t.seq FROM oe_openings_request t ",
            $rest
        )
    };
}

macro_rules! listed {
    () => {
        "WHERE t.project_id = $1 AND (cardinality($2::text[]) = 0 OR t.status = ANY($2)) \
         AND ($3::text IS NULL OR t.level = $3) AND ($4::text IS NULL OR t.host_stable_id = $4) \
         AND ($5::text IS NULL OR t.source_kind = $5) AND ($6::text IS NULL OR t.source_id = $6) \
         AND ($7::text IS NULL OR t.title ILIKE $7 OR t.number ILIKE $7 OR t.host_element_name ILIKE $7) "
    };
}

#[derive(Serialize)]
struct Listing {
    items: Vec<Opening>,
    total: i64,
    offset: i64,
    limit: i64,
}

const LONGEST: usize = 2000;

/// `offset` and `limit`, the latter with the route's own default.
fn page(ctx: &Ctx, usual: i64) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(ctx, "limit", 1, 500)?.unwrap_or(usual);
    Ok((offset, limit))
}

async fn list_openings(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let statuses: Vec<String> = ctx.queries("status").into_iter().map(str::to_owned).collect();
    if statuses.iter().any(|status| status.contains('\0')) {
        return Err(Stop::Forward("a query value that Python may refuse"));
    }
    let level = ask::text(&ctx, "level", 0, LONGEST)?;
    let host = ask::text(&ctx, "host_stable_id", 0, LONGEST)?;
    let kind = ask::text(&ctx, "source_kind", 0, LONGEST)?;
    let source = ask::text(&ctx, "source_id", 0, LONGEST)?;
    let like =
        ask::text(&ctx, "q", 0, 200)?.filter(|text| !text.is_empty()).map(|text| format!("%{}%", py_strip(text)));
    let (offset, limit) = page(&ctx, 50)?;
    let items: Vec<Opening> =
        sqlx::query_as(concat!(openings!(""), listed!(), "ORDER BY t.seq DESC LIMIT $8 OFFSET $9"))
            .bind(project)
            .bind(&statuses)
            .bind(level)
            .bind(host)
            .bind(kind)
            .bind(source)
            .bind(&like)
            .bind(limit)
            .bind(offset)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    let total: i64 = sqlx::query_scalar(concat!("SELECT count(*) FROM oe_openings_request t ", listed!()))
        .bind(project)
        .bind(&statuses)
        .bind(level)
        .bind(host)
        .bind(kind)
        .bind(source)
        .bind(&like)
        .fetch_one(&ctx.pool)
        .await?;
    Reply::json(&Listing { items: items.into_iter().map(Opening::ready).collect(), total, offset, limit })
}

#[derive(FromRow)]
struct Counted {
    status: String,
    level: Option<String>,
    overdue: bool,
    /// Microseconds from submission to decision.
    wait: Option<i64>,
}

#[derive(Serialize)]
struct Stats {
    total: usize,
    open: i64,
    awaiting_decision: i64,
    overdue: usize,
    approved: i64,
    rejected: i64,
    built: i64,
    verified: i64,
    avg_approval_days: Option<f64>,
    by_status: Map<String, Value>,
    by_level: Map<String, Value>,
}

const APPROVED: [&str; 4] = ["approved", "approved_with_changes", "built", "verified"];

fn count(into: &mut Map<String, Value>, key: &str) {
    let so_far = into.get(key).and_then(Value::as_i64).unwrap_or(0);
    into.insert(key.to_owned(), json!(so_far + 1));
}

/// `sum()` of floats in Python 3.12 and later, which keeps what each addition loses.
fn py_sum(values: &[f64]) -> f64 {
    let (mut total, mut lost) = (0.0_f64, 0.0_f64);
    for &value in values {
        let next = total + value;
        lost += if total.abs() >= value.abs() { (total - next) + value } else { (value - next) + total };
        total = next;
    }
    if lost != 0.0 && lost.is_finite() { total + lost } else { total }
}

#[allow(clippy::cast_precision_loss)]
fn summed(rows: &[Counted]) -> Stats {
    let (mut by_status, mut by_level, mut waits) = (Map::new(), Map::new(), Vec::new());
    for row in rows {
        count(&mut by_status, &row.status);
        if APPROVED.contains(&row.status.as_str()) {
            count(&mut by_level, row.level.as_deref().unwrap_or(""));
            waits.extend(row.wait.map(|micros| micros as f64 / 1e6 / 86400.0));
        }
    }
    let of = |status: &str| by_status.get(status).and_then(Value::as_i64).unwrap_or(0);
    let average = (!waits.is_empty()).then(|| one_decimal(py_sum(&waits) / waits.len() as f64));
    Stats {
        total: rows.len(),
        open: of("draft") + of("submitted") + of("under_review") + of("rejected"),
        awaiting_decision: of("submitted") + of("under_review"),
        overdue: rows.iter().filter(|row| row.overdue).count(),
        approved: of("approved") + of("approved_with_changes"),
        rejected: of("rejected"),
        built: of("built"),
        verified: of("verified"),
        avg_approval_days: average,
        by_status,
        by_level,
    }
}

async fn opening_stats(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Counted> = sqlx::query_as(
        "SELECT t.status, t.level, \
         COALESCE(t.status IN ('submitted', 'under_review') AND t.due_date < $2, false) AS overdue, \
         (extract(epoch FROM t.decided_at - t.submitted_at) * 1000000)::bigint AS wait \
         FROM oe_openings_request t WHERE t.project_id = $1 ORDER BY t.seq",
    )
    .bind(ctx.project()?)
    .bind(OffsetDateTime::now_utc().date())
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&summed(&rows))
}

/// An empty text counts as none, as `or` reads it in Python.
fn filled(text: &Option<String>) -> Option<&str> {
    text.as_deref().filter(|text| !text.is_empty())
}

/// Level, then host element, then number; what has neither comes last.
fn place(opening: &Opening) -> (&str, &str, i32) {
    let host = filled(&opening.host_element_name).or_else(|| filled(&opening.host_stable_id));
    (filled(&opening.level).unwrap_or("~"), host.unwrap_or("~"), opening.seq)
}

async fn approved_register(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let (offset, limit) = page(&ctx, 500)?;
    let mut rows: Vec<Opening> = sqlx::query_as(openings!(
        "WHERE t.project_id = $1 AND t.status IN ('approved', 'approved_with_changes', 'built', 'verified') \
         ORDER BY t.seq"
    ))
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    rows.sort_by(|a, b| place(a).cmp(&place(b)));
    let total = i64::try_from(rows.len()).map_err(|_| Stop::Forward("too many rows"))?;
    let skip = usize::try_from(offset).unwrap_or(usize::MAX);
    let take = usize::try_from(limit).unwrap_or(usize::MAX);
    let items = rows.into_iter().skip(skip).take(take).map(Opening::ready).collect();
    Reply::json(&Listing { items, total, offset, limit })
}

async fn get_opening(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Opening> = sqlx::query_as(openings!("WHERE t.id = $1"))
        .bind(ctx.id("opening_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such opening"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row.ready())
}

/// The presets of every market, as shipped with the Python server.
fn markets() -> Result<Map<String, Value>, Stop> {
    let file = include_str!("../../../../backend/app/core/country_data/opening_fire_ratings.json");
    serde_json::from_str(file).map_err(|_| Stop::Forward("the preset file does not read"))
}

/// Code and name of every preset, the generic one first and the own list last.
fn listing(markets: &Map<String, Value>) -> Vec<Value> {
    let mut between: Vec<&str> =
        markets.keys().map(String::as_str).filter(|c| !c.starts_with('_') && !["ISO", "CUSTOM"].contains(c)).collect();
    between.sort_unstable();
    std::iter::once("ISO")
        .chain(between)
        .chain(["CUSTOM"])
        .filter_map(|code| {
            let preset = markets.get(code)?;
            Some(json!({"code": code, "name": preset.get("name").cloned().unwrap_or_else(|| json!(code))}))
        })
        .collect()
}

async fn presets(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&listing(&markets()?))
}

/// The preset a project uses: its chosen code, else its country, with its own lists on top.
fn effective(
    markets: &Map<String, Value>,
    chosen: Option<&str>,
    country: Option<&str>,
    classes: Option<Vec<Value>>,
    seals: Option<Vec<Value>>,
) -> Value {
    let asked = chosen.filter(|code| !code.is_empty()).or(country).unwrap_or("");
    let asked = py_strip(asked).to_uppercase();
    let asked = if asked == "UK" { "GB" } else { asked.as_str() };
    let code = if !asked.starts_with('_') && markets.contains_key(asked) { asked } else { "ISO" };
    let base = markets.get(code);
    let field = |name: &str, otherwise: Value| base.and_then(|preset| preset.get(name)).cloned().unwrap_or(otherwise);
    let overridden = classes.is_some() || seals.is_some();
    json!({
        "code": code,
        "name": field("name", json!(code)),
        "fire_standard": field("fire_standard", json!("")),
        "rating_format": field("rating_format", json!("")),
        "classes": classes.map_or_else(|| field("classes", json!([])), Value::Array),
        "seal_standards": seals.map_or_else(|| field("seal_standards", json!([])), Value::Array),
        "status": field("status", json!("to_verify")),
        "overridden": overridden,
    })
}

#[derive(FromRow)]
struct Kept {
    number_prefix: String,
    preset: Option<String>,
    fire_rating_classes: Option<Stored<Option<Vec<Value>>>>,
    seal_systems: Option<Stored<Option<Vec<Value>>>>,
    review_days: i32,
}

#[derive(Serialize)]
struct Settings<'a> {
    project_id: &'a str,
    number_prefix: String,
    preset: Option<String>,
    review_days: i32,
    effective: Value,
    presets: Vec<Value>,
}

async fn get_settings(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let kept: Option<Kept> = sqlx::query_as(
        "SELECT t.number_prefix, t.preset, t.fire_rating_classes::text AS fire_rating_classes, \
         t.seal_systems::text AS seal_systems, t.review_days FROM oe_openings_settings t WHERE t.project_id = $1",
    )
    .bind(project)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let country: Option<String> =
        sqlx::query_scalar("SELECT p.country_code FROM oe_projects_project p WHERE p.id = $1")
            .bind(project)
            .fetch_one(&ctx.pool)
            .await?;
    let kept = kept.unwrap_or(Kept {
        number_prefix: "OPN".to_owned(),
        preset: None,
        fire_rating_classes: None,
        seal_systems: None,
        review_days: 10,
    });
    let markets = markets()?;
    let effective = effective(
        &markets,
        kept.preset.as_deref(),
        country.as_deref(),
        kept.fire_rating_classes.and_then(|stored| stored.0),
        kept.seal_systems.and_then(|stored| stored.0),
    );
    Reply::json(&Settings {
        project_id: project,
        number_prefix: kept.number_prefix,
        preset: kept.preset,
        review_days: kept.review_days,
        effective,
        presets: listing(&markets),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_sum_keeps_what_each_step_loses() {
        assert!((py_sum(&[0.1; 10]) - 1.0).abs() < f64::EPSILON);
    }

    #[test]
    fn every_status_lists_its_next_ones_sorted() {
        for status in ["draft", "submitted", "under_review", "rejected", "built", "resolved"] {
            assert!(transitions(status).is_sorted(), "{status}");
        }
    }
}

// Last, so that the macros above are in scope.
mod gated;
mod rules;
mod transition;
mod write;
