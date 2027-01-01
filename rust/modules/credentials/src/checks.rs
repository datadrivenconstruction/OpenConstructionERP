//! The `credentials` rules over the register of a project, `validators.py`. Their words are in the code there.

use std::collections::HashMap;

use oe_core::{Ctx, Outcome, Principal, Reply, Severity, Stop, Verdict, json::truthy, text::repr};
use serde::Serialize;
use serde_json::{Value, json};

use crate::{Compliance, Held, Register, compliance, folded, register};

const SET: &str = "credentials";
/// The types that are expected to run out.
const EXPIRING: [&str; 5] =
    ["professional_license", "certification", "statutory_membership", "professional_indemnity", "registration"];

#[derive(Debug, Serialize)]
struct Finding {
    rule_id: String,
    severity: Severity,
    message: String,
    key: String,
    context: Value,
}

#[derive(Debug, Serialize)]
struct Report {
    project_id: String,
    status: &'static str,
    score: Option<f64>,
    error_count: u32,
    warning_count: u32,
    findings: Vec<Finding>,
}

/// The message and the details of what breaks a rule.
type Broken = Vec<(String, Value)>;
type Look = fn(&Register, &Compliance) -> Result<Broken, Stop>;

/// The rules in the order Python registers them.
const RULES: [(&str, Severity, Look); 7] = [
    ("blocking_gap", Severity::Error, blocking_gap),
    ("notification_overdue", Severity::Error, notification_overdue),
    ("expiring_window", Severity::Warning, expiring_window),
    ("no_expiry_recorded", Severity::Warning, no_expiry_recorded),
    ("unverified_blocking", Severity::Warning, unverified_blocking),
    ("duplicate_identifier", Severity::Warning, duplicate_identifier),
    ("unmatched_requirement", Severity::Warning, unmatched_requirement),
];

fn blocking_gap(_: &Register, report: &Compliance) -> Result<Broken, Stop> {
    let blocked = report.holders.iter().filter(|holder| holder.is_blocked);
    let gaps = blocked.flat_map(|holder| holder.gaps.iter().map(move |gap| (holder.holder_name, gap)));
    Ok(gaps
        .filter(|(_, gap)| gap.is_blocking && !gap.within_grace && gap.reason != "expiring_soon")
        .map(|(name, gap)| {
            let details = json!({
                "holder_name": name,
                "credential_type": gap.credential_type,
                "reason": gap.reason,
                "requirement_id": gap.requirement_id.0,
            });
            (format!("{name} cannot work: {} is {}.", gap.credential_type, gap.reason), details)
        })
        .collect())
}

fn notification_overdue(register: &Register, _: &Compliance) -> Result<Broken, Stop> {
    let mut broken = Vec::new();
    for held in &register.credentials {
        let (Some(due), Some(overdue @ 1..)) = (&held.due, held.overdue) else { continue };
        if held.metadata.0.as_ref().and_then(|kept| kept.get("notification_sent_at")).is_some_and(truthy) {
            continue;
        }
        let details = json!({
            "holder_name": held.holder_name,
            "due_on": due,
            "days_overdue": overdue,
            "trigger": held.notification_trigger,
        });
        broken.push((
            format!("Notification for {}'s {} was due by {due}.", held.holder_name, held.credential_type),
            details,
        ));
    }
    Ok(broken)
}

fn expiring_window(register: &Register, _: &Compliance) -> Result<Broken, Stop> {
    let near = |held: &&Held| !matches!(held.status.as_str(), "suspended" | "revoked");
    let mut broken = Vec::new();
    for held in register.credentials.iter().filter(near) {
        let Some(days) = held.days.filter(|days| (0..=held.notify_days_before.max(0)).contains(days)) else {
            continue;
        };
        let details = json!({
            "holder_name": held.holder_name,
            "credential_type": held.credential_type,
            "valid_until": held.valid_until,
            "days_until_expiry": days,
        });
        broken.push((format!("{}'s {} expires in {days} day(s).", held.holder_name, held.credential_type), details));
    }
    Ok(broken)
}

fn no_expiry_recorded(register: &Register, _: &Compliance) -> Result<Broken, Stop> {
    let endless = |held: &&Held| held.valid_until.is_none() && EXPIRING.contains(&held.credential_type.as_str());
    Ok(register
        .credentials
        .iter()
        .filter(endless)
        .map(|held| {
            let message = format!("{}'s {} has no expiry date recorded.", held.holder_name, held.credential_type);
            (message, json!({ "holder_name": held.holder_name, "credential_type": held.credential_type }))
        })
        .collect())
}

fn unverified_blocking(_: &Register, report: &Compliance) -> Result<Broken, Stop> {
    let unverified = report.holders.iter().filter(|holder| holder.unverified_count > 0);
    Ok(unverified
        .map(|holder| {
            let (name, count) = (holder.holder_name, holder.unverified_count);
            let message = format!("{name} meets {count} requirement(s) with credentials nobody has verified.");
            (message, json!({ "holder_name": name, "unverified_count": count }))
        })
        .collect())
}

fn duplicate_identifier(register: &Register, _: &Compliance) -> Result<Broken, Stop> {
    let mut seen: Vec<((String, String), Vec<&str>)> = Vec::new();
    let mut places: HashMap<(String, String), usize> = HashMap::new();
    for held in &register.credentials {
        let plain = |text: &Option<String>| folded(oe_core::text::py_strip(text.as_deref().unwrap_or_default()));
        let identifier = plain(&held.identifier)?;
        if identifier.is_empty() {
            continue;
        }
        let key = (plain(&held.authority)?, identifier);
        let at = *places.entry(key.clone()).or_insert(seen.len());
        if at == seen.len() {
            seen.push((key, Vec::new()));
        }
        seen[at].1.push(&held.id.0);
    }
    let mut broken = Vec::new();
    for ((authority, identifier), ids) in seen.iter().filter(|(_, ids)| ids.len() > 1) {
        let from = if authority.is_empty() { String::new() } else { format!(" from {}", repr(authority)?) };
        let details = json!({
            "identifier": identifier,
            "authority": (!authority.is_empty()).then_some(authority),
            "credential_ids": ids,
        });
        let message = format!("Identifier {} appears on {} credentials{from}.", repr(identifier)?, ids.len());
        broken.push((message, details));
    }
    Ok(broken)
}

fn unmatched_requirement(register: &Register, report: &Compliance) -> Result<Broken, Stop> {
    let mut broken = Vec::new();
    // An empty register says nothing about a demand.
    if report.holders.is_empty() {
        return Ok(broken);
    }
    for id in &report.unmatched_requirement_ids {
        let demand = register.demands.iter().find(|demand| demand.id.0 == id.0);
        let demand = demand.ok_or(Stop::Forward("a demand that is not on the list"))?;
        let details = json!({
            "requirement_id": id.0,
            "credential_type": demand.credential_type,
            "applies_to": demand.applies_to,
        });
        let audience = repr(&demand.applies_to)?;
        broken.push((
            format!("The {} requirement for {audience} matches nobody on the register.", demand.credential_type),
            details,
        ));
    }
    Ok(broken)
}

pub(crate) async fn validate_register(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    ctx.state.runs_as_shipped(SET)?;
    let register = register(&ctx, project).await?;
    Reply::json(&judge(project, &register)?)
}

fn judge(project: &str, register: &Register) -> Result<Report, Stop> {
    let held = compliance(project, register)?;
    let (mut findings, mut results) = (Vec::new(), Vec::new());
    for (name, severity, look) in RULES {
        let broken = look(register, &held)?;
        if broken.is_empty() {
            results.push((severity, true));
        }
        for (message, context) in broken {
            results.push((severity, false));
            findings.push(Finding {
                rule_id: format!("{SET}.{name}"),
                severity,
                message,
                key: format!("credentials.validation.{name}"),
                context,
            });
        }
    }
    let verdict = Verdict::of(results)?;
    Ok(Report {
        project_id: held.project_id,
        status: verdict.status,
        score: verdict.score,
        error_count: verdict.errors,
        warning_count: verdict.warnings,
        findings,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_empty_register_passes() {
        let register = Register { demands: Vec::new(), credentials: Vec::new(), today: "2026-05-06".into() };
        let report = judge("p", &register).unwrap();
        assert_eq!((report.status, report.score, report.findings.len()), ("passed", Some(1.0), 0));
    }
}
