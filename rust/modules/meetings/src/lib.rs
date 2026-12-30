//! Meetings: the register of a project, one meeting, the open actions and where minutes are filed.

mod glossary;
mod minutes;

use http::{Method, StatusCode};
use oe_core::{
    ask, moment, projects,
    stored::{failed, read, Id, Record, Stored},
    text, Access, Ctx, Module, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State, Stop,
};
use serde::Serialize;
use serde_json::Value;

#[must_use]
pub fn module() -> Module {
    let permission = Some("meetings.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project the meeting belongs to" };
    let changing = Some("meetings.update");
    let new_term = Access::Project { permission: changing, rule: Rule::Shared };
    let by_term = Access::NoProject { permission: changing, reason: "the handler checks the project of the term" };
    let glossary = "/api/v1/meetings/glossary/";
    let one_term = "/api/v1/meetings/glossary/{term_id}";
    let by_meeting =
        Access::NoProject { permission: changing, reason: "the handler checks the project of the meeting" };
    let minutes_of = "/api/v1/meetings/{meeting_id}/minutes/";
    let revision = "/api/v1/meetings/{meeting_id}/minutes/revise/";
    Module::new("meetings")
        .get("list", "/api/v1/meetings/", of_project, State::On, list)
        .reading(|ctx| Filter::read(ctx).map(drop))
        .get("open_actions", "/api/v1/meetings/open-actions/", of_project, State::On, open_actions)
        .get("minutes_settings", "/api/v1/meetings/minutes-settings/", of_project, State::On, minutes_settings)
        .get("detail", "/api/v1/meetings/{meeting_id}", by_id, State::On, detail)
        .write_body("update_meeting_minutes", Method::PATCH, minutes_of, by_meeting, State::On, minutes::update)
        .write("revise_meeting_minutes", Method::POST, revision, by_meeting, State::On, minutes::revise)
        .write_body("add_glossary_term", Method::POST, glossary, new_term, State::On, glossary::create)
        .write_body("update_glossary_term", Method::PATCH, one_term, by_term, State::On, glossary::update)
        .write("delete_glossary_term", Method::DELETE, one_term, by_term, State::On, glossary::delete)
}

#[derive(Serialize, sqlx::FromRow)]
struct Meeting {
    id: Id,
    project_id: Id,
    meeting_number: String,
    meeting_type: String,
    title: String,
    meeting_date: String,
    location: Option<String>,
    chairperson_id: Option<String>,
    attendees: Stored<Vec<Record>>,
    agenda_items: Stored<Vec<Record>>,
    action_items: Stored<Vec<Record>>,
    minutes: Option<String>,
    status: String,
    document_ids: Stored<Vec<String>>,
    series_id: Option<String>,
    is_series_master: bool,
    created_by: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! rows {
    ($rest:expr) => {
        concat!(
            "SELECT m.id, m.project_id, m.meeting_number, m.meeting_type, m.title, m.meeting_date, m.location, ",
            "NULLIF(m.chairperson_id, '') AS chairperson_id, ",
            "COALESCE(NULLIF(m.attendees::text, 'null'), '[]') AS attendees, ",
            "COALESCE(NULLIF(m.agenda_items::text, 'null'), '[]') AS agenda_items, ",
            "COALESCE(NULLIF(m.action_items::text, 'null'), '[]') AS action_items, m.minutes, m.status, ",
            "COALESCE(NULLIF(m.document_ids::text, 'null'), '[]') AS document_ids, m.series_id, ",
            "m.is_series_master, m.created_by, m.metadata::text AS metadata, ",
            moment!("m.created_at"),
            " AS created_at, ",
            moment!("m.updated_at"),
            " AS updated_at FROM oe_meetings_meeting m WHERE ",
            $rest
        )
    };
}

macro_rules! sorted {
    ($order:literal) => {
        rows!(concat!(
            "m.project_id = $1 AND ($2::text IS NULL OR m.meeting_type = $2) AND ($3::text IS NULL OR m.status = $3) ",
            "AND ($4::text IS NULL OR m.title ILIKE $4 OR m.minutes ILIKE $4 OR m.meeting_number ILIKE $4) ",
            "ORDER BY ",
            $order,
            " LIMIT $5 OFFSET $6"
        ))
    };
}

const ONE: &str = rows!("m.id = $1");
const ACTIONS: &str = "\
    SELECT m.id, m.meeting_number, m.title, m.meeting_date, m.action_items::text AS action_items \
      FROM oe_meetings_meeting m WHERE m.project_id = $1 AND m.status <> 'cancelled' \
     ORDER BY m.meeting_date DESC";
const SETTINGS: &str = "SELECT metadata::text FROM oe_projects_project WHERE id = $1";

struct Filter<'a> {
    page: PageQuery,
    kind: Option<&'a str>,
    status: Option<&'a str>,
    search: Option<String>,
    rows: &'static str,
}

impl<'a> Filter<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let ascending = ask::one_of(ctx, "sort_order", &["asc", "desc"])? == Some("asc");
        // Python takes the name of any attribute; only the ones a screen can mean are answered here.
        let rows = match (ctx.query("sort_by"), ascending) {
            (None | Some(""), _) | (Some("date" | "meeting_date"), false) => sorted!("m.meeting_date DESC"),
            (Some("date" | "meeting_date"), true) => sorted!("m.meeting_date ASC"),
            (Some("status"), false) => sorted!("m.status DESC"),
            (Some("status"), true) => sorted!("m.status ASC"),
            (Some("created_at"), false) => sorted!("m.created_at DESC"),
            (Some("created_at"), true) => sorted!("m.created_at ASC"),
            (Some("title"), false) => sorted!("m.title DESC"),
            (Some("title"), true) => sorted!("m.title ASC"),
            (Some("meeting_number"), false) => sorted!("m.meeting_number DESC"),
            (Some("meeting_number"), true) => sorted!("m.meeting_number ASC"),
            _ => return Err(Stop::Forward("sorting by another attribute")),
        };
        Ok(Self {
            page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?,
            kind: ctx.query("type"),
            status: ctx.query("status"),
            search: text::search(ctx.query("search"))?,
            rows,
        })
    }
}

fn finished(mut row: Meeting) -> Result<Meeting, Stop> {
    row.chairperson_id = row.chairperson_id.map(text::guid).transpose()?;
    row.document_ids.0 = row.document_ids.0.into_iter().map(text::id).collect::<Result<_, _>>()?;
    Ok(row)
}

async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let filter = Filter::read(&ctx)?;
    let rows: Vec<Meeting> = sqlx::query_as(filter.rows)
        .bind(project)
        .bind(filter.kind)
        .bind(filter.status)
        .bind(filter.search)
        .bind(filter.page.limit)
        .bind(filter.page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows.into_iter().map(finished).collect::<Result<Vec<_>, _>>()?)
}

async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Meeting> =
        sqlx::query_as(ONE).bind(ctx.id("meeting_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Meeting not found"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&finished(row)?)
}

#[derive(sqlx::FromRow)]
struct Agreed {
    id: Id,
    meeting_number: String,
    title: String,
    meeting_date: String,
    action_items: Stored<Option<Vec<Value>>>,
}

#[derive(Serialize)]
struct Action<'a> {
    meeting_id: &'a Id,
    meeting_number: &'a str,
    meeting_title: &'a str,
    meeting_date: &'a str,
    description: &'a str,
    owner_id: Option<&'a str>,
    due_date: Option<&'a str>,
}

const UNSURE: Stop = Stop::Forward("an action that Python refuses to answer");

fn text_of<'a>(item: &'a Record, key: &str) -> Result<Option<&'a str>, Stop> {
    match item.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text)),
        Some(_) => Err(UNSURE),
    }
}

fn open(meeting: &Agreed) -> Result<Vec<Action<'_>>, Stop> {
    let items = meeting.action_items.0.iter().flatten().filter_map(Value::as_object);
    items
        .filter(|item| item.get("status").is_none_or(|status| status == "open"))
        .map(|item| {
            Ok(Action {
                meeting_id: &meeting.id,
                meeting_number: &meeting.meeting_number,
                meeting_title: &meeting.title,
                meeting_date: &meeting.meeting_date,
                description: match item.get("description") {
                    None => "",
                    Some(text) => text.as_str().ok_or(UNSURE)?,
                },
                owner_id: text_of(item, "owner_id")?,
                due_date: text_of(item, "due_date")?,
            })
        })
        .collect()
}

async fn open_actions(ctx: Ctx, _: Principal) -> Outcome {
    let meetings: Vec<Agreed> =
        sqlx::query_as(ACTIONS).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut actions = Vec::new();
    for meeting in &meetings {
        actions.extend(open(meeting)?);
    }
    Reply::json(&actions)
}

#[derive(Debug, PartialEq, Serialize)]
struct MinutesSettings {
    folder_template: String,
    distribute_on_issue: bool,
    create_transmittal: bool,
}

async fn minutes_settings(ctx: Ctx, _: Principal) -> Outcome {
    let stored: Option<String> =
        sqlx::query_scalar(SETTINGS).bind(ctx.project()?).fetch_optional(&ctx.pool).await?.flatten();
    Reply::json(&settings(stored.as_deref())?)
}

/// What was never chosen has a default. A choice of another type is Python's to judge.
fn settings(stored: Option<&str>) -> Result<MinutesSettings, Stop> {
    const OTHER: Stop = Stop::Forward("minutes settings of another shape");
    let metadata: Record = match stored {
        None => Record::new(),
        Some(text) => read::<Option<Record>>(text).ok_or(OTHER)?.unwrap_or_default(),
    };
    let none = Record::new();
    let chosen = match metadata.get("meetings_minutes") {
        None | Some(Value::Null) => &none,
        Some(Value::Object(chosen)) => chosen,
        Some(_) => return Err(OTHER),
    };
    let flag = |key: &str, default: bool| match chosen.get(key) {
        None => Ok(default),
        Some(value) => value.as_bool().ok_or(OTHER),
    };
    let folder = match chosen.get("folder_template") {
        None => "Meetings/{series}",
        Some(value) => value.as_str().map(str::trim).ok_or(OTHER)?,
    };
    if !(1..=500).contains(&folder.chars().count()) {
        return Err(OTHER);
    }
    Ok(MinutesSettings {
        folder_template: folder.to_owned(),
        distribute_on_issue: flag("distribute_on_issue", true)?,
        create_transmittal: flag("create_transmittal", false)?,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn settings_with_their_defaults() {
        let answer = |folder: &str, distribute, transmittal| MinutesSettings {
            folder_template: folder.into(),
            distribute_on_issue: distribute,
            create_transmittal: transmittal,
        };
        for text in [None, Some("null"), Some("{}"), Some(r#"{"meetings_minutes":{}}"#)] {
            assert_eq!(settings(text).unwrap(), answer("Meetings/{series}", true, false));
        }
        let own = r#"{"meetings_minutes":{"folder_template":" Prot/ ","distribute_on_issue":false,"create_transmittal":true}}"#;
        assert_eq!(settings(Some(own)).unwrap(), answer("Prot/", false, true));
        for other in [r#""off""#, r#"{"folder_template":" "}"#, r#"{"distribute_on_issue":"no"}"#] {
            assert!(settings(Some(&format!(r#"{{"meetings_minutes":{other}}}"#))).is_err(), "{other}");
        }
    }

    #[test]
    fn only_open_actions() {
        let meeting = |items: &str| Agreed {
            id: Id::default(),
            meeting_number: String::new(),
            title: String::new(),
            meeting_date: String::new(),
            action_items: Stored(read(items).unwrap()),
        };
        let some = meeting(r#"[{"description":"a"},{"status":"open"},{"status":"completed"},{"status":null},"text"]"#);
        assert_eq!(open(&some).unwrap().iter().map(|action| action.description).collect::<Vec<_>>(), ["a", ""]);
        assert!(open(&meeting("null")).unwrap().is_empty());
        for refused in [r#"[{"description":null}]"#, r#"[{"owner_id":5}]"#] {
            assert!(open(&meeting(refused)).is_err(), "{refused}");
        }
    }
}
