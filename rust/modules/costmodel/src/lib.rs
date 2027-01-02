//! The 5D cost model as it was stored: company accounts, the curves of a project, its accounts and cost lines,
//! and the plain changes of them.

mod budget;
mod changes;
mod ledger;
mod making;
mod order;
mod reads;
mod rollup;
mod signals;
mod variance;
mod write;

use std::collections::{HashMap, HashSet};

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment,
    num::{Num, Plain, float_of, sure},
    stored::{Id, Record, Stored, failed},
    text::search,
};
use serde::Serialize;
use sqlx::{FromRow, PgConnection};

const READ: &str = "costmodel.read";

#[must_use]
pub fn module() -> Module {
    let project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    writes(Module::new("costmodel"))
        .get(
            "get_budget_ledger",
            "/api/v1/costmodel/projects/{project_id}/budget-ledger/",
            project,
            State::On,
            ledger::read,
        )
        .get(
            "get_spine_rollup",
            "/api/v1/costmodel/projects/{project_id}/spine/rollup/",
            project,
            State::On,
            rollup::project,
        )
        .get(
            "get_cost_line_rollup",
            "/api/v1/costmodel/spine/lines/{line_id}/rollup/",
            Access::NoProject { permission: Some(READ), reason: "the handler checks the project of the row" },
            State::On,
            rollup::line,
        )
        .get("get_variance", "/api/v1/costmodel/variance/", project, State::On, variance::read)
        .get(
            "list_company_accounts",
            "/api/v1/costmodel/company-accounts/",
            Access::Permission(READ),
            State::On,
            company_accounts,
        )
        .reading(|ctx| ask::flag(ctx, "include_inactive").map(drop))
        .get("get_cash_flow", "/api/v1/costmodel/projects/{project_id}/5d/cash-flow/", project, State::On, cash_flow)
        .get("get_s_curve", "/api/v1/costmodel/projects/{project_id}/5d/s-curve/", project, State::On, s_curve)
        .get(
            "list_control_accounts",
            "/api/v1/costmodel/projects/{project_id}/spine/accounts/",
            project,
            State::On,
            control_accounts,
        )
        .get("list_cost_lines", "/api/v1/costmodel/projects/{project_id}/spine/lines/", project, State::On, cost_lines)
        .reading(|ctx| Wanted::read(ctx).map(drop))
        .get(
            "list_snapshots",
            "/api/v1/costmodel/projects/{project_id}/5d/snapshots/",
            project,
            State::On,
            reads::snapshots,
        )
        .reading(|ctx| reads::Periods::read(ctx).map(drop))
        .get(
            "get_cost_control_settings",
            "/api/v1/costmodel/projects/{project_id}/cost-control/settings/",
            project,
            State::On,
            reads::settings,
        )
        .get(
            "list_cost_control_snapshots",
            "/api/v1/costmodel/projects/{project_id}/cost-control/snapshots/",
            project,
            State::On,
            reads::forecasts,
        )
        .reading(|ctx| reads::Paged::read(ctx).map(drop))
}

fn writes(module: Module) -> Module {
    let of_row =
        Access::NoProject { permission: Some("costmodel.write"), reason: "the handler checks the project of the row" };
    let own = Access::Project { permission: Some("costmodel.write"), rule: Rule::Shared };
    let of_row_managed =
        Access::NoProject { permission: Some("costmodel.manage"), reason: "the handler checks the project of the row" };
    let manage = Access::Project { permission: Some("costmodel.manage"), rule: Rule::Shared };
    module
        .write_body(
            "link_cost_line_target",
            Method::POST,
            "/api/v1/costmodel/spine/lines/{line_id}/link/",
            of_row,
            State::On,
            rollup::link,
        )
        .write_body(
            "create_transfer",
            Method::POST,
            "/api/v1/costmodel/projects/{project_id}/budget-ledger/transfers/",
            own,
            State::On,
            ledger::create_transfer,
        )
        .write_body(
            "update_transfer",
            Method::PUT,
            "/api/v1/costmodel/projects/{project_id}/budget-ledger/transfers/{entry_id}/",
            own,
            State::On,
            ledger::update_transfer,
        )
        .write(
            "delete_transfer",
            Method::DELETE,
            "/api/v1/costmodel/projects/{project_id}/budget-ledger/transfers/{entry_id}/",
            own,
            State::On,
            ledger::delete_transfer,
        )
        .write(
            "submit_transfer",
            Method::POST,
            "/api/v1/costmodel/projects/{project_id}/budget-ledger/transfers/{entry_id}/submit/",
            own,
            State::On,
            ledger::submit_transfer,
        )
        .write_body(
            "decide_transfer",
            Method::POST,
            "/api/v1/costmodel/projects/{project_id}/budget-ledger/transfers/{entry_id}/{decision}/",
            manage,
            State::On,
            ledger::decide_transfer,
        )
        .write_body(
            "create_modification",
            Method::POST,
            "/api/v1/costmodel/projects/{project_id}/budget-ledger/modifications/",
            own,
            State::On,
            ledger::create_modification,
        )
        .write_body(
            "update_modification",
            Method::PUT,
            "/api/v1/costmodel/projects/{project_id}/budget-ledger/modifications/{entry_id}/",
            own,
            State::On,
            ledger::update_modification,
        )
        .write(
            "delete_modification",
            Method::DELETE,
            "/api/v1/costmodel/projects/{project_id}/budget-ledger/modifications/{entry_id}/",
            own,
            State::On,
            ledger::delete_modification,
        )
        .write(
            "submit_modification",
            Method::POST,
            "/api/v1/costmodel/projects/{project_id}/budget-ledger/modifications/{entry_id}/submit/",
            own,
            State::On,
            ledger::submit_modification,
        )
        .write_body(
            "decide_modification",
            Method::POST,
            "/api/v1/costmodel/projects/{project_id}/budget-ledger/modifications/{entry_id}/{decision}/",
            manage,
            State::On,
            ledger::decide_modification,
        )
        .write(
            "delete_budget_line",
            Method::DELETE,
            "/api/v1/costmodel/5d/budget-lines/{line_id}",
            of_row,
            State::On,
            signals::delete_budget_line,
        )
        .write_body(
            "create_snapshot",
            Method::POST,
            "/api/v1/costmodel/projects/{project_id}/5d/snapshots/",
            own,
            State::On,
            making::create_snapshot,
        )
        .write(
            "generate_cash_flow",
            Method::POST,
            "/api/v1/costmodel/projects/{project_id}/5d/generate-cash-flow/",
            own,
            State::On,
            making::generate_cash_flow,
        )
        .write_body(
            "create_control_account",
            Method::POST,
            "/api/v1/costmodel/projects/{project_id}/spine/accounts/",
            own,
            State::On,
            making::create_account,
        )
        .write_body(
            "create_cost_line",
            Method::POST,
            "/api/v1/costmodel/projects/{project_id}/spine/lines/",
            own,
            State::On,
            making::create_line,
        )
        .write(
            "use_company_account",
            Method::POST,
            "/api/v1/costmodel/projects/{project_id}/spine/accounts/from-company/{account_id}/",
            own,
            State::On,
            making::use_company_account,
        )
        .write_body(
            "create_budget_line",
            Method::POST,
            "/api/v1/costmodel/projects/{project_id}/5d/budget-lines/",
            own,
            State::On,
            budget::create,
        )
        .write_body(
            "update_budget_line",
            Method::PATCH,
            "/api/v1/costmodel/5d/budget-lines/{line_id}",
            of_row,
            State::On,
            budget::update,
        )
        .write(
            "set_overrun_alert_threshold",
            Method::PATCH,
            "/api/v1/costmodel/5d/budget-lines/{line_id}/overrun-alert-threshold",
            of_row,
            State::On,
            budget::set_threshold,
        )
        .write(
            "delete_snapshot",
            Method::DELETE,
            "/api/v1/costmodel/projects/{project_id}/5d/snapshots/{snapshot_id}",
            own,
            State::On,
            signals::delete_snapshot,
        )
        .write(
            "delete_control_account",
            Method::DELETE,
            "/api/v1/costmodel/spine/accounts/{account_id}",
            of_row_managed,
            State::On,
            signals::delete_control_account,
        )
        .write(
            "delete_cost_line",
            Method::DELETE,
            "/api/v1/costmodel/spine/lines/{line_id}",
            of_row_managed,
            State::On,
            signals::delete_cost_line,
        )
        .write(
            "delete_cost_control_snapshot",
            Method::DELETE,
            "/api/v1/costmodel/cost-control/snapshots/{snapshot_id}/",
            of_row,
            State::On,
            signals::delete_cost_control_snapshot,
        )
        .write_body(
            "update_cost_line",
            Method::PATCH,
            "/api/v1/costmodel/spine/lines/{line_id}",
            of_row,
            State::On,
            write::update_cost_line,
        )
        .write_body(
            "update_control_account",
            Method::PATCH,
            "/api/v1/costmodel/spine/accounts/{account_id}",
            of_row,
            State::On,
            write::update_control_account,
        )
        .write(
            "delete_code_list",
            Method::DELETE,
            "/api/v1/costmodel/projects/{project_id}/code-lists/{key}/",
            manage,
            State::On,
            write::delete_code_list,
        )
        .write(
            "clear_cost_line_forecast",
            Method::DELETE,
            "/api/v1/costmodel/cost-control/lines/{line_id}/forecast/",
            of_row,
            State::On,
            write::clear_cost_line_forecast,
        )
        .write(
            "clear_cost_line_method",
            Method::DELETE,
            "/api/v1/costmodel/cost-control/lines/{line_id}/method/",
            of_row,
            State::On,
            write::clear_cost_line_method,
        )
        .write_body(
            "create_company_account",
            Method::POST,
            "/api/v1/costmodel/company-accounts/",
            Access::NoProject { permission: Some("costmodel.manage"), reason: "company accounts have no project" },
            State::On,
            changes::create_company_account,
        )
        .write_body(
            "update_company_account",
            Method::PATCH,
            "/api/v1/costmodel/company-accounts/{account_id}",
            Access::NoProject { permission: Some("costmodel.manage"), reason: "company accounts have no project" },
            State::On,
            changes::update_company_account,
        )
        .write_body(
            "put_cost_control_settings",
            Method::PUT,
            "/api/v1/costmodel/projects/{project_id}/cost-control/settings/",
            manage,
            State::On,
            changes::put_settings,
        )
        .write_body(
            "set_cost_line_method",
            Method::PUT,
            "/api/v1/costmodel/cost-control/lines/{line_id}/method/",
            of_row,
            State::On,
            changes::set_line_method,
        )
        .write_body(
            "set_cost_line_forecast",
            Method::PUT,
            "/api/v1/costmodel/cost-control/lines/{line_id}/forecast/",
            of_row,
            State::On,
            changes::set_line_forecast,
        )
        .write_body(
            "update_snapshot",
            Method::PATCH,
            "/api/v1/costmodel/5d/snapshots/{snapshot_id}",
            of_row,
            State::On,
            changes::update_snapshot,
        )
}

#[derive(FromRow, Serialize)]
struct CompanyAccount {
    id: Id,
    code: String,
    title: String,
    is_active: bool,
}

#[derive(Serialize)]
struct CompanyAccounts {
    items: Vec<CompanyAccount>,
    total: usize,
}

async fn company_accounts(ctx: Ctx, _: Principal) -> Outcome {
    let items: Vec<CompanyAccount> = sqlx::query_as(
        "SELECT id, code, title, is_active FROM oe_costmodel_company_account WHERE is_active OR $1 ORDER BY code",
    )
    .bind(ask::flag(&ctx, "include_inactive")?.unwrap_or(false))
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&CompanyAccounts { total: items.len(), items })
}

/// A stored amount as Python's `float`, zero for what is no number.
fn amount(text: &str) -> Result<f64, Stop> {
    match float_of(text)? {
        Some(value) => Ok(value),
        // Python also reads "nan" and "inf" here.
        None if text.trim().parse::<f64>().is_ok() => Err(Stop::Forward("an amount that is no finite number")),
        None => Ok(0.0),
    }
}

/// `round(value, 2)`: the exact binary value, a half to the even cent.
fn cents(value: f64) -> Result<f64, Stop> {
    if value.abs() >= 1e14 {
        return Err(Stop::Forward("an amount too large to round alike"));
    }
    let eighths = value.abs() * 8.0;
    // Only an odd eighth lies exactly between two cents.
    let text = if eighths.fract() == 0.0 && eighths % 2.0 == 1.0 {
        let cent = ["12", "38", "62", "88"][((eighths % 8.0) as usize) / 2];
        format!("{}{}.{cent}", if value < 0.0 { "-" } else { "" }, value.abs().trunc())
    } else {
        format!("{value:.2}")
    };
    sure(text.parse().map_err(|_| Stop::Forward("an amount that does not round"))?)
}

#[derive(FromRow)]
struct FlowRow {
    period: String,
    planned_inflow: String,
    planned_outflow: String,
    actual_inflow: String,
    actual_outflow: String,
    cumulative_planned: String,
    cumulative_actual: String,
}

#[derive(Serialize)]
struct Flow {
    period: String,
    inflow: f64,
    outflow: f64,
    cumulative_planned: String,
    cumulative_actual: String,
}

#[derive(Serialize)]
struct Periods<T> {
    periods: Vec<T>,
}

fn flow(row: FlowRow) -> Result<Flow, Stop> {
    let known = |actual: &str, planned: &str| {
        let actual = amount(actual)?;
        cents(if actual == 0.0 { amount(planned)? } else { actual })
    };
    let written = |text: &str| Ok::<_, Stop>(Plain(Num::of_float(cents(amount(text)?)?)?).to_string());
    Ok(Flow {
        inflow: known(&row.actual_inflow, &row.planned_inflow)?,
        outflow: known(&row.actual_outflow, &row.planned_outflow)?,
        cumulative_planned: written(&row.cumulative_planned)?,
        cumulative_actual: written(&row.cumulative_actual)?,
        period: row.period,
    })
}

async fn cash_flow(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<FlowRow> = sqlx::query_as(
        "SELECT period, planned_inflow, planned_outflow, actual_inflow, actual_outflow, cumulative_planned, \
         cumulative_actual FROM oe_costmodel_cash_flow WHERE project_id = $1 ORDER BY period LIMIT 1000",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Periods { periods: rows.into_iter().map(flow).collect::<Result<_, _>>()? })
}

#[derive(FromRow)]
struct SnapshotRow {
    period: String,
    planned_cost: String,
    earned_value: String,
    actual_cost: String,
}

#[derive(Serialize)]
struct Point {
    period: String,
    planned: f64,
    earned: f64,
    actual: f64,
}

async fn s_curve(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<SnapshotRow> = sqlx::query_as(
        "SELECT period, planned_cost, earned_value, actual_cost FROM oe_costmodel_snapshot WHERE project_id = $1 \
         ORDER BY period LIMIT 1000",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let flows = "SELECT EXISTS (SELECT 1 FROM oe_costmodel_cash_flow WHERE project_id = $1)";
    let other = if rows.is_empty() {
        sqlx::query_scalar(flows).bind(ctx.project()?).fetch_one(&ctx.pool).await.map_err(failed)?
    } else {
        rows.iter().any(|row| row.period.starts_with("wif:"))
    };
    if other {
        return Err(Stop::Forward("a curve that Python draws from other rows"));
    }
    let point = |row: SnapshotRow| {
        Ok::<_, Stop>(Point {
            planned: cents(amount(&row.planned_cost)?)?,
            earned: cents(amount(&row.earned_value)?)?,
            actual: cents(amount(&row.actual_cost)?)?,
            period: row.period,
        })
    };
    Reply::json(&Periods { periods: rows.into_iter().map(point).collect::<Result<_, _>>()? })
}

#[derive(FromRow)]
struct AccountRow {
    #[sqlx(flatten)]
    head: AccountHead,
    own: String,
    #[sqlx(flatten)]
    tail: AccountTail,
}

#[derive(FromRow, Serialize)]
struct AccountHead {
    id: Id,
    project_id: Id,
    parent_id: Option<Id>,
    company_account_id: Option<Id>,
    code: String,
    name: String,
    title: String,
    level: i32,
}

#[derive(FromRow, Serialize)]
struct AccountTail {
    is_leaf_postable: bool,
    classification_standard: String,
    status: String,
    sort_order: i32,
    metadata_: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Account<'a> {
    #[serde(flatten)]
    head: &'a AccountHead,
    own_amount: String,
    #[serde(flatten)]
    tail: &'a AccountTail,
}

/// An amount as `format(Decimal(text), "f")`.
fn written(text: &str) -> Result<String, Stop> {
    let number = Num::read(if text.is_empty() { "0" } else { text })?;
    Ok(Plain(number.ok_or(Stop::Forward("an amount that is no number"))?).to_string())
}

/// Depth first, each level by its order and code. What no root leads to comes last.
fn tree(rows: &[AccountRow]) -> Result<Vec<usize>, Stop> {
    let mut sorted = Vec::with_capacity(rows.len());
    for (at, row) in rows.iter().enumerate() {
        sorted.push(((row.tail.sort_order, order::key(&row.head.code)?), at));
    }
    sorted.sort_by(|a, b| a.0.cmp(&b.0));
    let mut below: HashMap<Option<&str>, Vec<usize>> = HashMap::new();
    for (_, at) in &sorted {
        below.entry(rows[*at].head.parent_id.as_ref().map(|id| id.0.as_str())).or_default().push(*at);
    }
    let mut open: Vec<usize> = below.get(&None).map(|roots| roots.iter().rev().copied().collect()).unwrap_or_default();
    let mut walked = Vec::with_capacity(rows.len());
    while let Some(at) = open.pop() {
        walked.push(at);
        if let Some(children) = below.get(&Some(rows[at].head.id.0.as_str())) {
            open.extend(children.iter().rev());
        }
    }
    let seen: HashSet<usize> = walked.iter().copied().collect();
    walked.extend(sorted.iter().map(|(_, at)| *at).filter(|at| !seen.contains(at)));
    Ok(walked)
}

async fn accounts(db: &mut PgConnection, project: &str) -> Result<Vec<AccountRow>, Stop> {
    sqlx::query_as(concat!(
        "SELECT a.id, a.project_id, a.parent_id, a.company_account_id, a.code, a.name, a.title, a.level, ",
        "a.own_amount::text AS own, a.is_leaf_postable, a.classification_standard, a.status, a.sort_order, ",
        "a.metadata::text AS metadata_, ",
        moment!("a.created_at"),
        " AS created_at, ",
        moment!("a.updated_at"),
        " AS updated_at FROM oe_costmodel_control_account a WHERE a.project_id = $1"
    ))
    .bind(project)
    .fetch_all(db)
    .await
    .map_err(failed)
}

async fn control_accounts(ctx: Ctx, _: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    let rows = accounts(&mut db, ctx.project()?).await?;
    let accounts = tree(&rows)?
        .into_iter()
        .map(|at| Ok(Account { head: &rows[at].head, own_amount: written(&rows[at].own)?, tail: &rows[at].tail }))
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&accounts)
}

struct Wanted<'a> {
    account: Option<&'a str>,
    status: Option<&'a str>,
    search: Option<String>,
    linked: Option<bool>,
    position: Option<&'a str>,
    offset: i64,
    limit: i64,
}

impl<'a> Wanted<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let word = search(ask::text(ctx, "search", 1, 200)?)?;
        // The search takes `%` and `_` as they are written.
        let word = word.map(|word| {
            let inner = &word[1..word.len() - 1];
            format!("%{}%", inner.replace('%', "\\%").replace('_', "\\_"))
        });
        let status = ctx.query("status");
        if status.is_some_and(|status| status.contains('\0')) {
            return Err(Stop::Forward("a status the database refuses"));
        }
        Ok(Self {
            account: ask::id(ctx, "control_account_id")?,
            status,
            search: word,
            linked: ask::flag(ctx, "linked_to_position")?,
            position: ask::id(ctx, "boq_position_id")?,
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50),
        })
    }
}

#[derive(FromRow)]
struct LineRow {
    #[sqlx(flatten)]
    head: LineHead,
    quantity: String,
    unit_rate: String,
    total: String,
    #[sqlx(flatten)]
    tail: LineTail,
}

#[derive(FromRow, Serialize)]
struct LineHead {
    id: Id,
    project_id: Id,
    control_account_id: Option<Id>,
    code: String,
    description: String,
    unit: Option<String>,
    source: String,
    boq_position_id: Option<Id>,
    boq_id: Option<Id>,
}

#[derive(FromRow, Serialize)]
struct LineTail {
    currency: String,
    status: String,
    metadata_: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Line {
    #[serde(flatten)]
    head: LineHead,
    estimate_quantity: String,
    estimate_unit_rate: String,
    estimate_amount: String,
    #[serde(flatten)]
    tail: LineTail,
}

async fn cost_lines(ctx: Ctx, _: Principal) -> Outcome {
    let wanted = Wanted::read(&ctx)?;
    let rows: Vec<LineRow> = sqlx::query_as(concat!(
        "SELECT l.id, l.project_id, l.control_account_id, l.code, l.description, l.unit, l.source, ",
        "l.boq_position_id, l.boq_id, l.estimate_quantity AS quantity, l.estimate_unit_rate AS unit_rate, ",
        "l.estimate_amount AS total, l.currency, l.status, l.metadata::text AS metadata_, ",
        moment!("l.created_at"),
        " AS created_at, ",
        moment!("l.updated_at"),
        " AS updated_at FROM oe_costmodel_cost_line l WHERE l.project_id = $1 ",
        "AND ($2::text IS NULL OR l.control_account_id = $2) AND ($3::text IS NULL OR l.status = $3) ",
        "AND ($4::text IS NULL OR l.code ILIKE $4 OR l.description ILIKE $4) ",
        "AND ($5::bool IS NULL OR (l.boq_position_id IS NOT NULL) = $5) ",
        "AND ($6::text IS NULL OR l.boq_position_id = $6) ORDER BY l.code, l.created_at OFFSET $7 LIMIT $8"
    ))
    .bind(ctx.project()?)
    .bind(wanted.account)
    .bind(wanted.status)
    .bind(wanted.search)
    .bind(wanted.linked)
    .bind(wanted.position)
    .bind(wanted.offset)
    .bind(wanted.limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let lines = rows
        .into_iter()
        .map(|row| {
            Ok(Line {
                head: row.head,
                estimate_quantity: written(&row.quantity)?,
                estimate_unit_rate: written(&row.unit_rate)?,
                estimate_amount: written(&row.total)?,
                tail: row.tail,
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&lines)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rounds_like_python() {
        for (value, rounded) in
            [(0.125, 0.12), (0.375, 0.38), (2.625, 2.62), (7.875, 7.88), (1.005, 1.0), (2.675, 2.67), (1234.5, 1234.5)]
        {
            assert_eq!(cents(value).unwrap(), rounded, "{value}");
        }
        assert_eq!(cents(-0.375).unwrap(), -0.38);
        assert!(cents(1e15).is_err());
    }

    #[test]
    fn amounts() {
        assert_eq!(amount("12.5").unwrap(), 12.5);
        assert_eq!(amount("tbd").unwrap(), 0.0);
        assert!(amount("nan").is_err());
        assert_eq!(written("").unwrap(), "0");
        assert_eq!(written("1e-7").unwrap(), "0.0000001");
        assert!(written("x").is_err());
    }
}
