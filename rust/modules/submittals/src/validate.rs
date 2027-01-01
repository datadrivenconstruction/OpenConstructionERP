//! The `submittal` rule set run on one submittal, `_validate_submittal` in Python: the checks of
//! `submittals/validators.py`, in the order the rules are registered in: those of the module come first.

use std::collections::BTreeSet;

use http::StatusCode;
use oe_core::{
    Ctx, Outcome, Principal, Refusal, Reply, Rule, Stop, Texts, projects,
    stored::failed,
    text::{guid, py_strip},
};
use serde::Serialize;
use serde_json::{Value, json};
use time::{Date, OffsetDateTime};

use crate::{
    ONE, Submittal,
    tracking::{Facts, Tracking, day, written},
};

const SET: &str = "submittal";
const CORE: &str = "core/validation/messages";
const OWN: &str = "modules/submittals/messages";
const MIN_REVIEW_DAYS: i64 = 14;

#[derive(Clone, Copy, PartialEq)]
enum Severity {
    Error,
    Warning,
}

/// The values of the text of a broken rule.
type Values = Vec<(&'static str, String)>;

/// What the checks read.
struct Payload<'a> {
    row: &'a Submittal,
    ball: Option<String>,
    reviewer: String,
    approver: String,
    today: Date,
    /// How many of the people named cannot open the project.
    strangers: usize,
}

struct About {
    id: &'static str,
    name: &'static str,
    severity: Severity,
    category: &'static str,
    /// The bundle with the texts of the rule.
    texts: &'static str,
    /// `None` when the submittal passes.
    check: fn(&Payload) -> Result<Option<Values>, Stop>,
}

fn blank(text: Option<&str>) -> bool {
    py_strip(text.unwrap_or_default()).is_empty()
}

fn open(row: &Submittal) -> bool {
    matches!(row.status.as_str(), "submitted" | "under_review")
}

/// The day a review is due and the day it is counted from.
fn dates(payload: &Payload) -> Result<Option<(Date, Date)>, Stop> {
    let Some(required) = day(payload.row.date_required.as_deref())? else { return Ok(None) };
    let reference = day(payload.row.date_submitted.as_deref())?.unwrap_or(payload.today);
    Ok(Some((required, reference)))
}

fn reviewer_assigned(payload: &Payload) -> Result<Option<Values>, Stop> {
    Ok(payload.reviewer.is_empty().then(Vec::new))
}

fn required_date_present(payload: &Payload) -> Result<Option<Values>, Stop> {
    Ok(day(payload.row.date_required.as_deref())?.is_none().then(Vec::new))
}

fn required_date_after_submitted(payload: &Payload) -> Result<Option<Values>, Stop> {
    Ok(dates(payload)?
        .filter(|(required, reference)| required < reference)
        .map(|(required, reference)| vec![("required", written(required)), ("submitted", written(reference))]))
}

fn review_window_sufficient(payload: &Payload) -> Result<Option<Values>, Stop> {
    Ok(dates(payload)?
        .filter(|(required, reference)| required >= reference)
        .map(|(required, reference)| (required - reference).whole_days())
        .filter(|days| *days < MIN_REVIEW_DAYS)
        .map(|days| vec![("days", days.to_string()), ("minimum", MIN_REVIEW_DAYS.to_string())]))
}

fn spec_section_present(payload: &Payload) -> Result<Option<Values>, Stop> {
    Ok(blank(payload.row.spec_section.as_deref()).then(Vec::new))
}

fn approver_distinct(payload: &Payload) -> Result<Option<Values>, Stop> {
    let same = !payload.reviewer.is_empty() && payload.reviewer == payload.approver;
    Ok(same.then(|| vec![("person", payload.reviewer.clone())]))
}

fn linked_scope_present(payload: &Payload) -> Result<Option<Values>, Stop> {
    Ok(payload.row.linked_boq_item_ids.0.iter().all(|id| blank(Some(id))).then(Vec::new))
}

/// A revision as `_whole` reads it from an entry of the history.
fn revision_of(entry: &Value) -> Result<Option<i64>, Stop> {
    match entry.get("revision") {
        None | Some(Value::Null | Value::Bool(_)) => Ok(None),
        Some(value) => {
            let number = value.as_i64().ok_or(Stop::Forward("a review entry of another shape"))?;
            Ok(Some(number).filter(|number| *number >= 0))
        }
    }
}

fn resubmission_linked(payload: &Payload) -> Result<Option<Values>, Stop> {
    let revision = i64::from(payload.row.current_revision);
    if revision < 2 {
        return Ok(None);
    }
    for entry in payload.row.review_history.0.iter().filter(|entry| entry.is_object()) {
        if revision_of(entry)? == Some(revision - 1) {
            return Ok(None);
        }
    }
    Ok(Some(vec![("revision", revision.to_string()), ("previous", (revision - 1).to_string())]))
}

fn outcome_matches_status(payload: &Payload) -> Result<Option<Values>, Stop> {
    let outcome = py_strip(payload.row.review_outcome.as_deref().unwrap_or_default());
    let status = py_strip(&payload.row.status);
    let decision = matches!(status, "approved" | "approved_as_noted" | "revise_and_resubmit" | "rejected");
    let contradicts = !outcome.is_empty()
        && ((decision && status != outcome)
            || matches!(status, "submitted" | "under_review")
            || (status == "closed" && outcome == "revise_and_resubmit"));
    // The message prints both as words of the printed register, which only Python has.
    if contradicts { Err(Stop::Forward("a stamp that contradicts the status")) } else { Ok(None) }
}

fn on_site_after_submitted(payload: &Payload) -> Result<Option<Values>, Stop> {
    let on_site = day(payload.row.required_on_site_date.as_deref())?;
    let submitted = day(payload.row.date_submitted.as_deref())?;
    Ok(on_site
        .zip(submitted)
        .filter(|(on_site, submitted)| on_site < submitted)
        .map(|(on_site, submitted)| vec![("on_site", written(on_site)), ("submitted", written(submitted))]))
}

fn long_lead_has_lead_time(payload: &Payload) -> Result<Option<Values>, Stop> {
    let known = payload.row.lead_time_weeks.is_some_and(|weeks| weeks >= 0);
    Ok((payload.row.long_lead && !known).then(Vec::new))
}

fn needed_by_not_passed(payload: &Payload) -> Result<Option<Values>, Stop> {
    let row = payload.row;
    let facts = Facts {
        status: &row.status,
        outcome: row.review_outcome.as_deref(),
        on_site: row.required_on_site_date.as_deref(),
        weeks: row.lead_time_weeks,
        ..Facts::default()
    };
    let tracking = Tracking::of(&facts, payload.today)?;
    Ok(tracking
        .late_by()
        .map(|(days, needed_by)| vec![("days", days.to_string()), ("needed_by", needed_by.to_owned())]))
}

fn material_has_manufacturer(payload: &Payload) -> Result<Option<Values>, Stop> {
    let material = matches!(payload.row.submittal_type.as_str(), "product_data" | "sample");
    Ok((material && blank(payload.row.manufacturer.as_deref())).then(Vec::new))
}

fn ball_in_court_assigned(payload: &Payload) -> Result<Option<Values>, Stop> {
    Ok((open(payload.row) && blank(payload.ball.as_deref())).then(Vec::new))
}

fn distribution_present(payload: &Payload) -> Result<Option<Values>, Stop> {
    Ok((open(payload.row) && payload.row.distribution_list.0.iter().all(|id| blank(Some(id)))).then(Vec::new))
}

fn people_have_project_access(payload: &Payload) -> Result<Option<Values>, Stop> {
    Ok((payload.strangers > 0).then(|| vec![("count", payload.strangers.to_string())]))
}

macro_rules! rule {
    ($id:literal, $name:literal, $severity:ident, $category:literal, $texts:ident, $check:ident) => {
        About {
            id: concat!("submittal.", $id),
            name: $name,
            severity: Severity::$severity,
            category: $category,
            texts: $texts,
            check: $check,
        }
    };
}

#[rustfmt::skip]
const RULES: [About; 16] = [
    rule!("resubmission_linked", "Submittal Resubmission Linked", Warning, "consistency", OWN, resubmission_linked),
    rule!("outcome_matches_status", "Submittal Outcome Matches Status", Error, "consistency", OWN, outcome_matches_status),
    rule!("required_on_site_after_submitted", "Submittal Required On Site After Submitted", Error, "consistency", OWN, on_site_after_submitted),
    rule!("long_lead_has_lead_time", "Submittal Long Lead Has Lead Time", Error, "completeness", OWN, long_lead_has_lead_time),
    rule!("approval_needed_by_not_passed", "Submittal Approval Needed-By Not Passed", Warning, "consistency", OWN, needed_by_not_passed),
    rule!("material_has_manufacturer", "Submittal Material Has Manufacturer", Warning, "completeness", OWN, material_has_manufacturer),
    rule!("ball_in_court_assigned", "Submittal Ball In Court Assigned", Warning, "completeness", OWN, ball_in_court_assigned),
    rule!("distribution_present", "Submittal Distribution Present", Warning, "completeness", OWN, distribution_present),
    rule!("people_have_project_access", "Submittal People Have Project Access", Error, "consistency", OWN, people_have_project_access),
    rule!("reviewer_assigned", "Submittal Reviewer Assigned", Error, "completeness", CORE, reviewer_assigned),
    rule!("required_date_present", "Submittal Required Date Present", Error, "completeness", CORE, required_date_present),
    rule!("required_date_after_submitted", "Submittal Required Date After Submitted", Error, "consistency", CORE, required_date_after_submitted),
    rule!("review_window_sufficient", "Submittal Review Window Sufficient", Warning, "quality", CORE, review_window_sufficient),
    rule!("spec_section_present", "Submittal Spec Section Present", Warning, "completeness", CORE, spec_section_present),
    rule!("approver_distinct_from_reviewer", "Submittal Approver Distinct From Reviewer", Warning, "compliance", CORE, approver_distinct),
    rule!("linked_scope_present", "Submittal Linked Scope Present", Warning, "completeness", CORE, linked_scope_present),
];

/// `_ref`: what a finding points at.
fn element(row: &Submittal) -> String {
    let number = py_strip(&row.submittal_number);
    if !number.is_empty() {
        return number.to_owned();
    }
    let title = py_strip(&row.title);
    if title.is_empty() { row.id.0.clone() } else { title.chars().take(40).collect() }
}

/// How many of those on the ball or the list cannot open the project.
async fn strangers(ctx: &Ctx, row: &Submittal, ball: Option<&str>) -> Result<usize, Stop> {
    let listed = row.distribution_list.0.iter().map(String::as_str);
    let people: BTreeSet<&str> = ball.into_iter().chain(listed).filter(|id| !id.is_empty()).collect();
    let mut count = 0;
    for id in people {
        let id = guid(id.to_owned())?;
        let role: Option<Option<String>> = sqlx::query_scalar("SELECT role FROM oe_users_user WHERE id = $1")
            .bind(&id)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
        let person = Principal { id, role: role.flatten().unwrap_or_default(), metadata: Value::Null };
        match projects::check(&ctx.pool, &row.project_id.0, &person, Rule::Shared).await {
            Ok(()) => {}
            Err(Stop::Refuse(refusal)) if refusal.status == StatusCode::NOT_FOUND => count += 1,
            Err(other) => return Err(other),
        }
    }
    Ok(count)
}

#[derive(Serialize)]
struct Line {
    rule_id: &'static str,
    rule_name: &'static str,
    severity: &'static str,
    category: &'static str,
    passed: bool,
    message: String,
    element_ref: Option<String>,
    suggestion: Option<String>,
}

/// `compute_quality_score`, rounded as Python rounds.
fn score(results: &[Line], errors: usize) -> Result<f64, Stop> {
    let weight = |line: &Line| if line.severity == "error" { 3.0 } else { 1.5 };
    let total: f64 = results.iter().map(weight).sum();
    let passed: f64 = results.iter().filter(|line| line.passed).map(weight).sum();
    let mut ratio = if total > 0.0 { passed / total } else { 1.0 };
    if errors > 0 {
        let errors = u32::try_from(errors).map_err(|_| Stop::Forward("too many findings"))?;
        ratio = ratio.min(0.5 / f64::from(1 + errors));
    }
    format!("{ratio:.4}").parse().map_err(|_| Stop::Forward("a score that cannot be written"))
}

async fn run(ctx: &Ctx, row: &Submittal) -> Result<Value, Stop> {
    ctx.state.runs_as_shipped(SET)?;
    let core: Texts = ctx.texts(CORE)?;
    let own: Texts = ctx.texts(OWN)?;
    let known = |value: &Option<String>| value.clone().map(guid).transpose();
    let ball = known(&row.ball_in_court)?;
    let trimmed = |value: Option<String>| py_strip(value.as_deref().unwrap_or_default()).to_owned();
    let payload = Payload {
        row,
        reviewer: trimmed(known(&row.reviewer_id)?),
        approver: trimmed(known(&row.approver_id)?),
        today: OffsetDateTime::now_utc().date(),
        strangers: strangers(ctx, row, ball.as_deref()).await?,
        ball,
    };
    let ok = core.say("common.ok", &[])?;
    let element = element(row);
    let mut results = Vec::with_capacity(RULES.len());
    let (mut errors, mut warnings) = (0_usize, 0_usize);
    for rule in &RULES {
        let texts = if rule.texts == CORE { &core } else { &own };
        let found = (rule.check)(&payload)?;
        let passed = found.is_none();
        let (message, suggestion) = match found {
            None => (ok.clone(), None),
            Some(values) => {
                match rule.severity {
                    Severity::Error => errors += 1,
                    Severity::Warning => warnings += 1,
                }
                let values: Vec<(&str, &str)> = values.iter().map(|(name, value)| (*name, value.as_str())).collect();
                let message = texts.say(&format!("{}.fail", rule.id), &values)?;
                (message, Some(texts.say(&format!("{}.suggestion", rule.id), &[])?))
            }
        };
        results.push(Line {
            rule_id: rule.id,
            rule_name: rule.name,
            severity: if rule.severity == Severity::Error { "error" } else { "warning" },
            category: rule.category,
            passed,
            message,
            element_ref: (!passed).then(|| element.clone()),
            suggestion,
        });
    }
    let status = if errors > 0 {
        "errors"
    } else if warnings > 0 {
        "warnings"
    } else {
        "passed"
    };
    Ok(json!({
        "status": status,
        "score": score(&results, errors)?,
        "counts": {
            "total": results.len(),
            "passed": results.len() - errors - warnings,
            "errors": errors,
            "warnings": warnings,
            "infos": 0,
            "engine_errors": 0,
        },
        "results": results,
    }))
}

pub async fn report(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Submittal> =
        sqlx::query_as(ONE).bind(ctx.id("submittal_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Submittal not found"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&run(&ctx, &row).await?)
}
