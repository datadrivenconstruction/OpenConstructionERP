//! The business case: its lines, the cash flow they make and the figures an approval is read on.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Outcome, Principal, Reply, State, Stop, Update, Written,
    body::{one_of, stripped, whole},
    new_id,
    num::Num,
    stored::failed,
};
use serde_json::{Value, json};
use sqlx::{PgConnection, Row};

use crate::{
    at,
    calc::{Figures, Flow, money, ratio, total},
    done, editable, missing, money_sent, next_sort, plan, rate_sent, unprocessable,
    wide::{USUAL, Wide},
};

const KINDS: [&str; 4] = ["investment", "revenue", "operating_cost", "residual"];
const MODES: [&str; 2] = ["total", "per_year"];
const SOURCES: [&str; 2] = ["manual", "cost_frame"];
const LINE: &str = "economics_flow_line";

#[derive(sqlx::FromRow)]
pub struct Line {
    id: String,
    kind: String,
    label: String,
    mode: String,
    source: String,
    amount: Wide,
    year_from: i32,
    year_to: i32,
    escalation_pct: Wide,
    notes: String,
}

/// The lines of the project, each with the amount that counts.
pub async fn flows(ctx: &Ctx, db: &mut PgConnection, frame_total: &Wide) -> Result<Vec<(Line, Flow)>, Stop> {
    let lines: Vec<Line> = sqlx::query_as(
        "SELECT id, kind, label, mode, source, amount::text AS amount, year_from, year_to, \
                escalation_pct::text AS escalation_pct, notes \
           FROM oe_economics_flow_line WHERE project_id = $1 ORDER BY sort_order, created_at",
    )
    .bind(ctx.project()?)
    .fetch_all(db)
    .await
    .map_err(failed)?;
    let with_flow = |line: Line| {
        let flow = Flow {
            kind: line.kind.clone(),
            mode: line.mode.clone(),
            amount: if line.source == "cost_frame" { frame_total.clone() } else { line.amount.clone() },
            year_from: line.year_from,
            year_to: line.year_to,
            escalation: line.escalation_pct.clone(),
        };
        (line, flow)
    };
    Ok(lines.into_iter().map(with_flow).collect())
}

/// The cost frame with the allowance for markups.
pub async fn frame_total(ctx: &Ctx, db: &mut PgConnection, allowance: &Wide) -> Result<Wide, Stop> {
    let amounts: Vec<Wide> = sqlx::query_scalar(
        "SELECT amount::text FROM oe_economics_frame_line WHERE project_id = $1 ORDER BY sort_order, code",
    )
    .bind(ctx.project()?)
    .fetch_all(db)
    .await
    .map_err(failed)?;
    Ok(total(&amounts, USUAL).plus(allowance, USUAL))
}

async fn view(ctx: &Ctx, db: &mut PgConnection) -> Result<Value, Stop> {
    let plan = plan(ctx, db).await?;
    let frame = frame_total(ctx, db, &plan.markup_allowance).await?;
    let (lines, flows): (Vec<Line>, Vec<Flow>) = flows(ctx, db, &frame).await?.into_iter().unzip();
    let figures = Figures::of(&flows, plan.horizon_years, plan.discount_rate_pct.as_ref())?;

    let mut shown = Vec::with_capacity(lines.len());
    for (line, flow) in lines.iter().zip(&flows) {
        shown.push(json!({
            "id": line.id,
            "kind": line.kind,
            "label": line.label,
            "mode": line.mode,
            "source": line.source,
            "amount": money(&flow.amount)?,
            "year_from": line.year_from,
            "year_to": line.year_to,
            "escalation_pct": ratio(Some(&line.escalation_pct), 4)?,
            "notes": line.notes,
        }));
    }
    let mut cash = Vec::with_capacity(figures.flows.len());
    let mut running = Wide::default();
    for (year, flow) in figures.flows.iter().enumerate() {
        running = running.plus(flow, USUAL);
        cash.push(json!({"year": year, "net": money(flow)?, "cumulative": money(&running)?}));
    }
    let npv = figures.npv.as_ref().map(|npv| npv.round(2, true)).transpose()?;
    Ok(json!({
        "currency": plan.currency,
        "discount_rate_pct": ratio(plan.discount_rate_pct.as_ref(), 4)?,
        "horizon_years": plan.horizon_years,
        "frame_total": money(&frame)?,
        "lines": shown,
        "cash_flow": cash,
        "key_figures": {
            "total_investment": money(&figures.investment)?,
            "total_revenue": money(&figures.revenue)?,
            "total_operating_cost": money(&figures.operating_cost)?,
            "residual_value": money(&figures.residual)?,
            "net_cash_flow": money(&running)?,
            "npv": npv.as_ref().map(money).transpose()?,
            "irr_pct": ratio(figures.irr_pct.as_ref(), 2)?,
            "payback_year": figures.payback_year,
            "benefit_cost_ratio": ratio(figures.benefit_cost_ratio.as_ref(), 4)?,
            "yield_on_cost_pct": ratio(figures.yield_on_cost_pct.as_ref(), 2)?,
        },
    }))
}

async fn get_business_case(ctx: Ctx, _: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&view(&ctx, &mut db).await?)
}

struct NewLine {
    kind: String,
    label: String,
    mode: Option<String>,
    source: String,
    amount: Num,
    year_from: i64,
    year_to: Option<i64>,
    escalation: Num,
    notes: String,
}

impl Input for NewLine {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&[
            "kind",
            "label",
            "mode",
            "source",
            "amount",
            "year_from",
            "year_to",
            "escalation_pct",
            "notes",
        ])?;
        let new = Self {
            kind: body.get("kind", one_of(&KINDS))?.required()?,
            label: body.get("label", stripped(0, 255))?.or(String::new())?,
            mode: body.get("mode", one_of(&MODES))?.optional(),
            source: body.get("source", one_of(&SOURCES))?.or("manual".to_owned())?,
            amount: body.get("amount", money_sent)?.or(Num::ZERO)?,
            year_from: body.get("year_from", whole(0, 100))?.or(0)?,
            year_to: body.get("year_to", whole(0, 100))?.optional(),
            escalation: body.get("escalation_pct", rate_sent)?.or(Num::ZERO)?,
            notes: body.get("notes", stripped(0, 2000))?.or(String::new())?,
        };
        if new.source == "cost_frame" && new.kind != "investment" {
            return Err(Stop::Forward("a line that cannot be read from the cost frame"));
        }
        Ok(new)
    }
}

async fn add_flow_line(ctx: Ctx, _: Principal, new: NewLine, mut change: Change) -> Result<Written, Stop> {
    let plan = editable(&ctx, &mut change).await?;
    let repeats = matches!(new.kind.as_str(), "revenue" | "operating_cost");
    let mode = new.mode.unwrap_or_else(|| if repeats { "per_year" } else { "total" }.to_owned());
    let to_horizon = if mode == "per_year" { i64::from(plan.horizon_years) } else { new.year_from };
    let sort_order = next_sort(
        &ctx,
        &mut change,
        "SELECT COALESCE(MAX(sort_order), 0) FROM oe_economics_flow_line WHERE project_id = $1",
    )
    .await?;
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_economics_flow_line \
         (id, created_at, updated_at, project_id, kind, label, mode, source, amount, year_from, year_to, \
          escalation_pct, notes, sort_order) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::numeric, $8, $9, $10::text::numeric, $11, $12 \
           FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(ctx.project()?)
    .bind(&new.kind)
    .bind(&new.label)
    .bind(&mode)
    .bind(&new.source)
    .bind(new.amount.to_string())
    .bind(new.year_from as i32)
    .bind(new.year_to.unwrap_or(to_horizon) as i32)
    .bind(new.escalation.to_string())
    .bind(&new.notes)
    .bind(sort_order)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&view(&ctx, change.db()).await?)?.created();
    Ok(done(change, reply, LINE, &row, "flow_line_added"))
}

/// A change of a line. Python passes over a field that is null as over one that is missing.
struct LineChange {
    label: Option<String>,
    mode: Option<String>,
    source: Option<String>,
    amount: Option<Num>,
    year_from: Option<i64>,
    year_to: Option<i64>,
    escalation: Option<Num>,
    notes: Option<String>,
}

impl Input for LineChange {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["label", "mode", "source", "amount", "year_from", "year_to", "escalation_pct", "notes"])?;
        Ok(Self {
            label: body.get("label", stripped(0, 255))?.optional(),
            mode: body.get("mode", one_of(&MODES))?.optional(),
            source: body.get("source", one_of(&SOURCES))?.optional(),
            amount: body.get("amount", money_sent)?.optional(),
            year_from: body.get("year_from", whole(0, 100))?.optional(),
            year_to: body.get("year_to", whole(0, 100))?.optional(),
            escalation: body.get("escalation_pct", rate_sent)?.optional(),
            notes: body.get("notes", stripped(0, 2000))?.optional(),
        })
    }
}

async fn patch_flow_line(ctx: Ctx, _: Principal, sent: LineChange, mut change: Change) -> Result<Written, Stop> {
    editable(&ctx, &mut change).await?;
    let row = ctx.id("line_id")?;
    let old = sqlx::query(
        "SELECT kind, label, mode, source, amount::text AS amount, year_from, year_to, \
                escalation_pct::text AS escalation_pct, notes \
           FROM oe_economics_flow_line WHERE project_id = $1 AND id = $2 FOR UPDATE",
    )
    .bind(ctx.project()?)
    .bind(row)
    .fetch_optional(change.db())
    .await?;
    let Some(old) = old else { return missing(&ctx, "flow_line_not_found") };
    let kind: String = old.try_get("kind").map_err(failed)?;
    if sent.source.as_deref() == Some("cost_frame") && kind != "investment" {
        return unprocessable(&ctx, "cost_frame_source_needs_investment");
    }
    let mut update = Update::new("oe_economics_flow_line");
    crate::set_text(&mut update, &old, "label", sent.label)?;
    crate::set_text(&mut update, &old, "mode", sent.mode)?;
    crate::set_text(&mut update, &old, "source", sent.source)?;
    crate::set_num(&mut update, &old, "amount", sent.amount)?;
    for (column, year) in [("year_from", sent.year_from), ("year_to", sent.year_to)] {
        if let Some(year) = year {
            update.set(column, &old.try_get::<i32, _>(column).map_err(failed)?, year as i32);
        }
    }
    crate::set_num(&mut update, &old, "escalation_pct", sent.escalation)?;
    crate::set_text(&mut update, &old, "notes", sent.notes)?;
    update.run(row, change.db()).await?;
    let reply = Reply::json(&view(&ctx, change.db()).await?)?;
    Ok(done(change, reply, LINE, row, "flow_line_changed"))
}

async fn delete_flow_line(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    editable(&ctx, &mut change).await?;
    let row = ctx.id("line_id")?;
    let gone = sqlx::query("DELETE FROM oe_economics_flow_line WHERE project_id = $1 AND id = $2")
        .bind(ctx.project()?)
        .bind(row)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return missing(&ctx, "flow_line_not_found");
    }
    let reply = Reply::json(&view(&ctx, change.db()).await?)?;
    Ok(done(change, reply, LINE, row, "flow_line_deleted"))
}

pub fn declare(module: Module, read: Access, edit: Access) -> Module {
    let line = at!("business-case/lines/{line_id}");
    module
        .get("get_business_case", at!("business-case"), read, State::On, get_business_case)
        .write_body("add_flow_line", Method::POST, at!("business-case/lines"), edit, State::On, add_flow_line)
        .write_body("patch_flow_line", Method::PATCH, line, edit, State::On, patch_flow_line)
        .write("delete_flow_line", Method::DELETE, line, edit, State::On, delete_flow_line)
}
