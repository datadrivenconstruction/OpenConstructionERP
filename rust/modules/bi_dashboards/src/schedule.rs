//! When a report is made again: a schedule of a report, and that of a dashboard filed as a snapshot.

use http::{Method, StatusCode};
use oe_core::{
    Change, Ctx, Fields, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{flag, id, list, one_of, text, whole},
    json, moment, new_id,
    stored::{Id, Record, Stored, failed},
};
use serde_json::{Value, json};
use sqlx::{FromRow, PgConnection};
use time::{Date, Duration, Month, OffsetDateTime, Time};

use crate::{
    Schedule,
    write::{Born, LONG, allowed, answer, by, listed, missing, object, records, refusal, written},
};

pub(crate) fn routes(module: Module) -> Module {
    let schedule = by("bi.report.schedule");
    module
        .write_body(
            "create_schedule",
            Method::POST,
            "/api/v1/bi-dashboards/report-schedules",
            schedule,
            State::On,
            create_schedule,
        )
        .write_body(
            "update_schedule",
            Method::PATCH,
            "/api/v1/bi-dashboards/report-schedules/{schedule_id}",
            schedule,
            State::On,
            update_schedule,
        )
        .write_body(
            "schedule_dashboard_snapshot",
            Method::POST,
            "/api/v1/bi-dashboards/dashboards/{dashboard_id}/snapshot-schedule",
            schedule,
            State::On,
            schedule_snapshot,
        )
}

const CLOCK: Stop = Stop::Forward("a time or a frequency Python knows more about");

/// `compute_next_run_at`. An unknown frequency and a time that is none are left to Python.
fn next_run(
    now: OffsetDateTime,
    frequency: &str,
    at: &str,
    day_of_week: Option<i32>,
    day_of_month: Option<i32>,
) -> Result<String, Stop> {
    let (hour, minute) = at.split_once(':').ok_or(CLOCK)?;
    let part = |text: &str| text.parse::<u8>().map_err(|_| CLOCK);
    let clock = Time::from_hms(part(hour)?, part(minute)?, 0).map_err(|_| CLOCK)?;
    let today = now.date();
    let past = |day: Date| day.with_time(clock).assume_utc() <= now;
    let of_month = |year: i32, month: Month| {
        let day = u8::try_from(day_of_month.unwrap_or(1)).map_err(|_| CLOCK)?;
        Date::from_calendar_date(year, month, day.min(month.length(year))).map_err(|_| CLOCK)
    };
    let day = match frequency {
        "daily" if past(today) => today + Duration::DAY,
        "daily" => today,
        "weekly" => {
            let ahead = day_of_week.unwrap_or(0) - i32::from(today.weekday().number_days_from_monday());
            let day = today + Duration::days(ahead.rem_euclid(7).into());
            if past(day) { day + Duration::WEEK } else { day }
        }
        "monthly" => {
            let day = of_month(today.year(), today.month())?;
            if past(day) {
                let month = today.month().next();
                of_month(today.year() + i32::from(month == Month::January), month)?
            } else {
                day
            }
        }
        "quarterly" => match today.month() {
            Month::January | Month::February | Month::March => of_month(today.year(), Month::April)?,
            Month::April | Month::May | Month::June => of_month(today.year(), Month::July)?,
            Month::July | Month::August | Month::September => of_month(today.year(), Month::October)?,
            _ => of_month(today.year() + 1, Month::January)?,
        },
        _ => return Err(CLOCK),
    };
    Ok(format!("{day}T{:02}:{:02}:00Z", clock.hour(), clock.minute()))
}

/// `HH:MM` as the pattern has it.
fn clock(value: &Value) -> Option<String> {
    let text = value.as_str()?;
    let digits = |at: std::ops::Range<usize>| text.as_bytes()[at].iter().all(u8::is_ascii_digit);
    (text.len() == 5 && text.as_bytes()[2] == b':' && digits(0..2) && digits(3..5)).then(|| text.to_owned())
}

fn number(least: i64, most: i64) -> impl Fn(&Value) -> Option<i32> {
    move |value| whole(least, most)(value).and_then(|number| i32::try_from(number).ok())
}

pub struct NewSchedule {
    report: String,
    frequency: String,
    day_of_week: Option<i32>,
    day_of_month: Option<i32>,
    at: String,
    timezone: String,
    recipients: Vec<Record>,
    enabled: bool,
    overrides: Record,
    project: Option<String>,
}

impl Input for NewSchedule {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            report: fields.get("report_definition_id", id)?.required()?,
            frequency: fields.get("frequency", text(0, LONG))?.or("daily".to_owned())?,
            day_of_week: fields.get("day_of_week", number(0, 6))?.optional(),
            day_of_month: fields.get("day_of_month", number(1, 31))?.optional(),
            at: fields.get("time_of_day", clock)?.or("08:00".to_owned())?,
            timezone: fields.get("timezone", text(0, LONG))?.or("UTC".to_owned())?,
            recipients: fields.get("recipients_json", records)?.or(Vec::new())?,
            enabled: fields.get("enabled", flag)?.or(true)?,
            overrides: fields.get("filter_overrides_json", object)?.or(Record::new())?,
            project: fields.get("project_id", id)?.optional(),
        })
    }
}

/// Refuse unless the report is the caller's or the caller is an administrator.
async fn own_report(db: &mut PgConnection, report: &str, user: &Principal) -> Result<(), Stop> {
    let owner: Option<Option<String>> =
        sqlx::query_scalar("SELECT owner_user_id FROM oe_bi_dashboards_report_definition WHERE id = $1")
            .bind(report)
            .fetch_optional(db)
            .await?;
    match owner {
        Some(owner) if owner.as_deref() == Some(user.id.as_str()) || user.is_admin() => Ok(()),
        _ => Err(missing("Report not found")),
    }
}

async fn insert(db: &mut PgConnection, new: NewSchedule) -> Result<Schedule, Stop> {
    let next = next_run(OffsetDateTime::now_utc(), &new.frequency, &new.at, new.day_of_week, new.day_of_month)?;
    let id = new_id();
    let born: Born = sqlx::query_as(concat!(
        "INSERT INTO oe_bi_dashboards_report_schedule (id, created_at, updated_at, report_definition_id, frequency, \
         day_of_week, day_of_month, time_of_day, timezone, recipients_json, enabled, next_run_at, \
         filter_overrides_json, project_id) SELECT $1, now, now, $2, $3, $4, $5, $6, $7, $8::text::json, $9, \
         $10::text::timestamptz, $11::text::json, $12 FROM clock_timestamp() now RETURNING ",
        moment!("created_at"),
        " AS created_at, ",
        moment!("updated_at"),
        " AS updated_at"
    ))
    .bind(&id)
    .bind(&new.report)
    .bind(&new.frequency)
    .bind(new.day_of_week)
    .bind(new.day_of_month)
    .bind(&new.at)
    .bind(&new.timezone)
    .bind(listed(&new.recipients))
    .bind(new.enabled)
    .bind(&next)
    .bind(written(&new.overrides))
    .bind(new.project.as_deref())
    .fetch_one(db)
    .await?;
    Ok(Schedule {
        id: Id(id),
        report_definition_id: Id(new.report),
        frequency: new.frequency,
        day_of_week: new.day_of_week,
        day_of_month: new.day_of_month,
        time_of_day: new.at,
        timezone: new.timezone,
        recipients_json: Stored(new.recipients),
        enabled: new.enabled,
        last_run_at: None,
        next_run_at: Some(next),
        filter_overrides_json: Stored(new.overrides),
        project_id: new.project.map(Id),
        created_at: born.created_at,
        updated_at: born.updated_at,
    })
}

async fn create_schedule(ctx: Ctx, user: Principal, new: NewSchedule, mut change: Change) -> Result<Written, Stop> {
    own_report(change.db(), &new.report, &user).await?;
    allowed(&ctx, new.project.as_deref(), &user).await?;
    let row = insert(change.db(), new).await?;
    let reply = Reply::json(&row)?.created();
    Ok(answer(change, reply))
}

/// Every field as `exclude_unset` sends it. A `null` changes nothing, yet the next run is worked out with it.
pub struct ScheduleChange {
    frequency: Option<Option<String>>,
    day_of_week: Option<Option<i32>>,
    day_of_month: Option<Option<i32>>,
    at: Option<Option<String>>,
    timezone: Option<String>,
    recipients: Option<Vec<Record>>,
    enabled: Option<bool>,
    overrides: Option<Record>,
    project: Option<String>,
}

impl Input for ScheduleChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            frequency: fields.get("frequency", text(0, LONG))?.sent(),
            day_of_week: fields.get("day_of_week", number(0, 6))?.sent(),
            day_of_month: fields.get("day_of_month", number(1, 31))?.sent(),
            at: fields.get("time_of_day", clock)?.sent(),
            timezone: fields.get("timezone", text(0, LONG))?.optional(),
            recipients: fields.get("recipients_json", records)?.optional(),
            enabled: fields.get("enabled", flag)?.optional(),
            overrides: fields.get("filter_overrides_json", object)?.optional(),
            project: fields.get("project_id", id)?.optional(),
        })
    }
}

impl ScheduleChange {
    /// The next run, if one of its fields was sent.
    fn next(&self, row: &Schedule) -> Result<Option<String>, Stop> {
        if self.frequency.is_none() && self.at.is_none() && self.day_of_week.is_none() && self.day_of_month.is_none() {
            return Ok(None);
        }
        let frequency = match &self.frequency {
            Some(sent) => sent.as_deref().ok_or(CLOCK)?,
            None => &row.frequency,
        };
        // A time that cannot be read is eight o'clock.
        let at = self.at.as_ref().map_or(row.time_of_day.as_str(), |sent| sent.as_deref().unwrap_or("08:00"));
        next_run(
            OffsetDateTime::now_utc(),
            frequency,
            at,
            self.day_of_week.unwrap_or(row.day_of_week),
            self.day_of_month.unwrap_or(row.day_of_month),
        )
        .map(Some)
    }
}

const SCHEDULE: &str = concat!(
    "SELECT s.id, s.report_definition_id, s.frequency, s.day_of_week, s.day_of_month, s.time_of_day, s.timezone, ",
    "s.recipients_json::text AS recipients_json, s.enabled, ",
    moment!("s.last_run_at"),
    " AS last_run_at, ",
    moment!("s.next_run_at"),
    " AS next_run_at, s.filter_overrides_json::text AS filter_overrides_json, s.project_id, ",
    moment!("s.created_at"),
    " AS created_at, ",
    moment!("s.updated_at"),
    " AS updated_at FROM oe_bi_dashboards_report_schedule s WHERE s.id = $1 FOR UPDATE"
);

async fn update_schedule(ctx: Ctx, user: Principal, sent: ScheduleChange, mut change: Change) -> Result<Written, Stop> {
    let schedule = ctx.id("schedule_id")?;
    let row: Option<Schedule> =
        sqlx::query_as(SCHEDULE).bind(schedule).fetch_optional(change.db()).await.map_err(failed)?;
    let mut row = row.ok_or_else(|| missing("Schedule not found"))?;
    own_report(change.db(), &row.report_definition_id.0, &user).await?;
    allowed(&ctx, sent.project.as_deref(), &user).await?;
    let next = sent.next(&row)?;
    let mut update = Update::new("oe_bi_dashboards_report_schedule");
    if let Some(frequency) = sent.frequency.flatten() {
        update.set("frequency", &row.frequency, frequency.clone());
        row.frequency = frequency;
    }
    if let Some(day) = sent.day_of_week.flatten() {
        update.set("day_of_week", &row.day_of_week, Some(day));
        row.day_of_week = Some(day);
    }
    if let Some(day) = sent.day_of_month.flatten() {
        update.set("day_of_month", &row.day_of_month, Some(day));
        row.day_of_month = Some(day);
    }
    if let Some(at) = sent.at.flatten() {
        update.set("time_of_day", &row.time_of_day, at.clone());
        row.time_of_day = at;
    }
    if let Some(timezone) = sent.timezone {
        update.set("timezone", &row.timezone, timezone.clone());
        row.timezone = timezone;
    }
    if let Some(recipients) = sent.recipients {
        if row.recipients_json.0 != recipients {
            update.put("recipients_json", listed(&recipients), "::text::json");
        }
        row.recipients_json = Stored(recipients);
    }
    if let Some(enabled) = sent.enabled {
        update.set("enabled", &row.enabled, enabled);
        row.enabled = enabled;
    }
    if let Some(next) = next {
        if row.next_run_at.as_ref() != Some(&next) {
            update.put("next_run_at", next.clone(), "::text::timestamptz");
        }
        row.next_run_at = Some(next);
    }
    if let Some(overrides) = sent.overrides {
        if row.filter_overrides_json.0 != overrides {
            update.put("filter_overrides_json", written(&overrides), "::text::json");
        }
        row.filter_overrides_json = Stored(overrides);
    }
    if let Some(project) = sent.project {
        if row.project_id.as_ref().is_none_or(|old| old.0 != project) {
            update.put("project_id", project.clone(), "");
        }
        row.project_id = Some(Id(project));
    }
    if let Some(at) = update.run(schedule, change.db()).await? {
        row.updated_at = at;
    }
    let reply = Reply::json(&row)?;
    Ok(answer(change, reply))
}

// ── A dashboard filed as a snapshot ────────────────────────────────────────

pub struct NewSnapshot {
    project: String,
    frequency: String,
    day_of_week: Option<i32>,
    day_of_month: Option<i32>,
    at: String,
    in_digest: bool,
    recipients: Vec<String>,
}

impl Input for NewSnapshot {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let monday = fields.get("day_of_week", number(0, 6))?.sent().unwrap_or(Some(0));
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            frequency: fields.get("frequency", one_of(&["daily", "weekly", "monthly"]))?.or("weekly".to_owned())?,
            day_of_week: monday,
            day_of_month: fields.get("day_of_month", number(1, 31))?.optional(),
            at: fields.get("time_of_day", clock)?.or("07:00".to_owned())?,
            in_digest: fields.get("include_in_digest", flag)?.or(false)?,
            recipients: fields.get("recipient_user_ids", list(0, 50, id))?.or(Vec::new())?,
        })
    }
}

#[derive(FromRow)]
struct Board {
    name: String,
    description: String,
    owner_user_id: Option<String>,
    scope: String,
    project_id: Option<String>,
}

/// Who may read a dashboard may have it filed: its owner, everybody where it is common, and who sees
/// the project where it belongs to one.
async fn readable(ctx: &Ctx, db: &mut PgConnection, dashboard: &str, user: &Principal) -> Result<Board, Stop> {
    let board: Option<Board> = sqlx::query_as(
        "SELECT name, description, owner_user_id, scope, project_id FROM oe_bi_dashboards_dashboard WHERE id = $1",
    )
    .bind(dashboard)
    .fetch_optional(db)
    .await?;
    let board = board.ok_or_else(|| missing("Dashboard not found"))?;
    if board.owner_user_id.as_deref() == Some(user.id.as_str()) || user.is_admin() {
        return Ok(board);
    }
    match board.scope.as_str() {
        "global" | "role" => {}
        "project" => {
            let project = board.project_id.as_deref();
            let project = project.ok_or(Stop::Forward("a dashboard of a project that names none"))?;
            allowed(ctx, Some(project), user).await?;
        }
        _ => return Err(missing("Dashboard not found")),
    }
    Ok(board)
}

/// The snapshot report of a dashboard for a project, made on first use.
async fn snapshot_report(
    db: &mut PgConnection,
    dashboard: &str,
    board: &Board,
    new: &NewSnapshot,
    user: &Principal,
) -> Result<String, Stop> {
    let hex = |id: &str, digits: usize| id.chars().filter(|c| *c != '-').take(digits).collect::<String>();
    let code = format!("snapshot_{}_{}", hex(dashboard, 12), hex(&new.project, 8));
    let spec = json!({
        "kind": "dashboard_snapshot",
        "dashboard_id": dashboard,
        "project_id": new.project,
        "include_in_digest": new.in_digest,
    });
    let existing: Option<(String, String)> = sqlx::query_as(
        "SELECT id, query_spec_json::text FROM oe_bi_dashboards_report_definition WHERE code = $1 FOR UPDATE",
    )
    .bind(&code)
    .fetch_optional(&mut *db)
    .await?;
    if let Some((report, stored)) = existing {
        if Value::Object(json::record(&stored)?) != spec {
            let mut update = Update::new("oe_bi_dashboards_report_definition");
            update.put("query_spec_json", json::dumps(&spec), "::text::json");
            update.run(&report, db).await?;
        }
        return Ok(report);
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_bi_dashboards_report_definition (id, created_at, updated_at, code, name, description, \
         owner_user_id, source_modules, query_spec_json, output_format, scope, project_id) \
         SELECT $1, now, now, $2, $3, $4, $5, '[\"oe_bi_dashboards\"]'::json, $6::text::json, 'pdf', 'personal', $7 \
         FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(code)
    .bind(&board.name)
    .bind(&board.description)
    .bind(&user.id)
    .bind(json::dumps(&spec))
    .bind(&new.project)
    .execute(db)
    .await?;
    Ok(id)
}

/// Of `$2`, those who neither belong to the project nor are an active administrator, as they were named.
const OUTSIDERS: &str = "SELECT r.id FROM unnest($2::text[]) WITH ORDINALITY r(id, place) \
    WHERE NOT EXISTS (SELECT 1 FROM oe_projects_project p WHERE p.id = $1 AND p.owner_id = r.id) \
    AND NOT EXISTS (SELECT 1 FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                    WHERE t.project_id = $1 AND m.user_id = r.id) \
    AND NOT EXISTS (SELECT 1 FROM oe_users_user u WHERE u.id = r.id AND u.role = 'admin' AND u.is_active) \
    ORDER BY r.place";

async fn schedule_snapshot(ctx: Ctx, user: Principal, new: NewSnapshot, mut change: Change) -> Result<Written, Stop> {
    let dashboard = ctx.id("dashboard_id")?;
    let board = readable(&ctx, change.db(), dashboard, &user).await?;
    allowed(&ctx, Some(&new.project), &user).await?;
    let report = snapshot_report(change.db(), dashboard, &board, &new, &user).await?;
    let recipients = if new.recipients.is_empty() { vec![user.id.clone()] } else { new.recipients };
    let outsiders: Vec<String> =
        sqlx::query_scalar(OUTSIDERS).bind(&new.project).bind(&recipients).fetch_all(change.db()).await?;
    if !outsiders.is_empty() {
        let detail = json!({"code": "recipients_not_members", "user_ids": outsiders});
        return Err(refusal(StatusCode::UNPROCESSABLE_ENTITY, detail));
    }
    let to = |user: String| Record::from_iter([("user_id".to_owned(), Value::String(user))]);
    let schedule = NewSchedule {
        report,
        day_of_week: new.day_of_week.filter(|_| new.frequency == "weekly"),
        day_of_month: new.day_of_month.filter(|_| new.frequency == "monthly"),
        frequency: new.frequency,
        at: new.at,
        timezone: "UTC".to_owned(),
        recipients: recipients.into_iter().map(to).collect(),
        enabled: true,
        overrides: Record::new(),
        project: Some(new.project),
    };
    let row = insert(change.db(), schedule).await?;
    let reply = Reply::json(&row)?.created();
    Ok(answer(change, reply))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn at_hour(year: i32, month: Month, day: u8, hour: u8) -> OffsetDateTime {
        let clock = Time::from_hms(hour, 0, 0).unwrap();
        Date::from_calendar_date(year, month, day).unwrap().with_time(clock).assume_utc()
    }

    #[test]
    fn the_next_run_is_after_now() {
        // A Saturday, at the very minute of the schedule.
        let now = at_hour(2027, Month::January, 30, 8);
        let next = |frequency: &str, at: &str, week, month| next_run(now, frequency, at, week, month).unwrap();
        assert_eq!(next("daily", "08:00", None, None), "2027-01-31T08:00:00Z");
        assert_eq!(next("daily", "08:01", None, None), "2027-01-30T08:01:00Z");
        assert_eq!(next("weekly", "08:00", Some(5), None), "2027-02-06T08:00:00Z");
        assert_eq!(next("weekly", "07:00", None, None), "2027-02-01T07:00:00Z");
        assert_eq!(next("monthly", "07:30", None, Some(30)), "2027-02-28T07:30:00Z");
        assert_eq!(next("monthly", "07:30", None, Some(31)), "2027-01-31T07:30:00Z");
        assert_eq!(next("quarterly", "07:30", None, Some(31)), "2027-04-30T07:30:00Z");
        for (frequency, at) in [("hourly", "08:00"), ("daily", "24:00"), ("daily", "08:60")] {
            assert!(next_run(now, frequency, at, None, None).is_err());
        }
        let december = at_hour(2026, Month::December, 15, 12);
        assert_eq!(next_run(december, "monthly", "08:00", None, None).unwrap(), "2027-01-01T08:00:00Z");
        assert_eq!(next_run(december, "quarterly", "08:00", None, None).unwrap(), "2027-01-01T08:00:00Z");
    }

    #[test]
    fn a_time_of_day_has_five_signs() {
        assert!(clock(&json!("99:99")).is_some());
        for odd in ["8:00", "08:00\n", "0٨:00", "08-00", "ab:cd"] {
            assert!(clock(&json!(odd)).is_none());
        }
    }
}
