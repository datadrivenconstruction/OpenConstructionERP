//! Company accounts, the forecast settings of a project, the method and manual forecast of a cost line, and
//! the figures of a monthly snapshot.

use std::cmp::Ordering;

use oe_core::{
    Change, Ctx, Fields, Input, Principal, Reply, Stop, Update, Written,
    body::{amount, decimal, flag, id, one_of, record, stripped, text},
    json::merged,
    moment, new_id,
    num::Num,
    stored::{Record, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::{
    CompanyAccount,
    reads::{self, ONE_SNAPSHOT, SETTINGS, SettingsRow},
    write::{LINE_PROJECT, done, finite, money, project_of},
};

const TRANSLATED: Stop = Stop::Forward("Python translates this refusal");
const METHODS: [&str; 4] = ["best_available", "maximum", "evm_cpi", "manual"];
const LINE_METHODS: [&str; 3] = ["best_available", "maximum", "evm_cpi"];

/// A text whose length is checked as sent and which is stripped afterwards.
fn then_stripped(least: usize, most: usize) -> impl Fn(&Value) -> Option<String> {
    move |value| text(least, most)(value).and_then(|_| stripped(least, most)(value))
}

pub struct NewAccount {
    code: String,
    title: String,
}

impl Input for NewAccount {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", stripped(1, 80))?.required()?,
            title: fields.get("title", stripped(0, 255))?.or(String::new())?,
        })
    }
}

pub async fn create_company_account(
    _: Ctx,
    _: Principal,
    new: NewAccount,
    mut change: Change,
) -> Result<Written, Stop> {
    let made: Option<CompanyAccount> = sqlx::query_as(
        "INSERT INTO oe_costmodel_company_account (id, created_at, updated_at, code, title, is_active) \
         VALUES ($1, clock_timestamp(), clock_timestamp(), $2, $3, true) ON CONFLICT DO NOTHING \
         RETURNING id, code, title, is_active",
    )
    .bind(new_id())
    .bind(new.code)
    .bind(new.title)
    .fetch_optional(change.db())
    .await?;
    let reply = Reply::json(&made.ok_or(TRANSLATED)?)?.created();
    Ok(done(change, reply))
}

pub struct AccountEdit {
    title: Option<String>,
    is_active: Option<bool>,
}

impl Input for AccountEdit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            title: fields.get("title", stripped(0, 255))?.optional(),
            is_active: fields.get("is_active", flag)?.optional(),
        })
    }
}

pub async fn update_company_account(
    ctx: Ctx,
    _: Principal,
    sent: AccountEdit,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("account_id")?;
    let held: Option<CompanyAccount> =
        sqlx::query_as("SELECT id, code, title, is_active FROM oe_costmodel_company_account WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let mut held = held.ok_or(TRANSLATED)?;
    let mut update = Update::new("oe_costmodel_company_account");
    if let Some(title) = sent.title {
        update.set("title", &held.title, title.clone());
        held.title = title;
    }
    if let Some(active) = sent.is_active {
        update.set("is_active", &held.is_active, active);
        held.is_active = active;
    }
    update.run(id, change.db()).await?;
    let reply = Reply::json(&held)?;
    Ok(done(change, reply))
}

pub struct NewSettings {
    method: String,
    amount: String,
    pct: Option<String>,
}

fn not_negative(value: &Value) -> Option<Num> {
    money(value).filter(|number| !number.is_negative())
}

fn percentage(value: &Value) -> Option<String> {
    const MOST: Num = Num::new(1000, 0);
    not_negative(value)
        .filter(|number| number.compare(MOST).is_ok_and(Ordering::is_le) && decimal(7, 2)(value).is_some())
        .map(|number| number.to_string())
}

impl Input for NewSettings {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let amount = fields.get("evidence_threshold_amount", not_negative)?;
        let pct = match fields.get("evidence_threshold_pct", percentage)?.sent() {
            None => Some("10".to_owned()),
            Some(sent) => sent,
        };
        Ok(Self {
            method: fields.get("forecast_method", one_of(&METHODS))?.or(METHODS[0].to_owned())?,
            amount: amount.or(Num::new(0, 0))?.to_string(),
            pct,
        })
    }
}

pub async fn put_settings(ctx: Ctx, user: Principal, new: NewSettings, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let held: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_costmodel_cost_control_settings WHERE project_id = $1 FOR UPDATE")
            .bind(project)
            .fetch_optional(change.db())
            .await?;
    // A new row without a percentage gets the default of the column, as Python stores it.
    let sql = if held.is_some() {
        "UPDATE oe_costmodel_cost_control_settings SET forecast_method = $3, \
         evidence_threshold_amount = $4::text::numeric, evidence_threshold_pct = $5::text::numeric, \
         updated_by = $6, updated_at = clock_timestamp() WHERE id = $1 AND project_id = $2 AND \
         (forecast_method, evidence_threshold_amount, evidence_threshold_pct, updated_by) \
         IS DISTINCT FROM ($3, $4::text::numeric, $5::text::numeric, $6)"
    } else {
        "INSERT INTO oe_costmodel_cost_control_settings (id, created_at, updated_at, project_id, \
         forecast_method, evidence_threshold_amount, evidence_threshold_pct, updated_by) \
         VALUES ($1, clock_timestamp(), clock_timestamp(), $2, $3, $4::text::numeric, \
         COALESCE($5::text::numeric, 10), $6) \
         ON CONFLICT DO NOTHING"
    };
    let new_row = held.is_none();
    let written = sqlx::query(sql)
        .bind(held.unwrap_or_else(new_id))
        .bind(project)
        .bind(new.method)
        .bind(new.amount)
        .bind(new.pct)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    if new_row && written.rows_affected() == 0 {
        return Err(Stop::Forward("settings that another request has just stored"));
    }
    let row: SettingsRow = sqlx::query_as(SETTINGS).bind(project).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&reads::settled(project, Some(&row))?)?;
    Ok(done(change, reply))
}

/// End the manual forecast that is in force on a line, if there is one.
async fn close_open(change: &mut Change, line: &str, user: &str) -> Result<(), Stop> {
    sqlx::query(
        "UPDATE oe_costmodel_forecast_override SET closed_at = clock_timestamp(), closed_by = $2, \
         updated_at = clock_timestamp() WHERE cost_line_id = $1 AND closed_at IS NULL",
    )
    .bind(line)
    .bind(user)
    .execute(change.db())
    .await?;
    Ok(())
}

pub struct NewMethod {
    method: String,
    comment: String,
}

impl Input for NewMethod {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            method: fields.get("method", one_of(&LINE_METHODS))?.required()?,
            comment: fields.get("comment", then_stripped(0, 2000))?.or(String::new())?,
        })
    }
}

#[derive(FromRow, Serialize)]
struct MethodChoice {
    cost_line_id: String,
    method: String,
    comment: String,
    updated_by: Option<String>,
    updated_at: String,
}

pub async fn set_line_method(ctx: Ctx, user: Principal, new: NewMethod, mut change: Change) -> Result<Written, Stop> {
    let line = ctx.id("line_id")?;
    let project = project_of(&ctx, &user, &mut change, LINE_PROJECT, line, "Cost line not found").await?;
    close_open(&mut change, line, &user.id).await?;
    let held: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_costmodel_forecast_method WHERE cost_line_id = $1 FOR UPDATE")
            .bind(line)
            .fetch_optional(change.db())
            .await?;
    let sql = if held.is_some() {
        "UPDATE oe_costmodel_forecast_method SET method = $4, comment = $5, updated_by = $6, \
         updated_at = clock_timestamp() WHERE id = $1 AND project_id = $2 AND cost_line_id = $3 AND \
         (method, comment, updated_by) IS DISTINCT FROM ($4, $5, $6)"
    } else {
        "INSERT INTO oe_costmodel_forecast_method (id, created_at, updated_at, project_id, cost_line_id, method, \
         comment, created_by, updated_by) \
         VALUES ($1, clock_timestamp(), clock_timestamp(), $2, $3, $4, $5, $6, $6)"
    };
    sqlx::query(sql)
        .bind(held.unwrap_or_else(new_id))
        .bind(&project)
        .bind(line)
        .bind(new.method)
        .bind(new.comment)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    let choice: MethodChoice = sqlx::query_as(concat!(
        "SELECT cost_line_id, method, comment, updated_by, ",
        moment!("updated_at"),
        " AS updated_at FROM oe_costmodel_forecast_method WHERE cost_line_id = $1"
    ))
    .bind(line)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&choice)?;
    Ok(done(change, reply))
}

pub struct NewForecast {
    amount: String,
    reason: String,
    document_ref: String,
    document_id: Option<String>,
}

impl Input for NewForecast {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            amount: fields.get("amount", money)?.required()?.to_string(),
            reason: fields.get("reason", then_stripped(3, 2000))?.required()?,
            document_ref: fields.get("document_ref", then_stripped(0, 255))?.or(String::new())?,
            document_id: fields.get("document_id", id)?.optional(),
        })
    }
}

#[derive(FromRow)]
struct OverrideRow {
    id: String,
    amount: String,
    reason: String,
    document_ref: String,
    document_id: Option<String>,
    created_by: Option<String>,
    created_at: Option<String>,
}

#[derive(Serialize)]
struct Override {
    id: String,
    amount: String,
    reason: String,
    document_ref: String,
    document_id: Option<String>,
    created_by: Option<String>,
    created_at: Option<String>,
    closed_at: Option<String>,
}

pub async fn set_line_forecast(
    ctx: Ctx,
    user: Principal,
    new: NewForecast,
    mut change: Change,
) -> Result<Written, Stop> {
    let line = ctx.id("line_id")?;
    let project = project_of(&ctx, &user, &mut change, LINE_PROJECT, line, "Cost line not found").await?;
    close_open(&mut change, line, &user.id).await?;
    sqlx::query("DELETE FROM oe_costmodel_forecast_method WHERE cost_line_id = $1")
        .bind(line)
        .execute(change.db())
        .await?;
    // An unknown document breaks the foreign key, and Python answers that.
    let row: OverrideRow = sqlx::query_as(concat!(
        "INSERT INTO oe_costmodel_forecast_override (id, created_at, updated_at, project_id, cost_line_id, amount, ",
        "reason, document_ref, document_id, created_by) VALUES ($1, clock_timestamp(), clock_timestamp(), $2, $3, ",
        "$4::text::numeric, $5, $6, $7, $8) RETURNING id, amount::text AS amount, reason, document_ref, ",
        "document_id, created_by, ",
        moment!("created_at"),
        " AS created_at"
    ))
    .bind(new_id())
    .bind(&project)
    .bind(line)
    .bind(new.amount)
    .bind(new.reason)
    .bind(new.document_ref)
    .bind(new.document_id)
    .bind(&user.id)
    .fetch_one(change.db())
    .await?;
    let reply = Reply::json(&Override {
        id: row.id,
        amount: reads::decimal(&row.amount)?,
        reason: row.reason,
        document_ref: row.document_ref,
        document_id: row.document_id,
        created_by: row.created_by,
        created_at: row.created_at,
        closed_at: None,
    })?;
    Ok(done(change, reply))
}

/// `str(float)`, where Rust writes the number in the same form.
fn float_text(value: &Value) -> Option<String> {
    let number: f64 = amount(value)?.to_string().parse().ok()?;
    (number == 0.0 || (1e-4..1e16).contains(&number.abs())).then(|| format!("{number:?}"))
}

pub struct SnapshotEdit {
    /// The columns from `planned_cost` to `notes`, `None` for one that was not sent.
    columns: [Option<String>; 7],
    metadata: Option<Record>,
}

/// A field that may be left out, but whose `null` Python does not take.
fn kept<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(Stop::Forward("a null Python refuses")),
        sent => Ok(sent.flatten()),
    }
}

impl Input for SnapshotEdit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let exact = |value: &Value| finite(value).map(|number| number.to_string());
        Ok(Self {
            columns: [
                kept(fields.get("planned_cost", exact)?.sent())?,
                kept(fields.get("earned_value", exact)?.sent())?,
                kept(fields.get("actual_cost", exact)?.sent())?,
                kept(fields.get("forecast_eac", float_text)?.sent())?,
                kept(fields.get("spi", float_text)?.sent())?,
                kept(fields.get("cpi", float_text)?.sent())?,
                kept(fields.get("notes", stripped(0, usize::MAX))?.sent())?,
            ],
            metadata: kept(fields.get("metadata", record)?.sent())?,
        })
    }
}

pub async fn update_snapshot(
    ctx: Ctx,
    user: Principal,
    sent: SnapshotEdit,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("snapshot_id")?;
    let of = "SELECT project_id FROM oe_costmodel_snapshot WHERE id = $1 FOR NO KEY UPDATE";
    project_of(&ctx, &user, &mut change, of, id, "Snapshot not found").await?;
    let mut written = Value::Null;
    if sent.columns.iter().any(Option::is_some) || sent.metadata.is_some() {
        let metadata = match sent.metadata {
            Some(patch) => {
                let stored: String = sqlx::query_scalar(
                    "SELECT COALESCE(metadata::text, 'null') FROM oe_costmodel_snapshot WHERE id = $1",
                )
                .bind(id)
                .fetch_one(change.db())
                .await?;
                let text = merged(&stored, patch)?;
                written =
                    serde_json::from_str(&text).map_err(|_| Stop::Forward("metadata that cannot be read back"))?;
                Some(text)
            }
            None => None,
        };
        // Python writes the row whether or not a value is another one.
        let mut update = sqlx::query(
            "UPDATE oe_costmodel_snapshot SET planned_cost = COALESCE($2, planned_cost), \
             earned_value = COALESCE($3, earned_value), actual_cost = COALESCE($4, actual_cost), \
             forecast_eac = COALESCE($5, forecast_eac), spi = COALESCE($6, spi), cpi = COALESCE($7, cpi), \
             notes = COALESCE($8, notes), metadata = COALESCE($9::text, metadata::text)::json, \
             updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(id);
        for column in sent.columns {
            update = update.bind(column);
        }
        update.bind(metadata).execute(change.db()).await?;
    }
    let row: reads::Kept = sqlx::query_as(ONE_SNAPSHOT).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&reads::shown(row)?)?.ordered_as(&written)?;
    Ok(done(change, reply))
}
