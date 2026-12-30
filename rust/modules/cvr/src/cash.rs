//! The cashflow points and their running totals, the payment applications and the progress
//! claims they can be raised from.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, json, moment,
    page::PageQuery,
    stored::{Id, failed},
};
use rust_decimal::Decimal;
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::{FromRow, PgConnection};

use crate::{Listed, MISSING, amount, checked, q2};

#[derive(FromRow)]
pub(crate) struct PointRow {
    id: Id,
    project_id: String,
    period: String,
    pub(crate) cash_in: String,
    pub(crate) cash_out: String,
    currency: String,
    label: Option<String>,
    pub(crate) metadata: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
pub(crate) struct Point {
    id: Id,
    project_id: String,
    period: String,
    cash_in: String,
    cash_out: String,
    net: String,
    currency: String,
    label: Option<String>,
    metadata: Map<String, Value>,
    created_at: String,
    updated_at: String,
}

impl PointRow {
    pub(crate) fn out(self) -> Result<Point, Stop> {
        Ok(Point {
            net: q2(amount(&self.cash_in)? - amount(&self.cash_out)?),
            metadata: json::record(&self.metadata)?,
            id: self.id,
            project_id: self.project_id,
            period: self.period,
            cash_in: self.cash_in,
            cash_out: self.cash_out,
            currency: self.currency,
            label: self.label,
            created_at: self.created_at,
            updated_at: self.updated_at,
        })
    }
}

macro_rules! point_sql {
    ($tail:literal) => {
        concat!(
            "SELECT id, project_id, period, cash_in::text AS cash_in, cash_out::text AS cash_out, currency, \
             label, metadata::text AS metadata, ",
            moment!("c.created_at"),
            " AS created_at, ",
            moment!("c.updated_at"),
            " AS updated_at FROM oe_cvr_cashflow_point c ",
            $tail
        )
    };
}

impl PointRow {
    pub(crate) async fn read(db: &mut PgConnection, id: &str) -> Result<Self, Stop> {
        sqlx::query_as(point_sql!("WHERE id = $1")).bind(id).fetch_one(db).await.map_err(failed)
    }
}

async fn of_project(ctx: &Ctx) -> Result<Vec<PointRow>, Stop> {
    sqlx::query_as(point_sql!("WHERE project_id = $1 ORDER BY c.period"))
        .bind(ctx.project()?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)
}

pub(crate) async fn points(ctx: Ctx, _: Principal) -> Outcome {
    let rows = of_project(&ctx).await?;
    Reply::json(&rows.into_iter().map(PointRow::out).collect::<Result<Vec<_>, _>>()?)
}

pub(crate) async fn point(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<PointRow> = sqlx::query_as(point_sql!("WHERE id = $1"))
        .bind(ctx.id("point_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let row = row.ok_or(MISSING)?;
    checked(&ctx, &user, &row.project_id).await?;
    Reply::json(&row.out()?)
}

#[derive(Serialize)]
struct Entry {
    period: String,
    cash_in: String,
    cash_out: String,
    net: String,
    cumulative_cash_in: String,
    cumulative_cash_out: String,
    cumulative_net: String,
}

#[derive(Serialize)]
struct Series {
    project_id: String,
    currency: String,
    points: Vec<Entry>,
    total_cash_in: String,
    total_cash_out: String,
    net_position: String,
}

pub(crate) async fn series(ctx: Ctx, _: Principal) -> Outcome {
    let rows = of_project(&ctx).await?;
    let (mut total_in, mut total_out) = (Decimal::ZERO, Decimal::ZERO);
    let currency = rows.iter().map(|row| &row.currency).find(|code| !code.is_empty()).cloned().unwrap_or_default();
    let mut points = Vec::with_capacity(rows.len());
    for row in rows {
        let (paid_in, paid_out) = (amount(&row.cash_in)?, amount(&row.cash_out)?);
        total_in = total_in.checked_add(paid_in).ok_or(Stop::Forward("a total out of range"))?;
        total_out = total_out.checked_add(paid_out).ok_or(Stop::Forward("a total out of range"))?;
        points.push(Entry {
            period: row.period,
            cash_in: q2(paid_in),
            cash_out: q2(paid_out),
            net: q2(paid_in - paid_out),
            cumulative_cash_in: q2(total_in),
            cumulative_cash_out: q2(total_out),
            cumulative_net: q2(total_in - total_out),
        });
    }
    Reply::json(&Series {
        project_id: ctx.project()?.to_owned(),
        currency,
        points,
        total_cash_in: q2(total_in),
        total_cash_out: q2(total_out),
        net_position: q2(total_in - total_out),
    })
}

#[derive(FromRow)]
pub(crate) struct ApplicationRow {
    pub(crate) id: Id,
    pub(crate) project_id: String,
    pub(crate) period: String,
    pub(crate) application_number: Option<String>,
    pub(crate) gross_value: String,
    pub(crate) retention: String,
    pub(crate) net_value: String,
    pub(crate) currency: String,
    pub(crate) status: String,
    pub(crate) notes: Option<String>,
    pub(crate) progress_claim_id: Option<Id>,
    pub(crate) created_by: Option<String>,
    pub(crate) metadata: String,
    pub(crate) created_at: String,
    pub(crate) updated_at: String,
}

#[derive(Serialize)]
pub(crate) struct Application {
    id: Id,
    project_id: String,
    period: String,
    application_number: Option<String>,
    gross_value: String,
    retention: String,
    net_value: String,
    currency: String,
    status: String,
    notes: Option<String>,
    progress_claim_id: Option<Id>,
    created_by: Option<String>,
    metadata: Map<String, Value>,
    created_at: String,
    updated_at: String,
}

impl ApplicationRow {
    pub(crate) fn out(self) -> Result<Application, Stop> {
        Ok(Application {
            metadata: json::record(&self.metadata)?,
            id: self.id,
            project_id: self.project_id,
            period: self.period,
            application_number: self.application_number,
            gross_value: self.gross_value,
            retention: self.retention,
            net_value: self.net_value,
            currency: self.currency,
            status: self.status,
            notes: self.notes,
            progress_claim_id: self.progress_claim_id,
            created_by: self.created_by,
            created_at: self.created_at,
            updated_at: self.updated_at,
        })
    }
}

macro_rules! application_sql {
    ($tail:literal) => {
        concat!(
            "SELECT id, project_id, period, application_number, gross_value::text AS gross_value, \
             retention::text AS retention, net_value::text AS net_value, currency, status, notes, \
             progress_claim_id, created_by, metadata::text AS metadata, ",
            moment!("a.created_at"),
            " AS created_at, ",
            moment!("a.updated_at"),
            " AS updated_at FROM oe_cvr_payment_application a ",
            $tail
        )
    };
}

/// The application, locked until the change is done.
pub(crate) async fn held_application(db: &mut PgConnection, id: &str) -> Result<Option<ApplicationRow>, Stop> {
    let sql = application_sql!("WHERE id = $1 FOR UPDATE OF a");
    sqlx::query_as(sql).bind(id).fetch_optional(db).await.map_err(failed)
}

pub(crate) async fn applications(ctx: Ctx, _: Principal) -> Outcome {
    let cut = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?;
    let (project, status) = (ctx.project()?, ctx.query("status"));
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_cvr_payment_application \
         WHERE project_id = $1 AND ($2::text IS NULL OR status = $2)",
    )
    .bind(project)
    .bind(status)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    let rows: Vec<ApplicationRow> = sqlx::query_as(application_sql!(
        "WHERE project_id = $1 AND ($2::text IS NULL OR status = $2) \
         ORDER BY a.period DESC, a.created_at DESC LIMIT $3 OFFSET $4"
    ))
    .bind(project)
    .bind(status)
    .bind(cut.limit)
    .bind(cut.offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let items = rows.into_iter().map(ApplicationRow::out).collect::<Result<Vec<_>, _>>()?;
    Reply::json(&Listed { items, total })
}

pub(crate) async fn application(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<ApplicationRow> = sqlx::query_as(application_sql!("WHERE id = $1"))
        .bind(ctx.id("app_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let row = row.ok_or(MISSING)?;
    checked(&ctx, &user, &row.project_id).await?;
    Reply::json(&row.out()?)
}

#[derive(FromRow)]
struct ClaimRow {
    id: Id,
    contract_id: Id,
    contract_code: String,
    claim_number: String,
    status: String,
    billed_to: Option<String>,
    period_end: Option<String>,
    claim_date: Option<String>,
    gross_amount: String,
    retention_amount: String,
    net_due: String,
    currency: String,
}

#[derive(Serialize)]
struct Claim {
    id: Id,
    contract_id: Id,
    contract_code: String,
    claim_number: String,
    status: String,
    period: Option<String>,
    gross_amount: String,
    retention_amount: String,
    net_due: String,
    currency: String,
}

/// The month a claim bills: its parsed end date, else the older text columns.
fn period(row: &ClaimRow) -> Result<Option<String>, Stop> {
    if row.billed_to.is_some() {
        return Ok(row.billed_to.clone());
    }
    for raw in [&row.period_end, &row.claim_date] {
        let text: Vec<char> = raw.as_deref().unwrap_or_default().trim().chars().take(7).collect();
        if text.len() < 7 || text[4] != '-' {
            continue;
        }
        let digits: Vec<char> = text.iter().copied().enumerate().filter(|(i, _)| *i != 4).map(|(_, c)| c).collect();
        if !digits.iter().all(char::is_ascii_digit) {
            if digits.iter().any(|c| !c.is_ascii()) {
                return Err(Stop::Forward("a date in other digits"));
            }
            continue;
        }
        let month: String = text[5..].iter().collect();
        if month.parse::<u8>().is_ok_and(|month| (1..=12).contains(&month)) {
            return Ok(Some(text.iter().collect()));
        }
    }
    Ok(None)
}

pub(crate) async fn claims(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<ClaimRow> = sqlx::query_as(
        "SELECT p.id, p.contract_id, c.code AS contract_code, p.claim_number, p.status, \
         to_char(p.period_to, 'YYYY-MM') AS billed_to, p.period_end, p.claim_date, \
         p.gross_amount::text AS gross_amount, p.retention_amount::text AS retention_amount, \
         p.net_due::text AS net_due, p.currency FROM oe_contracts_progress_claim p \
         JOIN oe_contracts_contract c ON c.id = p.contract_id WHERE c.project_id = $1 \
         ORDER BY c.code, p.created_at",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut items = Vec::with_capacity(rows.len());
    for row in rows {
        items.push(Claim {
            period: period(&row)?,
            gross_amount: q2(amount(&row.gross_amount)?),
            retention_amount: q2(amount(&row.retention_amount)?),
            net_due: q2(amount(&row.net_due)?),
            id: row.id,
            contract_id: row.contract_id,
            contract_code: row.contract_code,
            claim_number: row.claim_number,
            status: row.status,
            currency: row.currency,
        });
    }
    let total = i64::try_from(items.len()).map_err(|_| Stop::Forward("too many claims to count"))?;
    Reply::json(&Listed { items, total })
}
