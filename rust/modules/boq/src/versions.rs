//! The kept versions of a bill and the reports of what an exchange file lost.

use oe_core::{
    Ctx, Outcome, PageQuery, Principal, Reply, Stop, moment,
    num::{Num, Plain},
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::access;

#[derive(FromRow, Serialize)]
struct Version {
    id: Id,
    boq_id: Id,
    name: String,
    description: String,
    position_count: Option<i32>,
    grand_total: Option<String>,
    created_at: String,
    created_by: Option<Id>,
    #[serde(skip_serializing_if = "Option::is_none")]
    snapshot_data: Option<Stored<Record>>,
}

const VERSIONS: &str = concat!(
    "SELECT id, boq_id, name, COALESCE(description, '') AS description, position_count, ",
    "total_value AS grand_total, ",
    moment!("created_at"),
    " AS created_at, created_by, CASE WHEN $2::text IS NULL THEN NULL ELSE snapshot_data::text END AS snapshot_data ",
    "FROM oe_boq_snapshot WHERE boq_id = $1 AND ($2::text IS NULL OR id = $2) ORDER BY oe_boq_snapshot.created_at DESC"
);

async fn read(ctx: &Ctx, bill: &str, one: Option<&str>) -> Result<Vec<Version>, Stop> {
    let mut rows: Vec<Version> =
        sqlx::query_as(VERSIONS).bind(bill).bind(one).fetch_all(&ctx.pool).await.map_err(failed)?;
    for row in &mut rows {
        if let Some(text) = &row.grand_total {
            // `format(Decimal(text), "f")`; what is no number is Python's to judge.
            let number = Num::read(text)?.ok_or(Stop::Forward("a total that is no number"))?;
            row.grand_total = Some(Plain(number).to_string());
        }
    }
    Ok(rows)
}

pub(crate) async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let bill = access::bill(&ctx, &user).await?;
    Reply::json(&read(&ctx, bill, None).await?)
}

pub(crate) async fn one(ctx: Ctx, user: Principal) -> Outcome {
    let bill = access::bill(&ctx, &user).await?;
    let id = ctx.id("snapshot_id")?;
    let row = read(&ctx, bill, Some(id)).await?.pop().ok_or(Stop::Forward("no such snapshot"))?;
    if row.snapshot_data.is_none() {
        return Err(Stop::Forward("a snapshot without data"));
    }
    Reply::json(&row)
}

#[derive(FromRow, Serialize)]
struct Report {
    id: Id,
    #[serde(skip_serializing_if = "Option::is_none")]
    boq_id: Option<Id>,
    direction: String,
    format_id: String,
    variant: String,
    file_name: String,
    roundtrip: bool,
    is_check: bool,
    summary: Stored<Record>,
    created_at: String,
    created_by: Option<Id>,
    #[serde(skip_serializing_if = "Option::is_none")]
    items: Option<Stored<Vec<Value>>>,
}

/// `datetime.isoformat()`, which writes the offset and no fraction of a whole second.
const REPORTS: &str = concat!(
    "SELECT id, CASE WHEN $2::text IS NULL THEN NULL ELSE boq_id END AS boq_id, direction, format_id, ",
    "COALESCE(variant, '') AS variant, COALESCE(file_name, '') AS file_name, roundtrip, is_check, ",
    "COALESCE(summary::text, '{}') AS summary, ",
    r#"replace(to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"+00:00"'), '.000000+', '+') "#,
    "AS created_at, created_by, ",
    "CASE WHEN $2::text IS NULL THEN NULL ELSE COALESCE(items::text, '[]') END AS items ",
    "FROM oe_boq_exchange_report WHERE boq_id = $1 AND ($2::text IS NULL OR id = $2) ",
    "AND ($3::text IS NULL OR direction = $3) ORDER BY oe_boq_exchange_report.created_at DESC LIMIT $4"
);

#[derive(Serialize)]
struct Reports {
    items: Vec<Report>,
}

pub(crate) async fn reports(ctx: Ctx, user: Principal) -> Outcome {
    let bill = access::bill(&ctx, &user).await?;
    let direction = ctx.query("direction");
    if direction.is_some_and(|direction| direction != "import" && direction != "export") {
        return Err(Stop::Forward("a direction Python refuses"));
    }
    let page = PageQuery::read(ctx.query("limit"), None, 50, 200)?;
    let items: Vec<Report> = sqlx::query_as(REPORTS)
        .bind(bill)
        .bind(None::<&str>)
        .bind(direction)
        .bind(page.limit)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Reports { items })
}

pub(crate) async fn report(ctx: Ctx, user: Principal) -> Outcome {
    let bill = access::bill(&ctx, &user).await?;
    let id = ctx.id("report_id")?;
    let row: Option<Report> = sqlx::query_as(REPORTS)
        .bind(bill)
        .bind(Some(id))
        .bind(None::<&str>)
        .bind(1_i64)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such report"))?)
}
