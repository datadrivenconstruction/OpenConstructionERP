//! One bundle with all that hangs on it, held the way the session of Python holds it, and the answer
//! made of it: `detail` and `summaries` of `service.py`.

use std::collections::HashMap;

use http::StatusCode;
use oe_core::{Ctx, Principal, Refusal, Rule, Severity, Stop, num::Num, projects};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{
    rules,
    split::{Split, SplitLine, budget_check, split_award},
};

#[derive(FromRow)]
pub struct Bundle {
    pub id: String,
    pub code: String,
    pub title: String,
    pub description: String,
    pub kind: String,
    pub mode: String,
    pub status: String,
    pub currency: String,
    pub cost_code_standard: Option<String>,
    pub tolerance: Num,
    pub vendor_name: String,
    pub subcontractor_id: Option<String>,
    pub contact_id: Option<String>,
    pub discount_pct: Option<Num>,
    pub lump_sum: Option<Num>,
    pub awarded_gross: Option<Num>,
    pub awarded_net: Option<Num>,
    pub awarded_at: Option<String>,
    pub created_by: Option<String>,
    pub updated_at: String,
    #[sqlx(skip)]
    pub projects: Vec<Member>,
    #[sqlx(skip)]
    pub lines: Vec<Line>,
}

#[derive(FromRow)]
pub struct Member {
    pub id: String,
    pub project_id: String,
    pub legal_entity_id: Option<String>,
    pub budget_amount: Option<Num>,
}

#[derive(FromRow)]
pub struct Line {
    pub id: String,
    pub order_index: i32,
    pub code: String,
    pub description: String,
    pub unit: String,
    pub quantity: Num,
    pub unit_rate: Option<Num>,
    pub cost_code: Option<String>,
    #[sqlx(skip)]
    pub shares: Vec<Share>,
}

#[derive(FromRow)]
pub struct Share {
    pub id: String,
    pub line_id: String,
    pub bundle_project_id: String,
    pub quantity: Option<Num>,
    pub cost_line_id: Option<String>,
}

macro_rules! bundle {
    ($rest:literal) => {
        concat!(
            "SELECT id, code, title, description, kind, mode, status, currency, cost_code_standard, \
             budget_tolerance_pct::text AS tolerance, vendor_name, subcontractor_id, contact_id, \
             discount_pct::text AS discount_pct, lump_sum::text AS lump_sum, \
             awarded_gross::text AS awarded_gross, awarded_net::text AS awarded_net, awarded_at, created_by, ",
            oe_core::moment!("updated_at"),
            " AS updated_at FROM oe_central_purchasing_bundle ",
            $rest
        )
    };
}

const MEMBERS: &str = "\
    SELECT id, project_id, legal_entity_id, budget_amount::text AS budget_amount \
      FROM oe_central_purchasing_project WHERE bundle_id = $1 ORDER BY order_index";

const LINES: &str = "\
    SELECT id, order_index, code, description, unit, quantity::text AS quantity, unit_rate::text AS unit_rate, \
           cost_code FROM oe_central_purchasing_line WHERE bundle_id = $1 ORDER BY order_index";

const SHARES: &str = "\
    SELECT id, line_id, bundle_project_id, quantity::text AS quantity, cost_line_id \
      FROM oe_central_purchasing_share WHERE line_id = ANY($1)";

async fn fill(db: &mut PgConnection, bundle: &mut Bundle) -> Result<(), Stop> {
    bundle.projects = sqlx::query_as(MEMBERS).bind(&bundle.id).fetch_all(&mut *db).await?;
    bundle.lines = sqlx::query_as(LINES).bind(&bundle.id).fetch_all(&mut *db).await?;
    let ids: Vec<&str> = bundle.lines.iter().map(|line| line.id.as_str()).collect();
    let shares: Vec<Share> = sqlx::query_as(SHARES).bind(&ids).fetch_all(&mut *db).await?;
    for share in shares {
        if let Some(line) = bundle.lines.iter_mut().find(|line| line.id == share.line_id) {
            line.shares.push(share);
        }
    }
    Ok(())
}

pub fn missing() -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, "Bundle not found").into()
}

/// Its creator, an administrator, or somebody who may open every project of it.
async fn may_open(ctx: &Ctx, user: &Principal, creator: Option<&str>, members: &[Member]) -> Result<bool, Stop> {
    if creator == Some(user.id.as_str()) || user.is_admin() {
        return Ok(true);
    }
    for member in members {
        match projects::check(&ctx.pool, &member.project_id, user, Rule::Shared).await {
            Ok(()) => {}
            Err(Stop::Forward(reason)) => return Err(Stop::Forward(reason)),
            Err(_) => return Ok(false),
        }
    }
    Ok(!members.is_empty())
}

/// The bundle of the path, or the 404 Python gives. `lock` holds it until the change is complete.
pub async fn open(ctx: &Ctx, user: &Principal, db: &mut PgConnection, lock: bool) -> Result<Bundle, Stop> {
    let id = ctx.id("bundle_id")?;
    let sql = if lock { bundle!("WHERE id = $1 FOR UPDATE") } else { bundle!("WHERE id = $1") };
    let mut bundle: Bundle = sqlx::query_as(sql).bind(id).fetch_optional(&mut *db).await?.ok_or_else(missing)?;
    fill(db, &mut bundle).await?;
    if !may_open(ctx, user, bundle.created_by.as_deref(), &bundle.projects).await? {
        return Err(missing());
    }
    Ok(bundle)
}

#[derive(FromRow)]
struct Project {
    id: String,
    name: Option<String>,
    project_code: Option<String>,
}

/// What `_context` looks up around a bundle.
struct Around {
    projects: HashMap<String, Project>,
    entities: HashMap<String, String>,
    cost_codes: HashMap<String, String>,
    /// One per member: its own budget, else the planned amounts of its cost lines.
    budgets: Vec<Option<Num>>,
    entities_exist: bool,
}

impl Around {
    fn name<'a>(&'a self, member: &'a Member) -> &'a str {
        let name = self.projects.get(&member.project_id).and_then(|project| project.name.as_deref());
        name.filter(|name| !name.is_empty()).unwrap_or(&member.project_id)
    }

    fn entity(&self, member: &Member) -> Option<&str> {
        member.legal_entity_id.as_ref().and_then(|id| self.entities.get(id)).map(String::as_str)
    }
}

/// `_dec`: what is no number counts as nothing.
fn planned(text: &str) -> Result<Num, Stop> {
    let lower = text.to_ascii_lowercase();
    if lower.contains("nan") || lower.contains("inf") {
        return Err(Stop::Forward("a planned amount that is no finite number"));
    }
    Ok(Num::read(text)?.unwrap_or(Num::ZERO))
}

async fn planned_budget(db: &mut PgConnection, project: &str, cost_lines: &[&str]) -> Result<Option<Num>, Stop> {
    if cost_lines.is_empty() {
        return Ok(None);
    }
    let amounts: Vec<String> = sqlx::query_scalar(
        "SELECT planned_amount FROM oe_costmodel_budget_line WHERE project_id = $1 AND cost_line_id = ANY($2)",
    )
    .bind(project)
    .bind(cost_lines)
    .fetch_all(db)
    .await?;
    if amounts.is_empty() {
        return Ok(None);
    }
    let mut total = Num::ZERO;
    for amount in &amounts {
        total = total.plus(planned(amount)?)?;
    }
    Ok(Some(total))
}

async fn around(db: &mut PgConnection, bundle: &Bundle) -> Result<Around, Stop> {
    let members: Vec<&str> = bundle.projects.iter().map(|member| member.project_id.as_str()).collect();
    let projects: Vec<Project> =
        sqlx::query_as("SELECT id, name, project_code FROM oe_projects_project WHERE id = ANY($1)")
            .bind(&members)
            .fetch_all(&mut *db)
            .await?;
    let companies: Vec<&str> = bundle.projects.iter().filter_map(|member| member.legal_entity_id.as_deref()).collect();
    let entities: Vec<(String, String)> =
        sqlx::query_as("SELECT id, name FROM oe_legal_entities_entity WHERE id = ANY($1)")
            .bind(&companies)
            .fetch_all(&mut *db)
            .await?;
    let entities_exist: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_legal_entities_entity WHERE is_active IS TRUE)")
            .fetch_one(&mut *db)
            .await?;
    let shares = bundle.lines.iter().flat_map(|line| &line.shares);
    let priced: Vec<&str> = shares.filter_map(|share| share.cost_line_id.as_deref()).collect();
    let codes: Vec<(String, String)> = sqlx::query_as("SELECT id, code FROM oe_costmodel_cost_line WHERE id = ANY($1)")
        .bind(&priced)
        .fetch_all(&mut *db)
        .await?;
    let mut budgets = Vec::new();
    for member in &bundle.projects {
        budgets.push(if let Some(budget) = member.budget_amount {
            Some(budget)
        } else {
            let shares = bundle.lines.iter().flat_map(|line| &line.shares);
            let own = shares.filter(|share| share.bundle_project_id == member.id);
            let ids: Vec<&str> = own.filter_map(|share| share.cost_line_id.as_deref()).collect();
            planned_budget(db, &member.project_id, &ids).await?
        });
    }
    Ok(Around {
        projects: projects.into_iter().map(|project| (project.id.clone(), project)).collect(),
        entities: entities.into_iter().collect(),
        cost_codes: codes.into_iter().collect(),
        budgets,
        entities_exist,
    })
}

/// The terms of a preview, in place of the stored ones.
pub struct Preview {
    pub discount_pct: Option<Num>,
    pub lump_sum: Option<Num>,
    pub rates: HashMap<String, Num>,
}

fn share_of<'a>(line: &'a Line, member: &Member) -> Option<&'a Share> {
    line.shares.iter().find(|share| share.bundle_project_id == member.id)
}

fn split_of(
    bundle: &Bundle,
    discount_pct: Option<Num>,
    lump_sum: Option<Num>,
    rates: Option<&HashMap<String, Num>>,
) -> Result<Split, Stop> {
    let shares: Vec<Vec<Option<Num>>> = bundle
        .lines
        .iter()
        .map(|line| {
            let of = |member| share_of(line, member).and_then(|share| share.quantity);
            bundle.projects.iter().map(of).collect()
        })
        .collect();
    let lines: Vec<SplitLine<'_>> = bundle
        .lines
        .iter()
        .zip(&shares)
        .map(|(line, shares)| {
            let rate = rates.and_then(|rates| rates.get(&line.id)).copied().or(line.unit_rate);
            SplitLine { quantity: line.quantity, rate, shares }
        })
        .collect();
    split_award(&lines, bundle.projects.len(), discount_pct, lump_sum)
}

fn line_code(line: &Line, at: usize) -> String {
    if line.code.is_empty() { format!("#{}", at + 1) } else { line.code.clone() }
}

/// `_payload`
fn subject(bundle: &Bundle, around: &Around, split: &Split) -> rules::Subject {
    let priced = bundle.lines.iter().any(|line| line.unit_rate.is_some());
    let lines = bundle.lines.iter().enumerate().map(|(at, line)| rules::Line {
        code: line_code(line, at),
        quantity: line.quantity,
        shares: bundle
            .projects
            .iter()
            .map(|member| {
                let share = share_of(line, member);
                rules::Share {
                    project: around.name(member).to_owned(),
                    quantity: share.and_then(|share| share.quantity),
                    cost_line: share.is_some_and(|share| share.cost_line_id.is_some()),
                }
            })
            .collect(),
    });
    let projects = bundle.projects.iter().zip(&split.projects).zip(&around.budgets).map(|((member, part), budget)| {
        rules::Project {
            name: around.name(member).to_owned(),
            has_entity: member.legal_entity_id.is_some(),
            net: priced.then_some(part.net),
            budget: *budget,
        }
    });
    let awarded = bundle.status == "awarded" && bundle.awarded_net.is_some();
    rules::Subject {
        currency: bundle.currency.clone(),
        entities_exist: around.entities_exist,
        tolerance_pct: bundle.tolerance,
        lines: lines.collect(),
        projects: projects.collect(),
        award: (!awarded && priced).then_some((split.target, split.net)),
    }
}

#[derive(Serialize)]
pub struct Note {
    rule_id: String,
    severity: Severity,
    message: String,
    suggestion: Option<String>,
    element_ref: Option<String>,
}

fn notes(ctx: &Ctx, subject: &rules::Subject) -> Result<Vec<Note>, Stop> {
    let found = rules::RULES.report(ctx, ctx.language, subject)?;
    Ok(found
        .into_iter()
        .map(|finding| Note {
            rule_id: finding.rule_id,
            severity: finding.severity,
            message: finding.message,
            suggestion: finding.suggestion,
            element_ref: Some(finding.element_ref),
        })
        .collect())
}

/// What the split of an awarded bundle was stored as.
#[derive(FromRow)]
struct Stored {
    bundle_project_id: String,
    gross: Num,
    net: Num,
    document_type: String,
    document_id: Option<String>,
}

async fn stored_split(db: &mut PgConnection, bundle: &str) -> Result<Vec<Stored>, Stop> {
    Ok(sqlx::query_as(
        "SELECT bundle_project_id, gross::text AS gross, net::text AS net, document_type, document_id \
           FROM oe_central_purchasing_split WHERE bundle_id = $1",
    )
    .bind(bundle)
    .fetch_all(db)
    .await?)
}

/// The bidder of a bundle that is not awarded yet, when it is blocked.
async fn blocked(ctx: &Ctx, db: &mut PgConnection, bundle: &Bundle) -> Result<Option<Note>, Stop> {
    let Some(id) = &bundle.subcontractor_id else { return Ok(None) };
    let blocked: Option<bool> =
        sqlx::query_scalar("SELECT is_blocked FROM oe_subcontractors_subcontractor WHERE id = $1")
            .bind(id)
            .fetch_optional(db)
            .await?;
    if blocked != Some(true) {
        return Ok(None);
    }
    let texts = ctx.texts("core/validation/messages")?;
    let values = [("vendor", bundle.vendor_name.as_str())];
    Ok(Some(Note {
        rule_id: "award.bidder_blocked".into(),
        severity: Severity::Error,
        message: texts.say("bundle.bidder_blocked.fail", &values)?,
        suggestion: Some(texts.say("bundle.bidder_blocked.suggestion", &[])?),
        element_ref: Some(format!("subcontractor:{id}")),
    }))
}

async fn findings(
    ctx: &Ctx,
    db: &mut PgConnection,
    bundle: &Bundle,
    around: &Around,
    split: &Split,
) -> Result<Vec<Note>, Stop> {
    let mut out = notes(ctx, &subject(bundle, around, split))?;
    if bundle.status == "awarded" {
        if let Some(total) = bundle.awarded_net {
            let mut shared = Num::ZERO;
            for row in stored_split(db, &bundle.id).await? {
                shared = shared.plus(row.net)?;
            }
            let award = rules::Subject {
                currency: bundle.currency.clone(),
                award: Some((total, shared)),
                ..rules::Subject::default()
            };
            out.retain(|note| note.rule_id != "bundle.award_split_unreconciled");
            out.extend(notes(ctx, &award)?);
        }
    } else if let Some(note) = blocked(ctx, db, bundle).await? {
        out.push(note);
    }
    Ok(out)
}

#[derive(Serialize)]
struct Document {
    r#type: String,
    id: Option<String>,
    code: String,
    status: String,
    project_id: Option<String>,
}

async fn document(db: &mut PgConnection, kind: &str, id: &str) -> Result<Document, Stop> {
    let sql = if kind == "purchase_order" {
        "SELECT po_number, status, project_id FROM oe_procurement_po WHERE id = $1"
    } else {
        "SELECT code, status, project_id FROM oe_contracts_contract WHERE id = $1"
    };
    let row: Option<(String, String, Option<String>)> = sqlx::query_as(sql).bind(id).fetch_optional(db).await?;
    let (code, status, project_id) = row.unwrap_or_default();
    Ok(Document { r#type: kind.to_owned(), id: Some(id.to_owned()), code, status, project_id })
}

#[derive(Serialize)]
struct ProjectOut<'a> {
    id: &'a str,
    project_id: &'a str,
    name: &'a str,
    project_code: Option<&'a str>,
    legal_entity_id: Option<&'a str>,
    legal_entity_name: Option<&'a str>,
    budget_amount: Option<Num>,
    budget_from_lines: Option<Num>,
}

#[derive(Serialize)]
struct ShareOut<'a> {
    id: &'a str,
    bundle_project_id: &'a str,
    quantity: Option<Num>,
    cost_line_id: Option<&'a str>,
    cost_line_code: Option<&'a str>,
}

#[derive(Serialize)]
struct LineOut<'a> {
    id: &'a str,
    order_index: i32,
    code: &'a str,
    description: &'a str,
    unit: &'a str,
    quantity: Num,
    unit_rate: Option<Num>,
    cost_code: Option<&'a str>,
    shares: Vec<ShareOut<'a>>,
    share_sum: Num,
}

#[derive(Serialize)]
struct SplitRow<'a> {
    bundle_project_id: &'a str,
    project_name: &'a str,
    legal_entity_name: Option<&'a str>,
    gross: Num,
    discount: Num,
    net: Num,
    budget: Option<Num>,
    over_budget: bool,
    budget_delta: Option<Num>,
    document: Option<Document>,
}

#[derive(Serialize)]
struct SplitOut<'a> {
    method: &'static str,
    gross: Num,
    net: Num,
    target: Num,
    reconciles: bool,
    rows: Vec<SplitRow<'a>>,
    cells: Map<String, Value>,
}

#[derive(Serialize)]
struct Detail<'a> {
    id: &'a str,
    code: &'a str,
    title: &'a str,
    description: &'a str,
    kind: &'a str,
    mode: &'a str,
    status: &'a str,
    currency: &'a str,
    cost_code_standard: Option<&'a str>,
    budget_tolerance_pct: Num,
    vendor_name: &'a str,
    subcontractor_id: Option<&'a str>,
    contact_id: Option<&'a str>,
    discount_pct: Option<Num>,
    lump_sum: Option<Num>,
    awarded_at: Option<&'a str>,
    projects: Vec<ProjectOut<'a>>,
    lines: Vec<LineOut<'a>>,
    split: SplitOut<'a>,
    findings: Vec<Note>,
    agreements: Vec<Document>,
}

/// A zero of any spelling reads as `0`, as `value or Decimal("0")` of Python gives it.
fn or_zero(value: Num) -> Num {
    if value.is_zero() { Num::ZERO } else { value }
}

fn line_out<'a>(line: &'a Line, around: &'a Around, preview: Option<&Preview>) -> Result<LineOut<'a>, Stop> {
    let mut share_sum = Num::ZERO;
    for share in &line.shares {
        share_sum = share_sum.plus(share.quantity.map_or(Num::ZERO, or_zero))?;
    }
    let rate = preview.and_then(|preview| preview.rates.get(&line.id)).copied().or(line.unit_rate);
    let shares = line.shares.iter().map(|share| ShareOut {
        id: &share.id,
        bundle_project_id: &share.bundle_project_id,
        quantity: share.quantity,
        cost_line_id: share.cost_line_id.as_deref(),
        cost_line_code: share.cost_line_id.as_ref().and_then(|id| around.cost_codes.get(id)).map(String::as_str),
    });
    Ok(LineOut {
        id: &line.id,
        order_index: line.order_index,
        code: &line.code,
        description: &line.description,
        unit: &line.unit,
        quantity: line.quantity,
        unit_rate: rate,
        cost_code: line.cost_code.as_deref(),
        shares: shares.collect(),
        share_sum,
    })
}

/// The answer about one bundle. With `preview` its terms are used and nothing is stored.
pub async fn detail(
    ctx: &Ctx,
    db: &mut PgConnection,
    bundle: &Bundle,
    preview: Option<&Preview>,
) -> Result<Value, Stop> {
    let around = around(db, bundle).await?;
    let (discount, lump) = match preview {
        Some(preview) => (preview.discount_pct, preview.lump_sum),
        None => (bundle.discount_pct, bundle.lump_sum),
    };
    let split = split_of(bundle, discount, lump, preview.map(|preview| &preview.rates))?;
    let stored = if bundle.status == "awarded" { stored_split(db, &bundle.id).await? } else { Vec::new() };
    let tolerance = or_zero(bundle.tolerance);
    let mut rows = Vec::new();
    for ((member, part), budget) in bundle.projects.iter().zip(&split.projects).zip(&around.budgets) {
        let saved = stored.iter().find(|row| row.bundle_project_id == member.id);
        let (gross, net) = saved.map_or((part.gross, part.net), |row| (row.gross, row.net));
        let (over_budget, delta) = budget_check(net, *budget, tolerance)?;
        let document = match saved.and_then(|row| Some((row, row.document_id.as_ref()?))) {
            Some((row, id)) => Some(document(db, &row.document_type, id).await?),
            None => None,
        };
        rows.push(SplitRow {
            bundle_project_id: &member.id,
            project_name: around.name(member),
            legal_entity_name: around.entity(member),
            gross,
            discount: gross.minus(net)?,
            net,
            budget: *budget,
            over_budget,
            budget_delta: budget.map(|_| delta),
            document,
        });
    }
    let mut agreements = Vec::new();
    if bundle.mode == "framework_call_off" {
        let mut seen: Vec<&str> = Vec::new();
        let named: Vec<&str> = stored.iter().filter_map(|row| row.document_id.as_deref()).collect();
        for id in named {
            if !seen.contains(&id) {
                seen.push(id);
                agreements.push(document(db, "framework_agreement", id).await?);
            }
        }
    }
    let cells = split.cells.iter().map(|cell| {
        let key = format!("{}:{}", bundle.lines[cell.line].id, bundle.projects[cell.project].id);
        (key, json!({"gross": cell.gross, "net": cell.net}))
    });
    let cells: Map<String, Value> = cells.collect();
    let projects = bundle.projects.iter().zip(&around.budgets).map(|(member, budget)| ProjectOut {
        id: &member.id,
        project_id: &member.project_id,
        name: around.name(member),
        project_code: around.projects.get(&member.project_id).and_then(|project| project.project_code.as_deref()),
        legal_entity_id: member.legal_entity_id.as_deref(),
        legal_entity_name: around.entity(member),
        budget_amount: member.budget_amount,
        budget_from_lines: budget.filter(|_| member.budget_amount.is_none()),
    });
    let projects: Vec<ProjectOut<'_>> = projects.collect();
    let lines = bundle.lines.iter().map(|line| line_out(line, &around, preview)).collect::<Result<Vec<_>, _>>()?;
    let findings = findings(ctx, db, bundle, &around, &split).await?;
    let out = Detail {
        id: &bundle.id,
        code: &bundle.code,
        title: &bundle.title,
        description: &bundle.description,
        kind: &bundle.kind,
        mode: &bundle.mode,
        status: &bundle.status,
        currency: &bundle.currency,
        cost_code_standard: bundle.cost_code_standard.as_deref(),
        budget_tolerance_pct: tolerance,
        vendor_name: &bundle.vendor_name,
        subcontractor_id: bundle.subcontractor_id.as_deref(),
        contact_id: bundle.contact_id.as_deref(),
        discount_pct: bundle.discount_pct,
        lump_sum: bundle.lump_sum,
        awarded_at: bundle.awarded_at.as_deref(),
        projects,
        lines,
        split: SplitOut {
            method: if lump.is_some() { "lump_sum" } else { "unit_rates" },
            gross: split.gross,
            net: split.net,
            target: split.target,
            reconciles: split.reconciles,
            rows,
            cells,
        },
        findings,
        agreements,
    };
    serde_json::to_value(out).map_err(|_| Stop::Forward("an answer that cannot be written"))
}

#[derive(Serialize)]
pub struct Summary {
    id: String,
    code: String,
    title: String,
    kind: String,
    mode: String,
    status: String,
    currency: String,
    vendor_name: String,
    project_count: usize,
    line_count: usize,
    gross: Num,
    net: Num,
    errors: usize,
    warnings: usize,
    updated_at: String,
}

/// The bundles the caller may open, the newest first.
pub async fn summaries(ctx: &Ctx, user: &Principal, db: &mut PgConnection) -> Result<Vec<Summary>, Stop> {
    let all: Vec<Bundle> = sqlx::query_as(bundle!("ORDER BY created_at DESC")).fetch_all(&mut *db).await?;
    let mut out = Vec::new();
    for mut bundle in all {
        fill(db, &mut bundle).await?;
        if !may_open(ctx, user, bundle.created_by.as_deref(), &bundle.projects).await? {
            continue;
        }
        let around = around(db, &bundle).await?;
        let split = split_of(&bundle, bundle.discount_pct, bundle.lump_sum, None)?;
        let found = findings(ctx, db, &bundle, &around, &split).await?;
        let count = |severity: Severity| found.iter().filter(|note| note.severity == severity).count();
        let (errors, warnings) = (count(Severity::Error), count(Severity::Warning));
        out.push(Summary {
            project_count: bundle.projects.len(),
            line_count: bundle.lines.len(),
            gross: bundle.awarded_gross.unwrap_or(split.gross),
            net: bundle.awarded_net.unwrap_or(split.net),
            errors,
            warnings,
            id: bundle.id,
            code: bundle.code,
            title: bundle.title,
            kind: bundle.kind,
            mode: bundle.mode,
            status: bundle.status,
            currency: bundle.currency,
            vendor_name: bundle.vendor_name,
            updated_at: bundle.updated_at,
        });
    }
    Ok(out)
}
