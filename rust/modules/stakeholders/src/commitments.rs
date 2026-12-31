//! What was promised to stakeholders, and what the caller may do with each promise.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};
use time::{Date, OffsetDateTime};

use crate::{
    framework::{COMMITMENT, Context, NAMED, context},
    mandates,
    organisation::{date, organisation, today},
    page,
};

#[derive(FromRow)]
pub(crate) struct Commitment {
    id: Id,
    pub code: String,
    stakeholder_ids: Stored<Option<Vec<Value>>>,
    source_kind: String,
    source_ref: String,
    source_snapshot: Stored<Option<Record>>,
    text: String,
    category: String,
    pub owner_user_id: Option<Id>,
    pub due_date: Option<Date>,
    verification: String,
    cost_estimate: Option<String>,
    currency: String,
    release_item_id: Option<Id>,
    task_id: Option<Id>,
    risk_id: Option<Id>,
    requirement_id: Option<Id>,
    pub status: String,
    decision_ref: Stored<Option<Record>>,
    approval_instance_id: Option<Id>,
    pending_target: Option<String>,
    withdraw_rationale: String,
    pub breach_rationale: String,
    communicated: Option<String>,
    loop_not_required_rationale: String,
}

const COMMITMENTS: &str = "\
    SELECT id, code, stakeholder_ids::text AS stakeholder_ids, source_kind, source_ref, \
           source_snapshot::text AS source_snapshot, text, category, owner_user_id, due_date, verification, \
           cost_estimate::text AS cost_estimate, currency, release_item_id, task_id, risk_id, requirement_id, status, \
           decision_ref::text AS decision_ref, approval_instance_id, pending_target, withdraw_rationale, \
           breach_rationale, loop_not_required_rationale, \
           replace(to_char(communicated_back_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
                   '.000000+', '+') AS communicated \
      FROM oe_stakeholders_commitment WHERE project_id = $1 AND ($2::text IS NULL OR id = $2) ORDER BY code";

pub(crate) async fn commitments(ctx: &Ctx, id: Option<&str>) -> Result<Vec<Commitment>, Stop> {
    commitments_in(&mut *ctx.pool.acquire().await?, ctx.project()?, id).await
}

async fn commitments_in(db: &mut PgConnection, project: &str, id: Option<&str>) -> Result<Vec<Commitment>, Stop> {
    sqlx::query_as(COMMITMENTS).bind(project).bind(id).fetch_all(db).await.map_err(failed)
}

/// The answer to a write. `snapshot` and `cost` are what Python still holds as they were sent.
pub(crate) async fn answer(
    ctx: &Ctx,
    user: &Principal,
    db: &mut PgConnection,
    id: &str,
    snapshot: Option<Record>,
    cost: Option<Option<String>>,
) -> Result<Reply, Stop> {
    let day = OffsetDateTime::now_utc().date();
    let mut row =
        commitments_in(db, ctx.project()?, Some(id)).await?.pop().ok_or(Stop::Forward("a promise not found"))?;
    if let Some(cost) = cost {
        row.cost_estimate = cost;
    }
    let mut made = out(row, &caller(ctx, user, day).await?, day);
    if let Some(snapshot) = snapshot {
        made.source_snapshot = snapshot;
    }
    Reply::json(&made)
}

impl Commitment {
    pub fn overdue(&self, today: Date) -> bool {
        matches!(self.status.as_str(), "proposed" | "agreed" | "in_progress")
            && self.due_date.is_some_and(|due| due < today)
    }

    pub fn open(&self) -> bool {
        matches!(self.status.as_str(), "proposed" | "agreed" | "in_progress" | "breached")
    }
}

#[derive(Serialize)]
struct Out {
    id: Id,
    code: String,
    stakeholder_ids: Vec<Value>,
    source_kind: String,
    source_ref: String,
    source_snapshot: Record,
    text: String,
    category: String,
    owner_user_id: Option<Id>,
    due_date: Option<String>,
    verification: String,
    cost_estimate: Option<String>,
    currency: String,
    release_item_id: Option<Id>,
    task_id: Option<Id>,
    risk_id: Option<Id>,
    requirement_id: Option<Id>,
    status: String,
    overdue: bool,
    decision_ref: Record,
    approval_instance_id: Option<Id>,
    pending_target: Option<String>,
    withdraw_rationale: String,
    breach_rationale: String,
    communicated_back_at: Option<String>,
    loop_not_required_rationale: String,
    can: Value,
}

/// `COMMITMENT_FSM`.
fn leads(from: &str, to: &str) -> bool {
    matches!(
        (from, to),
        ("proposed", "agreed" | "withdrawn")
            | ("agreed", "in_progress" | "fulfilled" | "withdrawn" | "breached")
            | ("in_progress", "fulfilled" | "withdrawn" | "breached")
            | ("fulfilled", "verified" | "in_progress")
            | ("breached", "in_progress" | "fulfilled" | "withdrawn")
    )
}

/// What of the caller and the mandate matters for every commitment of a project.
struct Caller {
    id: String,
    edits: bool,
    /// The decision goes through an approval route.
    routed: bool,
    decides: bool,
    flags: Vec<&'static str>,
}

impl Caller {
    /// `None` when the step is allowed, else the reason why not.
    fn step(&self, row: &Commitment, target: &str) -> Option<&'static str> {
        let owner = row.owner_user_id.as_ref().is_some_and(|owner| owner.0 == self.id);
        if !self.edits {
            return Some("no_permission");
        }
        if row.pending_target.as_ref().is_some_and(|target| !target.is_empty()) {
            return Some("approval_pending");
        }
        if !leads(&row.status, target) {
            return Some("invalid_transition");
        }
        if target == "agreed" && (row.owner_user_id.is_none() || row.due_date.is_none()) {
            return Some("owner_and_due_required");
        }
        if target == "verified" && owner {
            return Some("owner_cannot_verify");
        }
        if !matches!(target, "agreed" | "withdrawn") {
            return None;
        }
        if self.flags.contains(&"mandate_missing") {
            return Some("mandate_missing");
        }
        if self.routed {
            return None;
        }
        if self.flags.contains(&"body_inquorate") {
            return Some("body_inquorate");
        }
        (!self.decides).then_some("not_decider")
    }

    /// `commitment_actions`.
    fn can(&self, row: &Commitment) -> Value {
        let verdict = |reason: Option<&str>| json!({"applies": reason != Some("invalid_transition"), "allowed": reason.is_none(), "reason": reason});
        let mut out = Map::new();
        for target in ["agreed", "in_progress", "fulfilled", "verified", "withdrawn", "breached"] {
            out.insert(target.to_owned(), verdict(self.step(row, target)));
        }
        let edit = if matches!(row.status.as_str(), "verified" | "withdrawn") {
            Some("invalid_transition")
        } else if !self.edits {
            Some("no_permission")
        } else if row.pending_target.as_ref().is_some_and(|target| !target.is_empty()) {
            Some("approval_pending")
        } else {
            None
        };
        out.insert("edit".to_owned(), verdict(edit));
        Value::Object(out)
    }
}

async fn caller(ctx: &Ctx, user: &Principal, day: Date) -> Result<Caller, Stop> {
    let edits = ctx.holds(user, "stakeholders.edit")?;
    let Context { framework, .. } = context(ctx).await?;
    let all = organisation(ctx).await?;
    let decision = framework.decision(COMMITMENT).ok_or(Stop::Forward("a framework without this decision"))?;
    let found = mandates::who_decides(&all.rows, COMMITMENT, "", &all.holders, &all.bodies, day);
    Ok(Caller {
        id: user.id.clone(),
        edits,
        routed: decision.approval_target_kind.as_deref() == Some(COMMITMENT),
        decides: found.voting().contains(user.id.as_str()),
        flags: found.flags,
    })
}

fn out(row: Commitment, caller: &Caller, day: Date) -> Out {
    Out {
        overdue: row.overdue(day),
        can: caller.can(&row),
        id: row.id,
        code: row.code,
        stakeholder_ids: row.stakeholder_ids.0.unwrap_or_default(),
        source_kind: row.source_kind,
        source_ref: row.source_ref,
        source_snapshot: row.source_snapshot.0.unwrap_or_default(),
        text: row.text,
        category: row.category,
        owner_user_id: row.owner_user_id,
        due_date: date(row.due_date),
        verification: row.verification,
        cost_estimate: row.cost_estimate,
        currency: row.currency,
        release_item_id: row.release_item_id,
        task_id: row.task_id,
        risk_id: row.risk_id,
        requirement_id: row.requirement_id,
        status: row.status,
        decision_ref: row.decision_ref.0.unwrap_or_default(),
        approval_instance_id: row.approval_instance_id,
        pending_target: row.pending_target,
        withdraw_rationale: row.withdraw_rationale,
        breach_rationale: row.breach_rationale,
        communicated_back_at: row.communicated,
        loop_not_required_rationale: row.loop_not_required_rationale,
    }
}

pub(crate) async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let (status, wanted) = (ctx.query("status"), ask::id(&ctx, "stakeholder_id")?);
    let late = ask::flag(&ctx, "overdue")?;
    let day = today(&ctx)?;
    let caller = caller(&ctx, &user, day).await?;
    let rows = commitments(&ctx, None).await?.into_iter().map(|row| out(row, &caller, day)).filter(|row| {
        status.is_none_or(|status| row.status == status)
            && wanted.is_none_or(|wanted| row.stakeholder_ids.iter().any(|id| id.as_str() == Some(wanted)))
            && late.is_none_or(|late| row.overdue == late)
    });
    page(&rows.collect::<Vec<_>>())
}

pub(crate) async fn one(ctx: Ctx, user: Principal) -> Outcome {
    let row = commitments(&ctx, Some(ctx.id("commitment_id")?)).await?.pop();
    let row = row.ok_or_else(|| NAMED.not_found(&ctx, "commitment_not_found"))?;
    let day = OffsetDateTime::now_utc().date();
    Reply::json(&out(row, &caller(&ctx, &user, day).await?, day))
}
