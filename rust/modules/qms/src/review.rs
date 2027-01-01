//! The management review of a period: what was audited, found and repaired, what it cost, and what follows from it.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::{day, id, stripped},
    num::Num,
    stored::failed,
};
use serde::Serialize;
use sqlx::FromRow;

use crate::{
    copq, share,
    write::{needed, refused},
};

pub(crate) struct Asked {
    project: String,
    from: String,
    to: String,
    /// The day after the last one.
    end: String,
    backwards: bool,
    currency: String,
}

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let project = fields.get("project_id", id)?.required()?;
        let from = fields.get("period_from", day)?.required()?;
        let to = fields.get("period_to", day)?.required()?;
        let currency = needed(fields.get("currency", stripped(0, 3))?.sent())?.unwrap_or_default();
        let end = to.next_day().ok_or(Stop::Forward("the last day there is"))?;
        Ok(Self {
            project,
            from: from.to_string(),
            to: to.to_string(),
            end: end.to_string(),
            backwards: to < from,
            currency,
        })
    }
}

#[derive(FromRow)]
struct Counts {
    audits: i64,
    findings_open: i64,
    findings_closed: i64,
    raised: i64,
    closed: i64,
    inspections: i64,
    passed: i64,
    failed: i64,
}

/// The times of these records are texts, compared as Python compares them.
const COUNTS: &str = "\
    WITH p AS (SELECT $2::text || 'T00:00:00+00:00' AS a, $3::text || 'T00:00:00+00:00' AS b) SELECT \
    (SELECT count(*) FROM oe_qms_audit t, p WHERE t.project_id = $1 AND t.status IN ('completed', 'closed') \
      AND t.performed_at >= a AND t.performed_at < b) AS audits, \
    (SELECT count(*) FROM oe_qms_audit_finding f JOIN oe_qms_audit t ON t.id = f.audit_id, p WHERE t.project_id = $1 \
      AND f.status != 'closed' AND f.created_at >= a::timestamptz AND f.created_at < b::timestamptz) AS findings_open, \
    (SELECT count(*) FROM oe_qms_audit_finding f JOIN oe_qms_audit t ON t.id = f.audit_id, p WHERE t.project_id = $1 \
      AND f.status = 'closed' AND f.closed_at >= a AND f.closed_at < b) AS findings_closed, \
    n.raised, n.closed, i.inspections, i.passed, i.failed FROM \
    (SELECT count(*) AS raised, count(*) FILTER (WHERE t.status = 'closed') AS closed FROM oe_qms_ncr t, p \
      WHERE t.project_id = $1 AND t.raised_at >= a AND t.raised_at < b) n, \
    (SELECT count(*) AS inspections, count(*) FILTER (WHERE t.status = 'passed') AS passed, \
      count(*) FILTER (WHERE t.status = 'failed') AS failed FROM oe_qms_inspection t, p \
      WHERE t.project_id = $1 AND t.performed_at >= a AND t.performed_at < b) i";

#[derive(Serialize)]
struct Review<'a> {
    project_id: &'a str,
    period_from: &'a str,
    period_to: &'a str,
    audits_completed: i64,
    findings_open: i64,
    findings_closed: i64,
    ncrs_raised: i64,
    ncrs_closed: i64,
    first_pass_yield: f64,
    copq_total: Num,
    currency: String,
    inspections_total: i64,
    inspections_passed: i64,
    inspections_failed: i64,
    open_punch_count: i64,
    rework_cost_basis: &'static str,
    recommendations: Vec<String>,
}

/// What to do about the counts, in the words of the service.
fn advice(counts: &Counts, punches: i64) -> Result<Vec<String>, Stop> {
    let mut said = Vec::new();
    let part = |number: i64| u32::try_from(number).map(f64::from).map_err(|_| Stop::Forward("too many inspections"));
    if counts.inspections > 0 {
        let share = part(counts.passed)? / part(counts.inspections)?;
        if share < 0.85 {
            said.push(format!(
                "First-pass yield {:.2}% below 85% target - review inspector training and rework root causes.",
                share * 100.0
            ));
        }
    }
    if counts.findings_open > counts.findings_closed {
        said.push(format!(
            "{} open findings vs {} closed - increase CAPA closure cadence and review responsible owners.",
            counts.findings_open, counts.findings_closed
        ));
    }
    if counts.raised > 0 && counts.closed * 2 < counts.raised {
        said.push(format!(
            "Only {}/{} NCRs closed in period - escalate ageing NCRs to senior leadership.",
            counts.closed, counts.raised
        ));
    }
    if punches > 50 {
        said.push(format!(
            "{punches} open punch items - schedule a rolling punch-down sprint before final inspection."
        ));
    }
    if said.is_empty() {
        said.push("QMS performance within thresholds - maintain current cadence.".to_owned());
    }
    Ok(said)
}

pub(crate) async fn read(ctx: Ctx, _: Principal, asked: Asked, change: Change) -> Result<Written, Stop> {
    if asked.backwards {
        return Err(refused(StatusCode::BAD_REQUEST, "period_to must be on or after period_from"));
    }
    let counts: Counts = sqlx::query_as(COUNTS)
        .bind(&asked.project)
        .bind(&asked.from)
        .bind(&asked.end)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let cost = copq::cost(&ctx, &asked.project, &asked.currency, None, None).await?;
    let reply = Reply::json(&Review {
        project_id: &asked.project,
        period_from: &asked.from,
        period_to: &asked.to,
        audits_completed: counts.audits,
        findings_open: counts.findings_open,
        findings_closed: counts.findings_closed,
        ncrs_raised: counts.raised,
        ncrs_closed: counts.closed,
        first_pass_yield: share(counts.passed, counts.inspections)?,
        recommendations: advice(&counts, cost.open_punch_count)?,
        copq_total: cost.copq_total,
        currency: cost.currency,
        inspections_total: counts.inspections,
        inspections_passed: counts.passed,
        inspections_failed: counts.failed,
        open_punch_count: cost.open_punch_count,
        rework_cost_basis: cost.rework_cost_basis,
    })?;
    let why = "a report saves nothing";
    Ok(change.done(reply, History::Silent(why), Events::Silent(why)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn nothing_to_say_about_nothing() {
        let mut counts = Counts {
            audits: 0,
            findings_open: 0,
            findings_closed: 0,
            raised: 0,
            closed: 0,
            inspections: 0,
            passed: 0,
            failed: 0,
        };
        assert!(advice(&counts, 50).unwrap()[0].starts_with("QMS performance"));
        (counts.inspections, counts.passed, counts.raised) = (3, 2, 1);
        let said = advice(&counts, 51).unwrap();
        assert!(said[0].starts_with("First-pass yield 66.67% below"), "{}", said[0]);
        assert_eq!(said.len(), 3);
    }
}
