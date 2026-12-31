//! Writing the communication plan and the events: an item, a change of it, and what was held.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, Input, Module, Principal, Reply, Rule, State, Stop, Written,
    body::{day, id, list, one_of, stripped, whole},
    json,
    stored::{Stored, failed},
    write::{Update, new_id},
};
use serde_json::{Map, Value};
use sqlx::{FromRow, PgConnection};
use time::Date;

use crate::{
    framework::{Context, Framework, context},
    parties::{of_project, require_member},
    plan::{shown_event, shown_item},
    recurrence,
    write::{logged, refuse},
};

const MOST_HEADS: i64 = 100_000_000;
const NOTHING: &str = "stakeholders publishes nothing for the plan and its events";
const ODD_RULE: Stop = Stop::Forward("a rule of repetition that Python works out");
const UNSURE: Stop = Stop::Forward("a body that Python judges");

type Sent<T> = Option<Option<T>>;

fn live(status: &str) -> bool {
    matches!(status, "planned" | "active")
}

fn text_of(value: Option<String>) -> Value {
    Value::from(value)
}

fn day_text(value: Option<Date>) -> Value {
    Value::from(value.map(|day| day.to_string()))
}

fn filled(value: Option<&str>) -> Option<&str> {
    value.filter(|value| !value.is_empty())
}

/// `_stakeholder_ids`: each one of the project, each named once.
async fn parties(ctx: &Ctx, db: &mut PgConnection, ids: &[String]) -> Result<Vec<String>, Stop> {
    const PARTY: &str = "SELECT 1 FROM oe_stakeholders_stakeholder WHERE id = $1 AND project_id = $2";
    let mut out: Vec<String> = Vec::new();
    for id in ids {
        of_project(ctx, db, PARTY, id).await?;
        if !out.contains(id) {
            out.push(id.clone());
        }
    }
    Ok(out)
}

/// The links of an event, each named once and each of the project.
async fn linked(ctx: &Ctx, db: &mut PgConnection, sql: &'static str, ids: &[String]) -> Result<Vec<String>, Stop> {
    let mut out: Vec<String> = Vec::new();
    for id in ids {
        if !out.contains(id) {
            of_project(ctx, db, sql, id).await?;
            out.push(id.clone());
        }
    }
    Ok(out)
}

#[derive(Default)]
struct Planned {
    title: Sent<String>,
    purpose: Sent<String>,
    key_message: Sent<String>,
    audience_stakeholder_ids: Sent<Vec<String>>,
    audience_categories: Sent<Vec<String>>,
    audience_body_id: Sent<String>,
    participation_level: Sent<String>,
    channel: Sent<String>,
    format_code: Sent<String>,
    frequency: Sent<String>,
    trigger_kind: Sent<String>,
    trigger_ref: Sent<String>,
    owner_user_id: Sent<String>,
    starts_on: Sent<Date>,
    ends_on: Sent<Date>,
    status: Option<String>,
}

impl Input for Planned {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "title",
            "purpose",
            "key_message",
            "audience_stakeholder_ids",
            "audience_categories",
            "audience_body_id",
            "participation_level",
            "channel",
            "format_code",
            "frequency",
            "trigger_kind",
            "trigger_ref",
            "owner_user_id",
            "starts_on",
            "ends_on",
            "status",
        ])?;
        let long = || stripped(0, 10_000);
        Ok(Self {
            title: fields.get("title", stripped(0, 255))?.sent(),
            purpose: fields.get("purpose", long())?.sent(),
            key_message: fields.get("key_message", long())?.sent(),
            audience_stakeholder_ids: fields.get("audience_stakeholder_ids", list(0, 1000, id))?.sent(),
            audience_categories: fields.get("audience_categories", list(0, 1000, stripped(0, 1000)))?.sent(),
            audience_body_id: fields.get("audience_body_id", id)?.sent(),
            participation_level: fields.get("participation_level", stripped(0, 32))?.sent(),
            channel: fields.get("channel", stripped(0, 32))?.sent(),
            format_code: fields.get("format_code", stripped(0, 64))?.sent(),
            frequency: fields.get("frequency", stripped(0, 255))?.sent(),
            trigger_kind: fields.get("trigger_kind", one_of(&["gate", "event"]))?.sent(),
            trigger_ref: fields.get("trigger_ref", stripped(0, 128))?.sent(),
            owner_user_id: fields.get("owner_user_id", id)?.sent(),
            starts_on: fields.get("starts_on", day)?.sent(),
            ends_on: fields.get("ends_on", day)?.sent(),
            status: fields
                .get("status", one_of(&["planned", "active", "paused", "completed", "cancelled"]))?
                .optional(),
        })
    }
}

/// A plan item as `_plan_fields` needs it, before or after a change.
#[derive(FromRow, Clone)]
struct Item {
    title: String,
    purpose: String,
    key_message: String,
    audience_stakeholder_ids: Stored<Option<Vec<String>>>,
    audience_categories: Stored<Option<Vec<String>>>,
    audience_body_id: Option<String>,
    participation_level: String,
    channel: String,
    format_code: Option<String>,
    frequency: String,
    trigger_kind: Option<String>,
    trigger_ref: String,
    triggered_on: Option<Date>,
    owner_user_id: Option<String>,
    starts_on: Option<Date>,
    ends_on: Option<Date>,
    status: String,
    next_due: Option<Date>,
}

const ITEM: &str = "SELECT title, purpose, key_message, audience_stakeholder_ids::text AS audience_stakeholder_ids, \
     audience_categories::text AS audience_categories, audience_body_id, participation_level, channel, format_code, \
     frequency, trigger_kind, trigger_ref, triggered_on, owner_user_id, starts_on, ends_on, status, next_due \
     FROM oe_stakeholders_plan_item WHERE id = $1 AND project_id = $2 FOR UPDATE";

async fn item(ctx: &Ctx, change: &mut Change, row: &str) -> Result<Item, Stop> {
    let found: Option<Item> =
        sqlx::query_as(ITEM).bind(row).bind(ctx.project()?).fetch_optional(change.db()).await.map_err(failed)?;
    match found {
        Some(found) => Ok(found),
        None => refuse(ctx, StatusCode::NOT_FOUND, "plan_item_not_found"),
    }
}

/// The days of the events held for an item.
async fn done_days(db: &mut PgConnection, item: &str) -> Result<Vec<Date>, Stop> {
    const DONE: &str = "SELECT COALESCE(occurrence_date, held_on) FROM oe_stakeholders_event \
         WHERE plan_item_id = $1 AND deleted_at IS NULL AND status = 'held' \
         AND COALESCE(occurrence_date, held_on) IS NOT NULL";
    Ok(sqlx::query_scalar(DONE).bind(item).fetch_all(db).await?)
}

/// `_recompute_next_due`.
fn due_of(item: &Item, done: &[Date]) -> Result<Option<Date>, Stop> {
    if !live(&item.status) {
        return Ok(None);
    }
    let newest = done.iter().max().copied();
    if filled(item.trigger_kind.as_deref()).is_some() {
        return Ok(item.triggered_on.filter(|on| newest.is_none_or(|newest| newest < *on)));
    }
    let Some(first) = item.starts_on else { return Ok(None) };
    let frequency = if item.frequency.is_empty() { "once" } else { &item.frequency };
    recurrence::next(frequency, first, newest, item.ends_on).ok_or(ODD_RULE)
}

/// `_plan_fields`: the item with what was sent, and what the history says was written.
async fn planned(
    ctx: &Ctx,
    db: &mut PgConnection,
    framework: &Framework,
    sent: &Planned,
    mut row: Item,
) -> Result<(Item, Map<String, Value>), Stop> {
    let mut out = Map::new();
    if let Some(ids) = &sent.audience_stakeholder_ids {
        let ids = parties(ctx, db, ids.as_deref().unwrap_or_default()).await?;
        out.insert("audience_stakeholder_ids".to_owned(), Value::from(ids.clone()));
        row.audience_stakeholder_ids = Stored(Some(ids));
    }
    if let Some(sent) = &sent.audience_categories {
        let mut categories: Vec<String> = Vec::new();
        for code in sent.iter().flatten() {
            if !framework.knows_category(code) {
                return Err(Stop::Forward("a category the framework does not know"));
            }
            if !categories.contains(code) {
                categories.push(code.clone());
            }
        }
        out.insert("audience_categories".to_owned(), Value::from(categories.clone()));
        row.audience_categories = Stored(Some(categories));
    }
    if let Some(body) = &sent.audience_body_id {
        if let Some(body) = body {
            const BODY: &str = "SELECT 1 FROM oe_stakeholders_body WHERE id = $1 AND project_id = $2";
            of_project(ctx, db, BODY, body).await?;
        }
        out.insert("audience_body_id".to_owned(), text_of(body.clone()));
        row.audience_body_id.clone_from(body);
    }
    if let Some(Some(level)) = &sent.participation_level {
        if !framework.knows_level(level) {
            return Err(Stop::Forward("a participation level the framework does not know"));
        }
        out.insert("participation_level".to_owned(), Value::from(level.clone()));
        row.participation_level.clone_from(level);
    }
    if let Some(Some(channel)) = &sent.channel {
        if !framework.channels.iter().any(|known| known.code == *channel) {
            return Err(Stop::Forward("a channel the framework does not know"));
        }
        out.insert("channel".to_owned(), Value::from(channel.clone()));
        row.channel.clone_from(channel);
    }
    if let Some(format) = &sent.format_code {
        let format = format.clone().filter(|code| !code.is_empty());
        if format.as_deref().is_some_and(|code| framework.format(code).is_none()) {
            return Err(Stop::Forward("a format the framework does not know"));
        }
        out.insert("format_code".to_owned(), text_of(format.clone()));
        row.format_code = format;
    }
    if let Some(frequency) = &sent.frequency {
        let frequency = recurrence::normalised(frequency.as_deref().unwrap_or_default()).ok_or(ODD_RULE)?;
        out.insert("frequency".to_owned(), Value::from(frequency.clone()));
        row.frequency = frequency;
    }
    if let Some(kind) = &sent.trigger_kind {
        out.insert("trigger_kind".to_owned(), text_of(kind.clone()));
        row.trigger_kind.clone_from(kind);
    }
    if let Some(reference) = &sent.trigger_ref {
        let reference = reference.clone().unwrap_or_default();
        out.insert("trigger_ref".to_owned(), Value::from(reference.clone()));
        row.trigger_ref = reference;
    }
    if let Some(owner) = &sent.owner_user_id {
        if let Some(owner) = owner {
            require_member(ctx, db, owner).await?;
        }
        out.insert("owner_user_id".to_owned(), text_of(owner.clone()));
        row.owner_user_id.clone_from(owner);
    }
    if let Some(first) = sent.starts_on {
        out.insert("starts_on".to_owned(), day_text(first));
        row.starts_on = first;
    }
    if let Some(last) = sent.ends_on {
        out.insert("ends_on".to_owned(), day_text(last));
        row.ends_on = last;
    }
    let texts = [("title", &sent.title), ("purpose", &sent.purpose), ("key_message", &sent.key_message)];
    for (column, value) in texts {
        if let Some(Some(value)) = value {
            out.insert(column.to_owned(), Value::from(value.clone()));
            match column {
                "title" => row.title.clone_from(value),
                "purpose" => row.purpose.clone_from(value),
                _ => row.key_message.clone_from(value),
            }
        }
    }
    let empty = |list: &Stored<Option<Vec<String>>>| list.0.as_ref().is_none_or(Vec::is_empty);
    if empty(&row.audience_stakeholder_ids) && empty(&row.audience_categories) && row.audience_body_id.is_none() {
        return Err(Stop::Forward("an item without an audience"));
    }
    let kind = row.trigger_kind.as_deref();
    if kind.is_none() && row.starts_on.is_none() {
        return Err(Stop::Forward("an item with neither a schedule nor a trigger"));
    }
    let governed = row.trigger_ref.starts_with("project_governance.");
    if kind == Some("event") && !governed_or_fulfilled(&row.trigger_ref) {
        return Err(Stop::Forward("an event nobody can wait for"));
    }
    let asked = out.contains_key("trigger_kind") || out.contains_key("trigger_ref");
    if asked && (kind == Some("gate") || kind == Some("event") && governed) {
        return Err(Stop::Forward("a trigger that asks for the gates of the project"));
    }
    if row.starts_on.zip(row.ends_on).is_some_and(|(first, last)| last < first) {
        return Err(Stop::Forward("an item that ends before it starts"));
    }
    Ok((row, out))
}

/// `EVENT_TRIGGERS`.
fn governed_or_fulfilled(reference: &str) -> bool {
    matches!(
        reference,
        "project_governance.gate.decided" | "project_governance.phase.changed" | "stakeholders.commitment.fulfilled"
    )
}

const INSERT_ITEM: &str = "INSERT INTO oe_stakeholders_plan_item \
     (id, created_at, updated_at, project_id, title, purpose, key_message, audience_stakeholder_ids, \
      audience_categories, audience_body_id, participation_level, channel, format_code, frequency, trigger_kind, \
      trigger_ref, triggered_on, owner_user_id, starts_on, ends_on, status, next_due, overdue_notified_for, \
      created_by) \
     SELECT $1, t, t, $2, $3, $4, $5, $6::text::json, $7::text::json, $8, $9, $10, $11, $12, $13, $14, NULL, $15, \
            $16, $17, $18, $19, NULL, $20 FROM clock_timestamp() t";

fn listed(list: &Stored<Option<Vec<String>>>) -> String {
    json::dumps(&Value::from(list.0.clone().unwrap_or_default()))
}

async fn create_plan_item(ctx: Ctx, user: Principal, mut sent: Planned, mut change: Change) -> Result<Written, Stop> {
    let Context { framework, .. } = context(&ctx).await?;
    let level = |sent: &Planned| filled(sent.participation_level.as_ref().and_then(|v| v.as_deref())).is_some();
    if let Some(Some(code)) = sent.format_code.clone() {
        if let Some(format) = framework.format(&code).filter(|_| !code.is_empty() && !level(&sent)) {
            sent.participation_level = Some(Some(format.default_level.clone()));
            if filled(sent.channel.as_ref().and_then(|v| v.as_deref())).is_none() {
                if let Some(channel) = format.default_channels.first() {
                    sent.channel = Some(Some(channel.clone()));
                }
            }
        }
    }
    for value in [&sent.participation_level, &sent.channel, &sent.title] {
        if filled(value.as_ref().and_then(|v| v.as_deref())).is_none() {
            return Err(Stop::Forward("an item without a level, a channel or a title"));
        }
    }
    let blank = Item {
        title: String::new(),
        purpose: String::new(),
        key_message: String::new(),
        audience_stakeholder_ids: Stored(Some(Vec::new())),
        audience_categories: Stored(Some(Vec::new())),
        audience_body_id: None,
        participation_level: String::new(),
        channel: String::new(),
        format_code: None,
        frequency: "once".to_owned(),
        trigger_kind: None,
        trigger_ref: String::new(),
        triggered_on: None,
        owner_user_id: None,
        starts_on: None,
        ends_on: None,
        status: "planned".to_owned(),
        next_due: None,
    };
    let (mut row, _) = planned(&ctx, change.db(), &framework, &sent, blank).await?;
    if let Some(status) = sent.status.clone() {
        row.status = status;
    }
    if !live(&row.status) {
        return Err(Stop::Forward("an item that would start in an end state"));
    }
    if filled(row.trigger_kind.as_deref()).is_some() {
        "once".clone_into(&mut row.frequency);
    }
    row.next_due = due_of(&row, &[])?;
    let made = new_id();
    sqlx::query(INSERT_ITEM)
        .bind(&made)
        .bind(ctx.project()?)
        .bind(&row.title)
        .bind(&row.purpose)
        .bind(&row.key_message)
        .bind(listed(&row.audience_stakeholder_ids))
        .bind(listed(&row.audience_categories))
        .bind(&row.audience_body_id)
        .bind(&row.participation_level)
        .bind(&row.channel)
        .bind(&row.format_code)
        .bind(&row.frequency)
        .bind(&row.trigger_kind)
        .bind(&row.trigger_ref)
        .bind(&row.owner_user_id)
        .bind(row.starts_on)
        .bind(row.ends_on)
        .bind(&row.status)
        .bind(row.next_due)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    let reply = Reply::json(&shown_item(change.db(), &made).await?)?.created();
    let mut metadata = Map::new();
    metadata.insert("title".to_owned(), Value::from(row.title));
    let history = logged("stakeholder_plan_item", &made, "created", metadata);
    Ok(change.done(reply, history, Events::Silent(NOTHING)))
}

async fn update_plan_item(ctx: Ctx, _: Principal, sent: Planned, mut change: Change) -> Result<Written, Stop> {
    let Context { framework, .. } = context(&ctx).await?;
    let id = ctx.id("item_id")?;
    let old = item(&ctx, &mut change, id).await?;
    let (mut row, out) = planned(&ctx, change.db(), &framework, &sent, old.clone()).await?;
    if sent.status.as_ref().is_some_and(|status| *status != old.status) {
        return Err(Stop::Forward("a change of state, which the state machine of Python records"));
    }
    let done = done_days(change.db(), id).await?;
    row.next_due = due_of(&row, &done)?;
    let mut update = Update::new("oe_stakeholders_plan_item");
    update.set("title", &old.title, row.title.clone());
    update.set("purpose", &old.purpose, row.purpose.clone());
    update.set("key_message", &old.key_message, row.key_message.clone());
    if old.audience_stakeholder_ids.0 != row.audience_stakeholder_ids.0 {
        update.put("audience_stakeholder_ids", listed(&row.audience_stakeholder_ids), "::text::json");
    }
    if old.audience_categories.0 != row.audience_categories.0 {
        update.put("audience_categories", listed(&row.audience_categories), "::text::json");
    }
    update.set("audience_body_id", &old.audience_body_id, row.audience_body_id.clone());
    update.set("participation_level", &old.participation_level, row.participation_level.clone());
    update.set("channel", &old.channel, row.channel.clone());
    update.set("format_code", &old.format_code, row.format_code.clone());
    update.set("frequency", &old.frequency, row.frequency.clone());
    update.set("trigger_kind", &old.trigger_kind, row.trigger_kind.clone());
    update.set("trigger_ref", &old.trigger_ref, row.trigger_ref.clone());
    update.set("owner_user_id", &old.owner_user_id, row.owner_user_id.clone());
    update.set("starts_on", &old.starts_on, row.starts_on);
    update.set("ends_on", &old.ends_on, row.ends_on);
    update.set("next_due", &old.next_due, row.next_due);
    update.run(id, change.db()).await?;
    let reply = Reply::json(&shown_item(change.db(), id).await?)?;
    let history = logged("stakeholder_plan_item", id, "updated", out);
    Ok(change.done(reply, history, Events::Silent(NOTHING)))
}

#[derive(Default, Clone)]
struct Meeting {
    plan_item_id: Option<String>,
    occurrence_date: Sent<Date>,
    format_code: Sent<String>,
    participation_level: Sent<String>,
    title: Sent<String>,
    held_on: Sent<Date>,
    location: Sent<String>,
    stakeholder_ids: Sent<Vec<String>>,
    attendance_count: Sent<i64>,
    outcome: Sent<String>,
    feedback_summary: Sent<String>,
    meeting_id: Sent<String>,
    correspondence_ids: Sent<Vec<String>>,
    cde_container_ids: Sent<Vec<String>>,
    status: Option<String>,
}

impl Input for Meeting {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "plan_item_id",
            "occurrence_date",
            "format_code",
            "participation_level",
            "title",
            "held_on",
            "location",
            "stakeholder_ids",
            "attendance_count",
            "outcome",
            "feedback_summary",
            "meeting_id",
            "correspondence_ids",
            "cde_container_ids",
            "status",
        ])?;
        let long = || stripped(0, 10_000);
        let ids = || list(0, 1000, id);
        Ok(Self {
            plan_item_id: fields.get("plan_item_id", id)?.optional(),
            occurrence_date: fields.get("occurrence_date", day)?.sent(),
            format_code: fields.get("format_code", stripped(0, 64))?.sent(),
            participation_level: fields.get("participation_level", stripped(0, 32))?.sent(),
            title: fields.get("title", stripped(0, 255))?.sent(),
            held_on: fields.get("held_on", day)?.sent(),
            location: fields.get("location", stripped(0, 255))?.sent(),
            stakeholder_ids: fields.get("stakeholder_ids", ids())?.sent(),
            attendance_count: fields.get("attendance_count", whole(0, MOST_HEADS))?.sent(),
            outcome: fields.get("outcome", long())?.sent(),
            feedback_summary: fields.get("feedback_summary", long())?.sent(),
            meeting_id: fields.get("meeting_id", id)?.sent(),
            correspondence_ids: fields.get("correspondence_ids", ids())?.sent(),
            cde_container_ids: fields.get("cde_container_ids", ids())?.sent(),
            status: fields.get("status", one_of(&["planned", "held", "cancelled"]))?.optional(),
        })
    }
}

/// An event before or after a change.
#[derive(FromRow, Clone)]
struct Held {
    plan_item_id: Option<String>,
    occurrence_date: Option<Date>,
    format_code: Option<String>,
    participation_level: String,
    title: String,
    held_on: Option<Date>,
    location: String,
    stakeholder_ids: Stored<Option<Vec<String>>>,
    attendance_count: Option<i32>,
    outcome: String,
    feedback_summary: String,
    meeting_id: Option<String>,
    correspondence_ids: Stored<Option<Vec<String>>>,
    cde_container_ids: Stored<Option<Vec<String>>>,
    status: String,
}

/// `_event_fields`.
async fn event_fields(
    ctx: &Ctx,
    db: &mut PgConnection,
    framework: &Framework,
    sent: &Meeting,
    mut row: Held,
) -> Result<(Held, Map<String, Value>), Stop> {
    let mut out = Map::new();
    if let Some(Some(level)) = &sent.participation_level {
        if !framework.knows_level(level) {
            return Err(Stop::Forward("a participation level the framework does not know"));
        }
        out.insert("participation_level".to_owned(), Value::from(level.clone()));
        row.participation_level.clone_from(level);
    }
    if let Some(format) = &sent.format_code {
        let format = format.clone().filter(|code| !code.is_empty());
        if format.as_deref().is_some_and(|code| framework.format(code).is_none()) {
            return Err(Stop::Forward("a format the framework does not know"));
        }
        out.insert("format_code".to_owned(), text_of(format.clone()));
        row.format_code = format;
    }
    if let Some(ids) = &sent.stakeholder_ids {
        let ids = parties(ctx, db, ids.as_deref().unwrap_or_default()).await?;
        out.insert("stakeholder_ids".to_owned(), Value::from(ids.clone()));
        row.stakeholder_ids = Stored(Some(ids));
    }
    if let Some(meeting) = &sent.meeting_id {
        if let Some(meeting) = meeting {
            of_project(ctx, db, "SELECT 1 FROM oe_meetings_meeting WHERE id = $1 AND project_id = $2", meeting).await?;
        }
        out.insert("meeting_id".to_owned(), text_of(meeting.clone()));
        row.meeting_id.clone_from(meeting);
    }
    if let Some(ids) = &sent.correspondence_ids {
        const LETTER: &str = "SELECT 1 FROM oe_correspondence_correspondence WHERE id = $1 AND project_id = $2";
        let ids = linked(ctx, db, LETTER, ids.as_deref().unwrap_or_default()).await?;
        out.insert("correspondence_ids".to_owned(), Value::from(ids.clone()));
        row.correspondence_ids = Stored(Some(ids));
    }
    if let Some(ids) = &sent.cde_container_ids {
        const CONTAINER: &str = "SELECT 1 FROM oe_cde_container WHERE id = $1 AND project_id = $2";
        let ids = linked(ctx, db, CONTAINER, ids.as_deref().unwrap_or_default()).await?;
        out.insert("cde_container_ids".to_owned(), Value::from(ids.clone()));
        row.cde_container_ids = Stored(Some(ids));
    }
    if let Some(held) = sent.held_on {
        out.insert("held_on".to_owned(), day_text(held));
        row.held_on = held;
    }
    if let Some(occurrence) = sent.occurrence_date {
        out.insert("occurrence_date".to_owned(), day_text(occurrence));
        row.occurrence_date = occurrence;
    }
    let texts = [
        ("title", &sent.title),
        ("location", &sent.location),
        ("outcome", &sent.outcome),
        ("feedback_summary", &sent.feedback_summary),
    ];
    for (column, value) in texts {
        if let Some(Some(value)) = value {
            out.insert(column.to_owned(), Value::from(value.clone()));
            match column {
                "title" => row.title.clone_from(value),
                "location" => row.location.clone_from(value),
                "outcome" => row.outcome.clone_from(value),
                _ => row.feedback_summary.clone_from(value),
            }
        }
    }
    if let Some(count) = sent.attendance_count {
        let count = count.map(i32::try_from).transpose().map_err(|_| UNSURE)?;
        out.insert("attendance_count".to_owned(), Value::from(count));
        row.attendance_count = count;
    }
    Ok((row, out))
}

fn no_event() -> Held {
    Held {
        plan_item_id: None,
        occurrence_date: None,
        format_code: None,
        participation_level: String::new(),
        title: String::new(),
        held_on: None,
        location: String::new(),
        stakeholder_ids: Stored(Some(Vec::new())),
        attendance_count: None,
        outcome: String::new(),
        feedback_summary: String::new(),
        meeting_id: None,
        correspondence_ids: Stored(Some(Vec::new())),
        cde_container_ids: Stored(Some(Vec::new())),
        status: "planned".to_owned(),
    }
}

/// `occurrence_for`: which occurrence an event held on `held` belongs to.
fn occurrence(item: &Item, held: Date, done: &[Date]) -> Result<Date, Stop> {
    if let Some(next) = item.next_due.filter(|next| *next <= held || done.is_empty()) {
        return Ok(next);
    }
    let latest = done.iter().max().copied().unwrap_or(held);
    let Some(first) = item.starts_on.filter(|_| filled(item.trigger_kind.as_deref()).is_none()) else {
        return Ok(latest);
    };
    if item.frequency.is_empty() || item.frequency == "once" {
        return Ok(first);
    }
    Ok(recurrence::last(&item.frequency, first, held).ok_or(ODD_RULE)?.unwrap_or(latest))
}

/// Store what `_recompute_next_due` says of the item.
async fn recompute(db: &mut PgConnection, id: &str, item: &Item) -> Result<(), Stop> {
    let done = done_days(db, id).await?;
    let mut update = Update::new("oe_stakeholders_plan_item");
    update.set("next_due", &item.next_due, due_of(item, &done)?);
    update.run(id, db).await?;
    Ok(())
}

const INSERT_EVENT: &str = "INSERT INTO oe_stakeholders_event \
     (id, created_at, updated_at, project_id, plan_item_id, occurrence_date, format_code, participation_level, \
      title, held_on, location, stakeholder_ids, attendance_count, outcome, feedback_summary, meeting_id, \
      correspondence_ids, cde_container_ids, status, deleted_at, created_by) \
     SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10::text::json, $11, $12, $13, $14, $15::text::json, \
            $16::text::json, $17, NULL, $18 FROM clock_timestamp() t";

/// `create_event`.
async fn add_event(ctx: Ctx, user: Principal, mut sent: Meeting, mut change: Change) -> Result<Written, Stop> {
    let Context { framework, .. } = context(&ctx).await?;
    let held = sent.held_on.flatten();
    let mut planned_by = None;
    let mut row = no_event();
    if let Some(id) = sent.plan_item_id.clone() {
        let item = item(&ctx, &mut change, &id).await?;
        // What was sent as `null` is left to the item.
        let keep = |sent: &mut Sent<String>, of_item: Option<String>| {
            if sent.as_ref().is_none_or(Option::is_none) {
                *sent = Some(of_item);
            }
        };
        keep(&mut sent.participation_level, Some(item.participation_level.clone()));
        keep(&mut sent.format_code, item.format_code.clone());
        keep(&mut sent.title, Some(item.title.clone()));
        for empty in [&mut sent.location, &mut sent.outcome, &mut sent.feedback_summary, &mut sent.meeting_id] {
            if empty.as_ref().is_some_and(Option::is_none) {
                *empty = None;
            }
        }
        for empty in [&mut sent.stakeholder_ids, &mut sent.correspondence_ids, &mut sent.cde_container_ids] {
            if empty.as_ref().is_some_and(Option::is_none) {
                *empty = None;
            }
        }
        if sent.attendance_count.is_some_and(|count| count.is_none()) {
            sent.attendance_count = None;
        }
        if sent.held_on.is_some_and(|day| day.is_none()) {
            sent.held_on = None;
        }
        if sent.occurrence_date.flatten().is_none() {
            let day = match held {
                Some(held) => Some(occurrence(&item, held, &done_days(change.db(), &id).await?)?),
                None => item.next_due,
            };
            sent.occurrence_date = Some(day);
        }
        planned_by = Some((id, item));
    } else if let Some(Some(code)) = sent.format_code.clone() {
        let level = filled(sent.participation_level.as_ref().and_then(|v| v.as_deref())).is_some();
        if let Some(format) = framework.format(&code).filter(|_| !code.is_empty() && !level) {
            sent.participation_level = Some(Some(format.default_level.clone()));
        }
    }
    for value in [&sent.title, &sent.participation_level] {
        if filled(value.as_ref().and_then(|v| v.as_deref())).is_none() {
            return Err(Stop::Forward("an event without a title or a level"));
        }
    }
    let default = if held.is_some() { "held" } else { "planned" };
    let status = sent.status.clone().unwrap_or_else(|| default.to_owned());
    let action = match status.as_str() {
        "planned" => "created_planned",
        "held" if held.is_some() => "created_held",
        _ => return Err(Stop::Forward("a state an event cannot start in")),
    };
    row.status = status;
    row.plan_item_id = planned_by.as_ref().map(|(id, _)| id.clone());
    let (row, _) = event_fields(&ctx, change.db(), &framework, &sent, row).await?;
    let made = new_id();
    sqlx::query(INSERT_EVENT)
        .bind(&made)
        .bind(ctx.project()?)
        .bind(&row.plan_item_id)
        .bind(row.occurrence_date)
        .bind(&row.format_code)
        .bind(&row.participation_level)
        .bind(&row.title)
        .bind(row.held_on)
        .bind(&row.location)
        .bind(listed(&row.stakeholder_ids))
        .bind(row.attendance_count)
        .bind(&row.outcome)
        .bind(&row.feedback_summary)
        .bind(&row.meeting_id)
        .bind(listed(&row.correspondence_ids))
        .bind(listed(&row.cde_container_ids))
        .bind(&row.status)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    if let Some((id, item)) = &planned_by {
        recompute(change.db(), id, item).await?;
    }
    let reply = Reply::json(&shown_event(change.db(), &made, &framework).await?)?.created();
    let mut metadata = Map::new();
    metadata.insert("title".to_owned(), Value::from(row.title));
    let history = logged("stakeholder_event", &made, action, metadata);
    Ok(change.done(reply, history, Events::Silent(NOTHING)))
}

async fn record_occurrence(ctx: Ctx, user: Principal, mut sent: Meeting, change: Change) -> Result<Written, Stop> {
    sent.plan_item_id = Some(ctx.id("item_id")?.to_owned());
    sent.status = Some("held".to_owned());
    if sent.held_on.flatten().is_none() {
        sent.held_on = Some(Some(time::OffsetDateTime::now_utc().date()));
    }
    add_event(ctx, user, sent, change).await
}

const EVENT: &str = "SELECT plan_item_id, occurrence_date, format_code, participation_level, title, held_on, \
     location, stakeholder_ids::text AS stakeholder_ids, attendance_count, outcome, feedback_summary, meeting_id, \
     correspondence_ids::text AS correspondence_ids, cde_container_ids::text AS cde_container_ids, status \
     FROM oe_stakeholders_event WHERE id = $1 AND project_id = $2 AND deleted_at IS NULL FOR UPDATE";

async fn update_event(ctx: Ctx, _: Principal, sent: Meeting, mut change: Change) -> Result<Written, Stop> {
    let Context { framework, .. } = context(&ctx).await?;
    let id = ctx.id("event_id")?;
    let found: Option<Held> =
        sqlx::query_as(EVENT).bind(id).bind(ctx.project()?).fetch_optional(change.db()).await.map_err(failed)?;
    let Some(old) = found else { return refuse(&ctx, StatusCode::NOT_FOUND, "event_not_found") };
    let (row, out) = event_fields(&ctx, change.db(), &framework, &sent, old.clone()).await?;
    if sent.status.as_ref().is_some_and(|status| *status != old.status) {
        return Err(Stop::Forward("a change of state, which the state machine of Python records"));
    }
    let mut update = Update::new("oe_stakeholders_event");
    update.set("participation_level", &old.participation_level, row.participation_level.clone());
    update.set("format_code", &old.format_code, row.format_code.clone());
    if old.stakeholder_ids.0 != row.stakeholder_ids.0 {
        update.put("stakeholder_ids", listed(&row.stakeholder_ids), "::text::json");
    }
    update.set("meeting_id", &old.meeting_id, row.meeting_id.clone());
    if old.correspondence_ids.0 != row.correspondence_ids.0 {
        update.put("correspondence_ids", listed(&row.correspondence_ids), "::text::json");
    }
    if old.cde_container_ids.0 != row.cde_container_ids.0 {
        update.put("cde_container_ids", listed(&row.cde_container_ids), "::text::json");
    }
    update.set("held_on", &old.held_on, row.held_on);
    update.set("occurrence_date", &old.occurrence_date, row.occurrence_date);
    update.set("title", &old.title, row.title.clone());
    update.set("location", &old.location, row.location.clone());
    update.set("outcome", &old.outcome, row.outcome.clone());
    update.set("feedback_summary", &old.feedback_summary, row.feedback_summary.clone());
    update.set("attendance_count", &old.attendance_count, row.attendance_count);
    update.run(id, change.db()).await?;
    if let Some(plan_item) = &old.plan_item_id {
        let item = item(&ctx, &mut change, plan_item).await?;
        recompute(change.db(), plan_item, &item).await?;
    }
    let reply = Reply::json(&shown_event(change.db(), id, &framework).await?)?;
    let history = logged("stakeholder_event", id, "updated", out);
    Ok(change.done(reply, history, Events::Silent(NOTHING)))
}

pub fn declare(module: Module) -> Module {
    let edit = Access::Project { permission: Some("stakeholders.edit"), rule: Rule::Shared };
    let items = "/api/v1/stakeholders/projects/{project_id}/plan-items";
    let one_item = "/api/v1/stakeholders/projects/{project_id}/plan-items/{item_id}";
    let record = "/api/v1/stakeholders/projects/{project_id}/plan-items/{item_id}/record";
    let events = "/api/v1/stakeholders/projects/{project_id}/events";
    let one_event = "/api/v1/stakeholders/projects/{project_id}/events/{event_id}";
    module
        .write_body("create_plan_item", Method::POST, items, edit, State::On, create_plan_item)
        .write_body("update_plan_item", Method::PATCH, one_item, edit, State::On, update_plan_item)
        .write_body("record_occurrence", Method::POST, record, edit, State::On, record_occurrence)
        .write_body("create_event", Method::POST, events, edit, State::On, add_event)
        .write_body("update_event", Method::PATCH, one_event, edit, State::On, update_event)
}
