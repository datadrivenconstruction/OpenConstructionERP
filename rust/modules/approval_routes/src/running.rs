//! An approval on its way: started, decided, handed to a stand-in and cancelled.
//!
//! Python publishes these events beside the transaction. Here they go out with the commit.

use std::cmp::Ordering;

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Entry, Event, Events, Fields, History, Input, Principal, Refusal, Reply, Stop, Written,
    body::{amount, id, one_of, stripped},
    moment, new_id,
    notice::{Notice, tell_with},
    num::Num,
    permissions::meets,
    stored::failed,
};
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{Approval, TARGET_KINDS, instance_sql, template, with_states};

const WORDED: Stop = Stop::Forward("Python words this refusal");
/// `models.SELF_APPROVAL_FORBIDDEN_KINDS`
const NOT_ONES_OWN: [&str; 1] = ["interface"];
/// `delegation_engine.DEFAULT_MAX_HOPS`
const MOST_HOPS: usize = 5;

fn refuse(status: StatusCode, text: &str) -> Stop {
    Refusal::new(status, text.to_owned()).into()
}

fn unfit(text: &str) -> Stop {
    refuse(StatusCode::UNPROCESSABLE_ENTITY, text)
}

#[derive(FromRow)]
struct Stage {
    id: String,
    ordinal: i32,
    role: Option<String>,
    approver: Option<String>,
    mode: String,
    quorum: Option<i32>,
    least: Option<String>,
    below: Option<String>,
}

fn number(text: Option<&str>) -> Result<Option<Num>, Stop> {
    text.map(|text| Num::read(text)?.ok_or(Stop::Forward("an amount that is no number"))).transpose()
}

impl Stage {
    /// `step_applies`: the lower limit belongs to the band, the upper one does not.
    fn applies(&self, amount: Option<Num>) -> Result<bool, Stop> {
        let Some(amount) = amount else { return Ok(true) };
        if let Some(least) = number(self.least.as_deref())?
            && amount.compare(least)? == Ordering::Less
        {
            return Ok(false);
        }
        Ok(match number(self.below.as_deref())? {
            Some(below) => amount.compare(below)? == Ordering::Less,
            None => true,
        })
    }

    /// `min_approvals_to_clear`
    fn needs(&self) -> i32 {
        let quorum = self.quorum.filter(|quorum| *quorum >= 1);
        match (self.approver.is_some(), self.mode.as_str()) {
            (true, _) | (_, "any") => 1,
            (_, "majority") => quorum.map_or(2, |quorum| quorum / 2 + 1),
            _ => quorum.unwrap_or(2),
        }
    }

    /// `step_cleared` for a step that a role decides.
    fn cleared(&self, votes: &Votes) -> bool {
        let quorum = self.quorum.filter(|quorum| *quorum >= 1).map(i64::from);
        match (self.mode.as_str(), quorum) {
            ("any", _) => votes.approved >= 1,
            ("majority", Some(quorum)) => votes.people * 2 > quorum && votes.rejected == 0,
            ("majority", None) => {
                let acted = votes.approved + votes.rejected;
                acted >= 2 && votes.approved * 2 > acted
            }
            (_, quorum) => votes.people >= quorum.unwrap_or(2) && votes.rejected == 0,
        }
    }
}

#[derive(FromRow)]
struct Votes {
    approved: i64,
    rejected: i64,
    /// How many different people approved.
    people: i64,
}

async fn stages(change: &mut Change, route: &str) -> Result<Vec<Stage>, Stop> {
    sqlx::query_as(
        "SELECT id::text AS id, ordinal, approver_role::text AS role, approver_user_id::text AS approver, \
         mode::text AS mode, required_approver_count AS quorum, amount_min::text AS least, \
         amount_max::text AS below FROM oe_approval_routes_step WHERE route_id = $1 ORDER BY ordinal",
    )
    .bind(route)
    .fetch_all(change.db())
    .await
    .map_err(failed)
}

/// The steps that take part in routing the amount, and those its bands leave out.
fn split(stages: &[Stage], amount: Option<Num>) -> Result<(Vec<i32>, Vec<i32>), Stop> {
    let (mut taken, mut skipped) = (Vec::new(), Vec::new());
    for stage in stages {
        if stage.applies(amount)? { taken.push(stage.ordinal) } else { skipped.push(stage.ordinal) }
    }
    Ok((taken, skipped))
}

/// An approval as it is when it is locked.
#[derive(FromRow)]
struct Running {
    id: String,
    route: String,
    kind: String,
    target: String,
    ordinal: i32,
    status: String,
    starter: Option<String>,
    assignee: Option<String>,
    amount: Option<String>,
}

/// Lock the approval of the path and check that the user may open the project of its route.
async fn locked(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(Running, Option<String>), Stop> {
    let found: Option<Running> = sqlx::query_as(
        "SELECT id::text AS id, route_id::text AS route, target_kind::text AS kind, target_id::text AS target, \
         current_step_ordinal AS ordinal, status::text AS status, started_by::text AS starter, \
         current_assignee_user_id::text AS assignee, amount::text AS amount \
         FROM oe_approval_routes_instance WHERE id = $1 FOR UPDATE",
    )
    .bind(ctx.id("instance_id")?)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let found = found.ok_or(WORDED)?;
    let route = template(ctx, user, &found.route).await?;
    if found.status != "pending" {
        return Err(WORDED);
    }
    Ok((found, route.project_id.map(|project| project.0)))
}

async fn answer(change: &mut Change, id: &str, skipped: Vec<i32>) -> Result<Approval, Stop> {
    let row: Approval = sqlx::query_as(instance_sql!("oe_approval_routes_instance", " WHERE id = $1"))
        .bind(id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let mut row = with_states(change.db(), vec![row]).await?.pop().ok_or(WORDED)?;
    row.skipped_step_ordinals = skipped;
    Ok(row)
}

fn logged(id: &str, action: &'static str, metadata: Value) -> Entry {
    Entry::of(Activity {
        entity_type: "approval_instance",
        entity_id: id.to_owned(),
        action,
        module: Some("approval_routes"),
        metadata: match metadata {
            Value::Object(fields) => fields,
            _ => Map::new(),
        },
    })
}

fn event(name: &'static str, id: &str, data: Value) -> Event {
    Event { name, source_module: "approval_routes", object: format!("approval_instance:{id}"), data }
}

/// `InstanceCreate`
pub(crate) struct Start {
    route: String,
    kind: String,
    target: String,
    amount: Option<Num>,
    currency: Option<String>,
}

/// From zero to 1e15, with at most the six places the schema lets through.
fn routed(value: &Value) -> Option<Num> {
    let most = Num::new(10u128.pow(15), 0);
    amount(value).filter(|sent| {
        !sent.is_negative() && sent.places() <= 6 && sent.compare(most).is_ok_and(|order| order != Ordering::Greater)
    })
}

impl Input for Start {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            route: fields.get("route_id", id)?.required()?,
            kind: fields.get("target_kind", one_of(&TARGET_KINDS))?.required()?,
            target: fields.get("target_id", id)?.required()?,
            amount: fields.get("amount", routed)?.optional(),
            currency: fields.get("amount_currency", stripped(0, 3))?.optional(),
        })
    }
}

/// `_routed_amount`: an order is worth what it says itself, whatever the request claims.
async fn worth(change: &mut Change, new: &Start) -> Result<(Option<Num>, Option<String>, &'static str), Stop> {
    let code = |text: &str| Some(text.trim().to_uppercase()).filter(|code| !code.is_empty());
    if new.kind == "purchase_order" {
        let order: Option<(Option<String>, Option<String>)> = sqlx::query_as(
            "SELECT amount_subtotal::text, currency_code::text FROM oe_procurement_po WHERE id = $1 FOR SHARE",
        )
        .bind(&new.target)
        .fetch_optional(change.db())
        .await?;
        if let Some((value, currency)) = order {
            let value = value.filter(|value| !value.is_empty());
            let currency = currency.as_deref().and_then(code);
            if currency.as_ref().is_some_and(|code| code.chars().count() > 3) {
                return Err(Stop::Forward("a currency that does not fit the column"));
            }
            return Ok((number(Some(value.as_deref().unwrap_or("0")))?, currency, "purchase_order"));
        }
    }
    Ok(match new.amount {
        Some(amount) => (Some(amount), new.currency.as_deref().and_then(code), "request"),
        None => (None, None, "none"),
    })
}

pub(crate) async fn start(ctx: Ctx, user: Principal, new: Start, mut change: Change) -> Result<Written, Stop> {
    let route = template(&ctx, &user, &new.route).await?;
    if !route.is_active {
        return Err(unfit("Route is not active"));
    }
    if route.target_kind != new.kind {
        return Err(WORDED);
    }
    let stages = stages(&mut change, &new.route).await?;
    if stages.is_empty() {
        return Err(unfit("Route has no steps"));
    }
    let (amount, currency, source) = worth(&mut change, &new).await?;
    let (taken, skipped) = split(&stages, amount)?;
    let first = *taken.first().ok_or(WORDED)?;
    // Python lets two requests at once both start one.
    sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))")
        .bind(format!("approval:{}:{}", new.kind, new.target))
        .execute(change.db())
        .await?;
    let runs: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_approval_routes_instance \
         WHERE target_kind = $1 AND target_id = $2 AND status = 'pending')",
    )
    .bind(&new.kind)
    .bind(&new.target)
    .fetch_one(change.db())
    .await?;
    if runs {
        return Err(refuse(StatusCode::CONFLICT, "An approval workflow is already pending on this target"));
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_approval_routes_instance (id, created_at, updated_at, route_id, target_kind, target_id, \
         current_step_ordinal, status, started_at, started_by, amount, amount_currency) \
         SELECT $1, t, t, $2, $3, $4, $5, 'pending', t, $6, $7::text::numeric, $8 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.route)
    .bind(&new.kind)
    .bind(&new.target)
    .bind(first)
    .bind(&user.id)
    .bind(amount.map(|amount| amount.to_string()))
    .bind(&currency)
    .execute(change.db())
    .await?;
    let amount = amount.map(|amount| amount.to_string());
    let mut entry = logged(
        &id,
        "started",
        json!({
            "route_id": new.route,
            "target_kind": new.kind,
            "target_id": new.target,
            "step_count": stages.len(),
            "amount": amount,
            "amount_currency": currency,
            "amount_source": source,
            "applicable_step_ordinals": taken,
            "skipped_step_ordinals": skipped,
        }),
    );
    entry.to = Some("pending".into());
    let data = json!({
        "instance_id": id,
        "route_id": new.route,
        "target_kind": new.kind,
        "target_id": new.target,
        "step_count": stages.len(),
        "status": "pending",
    });
    let mut row = answer(&mut change, &id, skipped).await?;
    // Python answers the amount as it was sent, before the column cuts its places.
    row.amount = amount;
    let told = Events::Send(vec![event("approval_routes.instance.started", &id, data)]);
    Ok(change.done(Reply::json(&row)?.created(), History::Full(Box::new(entry)), told))
}

/// `eligible_deciders`: the named approver and whoever stands in at the end of the chain. A hand-off for
/// the project goes before one for every project.
fn deciders(named: &str, hands: &[(String, String, bool)]) -> Vec<String> {
    let taker = |giver: &str| {
        let of = |scoped: bool| hands.iter().find(move |(from, _, own)| from == giver && *own == scoped);
        of(true).or_else(|| of(false)).map(|(_, to, _)| to.as_str())
    };
    let mut seen = vec![named];
    while seen.len() <= MOST_HOPS
        && let Some(next) = taker(seen[seen.len() - 1])
        && !seen.contains(&next)
    {
        seen.push(next);
    }
    let last = seen[seen.len() - 1];
    let mut people = vec![named.to_owned()];
    if last != named {
        people.push(last.to_owned());
    }
    people
}

/// `entitled_deciders`: the people who may decide the step. None: whoever has its role.
async fn entitled(
    change: &mut Change,
    running: &Running,
    stage: &Stage,
    project: Option<&str>,
) -> Result<Option<Vec<String>>, Stop> {
    if let Some(assignee) = &running.assignee {
        return Ok(Some(vec![assignee.clone()]));
    }
    let Some(named) = &stage.approver else { return Ok(None) };
    let hands: Vec<(String, String, bool)> = sqlx::query_as(
        "SELECT delegator_user_id::text, delegate_user_id::text, project_id IS NOT NULL \
         FROM oe_approval_routes_delegation WHERE is_active AND (starts_at IS NULL OR starts_at <= clock_timestamp()) \
         AND (ends_at IS NULL OR ends_at >= clock_timestamp()) AND (project_id IS NULL OR project_id = $1)",
    )
    .bind(project)
    .fetch_all(change.db())
    .await?;
    Ok(Some(deciders(named, &hands)))
}

/// `DecisionSubmit`
pub(crate) struct Decision {
    step: String,
    decision: String,
    comment: Option<String>,
}

impl Input for Decision {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            step: fields.get("step_id", id)?.required()?,
            decision: fields.get("decision", one_of(&["approved", "rejected"]))?.required()?,
            comment: fields.get("comment", stripped(0, 2000))?.optional(),
        })
    }
}

/// Where an approval stands after a decision.
enum After {
    Waiting,
    Next(i32),
    Ended(&'static str),
}

pub(crate) async fn decide(ctx: Ctx, user: Principal, new: Decision, mut change: Change) -> Result<Written, Stop> {
    let (running, project) = locked(&ctx, &user, &mut change).await?;
    let stages = stages(&mut change, &running.route).await?;
    let stage = stages
        .iter()
        .find(|stage| stage.id == new.step)
        .ok_or_else(|| unfit("Step does not belong to this instance's route"))?;
    if stage.ordinal != running.ordinal {
        return Err(WORDED);
    }
    let forbidden = |text: &str| Err(refuse(StatusCode::FORBIDDEN, text));
    let people = entitled(&mut change, &running, stage, project.as_deref()).await?;
    match (&people, stage.role.as_deref().filter(|role| !role.is_empty())) {
        (Some(people), _) if !people.contains(&user.id) => {
            return forbidden(if running.assignee.is_some() {
                "Not the assigned approver for this step"
            } else {
                "Not the named approver for this step"
            });
        }
        (None, Some(role)) if !meets(&user.role, role) => {
            return forbidden("Caller role does not satisfy the approver role for this step");
        }
        _ => {}
    }
    let approved = new.decision == "approved";
    if approved && NOT_ONES_OWN.contains(&running.kind.as_str()) && running.starter.as_ref() == Some(&user.id) {
        return forbidden("The person who started this approval cannot approve it");
    }
    let amount = number(running.amount.as_deref())?;
    let (taken, skipped) = split(&stages, amount)?;

    let decided: Option<String> = sqlx::query_scalar(concat!(
        "INSERT INTO oe_approval_routes_step_state AS s (id, created_at, updated_at, instance_id, step_id, \
         approver_user_id, decision, comment, decided_at) SELECT $1, t, t, $2, $3, $4, $5, $6, t \
         FROM clock_timestamp() t ON CONFLICT DO NOTHING RETURNING ",
        moment!("s.decided_at")
    ))
    .bind(new_id())
    .bind(&running.id)
    .bind(&stage.id)
    .bind(&user.id)
    .bind(&new.decision)
    .bind(&new.comment)
    .fetch_optional(change.db())
    .await?;
    let decided = decided
        .ok_or_else(|| refuse(StatusCode::CONFLICT, "Decision already recorded for this approver on this step"))?;

    let after = if approved {
        // One of the people who may decide has just approved, which clears a step that names them.
        let cleared = people.is_some() || {
            let votes: Votes = sqlx::query_as(
                "SELECT count(*) FILTER (WHERE decision = 'approved') AS approved, \
                 count(*) FILTER (WHERE decision = 'rejected') AS rejected, \
                 count(DISTINCT coalesce(approver_user_id, '')) FILTER (WHERE decision = 'approved') AS people \
                 FROM oe_approval_routes_step_state WHERE instance_id = $1 AND step_id = $2",
            )
            .bind(&running.id)
            .bind(&stage.id)
            .fetch_one(change.db())
            .await?;
            stage.cleared(&votes)
        };
        match taken.iter().find(|ordinal| **ordinal > stage.ordinal) {
            _ if !cleared => After::Waiting,
            Some(next) => After::Next(*next),
            None => After::Ended("approved"),
        }
    } else {
        After::Ended("rejected")
    };
    let (status, ordinal) = match after {
        After::Waiting => ("pending", running.ordinal),
        After::Next(ordinal) => ("pending", ordinal),
        After::Ended(status) => (status, running.ordinal),
    };
    if !matches!(after, After::Waiting) {
        sqlx::query(
            "UPDATE oe_approval_routes_instance SET status = $2, current_step_ordinal = $3, \
             completed_at = CASE WHEN $2 = 'pending' THEN completed_at ELSE $4::text::timestamptz END, \
             current_assignee_user_id = NULL, updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(&running.id)
        .bind(status)
        .bind(ordinal)
        .bind(&decided)
        .execute(change.db())
        .await?;
    }

    let told = |name, status: &str| {
        let data = json!({
            "instance_id": running.id,
            "route_id": running.route,
            "target_kind": running.kind,
            "target_id": running.target,
            "decision": new.decision,
            "step_id": stage.id,
            "step_ordinal": stage.ordinal,
            "decided_by": user.id,
            "comment": new.comment,
            "status": status,
        });
        event(name, &running.id, data)
    };
    let advanced = || told("approval_routes.instance.advanced", "pending");
    let events = match after {
        After::Waiting => Events::Silent("the step still waits for others"),
        After::Next(_) => Events::Send(vec![advanced()]),
        After::Ended("approved") => {
            Events::Send(vec![advanced(), told("approval_routes.instance.completed", "approved")])
        }
        After::Ended(_) => Events::Send(vec![told("approval_routes.instance.rejected", "rejected")]),
    };
    let mut entry = logged(
        &running.id,
        "decision",
        json!({
            "step_id": stage.id,
            "step_ordinal_before": running.ordinal,
            "step_ordinal_after": ordinal,
            "decision": new.decision,
            "target_kind": running.kind,
            "target_id": running.target,
        }),
    );
    entry.from = Some(running.status.clone());
    entry.to = Some(status.into());
    entry.reason.clone_from(&new.comment);
    let row = answer(&mut change, &running.id, skipped).await?;
    Ok(change.done(Reply::json(&row)?, History::Full(Box::new(entry)), events))
}

/// `CancelInstance`
pub(crate) struct Cancel(Option<String>);

impl Input for Cancel {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("reason", stripped(0, 500))?.optional()))
    }
}

pub(crate) async fn cancel(
    ctx: Ctx,
    user: Principal,
    Cancel(reason): Cancel,
    mut change: Change,
) -> Result<Written, Stop> {
    let (running, _) = locked(&ctx, &user, &mut change).await?;
    let stages = stages(&mut change, &running.route).await?;
    let (_, skipped) = split(&stages, number(running.amount.as_deref())?)?;
    sqlx::query(
        "UPDATE oe_approval_routes_instance SET status = 'cancelled', completed_at = clock_timestamp(), \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&running.id)
    .execute(change.db())
    .await?;
    let about = json!({ "target_kind": running.kind, "target_id": running.target });
    let mut entry = logged(&running.id, "cancelled", about);
    entry.from = Some(running.status);
    entry.to = Some("cancelled".into());
    entry.reason.clone_from(&reason);
    let data = json!({
        "instance_id": running.id,
        "route_id": running.route,
        "target_kind": running.kind,
        "target_id": running.target,
        "reason": reason,
        "status": "cancelled",
        "cancelled_by": user.id,
    });
    let events = Events::Send(vec![event("approval_routes.instance.cancelled", &running.id, data)]);
    let row = answer(&mut change, &running.id, skipped).await?;
    Ok(change.done(Reply::json(&row)?, History::Full(Box::new(entry)), events))
}

/// `ReassignInstance`
pub(crate) struct Reassignment {
    to: String,
    reason: Option<String>,
}

impl Input for Reassignment {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            to: fields.get("to_user_id", id)?.required()?,
            reason: fields.get("reason", stripped(0, 500))?.optional(),
        })
    }
}

/// `_user_can_access_project`, which asks about somebody else than the caller.
const MAY_OPEN: &str = "SELECT EXISTS (SELECT 1 FROM oe_projects_project p JOIN oe_users_user u ON u.id = $2 \
     WHERE p.id = $1 AND (p.owner_id = u.id OR u.role = 'admin' \
        OR EXISTS (SELECT 1 FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                    WHERE t.project_id = p.id AND m.user_id = u.id) \
        OR EXISTS (SELECT 1 FROM oe_legal_entities_member c WHERE c.user_id = u.id \
                    AND c.legal_entity_id = COALESCE(p.legal_entity_id, \
                        (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)))))";

pub(crate) async fn reassign(
    ctx: Ctx,
    user: Principal,
    new: Reassignment,
    mut change: Change,
) -> Result<Written, Stop> {
    let (running, project) = locked(&ctx, &user, &mut change).await?;
    let stages = stages(&mut change, &running.route).await?;
    let stage = stages.iter().find(|stage| stage.ordinal == running.ordinal);
    if stage.is_some_and(|stage| stage.needs() > 1) {
        return Err(WORDED);
    }
    if running.starter.as_ref() == Some(&new.to) {
        return Err(unfit("A step cannot be reassigned to the person who started the approval"));
    }
    if !user.is_admin() && !ctx.holds(&user, "approval_routes.manage")? {
        let allowed = match stage {
            None => false,
            Some(stage) => match entitled(&mut change, &running, stage, project.as_deref()).await? {
                Some(people) => people.contains(&user.id),
                None => stage.role.as_deref().is_some_and(|role| !role.is_empty() && meets(&user.role, role)),
            },
        };
        if !allowed {
            return Err(refuse(
                StatusCode::FORBIDDEN,
                "Only the current approver of this step or a manager can reassign it",
            ));
        }
    }
    let fits: bool = match &project {
        Some(project) => sqlx::query_scalar(MAY_OPEN).bind(project).bind(&new.to).fetch_one(change.db()).await?,
        None => {
            let known: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_users_user WHERE id = $1)")
                .bind(&new.to)
                .fetch_one(change.db())
                .await?;
            if !known {
                return Err(Stop::Forward("a stand-in who is no user, which the database refuses"));
            }
            true
        }
    };
    if !fits {
        return Err(unfit("Assignee does not have access to this route's project"));
    }
    if running.assignee.as_ref() != Some(&new.to) {
        sqlx::query(
            "UPDATE oe_approval_routes_instance SET current_assignee_user_id = $2, updated_at = clock_timestamp() \
             WHERE id = $1",
        )
        .bind(&running.id)
        .bind(&new.to)
        .execute(change.db())
        .await?;
    }
    let mut entry = logged(
        &running.id,
        "reassigned",
        json!({
            "step_ordinal": running.ordinal,
            "from_assignee": running.assignee,
            "to_assignee": new.to,
            "target_kind": running.kind,
            "target_id": running.target,
        }),
    );
    entry.reason = new.reason;
    let mut words = Map::new();
    words.insert("target_kind".into(), running.kind.clone().into());
    words.insert("step_ordinal".into(), running.ordinal.into());
    let mut metadata = Map::new();
    metadata.insert("step_ordinal".into(), running.ordinal.into());
    let notice = Notice {
        kind: "approval_reassigned",
        about: ("approval_instance", &running.id),
        title: "notifications.approval.reassigned.title",
        body: "notifications.approval.reassigned.body",
        words,
        link: Some("/governance?tab=approvals".into()),
    };
    let message = tell_with(change.db(), &new.to, notice, metadata).await?;
    let data = json!({
        "id": running.id,
        "project_id": project,
        "target_kind": running.kind,
        "target_id": running.target,
        "step_ordinal": running.ordinal,
        "to_assignee": new.to,
    });
    let events = Events::Send(vec![message, event("approval.reassigned", &running.id, data)]);
    let (_, skipped) = split(&stages, number(running.amount.as_deref())?)?;
    let row = answer(&mut change, &running.id, skipped).await?;
    Ok(change.done(Reply::json(&row)?, History::Full(Box::new(entry)), events))
}

#[cfg(test)]
mod tests {
    use super::{Num, Stage, Votes, deciders, split};

    fn stage(ordinal: i32, mode: &str, quorum: Option<i32>, band: (Option<&str>, Option<&str>)) -> Stage {
        Stage {
            id: String::new(),
            ordinal,
            role: Some("editor".into()),
            approver: None,
            mode: mode.into(),
            quorum,
            least: band.0.map(str::to_owned),
            below: band.1.map(str::to_owned),
        }
    }

    #[test]
    fn a_band_holds_its_lower_limit_and_not_its_upper_one() {
        let stages = [
            stage(1, "any", None, (None, Some("1000.00"))),
            stage(2, "any", None, (Some("1000.00"), None)),
            stage(3, "any", None, (None, None)),
        ];
        let at = |amount: Option<u128>| split(&stages, amount.map(|amount| Num::new(amount, 0))).ok();
        assert_eq!(at(Some(1000)), Some((vec![2, 3], vec![1])));
        assert_eq!(at(Some(999)), Some((vec![1, 3], vec![2])));
        assert_eq!(at(None), Some((vec![1, 2, 3], vec![])));
    }

    #[test]
    fn a_step_waits_for_as_many_as_it_needs() {
        let votes = |approved, rejected| Votes { approved, rejected, people: approved };
        let of = |mode, quorum| stage(1, mode, quorum, (None, None));
        assert!(of("any", None).cleared(&votes(1, 1)));
        assert!(!of("all", None).cleared(&votes(1, 0)) && of("all", None).cleared(&votes(2, 0)));
        assert!(of("all", Some(1)).cleared(&votes(1, 0)) && !of("all", Some(1)).cleared(&votes(1, 1)));
        assert!(!of("majority", Some(4)).cleared(&votes(2, 0)) && of("majority", Some(3)).cleared(&votes(2, 0)));
        assert!(of("majority", None).cleared(&votes(2, 1)) && !of("majority", None).cleared(&votes(1, 1)));
        assert_eq!([of("majority", Some(4)).needs(), of("all", None).needs(), of("any", Some(9)).needs()], [3, 2, 1]);
    }

    #[test]
    fn a_hand_off_is_followed_to_its_end() {
        let hand = |from: &str, to: &str, own| (from.to_owned(), to.to_owned(), own);
        let hands = [hand("a", "x", false), hand("a", "b", true), hand("b", "c", false)];
        assert_eq!(deciders("a", &hands), ["a", "c"]);
        assert_eq!(deciders("q", &hands), ["q"]);
        assert_eq!(deciders("a", &[hand("a", "b", false), hand("b", "a", false)]), ["a", "b"]);
    }
}
