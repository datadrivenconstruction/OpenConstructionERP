//! Economics of a project: the business case, the financing plan and the registers behind them. The cost
//! frame, which is compared with the bill and the commitments, and the way of the plan through its gate
//! stay in Python.

use http::StatusCode;
use oe_core::{
    Access, Activity, Change, Ctx, Events, History, Module, Refusal, Reply, Rule, Stop, Update, Written,
    body::{amount, decimal, stripped},
    num::Num,
    stored::failed,
};
use serde_json::{Map, Value, json};
use sqlx::{PgConnection, Row, postgres::PgRow};

mod calc;
mod case;
mod financing;
mod registers;
#[cfg(test)]
mod tests;
mod wide;

use wide::Wide;

macro_rules! at {
    ($path:literal) => {
        concat!("/api/v1/economics/projects/{project_id}/", $path)
    };
}
use at;

#[must_use]
pub fn module() -> Module {
    let read = Access::Project { permission: Some("economics.read"), rule: Rule::Shared };
    let edit = Access::Project { permission: Some("economics.edit"), rule: Rule::Shared };
    let module = case::declare(Module::new("economics"), read, edit);
    registers::declare(financing::declare(module, read, edit), read, edit)
}

/// The body of an `EconomicsError`.
fn refuse<T>(ctx: &Ctx, status: StatusCode, code: &str, info: Option<&str>) -> Result<T, Stop> {
    let key = format!("economics.errors.{code}");
    let message = ctx.texts("modules/economics/messages")?.say(&key, &[])?;
    let mut detail = json!({"code": code, "message_key": key, "message": message});
    if let Some(info) = info.filter(|info| !info.is_empty()) {
        detail["info"] = info.into();
    }
    Err(Refusal::new(status, detail).into())
}

fn missing<T>(ctx: &Ctx, code: &str) -> Result<T, Stop> {
    refuse(ctx, StatusCode::NOT_FOUND, code, None)
}

fn conflict<T>(ctx: &Ctx, code: &str) -> Result<T, Stop> {
    refuse(ctx, StatusCode::CONFLICT, code, None)
}

fn unprocessable<T>(ctx: &Ctx, code: &str) -> Result<T, Stop> {
    refuse(ctx, StatusCode::UNPROCESSABLE_ENTITY, code, None)
}

fn done(change: Change, reply: Reply, entity_type: &'static str, row: &str, action: &'static str) -> Written {
    let activity =
        Activity { entity_type, entity_id: row.to_owned(), action, module: Some("economics"), metadata: Map::new() };
    change.done(reply, History::Rows(vec![activity]), Events::Silent("only the way of the plan is published"))
}

#[derive(sqlx::FromRow)]
struct Plan {
    status: String,
    currency: String,
    discount_rate_pct: Option<Wide>,
    horizon_years: i32,
    markup_allowance: Wide,
}

macro_rules! plan_sql {
    ($end:literal) => {
        concat!(
            "SELECT status, currency, discount_rate_pct::text AS discount_rate_pct, horizon_years, \
                    markup_allowance::text AS markup_allowance \
               FROM oe_economics_plan WHERE project_id = $1",
            $end
        )
    };
}

async fn plan_by(ctx: &Ctx, db: &mut PgConnection, sql: &'static str) -> Result<Plan, Stop> {
    let plan: Option<Plan> = sqlx::query_as(sql).bind(ctx.project()?).fetch_optional(db).await.map_err(failed)?;
    match plan {
        Some(plan) => Ok(plan),
        None => missing(ctx, "plan_not_found"),
    }
}

/// `require_plan`
async fn plan(ctx: &Ctx, db: &mut PgConnection) -> Result<Plan, Stop> {
    plan_by(ctx, db, plan_sql!("")).await
}

/// The plan, locked until the change is in.
async fn locked(ctx: &Ctx, change: &mut Change) -> Result<Plan, Stop> {
    plan_by(ctx, change.db(), plan_sql!(" FOR UPDATE")).await
}

fn open(ctx: &Ctx, plan: &Plan) -> Result<(), Stop> {
    if matches!(plan.status.as_str(), "draft" | "reopened") {
        return Ok(());
    }
    refuse(ctx, StatusCode::CONFLICT, "plan_not_editable", Some(&plan.status))
}

/// `_editable`
async fn editable(ctx: &Ctx, change: &mut Change) -> Result<Plan, Stop> {
    let plan = locked(ctx, change).await?;
    open(ctx, &plan)?;
    Ok(plan)
}

/// `next_sort`, by the largest number of the table.
async fn next_sort(ctx: &Ctx, change: &mut Change, largest: &'static str) -> Result<i32, Stop> {
    let largest: i32 = sqlx::query_scalar(largest).bind(ctx.project()?).fetch_one(change.db()).await?;
    largest.checked_add(10).ok_or(Stop::Forward("no number is left"))
}

/// A decimal with at most four places. Python refuses more, and every float.
fn exact(digits: u32) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        let sent = (!value.is_f64()).then(|| amount(value))?.filter(|number| number.places() <= 4);
        sent.and_then(|_| decimal(digits, 4)(value))
    }
}

/// `Money` of the schemas
fn money_sent(value: &Value) -> Option<Num> {
    exact(18)(value).filter(|amount| !amount.is_negative())
}

/// A day by its form alone, as the schemas check it.
fn day_sent(value: &Value) -> Option<String> {
    let form = |day: &String| {
        day.bytes().enumerate().all(|(at, b)| if matches!(at, 4 | 7) { b == b'-' } else { b.is_ascii_digit() })
    };
    stripped(10, 10)(value).filter(form)
}

/// `Rate` of the schemas
fn rate_sent(value: &Value) -> Option<Num> {
    let within = |rate: &Num| {
        let limit = if rate.is_negative() { Num::HUNDRED } else { Num::new(1000, 0) };
        rate.abs().compare(limit).is_ok_and(std::cmp::Ordering::is_le)
    };
    exact(9)(value).filter(within)
}

/// Set a text that was sent, unless it is the one the row has.
fn set_text(update: &mut Update, old: &PgRow, column: &'static str, new: Option<String>) -> Result<(), Stop> {
    if let Some(new) = new {
        update.set(column, &old.try_get::<String, _>(column).map_err(failed)?, new);
    }
    Ok(())
}

/// The same for a text that may be empty in the row.
fn set_optional(update: &mut Update, old: &PgRow, column: &'static str, new: Option<String>) -> Result<(), Stop> {
    if let Some(new) = new {
        update.set(column, &old.try_get::<Option<String>, _>(column).map_err(failed)?, Some(new));
    }
    Ok(())
}

/// The same for a number, which the query selects as text.
fn set_num(update: &mut Update, old: &PgRow, column: &'static str, new: Option<Num>) -> Result<(), Stop> {
    let Some(new) = new else { return Ok(()) };
    let old: Option<Num> = old.try_get(column).map_err(failed)?;
    let same = old.map(|old| old.compare(new)).transpose()?.is_some_and(std::cmp::Ordering::is_eq);
    if !same {
        update.put(column, new.to_string(), "::text::numeric");
    }
    Ok(())
}
