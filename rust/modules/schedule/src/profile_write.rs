//! Scheduling profiles: added, removed and given to a schedule, each with its history row.

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Events, Fields, History, Input, Outcome, Principal, Refusal, Reply, Rule, Stop, Update,
    Written, ask,
    body::{flag, id, stripped, whole},
    json, moment, new_id, projects,
    stored::{Id, failed},
    text::is_id,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{
    link_write::{refused, schedule_project},
    reads::effective,
};

const KEY: &str = "scheduling_profile_id";

#[derive(FromRow, Serialize)]
struct Profile {
    id: Id,
    project_id: Id,
    name: String,
    description: String,
    is_default: bool,
    progress_mode: String,
    lag_calendar: String,
    open_ends: String,
    critical_rule: String,
    critical_float_threshold: i32,
    created_at: String,
    updated_at: String,
}

macro_rules! profiles {
    ($tail:literal) => {
        concat!(
            "SELECT id, project_id, name, description, is_default, progress_mode, lag_calendar, open_ends, \
             critical_rule, critical_float_threshold, ",
            moment!("created_at"),
            " AS created_at, ",
            moment!("updated_at"),
            " AS updated_at FROM oe_schedule_scheduling_profile WHERE ",
            $tail
        )
    };
}

impl Profile {
    /// `PROFILE_SETTINGS` in their order.
    fn settings(&self) -> Map<String, Value> {
        Map::from_iter(
            [
                ("progress_mode", json!(self.progress_mode)),
                ("lag_calendar", json!(self.lag_calendar)),
                ("open_ends", json!(self.open_ends)),
                ("critical_rule", json!(self.critical_rule)),
                ("critical_float_threshold", json!(self.critical_float_threshold)),
            ]
            .map(|(key, value)| (key.to_owned(), value)),
        )
    }

    fn logged(&self, action: &'static str) -> History {
        History::Rows(vec![Activity {
            entity_type: "schedule_scheduling_profile",
            entity_id: self.id.0.clone(),
            action,
            module: Some("oe_schedule"),
            metadata: Map::new(),
        }])
    }
}

const QUIET: &str = "Python publishes no event for a scheduling profile";

pub struct NewProfile {
    project_id: String,
    name: String,
    description: String,
    is_default: bool,
    progress_mode: String,
    lag_calendar: String,
    open_ends: String,
    critical_rule: String,
    threshold: i32,
}

impl Input for NewProfile {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let rule = |name: &str, allowed: &[&str]| -> Result<String, Stop> {
            let read = |value: &Value| stripped(0, 40)(value).filter(|text| allowed.contains(&text.as_str()));
            fields.get(name, read)?.or(allowed[0].to_owned())
        };
        let threshold = |value: &Value| whole(0, 365)(value).and_then(|days| i32::try_from(days).ok());
        Ok(Self {
            project_id: fields.get("project_id", id)?.required()?,
            name: fields.get("name", stripped(1, 120))?.required()?,
            description: fields.get("description", stripped(0, 4000))?.or(String::new())?,
            is_default: fields.get("is_default", flag)?.or(false)?,
            // The first of each list is the default of the schema.
            progress_mode: rule("progress_mode", &["retained_logic", "progress_override", "actual_dates"])?,
            lag_calendar: rule("lag_calendar", &["elapsed", "predecessor", "successor", "project"])?,
            open_ends: rule("open_ends", &["project_finish", "own_finish"])?,
            critical_rule: rule("critical_rule", &["total_float", "longest_path"])?,
            threshold: fields.get("critical_float_threshold", threshold)?.or(0)?,
        })
    }
}

pub async fn create_profile(_: Ctx, user: Principal, new: NewProfile, mut change: Change) -> Result<Written, Stop> {
    let taken: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_schedule_scheduling_profile WHERE project_id = $1 AND name = $2 LIMIT 1")
            .bind(&new.project_id)
            .bind(&new.name)
            .fetch_optional(change.db())
            .await?;
    if taken.is_some() {
        let detail = json!({"code": "scheduling_profile_name_taken", "message": "A profile with this name exists."});
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    if new.is_default {
        sqlx::query(
            "UPDATE oe_schedule_scheduling_profile SET is_default = false, updated_at = clock_timestamp() \
             WHERE project_id = $1 AND is_default",
        )
        .bind(&new.project_id)
        .execute(change.db())
        .await?;
    }
    let profile_id = new_id();
    sqlx::query(
        "INSERT INTO oe_schedule_scheduling_profile (id, created_at, updated_at, project_id, name, description, \
         is_default, progress_mode, lag_calendar, open_ends, critical_rule, critical_float_threshold, created_by, \
         metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, '{}'::json FROM clock_timestamp() t",
    )
    .bind(&profile_id)
    .bind(&new.project_id)
    .bind(&new.name)
    .bind(&new.description)
    .bind(new.is_default)
    .bind(&new.progress_mode)
    .bind(&new.lag_calendar)
    .bind(&new.open_ends)
    .bind(&new.critical_rule)
    .bind(new.threshold)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let row: Profile =
        sqlx::query_as(profiles!("id = $1")).bind(&profile_id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    let history = row.logged("created").between(None, Some(Value::Object(row.settings())));
    Ok(change.done(reply, history, Events::Silent(QUIET)))
}

pub async fn delete_profile(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("profile_id")?;
    let row: Option<Profile> =
        sqlx::query_as(profiles!("id = $1 FOR UPDATE")).bind(id).fetch_optional(change.db()).await.map_err(failed)?;
    let row = row.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Scheduling profile not found"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_schedule_scheduling_profile WHERE id = $1").bind(id).execute(change.db()).await?;
    let mut before = Map::from_iter([("name".to_owned(), json!(row.name))]);
    before.extend(row.settings());
    let history = row.logged("deleted").between(Some(Value::Object(before)), None);
    Ok(change.done(Reply::empty(), history, Events::Silent(QUIET)))
}

#[derive(Serialize)]
struct Listed {
    items: Vec<Profile>,
    total: usize,
    offset: usize,
    limit: usize,
}

/// The profiles of a project, the default first.
pub async fn list_profiles(ctx: Ctx, user: Principal) -> Outcome {
    let asked = ask::required(ask::text(&ctx, "project_id", 32, 36)?)?;
    if !is_id(asked) {
        return Err(Stop::Forward("a project id in another form"));
    }
    projects::check(&ctx.pool, asked, &user, Rule::Shared).await?;
    let items: Vec<Profile> = sqlx::query_as(profiles!("project_id = $1 ORDER BY is_default DESC, name"))
        .bind(asked)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let total = items.len();
    Reply::json(&Listed { items, total, offset: 0, limit: total })
}

/// What was sent of a profile; a null changes nothing.
pub struct Changed {
    name: Option<String>,
    description: Option<String>,
    is_default: Option<bool>,
    progress_mode: Option<String>,
    lag_calendar: Option<String>,
    open_ends: Option<String>,
    critical_rule: Option<String>,
    threshold: Option<i32>,
}

impl Input for Changed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let rule = |name: &str, allowed: &[&str]| -> Result<Option<String>, Stop> {
            let read = |value: &Value| stripped(0, 40)(value).filter(|text| allowed.contains(&text.as_str()));
            Ok(fields.get(name, read)?.sent().flatten())
        };
        let threshold = |value: &Value| whole(0, 365)(value).and_then(|days| i32::try_from(days).ok());
        Ok(Self {
            name: fields.get("name", stripped(1, 120))?.sent().flatten(),
            description: fields.get("description", stripped(0, 4000))?.sent().flatten(),
            is_default: fields.get("is_default", flag)?.sent().flatten(),
            progress_mode: rule("progress_mode", &["retained_logic", "progress_override", "actual_dates"])?,
            lag_calendar: rule("lag_calendar", &["elapsed", "predecessor", "successor", "project"])?,
            open_ends: rule("open_ends", &["project_finish", "own_finish"])?,
            critical_rule: rule("critical_rule", &["total_float", "longest_path"])?,
            threshold: fields.get("critical_float_threshold", threshold)?.sent().flatten(),
        })
    }
}

pub async fn update_profile(ctx: Ctx, user: Principal, new: Changed, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("profile_id")?;
    let row: Option<Profile> =
        sqlx::query_as(profiles!("id = $1 FOR UPDATE")).bind(id).fetch_optional(change.db()).await.map_err(failed)?;
    let row = row.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Scheduling profile not found"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    if let Some(name) = new.name.as_ref().filter(|name| **name != row.name) {
        let taken: Option<String> = sqlx::query_scalar(
            "SELECT id FROM oe_schedule_scheduling_profile WHERE project_id = $1 AND name = $2 AND id <> $3 LIMIT 1",
        )
        .bind(&row.project_id.0)
        .bind(name)
        .bind(id)
        .fetch_optional(change.db())
        .await?;
        if taken.is_some() {
            let detail =
                json!({"code": "scheduling_profile_name_taken", "message": "A profile with this name exists."});
            return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
        }
    }
    if new.is_default == Some(true) {
        sqlx::query(
            "UPDATE oe_schedule_scheduling_profile SET is_default = false, updated_at = clock_timestamp() \
             WHERE project_id = $1 AND is_default AND id <> $2",
        )
        .bind(&row.project_id.0)
        .bind(id)
        .execute(change.db())
        .await?;
    }
    let mut update = Update::new("oe_schedule_scheduling_profile");
    if let Some(name) = &new.name {
        update.set("name", &row.name, name.clone());
    }
    if let Some(description) = &new.description {
        update.set("description", &row.description, description.clone());
    }
    if let Some(is_default) = new.is_default {
        update.set("is_default", &row.is_default, is_default);
    }
    if let Some(mode) = &new.progress_mode {
        update.set("progress_mode", &row.progress_mode, mode.clone());
    }
    if let Some(lag) = &new.lag_calendar {
        update.set("lag_calendar", &row.lag_calendar, lag.clone());
    }
    if let Some(ends) = &new.open_ends {
        update.set("open_ends", &row.open_ends, ends.clone());
    }
    if let Some(rule) = &new.critical_rule {
        update.set("critical_rule", &row.critical_rule, rule.clone());
    }
    if let Some(threshold) = new.threshold {
        update.set("critical_float_threshold", &row.critical_float_threshold, threshold);
    }
    update.run(id, change.db()).await?;
    let after: Profile = sqlx::query_as(profiles!("id = $1")).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&after)?;
    let history =
        after.logged("updated").between(Some(Value::Object(row.settings())), Some(Value::Object(after.settings())));
    Ok(change.done(reply, history, Events::Silent(QUIET)))
}

pub struct Assigned(Option<String>);

impl Input for Assigned {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("profile_id", id)?.sent().flatten()))
    }
}

pub async fn assign_schedule_profile(
    ctx: Ctx,
    user: Principal,
    asked: Assigned,
    mut change: Change,
) -> Result<Written, Stop> {
    let schedule = ctx.id("schedule_id")?;
    let project = schedule_project(&ctx, &user, &mut change, schedule).await?;
    if let Some(profile) = &asked.0 {
        let found: Option<String> =
            sqlx::query_scalar("SELECT id FROM oe_schedule_scheduling_profile WHERE id = $1 AND project_id = $2")
                .bind(profile)
                .bind(&project)
                .fetch_optional(change.db())
                .await?;
        if found.is_none() {
            return Err(refused(StatusCode::NOT_FOUND, "Scheduling profile not found"));
        }
    }
    let stored: String =
        sqlx::query_scalar("SELECT metadata::text FROM oe_schedule_schedule WHERE id = $1 FOR NO KEY UPDATE")
            .bind(schedule)
            .fetch_one(change.db())
            .await?;
    let mut fields = if stored == "null" { Map::new() } else { json::record(&stored)? };
    let previous = fields.get(KEY).cloned().unwrap_or(Value::Null);
    match &asked.0 {
        Some(profile) => {
            fields.insert(KEY.to_owned(), json!(profile));
        }
        None => {
            // The other keys keep their order.
            fields = fields.into_iter().filter(|(key, _)| key != KEY).collect();
        }
    }
    let mut update = Update::new("oe_schedule_schedule");
    update.put("metadata", json::dumps(&Value::Object(fields)), "::text::json");
    update.run(schedule, change.db()).await?;
    let reply = Reply::json(&effective(change.db(), schedule).await?)?;
    let history = History::Rows(vec![Activity {
        entity_type: "schedule",
        entity_id: schedule.to_owned(),
        action: "scheduling_profile_assigned",
        module: Some("oe_schedule"),
        metadata: Map::new(),
    }])
    .between(Some(json!({KEY: previous})), Some(json!({KEY: asked.0})));
    Ok(change.done(reply, history, Events::Silent(QUIET)))
}
