//! A timesheet on its way: sent for approval, approved, which makes its hours actuals, and reversed.

use std::collections::{HashMap, HashSet};

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Event, Events, Fields, History, Input, Principal, Reply, Stop, Update, Written,
    body::stripped, json::dumps, new_id, num::Num, stored::Record, text::py_strip,
};
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::{
    Line, Sheet, rollup,
    write::refusal,
    write_more::{NewLine, held, next_reference, open_day, sheet},
};

const SHEETS: &str = "oe_field_time_timesheet";
const FAILS: Stop = Stop::Forward("a rule fails, and Python words the report");
const NO_HISTORY: History = History::Silent("Python logs no activity for this");

fn told(name: &'static str, sheet: &str, data: Value) -> Event {
    Event { name, source_module: "oe_field_time", object: format!("field_timesheet:{sheet}"), data }
}

fn number(stored: &str) -> Result<Num, Stop> {
    Num::read(stored)?.ok_or(Stop::Forward("a stored number of another form"))
}

/// The labour and the plant hours as they are booked, without the step an answer rounds to.
fn booked(sheet: &Sheet) -> Result<(String, String), Stop> {
    let (labour, plant) = rollup(&sheet.lines, None)?;
    Ok((labour.to_string(), plant.to_string()))
}

// ── The rules ────────────────────────────────────────────────────────────────

/// Whether every rule of the set passes that can stop a sheet. What they say is Python's to word.
pub(crate) async fn passes(ctx: &Ctx, db: &mut PgConnection, sheet: &Sheet) -> Result<bool, Stop> {
    ctx.state.runs_as_shipped("field_time")?;
    let mut days: HashMap<&str, Num> = HashMap::new();
    for line in &sheet.lines {
        let hours = number(&line.hours)?;
        if line.resource_id.is_some() == line.equipment_id.is_some()
            || !hours.is_positive()
            || py_strip(&line.cost_code).is_empty()
        {
            return Ok(false);
        }
        if let Some(worker) = &line.resource_id {
            let day = days.entry(&worker.0).or_insert(Num::ZERO);
            *day = day.plus(hours)?;
        }
    }
    for day in days.into_values() {
        if day.round_even(2)?.compare(Num::new(24, 0))?.is_gt() {
            return Ok(false);
        }
    }
    Ok(codes_resolve(db, sheet).await? && clocks_settled(db, sheet).await?)
}

/// Each cost code names a position of the bill, or its section one. A project without a bill is no
/// fault of the sheet.
async fn codes_resolve(db: &mut PgConnection, sheet: &Sheet) -> Result<bool, Stop> {
    type Names = (Option<String>, Option<String>, Option<String>, Option<String>);
    let positions: Vec<Names> = sqlx::query_as(
        "SELECT p.reference_code, p.ordinal, p.cost_code_id, p.wbs_id FROM oe_boq_position p \
         JOIN oe_boq_boq b ON b.id = p.boq_id WHERE b.project_id = $1",
    )
    .bind(&sheet.project_id.0)
    .fetch_all(db)
    .await?;
    let (mut codes, mut sections) = (HashSet::new(), HashSet::new());
    for (reference, ordinal, cost_code, wbs) in &positions {
        codes.extend(
            [reference, ordinal, cost_code].into_iter().flatten().filter(|c| !c.is_empty()).map(|c| py_strip(c)),
        );
        sections.extend(wbs.iter().filter(|wbs| !wbs.is_empty()).map(|wbs| py_strip(wbs)));
    }
    if codes.is_empty() && sections.is_empty() {
        return Ok(true);
    }
    Ok(sheet.lines.iter().all(|line| {
        codes.contains(py_strip(&line.cost_code))
            || line.wbs.as_deref().is_some_and(|wbs| sections.contains(py_strip(wbs)))
    }))
}

/// A sheet of the time clock waits until somebody has decided on each clock outside the fence.
async fn clocks_settled(db: &mut PgConnection, sheet: &Sheet) -> Result<bool, Stop> {
    if sheet.metadata.get("source").and_then(Value::as_str) != Some("clock") {
        return Ok(true);
    }
    Ok(sqlx::query_scalar(
        "SELECT NOT EXISTS (SELECT 1 FROM oe_field_time_clock_event WHERE project_id = $1 \
         AND approval_status IN ('pending', 'rejected') AND occurred_at >= ($2::date)::timestamp AT TIME ZONE 'UTC' \
         AND occurred_at < (($2::date + 1)::timestamp AT TIME ZONE 'UTC') + interval '16 hours')",
    )
    .bind(&sheet.project_id.0)
    .bind(&sheet.date)
    .fetch_one(db)
    .await?)
}

// ── Sent for approval ────────────────────────────────────────────────────────

/// Mark a draft that passed as submitted, and say so.
pub(crate) async fn send(change: &mut Change, user: &Principal, sheet: &Sheet) -> Result<Event, Stop> {
    let now = change.now().await?;
    let mut update = Update::new(SHEETS);
    update.put("status", "submitted", "");
    update.put("submitted_by", user.id.clone(), "");
    update.put("submitted_at", now, "::text::timestamptz");
    update.run(&sheet.id.0, change.db()).await?;
    let (labour, plant) = booked(sheet)?;
    let data = json!({
        "timesheet_id": sheet.id,
        "project_id": sheet.project_id,
        "work_date": sheet.date,
        "labour_hours": labour,
        "plant_hours": plant,
        "actor_id": user.id,
    });
    Ok(told("field_time.timesheet_submitted", &sheet.id.0, data))
}

pub(crate) async fn submit_timesheet(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, old) = held(&ctx, &user, &mut change).await?;
    open_day(change.db(), &old.project_id, &old.date).await?;
    if old.status != "draft" {
        return Err(refusal(
            StatusCode::BAD_REQUEST,
            format!(
                "This timesheet is already '{}', so it cannot be submitted again. \
                 Only a draft can be sent for approval.",
                old.status
            ),
        ));
    }
    let draft = sheet(change.db(), &id).await?;
    if draft.lines.is_empty() {
        return Err(refusal(
            StatusCode::BAD_REQUEST,
            "Add at least one hours line before submitting. An empty timesheet cannot be sent for approval.",
        ));
    }
    if !passes(&ctx, change.db(), &draft).await? {
        return Err(FAILS);
    }
    let event = send(&mut change, &user, &draft).await?;
    let reply = Reply::json(&sheet(change.db(), &id).await?)?;
    Ok(change.done(reply, NO_HISTORY, Events::Send(vec![event])))
}

// ── Approved ─────────────────────────────────────────────────────────────────

type Rates = HashMap<String, Num>;

fn read_rates(rows: Vec<(String, String)>) -> Result<Rates, Stop> {
    rows.into_iter().map(|(id, rate)| Ok((id, number(&rate)?))).collect()
}

async fn labour_rates(db: &mut PgConnection, lines: &[Line]) -> Result<Rates, Stop> {
    let workers: Vec<&str> = lines.iter().filter_map(|line| Some(line.resource_id.as_ref()?.0.as_str())).collect();
    read_rates(
        sqlx::query_as("SELECT id, COALESCE(default_cost_rate, 0)::text FROM oe_resources_resource WHERE id = ANY($1)")
            .bind(&workers)
            .fetch_all(db)
            .await?,
    )
}

/// The highest rate each machine is rented to the project for.
async fn plant_rates(db: &mut PgConnection, lines: &[Line], project: &str) -> Result<Rates, Stop> {
    let machines: Vec<&str> = lines.iter().filter_map(|line| Some(line.equipment_id.as_ref()?.0.as_str())).collect();
    read_rates(
        sqlx::query_as(
            "SELECT equipment_id, max(internal_rate_per_hour)::text FROM oe_equipment_rental \
             WHERE equipment_id = ANY($1) AND project_id = $2 AND internal_rate_per_hour > 0 GROUP BY equipment_id",
        )
        .bind(&machines)
        .bind(project)
        .fetch_all(db)
        .await?,
    )
}

async fn currency(db: &mut PgConnection, project: &str) -> Result<String, Stop> {
    let currency: Option<String> =
        sqlx::query_scalar("SELECT COALESCE(currency, '') FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_optional(db)
            .await?;
    Ok(py_strip(&currency.unwrap_or_default()).to_uppercase())
}

fn rate_of(rates: &Rates, id: Option<&oe_core::stored::Id>) -> Num {
    id.and_then(|id| rates.get(&id.0)).copied().unwrap_or(Num::ZERO)
}

/// The labour as the cost model takes it, worker by worker. Machines go with the totals only.
fn labour_rows(lines: &[(&str, Num)], rates: &Rates, currency: &str) -> Result<Vec<Value>, Stop> {
    let worked = lines.iter().filter(|(_, hours)| hours.is_positive());
    worked
        .map(|(worker, hours)| {
            Ok(json!({
                "worker_type": "labour",
                "hours": hours.float()?,
                "headcount": 1,
                "resource_id": worker,
                "cost_rate": rates.get(*worker).copied().unwrap_or(Num::ZERO).to_string(),
                "currency": currency,
            }))
        })
        .collect()
}

fn moved(sheet: &str, project: &str, from: &str, to: &str) -> History {
    History::Moved {
        row: Activity {
            entity_type: "field_timesheet",
            entity_id: sheet.to_owned(),
            action: "status_changed",
            module: Some("field_time"),
            metadata: Map::new(),
        },
        from: from.to_owned(),
        to: to.to_owned(),
    }
    .under("project", project)
    .because(format!("Field timesheet {to}"))
    .between(Some(json!({"status": from})), Some(json!({"status": to})))
}

pub(crate) async fn approve_timesheet(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, old) = held(&ctx, &user, &mut change).await?;
    open_day(change.db(), &old.project_id, &old.date).await?;
    if old.status != "submitted" {
        return Err(refusal(
            StatusCode::BAD_REQUEST,
            format!(
                "This timesheet is '{}'. Only a submitted timesheet can be approved. Submit it for approval first.",
                old.status
            ),
        ));
    }
    let sent = sheet(change.db(), &id).await?;
    if !passes(&ctx, change.db(), &sent).await? {
        return Err(FAILS);
    }
    let labour = labour_rates(change.db(), &sent.lines).await?;
    let plant = plant_rates(change.db(), &sent.lines, &old.project_id).await?;
    let currency = currency(change.db(), &old.project_id).await?;
    let now = change.now().await?;
    let mut update = Update::new(SHEETS);
    update.put("status", "approved", "");
    update.put("approved_by", user.id.clone(), "");
    update.put("approved_at", now, "::text::timestamptz");
    update.run(&id, change.db()).await?;
    let mut events = daywork(&mut change, &sent, &labour, &plant, &currency).await?;

    let (mut labour_cost, mut plant_cost) = (Num::ZERO, Num::ZERO);
    let mut workers = Vec::new();
    for line in &sent.lines {
        let hours = number(&line.hours)?;
        if let Some(worker) = &line.resource_id {
            labour_cost = labour_cost.plus(hours.times(rate_of(&labour, Some(worker)))?)?;
            workers.push((worker.0.as_str(), hours));
        } else {
            plant_cost = plant_cost.plus(hours.times(rate_of(&plant, line.equipment_id.as_ref()))?)?;
        }
    }
    let (labour_hours, plant_hours) = booked(&sent)?;
    let data = json!({
        "timesheet_id": id,
        "project_id": old.project_id,
        "work_date": old.date,
        "labour_hours": labour_hours,
        "plant_hours": plant_hours,
        "labour_cost": labour_cost.round_even(2)?.to_string(),
        "plant_cost": plant_cost.round_even(2)?.to_string(),
        "currency": currency,
        "actor_id": user.id,
    });
    events.push(told("field_time.timesheet_approved", &id, data));
    let rows = labour_rows(&workers, &labour, &currency)?;
    if !rows.is_empty() {
        let data = json!({
            "report_id": id,
            "project_id": old.project_id,
            "report_date": old.date,
            "status": "approved",
            "rows": rows,
            "actor_id": user.id,
            "source_module": "field_time",
        });
        events.push(Event {
            name: "fieldreports.labour.logged",
            source_module: "oe_fieldreports",
            object: format!("field_timesheet:{id}"),
            data,
        });
    }
    let reply = Reply::json(&sheet(change.db(), &id).await?)?;
    Ok(change.done(reply, moved(&id, &old.project_id, "submitted", "approved"), Events::Send(events)))
}

/// The daywork of the day goes onto a draft sheet of the variations register, one per variation.
async fn daywork(
    change: &mut Change,
    sheet: &Sheet,
    labour: &Rates,
    plant: &Rates,
    currency: &str,
) -> Result<Vec<Event>, Stop> {
    let mut groups: Vec<(Option<&str>, Vec<&Line>)> = Vec::new();
    for line in sheet.lines.iter().filter(|line| line.is_daywork) {
        let variation = line.variation_id.as_ref().map(|id| id.0.as_str());
        match groups.iter_mut().find(|(known, _)| *known == variation) {
            Some((_, lines)) => lines.push(line),
            None => groups.push((variation, vec![line])),
        }
    }
    if !groups.is_empty() && currency.chars().count() > 10 {
        return Err(Stop::Forward("a currency no daywork sheet takes"));
    }
    let mut events = Vec::new();
    for (variation, lines) in groups {
        events.push(daywork_sheet(change, sheet, variation, &lines, (labour, plant), currency).await?);
    }
    Ok(events)
}

fn work(line: &Line) -> &str {
    let note = py_strip(line.note.as_deref().unwrap_or_default());
    let code = py_strip(&line.cost_code);
    [note, code, "Daywork"].into_iter().find(|text| !text.is_empty()).unwrap_or_default()
}

async fn daywork_sheet(
    change: &mut Change,
    sheet: &Sheet,
    variation: Option<&str>,
    lines: &[&Line],
    (labour, plant): (&Rates, &Rates),
    currency: &str,
) -> Result<Event, Stop> {
    let code: Option<String> = sqlx::query_scalar("SELECT code FROM oe_variations_order WHERE id = $1")
        .bind(variation)
        .fetch_optional(change.db())
        .await?;
    let named = code.filter(|code| !code.is_empty()).map(|code| format!(" - variation {code}")).unwrap_or_default();
    let summary = lines.first().map(|line| work(line)).unwrap_or_default();
    let description = format!("{summary}{named} (timesheet {})", sheet.reference);
    let id = new_id();
    let number: String = sqlx::query_scalar(
        "INSERT INTO oe_variations_daywork_sheet (id, project_id, sheet_number, work_date, description, \
         subtotal_amount, markup_percent, total_amount, currency, status, owner_signature_ref, created_at, \
         updated_at) SELECT $1, $2, 'DW-' || to_char(1 + COALESCE((SELECT max(substring(sheet_number FROM \
         '([0-9]{1,15})\\s*$')::bigint) FROM oe_variations_daywork_sheet WHERE project_id = $2), 0), \
         'FM99999999999999990000'), $3, $4, 0, 0, 0, $5, 'draft', '', t, t FROM clock_timestamp() t \
         RETURNING sheet_number",
    )
    .bind(&id)
    .bind(&sheet.project_id.0)
    .bind(&sheet.date)
    .bind(description)
    .bind(currency)
    .fetch_one(change.db())
    .await?;
    let mut subtotal = Num::ZERO;
    for line in lines {
        let quantity = self::number(&line.hours)?.round_even(2)?;
        let (kind, rate) = match &line.equipment_id {
            Some(machine) => ("equipment", rate_of(plant, Some(machine))),
            None => ("labor", rate_of(labour, line.resource_id.as_ref())),
        };
        let rate = rate.round_even(4)?;
        let total = quantity.times(rate)?.round(2)?;
        subtotal = subtotal.plus(total)?;
        sqlx::query(
            "INSERT INTO oe_variations_daywork_line (id, created_at, updated_at, sheet_id, line_type, description, \
             quantity, unit, unit_rate, total, worker_name, equipment_code) \
             SELECT $1, t, t, $2, $3, $4, $5::text::numeric, 'h', $6::text::numeric, $7::text::numeric, $8, $9 \
             FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(&id)
        .bind(kind)
        .bind(work(line))
        .bind(quantity.to_string())
        .bind(rate.to_string())
        .bind(total.to_string())
        .bind(line.resource_id.as_ref().map(|worker| worker.0.as_str()))
        .bind(line.equipment_id.as_ref().map(|machine| machine.0.as_str()))
        .execute(change.db())
        .await?;
    }
    let mut update = Update::new("oe_variations_daywork_sheet");
    update.put("subtotal_amount", subtotal.to_string(), "::text::numeric");
    update.put("total_amount", subtotal.round_even(2)?.to_string(), "::text::numeric");
    update.run(&id, change.db()).await?;
    let sources: Vec<&str> = lines.iter().map(|line| line.id.0.as_str()).collect();
    sqlx::query(
        "UPDATE oe_field_time_line SET daywork_sheet_id = $1, updated_at = clock_timestamp() WHERE id = ANY($2)",
    )
    .bind(&id)
    .bind(&sources)
    .execute(change.db())
    .await?;
    Ok(Event {
        name: "variations.daywork.created",
        source_module: "variations",
        object: format!("daywork_sheet:{id}"),
        data: json!({"project_id": sheet.project_id, "sheet_id": id, "sheet_number": number}),
    })
}

// ── Reversed ─────────────────────────────────────────────────────────────────

pub(crate) struct Reversal(Option<String>);

impl Input for Reversal {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("note", stripped(0, 5000))?.optional()))
    }
}

/// What a correcting line repeats of the one it undoes. Clock times and breaks stay behind.
fn mirrored(line: &Line) -> Result<NewLine, Stop> {
    let bare = |text: &str| Some(py_strip(text).to_owned()).filter(|text| !text.is_empty());
    let id = |id: &Option<oe_core::stored::Id>| id.as_ref().map(|id| id.0.clone());
    Ok(NewLine {
        resource: id(&line.resource_id),
        equipment: id(&line.equipment_id),
        hours: number(&line.hours)?.round_even(2)?.to_string(),
        cost_code: py_strip(&line.cost_code).to_owned(),
        wbs: line.wbs.as_deref().and_then(bare),
        boq_position: id(&line.boq_position_id),
        is_daywork: line.is_daywork,
        variation: id(&line.variation_id),
        note: Some(py_strip(line.note.as_deref().unwrap_or_default()).to_owned()),
        hour_type: bare(&line.hour_type).unwrap_or_else(|| "regular".to_owned()),
        ..NewLine::default()
    })
}

pub(crate) async fn reverse_timesheet(
    ctx: Ctx,
    user: Principal,
    why: Reversal,
    mut change: Change,
) -> Result<Written, Stop> {
    let (original, old) = held(&ctx, &user, &mut change).await?;
    open_day(change.db(), &old.project_id, &old.date).await?;
    if old.status != "approved" {
        return Err(refusal(
            StatusCode::BAD_REQUEST,
            format!(
                "Only an approved timesheet can be reversed. This one is '{}', so there are no approved hours to undo.",
                old.status
            ),
        ));
    }
    let lines = sheet(change.db(), &original).await?.lines;
    let mirrored: Vec<NewLine> = lines.iter().map(mirrored).collect::<Result<_, _>>()?;
    let mut update = Update::new(SHEETS);
    update.put("status", "reversed", "");
    update.run(&original, change.db()).await?;

    let id = new_id();
    let metadata: Record = Map::from_iter([
        ("reverses".to_owned(), Value::from(original.clone())),
        ("reverses_reference".to_owned(), Value::from(old.reference)),
    ]);
    sqlx::query(concat!(
        "INSERT INTO oe_field_time_timesheet (id, created_at, updated_at, project_id, reference, date, status, \
         reverses_id, note, submitted_by, submitted_at, approved_by, approved_at, metadata) SELECT $1, t, t, $2, ",
        next_reference!(),
        ", $3::date, 'approved', $4, $5, $6, t, $6, t, $7::text::json FROM clock_timestamp() t",
    ))
    .bind(&id)
    .bind(&old.project_id)
    .bind(&old.date)
    .bind(&original)
    .bind(&why.0)
    .bind(&user.id)
    .bind(dumps(&Value::Object(metadata)))
    .execute(change.db())
    .await?;
    for line in &mirrored {
        line.insert(change.db(), &id).await?;
    }

    let made = sheet(change.db(), &id).await?;
    let (labour, plant) = booked(&made)?;
    let data = json!({
        "timesheet_id": id,
        "reverses_id": original,
        "project_id": old.project_id,
        "work_date": old.date,
        "labour_hours": labour,
        "plant_hours": plant,
        "actor_id": user.id,
    });
    let mut events = vec![told("field_time.timesheet_reversed", &id, data)];
    let rates = labour_rates(change.db(), &lines).await?;
    let currency = currency(change.db(), &old.project_id).await?;
    let mut workers = Vec::new();
    for line in &mirrored {
        if let Some(worker) = &line.resource {
            workers.push((worker.as_str(), number(&line.hours)?));
        }
    }
    let rows = labour_rows(&workers, &rates, &currency)?;
    if !rows.is_empty() {
        let data = json!({
            "report_id": id,
            "reverses_id": original,
            "project_id": old.project_id,
            "report_date": old.date,
            "rows": rows,
            "actor_id": user.id,
            "source_module": "field_time",
        });
        events.push(Event {
            name: "fieldreports.labour.reversed",
            source_module: "oe_fieldreports",
            object: format!("field_timesheet:{id}"),
            data,
        });
    }
    let history = moved(&original, &old.project_id, "approved", "reversed");
    Ok(change.done(Reply::json(&made)?, history, Events::Send(events)))
}
