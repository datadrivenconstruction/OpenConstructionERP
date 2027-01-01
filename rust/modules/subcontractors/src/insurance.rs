//! Insurance of the firms: one firm, one pay application, every firm of a project
//! (`InsuranceComplianceService`). Python words its findings in English for every reader.
//!
//! Python reads the certificates in no order. They come here as they lie in the table, which is what
//! it gets.

use std::collections::{BTreeMap, BTreeSet, HashMap};

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, Texts,
    json::truthy,
    moment,
    stored::{Id, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;
use time::OffsetDateTime;

use crate::{of_payment, records::day, written};

const TEXTS: &str = "modules/subcontractors/messages";
const RULES: &str = "subcontractor_insurance";

pub(crate) fn routes(module: Module) -> Module {
    let permission = Some("subcontractors.read");
    module
        .get(
            "subcontractor_insurance_status",
            "/api/v1/subcontractors/subcontractors/{subcontractor_id}/insurance-status",
            Access::NoProject { permission, reason: "a firm belongs to no project" },
            State::On,
            status,
        )
        .get(
            "payment_insurance_check",
            "/api/v1/subcontractors/payment-applications/{payment_id}/insurance-check",
            Access::NoProject { permission, reason: "the handler checks the project of the subcontract" },
            State::On,
            payment_check,
        )
        .get(
            "project_insurance_dashboard",
            "/api/v1/subcontractors/insurance/project/{project_id}",
            Access::Project { permission, rule: Rule::Shared },
            State::On,
            dashboard,
        )
}

/// A certificate as the answers show it.
#[derive(Debug, Clone, Serialize, FromRow)]
struct Cert {
    id: String,
    subcontractor_id: String,
    cert_type: String,
    is_mandatory: bool,
    valid_until: Option<String>,
    issue_date: Option<String>,
    revoked: bool,
    policy_number: Option<String>,
    coverage_amount: Option<String>,
    coverage_currency: Option<String>,
    issued_by: Option<String>,
    #[sqlx(skip)]
    bucket: String,
    days_to_expiry: Option<i32>,
    #[serde(skip)]
    metadata: Option<Stored<Value>>,
}

/// `alert_bucket`
fn bucket(revoked: bool, days: Option<i32>) -> &'static str {
    match days {
        _ if revoked => "revoked",
        None => "valid",
        Some(..0) => "expired",
        Some(0) => "due_0",
        Some(..=14) => "due_14",
        Some(..=30) => "due_30",
        Some(_) => "valid",
    }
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

    /// Both days are written year first, so their texts compare as days do.
    fn live(&self, on: &str) -> bool {
        !self.revoked
            && self.days_to_expiry.is_none_or(|days| days >= 0)
            && self.issue_date.as_deref().is_none_or(|issued| issued <= on)
    }
}

async fn certificates(ctx: &Ctx, firms: &[&str], on: &str) -> Result<HashMap<String, Vec<Cert>>, Stop> {
    let rows: Vec<Cert> = sqlx::query_as(concat!(
        "SELECT t.id::text AS id, t.subcontractor_id::text AS subcontractor_id, t.cert_type, t.is_mandatory, ",
        day!("t.valid_until"),
        " AS valid_until, ",
        day!("t.issue_date"),
        " AS issue_date, t.revoked, t.policy_number, t.coverage_amount::text AS coverage_amount, \
         t.coverage_currency, t.issued_by, t.valid_until - $2::text::date AS days_to_expiry, \
         NULLIF(t.metadata::text, 'null') AS metadata \
         FROM oe_subcontractors_certificate t WHERE t.subcontractor_id = ANY($1) ORDER BY t.ctid"
    ))
    .bind(firms)
    .bind(on)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut found: HashMap<String, Vec<Cert>> = HashMap::new();
    for mut row in rows {
        row.bucket = bucket(row.revoked, row.days_to_expiry).to_owned();
        found.entry(row.subcontractor_id.clone()).or_default().push(row);
    }
    Ok(found)
}

#[derive(Debug, Serialize)]
struct Finding {
    rule_id: &'static str,
    severity: &'static str,
    message: String,
    element_ref: String,
}

/// `check_mandatory_valid`: of each mandatory type nobody holds now, the certificate that ends last.
fn lapsed<'a>(certs: &'a [Cert], on: &str) -> Vec<&'a Cert> {
    let live: BTreeSet<&str> = certs.iter().filter(|cert| cert.live(on)).map(|cert| cert.cert_type.as_str()).collect();
    let mut worst: BTreeMap<&str, &Cert> = BTreeMap::new();
    for cert in certs.iter().filter(|cert| cert.is_mandatory && !live.contains(cert.cert_type.as_str())) {
        let kept = worst.entry(&cert.cert_type).or_insert(cert);
        if cert.valid_until.as_deref().unwrap_or("") > kept.valid_until.as_deref().unwrap_or("") {
            *kept = cert;
        }
    }
    worst.into_values().collect()
}

/// `lapsed_mandatory_reasons`. One that has neither ended nor been revoked names no reason.
fn reasons(certs: &[Cert], on: &str) -> Vec<String> {
    let live: BTreeSet<&str> = certs.iter().filter(|cert| cert.live(on)).map(|cert| cert.cert_type.as_str()).collect();
    let mut found = BTreeSet::new();
    for cert in certs.iter().filter(|cert| cert.is_mandatory && !live.contains(cert.cert_type.as_str())) {
        let kind = &cert.cert_type;
        if cert.revoked {
            found.insert(format!("revoked_mandatory_certificate:{kind}"));
        } else if let Some(until) = cert.valid_until.as_ref().filter(|_| cert.days_to_expiry < Some(0)) {
            found.insert(format!("expired_mandatory_certificate:{kind}:{until}"));
        }
    }
    found.into_iter().collect()
}

fn findings(texts: &Texts, certs: &[Cert], on: &str) -> Result<Vec<Finding>, Stop> {
    let mut found = Vec::new();
    let mut tell = |rule_id: &'static str, severity, cert: &Cert, values: &[(&str, &str)]| -> Result<(), Stop> {
        let kind = format!("{RULES}.cert_types.{}", cert.cert_type);
        let document = if texts.has(&kind)? { texts.say(&kind, &[])? } else { cert.cert_type.clone() };
        let mut told = vec![("document", document.as_str())];
        told.extend_from_slice(values);
        let message = texts.say(&format!("{rule_id}.fail"), &told)?;
        found.push(Finding { rule_id, severity, message, element_ref: cert.id.clone() });
        Ok(())
    };
    for cert in lapsed(certs, on) {
        let date = cert.valid_until.as_deref().unwrap_or("-");
        tell("subcontractor_insurance.mandatory_certificate_valid", "error", cert, &[("date", date)])?;
    }
    for cert in certs.iter().filter(|cert| !cert.revoked) {
        if let (Some(until), Some(days @ 0..=30)) = (&cert.valid_until, cert.days_to_expiry) {
            let days = days.to_string();
            let values = [("date", until.as_str()), ("days", days.as_str())];
            tell("subcontractor_insurance.certificate_expiring", "warning", cert, &values)?;
        }
    }
    for cert in certs.iter().filter(|cert| cert.is_mandatory) {
        if cert.policy_number.as_deref().unwrap_or("").is_empty() || cert.coverage_amount.is_none() {
            tell("subcontractor_insurance.policy_details_recorded", "warning", cert, &[])?;
        }
    }
    Ok(found)
}

/// `overall_status`
fn overall(certs: &[Cert], blocked: bool) -> Result<&'static str, Stop> {
    let mut waiting = false;
    let mut due = false;
    for cert in certs {
        if cert.counts()? {
            due |= cert.bucket != "valid";
        } else {
            waiting = true;
        }
    }
    Ok(match (blocked, due, waiting) {
        (true, ..) => "non_compliant",
        (_, true, _) => "expiring",
        (_, _, true) => "awaiting_review",
        _ => "compliant",
    })
}

fn today() -> String {
    written(OffsetDateTime::now_utc().date())
}

#[derive(Serialize)]
struct Status {
    subcontractor_id: Id,
    as_of: String,
    status: &'static str,
    payment_blocked: bool,
    reasons: Vec<String>,
    certificates: Vec<Cert>,
    findings: Vec<Finding>,
}

/// A firm that is not on file holds no certificate and lacks none.
async fn status(ctx: Ctx, _: Principal) -> Outcome {
    ctx.state.runs_as_shipped(RULES)?;
    let (firm, on) = (ctx.id("subcontractor_id")?, today());
    let certs = certificates(&ctx, &[firm], &on).await?.remove(firm).unwrap_or_default();
    let blocked = !lapsed(&certs, &on).is_empty();
    Reply::json(&Status {
        subcontractor_id: Id(firm.to_owned()),
        status: overall(&certs, blocked)?,
        payment_blocked: blocked,
        reasons: if blocked { reasons(&certs, &on) } else { Vec::new() },
        findings: findings(&ctx.texts_in(TEXTS, "en")?, &certs, &on)?,
        as_of: on,
        certificates: certs,
    })
}

/// A manager's decision to pay in spite of a lapse.
#[derive(Debug, Serialize, FromRow)]
struct Override {
    id: Id,
    reason: String,
    covered_reasons: Stored<Vec<String>>,
    overridden_by: Option<String>,
    overridden_at: String,
    #[serde(skip)]
    payment: String,
}

impl Override {
    fn covers(&self, reasons: &[String]) -> bool {
        !reasons.is_empty() && reasons.iter().all(|reason| self.covered_reasons.0.contains(reason))
    }
}

async fn overrides(ctx: &Ctx, payments: &[&str]) -> Result<HashMap<String, Override>, Stop> {
    let rows: Vec<Override> = sqlx::query_as(concat!(
        "SELECT DISTINCT ON (t.payment_application_id) t.id, t.reason, \
         COALESCE(NULLIF(t.covered_reasons::text, 'null'), '[]') AS covered_reasons, \
         t.overridden_by::text AS overridden_by, ",
        moment!("t.overridden_at"),
        " AS overridden_at, t.payment_application_id::text AS payment \
         FROM oe_subcontractors_payment_compliance_override t WHERE t.payment_application_id = ANY($1) \
         ORDER BY t.payment_application_id, t.overridden_at DESC"
    ))
    .bind(payments)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Ok(rows.into_iter().map(|row| (row.payment.clone(), row)).collect())
}

#[derive(Serialize)]
struct PaymentStatus {
    payment_application_id: Id,
    subcontractor_id: Id,
    blocked: bool,
    reasons: Vec<String>,
    overridden: bool,
    r#override: Option<Override>,
    certificates: Vec<Cert>,
}

async fn payment_check(ctx: Ctx, user: Principal) -> Outcome {
    let payment = ctx.id("payment_id")?;
    let agreement = of_payment(&ctx, &user, payment).await?.ok_or(Stop::Forward("no such pay application"))?;
    ctx.state.runs_as_shipped(RULES)?;
    let firm: Option<Id> = sqlx::query_scalar("SELECT subcontractor_id FROM oe_subcontractors_agreement WHERE id = $1")
        .bind(agreement)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let (firm, on) = (firm.ok_or(Stop::Forward("no such agreement"))?, today());
    let certs = certificates(&ctx, &[&firm.0], &on).await?.remove(&firm.0).unwrap_or_default();
    let reasons = reasons(&certs, &on);
    let found = overrides(&ctx, &[payment]).await?.remove(payment);
    let overridden = found.as_ref().is_some_and(|found| found.covers(&reasons));
    Reply::json(&PaymentStatus {
        payment_application_id: Id(payment.to_owned()),
        subcontractor_id: firm,
        blocked: !reasons.is_empty() && !overridden,
        reasons,
        overridden,
        r#override: found,
        certificates: certs,
    })
}

#[derive(Serialize)]
struct FirmRow {
    subcontractor_id: Id,
    name: String,
    status: &'static str,
    payment_blocked: bool,
    reasons: Vec<String>,
    certificates: Vec<Cert>,
}

#[derive(Serialize)]
struct Gated {
    payment_application_id: Id,
    application_number: String,
    subcontractor_id: Id,
    status: String,
    net_amount: String,
    currency: String,
    blocked: bool,
    overridden: bool,
    reasons: Vec<String>,
    r#override: Option<Override>,
}

#[derive(FromRow)]
struct Waiting {
    id: Id,
    application_number: String,
    subcontractor_id: Id,
    status: String,
    net_amount: String,
    currency: String,
}

#[derive(Default, Serialize)]
struct Counts {
    compliant: usize,
    expiring: usize,
    awaiting_review: usize,
    non_compliant: usize,
}

#[derive(Default, Serialize)]
struct Buckets {
    valid: usize,
    due_30: usize,
    due_14: usize,
    due_0: usize,
    expired: usize,
    revoked: usize,
}

#[derive(Serialize)]
struct Dashboard {
    project_id: Id,
    as_of: String,
    counts: Counts,
    certificate_buckets: Buckets,
    subcontractors: Vec<FirmRow>,
    gated_payments: Vec<Gated>,
}

async fn dashboard(ctx: Ctx, _: Principal) -> Outcome {
    ctx.state.runs_as_shipped(RULES)?;
    let (project, on) = (ctx.project()?, today());
    let firms: Vec<(String, String)> = sqlx::query_as(
        "SELECT s.id::text, COALESCE(NULLIF(s.trade_name, ''), s.legal_name) \
           FROM oe_subcontractors_subcontractor s WHERE s.id IN \
                (SELECT a.subcontractor_id FROM oe_subcontractors_agreement a WHERE a.project_id = $1) \
          ORDER BY s.id::text COLLATE \"C\"",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let ids: Vec<&str> = firms.iter().map(|(id, _)| id.as_str()).collect();
    let mut certs = certificates(&ctx, &ids, &on).await?;
    let (mut counts, mut buckets, mut rows) = (Counts::default(), Buckets::default(), Vec::new());
    let mut why: HashMap<String, Vec<String>> = HashMap::new();
    for (id, name) in firms {
        let certs = certs.remove(&id).unwrap_or_default();
        let blocked = !lapsed(&certs, &on).is_empty();
        let status = overall(&certs, blocked)?;
        *match status {
            "compliant" => &mut counts.compliant,
            "expiring" => &mut counts.expiring,
            "awaiting_review" => &mut counts.awaiting_review,
            _ => &mut counts.non_compliant,
        } += 1;
        for cert in &certs {
            *match cert.bucket.as_str() {
                "valid" => &mut buckets.valid,
                "due_30" => &mut buckets.due_30,
                "due_14" => &mut buckets.due_14,
                "due_0" => &mut buckets.due_0,
                "expired" => &mut buckets.expired,
                _ => &mut buckets.revoked,
            } += 1;
        }
        let reasons = reasons(&certs, &on);
        why.insert(id.clone(), reasons.clone());
        rows.push(FirmRow {
            subcontractor_id: Id(id),
            name,
            status,
            payment_blocked: blocked,
            reasons,
            certificates: certs,
        });
    }
    let waiting: Vec<Waiting> = sqlx::query_as(
        "SELECT p.id, p.application_number, a.subcontractor_id, p.status, p.net_amount::text AS net_amount, p.currency \
           FROM oe_subcontractors_payment_application p JOIN oe_subcontractors_agreement a ON a.id = p.agreement_id \
          WHERE a.project_id = $1 AND p.status IN ('submitted', 'foreman_approved', 'finance_approved') ORDER BY p.ctid",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let ids: Vec<&str> = waiting.iter().map(|payment| payment.id.0.as_str()).collect();
    let mut overrides = overrides(&ctx, &ids).await?;
    let mut gated = Vec::new();
    for payment in waiting {
        let Some(reasons) = why.get(&payment.subcontractor_id.0).filter(|reasons| !reasons.is_empty()) else {
            continue;
        };
        let found = overrides.remove(&payment.id.0);
        let overridden = found.as_ref().is_some_and(|found| found.covers(reasons));
        gated.push(Gated {
            payment_application_id: payment.id,
            application_number: payment.application_number,
            subcontractor_id: payment.subcontractor_id,
            status: payment.status,
            net_amount: payment.net_amount,
            currency: payment.currency,
            blocked: !overridden,
            overridden,
            reasons: reasons.clone(),
            r#override: found,
        });
    }
    Reply::json(&Dashboard {
        project_id: Id(project.to_owned()),
        as_of: on,
        counts,
        certificate_buckets: buckets,
        subcontractors: rows,
        gated_payments: gated,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn cert(kind: &str, until: Option<(&str, i32)>, revoked: bool) -> Cert {
        let days = until.map(|(_, days)| days);
        Cert {
            id: kind.to_owned(),
            subcontractor_id: String::new(),
            cert_type: kind.to_owned(),
            is_mandatory: true,
            valid_until: until.map(|(day, _)| day.to_owned()),
            issue_date: None,
            revoked,
            policy_number: None,
            coverage_amount: None,
            coverage_currency: None,
            issued_by: None,
            bucket: bucket(revoked, days).to_owned(),
            days_to_expiry: days,
            metadata: None,
        }
    }

    #[test]
    fn days_before_the_end() {
        let days = [None, Some(-1), Some(0), Some(1), Some(14), Some(15), Some(30), Some(31)];
        let buckets = ["valid", "expired", "due_0", "due_14", "due_14", "due_30", "due_30", "valid"];
        assert_eq!(days.map(|days| bucket(false, days)), buckets);
        assert_eq!(bucket(true, None), "revoked");
    }

    #[test]
    fn a_renewal_clears_a_lapse() {
        let on = "2026-06-10";
        let mut certs = vec![cert("a", Some(("2026-06-01", -9)), false), cert("b", None, true)];
        assert_eq!(
            reasons(&certs, on),
            ["expired_mandatory_certificate:a:2026-06-01", "revoked_mandatory_certificate:b"]
        );
        certs.push(cert("a", Some(("2026-07-10", 30)), false));
        assert_eq!(reasons(&certs, on), ["revoked_mandatory_certificate:b"]);
        // One that only starts later blocks without a reason.
        let mut early = cert("c", None, false);
        early.issue_date = Some("2026-06-11".to_owned());
        assert_eq!((lapsed(&[early.clone()], on).len(), reasons(&[early], on).len()), (1, 0));
    }
}
