//! Creating, changing, closing and deleting one request, and sending it for approval, which other
//! modules hear of.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Field, Fields, History, Input, Module, Principal, Refusal, Reply,
    Rule, State, Stop, Update, Written, approval,
    body::{flag, id, list, one_of, record, stripped, whole},
    json::{dumps, merged},
    new_id, projects,
    text::{guid, is_id, py_strip},
};
use serde_json::{Map, Value, json};
use time::{Date, OffsetDateTime};

use crate::{DEFAULT_TYPE, ONE, Request, Row, is_code};

const PATH: &str = "/api/v1/rfi/{rfi_id}";
const STATUSES: [&str; 5] = ["draft", "open", "answered", "closed", "void"];
/// The roles that may give a request to somebody else or open an answered one again.
const LEADS: [&str; 3] = ["admin", "manager", "owner"];
/// Business days to respond when a type names none.
const RESPONSE_DAYS: i32 = 14;

pub fn routes(module: Module) -> Module {
    let by_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the request",
    };
    module
        .write_body(
            "create_rfi",
            Method::POST,
            "/api/v1/rfi/",
            Access::ProjectInBody { permission: Some("rfi.create"), rule: Rule::Shared },
            State::On,
            create_rfi,
        )
        .write_body("update_rfi", Method::PATCH, PATH, by_record("rfi.update"), State::On, update_rfi)
        .write("delete_rfi", Method::DELETE, PATH, by_record("rfi.delete"), State::On, delete_rfi)
        .write("close_rfi", Method::POST, "/api/v1/rfi/{rfi_id}/close/", by_record("rfi.close"), State::On, close_rfi)
        .write_body(
            "start_rfi_approval",
            Method::POST,
            "/api/v1/rfi/{rfi_id}/route/",
            by_record("rfi.update"),
            State::On,
            start_rfi_approval,
        )
}

fn event(name: &'static str, rfi: &str, data: Value) -> Event {
    Event { name, source_module: "oe_rfi", object: format!("rfi:{rfi}"), data }
}

fn updated(rfi: &str, row: &Row) -> Event {
    let data = json!({"project_id": row.project_id, "rfi_id": rfi, "rfi_number": row.rfi_number});
    event("rfi.updated", rfi, data)
}

async fn read(change: &mut Change, rfi: &str) -> Result<Row, Stop> {
    Ok(sqlx::query_as(ONE).bind(rfi).fetch_one(change.db()).await?)
}

/// The request, locked, when its project is open to the user.
async fn opened(ctx: &Ctx, user: &Principal, change: &mut Change, rfi: &str) -> Result<Row, Stop> {
    let found = sqlx::query("SELECT 1 FROM oe_rfi_rfi WHERE id = $1 FOR UPDATE").bind(rfi).execute(change.db()).await?;
    if found.rows_affected() == 0 {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "RFI not found").into());
    }
    let row = read(change, rfi).await?;
    projects::check(&ctx.pool, &row.project_id, user, Rule::Shared).await?;
    Ok(row)
}

/// Text that Python stores as it is; it takes dangerous markup out, which needs one of these signs.
fn harmless(most: usize) -> impl Fn(&Value) -> Option<String> {
    move |value| stripped(1, most)(value).filter(|text| !text.contains(['<', '=']))
}

/// `^\d{4}-\d{2}-\d{2}$`; other digits than these are left to Python.
fn day(value: &Value) -> Option<String> {
    let shape = |(at, b): (usize, u8)| if at == 4 || at == 7 { b == b'-' } else { b.is_ascii_digit() };
    stripped(10, 10)(value).filter(|day| day.len() == 10 && day.bytes().enumerate().all(shape))
}

/// An amount as text that `Decimal` spells the same way, or nothing between the quotes.
fn cost(value: &Value) -> Option<String> {
    stripped(0, 50)(value).filter(|text| text.is_empty() || plain_number(text))
}

fn plain_number(text: &str) -> bool {
    let digits = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
    let text = text.strip_prefix('-').unwrap_or(text);
    let (whole, places) = text.split_once('.').map_or((text, None), |(whole, places)| (whole, Some(places)));
    digits(whole) && (whole.len() == 1 || !whole.starts_with('0')) && places.is_none_or(digits)
}

/// What a request may be created with and changed to.
struct Patch {
    subject: Option<String>,
    question: Option<String>,
    location_id: Option<Option<String>>,
    assigned_to: Option<Option<String>>,
    status: Option<String>,
    ball_in_court: Option<Option<String>>,
    cost_impact: Option<bool>,
    cost_impact_value: Option<Option<String>>,
    schedule_impact: Option<bool>,
    schedule_impact_days: Option<Option<i32>>,
    date_required: Option<Option<String>>,
    response_due_date: Option<Option<String>>,
    linked_drawing_ids: Option<Vec<String>>,
    change_order_id: Option<Option<String>>,
    document_id: Option<Option<String>>,
    file_version_id: Option<Option<String>>,
    priority: Option<Option<String>>,
    discipline: Option<Option<String>>,
    metadata: Option<Map<String, Value>>,
}

/// What was sent for a column that takes no null.
fn some<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    field.sent().map(|value| value.ok_or(Stop::Forward("a null where the column takes none"))).transpose()
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let days = |value: &Value| whole(0, i64::from(i32::MAX))(value).and_then(|days| i32::try_from(days).ok());
        let priorities = ["low", "normal", "high", "critical"];
        Ok(Self {
            subject: some(fields.get("subject", harmless(500))?)?,
            question: some(fields.get("question", harmless(10_000))?)?,
            location_id: fields.get("location_id", id)?.sent(),
            assigned_to: fields.get("assigned_to", stripped(0, 36))?.sent(),
            status: some(fields.get("status", one_of(&STATUSES))?)?,
            ball_in_court: fields.get("ball_in_court", stripped(0, 36))?.sent(),
            cost_impact: some(fields.get("cost_impact", flag)?)?,
            cost_impact_value: fields.get("cost_impact_value", cost)?.sent(),
            schedule_impact: some(fields.get("schedule_impact", flag)?)?,
            schedule_impact_days: fields.get("schedule_impact_days", days)?.sent(),
            date_required: fields.get("date_required", day)?.sent(),
            response_due_date: fields.get("response_due_date", day)?.sent(),
            linked_drawing_ids: some(fields.get("linked_drawing_ids", list(0, usize::MAX, stripped(0, usize::MAX)))?)?,
            change_order_id: fields.get("change_order_id", stripped(0, 36))?.sent(),
            document_id: fields.get("document_id", stripped(0, 36))?.sent(),
            file_version_id: fields.get("file_version_id", id)?.sent(),
            priority: fields.get("priority", one_of(&priorities))?.sent(),
            discipline: fields.get("discipline", stripped(0, 50))?.sent(),
            metadata: some(fields.get("metadata", record)?)?,
        })
    }
}

struct New {
    project: String,
    request_type: String,
    subject: String,
    question: String,
    rest: Patch,
}

impl Input for New {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const LEFT_OUT: Stop = Stop::Forward("a request without its text, which Python refuses");
        let code = |value: &Value| value.as_str().map(py_strip).filter(|code| is_code(code)).map(str::to_uppercase);
        // Python reads it and then takes the user who asks.
        fields.get("raised_by", id)?;
        let mut rest = Patch::read(ctx, fields)?;
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            request_type: fields.get("request_type", code)?.or(DEFAULT_TYPE.to_owned())?,
            subject: rest.subject.take().ok_or(LEFT_OUT)?,
            question: rest.question.take().ok_or(LEFT_OUT)?,
            rest,
        })
    }
}

/// What a request takes from its type.
#[derive(sqlx::FromRow)]
struct Kind {
    number_prefix: String,
    number_digits: i32,
    default_response_days: Option<i32>,
    required_fields: String,
    default_route_id: Option<String>,
    is_active: bool,
}

impl Kind {
    /// The type of the project, or the one every project has when it lists no other under this code.
    async fn find(change: &mut Change, project: &str, code: &str) -> Result<Self, Stop> {
        let found: Option<Self> = sqlx::query_as(
            "SELECT number_prefix, number_digits, default_response_days, required_fields::text AS required_fields, \
             default_route_id, is_active FROM oe_rfi_request_type WHERE project_id = $1 AND code = $2",
        )
        .bind(project)
        .bind(code)
        .fetch_optional(change.db())
        .await?;
        match found {
            Some(kind) => Ok(kind),
            None if code == DEFAULT_TYPE => Ok(Self {
                number_prefix: DEFAULT_TYPE.to_owned(),
                number_digits: 3,
                default_response_days: Some(RESPONSE_DAYS),
                required_fields: "[]".to_owned(),
                default_route_id: None,
                is_active: true,
            }),
            None => Err(Stop::Forward("a type the project does not have, which Python says")),
        }
    }

    fn due(&self) -> Result<String, Stop> {
        let days = self.default_response_days.filter(|days| *days != 0).unwrap_or(RESPONSE_DAYS);
        business_days(OffsetDateTime::now_utc().date(), days).ok_or(Stop::Forward("a deadline out of range"))
    }

    /// Python names the fields a request lacks when it is issued.
    fn complete(&self, row: &Row) -> Result<(), Stop> {
        let blank = |text: &Option<String>| text.as_deref().is_none_or(|text| py_strip(text).is_empty());
        for field in oe_core::json::texts(&self.required_fields)? {
            let missing = match field.as_str() {
                "assigned_to" => blank(&row.assigned_to),
                "response_due_date" => blank(&row.response_due_date),
                "discipline" => blank(&row.discipline),
                "priority" => blank(&row.priority),
                "linked_drawing_ids" => oe_core::json::texts(&row.linked_drawing_ids)?.is_empty(),
                "cost_impact_value" => blank(&row.cost_impact_value),
                "schedule_impact_days" => row.schedule_impact_days.is_none(),
                _ => true,
            };
            if missing {
                return Err(Stop::Forward("a field the type asks for is missing, which Python says"));
            }
        }
        Ok(())
    }
}

/// The day so many days from Monday to Friday later.
fn business_days(start: Date, days: i32) -> Option<String> {
    let mut at = start;
    let mut left = days;
    while left > 0 {
        at = at.next_day()?;
        if at.weekday().number_days_from_monday() < 5 {
            left -= 1;
        }
    }
    Some(at.to_string())
}

async fn in_project(change: &mut Change, project: &str, location: Option<&str>) -> Result<(), Stop> {
    let Some(location) = location else { return Ok(()) };
    let of: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_locations_location WHERE id = $1")
        .bind(location)
        .fetch_optional(change.db())
        .await?;
    if of.as_deref() == Some(project) { Ok(()) } else { Err(Stop::Forward("a place Python refuses")) }
}

/// The version of the document that is current, which the request is then about.
async fn version(change: &mut Change, document: Option<&str>) -> Result<Option<String>, Stop> {
    let Some(document) = document.filter(|document| !document.is_empty()) else { return Ok(None) };
    let current = sqlx::query_scalar(
        "SELECT v.id FROM (SELECT project_id, file_kind, canonical_name FROM oe_file_version \
         WHERE file_id = $1 AND file_kind = 'document' ORDER BY version_number DESC LIMIT 1) s \
         JOIN oe_file_version v USING (project_id, file_kind, canonical_name) \
         WHERE v.is_current ORDER BY v.version_number DESC LIMIT 1",
    )
    .bind(document)
    .fetch_optional(change.db())
    .await?;
    Ok(current)
}

/// The next number of a type in its project. Those who create one at the same time wait here.
async fn number(change: &mut Change, project: &str, kind: &Kind) -> Result<String, Stop> {
    let prefix = &kind.number_prefix;
    if prefix.is_empty() || !prefix.bytes().all(|b| b.is_ascii_uppercase() || b.is_ascii_digit()) {
        return Err(Stop::Forward("a prefix that is none"));
    }
    sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended('oe-rfi-number:' || $1, 0))")
        .bind(project)
        .execute(change.db())
        .await?;
    let last: i32 = sqlx::query_scalar(
        "SELECT coalesce(max(substr(rfi_number, length($2) + 2)::integer), 0) FROM oe_rfi_rfi \
         WHERE project_id = $1 AND rfi_number ~ ('^' || $2 || '-[0-9]+$')",
    )
    .bind(project)
    .bind(prefix)
    .fetch_one(change.db())
    .await?;
    let next = i64::from(last) + 1;
    let digits = usize::try_from(kind.number_digits).map_err(|_| Stop::Forward("a number of no digits"))?;
    Ok(format!("{prefix}-{next:0digits$}"))
}

async fn create_rfi(_: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let New { project, request_type, subject, question, rest } = new;
    let kind = Kind::find(&mut change, &project, &request_type).await?;
    if !kind.is_active {
        return Err(Stop::Forward("a type that is retired, which Python says"));
    }
    let status = rest.status.unwrap_or_else(|| "draft".to_owned());
    let mut due = rest.response_due_date.flatten();
    if due.is_none() && status == "open" {
        due = Some(kind.due()?);
    }
    let location = rest.location_id.flatten();
    in_project(&mut change, &project, location.as_deref()).await?;
    let document = rest.document_id.flatten();
    let version = match rest.file_version_id.flatten() {
        Some(version) => Some(version),
        None => version(&mut change, document.as_deref()).await?,
    };
    let assigned = rest.assigned_to.flatten();
    let metadata = Value::Object(rest.metadata.unwrap_or_default());
    let number = number(&mut change, &project, &kind).await?;
    let rfi = new_id();
    sqlx::query(
        "INSERT INTO oe_rfi_rfi (id, created_at, updated_at, project_id, location_id, rfi_number, request_type, \
         subject, question, raised_by, assigned_to, status, ball_in_court, cost_impact, cost_impact_value, \
         schedule_impact, schedule_impact_days, date_required, response_due_date, linked_drawing_ids, attachments, \
         change_order_id, document_id, file_version_id, priority, discipline, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, $18::text::json, \
         '[]', $19, $20, $21, $22, $23, $8, $24::text::json FROM clock_timestamp() t",
    )
    .bind(&rfi)
    .bind(&project)
    .bind(location)
    .bind(&number)
    .bind(&request_type)
    .bind(&subject)
    .bind(&question)
    .bind(&user.id)
    .bind(&assigned)
    .bind(&status)
    .bind(rest.ball_in_court.flatten().or_else(|| assigned.clone()))
    .bind(rest.cost_impact.unwrap_or(false))
    .bind(rest.cost_impact_value.flatten())
    .bind(rest.schedule_impact.unwrap_or(false))
    .bind(rest.schedule_impact_days.flatten())
    .bind(rest.date_required.flatten())
    .bind(due)
    .bind(dumps(&json!(rest.linked_drawing_ids.unwrap_or_default())))
    .bind(rest.change_order_id.flatten())
    .bind(document)
    .bind(version)
    .bind(rest.priority.flatten())
    .bind(rest.discipline.flatten())
    .bind(dumps(&metadata))
    .execute(change.db())
    .await?;
    let row = read(&mut change, &rfi).await?;
    if status == "open" {
        kind.complete(&row)?;
    }
    let data = json!({"project_id": project, "rfi_id": rfi, "rfi_number": number});
    let mut events = vec![event("rfi.created", &rfi, data)];
    if let Some(to) = assigned.filter(|to| !to.is_empty()) {
        let data = json!({
            "project_id": project,
            "rfi_id": rfi,
            "rfi_number": number,
            "subject": subject,
            "assigned_to": to,
            "assigned_by": user.id,
        });
        events.push(event("rfi.assigned", &rfi, data));
    }
    let reply = Reply::json(&Request::new(row, OffsetDateTime::now_utc())?)?.created().ordered_as(&metadata)?;
    Ok(change.done(reply, History::Silent("Python writes no history for a new request"), Events::Send(events)))
}

/// Whether a request may go from one status to another by a change. Python words the refusals; an
/// answer has a route of its own.
fn may_move(row: &Row, to: &str, lead: bool) -> bool {
    match (row.status.as_str(), to) {
        ("draft", "open" | "void") | ("open", "void") => true,
        ("open" | "answered", "closed") => row.official_response.as_deref().is_some_and(|text| !text.is_empty()),
        ("answered", "open") => lead,
        (from, to) => from == to,
    }
}

/// The type of a request that is being opened, when its deadline or its fields depend on it.
async fn opening(change: &mut Change, old: &Row) -> Result<Option<Kind>, Stop> {
    if old.status != "draft" && has_deadline(old) {
        return Ok(None);
    }
    let code = if old.request_type.is_empty() { DEFAULT_TYPE } else { &old.request_type };
    Kind::find(change, &old.project_id, code).await.map(Some)
}

fn has_deadline(row: &Row) -> bool {
    row.response_due_date.as_deref().is_some_and(|due| !due.is_empty())
}

async fn update_rfi(ctx: Ctx, user: Principal, mut new: Patch, mut change: Change) -> Result<Written, Stop> {
    let rfi = ctx.id("rfi_id")?;
    let old = opened(&ctx, &user, &mut change, rfi).await?;
    if matches!(old.status.as_str(), "closed" | "void") {
        return Err(Stop::Forward("a request that is over, which Python says"));
    }
    in_project(&mut change, &old.project_id, new.location_id.as_ref().and_then(Option::as_deref)).await?;
    let lead = LEADS.contains(&user.role.to_lowercase().as_str());
    let before = old.assigned_to.clone().filter(|person| !person.is_empty()).map(guid).transpose()?;
    if new.assigned_to.as_ref().is_some_and(|to| *to != before) && !lead {
        return Err(Stop::Forward("somebody who may not hand a request on, which Python says"));
    }
    if new.status.as_deref().is_some_and(|to| !may_move(&old, to, lead)) {
        return Err(Stop::Forward("a status the request cannot take, which Python says"));
    }
    let kind = if new.status.as_deref() == Some("open") { opening(&mut change, &old).await? } else { None };
    if let Some(kind) = &kind
        && !has_deadline(&old)
        && new.response_due_date.as_ref().is_none_or(Option::is_none)
    {
        new.response_due_date = Some(Some(kind.due()?));
    }
    if new.ball_in_court.is_none() {
        new.ball_in_court.clone_from(&new.assigned_to);
    }
    let assigned = new.assigned_to.clone().flatten().filter(|to| Some(to) != before.as_ref());

    let mut update = Update::new("oe_rfi_rfi");
    macro_rules! put {
        ($($field:ident),+) => {$(
            if let Some(value) = new.$field {
                update.put(stringify!($field), value, "");
            }
        )+};
    }
    put!(subject, question, location_id, assigned_to, status, ball_in_court, cost_impact, cost_impact_value);
    put!(schedule_impact, schedule_impact_days, date_required, response_due_date, change_order_id, document_id);
    put!(file_version_id, priority, discipline);
    if let Some(ids) = new.linked_drawing_ids {
        update.put("linked_drawing_ids", dumps(&json!(ids)), "::text::json");
    }
    let metadata = new.metadata.map(|sent| merged(&old.metadata, sent)).transpose()?;
    if let Some(text) = &metadata {
        update.put("metadata", text.clone(), "::text::json");
    }
    let silent = History::Silent("Python writes no history for a changed request");
    if !update.changes() {
        let reply = Reply::json(&Request::new(old, OffsetDateTime::now_utc())?)?;
        return Ok(change.done(reply, silent, Events::Silent("nothing was sent")));
    }
    update.run(rfi, change.db()).await?;
    let row = read(&mut change, rfi).await?;
    if let Some(kind) = kind.filter(|_| old.status == "draft") {
        kind.complete(&row)?;
    }
    let mut events = vec![updated(rfi, &old)];
    if let Some(to) = assigned {
        let data = json!({
            "project_id": old.project_id,
            "rfi_id": rfi,
            "rfi_number": old.rfi_number,
            "subject": old.subject,
            "assigned_to": to,
        });
        events.push(event("rfi.assigned", rfi, data));
    }
    let reply = Reply::json(&Request::new(row, OffsetDateTime::now_utc())?)?;
    let reply = reply.ordered_as_sent(&[("metadata", metadata, "::json")])?;
    Ok(change.done(reply, silent, Events::Send(events)))
}

async fn delete_rfi(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let rfi = ctx.id("rfi_id")?;
    let row = opened(&ctx, &user, &mut change, rfi).await?;
    sqlx::query("DELETE FROM oe_rfi_rfi WHERE id = $1").bind(rfi).execute(change.db()).await?;
    let events = vec![event("rfi.deleted", rfi, json!({"project_id": row.project_id, "rfi_id": rfi}))];
    let silent = History::Silent("Python writes no history for a deleted request");
    Ok(change.done(Reply::nothing(), silent, Events::Send(events)))
}

async fn close_rfi(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let rfi = ctx.id("rfi_id")?;
    let old = opened(&ctx, &user, &mut change, rfi).await?;
    if !matches!(old.status.as_str(), "open" | "answered") || !may_move(&old, "closed", true) {
        return Err(Stop::Forward("a request that cannot be closed, which Python says"));
    }
    let mut update = Update::new("oe_rfi_rfi");
    update.put("status", "closed", "");
    update.put("ball_in_court", None::<String>, "");
    update.run(rfi, change.db()).await?;
    let row = read(&mut change, rfi).await?;

    let mut metadata = Map::new();
    metadata.insert("rfi_number".to_owned(), old.rfi_number.clone().into());
    let entry = Activity {
        entity_type: "rfi",
        entity_id: rfi.to_owned(),
        action: "status_changed",
        module: Some("rfi"),
        metadata,
    };
    let history = History::Moved { row: entry, from: old.status.clone(), to: "closed".to_owned() }
        .between(Some(json!({"status": old.status})), Some(json!({"status": "closed", "ball_in_court": null})))
        .because("RFI closed via close_rfi()")
        .under("project", &old.project_id);
    let data = json!({
        "project_id": old.project_id,
        "rfi_id": rfi,
        "rfi_number": old.rfi_number,
        "subject": old.subject,
        "closed_by": user.id,
    });
    let events = Events::Send(vec![event("rfi.closed", rfi, data)]);
    let reply = Reply::json(&Request::new(row, OffsetDateTime::now_utc())?)?;
    Ok(change.done(reply, history, events))
}

struct Route {
    route: Option<String>,
}

impl Input for Route {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { route: fields.get("route_id", id)?.optional() })
    }
}

async fn start_rfi_approval(ctx: Ctx, user: Principal, body: Route, mut change: Change) -> Result<Written, Stop> {
    if !ctx.holds(&user, "approval_routes.write")? {
        return Err(Stop::Forward("a second permission, which Python asks for"));
    }
    let rfi = ctx.id("rfi_id")?;
    let old = opened(&ctx, &user, &mut change, rfi).await?;
    if matches!(old.status.as_str(), "closed" | "void") {
        return Err(Stop::Forward("a request that is over, which Python says"));
    }
    let code = if old.request_type.is_empty() { DEFAULT_TYPE } else { &old.request_type };
    let route = match body.route {
        Some(route) => route,
        None => Kind::find(&mut change, &old.project_id, code)
            .await?
            .default_route_id
            .filter(|route| is_id(route))
            .ok_or(Stop::Forward("a type without a route, which Python says"))?,
    };
    let (started, history, begun) = approval::start(&mut change, &user, &route, "rfi", rfi).await?;
    let mut events = vec![begun];
    if old.status == "draft" {
        let kind = Kind::find(&mut change, &old.project_id, code).await?;
        let mut update = Update::new("oe_rfi_rfi");
        update.put("status", "open", "");
        if !has_deadline(&old) {
            update.put("response_due_date", kind.due()?, "");
        }
        update.run(rfi, change.db()).await?;
        kind.complete(&read(&mut change, rfi).await?)?;
        events.push(updated(rfi, &old));
    }
    let mut noted = Map::new();
    noted.insert("approval_instance_id".to_owned(), started.id.clone().into());
    let mut update = Update::new("oe_rfi_rfi");
    update.put("metadata", merged(&old.metadata, noted)?, "::text::json");
    update.run(rfi, change.db()).await?;
    let reply = Reply::json(&started)?.created();
    Ok(change.done(reply, history, Events::Send(events)))
}

#[cfg(test)]
mod tests {
    use super::{business_days, day, plain_number};
    use serde_json::json;
    use time::{Date, Month};

    #[test]
    fn weekends_do_not_count() {
        // `_add_business_days` for a Friday, a Saturday and a Wednesday.
        for (from, days, to) in
            [(2, 1, "2026-01-05"), (3, 14, "2026-01-22"), (7, 3, "2026-01-12"), (7, 0, "2026-01-07")]
        {
            let start = Date::from_calendar_date(2026, Month::January, from).unwrap();
            assert_eq!(business_days(start, days).as_deref(), Some(to), "{from} + {days}");
        }
    }

    #[test]
    fn amounts_decimal_would_spell_the_same() {
        for same in ["0", "1250.50", "-3", "0.0", "-0"] {
            assert!(plain_number(same), "{same}");
        }
        for other in ["", ".5", "5.", "007", "1e3", "+1", "1,5", "nan", "1_0", "\u{661}"] {
            assert!(!plain_number(other), "{other}");
        }
    }

    #[test]
    fn days_are_a_pattern_only() {
        assert_eq!(day(&json!(" 2026-02-30 ")).as_deref(), Some("2026-02-30"));
        assert!(day(&json!("2026-2-3")).is_none() && day(&json!("\u{661}026-02-03")).is_none());
    }
}
