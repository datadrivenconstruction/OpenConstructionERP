//! Tasks: the list of a project, the user's own tasks and one task.

mod one;
mod rules;
mod stats;
mod write;

use http::{Method, StatusCode};
use oe_core::{
    Access, Ctx, Finding, Module, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State, Stop,
    json::{list, one_decimal, record, texts, truthy},
    moment, projects,
    text::{guid, id, py_strip, search},
};
use serde::Serialize;
use serde_json::{Map, Value};
use time::OffsetDateTime;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: None, rule: Rule::Shared };
    let by_id = Access::NoProject {
        permission: Some("tasks.read"),
        reason: "the handler checks the project the task belongs to",
    };
    let writing = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler takes only the tasks of the user's projects",
    };
    one::routes(stats::add(Module::new("tasks")))
        .write_body(
            "delete_many",
            Method::POST,
            "/api/v1/tasks/batch/delete/",
            writing("tasks.delete"),
            State::On,
            write::delete_many,
        )
        .write_body(
            "move_many",
            Method::PATCH,
            "/api/v1/tasks/batch/status/",
            writing("tasks.update"),
            State::On,
            write::move_many,
        )
        .write_body(
            "assign_many",
            Method::POST,
            "/api/v1/tasks/batch/assign/",
            writing("tasks.update"),
            State::On,
            write::assign_many,
        )
        .get("list", "/api/v1/tasks/", of_project, State::On, of_a_project)
        .reading(|ctx| Filter::read(ctx).map(drop))
        .get("my_tasks", "/api/v1/tasks/my-tasks/", Access::SignedIn, State::On, my_tasks)
        .get("detail", "/api/v1/tasks/{task_id}", by_id, State::On, detail)
        .write_body(
            "update_task_bim_links",
            Method::PATCH,
            "/api/v1/tasks/{task_id}/bim-links/",
            Access::NoProject {
                permission: Some("tasks.update"),
                reason: "the handler checks the project of the task",
            },
            State::On,
            write::link_elements,
        )
}

#[derive(sqlx::FromRow)]
struct Row {
    id: String,
    project_id: String,
    task_type: String,
    title: String,
    description: Option<String>,
    checklist: String,
    responsible_id: Option<String>,
    persons_involved: String,
    due_date: Option<String>,
    milestone_id: Option<String>,
    meeting_id: Option<String>,
    status: String,
    priority: String,
    result: Option<String>,
    is_private: bool,
    created_by: Option<String>,
    full_name: Option<String>,
    email: Option<String>,
    depends_on: Option<String>,
    bim_element_ids: String,
    location_anchor: Option<String>,
    metadata: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Task {
    id: String,
    project_id: String,
    task_type: String,
    title: String,
    description: Option<String>,
    checklist: Vec<Value>,
    checklist_progress: f64,
    responsible_id: Option<String>,
    persons_involved: Vec<String>,
    due_date: Option<String>,
    milestone_id: Option<String>,
    meeting_id: Option<String>,
    status: String,
    priority: String,
    result: Option<String>,
    is_private: bool,
    created_by: Option<String>,
    assigned_to: Option<String>,
    assigned_to_name: Option<String>,
    depends_on: Option<String>,
    bim_element_ids: Vec<String>,
    location_anchor: Option<Map<String, Value>>,
    metadata: Map<String, Value>,
    created_at: String,
    updated_at: String,
    completed_at: Option<String>,
    is_overdue: bool,
    /// Python has no value for it yet.
    blocked_by_count: u8,
    /// Filled only after a write.
    validation_warnings: Vec<Finding>,
}

/// The finished share of a checklist in percent.
fn progress(checklist: &[Value]) -> f64 {
    let done = checklist.iter().filter(|item| item.get("completed").is_some_and(truthy)).count();
    let count = |n: usize| f64::from(u32::try_from(n).unwrap_or(u32::MAX));
    if checklist.is_empty() { 0.0 } else { one_decimal(count(done) / count(checklist.len()) * 100.0) }
}

impl Task {
    /// `today` is the day in UTC as `YYYY-MM-DD`; Python compares it with the due date as text.
    fn new(row: Row, today: &str) -> Result<Self, Stop> {
        let checklist = list(&row.checklist)?;
        if !checklist.iter().all(Value::is_object) {
            return Err(Stop::Forward("a checklist of something else than records"));
        }
        let responsible_id = row.responsible_id.filter(|id| !id.is_empty()).map(guid).transpose()?;
        let name = row.full_name.as_deref().map(py_strip).filter(|name| !name.is_empty()).map(str::to_owned);
        let completed = row.status == "completed";
        Ok(Self {
            id: id(row.id)?,
            project_id: id(row.project_id)?,
            task_type: row.task_type,
            title: row.title,
            description: row.description,
            checklist_progress: progress(&checklist),
            checklist,
            persons_involved: texts(&row.persons_involved)?,
            is_overdue: !completed && row.due_date.as_deref().is_some_and(|due| !due.is_empty() && due < today),
            due_date: row.due_date,
            milestone_id: row.milestone_id,
            meeting_id: row.meeting_id,
            status: row.status,
            priority: row.priority,
            result: row.result,
            is_private: row.is_private,
            created_by: row.created_by,
            assigned_to: responsible_id.clone(),
            assigned_to_name: name.or(row.email.filter(|email| !email.is_empty())),
            responsible_id,
            depends_on: row.depends_on.map(id).transpose()?,
            bim_element_ids: texts(&row.bim_element_ids)?,
            location_anchor: row.location_anchor.filter(|text| text != "null").as_deref().map(record).transpose()?,
            metadata: record(&row.metadata)?,
            completed_at: completed.then(|| row.updated_at.replace('Z', "+00:00")),
            created_at: row.created_at,
            updated_at: row.updated_at,
            blocked_by_count: 0,
            validation_warnings: Vec::new(),
        })
    }
}

fn today() -> String {
    let day = OffsetDateTime::now_utc().date();
    format!("{:04}-{:02}-{:02}", day.year(), u8::from(day.month()), day.day())
}

macro_rules! rows {
    ($rest:expr) => {
        concat!(
            "SELECT t.id, t.project_id, t.task_type, t.title, t.description, t.checklist::text AS checklist, ",
            "t.responsible_id, t.persons_involved::text AS persons_involved, t.due_date, t.milestone_id, ",
            "t.meeting_id, t.status, t.priority, t.result, t.is_private, t.created_by, u.full_name, u.email, ",
            "t.depends_on, t.bim_element_ids::text AS bim_element_ids, t.location_anchor::text AS location_anchor, ",
            "t.metadata::text AS metadata, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_tasks_task t LEFT JOIN oe_users_user u ON u.id = t.responsible_id WHERE ",
            $rest
        )
    };
}

/// Somebody else's private task is not there.
macro_rules! wanted {
    () => {
        "t.project_id = $1 AND (NOT t.is_private OR t.created_by = $2) \
         AND ($3::text IS NULL OR t.task_type = $3) AND ($4::text IS NULL OR t.status = $4) \
         AND ($5::text IS NULL OR t.priority = $5) AND ($6::text IS NULL OR t.responsible_id = $6) \
         AND ($7::text IS NULL OR t.meeting_id = $7) \
         AND ($8::text IS NULL OR t.title ILIKE $8 OR t.description ILIKE $8 OR t.result ILIKE $8)"
    };
}

macro_rules! mine {
    () => {
        "(t.created_by = $1 OR (t.responsible_id = $1 AND NOT t.is_private)) AND ($2::text IS NULL OR t.status = $2)"
    };
}

const COUNT: &str = concat!("SELECT count(*) FROM oe_tasks_task t WHERE ", wanted!());
const ROWS: &str = rows!(concat!(wanted!(), " ORDER BY t.created_at DESC LIMIT $9 OFFSET $10"));
const MY_COUNT: &str = concat!("SELECT count(*) FROM oe_tasks_task t WHERE ", mine!());
const MY_ROWS: &str = rows!(concat!(mine!(), " ORDER BY t.created_at DESC LIMIT $3 OFFSET $4"));
const ONE: &str = rows!("t.id = $1");

struct Filter<'a> {
    page: PageQuery,
    kind: Option<&'a str>,
    status: Option<&'a str>,
    priority: Option<&'a str>,
    responsible_id: Option<&'a str>,
    meeting_id: Option<&'a str>,
    search: Option<String>,
}

impl<'a> Filter<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        if ctx.query("bim_element_id").is_some_and(|id| !id.is_empty()) {
            return Err(Stop::Forward("Python filters by model element in memory"));
        }
        Ok(Self {
            page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?,
            kind: ctx.query("type"),
            status: ctx.query("status"),
            priority: ctx.query("priority"),
            responsible_id: ctx.query("responsible_id"),
            meeting_id: ctx.query("meeting_id"),
            search: search(ctx.query("search"))?,
        })
    }
}

fn envelope(rows: Vec<Row>, total: i64, page: PageQuery) -> Outcome {
    let today = today();
    let items = rows.into_iter().map(|row| Task::new(row, &today)).collect::<Result<_, _>>()?;
    Reply::json(&Page { items, total, offset: page.offset, limit: page.limit })
}

/// Python writes the offset before the limit here.
#[derive(Serialize)]
struct Page {
    items: Vec<Task>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn of_a_project(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let filter = Filter::read(&ctx)?;
    let total: i64 = sqlx::query_scalar(COUNT)
        .bind(project)
        .bind(&user.id)
        .bind(filter.kind)
        .bind(filter.status)
        .bind(filter.priority)
        .bind(filter.responsible_id)
        .bind(filter.meeting_id)
        .bind(&filter.search)
        .fetch_one(&ctx.pool)
        .await?;
    let rows: Vec<Row> = sqlx::query_as(ROWS)
        .bind(project)
        .bind(&user.id)
        .bind(filter.kind)
        .bind(filter.status)
        .bind(filter.priority)
        .bind(filter.responsible_id)
        .bind(filter.meeting_id)
        .bind(&filter.search)
        .bind(filter.page.limit)
        .bind(filter.page.offset)
        .fetch_all(&ctx.pool)
        .await?;
    envelope(rows, total, filter.page)
}

async fn my_tasks(ctx: Ctx, user: Principal) -> Outcome {
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?;
    let status = ctx.query("status");
    let total: i64 = sqlx::query_scalar(MY_COUNT).bind(&user.id).bind(status).fetch_one(&ctx.pool).await?;
    let rows: Vec<Row> = sqlx::query_as(MY_ROWS)
        .bind(&user.id)
        .bind(status)
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await?;
    envelope(rows, total, page)
}

async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Row> = sqlx::query_as(ONE).bind(ctx.id("task_id")?).fetch_optional(&ctx.pool).await?;
    let row = row
        .filter(|row| !row.is_private || row.created_by.as_deref() == Some(user.id.as_str()))
        .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Task not found"))?;
    projects::check(&ctx.pool, &row.project_id, &user, Rule::Shared).await?;
    Reply::json(&Task::new(row, &today())?)
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn progress_of_a_checklist() {
        let of = |done: usize, all: usize| {
            let items: Vec<Value> = (0..all).map(|i| json!({"completed": i < done})).collect();
            progress(&items)
        };
        assert_eq!((of(0, 0), of(0, 3), of(3, 3)), (0.0, 0.0, 100.0));
        assert_eq!((of(1, 3), of(2, 3), of(1, 16), of(3, 16)), (33.3, 66.7, 6.2, 18.8));
        assert_eq!(progress(&[json!({"completed": "yes"}), json!({"completed": 0}), json!({})]), 33.3);
    }

    #[test]
    fn the_day_is_written_like_a_due_date() {
        let today = today();
        assert!(today.len() == 10 && today.as_str() > "2026-01-01");
    }
}
