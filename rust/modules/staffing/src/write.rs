//! Handovers and the removal of a fill or a position. A change that would open a revision of the plan
//! is left to Python.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State,
    Stop, Update, Written,
    body::{id, one_of, stripped, whole},
    new_id,
    stored::failed,
};
use serde_json::{Map, Value, json};
use sqlx::Row;

use crate::Handover;

macro_rules! at {
    ($path:literal) => {
        concat!("/api/v1/staffing/projects/{project_id}/", $path)
    };
}

pub(crate) const FILE: &str = "modules/staffing/messages";

/// The body of a `StaffingError`.
pub(crate) fn refused(ctx: &Ctx, status: StatusCode, code: &str, empty: &[&str]) -> Result<Stop, Stop> {
    let key = format!("staffing.errors.{code}");
    let mut detail = json!({"code": code, "message_key": key, "message": ctx.texts(FILE)?.say(&key, &[])?});
    if !empty.is_empty() {
        let violations: Vec<Value> = empty.iter().map(|name| json!({"code": code, "ref": name})).collect();
        detail["violations"] = violations.into();
    }
    Ok(Refusal::new(status, detail).into())
}

pub(crate) fn refuse<T>(ctx: &Ctx, status: StatusCode, code: &str) -> Result<T, Stop> {
    Err(refused(ctx, status, code, &[])?)
}

pub(crate) fn done(
    change: Change,
    reply: Reply,
    entity_type: &'static str,
    row: &str,
    action: &'static str,
) -> Written {
    let activity =
        Activity { entity_type, entity_id: row.to_owned(), action, module: Some("staffing"), metadata: Map::new() };
    change.done(reply, History::Rows(vec![activity]), Events::Silent("staffing publishes nothing for these changes"))
}

/// The state of the project's plan, locked until the change is in.
pub(crate) async fn not_in_review(ctx: &Ctx, change: &mut Change) -> Result<String, Stop> {
    let status: Option<String> =
        sqlx::query_scalar("SELECT status FROM oe_staffing_plan WHERE project_id = $1 FOR UPDATE")
            .bind(ctx.project()?)
            .fetch_optional(change.db())
            .await?;
    let Some(status) = status else {
        return refuse(ctx, StatusCode::NOT_FOUND, "plan_missing");
    };
    if status == "in_review" {
        return refuse(ctx, StatusCode::CONFLICT, "plan_in_review");
    }
    Ok(status)
}

/// `_open_for_edit`: an approved or binding plan opens a revision, which is Python's.
pub(crate) async fn open_for_edit(ctx: &Ctx, change: &mut Change) -> Result<(), Stop> {
    match not_in_review(ctx, change).await?.as_str() {
        "draft" | "revising" => Ok(()),
        _ => Err(Stop::Forward("a change that opens a revision of the plan")),
    }
}

/// One record of the project: the first column of the row, or the 404.
async fn child(ctx: &Ctx, change: &mut Change, sql: &'static str, row: &str, missing: &str) -> Result<String, Stop> {
    let found = sqlx::query(sql).bind(row).bind(ctx.project()?).fetch_optional(change.db()).await?;
    match found {
        Some(found) => found.try_get(0).map_err(failed),
        None => refuse(ctx, StatusCode::NOT_FOUND, missing),
    }
}

async fn view(change: &mut Change, row: &str) -> Result<Reply, Stop> {
    let handover: Handover = sqlx::query_as(
        "SELECT id, from_fill_id, to_position_id, overlap_days, scope, status FROM oe_staffing_handover \
          WHERE id = $1",
    )
    .bind(row)
    .fetch_one(change.db())
    .await?;
    Reply::json(&handover)
}

struct NewHandover {
    fill: String,
    position: String,
    overlap_days: i64,
    scope: String,
}

impl Input for NewHandover {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["from_fill_id", "to_position_id", "overlap_days", "scope"])?;
        Ok(Self {
            fill: body.get("from_fill_id", id)?.required()?,
            position: body.get("to_position_id", id)?.required()?,
            overlap_days: body.get("overlap_days", whole(0, 3650))?.or(0)?,
            scope: body.get("scope", stripped(0, 4000))?.or(String::new())?,
        })
    }
}

async fn create_handover(ctx: Ctx, _: Principal, new: NewHandover, mut change: Change) -> Result<Written, Stop> {
    open_for_edit(&ctx, &mut change).await?;
    let giver = child(
        &ctx,
        &mut change,
        "SELECT position_id FROM oe_staffing_fill WHERE id = $1 AND project_id = $2",
        &new.fill,
        "fill_not_found",
    )
    .await?;
    child(
        &ctx,
        &mut change,
        "SELECT id FROM oe_staffing_position WHERE id = $1 AND project_id = $2",
        &new.position,
        "position_not_found",
    )
    .await?;
    if giver == new.position {
        return refuse(&ctx, StatusCode::UNPROCESSABLE_ENTITY, "handover_same_position");
    }
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_staffing_handover \
         (id, created_at, updated_at, project_id, from_fill_id, to_position_id, overlap_days, scope, status) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, 'planned' FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(ctx.project()?)
    .bind(&new.fill)
    .bind(&new.position)
    .bind(new.overlap_days as i32)
    .bind(&new.scope)
    .execute(change.db())
    .await?;
    let reply = view(&mut change, &row).await?.created();
    Ok(done(change, reply, "staffing_handover", &row, "handover_created"))
}

struct HandoverChange {
    overlap_days: Option<Option<i64>>,
    scope: Option<Option<String>>,
    status: Option<Option<String>>,
}

impl Input for HandoverChange {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["overlap_days", "scope", "status"])?;
        Ok(Self {
            overlap_days: body.get("overlap_days", whole(0, 3650))?.sent(),
            scope: body.get("scope", stripped(0, 4000))?.sent(),
            status: body.get("status", one_of(&["planned", "done"]))?.sent(),
        })
    }
}

async fn update_handover(ctx: Ctx, _: Principal, sent: HandoverChange, mut change: Change) -> Result<Written, Stop> {
    // By name, as `_refuse_nulls` sorts them.
    let empty: Vec<&str> = [
        ("overlap_days", matches!(sent.overlap_days, Some(None))),
        ("scope", matches!(sent.scope, Some(None))),
        ("status", matches!(sent.status, Some(None))),
    ]
    .into_iter()
    .filter_map(|(name, is_null)| is_null.then_some(name))
    .collect();
    if !empty.is_empty() {
        return Err(refused(&ctx, StatusCode::UNPROCESSABLE_ENTITY, "field_required", &empty)?);
    }
    open_for_edit(&ctx, &mut change).await?;
    let row = ctx.id("handover_id")?;
    let old = sqlx::query(
        "SELECT overlap_days, scope, status FROM oe_staffing_handover WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(row)
    .bind(ctx.project()?)
    .fetch_optional(change.db())
    .await?;
    let Some(old) = old else {
        return refuse(&ctx, StatusCode::NOT_FOUND, "handover_not_found");
    };
    let mut update = Update::new("oe_staffing_handover");
    if let Some(Some(days)) = sent.overlap_days {
        update.set("overlap_days", &old.try_get::<i32, _>("overlap_days").map_err(failed)?, days as i32);
    }
    if let Some(Some(scope)) = sent.scope {
        update.set("scope", &old.try_get::<String, _>("scope").map_err(failed)?, scope);
    }
    if let Some(Some(status)) = sent.status {
        update.set("status", &old.try_get::<String, _>("status").map_err(failed)?, status);
    }
    update.run(row, change.db()).await?;
    let reply = view(&mut change, row).await?;
    Ok(done(change, reply, "staffing_handover", row, "handover_updated"))
}

async fn delete_handover(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    open_for_edit(&ctx, &mut change).await?;
    let row = ctx.id("handover_id")?;
    child(
        &ctx,
        &mut change,
        "SELECT id FROM oe_staffing_handover WHERE id = $1 AND project_id = $2",
        row,
        "handover_not_found",
    )
    .await?;
    sqlx::query("DELETE FROM oe_staffing_handover WHERE id = $1").bind(row).execute(change.db()).await?;
    Ok(done(change, Reply::empty(), "staffing_handover", row, "handover_deleted"))
}

async fn delete_fill(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    not_in_review(&ctx, &mut change).await?;
    let row = ctx.id("fill_id")?;
    let status = child(
        &ctx,
        &mut change,
        "SELECT status FROM oe_staffing_fill WHERE id = $1 AND project_id = $2 FOR UPDATE",
        row,
        "fill_not_found",
    )
    .await?;
    if status != "proposed" {
        return refuse(&ctx, StatusCode::CONFLICT, "fill_not_proposed");
    }
    sqlx::query("DELETE FROM oe_staffing_fill WHERE id = $1").bind(row).execute(change.db()).await?;
    Ok(done(change, Reply::empty(), "staffing_fill", row, "fill_deleted"))
}

async fn delete_position(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("position_id")?;
    child(
        &ctx,
        &mut change,
        "SELECT id FROM oe_staffing_position WHERE id = $1 AND project_id = $2 FOR UPDATE",
        row,
        "position_not_found",
    )
    .await?;
    open_for_edit(&ctx, &mut change).await?;
    let filled: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_staffing_fill WHERE project_id = $1 AND position_id = $2)")
            .bind(ctx.project()?)
            .bind(row)
            .fetch_one(change.db())
            .await?;
    if filled {
        return refuse(&ctx, StatusCode::CONFLICT, "position_has_fills");
    }
    sqlx::query("DELETE FROM oe_staffing_position WHERE id = $1").bind(row).execute(change.db()).await?;
    Ok(done(change, Reply::empty(), "staffing_position", row, "position_deleted"))
}

pub fn declare(module: Module) -> Module {
    let edit = Access::Project { permission: Some("staffing.edit"), rule: Rule::Shared };
    let handover = at!("handovers/{handover_id}");
    module
        .write_body("create_handover", Method::POST, at!("handovers"), edit, State::On, create_handover)
        .write_body("update_handover", Method::PATCH, handover, edit, State::On, update_handover)
        .write("delete_handover", Method::DELETE, handover, edit, State::On, delete_handover)
        .write("delete_fill", Method::DELETE, at!("fills/{fill_id}"), edit, State::On, delete_fill)
        .write("delete_position", Method::DELETE, at!("positions/{position_id}"), edit, State::On, delete_position)
}
