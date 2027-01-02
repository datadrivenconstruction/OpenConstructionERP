//! An activity put on hold with the work it still has, and taken up again.

use std::collections::HashSet;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{stripped, text},
    json,
    num::Num,
    text::{day, is_id},
};
use serde_json::{Value, json};

use crate::{
    activity::number,
    events::{event, opened},
};

const UNRECORDED: History = History::Silent("Python writes no history for this change");

pub(crate) fn routes(module: Module) -> Module {
    let by_record = Access::NoProject {
        permission: Some("schedule.update"),
        reason: "the handler checks the project of the record",
    };
    module
        .write_body(
            "suspend_activity",
            Method::POST,
            "/api/v1/schedule/activities/{activity_id}/suspend/",
            by_record,
            State::On,
            suspend_activity,
        )
        .write_body(
            "resume_activity",
            Method::POST,
            "/api/v1/schedule/activities/{activity_id}/resume/",
            by_record,
            State::On,
            resume_activity,
        )
}

/// `WorkCalendar` of `progress_math.py`: the working days of the week, Monday first, and the holidays.
pub(crate) struct Calendar {
    week: [bool; 7],
    holidays: HashSet<String>,
}

const UNREADABLE: Stop = Stop::Forward("a calendar that Python reads in its own way");

impl Calendar {
    pub(crate) fn read(stored: Option<(String, String)>) -> Result<Self, Stop> {
        let mut calendar = Self { week: [true, true, true, true, true, false, false], holidays: HashSet::new() };
        let Some((work_days, holidays)) = stored else { return Ok(calendar) };
        let listed = json::list(&work_days)?;
        if !listed.is_empty() {
            calendar.week = [false; 7];
        }
        for entry in listed {
            let at = entry.as_u64().and_then(|at| usize::try_from(at).ok()).filter(|at| *at < 7).ok_or(UNREADABLE)?;
            calendar.week[at] = true;
        }
        for entry in json::texts(&holidays)? {
            day(&entry).ok_or(UNREADABLE)?;
            calendar.holidays.insert(entry);
        }
        Ok(calendar)
    }

    /// Day by day from the start until it is `done`: the working days passed, and the day reached.
    pub(crate) fn walk(&self, start: &str, done: impl Fn(i64, &str) -> bool) -> Result<(i64, String), Stop> {
        let mut at = day(start).ok_or(UNREADABLE)?;
        let (mut worked, mut shown) = (0, start.to_owned());
        while !done(worked, &shown) {
            at = at.next_day().ok_or(UNREADABLE)?;
            shown = at.to_string();
            let weekday = usize::from(at.weekday().number_days_from_monday());
            worked += i64::from(self.week[weekday] && !self.holidays.contains(&shown));
        }
        Ok((worked, shown))
    }

    /// `working_days_between`: those after the start, up to and with the end.
    pub(crate) fn between(&self, start: &str, end: &str) -> Result<i64, Stop> {
        day(end).ok_or(UNREADABLE)?;
        Ok(self.walk(start, |_, at| at >= end)?.0)
    }

    /// `add_working_days`
    pub(crate) fn after(&self, start: &str, days: i64) -> Result<String, Stop> {
        Ok(self.walk(start, |worked, _| worked >= days)?.1)
    }
}

/// `remaining_from_pct`: the share that is open, of the working days, half up. The percent counts
/// with three decimals.
fn remaining(days: i64, percent: f64) -> Result<i32, Stop> {
    let thousandths = Num::of_float(percent)?.round(3)?.times(Num::new(1000, 0))?.float()?;
    // At most 100 000, and a whole number.
    #[allow(clippy::cast_possible_truncation)]
    let open = 100_000 - (thousandths.round() as i64).clamp(0, 100_000);
    let days = days.checked_mul(open).ok_or(UNREADABLE)?;
    i32::try_from((days * 2 + 100_000) / 200_000).map_err(|_| UNREADABLE)
}

#[derive(sqlx::FromRow)]
struct Held {
    status: String,
    progress_pct: String,
    start_date: String,
    end_date: String,
    remaining_duration: Option<i32>,
    calendar_id: Option<String>,
    data_date: Option<String>,
}

impl Held {
    async fn of(change: &mut Change, id: &str) -> Result<Self, Stop> {
        Ok(sqlx::query_as(
            "SELECT a.status, a.progress_pct, a.start_date, a.end_date, a.remaining_duration, a.calendar_id, \
             s.data_date FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON s.id = a.schedule_id \
             WHERE a.id = $1",
        )
        .bind(id)
        .fetch_one(change.db())
        .await?)
    }

    async fn calendar(&self, change: &mut Change) -> Result<Calendar, Stop> {
        let Some(id) = &self.calendar_id else { return Calendar::read(None) };
        let stored =
            sqlx::query_as("SELECT work_days::text, holidays::text FROM oe_schedule_advanced_calendar WHERE id = $1")
                .bind(id)
                .fetch_optional(change.db())
                .await?;
        Calendar::read(stored)
    }

    /// The day that was sent, or the data date of the programme, or the start.
    fn when(&self, sent: Option<String>) -> String {
        let data_date = self.data_date.clone();
        [sent, data_date].into_iter().flatten().find(|day| !day.is_empty()).unwrap_or_else(|| self.start_date.clone())
    }
}

/// `_activity_state`
pub(crate) async fn state(change: &mut Change, id: &str) -> Result<Reply, Stop> {
    #[derive(sqlx::FromRow, serde::Serialize)]
    struct Shown {
        id: String,
        schedule_id: String,
        status: String,
        #[serde(serialize_with = "share")]
        progress_pct: String,
        percent_complete_type: String,
        remaining_duration: Option<i32>,
        start_date: String,
        end_date: String,
        calendar_id: Option<String>,
        suspended_at: Option<String>,
        resumed_at: Option<String>,
        suspend_reason: Option<String>,
    }
    fn share<S: serde::Serializer>(text: &str, out: S) -> Result<S::Ok, S::Error> {
        out.serialize_f64(number(text).unwrap_or(0.0))
    }
    let row: Shown = sqlx::query_as(
        "SELECT id, schedule_id, status, progress_pct, percent_complete_type, remaining_duration, start_date, \
         end_date, calendar_id, suspended_at, resumed_at, suspend_reason FROM oe_schedule_activity WHERE id = $1",
    )
    .bind(id)
    .fetch_one(change.db())
    .await?;
    number(&row.progress_pct)?;
    if row.calendar_id.as_deref().is_some_and(|id| !is_id(id)) {
        return Err(Stop::Forward("an id in another form"));
    }
    Reply::json(&row)
}

struct Suspension {
    reason: String,
    on: Option<String>,
}

impl Input for Suspension {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["reason", "effective_date"])?;
        Ok(Self {
            reason: fields.get("reason", stripped(0, 2000))?.or(String::new())?,
            on: fields.get("effective_date", stripped(0, 40))?.optional(),
        })
    }
}

async fn suspend_activity(ctx: Ctx, user: Principal, new: Suspension, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("activity_id")?;
    let (schedule, _) = opened(&ctx, &user, &mut change, id).await?;
    let held = Held::of(&mut change, id).await?;
    if !["in_progress", "not_started"].contains(&held.status.as_str()) {
        return Err(Stop::Forward("an activity that cannot be held, which Python says"));
    }
    let calendar = held.calendar(&mut change).await?;
    let left = match held.remaining_duration {
        Some(left) => left,
        None => remaining(calendar.between(&held.start_date, &held.end_date)?, number(&held.progress_pct)?)?,
    };
    let when = held.when(new.on);
    let mut update = Update::new("oe_schedule_activity");
    update.put("status", "suspended", "");
    update.put("remaining_duration", left, "");
    update.put("suspended_at", when.clone(), "");
    update.put("suspend_reason", new.reason, "");
    update.put("resumed_at", None::<String>, "");
    update.run(id, change.db()).await?;
    let data = json!({"activity_id": id, "effective_date": when});
    let events = vec![event("schedule.activity.suspended", &schedule, data)];
    let reply = state(&mut change, id).await?;
    Ok(change.done(reply, UNRECORDED, Events::Send(events)))
}

struct Resumption(Option<String>);

impl Input for Resumption {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["effective_date"])?;
        let on = |value: &Value| text(0, 40)(value);
        Ok(Self(fields.get("effective_date", on)?.optional()))
    }
}

async fn resume_activity(ctx: Ctx, user: Principal, new: Resumption, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("activity_id")?;
    let (schedule, _) = opened(&ctx, &user, &mut change, id).await?;
    let held = Held::of(&mut change, id).await?;
    if held.status != "suspended" {
        return Err(Stop::Forward("an activity that is not held, which Python says"));
    }
    let calendar = held.calendar(&mut change).await?;
    let when = held.when(new.0);
    let head = |text: &str| -> Result<String, Stop> {
        let head: String = text.chars().take(10).collect();
        day(&head).map(|_| head).ok_or(Stop::Forward("a day that Python reads or refuses"))
    };
    // The work goes on from the later of the start and the day it is taken up.
    let from = head(&held.start_date)?.max(head(&when)?);
    let end = calendar.after(&from, held.remaining_duration.unwrap_or(0).into())?;
    let mut update = Update::new("oe_schedule_activity");
    update.put("status", if number(&held.progress_pct)? > 0.0 { "in_progress" } else { "not_started" }, "");
    update.put("resumed_at", when.clone(), "");
    update.put("end_date", end.clone(), "");
    update.run(id, change.db()).await?;
    let data = json!({"activity_id": id, "effective_date": when, "end_date": end});
    let events = vec![event("schedule.activity.resumed", &schedule, data)];
    let reply = state(&mut change, id).await?;
    Ok(change.done(reply, UNRECORDED, Events::Send(events)))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The values are those of `progress_math.py`.
    #[test]
    fn working_days_count_as_in_python() {
        let week = Calendar::read(None).unwrap();
        assert_eq!(week.between("2026-03-02", "2026-03-06").unwrap(), 4);
        assert_eq!(week.between("2026-03-06", "2026-03-02").unwrap(), 0);
        assert_eq!(week.after("2026-03-06", 1).unwrap(), "2026-03-09");
        assert_eq!(week.after("2026-03-07", 0).unwrap(), "2026-03-07");
        let own = Calendar::read(Some(("[6, 0]".into(), "[\"2026-03-08\"]".into()))).unwrap();
        assert_eq!(own.after("2026-03-06", 2).unwrap(), "2026-03-15");
        assert!(Calendar::read(Some(("[7]".into(), "[]".into()))).is_err());
        assert_eq!(remaining(9, 50.0).unwrap(), 5);
        assert_eq!(remaining(10, 33.3335).unwrap(), 7);
        assert_eq!(remaining(10, 120.0).unwrap(), 0);
    }
}
