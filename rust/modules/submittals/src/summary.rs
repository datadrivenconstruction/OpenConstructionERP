//! The counts over the whole register of a project, as of one day.

use oe_core::{
    Stop,
    stored::{Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::PgPool;
use time::Date;

use crate::tracking::{Facts, OUTCOMES, STAMPS, Tracking};

/// The order of Python, which decides the order in which the names are counted.
const ROWS: &str = "SELECT s.status, s.submittal_type, s.discipline, s.review_outcome, s.date_submitted, \
    s.date_returned, s.review_period_days, s.required_on_site_date, s.lead_time_weeks, s.long_lead, \
    s.current_revision, COALESCE(NULLIF(s.review_history::text, 'null'), '[]') AS review_history \
    FROM oe_submittals_submittal s WHERE s.project_id = $1 \
    ORDER BY s.submittal_number ASC NULLS LAST, s.id LIMIT $2";

#[derive(sqlx::FromRow)]
struct Row {
    status: String,
    submittal_type: String,
    discipline: Option<String>,
    review_outcome: Option<String>,
    date_submitted: Option<String>,
    date_returned: Option<String>,
    review_period_days: Option<i32>,
    required_on_site_date: Option<String>,
    lead_time_weeks: Option<i32>,
    long_lead: bool,
    current_revision: i32,
    review_history: Stored<Vec<Value>>,
}

#[derive(Serialize)]
struct Count {
    code: String,
    count: i64,
}

#[derive(Serialize)]
struct Outcome {
    code: String,
    count: i64,
    review_code: Option<&'static str>,
}

#[derive(Serialize)]
pub struct Summary {
    project_id: String,
    as_of: String,
    total: i64,
    by_status: Vec<Count>,
    by_type: Vec<Count>,
    by_discipline: Vec<Count>,
    by_outcome: Vec<Outcome>,
    awaiting_review: i64,
    review_overdue: i64,
    review_period_unknown: i64,
    long_lead: i64,
    long_lead_awaiting_approval: i64,
    approval_late: i64,
    long_lead_without_lead_time: i64,
}

/// Count a name where it was first seen.
fn add(tally: &mut Vec<Count>, name: &str) {
    match tally.iter_mut().find(|entry| entry.code == name) {
        Some(entry) => entry.count += 1,
        None => tally.push(Count { code: name.to_owned(), count: 1 }),
    }
}

pub async fn read(pool: &PgPool, project: &str, today: Date, at_most: i64) -> Result<Summary, Stop> {
    let rows: Vec<Row> = sqlx::query_as(ROWS).bind(project).bind(at_most).fetch_all(pool).await.map_err(failed)?;
    let mut summary = Summary {
        project_id: project.to_owned(),
        as_of: today.to_string(),
        total: 0,
        by_status: Vec::new(),
        by_type: Vec::new(),
        by_discipline: Vec::new(),
        by_outcome: Vec::new(),
        awaiting_review: 0,
        review_overdue: 0,
        review_period_unknown: 0,
        long_lead: 0,
        long_lead_awaiting_approval: 0,
        approval_late: 0,
        long_lead_without_lead_time: 0,
    };
    let mut outcomes: Vec<Count> = OUTCOMES.iter().map(|name| Count { code: (*name).to_owned(), count: 0 }).collect();
    for row in &rows {
        let tracking = Tracking::of(
            &Facts {
                status: &row.status,
                outcome: row.review_outcome.as_deref(),
                submitted: row.date_submitted.as_deref(),
                returned: row.date_returned.as_deref(),
                period: row.review_period_days,
                on_site: row.required_on_site_date.as_deref(),
                weeks: row.lead_time_weeks,
                revision: row.current_revision,
                history: &row.review_history.0,
                ..Facts::default()
            },
            today,
        )?;
        summary.total += 1;
        add(&mut summary.by_status, &row.status);
        add(&mut summary.by_type, &row.submittal_type);
        add(&mut summary.by_discipline, row.discipline.as_deref().unwrap_or_default());
        if let Some(outcome) = tracking.outcome() {
            add(&mut outcomes, outcome);
        }
        if matches!(row.status.as_str(), "submitted" | "under_review") {
            summary.awaiting_review += 1;
            if !tracking.review_due_known() {
                summary.review_period_unknown += 1;
            } else if tracking.review_overdue() {
                summary.review_overdue += 1;
            }
        }
        let open =
            matches!(row.status.as_str(), "draft" | "submitted" | "under_review" | "revise_and_resubmit" | "rejected")
                && !tracking.may_proceed();
        if row.long_lead {
            summary.long_lead += 1;
            if open {
                summary.long_lead_awaiting_approval += 1;
                if !tracking.needed_by_known() {
                    summary.long_lead_without_lead_time += 1;
                }
            }
        }
        if tracking.approval_late() {
            summary.approval_late += 1;
        }
    }
    summary.by_outcome = outcomes
        .into_iter()
        .map(|entry| Outcome {
            review_code: STAMPS.iter().find(|stamp| stamp.0 == entry.code).map(|stamp| stamp.1),
            code: entry.code,
            count: entry.count,
        })
        .collect();
    Ok(summary)
}
