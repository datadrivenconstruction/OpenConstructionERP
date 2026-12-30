//! The plan of a project and its readiness items: written, changed and removed. Python keeps no
//! history of these changes and publishes no event. Its refusals are left to it.

use oe_core::{
    Change, Ctx, Events, Field, Fields, History, Input, Principal, Reply, Stop, Update, Written,
    body::{day, flag, id, one_of, stripped, whole},
    new_id,
    stored::failed,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, postgres::PgRow};

use crate::{CATEGORIES, ITEM, PLAN, STATUSES, records::*};

const PLAN_STATUSES: &[&str] = &["draft", "active", "complete"];
const LONG: usize = 20_000;

const REFUSED: Stop = Stop::Forward("Python words this refusal");

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python logs no activity for the mobilisation");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

/// A field of a column that takes no `null`, which Python then fails on in its own way.
fn filled<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Null => Err(Stop::Forward("a null for a column without one")),
        field => Ok(field.optional()),
    }
}

/// `date`, as the text the database reads.
fn date(value: &Value) -> Option<String> {
    day(value).and_then(|_| value.as_str()).map(str::to_owned)
}

/// Set a day when it is another one.
fn set_day(update: &mut Update, column: &'static str, old: Option<&str>, new: Option<Option<String>>) {
    if let Some(new) = new.filter(|new| new.as_deref() != old) {
        update.put(column, new, "::text::date");
    }
}

fn set<T>(update: &mut Update, column: &'static str, old: &T, new: Option<T>)
where
    T: PartialEq + for<'t> sqlx::Encode<'t, sqlx::Postgres> + sqlx::Type<sqlx::Postgres>,
{
    if let Some(new) = new {
        update.set(column, old, new);
    }
}

/// One record by the query its read route uses.
async fn stored<T>(change: &mut Change, sql: &'static str, id: &str, project: &str) -> Result<Option<T>, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    sqlx::query_as(sql).bind(id).bind(project).fetch_optional(change.db()).await.map_err(failed)
}

async fn answer<T>(change: &mut Change, sql: &'static str, id: &str, project: &str) -> Result<Reply, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Serialize + Send + Unpin,
{
    let row: Option<T> = stored(change, sql, id, project).await?;
    Reply::json(&row.ok_or(Stop::Forward("the row is gone"))?)
}

/// The plan of the project, locked until the change is done.
async fn locked_plan(change: &mut Change, project: &str) -> Result<Option<String>, Stop> {
    let plan = sqlx::query_scalar("SELECT id FROM oe_site_prep_plan WHERE project_id = $1 FOR UPDATE")
        .bind(project)
        .fetch_optional(change.db())
        .await?;
    Ok(plan)
}

/// An item only ever names the plan of its own project.
async fn named_plan(change: &mut Change, project: &str, plan: Option<&String>) -> Result<(), Stop> {
    let Some(plan) = plan else { return Ok(()) };
    let here: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_site_prep_plan WHERE id = $1 AND project_id = $2)")
            .bind(plan)
            .bind(project)
            .fetch_one(change.db())
            .await?;
    if here { Ok(()) } else { Err(REFUSED) }
}

pub(crate) struct PlanChange {
    start: Option<Option<String>>,
    status: Option<String>,
    notes: Option<Option<String>>,
}

impl Input for PlanChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            start: fields.get("target_start_date", date)?.sent(),
            status: filled(fields.get("status", one_of(PLAN_STATUSES))?)?,
            notes: fields.get("notes", stripped(0, LONG))?.sent(),
        })
    }
}

pub(crate) async fn update_plan(ctx: Ctx, _: Principal, sent: PlanChange, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = locked_plan(&mut change, project).await?.ok_or(REFUSED)?;
    let before: SitePrepPlanResponse = stored(&mut change, PLAN, &id, project).await?.ok_or(REFUSED)?;
    let mut update = Update::new("oe_site_prep_plan");
    set_day(&mut update, "target_start_date", before.target_start_date.as_deref(), sent.start);
    set(&mut update, "status", &before.status, sent.status);
    set(&mut update, "notes", &before.notes, sent.notes);
    update.run(&id, change.db()).await?;
    let reply = answer::<SitePrepPlanResponse>(&mut change, PLAN, &id, project).await?;
    Ok(done(change, reply))
}

pub(crate) struct NewItem {
    plan: Option<String>,
    category: String,
    title: String,
    description: Option<String>,
    status: String,
    party: Option<String>,
    due: Option<String>,
    completed: Option<String>,
    gate: bool,
    order: i64,
    notes: Option<String>,
}

impl Input for NewItem {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            plan: fields.get("plan_id", id)?.optional(),
            category: fields.get("category", one_of(CATEGORIES))?.required()?,
            title: fields.get("title", stripped(1, 255))?.required()?,
            description: fields.get("description", stripped(0, LONG))?.optional(),
            status: fields.get("status", one_of(STATUSES))?.or("not_started".into())?,
            party: fields.get("responsible_party", stripped(0, 255))?.optional(),
            due: fields.get("due_date", date)?.optional(),
            completed: fields.get("completed_date", date)?.optional(),
            gate: fields.get("is_gate", flag)?.or(false)?,
            order: fields.get("sort_order", whole(0, i64::from(i32::MAX)))?.or(0)?,
            notes: fields.get("notes", stripped(0, LONG))?.optional(),
        })
    }
}

pub(crate) async fn create_item(ctx: Ctx, user: Principal, new: NewItem, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    named_plan(&mut change, project, new.plan.as_ref()).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_site_prep_item (id, created_at, updated_at, project_id, plan_id, category, title, \
         description, status, responsible_party, due_date, completed_date, is_gate, sort_order, notes, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::date, $10::text::date, $11, \
         $12::bigint::integer, $13, $14 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(&new.plan)
    .bind(&new.category)
    .bind(&new.title)
    .bind(&new.description)
    .bind(&new.status)
    .bind(&new.party)
    .bind(&new.due)
    .bind(&new.completed)
    .bind(new.gate)
    .bind(new.order)
    .bind(&new.notes)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = answer::<SitePrepItemResponse>(&mut change, ITEM, &id, project).await?.created();
    Ok(done(change, reply))
}

pub(crate) struct ItemChange {
    plan: Option<Option<String>>,
    category: Option<String>,
    title: Option<String>,
    description: Option<Option<String>>,
    status: Option<String>,
    party: Option<Option<String>>,
    due: Option<Option<String>>,
    completed: Option<Option<String>>,
    gate: Option<bool>,
    order: Option<i64>,
    notes: Option<Option<String>>,
}

impl Input for ItemChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            plan: fields.get("plan_id", id)?.sent(),
            category: filled(fields.get("category", one_of(CATEGORIES))?)?,
            title: filled(fields.get("title", stripped(1, 255))?)?,
            description: fields.get("description", stripped(0, LONG))?.sent(),
            status: filled(fields.get("status", one_of(STATUSES))?)?,
            party: fields.get("responsible_party", stripped(0, 255))?.sent(),
            due: fields.get("due_date", date)?.sent(),
            completed: fields.get("completed_date", date)?.sent(),
            gate: filled(fields.get("is_gate", flag)?)?,
            order: filled(fields.get("sort_order", whole(0, i64::from(i32::MAX)))?)?,
            notes: fields.get("notes", stripped(0, LONG))?.sent(),
        })
    }
}

pub(crate) async fn update_item(ctx: Ctx, _: Principal, sent: ItemChange, mut change: Change) -> Result<Written, Stop> {
    let (project, id) = (ctx.project()?, ctx.id("item_id")?);
    sqlx::query("SELECT 1 FROM oe_site_prep_item WHERE id = $1 FOR UPDATE").bind(id).execute(change.db()).await?;
    let before: SitePrepItemResponse = stored(&mut change, ITEM, id, project).await?.ok_or(REFUSED)?;
    named_plan(&mut change, project, sent.plan.as_ref().and_then(Option::as_ref)).await?;
    let mut update = Update::new("oe_site_prep_item");
    set(&mut update, "plan_id", &before.plan_id.map(|plan| plan.0), sent.plan);
    set(&mut update, "category", &before.category, sent.category);
    set(&mut update, "title", &before.title, sent.title);
    set(&mut update, "description", &before.description, sent.description);
    set(&mut update, "status", &before.status, sent.status);
    set(&mut update, "responsible_party", &before.responsible_party, sent.party);
    set_day(&mut update, "due_date", before.due_date.as_deref(), sent.due);
    set_day(&mut update, "completed_date", before.completed_date.as_deref(), sent.completed);
    set(&mut update, "is_gate", &before.is_gate, sent.gate);
    if let Some(order) = sent.order.filter(|order| *order != i64::from(before.sort_order)) {
        update.put("sort_order", order, "::bigint::integer");
    }
    set(&mut update, "notes", &before.notes, sent.notes);
    update.run(id, change.db()).await?;
    let reply = answer::<SitePrepItemResponse>(&mut change, ITEM, id, project).await?;
    Ok(done(change, reply))
}

pub(crate) async fn delete_item(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let gone = sqlx::query("DELETE FROM oe_site_prep_item WHERE id = $1 AND project_id = $2")
        .bind(ctx.id("item_id")?)
        .bind(ctx.project()?)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 { Err(REFUSED) } else { Ok(done(change, Reply::nothing())) }
}
