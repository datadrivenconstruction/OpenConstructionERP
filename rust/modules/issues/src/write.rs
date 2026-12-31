//! Saved views and the acknowledgement of a guest's answer. Python keeps no history of either and
//! publishes no event.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{day, flag, id, list, one_of, text},
    json, new_id, projects,
    stored::{Record, failed},
    text::py_strip,
};
use serde_json::Value;

use crate::{GuestResponse, View, ViewRow};

const SILENT: (History, Events) =
    (History::Silent("the register keeps no history here"), Events::Silent("and publishes no event"));

const SORTS: [&str; 3] = ["priority", "due", "created"];

/// `IssueFilters` as `model_dump(exclude_defaults=True)` stores it: in the order of the schema,
/// without what is at its default. A list of known words is left to Python, which keeps the words.
fn filters(value: &Value) -> Option<Record> {
    let sent = value.as_object()?;
    let mut kept = Record::new();
    for name in ["sources", "statuses", "priorities"] {
        match sent.get(name) {
            None | Some(Value::Null) => {}
            Some(Value::Array(items)) if items.is_empty() => {}
            Some(_) => return None,
        }
    }
    let words = |kept: &mut Record, name: &str, most: usize| -> Option<()> {
        match sent.get(name) {
            None | Some(Value::Null) => Some(()),
            Some(value) => {
                let word = text(0, most)(value)?;
                kept.insert(name.to_owned(), Value::String(word));
                Some(())
            }
        }
    };
    let ticked = |kept: &mut Record, name: &str| -> Option<()> {
        match sent.get(name) {
            None => Some(()),
            Some(value) => {
                if flag(value)? {
                    kept.insert(name.to_owned(), Value::Bool(true));
                }
                Some(())
            }
        }
    };
    for (name, most) in [("assignee", 255), ("raised_by", 255), ("company", 255)] {
        words(&mut kept, name, most)?;
    }
    for name in ["assigned_to_me", "issued_by_me", "my_team", "overdue", "due_this_week"] {
        ticked(&mut kept, name)?;
    }
    for name in ["due_from", "due_to"] {
        match sent.get(name) {
            None | Some(Value::Null) => {}
            Some(value) => {
                day(value)?;
                kept.insert(name.to_owned(), value.clone());
            }
        }
    }
    for (name, most) in [("document_id", 64), ("file_version_id", 64), ("location", 200), ("q", 200)] {
        words(&mut kept, name, most)?;
    }
    ticked(&mut kept, "stale_only")?;
    match sent.get("ids") {
        None | Some(Value::Null) => {}
        Some(value) => {
            list(0, 500, Value::as_str)(value)?;
            kept.insert("ids".to_owned(), value.clone());
        }
    }
    Some(kept)
}

pub struct NewView {
    project: String,
    name: String,
    filters: Record,
    sort: String,
    shared: bool,
}

impl Input for NewView {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("name", text(1, 120))?.required()?,
            filters: fields.get("filters", filters)?.or(Record::new())?,
            sort: fields.get("sort", one_of(&SORTS))?.or("priority".to_owned())?,
            shared: fields.get("is_shared", flag)?.or(false)?,
        })
    }
}

pub async fn create(_: Ctx, user: Principal, new: NewView, mut change: Change) -> Result<Written, Stop> {
    let row: ViewRow = sqlx::query_as(concat!(
        "INSERT INTO oe_issues_saved_view AS v \
         (id, created_at, updated_at, project_id, owner_id, name, filters, sort, is_shared) \
         SELECT $1, t, t, $2, $3, $4, $5::text::json, $6, $7 FROM clock_timestamp() t \
         RETURNING v.id, v.project_id, v.owner_id, v.name, v.filters::text AS filters, v.sort, v.is_shared, \
         true AS is_mine, ",
        oe_core::moment!("v.created_at"),
        " AS created_at, ",
        oe_core::moment!("v.updated_at"),
        " AS updated_at"
    ))
    .bind(new_id())
    .bind(&new.project)
    .bind(&user.id)
    .bind(py_strip(&new.name))
    .bind(json::dumps(&Value::Object(new.filters.clone())))
    .bind(&new.sort)
    .bind(new.shared)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&View::from(row))?.ordered_as(&new.filters)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

/// The view in the path, locked. Another person's view that is not shared is not there; one of a
/// project the user cannot open is refused as the project is; only the owner goes on.
async fn owned(ctx: &Ctx, user: &Principal, change: &mut Change, refusal: &str) -> Result<View, Stop> {
    let row: Option<ViewRow> = sqlx::query_as(concat!(
        "SELECT v.id, v.project_id, v.owner_id, v.name, v.filters::text AS filters, v.sort, v.is_shared, ",
        "v.owner_id::text = $2 AS is_mine, ",
        oe_core::moment!("v.created_at"),
        " AS created_at, ",
        oe_core::moment!("v.updated_at"),
        " AS updated_at FROM oe_issues_saved_view v WHERE v.id::text = $1 FOR UPDATE"
    ))
    .bind(ctx.id("view_id")?)
    .bind(&user.id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let view = row
        .filter(|row| row.is_shared || row.is_mine)
        .map(View::from)
        .ok_or_else(|| Stop::from(Refusal::new(StatusCode::NOT_FOUND, "Saved view not found")))?;
    projects::check(&ctx.pool, &view.project_id.0, user, Rule::Shared).await?;
    if !view.is_mine {
        return Err(Refusal::new(StatusCode::FORBIDDEN, refusal).into());
    }
    Ok(view)
}

pub struct ViewChange {
    name: Option<String>,
    filters: Option<Record>,
    sort: Option<String>,
    shared: Option<bool>,
}

impl Input for ViewChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", text(1, 120))?.optional(),
            filters: fields.get("filters", filters)?.optional(),
            sort: fields.get("sort", one_of(&SORTS))?.optional(),
            shared: fields.get("is_shared", flag)?.optional(),
        })
    }
}

pub async fn update(ctx: Ctx, user: Principal, new: ViewChange, mut change: Change) -> Result<Written, Stop> {
    let mut view = owned(&ctx, &user, &mut change, "Only the owner can change a saved view").await?;
    let mut update = Update::new("oe_issues_saved_view");
    if let Some(name) = new.name {
        let name = py_strip(&name).to_owned();
        update.set("name", &view.name, name.clone());
        view.name = name;
    }
    if let Some(filters) = new.filters {
        if filters != view.filters {
            update.put("filters", json::dumps(&Value::Object(filters.clone())), "::text::json");
        }
        view.filters = filters;
    }
    if let Some(sort) = new.sort {
        update.set("sort", &view.sort, sort.clone());
        view.sort = sort;
    }
    if let Some(shared) = new.shared {
        update.set("is_shared", &view.is_shared, shared);
        view.is_shared = shared;
    }
    if let Some(at) = update.run(&view.id.0, change.db()).await? {
        view.updated_at = at;
    }
    let reply = Reply::json(&view)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let view = owned(&ctx, &user, &mut change, "Only the owner can delete a saved view").await?;
    sqlx::query("DELETE FROM oe_issues_saved_view WHERE id::text = $1").bind(&view.id.0).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

pub async fn acknowledge(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("response_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id::text FROM oe_issues_guest_response WHERE id::text = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or_else(|| Stop::from(Refusal::new(StatusCode::NOT_FOUND, "Response not found")))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let mut answer: GuestResponse = sqlx::query_as(concat!(
        "SELECT g.id, g.kind, g.guest_name, g.guest_company, g.body, ",
        oe_core::moment!("g.created_at"),
        " AS created_at, g.guest_email, g.source, g.source_id, g.share_link_id, g.acknowledged \
         FROM oe_issues_guest_response g WHERE g.id::text = $1"
    ))
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let mut update = Update::new("oe_issues_guest_response");
    update.set("acknowledged", &answer.acknowledged, true);
    update.run(&answer.id.0, change.db()).await?;
    answer.acknowledged = true;
    let reply = Reply::json(&answer)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}
