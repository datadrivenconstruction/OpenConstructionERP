//! Whether a firm may be awarded work, its dashboard and questionnaire, and agreements that
//! look like a subcontract written a second time in the contracts register.

use std::collections::{BTreeMap, BTreeSet};

use http::StatusCode;
use oe_core::{
    Ctx, Money, Outcome, Principal, Refusal, Reply, Stop, ask,
    json::truthy,
    stored::{Id, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;
use time::{Date, Duration, OffsetDateTime};

const REQUIRED: [&str; 2] = ["insurance", "license"];
const BARRED: [&str; 2] = ["rejected", "suspended"];

#[derive(FromRow)]
struct Cert {
    cert_type: String,
    issue_date: Option<Date>,
    valid_until: Option<Date>,
    revoked: bool,
    is_mandatory: bool,
    /// The metadata of the certificate, which says where it came from.
    metadata: Option<Stored<Value>>,
}

impl Cert {
    /// A certificate a bidder sent in counts once somebody has verified it.
    fn counts(&self) -> Result<bool, Stop> {
        let Some(Stored(Value::Object(meta))) = &self.metadata else { return Ok(true) };
        if meta.get("source").and_then(Value::as_str) != Some("bid_portal") {
            return Ok(true);
        }
        match meta.get("review") {
            Some(Value::Object(review)) => Ok(review.get("verified_at").is_some_and(truthy)),
            Some(other) if truthy(other) => Err(Stop::Forward("a review of another shape")),
            _ => Ok(false),
        }
    }

    fn holds(&self, on: Date) -> bool {
        !self.revoked && self.valid_until.is_none_or(|until| until >= on)
    }
}

#[derive(FromRow)]
struct Firm {
    id: Id,
    legal_name: String,
    prequalification_status: String,
    rating_score: Money,
    is_blocked: bool,
    insurance_expiry_date: Option<Date>,
}

macro_rules! firm {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.legal_name, t.prequalification_status, t.rating_score, t.is_blocked, \
             t.insurance_expiry_date FROM oe_subcontractors_subcontractor t ",
            $rest
        )
    };
}

async fn certificates(ctx: &Ctx, firm: &str) -> Result<Vec<Cert>, Stop> {
    sqlx::query_as(
        "SELECT cert_type, issue_date, valid_until, revoked, is_mandatory, \
         NULLIF(metadata::text, 'null') AS metadata FROM oe_subcontractors_certificate \
         WHERE subcontractor_id = $1 ORDER BY valid_until ASC NULLS LAST, id",
    )
    .bind(firm)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)
}

#[derive(Serialize, Clone, PartialEq)]
struct Finding {
    document_type: &'static str,
    state: &'static str,
    source: &'static str,
    lapsed_on: Option<String>,
}

fn finding(document_type: &'static str, state: &'static str, lapsed_on: Option<Date>) -> Finding {
    Finding { document_type, state, source: "certificate", lapsed_on: lapsed_on.map(|day| day.to_string()) }
}

/// What the two required documents lack on the day.
fn missing(certs: &[Cert], on: Date) -> Result<Vec<Finding>, Stop> {
    let mut findings = Vec::new();
    for kind in REQUIRED {
        let mut held = Vec::new();
        for cert in certs.iter().filter(|cert| cert.cert_type == kind) {
            if cert.counts()? {
                held.push(cert);
            }
        }
        if held.is_empty() {
            findings.push(finding(kind, "missing", None));
        } else if !held.iter().any(|cert| cert.holds(on)) {
            let lapsed = held.iter().filter(|cert| !cert.revoked).filter_map(|cert| cert.valid_until).max();
            findings.push(finding(kind, if lapsed.is_some() { "expired" } else { "revoked" }, lapsed));
        }
    }
    Ok(findings)
}

struct Verdict {
    reasons: Vec<String>,
    details: Vec<Finding>,
    insurance_status: &'static str,
}

fn verdict(firm: &Firm, certs: &[Cert], on: Date) -> Result<Verdict, Stop> {
    let mut reasons = Vec::new();
    if firm.is_blocked {
        reasons.push("subcontractor_blocked".to_owned());
    }
    if BARRED.contains(&firm.prequalification_status.as_str()) {
        reasons.push(format!("prequalification_{}", firm.prequalification_status));
    }
    let mut details = missing(certs, on)?;
    // The expiry date on the firm itself counts while no insurance certificate is on file.
    if let Some(expiry) = firm.insurance_expiry_date.filter(|expiry| *expiry < on) {
        let mut on_file = false;
        for cert in certs.iter().filter(|cert| cert.cert_type == "insurance") {
            on_file = on_file || cert.counts()?;
        }
        if !on_file {
            let record = Finding { source: "subcontractor_record", ..finding("insurance", "expired", Some(expiry)) };
            for one in details.iter_mut().filter(|one| one.document_type == "insurance") {
                *one = record.clone();
            }
            if !details.contains(&record) {
                details.push(record);
            }
        }
    }
    for one in &details {
        let day = one.lapsed_on.as_deref().unwrap_or("None");
        match one.state {
            "revoked" => reasons.push(format!("revoked_required_certificate:{}", one.document_type)),
            "expired" if one.source == "subcontractor_record" => {
                reasons.push(format!("expired_insurance_on_record:{day}"));
            }
            "expired" => reasons.push(format!("expired_required_certificate:{}:{day}", one.document_type)),
            _ => {}
        }
    }
    Ok(Verdict { reasons, details, insurance_status: insurance_status(certs, on)? })
}

fn insurance_status(certs: &[Cert], on: Date) -> Result<&'static str, Stop> {
    let covered = |kind: &str| {
        certs.iter().any(|c| c.cert_type == kind && c.holds(on) && c.issue_date.is_none_or(|day| day <= on))
    };
    let lapsed = certs.iter().any(|c| {
        c.is_mandatory && !covered(&c.cert_type) && (c.revoked || c.valid_until.is_some_and(|until| until < on))
    });
    if lapsed {
        return Ok("non_compliant");
    }
    let (mut expiring, mut waiting) = (false, false);
    for cert in certs {
        if cert.counts()? {
            expiring =
                expiring || cert.revoked || cert.valid_until.is_some_and(|until| (until - on).whole_days() <= 30);
        } else {
            waiting = true;
        }
    }
    Ok(if expiring {
        "expiring"
    } else if waiting {
        "awaiting_review"
    } else {
        "compliant"
    })
}

fn today() -> Date {
    OffsetDateTime::now_utc().date()
}

/// Refuses a firm that may not be awarded work. Answers with what a payment waits for.
pub(crate) async fn may_bill(ctx: &Ctx, id: &str) -> Result<Vec<String>, Stop> {
    let firm: Option<Firm> =
        sqlx::query_as(firm!("WHERE t.id = $1")).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let firm = firm.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Subcontractor not found"))?;
    let (certs, on) = (certificates(ctx, id).await?, today());
    let verdict = verdict(&firm, &certs, on)?;
    if let Some(code) = verdict.reasons.first() {
        let message = "This subcontractor is not approved for award. Clear the block, complete prequalification, or \
                       renew the expired compliance documents named below before activating the agreement.";
        let detail = json!({"code": code, "message": message, "reasons": verdict.reasons, "details": verdict.details});
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let lacking = missing(&certs, on)?;
    let said = |one: &Finding| match one.state {
        "missing" => format!("missing_required_certificate:{}", one.document_type),
        _ => format!("expired_or_revoked_certificate:{}", one.document_type),
    };
    Ok(lacking.iter().map(said).collect())
}

pub(crate) async fn award_eligibility(ctx: Ctx, _: Principal) -> Outcome {
    let id = ctx.id("sub_id")?;
    let firm: Firm = sqlx::query_as(firm!("WHERE t.id = $1"))
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?
        .ok_or(Stop::Forward("no such firm"))?;
    let verdict = verdict(&firm, &certificates(&ctx, id).await?, today())?;
    Reply::json(&json!({
        "subcontractor_id": id,
        "awardable": verdict.reasons.is_empty(),
        "reasons": verdict.reasons,
        "details": verdict.details,
        "insurance_status": verdict.insurance_status,
    }))
}

pub(crate) async fn vendor_eligibility(ctx: Ctx, _: Principal) -> Outcome {
    let contact = ctx.id("contact_id")?;
    let firm: Option<Firm> =
        sqlx::query_as(firm!("WHERE t.contact_id = $1 AND t.is_active ORDER BY t.created_at DESC, t.id LIMIT 1"))
            .bind(contact)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let Some(firm) = firm else {
        return Reply::json(&json!({
            "contact_id": contact,
            "known": false,
            "subcontractor_id": null,
            "legal_name": null,
            "awardable": true,
            "prequalification_status": null,
            "is_blocked": false,
            "rating_score": null,
            "reasons": [],
            "details": [],
            "insurance_status": null,
        }));
    };
    let verdict = verdict(&firm, &certificates(&ctx, &firm.id.0).await?, today())?;
    Reply::json(&json!({
        "contact_id": contact,
        "known": true,
        "subcontractor_id": firm.id.0,
        "legal_name": firm.legal_name,
        "awardable": verdict.reasons.is_empty(),
        "prequalification_status": firm.prequalification_status,
        "is_blocked": firm.is_blocked,
        "rating_score": firm.rating_score,
        "reasons": verdict.reasons,
        "details": verdict.details,
        "insurance_status": verdict.insurance_status,
    }))
}

#[derive(FromRow)]
struct Held {
    currency: String,
    accrued: Money,
    released: Money,
}

#[derive(Serialize)]
struct Bucket {
    currency: String,
    amount: Money,
}

#[derive(Serialize)]
struct Dashboard {
    subcontractor_id: Id,
    legal_name: String,
    prequalification_status: String,
    rating_score: Money,
    active_agreements: i64,
    open_payment_applications: i64,
    pending_retention: Money,
    pending_retention_by_currency: Vec<Bucket>,
    mixed_currency: bool,
    expired_certificates: usize,
    expiring_soon_certificates: usize,
    blocked: bool,
    block_reasons: Vec<String>,
}

/// The agreements of the firm on the projects the caller can open.
macro_rules! open_agreements {
    () => {
        concat!(
            "SELECT a.id FROM oe_subcontractors_agreement a WHERE a.subcontractor_id = $1 AND ($3 OR ",
            crate::visible!("a.project_id"),
            ")"
        )
    };
}

pub(crate) async fn dashboard(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("sub_id")?;
    let firm: Firm = sqlx::query_as(firm!("WHERE t.id = $1"))
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?
        .ok_or(Stop::Forward("no such firm"))?;
    let (active, open): (i64, i64) = sqlx::query_as(concat!(
        "WITH mine AS (",
        open_agreements!(),
        ") SELECT (SELECT count(*) FROM oe_subcontractors_agreement g JOIN mine USING (id) \
                    WHERE g.status = 'active'), \
                  (SELECT count(*) FROM oe_subcontractors_payment_application p JOIN mine ON mine.id = p.agreement_id \
                    WHERE p.status IN ('submitted', 'foreman_approved', 'finance_approved'))"
    ))
    .bind(id)
    .bind(&user.id)
    .bind(user.is_admin())
    .fetch_one(&ctx.pool)
    .await?;
    let held: Vec<Held> = sqlx::query_as(concat!(
        "SELECT COALESCE(g.currency, '') AS currency, sum(r.accrued_amount) AS accrued, \
         sum(r.released_amount) AS released FROM oe_subcontractors_retention_ledger r \
         JOIN oe_subcontractors_agreement g ON g.id = r.agreement_id \
         WHERE r.agreement_id IN (",
        open_agreements!(),
        ") GROUP BY g.currency"
    ))
    .bind(id)
    .bind(&user.id)
    .bind(user.is_admin())
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut total = Money(0.into());
    let mut buckets: BTreeMap<String, Money> = BTreeMap::new();
    for row in held {
        let balance = row.accrued.0 - row.released.0;
        total.0 += balance;
        buckets.entry(row.currency).or_insert(Money(0.into())).0 += balance;
    }
    let certs = certificates(&ctx, id).await?;
    let today = today();
    let soon = today + Duration::days(60);
    let block: Vec<String> = missing(&certs, today)?
        .iter()
        .map(|one| {
            let what = if one.state == "missing" { "missing_required" } else { "expired_or_revoked" };
            format!("{what}_certificate:{}", one.document_type)
        })
        .collect();
    Reply::json(&Dashboard {
        subcontractor_id: firm.id,
        legal_name: firm.legal_name,
        prequalification_status: firm.prequalification_status,
        rating_score: firm.rating_score,
        active_agreements: active,
        open_payment_applications: open,
        pending_retention: total,
        mixed_currency: buckets.len() > 1,
        pending_retention_by_currency: buckets
            .into_iter()
            .map(|(currency, amount)| Bucket { currency, amount })
            .collect(),
        expired_certificates: certs.iter().filter(|c| c.valid_until.is_some_and(|until| until < today)).count(),
        expiring_soon_certificates: certs
            .iter()
            .filter(|c| !c.revoked && c.valid_until.is_some_and(|until| today <= until && until <= soon))
            .count(),
        blocked: !block.is_empty(),
        block_reasons: block,
    })
}

/// The questions of the prequalification form, with the answer that passes.
const QUESTIONS: [(&str, bool); 8] = [
    ("license_current", true),
    ("wcb_coverage", true),
    ("insurance_current", true),
    ("safety_program", true),
    ("references_available", true),
    ("financial_statements", true),
    ("has_open_incidents", false),
    ("has_unpaid_liens", false),
];

fn yes_no(value: &Value) -> Option<bool> {
    match value {
        Value::Bool(answer) => Some(*answer),
        Value::String(text) => match py_strip(text).to_lowercase().as_str() {
            "yes" | "true" | "y" | "1" | "ok" | "pass" | "passed" | "compliant" => Some(true),
            "no" | "false" | "n" | "0" | "fail" | "failed" | "non-compliant" | "noncompliant" => Some(false),
            _ => None,
        },
        _ => None,
    }
}

/// Python rounds a half to the even number.
#[allow(clippy::cast_precision_loss, clippy::cast_possible_truncation)]
fn percent(part: usize, whole: usize) -> i64 {
    (part as f64 / whole as f64 * 100.0).round_ties_even() as i64
}

fn score(answers: &serde_json::Map<String, Value>) -> i64 {
    if QUESTIONS.iter().any(|(key, _)| answers.contains_key(*key)) {
        let right =
            QUESTIONS.iter().filter(|(key, expected)| answers.get(*key).and_then(yes_no) == Some(*expected)).count();
        return percent(right, QUESTIONS.len());
    }
    let given: Vec<bool> = answers.values().filter_map(yes_no).collect();
    if given.is_empty() { 0 } else { percent(given.iter().filter(|yes| **yes).count(), given.len()) }
}

#[derive(Serialize, FromRow)]
struct Prequal {
    subcontractor_id: Id,
    prequalification_status: String,
    prequal_score: Option<i32>,
    prequal_questionnaire: Option<Stored<Value>>,
    prequal_completed_at: Option<String>,
    is_blocked: bool,
    blocked_reason: Option<String>,
    #[sqlx(skip)]
    missing_required: Vec<&'static str>,
    #[sqlx(skip)]
    computed_score: Option<i64>,
    #[sqlx(skip)]
    approval_threshold: i32,
}

pub(crate) async fn prequal(ctx: Ctx, _: Principal) -> Outcome {
    let mut row: Prequal = sqlx::query_as(concat!(
        "SELECT t.id AS subcontractor_id, t.prequalification_status, t.prequal_score, \
         NULLIF(t.prequal_questionnaire::text, 'null') AS prequal_questionnaire, ",
        oe_core::moment!("t.prequal_completed_at"),
        " AS prequal_completed_at, t.is_blocked, t.blocked_reason \
         FROM oe_subcontractors_subcontractor t WHERE t.id = $1"
    ))
    .bind(ctx.id("sub_id")?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?
    .ok_or(Stop::Forward("no such firm"))?;
    match row.prequal_questionnaire.as_ref().map(|stored| &stored.0) {
        None => {}
        Some(Value::Object(answers)) if !answers.is_empty() => {
            row.missing_required = QUESTIONS
                .iter()
                .filter(|(key, _)| answers.get(*key).and_then(yes_no).is_none())
                .map(|(key, _)| *key)
                .collect();
            row.computed_score = Some(score(answers));
        }
        Some(Value::Object(_)) => {}
        Some(_) => return Err(Stop::Forward("a questionnaire of another shape")),
    }
    row.approval_threshold = 70;
    Reply::json(&row)
}

/// Words of a legal form, which do not tell one company from another.
const LEGAL_FORMS: [&str; 33] = [
    "ab",
    "ag",
    "as",
    "bv",
    "co",
    "company",
    "corp",
    "corporation",
    "doo",
    "dd",
    "eood",
    "gmbh",
    "inc",
    "kft",
    "kg",
    "llc",
    "llp",
    "ltd",
    "limited",
    "nv",
    "oy",
    "oo",
    "ooo",
    "plc",
    "pty",
    "sa",
    "sarl",
    "sas",
    "spa",
    "sp",
    "srl",
    "sro",
    "zoo",
];

/// A company name cut down to what identifies it. Scripts whose letters Python reads
/// differently are left to Python.
fn company(name: &str) -> Result<String, Stop> {
    let plain = |c: char| {
        c.is_ascii()
            || !c.is_alphanumeric()
            || matches!(c, '\u{aa}'..='\u{24f}' | '\u{386}'..='\u{3ff}' | '\u{400}'..='\u{481}'
                | '\u{48a}'..='\u{52f}' | '\u{3041}'..='\u{3096}' | '\u{30a1}'..='\u{30fa}'
                | '\u{4e00}'..='\u{9fff}')
    };
    if name.contains(['\u{b5}', '\u{17f}']) || !name.chars().all(plain) {
        return Err(Stop::Forward("a name whose letters Python reads"));
    }
    let folded = name.to_lowercase().replace('ß', "ss").replace('ς', "σ");
    let cleaned: String =
        folded.chars().filter(|c| *c != '.').map(|c| if c.is_alphanumeric() { c } else { ' ' }).collect();
    let words: Vec<&str> = cleaned.split_whitespace().filter(|word| !LEGAL_FORMS.contains(word)).collect();
    Ok(words.join(" "))
}

/// The ids and names one counterparty goes by.
#[derive(Default)]
struct Party {
    ids: BTreeSet<String>,
    names: BTreeSet<String>,
}

impl Party {
    fn name(&mut self, name: &str) -> Result<(), Stop> {
        let name = company(name)?;
        if !name.is_empty() {
            self.names.insert(name);
        }
        Ok(())
    }

    /// The firm of this id, else the contact of this id.
    async fn add(&mut self, ctx: &Ctx, raw: &str) -> Result<(), Stop> {
        let Some(mut wanted) = uuid(raw) else { return Ok(()) };
        self.ids.insert(wanted.clone());
        let firm: Option<(Option<String>, Option<String>, Option<String>)> = sqlx::query_as(
            "SELECT legal_name::text, trade_name::text, contact_id::text FROM oe_subcontractors_subcontractor \
             WHERE id = $1",
        )
        .bind(&wanted)
        .fetch_optional(&ctx.pool)
        .await?;
        if let Some((legal, trade, contact)) = firm {
            for name in [legal, trade].into_iter().flatten() {
                self.name(&name)?;
            }
            if let Some(contact) = contact.filter(|contact| !contact.is_empty()) {
                self.ids.insert(contact.clone());
                wanted = contact;
            }
        }
        let contact: Option<(Option<String>, Option<String>)> =
            sqlx::query_as("SELECT company_name::text, legal_name::text FROM oe_contacts_contact WHERE id = $1")
                .bind(&wanted)
                .fetch_optional(&ctx.pool)
                .await?;
        if let Some((company_name, legal)) = contact {
            for name in [company_name, legal].into_iter().flatten() {
                self.name(&name)?;
            }
        }
        Ok(())
    }
}

/// What Python's `uuid.UUID` takes, written the way it writes it.
fn uuid(raw: &str) -> Option<String> {
    let text = raw.replace("urn:", "").replace("uuid:", "");
    let hex: String = text.trim_matches(['{', '}']).chars().filter(|c| *c != '-').collect();
    if hex.len() != 32 || !hex.chars().all(|c| c.is_ascii_hexdigit()) {
        return None;
    }
    let hex = hex.to_ascii_lowercase();
    Some(format!("{}-{}-{}-{}-{}", &hex[..8], &hex[8..12], &hex[12..16], &hex[16..20], &hex[20..]))
}

#[derive(FromRow)]
struct Agreement {
    id: String,
    firm: String,
    title: String,
    status: String,
    currency: String,
    total_value: Money,
    contract_id: Option<String>,
    dismissed: Option<Stored<Value>>,
}

#[derive(FromRow)]
struct Contract {
    id: String,
    code: String,
    title: String,
    status: String,
    currency: String,
    total_value: Money,
    counterparty_id: Option<String>,
    contact: Option<Stored<Value>>,
    name: Option<Stored<Value>>,
}

#[derive(Serialize)]
pub(crate) struct Twin {
    pub agreement_id: String,
    agreement_title: String,
    contract_id: String,
    pub contract_code: String,
    pub contract_title: String,
    currency: String,
    agreement_value: Money,
    contract_value: Money,
    matched_on: &'static str,
    value_close: bool,
}

fn ended(status: &str) -> bool {
    matches!(status, "terminated" | "cancelled" | "canceled" | "void")
}

/// Text Python reads from metadata, where a value that says nothing is passed over.
fn said(value: Option<&Stored<Value>>) -> Result<Option<&str>, Stop> {
    match value.map(|stored| &stored.0) {
        Some(Value::String(text)) if !text.is_empty() => Ok(Some(text)),
        Some(other) if truthy(other) => Err(Stop::Forward("metadata of another shape")),
        _ => Ok(None),
    }
}

pub(crate) async fn unlinked_twins(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?.ok_or(Stop::Forward("a project is required"))?;
    crate::of_project(&ctx, &user, project).await?;
    let items = twins(&ctx, project).await?;
    Reply::json(&json!({ "items": items, "total": items.len() }))
}

// Both lists come in the order the database gives them, as in Python.
pub(crate) async fn twins(ctx: &Ctx, project: &str) -> Result<Vec<Twin>, Stop> {
    let agreements: Vec<Agreement> = sqlx::query_as(
        "SELECT id::text, subcontractor_id::text AS firm, title, status, currency, total_value, \
         contract_id::text AS contract_id, (metadata::jsonb -> 'unlinked_twin_dismissed')::text AS dismissed \
         FROM oe_subcontractors_agreement WHERE project_id = $1",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let contracts: Vec<Contract> = sqlx::query_as(
        "SELECT id::text, code, title, status, currency, total_value, counterparty_id::text AS counterparty_id, \
         (metadata::jsonb -> 'counterparty_contact_id')::text AS contact, \
         (metadata::jsonb -> 'counterparty_name')::text AS name \
         FROM oe_contracts_contract WHERE project_id = $1 AND counterparty_type = 'subcontractor'",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let claimed: BTreeSet<&str> = agreements.iter().filter_map(|a| a.contract_id.as_deref()).collect();
    let mut open = Vec::new();
    for contract in &contracts {
        if claimed.contains(contract.id.as_str()) || ended(&contract.status) {
            continue;
        }
        let mut party = Party::default();
        for raw in [contract.counterparty_id.as_deref(), said(contract.contact.as_ref())?].into_iter().flatten() {
            party.add(ctx, raw).await?;
        }
        if let Some(name) = said(contract.name.as_ref())? {
            party.name(name)?;
        }
        open.push((contract, party));
    }
    let mut items = Vec::new();
    for agreement in &agreements {
        let currency = py_strip(&agreement.currency).to_uppercase();
        if agreement.contract_id.is_some() || ended(&agreement.status) || currency.is_empty() {
            continue;
        }
        let dismissed: Vec<&str> = match agreement.dismissed.as_ref().map(|stored| &stored.0) {
            Some(Value::Array(list)) => list.iter().filter_map(Value::as_str).collect(),
            Some(other) if truthy(other) => return Err(Stop::Forward("dismissals of another shape")),
            _ => Vec::new(),
        };
        let mut mine = Party::default();
        mine.add(ctx, &agreement.firm).await?;
        for (contract, theirs) in &open {
            if dismissed.contains(&contract.id.as_str()) || py_strip(&contract.currency).to_uppercase() != currency {
                continue;
            }
            let by_id = !mine.ids.is_disjoint(&theirs.ids);
            if !by_id && mine.names.is_disjoint(&theirs.names) {
                continue;
            }
            let (left, right) = (agreement.total_value.0, contract.total_value.0);
            let zero = Money(0.into()).0;
            items.push(Twin {
                agreement_id: agreement.id.clone(),
                agreement_title: agreement.title.clone(),
                contract_id: contract.id.clone(),
                contract_code: contract.code.clone(),
                contract_title: contract.title.clone(),
                currency: currency.clone(),
                agreement_value: agreement.total_value,
                contract_value: contract.total_value,
                matched_on: if by_id { "counterparty" } else { "name" },
                value_close: left > zero
                    && right > zero
                    && (left - right).abs() <= left.max(right) / Money(100.into()).0,
            });
        }
    }
    Ok(items)
}
