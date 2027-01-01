//! Dependency links, the dates of an imported file and the way percent complete is measured.
//! Python keeps a history row only for the dates put back, and publishes no event.

use std::collections::{HashMap, HashSet, VecDeque};

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Events, Fields, History, Input, Outcome, Principal, Refusal, Reply, Rule, Stop, Update,
    Written, ask,
    body::{id, one_of, stripped, whole},
    json, moment, new_id, projects,
    stored::{Id, Record, Stored, failed},
    text::{day, py_strip},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::SILENT;

const LINKS: &str = "oe_schedule_relationship";
const TYPES: [&str; 4] = ["FS", "FF", "SS", "SF"];
/// `_MAX_SCHEDULE_DAYS` of `schemas.py`.
const MOST_DAYS: i64 = 36_500;

pub(crate) fn refused(status: StatusCode, detail: &str) -> Stop {
    Refusal::new(status, detail).into()
}

/// `coded_http_error`: a refusal the screen can translate.
fn coded(status: StatusCode, code: &str, message: &str) -> Stop {
    Refusal::new(status, json!({"error": code, "message": message})).into()
}

/// The project of a schedule, open to the user.
pub(crate) async fn schedule_project(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    schedule: &str,
) -> Result<String, Stop> {
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_schedule_schedule WHERE id = $1")
        .bind(schedule)
        .fetch_optional(change.db())
        .await?;
    let project = project.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Schedule not found"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(project)
}

#[derive(FromRow, Serialize)]
struct Link {
    id: Id,
    schedule_id: Id,
    predecessor_id: Id,
    successor_id: Id,
    relationship_type: String,
    lag_days: i32,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

pub(crate) async fn list(ctx: &Ctx, schedule: &str, limit: i64) -> Outcome {
    let rows: Vec<Link> = sqlx::query_as(concat!(
        "SELECT id, schedule_id, predecessor_id, successor_id, relationship_type, lag_days, metadata::text, ",
        moment!("created_at"),
        " AS created_at, ",
        moment!("updated_at"),
        " AS updated_at FROM oe_schedule_relationship WHERE schedule_id = $1 ORDER BY created_at, id LIMIT $2"
    ))
    .bind(schedule)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

async fn link(change: &mut Change, id: &str) -> Result<Link, Stop> {
    sqlx::query_as(concat!(
        "SELECT id, schedule_id, predecessor_id, successor_id, relationship_type, lag_days, metadata::text, ",
        moment!("created_at"),
        " AS created_at, ",
        moment!("updated_at"),
        " AS updated_at FROM oe_schedule_relationship WHERE id = $1"
    ))
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)
}

/// `refresh_mirror`: the list of predecessors an activity carries, written again from the links.
pub(crate) async fn mirror(change: &mut Change, successor: &str) -> Result<(), Stop> {
    let rows: Vec<(String, Option<String>, Option<i32>)> = sqlx::query_as(
        "SELECT predecessor_id, relationship_type, lag_days FROM oe_schedule_relationship WHERE successor_id = $1",
    )
    .bind(successor)
    .fetch_all(change.db())
    .await?;
    let listed = rows
        .into_iter()
        .map(|(predecessor, kind, lag)| {
            let kind = kind.filter(|kind| !kind.is_empty()).unwrap_or_else(|| "FS".to_owned());
            json!({"activity_id": predecessor, "type": kind.to_uppercase(), "lag_days": lag.unwrap_or(0)})
        })
        .collect();
    sqlx::query(
        "UPDATE oe_schedule_activity SET dependencies = $2::text::json, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(successor)
    .bind(json::dumps(&Value::Array(listed)))
    .execute(change.db())
    .await?;
    Ok(())
}

pub struct NewLink {
    predecessor: String,
    successor: String,
    kind: String,
    lag: i32,
}

impl Input for NewLink {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let kind = |value: &Value| stripped(0, 20)(value).filter(|kind| TYPES.contains(&kind.as_str()));
        let lag = |value: &Value| whole(-MOST_DAYS, MOST_DAYS)(value).and_then(|days| i32::try_from(days).ok());
        Ok(Self {
            predecessor: fields.get("predecessor_id", id)?.required()?,
            successor: fields.get("successor_id", id)?.required()?,
            kind: fields.get("relationship_type", kind)?.or("FS".to_owned())?,
            lag: fields.get("lag_days", lag)?.or(0)?,
        })
    }
}

/// Whether `target` is reached from `start` along the links.
fn reaches(edges: &[(String, String)], start: &str, target: &str) -> bool {
    let mut next: HashMap<&str, Vec<&str>> = HashMap::new();
    for (from, to) in edges {
        next.entry(from).or_default().push(to);
    }
    let mut seen = HashSet::from([start]);
    let mut queue = VecDeque::from([start]);
    while let Some(node) = queue.pop_front() {
        if node == target {
            return true;
        }
        for &to in next.get(node).into_iter().flatten() {
            if seen.insert(to) {
                queue.push_back(to);
            }
        }
    }
    false
}

pub async fn create_relationship(ctx: Ctx, user: Principal, new: NewLink, mut change: Change) -> Result<Written, Stop> {
    let schedule = ctx.id("schedule_id")?;
    schedule_project(&ctx, &user, &mut change, schedule).await?;
    if new.predecessor == new.successor {
        return Err(coded(StatusCode::BAD_REQUEST, "schedule_dependency_self", "An activity cannot depend on itself."));
    }
    // Two links added at once could close a circle that neither sees.
    sqlx::query("SELECT id FROM oe_schedule_schedule WHERE id = $1 FOR UPDATE")
        .bind(schedule)
        .execute(change.db())
        .await?;
    let members: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_schedule_activity WHERE schedule_id = $1 AND id IN ($2, $3)")
            .bind(schedule)
            .bind(&new.predecessor)
            .bind(&new.successor)
            .fetch_one(change.db())
            .await?;
    if members != 2 {
        return Err(coded(
            StatusCode::NOT_FOUND,
            "schedule_activity_not_in_schedule",
            "Both activities must belong to this schedule.",
        ));
    }
    let edges: Vec<(String, String)> =
        sqlx::query_as("SELECT predecessor_id, successor_id FROM oe_schedule_relationship WHERE schedule_id = $1")
            .bind(schedule)
            .fetch_all(change.db())
            .await?;
    if reaches(&edges, &new.successor, &new.predecessor) {
        return Err(coded(
            StatusCode::BAD_REQUEST,
            "schedule_dependency_cycle",
            "Adding this dependency would create a circular reference. Check the dependency chain for cycles.",
        ));
    }
    let found: Vec<(String, String, i32)> = sqlx::query_as(
        "SELECT id, relationship_type, lag_days FROM oe_schedule_relationship \
         WHERE schedule_id = $1 AND predecessor_id = $2 AND successor_id = $3 FOR UPDATE",
    )
    .bind(schedule)
    .bind(&new.predecessor)
    .bind(&new.successor)
    .fetch_all(change.db())
    .await?;
    let link_id = match found.as_slice() {
        [] => {
            let link_id = new_id();
            sqlx::query(
                "INSERT INTO oe_schedule_relationship (id, created_at, updated_at, schedule_id, predecessor_id, \
                 successor_id, relationship_type, lag_days, metadata) \
                 SELECT $1, t, t, $2, $3, $4, $5, $6, '{}'::json FROM clock_timestamp() t",
            )
            .bind(&link_id)
            .bind(schedule)
            .bind(&new.predecessor)
            .bind(&new.successor)
            .bind(&new.kind)
            .bind(new.lag)
            .execute(change.db())
            .await?;
            link_id
        }
        [(link_id, kind, lag)] => {
            let mut update = Update::new(LINKS);
            update.set("relationship_type", kind, new.kind.clone());
            update.set("lag_days", lag, new.lag);
            if update.changes() {
                update.run(link_id, change.db()).await?;
            }
            link_id.clone()
        }
        _ => return Err(Stop::Forward("a link that is stored twice")),
    };
    let row = link(&mut change, &link_id).await?;
    let reply = Reply::json(&row)?.created();
    mirror(&mut change, &new.successor).await?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn delete_relationship_between(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let schedule = ctx.id("schedule_id")?;
    let asked = |name| ask::required(ctx.query(name));
    let (predecessor, successor) = (asked("predecessor_id")?, asked("successor_id")?);
    if !oe_core::text::is_id(predecessor) || !oe_core::text::is_id(successor) {
        return Err(Stop::Forward("an activity id in another form"));
    }
    schedule_project(&ctx, &user, &mut change, schedule).await?;
    let found: Option<String> = sqlx::query_scalar(
        "DELETE FROM oe_schedule_relationship WHERE schedule_id = $1 AND predecessor_id = $2 AND successor_id = $3 \
         RETURNING id",
    )
    .bind(schedule)
    .bind(predecessor)
    .bind(successor)
    .fetch_optional(change.db())
    .await?;
    if found.is_none() {
        return Err(coded(
            StatusCode::NOT_FOUND,
            "relationship_not_found",
            "This schedule has no link between those activities.",
        ));
    }
    mirror(&mut change, successor).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

/// Lock the link of the path and let the user pass to the project of its schedule.
async fn opened_link(ctx: &Ctx, user: &Principal, change: &mut Change, id: &str) -> Result<Link, Stop> {
    let schedule: Option<String> =
        sqlx::query_scalar("SELECT schedule_id FROM oe_schedule_relationship WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let schedule = schedule.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Relationship not found"))?;
    schedule_project(ctx, user, change, &schedule).await?;
    link(change, id).await
}

pub async fn delete_relationship(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("relationship_id")?;
    let found = opened_link(&ctx, &user, &mut change, id).await?;
    sqlx::query("DELETE FROM oe_schedule_relationship WHERE id = $1").bind(id).execute(change.db()).await?;
    mirror(&mut change, &found.successor_id.0).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

pub struct LinkPatch {
    kind: Option<String>,
    lag: Option<i32>,
}

impl Input for LinkPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let lag = |value: &Value| whole(-MOST_DAYS, MOST_DAYS)(value).and_then(|days| i32::try_from(days).ok());
        Ok(Self {
            kind: fields.get("relationship_type", one_of(&TYPES))?.sent().flatten(),
            lag: fields.get("lag_days", lag)?.sent().flatten(),
        })
    }
}

pub async fn update_relationship(
    ctx: Ctx,
    user: Principal,
    patch: LinkPatch,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("relationship_id")?;
    let found = opened_link(&ctx, &user, &mut change, id).await?;
    let mut update = Update::new(LINKS);
    update.put("relationship_type", patch.kind.unwrap_or(found.relationship_type), "");
    update.put("lag_days", patch.lag.unwrap_or(found.lag_days), "");
    update.run(id, change.db()).await?;
    let row = link(&mut change, id).await?;
    let reply = Reply::json(&row)?;
    mirror(&mut change, &row.successor_id.0).await?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

/// `_parse_day`: the day a stored text starts with. In ISO form the texts order as the days do.
fn day_of(value: Option<&str>) -> Result<Option<String>, Stop> {
    let Some(value) = value else { return Ok(None) };
    let head: String = py_strip(value).chars().take(10).collect();
    if day(&head).is_some() {
        return Ok(Some(head));
    }
    // Python reads other ISO forms too, which all start with a year.
    if head.chars().take(4).filter(char::is_ascii_digit).count() == 4 {
        return Err(Stop::Forward("a date in another form"));
    }
    Ok(None)
}

/// `sync_schedule_end_date`: the end of the programme follows its last activity, milestones aside
/// unless there is nothing else.
pub(crate) async fn sync_end_date(change: &mut Change, schedule: &str) -> Result<(), Stop> {
    let rows: Vec<(Option<String>, bool)> =
        sqlx::query_as("SELECT end_date, activity_type = 'milestone' FROM oe_schedule_activity WHERE schedule_id = $1")
            .bind(schedule)
            .fetch_all(change.db())
            .await?;
    let mut work = None;
    let mut any = None;
    for (end, milestone) in &rows {
        let end = day_of(end.as_deref())?;
        any = any.max(end.clone());
        if !milestone {
            work = work.max(end);
        }
    }
    let Some(last) = work.or(any) else { return Ok(()) };
    let stored: Option<String> = sqlx::query_scalar("SELECT end_date FROM oe_schedule_schedule WHERE id = $1")
        .bind(schedule)
        .fetch_one(change.db())
        .await?;
    if day_of(stored.as_deref())?.as_ref() != Some(&last) {
        let mut update = Update::new("oe_schedule_schedule");
        update.put("end_date", last, "");
        update.run(schedule, change.db()).await?;
    }
    Ok(())
}

#[derive(FromRow)]
struct Dated {
    id: String,
    start_date: Option<String>,
    end_date: Option<String>,
    duration_days: Option<i32>,
    metadata: Stored<Value>,
}

/// A date the file gave, as it was kept. An empty one counts as none.
fn source_day<'a>(source: &'a Value, name: &str) -> Result<Option<&'a str>, Stop> {
    match source.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.as_str()).filter(|text| !text.is_empty())),
        Some(_) => Err(Stop::Forward("a source date that is no text")),
    }
}

/// Put back the dates the file gave, on every activity that was moved since.
pub async fn restore_import_source_dates(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let schedule = ctx.id("schedule_id")?;
    schedule_project(&ctx, &user, &mut change, schedule).await?;
    let metadata: Stored<Value> = sqlx::query_scalar("SELECT metadata::text FROM oe_schedule_schedule WHERE id = $1")
        .bind(schedule)
        .fetch_one(change.db())
        .await?;
    let Some(record) = metadata.0.get("import_source").filter(|record| record.is_object()) else {
        let detail = json!({"code": "schedule_not_imported", "message": "This schedule was not imported from a file"});
        return Err(Refusal::new(StatusCode::NOT_FOUND, detail).into());
    };
    if record.get("status").and_then(Value::as_str) == Some("accepted") {
        let detail = json!({"code": "import_already_accepted", "message": "The recalculated dates were accepted"});
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let rows: Vec<Dated> = sqlx::query_as(
        "SELECT id, start_date, end_date, duration_days, metadata::text AS metadata \
         FROM oe_schedule_activity WHERE schedule_id = $1 FOR NO KEY UPDATE",
    )
    .bind(schedule)
    .fetch_all(change.db())
    .await?;
    let mut moved = 0_u32;
    for row in rows {
        let Some(source) = row.metadata.0.get("source_dates").filter(|source| source.is_object()) else { continue };
        let (Some(start), Some(finish)) = (source_day(source, "start")?, source_day(source, "finish")?) else {
            continue;
        };
        if (row.start_date.as_deref(), row.end_date.as_deref()) == (Some(start), Some(finish)) {
            continue;
        }
        let mut update = Update::new("oe_schedule_activity");
        if row.start_date.as_deref() != Some(start) {
            update.put("start_date", start.to_owned(), "");
        }
        if row.end_date.as_deref() != Some(finish) {
            update.put("end_date", finish.to_owned(), "");
        }
        match source.get("duration_days") {
            Some(Value::Bool(_)) => return Err(Stop::Forward("a duration that is a flag")),
            Some(Value::Number(number)) if number.is_i64() || number.is_u64() => {
                let days = number.as_i64().and_then(|days| i32::try_from(days).ok());
                let days = days.ok_or(Stop::Forward("a duration beyond what is kept"))?;
                if row.duration_days != Some(days) {
                    update.put("duration_days", days, "");
                }
            }
            _ => {}
        }
        update.run(&row.id, change.db()).await?;
        moved += 1;
    }
    sync_end_date(&mut change, schedule).await?;
    let row = Activity {
        entity_type: "schedule",
        entity_id: schedule.to_owned(),
        action: "import_source_dates_restored",
        module: Some("oe_schedule"),
        metadata: Map::from_iter([("moved".to_owned(), json!(moved))]),
    };
    let reply = Reply::json(&json!({"schedule_id": schedule, "moved": moved}))?;
    Ok(change.done(reply, History::Rows(vec![row]), Events::Silent("Python publishes no event")))
}

pub struct PercentType(String);

impl Input for PercentType {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["percent_complete_type"])?;
        let kinds = one_of(&["physical", "duration", "units"]);
        Ok(Self(fields.get("percent_complete_type", kinds)?.required()?))
    }
}

/// `preview_percent_type`: what the new way of measuring would do to earned value.
async fn warnings(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    id: &str,
    kind: &str,
) -> Result<Vec<&'static str>, Stop> {
    let found: Option<(String, bool, bool)> = sqlx::query_as(
        "SELECT schedule_id, COALESCE(budgeted_units, 0) <= 0, COALESCE(cost_planned::numeric, 0) > 0 \
         FROM oe_schedule_activity WHERE id = $1 FOR NO KEY UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let (schedule, no_units, has_cost) = found.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Activity not found"))?;
    schedule_project(ctx, user, change, &schedule).await?;
    let mut warnings = Vec::new();
    if kind == "units" && no_units {
        warnings.push("units_type_without_budgeted_units");
    }
    if kind == "physical" {
        let (steps, weightless): (i64, bool) = sqlx::query_as(
            "SELECT count(*), COALESCE(sum(weight), 0) = 0 FROM oe_schedule_activity_step WHERE activity_id = $1",
        )
        .bind(id)
        .fetch_one(change.db())
        .await?;
        if steps == 0 && has_cost {
            warnings.push("physical_manual_pct_is_subjective");
        }
        if steps > 0 && weightless {
            warnings.push("all_steps_zero_weight");
        }
    }
    Ok(warnings)
}

fn percent_reply(id: &str, kind: &str, warnings: &[&str]) -> Result<Reply, Stop> {
    Reply::json(&json!({"activity_id": id, "percent_complete_type": kind, "evm_warnings": warnings}))
}

pub async fn set_percent_type(
    ctx: Ctx,
    user: Principal,
    asked: PercentType,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("activity_id")?;
    let warnings = warnings(&ctx, &user, &mut change, id, &asked.0).await?;
    let reply = percent_reply(id, &asked.0, &warnings)?;
    let mut update = Update::new("oe_schedule_activity");
    update.put("percent_complete_type", asked.0, "");
    update.run(id, change.db()).await?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn preview_percent_type(
    ctx: Ctx,
    user: Principal,
    asked: PercentType,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("activity_id")?;
    let warnings = warnings(&ctx, &user, &mut change, id, &asked.0).await?;
    let reply = percent_reply(id, &asked.0, &warnings)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}
