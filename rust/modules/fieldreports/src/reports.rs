//! A report is written, gets documents, is submitted and approved, with the rules of the module.
//! Where a report has coordinates Python asks for the weather, and keeps the request.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Entry, Event, Events, Fields, Finding, History, Input, Module, Principal, Refusal,
    Reply, Rule, State, Stop, Update, Written,
    body::{day, id, list, one_of, record, stripped, text, whole},
    json::dumps,
    new_id,
    num::Num,
    records::{Kind, missing},
    stored::{Record, failed},
    text::py_strip,
};
use serde_json::{Value, json};
use sqlx::PgConnection;
use time::{Date, OffsetDateTime};

use crate::{
    ONE, Report as Shown,
    logs::{Machines, Workers, machines, workers},
    rules::{Left, Line, RULES, Report, Subject, float},
    write::{REPORT_TYPES, done, report},
};

pub(crate) const TABLE: &str = "oe_fieldreports_report";
pub(crate) const GATE: &str = "field report";
pub(crate) const WEATHER: [&str; 9] =
    ["clear", "partly_cloudy", "cloudy", "overcast", "rain", "snow", "fog", "hazy", "storm"];

pub(crate) fn declare(module: Module, change: Access) -> Module {
    let create = Access::ProjectInBody { permission: Some("fieldreports.create"), rule: Rule::Shared };
    let approve = Access::NoProject {
        permission: Some("fieldreports.approve"),
        reason: "the handler checks the project of the row",
    };
    module
        .write_body("create_report", Method::POST, "/api/v1/fieldreports/reports/", create, State::On, create_report)
        .write_body(
            "link_documents",
            Method::POST,
            "/api/v1/fieldreports/reports/{report_id}/link-documents/",
            change,
            State::On,
            link_documents,
        )
        // Both tell the schedule, the costs and the payroll, and wait for the proof of the way events take.
        .write(
            "submit_report",
            Method::POST,
            "/api/v1/fieldreports/reports/{report_id}/submit/",
            change,
            State::Off,
            submit_report,
        )
        .write(
            "approve_report",
            Method::POST,
            "/api/v1/fieldreports/reports/{report_id}/approve/",
            approve,
            State::Off,
            approve_report,
        )
}

struct New {
    project: String,
    date: Date,
    report_type: String,
    weather: String,
    temperature: Option<f64>,
    wind: Option<String>,
    precipitation: Option<String>,
    humidity: Option<i32>,
    workforce: Vec<Value>,
    equipment: Vec<String>,
    work: String,
    delays: Option<String>,
    delay_hours: f64,
    visitors: Option<String>,
    deliveries: Option<String>,
    incidents: Option<String>,
    materials: Vec<String>,
    photos: Vec<String>,
    notes: Option<String>,
    signature_by: Option<String>,
    signature: Option<String>,
    metadata: Record,
}

/// `float` with `ge` and `le`
pub(crate) fn between(least: f64, most: f64) -> impl Fn(&Value) -> Option<f64> {
    move |value| value.as_f64().filter(|number| (least..=most).contains(number))
}

/// `WorkforceEntry`, as it is stored.
pub(crate) fn entry(value: &Value) -> Option<Value> {
    let trade = text(1, 100)(value.get("trade")?)?;
    let count = whole(0, i32::MAX.into())(value.get("count")?)?;
    let hours = between(0.0, 1e6)(value.get("hours")?)?;
    Some(json!({"trade": trade, "count": count, "hours": hours}))
}

/// `_check_signature_data`
pub(crate) fn signature(value: &Value) -> Option<String> {
    let text = stripped(0, 2 * 1024 * 1024)(value)?;
    let head: String = text.chars().take(64).collect::<String>().to_lowercase();
    let kinds = ["png", "jpeg", "jpg", "webp", "svg+xml"];
    let image = |head: &str| kinds.iter().any(|kind| head.starts_with(kind));
    let fits = text.starts_with("data:image/") && head.strip_prefix("data:image/").is_some_and(image);
    (text.is_empty() || fits).then_some(text)
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let degrees = |most: f64| move |value: &Value| between(-most, most)(value);
        let at = [fields.get("lat", degrees(90.0))?.optional(), fields.get("lon", degrees(180.0))?.optional()];
        if at.iter().any(Option::is_some) {
            return Err(Stop::Forward("coordinates to ask the weather for"));
        }
        let text = |name, most| Ok::<_, Stop>(fields.get(name, stripped(0, most))?.optional());
        let texts = |name| fields.get(name, list(0, 1000, stripped(0, usize::MAX)))?.or(Vec::new());
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            date: fields.get("report_date", day)?.required()?,
            report_type: fields.get("report_type", one_of(&REPORT_TYPES))?.or("daily".into())?,
            weather: fields.get("weather_condition", one_of(&WEATHER))?.or("clear".into())?,
            temperature: fields.get("temperature_c", between(-100.0, 100.0))?.optional(),
            wind: text("wind_speed", 50)?,
            precipitation: text("precipitation", 100)?,
            humidity: fields.get("humidity", whole(0, 100))?.optional().and_then(|share| i32::try_from(share).ok()),
            workforce: fields.get("workforce", list(0, 1000, entry))?.or(Vec::new())?,
            equipment: texts("equipment_on_site")?,
            work: fields.get("work_performed", stripped(0, 10_000))?.or(String::new())?,
            delays: text("delays", 5000)?,
            delay_hours: fields.get("delay_hours", between(0.0, 1e4))?.or(0.0)?,
            visitors: text("visitors", 2000)?,
            deliveries: text("deliveries", 5000)?,
            incidents: text("safety_incidents", 5000)?,
            materials: texts("materials_used")?,
            photos: texts("photos")?,
            notes: text("notes", 5000)?,
            signature_by: text("signature_by", 255)?,
            signature: fields.get("signature_data", signature)?.optional(),
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        })
    }
}

/// Whether the address of a project may say where it lies, `_project_coords`.
fn on_the_map(address: &Value) -> bool {
    ["lat", "latitude", "lon", "lng", "longitude", "coordinates"].iter().any(|name| !address[*name].is_null())
}

pub(crate) async fn shown(id: &str, warnings: Vec<Finding>, db: &mut PgConnection) -> Result<Shown, Stop> {
    let mut row: Shown = sqlx::query_as(ONE).bind(id).fetch_one(db).await.map_err(failed)?;
    row.validation_warnings = warnings;
    Ok(row)
}

/// The free lines of the crew in a report, for the rules.
fn planned(workforce: &[Value]) -> Result<Vec<Line>, Stop> {
    let mut lines = Vec::new();
    for entry in workforce.iter().filter_map(Value::as_object) {
        let hours = match entry.get("hours") {
            None | Some(Value::Null) => None,
            Some(Value::Number(hours)) if hours.is_f64() => hours.as_f64().map(Num::of_float).transpose()?,
            Some(Value::Number(hours)) => Num::read(&hours.to_string())?,
            Some(Value::String(hours)) => Num::read(hours)?,
            Some(_) => return Err(Stop::Forward("hours that are no number")),
        };
        let item = match entry.get("trade") {
            None | Some(Value::Null) => String::new(),
            Some(Value::String(trade)) => trade.clone(),
            Some(_) => return Err(Stop::Forward("a trade that is no text")),
        };
        lines.extend(hours.map(|hours| Line::Planned { item, hours }));
    }
    Ok(lines)
}

pub(crate) fn array(values: &[String]) -> String {
    dumps(&json!(values))
}

async fn create_report(ctx: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let address: Option<Option<String>> =
        sqlx::query_scalar("SELECT address::text FROM oe_projects_project WHERE id = $1")
            .bind(&new.project)
            .fetch_optional(change.db())
            .await?;
    let address = address.flatten().map_or(Ok(Value::Null), |text| serde_json::from_str(&text));
    if address.map_or(true, |address| on_the_map(&address)) {
        return Err(Stop::Forward("a project whose weather Python asks for"));
    }
    let subject = Subject {
        report: Report {
            id: String::new(),
            draft: true,
            left: None,
            date: new.date,
            delays: new.delays.clone(),
            delay_hours: new.delay_hours,
            today: OffsetDateTime::now_utc().date(),
        },
        lines: planned(&new.workforce)?,
    };
    let warnings = RULES.gate_quality(&ctx, ("create", GATE), &subject, None)?;
    let id = new_id();
    // SQLAlchemy writes the weather nobody asked for as a JSON null, and leaves the two old logs out.
    sqlx::query(
        "INSERT INTO oe_fieldreports_report (id, created_at, updated_at, project_id, report_date, report_type, \
         weather_condition, temperature_c, wind_speed, precipitation, humidity, workforce, equipment_on_site, \
         work_performed, delays, delay_hours, visitors, deliveries, safety_incidents, materials_used, photos, notes, \
         weather_data, signature_by, signature_data, status, document_ids, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10::text::json, $11::text::json, $12, $13, $14, $15, $16, \
         $17, $18::text::json, $19::text::json, $20, 'null'::json, $21, $22, 'draft', '[]'::json, $23, \
         $24::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(new.project)
    .bind(new.date)
    .bind(new.report_type)
    .bind(new.weather)
    .bind(new.temperature)
    .bind(new.wind)
    .bind(new.precipitation)
    .bind(new.humidity)
    .bind(dumps(&Value::Array(new.workforce)))
    .bind(array(&new.equipment))
    .bind(new.work)
    .bind(new.delays)
    .bind(new.delay_hours)
    .bind(new.visitors)
    .bind(new.deliveries)
    .bind(new.incidents)
    .bind(array(&new.materials))
    .bind(array(&new.photos))
    .bind(new.notes)
    .bind(new.signature_by)
    .bind(new.signature)
    .bind(&user.id)
    .bind(dumps(&Value::Object(new.metadata)))
    .execute(change.db())
    .await?;
    let reply = Reply::json(&shown(&id, warnings, change.db()).await?)?.created();
    Ok(done(change, reply))
}

struct Documents(Vec<String>);

impl Input for Documents {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let texts = list(1, usize::MAX, stripped(0, usize::MAX));
        Ok(Self(fields.get("document_ids", texts)?.required()?))
    }
}

/// `list(dict.fromkeys(...))`
fn merged(old: Vec<String>, new: Vec<String>) -> Vec<String> {
    let mut all: Vec<String> = Vec::new();
    for id in old.into_iter().chain(new) {
        if !all.contains(&id) {
            all.push(id);
        }
    }
    all
}

async fn link_documents(
    ctx: Ctx,
    user: Principal,
    Documents(new): Documents,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("report_id")?;
    let status = report(&ctx, &user, &mut change, id).await?;
    if status != "draft" {
        return Err(refused("link documents to a report", &status, "- only draft reports are editable"));
    }
    let old = shown(id, Vec::new(), change.db()).await?;
    let named: Vec<&str> = new.iter().map(String::as_str).collect();
    let unknown = missing(change.db(), &old.project_id.0, Kind::Document, &named).await?;
    // Texts that are no ids at all are kept, as long as there is no id among them.
    if !unknown.is_empty() && named.iter().any(|id| oe_core::text::is_id(id)) {
        return Err(Stop::Forward("documents of another project"));
    }
    let mut update = Update::new(TABLE);
    update.put("document_ids", array(&merged(old.document_ids.0, new)), "::text::json");
    update.run(id, change.db()).await?;
    let reply = Reply::json(&shown(id, Vec::new(), change.db()).await?)?;
    Ok(done(change, reply))
}

pub(crate) fn refused(what: &str, status: &str, rest: &str) -> Stop {
    Refusal::new(StatusCode::BAD_REQUEST, format!("Cannot {what} with status '{status}' {rest}")).into()
}

/// A report with the lines of its logs, as it is stored and locked.
pub(crate) struct Opened {
    pub(crate) row: Shown,
    crew: Vec<Workers>,
    kit: Vec<Machines>,
}

impl Opened {
    pub(crate) async fn read(id: &str, db: &mut PgConnection) -> Result<Self, Stop> {
        Ok(Self {
            row: shown(id, Vec::new(), db).await?,
            crew: sqlx::query_as(workers!("field_report_id = $1"))
                .bind(id)
                .fetch_all(&mut *db)
                .await
                .map_err(failed)?,
            kit: sqlx::query_as(machines!("field_report_id = $1")).bind(id).fetch_all(db).await.map_err(failed)?,
        })
    }

    fn free(&self) -> Vec<Value> {
        self.row.workforce.0.iter().cloned().map(Value::Object).collect()
    }

    /// The report as the rules see it, once it has the status.
    pub(crate) fn subject(&self, status: &str) -> Result<Subject, Stop> {
        let draft = status == "draft";
        let row = &self.row;
        let said = |text: Option<&String>| text.is_some_and(|text| !py_strip(text).is_empty());
        let silent = !said(Some(&row.work_performed))
            && !said(row.delays.as_ref())
            && !said(row.notes.as_ref())
            && row.workforce.0.is_empty()
            && self.crew.is_empty();
        let mut lines = planned(&self.free())?;
        lines.extend(self.crew.iter().map(|line| Line::Crew {
            id: line.id.0.clone(),
            item: line.worker_type.clone(),
            count: line.headcount,
            regular: line.hours_worked.clone(),
            overtime: line.overtime_hours.clone(),
        }));
        lines.extend(self.kit.iter().map(|line| Line::Machine {
            id: line.id.0.clone(),
            item: line.equipment_description.clone(),
            hours: [line.hours_operational.clone(), line.hours_standby.clone(), line.hours_breakdown.clone()],
        }));
        Ok(Subject {
            report: Report {
                id: row.id.0.clone(),
                draft,
                left: (!draft).then(|| Left { state: status.to_owned(), silent }),
                date: oe_core::text::day(&row.report_date).ok_or(Stop::Forward("a day out of the ordinary"))?,
                delays: row.delays.clone(),
                delay_hours: row.delay_hours.0,
                today: OffsetDateTime::now_utc().date(),
            },
            lines,
        })
    }
}

/// `str(value)` of a value in a stored record.
fn told(value: &Value) -> Result<String, Stop> {
    match value {
        Value::String(text) => Ok(text.clone()),
        Value::Number(_) => Ok(dumps(value)),
        _ => Err(Stop::Forward("a value Python writes as text")),
    }
}

/// `_to_float`: what is no number, or less than nothing, counts as zero.
fn hours(value: Option<&Value>) -> Result<f64, Stop> {
    let number = match value {
        Some(Value::Number(number)) => number.as_f64().unwrap_or(0.0),
        Some(Value::String(text)) => float(text)?,
        _ => 0.0,
    };
    Ok(if number >= 0.0 { number } else { 0.0 })
}

/// `round(hours, 4)`
fn rounded(hours: f64) -> Result<f64, Stop> {
    // Python rounds the exact value of the float, and so does the formatter.
    format!("{hours:.4}").parse().map_err(|_| Stop::Forward("hours out of the ordinary"))
}

/// What the costs and the payroll need of a line, added where it is known.
fn priced(row: &mut Record, of: &Record) -> Result<(), Stop> {
    for name in ["resource_id", "cost_rate", "currency"] {
        let known = |value: &&Value| if name == "cost_rate" { !value.is_null() } else { oe_core::json::truthy(value) };
        if let Some(value) = of.get(name).filter(known) {
            row.insert(name.into(), told(value)?.into());
        }
    }
    Ok(())
}

/// `_collect_labour_rows`: the lines of the log, or the free ones where there are none.
fn labour(report: &Opened) -> Result<Vec<Value>, Stop> {
    let fields = |row: Value| match row {
        Value::Object(fields) => fields,
        _ => Record::new(),
    };
    let mut rows = Vec::new();
    for line in &report.crew {
        let text = |text: &str| hours(Some(&text.into()));
        let overtime = text(&line.overtime_hours)?;
        let mut row = fields(json!({
            "worker_type": line.worker_type,
            "company": line.company,
            "headcount": line.headcount,
            "hours": rounded(text(&line.hours_worked)? + overtime)?,
            "overtime_hours": rounded(overtime)?,
            "wbs_id": line.wbs_id,
            "cost_category": line.cost_category,
        }));
        priced(&mut row, &line.metadata_.0)?;
        rows.push(Value::Object(row));
    }
    if !rows.is_empty() {
        return Ok(rows);
    }
    for entry in &report.row.workforce.0 {
        let (count, each) = (hours(entry.get("count"))?, hours(entry.get("hours"))?);
        let trade = ["trade", "worker_type"]
            .iter()
            .filter_map(|name| entry.get(*name))
            .find(|name| oe_core::json::truthy(name));
        if count.fract() != 0.0 || count > 1e15 {
            return Err(Stop::Forward("a count that is not whole"));
        }
        #[expect(clippy::cast_possible_truncation, reason = "whole and small, as checked above")]
        let heads = count as i64;
        let mut row = fields(json!({
            "worker_type": trade.map_or(Ok("labour".into()), told)?,
            "company": entry.get("company"),
            "headcount": heads,
            "hours": rounded(if count == 0.0 { each } else { count * each })?,
            "overtime_hours": 0.0,
            "wbs_id": entry.get("wbs_id"),
            "cost_category": entry.get("cost_category"),
        }));
        priced(&mut row, entry)?;
        rows.push(Value::Object(row));
    }
    Ok(rows)
}

fn event(name: &'static str, report: &Opened, data: Value) -> Event {
    Event { name, source_module: "oe_fieldreports", object: format!("field_report:{}", report.row.id.0), data }
}

/// `_publish_labour`
fn labour_logged(report: &Opened, status: &str, actor: Option<&str>) -> Result<Option<Event>, Stop> {
    let rows = labour(report)?;
    let data = json!({
        "report_id": report.row.id.0,
        "project_id": report.row.project_id.0,
        "report_date": report.row.report_date,
        "status": status,
        "rows": rows,
        "actor_id": actor,
        "source_module": "fieldreports",
    });
    Ok((!rows.is_empty()).then(|| event("fieldreports.labour.logged", report, data)))
}

async fn submit_report(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("report_id")?;
    let status = report(&ctx, &user, &mut change, id).await?;
    if status != "draft" {
        return Err(refused("submit report", &status, "- must be draft"));
    }
    let old = Opened::read(id, change.db()).await?;
    let warnings = RULES.gate_quality(&ctx, ("submit", GATE), &old.subject("submitted")?, None)?;
    let mut update = Update::new(TABLE);
    update.put("status", "submitted", "");
    update.run(id, change.db()).await?;

    let row = &old.row;
    let progress = row.metadata.0.get("schedule_progress").filter(|progress| progress.is_array());
    let submitted = json!({
        "report_id": id,
        "project_id": row.project_id.0,
        "report_date": row.report_date,
        "schedule_progress": progress.cloned().unwrap_or_else(|| json!([])),
        "submitted_by": row.created_by.as_ref().map(|id| &id.0),
        "delay_hours": row.delay_hours.0,
        "weather_condition": row.weather_condition,
        "has_safety_incident": row.safety_incidents.as_deref().is_some_and(|text| !py_strip(text).is_empty()),
    });
    let mut events = vec![event("fieldreports.report.submitted", &old, submitted)];
    events.extend(labour_logged(&old, "submitted", None)?);
    let reply = Reply::json(&shown(id, warnings, change.db()).await?)?;
    Ok(change.done(reply, History::Silent("Python keeps none before the approval"), Events::Send(events)))
}

async fn approve_report(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("report_id")?;
    let status = report(&ctx, &user, &mut change, id).await?;
    if status != "submitted" {
        return Err(refused("approve report", &status, "- must be submitted"));
    }
    let old = Opened::read(id, change.db()).await?;
    let stored = old.subject(&status)?;
    let warnings = RULES.gate_quality(&ctx, ("approve", GATE), &old.subject("approved")?, Some(&stored))?;
    let now = change.now().await?;
    let mut update = Update::new(TABLE);
    update.put("status", "approved", "");
    update.put("approved_by", user.id.clone(), "");
    update.put("approved_at", now, "::text::timestamptz");
    update.run(id, change.db()).await?;

    let row = Activity {
        entity_type: "field_report",
        entity_id: id.to_owned(),
        action: "status_changed",
        module: Some("fieldreports"),
        metadata: Record::new(),
    };
    let history = History::Full(Box::new(Entry {
        before: Some(json!({"status": status})),
        after: Some(json!({"status": "approved"})),
        from: Some(status),
        to: Some("approved".into()),
        reason: Some("Field report approved".into()),
        parent: Some(("project", old.row.project_id.0.clone())),
        ..Entry::of(row)
    }));
    let events = match labour_logged(&old, "approved", Some(&user.id))? {
        Some(event) => Events::Send(vec![event]),
        None => Events::Silent("nobody worked that day"),
    };
    let reply = Reply::json(&shown(id, warnings, change.db()).await?)?;
    Ok(change.done(reply, history, events))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_crew_is_read_as_it_is_stored() {
        let sent = json!({"trade": " mason ", "count": 2, "hours": 8, "other": 1});
        assert_eq!(dumps(&entry(&sent).unwrap()), r#"{"trade": " mason ", "count": 2, "hours": 8.0}"#);
        for bad in [
            json!({"trade": "", "count": 2, "hours": 8}),
            json!({"trade": "m", "count": -1, "hours": 8}),
            json!({"trade": "m", "count": 1, "hours": -0.5}),
            json!({"trade": "m", "count": 1}),
            json!("m"),
        ] {
            assert!(entry(&bad).is_none(), "{bad}");
        }
    }

    #[test]
    fn a_signature_is_an_image() {
        for good in ["", "data:image/png;base64,AA==", "data:image/SVG+xml,x"] {
            assert_eq!(signature(&good.into()).unwrap(), good);
        }
        for bad in ["x", "data:image/gif;base64,AA==", "DATA:image/png,", "data:text/html,x"] {
            assert!(signature(&bad.into()).is_none(), "{bad}");
        }
    }

    #[test]
    fn an_address_may_have_coordinates() {
        assert!(on_the_map(&json!({"lat": 1})) && on_the_map(&json!({"coordinates": {}})));
        assert!(!on_the_map(&json!({"city": "Ulm", "lng": null})) && !on_the_map(&Value::Null));
    }

    #[test]
    fn hours_that_are_none_count_as_zero() {
        let read = |value: Value| hours(Some(&value)).unwrap();
        assert_eq!([read(json!("7.5")), read(json!(3)), read(json!(-2)), read(json!("x"))], [7.5, 3.0, 0.0, 0.0]);
        assert_eq!([read(json!(true)), read(json!([1])), hours(None).unwrap()], [0.0; 3]);
        assert_eq!([rounded(2.00005).unwrap(), rounded(0.3).unwrap()], [2.0, 0.3]);
    }

    #[test]
    fn a_document_is_linked_once() {
        let texts = |texts: &[&str]| texts.iter().map(|text| (*text).to_owned()).collect::<Vec<_>>();
        assert_eq!(merged(texts(&["a", "b"]), texts(&["b", "c", "c"])), texts(&["a", "b", "c"]));
    }
}
