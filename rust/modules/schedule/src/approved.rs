//! Approved change orders with a time impact that wait for the planner, as `approved_changes.py` lists
//! them, and the mark that one was worked in.

use std::collections::{HashMap, HashSet};

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule, State, Stop, Update,
    Written,
    body::{id, list, stripped},
    json, projects,
    stored::failed,
    text::is_id,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::events::lock;

const MARKS: &str = "_approved_changes_handled";
const GONE: Stop = Stop::Forward("no such schedule, which Python says");

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    module
        .get(
            "list_approved_changes",
            "/api/v1/schedule/schedules/{schedule_id}/approved-changes",
            of("schedule.read"),
            State::On,
            overview,
        )
        .write_body(
            "mark_approved_changes_handled",
            Method::POST,
            "/api/v1/schedule/schedules/{schedule_id}/approved-changes/handled",
            of("schedule.update"),
            State::On,
            mark_handled,
        )
}

#[derive(Serialize)]
struct Handling {
    by: String,
    by_name: String,
    at: String,
    note: Option<String>,
}

#[derive(Serialize)]
struct ApprovedChange {
    change_order_id: String,
    code: String,
    title: String,
    days: i32,
    approved_at: Option<String>,
    handling: Option<Handling>,
}

#[derive(Serialize, Default)]
struct Overview {
    working: bool,
    working_schedules: usize,
    awaiting: Vec<ApprovedChange>,
    handled: Vec<ApprovedChange>,
}

#[derive(sqlx::FromRow)]
struct Order {
    id: String,
    code: String,
    title: String,
    approved_at: Option<String>,
    approved_time_days: Option<i32>,
    time_impact_days: Option<i32>,
    schedule_impact_days: Option<i32>,
    metadata: Option<String>,
}

impl Order {
    /// `agreed_days`
    fn days(&self) -> i32 {
        self.approved_time_days.unwrap_or_else(|| {
            let mut entered = [self.schedule_impact_days, self.time_impact_days].into_iter().flatten();
            entered.find(|days| *days != 0).unwrap_or(0)
        })
    }
}

fn working(kind: Option<&str>, status: Option<&str>) -> bool {
    kind.filter(|kind| !kind.is_empty()).unwrap_or("master") == "master" && matches!(status, Some("draft" | "active"))
}

fn object(text: Option<&str>) -> Map<String, Value> {
    match text.and_then(|text| serde_json::from_str(text).ok()) {
        Some(Value::Object(fields)) => fields,
        _ => Map::new(),
    }
}

fn marks(metadata: &Map<String, Value>) -> Map<String, Value> {
    metadata.get(MARKS).and_then(Value::as_object).cloned().unwrap_or_default()
}

/// A value of a mark as `str(value or "")`, for the texts that a mark holds.
fn said(mark: &Value, key: &str) -> Result<String, Stop> {
    match mark.get(key) {
        None | Some(Value::Null) => Ok(String::new()),
        Some(Value::String(text)) => Ok(text.clone()),
        Some(_) => Err(Stop::Forward("a mark of another shape")),
    }
}

#[derive(sqlx::FromRow)]
struct Programme {
    project_id: String,
    schedule_type: Option<String>,
    status: Option<String>,
}

async fn programme(db: &mut PgConnection, id: &str) -> Result<Programme, Stop> {
    sqlx::query_as("SELECT project_id, schedule_type, status FROM oe_schedule_schedule WHERE id = $1")
        .bind(id)
        .fetch_optional(db)
        .await
        .map_err(failed)?
        .ok_or(GONE)
}

async fn gathered(db: &mut PgConnection, schedule: &Programme) -> Result<Overview, Stop> {
    if !working(schedule.schedule_type.as_deref(), schedule.status.as_deref()) {
        return Ok(Overview::default());
    }
    let project = &schedule.project_id;
    let stored: Vec<(Option<String>, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT schedule_type, status, metadata::text FROM oe_schedule_schedule WHERE project_id = $1 \
         ORDER BY created_at, id",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let count = stored.iter().filter(|(kind, status, _)| working(kind.as_deref(), status.as_deref())).count();
    let mut found: HashMap<String, Value> = HashMap::new();
    for (_, _, metadata) in &stored {
        for (order, mark) in marks(&object(metadata.as_deref())) {
            if !mark.is_object() {
                continue;
            }
            let earlier = match found.get(&order) {
                None => true,
                Some(known) => said(&mark, "at")? < said(known, "at")?,
            };
            if earlier {
                found.insert(order, mark);
            }
        }
    }
    let by = found.values().map(|mark| said(mark, "by")).collect::<Result<HashSet<_>, _>>()?;
    let by: Vec<String> = by.into_iter().filter(|id| is_id(id)).collect();
    let names: HashMap<String, String> = sqlx::query_as::<_, (String, String)>(
        "SELECT id::text, coalesce(nullif(full_name, ''), email) FROM oe_users_user WHERE id::text = ANY($1)",
    )
    .bind(&by)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?
    .into_iter()
    .collect();

    let orders: Vec<Order> = sqlx::query_as(
        "SELECT id, code, title, approved_at, approved_time_days, time_impact_days, schedule_impact_days, \
         metadata::text AS metadata FROM oe_changeorders_order \
         WHERE project_id = $1 AND status IN ('approved', 'executed') ORDER BY created_at, id",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    // Orders that mirror one variation order are one extension.
    let mut groups: Vec<(String, Vec<Order>)> = Vec::new();
    for order in orders.into_iter().filter(|order| order.days() != 0) {
        let key = match object(order.metadata.as_deref()).get("variation_order_id") {
            Some(Value::String(source)) if !source.is_empty() => format!("vo:{source}"),
            None | Some(Value::Null | Value::String(_)) => order.id.clone(),
            Some(_) => return Err(Stop::Forward("a variation order named another way")),
        };
        match groups.iter_mut().find(|(known, _)| *known == key) {
            Some((_, group)) => group.push(order),
            None => groups.push((key, vec![order])),
        }
    }
    let mut overview = Overview { working: true, working_schedules: count, ..Overview::default() };
    for (_, mut group) in groups {
        group.sort_by(|a, b| b.approved_at.as_deref().unwrap_or("").cmp(a.approved_at.as_deref().unwrap_or("")));
        let mark = group.iter().find_map(|order| found.get(&order.id));
        let handling = match mark {
            None => None,
            Some(mark) => {
                let by = said(mark, "by")?;
                let note = match mark.get("note") {
                    None | Some(Value::Null) => None,
                    Some(_) => Some(said(mark, "note")?),
                };
                let by_name = names.get(&by).cloned().unwrap_or_default();
                Some(Handling { by_name, at: said(mark, "at")?, note, by })
            }
        };
        let order = group.swap_remove(0);
        let row = ApprovedChange {
            days: order.days(),
            change_order_id: order.id,
            code: order.code,
            title: order.title,
            approved_at: order.approved_at,
            handling,
        };
        if row.handling.is_some() { overview.handled.push(row) } else { overview.awaiting.push(row) }
    }
    overview.awaiting.sort_by(|a, b| {
        (a.approved_at.as_deref().unwrap_or(""), &a.code).cmp(&(b.approved_at.as_deref().unwrap_or(""), &b.code))
    });
    let at = |row: &ApprovedChange| row.handling.as_ref().map(|handling| handling.at.clone()).unwrap_or_default();
    overview.handled.sort_by_key(|row| std::cmp::Reverse(at(row)));
    Ok(overview)
}

async fn overview(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("schedule_id")?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    let schedule = programme(&mut db, id).await?;
    projects::check(&ctx.pool, &schedule.project_id, &user, Rule::Shared).await?;
    Reply::json(&gathered(&mut db, &schedule).await?)
}

struct Handled {
    orders: Vec<String>,
    note: Option<String>,
}

impl Input for Handled {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let orders = fields.get("change_order_ids", list(1, 500, id))?.required()?;
        Ok(Self { orders, note: fields.get("note", stripped(0, 1000))?.optional() })
    }
}

async fn mark_handled(ctx: Ctx, user: Principal, new: Handled, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("schedule_id")?;
    let schedule = programme(change.db(), id).await?;
    projects::check(&ctx.pool, &schedule.project_id, &user, Rule::Shared).await?;
    lock(&mut change, id).await?;
    let current = gathered(change.db(), &schedule).await?;
    if !current.working {
        return Err(Stop::Forward("a programme nobody revises, which Python says"));
    }
    let named = |rows: &[ApprovedChange], order: &str| rows.iter().any(|row| row.change_order_id == order);
    if !new.orders.iter().all(|order| named(&current.awaiting, order) || named(&current.handled, order)) {
        return Err(Stop::Forward("an order that is not one of these, which Python says"));
    }
    let at: String = sqlx::query_scalar(
        "SELECT to_char(clock_timestamp() AT TIME ZONE 'utc', 'YYYY-MM-DD\"T\"HH24:MI:SS') || '+00:00'",
    )
    .fetch_one(change.db())
    .await?;
    let note = new.note.filter(|note| !note.is_empty());
    let mark = json!({"by": user.id, "at": at, "note": note});
    let fresh: Vec<&String> = new.orders.iter().filter(|order| named(&current.awaiting, order)).collect();
    if !fresh.is_empty() {
        let stored: Option<String> =
            sqlx::query_scalar("SELECT metadata::text FROM oe_schedule_schedule WHERE id = $1")
                .bind(id)
                .fetch_one(change.db())
                .await?;
        let mut metadata = match stored.as_deref() {
            None | Some("null") => Map::new(),
            Some(text) => json::record(text)?,
        };
        let mut known = marks(&metadata);
        for order in fresh {
            known.insert(order.clone(), mark.clone());
        }
        metadata.insert(MARKS.to_owned(), Value::Object(known));
        let mut update = Update::new("oe_schedule_schedule");
        update.put("metadata", json::dumps(&Value::Object(metadata)), "::text::json");
        update.run(id, change.db()).await?;
    }
    let reply = Reply::json(&gathered(change.db(), &schedule).await?)?;
    let history = History::Silent("Python writes no history for this change");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}
