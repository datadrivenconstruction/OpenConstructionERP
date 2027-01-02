//! The series of a project, the actions of one series with their figures and those of one meeting.

use http::StatusCode;
use oe_core::{
    Ctx, Outcome, Principal, Refusal, Reply, Rule, Stop, moment, projects,
    stored::{Record, read},
};
use serde::Serialize;
use serde_json::{Value, json};

use crate::{SETTINGS, calendar::day, revision_page, settings};

const ODD: Stop = Stop::Forward("a series that Python reads its own way");

const ACTIONS: &str = concat!(
    "SELECT a.id, a.project_id, a.series_id, a.origin_meeting_id, m.meeting_number AS origin_meeting_number, ",
    "m.meeting_date AS origin_meeting_date, a.description, a.owner_id, a.owner_name, ",
    "COALESCE(a.metadata::text, '{}') AS metadata, a.due_date, a.status, a.closed_in_meeting_id, ",
    moment!("a.closed_at"),
    " AS closed_at, ",
    moment!("a.created_at"),
    " AS created_at, ",
    moment!("a.updated_at"),
    " AS updated_at, to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD') AS today FROM oe_meetings_action_item a ",
    "LEFT JOIN oe_meetings_meeting m ON m.id = a.origin_meeting_id AND ",
    "CASE WHEN $2::text IS NULL THEN m.id = $1 ELSE m.series_id = $2 END ",
    "WHERE CASE WHEN $2::text IS NULL THEN a.origin_meeting_id = $1 ELSE a.series_id = $2 END ORDER BY a.ctid"
);

#[derive(sqlx::FromRow)]
struct Stored {
    id: String,
    project_id: String,
    series_id: Option<String>,
    origin_meeting_id: String,
    origin_meeting_number: Option<String>,
    origin_meeting_date: Option<String>,
    description: String,
    owner_id: Option<String>,
    owner_name: Option<String>,
    metadata: String,
    due_date: Option<String>,
    status: Option<String>,
    closed_in_meeting_id: Option<String>,
    closed_at: Option<String>,
    created_at: Option<String>,
    updated_at: Option<String>,
    today: String,
}

#[derive(Serialize)]
struct Action {
    id: String,
    project_id: String,
    series_id: Option<String>,
    origin_meeting_id: String,
    origin_meeting_number: String,
    origin_meeting_date: Option<String>,
    description: String,
    owner_id: Option<String>,
    owner_name: Option<String>,
    owner_contact_id: Value,
    task_id: Value,
    references: Vec<Value>,
    due_date: Option<String>,
    status: &'static str,
    overdue: bool,
    brought_forward: bool,
    closed_in_meeting_id: Option<String>,
    closed_at: Option<String>,
    created_at: Option<String>,
    updated_at: Option<String>,
}

fn normal(status: &str) -> &'static str {
    match status.trim().to_lowercase().as_str() {
        "in_progress" => "in_progress",
        "completed" | "done" => "done",
        "cancelled" => "cancelled",
        _ => "open",
    }
}

fn live(status: &str) -> bool {
    matches!(normal(status), "open" | "in_progress")
}

/// A text of the metadata, or null.
fn text_or_null(metadata: &Record, key: &str) -> Result<Value, Stop> {
    match metadata.get(key) {
        None => Ok(Value::Null),
        Some(value @ (Value::Null | Value::String(_))) => Ok(value.clone()),
        Some(_) => Err(ODD),
    }
}

fn references(raw: Option<&Value>) -> Result<Vec<Value>, Stop> {
    let mut out = Vec::new();
    let mut seen = Vec::new();
    for entry in raw.and_then(Value::as_array).into_iter().flatten().filter_map(Value::as_object) {
        let said = |key: &str| match entry.get(key) {
            None | Some(Value::Null) => Ok(""),
            Some(Value::String(text)) => Ok(text.trim()),
            Some(_) => Err(ODD),
        };
        let (kind, id) = (said("type")?.to_lowercase(), said("id")?.to_owned());
        if kind.is_empty() || id.is_empty() || seen.contains(&(kind.clone(), id.clone())) {
            continue;
        }
        out.push(json!({"type": kind, "id": id, "label": said("label")?}));
        seen.push((kind, id));
    }
    Ok(out)
}

fn action(row: Stored) -> Result<Action, Stop> {
    let metadata: Record = read::<Option<Record>>(&row.metadata).ok_or(ODD)?.unwrap_or_default();
    let status = normal(row.status.as_deref().unwrap_or_default());
    let due = row.due_date.as_deref().unwrap_or_default();
    let overdue = if due.is_empty() || !matches!(status, "open" | "in_progress") {
        false
    } else {
        // Python reads the first ten letters in more forms than this one.
        day(due).ok_or(ODD)?;
        due < row.today.as_str()
    };
    Ok(Action {
        owner_contact_id: text_or_null(&metadata, "owner_contact_id")?,
        task_id: text_or_null(&metadata, "task_id")?,
        references: references(metadata.get("references"))?,
        id: row.id,
        project_id: row.project_id,
        series_id: row.series_id,
        origin_meeting_id: row.origin_meeting_id,
        origin_meeting_number: row.origin_meeting_number.unwrap_or_default(),
        origin_meeting_date: row.origin_meeting_date,
        description: row.description,
        owner_id: row.owner_id,
        owner_name: row.owner_name,
        due_date: row.due_date,
        status,
        overdue,
        brought_forward: false,
        closed_in_meeting_id: row.closed_in_meeting_id,
        closed_at: row.closed_at,
        created_at: row.created_at,
        updated_at: row.updated_at,
    })
}

pub async fn register(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("master_id")?;
    let master: Option<(String, Option<String>)> =
        sqlx::query_as("SELECT project_id, series_id FROM oe_meetings_meeting WHERE id = $1")
            .bind(id)
            .fetch_optional(&ctx.pool)
            .await?;
    let (project, series) = master.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Meeting not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    // An empty series id is no series to Python.
    if series.as_deref() == Some("") {
        return Err(ODD);
    }
    let rows: Vec<Stored> = sqlx::query_as(ACTIONS).bind(id).bind(series.as_deref()).fetch_all(&ctx.pool).await?;
    let mut actions = rows.into_iter().map(action).collect::<Result<Vec<_>, _>>()?;
    let of = |wanted: &str| actions.iter().filter(|a| a.status == wanted).count();
    let (open, in_progress, done, cancelled) = (of("open"), of("in_progress"), of("done"), of("cancelled"));
    let overdue = actions.iter().filter(|a| a.overdue).count();
    let key = |a: &Action| (a.origin_meeting_date.clone().unwrap_or_default(), a.due_date.clone().unwrap_or_default());
    actions.sort_by_key(|a| std::cmp::Reverse(key(a)));
    Reply::json(&json!({
        "series_id": series,
        "total": actions.len(),
        "open": open,
        "in_progress": in_progress,
        "done": done,
        "cancelled": cancelled,
        "overdue": overdue,
        "actions": actions,
    }))
}

/// Where an action without a date is sorted.
const FAR: &str = "9999-12-31";

/// The strings that order a meeting's actions: soonest due, then earliest meeting.
fn soonest(action: &Action) -> (String, String) {
    let or_last = |text: &Option<String>| text.clone().filter(|t| !t.is_empty()).unwrap_or_else(|| FAR.to_owned());
    (or_last(&action.due_date), or_last(&action.origin_meeting_date))
}

/// A meeting's own actions and the live ones of earlier meetings of its series. Minutes that still
/// hold actions the register lacks are entered by Python first.
pub async fn of_meeting(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("meeting_id")?;
    let meeting: Option<(String, Option<String>, String, bool)> = sqlx::query_as(
        "SELECT m.project_id, m.series_id, m.meeting_date, \
         COALESCE(m.action_items::text, '[]') NOT IN ('[]', 'null', '{}') \
         AND NOT EXISTS (SELECT 1 FROM oe_meetings_action_item a WHERE a.origin_meeting_id = m.id) \
         FROM oe_meetings_meeting m WHERE m.id = $1",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await?;
    let (project, series, held, unread) =
        meeting.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Meeting not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if unread || series.as_deref() == Some("") {
        return Err(ODD);
    }
    let rows: Vec<Stored> = sqlx::query_as(ACTIONS).bind(id).bind(series.as_deref()).fetch_all(&ctx.pool).await?;
    let (mut own, mut brought) = (Vec::new(), Vec::new());
    for mut action in rows.into_iter().map(action).collect::<Result<Vec<_>, _>>()? {
        if action.origin_meeting_id == id {
            own.push(action);
            continue;
        }
        let of = action.origin_meeting_date.as_deref().unwrap_or_default();
        if !matches!(action.status, "open" | "in_progress") || of.is_empty() || held.is_empty() {
            continue;
        }
        if day(of).ok_or(ODD)? < day(&held).ok_or(ODD)? {
            action.brought_forward = true;
            brought.push(action);
        }
    }
    own.sort_by_key(soonest);
    brought.sort_by_key(soonest);
    Reply::json(&json!({"meeting_id": id, "own": own, "brought_forward": brought}))
}

/// `_segment` of `minutes_cde.py`.
fn segment(text: &str) -> String {
    let mut flat = String::new();
    let mut replaced = false;
    for c in text.chars() {
        let odd = c < ' ' || c == '\\' || c == '/';
        if !odd {
            flat.push(c);
        } else if !replaced {
            flat.push('-');
        }
        replaced = odd;
    }
    let spaced = flat.split_whitespace().collect::<Vec<_>>().join(" ");
    spaced.trim_matches([' ', '.', '-']).chars().take(80).collect()
}

fn folder(template: &str, title: &str) -> String {
    let series = segment(title);
    let parts: Vec<String> = template
        .split('/')
        .map(|part| segment(&part.replace("{series}", &series)))
        .filter(|part| !part.is_empty())
        .collect();
    match (parts.is_empty(), series.is_empty()) {
        (false, _) => parts.join("/"),
        (true, false) => series,
        (true, true) => "Meetings".to_owned(),
    }
}

#[derive(sqlx::FromRow)]
struct Held {
    id: String,
    series_id: String,
    title: String,
    meeting_type: String,
    recurrence_rule: Option<String>,
    meeting_date: String,
    today: String,
}

pub async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let page = revision_page(&ctx)?;
    let project = ctx.project()?;
    let meetings: Vec<Held> = sqlx::query_as(
        "SELECT id, series_id, title, meeting_type, recurrence_rule, meeting_date, \
                to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD') AS today \
           FROM oe_meetings_meeting WHERE project_id = $1 AND series_id IS NOT NULL ORDER BY meeting_date ASC",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let actions: Vec<(String, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT series_id, status, due_date FROM oe_meetings_action_item \
          WHERE project_id = $1 AND series_id IS NOT NULL",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let stored: Option<String> = sqlx::query_scalar(SETTINGS).bind(project).fetch_optional(&ctx.pool).await?.flatten();
    let template = settings(stored.as_deref())?.folder_template;

    let mut order: Vec<&str> = Vec::new();
    for meeting in &meetings {
        if !order.contains(&meeting.series_id.as_str()) {
            order.push(&meeting.series_id);
        }
    }
    let mut series: Vec<(String, Value)> = order
        .into_iter()
        .map(|sid| {
            let items: Vec<&Held> = meetings.iter().filter(|m| m.series_id == sid).collect();
            let master = items.iter().find(|m| m.id == sid).unwrap_or(&items[0]);
            let past = items.iter().rfind(|m| m.meeting_date <= m.today);
            let upcoming = items.iter().find(|m| m.meeting_date > m.today);
            let open: Vec<_> = actions
                .iter()
                .filter(|(of, status, _)| of == sid && live(status.as_deref().unwrap_or_default()))
                .collect();
            let overdue = open
                .iter()
                .filter(|(_, _, due)| due.as_deref().is_some_and(|d| !d.is_empty() && d < master.today.as_str()))
                .count();
            let row = json!({
                "series_id": sid,
                "title": master.title,
                "meeting_type": master.meeting_type,
                "recurrence_rule": master.recurrence_rule,
                "meetings": items.len(),
                "last_meeting_id": past.map(|m| &m.id),
                "last_meeting_date": past.map(|m| &m.meeting_date),
                "next_meeting_date": upcoming.map(|m| &m.meeting_date),
                "open_actions": open.len(),
                "overdue_actions": overdue,
                "folder": folder(&template, &master.title),
            });
            (past.map(|m| m.meeting_date.clone()).unwrap_or_default(), row)
        })
        .collect();
    series.sort_by(|a, b| b.0.cmp(&a.0));
    let total = series.len();
    let skip = usize::try_from(page.offset).unwrap_or(usize::MAX);
    let take = usize::try_from(page.limit).unwrap_or(usize::MAX);
    let items: Vec<Value> = series.into_iter().map(|(_, row)| row).skip(skip).take(take).collect();
    Reply::json(&json!({"items": items, "total": total, "offset": page.offset, "limit": page.limit}))
}
