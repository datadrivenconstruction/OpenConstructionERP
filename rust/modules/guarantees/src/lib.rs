//! Guarantees: the register of a project, its summary and exposure, the company portfolio, the
//! credit lines and the payment gate of a contract.
//!
//! One guarantee in detail stays in Python.

mod alerts;
mod edit;
mod papers;
mod validation;
mod write;

use std::{
    collections::{BTreeMap, HashMap},
    sync::Arc,
};

use http::{Method, StatusCode};
use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State, Stop, ask, num::Num, projects,
    stored::Record, text::py_strip,
};
use serde_json::{Value, json};
use sqlx::Row;

const TYPES: [&str; 7] = [
    "bid_bond",
    "performance_bond",
    "payment_bond",
    "advance_payment",
    "retention_bond",
    "warranty_bond",
    "parent_company",
];
const STATUSES: [&str; 8] = ["draft", "requested", "issued", "extended", "reduced", "released", "called", "expired"];
const DIRECTIONS: [&str; 2] = ["given", "received"];

#[must_use]
pub fn module() -> Module {
    let permission = Some("guarantees.read");
    let anyone = Access::Permission("guarantees.read");
    let project = Access::Project { permission, rule: Rule::Shared };
    let write = Access::Project { permission: Some("guarantees.write"), rule: Rule::Shared };
    let company = Access::NoProject {
        permission: Some("guarantees.write"),
        reason: "a credit line belongs to the company, not to a project",
    };
    let filtered = |what| Access::NoProject { permission, reason: what };
    Module::new("guarantees")
        .get("guarantee_defaults", "/api/v1/guarantees/defaults", anyone, State::On, defaults)
        .get("company_exposure", "/api/v1/guarantees/exposure", anyone, State::On, company_exposure)
        .reading(|ctx| ask::day(ctx, "as_of").map(drop))
        .get("facilities", "/api/v1/guarantees/facilities", anyone, State::On, facilities)
        .reading(|ctx| page(ctx).map(drop))
        .get("portfolio", "/api/v1/guarantees/portfolio", anyone, State::On, portfolio)
        .reading(|ctx| page(ctx).map(drop))
        .get(
            "of_subcontractor",
            "/api/v1/guarantees/subcontractors/{subcontractor_id}/guarantees",
            filtered("the list keeps the projects the caller can open"),
            State::On,
            of_subcontractor,
        )
        .reading(|ctx| page(ctx).map(drop))
        .get(
            "payment_gate",
            "/api/v1/guarantees/contracts/{contract_id}/payment-gate",
            filtered("the project is read from the contract"),
            State::On,
            payment_gate,
        )
        .get("list", "/api/v1/guarantees/projects/{project_id}/guarantees", project, State::On, list)
        .reading(|ctx| Filter::read(ctx).map(drop))
        .get("exposure", "/api/v1/guarantees/projects/{project_id}/exposure", project, State::On, project_exposure)
        .reading(|ctx| ask::day(ctx, "as_of").map(drop))
        .get("summary", "/api/v1/guarantees/projects/{project_id}/summary", project, State::On, summary)
        .get(
            "project_validation",
            "/api/v1/guarantees/projects/{project_id}/validation",
            project,
            State::On,
            validation::project,
        )
        .get(
            "get_guarantee",
            "/api/v1/guarantees/projects/{project_id}/guarantees/{guarantee_id}",
            project,
            State::On,
            detail,
        )
        .write_body(
            "create_guarantee",
            Method::POST,
            "/api/v1/guarantees/projects/{project_id}/guarantees",
            write,
            State::On,
            edit::create,
        )
        .write_body(
            "update_guarantee",
            Method::PATCH,
            "/api/v1/guarantees/projects/{project_id}/guarantees/{guarantee_id}",
            write,
            State::On,
            edit::update,
        )
        .write_body(
            "transition_guarantee",
            Method::POST,
            "/api/v1/guarantees/projects/{project_id}/guarantees/{guarantee_id}/transition",
            write,
            State::On,
            edit::transition,
        )
        .write_body(
            "advance_recovery",
            Method::POST,
            "/api/v1/guarantees/projects/{project_id}/guarantees/{guarantee_id}/advance-recovery",
            write,
            State::On,
            edit::recover,
        )
        .write(
            "run_alerts",
            Method::POST,
            "/api/v1/guarantees/alerts/run",
            Access::NoProject { permission: Some("guarantees.write"), reason: "the daily job looks at every project" },
            State::On,
            alerts::run,
        )
        .reading(|ctx| ask::day(ctx, "as_of").map(drop))
        .write(
            "delete_facility",
            Method::DELETE,
            "/api/v1/guarantees/facilities/{facility_id}",
            company,
            State::On,
            write::delete_facility,
        )
        .write(
            "delete_guarantee",
            Method::DELETE,
            "/api/v1/guarantees/projects/{project_id}/guarantees/{guarantee_id}",
            write,
            State::On,
            write::delete_guarantee,
        )
        .write_body(
            "link_document",
            Method::POST,
            "/api/v1/guarantees/projects/{project_id}/guarantees/{guarantee_id}/documents",
            write,
            State::On,
            papers::link,
        )
        .write(
            "unlink_document",
            Method::DELETE,
            "/api/v1/guarantees/projects/{project_id}/guarantees/{guarantee_id}/documents/{document_id}",
            write,
            State::On,
            write::unlink_document,
        )
}

/// The usual terms of each type of guarantee, with what the packs of a country say laid over them.
async fn defaults(ctx: Ctx, _: Principal) -> Outcome {
    let known: Arc<HashMap<String, Record>> = ctx.registry("tables/guarantee_defaults.json")?;
    let country = ctx.query("country").map(|country| py_strip(country).to_uppercase()).unwrap_or_default();
    let found = known.get(&country).or_else(|| known.get("")).ok_or(Stop::Forward("no defaults for any country"))?;
    let mut terms = found.clone();
    if !country.is_empty() {
        terms.insert("country".to_owned(), country.into());
    }
    Reply::json(&terms)
}

fn page(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 500, 2000)
}

struct Filter<'a> {
    kind: Option<&'a str>,
    status: Option<&'a str>,
    direction: Option<&'a str>,
    contract: Option<&'a str>,
    as_of: Option<String>,
    page: PageQuery,
}

impl<'a> Filter<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            kind: ask::one_of(ctx, "guarantee_type", &TYPES)?,
            status: ask::one_of(ctx, "status", &STATUSES)?,
            direction: ask::one_of(ctx, "direction", &DIRECTIONS)?,
            contract: ask::id(ctx, "contract_id")?,
            as_of: as_of(ctx)?,
            page: page(ctx)?,
        })
    }
}

fn as_of(ctx: &Ctx) -> Result<Option<String>, Stop> {
    Ok(ask::day(ctx, "as_of")?.map(|day| day.to_string()))
}

/// Every register row with the figures that are derived on the day `$1`, today when it is null.
const ROWS: &str = concat!(
    "SELECT g.project_id, g.status, g.direction, g.guarantee_type, g.currency, g.issuer_bank, ",
    "g.amount::text AS amount, g.facility_id, g.expiry_date::text AS expiry, a.band, ",
    "coalesce(g.expiry_date >= d.day, false) AS ahead, ",
    "json_build_object('id', g.id, 'project_id', g.project_id, 'reference', g.reference, ",
    "'guarantee_type', g.guarantee_type, 'direction', g.direction, 'status', g.status, ",
    "'issuer_bank', g.issuer_bank, 'bank_reference', g.bank_reference, 'beneficiary', g.beneficiary, ",
    "'applicant', g.applicant, 'amount', g.amount::text, 'original_amount', g.original_amount::text, ",
    "'currency', g.currency, 'percent_of_contract', g.percent_of_contract::text, ",
    "'contract_value', g.contract_value::text, 'issue_date', g.issue_date, 'expiry_date', g.expiry_date, ",
    "'auto_extend', g.auto_extend, 'extension_months', g.extension_months, ",
    "'claim_period_days', g.claim_period_days, 'defects_period_months', g.defects_period_months, ",
    "'advance_amount', g.advance_amount::text, 'advance_recovered', g.advance_recovered::text, ",
    "'advance_recovery_pct', g.advance_recovery_pct::text, ",
    "'replaces_cash_retention', g.replaces_cash_retention, ",
    "'commission_rate_pct', g.commission_rate_pct::text, 'form_code', g.form_code, ",
    "'contract_id', g.contract_id, 'contract_security_id', g.contract_security_id, ",
    "'subcontractor_id', g.subcontractor_id, 'tender_id', g.tender_id, 'bid_id', g.bid_id, ",
    "'facility_id', g.facility_id, 'notes', g.notes, 'metadata', g.metadata, ",
    "'documents', coalesce((SELECT json_agg(json_build_object('id', f.id, 'document_id', f.document_id, ",
    "'kind', f.kind, 'title', f.title, 'created_at', ",
    oe_core::moment!("f.created_at"),
    ")) FROM oe_guarantees_document f WHERE f.guarantee_id = g.id), '[]'), ",
    "'created_at', ",
    oe_core::moment!("g.created_at"),
    ", 'updated_at', ",
    oe_core::moment!("g.updated_at"),
    ", 'days_to_expiry', a.days, 'alert_band', a.band, 'outstanding_advance', ",
    "CASE WHEN g.guarantee_type = 'advance_payment' AND g.advance_amount IS NOT NULL THEN ",
    "CASE WHEN g.advance_amount < g.advance_recovered OR (g.advance_amount = 0 AND g.advance_recovered = 0) ",
    "THEN '0' ELSE (g.advance_amount - g.advance_recovered)::text END END)::text AS body ",
    "FROM oe_guarantees_guarantee g ",
    "CROSS JOIN (SELECT coalesce($1::date, (now() AT TIME ZONE 'utc')::date) AS day) d ",
    "CROSS JOIN LATERAL (SELECT n.days, CASE WHEN n.days < 0 THEN NULL WHEN n.days <= 14 THEN 14 ",
    "WHEN n.days <= 30 THEN 30 WHEN n.days <= 60 THEN 60 END AS band FROM (SELECT CASE WHEN ",
    "g.status IN ('issued', 'extended', 'reduced') THEN g.expiry_date - d.day END AS days) n) a ",
);
const ORDER: &str = " ORDER BY g.expiry_date ASC NULLS LAST, g.reference";

#[derive(sqlx::FromRow)]
struct Guarantee {
    project_id: String,
    status: String,
    direction: String,
    guarantee_type: String,
    currency: String,
    issuer_bank: String,
    amount: String,
    facility_id: Option<String>,
    expiry: Option<String>,
    band: Option<i32>,
    ahead: bool,
    body: String,
}

impl Guarantee {
    fn live(&self) -> bool {
        matches!(self.status.as_str(), "issued" | "extended" | "reduced")
    }

    fn answer(&self) -> Result<Value, Stop> {
        serde_json::from_str(&self.body).map_err(|_| Stop::Forward("a guarantee Rust cannot write"))
    }
}

/// The rows where `column` is `$2`, or all of them without a column.
async fn rows(ctx: &Ctx, as_of: Option<&str>, only: Option<(&str, &str)>) -> Result<Vec<Guarantee>, Stop> {
    let narrowed = only.map_or_else(String::new, |(column, _)| format!("WHERE g.{column} = $2"));
    let text = format!("{ROWS}{narrowed}{ORDER}");
    let mut query = sqlx::query_as(sqlx::AssertSqlSafe(text)).bind(as_of);
    if let Some((_, value)) = only {
        query = query.bind(value);
    }
    Ok(query.fetch_all(&ctx.pool).await?)
}

async fn list(ctx: Ctx, _user: Principal) -> Outcome {
    let filter = Filter::read(&ctx)?;
    let text = format!(
        "{ROWS}WHERE g.project_id = $2 AND ($3::text IS NULL OR g.guarantee_type = $3) \
         AND ($4::text IS NULL OR g.status = $4) AND ($5::text IS NULL OR g.direction = $5) \
         AND ($6::text IS NULL OR g.contract_id = $6){ORDER}"
    );
    let found: Vec<Guarantee> = sqlx::query_as(sqlx::AssertSqlSafe(text))
        .bind(filter.as_of.as_deref())
        .bind(ctx.project()?)
        .bind(filter.kind)
        .bind(filter.status)
        .bind(filter.direction)
        .bind(filter.contract)
        .fetch_all(&ctx.pool)
        .await?;
    paged(&found, &filter.page)
}

/// One guarantee with its history and what the rules say about it.
async fn detail(ctx: Ctx, _: Principal) -> Outcome {
    let (project, id) = (ctx.project()?, ctx.id("guarantee_id")?);
    let found = rows(&ctx, None, Some(("id", id))).await?;
    let Some(row) = found.iter().find(|row| row.project_id == project) else {
        return Err(Stop::Forward("no such guarantee in the project, which Python says"));
    };
    let events: Vec<String> = sqlx::query_scalar(concat!(
        "SELECT json_build_object('id', id, 'action', action, 'from_status', from_status, 'to_status', to_status, ",
        "'amount_before', amount_before::text, 'amount_after', amount_after::text, 'changes', changes, ",
        "'source', source, 'source_id', source_id, 'note', note, 'actor_id', actor_id, 'created_at', ",
        oe_core::moment!("created_at"),
        ")::text FROM oe_guarantees_event WHERE guarantee_id = $1 ORDER BY created_at ASC"
    ))
    .bind(id)
    .fetch_all(&ctx.pool)
    .await?;
    let events = events
        .iter()
        .map(|body| serde_json::from_str::<Value>(body))
        .collect::<Result<Vec<_>, _>>()
        .map_err(|_| Stop::Forward("an event Rust cannot write"))?;
    let mut findings = validation::findings(&ctx, project).await?;
    findings.retain(|finding| finding["details"]["guarantee_id"].as_str() == Some(id));
    let mut answer = row.answer()?;
    answer["events"] = events.into();
    answer["findings"] = findings.into();
    Reply::json(&answer)
}

fn paged(found: &[Guarantee], page: &PageQuery) -> Outcome {
    let skip = usize::try_from(page.offset).unwrap_or(usize::MAX);
    let take = usize::try_from(page.limit).unwrap_or(usize::MAX);
    let items = found.iter().skip(skip).take(take).map(Guarantee::answer).collect::<Result<Vec<_>, _>>()?;
    Reply::json(&json!({"items": items, "total": found.len(), "offset": page.offset, "limit": page.limit}))
}

/// Whether the caller can open the project, asked once per project.
async fn open(ctx: &Ctx, user: &Principal, id: &str, seen: &mut HashMap<String, bool>) -> Result<bool, Stop> {
    if let Some(known) = seen.get(id) {
        return Ok(*known);
    }
    let allowed = match projects::check(&ctx.pool, id, user, Rule::Shared).await {
        Ok(()) => true,
        Err(Stop::Refuse(_)) => false,
        Err(unsure) => return Err(unsure),
    };
    seen.insert(id.to_owned(), allowed);
    Ok(allowed)
}

async fn of_subcontractor(ctx: Ctx, user: Principal) -> Outcome {
    let page = page(&ctx)?;
    let found = rows(&ctx, None, Some(("subcontractor_id", ctx.id("subcontractor_id")?))).await?;
    let mut seen = HashMap::new();
    let mut kept = Vec::new();
    for row in found {
        if open(&ctx, &user, &row.project_id, &mut seen).await? {
            kept.push(row);
        }
    }
    paged(&kept, &page)
}

fn amount(row: &Guarantee) -> Result<Num, Stop> {
    Num::read(&row.amount)?.ok_or(Stop::Forward("an amount that is no number"))
}

fn add<K: Ord>(sums: &mut BTreeMap<K, Num>, key: K, value: Num) -> Result<(), Stop> {
    let sum = sums.entry(key).or_insert(Num::ZERO);
    *sum = sum.plus(value)?;
    Ok(())
}

fn money(currency: &str, amount: Num, bank: Option<&str>, kind: Option<&str>) -> Value {
    json!({"currency": currency, "amount": amount.to_string(), "bank": bank, "guarantee_type": kind})
}

#[derive(sqlx::FromRow)]
struct Facility {
    id: String,
    name: String,
    bank_name: String,
    currency: String,
    limit_amount: String,
    expiry: Option<String>,
    legal_entity_id: Option<String>,
    notes: Option<String>,
}

async fn credit_lines(ctx: &Ctx) -> Result<Vec<Facility>, Stop> {
    Ok(sqlx::query_as(
        "SELECT id, name, bank_name, currency, limit_amount::text AS limit_amount, expiry_date::text AS expiry, \
         legal_entity_id, notes FROM oe_guarantees_facility ORDER BY bank_name, name",
    )
    .fetch_all(&ctx.pool)
    .await?)
}

/// What is live in `found`, by bank, by type and against the credit lines.
async fn exposure(ctx: &Ctx, found: &[Guarantee], expiring: Vec<Value>, project: Option<&str>) -> Outcome {
    let (mut totals, mut by_bank, mut by_type, mut held) =
        (BTreeMap::new(), BTreeMap::new(), BTreeMap::new(), BTreeMap::new());
    let mut used = BTreeMap::new();
    let mut live = 0;
    for row in found.iter().filter(|row| row.live()) {
        live += 1;
        let value = amount(row)?;
        let kind = (row.guarantee_type.as_str(), row.currency.as_str());
        if row.direction == "received" {
            add(&mut held, kind, value)?;
            continue;
        }
        add(&mut by_bank, (row.issuer_bank.as_str(), row.currency.as_str()), value)?;
        add(&mut by_type, kind, value)?;
        add(&mut totals, row.currency.as_str(), value)?;
        if let Some(facility) = row.facility_id.as_deref().filter(|id| !id.is_empty()) {
            add(&mut used, (facility, row.currency.as_str()), value)?;
        }
    }
    let mut lines = Vec::new();
    for facility in credit_lines(ctx).await? {
        let read = Num::read(&facility.limit_amount)?.ok_or(Stop::Forward("a limit that is no number"))?;
        let limit = if read.is_zero() { Num::ZERO } else { read };
        let drawn = used.get(&(facility.id.as_str(), facility.currency.as_str())).copied().unwrap_or(Num::ZERO);
        let share = if limit.is_positive() {
            Some(drawn.over(limit)?.times(Num::new(100, 0))?.round_even(1)?.to_string())
        } else {
            None
        };
        lines.push(json!({
            "facility_id": facility.id,
            "bank_name": facility.bank_name,
            "currency": facility.currency,
            "limit_amount": limit.to_string(),
            "used_amount": drawn.to_string(),
            "available_amount": limit.minus(drawn)?.to_string(),
            "utilisation_pct": share,
        }));
    }
    let by_kind = |sums: BTreeMap<(&str, &str), Num>| {
        sums.into_iter().map(|((kind, currency), sum)| money(currency, sum, None, Some(kind))).collect::<Vec<_>>()
    };
    Reply::json(&json!({
        "live_count": live,
        "totals": totals.into_iter().map(|(currency, sum)| money(currency, sum, None, None)).collect::<Vec<_>>(),
        "by_bank": by_bank
            .into_iter()
            .map(|((bank, currency), sum)| money(currency, sum, Some(bank), None))
            .collect::<Vec<_>>(),
        "by_type": by_kind(by_type),
        "held": by_kind(held),
        "credit_lines": lines,
        "expiring": expiring,
        "project_id": project,
    }))
}

async fn company_exposure(ctx: Ctx, user: Principal) -> Outcome {
    let found = rows(&ctx, as_of(&ctx)?.as_deref(), None).await?;
    let mut seen = HashMap::new();
    let mut expiring = Vec::new();
    for row in found.iter().filter(|row| row.band.is_some()) {
        if open(&ctx, &user, &row.project_id, &mut seen).await? {
            expiring.push(row.answer()?);
        }
    }
    exposure(&ctx, &found, expiring, None).await
}

async fn project_exposure(ctx: Ctx, _user: Principal) -> Outcome {
    let project = ctx.project()?;
    let found = rows(&ctx, as_of(&ctx)?.as_deref(), Some(("project_id", project))).await?;
    let expiring =
        found.iter().filter(|row| row.band.is_some()).map(Guarantee::answer).collect::<Result<Vec<_>, _>>()?;
    exposure(&ctx, &found, expiring, Some(project)).await
}

async fn figures(ctx: &Ctx, project: &str) -> Result<Value, Stop> {
    let found = rows(ctx, None, Some(("project_id", project))).await?;
    let mut totals = BTreeMap::new();
    let (mut live, mut expiring, mut expired) = (0, 0, 0);
    let mut next: Option<&str> = None;
    for row in &found {
        expired += i32::from(row.status == "expired");
        if !row.live() {
            continue;
        }
        live += 1;
        expiring += i32::from(row.band.is_some());
        if row.direction == "given" {
            add(&mut totals, row.currency.as_str(), amount(row)?)?;
        }
        // Rows come by expiry date, so the first one ahead is the next.
        if row.ahead && next.is_none() {
            next = row.expiry.as_deref();
        }
    }
    Ok(json!({
        "project_id": project,
        "live_count": live,
        "expiring_count": expiring,
        "expired_count": expired,
        "totals": totals.into_iter().map(|(currency, sum)| money(currency, sum, None, None)).collect::<Vec<_>>(),
        "next_expiry": next,
    }))
}

async fn summary(ctx: Ctx, _user: Principal) -> Outcome {
    Reply::json(&figures(&ctx, ctx.project()?).await?)
}

async fn portfolio(ctx: Ctx, user: Principal) -> Outcome {
    let page = page(&ctx)?;
    let ids: Vec<String> =
        sqlx::query_scalar("SELECT DISTINCT project_id FROM oe_guarantees_guarantee").fetch_all(&ctx.pool).await?;
    let mut seen = HashMap::new();
    let mut allowed = Vec::new();
    for id in ids {
        if open(&ctx, &user, &id, &mut seen).await? {
            allowed.push(id);
        }
    }
    let skip = usize::try_from(page.offset).unwrap_or(usize::MAX);
    let take = usize::try_from(page.limit).unwrap_or(usize::MAX);
    let mut items = Vec::new();
    for id in allowed.iter().skip(skip).take(take) {
        items.push(figures(&ctx, id).await?);
    }
    Reply::json(&json!({"items": items, "total": allowed.len(), "offset": page.offset, "limit": page.limit}))
}

async fn facilities(ctx: Ctx, _user: Principal) -> Outcome {
    let page = page(&ctx)?;
    let found = credit_lines(&ctx).await?;
    let skip = usize::try_from(page.offset).unwrap_or(usize::MAX);
    let take = usize::try_from(page.limit).unwrap_or(usize::MAX);
    let items: Vec<Value> = found
        .iter()
        .skip(skip)
        .take(take)
        .map(|f| {
            json!({
                "id": f.id,
                "name": f.name,
                "bank_name": f.bank_name,
                "currency": f.currency,
                "limit_amount": f.limit_amount,
                "expiry_date": f.expiry,
                "legal_entity_id": f.legal_entity_id,
                "notes": f.notes,
            })
        })
        .collect();
    Reply::json(&json!({"items": items, "total": found.len(), "offset": page.offset, "limit": page.limit}))
}

/// Python's reading of a JSON value as a yes or a no.
fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(yes) => *yes,
        Value::Number(number) => number.as_f64() != Some(0.0),
        Value::String(text) => !text.is_empty(),
        Value::Array(list) => !list.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

async fn payment_gate(ctx: Ctx, user: Principal) -> Outcome {
    let contract = sqlx::query("SELECT id, project_id, terms::text AS terms FROM oe_contracts_contract WHERE id = $1")
        .bind(ctx.id("contract_id")?)
        .fetch_optional(&ctx.pool)
        .await?;
    let Some(contract) = contract else {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Contract not found").into());
    };
    let id: String = contract.try_get("id")?;
    let project: String = contract.try_get("project_id")?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let terms: Option<String> = contract.try_get("terms")?;
    let asked = terms
        .and_then(|text| serde_json::from_str::<Value>(&text).ok())
        .is_some_and(|terms| terms.get("performance_security_required").is_some_and(truthy));
    let (securities, legacy): (bool, bool) = sqlx::query_as(
        "SELECT count(*) > 0, coalesce(bool_or(status = 'active' AND guarantee_id IS NULL), false) \
         FROM oe_contracts_security WHERE contract_id = $1 AND security_type = 'performance_bond'",
    )
    .bind(&id)
    .fetch_one(&ctx.pool)
    .await?;
    let bonds: Vec<(String, String)> = sqlx::query_as(
        "SELECT id, status FROM oe_guarantees_guarantee WHERE contract_id = $1 \
         AND guarantee_type = 'performance_bond' AND direction = 'given'",
    )
    .bind(&id)
    .fetch_all(&ctx.pool)
    .await?;
    let required = asked || securities || !bonds.is_empty();
    let live = bonds.iter().find(|(_, status)| matches!(status.as_str(), "issued" | "extended" | "reduced"));
    let allowed = !required || live.is_some() || legacy;
    Reply::json(&json!({
        "contract_id": id,
        "allowed": allowed,
        "reason": (!allowed).then_some("performance_bond_missing"),
        "performance_bond_id": live.map(|(bond, _)| bond),
    }))
}
