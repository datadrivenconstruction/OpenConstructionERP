//! A day recorded without signal: taken once however often the device sends it, and withdrawn by the
//! key the device gave it.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Reply, Stop, Update, Written,
    body::{Moment, flag, id, list, moment, record, stripped},
    json::dumps,
    new_id,
    num::{Num, Plain},
};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::{
    Line, Sheet,
    clock::iso,
    lifecycle::{passes, send},
    write::refusal,
    write_more::{Held, NewLine, NewSheet, date, instant, line, locked, open_day, sheet, write_sheet},
};

const KIND: &str = "field.time.timesheet";
const STORED: &str = "field_timesheet";
const WITHDRAWN: &str = "field_timesheet_withdrawn";
const NO_HISTORY: History = History::Silent("Python logs no activity for this");

#[derive(Serialize)]
struct Outcome {
    entry_key: String,
    outcome: &'static str,
    timesheet: Option<Sheet>,
    submitted: bool,
    detail: Option<&'static str>,
}

fn answer(change: Change, outcome: &Outcome, event: Option<Event>) -> Result<Written, Stop> {
    let events = event.map_or(Events::Silent("Python publishes an event for what is submitted only"), |event| {
        Events::Send(vec![event])
    });
    Ok(change.done(Reply::json(outcome)?, NO_HISTORY, events))
}

// ── The key ──────────────────────────────────────────────────────────────────

#[derive(sqlx::FromRow)]
struct Entry {
    id: String,
    op_kind: String,
    result_type: String,
    result_id: Option<String>,
}

/// What the key of the device stands for, and the sheet behind it.
async fn known(change: &mut Change, key: &str, project: &str) -> Result<Option<Entry>, Stop> {
    let entry: Option<Entry> = sqlx::query_as(
        "SELECT id, op_kind, result_type, result_id FROM oe_field_sync_ledger \
         WHERE client_op_id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(key)
    .bind(project)
    .fetch_optional(change.db())
    .await?;
    if entry.as_ref().is_some_and(|entry| entry.op_kind != KIND) {
        return Err(refusal(
            StatusCode::CONFLICT,
            "This entry key is already in use by another field record. \
             Record the day again so the device gives it a new key.",
        ));
    }
    Ok(entry)
}

async fn behind(change: &mut Change, entry: Option<&Entry>, project: &str) -> Result<Option<(String, Held)>, Stop> {
    let Some(id) = entry.and_then(|entry| entry.result_id.clone()) else { return Ok(None) };
    let Some(held) = locked(change.db(), &id).await? else { return Ok(None) };
    if held.project_id != project {
        return Err(refusal(StatusCode::NOT_FOUND, "No offline entry with that key on this project."));
    }
    Ok(Some((id, held)))
}

/// Point the key at what it produced. Of two requests at once the first keeps it, as in Python.
async fn keep(
    change: &mut Change,
    user: &Principal,
    entry: Option<&Entry>,
    (key, project): (&str, &str),
    (result_type, result_id): (&'static str, Option<&str>),
) -> Result<(), Stop> {
    if let Some(entry) = entry {
        let mut update = Update::new("oe_field_sync_ledger");
        update.set("result_type", &entry.result_type.as_str(), result_type);
        update.set("result_id", &entry.result_id.as_deref(), result_id);
        update.run(&entry.id, change.db()).await?;
        return Ok(());
    }
    sqlx::query(
        "INSERT INTO oe_field_sync_ledger (id, created_at, updated_at, client_op_id, project_id, user_id, op_kind, \
         result_type, result_id) SELECT $1, t, t, $2, $3, $4, $5, $6, $7 FROM clock_timestamp() t \
         ON CONFLICT (project_id, client_op_id) DO NOTHING",
    )
    .bind(new_id())
    .bind(key)
    .bind(project)
    .bind(&user.id)
    .bind(KIND)
    .bind(result_type)
    .bind(result_id)
    .execute(change.db())
    .await?;
    Ok(())
}

// ── A day arrives ────────────────────────────────────────────────────────────

pub(crate) struct OfflineDay {
    key: String,
    project: String,
    date: String,
    note: Option<String>,
    metadata: Map<String, Value>,
    lines: Vec<NewLine>,
    captured: Option<Moment>,
    device: String,
    submit: bool,
}

impl Input for OfflineDay {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            key: fields.get("entry_key", stripped(8, 128))?.required()?,
            project: fields.get("project_id", id)?.required()?,
            date: fields.get("date", date)?.required()?,
            note: fields.get("note", stripped(0, 5000))?.optional(),
            metadata: fields.get("metadata", record)?.or(Map::new())?,
            lines: fields.get("lines", list(0, 1000, line))?.or(Vec::new())?,
            captured: fields.get("captured_at", moment)?.optional(),
            device: fields.get("device", stripped(0, 120))?.optional().unwrap_or_default(),
            submit: fields.get("submit", flag)?.or(false)?,
        })
    }
}

/// What makes two lines the same. A clock time is its instant, whatever zone it was sent in.
type Key = (Option<String>, Option<String>, String, String, String, bool, Option<String>, String, Times, Employer);
type Times = (Option<i64>, Option<i64>, i64);
type Employer = (String, Option<String>);

/// Hours by their value: 8.0000 is 8.
fn bare(hours: &str) -> Result<String, Stop> {
    let number = Num::read(hours)?.ok_or(Stop::Forward("a stored number of another form"))?;
    let text = Plain(number).to_string();
    Ok(if text.contains('.') { text.trim_end_matches('0').trim_end_matches('.').to_owned() } else { text })
}

fn stored_key(line: &Line) -> Result<Key, Stop> {
    let at = |shown: &Option<String>| -> Result<Option<i64>, Stop> {
        let Some(shown) = shown else { return Ok(None) };
        let read = moment(&Value::from(shown.as_str())).and_then(|moment| instant(&moment));
        Ok(Some(read.ok_or(Stop::Forward("a stored moment of another form"))?.at))
    };
    let id = |id: &Option<oe_core::stored::Id>| id.as_ref().map(|id| id.0.clone());
    Ok((
        id(&line.resource_id),
        id(&line.equipment_id),
        bare(&line.hours)?,
        line.cost_code.clone(),
        line.wbs.clone().unwrap_or_default(),
        line.is_daywork,
        id(&line.variation_id),
        line.note.clone().unwrap_or_default(),
        (at(&line.started_at)?, at(&line.ended_at)?, line.break_minutes.unwrap_or_default().into()),
        (line.employer_kind.clone().unwrap_or_default(), id(&line.employer_subcontractor_id)),
    ))
}

fn sent_key(line: &NewLine) -> Result<Key, Stop> {
    Ok((
        line.resource.clone(),
        line.equipment.clone(),
        bare(&line.hours)?,
        line.cost_code.clone(),
        line.wbs.clone().unwrap_or_default(),
        line.is_daywork,
        line.variation.clone(),
        line.note.clone().unwrap_or_default(),
        (
            line.started.as_ref().map(|time| time.at),
            line.ended.as_ref().map(|time| time.at),
            line.break_minutes.unwrap_or_default(),
        ),
        (line.employer_kind.clone().unwrap_or_default(), line.subcontractor.clone()),
    ))
}

/// Whether the sheet already says what the device sends. What the server adds itself is left out.
fn same(stored: &Sheet, day: &OfflineDay) -> Result<bool, Stop> {
    let mut old = stored.lines.iter().map(stored_key).collect::<Result<Vec<_>, _>>()?;
    let mut new = day.lines.iter().map(sent_key).collect::<Result<Vec<_>, _>>()?;
    old.sort_unstable();
    new.sort_unstable();
    let note = |note: &Option<String>| note.clone().unwrap_or_default();
    Ok(stored.date == day.date && note(&stored.note) == note(&day.note) && old == new)
}

pub(crate) async fn record_offline_entry(
    ctx: Ctx,
    user: Principal,
    mut day: OfflineDay,
    mut change: Change,
) -> Result<Written, Stop> {
    for line in &day.lines {
        line.one_of_two()?;
    }
    let entry = known(&mut change, &day.key, &day.project).await?;
    if entry.as_ref().is_some_and(|entry| entry.result_type == WITHDRAWN) {
        return Err(refusal(
            StatusCode::CONFLICT,
            "This day was withdrawn on the device, so it was not recorded again. \
             Enter it as a new day if the hours were real.",
        ));
    }
    let behind = behind(&mut change, entry.as_ref(), &day.project).await?;
    if let Some((id, held)) = &behind {
        let stored = sheet(change.db(), id).await?;
        let past_draft = held.status != "draft";
        if same(&stored, &day)? {
            let outcome = Outcome {
                entry_key: day.key,
                outcome: "replayed",
                timesheet: Some(stored),
                submitted: past_draft,
                detail: None,
            };
            return answer(change, &outcome, None);
        }
        if past_draft {
            return Err(refusal(
                StatusCode::CONFLICT,
                format!(
                    "This day is already '{}' in the office, so the correction made on the device was not applied. \
                     An approved timesheet is corrected by reversing it.",
                    held.status
                ),
            ));
        }
    }

    let now = change.now().await?;
    let arrival = json!({
        "entry_key": day.key,
        "captured_at": day.captured.as_ref().map(Moment::iso),
        "synced_at": iso(&now),
        "device": day.device,
    });
    day.metadata.insert("offline".to_owned(), arrival);
    let (id, outcome) = if let Some((id, held)) = behind {
        rewrite(&mut change, &id, held, &day).await?;
        (id, "updated")
    } else {
        let new = NewSheet {
            project: day.project.clone(),
            date: day.date,
            note: day.note,
            metadata: day.metadata,
            lines: day.lines,
            regime: None,
        };
        let id = write_sheet(&mut change, &user, &new).await?;
        keep(&mut change, &user, entry.as_ref(), (&day.key, &day.project), (STORED, Some(&id))).await?;
        (id, "created")
    };

    let mut stored = sheet(change.db(), &id).await?;
    let (mut event, mut detail) = (None, None);
    if day.submit {
        if !stored.lines.is_empty() && passes(&ctx, change.db(), &stored).await? {
            event = Some(send(&mut change, &user, &stored).await?);
            stored = sheet(change.db(), &id).await?;
        } else {
            detail = Some("Stored as a draft: validation must pass before it can be submitted.");
        }
    }
    let outcome = Outcome { entry_key: day.key, outcome, timesheet: Some(stored), submitted: event.is_some(), detail };
    answer(change, &outcome, event)
}

/// The day as the device has it now takes the place of the draft.
async fn rewrite(change: &mut Change, id: &str, held: Held, day: &OfflineDay) -> Result<(), Stop> {
    open_day(change.db(), &held.project_id, &held.date).await?;
    if day.date != held.date {
        open_day(change.db(), &held.project_id, &day.date).await?;
    }
    sqlx::query("DELETE FROM oe_field_time_line WHERE timesheet_id = $1").bind(id).execute(change.db()).await?;
    for line in &day.lines {
        line.insert(change.db(), id).await?;
    }
    let mut metadata = held.metadata.0;
    metadata.extend(day.metadata.clone());
    let mut update = Update::new("oe_field_time_timesheet");
    update.put("date", day.date.clone(), "::date");
    update.put("note", day.note.clone(), "");
    update.put("metadata", dumps(&Value::Object(metadata)), "::text::json");
    update.run(id, change.db()).await?;
    Ok(())
}

// ── A day is withdrawn ───────────────────────────────────────────────────────

pub(crate) struct Withdrawal {
    key: String,
    project: String,
}

impl Input for Withdrawal {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            key: fields.get("entry_key", stripped(8, 128))?.required()?,
            project: fields.get("project_id", id)?.required()?,
        })
    }
}

/// A key nobody knows is remembered too: the withdrawal may overtake the day it takes back.
pub(crate) async fn withdraw_offline_entry(
    _: Ctx,
    user: Principal,
    day: Withdrawal,
    mut change: Change,
) -> Result<Written, Stop> {
    let entry = known(&mut change, &day.key, &day.project).await?;
    let mut detail = None;
    if entry.as_ref().is_some_and(|entry| entry.result_type == WITHDRAWN) {
        detail = Some("Already withdrawn.");
    } else {
        if let Some((id, held)) = behind(&mut change, entry.as_ref(), &day.project).await? {
            if held.status != "draft" {
                return Err(refusal(
                    StatusCode::CONFLICT,
                    format!(
                        "This day is already '{}' in the office, so the device cannot withdraw it. \
                         An approved timesheet is corrected by reversing it.",
                        held.status
                    ),
                ));
            }
            open_day(change.db(), &held.project_id, &held.date).await?;
            sqlx::query("DELETE FROM oe_field_time_line WHERE timesheet_id = $1")
                .bind(&id)
                .execute(change.db())
                .await?;
            sqlx::query("DELETE FROM oe_field_time_timesheet WHERE id = $1").bind(&id).execute(change.db()).await?;
        }
        keep(&mut change, &user, entry.as_ref(), (&day.key, &day.project), (WITHDRAWN, None)).await?;
    }
    let outcome = Outcome { entry_key: day.key, outcome: "withdrawn", timesheet: None, submitted: false, detail };
    answer(change, &outcome, None)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hours_by_their_value() {
        for (sent, kept) in [("8.0000", "8"), ("8", "8"), ("10", "10"), ("7.50", "7.5"), ("0.0000", "0")] {
            assert_eq!(bare(sent).unwrap(), kept);
        }
    }
}
