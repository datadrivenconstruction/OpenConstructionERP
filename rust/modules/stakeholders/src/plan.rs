//! The communication plan, what falls due in it, and the events that were held.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Stop, ask,
    stored::{Id, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, PgConnection};
use time::{Date, Duration};

use crate::{
    framework::{Context, Framework, context},
    organisation::{date, today},
    page, recurrence,
};

#[derive(FromRow)]
pub(crate) struct Item {
    id: Id,
    title: String,
    purpose: String,
    key_message: String,
    audience_stakeholder_ids: Stored<Option<Vec<Value>>>,
    audience_categories: Stored<Option<Vec<Value>>>,
    audience_body_id: Option<Id>,
    participation_level: String,
    channel: String,
    format_code: Option<String>,
    frequency: String,
    trigger_kind: Option<String>,
    trigger_ref: String,
    triggered_on: Option<Date>,
    owner_user_id: Option<Id>,
    starts_on: Option<Date>,
    ends_on: Option<Date>,
    status: String,
    next_due: Option<Date>,
}

const ITEMS: &str = "SELECT id, title, purpose, key_message, audience_stakeholder_ids::text AS audience_stakeholder_ids, \
     audience_categories::text AS audience_categories, audience_body_id, participation_level, channel, format_code, \
     frequency, trigger_kind, trigger_ref, triggered_on, owner_user_id, starts_on, ends_on, status, next_due \
     FROM oe_stakeholders_plan_item WHERE project_id = $1 ORDER BY created_at";

const ONE_ITEM: &str = "SELECT id, title, purpose, key_message, audience_stakeholder_ids::text AS audience_stakeholder_ids, \
     audience_categories::text AS audience_categories, audience_body_id, participation_level, channel, format_code, \
     frequency, trigger_kind, trigger_ref, triggered_on, owner_user_id, starts_on, ends_on, status, next_due \
     FROM oe_stakeholders_plan_item WHERE id = $1";

/// `plan_out` of the row as the transaction sees it.
pub(crate) async fn shown_item(db: &mut PgConnection, id: &str) -> Result<ItemOut, Stop> {
    let row: Item = sqlx::query_as(ONE_ITEM).bind(id).fetch_one(db).await.map_err(failed)?;
    Ok(item_out(row, time::OffsetDateTime::now_utc().date()))
}

const ONE_EVENT: &str = "SELECT id, plan_item_id, occurrence_date, format_code, participation_level, title, held_on, \
     location, stakeholder_ids::text AS stakeholder_ids, attendance_count, outcome, feedback_summary, meeting_id, \
     correspondence_ids::text AS correspondence_ids, cde_container_ids::text AS cde_container_ids, status \
     FROM oe_stakeholders_event WHERE id = $1";

/// `event_out` of the row as the transaction sees it.
pub(crate) async fn shown_event(db: &mut PgConnection, id: &str, framework: &Framework) -> Result<EventOut, Stop> {
    let row: Event = sqlx::query_as(ONE_EVENT).bind(id).fetch_one(db).await.map_err(failed)?;
    Ok(event_out(row, framework, time::OffsetDateTime::now_utc().date()))
}

pub(crate) async fn items(ctx: &Ctx) -> Result<Vec<Item>, Stop> {
    sqlx::query_as(ITEMS).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)
}

impl Item {
    pub fn live(&self) -> bool {
        matches!(self.status.as_str(), "planned" | "active")
    }

    fn overdue(&self, today: Date) -> bool {
        self.live() && self.next_due.is_some_and(|due| due < today)
    }

    /// Whether the item speaks to this stakeholder, by itself or by its category.
    pub fn reaches(&self, stakeholder: &str, category: &str) -> bool {
        let names = |list: &Stored<Option<Vec<Value>>>, text: &str| {
            list.0.iter().flatten().any(|item| item.as_str() == Some(text))
        };
        names(&self.audience_stakeholder_ids, stakeholder) || names(&self.audience_categories, category)
    }
}

#[derive(Serialize)]
pub(crate) struct ItemOut {
    id: Id,
    title: String,
    purpose: String,
    key_message: String,
    audience_stakeholder_ids: Vec<Value>,
    audience_categories: Vec<Value>,
    audience_body_id: Option<Id>,
    participation_level: String,
    channel: String,
    format_code: Option<String>,
    frequency: String,
    trigger_kind: Option<String>,
    trigger_ref: String,
    triggered_on: Option<String>,
    owner_user_id: Option<Id>,
    starts_on: Option<String>,
    ends_on: Option<String>,
    status: String,
    next_due: Option<String>,
    overdue: bool,
}

fn item_out(row: Item, day: Date) -> ItemOut {
    ItemOut {
        overdue: row.overdue(day),
        id: row.id,
        title: row.title,
        purpose: row.purpose,
        key_message: row.key_message,
        audience_stakeholder_ids: row.audience_stakeholder_ids.0.unwrap_or_default(),
        audience_categories: row.audience_categories.0.unwrap_or_default(),
        audience_body_id: row.audience_body_id,
        participation_level: row.participation_level,
        channel: row.channel,
        format_code: row.format_code,
        frequency: row.frequency,
        trigger_kind: row.trigger_kind,
        trigger_ref: row.trigger_ref,
        triggered_on: date(row.triggered_on),
        owner_user_id: row.owner_user_id,
        starts_on: date(row.starts_on),
        ends_on: date(row.ends_on),
        status: row.status,
        next_due: date(row.next_due),
    }
}

pub(crate) async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let day = today(&ctx)?;
    context(&ctx).await?;
    let rows = items(&ctx).await?.into_iter().map(|row| item_out(row, day));
    page(&rows.collect::<Vec<_>>())
}

#[derive(Serialize)]
struct Due {
    plan_item_id: String,
    title: String,
    date: String,
    done: bool,
    overdue: bool,
    participation_level: String,
    channel: String,
    owner_user_id: Option<String>,
}

/// What was held of each item, whatever project the event names.
const DONE: &str = "SELECT e.plan_item_id, COALESCE(e.occurrence_date, e.held_on) \
     FROM oe_stakeholders_event e JOIN oe_stakeholders_plan_item i ON i.id = e.plan_item_id \
     WHERE i.project_id = $1 AND e.deleted_at IS NULL AND e.status = 'held' \
     AND COALESCE(e.occurrence_date, e.held_on) IS NOT NULL";

/// The one plan route that does not ask for a framework.
pub(crate) async fn due(ctx: Ctx, _: Principal) -> Outcome {
    const FAR: Stop = Stop::Forward("a window Python may refuse");
    let day = today(&ctx)?;
    let start = match ask::day(&ctx, "start")? {
        Some(start) => start,
        None => day.checked_sub(Duration::days(30)).ok_or(FAR)?,
    };
    let end = match ask::day(&ctx, "end")? {
        Some(end) => end,
        None => day.checked_add(Duration::days(90)).ok_or(FAR)?,
    };
    if end < start || (end - start).whole_days() > 731 {
        return Err(FAR);
    }
    let held: Vec<(String, Date)> = sqlx::query_as(DONE).bind(ctx.project()?).fetch_all(&ctx.pool).await?;
    let mut done: HashMap<String, HashSet<Date>> = HashMap::new();
    for (item, date) in held {
        done.entry(item).or_default().insert(date);
    }
    let mut out = Vec::new();
    for item in items(&ctx).await?.into_iter().filter(Item::live) {
        let held = |day: Date| done.get(&item.id.0).is_some_and(|days| days.contains(&day));
        let mut dates = if item.trigger_kind.as_ref().is_some_and(|kind| !kind.is_empty()) {
            item.next_due.filter(|due| start <= *due && *due <= end).into_iter().collect()
        } else if let Some(first) = item.starts_on {
            let odd = Stop::Forward("a rule of repetition in another form");
            let mut dates = recurrence::between(&item.frequency, first, start, end).ok_or(odd)?;
            dates.retain(|day| item.ends_on.is_none_or(|last| *day <= last));
            dates
        } else {
            Vec::new()
        };
        if let Some(next) = item.next_due.filter(|next| item.overdue(day) && !dates.contains(next)) {
            dates.insert(0, next);
        }
        out.extend(dates.into_iter().map(|date| Due {
            plan_item_id: item.id.0.clone(),
            title: item.title.clone(),
            date: date.to_string(),
            done: held(date),
            overdue: date < day && !held(date) && item.next_due.is_some_and(|next| date >= next),
            participation_level: item.participation_level.clone(),
            channel: item.channel.clone(),
            owner_user_id: item.owner_user_id.as_ref().map(|id| id.0.clone()),
        }));
    }
    out.sort_by(|a, b| (&a.date, &a.title).cmp(&(&b.date, &b.title)));
    page(&out)
}

#[derive(FromRow)]
pub(crate) struct Event {
    pub id: Id,
    plan_item_id: Option<Id>,
    occurrence_date: Option<Date>,
    format_code: Option<String>,
    participation_level: String,
    pub title: String,
    held_on: Option<Date>,
    location: String,
    stakeholder_ids: Stored<Option<Vec<Value>>>,
    attendance_count: Option<i32>,
    outcome: String,
    feedback_summary: String,
    meeting_id: Option<Id>,
    correspondence_ids: Stored<Option<Vec<Value>>>,
    cde_container_ids: Stored<Option<Vec<Value>>>,
    status: String,
}

const EVENTS: &str = "SELECT id, plan_item_id, occurrence_date, format_code, participation_level, title, held_on, \
     location, stakeholder_ids::text AS stakeholder_ids, attendance_count, outcome, feedback_summary, meeting_id, \
     correspondence_ids::text AS correspondence_ids, cde_container_ids::text AS cde_container_ids, status \
     FROM oe_stakeholders_event WHERE project_id = $1 AND deleted_at IS NULL \
     ORDER BY held_on DESC NULLS LAST, created_at DESC";

pub(crate) async fn held(ctx: &Ctx) -> Result<Vec<Event>, Stop> {
    sqlx::query_as(EVENTS).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)
}

impl Event {
    fn due(&self, framework: &Framework) -> Option<Date> {
        self.held_on?.checked_add(Duration::days(framework.feedback_due_days))
    }

    pub fn unreported(&self, framework: &Framework, today: Date) -> bool {
        self.status == "held"
            && py_strip(&self.feedback_summary).is_empty()
            && framework.wants_feedback(&self.participation_level)
            && self.due(framework).is_some_and(|due| today > due)
    }
}

#[derive(Serialize)]
pub(crate) struct EventOut {
    id: Id,
    plan_item_id: Option<Id>,
    occurrence_date: Option<String>,
    format_code: Option<String>,
    participation_level: String,
    title: String,
    held_on: Option<String>,
    location: String,
    stakeholder_ids: Vec<Value>,
    attendance_count: Option<i32>,
    outcome: String,
    feedback_summary: String,
    meeting_id: Option<Id>,
    correspondence_ids: Vec<Value>,
    cde_container_ids: Vec<Value>,
    status: String,
    feedback_not_reported: bool,
    feedback_due_on: Option<String>,
}

fn event_out(row: Event, framework: &Framework, day: Date) -> EventOut {
    let (unreported, due) = (row.unreported(framework, day), row.due(framework));
    EventOut {
        id: row.id,
        plan_item_id: row.plan_item_id,
        occurrence_date: date(row.occurrence_date),
        format_code: row.format_code,
        participation_level: row.participation_level,
        title: row.title,
        held_on: date(row.held_on),
        location: row.location,
        stakeholder_ids: row.stakeholder_ids.0.unwrap_or_default(),
        attendance_count: row.attendance_count,
        outcome: row.outcome,
        feedback_summary: row.feedback_summary,
        meeting_id: row.meeting_id,
        correspondence_ids: row.correspondence_ids.0.unwrap_or_default(),
        cde_container_ids: row.cde_container_ids.0.unwrap_or_default(),
        status: row.status,
        feedback_not_reported: unreported,
        feedback_due_on: date(due),
    }
}

pub(crate) async fn events(ctx: Ctx, _: Principal) -> Outcome {
    let wanted = ask::id(&ctx, "stakeholder_id")?;
    let day = today(&ctx)?;
    let Context { framework, .. } = context(&ctx).await?;
    let mut out = Vec::new();
    for row in held(&ctx).await? {
        let out_of = event_out(row, &framework, day);
        if wanted.is_some_and(|wanted| !out_of.stakeholder_ids.iter().any(|id| id.as_str() == Some(wanted))) {
            continue;
        }
        out.push(out_of);
    }
    page(&out)
}
