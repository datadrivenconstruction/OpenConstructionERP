//! Permit conditions seen as quality requirements and checks. Read only: `permits` owns them.

use oe_core::{Ctx, Outcome, Principal, Reply};
use serde::Serialize;
use sqlx::FromRow;

/// Where a check starts from the state of its condition.
fn check_state(condition: &str) -> &'static str {
    match condition {
        "evidence_submitted" | "discharge_applied" => "in_verification",
        "breach" => "failed",
        "discharged" | "in_compliance" => "proven",
        "waived" | "not_triggered" => "not_required",
        _ => "to_prove",
    }
}

const UNPROVEN: &[&str] = &["to_prove", "in_verification", "failed"];

#[derive(FromRow)]
struct Row {
    id: String,
    permit_id: String,
    permit_reference: String,
    permit_type_code: String,
    number: String,
    text: String,
    evidence_required: String,
    trigger: String,
    due_date: Option<String>,
    topic: String,
    responsible_party: String,
    owner_user_id: Option<String>,
    status: String,
}

#[derive(Serialize)]
struct Check {
    condition_id: String,
    permit_id: String,
    permit_reference: String,
    permit_type_code: String,
    number: String,
    requirement: String,
    evidence_required: String,
    trigger: String,
    due_date: Option<String>,
    topic: String,
    responsible_party: String,
    owner_user_id: Option<String>,
    condition_state: String,
    check_state: &'static str,
    blocks_start: bool,
}

#[derive(Default, Serialize)]
struct Summary {
    total: usize,
    proven: usize,
    unproven: usize,
    failed: usize,
    blocks_start: usize,
}

#[derive(Serialize)]
struct Answer {
    available: bool,
    reason: &'static str,
    items: Vec<Check>,
    summary: Summary,
}

pub(crate) async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let mut rows: Vec<Row> = sqlx::query_as(
        "SELECT c.id, c.permit_id, p.reference AS permit_reference, p.permit_type_code, c.number, c.text, \
         c.evidence_required, c.trigger, c.due_date::text AS due_date, c.topic, c.responsible_party, \
         c.owner_user_id, c.status \
         FROM oe_permits_condition c JOIN oe_permits_permit p ON p.id = c.permit_id AND p.project_id = c.project_id \
         WHERE c.project_id = $1 AND c.confirmed AND c.status <> 'superseded' \
         ORDER BY c.permit_id, c.number, c.created_at",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await?;
    // Python sorts by code point, whatever the collation of the database.
    rows.sort_by(|a, b| (&a.permit_reference, &a.number).cmp(&(&b.permit_reference, &b.number)));
    let mut summary = Summary::default();
    let items: Vec<Check> = rows
        .into_iter()
        .map(|row| {
            let state = check_state(&row.status);
            let blocks = row.trigger == "before_start" && UNPROVEN.contains(&state);
            summary.total += 1;
            summary.proven += usize::from(state == "proven");
            summary.unproven += usize::from(UNPROVEN.contains(&state));
            summary.failed += usize::from(state == "failed");
            summary.blocks_start += usize::from(blocks);
            Check {
                condition_id: row.id,
                permit_id: row.permit_id,
                permit_reference: row.permit_reference,
                permit_type_code: row.permit_type_code,
                number: row.number,
                requirement: row.text,
                evidence_required: row.evidence_required,
                trigger: row.trigger,
                due_date: row.due_date,
                topic: row.topic,
                responsible_party: row.responsible_party,
                owner_user_id: row.owner_user_id,
                condition_state: row.status,
                check_state: state,
                blocks_start: blocks,
            }
        })
        .collect();
    Reply::json(&Answer { available: true, reason: "", items, summary })
}
