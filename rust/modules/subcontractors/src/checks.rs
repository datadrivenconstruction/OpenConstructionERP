//! The reports on an agreement and on a change of it. They change nothing and refuse nothing.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop,
    finance::cost_types::COST_TYPES,
    num::{Num, Plain},
    stored::failed,
    text::py_strip,
};
use oe_mod_finance::posting::verdict;
use serde_json::json;
use sqlx::FromRow;
use time::{Date, OffsetDateTime};

use crate::{
    eligibility,
    judge::{self, Fail, Judge, Row, label},
    of_agreement, of_project, owner_chain, written,
};

const CENT: Num = Num::new(1, 2);

pub(crate) fn routes(module: Module) -> Module {
    let of = || Access::NoProject {
        permission: Some("subcontractors.read"),
        reason: "the handler checks the project of the subcontract",
    };
    module
        .get(
            "validate_subcontract_change",
            "/api/v1/subcontractors/changes/{change_id}/validate/",
            of(),
            State::On,
            validate_change,
        )
        .get(
            "validate_agreement",
            "/api/v1/subcontractors/agreements/{agreement_id}/validate/",
            of(),
            State::On,
            validate_agreement,
        )
}

/// `_agreement_report_to_dict`.
fn report(rows: &[Row]) -> Outcome {
    let mut report = verdict(rows.iter().map(|row| (row.passed, row.severity)))?;
    report["results"] = json!(rows);
    Reply::json(&report)
}

fn one(broken: bool, element: &str, values: Vec<(&'static str, String)>) -> Vec<Fail> {
    if broken { vec![Fail { element: element.to_owned(), values }] } else { Vec::new() }
}

#[derive(FromRow)]
struct Changed {
    project_id: String,
    code: String,
    title: String,
    amount: Num,
    currency: String,
    back_to_back: bool,
    owner_change_type: Option<String>,
    owner_change_id: Option<String>,
    owner_time_days: Option<i32>,
}

async fn validate_change(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Changed> = sqlx::query_as(
        "SELECT project_id::text AS project_id, COALESCE(code, '') AS code, COALESCE(title, '') AS title, \
                amount::text AS amount, COALESCE(currency, '') AS currency, back_to_back, \
                owner_change_type, owner_change_id::text AS owner_change_id, owner_time_days \
           FROM oe_subcontractors_change WHERE id = $1",
    )
    .bind(ctx.id("change_id")?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such change, which Python says"))?;
    of_project(&ctx, &user, &row.project_id).await?;
    let (mut owner, mut live) = (None, (Num::ZERO, 0));
    if let (Some(kind), Some(of)) = (&row.owner_change_type, &row.owner_change_id) {
        owner = owner_chain::standing(&ctx.pool, kind, of).await?;
        live = sqlx::query_as(
            "SELECT COALESCE(sum(amount), 0)::text, COALESCE(sum(time_impact_days), 0)::bigint \
               FROM oe_subcontractors_change WHERE owner_change_type = $1 AND owner_change_id = $2 \
                AND status IN ('draft', 'submitted', 'approved')",
        )
        .bind(kind)
        .bind(of)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    }
    let (total, days): (Num, i64) = live;
    let named = [row.code.as_str(), row.title.as_str()].into_iter().find(|text| !text.is_empty());
    let named = named.unwrap_or("change");
    let code = || ("code", named.to_owned());

    let mut judge = Judge::new(&ctx, "subcontract_change", &row.currency)?;
    let alone = row.back_to_back && row.owner_change_id.is_none();
    judge.check("subcontract.change_owner_linked", one(alone, named, vec![code()]))?;
    judge.check("subcontract.change_amount_set", one(row.amount.is_zero(), named, vec![code()]))?;
    let (mut above, mut waiting, mut longer) = (Vec::new(), Vec::new(), Vec::new());
    if let Some(owner) = &owner {
        let values = vec![code(), ("sub_total", judge.amount(total)?), ("owner_value", judge.amount(owner.value)?)];
        above = one(total.minus(owner.value)?.compare(CENT)?.is_gt(), named, values);
        let status = if owner.status.is_empty() { "-" } else { owner.status.as_str() };
        waiting = one(row.back_to_back && !owner.approved, named, vec![code(), ("status", status.to_owned())]);
        if let Some(allowed) = row.owner_time_days.or(owner.days) {
            let values = vec![code(), ("sub_days", days.to_string()), ("owner_days", allowed.to_string())];
            longer = one(days > i64::from(allowed), named, values);
        }
    }
    judge.check("subcontract.change_within_owner_value", above)?;
    judge.check("subcontract.change_owner_approved", waiting)?;
    judge.check("subcontract.change_time_within_owner", longer)?;
    report(&judge.done()?)
}

#[derive(FromRow)]
struct Agreement {
    project_id: String,
    firm: String,
    title: String,
    currency: String,
    total: Num,
    retention: Num,
    start_date: Option<Date>,
    end_date: Option<Date>,
    insured_until: Option<Date>,
    budget_line: bool,
    category: Option<String>,
}

#[derive(FromRow)]
struct Package {
    name: String,
    scope: String,
    planned: Num,
}

/// `is_budget_category`.
fn is_budget_category(raw: &str) -> bool {
    let key = py_strip(raw).to_lowercase().replace(['-', ' '], "_");
    COST_TYPES.contains(&key.as_str()) || matches!(key.as_str(), "overhead" | "contingency")
}

async fn validate_agreement(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("agreement_id")?;
    of_agreement(&ctx, &user, id).await?;
    let row: Option<Agreement> = sqlx::query_as(
        "SELECT a.project_id::text AS project_id, a.subcontractor_id::text AS firm, a.title, \
                COALESCE(a.currency, '') AS currency, COALESCE(a.total_value, 0)::text AS total, \
                COALESCE(a.retention_percent, 0)::text AS retention, a.start_date, a.end_date, \
                s.insurance_expiry_date AS insured_until, a.budget_line_id IS NOT NULL AS budget_line, b.category \
           FROM oe_subcontractors_agreement a \
           LEFT JOIN oe_subcontractors_subcontractor s ON s.id = a.subcontractor_id \
           LEFT JOIN oe_costmodel_budget_line b ON b.id = a.budget_line_id WHERE a.id = $1",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python translates that there is no such agreement"))?;
    let packages: Vec<Package> = sqlx::query_as(
        "SELECT COALESCE(name, '') AS name, COALESCE(scope, '') AS scope, COALESCE(planned_value, 0)::text AS planned \
           FROM oe_subcontractors_work_package WHERE agreement_id = $1 ORDER BY created_at, id",
    )
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let contacts: Vec<String> = sqlx::query_scalar(
        "SELECT name FROM oe_subcontractors_subcontractor_contact \
          WHERE subcontractor_id = $1 AND contact_id IS NULL AND name <> '' ORDER BY \"primary\" DESC, name, id",
    )
    .bind(&row.firm)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let twins = eligibility::twins(&ctx, &row.project_id).await?;

    let named = if row.title.is_empty() { id } else { row.title.as_str() };
    let mut judge = Judge::new(&ctx, "subcontract", &row.currency)?;
    judge.check("subcontract.agreement_has_scope", one(packages.is_empty(), named, Vec::new()))?;
    let silent = packages.iter().enumerate().filter(|(_, package)| py_strip(&package.scope).is_empty());
    let silent = silent.map(|(at, package)| label(at, &package.name));
    let silent = silent.map(|label| Fail { element: label.clone(), values: vec![("package", label)] });
    judge.check("subcontract.package_scope_described", silent.collect())?;
    let value = vec![("value", judge.amount(row.total)?)];
    judge.check("subcontract.agreement_value_positive", one(!row.total.is_positive(), named, value))?;
    let planned = packages.iter().map(|package| package.planned).try_fold(Num::ZERO, Num::plus)?;
    let over = planned.minus(row.total)?.compare(CENT)?.is_gt();
    let values = vec![("planned", judge.amount(planned)?), ("total", judge.amount(row.total)?)];
    judge.check("subcontract.packages_within_value", one(!packages.is_empty() && over, named, values))?;
    let dates = match (row.start_date, row.end_date) {
        (Some(start), Some(end)) => one(end < start, named, vec![("start", written(start)), ("end", written(end))]),
        _ => Vec::new(),
    };
    judge.check("subcontract.agreement_dates_ordered", dates)?;
    let blank = py_strip(&row.currency).is_empty();
    judge.check("subcontract.agreement_currency_set", one(blank, named, Vec::new()))?;
    let odd = row.retention.is_negative() || row.retention.compare(Num::new(50, 0))?.is_gt();
    let values = vec![("percent", Plain(row.retention.round_even(2)?).to_string()), ("max", "50.00".to_owned())];
    judge.check("subcontract.retention_within_bounds", one(odd, named, values))?;
    let from = row.start_date.unwrap_or_else(|| OffsetDateTime::now_utc().date());
    let lapsed = match row.insured_until {
        Some(until) => one(until < from, named, vec![("expiry", written(until)), ("reference", written(from))]),
        None => Vec::new(),
    };
    judge.check("subcontract.insurance_valid_at_start", lapsed)?;
    let doubles = twins.iter().filter(|twin| twin.agreement_id == id).map(|twin| {
        let parts = [twin.contract_code.as_str(), twin.contract_title.as_str()];
        let contract = parts.into_iter().filter(|part| !part.is_empty()).collect::<Vec<_>>().join(" ");
        let contract = if contract.is_empty() { "?".to_owned() } else { contract };
        Fail { element: named.to_owned(), values: vec![("agreement", named.to_owned()), ("contract", contract)] }
    });
    judge.check("subcontract.unlinked_contract_twin", doubles.collect())?;
    let strangers = contacts.into_iter().map(|name| Fail { element: name.clone(), values: vec![("contact", name)] });
    judge.check("subcontract.contact_linked", strangers.collect())?;
    let problem = match &row.category {
        _ if !row.budget_line => Some("missing"),
        Some(category) if is_budget_category(category) => None,
        _ => Some("unknown_type"),
    };
    let values = vec![("problem", problem.unwrap_or_default().to_owned())];
    judge.check("subcontract.agreement_budget_line", one(problem.is_some(), named, values))?;
    judge.documents(&crate::asked(&ctx).await?, &judge::held(&ctx, id).await?, named)?;
    report(&judge.done()?)
}
