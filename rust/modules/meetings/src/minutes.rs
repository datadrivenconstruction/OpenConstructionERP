//! Draft minutes are edited, and issued minutes get a new draft revision.

use http::StatusCode;
use oe_core::{
    ask,
    body::{record, stripped},
    json, moment, new_id, projects,
    stored::{failed, Id, Record, Stored},
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
};
use serde::Serialize;
use serde_json::{json, Value};

const TABLE: &str = "oe_meetings_minutes";

#[derive(Serialize, sqlx::FromRow)]
struct Minutes {
    id: Id,
    project_id: Id,
    meeting_id: Id,
    status: String,
    content: Stored<Record>,
    next_meeting_date: Option<String>,
    issued_at: Option<String>,
    issued_by: Option<String>,
    distributed_at: Option<String>,
    distributed_to: Stored<Vec<String>>,
    revision_number: i32,
    is_current: bool,
    change_summary: Option<String>,
    document_id: Option<String>,
    cde_container_id: Option<String>,
    cde_revision_id: Option<String>,
    storage_folder: Option<String>,
    #[sqlx(skip)]
    carry_over_count: i64,
    #[sqlx(skip)]
    next_meeting_id: Option<String>,
    #[sqlx(skip)]
    transmittal_id: Option<String>,
    #[sqlx(skip)]
    naming_violations: Vec<Value>,
    created_at: String,
    updated_at: String,
    #[serde(skip)]
    metadata: String,
}

macro_rules! latest {
    () => {
        concat!(
            "SELECT id, project_id, meeting_id, status, content::text AS content, next_meeting_date, ",
            moment!("issued_at"),
            " AS issued_at, issued_by, ",
            moment!("distributed_at"),
            " AS distributed_at, distributed_to::text AS distributed_to, revision_number, is_current, ",
            "change_summary, document_id, cde_container_id, cde_revision_id, storage_folder, ",
            moment!("created_at"),
            " AS created_at, ",
            moment!("updated_at"),
            " AS updated_at, metadata::text AS metadata FROM oe_meetings_minutes WHERE meeting_id = $1 ",
            "ORDER BY revision_number DESC LIMIT 1 FOR UPDATE"
        )
    };
}

fn refused(status: StatusCode, detail: &str) -> Stop {
    Refusal::new(status, detail).into()
}

/// The project of the meeting in the path, which the user may open.
async fn meeting(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<String, Stop> {
    let project: String = sqlx::query_scalar("SELECT project_id FROM oe_meetings_meeting WHERE id = $1")
        .bind(ctx.id("meeting_id")?)
        .fetch_optional(change.db())
        .await?
        .ok_or_else(|| refused(StatusCode::NOT_FOUND, "Meeting not found"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(project)
}

async fn latest(ctx: &Ctx, change: &mut Change) -> Result<Minutes, Stop> {
    sqlx::query_as(latest!())
        .bind(ctx.id("meeting_id")?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(|| refused(StatusCode::NOT_FOUND, "No minutes generated for this meeting yet"))
}

/// What issuing has noted in the metadata, as the answer carries it.
fn noted(row: &mut Minutes) -> Result<(), Stop> {
    const ODD: Stop = Stop::Forward("metadata of an unexpected shape");
    let meta: Value = serde_json::from_str(&row.metadata).map_err(|_| ODD)?;
    let text = |value: &Value| match value {
        Value::Null => Ok(None),
        Value::String(text) => Ok(Some(text.clone())),
        _ => Err(ODD),
    };
    match &meta["carry_over"] {
        Value::Null => {}
        Value::Object(carry) => {
            row.carry_over_count = match carry.get("count") {
                None | Some(Value::Null) => 0,
                Some(count) => count.as_i64().ok_or(ODD)?,
            };
            row.next_meeting_id = text(carry.get("next_meeting_id").unwrap_or(&Value::Null))?;
        }
        _ => return Err(ODD),
    }
    row.transmittal_id = text(&meta["transmittal_id"])?;
    match &meta["naming_violations"] {
        Value::Null => {}
        Value::Array(found) if found.iter().all(Value::is_object) => row.naming_violations.clone_from(found),
        _ => return Err(ODD),
    }
    Ok(())
}

pub struct Edit {
    content: Option<Record>,
    next_meeting_date: Option<String>,
}

/// Whether there is a number such as 1.0, which Python finds equal to 1.
fn whole_float(value: &Value) -> bool {
    match value {
        Value::Number(number) => number.as_f64().is_some_and(|float| number.is_f64() && float.fract() == 0.0),
        Value::Array(items) => items.iter().any(whole_float),
        Value::Object(fields) => fields.values().any(whole_float),
        _ => false,
    }
}

impl Input for Edit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let day = |value: &Value| {
            let day = stripped(10, 10)(value)?;
            let shaped = day.bytes().enumerate().all(|(at, b)| match at {
                4 | 7 => b == b'-',
                _ => b.is_ascii_digit(),
            });
            (shaped && day.len() == 10).then_some(day)
        };
        let content = fields.get("content", record)?.optional();
        if content.as_ref().is_some_and(|content| content.values().any(whole_float)) {
            return Err(Stop::Forward("a whole number written as a fraction"));
        }
        Ok(Self { content, next_meeting_date: fields.get("next_meeting_date", day)?.optional() })
    }
}

pub async fn update(ctx: Ctx, user: Principal, edit: Edit, mut change: Change) -> Result<Written, Stop> {
    meeting(&ctx, &user, &mut change).await?;
    let mut row = latest(&ctx, &mut change).await?;
    if row.status != "draft" {
        let detail = "Issued minutes can no longer be edited; start a revision to correct them";
        return Err(refused(StatusCode::BAD_REQUEST, detail));
    }
    noted(&mut row)?;
    let mut update = Update::new(TABLE);
    let mut rewritten = false;
    let mut content = edit.content.unwrap_or_else(|| row.content.0.clone());
    if let Some(day) = edit.next_meeting_date {
        content.insert("next_meeting_date".into(), Value::String(day.clone()));
        update.set("next_meeting_date", &row.next_meeting_date, Some(day.clone()));
        row.next_meeting_date = Some(day);
    }
    if content != row.content.0 {
        update.put("content", json::dumps(&Value::Object(content.clone())), "::text::json");
        rewritten = true;
    }
    if let Some(updated_at) = update.run(&row.id.0, change.db()).await? {
        row.updated_at = updated_at;
    }
    // The column orders the names its own way, and Python answers with what it reads back.
    if rewritten {
        let sql = "SELECT content::text AS content FROM oe_meetings_minutes WHERE id = $1";
        row.content = sqlx::query_scalar(sql).bind(&row.id.0).fetch_one(change.db()).await.map_err(failed)?;
    }
    let reply = Reply::json(&row)?;
    let history = History::Silent("Python writes none for minutes");
    Ok(change.done(reply, history, Events::Silent("and publishes no event for an edit")))
}

pub async fn revise(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let summary = ask::text(&ctx, "change_summary", 0, 2000)?.map(str::to_owned);
    let project = meeting(&ctx, &user, &mut change).await?;
    let meeting_id = ctx.id("meeting_id")?.to_owned();
    let last = latest(&ctx, &mut change).await?;
    if last.status == "draft" {
        return Err(refused(StatusCode::CONFLICT, "The latest minutes revision is still a draft"));
    }
    let mut content = last.content.0;
    content.insert("revision_of".into(), json!(last.revision_number));
    let id = new_id();
    let number = last.revision_number + 1;
    let sql = concat!(
        "INSERT INTO oe_meetings_minutes (id, created_at, updated_at, project_id, meeting_id, status, ",
        "revision_number, is_current, change_summary, content, next_meeting_date, created_by, distributed_to, ",
        "metadata) SELECT $1, t, t, $2, $3, 'draft', $4, true, $5, $6::text::json, $7, $8, '[]'::json, '{}'::json ",
        "FROM clock_timestamp() t RETURNING ",
        moment!("created_at"),
        " AS created_at, content::text AS content"
    );
    // The content is read back: the column orders the names its own way.
    let (created_at, content): (String, Stored<Record>) = sqlx::query_as(sql)
        .bind(&id)
        .bind(&project)
        .bind(&meeting_id)
        .bind(number)
        .bind(&summary)
        .bind(json::dumps(&Value::Object(content.clone())))
        .bind(&last.next_meeting_date)
        .bind(&user.id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let event = Event {
        name: "meetings.minutes.revised",
        source_module: "meetings",
        object: format!("meeting:{meeting_id}"),
        data: json!({
            "project_id": project,
            "meeting_id": meeting_id,
            "minutes_id": id,
            "revision_number": number,
            "user_id": user.id,
        }),
    };
    let row = Minutes {
        id: Id(id),
        project_id: Id(project),
        meeting_id: Id(meeting_id),
        status: "draft".into(),
        content,
        next_meeting_date: last.next_meeting_date,
        issued_at: None,
        issued_by: None,
        distributed_at: None,
        distributed_to: Stored(Vec::new()),
        revision_number: number,
        is_current: true,
        change_summary: summary,
        document_id: None,
        cde_container_id: None,
        cde_revision_id: None,
        storage_folder: None,
        carry_over_count: 0,
        next_meeting_id: None,
        transmittal_id: None,
        naming_violations: Vec::new(),
        updated_at: created_at.clone(),
        created_at,
        metadata: String::new(),
    };
    let reply = Reply::json(&row)?.created();
    let history = History::Silent("Python writes none for minutes");
    Ok(change.done(reply, history, Events::Send(vec![event])))
}
