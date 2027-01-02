//! New programmes and activities, and what an activity is linked to: positions of a bill and model elements.

use std::collections::{HashMap, HashSet};

use http::Method;
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Money, Principal, Reply, Rule, State, Stop,
    Update, Written,
    body::{decimal, id, list, one_of, record, stripped, whole},
    json, new_id,
    num::Num,
    stored::{alike, failed, plain},
    text::{day, py_strip},
};
use serde_json::{Map, Value, json};
use time::Date;

use crate::{
    activity::{self, ActivityRow, activity},
    events::{answer, event, lock, opened},
    generated::{ScheduleResponse, schedule_response},
    link_write::{mirror, schedule_project, sync_end_date},
    wbs::{self, Row, foreign_digits, holds, plan_new, suggest, taken},
};

const ACTIVITIES: &str = "oe_schedule_activity";
const UNRECORDED: History = History::Silent("Python writes no history for this change");
const MOST_DAYS: i64 = 365_000;

pub(crate) fn routes(module: Module) -> Module {
    let by_record = Access::NoProject {
        permission: Some("schedule.update"),
        reason: "the handler checks the project of the record",
    };
    module
        .write_body(
            "create_schedule",
            Method::POST,
            "/api/v1/schedule/schedules/",
            Access::ProjectInBody { permission: Some("schedule.create"), rule: Rule::Shared },
            State::On,
            create_schedule,
        )
        .write_body(
            "create_activity",
            Method::POST,
            "/api/v1/schedule/schedules/{schedule_id}/activities/",
            by_record,
            State::On,
            create_activity,
        )
        .write_body(
            "link_boq_position",
            Method::POST,
            "/api/v1/schedule/activities/{activity_id}/link-position/",
            by_record,
            State::On,
            link_position,
        )
        .write(
            "unlink_boq_position",
            Method::DELETE,
            "/api/v1/schedule/activities/{activity_id}/link-position/{boq_position_id}/",
            by_record,
            State::On,
            unlink_position,
        )
        .write_body(
            "update_activity_bim_links",
            Method::PATCH,
            "/api/v1/schedule/activities/{activity_id}/bim-links/",
            by_record,
            State::On,
            update_bim_links,
        )
}

/// `YYYY-MM-DD`, and a day there is.
fn iso(value: &Value) -> Option<String> {
    stripped(10, 10)(value).filter(|text| day(text).is_some())
}

fn in_order(start: Option<&String>, end: Option<&String>) -> Result<(), Stop> {
    match (start, end) {
        (Some(start), Some(end)) if start > end => Err(Stop::Forward("an end before the start, which Python refuses")),
        _ => Ok(()),
    }
}

// ── A new programme ──

struct NewSchedule {
    project_id: String,
    name: String,
    kind: String,
    description: String,
    start: Option<String>,
    end: Option<String>,
    data_date: Option<String>,
    metadata: Map<String, Value>,
}

impl Input for NewSchedule {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Accepted and not used, but a text that is no id is refused.
        fields.get("created_by", id)?;
        let new = Self {
            project_id: fields.get("project_id", id)?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            kind: fields.get("schedule_type", stripped(0, 50))?.or("master".to_owned())?,
            description: fields.get("description", stripped(0, 5000))?.or(String::new())?,
            start: fields.get("start_date", iso)?.optional(),
            end: fields.get("end_date", iso)?.optional(),
            data_date: fields.get("data_date", stripped(0, 20))?.optional(),
            metadata: {
                let mut metadata = fields.get("metadata", record)?.or(Map::new())?;
                if metadata.get("calendar").is_some_and(Value::is_object) || metadata.contains_key("_schedule_archive")
                {
                    return Err(Stop::Forward("a calendar or an archive, which Python checks"));
                }
                metadata.shift_remove("_approved_changes_handled");
                metadata
            },
        };
        in_order(new.start.as_ref(), new.end.as_ref())?;
        Ok(new)
    }
}

async fn create_schedule(_: Ctx, user: Principal, new: NewSchedule, mut change: Change) -> Result<Written, Stop> {
    let (schedule, metadata) = (new_id(), Value::Object(new.metadata));
    let row: ScheduleResponse = sqlx::query_as(concat!(
        "INSERT INTO oe_schedule_schedule AS t (id, created_at, updated_at, project_id, name, schedule_type, \
         description, start_date, end_date, status, data_date, created_by, metadata) \
         SELECT $1, c, c, $2, $3, $4, $5, $6, $7, 'draft', $8, $9, $10::text::json FROM clock_timestamp() c RETURNING ",
        schedule_response!()
    ))
    .bind(&schedule)
    .bind(&new.project_id)
    .bind(&new.name)
    .bind(&new.kind)
    .bind(&new.description)
    .bind(&new.start)
    .bind(&new.end)
    .bind(&new.data_date)
    .bind(&user.id)
    .bind(json::dumps(&metadata))
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let data = json!({"schedule_id": schedule, "project_id": new.project_id});
    let events = vec![event("schedule.schedule.created", &schedule, data)];
    Ok(change.done(Reply::json(&row)?.ordered_as(&metadata)?.created(), UNRECORDED, Events::Send(events)))
}

// ── A new activity ──

const CONSTRAINTS: [&str; 8] = [
    "as_soon_as_possible",
    "as_late_as_possible",
    "must_start_on",
    "must_finish_on",
    "start_no_earlier",
    "start_no_later",
    "finish_no_earlier",
    "finish_no_later",
];

/// `normalize_constraint`: a name, or the code of an exchange file. An empty one is none.
fn constraint(value: &Value) -> Option<Option<String>> {
    let text = value.as_str().map(py_strip)?;
    let lowered = text.to_lowercase();
    if text.is_empty() || CONSTRAINTS.contains(&lowered.as_str()) {
        return Some((!text.is_empty()).then_some(lowered));
    }
    let name = match text.to_uppercase().as_str() {
        "CS_MSO" | "CS_MANDSTART" => "must_start_on",
        "CS_MEO" | "CS_MANDFIN" => "must_finish_on",
        "CS_MSOA" => "start_no_earlier",
        "CS_MEOA" => "finish_no_earlier",
        "CS_MSOB" => "start_no_later",
        "CS_MEOB" => "finish_no_later",
        "CS_ALAP" => "as_late_as_possible",
        "CS_ASAP" => return Some(None),
        _ => return None,
    };
    Some(Some(name.to_owned()))
}

struct Dependency {
    before: String,
    kind: String,
    lag: i32,
}

impl Dependency {
    fn read(value: &Value) -> Option<Self> {
        let fields = Fields::of(value)?;
        let lag = |value: &Value| whole(-MOST_DAYS, MOST_DAYS)(value).and_then(|days| i32::try_from(days).ok());
        Some(Self {
            before: fields.get("activity_id", id).ok()?.required().ok()?,
            kind: fields.get("type", one_of(&["FS", "SS", "FF", "SF"])).ok()?.or("FS".to_owned()).ok()?,
            lag: fields.get("lag_days", lag).ok()?.or(0).ok()?,
        })
    }
}

/// `ActivityResource`, as its `model_dump` is stored.
fn resource(value: &Value) -> Option<Value> {
    let fields = Fields::of(value)?;
    let share = |value: &Value| value.as_f64().filter(|share| (0.0..=1000.0).contains(share) && plain(*share));
    // This record does not strip its texts.
    Some(json!({
        "name": fields.get("name", oe_core::body::text(0, 255)).ok()?.required().ok()?,
        "type": fields.get("type", oe_core::body::text(0, 100)).ok()?.or(String::new()).ok()?,
        "allocation_pct": fields.get("allocation_pct", share).ok()?.or(100.0).ok()?,
    }))
}

fn money(value: &Value) -> Option<Num> {
    let most = Num::new(1_000_000_000_000, 0);
    let fits = |number: &Num| number.compare(most).is_ok_and(std::cmp::Ordering::is_le);
    oe_core::body::amount(value).filter(fits)?;
    units20(value)
}

fn units20(value: &Value) -> Option<Num> {
    decimal(20, 4)(value).filter(|number| !number.is_negative())
}

fn units(value: &Value) -> Option<Num> {
    decimal(18, 4)(value).filter(|number| !number.is_negative())
}

struct NewActivity {
    parent: Option<String>,
    name: String,
    description: String,
    wbs_code: String,
    start: String,
    end: String,
    duration: i32,
    progress: f64,
    status: String,
    kind: String,
    task_type: String,
    dependencies: Vec<Dependency>,
    resources: Vec<Value>,
    positions: Vec<String>,
    color: String,
    sort_order: i32,
    constraint: Option<String>,
    constraint_date: Option<String>,
    code: Option<String>,
    elements: Option<Vec<String>>,
    cost_planned: Option<Num>,
    cost_actual: Option<Num>,
    measured: String,
    remaining: Option<i32>,
    budgeted: Option<Num>,
    installed: Option<Num>,
    assignee: Option<String>,
    assignee_text: Option<String>,
    metadata: Map<String, Value>,
}

impl Input for NewActivity {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The path counts, but what is no id is refused.
        fields.get("schedule_id", id)?.or(String::new())?;
        let days = |value: &Value| whole(0, MOST_DAYS)(value).and_then(|days| i32::try_from(days).ok());
        let place = |value: &Value| whole(0, i32::MAX.into())(value).and_then(|place| i32::try_from(place).ok());
        let share = |value: &Value| value.as_f64().filter(|share| (0.0..=100.0).contains(share) && plain(*share));
        // Blank is none; a moment instead of a day is for Python to cut.
        let dated = |value: &Value| {
            let text = stripped(0, 20)(value)?;
            if text.is_empty() { Some(None) } else { day(&text).map(|_| Some(text)) }
        };
        let new = Self {
            parent: fields.get("parent_id", id)?.optional(),
            name: fields.get("name", stripped(1, 255))?.required()?,
            description: fields.get("description", stripped(0, 5000))?.or(String::new())?,
            wbs_code: fields.get("wbs_code", stripped(0, 50))?.or(String::new())?,
            start: fields.get("start_date", iso)?.required()?,
            end: fields.get("end_date", iso)?.required()?,
            duration: fields
                .get("duration_days", days)?
                .optional()
                .ok_or(Stop::Forward("a duration counted with the holidays of the country, which Python holds"))?,
            progress: fields.get("progress_pct", share)?.or(0.0)?,
            status: fields
                .get("status", one_of(&["not_started", "in_progress", "completed", "delayed"]))?
                .or("not_started".to_owned())?,
            kind: fields.get("activity_type", one_of(&["task", "milestone", "summary"]))?.or("task".to_owned())?,
            task_type: fields
                .get("task_type", one_of(&["construct", "demolish", "temporary", "install", "maintain"]))?
                .or("construct".to_owned())?,
            dependencies: fields.get("dependencies", list(0, 1000, Dependency::read))?.or(Vec::new())?,
            resources: fields.get("resources", list(0, 1000, resource))?.or(Vec::new())?,
            positions: fields.get("boq_position_ids", list(0, 10_000, id))?.or(Vec::new())?,
            color: fields.get("color", stripped(0, 20))?.or("#0071e3".to_owned())?,
            sort_order: fields.get("sort_order", place)?.or(0)?,
            constraint: fields.get("constraint_type", constraint)?.optional().flatten(),
            constraint_date: fields.get("constraint_date", dated)?.optional().flatten(),
            code: fields.get("activity_code", stripped(0, 50))?.optional().filter(|code| !code.is_empty()),
            elements: fields.get("bim_element_ids", list(0, 100_000, stripped(0, usize::MAX)))?.optional(),
            cost_planned: fields.get("cost_planned", money)?.optional(),
            cost_actual: fields.get("cost_actual", money)?.optional(),
            measured: fields
                .get("percent_complete_type", one_of(&["physical", "duration", "units"]))?
                .or("physical".to_owned())?,
            remaining: fields.get("remaining_duration", days)?.optional(),
            budgeted: fields.get("budgeted_units", units)?.optional(),
            installed: fields.get("installed_units", units)?.optional(),
            assignee: fields.get("assignee_id", id)?.optional(),
            assignee_text: fields.get("assignee_text", stripped(0, 255))?.optional().filter(|name| !name.is_empty()),
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        };
        in_order(Some(&new.start), Some(&new.end))?;
        Ok(new)
    }
}

/// `_assert_positions_in_project`
pub(crate) async fn positions_in_project(change: &mut Change, project: &str, positions: &[String]) -> Result<(), Stop> {
    if positions.is_empty() {
        return Ok(());
    }
    let wanted: HashSet<&String> = positions.iter().collect();
    let found: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id \
         WHERE p.id = ANY($1) AND b.project_id = $2",
    )
    .bind(positions)
    .bind(project)
    .fetch_one(change.db())
    .await?;
    if usize::try_from(found).is_ok_and(|found| found == wanted.len()) {
        Ok(())
    } else {
        Err(Stop::Forward("a position outside the project, which Python says"))
    }
}

/// `assignable_contact`: one the user keeps, for an administrator any, and still in use.
async fn assignable(user: &Principal, change: &mut Change, contact: &str) -> Result<(), Stop> {
    let usable: Option<bool> = sqlx::query_scalar(
        "SELECT is_active AND ($2 OR tenant_id::text = $3 OR created_by::text = $3) IS TRUE \
         FROM oe_contacts_contact WHERE id = $1",
    )
    .bind(contact)
    .bind(user.is_admin())
    .bind(&user.id)
    .fetch_optional(change.db())
    .await?;
    if usable == Some(true) { Ok(()) } else { Err(Stop::Forward("a contact that Python refuses")) }
}

/// The next `ACT-001`, after the highest number in use.
fn next_code(codes: &[String]) -> Result<String, Stop> {
    let mut last = 0;
    for rest in codes.iter().filter_map(|code| code.strip_prefix("ACT-")) {
        if !rest.is_empty() && rest.bytes().all(|b| b.is_ascii_digit()) {
            last = last.max(rest.parse::<i64>().map_err(|_| Stop::Forward("a number beyond 64 bits"))?);
        } else if rest.chars().any(char::is_numeric) && !rest.chars().any(|c| c.is_ascii_alphabetic()) {
            return Err(Stop::Forward("a number that Python may read"));
        }
    }
    Ok(format!("ACT-{:03}", last + 1))
}

async fn free_code(change: &mut Change, schedule: &str) -> Result<String, Stop> {
    let codes: Vec<String> = sqlx::query_scalar(
        "SELECT activity_code FROM oe_schedule_activity WHERE schedule_id = $1 AND activity_code LIKE 'ACT-%'",
    )
    .bind(schedule)
    .fetch_all(change.db())
    .await?;
    next_code(&codes)
}

/// The place after the last activity.
async fn last_place(change: &mut Change, schedule: &str) -> Result<i32, Stop> {
    let last: i32 =
        sqlx::query_scalar("SELECT COALESCE(max(sort_order), -1) FROM oe_schedule_activity WHERE schedule_id = $1")
            .bind(schedule)
            .fetch_one(change.db())
            .await?;
    last.checked_add(1).ok_or(Stop::Forward("a place beyond what the column holds"))
}

/// `create_activity` for a milestone that another module sets on the top level of a programme. Gives the
/// activity and the event to send. The caller has checked that the programme is open to the user.
pub async fn new_milestone(
    change: &mut Change,
    schedule: &str,
    name: &str,
    day: Date,
    duration: i32,
) -> Result<(String, Event), Stop> {
    lock(change, schedule).await?;
    let rows: Vec<Row> = sqlx::query_as(wbs::OUTLINE).bind(schedule).fetch_all(change.db()).await.map_err(failed)?;
    if foreign_digits(&rows) {
        return Err(Stop::Forward("digits of another script"));
    }
    let wbs_code = suggest(None, &rows)?;
    if taken(&rows, &wbs_code) {
        return Err(Stop::Forward("a code in use, which Python says"));
    }
    let (place, code) = (last_place(change, schedule).await?, free_code(change, schedule).await?);
    let new = NewActivity {
        parent: None,
        name: name.to_owned(),
        description: String::new(),
        wbs_code: String::new(),
        start: day.to_string(),
        end: day.to_string(),
        duration,
        progress: 0.0,
        status: "not_started".to_owned(),
        kind: "milestone".to_owned(),
        task_type: "construct".to_owned(),
        dependencies: Vec::new(),
        resources: Vec::new(),
        positions: Vec::new(),
        color: "#0071e3".to_owned(),
        sort_order: 0,
        constraint: None,
        constraint_date: None,
        code: None,
        elements: None,
        cost_planned: None,
        cost_actual: None,
        measured: "physical".to_owned(),
        remaining: None,
        budgeted: None,
        installed: None,
        assignee: None,
        assignee_text: None,
        metadata: Map::new(),
    };
    let id = new_id();
    insert(change, &id, schedule, &new, &wbs_code, &code, place).await?;
    sync_end_date(change, schedule).await?;
    let data = json!({"activity_id": id, "schedule_id": schedule, "wbs_code": wbs_code});
    Ok((id, event("schedule.activity.created", schedule, data)))
}

async fn create_activity(ctx: Ctx, user: Principal, new: NewActivity, mut change: Change) -> Result<Written, Stop> {
    let schedule = ctx.id("schedule_id")?;
    let project = schedule_project(&ctx, &user, &mut change, schedule).await?;
    lock(&mut change, schedule).await?;
    let rows: Vec<Row> = sqlx::query_as(wbs::OUTLINE).bind(schedule).fetch_all(change.db()).await.map_err(failed)?;
    if foreign_digits(&rows) {
        return Err(Stop::Forward("digits of another script"));
    }
    if new.parent.as_deref().is_some_and(|parent| !holds(&rows, parent)) {
        return Err(Stop::Forward("a section of another programme, which Python says"));
    }
    if let Some(contact) = &new.assignee {
        assignable(&user, &mut change, contact).await?;
    }
    let wbs_code = if new.wbs_code.is_empty() { suggest(new.parent.as_deref(), &rows)? } else { new.wbs_code.clone() };
    if taken(&rows, &wbs_code) {
        return Err(Stop::Forward("a code in use, which Python says"));
    }
    let code = match &new.code {
        Some(code) => code.clone(),
        None => free_code(&mut change, schedule).await?,
    };
    positions_in_project(&mut change, &project, &new.positions).await?;
    // The last of several links to one activity counts, at the place of the first.
    let mut links: Vec<&Dependency> = Vec::new();
    for link in &new.dependencies {
        match links.iter_mut().find(|known| known.before == link.before) {
            Some(known) => *known = link,
            None => links.push(link),
        }
    }
    if links.iter().any(|link| !holds(&rows, &link.before)) {
        return Err(Stop::Forward("a link to another programme, which Python says"));
    }
    let (sort_order, moved) = match (&new.parent, new.sort_order) {
        (Some(section), 0) => plan_new(section, &rows),
        (None, 0) => (last_place(&mut change, schedule).await?, HashMap::new()),
        (_, place) => (place, HashMap::new()),
    };
    if !moved.is_empty() {
        let (ids, places): (Vec<String>, Vec<i32>) = moved.into_iter().unzip();
        sqlx::query(
            "UPDATE oe_schedule_activity a SET sort_order = m.at, updated_at = clock_timestamp() \
             FROM unnest($1::text[], $2::int4[]) AS m (id, at) WHERE a.id = m.id",
        )
        .bind(&ids)
        .bind(&places)
        .execute(change.db())
        .await?;
    }
    let activity = new_id();
    insert(&mut change, &activity, schedule, &new, &wbs_code, &code, sort_order).await?;
    for link in &links {
        sqlx::query(
            "INSERT INTO oe_schedule_relationship (id, created_at, updated_at, schedule_id, predecessor_id, \
             successor_id, relationship_type, lag_days, metadata) \
             SELECT $1, t, t, $2, $3, $4, $5, $6, '{}'::json FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(schedule)
        .bind(&link.before)
        .bind(&activity)
        .bind(&link.kind)
        .bind(link.lag)
        .execute(change.db())
        .await?;
    }
    if !links.is_empty() {
        mirror(&mut change, &activity).await?;
    }
    sync_end_date(&mut change, schedule).await?;
    let reply = shown(&mut change, &activity, &new).await?;
    let data = json!({"activity_id": activity, "schedule_id": schedule, "wbs_code": wbs_code});
    let events = vec![event("schedule.activity.created", schedule, data)];
    Ok(change.done(reply, UNRECORDED, Events::Send(events)))
}

async fn insert(
    change: &mut Change,
    id: &str,
    schedule: &str,
    new: &NewActivity,
    wbs_code: &str,
    code: &str,
    sort_order: i32,
) -> Result<(), Stop> {
    let listed = linked(new);
    let assignee_text = if new.assignee.is_some() { None } else { new.assignee_text.as_ref() };
    let text = |number: &Option<Num>| number.map(|number| number.to_string());
    sqlx::query(
        "INSERT INTO oe_schedule_activity (id, created_at, updated_at, schedule_id, parent_id, name, description, \
         wbs_code, start_date, end_date, duration_days, progress_pct, status, activity_type, task_type, dependencies, \
         resources, boq_position_ids, color, sort_order, constraint_type, constraint_date, activity_code, \
         bim_element_ids, metadata, cost_planned, cost_actual, percent_complete_type, remaining_duration, \
         budgeted_units, installed_units, assignee_id, assignee_text, is_critical, client_visible, revision) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14::text::json, $15::text::json, \
         $16::text::json, $17, $18, $19, $20, $21, $22::text::json, $23::text::json, $24::text::numeric, \
         $25::text::numeric, $26, $27, $28::text::numeric, $29::text::numeric, $30, $31, false, false, 0 \
         FROM clock_timestamp() t",
    )
    .bind(id)
    .bind(schedule)
    .bind(&new.parent)
    .bind(&new.name)
    .bind(&new.description)
    .bind(wbs_code)
    .bind(&new.start)
    .bind(&new.end)
    .bind(new.duration)
    .bind(format!("{:?}", new.progress))
    .bind(&new.status)
    .bind(&new.kind)
    .bind(&new.task_type)
    .bind(json::dumps(&Value::Array(listed)))
    .bind(json::dumps(&json!(new.resources)))
    .bind(json::dumps(&json!(new.positions)))
    .bind(&new.color)
    .bind(sort_order)
    .bind(&new.constraint)
    .bind(&new.constraint_date)
    .bind(code)
    .bind(json::dumps(&json!(new.elements)))
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .bind(text(&new.cost_planned))
    .bind(text(&new.cost_actual))
    .bind(&new.measured)
    .bind(new.remaining)
    .bind(text(&new.budgeted))
    .bind(text(&new.installed))
    .bind(&new.assignee)
    .bind(assignee_text)
    .execute(change.db())
    .await?;
    Ok(())
}

/// The links of a new activity as they are stored with it.
fn linked(new: &NewActivity) -> Vec<Value> {
    new.dependencies
        .iter()
        .map(|link| json!({"activity_id": link.before, "type": link.kind, "lag_days": link.lag}))
        .collect()
}

/// The new activity. Python answers with the amounts as they were sent, not as the columns pad them.
async fn shown(change: &mut Change, id: &str, new: &NewActivity) -> Result<Reply, Stop> {
    let sql = format!("{}WHERE t.id = $1", activity::SELECT);
    let mut row: ActivityRow =
        sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let text = |number: &Option<Num>| number.map(|number| number.to_string());
    let sent: (Option<Money>, Option<Money>, Option<Money>, Option<Money>) =
        sqlx::query_as("SELECT $1::text::numeric, $2::text::numeric, $3::text::numeric, $4::text::numeric")
            .bind(text(&new.cost_planned))
            .bind(text(&new.cost_actual))
            .bind(text(&new.budgeted))
            .bind(text(&new.installed))
            .fetch_one(change.db())
            .await?;
    (row.cost_planned, row.cost_actual, row.budgeted_units, row.installed_units) = sent;
    // Of two links to one activity the last is kept, so the list is not always the one that was sent.
    for link in row.dependencies.0.iter_mut().flatten() {
        *link = json!({"activity_id": link["activity_id"], "type": link["type"], "lag_days": link["lag_days"]});
    }
    Ok(Reply::json(&activity(row)?)?.created())
}

// ── Links ──

/// The list in a JSON column of an activity.
async fn listed(change: &mut Change, column: &'static str, id: &str) -> Result<Vec<Value>, Stop> {
    let sql = format!("SELECT COALESCE({column}::text, 'null') FROM oe_schedule_activity WHERE id = $1");
    let stored: String = sqlx::query_scalar(sqlx::AssertSqlSafe(sql)).bind(id).fetch_one(change.db()).await?;
    json::list(&stored)
}

async fn put_list(change: &mut Change, column: &'static str, id: &str, items: &[Value]) -> Result<(), Stop> {
    let items = Value::Array(items.to_vec());
    if !alike(&items) {
        return Err(Stop::Forward("a number Python writes another way"));
    }
    let mut update = Update::new(ACTIVITIES);
    update.put(column, json::dumps(&items), "::text::json");
    update.run(id, change.db()).await?;
    Ok(())
}

struct LinkedPosition(String);

impl Input for LinkedPosition {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("boq_position_id", id)?.required()?))
    }
}

async fn link_position(ctx: Ctx, user: Principal, new: LinkedPosition, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("activity_id")?;
    let (schedule, project) = opened(&ctx, &user, &mut change, id).await?;
    let mut positions = listed(&mut change, "boq_position_ids", id).await?;
    let position = Value::String(new.0.clone());
    if positions.contains(&position) {
        return Err(Stop::Forward("a position linked already, which Python says"));
    }
    positions_in_project(&mut change, &project, std::slice::from_ref(&new.0)).await?;
    positions.push(position);
    put_list(&mut change, "boq_position_ids", id, &positions).await?;
    let data = json!({"activity_id": id, "boq_position_id": new.0});
    let events = vec![event("schedule.activity.position_linked", &schedule, data)];
    let reply = answer(&mut change, id).await?;
    Ok(change.done(reply, UNRECORDED, Events::Send(events)))
}

async fn unlink_position(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("activity_id")?;
    let position = ctx.id("boq_position_id")?;
    let (schedule, _) = opened(&ctx, &user, &mut change, id).await?;
    let mut positions = listed(&mut change, "boq_position_ids", id).await?;
    let at = positions.iter().position(|linked| linked.as_str() == Some(position));
    positions.remove(at.ok_or(Stop::Forward("a position that is not linked, which Python says"))?);
    put_list(&mut change, "boq_position_ids", id, &positions).await?;
    let data = json!({"activity_id": id, "boq_position_id": position});
    let events = vec![event("schedule.activity.position_unlinked", &schedule, data)];
    let reply = answer(&mut change, id).await?;
    Ok(change.done(reply, UNRECORDED, Events::Send(events)))
}

struct Elements {
    ids: Vec<String>,
    add: bool,
}

impl Input for Elements {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            ids: fields.get("bim_element_ids", list(0, usize::MAX, stripped(0, usize::MAX)))?.or(Vec::new())?,
            add: fields.get("mode", one_of(&["replace", "add"]))?.or("replace".to_owned())? == "add",
        })
    }
}

async fn update_bim_links(ctx: Ctx, user: Principal, new: Elements, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("activity_id")?;
    let (schedule, _) = opened(&ctx, &user, &mut change, id).await?;
    let mut elements = new.ids;
    if new.add {
        let mut kept = Vec::new();
        for stored in listed(&mut change, "bim_element_ids", id).await? {
            match stored {
                Value::String(element) => kept.push(element),
                Value::Object(_) => {}
                _ => return Err(Stop::Forward("a model element that is no text")),
            }
        }
        let mut known: HashSet<String> = kept.iter().cloned().collect();
        kept.extend(elements.into_iter().filter(|element| known.insert(element.clone())));
        elements = kept;
    }
    let count = elements.len();
    let elements: Vec<Value> = elements.into_iter().map(Value::String).collect();
    put_list(&mut change, "bim_element_ids", id, &elements).await?;
    let data = json!({"activity_id": id, "schedule_id": schedule, "bim_element_ids": elements, "count": count});
    let events = vec![event("schedule.activity.bim_links_updated", &schedule, data)];
    let reply = answer(&mut change, id).await?;
    Ok(change.done(reply, UNRECORDED, Events::Send(events)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn codes_and_constraints_read_as_in_python() {
        let codes = |codes: &[&str]| next_code(&codes.iter().map(|code| (*code).to_owned()).collect::<Vec<_>>());
        assert_eq!(codes(&["ACT-007", "ACT-x1", "ACT-"]).unwrap(), "ACT-008");
        assert_eq!(codes(&["ACT-1234"]).unwrap(), "ACT-1235");
        assert_eq!(codes(&[]).unwrap(), "ACT-001");
        assert!(codes(&["ACT-1_0"]).is_err());
        assert_eq!(constraint(&json!(" Must_Start_On ")), Some(Some("must_start_on".to_owned())));
        assert_eq!(constraint(&json!("cs_asap")), Some(None));
        assert_eq!(constraint(&json!("")), Some(None));
        assert_eq!(constraint(&json!("soon")), None);
    }
}
