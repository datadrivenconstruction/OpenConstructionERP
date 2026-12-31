//! Creating and editing an interface, with its history row, its audit row and its event. A pin on
//! a sheet or model, a restricted interface and whatever Python words itself are left to Python.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Entry, Event, Events, Fields, History, Input, Module, Principal, Refusal, Reply,
    Rule, State, Stop, Update, Written,
    body::{day, id, one_of, stripped, whole},
    new_id,
    stored::failed,
};
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{INTERFACE, Interface, SEEN};

const UNSEEN: Stop = Stop::Forward("Python words this refusal");
const EVENT: &str = "interface_management.interface.status_changed";
const TYPES: [&str; 6] = ["physical", "functional", "contractual", "spatial", "information", "schedule"];
const STATUSES: [&str; 7] = ["identified", "open", "in_progress", "agreed", "closed", "disputed", "on_hold"];
const PRIORITIES: [&str; 4] = ["low", "medium", "high", "critical"];

/// The free text columns, with their longest value.
const TEXTS: [(&str, usize); 10] = [
    ("description", 20000),
    ("owner_party", 255),
    ("accepter_party", 255),
    ("discipline_from", 60),
    ("discipline_to", 60),
    ("work_package_from", 120),
    ("work_package_to", 120),
    ("location", 500),
    ("notes", 20000),
    ("priority", 0),
];
const DATES: [&str; 3] = ["need_by_date", "agreed_date", "closed_date"];
const IDS: [&str; 4] = ["owner_subcontractor_id", "accepter_subcontractor_id", "rfi_id", "schedule_activity_id"];

/// A day, kept as it was written.
fn date(value: &Value) -> Option<String> {
    day(value)?;
    value.as_str().map(str::to_owned)
}

/// A column and the value sent for it, `None` for null.
type Sent = Vec<(&'static str, Option<String>)>;

fn sent_columns(body: &Fields) -> Result<Sent, Stop> {
    let mut sent = Sent::new();
    for (column, most) in TEXTS {
        let value = if column == "priority" {
            body.get(column, one_of(&PRIORITIES))?.sent()
        } else {
            body.get(column, stripped(0, most))?.sent()
        };
        sent.extend(value.map(|value| (column, value)));
    }
    sent.extend(body.get("interface_type", one_of(&TYPES))?.sent().map(|value| ("interface_type", value)));
    for column in DATES {
        sent.extend(body.get(column, date)?.sent().map(|value| (column, value)));
    }
    for column in IDS {
        sent.extend(body.get(column, id)?.sent().map(|value| (column, value)));
    }
    Ok(sent)
}

fn anchored(body: &Fields) -> Result<bool, Stop> {
    let sent = body.get("location_anchor", |value| Some(value.clone()))?.sent();
    match sent {
        Some(Some(_)) => Err(Stop::Forward("a pin for Python's schema")),
        other => Ok(other.is_some()),
    }
}

struct New {
    reference: String,
    title: String,
    status: String,
    sort_order: i64,
    columns: Sent,
}

impl Input for New {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        anchored(body)?;
        Ok(Self {
            reference: body.get("reference", stripped(1, 40))?.required()?,
            title: body.get("title", stripped(1, 255))?.required()?,
            status: body.get("status", one_of(&STATUSES))?.or("identified".to_owned())?,
            sort_order: body.get("sort_order", whole(0, i64::from(i32::MAX)))?.or(0)?,
            columns: sent_columns(body)?,
        })
    }
}

fn value<'a>(columns: &'a Sent, name: &str) -> Option<&'a str> {
    columns.iter().find(|column| column.0 == name).and_then(|column| column.1.as_deref())
}

/// Python words the refusal of a reference the project already uses.
async fn unused(db: &mut PgConnection, project: &str, reference: &str, own: Option<&str>) -> Result<(), Stop> {
    let taken: Option<i32> = sqlx::query_scalar(
        "SELECT 1 FROM oe_interface_mgmt_interface WHERE project_id = $1 AND reference = $2 \
         AND ($3::text IS NULL OR id <> $3) LIMIT 1",
    )
    .bind(project)
    .bind(reference)
    .bind(own)
    .fetch_optional(db)
    .await
    .map_err(failed)?;
    if taken.is_some() { Err(UNSEEN) } else { Ok(()) }
}

fn unlinked(detail: &'static str) -> Stop {
    Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into()
}

async fn linked(db: &mut PgConnection, project: &str, rfi: Option<&str>, activity: Option<&str>) -> Result<(), Stop> {
    if let Some(activity) = activity {
        let found: Option<i32> = sqlx::query_scalar(
            "SELECT 1 FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON s.id = a.schedule_id \
             WHERE a.id = $1 AND s.project_id = $2",
        )
        .bind(activity)
        .bind(project)
        .fetch_optional(&mut *db)
        .await
        .map_err(failed)?;
        if found.is_none() {
            return Err(unlinked("schedule_activity_id does not name an activity of this project's schedules"));
        }
    }
    if let Some(rfi) = rfi {
        let found: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_rfi_rfi WHERE id = $1 AND project_id = $2")
            .bind(rfi)
            .bind(project)
            .fetch_optional(db)
            .await
            .map_err(failed)?;
        if found.is_none() {
            return Err(unlinked("rfi_id does not name an RFI of this project"));
        }
    }
    Ok(())
}

struct Step<'a> {
    project: &'a str,
    interface: &'a str,
    reference: &'a str,
    event: &'static str,
    from: Option<&'a str>,
    to: &'a str,
    actor: &'a str,
    comment: Option<&'a str>,
}

/// `_record`: the history row, and what the audit log and the event bus get of it.
async fn record(db: &mut PgConnection, step: Step<'_>) -> Result<(History, Events), Stop> {
    let changed: String = sqlx::query_scalar(
        "INSERT INTO oe_interface_mgmt_history (id, created_at, updated_at, project_id, interface_id, event, \
         from_status, to_status, actor_id, comment, approval_instance_id, changed_at) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, NULL, t FROM clock_timestamp() t \
         RETURNING replace(to_char(changed_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
         '.000000+', '+')",
    )
    .bind(new_id())
    .bind(step.project)
    .bind(step.interface)
    .bind(step.event)
    .bind(step.from)
    .bind(step.to)
    .bind(step.actor)
    .bind(step.comment)
    .fetch_one(db)
    .await
    .map_err(failed)?;
    let mut metadata = Map::new();
    metadata.insert("reference".to_owned(), Value::from(step.reference));
    let activity = Activity {
        entity_type: "interface",
        entity_id: step.interface.to_owned(),
        action: step.event,
        module: Some("interface_management"),
        metadata,
    };
    let mut row = Entry::of(activity);
    row.from = step.from.map(str::to_owned);
    row.to = Some(step.to.to_owned());
    row.reason = step.comment.map(str::to_owned);
    row.parent = Some(("project", step.project.to_owned()));
    let data = json!({
        "project_id": step.project,
        "interface_id": step.interface,
        "reference": step.reference,
        "event": step.event,
        "from_status": step.from,
        "to_status": step.to,
        "actor_id": step.actor,
        "comment": step.comment,
        "approval_instance_id": null,
        "changed_at": changed,
    });
    let event = Event {
        name: EVENT,
        source_module: "interface_management",
        object: format!("interface:{}", step.interface),
        data,
    };
    Ok((History::Full(Box::new(row)), Events::Send(vec![event])))
}

async fn answer(ctx: &Ctx, user: &Principal, change: &mut Change, interface: &str) -> Result<Reply, Stop> {
    let row: Interface = sqlx::query_as(INTERFACE)
        .bind(interface)
        .bind(ctx.project()?)
        .bind(&user.id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    Reply::json(&row)
}

fn cast(column: &str) -> &'static str {
    if DATES.contains(&column) { "::text::date" } else { "" }
}

async fn create_interface(ctx: Ctx, user: Principal, mut new: New, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    unused(change.db(), &project, &new.reference, None).await?;
    let rfi = value(&new.columns, "rfi_id");
    linked(change.db(), &project, rfi, value(&new.columns, "schedule_activity_id")).await?;
    let today: String = sqlx::query_scalar("SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD')")
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let agreed = matches!(new.status.as_str(), "agreed" | "closed");
    for (column, due) in [("agreed_date", agreed), ("closed_date", new.status == "closed")] {
        if due && value(&new.columns, column).is_none() {
            new.columns.retain(|held| held.0 != column);
            new.columns.push((column, Some(today.clone())));
        }
    }
    let row = new_id();
    let mut sql = sqlx::QueryBuilder::new(
        "INSERT INTO oe_interface_mgmt_interface (id, created_at, updated_at, project_id, reference, title, \
         status, sort_order, created_by, location_anchor",
    );
    let columns: Vec<(&str, &str)> =
        new.columns.iter().filter_map(|(column, held)| Some((*column, held.as_deref()?))).collect();
    for (column, _) in &columns {
        sql.push(", ").push(*column);
    }
    sql.push(") VALUES (").push_bind(&row).push(", clock_timestamp(), clock_timestamp(), ").push_bind(&project);
    sql.push(", ").push_bind(&new.reference).push(", ").push_bind(&new.title);
    sql.push(", ").push_bind(&new.status).push(", ").push_bind(new.sort_order).push(", ").push_bind(&user.id);
    sql.push(", 'null'::json");
    for (column, held) in &columns {
        sql.push(", ").push_bind(*held).push(cast(column));
    }
    sql.push(")").build().execute(change.db()).await.map_err(failed)?;
    let step = Step {
        project: &project,
        interface: &row,
        reference: &new.reference,
        event: "created",
        from: None,
        to: &new.status,
        actor: &user.id,
        comment: None,
    };
    let (history, events) = record(change.db(), step).await?;
    let reply = answer(&ctx, &user, &mut change, &row).await?.created();
    Ok(change.done(reply, history, events))
}

struct Edit {
    reference: Option<String>,
    title: Option<String>,
    status: Option<String>,
    sort_order: Option<i64>,
    unpin: bool,
    comment: Option<String>,
    columns: Sent,
}

impl Input for Edit {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        let null = || Stop::Forward("a null for a column that takes none");
        Ok(Self {
            reference: body.get("reference", stripped(1, 40))?.sent().map(|sent| sent.ok_or_else(null)).transpose()?,
            title: body.get("title", stripped(1, 255))?.sent().map(|sent| sent.ok_or_else(null)).transpose()?,
            // A null status is left out by the service.
            status: body.get("status", one_of(&STATUSES))?.sent().flatten(),
            sort_order: body
                .get("sort_order", whole(0, i64::from(i32::MAX)))?
                .sent()
                .map(|sent| sent.ok_or_else(null))
                .transpose()?,
            unpin: anchored(body)?,
            comment: body.get("status_comment", stripped(0, 2000))?.optional(),
            columns: sent_columns(body)?,
        })
    }
}

#[derive(FromRow)]
struct Held {
    reference: String,
    title: String,
    status: String,
    sort_order: i32,
    pinned: bool,
    anchor_document_id: Option<String>,
    columns: String,
}

async fn update_interface(ctx: Ctx, user: Principal, mut edit: Edit, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("interface_id")?;
    let project = ctx.project()?.to_owned();
    let seen: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_interface_mgmt_interface WHERE id = $1 AND project_id = $2 FOR UPDATE")
            .bind(row)
            .bind(&project)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    seen.ok_or(UNSEEN)?;
    sqlx::query(SEEN).bind(row).bind(&project).bind(&user.id).fetch_optional(change.db()).await?.ok_or(UNSEEN)?;
    let held: Held = sqlx::query_as(
        "SELECT reference, title, status, sort_order, \
         COALESCE(location_anchor::text, 'null') <> 'null' AS pinned, anchor_document_id, \
         to_jsonb(s)::text AS columns FROM oe_interface_mgmt_interface s WHERE id = $1",
    )
    .bind(row)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let columns: Map<String, Value> =
        serde_json::from_str(&held.columns).map_err(|_| Stop::Forward("a row that cannot be read"))?;
    let before = |column: &str| columns.get(column).and_then(Value::as_str);
    if let Some(reference) = edit.reference.as_deref().filter(|reference| *reference != held.reference) {
        unused(change.db(), &project, reference, Some(row)).await?;
    }
    let changed = |column: &str| value(&edit.columns, column).filter(|new| before(column) != Some(*new));
    linked(change.db(), &project, changed("rfi_id"), changed("schedule_activity_id")).await?;
    let moving = edit.status.clone().filter(|status| *status != held.status);
    if let Some(status) = moving.as_deref() {
        if status == "closed" && held.status != "agreed" {
            let detail = format!("An interface can only be closed once it is agreed (it is {})", held.status);
            return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
        }
        if status == "agreed" {
            let route: Option<String> = sqlx::query_scalar(
                "SELECT status FROM oe_approval_routes_instance WHERE target_kind = 'interface' AND target_id = $1 \
                 ORDER BY started_at DESC LIMIT 1",
            )
            .bind(row)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
            if route.is_some_and(|route| route != "approved" && route != "cancelled") {
                return Err(UNSEEN);
            }
        }
        let today: String = sqlx::query_scalar("SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD')")
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
        let dated = [("agreed_date", matches!(status, "agreed" | "closed")), ("closed_date", status == "closed")];
        for (column, due) in dated {
            let sent = edit.columns.iter().find(|held| held.0 == column).map(|held| held.1.is_some());
            if due && !sent.unwrap_or_else(|| before(column).is_some()) {
                edit.columns.retain(|held| held.0 != column);
                edit.columns.push((column, Some(today.clone())));
            }
        }
    }
    let mut update = Update::new("oe_interface_mgmt_interface");
    if let Some(reference) = &edit.reference {
        update.set("reference", &held.reference, reference.clone());
    }
    if let Some(title) = &edit.title {
        update.set("title", &held.title, title.clone());
    }
    if let Some(status) = &moving {
        update.put("status", status.clone(), "");
    }
    if let Some(order) = edit.sort_order.filter(|order| *order != i64::from(held.sort_order)) {
        update.put("sort_order", order, "");
    }
    for (column, new) in &edit.columns {
        if before(column) != new.as_deref() {
            update.put(column, new.clone(), cast(column));
        }
    }
    if edit.unpin {
        if held.pinned {
            update.put("location_anchor", "null", "::json");
        }
        if held.anchor_document_id.is_some() {
            update.put("anchor_document_id", None::<String>, "");
        }
    }
    update.run(row, change.db()).await?;
    let (history, events) = match &moving {
        Some(status) => {
            let step = Step {
                project: &project,
                interface: row,
                reference: edit.reference.as_deref().unwrap_or(&held.reference),
                event: "status_changed",
                from: Some(&held.status),
                to: status,
                actor: &user.id,
                comment: edit.comment.as_deref(),
            };
            record(change.db(), step).await?
        }
        None => (History::Silent("only a move of the status is recorded"), Events::Silent("and announced")),
    };
    let reply = answer(&ctx, &user, &mut change, row).await?;
    Ok(change.done(reply, history, events))
}

pub(crate) fn declare(module: Module) -> Module {
    let write = Access::Project { permission: Some("interface_management.write"), rule: Rule::Shared };
    module
        .write_body(
            "create_interface",
            Method::POST,
            "/api/v1/interface-management/projects/{project_id}/interfaces",
            write,
            State::On,
            create_interface,
        )
        .write_body(
            "update_interface",
            Method::PATCH,
            "/api/v1/interface-management/projects/{project_id}/interfaces/{interface_id}",
            write,
            State::On,
            update_interface,
        )
}
