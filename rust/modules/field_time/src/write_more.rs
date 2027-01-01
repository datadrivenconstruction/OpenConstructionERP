//! The draft of a timesheet: entered, changed and removed.
//!
//! What a locked payroll period or a submitted sheet forbids is left to Python, which words it, and
//! so is a change to a line with clock times, or times that make no shift.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{self, Moment, day, flag, id, list, moment, stripped, whole},
    json, new_id,
    num::Num,
    projects,
    stored::{Record, Stored, failed},
    text::{self, py_strip},
};
use serde_json::{Map, Value};
use sqlx::PgConnection;

use crate::{SHEET, Sheet, SheetRow, answered};

pub(crate) const HOURS_LEFT: Stop = Stop::Forward("clock times, or a value Python words the refusal of");
const NO_HISTORY: History = History::Silent("Python logs no activity for this");
const NO_EVENT: Events = Events::Silent("Python publishes no event for a draft");
const HOUR_TYPES: [&str; 7] = ["regular", "overtime", "night", "travel", "standby", "leave", "other"];
const EMPLOYERS: [&str; 2] = ["own", "subcontractor"];
const NO_SHEET: &str = "This field timesheet does not exist or has been removed. Refresh the list and try again.";
const NO_LINE: &str = "That line is not part of this timesheet. Reload the timesheet and try again.";
const ONE_OF_TWO: &str = "Each line records either a worker (labour) or a machine (plant), not both and not neither. \
                          Pick one for this line and save again.";

fn refuse(status: StatusCode, detail: &'static str) -> Stop {
    Stop::Refuse(Refusal::new(status, detail))
}

/// A string with a pattern, stripped before the pattern is asked.
fn choice(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| value.as_str().map(py_strip).filter(|text| allowed.contains(text)).map(str::to_owned)
}

pub(crate) fn date(value: &Value) -> Option<String> {
    day(value)?;
    value.as_str().map(str::to_owned)
}

/// `Decimal` from 0 to 100000 with no more than four places, with the digits it was sent with.
fn hours(value: &Value) -> Option<String> {
    let number: Num = body::amount(value)?;
    let fits = !number.is_negative() && number.places() <= 4 && number.compare(Num::new(100_000, 0)).ok()?.is_le();
    fits.then(|| number.to_string())
}

fn minutes(value: &Value) -> Option<i64> {
    whole(0, 1440)(value)
}

// What a line is made of.

/// A moment as its column takes it, and in microseconds since 1970.
#[derive(Clone)]
pub(crate) struct Instant {
    pub(crate) text: String,
    pub(crate) at: i64,
}

const SECOND: i64 = 1_000_000;

/// The instant of a moment with a zone. One without is Python's, which compares it in its own way.
pub(crate) fn instant(moment: &Moment) -> Option<Instant> {
    const EPOCH: i32 = 2_440_588;
    let text = moment.stored();
    if text != moment.shown() {
        return None;
    }
    let two = |from: usize| text.get(from..from + 2)?.parse::<i64>().ok();
    let days = i64::from(text::day(text.get(..10)?)?.to_julian_day() - EPOCH);
    let seconds = days * 86_400 + two(11)? * 3600 + two(14)? * 60 + two(17)?;
    let rest = text.get(19..)?;
    let (micros, zone) = match rest.strip_prefix('.') {
        Some(fraction) => (fraction.get(..6)?.parse::<i64>().ok()?, fraction.get(6..)?),
        None => (0, rest),
    };
    let offset = match zone.as_bytes() {
        [b'Z'] => 0,
        [sign, ..] if zone.len() == 6 => {
            let minutes = zone.get(1..3)?.parse::<i64>().ok()? * 60 + zone.get(4..)?.parse::<i64>().ok()?;
            if *sign == b'-' { -minutes } else { minutes }
        }
        _ => return None,
    };
    let at = (seconds - offset * 60) * SECOND + micros;
    Some(Instant { text, at })
}

/// `worked_hours`: what a shift comes to without its break. Python words what makes no shift.
pub(crate) fn worked(from: i64, to: i64, pause: i64) -> Result<Num, Stop> {
    let to = if to < from { to + 86_400 * SECOND } else { to };
    let gross = Num::of_float((to - from) as f64 / 1e6)?.over(Num::new(3600, 0))?.round_even(2)?;
    let pause = Num::read(&pause.to_string())?.ok_or(HOURS_LEFT)?.over(Num::new(60, 0))?.round_even(2)?;
    if !gross.is_positive() || gross.compare(Num::new(24, 0))?.is_gt() || pause.compare(gross)?.is_ge() {
        return Err(HOURS_LEFT);
    }
    gross.minus(pause)?.round_even(2)
}

#[derive(Default)]
pub(crate) struct NewLine {
    pub(crate) resource: Option<String>,
    pub(crate) equipment: Option<String>,
    pub(crate) hours: String,
    pub(crate) cost_code: String,
    pub(crate) wbs: Option<String>,
    pub(crate) boq_position: Option<String>,
    pub(crate) is_daywork: bool,
    pub(crate) variation: Option<String>,
    pub(crate) note: Option<String>,
    pub(crate) started: Option<Instant>,
    pub(crate) ended: Option<Instant>,
    pub(crate) break_minutes: Option<i64>,
    pub(crate) employer_kind: Option<String>,
    pub(crate) subcontractor: Option<String>,
    pub(crate) hour_type: String,
}

impl NewLine {
    pub(crate) fn of(fields: &Fields) -> Result<Self, Stop> {
        let time = |name: &str| fields.get(name, |value: &Value| instant(&moment(value)?)).map(body::Field::optional);
        let (started, ended) = (time("started_at")?, time("ended_at")?);
        let mut booked = fields.get("hours", hours)?.or("0".into())?;
        match (&started, &ended) {
            (None, None) => {}
            // With clock times on the line they make its hours.
            (Some(from), Some(to)) => {
                let pause = fields.get("break_minutes", minutes)?.optional().unwrap_or_default();
                booked = worked(from.at, to.at, pause)?.to_string();
            }
            _ => return Err(HOURS_LEFT),
        }
        Ok(Self {
            started,
            ended,
            resource: fields.get("resource_id", id)?.optional(),
            equipment: fields.get("equipment_id", id)?.optional(),
            hours: booked,
            cost_code: fields.get("cost_code", stripped(0, 100))?.or(String::new())?,
            wbs: fields.get("wbs", stripped(0, 100))?.optional(),
            boq_position: fields.get("boq_position_id", id)?.optional(),
            is_daywork: fields.get("is_daywork", flag)?.or(false)?,
            variation: fields.get("variation_id", id)?.optional(),
            note: fields.get("note", stripped(0, 2000))?.optional(),
            break_minutes: fields.get("break_minutes", minutes)?.optional(),
            employer_kind: fields.get("employer_kind", choice(&EMPLOYERS))?.optional(),
            subcontractor: fields.get("employer_subcontractor_id", id)?.optional(),
            hour_type: fields.get("hour_type", choice(&HOUR_TYPES))?.or("regular".into())?,
        })
    }

    pub(crate) fn one_of_two(&self) -> Result<(), Stop> {
        if self.resource.is_some() == self.equipment.is_some() {
            return Err(refuse(StatusCode::UNPROCESSABLE_ENTITY, ONE_OF_TWO));
        }
        Ok(())
    }

    pub(crate) async fn insert(&self, db: &mut PgConnection, sheet: &str) -> Result<(), Stop> {
        sqlx::query(
            "INSERT INTO oe_field_time_line (id, created_at, updated_at, timesheet_id, resource_id, equipment_id, \
             hours, cost_code, wbs, boq_position_id, is_daywork, variation_id, note, break_minutes, employer_kind, \
             employer_subcontractor_id, hour_type, started_at, ended_at) \
             SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6, $7, $8, $9, $10, $11, $12::int, $13, $14, $15, \
             $16::text::timestamptz, $17::text::timestamptz FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(sheet)
        .bind(&self.resource)
        .bind(&self.equipment)
        .bind(&self.hours)
        .bind(&self.cost_code)
        .bind(&self.wbs)
        .bind(&self.boq_position)
        .bind(self.is_daywork)
        .bind(&self.variation)
        .bind(&self.note)
        .bind(self.break_minutes)
        .bind(&self.employer_kind)
        .bind(&self.subcontractor)
        .bind(&self.hour_type)
        .bind(self.started.as_ref().map(|time| time.text.as_str()))
        .bind(self.ended.as_ref().map(|time| time.text.as_str()))
        .execute(db)
        .await?;
        Ok(())
    }
}

// What is asked of a sheet before it changes.

#[derive(sqlx::FromRow)]
pub(crate) struct Held {
    pub(crate) project_id: String,
    pub(crate) reference: String,
    pub(crate) status: String,
    pub(crate) date: String,
    pub(crate) metadata: Stored<Record>,
}

/// A sheet by its id, locked.
pub(crate) async fn locked(db: &mut PgConnection, id: &str) -> Result<Option<Held>, Stop> {
    sqlx::query_as(
        "SELECT project_id, reference, status, date::text AS date, metadata::text AS metadata \
         FROM oe_field_time_timesheet WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(db)
    .await
    .map_err(failed)
}

/// `_authorized_timesheet`: the sheet of the path, locked, if the user may open its project.
pub(crate) async fn held(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, Held), Stop> {
    let id = ctx.id("timesheet_id")?.to_owned();
    let sheet = locked(change.db(), &id).await?;
    let sheet = sheet.ok_or_else(|| refuse(StatusCode::NOT_FOUND, NO_SHEET))?;
    projects::check(&ctx.pool, &sheet.project_id, user, Rule::Shared).await?;
    Ok((id, sheet))
}

/// `assert_day_open`: a locked or exported payroll period closes its days.
pub(crate) async fn open_day(db: &mut PgConnection, project: &str, day: &str) -> Result<(), Stop> {
    let locked: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_payroll_period WHERE project_id = $1 \
         AND status IN ('locked', 'exported') AND period_start <= $2::date AND period_end >= $2::date)",
    )
    .bind(project)
    .bind(day)
    .fetch_one(db)
    .await?;
    if locked { Err(HOURS_LEFT) } else { Ok(()) }
}

async fn draft(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, Held), Stop> {
    let (id, sheet) = held(ctx, user, change).await?;
    if sheet.status != "draft" {
        return Err(HOURS_LEFT);
    }
    open_day(change.db(), &sheet.project_id, &sheet.date).await?;
    Ok((id, sheet))
}

/// The sheet as it is answered.
pub(crate) async fn sheet(db: &mut PgConnection, id: &str) -> Result<Sheet, Stop> {
    let row: Option<SheetRow> = sqlx::query_as(SHEET).bind(id).fetch_optional(&mut *db).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no timesheet"))?;
    answered(db, vec![row]).await?.pop().ok_or(Stop::Forward("no timesheet"))
}

// The sheet.

/// One past the highest number a reference of the project `$2` ends with.
macro_rules! next_reference {
    () => {
        "'FT-' || to_char(1 + COALESCE((SELECT max(substring(reference FROM \
         '([0-9]{1,15})\\s*$')::bigint) FROM oe_field_time_timesheet WHERE project_id = $2), 0), \
         'FM999999999999000000')"
    };
}
pub(crate) use next_reference;

/// `create_timesheet`: a draft with its lines, in a day that is open. Returns its id.
pub(crate) async fn write_sheet(change: &mut Change, user: &Principal, new: &NewSheet) -> Result<String, Stop> {
    open_day(change.db(), &new.project, &new.date).await?;
    let mut metadata = new.metadata.clone();
    metadata.entry("created_by").or_insert_with(|| Value::String(user.id.clone()));
    let id = new_id();
    sqlx::query(concat!(
        "INSERT INTO oe_field_time_timesheet (id, created_at, updated_at, project_id, reference, date, status, note, \
         working_time_regime, metadata) SELECT $1, t, t, $2, ",
        next_reference!(),
        ", $3::date, 'draft', $4, $5, $6::text::json FROM clock_timestamp() t",
    ))
    .bind(&id)
    .bind(&new.project)
    .bind(&new.date)
    .bind(&new.note)
    .bind(&new.regime)
    .bind(json::dumps(&Value::Object(metadata)))
    .execute(change.db())
    .await?;
    for line in &new.lines {
        line.insert(change.db(), &id).await?;
    }
    Ok(id)
}

pub(crate) struct NewSheet {
    pub(crate) project: String,
    pub(crate) date: String,
    pub(crate) note: Option<String>,
    pub(crate) metadata: Map<String, Value>,
    pub(crate) lines: Vec<NewLine>,
    pub(crate) regime: Option<String>,
}

/// A line in a list of them.
pub(crate) fn line(value: &Value) -> Option<NewLine> {
    Fields::of(value).and_then(|fields| NewLine::of(&fields).ok())
}

impl Input for NewSheet {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            date: fields.get("date", date)?.required()?,
            note: fields.get("note", stripped(0, 5000))?.optional(),
            metadata: fields.get("metadata", body::record)?.or(Map::new())?,
            lines: fields.get("lines", list(0, 1000, line))?.or(Vec::new())?,
            regime: fields.get("working_time_regime", choice(&["milog"]))?.optional(),
        })
    }
}

pub(crate) async fn create(_: Ctx, user: Principal, mut new: NewSheet, mut change: Change) -> Result<Written, Stop> {
    for line in &new.lines {
        line.one_of_two()?;
    }
    // The answer lists it where it was written.
    new.metadata.entry("created_by").or_insert_with(|| Value::String(user.id.clone()));
    let id = write_sheet(&mut change, &user, &new).await?;
    let answer = sheet(change.db(), &id).await?;
    Ok(change.done(Reply::json(&answer)?.ordered_as(&new.metadata)?.created(), NO_HISTORY, NO_EVENT))
}

pub(crate) struct SheetChange {
    date: Option<String>,
    note: Option<Option<String>>,
    metadata: Option<Map<String, Value>>,
    regime: Option<Option<String>>,
}

impl Input for SheetChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // A date or metadata sent as null would not fit its column.
        Ok(Self {
            date: match fields.get("date", date)?.sent() {
                Some(None) => return Err(HOURS_LEFT),
                sent => sent.flatten(),
            },
            note: fields.get("note", stripped(0, 5000))?.sent(),
            metadata: match fields.get("metadata", body::record)?.sent() {
                Some(None) => return Err(HOURS_LEFT),
                sent => sent.flatten(),
            },
            regime: fields.get("working_time_regime", choice(&["milog"]))?.sent(),
        })
    }
}

pub(crate) async fn update(ctx: Ctx, user: Principal, new: SheetChange, mut change: Change) -> Result<Written, Stop> {
    let (id, old) = draft(&ctx, &user, &mut change).await?;
    if let Some(date) = new.date.as_ref().filter(|date| **date != old.date) {
        open_day(change.db(), &old.project_id, date).await?;
    }
    let mut update = Update::new("oe_field_time_timesheet");
    if let Some(date) = new.date {
        update.put("date", date, "::date");
    }
    if let Some(note) = new.note {
        update.put("note", note, "");
    }
    if let Some(incoming) = new.metadata {
        let mut merged = old.metadata.0;
        merged.extend(incoming);
        update.put("metadata", json::dumps(&Value::Object(merged)), "::text::json");
    }
    if let Some(regime) = new.regime {
        update.put("working_time_regime", regime, "");
    }
    update.run(&id, change.db()).await?;
    let answer = sheet(change.db(), &id).await?;
    Ok(change.done(Reply::json(&answer)?, NO_HISTORY, NO_EVENT))
}

pub(crate) async fn remove(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, _) = draft(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_field_time_line WHERE timesheet_id = $1").bind(&id).execute(change.db()).await?;
    sqlx::query("DELETE FROM oe_field_time_timesheet WHERE id = $1").bind(&id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), NO_HISTORY, NO_EVENT))
}

// Its lines.

pub(crate) struct AddedLine(NewLine);

impl Input for AddedLine {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        NewLine::of(fields).map(Self)
    }
}

pub(crate) async fn add_line(ctx: Ctx, user: Principal, new: AddedLine, mut change: Change) -> Result<Written, Stop> {
    let (id, _) = draft(&ctx, &user, &mut change).await?;
    let line = new.0;
    line.one_of_two()?;
    line.insert(change.db(), &id).await?;
    let answer = sheet(change.db(), &id).await?;
    Ok(change.done(Reply::json(&answer)?, NO_HISTORY, NO_EVENT))
}

pub(crate) struct LineChange {
    resource: Option<Option<String>>,
    equipment: Option<Option<String>>,
    hours: Option<String>,
    cost_code: Option<String>,
    wbs: Option<Option<String>>,
    boq_position: Option<Option<String>>,
    is_daywork: Option<bool>,
    variation: Option<Option<String>>,
    note: Option<Option<String>>,
    break_minutes: Option<Option<i64>>,
    employer_kind: Option<Option<String>>,
    subcontractor: Option<Option<String>>,
    hour_type: Option<String>,
}

impl Input for LineChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if ["started_at", "ended_at"]
            .iter()
            .any(|name| !matches!(fields.get(name, |_| Some(())), Ok(body::Field::Absent)))
        {
            return Err(HOURS_LEFT);
        }
        let hours = match fields.get("hours", hours)?.sent() {
            Some(None) => return Err(HOURS_LEFT),
            sent => sent.flatten(),
        };
        let cost_code = match fields.get("cost_code", stripped(0, 100))?.sent() {
            Some(None) => return Err(HOURS_LEFT),
            sent => sent.flatten(),
        };
        let is_daywork = match fields.get("is_daywork", flag)?.sent() {
            Some(None) => return Err(HOURS_LEFT),
            sent => sent.flatten(),
        };
        Ok(Self {
            resource: fields.get("resource_id", id)?.sent(),
            equipment: fields.get("equipment_id", id)?.sent(),
            hours,
            cost_code,
            wbs: fields.get("wbs", stripped(0, 100))?.sent(),
            boq_position: fields.get("boq_position_id", id)?.sent(),
            is_daywork,
            variation: fields.get("variation_id", id)?.sent(),
            note: fields.get("note", stripped(0, 2000))?.sent(),
            break_minutes: fields.get("break_minutes", minutes)?.sent(),
            employer_kind: fields.get("employer_kind", choice(&EMPLOYERS))?.sent(),
            subcontractor: fields.get("employer_subcontractor_id", id)?.sent(),
            hour_type: fields.get("hour_type", choice(&HOUR_TYPES))?.optional(),
        })
    }
}

#[derive(sqlx::FromRow)]
struct HeldLine {
    resource_id: Option<String>,
    equipment_id: Option<String>,
    timed: bool,
}

/// The line of the path, if it belongs to the sheet.
async fn line_of(ctx: &Ctx, change: &mut Change, sheet: &str) -> Result<(String, HeldLine), Stop> {
    let id = ctx.id("line_id")?.to_owned();
    let line: Option<HeldLine> = sqlx::query_as(
        "SELECT resource_id, equipment_id, started_at IS NOT NULL OR ended_at IS NOT NULL AS timed \
         FROM oe_field_time_line WHERE id = $1 AND timesheet_id = $2 FOR UPDATE",
    )
    .bind(&id)
    .bind(sheet)
    .fetch_optional(change.db())
    .await?;
    let line = line.ok_or_else(|| refuse(StatusCode::NOT_FOUND, NO_LINE))?;
    Ok((id, line))
}

pub(crate) async fn update_line(
    ctx: Ctx,
    user: Principal,
    new: LineChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let (id, _) = draft(&ctx, &user, &mut change).await?;
    let (line, old) = line_of(&ctx, &mut change, &id).await?;
    let resource = new.resource.as_ref().unwrap_or(&old.resource_id);
    let equipment = new.equipment.as_ref().unwrap_or(&old.equipment_id);
    if resource.is_some() == equipment.is_some() {
        return Err(refuse(StatusCode::UNPROCESSABLE_ENTITY, ONE_OF_TWO));
    }
    // With clock times on the line Python writes the hours again from them.
    if old.timed && (new.hours.is_some() || new.break_minutes.is_some()) {
        return Err(HOURS_LEFT);
    }
    let mut update = Update::new("oe_field_time_line");
    for (column, sent) in [
        ("resource_id", new.resource),
        ("equipment_id", new.equipment),
        ("wbs", new.wbs),
        ("boq_position_id", new.boq_position),
        ("variation_id", new.variation),
        ("note", new.note),
        ("employer_kind", new.employer_kind),
        ("employer_subcontractor_id", new.subcontractor),
        ("cost_code", new.cost_code.map(Some)),
        ("hour_type", new.hour_type.map(Some)),
    ] {
        if let Some(value) = sent {
            update.put(column, value, "");
        }
    }
    if let Some(hours) = new.hours {
        update.put("hours", hours, "::text::numeric");
    }
    if let Some(is_daywork) = new.is_daywork {
        update.put("is_daywork", is_daywork, "");
    }
    if let Some(minutes) = new.break_minutes {
        update.put("break_minutes", minutes, "::int");
    }
    update.run(&line, change.db()).await?;
    let answer = sheet(change.db(), &id).await?;
    Ok(change.done(Reply::json(&answer)?, NO_HISTORY, NO_EVENT))
}

pub(crate) async fn remove_line(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, _) = draft(&ctx, &user, &mut change).await?;
    let (line, _) = line_of(&ctx, &mut change, &id).await?;
    sqlx::query("DELETE FROM oe_field_time_line WHERE id = $1").bind(line).execute(change.db()).await?;
    let answer = sheet(change.db(), &id).await?;
    Ok(change.done(Reply::json(&answer)?, NO_HISTORY, NO_EVENT))
}
