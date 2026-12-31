//! Payment clocks: the applications of a project, the notices served on one, the breaches on record.

mod write;

use http::Method;
use http::StatusCode;
use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;
use time::Date;

const PERMISSION: Option<&str> = Some("payment_clock.read");

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: PERMISSION, rule: Rule::Shared };
    let by_row = Access::NoProject { permission: PERMISSION, reason: "the handler checks the project of the row" };
    let removal = Access::NoProject {
        permission: Some("payment_clock.manage"),
        reason: "the handler checks the project of the record",
    };
    Module::new("payment_clock")
        .get("get_applications", "/api/v1/payment-clock/applications/", of_project, State::On, applications)
        .reading(|ctx| Asked::read(ctx).map(drop))
        .get("get_notices", "/api/v1/payment-clock/applications/{application_id}/notices", by_row, State::On, notices)
        .get("get_events", "/api/v1/payment-clock/events/", of_project, State::On, events)
        .reading(|ctx| {
            ask::text(ctx, "event_type", 0, 48)?;
            events_page(ctx).map(drop)
        })
        .write(
            "close_clock",
            Method::DELETE,
            "/api/v1/payment-clock/applications/{application_id}",
            removal,
            State::On,
            write::delete,
        )
        .write(
            "reload_regimes",
            Method::POST,
            "/api/v1/payment-clock/regimes/reload",
            Access::Permission("payment_clock.manage"),
            State::On,
            write::reload,
        )
}

/// The register as it is asked for.
struct Asked<'a> {
    status: &'a str,
    overdue: Option<Date>,
    page: PageQuery,
}

impl<'a> Asked<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let status = ask::text(ctx, "status", 0, 24)?.unwrap_or_default();
        let day = ask::day(ctx, "as_of")?;
        let overdue = if ask::flag(ctx, "overdue_only")?.unwrap_or(false) {
            Some(day.ok_or(Stop::Forward("what is overdue depends on the day of the Python server"))?)
        } else {
            None
        };
        let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 100, 500)?;
        Ok(Self { status, overdue, page })
    }
}

fn events_page(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 200, 1000)
}

/// The amounts are texts with the two places they are stored with.
const APPLICATIONS: &str = concat!(
    "SELECT t.id, t.project_id, t.regime_id, t.source_type, t.source_id, t.reference, ",
    "to_char(t.application_date, 'YYYY-MM-DD') AS application_date, ",
    "to_char(t.period_start, 'YYYY-MM-DD') AS period_start, to_char(t.period_end, 'YYYY-MM-DD') AS period_end, ",
    "t.applied_amount::text AS applied_amount, t.currency, to_char(t.due_date, 'YYYY-MM-DD') AS due_date, ",
    "to_char(t.payment_notice_deadline, 'YYYY-MM-DD') AS payment_notice_deadline, ",
    "to_char(t.pay_less_deadline, 'YYYY-MM-DD') AS pay_less_deadline, ",
    "to_char(t.final_date, 'YYYY-MM-DD') AS final_date, t.dates_overridden, t.status, ",
    "to_char(t.paid_at, 'YYYY-MM-DD') AS paid_at, t.paid_amount::text AS paid_amount, t.notes, ",
    moment!("t.created_at"),
    " AS created_at, ",
    moment!("t.updated_at"),
    " AS updated_at, COALESCE(r.code, '') AS regime_code, COALESCE(r.jurisdiction, '') AS jurisdiction ",
    "FROM oe_payment_clock_application t LEFT JOIN oe_payment_clock_regime r ON r.id = t.regime_id ",
    "WHERE t.project_id = $1 AND ($2 = '' OR t.status = $2) ",
    "AND ($3::date IS NULL OR (t.final_date < $3 AND t.status NOT IN ('paid', 'closed'))) ",
    "ORDER BY t.application_date DESC, t.created_at DESC LIMIT $4 OFFSET $5"
);

#[derive(Serialize, FromRow)]
struct Application {
    id: Id,
    project_id: Id,
    regime_id: Id,
    source_type: String,
    source_id: Option<Id>,
    reference: String,
    application_date: String,
    period_start: Option<String>,
    period_end: Option<String>,
    applied_amount: String,
    currency: String,
    due_date: Option<String>,
    payment_notice_deadline: Option<String>,
    pay_less_deadline: Option<String>,
    final_date: Option<String>,
    dates_overridden: bool,
    status: String,
    paid_at: Option<String>,
    paid_amount: Option<String>,
    notes: String,
    created_at: String,
    updated_at: String,
    regime_code: String,
    jurisdiction: String,
}

async fn applications(ctx: Ctx, _: Principal) -> Outcome {
    let asked = Asked::read(&ctx)?;
    let rows: Vec<Application> = sqlx::query_as(APPLICATIONS)
        .bind(ctx.project()?)
        .bind(asked.status)
        .bind(asked.overdue)
        .bind(asked.page.limit)
        .bind(asked.page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

const NOTICES: &str = concat!(
    "SELECT t.id, t.application_id, t.notice_type, to_char(t.issued_at, 'YYYY-MM-DD') AS issued_at, ",
    "t.notified_amount::text AS notified_amount, t.currency, t.basis_of_calculation, t.served_by, t.served_to, ",
    "t.reference, ",
    moment!("t.created_at"),
    " AS created_at, ",
    moment!("t.updated_at"),
    " AS updated_at FROM oe_payment_clock_notice t WHERE t.application_id = $1 ORDER BY t.issued_at, t.created_at"
);

#[derive(Serialize, FromRow)]
struct Notice {
    id: Id,
    application_id: Id,
    notice_type: String,
    issued_at: String,
    notified_amount: Option<String>,
    currency: String,
    basis_of_calculation: String,
    served_by: String,
    served_to: String,
    reference: String,
    created_at: String,
    updated_at: String,
}

async fn notices(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("application_id")?;
    let project: Id = sqlx::query_scalar("SELECT project_id FROM oe_payment_clock_application WHERE id = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?
        .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Payment application not found"))?;
    projects::check(&ctx.pool, &project.0, &user, Rule::Shared).await?;
    let rows: Vec<Notice> = sqlx::query_as(NOTICES).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

const EVENTS: &str = concat!(
    "SELECT t.id, t.application_id, t.event_type, t.severity, t.rule_id, ",
    moment!("t.detected_at"),
    " AS detected_at, to_char(t.deadline_date, 'YYYY-MM-DD') AS deadline_date, t.days_late, ",
    "t.amount::text AS amount, t.currency, t.consequence, t.detail::text AS detail, ",
    moment!("t.created_at"),
    " AS created_at FROM oe_payment_clock_event t ",
    "JOIN oe_payment_clock_application a ON a.id = t.application_id ",
    "WHERE a.project_id = $1 AND ($2 = '' OR t.event_type = $2) ORDER BY t.detected_at DESC LIMIT $3 OFFSET $4"
);

#[derive(Serialize, FromRow)]
struct Event {
    id: Id,
    application_id: Id,
    event_type: String,
    severity: String,
    rule_id: String,
    detected_at: String,
    deadline_date: Option<String>,
    days_late: Option<i32>,
    amount: Option<String>,
    currency: String,
    consequence: String,
    detail: Stored<Record>,
    created_at: String,
}

async fn events(ctx: Ctx, _: Principal) -> Outcome {
    let page = events_page(&ctx)?;
    let rows: Vec<Event> = sqlx::query_as(EVENTS)
        .bind(ctx.project()?)
        .bind(ask::text(&ctx, "event_type", 0, 48)?.unwrap_or_default())
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}
