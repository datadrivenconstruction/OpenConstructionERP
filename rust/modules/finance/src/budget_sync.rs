//! `FinanceService.sync_project_budget` with `budget_actuals.py`: each source of the cost position
//! lands on one budget row, and only the difference from what was put there last time is applied.
//! A value it cannot read the way Python does leaves the whole write to Python.

use std::collections::{BTreeSet, HashMap};

use oe_core::{Stop, num::Num};
use serde_json::{Map, Value};
use sqlx::PgConnection;

use crate::committed::{dec, id_of, json_of};
use crate::position::{self, Source};

const SYNC: &str = "sync:";
const FROM_PO: &str = "committed_from_po:";
const FROM_GR: &str = "received_from_gr:";
const RELEASED: &str = "released_by_payment:";

type Pair = (Num, Num);

struct Row {
    id: String,
    wbs: Option<String>,
    category: Option<String>,
    currency: String,
    committed: Num,
    actual: Num,
    stored: Map<String, Value>,
}

type Stored = (String, Option<String>, Option<String>, Option<String>, Option<String>, Option<String>, Option<String>);

fn named(text: Option<&str>) -> Option<&str> {
    text.map(str::trim).filter(|text| !text.is_empty())
}

/// `_safe_decimal` of a metadata value.
fn figure(value: Option<&Value>) -> Result<Num, Stop> {
    match value {
        None | Some(Value::Null) => Ok(Num::ZERO),
        Some(Value::String(text)) => dec(Some(text)),
        Some(_) => Err(Stop::Forward("a marker that is no text")),
    }
}

/// `parse_sync_marker`.
fn marker(value: Option<&Value>) -> Result<Pair, Stop> {
    let text = match value {
        None | Some(Value::Null) => "",
        Some(Value::String(text)) => text,
        Some(_) => return Err(Stop::Forward("a marker that is no text")),
    };
    let mut parts = text.split('|').map(str::trim);
    let committed = dec(parts.next())?;
    Ok((committed, dec(parts.next())?))
}

/// `pick_line`: the row of the source's currency that matches its place best.
fn pick<'a>(rows: &'a [Row], source: &Source) -> Option<&'a Row> {
    let same = || rows.iter().filter(|row| row.currency == source.currency);
    let (wbs, category) = (named(source.wbs.as_deref()), named(source.category.as_deref()));
    same()
        .find(|row| named(row.wbs.as_deref()) == wbs && named(row.category.as_deref()) == category)
        .or_else(|| wbs.and_then(|_| same().find(|row| named(row.wbs.as_deref()) == wbs)))
        .or_else(|| same().find(|row| named(row.wbs.as_deref()).is_none() && named(row.category.as_deref()).is_none()))
        .or_else(|| same().next())
}

async fn rows(db: &mut PgConnection, project: &str) -> Result<Vec<Row>, Stop> {
    let stored: Vec<Stored> = sqlx::query_as(
        "SELECT id, wbs_id, category, currency_code, committed::text, actual::text, metadata::text \
         FROM oe_finance_budget WHERE project_id = $1 ORDER BY created_at, wbs_id, id FOR UPDATE",
    )
    .bind(project)
    .fetch_all(db)
    .await?;
    let mut rows = Vec::new();
    for (id, wbs, category, currency, committed, actual, metadata) in stored {
        let stored = match json_of(metadata.as_deref())? {
            Value::Object(map) => map,
            Value::Null => Map::new(),
            _ => return Err(Stop::Forward("budget metadata that is no object")),
        };
        rows.push(Row {
            id,
            wbs,
            category,
            currency: currency.unwrap_or_default().trim().to_uppercase(),
            committed: dec(committed.as_deref())?,
            actual: dec(actual.as_deref())?,
            stored,
        });
    }
    Ok(rows)
}

/// What order events put on the rows before this sync: the row of each order and the
/// (committed, actual) already handled there.
async fn handled(
    db: &mut PgConnection,
    rows: &[Row],
) -> Result<(HashMap<String, String>, HashMap<String, Pair>), Stop> {
    let mut order_rows: HashMap<String, String> = HashMap::new();
    let mut from_po: HashMap<String, Num> = HashMap::new();
    let mut by_receipt: HashMap<String, (Num, String)> = HashMap::new();
    for row in rows {
        for (key, value) in &row.stored {
            if let Some(rest) = key.strip_prefix(FROM_PO) {
                if let Some(order) = id_of(Some(rest))? {
                    from_po.insert(order.clone(), figure(Some(value))?);
                    order_rows.insert(order, row.id.clone());
                }
            } else if let Some(rest) = key.strip_prefix(FROM_GR)
                && let Some(receipt) = id_of(Some(rest))?
            {
                by_receipt.insert(receipt, (figure(Some(value))?, row.id.clone()));
            }
        }
    }
    let mut received: HashMap<String, Num> = HashMap::new();
    if !by_receipt.is_empty() {
        let receipts: Vec<&str> = by_receipt.keys().map(String::as_str).collect();
        let found: Vec<(String, String)> =
            sqlx::query_as("SELECT id, po_id FROM oe_procurement_goods_receipt WHERE id = ANY($1) ORDER BY id")
                .bind(receipts)
                .fetch_all(db)
                .await?;
        for (receipt, order) in found {
            let Some((amount, row)) = by_receipt.get(&receipt) else { continue };
            let sum = received.entry(order.clone()).or_insert(Num::ZERO);
            *sum = sum.plus(*amount)?;
            order_rows.entry(order).or_insert_with(|| row.clone());
        }
    }
    let mut done = HashMap::new();
    for order in from_po.keys().chain(received.keys()) {
        let arrived = received.get(order).copied().unwrap_or(Num::ZERO);
        let ordered = from_po.get(order).copied().unwrap_or(Num::ZERO);
        done.insert(order.clone(), (ordered.minus(arrived)?, arrived));
    }
    Ok((order_rows, done))
}

/// `plan_budget`: row id to source key to the (committed, actual) it should carry.
fn plan(
    rows: &[Row],
    sources: &[Source],
    order_rows: &HashMap<String, String>,
    done: &HashMap<String, Pair>,
) -> Result<HashMap<String, HashMap<String, Pair>>, Stop> {
    let mut per_row: HashMap<String, HashMap<String, Pair>> = HashMap::new();
    for source in sources {
        let (mut committed, mut actual) = (source.committed, source.actual);
        let mut row = None;
        if source.kind == "po" {
            row = order_rows.get(&source.id).cloned();
            if let Some((handled_committed, handled_actual)) = done.get(&source.id) {
                committed = committed.minus(*handled_committed)?;
                actual = actual.minus(*handled_actual)?;
            }
        }
        let Some(row) = row.or_else(|| pick(rows, source).map(|row| row.id.clone())) else {
            // Money in a currency no line carries: Python only logs it.
            continue;
        };
        let key = format!("{}:{}", source.kind, source.id);
        let slot = per_row.entry(row).or_default().entry(key).or_insert((Num::ZERO, Num::ZERO));
        *slot = (slot.0.plus(committed)?, slot.1.plus(actual)?);
    }
    Ok(per_row)
}

/// The budget rows of `project`, brought to what its records say.
pub(crate) async fn sync(db: &mut PgConnection, project: &str) -> Result<(), Stop> {
    let rows = rows(db, project).await?;
    if rows.is_empty() {
        return Ok(());
    }
    let (order_rows, done) = handled(db, &rows).await?;
    let position = position::load(db, &[project.to_owned()]).await?;
    let mut wanted = plan(&rows, &position.sources, &order_rows, &done)?;
    let mut paid = None;
    for row in rows {
        let mut metadata = row.stored.clone();
        let (mut committed, mut actual) = (row.committed, row.actual);
        if metadata.get("budget_sync").and_then(Value::as_str) != Some("1") {
            let legacy = match paid {
                Some(paid) => paid,
                None => {
                    let found: bool = sqlx::query_scalar(
                        "SELECT EXISTS (SELECT 1 FROM oe_finance_invoice WHERE project_id = $1 AND status = 'paid')",
                    )
                    .bind(project)
                    .fetch_one(&mut *db)
                    .await?;
                    *paid.insert(found)
                }
            };
            if legacy {
                actual = figure(metadata.get("actual_from_receipts"))?;
            }
            metadata.retain(|key, _| !key.starts_with(RELEASED));
            metadata.insert("budget_sync".to_owned(), "1".into());
        }
        let wanted = wanted.remove(&row.id).unwrap_or_default();
        let marked = metadata.keys().filter_map(|key| key.strip_prefix(SYNC));
        let keys: BTreeSet<String> = marked.chain(wanted.keys().map(String::as_str)).map(str::to_owned).collect();
        let (mut more_committed, mut more_actual) = (Num::ZERO, Num::ZERO);
        // Python walks a set here: new markers are appended in no fixed order.
        for key in keys {
            let name = format!("{SYNC}{key}");
            let (old_committed, old_actual) = marker(metadata.get(&name))?;
            let (new_committed, new_actual) = wanted.get(&key).copied().unwrap_or((Num::ZERO, Num::ZERO));
            more_committed = more_committed.plus(new_committed.minus(old_committed)?)?;
            more_actual = more_actual.plus(new_actual.minus(old_actual)?)?;
            if new_committed.is_zero() && new_actual.is_zero() {
                metadata.shift_remove(&name);
            } else {
                metadata.insert(name, format!("{new_committed}|{new_actual}").into());
            }
        }
        if !more_committed.is_zero() {
            let sum = committed.plus(more_committed)?;
            committed = if sum.is_negative() { Num::ZERO } else { sum };
        }
        if !more_actual.is_zero() {
            actual = actual.plus(more_actual)?;
        }
        let same = committed.compare(row.committed)?.is_eq() && actual.compare(row.actual)?.is_eq();
        if same && metadata == row.stored {
            continue;
        }
        sqlx::query(
            "UPDATE oe_finance_budget SET committed = $2::numeric, actual = $3::numeric, metadata = $4::text::json, \
             updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(&row.id)
        .bind(committed.to_string())
        .bind(actual.to_string())
        .bind(Value::Object(metadata).to_string())
        .execute(&mut *db)
        .await?;
    }
    Ok(())
}
