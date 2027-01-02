//! The kept versions of a bill and the reports of what an exchange file lost.

use std::collections::BTreeMap;

use oe_core::{
    Change, Ctx, Fields, Input, Outcome, PageQuery, Principal, Reply, Stop, Written,
    body::id,
    moment,
    num::{Num, Plain},
    stored::{Id, Record, Stored, failed},
};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{access, write::done};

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

pub(crate) struct Pair {
    a: String,
    b: String,
}

impl Input for Pair {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { a: fields.get("snapshot_id_a", id)?.required()?, b: fields.get("snapshot_id_b", id)?.required()? })
    }
}

/// What a comparison reads of a kept state; the rest of it is passed over.
#[derive(Deserialize)]
struct Kept {
    #[serde(default)]
    positions: Vec<KeptLine>,
}

#[derive(Deserialize)]
struct KeptLine {
    ordinal: String,
    description: Option<String>,
    unit: Option<String>,
    quantity: Option<String>,
    unit_rate: Option<String>,
    total: Option<String>,
    metadata: Option<KeptMeta>,
}

#[derive(Deserialize)]
struct KeptMeta {
    gaeb_provis: Option<String>,
}

#[derive(Serialize)]
struct Difference {
    ordinal: String,
    description: String,
    change_type: &'static str,
    fields: Map<String, Value>,
}

/// A kept state as the list shows it, without its data.
async fn head(ctx: &Ctx, bill: &str, one: &str) -> Result<Version, Stop> {
    let mut row = read(ctx, bill, Some(one)).await?.pop().ok_or(Stop::Forward("no such snapshot"))?;
    row.snapshot_data = None;
    Ok(row)
}

/// The lines by ordinal; of two with one ordinal the later one stays.
async fn kept(ctx: &Ctx, bill: &str, one: &str) -> Result<BTreeMap<String, KeptLine>, Stop> {
    let text: Option<String> =
        sqlx::query_scalar("SELECT snapshot_data::text FROM oe_boq_snapshot WHERE boq_id = $1 AND id = $2")
            .bind(bill)
            .bind(one)
            .fetch_one(&ctx.pool)
            .await
            .map_err(failed)?;
    let kept: Kept = text
        .as_deref()
        .and_then(|text| serde_json::from_str(text).ok())
        .ok_or(Stop::Forward("a kept state of another shape"))?;
    Ok(kept.positions.into_iter().map(|line| (line.ordinal.clone(), line)).collect())
}

fn only(line: &KeptLine, change_type: &'static str) -> Result<Difference, Stop> {
    let fields = [("quantity", &line.quantity), ("unit_rate", &line.unit_rate), ("total", &line.total)];
    Ok(Difference {
        ordinal: line.ordinal.clone(),
        description: line.description.clone().ok_or(Stop::Forward("a line without a text"))?,
        change_type,
        fields: fields.into_iter().map(|(name, value)| (name.to_owned(), json!(value))).collect(),
    })
}

fn sum(lines: &BTreeMap<String, KeptLine>) -> Result<Num, Stop> {
    let mut sum = Num::ZERO;
    for line in lines.values() {
        let provis = line.metadata.as_ref().and_then(|meta| meta.gaeb_provis.as_deref()).unwrap_or_default();
        if provis.trim().to_lowercase() == "withouttotal" {
            continue;
        }
        let total = line.total.as_deref().map(str::trim).unwrap_or_default();
        if !total.is_empty() {
            sum = sum.plus(Num::read(total)?.unwrap_or(Num::ZERO))?;
        }
    }
    Ok(sum)
}

#[derive(Serialize)]
struct Totals {
    total_a: String,
    total_b: String,
    total_change_amount: String,
    total_change_percent: f64,
    positions_added: usize,
    positions_removed: usize,
    positions_changed: usize,
}

#[derive(Serialize)]
struct Comparison {
    snapshot_a: Version,
    snapshot_b: Version,
    added: Vec<Difference>,
    removed: Vec<Difference>,
    changed: Vec<Difference>,
    summary: Totals,
}

pub(crate) async fn compare(ctx: Ctx, user: Principal, pair: Pair, change: Change) -> Result<Written, Stop> {
    let bill = access::bill(&ctx, &user).await?;
    let first = head(&ctx, bill, &pair.a).await?;
    let second = head(&ctx, bill, &pair.b).await?;
    let (a, b) = (kept(&ctx, bill, &pair.a).await?, kept(&ctx, bill, &pair.b).await?);
    let added = b.iter().filter(|(ordinal, _)| !a.contains_key(*ordinal));
    let added = added.map(|(_, line)| only(line, "added")).collect::<Result<Vec<_>, _>>()?;
    let removed = a.iter().filter(|(ordinal, _)| !b.contains_key(*ordinal));
    let removed = removed.map(|(_, line)| only(line, "removed")).collect::<Result<Vec<_>, _>>()?;
    let mut changed = Vec::new();
    for (ordinal, old) in &a {
        let Some(new) = b.get(ordinal) else { continue };
        let pairs = [
            ("description", &old.description, &new.description),
            ("unit", &old.unit, &new.unit),
            ("quantity", &old.quantity, &new.quantity),
            ("unit_rate", &old.unit_rate, &new.unit_rate),
            ("total", &old.total, &new.total),
        ];
        let fields: Map<String, Value> = pairs
            .into_iter()
            .filter(|(_, old, new)| old != new)
            .map(|(name, old, new)| (name.to_owned(), json!({"old": old, "new": new})))
            .collect();
        if !fields.is_empty() {
            changed.push(Difference {
                ordinal: ordinal.clone(),
                description: new.description.clone().ok_or(Stop::Forward("a line without a text"))?,
                change_type: "changed",
                fields,
            });
        }
    }
    let (total_a, total_b) = (sum(&a)?, sum(&b)?);
    let amount = total_b.minus(total_a)?;
    if total_a.is_negative() {
        return Err(Stop::Forward("a negative total, where Python may write a negative zero"));
    }
    let percent = if total_a.is_zero() { 0.0 } else { amount.over(total_a)?.times(Num::HUNDRED)?.float()? };
    let summary = Totals {
        total_a: total_a.to_string(),
        total_b: total_b.to_string(),
        total_change_amount: amount.to_string(),
        total_change_percent: format!("{percent:.2}").parse().unwrap_or(percent),
        positions_added: added.len(),
        positions_removed: removed.len(),
        positions_changed: changed.len(),
    };
    let reply = Reply::json(&Comparison { snapshot_a: first, snapshot_b: second, added, removed, changed, summary })?;
    done(change, reply)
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
