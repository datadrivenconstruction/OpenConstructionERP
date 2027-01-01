//! What is still owed in a project, by whom and how late: actions of meetings and risks, open change
//! orders, questions and submittals in one list.

use std::collections::{BTreeMap, HashMap};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    stored::{Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;
use time::OffsetDateTime;

use crate::{UNASSIGNED, reports::instant, two_places};

#[derive(FromRow)]
struct Record {
    id: String,
    code: String,
    title: String,
    owner: Option<String>,
    next_owner: Option<String>,
    status: Option<String>,
    due: Option<String>,
    next_due: Option<String>,
    actions: Option<Stored<Value>>,
    opened: OffsetDateTime,
}

const DONE_ACTION: &[&str] = &["completed", "complete", "done", "closed", "cancelled", "canceled"];
const DONE_RISK: &[&str] = &["completed", "complete", "done", "closed", "cancelled", "canceled", "resolved"];

macro_rules! actions_of {
    ($code:literal, $actions:literal, $table:literal) => {
        concat!(
            "SELECT id::text AS id, COALESCE(",
            $code,
            ", '') AS code, '' AS title, NULL::text AS owner, ",
            "NULL::text AS next_owner, NULL::text AS status, NULL::text AS due, NULL::text AS next_due, ",
            $actions,
            "::text AS actions, created_at AS opened FROM ",
            $table,
            " WHERE project_id = $1"
        )
    };
}

macro_rules! records_of {
    ($code:literal, $title:literal, $owner:literal, $next_owner:literal, $due:literal, $next_due:literal, $table:literal) => {
        concat!(
            "SELECT id::text AS id, COALESCE(",
            $code,
            ", '') AS code, COALESCE(",
            $title,
            ", '') AS title, ",
            $owner,
            "::text AS owner, ",
            $next_owner,
            "::text AS next_owner, NULLIF(status, '') AS status, ",
            $due,
            "::text AS due, ",
            $next_due,
            "::text AS next_due, NULL::text AS actions, created_at AS opened FROM ",
            $table,
            " WHERE project_id = $1"
        )
    };
}

/// A record that keeps its actions in a list: where from, the keys that name who owes one, what ends it.
const LISTS: [(&str, &str, &[&str], &[&str]); 2] = [
    (
        "meeting_action",
        actions_of!("meeting_number", "action_items", "oe_meetings_meeting"),
        &["owner_id", "owner", "assigned_to"],
        DONE_ACTION,
    ),
    (
        "risk_action",
        actions_of!("code", "mitigation_actions", "oe_risk_register"),
        &["responsible_id", "owner_id", "owner"],
        DONE_RISK,
    ),
];

/// A record that is owed itself, and what ends it.
const RECORDS: [(&str, &str, &[&str]); 3] = [
    (
        "change_order",
        records_of!("code", "title", "ball_in_court", "NULL", "response_due_date", "NULL", "oe_changeorders_order"),
        &["executed", "rejected", "cancelled", "canceled", "withdrawn", "closed", "voided"],
    ),
    (
        "rfi",
        records_of!(
            "rfi_number",
            "subject",
            "ball_in_court",
            "assigned_to",
            "response_due_date",
            "date_required",
            "oe_rfi_rfi"
        ),
        &["closed", "cancelled", "canceled", "void", "voided", "withdrawn", "superseded"],
    ),
    (
        "submittal",
        records_of!(
            "submittal_number",
            "title",
            "ball_in_court",
            "reviewer_id",
            "date_required",
            "NULL",
            "oe_submittals_submittal"
        ),
        &[
            "closed",
            "cancelled",
            "canceled",
            "void",
            "voided",
            "withdrawn",
            "superseded",
            "approved",
            "approved_as_noted",
            "rejected",
        ],
    ),
];

#[derive(Serialize)]
struct Commitment {
    source: &'static str,
    ref_id: String,
    code: String,
    title: String,
    owner: String,
    due_date: Option<String>,
    overdue: bool,
    days_overdue: f64,
    age_days: f64,
    #[serde(skip)]
    due: Option<i128>,
}

#[derive(Serialize)]
struct Load {
    owner: String,
    open_count: usize,
    overdue_count: usize,
}

#[derive(Serialize)]
struct Register<'a> {
    project_id: &'a str,
    generated_at: String,
    total_open: usize,
    overdue_count: usize,
    by_owner: Vec<Load>,
    by_source: BTreeMap<&'static str, usize>,
    items: Vec<Commitment>,
}

/// The first of these that says something, as `str()` writes it.
fn said(action: &Map<String, Value>, names: &[&str]) -> Result<String, Stop> {
    for name in names {
        let text = match action.get(*name) {
            None | Some(Value::Null) => continue,
            Some(Value::String(text)) => py_strip(text).to_owned(),
            Some(Value::Number(number)) if !number.is_f64() => number.to_string(),
            Some(_) => return Err(Stop::Forward("an action with a value that is no text")),
        };
        if !text.is_empty() {
            return Ok(text);
        }
    }
    Ok(String::new())
}

fn first(one: Option<&str>, other: Option<&str>) -> String {
    [one, other].into_iter().flatten().map(py_strip).find(|text| !text.is_empty()).unwrap_or_default().to_owned()
}

fn is_over(status: Option<&str>, done: &[&str]) -> bool {
    status.is_some_and(|status| done.contains(&py_strip(status).to_lowercase().as_str()))
}

/// The instant a due date names, which is none when nothing in it can be a date.
fn due(text: Option<&str>) -> Result<Option<i128>, Stop> {
    match text.filter(|text| text.chars().any(char::is_numeric)) {
        Some(text) => instant(text).map(Some),
        None => Ok(None),
    }
}

/// Microseconds on the scale of `instant`, which counts from the first Julian day.
pub(crate) fn micros(moment: OffsetDateTime) -> i128 {
    moment.unix_timestamp_nanos().div_euclid(1000) + 2_440_588 * 86_400_000_000
}

/// `round(seconds / 86400, 2)`.
pub(crate) fn days(span: i128) -> f64 {
    #[expect(clippy::cast_precision_loss, reason = "a span of years stays exact in microseconds")]
    let seconds = span as f64 / 1e6;
    two_places(seconds / 86400.0)
}

pub(crate) async fn commitments(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let now: OffsetDateTime = sqlx::query_scalar("SELECT now()").fetch_one(&ctx.pool).await?;
    let at = micros(now);
    let mut items = Vec::new();
    let mut owed = |source, ref_id, code, title, owner: String, due_date: Option<String>, opened| {
        let due = due(due_date.as_deref())?;
        let late = due.map_or(0, |due| at - due);
        items.push(Commitment {
            source,
            ref_id,
            code,
            title,
            owner: if owner.is_empty() { UNASSIGNED.to_owned() } else { owner },
            due_date,
            overdue: late > 0,
            days_overdue: if late > 0 { days(late) } else { 0.0 },
            age_days: days(at - micros(opened)),
            due,
        });
        Ok::<(), Stop>(())
    };
    for (source, sql, owners, done) in LISTS {
        let rows: Vec<Record> = sqlx::query_as(sql).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
        for row in rows {
            let Some(Value::Array(actions)) = row.actions.as_ref().map(|actions| &actions.0) else { continue };
            // The number counts the actions alone, not what else stands in the list.
            for (n, action) in actions.iter().filter_map(Value::as_object).enumerate() {
                let status = said(action, &["status"])?;
                let title = said(action, &["description", "title", "action"])?;
                let owner = said(action, owners)?;
                let due_date = Some(said(action, &["due_date", "due"])?).filter(|due| !due.is_empty());
                if !is_over(Some(&status), done) {
                    owed(source, format!("{}:{n}", row.id), row.code.clone(), title, owner, due_date, row.opened)?;
                }
            }
        }
    }
    for (source, sql, done) in RECORDS {
        let rows: Vec<Record> = sqlx::query_as(sql).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
        for row in rows.into_iter().filter(|row| !is_over(row.status.as_deref(), done)) {
            let owner = first(row.owner.as_deref(), row.next_owner.as_deref());
            // Only a question has a second date, and only its dates are cleaned.
            let due_date = if source == "rfi" {
                Some(first(row.due.as_deref(), row.next_due.as_deref())).filter(|due| !due.is_empty())
            } else {
                row.due
            };
            owed(source, row.id, row.code, py_strip(&row.title).to_owned(), owner, due_date, row.opened)?;
        }
    }
    items.sort_by(|a, b| {
        b.overdue.cmp(&a.overdue).then(b.days_overdue.total_cmp(&a.days_overdue)).then_with(|| {
            (a.due.is_none(), a.due, &a.owner, &a.ref_id).cmp(&(b.due.is_none(), b.due, &b.owner, &b.ref_id))
        })
    });
    let mut by_source: BTreeMap<&'static str, usize> = BTreeMap::new();
    let mut owners: HashMap<&str, (usize, usize)> = HashMap::new();
    for item in &items {
        *by_source.entry(item.source).or_default() += 1;
        let load = owners.entry(&item.owner).or_default();
        *load = (load.0 + 1, load.1 + usize::from(item.overdue));
    }
    let mut by_owner: Vec<Load> = owners
        .into_iter()
        .map(|(owner, (open_count, overdue_count))| Load { owner: owner.to_owned(), open_count, overdue_count })
        .collect();
    by_owner.sort_by(|a, b| {
        (b.open_count, b.overdue_count).cmp(&(a.open_count, a.overdue_count)).then_with(|| a.owner.cmp(&b.owner))
    });
    let written = crate::written(now);
    Reply::json(&Register {
        project_id: project,
        generated_at: written.replace('Z', "+00:00"),
        total_open: items.len(),
        overdue_count: items.iter().filter(|item| item.overdue).count(),
        by_owner,
        by_source,
        items,
    })
}
