//! Reads around a contract: the clause templates, a preview of the shared savings, the securities held,
//! and what hangs on one progress claim.

use std::{
    cmp::Ordering,
    collections::{BTreeSet, HashMap},
    sync::Arc,
};

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask,
    json::truthy,
    num::{Num, Plain},
    stored::{Id, Record, Stored, failed},
    text::py_strip,
};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

use crate::{MISSING, all, canonical_event, claimed, found, may_open};

pub(crate) fn add(module: Module) -> Module {
    let by_id = Access::NoProject {
        permission: Some("contracts.read"),
        reason: "the handler checks the project of the contract",
    };
    let catalogue = Access::Permission("contracts.read");
    module
        .get("templates", "/api/v1/contracts/contract-templates/", catalogue, State::On, templates)
        .get(
            "template",
            "/api/v1/contracts/contract-templates/{template_code}",
            Access::NoProject { permission: Some("contracts.read"), reason: "the templates belong to no project" },
            State::On,
            template,
        )
        .reading(|ctx| version(ctx).map(drop))
        .get(
            "template_versions",
            "/api/v1/contracts/contract-templates/{template_code}/versions",
            Access::NoProject { permission: Some("contracts.read"), reason: "the templates belong to no project" },
            State::On,
            versions,
        )
        .get(
            "gainshare_preview",
            "/api/v1/contracts/contracts/{contract_id}/gainshare-preview",
            by_id,
            State::On,
            gainshare,
        )
        .reading(|ctx| actual_cost(ctx).map(drop))
        .get(
            "security_coverage",
            "/api/v1/contracts/contracts/{contract_id}/security-coverage",
            by_id,
            State::On,
            coverage,
        )
        .get(
            "lien_waivers",
            "/api/v1/contracts/progress-claims/{claim_id}/lien-waivers",
            by_id,
            State::On,
            lien_waivers,
        )
        .get(
            "payment_forms",
            "/api/v1/contracts/progress-claims/{claim_id}/payment-forms",
            by_id,
            State::On,
            payment_forms,
        )
        .get(
            "valuation_grid",
            "/api/v1/contracts/progress-claims/{claim_id}/valuation-grid",
            by_id,
            State::On,
            valuation_grid,
        )
}

// ── Clause templates ─────────────────────────────────────────────────────

/// A standard form as Python ships it. Its clauses are pairs of number and title.
#[derive(Deserialize)]
struct Builtin {
    code: String,
    name: String,
    family: String,
    retention_release_event: String,
    clauses: Vec<(String, String)>,
}

fn builtins(ctx: &Ctx) -> Result<Arc<Vec<Builtin>>, Stop> {
    ctx.registry("tables/contract_templates.json")
}

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    code: String,
    version: i32,
    lineage_id: Id,
    name: String,
    family: String,
    description: String,
    retention_release_event: String,
    status: String,
    published_at: Option<String>,
    published_by: Option<String>,
    derived_from_builtin: Option<String>,
    metadata: Stored<Record>,
    clause_count: i64,
}

macro_rules! authored {
    ($select:literal, $rest:literal) => {
        concat!(
            $select,
            " t.id, t.code, t.version, t.lineage_id, t.name, t.family, t.description, t.retention_release_event, ",
            "t.status, t.published_at, t.published_by, t.derived_from_builtin, t.metadata::text AS metadata, ",
            "(SELECT count(*) FROM oe_contracts_template_clause c WHERE c.template_id = t.id) AS clause_count ",
            "FROM oe_contracts_template t WHERE ",
            $rest
        )
    };
}

/// One version per code: the latest published one, else the latest that is not archived.
const CURRENT: &str = authored!(
    "SELECT DISTINCT ON (t.code COLLATE \"C\")",
    "t.status <> 'archived' ORDER BY t.code COLLATE \"C\", t.status = 'published' DESC, t.version DESC"
);
const LATEST: &str = authored!(
    "SELECT",
    "t.code = $1 AND t.status IN ('published', 'draft') \
     ORDER BY t.status = 'published' DESC, t.version DESC LIMIT 1"
);
const VERSIONS: &str = authored!("SELECT", "t.code = $1 ORDER BY t.version");
const VERSION: &str = authored!("SELECT", "t.code = $1 AND t.version = $2 LIMIT 1");

#[derive(Serialize)]
struct Entry<'a> {
    code: &'a str,
    name: &'a str,
    family: &'a str,
    description: &'a str,
    retention_release_event: String,
    clause_count: i64,
    source: &'static str,
    editable: bool,
    version: i32,
    status: &'a str,
    derived_from_builtin: Option<&'a str>,
    template_id: Option<&'a str>,
}

fn event(stored: &str) -> Result<String, Stop> {
    let mut stored = stored.to_owned();
    canonical_event(&mut stored)?;
    Ok(stored)
}

fn counted(clauses: usize) -> Result<i64, Stop> {
    i64::try_from(clauses).map_err(|_| Stop::Forward("more clauses than are counted here"))
}

async fn templates(ctx: Ctx, _: Principal) -> Outcome {
    let shipped = builtins(&ctx)?;
    let rows: Vec<Row> = sqlx::query_as(CURRENT).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut entries = Vec::with_capacity(shipped.len() + rows.len());
    for form in shipped.iter() {
        entries.push(Entry {
            code: &form.code,
            name: &form.name,
            family: &form.family,
            description: "",
            retention_release_event: event(&form.retention_release_event)?,
            clause_count: counted(form.clauses.len())?,
            source: "builtin",
            editable: false,
            version: 0,
            status: "published",
            derived_from_builtin: None,
            template_id: None,
        });
    }
    for row in &rows {
        entries.push(Entry {
            code: &row.code,
            name: &row.name,
            family: &row.family,
            description: &row.description,
            retention_release_event: event(&row.retention_release_event)?,
            clause_count: row.clause_count,
            source: "authored",
            editable: row.status == "draft",
            version: row.version,
            status: &row.status,
            derived_from_builtin: row.derived_from_builtin.as_deref(),
            template_id: Some(&row.id.0),
        });
    }
    Reply::json(&entries)
}

#[derive(Serialize, sqlx::FromRow)]
struct Clause {
    id: Option<Id>,
    number: String,
    title: String,
    body: String,
    sort_order: i32,
    risk_level: String,
    risk_note: String,
    is_optional: bool,
}

const CLAUSES: &str = "\
    SELECT id, number, title, body, sort_order, risk_level, risk_note, is_optional \
      FROM oe_contracts_template_clause WHERE template_id = $1 ORDER BY sort_order, number";

#[derive(Serialize)]
struct Template {
    id: Option<Id>,
    code: String,
    version: i32,
    lineage_id: Option<Id>,
    name: String,
    family: String,
    description: String,
    retention_release_event: String,
    status: String,
    published_at: Option<String>,
    published_by: Option<String>,
    derived_from_builtin: Option<String>,
    source: &'static str,
    editable: bool,
    metadata: Record,
    clauses: Option<Vec<Clause>>,
    clause_count: Option<i64>,
}

/// A moment kept as the text of `isoformat()` in UTC, as an answer writes it.
fn answered(stored: &str) -> Result<String, Stop> {
    let other = Stop::Forward("a moment in another spelling");
    let Some(clock) = stored.strip_suffix("+00:00") else { return Err(other) };
    let shape = |text: &str, pattern: &str| {
        text.len() == pattern.len()
            && text.bytes().zip(pattern.bytes()).all(|(b, p)| if p == b'0' { b.is_ascii_digit() } else { b == p })
    };
    let (whole, part) = clock.split_once('.').map_or((clock, None), |(whole, part)| (whole, Some(part)));
    let fraction = part.is_none_or(|part| shape(part, "000000") && part != "000000");
    if shape(whole, "0000-00-00T00:00:00") && fraction { Ok(format!("{clock}Z")) } else { Err(other) }
}

impl Template {
    fn stored(row: Row, clauses: Option<Vec<Clause>>) -> Result<Self, Stop> {
        Ok(Self {
            id: Some(row.id),
            code: row.code,
            version: row.version,
            lineage_id: Some(row.lineage_id),
            name: row.name,
            family: row.family,
            description: row.description,
            retention_release_event: event(&row.retention_release_event)?,
            editable: row.status == "draft",
            status: row.status,
            published_at: row.published_at.as_deref().map(answered).transpose()?,
            published_by: row.published_by,
            derived_from_builtin: row.derived_from_builtin,
            source: "authored",
            metadata: row.metadata.0,
            clause_count: clauses.as_ref().map(|clauses| counted(clauses.len())).transpose()?,
            clauses,
        })
    }

    fn shipped(form: &Builtin, clauses: Option<Vec<Clause>>) -> Result<Self, Stop> {
        Ok(Self {
            id: None,
            code: form.code.clone(),
            version: 0,
            lineage_id: None,
            name: form.name.clone(),
            family: form.family.clone(),
            description: String::new(),
            retention_release_event: event(&form.retention_release_event)?,
            status: "published".into(),
            published_at: None,
            published_by: None,
            derived_from_builtin: None,
            source: "builtin",
            editable: false,
            metadata: Record::new(),
            clauses,
            clause_count: Some(counted(form.clauses.len())?),
        })
    }
}

/// The clauses of a standard form: headings, with nothing written under them.
fn headings(form: &Builtin) -> Vec<Clause> {
    let clause = |(at, (number, title)): (i32, &(String, String))| Clause {
        id: None,
        number: number.clone(),
        title: title.clone(),
        body: String::new(),
        sort_order: at,
        risk_level: "none".into(),
        risk_note: String::new(),
        is_optional: false,
    };
    (0..).zip(&form.clauses).map(clause).collect()
}

fn version(ctx: &Ctx) -> Result<Option<i32>, Stop> {
    let asked = ask::whole(ctx, "version", 0, i64::from(i32::MAX))?;
    Ok(asked.and_then(|version| i32::try_from(version).ok()))
}

async fn template(ctx: Ctx, _: Principal) -> Outcome {
    let (code, version) = (ctx.word("template_code")?, version(&ctx)?);
    if version.is_none()
        && let Some(form) = builtins(&ctx)?.iter().find(|form| form.code == code)
    {
        return Reply::json(&Template::shipped(form, Some(headings(form)))?);
    }
    let asked = match version {
        Some(version) => sqlx::query_as(VERSION).bind(code).bind(version),
        None => sqlx::query_as(LATEST).bind(code),
    };
    let row: Option<Row> = asked.fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(MISSING)?;
    let clauses = all::<Clause>(&ctx, CLAUSES, &row.id.0).await?;
    Reply::json(&Template::stored(row, Some(clauses))?)
}

async fn versions(ctx: Ctx, _: Principal) -> Outcome {
    let code = ctx.word("template_code")?;
    let rows: Vec<Row> = all(&ctx, VERSIONS, code).await?;
    // Python asks the form for a clause count it does not carry and answers 500.
    if rows.is_empty() && builtins(&ctx)?.iter().any(|form| form.code == code) {
        return Err(Stop::Forward("the versions of a shipped form"));
    }
    Reply::json(&rows.into_iter().map(|row| Template::stored(row, None)).collect::<Result<Vec<_>, _>>()?)
}

// ── Shared savings ───────────────────────────────────────────────────────

/// A cost written with digits, a sign and a point. Python reads more spellings.
fn actual_cost(ctx: &Ctx) -> Result<Num, Stop> {
    let text = ask::required(ctx.query("actual_cost"))?;
    let digits = text.strip_prefix('-').unwrap_or(text);
    let (whole, part) = digits.split_once('.').unwrap_or((digits, "0"));
    let plain = |text: &str, most: usize| (1..=most).contains(&text.len()) && text.bytes().all(|b| b.is_ascii_digit());
    let unsure = Stop::Forward("a cost in another spelling");
    if !plain(whole, 14) || !plain(part, 4) {
        return Err(unsure);
    }
    Num::read(text)?.ok_or(unsure)
}

#[derive(sqlx::FromRow)]
pub(crate) struct Split {
    contract_type: String,
    #[sqlx(flatten)]
    pub terms: Terms,
}

#[derive(sqlx::FromRow)]
pub(crate) struct Terms {
    target_cost: Num,
    gmp_cap: Num,
    owner_pct: Num,
    contractor_pct: Num,
    overrun_responsibility: String,
}

pub(crate) const SPLIT: &str = "\
    SELECT t.contract_type, g.target_cost::text AS target_cost, g.gmp_cap::text AS gmp_cap, \
           g.savings_split_owner_pct::text AS owner_pct, g.savings_split_contractor_pct::text AS contractor_pct, \
           g.overrun_responsibility \
      FROM oe_contracts_contract t JOIN oe_contracts_gainshare_configuration g ON g.contract_id = t.id \
     WHERE t.id = $1";

#[derive(Debug, Default)]
pub(crate) struct Shares {
    pub savings: Num,
    owner: Num,
    contractor: Num,
    pub overrun: Num,
}

impl Terms {
    pub(crate) fn share(&self, actual: Num) -> Result<Shares, Stop> {
        // `value or 0` turns a zero of any scale into a bare one.
        let bare = |value: Num| if value.is_zero() { Num::ZERO } else { value };
        let (actual, target, cap) = (bare(actual), bare(self.target_cost), bare(self.gmp_cap));
        if actual.compare(target)? == Ordering::Less {
            let savings = target.minus(actual)?;
            let part = |share: Num| savings.times(bare(share))?.over(Num::HUNDRED)?.round_even(4);
            let (owner, contractor) = (part(self.owner_pct)?, part(self.contractor_pct)?);
            return Ok(Shares { savings, owner, contractor, overrun: Num::ZERO });
        }
        let over = cap.is_positive() && actual.compare(cap)? == Ordering::Greater;
        Ok(Shares { overrun: if over { actual.minus(cap)? } else { Num::ZERO }, ..Shares::default() })
    }
}

#[derive(Serialize)]
struct Preview {
    actual_cost: Num,
    target_cost: Num,
    gmp_cap: Num,
    savings: Num,
    owner_share: Num,
    contractor_share: Num,
    overrun: Num,
    overrun_responsibility: String,
}

async fn gainshare(ctx: Ctx, user: Principal) -> Outcome {
    let (id, actual_cost) = (ctx.id("contract_id")?, actual_cost(&ctx)?);
    may_open(&ctx, &user, id).await?;
    let mut rows: Vec<Split> = all(&ctx, SPLIT, id).await?;
    // Python words the refusal, and picks one of several configurations.
    let (Some(Split { contract_type, terms }), true) = (rows.pop(), rows.is_empty()) else { return Err(MISSING) };
    if contract_type != "gmp" {
        return Err(MISSING);
    }
    let shares = terms.share(actual_cost)?;
    Reply::json(&Preview {
        actual_cost,
        target_cost: terms.target_cost,
        gmp_cap: terms.gmp_cap,
        savings: shares.savings,
        owner_share: shares.owner,
        contractor_share: shares.contractor,
        overrun: shares.overrun,
        overrun_responsibility: terms.overrun_responsibility,
    })
}

// ── Securities ───────────────────────────────────────────────────────────

const HELD: &str = "\
    SELECT status, security_type, amount::text FROM oe_contracts_security \
     WHERE contract_id = $1 ORDER BY created_at DESC";

#[derive(Serialize)]
struct Coverage<'a> {
    contract_id: &'a str,
    currency: String,
    count: usize,
    active_count: usize,
    total_active_amount: Num,
    by_status: Map<String, Value>,
    active_types: BTreeSet<String>,
}

async fn coverage(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("contract_id")?;
    may_open(&ctx, &user, id).await?;
    let (currency,): (String,) = found(&ctx, "SELECT currency FROM oe_contracts_contract WHERE id = $1", id).await?;
    let held: Vec<(String, String, Num)> = all(&ctx, HELD, id).await?;
    let mut total = Num::ZERO;
    let (mut active_count, count) = (0, held.len());
    let (mut by_status, mut active_types) = (Map::new(), BTreeSet::new());
    for (status, kind, amount) in held {
        if status == "active" {
            active_count += 1;
            total = total.plus(if amount.is_zero() { Num::ZERO } else { amount })?;
            active_types.insert(kind);
        }
        let seen = by_status.get(&status).and_then(Value::as_u64).unwrap_or(0);
        by_status.insert(status, (seen + 1).into());
    }
    Reply::json(&Coverage {
        contract_id: id,
        currency,
        count,
        active_count,
        total_active_amount: total,
        by_status,
        active_types,
    })
}

// ── One claim ────────────────────────────────────────────────────────────

const METADATA: &str = "SELECT metadata::text FROM oe_contracts_progress_claim WHERE id = $1";

async fn lien_waivers(ctx: Ctx, user: Principal) -> Outcome {
    let (id, _) = claimed(&ctx, &user).await?;
    let (Stored(mut metadata),): (Stored<Record>,) = found(&ctx, METADATA, id).await?;
    match metadata.remove("lien_waivers") {
        Some(Value::Array(waivers)) if waivers.iter().all(Value::is_object) => Reply::json(&waivers),
        Some(other) if truthy(&other) => Err(Stop::Forward("waivers of another shape")),
        _ => Reply::json(&[(); 0]),
    }
}

#[derive(Deserialize)]
struct Form {
    slug: String,
    title: String,
    module: String,
    language: String,
    xlsx: bool,
    markets: Vec<String>,
    /// Names of countries in lower case. Nothing for a form that asks for more than the country.
    names: Option<HashMap<String, String>>,
}

#[derive(Serialize)]
struct Offered<'a> {
    slug: &'a str,
    title: &'a str,
    module: &'a str,
    language: &'a str,
    xlsx: bool,
}

/// The code of two letters behind a code or a name.
fn country(names: &HashMap<String, String>, written: Option<&str>) -> Option<String> {
    let raw = py_strip(written?);
    let upper = raw.to_uppercase();
    if upper.chars().count() == 2 && upper.chars().all(char::is_alphabetic) {
        return Some(upper);
    }
    names.get(&raw.to_lowercase()).cloned()
}

const PLACE: &str = "\
    SELECT p.country_code, p.address::text FROM oe_contracts_contract t \
      JOIN oe_projects_project p ON p.id = t.project_id WHERE t.id = $1";

/// The forms, and which of them the project of a contract may use.
async fn eligible(ctx: &Ctx, contract: &str) -> Result<(Arc<Vec<Form>>, Vec<bool>), Stop> {
    let (code, address): (Option<String>, Option<Stored<Value>>) = found(ctx, PLACE, contract).await?;
    let written = match address.as_ref().and_then(|Stored(address)| address.get("country")) {
        Some(Value::String(name)) => Some(name.as_str()),
        Some(other) if truthy(other) => return Err(Stop::Forward("a country that is no text")),
        _ => None,
    };
    let forms: Arc<Vec<Form>> = ctx.registry("tables/payment_forms.json")?;
    let mut usable = Vec::new();
    for form in forms.iter() {
        let names = form.names.as_ref().ok_or(Stop::Forward("a form with a gate of its own"))?;
        let country = country(names, code.as_deref()).or_else(|| country(names, written));
        usable.push(country.is_some_and(|country| form.markets.contains(&country)));
    }
    Ok((forms, usable))
}

/// Whether there is a form of this name that the project of the contract may use.
pub(crate) async fn may_use(ctx: &Ctx, contract: &str, slug: &str) -> Result<bool, Stop> {
    let (forms, usable) = eligible(ctx, contract).await?;
    Ok(forms.iter().zip(usable).any(|(form, usable)| usable && form.slug == slug))
}

async fn payment_forms(ctx: Ctx, user: Principal) -> Outcome {
    let (_, contract) = claimed(&ctx, &user).await?;
    let (forms, usable) = eligible(&ctx, &contract.0).await?;
    let mut offered = Vec::new();
    for (form, _) in forms.iter().zip(usable).filter(|(_, usable)| *usable) {
        let Form { slug, title, module, language, xlsx, .. } = form;
        offered.push(Offered { slug, title, module, language, xlsx: *xlsx });
    }
    Reply::json(&offered)
}

/// A line of the claim with its schedule line and what the earlier claims say of it.
#[derive(sqlx::FromRow)]
struct Valued {
    id: String,
    contract_line_id: String,
    code: Option<String>,
    description: Option<String>,
    unit: Option<String>,
    rate: Option<Num>,
    reduced: bool,
    submitted_qty: Num,
    submitted_value: Num,
    assessed_qty: Num,
    certified_qty: Num,
    assessed_recorded: bool,
    certified_recorded: bool,
    cumulative: Num,
    prior_cumulative: Option<Num>,
    prior_certified: Option<Num>,
}

/// Claims that were not rejected and were made before this one; of two running totals the later one counts.
const VALUED: &str = "\
    SELECT l.id, l.contract_line_id, s.code, s.description, s.unit, s.unit_rate::text AS rate, \
           l.submitted_qty IS NOT NULL AS reduced, \
           coalesce(l.submitted_qty, l.period_completed_qty)::text AS submitted_qty, \
           (CASE WHEN l.submitted_qty IS NULL THEN l.period_completed_value ELSE l.submitted_value END)::text \
             AS submitted_value, \
           l.assessed_qty::text AS assessed_qty, l.certified_qty::text AS certified_qty, \
           (l.assessed_recorded_at IS NOT NULL OR l.assessed_qty <> 0) AS assessed_recorded, \
           (l.certified_recorded_at IS NOT NULL OR l.certified_qty <> 0) AS certified_recorded, \
           l.cumulative_completed_value::text AS cumulative, e.cumulative::text AS prior_cumulative, \
           e.certified::text AS prior_certified \
      FROM oe_contracts_progress_claim_line l \
      JOIN oe_contracts_progress_claim c ON c.id = l.progress_claim_id \
      LEFT JOIN oe_contracts_contract_line s ON s.id = l.contract_line_id AND s.contract_id = c.contract_id \
      LEFT JOIN (SELECT p.contract_line_id, sum(p.certified_qty) AS certified, \
                        (array_agg(p.cumulative_completed_value ORDER BY b.created_at DESC))[1] AS cumulative \
                   FROM oe_contracts_progress_claim_line p \
                   JOIN oe_contracts_progress_claim b ON b.id = p.progress_claim_id \
                   JOIN oe_contracts_progress_claim n ON n.id = $1 \
                  WHERE b.contract_id = n.contract_id AND b.id <> n.id AND b.status <> 'rejected' \
                    AND b.created_at < n.created_at GROUP BY p.contract_line_id) e \
             ON e.contract_line_id = l.contract_line_id \
     WHERE l.progress_claim_id = $1";

#[derive(Serialize)]
struct Figure {
    value: Option<Plain>,
    source: &'static str,
    field: Option<&'static str>,
}

impl Figure {
    const MISSING: Self = Self { value: None, source: "missing", field: None };

    fn stored(value: Num, field: &'static str) -> Self {
        Self { value: Some(Plain(value)), source: "stored", field: Some(field) }
    }
}

#[derive(Serialize)]
struct Stage {
    qty: Figure,
    amount: Figure,
}

#[derive(Serialize)]
struct Stages<T> {
    submitted: T,
    assessed: T,
    certified: T,
}

const RATE: &str = "contract_line.unit_rate";

#[derive(Serialize)]
struct Line {
    id: String,
    label: String,
    unit: Option<String>,
    rate: Option<Plain>,
    rate_source: Option<&'static str>,
    stages: Stages<Stage>,
    cumulative_certified_qty: Plain,
    prior_cumulative: Option<Plain>,
    cumulative: Plain,
    cumulative_field: &'static str,
    /// A line with a finding is left to Python.
    findings: [(); 0],
}

impl Valued {
    /// Whether one of the three `valuation.*` checks would say something.
    fn has_finding(&self, note: &str) -> Result<bool, Stop> {
        let above = |a: Num, b: Num| Ok::<_, Stop>(a.compare(b)? == Ordering::Greater);
        let fell = match self.prior_cumulative {
            Some(prior) => py_strip(note).is_empty() && above(prior, self.cumulative)?,
            None => false,
        };
        Ok(fell
            || self.assessed_recorded && above(self.assessed_qty, self.submitted_qty)?
            || self.assessed_recorded && self.certified_recorded && above(self.certified_qty, self.assessed_qty)?)
    }

    /// A quantity that was recorded, and what it is worth at the rate of the schedule.
    fn stage(&self, recorded: bool, qty: Num, field: &'static str) -> Result<(Stage, Option<Num>), Stop> {
        if !recorded {
            return Ok((Stage { qty: Figure::MISSING, amount: Figure::MISSING }, None));
        }
        let worth = match self.rate.filter(|rate| rate.is_positive()) {
            Some(rate) => Some(qty.times(rate)?.round_even(2)?),
            None => None,
        };
        let amount = worth.map_or(Figure::MISSING, |worth| Figure {
            value: Some(Plain(worth)),
            source: "computed",
            field: Some(RATE),
        });
        Ok((Stage { qty: Figure::stored(qty, field), amount }, worth))
    }
}

fn label(line: &Valued) -> String {
    let named = [&line.code, &line.description].into_iter().flatten().filter(|part| !part.is_empty());
    let label = named.map(String::as_str).collect::<Vec<_>>().join(" ");
    if label.is_empty() { line.contract_line_id.clone() } else { label }
}

#[derive(sqlx::FromRow)]
struct Head {
    claim_number: Option<String>,
    status: String,
    currency: Option<String>,
    metadata: Stored<Value>,
}

const HEAD: &str = "\
    SELECT claim_number, status, currency, metadata::text AS metadata FROM oe_contracts_progress_claim WHERE id = $1";

#[derive(Serialize)]
struct Grid<'a> {
    source_kind: &'static str,
    source_id: &'a str,
    document_number: String,
    status: String,
    currency: String,
    note: &'a str,
    rows: Vec<Line>,
    totals: Stages<Option<Plain>>,
}

fn sum(total: &mut Option<Num>, value: Option<Num>) -> Result<(), Stop> {
    if let Some(value) = value {
        *total = Some(total.unwrap_or_default().plus(value)?);
    }
    Ok(())
}

async fn valuation_grid(ctx: Ctx, user: Principal) -> Outcome {
    let (id, _) = claimed(&ctx, &user).await?;
    let head: Head = found(&ctx, HEAD, id).await?;
    let note = match head.metadata.0.get("valuation_note") {
        Some(Value::String(note)) => note.clone(),
        Some(other) if truthy(other) => return Err(Stop::Forward("a note that is no text")),
        _ => String::new(),
    };
    grid(&ctx, id, head.claim_number, head.status, head.currency, &note).await
}

/// The valuation of a claim with its note, which the write of a note passes as it is about to store it.
pub(crate) async fn grid(
    ctx: &Ctx,
    id: &str,
    claim_number: Option<String>,
    status: String,
    currency: Option<String>,
    note: &str,
) -> Outcome {
    let mut rows = Vec::new();
    let mut totals = Stages { submitted: None, assessed: None, certified: None };
    for line in all::<Valued>(ctx, VALUED, id).await? {
        if line.has_finding(note)? {
            return Err(Stop::Forward("a valuation finding, which Python words"));
        }
        let (assessed, assessed_worth) = line.stage(line.assessed_recorded, line.assessed_qty, "assessed_qty")?;
        let (certified, certified_worth) = line.stage(line.certified_recorded, line.certified_qty, "certified_qty")?;
        sum(&mut totals.submitted, Some(line.submitted_value))?;
        sum(&mut totals.assessed, assessed_worth)?;
        sum(&mut totals.certified, certified_worth)?;
        let worth = if line.reduced { "submitted_value" } else { "period_completed_value" };
        let submitted = Stage {
            qty: Figure::stored(line.submitted_qty, "submitted_qty"),
            amount: Figure::stored(line.submitted_value, worth),
        };
        rows.push(Line {
            label: label(&line),
            id: line.id,
            unit: line.unit,
            rate: line.rate.map(Plain),
            rate_source: line.rate.map(|_| RATE),
            stages: Stages { submitted, assessed, certified },
            cumulative_certified_qty: Plain(line.prior_certified.unwrap_or_default().plus(line.certified_qty)?),
            prior_cumulative: line.prior_cumulative.map(Plain),
            cumulative: Plain(line.cumulative),
            cumulative_field: "cumulative_completed_value",
            findings: [],
        });
    }
    let Stages { submitted, assessed, certified } = totals;
    let shown = |total: Option<Num>| total.map(Plain);
    let totals = Stages { submitted: shown(submitted), assessed: shown(assessed), certified: shown(certified) };
    Reply::json(&Grid {
        source_kind: "progress_claim",
        source_id: id,
        document_number: claim_number.unwrap_or_default(),
        status,
        currency: currency.unwrap_or_default(),
        note,
        rows,
        totals,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shares_of_a_guaranteed_maximum() {
        let terms = Terms {
            target_cost: Num::new(1_000_000, 4),
            gmp_cap: Num::new(1_100_000, 4),
            owner_pct: Num::new(600_000, 4),
            contractor_pct: Num::new(400_000, 4),
            overrun_responsibility: "contractor".into(),
        };
        let texts = |actual: Num| {
            let Shares { savings, owner, contractor, overrun } = terms.share(actual).unwrap();
            [savings, owner, contractor, overrun].map(|share| share.to_string())
        };
        assert_eq!(texts(Num::new(90, 0)), ["10.0000", "6.0000", "4.0000", "0"]);
        assert_eq!(texts(Num::new(105, 0)), ["0", "0", "0", "0"]);
        assert_eq!(texts(Num::new(1125, 1)), ["0", "0", "0", "2.5000"]);
    }

    #[test]
    fn moments_and_countries() {
        assert_eq!(answered("2026-04-05T06:07:08.000009+00:00").unwrap(), "2026-04-05T06:07:08.000009Z");
        assert_eq!(answered("2026-04-05T06:07:08+00:00").unwrap(), "2026-04-05T06:07:08Z");
        for other in ["2026-04-05", "2026-04-05T06:07:08", "2026-04-05T06:07:08.5+00:00", "2026-04-05T06:07:08+02:00"] {
            assert!(answered(other).is_err(), "{other}");
        }
        let names = HashMap::from([("canada".to_owned(), "CA".to_owned())]);
        assert_eq!(country(&names, Some(" Canada ")).as_deref(), Some("CA"));
        assert_eq!(country(&names, Some("de")).as_deref(), Some("DE"));
        assert_eq!(country(&names, Some("Italia")), None);
    }
}
