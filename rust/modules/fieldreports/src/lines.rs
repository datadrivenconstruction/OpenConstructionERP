//! Lines are added to the two logs of a report and changed, with the rules of the module.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{id, record, stripped, whole},
    json::dumps,
    new_id,
    stored::{Fraction, failed},
};
use serde_json::Value;
use time::{Date, OffsetDateTime};

use crate::{
    logs::{Machines, Workers, machines, workers},
    rules::{Line, RULES, Report, Subject},
    write::{done, missing, report},
};

const GATE: &str = "field report";

pub(crate) fn declare(module: Module, change: Access) -> Module {
    module
        .write_body(
            "create_workforce_log",
            Method::POST,
            "/api/v1/fieldreports/reports/{report_id}/workforce/",
            change,
            State::On,
            create_workforce,
        )
        .write_body(
            "update_workforce_log",
            Method::PATCH,
            "/api/v1/fieldreports/workforce/{entry_id}",
            change,
            State::On,
            update_workforce,
        )
        .write_body(
            "create_equipment_log",
            Method::POST,
            "/api/v1/fieldreports/reports/{report_id}/equipment/",
            change,
            State::On,
            create_equipment,
        )
        .write_body(
            "update_equipment_log",
            Method::PATCH,
            "/api/v1/fieldreports/equipment/{entry_id}",
            change,
            State::On,
            update_equipment,
        )
}

type Sent<T> = Option<Option<T>>;

/// The value for a column that takes no null. Python fails on one, so the request is left to it.
fn given<T>(sent: Sent<T>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(Stop::Forward("a null for a column that takes none")),
        sent => Ok(sent.flatten()),
    }
}

struct CrewPatch {
    worker_type: Option<String>,
    company: Sent<String>,
    headcount: Option<i32>,
    hours_worked: Option<String>,
    overtime_hours: Option<String>,
    wbs_id: Sent<String>,
    cost_category: Sent<String>,
    metadata: Option<String>,
}

fn count(value: &Value) -> Option<i32> {
    whole(0, i32::MAX.into())(value).and_then(|count| i32::try_from(count).ok())
}

/// The answer with the fields of their own in the order they were sent.
fn as_sent(reply: Reply, sent: Option<&String>) -> Result<Reply, Stop> {
    let Some(sent) = sent else { return Ok(reply) };
    let sent: Value = serde_json::from_str(sent).map_err(|_| Stop::Forward("fields that cannot be read back"))?;
    reply.ordered_as(&sent)
}

fn fields_of(fields: &Fields) -> Result<Option<String>, Stop> {
    Ok(given(fields.get("metadata", record)?.sent())?.map(|fields| dumps(&Value::Object(fields))))
}

impl Input for CrewPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            worker_type: given(fields.get("worker_type", stripped(1, 100))?.sent())?,
            company: fields.get("company", stripped(0, 255))?.sent(),
            headcount: given(fields.get("headcount", count)?.sent())?,
            hours_worked: given(fields.get("hours_worked", stripped(0, 10))?.sent())?,
            overtime_hours: given(fields.get("overtime_hours", stripped(0, 10))?.sent())?,
            wbs_id: fields.get("wbs_id", stripped(0, 36))?.sent(),
            cost_category: fields.get("cost_category", stripped(0, 100))?.sent(),
            metadata: fields_of(fields)?,
        })
    }
}

/// A new line: the same fields, two of them required. The report it names is not looked at.
struct NewCrew(String, CrewPatch);

impl Input for NewCrew {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.get("field_report_id", id)?.required()?;
        let patch = CrewPatch::read(ctx, fields)?;
        Ok(Self(patch.worker_type.clone().ok_or(Stop::Forward("a line without a trade"))?, patch))
    }
}

struct MachinePatch {
    equipment_description: Option<String>,
    equipment_type: Sent<String>,
    hours: [Option<String>; 3],
    operator_name: Sent<String>,
    metadata: Option<String>,
}

const HOURS: [&str; 3] = ["hours_operational", "hours_standby", "hours_breakdown"];

impl Input for MachinePatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let hours = |name| given(fields.get(name, stripped(0, 10))?.sent());
        Ok(Self {
            equipment_description: given(fields.get("equipment_description", stripped(1, 500))?.sent())?,
            equipment_type: fields.get("equipment_type", stripped(0, 100))?.sent(),
            hours: [hours(HOURS[0])?, hours(HOURS[1])?, hours(HOURS[2])?],
            operator_name: fields.get("operator_name", stripped(0, 255))?.sent(),
            metadata: fields_of(fields)?,
        })
    }
}

struct NewMachine(String, MachinePatch);

impl Input for NewMachine {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.get("field_report_id", id)?.required()?;
        let patch = MachinePatch::read(ctx, fields)?;
        Ok(Self(patch.equipment_description.clone().ok_or(Stop::Forward("a line without a machine"))?, patch))
    }
}

/// The report of a line, locked, once the user may open it.
async fn opened(ctx: &Ctx, user: &Principal, change: &mut Change, id: &str) -> Result<Report, Stop> {
    let status = report(ctx, user, change, id).await?;
    let (date, delays, delay_hours): (Date, Option<String>, Fraction) =
        sqlx::query_as("SELECT report_date, delays, delay_hours FROM oe_fieldreports_report WHERE id = $1")
            .bind(id)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    let today = OffsetDateTime::now_utc().date();
    Ok(Report {
        id: id.to_owned(),
        draft: status == "draft",
        left: None,
        date,
        delays,
        delay_hours: delay_hours.0,
        today,
    })
}

fn judge(ctx: &Ctx, operation: &str, report: Report, new: Line, old: Option<Line>) -> Result<(), Stop> {
    let stored = old.map(|line| Subject { report: report.clone(), lines: vec![line] });
    RULES.gate_quality(ctx, (operation, GATE), &Subject { report, lines: vec![new] }, stored.as_ref())?;
    Ok(())
}

async fn worker(change: &mut Change, id: &str) -> Result<Workers, Stop> {
    let row: Option<Workers> =
        sqlx::query_as(workers!("id = $1")).bind(id).fetch_optional(change.db()).await.map_err(failed)?;
    row.ok_or_else(|| missing("Workforce log entry not found"))
}

async fn machine(change: &mut Change, id: &str) -> Result<Machines, Stop> {
    let row: Option<Machines> =
        sqlx::query_as(machines!("id = $1")).bind(id).fetch_optional(change.db()).await.map_err(failed)?;
    row.ok_or_else(|| missing("Equipment log entry not found"))
}

async fn create_workforce(ctx: Ctx, user: Principal, new: NewCrew, mut change: Change) -> Result<Written, Stop> {
    let report = opened(&ctx, &user, &mut change, ctx.id("report_id")?).await?;
    let NewCrew(item, new) = new;
    let count = new.headcount.unwrap_or(0);
    let regular = new.hours_worked.unwrap_or_else(|| "0".into());
    let overtime = new.overtime_hours.unwrap_or_else(|| "0".into());
    let line = Line::Crew {
        id: String::new(),
        item: item.clone(),
        count,
        regular: regular.clone(),
        overtime: overtime.clone(),
    };
    let (id, of) = (new_id(), report.id.clone());
    judge(&ctx, "workforce_create", report, line, None)?;
    sqlx::query(
        "INSERT INTO oe_fieldreports_workforce (id, created_at, updated_at, field_report_id, worker_type, company, \
         headcount, hours_worked, overtime_hours, wbs_id, cost_category, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(of)
    .bind(item)
    .bind(new.company.flatten())
    .bind(count)
    .bind(regular)
    .bind(overtime)
    .bind(new.wbs_id.flatten())
    .bind(new.cost_category.flatten())
    .bind(new.metadata.as_deref().unwrap_or("{}"))
    .execute(change.db())
    .await?;
    let reply = as_sent(Reply::json(&worker(&mut change, &id).await?)?, new.metadata.as_ref())?.created();
    Ok(done(change, reply))
}

async fn update_workforce(ctx: Ctx, user: Principal, new: CrewPatch, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("entry_id")?;
    let old = worker(&mut change, id).await?;
    let report = opened(&ctx, &user, &mut change, &old.field_report_id.0).await?;
    // Read again: the lock of the report orders the changes to its lines.
    let old = worker(&mut change, id).await?;
    let line = |item: &str, count, regular: &str, overtime: &str| Line::Crew {
        id: id.to_owned(),
        item: item.to_owned(),
        count,
        regular: regular.to_owned(),
        overtime: overtime.to_owned(),
    };
    let after = line(
        new.worker_type.as_ref().unwrap_or(&old.worker_type),
        new.headcount.unwrap_or(old.headcount),
        new.hours_worked.as_ref().unwrap_or(&old.hours_worked),
        new.overtime_hours.as_ref().unwrap_or(&old.overtime_hours),
    );
    let before = line(&old.worker_type, old.headcount, &old.hours_worked, &old.overtime_hours);
    judge(&ctx, "workforce_update", report, after, Some(before))?;

    let mut update = Update::new("oe_fieldreports_workforce");
    if let Some(count) = new.headcount {
        update.put("headcount", count, "");
    }
    for (column, value) in [
        ("worker_type", new.worker_type.map(Some)),
        ("company", new.company),
        ("hours_worked", new.hours_worked.map(Some)),
        ("overtime_hours", new.overtime_hours.map(Some)),
        ("wbs_id", new.wbs_id),
        ("cost_category", new.cost_category),
    ] {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    if let Some(fields) = new.metadata {
        update.put("metadata", fields, "::text::json");
    }
    update.run(id, change.db()).await?;
    let reply = Reply::json(&worker(&mut change, id).await?)?;
    Ok(done(change, reply))
}

async fn create_equipment(ctx: Ctx, user: Principal, new: NewMachine, mut change: Change) -> Result<Written, Stop> {
    let report = opened(&ctx, &user, &mut change, ctx.id("report_id")?).await?;
    let NewMachine(item, new) = new;
    let hours = new.hours.map(|hours| hours.unwrap_or_else(|| "0".into()));
    let (id, of) = (new_id(), report.id.clone());
    let line = Line::Machine { id: String::new(), item: item.clone(), hours: hours.clone() };
    judge(&ctx, "equipment_create", report, line, None)?;
    let [operational, standby, breakdown] = hours;
    sqlx::query(
        "INSERT INTO oe_fieldreports_equipment (id, created_at, updated_at, field_report_id, equipment_description, \
         equipment_type, hours_operational, hours_standby, hours_breakdown, operator_name, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(of)
    .bind(item)
    .bind(new.equipment_type.flatten())
    .bind(operational)
    .bind(standby)
    .bind(breakdown)
    .bind(new.operator_name.flatten())
    .bind(new.metadata.as_deref().unwrap_or("{}"))
    .execute(change.db())
    .await?;
    let reply = as_sent(Reply::json(&machine(&mut change, &id).await?)?, new.metadata.as_ref())?.created();
    Ok(done(change, reply))
}

async fn update_equipment(ctx: Ctx, user: Principal, new: MachinePatch, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("entry_id")?;
    let old = machine(&mut change, id).await?;
    let report = opened(&ctx, &user, &mut change, &old.field_report_id.0).await?;
    let old = machine(&mut change, id).await?;
    let mut hours = [old.hours_operational, old.hours_standby, old.hours_breakdown];
    let item = old.equipment_description;
    let before = Line::Machine { id: id.to_owned(), item: item.clone(), hours: hours.clone() };
    for (hours, new) in hours.iter_mut().zip(&new.hours) {
        if let Some(new) = new {
            hours.clone_from(new);
        }
    }
    let item = new.equipment_description.clone().unwrap_or(item);
    let after = Line::Machine { id: id.to_owned(), item, hours };
    judge(&ctx, "equipment_update", report, after, Some(before))?;

    let mut update = Update::new("oe_fieldreports_equipment");
    let texts = [
        ("equipment_description", new.equipment_description.map(Some)),
        ("equipment_type", new.equipment_type),
        ("operator_name", new.operator_name),
    ];
    for (column, value) in texts.into_iter().chain(HOURS.into_iter().zip(new.hours.map(|hours| hours.map(Some)))) {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    if let Some(fields) = new.metadata {
        update.put("metadata", fields, "::text::json");
    }
    update.run(id, change.db()).await?;
    let reply = Reply::json(&machine(&mut change, id).await?)?;
    Ok(done(change, reply))
}
