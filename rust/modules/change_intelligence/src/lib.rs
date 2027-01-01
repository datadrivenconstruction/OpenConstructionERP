//! Who the open change records of a project wait on: how long each has been open, and what to act on
//! first; the committed impact, the correspondence threads and the intake profiles (`reports.rs`); what is owed across the modules (`owed.rs`); the
//! contractual clocks (`notices.rs`).
//! The other change reports stay with Python.

mod notices;
mod owed;
mod reports;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop,
    stored::failed,
    text::{day, py_strip},
};
use serde::Serialize;
use sqlx::FromRow;
use time::{Date, Duration, OffsetDateTime};

#[must_use]
pub fn module() -> Module {
    let read = Access::Project { permission: Some("change_intelligence.read"), rule: Rule::Shared };
    Module::new("change_intelligence")
        .get(
            "get_cycle_time_board",
            "/api/v1/change-intelligence/projects/{project_id}/cycle-time",
            read,
            State::On,
            cycle_time,
        )
        .get(
            "get_coordination_plan",
            "/api/v1/change-intelligence/projects/{project_id}/coordination",
            read,
            State::On,
            coordination,
        )
        .get(
            "get_commitment_register",
            "/api/v1/change-intelligence/projects/{project_id}/commitments",
            read,
            State::On,
            owed::commitments,
        )
        .get(
            "get_notice_register",
            "/api/v1/change-intelligence/projects/{project_id}/notice-register",
            read,
            State::On,
            notices::register,
        )
        .get(
            "get_impact_projection",
            "/api/v1/change-intelligence/projects/{project_id}/impact",
            read,
            State::On,
            reports::impact,
        )
        .get(
            "get_comms_digest",
            "/api/v1/change-intelligence/projects/{project_id}/comms-digest",
            read,
            State::On,
            reports::digest,
        )
        .get(
            "get_intake_profiles",
            "/api/v1/change-intelligence/projects/{project_id}/intake/profiles",
            read,
            State::On,
            reports::profiles,
        )
}

const UNASSIGNED: &str = "unassigned";

#[derive(FromRow)]
struct Change {
    id: String,
    code: String,
    title: String,
    status: Option<String>,
    ball_in_court: Option<String>,
    response_due_date: Option<String>,
    created_at: Option<OffsetDateTime>,
    updated_at: Option<OffsetDateTime>,
    #[sqlx(skip)]
    kind: &'static str,
}

macro_rules! source {
    ($table:literal) => {
        concat!(
            "SELECT id::text AS id, COALESCE(code, '') AS code, COALESCE(title, '') AS title, status, ",
            "ball_in_court, response_due_date, created_at, updated_at FROM ",
            $table,
            " WHERE project_id = $1"
        )
    };
}

/// Each kind of change record, its table and the statuses that end it.
const SOURCES: [(&str, &str, &[&str]); 5] = [
    (
        "change_order",
        source!("oe_changeorders_order"),
        &["executed", "rejected", "cancelled", "withdrawn", "closed", "voided"],
    ),
    ("variation_notice", source!("oe_variations_notice"), &["responded", "closed", "cancelled", "withdrawn"]),
    (
        "variation_request",
        source!("oe_variations_request"),
        &["approved", "rejected", "converted_to_vo", "cancelled", "withdrawn", "closed"],
    ),
    ("variation_order", source!("oe_variations_order"), &["completed", "voided", "cancelled", "closed"]),
    ("moc_entry", source!("oe_moc_entry"), &["implemented", "declined", "rejected", "cancelled", "closed"]),
];

/// The records of the project that are still open, kind by kind.
async fn open_changes(ctx: &Ctx) -> Result<Vec<Change>, Stop> {
    let project = ctx.project()?;
    let mut found = Vec::new();
    for (kind, sql, closed) in SOURCES {
        let rows: Vec<Change> = sqlx::query_as(sql).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
        for mut row in rows {
            let status = row.status.as_deref().map(|status| py_strip(status).to_lowercase());
            if status.is_none_or(|status| !closed.contains(&status.as_str())) {
                row.kind = kind;
                found.push(row);
            }
        }
    }
    Ok(found)
}

/// The day a due date names. A text with a time or in another spelling is left to Python.
fn due(text: Option<&str>) -> Result<Option<Date>, Stop> {
    let text = py_strip(text.unwrap_or_default());
    if !text.chars().any(char::is_numeric) {
        return Ok(None);
    }
    day(text).map(Some).ok_or(Stop::Forward("a due date Python reads its own way"))
}

/// `round(seconds / 86400, 2)`.
fn days(span: Duration) -> f64 {
    #[expect(clippy::cast_precision_loss, reason = "a span of years stays exact in microseconds")]
    let seconds = span.whole_microseconds() as f64 / 1e6;
    two_places(seconds / 86400.0)
}

/// `round(value, 2)`: both languages round the exact binary value, halves to even.
fn two_places(value: f64) -> f64 {
    format!("{value:.2}").parse().unwrap_or(value)
}

#[derive(Serialize)]
struct Aging {
    id: String,
    kind: &'static str,
    code: String,
    title: String,
    status: String,
    party: String,
    age_days: f64,
    stale_days: Option<f64>,
    response_due_date: Option<String>,
    overdue: bool,
    days_to_due: Option<f64>,
}

#[derive(Serialize)]
struct Load {
    party: String,
    open_count: usize,
    overdue_count: usize,
    oldest_age_days: f64,
    total_age_days: f64,
    avg_age_days: f64,
}

#[derive(Serialize)]
struct Board<'a> {
    project_id: &'a str,
    as_of: String,
    total_open: usize,
    total_overdue: usize,
    unassigned_open: usize,
    parties: Vec<Load>,
    items: Vec<Aging>,
}

/// The moment as the answer schema writes it.
fn written(moment: OffsetDateTime) -> String {
    let (date, time) = (moment.date(), moment.time());
    let fraction = match time.microsecond() {
        0 => String::new(),
        micro => format!(".{micro:06}"),
    };
    format!("{date}T{:02}:{:02}:{:02}{fraction}Z", time.hour(), time.minute(), time.second())
}

async fn cycle_time(ctx: Ctx, _: Principal) -> Outcome {
    let now = OffsetDateTime::now_utc();
    let mut items = Vec::new();
    for change in open_changes(&ctx).await? {
        let due = due(change.response_due_date.as_deref())?.map(|day| day.midnight().assume_utc());
        items.push(Aging {
            id: change.id,
            kind: change.kind,
            code: change.code,
            title: py_strip(&change.title).to_owned(),
            status: change.status.unwrap_or_default(),
            party: change.ball_in_court.filter(|party| !party.is_empty()).unwrap_or_else(|| UNASSIGNED.into()),
            age_days: days(now - change.created_at.unwrap_or(now)),
            stale_days: change.updated_at.map(|last| days(now - last)),
            response_due_date: change.response_due_date,
            overdue: due.is_some_and(|due| now > due),
            days_to_due: due.map(|due| days(due - now)),
        });
    }
    let mut parties: Vec<Load> = Vec::new();
    for item in &items {
        let at = parties.iter().position(|load| load.party == item.party).unwrap_or_else(|| {
            parties.push(Load {
                party: item.party.clone(),
                open_count: 0,
                overdue_count: 0,
                oldest_age_days: item.age_days,
                total_age_days: 0.0,
                avg_age_days: 0.0,
            });
            parties.len() - 1
        });
        let load = &mut parties[at];
        load.open_count += 1;
        load.overdue_count += usize::from(item.overdue);
        load.oldest_age_days = load.oldest_age_days.max(item.age_days);
        load.total_age_days += item.age_days;
    }
    for load in &mut parties {
        load.total_age_days = two_places(load.total_age_days);
        #[expect(clippy::cast_precision_loss, reason = "a count of records")]
        let count = load.open_count as f64;
        load.avg_age_days = two_places(load.total_age_days / count);
    }
    parties.sort_by(|a, b| {
        (b.open_count, b.overdue_count).cmp(&(a.open_count, a.overdue_count)).then_with(|| a.party.cmp(&b.party))
    });
    items.sort_by(|a, b| {
        b.overdue.cmp(&a.overdue).then(b.age_days.total_cmp(&a.age_days)).then_with(|| a.code.cmp(&b.code))
    });
    Reply::json(&Board {
        project_id: ctx.project()?,
        as_of: written(now),
        total_open: items.len(),
        total_overdue: items.iter().filter(|item| item.overdue).count(),
        unassigned_open: items.iter().filter(|item| item.party == UNASSIGNED).count(),
        parties,
        items,
    })
}

#[derive(Serialize)]
struct Step {
    ref_id: String,
    kind: &'static str,
    title: String,
    ball_in_court: String,
    urgency: &'static str,
    days_to_due: Option<i64>,
    recommended_action: &'static str,
    reason: &'static str,
    rank_score: i64,
}

#[derive(Serialize)]
struct Plan<'a> {
    project_id: &'a str,
    generated_at: String,
    total: usize,
    overdue_count: usize,
    due_soon_count: usize,
    steps: Vec<Step>,
}

/// Urgency, recommended action, its reason and the band the rank starts from.
fn urgency(days_to_due: Option<i64>) -> (&'static str, &'static str, &'static str, i64) {
    match days_to_due {
        None => ("no_date", "await", "This item has no response due date - await the owner or set a date.", 3_000_000),
        Some(..0) => ("overdue", "escalate", "This item is past its response due date - escalate to the owner.", 0),
        Some(0..=2) => {
            ("due_soon", "nudge", "This item is due within the next couple of days - nudge the owner.", 1_000_000)
        }
        Some(_) => {
            ("upcoming", "review", "This item has a due date further out - review it and plan ahead.", 2_000_000)
        }
    }
}

async fn coordination(ctx: Ctx, _: Principal) -> Outcome {
    let today = OffsetDateTime::now_utc().date();
    let mut steps = Vec::new();
    for change in open_changes(&ctx).await? {
        let days_to_due = due(change.response_due_date.as_deref())?.map(|day| (day - today).whole_days());
        let (urgency, recommended_action, reason, band) = urgency(days_to_due);
        let party = py_strip(change.ball_in_court.as_deref().unwrap_or_default());
        steps.push(Step {
            ref_id: change.id,
            kind: change.kind,
            title: py_strip(&change.title).to_owned(),
            ball_in_court: if party.is_empty() { UNASSIGNED.into() } else { party.to_owned() },
            urgency,
            days_to_due,
            recommended_action,
            reason,
            rank_score: band + days_to_due.unwrap_or(0),
        });
    }
    steps.sort_by(|a, b| a.rank_score.cmp(&b.rank_score).then_with(|| a.ref_id.cmp(&b.ref_id)));
    Reply::json(&Plan {
        project_id: ctx.project()?,
        generated_at: today.to_string(),
        total: steps.len(),
        overdue_count: steps.iter().filter(|step| step.urgency == "overdue").count(),
        due_soon_count: steps.iter().filter(|step| step.urgency == "due_soon").count(),
        steps,
    })
}
