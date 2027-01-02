//! Planning an inspection and changing one that is not completed. Python keeps no history of either.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{flag, id, list, one_of, record, stripped, text, whole},
    json::{dumps, merged},
    new_id, projects,
    stored::{Record, Stored, failed},
    text::{guid, py_strip},
    version,
};
use serde_json::{Map, Value, json};

use crate::{
    Inspection, OF_OP, ONE, named,
    rules::{RULES, Subject},
    write::failed_items,
};

const NULL: Stop = Stop::Forward("a null the column does not take");
const NO_HISTORY: History = History::Silent("inspections keep no history of their changes");
const KINDS: [&str; 11] = [
    "concrete_pour",
    "waterproofing",
    "mep",
    "fire_stopping",
    "handover",
    "general",
    "structural",
    "electrical",
    "plumbing",
    "fire_safety",
    "concrete",
];
const STATUSES: [&str; 5] = ["scheduled", "in_progress", "completed", "failed", "cancelled"];
const RESULTS: [&str; 3] = ["pass", "fail", "partial"];
const ANSWERS: [&str; 6] = ["yes_no", "pass_fail", "numeric", "text", "rating", ""];

fn refused(detail: String) -> Stop {
    Refusal::new(StatusCode::BAD_REQUEST, detail).into()
}

/// `^\d{4}-\d{2}-\d{2}$`, which also lets a day pass that is none.
fn date(value: &Value) -> Option<String> {
    let shape = |text: &String| {
        text.len() == 10
            && text.bytes().enumerate().all(|(at, b)| if at == 4 || at == 7 { b == b'-' } else { b.is_ascii_digit() })
    };
    stripped(10, 10)(value).filter(shape)
}

/// `client_op_id`: what a device calls its request, so that it can send it again.
fn op_id(value: &Value) -> Option<String> {
    let allowed = |b: u8| b.is_ascii_alphanumeric() || b"._:-".contains(&b);
    stripped(1, 64)(value).filter(|op| op.bytes().all(allowed))
}

/// An entry of the checklist with every field, in the order of `ChecklistEntry`.
fn entry(value: &Value) -> Option<Value> {
    let fields = Fields::of(value)?;
    let words = |name: &str, most: usize| Some(fields.get(name, text(0, most)).ok()?.optional());
    let question = fields.get("question", text(1, 500)).ok()?.required().ok()?;
    if py_strip(&question).is_empty() {
        return None;
    }
    Some(json!({
        "id": words("id", usize::MAX)?,
        "category": words("category", 100)?,
        "question": question,
        "response_type": fields.get("response_type", one_of(&ANSWERS)).ok()?.or("yes_no".to_owned()).ok()?,
        "response": words("response", 200)?,
        "notes": words("notes", 2000)?,
        "critical": fields.get("critical", flag).ok()?.or(false).ok()?,
    }))
}

fn entries(value: &Value) -> Option<Vec<Value>> {
    list(0, usize::MAX, entry)(value)
}

/// The entries of an edit, with the fields that were sent: Python stores no others.
fn sent(value: &Value) -> Option<Vec<Value>> {
    let mut read = entries(value)?;
    for (entry, sent) in read.iter_mut().zip(value.as_array()?) {
        entry.as_object_mut()?.retain(|name, _| sent.get(name).is_some());
    }
    Some(read)
}

fn records(entries: &[Value]) -> Vec<Record> {
    entries.iter().filter_map(Value::as_object).cloned().collect()
}

pub struct New {
    project: String,
    op: Option<String>,
    kind: String,
    title: String,
    description: Option<String>,
    location: Option<String>,
    wbs_id: Option<String>,
    inspector_id: Option<String>,
    inspection_date: Option<String>,
    status: String,
    result: Option<String>,
    checklist: Vec<Value>,
    metadata: Map<String, Value>,
    place: Option<String>,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let inspector_id = fields.get("inspector_id", stripped(0, 36))?.optional();
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            op: fields.get("client_op_id", op_id)?.optional(),
            kind: fields.get("inspection_type", one_of(&KINDS))?.required()?,
            title: fields.get("title", stripped(1, 500))?.required()?,
            description: fields.get("description", stripped(0, 5000))?.optional(),
            location: fields.get("location", stripped(0, 500))?.optional(),
            wbs_id: fields.get("wbs_id", stripped(0, 36))?.optional(),
            inspector_id: inspector_id.map(guid).transpose()?,
            inspection_date: fields.get("inspection_date", date)?.optional(),
            status: fields.get("status", one_of(&STATUSES))?.or("scheduled".to_owned())?,
            result: fields.get("result", one_of(&RESULTS))?.optional(),
            checklist: fields.get("checklist_data", entries)?.or(Vec::new())?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
            place: fields.get("location_id", id)?.optional(),
        })
    }
}

/// The highest number after the last dash, and one.
fn next_suffix(numbers: &[String]) -> Result<u64, Stop> {
    const ODD: Stop = Stop::Forward("an inspection number Python reads in its own way");
    let mut highest = 0u64;
    for number in numbers {
        let suffix = number.rsplit('-').next().unwrap_or_default();
        if suffix.chars().any(|c| !c.is_ascii() && c.is_numeric()) {
            return Err(ODD);
        }
        if !suffix.is_empty() && suffix.bytes().all(|b| b.is_ascii_digit()) {
            highest = highest.max(suffix.parse().map_err(|_| ODD)?);
        }
    }
    highest.checked_add(1).ok_or(ODD)
}

async fn place_exists(change: &mut Change, project: &str, place: Option<&str>) -> Result<(), Stop> {
    let Some(place) = place else { return Ok(()) };
    let query = "SELECT EXISTS (SELECT 1 FROM oe_locations_location WHERE id = $1 AND project_id = $2)";
    let there: bool = sqlx::query_scalar(query).bind(place).bind(project).fetch_one(change.db()).await?;
    if there { Ok(()) } else { Err(Stop::Forward("a place Python refuses")) }
}

async fn read(id: &str, change: &mut Change) -> Result<Inspection, Stop> {
    sqlx::query_as(ONE).bind(id).fetch_one(change.db()).await.map_err(failed)
}

/// Tells the inspector of the appointment. Without one nobody is told.
fn scheduled(row: &Inspection, user: &Principal) -> Option<Event> {
    let inspector = row.inspector_id.as_ref()?;
    let data = json!({
        "project_id": row.project_id,
        "inspection_id": row.id,
        "inspection_number": row.inspection_number,
        "title": row.title,
        "inspector_id": inspector,
        "inspection_date": row.inspection_date,
        "scheduled_by": user.id,
    });
    Some(event("inspection.scheduled", row, data))
}

fn event(name: &'static str, row: &Inspection, data: Value) -> Event {
    Event { name, source_module: "inspections", object: format!("inspection:{}", row.id.0), data }
}

fn told(events: Vec<Event>) -> Events {
    if events.is_empty() { Events::Silent("nobody has to hear of this change") } else { Events::Send(events) }
}

const INSERT: &str = "INSERT INTO oe_inspections_inspection (id, created_at, updated_at, project_id, inspection_number, \
     inspection_type, title, description, location, wbs_id, inspector_id, inspection_date, status, result, \
     checklist_data, created_by, metadata, version, location_id) \
     SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13::text::json, $14, \
     $15::text::json, 1, $16 FROM clock_timestamp() t ON CONFLICT (project_id, inspection_number) DO NOTHING";

pub async fn create(ctx: Ctx, user: Principal, mut new: New, mut change: Change) -> Result<Written, Stop> {
    if let Some(op) = &new.op {
        let mut earlier: Vec<Inspection> = sqlx::query_as(OF_OP)
            .bind(&new.project)
            .bind(dumps(&Value::from(op.as_str())))
            .fetch_all(change.db())
            .await
            .map_err(failed)?;
        if earlier.len() > 1 {
            return Err(Stop::Forward("two inspections of one request"));
        }
        if let Some(row) = earlier.pop() {
            let reply = Reply::json(&named(&ctx, vec![row]).await?[0])?;
            return Ok(change.done(reply, NO_HISTORY, Events::Silent("the inspection was there already")));
        }
    }
    let subject = Subject {
        id: String::new(),
        status: new.status.clone(),
        result: new.result.clone(),
        inspector_id: new.inspector_id.clone(),
        inspection_date: new.inspection_date.clone(),
        checklist: records(&new.checklist),
    };
    let warnings = RULES.gate_quality(&ctx, ("create", "inspection"), &subject, None)?;
    place_exists(&mut change, &new.project, new.place.as_deref()).await?;
    let id = new_id();
    let mut made = false;
    // Who loses the race for a number draws the next one.
    for _ in 0..5 {
        let numbers: Vec<String> =
            sqlx::query_scalar("SELECT inspection_number FROM oe_inspections_inspection WHERE project_id = $1")
                .bind(&new.project)
                .fetch_all(change.db())
                .await?;
        let done = sqlx::query(INSERT)
            .bind(&id)
            .bind(&new.project)
            .bind(format!("INS-{:03}", next_suffix(&numbers)?))
            .bind(&new.kind)
            .bind(&new.title)
            .bind(&new.description)
            .bind(&new.location)
            .bind(&new.wbs_id)
            .bind(&new.inspector_id)
            .bind(&new.inspection_date)
            .bind(&new.status)
            .bind(&new.result)
            .bind(dumps(&Value::Array(new.checklist.clone())))
            .bind(&user.id)
            .bind(dumps(&Value::Object(new.metadata.clone())))
            .bind(&new.place)
            .execute(change.db())
            .await?;
        if done.rows_affected() > 0 {
            made = true;
            break;
        }
    }
    if !made {
        return Err(Stop::Forward("five numbers that others took"));
    }
    // Python adds the name of the request in a write of its own.
    if let Some(op) = new.op {
        new.metadata.insert("client_op_id".to_owned(), op.into());
        let mut stamp = Update::new("oe_inspections_inspection");
        stamp.put("metadata", dumps(&Value::Object(new.metadata.clone())), "::text::json");
        stamp.run(&id, change.db()).await?;
    }
    let mut row = read(&id, &mut change).await?;
    // Python answers with what was sent, in its order.
    row.checklist_data = Stored(records(&new.checklist));
    row.metadata = Stored(new.metadata);
    row.validation_warnings = warnings;
    let events = if row.status == "scheduled" { scheduled(&row, &user).into_iter().collect() } else { Vec::new() };
    let reply = Reply::json(&named(&ctx, vec![row]).await?[0])?.created();
    Ok(change.done(reply, NO_HISTORY, told(events)))
}

/// The texts of `InspectionUpdate` with a column of their own: name, most.
const TEXTS: [(&str, usize); 4] = [("description", 5000), ("location", 500), ("wbs_id", 36), ("inspector_id", 36)];

pub struct Edit {
    version: Option<i64>,
    /// The columns that take a NULL.
    texts: Vec<(&'static str, Option<String>)>,
    /// Those that do not.
    words: Vec<(&'static str, String)>,
    checklist: Option<Vec<Value>>,
    metadata: Option<Map<String, Value>>,
}

fn unless_null<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    sent.map(|sent| sent.ok_or(NULL)).transpose()
}

impl Input for Edit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut texts = Vec::new();
        for (name, most) in TEXTS {
            if let Some(value) = fields.get(name, stripped(0, most))?.sent() {
                texts.push((name, value));
            }
        }
        for (name, value) in [
            ("inspection_date", fields.get("inspection_date", date)?.sent()),
            ("result", fields.get("result", one_of(&RESULTS))?.sent()),
            ("location_id", fields.get("location_id", id)?.sent()),
        ] {
            texts.extend(value.map(|value| (name, value)));
        }
        let mut words = Vec::new();
        for (name, value) in [
            ("inspection_type", fields.get("inspection_type", one_of(&KINDS))?.sent()),
            ("title", fields.get("title", stripped(1, 500))?.sent()),
            ("status", fields.get("status", one_of(&STATUSES))?.sent()),
        ] {
            words.extend(unless_null(value)?.map(|value| (name, value)));
        }
        Ok(Self {
            version: fields.get("version", whole(1, i64::MAX))?.optional(),
            texts,
            words,
            checklist: unless_null(fields.get("checklist_data", sent)?.sent())?,
            metadata: unless_null(fields.get("metadata", record)?.sent())?,
        })
    }
}

impl Edit {
    fn text(&self, name: &str) -> Option<&Option<String>> {
        self.texts.iter().find(|(sent, _)| *sent == name).map(|(_, value)| value)
    }

    fn status(&self) -> Option<&str> {
        self.words.iter().find(|(name, _)| *name == "status").map(|(_, value)| value.as_str())
    }

    fn is_empty(&self) -> bool {
        self.texts.is_empty() && self.words.is_empty() && self.checklist.is_none() && self.metadata.is_none()
    }

    /// The record as the rules will see it.
    fn over(&self, mut one: Subject) -> Subject {
        for (name, old) in [
            ("result", &mut one.result),
            ("inspector_id", &mut one.inspector_id),
            ("inspection_date", &mut one.inspection_date),
        ] {
            if let Some(new) = self.text(name) {
                old.clone_from(new);
            }
        }
        if let Some(status) = self.status() {
            status.clone_into(&mut one.status);
        }
        if let Some(checklist) = &self.checklist {
            one.checklist = records(checklist);
        }
        one
    }
}

/// The states an inspection may take next, in the order of the alphabet.
fn moves(from: &str) -> &'static [&'static str] {
    match from {
        "scheduled" => &["cancelled", "in_progress"],
        "in_progress" => &["cancelled", "completed", "failed"],
        "failed" | "cancelled" => &["scheduled"],
        _ => &[],
    }
}

fn may_become(from: &str, to: &str) -> Result<(), Stop> {
    let allowed = moves(from);
    if !allowed.contains(&to) {
        let names = if allowed.is_empty() { "none".to_owned() } else { allowed.join(", ") };
        return Err(refused(format!(
            "Cannot transition inspection from '{from}' to '{to}'. Allowed transitions: {names}"
        )));
    }
    if to == "completed" {
        let detail = "Complete an inspection with its result (pass, fail or partial), not by editing the status.";
        return Err(refused(detail.to_owned()));
    }
    Ok(())
}

fn subject(row: &Inspection) -> Subject {
    Subject {
        id: row.id.0.clone(),
        status: row.status.clone(),
        result: row.result.clone(),
        inspector_id: row.inspector_id.clone(),
        inspection_date: row.inspection_date.clone(),
        checklist: row.checklist_data.0.clone(),
    }
}

pub async fn update(ctx: Ctx, user: Principal, new: Edit, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("inspection_id")?;
    let found: Option<(String, i32)> =
        sqlx::query_as("SELECT project_id, version FROM oe_inspections_inspection WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, counted) = found.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Inspection not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let row = read(id, &mut change).await?;
    let row = named(&ctx, vec![row]).await?.remove(0);
    version::check(counted, new.version, &row)?;
    if row.status == "completed" {
        return Err(refused("Cannot edit an inspection with status 'completed'".to_owned()));
    }
    let place = new.text("location_id").and_then(Option::as_deref);
    place_exists(&mut change, &project, place).await?;
    if let Some(status) = new.status().filter(|status| *status != row.status) {
        may_become(&row.status, status)?;
    }

    let mut warnings = Vec::new();
    let mut set = Update::new("oe_inspections_inspection");
    if !new.is_empty() {
        let before = subject(&row);
        let after = new.over(before.clone());
        warnings = RULES.gate_quality(&ctx, ("update", "inspection"), &after, Some(&before))?;
        for &(name, ref value) in &new.texts {
            set.put(name, value.clone(), "");
        }
        for &(name, ref value) in &new.words {
            set.put(name, value.clone(), "");
        }
        if let Some(checklist) = &new.checklist {
            set.put("checklist_data", dumps(&Value::Array(checklist.clone())), "::text::json");
        }
        if let Some(sent) = new.metadata.clone() {
            let stored = dumps(&Value::Object(row.metadata.0.clone()));
            set.put("metadata", merged(&stored, sent)?, "::text::json");
        }
    }
    set.run(id, change.db()).await?;
    // Python counts the version up in a write of its own, for a change without a field too.
    let mut count = Update::new("oe_inspections_inspection");
    count.put("version", version::next(counted), "");
    count.run(id, change.db()).await?;

    let now = read(id, &mut change).await?;
    let mut now = named(&ctx, vec![now]).await?;
    let mut events = Vec::new();
    let appointment = |row: &Inspection| (row.status.clone(), row.inspector_id.clone(), row.inspection_date.clone());
    if now[0].status == "scheduled" && appointment(&now[0]) != appointment(&row) {
        events.extend(scheduled(&now[0], &user));
    }
    if now[0].status == "failed" && row.status != "failed" {
        let data = json!({
            "project_id": project, "inspection_id": id, "inspection_number": now[0].inspection_number,
            "result": "fail", "failed_items": failed_items(&now[0]),
        });
        events.push(event("inspection.completed.failed", &now[0], data));
    }
    now[0].validation_warnings = warnings;
    let reply = Reply::json(&now[0])?;
    Ok(change.done(reply, NO_HISTORY, told(events)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_checklist_entry_gets_every_field() {
        let sent = json!({"question": " Ü? ", "critical": true, "passed": 1});
        assert_eq!(
            entry(&sent).unwrap().to_string(),
            r#"{"id":null,"category":null,"question":" Ü? ","response_type":"yes_no","response":null,"notes":null,"critical":true}"#
        );
        for other in [
            json!({}),
            json!({"question": " "}),
            json!({"question": "x", "response_type": "photo"}),
            json!({"question": "x", "critical": null}),
            json!("x"),
        ] {
            assert!(entry(&other).is_none(), "{other}");
        }
    }

    #[test]
    fn numbers_continue_after_the_highest() {
        let taken = ["INS-002", "B-10", "old", "INS-x"].map(str::to_owned);
        assert_eq!(next_suffix(&taken).unwrap(), 11);
        assert_eq!(next_suffix(&[]).unwrap(), 1);
    }

    #[test]
    fn states() {
        assert!(may_become("failed", "scheduled").is_ok());
        for (from, to) in [("scheduled", "failed"), ("in_progress", "completed"), ("odd", "scheduled")] {
            assert!(may_become(from, to).is_err(), "{from} {to}");
        }
    }
}
