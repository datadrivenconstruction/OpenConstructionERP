//! The register of resources, their calendars and bookings.
//!
//! What is not found is left to Python, which words the refusal.

use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
    text,
};
use serde::Serialize;
use sqlx::{FromRow, Postgres, QueryBuilder, postgres::PgRow};

const READ: &str = "resources.read";
const COMPANY: &str = "the register of the company; Python checks the permission only";
const OF_BOOKING: &str = "the project is that of the record, checked by the handler";

pub(crate) fn declare(module: Module) -> Module {
    let company = Access::NoProject { permission: Some(READ), reason: COMPANY };
    let record = Access::NoProject { permission: Some(READ), reason: OF_BOOKING };
    let project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    module
        .get("list_resources", "/api/v1/resources/resources/", company, State::On, list_resources)
        .get("get_resource", "/api/v1/resources/resources/{resource_id}", company, State::On, get_resource)
        .get("list_resource_skills", "/api/v1/resources/resources/{resource_id}/skills", company, State::On, skills_of)
        .get("list_rates", "/api/v1/resources/resources/{resource_id}/rates/", company, State::On, list_rates)
        .get("list_certification_types", "/api/v1/resources/certifications/types", company, State::On, cert_types)
        .get("get_certification", "/api/v1/resources/certifications/{cert_id}", company, State::On, get_certification)
        .get("list_windows", "/api/v1/resources/availability/", company, State::On, list_windows)
        .get("get_window", "/api/v1/resources/availability/{window_id}", company, State::On, get_window)
        .get("list_assignments_for_resource", "/api/v1/resources/assignments/", company, State::On, of_resource)
        .get(
            "list_assignments_for_activity",
            "/api/v1/resources/assignments/by-activity/{activity_id}",
            record,
            State::On,
            of_activity,
        )
        .get(
            "list_assignments_for_project",
            "/api/v1/resources/assignments/by-project/",
            project,
            State::On,
            of_project,
        )
        .get("get_assignment", "/api/v1/resources/assignments/{assignment_id}", record, State::On, get_assignment)
        .get("list_requests", "/api/v1/resources/requests/", project, State::On, list_requests)
        .get("get_request", "/api/v1/resources/requests/{request_id}", record, State::On, get_request)
        .get("get_link", "/api/v1/resources/links/{link_id}", company, State::On, get_link)
        .get("board", "/api/v1/resources/board/", company, State::On, crate::board::board)
}

#[derive(Debug, Serialize, FromRow)]
pub(crate) struct Resource {
    pub(crate) id: Id,
    code: String,
    name: String,
    resource_type: String,
    home_project_id: Option<Id>,
    pub(crate) contact_id: Option<Id>,
    payroll_ref: Option<String>,
    default_cost_rate: Money,
    currency: String,
    capacity_percent: Option<i32>,
    status: String,
    avatar_url: Option<String>,
    notes: String,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Debug, Serialize, FromRow)]
pub(crate) struct ResourceSkill {
    id: Id,
    resource_id: Id,
    skill_id: Id,
    level: String,
    acquired_at: Option<String>,
    expires_at: Option<String>,
    notes: String,
    created_at: String,
    updated_at: String,
}

#[derive(Debug, Serialize, FromRow)]
struct Rate {
    id: Id,
    resource_id: Id,
    rate: Money,
    rate_type: String,
    effective_from: String,
    effective_to: Option<String>,
    currency: String,
    created_at: String,
    updated_at: String,
}

#[derive(Debug, Serialize, FromRow)]
pub(crate) struct Window {
    id: Id,
    resource_id: Id,
    window_type: String,
    start_at: String,
    end_at: String,
    recurrence_rule: Option<String>,
    note: String,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Debug, Serialize)]
pub(crate) struct Effort {
    pub(crate) actual_h: Money,
    pub(crate) remaining_h: Option<Money>,
    pub(crate) forecast_h: Option<Money>,
    pub(crate) difference_h: Option<Money>,
    pub(crate) difference_pct: Option<Money>,
    pub(crate) warnings: Vec<&'static str>,
}

#[derive(Debug, Serialize, FromRow)]
pub(crate) struct Assignment {
    pub(crate) id: Id,
    pub(crate) resource_id: Id,
    project_id: Option<Id>,
    pub(crate) project_name: String,
    task_id: Option<Id>,
    pub(crate) task_name: String,
    activity_id: Option<Id>,
    work_order_id: Option<String>,
    start_at: String,
    end_at: String,
    allocation_percent: i32,
    status: String,
    planned_effort_h: Option<Money>,
    remaining_effort_h: Option<Money>,
    actual_override_h: Option<Money>,
    /// Filled by the board only.
    #[sqlx(skip)]
    pub(crate) effort: Option<Effort>,
    priority: i32,
    cost_rate: Money,
    currency: String,
    notes: String,
    created_by: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Debug, Serialize, FromRow)]
pub(crate) struct Request {
    id: Id,
    project_id: Id,
    requested_by: Option<String>,
    title: String,
    description: String,
    required_skills: Stored<Vec<String>>,
    start_at: String,
    end_at: String,
    quantity: i32,
    priority: String,
    status: String,
    fulfilled_assignment_id: Option<Id>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Debug, Serialize, FromRow)]
pub(crate) struct Certification {
    id: Id,
    resource_id: Id,
    cert_type: String,
    cert_number: Option<String>,
    issued_by: Option<String>,
    issue_date: Option<String>,
    valid_until: Option<String>,
    document_url: Option<String>,
    status: String,
    notes: String,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Debug, Serialize, FromRow)]
struct Link {
    id: Id,
    primary_resource_id: Id,
    secondary_resource_id: Id,
    link_type: String,
    notes: String,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

/// `created_at` and `updated_at` of `t`, then the table.
macro_rules! stamped {
    ($table:literal) => {
        concat!(
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM ",
            $table,
            " t "
        )
    };
}

pub(crate) const RESOURCES: &str = concat!(
    "SELECT t.id, t.code, t.name, t.resource_type, t.home_project_id, t.contact_id, t.payroll_ref, \
     t.default_cost_rate, t.currency, t.capacity_percent, t.status, t.avatar_url, t.notes, \
     t.metadata::text AS metadata, ",
    stamped!("oe_resources_resource")
);
pub(crate) const SKILLS_OF: &str = concat!(
    "SELECT t.id, t.resource_id, t.skill_id, t.level, t.acquired_at, t.expires_at, t.notes, ",
    stamped!("oe_resources_resource_skill"),
    "WHERE t.resource_id = $1"
);
const RATES: &str = concat!(
    "SELECT t.id, t.resource_id, t.rate, t.rate_type, to_char(t.effective_from, 'YYYY-MM-DD') AS effective_from, \
     to_char(t.effective_to, 'YYYY-MM-DD') AS effective_to, t.currency, ",
    stamped!("oe_resources_rate"),
    "WHERE t.resource_id = $1 ORDER BY t.rate_type, t.effective_from, t.created_at, t.id"
);
pub(crate) const WINDOWS: &str = concat!(
    "SELECT t.id, t.resource_id, t.window_type, ",
    moment!("t.start_at"),
    " AS start_at, ",
    moment!("t.end_at"),
    " AS end_at, t.recurrence_rule, t.note, t.metadata::text AS metadata, ",
    stamped!("oe_resources_availability_window")
);
pub(crate) const ASSIGNMENTS: &str = concat!(
    "SELECT t.id, t.resource_id, t.project_id, ''::text AS project_name, t.task_id, ''::text AS task_name, \
     t.activity_id, t.work_order_id, ",
    moment!("t.start_at"),
    " AS start_at, ",
    moment!("t.end_at"),
    " AS end_at, t.allocation_percent, t.status, t.planned_effort_h, t.remaining_effort_h, \
     t.actual_override_h, t.priority, t.cost_rate, t.currency, t.notes, t.created_by, \
     t.metadata::text AS metadata, ",
    stamped!("oe_resources_assignment")
);
pub(crate) const REQUESTS: &str = concat!(
    "SELECT t.id, t.project_id, t.requested_by, t.title, t.description, t.required_skills::text AS required_skills, ",
    moment!("t.start_at"),
    " AS start_at, ",
    moment!("t.end_at"),
    " AS end_at, t.quantity, t.priority, t.status, t.fulfilled_assignment_id, t.metadata::text AS metadata, ",
    stamped!("oe_resources_resource_request")
);
pub(crate) const CERTIFICATIONS: &str = concat!(
    "SELECT t.id, t.resource_id, t.cert_type, t.cert_number, t.issued_by, t.issue_date, t.valid_until, \
     t.document_url, t.status, t.notes, t.metadata::text AS metadata, ",
    stamped!("oe_resources_certification")
);
pub(crate) const LINKS: &str = concat!(
    "SELECT t.id, t.primary_resource_id, t.secondary_resource_id, t.link_type, t.notes, \
     t.metadata::text AS metadata, ",
    stamped!("oe_resources_resource_link")
);

/// The record with this id, or Python to say that there is none.
pub(crate) async fn one<T>(ctx: &Ctx, select: &'static str, parameter: &str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    let mut query = QueryBuilder::<Postgres>::new(select);
    query.push("WHERE t.id = ").push_bind(ctx.id(parameter)?.to_owned());
    let found = query.build_query_as().fetch_optional(&ctx.pool).await.map_err(failed)?;
    found.ok_or(Stop::Forward("no such record, which Python says in its own words"))
}

fn paging(ctx: &Ctx, default: i64) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(ctx, "limit", 1, 500)?.unwrap_or(default);
    Ok((limit, offset))
}

/// `WHERE` and `AND` for the filters that are given.
struct Filter {
    query: QueryBuilder<Postgres>,
    narrowed: bool,
}

impl Filter {
    fn new(select: &str) -> Self {
        Self { query: QueryBuilder::new(select), narrowed: false }
    }

    fn and(&mut self, test: &str) -> &mut QueryBuilder<Postgres> {
        self.query.push(if self.narrowed { " AND " } else { " WHERE " }).push(test);
        self.narrowed = true;
        &mut self.query
    }

    fn equals(&mut self, column: &str, value: Option<&str>) {
        if let Some(value) = value {
            self.and(column).push(" = ").push_bind(value.to_owned());
        }
    }
}

/// A moment in the one form that both sides certainly read alike: `2026-05-01T08:00:00Z`.
pub(crate) fn moment_asked<'a>(ctx: &'a Ctx, name: &str) -> Result<Option<&'a str>, Stop> {
    let Some(value) = ctx.query(name) else { return Ok(None) };
    if is_moment(value) { Ok(Some(value)) } else { Err(Stop::Forward("a moment in another form")) }
}

fn is_moment(value: &str) -> bool {
    let bytes = value.as_bytes();
    let two = |at: usize, most: u8| {
        let digits = &bytes[at..at + 2];
        digits.iter().all(u8::is_ascii_digit) && (digits[0] - b'0') * 10 + (digits[1] - b'0') <= most
    };
    bytes.len() == 20
        && value.is_char_boundary(10)
        && text::day(&value[..10]).is_some()
        && bytes[10] == b'T'
        && two(11, 23)
        && bytes[13] == b':'
        && two(14, 59)
        && bytes[16] == b':'
        && two(17, 59)
        && bytes[19] == b'Z'
}

#[derive(Serialize)]
struct Listed<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn list_resources(ctx: Ctx, _: Principal) -> Outcome {
    let (limit, offset) = paging(&ctx, 100)?;
    let (kind, status) = (ctx.query("type"), ctx.query("status"));
    let project = ask::id(&ctx, "project_id")?;
    let narrow = |select: &str| {
        let mut filter = Filter::new(select);
        filter.equals("t.resource_type", kind);
        filter.equals("t.status", status);
        if let Some(project) = project {
            filter.and("(t.home_project_id = ").push_bind(project.to_owned()).push(" OR t.home_project_id IS NULL)");
        }
        filter.query
    };
    let total: i64 =
        narrow("SELECT count(*) FROM oe_resources_resource t").build_query_scalar().fetch_one(&ctx.pool).await?;
    let mut page = narrow(RESOURCES);
    page.push(" ORDER BY t.code LIMIT ").push_bind(limit).push(" OFFSET ").push_bind(offset);
    let items: Vec<Resource> = page.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Listed { items, total, offset, limit })
}

async fn get_resource(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&one::<Resource>(&ctx, RESOURCES, "resource_id").await?)
}

async fn skills_of(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<ResourceSkill> =
        sqlx::query_as(SKILLS_OF).bind(ctx.id("resource_id")?).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

async fn list_rates(ctx: Ctx, _: Principal) -> Outcome {
    let resource = ctx.id("resource_id")?;
    let found: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_resources_resource WHERE id = $1")
        .bind(resource)
        .fetch_optional(&ctx.pool)
        .await?;
    if found.is_none() {
        return Err(Stop::Forward("no such resource, which Python says in the user's language"));
    }
    let rows: Vec<Rate> = sqlx::query_as(RATES).bind(resource).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

async fn cert_types(ctx: Ctx, _: Principal) -> Outcome {
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 1000)?.unwrap_or(500);
    let items: Vec<String> = sqlx::query_scalar(
        "SELECT DISTINCT cert_type FROM oe_resources_certification WHERE cert_type != '' \
         ORDER BY cert_type OFFSET $1 LIMIT $2",
    )
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await?;
    let total: i64 =
        sqlx::query_scalar("SELECT count(DISTINCT cert_type) FROM oe_resources_certification WHERE cert_type != ''")
            .fetch_one(&ctx.pool)
            .await?;
    Reply::json(&Listed { items, total, offset, limit })
}

async fn get_certification(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&one::<Certification>(&ctx, CERTIFICATIONS, "cert_id").await?)
}

async fn list_windows(ctx: Ctx, _: Principal) -> Outcome {
    let resource = ask::required(ask::id(&ctx, "resource_id")?)?;
    let (from, to) = (moment_asked(&ctx, "start_at")?, moment_asked(&ctx, "end_at")?);
    let mut filter = Filter::new(WINDOWS);
    filter.equals("t.resource_id", Some(resource));
    if let Some(from) = from {
        filter.and("t.end_at >= ").push_bind(from.to_owned()).push("::timestamptz");
    }
    if let Some(to) = to {
        filter.and("t.start_at <= ").push_bind(to.to_owned()).push("::timestamptz");
    }
    filter.query.push(" ORDER BY t.start_at, t.created_at, t.id");
    let rows: Vec<Window> = filter.query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

async fn get_window(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&one::<Window>(&ctx, WINDOWS, "window_id").await?)
}

async fn booked(ctx: &Ctx, mut filter: Filter, order: &str, limit: i64, offset: i64) -> Result<Vec<Assignment>, Stop> {
    filter.query.push(order).push(" LIMIT ").push_bind(limit).push(" OFFSET ").push_bind(offset);
    filter.query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)
}

const LATEST_FIRST: &str = " ORDER BY t.start_at DESC, t.id";

async fn of_resource(ctx: Ctx, _: Principal) -> Outcome {
    let (limit, offset) = paging(&ctx, 200)?;
    let mut filter = Filter::new(ASSIGNMENTS);
    filter.equals("t.resource_id", Some(ask::required(ask::id(&ctx, "resource_id")?)?));
    filter.equals("t.status", ctx.query("status"));
    filter.equals("t.activity_id", ask::id(&ctx, "activity_id")?);
    Reply::json(&booked(&ctx, filter, LATEST_FIRST, limit, offset).await?)
}

async fn of_activity(ctx: Ctx, user: Principal) -> Outcome {
    let activity = ctx.id("activity_id")?;
    let (limit, offset) = paging(&ctx, 500)?;
    let project = ask::required(ask::id(&ctx, "project_id")?)?;
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    let mut filter = Filter::new(ASSIGNMENTS);
    filter.equals("t.activity_id", Some(activity));
    filter.equals("t.project_id", Some(project));
    filter.equals("t.status", ctx.query("status"));
    Reply::json(&booked(&ctx, filter, LATEST_FIRST, limit, offset).await?)
}

async fn of_project(ctx: Ctx, _: Principal) -> Outcome {
    let (limit, offset) = paging(&ctx, 500)?;
    let project = ctx.project()?;
    let linked = ask::flag(&ctx, "linked_to_activity")?.unwrap_or(false);
    let narrow = |select: &str| {
        let mut filter = Filter::new(select);
        filter.equals("t.project_id", Some(project));
        if linked {
            filter.and("t.activity_id IS NOT NULL");
        }
        filter
    };
    let total: i64 = narrow("SELECT count(*) FROM oe_resources_assignment t")
        .query
        .build_query_scalar()
        .fetch_one(&ctx.pool)
        .await?;
    let items = booked(&ctx, narrow(ASSIGNMENTS), LATEST_FIRST, limit, offset).await?;
    Reply::json(&Listed { items, total, offset, limit })
}

async fn get_assignment(ctx: Ctx, user: Principal) -> Outcome {
    let row: Assignment = one(&ctx, ASSIGNMENTS, "assignment_id").await?;
    if let Some(project) = &row.project_id {
        projects::check(&ctx.pool, &project.0, &user, Rule::Shared).await?;
    }
    Reply::json(&row)
}

async fn list_requests(ctx: Ctx, _: Principal) -> Outcome {
    let (limit, offset) = paging(&ctx, 100)?;
    let mut filter = Filter::new(REQUESTS);
    filter.equals("t.project_id", Some(ctx.project()?));
    filter.equals("t.status", ctx.query("status"));
    filter.query.push(" ORDER BY t.created_at DESC, t.id LIMIT ").push_bind(limit).push(" OFFSET ").push_bind(offset);
    let rows: Vec<Request> = filter.query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&skills_are_ids(rows)?)
}

/// Python writes the stored skills as ids.
pub(crate) fn skills_are_ids(rows: Vec<Request>) -> Result<Vec<Request>, Stop> {
    if rows.iter().all(|row| row.required_skills.0.iter().all(|skill| text::is_id(skill))) {
        Ok(rows)
    } else {
        Err(Stop::Forward("an id in another form"))
    }
}

async fn get_request(ctx: Ctx, user: Principal) -> Outcome {
    let row: Request = one(&ctx, REQUESTS, "request_id").await?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&skills_are_ids(vec![row])?.pop())
}

async fn get_link(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&one::<Link>(&ctx, LINKS, "link_id").await?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn moments() {
        assert!(is_moment("2026-05-01T08:00:00Z"));
        for other in ["2026-05-01", "2026-05-01T24:00:00Z", "2026-02-30T00:00:00Z", "2026-05-01T08:00:00+02:00"] {
            assert!(!is_moment(other), "{other}");
        }
    }
}
