//! One pay period: its lines, what happened to it, and what the rules find in it.

use std::collections::HashSet;

use oe_core::{
    Ctx, Fail, Found, Outcome, Principal, Reply, Rule, RuleSet, Severity, Stop,
    json::truthy,
    moment,
    num::Num,
    projects,
    stored::{Id, Record, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, PgConnection, PgExecutor};

use crate::{Header, PERIOD, Period, header, inside};

const LINES: &str = "SELECT id, employee_id, employee_number, employee_name, work_date::text AS work_date, cost_code, \
     pay_type, hours::text AS hours, rate::text AS rate, multiplier::text AS multiplier, amount::text AS amount, \
     overtime_approved FROM oe_payroll_period_line l WHERE period_id = $1 \
     ORDER BY l.employee_name, l.work_date, l.pay_type";

const EVENTS: &str = concat!(
    "SELECT e.action, e.reason, e.actor_id, ",
    moment!("e.created_at"),
    " AS created_at, e.details::text AS details FROM oe_payroll_period_event e ",
    "WHERE e.period_id = $1 ORDER BY e.created_at"
);

#[derive(FromRow, Serialize)]
struct Line {
    id: Id,
    employee_id: Option<Id>,
    employee_number: String,
    employee_name: String,
    work_date: String,
    cost_code: String,
    pay_type: String,
    hours: String,
    rate: String,
    multiplier: String,
    amount: String,
    overtime_approved: bool,
}

#[derive(FromRow, Serialize)]
struct Event {
    action: String,
    reason: String,
    actor_id: Option<Id>,
    created_at: Option<String>,
    details: Stored<Record>,
}

#[derive(FromRow, Serialize)]
struct Week {
    id: Id,
    week_ending: String,
    payroll_number: String,
}

#[derive(Serialize)]
struct Told {
    rule_id: String,
    severity: Severity,
    message: String,
    element_ref: String,
}

#[derive(Serialize)]
struct Detail {
    #[serde(flatten)]
    header: Header,
    locked_at: Option<String>,
    exported_at: Option<String>,
    posted_ref: Option<String>,
    certified_payroll_weeks: Vec<Week>,
    totals_by_type: Value,
    lines: Vec<Line>,
    events: Vec<Event>,
    findings: Vec<Told>,
}

/// What the rules look at, `validation_snapshot` in Python.
struct Snapshot {
    lines: Vec<Line>,
    breaches: Value,
}

static RULES: RuleSet<Snapshot> = RuleSet {
    name: "payroll_period",
    checks: &[
        ("payroll.hours_without_cost_code", hours_without_cost_code),
        ("payroll.overtime_without_approval", overtime_without_approval),
        ("payroll.employee_without_pay_rate", employee_without_pay_rate),
        ("payroll.exceeds_legal_maximum", exceeds_legal_maximum),
        ("payroll.export_after_lock", export_after_lock),
    ],
};

fn positive(number: &str) -> Result<bool, Stop> {
    Ok(Num::read(number)?.is_some_and(Num::is_positive))
}

fn hours_without_cost_code(period: &Snapshot) -> Found {
    let mut found = Vec::new();
    for Line { employee_name, work_date, hours, cost_code, .. } in &period.lines {
        if positive(hours)? && py_strip(cost_code).is_empty() {
            let message = format!("{employee_name} on {work_date}: {hours} h have no cost code.");
            found.push(Fail::said(message, employee_name));
        }
    }
    Ok(found)
}

fn overtime_without_approval(period: &Snapshot) -> Found {
    let mut found = Vec::new();
    for Line { employee_name, work_date, hours, pay_type, overtime_approved, .. } in &period.lines {
        let overtime = matches!(pay_type.as_str(), "overtime" | "overtime_weekly");
        if overtime && !overtime_approved && positive(hours)? {
            let message = format!("{employee_name} on {work_date}: {hours} h overtime are not approved.");
            found.push(Fail::said(message, employee_name));
        }
    }
    Ok(found)
}

fn employee_without_pay_rate(period: &Snapshot) -> Found {
    let (mut seen, mut found) = (HashSet::new(), Vec::new());
    for Line { employee_name, rate, pay_type, .. } in &period.lines {
        if pay_type != "per_diem" && !positive(rate)? && seen.insert(employee_name) {
            found.push(Fail::said(format!("{employee_name} has hours but no pay rate."), employee_name));
        }
    }
    Ok(found)
}

fn exceeds_legal_maximum(period: &Snapshot) -> Found {
    const ODD: Stop = Stop::Forward("a breach that is stored in another shape");
    if !truthy(&period.breaches) {
        return Ok(Vec::new());
    }
    let breach = |stored: &Value| -> Result<Fail, Stop> {
        let word = |name: &str| stored.get(name).and_then(Value::as_str).ok_or(ODD);
        let employee = word("employee")?;
        let (hours, scope, day, limit) = (word("hours")?, word("scope")?, word("period")?, word("limit")?);
        let message = format!("{employee}: {hours} h in {scope} {day}, the legal maximum is {limit} h.");
        Ok(Fail::said(message, employee))
    };
    period.breaches.as_array().ok_or(ODD)?.iter().map(breach).collect()
}

/// Only an export can break it, never a look at the period.
fn export_after_lock(_: &Snapshot) -> Found {
    Ok(Vec::new())
}

/// The weeks of a project with prevailing wages that end inside the period.
async fn certified_weeks(db: impl PgExecutor<'_>, period: &Period) -> Result<Vec<Week>, Stop> {
    let flags = inside(&period.metadata.0, "flags")?;
    let flags = flags.as_object().ok_or(Stop::Forward("flags of another shape"))?;
    if !flags.get("prevailing_wage").is_some_and(truthy) {
        return Ok(Vec::new());
    }
    sqlx::query_as(
        "SELECT id, week_ending, payroll_number FROM oe_certpay_week \
         WHERE project_id = $1 AND week_ending >= $2 AND week_ending <= $3",
    )
    .bind(&period.project_id.0)
    .bind(&period.period_start)
    .bind(&period.period_end)
    .fetch_all(db)
    .await
    .map_err(failed)
}

pub async fn get_period(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("period_id")?;
    let period: Option<Period> = sqlx::query_as(PERIOD).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let period = period.ok_or(Stop::Forward("no such period, which Python says"))?;
    projects::check(&ctx.pool, &period.project_id.0, &user, Rule::Shared).await?;
    let lines: Vec<Line> = sqlx::query_as(LINES).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let events: Vec<Event> = sqlx::query_as(EVENTS).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let weeks = certified_weeks(&ctx.pool, &period).await?;
    Reply::json(&detail(&ctx, period, lines, events, weeks)?)
}

/// The same answer inside a change, which sees what it wrote.
pub async fn changed(ctx: &Ctx, db: &mut PgConnection, id: &str) -> Outcome {
    let period: Period = sqlx::query_as(PERIOD).bind(id).fetch_one(&mut *db).await.map_err(failed)?;
    let lines: Vec<Line> = sqlx::query_as(LINES).bind(id).fetch_all(&mut *db).await.map_err(failed)?;
    let events: Vec<Event> = sqlx::query_as(EVENTS).bind(id).fetch_all(&mut *db).await.map_err(failed)?;
    let weeks = certified_weeks(db, &period).await?;
    Reply::json(&detail(ctx, period, lines, events, weeks)?)
}

/// The answer for a period that Python still holds as it made it, with its figures unrounded.
pub async fn made(ctx: &Ctx, db: &mut PgConnection, period: Period) -> Outcome {
    let id = &period.id.0;
    let lines: Vec<Line> = sqlx::query_as(LINES).bind(id).fetch_all(&mut *db).await.map_err(failed)?;
    let events: Vec<Event> = sqlx::query_as(EVENTS).bind(id).fetch_all(&mut *db).await.map_err(failed)?;
    let weeks = certified_weeks(db, &period).await?;
    Reply::json(&detail(ctx, period, lines, events, weeks)?)
}

fn detail(
    ctx: &Ctx,
    period: Period,
    lines: Vec<Line>,
    events: Vec<Event>,
    certified_payroll_weeks: Vec<Week>,
) -> Result<Detail, Stop> {
    let totals_by_type = inside(&period.metadata.0, "totals_by_type")?;
    let snapshot = Snapshot { lines, breaches: inside(&period.metadata.0, "max_hours_breaches")? };
    // The words of these rules are in the code, in English only.
    let findings = RULES.report(ctx, "en", &snapshot)?.into_iter().map(|finding| Told {
        rule_id: finding.rule_id,
        severity: finding.severity,
        message: finding.message,
        element_ref: finding.element_ref,
    });
    let findings: Vec<Told> = findings.collect();
    let (locked_at, exported_at, posted_ref) =
        (period.locked_at.clone(), period.exported_at.clone(), period.posted_ref.clone());
    Ok(Detail {
        header: header(period)?,
        locked_at,
        exported_at,
        posted_ref,
        certified_payroll_weeks,
        totals_by_type,
        lines: snapshot.lines,
        events,
        findings,
    })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn line(name: &str, pay_type: &str, hours: &str, rate: &str, cost_code: &str) -> Line {
        Line {
            id: Id(String::new()),
            employee_id: None,
            employee_number: String::new(),
            employee_name: name.into(),
            work_date: "2026-03-02".into(),
            cost_code: cost_code.into(),
            pay_type: pay_type.into(),
            hours: hours.into(),
            rate: rate.into(),
            multiplier: "1.0000".into(),
            amount: "0.00".into(),
            overtime_approved: false,
        }
    }

    fn said(words: &[(&str, &str)]) -> Vec<Fail> {
        words.iter().map(|(message, who)| Fail::said((*message).into(), who)).collect()
    }

    #[test]
    fn what_the_rules_find() {
        let lines = vec![
            line("Ada", "regular", "8.00", "20.0000", " "),
            line("Ada", "overtime", "2.00", "0.0000", "A1"),
            line("Ada", "regular", "0.00", "0.0000", ""),
            line("Bo", "per_diem", "1.00", "0.0000", "A1"),
        ];
        let breaches =
            json!([{"employee": "Ada", "scope": "day", "period": "2026-03-02", "hours": "11.00", "limit": "10"}]);
        let period = Snapshot { lines, breaches };
        let no_code = "Ada on 2026-03-02: 8.00 h have no cost code.";
        assert_eq!(hours_without_cost_code(&period).unwrap(), said(&[(no_code, "Ada")]));
        let late = "Ada on 2026-03-02: 2.00 h overtime are not approved.";
        assert_eq!(overtime_without_approval(&period).unwrap(), said(&[(late, "Ada")]));
        let unpaid = "Ada has hours but no pay rate.";
        assert_eq!(employee_without_pay_rate(&period).unwrap(), said(&[(unpaid, "Ada")]));
        let long = "Ada: 11.00 h in day 2026-03-02, the legal maximum is 10 h.";
        assert_eq!(exceeds_legal_maximum(&period).unwrap(), said(&[(long, "Ada")]));
        assert!(exceeds_legal_maximum(&Snapshot { lines: Vec::new(), breaches: json!([1]) }).is_err());
    }
}
