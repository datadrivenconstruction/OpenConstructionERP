//! A batch for the payroll provider, as JSON or as CSV: each payslip with what is taken off it.

use std::collections::HashMap;

use http::header;
use oe_core::{Ctx, Download, Principal, Reply, Stop, csv::Csv, stored::failed};
use serde::Serialize;

use crate::{Batch, DEDUCTIONS, Deduction, ENTRIES, Entry, deductions::sum, opened};

#[derive(Serialize)]
struct Row {
    worker: String,
    resource_id: String,
    work_date: String,
    hours: String,
    rate: String,
    amount: String,
    deductions: String,
    net_amount: String,
    currency: String,
    source: String,
}

#[derive(Serialize)]
struct Export {
    batch_id: String,
    project_id: String,
    period_label: String,
    status: String,
    currency: String,
    total_hours: String,
    total_amount: String,
    total_deductions: String,
    total_net: String,
    rows: Vec<Row>,
}

/// The batch and its rows, `export_rows` in Python.
async fn read(ctx: &Ctx, user: &Principal) -> Result<(Batch, Vec<Row>), Stop> {
    let batch = opened(ctx, user).await?;
    let entries: Vec<Entry> = sqlx::query_as(ENTRIES).bind(&batch.id.0).fetch_all(&ctx.pool).await.map_err(failed)?;
    let taken: Vec<Deduction> =
        sqlx::query_as(DEDUCTIONS).bind(&batch.id.0).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut by_entry: HashMap<String, Vec<String>> = HashMap::new();
    for deduction in taken {
        by_entry.entry(deduction.entry_id.0).or_default().push(deduction.amount);
    }
    let row = |entry: Entry| {
        Ok(Row {
            deductions: sum(by_entry.get(&entry.id.0).map_or(&[], Vec::as_slice))?.to_string(),
            worker: entry.worker,
            resource_id: entry.resource_id.map(|id| id.0).unwrap_or_default(),
            work_date: entry.work_date.unwrap_or_default(),
            hours: entry.hours,
            rate: entry.rate,
            amount: entry.amount,
            net_amount: entry.net_amount,
            currency: entry.currency,
            source: entry.source,
        })
    };
    let rows = entries.into_iter().map(row).collect::<Result<_, Stop>>()?;
    Ok((batch, rows))
}

pub async fn json(ctx: Ctx, user: Principal) -> Result<Download, Stop> {
    let (batch, rows) = read(&ctx, &user).await?;
    let export = Export {
        batch_id: batch.id.0,
        project_id: batch.project_id.0,
        period_label: batch.period_label,
        status: batch.status,
        currency: batch.currency,
        total_hours: batch.total_hours,
        total_amount: batch.total_amount,
        total_deductions: batch.total_deductions,
        total_net: batch.total_net,
        rows,
    };
    Ok(Download::whole(Reply::json(&export)?.body, "application/json"))
}

pub async fn csv(ctx: Ctx, user: Principal) -> Result<Download, Stop> {
    let (batch, rows) = read(&ctx, &user).await?;
    let mut csv = Csv::new(',', "\r\n");
    csv.row(&[
        "worker",
        "resource_id",
        "work_date",
        "hours",
        "rate",
        "amount",
        "deductions",
        "net_amount",
        "currency",
        "source",
    ])?;
    for row in &rows {
        csv.row(&[
            &row.worker,
            &row.resource_id,
            &row.work_date,
            &row.hours,
            &row.rate,
            &row.amount,
            &row.deductions,
            &row.net_amount,
            &row.currency,
            &row.source,
        ])?;
    }
    let name = format!("attachment; filename=\"payroll-batch-{}.csv\"", batch.id.0);
    Download::streamed(csv.bytes(), "text/csv").header(header::CONTENT_DISPOSITION, &name)
}
