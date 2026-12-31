//! A measurement is written, changed, checked and taken back. The book keeps no history and tells nobody.

use std::cmp::Ordering;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{amount, day, decimal, id, one_of, stripped, text},
    new_id,
    num::Num,
    projects,
    stored::{Id, failed},
};
use serde_json::Value;

use crate::{Entry, book, entry};

const TABLE: &str = "oe_measurement_book_entry";
const PLACES: u32 = 4;

/// The fields a user writes. The outer `Option` says whether a field was sent, the inner one is its `null`.
pub struct Line {
    entry_date: Option<Option<String>>,
    location: Option<Option<String>>,
    description: Option<Option<String>>,
    length: Option<Option<Num>>,
    breadth: Option<Option<Num>>,
    height: Option<Option<Num>>,
    number: Option<Option<Num>>,
    direct_quantity: Option<Option<Num>>,
    measured_by: Option<Option<String>>,
    bill_ref: Option<Option<String>>,
    notes: Option<Option<String>>,
}

fn date(value: &Value) -> Option<String> {
    day(value).and(value.as_str()).map(str::to_owned)
}

fn size(value: &Value) -> Option<Num> {
    amount(value).filter(|size| !size.is_negative())
}

impl Input for Line {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            entry_date: fields.get("entry_date", date)?.sent(),
            location: fields.get("location", stripped(0, 255))?.sent(),
            description: fields.get("description", stripped(0, 4000))?.sent(),
            length: fields.get("length", size)?.sent(),
            breadth: fields.get("breadth", size)?.sent(),
            height: fields.get("height", size)?.sent(),
            number: fields.get("number", size)?.sent(),
            direct_quantity: fields.get("direct_quantity", amount)?.sent(),
            measured_by: fields.get("measured_by", stripped(0, 255))?.sent(),
            bill_ref: fields.get("bill_ref", stripped(0, 40))?.sent(),
            notes: fields.get("notes", stripped(0, 4000))?.sent(),
        })
    }
}

pub struct New {
    project: String,
    position: String,
    line: Line,
}

impl Input for New {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.get("entry_date", date)?.required()?;
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            position: fields.get("boq_position_id", id)?.required()?,
            line: Line::read(ctx, fields)?,
        })
    }
}

fn refused(status: StatusCode, detail: &str) -> Stop {
    Refusal::new(status, detail).into()
}

/// The direct quantity, or number x length x breadth x height, where a missing one counts as 1.
fn quantity(entry: &Entry) -> Result<Num, Stop> {
    if let Some(direct) = entry.direct_quantity {
        return direct.round_even(PLACES);
    }
    let sizes = [entry.length, entry.breadth, entry.height];
    if entry.number.is_none() && sizes.iter().all(Option::is_none) {
        let detail = "Give at least one dimension, a number, or a direct quantity";
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, detail));
    }
    let number = entry.number.unwrap_or(Num::ONE);
    sizes.into_iter().flatten().try_fold(number, Num::times)?.round_even(PLACES)
}

fn shown(number: Option<Num>) -> Option<String> {
    number.map(|number| number.to_string())
}

const SILENT: (History, Events) =
    (History::Silent("the measurement book keeps no history"), Events::Silent("nor does it publish an event"));

pub async fn create(_: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let project: Option<String> = sqlx::query_scalar(
        "SELECT b.project_id FROM oe_boq_boq b JOIN oe_boq_position p ON p.boq_id = b.id WHERE p.id = $1",
    )
    .bind(&new.position)
    .fetch_optional(change.db())
    .await?;
    if project.as_ref() != Some(&new.project) {
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "BOQ position is not in this project"));
    }
    let entry = add(&user, new.project, new.position, new.line, &mut change).await?;
    let reply = Reply::json(&entry)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

async fn add(
    user: &Principal,
    project: String,
    position: String,
    line: Line,
    change: &mut Change,
) -> Result<Entry, Stop> {
    // The answer shows the numbers with the digits they were sent with.
    let mut entry = Entry {
        id: Id(new_id()),
        project_id: Id(project),
        boq_position_id: Id(position),
        entry_date: line.entry_date.flatten().ok_or(Stop::Forward("a measurement without a day"))?,
        location: line.location.flatten().unwrap_or_default(),
        description: line.description.flatten().unwrap_or_default(),
        length: line.length.flatten(),
        breadth: line.breadth.flatten(),
        height: line.height.flatten(),
        number: line.number.flatten(),
        direct_quantity: line.direct_quantity.flatten(),
        quantity: Num::ZERO,
        measured_by: line.measured_by.flatten().unwrap_or_default(),
        check_status: "unchecked".into(),
        check_quantity: None,
        checked_by: None,
        checked_at: None,
        bill_ref: line.bill_ref.flatten(),
        notes: line.notes.flatten(),
    };
    entry.quantity = quantity(&entry)?;
    sqlx::query(
        "INSERT INTO oe_measurement_book_entry (id, created_at, updated_at, project_id, boq_position_id, entry_date, \
         location, description, length, breadth, height, number, direct_quantity, quantity, measured_by, \
         check_status, bill_ref, notes, created_by) \
         SELECT $1, t, t, $2, $3, $4::text::date, $5, $6, $7::text::numeric, $8::text::numeric, $9::text::numeric, \
         $10::text::numeric, $11::text::numeric, $12::text::numeric, $13, $14, $15, $16, $17 \
         FROM clock_timestamp() t",
    )
    .bind(&entry.id.0)
    .bind(&entry.project_id.0)
    .bind(&entry.boq_position_id.0)
    .bind(&entry.entry_date)
    .bind(&entry.location)
    .bind(&entry.description)
    .bind(shown(entry.length))
    .bind(shown(entry.breadth))
    .bind(shown(entry.height))
    .bind(shown(entry.number))
    .bind(shown(entry.direct_quantity))
    .bind(entry.quantity.to_string())
    .bind(&entry.measured_by)
    .bind(&entry.check_status)
    .bind(&entry.bill_ref)
    .bind(&entry.notes)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    Ok(entry)
}

pub struct Share {
    project: String,
    percent: Num,
    day: Option<String>,
}

impl Input for Share {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let most = Num::new(1000, 0);
        let within = |value: &Value| {
            amount(value).filter(|share| !share.is_negative() && share.compare(most).is_ok_and(Ordering::is_le))?;
            decimal(7, 3)(value)
        };
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            percent: fields.get("percent", within)?.required()?,
            day: fields.get("entry_date", date)?.optional(),
        })
    }
}

/// Add the one line that brings the measured quantity to a share of the quantity of the bill.
pub async fn set_percent(ctx: Ctx, user: Principal, share: Share, mut change: Change) -> Result<Written, Stop> {
    let position = ctx.id("boq_position_id")?.to_owned();
    let Some((quantity, measured)) = book::quantities(&ctx.pool, &share.project, &position).await? else {
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "BOQ position is not in this project"));
    };
    if !quantity.is_positive() {
        let detail = "The position has no BOQ quantity to take a share of";
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, detail));
    }
    let target = quantity.times(share.percent)?.over(Num::HUNDRED)?.round_even(PLACES)?;
    let missing = target.minus(measured)?;
    if missing.is_zero() {
        return Ok(change.done(Reply::json(&())?, SILENT.0, SILENT.1));
    }
    let day = match share.day {
        Some(day) => day,
        None => change.now().await?.chars().take(10).collect(),
    };
    let percent = share.percent.to_string();
    let percent =
        if percent.contains('.') { percent.trim_end_matches('0').trim_end_matches('.') } else { percent.as_str() };
    let line = Line {
        entry_date: Some(Some(day)),
        location: None,
        description: Some(Some(format!("Progress set to {percent} %"))),
        length: None,
        breadth: None,
        height: None,
        number: None,
        direct_quantity: Some(Some(missing)),
        measured_by: None,
        bill_ref: None,
        notes: None,
    };
    let entry = add(&user, share.project, position, line, &mut change).await?;
    let reply = Reply::json(&entry)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

/// The entry in the path, if the user may open its project. It stays locked until the change is done.
async fn locked(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Entry, Stop> {
    let entry: Entry = sqlx::query_as(entry!("t.id = $1 FOR UPDATE"))
        .bind(ctx.id("entry_id")?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(|| refused(StatusCode::NOT_FOUND, "Measurement entry not found"))?;
    projects::check(&ctx.pool, &entry.project_id.0, user, Rule::Shared).await?;
    Ok(entry)
}

/// Note a number that is another one, not one with other digits.
fn renumber(update: &mut Update, column: &'static str, old: Option<Num>, new: Option<Num>) -> Result<(), Stop> {
    let same = match (old, new) {
        (Some(old), Some(new)) => old.compare(new)? == Ordering::Equal,
        (None, None) => true,
        _ => false,
    };
    if !same {
        update.put(column, shown(new), "::text::numeric");
    }
    Ok(())
}

pub async fn update(ctx: Ctx, user: Principal, line: Line, mut change: Change) -> Result<Written, Stop> {
    let mut entry = locked(&ctx, &user, &mut change).await?;
    if entry.check_status == "checked" {
        let detail = "A checked measurement is part of the record; set it back to unchecked first";
        return Err(refused(StatusCode::CONFLICT, detail));
    }
    let mut update = Update::new(TABLE);
    if let Some(day) = line.entry_date {
        let day = day.ok_or(Stop::Forward("a measurement without a day"))?;
        if day != entry.entry_date {
            update.put("entry_date", day.clone(), "::text::date");
        }
        entry.entry_date = day;
    }
    for (column, old, new) in [
        ("location", &mut entry.location, line.location),
        ("description", &mut entry.description, line.description),
        ("measured_by", &mut entry.measured_by, line.measured_by),
    ] {
        if let Some(new) = new.map(Option::unwrap_or_default) {
            update.set(column, old, new.clone());
            *old = new;
        }
    }
    for (column, old, new) in
        [("bill_ref", &mut entry.bill_ref, line.bill_ref), ("notes", &mut entry.notes, line.notes)]
    {
        if let Some(new) = new {
            update.set(column, old, new.clone());
            *old = new;
        }
    }
    for (column, old, new) in [
        ("length", &mut entry.length, line.length),
        ("breadth", &mut entry.breadth, line.breadth),
        ("height", &mut entry.height, line.height),
        ("number", &mut entry.number, line.number),
        ("direct_quantity", &mut entry.direct_quantity, line.direct_quantity),
    ] {
        if let Some(new) = new {
            renumber(&mut update, column, *old, new)?;
            *old = new;
        }
    }
    let quantity = quantity(&entry)?;
    renumber(&mut update, "quantity", Some(entry.quantity), Some(quantity))?;
    entry.quantity = quantity;
    update.run(&entry.id.0, change.db()).await?;
    let reply = Reply::json(&entry)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let entry = locked(&ctx, &user, &mut change).await?;
    if entry.check_status == "checked" {
        return Err(refused(StatusCode::CONFLICT, "A checked measurement cannot be deleted"));
    }
    sqlx::query("DELETE FROM oe_measurement_book_entry WHERE id = $1").bind(&entry.id.0).execute(change.db()).await?;
    Ok(change.done(Reply::empty(), SILENT.0, SILENT.1))
}

pub struct Verdict {
    status: String,
    quantity: Option<Num>,
    by: Option<String>,
}

impl Input for Verdict {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            status: fields.get("status", one_of(&["unchecked", "checked", "disputed"]))?.required()?,
            quantity: fields.get("check_quantity", decimal(18, PLACES))?.optional(),
            by: fields.get("checked_by", text(0, 255))?.optional(),
        })
    }
}

pub async fn check(ctx: Ctx, user: Principal, verdict: Verdict, mut change: Change) -> Result<Written, Stop> {
    let mut entry = locked(&ctx, &user, &mut change).await?;
    let (quantity, by, at) = if verdict.status == "unchecked" {
        (None, None, None)
    } else {
        let quantity = verdict.quantity.map(|quantity| quantity.round_even(PLACES)).transpose()?;
        let by = verdict.by.filter(|by| !by.is_empty()).unwrap_or(user.id);
        (quantity, Some(by), Some(change.now().await?))
    };
    let mut update = Update::new(TABLE);
    update.set("check_status", &entry.check_status, verdict.status.clone());
    renumber(&mut update, "check_quantity", entry.check_quantity, quantity)?;
    update.set("checked_by", &entry.checked_by, by.clone());
    if at != entry.checked_at {
        update.put("checked_at", at.clone(), "::text::timestamptz");
    }
    update.run(&entry.id.0, change.db()).await?;
    (entry.check_status, entry.check_quantity) = (verdict.status, quantity);
    (entry.checked_by, entry.checked_at) = (by, at);
    let reply = Reply::json(&entry)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}
