//! The monthly snapshots of a project, its forecast settings and its saved forecasts.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    json::record,
    moment,
    num::{Num, Plain, float_of, sure},
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;

pub struct Periods<'a> {
    from: Option<&'a str>,
    to: Option<&'a str>,
    offset: i64,
    limit: i64,
}

impl<'a> Periods<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            from: ctx.query("period_from"),
            to: ctx.query("period_to"),
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50),
        })
    }
}

#[derive(FromRow)]
pub(crate) struct Kept {
    id: Id,
    project_id: Id,
    period: String,
    planned_cost: String,
    earned_value: String,
    actual_cost: String,
    forecast_eac: String,
    spi: String,
    cpi: String,
    notes: String,
    pub(crate) metadata_: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
pub(crate) struct Snapshot {
    id: Id,
    project_id: Id,
    period: String,
    planned_cost: String,
    earned_value: String,
    actual_cost: String,
    forecast_eac: f64,
    spi: f64,
    cpi: f64,
    notes: String,
    metadata_: Stored<Record>,
    created_at: String,
    updated_at: String,
}

/// `float(text)`, where Python writes it in the form Rust does.
fn float(text: &str) -> Result<f64, Stop> {
    sure(float_of(text)?.ok_or(Stop::Forward("an amount that is no finite number"))?)
}

/// A stored amount, sent through a float and written as a decimal text.
pub(crate) fn through_float(text: &str) -> Result<String, Stop> {
    Ok(format!("{:?}", float(text)?))
}

/// A stored snapshot as the answer shows it.
pub(crate) fn shown(row: Kept) -> Result<Snapshot, Stop> {
    Ok(Snapshot {
        planned_cost: through_float(&row.planned_cost)?,
        earned_value: through_float(&row.earned_value)?,
        actual_cost: through_float(&row.actual_cost)?,
        forecast_eac: float(&row.forecast_eac)?,
        spi: float(&row.spi)?,
        cpi: float(&row.cpi)?,
        id: row.id,
        project_id: row.project_id,
        period: row.period,
        notes: row.notes,
        metadata_: row.metadata_,
        created_at: row.created_at,
        updated_at: row.updated_at,
    })
}

const SNAPSHOTS: &str = concat!(
    "SELECT s.id, s.project_id, s.period, s.planned_cost, s.earned_value, s.actual_cost, s.forecast_eac, ",
    "s.spi, s.cpi, s.notes, s.metadata::text AS metadata_, ",
    moment!("s.created_at"),
    " AS created_at, ",
    moment!("s.updated_at"),
    " AS updated_at FROM oe_costmodel_snapshot s WHERE s.project_id = $1 ",
    "AND ($2::text IS NULL OR s.period >= $2) AND ($3::text IS NULL OR s.period <= $3) ",
    "ORDER BY s.period OFFSET $4 LIMIT $5"
);

/// A monthly snapshot as the API shows it.
pub(crate) const ONE_SNAPSHOT: &str = concat!(
    "SELECT s.id, s.project_id, s.period, s.planned_cost, s.earned_value, s.actual_cost, s.forecast_eac, ",
    "s.spi, s.cpi, s.notes, s.metadata::text AS metadata_, ",
    moment!("s.created_at"),
    " AS created_at, ",
    moment!("s.updated_at"),
    " AS updated_at FROM oe_costmodel_snapshot s WHERE s.id = $1"
);

pub async fn snapshots(ctx: Ctx, _: Principal) -> Outcome {
    let asked = Periods::read(&ctx)?;
    let rows: Vec<Kept> = sqlx::query_as(SNAPSHOTS)
        .bind(ctx.project()?)
        .bind(asked.from)
        .bind(asked.to)
        .bind(asked.offset)
        .bind(asked.limit)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows.into_iter().map(shown).collect::<Result<Vec<_>, _>>()?)
}

const METHODS: [&str; 4] = ["best_available", "maximum", "evm_cpi", "manual"];

fn method(stored: &str) -> &str {
    if METHODS.contains(&stored) { stored } else { METHODS[0] }
}

/// `format(Decimal(text), "f")`.
pub(crate) fn decimal(text: &str) -> Result<String, Stop> {
    let number = Num::read(text)?.ok_or(Stop::Forward("an amount that is no number"))?;
    Ok(Plain(number).to_string())
}

#[derive(Serialize)]
pub(crate) struct Settings<'a> {
    project_id: &'a str,
    forecast_method: &'a str,
    evidence_threshold_amount: String,
    evidence_threshold_pct: Option<String>,
    is_default: bool,
    updated_by: Option<&'a str>,
    updated_at: Option<&'a str>,
}

#[derive(FromRow)]
pub(crate) struct SettingsRow {
    forecast_method: String,
    amount: String,
    pct: Option<String>,
    updated_by: Option<String>,
    updated_at: String,
}

pub(crate) const SETTINGS: &str = concat!(
    "SELECT s.forecast_method, s.evidence_threshold_amount::text AS amount, ",
    "s.evidence_threshold_pct::text AS pct, s.updated_by, ",
    moment!("s.updated_at"),
    " AS updated_at FROM oe_costmodel_cost_control_settings s WHERE s.project_id = $1 LIMIT 1"
);

/// The stored settings of a project, or the defaults.
pub(crate) fn settled<'a>(project: &'a str, row: Option<&'a SettingsRow>) -> Result<Settings<'a>, Stop> {
    let answer = match row {
        None => Settings {
            project_id: project,
            forecast_method: METHODS[0],
            evidence_threshold_amount: "0".into(),
            evidence_threshold_pct: Some("10".into()),
            is_default: true,
            updated_by: None,
            updated_at: None,
        },
        Some(row) => Settings {
            project_id: project,
            forecast_method: method(&row.forecast_method),
            evidence_threshold_amount: decimal(&row.amount)?,
            evidence_threshold_pct: row.pct.as_deref().map(decimal).transpose()?,
            is_default: false,
            updated_by: row.updated_by.as_deref(),
            updated_at: Some(&row.updated_at),
        },
    };
    Ok(answer)
}

pub async fn settings(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let row: Option<SettingsRow> =
        sqlx::query_as(SETTINGS).bind(project).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&settled(project, row.as_ref())?)
}

pub struct Paged {
    offset: i64,
    limit: i64,
}

impl Paged {
    pub fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 1000)?.unwrap_or(500),
        })
    }
}

#[derive(FromRow)]
struct Forecast {
    id: Id,
    taken_on: String,
    stage: String,
    label: String,
    note: String,
    currency: String,
    totals: String,
    created_by: Option<String>,
    created_at: Option<String>,
    status: String,
    frozen_at: Option<String>,
    frozen_by: Option<String>,
    previous_snapshot_id: Option<Id>,
    meta: String,
}

#[derive(Serialize)]
struct Summary {
    id: Id,
    taken_on: String,
    stage: String,
    label: String,
    note: String,
    currency: String,
    totals: Map<String, Value>,
    created_by: Option<String>,
    created_at: Option<String>,
    status: &'static str,
    frozen_at: Option<String>,
    frozen_by: Option<String>,
    previous_snapshot_id: Option<Id>,
    forecast_method: String,
    threshold_amount: String,
    threshold_pct: Option<String>,
}

#[derive(Serialize)]
struct SummaryPage {
    items: Vec<Summary>,
    total: i64,
    offset: i64,
    limit: i64,
}

/// The method, amount and percentage in force when the figures were taken.
fn rules(meta: &str) -> Result<(String, String, Option<String>), Stop> {
    let kept = if meta == "null" { Map::new() } else { record(meta)? };
    if kept.is_empty() {
        return Ok((METHODS[0].into(), "0".into(), Some("10".into())));
    }
    let text = |name: &str| match kept.get(name) {
        None => Ok(None),
        Some(Value::Null) => Ok(Some("")),
        Some(Value::String(text)) => Ok(Some(text.as_str())),
        Some(_) => Err(Stop::Forward("a stored rule that is no text")),
    };
    let amount = text("threshold_amount")?.filter(|amount| !amount.is_empty()).unwrap_or("0");
    let pct = match text("threshold_pct")? {
        None => Some("10".into()),
        Some("") => None,
        Some(pct) => Some(decimal(pct)?),
    };
    Ok((method(text("forecast_method")?.unwrap_or_default()).into(), decimal(amount)?, pct))
}

const FORECASTS: &str = concat!(
    "SELECT s.id, s.taken_on, s.stage, s.label, s.note, s.currency, ",
    "COALESCE(s.totals::text, 'null') AS totals, s.created_by, ",
    moment!("s.created_at"),
    " AS created_at, s.status, ",
    moment!("s.frozen_at"),
    " AS frozen_at, s.frozen_by, s.previous_snapshot_id, COALESCE(s.meta::text, 'null') AS meta ",
    "FROM oe_costmodel_forecast_snapshot s WHERE s.project_id = $1 ",
    "ORDER BY s.taken_on, s.created_at, s.id OFFSET $2 LIMIT $3"
);

pub async fn forecasts(ctx: Ctx, _: Principal) -> Outcome {
    let asked = Paged::read(&ctx)?;
    let project = ctx.project()?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_costmodel_forecast_snapshot WHERE project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let rows: Vec<Forecast> = sqlx::query_as(FORECASTS)
        .bind(project)
        .bind(asked.offset)
        .bind(asked.limit)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let answer = |row: Forecast| {
        let totals = if row.totals == "null" { Map::new() } else { record(&row.totals)? };
        if !totals.values().all(Value::is_string) {
            return Err(Stop::Forward("a total that is no text"));
        }
        let (forecast_method, threshold_amount, threshold_pct) = rules(&row.meta)?;
        Ok(Summary {
            id: row.id,
            taken_on: row.taken_on,
            stage: row.stage,
            label: row.label,
            note: row.note,
            currency: row.currency,
            totals,
            created_by: row.created_by,
            created_at: row.created_at,
            status: if row.status == "draft" { "draft" } else { "frozen" },
            frozen_at: row.frozen_at,
            frozen_by: row.frozen_by,
            previous_snapshot_id: row.previous_snapshot_id,
            forecast_method,
            threshold_amount,
            threshold_pct,
        })
    };
    let items = rows.into_iter().map(answer).collect::<Result<_, _>>()?;
    Reply::json(&SummaryPage { items, total, offset: asked.offset, limit: asked.limit })
}
