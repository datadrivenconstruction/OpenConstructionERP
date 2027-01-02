//! The writes on a gate: planning, preparation, review, the checks of the areas, resume and reopen.

use oe_core::{
    Change, Ctx, Entry, Event, Events, Fields, History, Input, Principal, Reply, Stop, Written, approval,
    body::{day, flag, id, one_of, stripped, text},
    json::dumps,
    new_id,
    stored::{Id, Record, Stored, failed},
    write::Update,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;
use time::Date;

use crate::common::{
    self, Area, FROZEN, GATE_ROUTE, Gate, Model, UNDECIDED, audit, between, event, moved, not_found, unfit,
};

const NOT_PUBLISHED: &str = "Python publishes no event";

fn done(change: Change, reply: Reply, rows: Vec<Entry>, events: Vec<Event>) -> Written {
    change.done(reply, History::Each(rows), Events::Send(events))
}

fn gate_object(gate: &str) -> String {
    format!("governance_gate:{gate}")
}

/// The gate as the table has it after the change, with its label and day.
async fn answer(ctx: &Ctx, change: &mut Change, gate: &str) -> Result<Reply, Stop> {
    let row = common::gate(ctx, change.db(), gate, false).await?;
    let catalogue = common::of_project(ctx, change.db()).await?;
    let out = common::gates_out(change.db(), vec![row], catalogue.as_deref()).await?;
    Reply::json(out.first().ok_or(Stop::Forward("a gate that is gone"))?)
}

/// `GovernanceGate` counts its versions: every change of a row takes the next one.
async fn save(change: &mut Change, gate: &Gate, mut update: Update) -> Result<(), Stop> {
    if update.changes() {
        update.put("version", gate.version.checked_add(1).ok_or(Stop::Forward("a worn out gate"))?, "");
        update.run(&gate.id.0, change.db()).await?;
    }
    Ok(())
}

async fn move_to(change: &mut Change, gate: &mut Gate, status: &str) -> Result<(), Stop> {
    let mut update = Update::new("oe_governance_gate");
    update.set("status", &gate.status, status.to_owned());
    save(change, gate, update).await?;
    gate.version += 1;
    status.clone_into(&mut gate.status);
    Ok(())
}

// ── planning ──

pub struct Plan {
    target: Option<Option<Date>>,
    activity: Option<Option<String>>,
}

impl Input for Plan {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            target: fields.get("target_date", day)?.sent(),
            activity: fields.get("schedule_activity_id", id)?.sent(),
        })
    }
}

pub async fn plan_gate(ctx: Ctx, _: Principal, sent: Plan, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    common::require_model(&ctx, change.db(), false).await?;
    let gate = common::gate(&ctx, change.db(), ctx.id("gate_id")?, true).await?;
    if gate.historic {
        return Err(common::conflict(&ctx, "gate_historic"));
    }
    let old = gate.schedule_activity_id.as_ref().map(|id| id.0.clone());
    let (mut activity, mut target) = (old.clone(), gate.target_date.clone());
    if let Some(new) = sent.activity {
        if let Some(new) = &new {
            let found: bool = sqlx::query_scalar(
                "SELECT EXISTS (SELECT 1 FROM oe_schedule_activity a JOIN oe_schedule_schedule s \
                   ON s.id = a.schedule_id WHERE a.id = $1 AND s.project_id = $2)",
            )
            .bind(new)
            .bind(&project)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
            if !found {
                return Err(unfit(&ctx, "activity_not_in_project"));
            }
            target.clear();
        }
        activity = new;
    }
    if let Some(day) = sent.target {
        if day.is_some() && activity.is_some() {
            return Err(unfit(&ctx, "target_date_owned_by_schedule"));
        }
        target = day.map(|day| day.to_string()).unwrap_or_default();
    }
    let mut update = Update::new("oe_governance_gate");
    update.set("schedule_activity_id", &old, activity.clone());
    update.set("target_date", &gate.target_date, target.clone());
    save(&mut change, &gate, update).await?;
    let entry = Entry {
        before: Some(json!({"schedule_activity_id": old, "target_date": gate.target_date})),
        after: Some(json!({"schedule_activity_id": activity, "target_date": target})),
        ..audit("governance_gate", &gate.id.0, "planned", json!({}))
    };
    let reply = answer(&ctx, &mut change, &gate.id.0).await?;
    Ok(change.done(reply, History::Each(vec![entry]), Events::Silent(NOT_PUBLISHED)))
}

// ── checks ──

/// `_ensure_checks`: a row for every area that has none in this attempt.
async fn ensure_checks(change: &mut Change, project: &str, gate: &Gate) -> Result<(), Stop> {
    let areas = common::areas(change.db(), project, false).await?;
    let have: Vec<String> =
        sqlx::query_scalar("SELECT area_id FROM oe_governance_check WHERE gate_id = $1 AND attempt_no = $2")
            .bind(&gate.id.0)
            .bind(gate.attempt_no)
            .fetch_all(change.db())
            .await
            .map_err(failed)?;
    for area in areas {
        if !have.contains(&area.id.0) {
            add_check(change, project, gate, &area.id.0).await?;
        }
    }
    Ok(())
}

async fn add_check(change: &mut Change, project: &str, gate: &Gate, area: &str) -> Result<String, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_governance_check (id, created_at, updated_at, project_id, gate_id, attempt_no, area_id, \
         status, rag, note, confirmed_revisions, stale, na_rationale, criteria) \
         SELECT $1, t, t, $2, $3, $4, $5, 'not_assessed', '', '', '{}'::json, false, '', '{}'::json \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(&gate.id.0)
    .bind(gate.attempt_no)
    .bind(area)
    .execute(change.db())
    .await
    .map_err(failed)?;
    Ok(id)
}

pub async fn prepare_gate(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let model = common::require_model(&ctx, change.db(), false).await?;
    let mut gate = common::gate(&ctx, change.db(), ctx.id("gate_id")?, true).await?;
    let refusal = if gate.historic {
        Some("gate_historic")
    } else if model.stopped {
        Some("project_stopped")
    } else {
        (gate.status != "not_started").then_some("invalid_transition")
    };
    if let Some(code) = refusal {
        return Err(common::conflict(&ctx, code));
    }
    let row = moved(
        "governance_gate",
        &gate.id.0,
        ("not_started", "in_preparation"),
        "preparation started",
        &project,
        None,
        &[],
    );
    move_to(&mut change, &mut gate, "in_preparation").await?;
    ensure_checks(&mut change, &project, &gate).await?;
    let reply = answer(&ctx, &mut change, &gate.id.0).await?;
    Ok(change.done(reply, History::Each(vec![row]), Events::Silent(NOT_PUBLISHED)))
}

pub async fn submit_gate(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let model = common::require_model(&ctx, change.db(), false).await?;
    let mut gate = common::gate(&ctx, change.db(), ctx.id("gate_id")?, true).await?;
    if model.stopped {
        return Err(common::conflict(&ctx, "project_stopped"));
    }
    if gate.historic || !["not_started", "in_preparation"].contains(&gate.status.as_str()) {
        return Err(common::conflict(&ctx, "invalid_transition"));
    }
    if model.current_phase.as_deref() != Some(gate.from_phase.as_str()) {
        return Err(common::conflict(&ctx, "gate_out_of_order"));
    }
    let Some(route) = common::pinned_route(change.db(), &model, GATE_ROUTE).await? else {
        return Err(unfit(&ctx, "no_decision_route"));
    };
    let mut before = Vec::new();
    if gate.status == "not_started" {
        before.push(moved(
            "governance_gate",
            &gate.id.0,
            ("not_started", "in_preparation"),
            "preparation started",
            &project,
            None,
            &[],
        ));
        move_to(&mut change, &mut gate, "in_preparation").await?;
    }
    ensure_checks(&mut change, &project, &gate).await?;
    let (started, approval, began) = approval::start(&mut change, &user, &route, GATE_ROUTE, &gate.id.0).await?;
    let after = moved(
        "governance_gate",
        &gate.id.0,
        ("in_preparation", "in_review"),
        "submitted for review",
        &project,
        None,
        &[("attempt_no", gate.attempt_no.into())],
    );
    let mut update = Update::new("oe_governance_gate");
    update.put("approval_instance_id", started.id.clone(), "");
    update.put("status", "in_review".to_owned(), "");
    save(&mut change, &gate, update).await?;
    let submitted = event(
        "project_governance.gate.submitted",
        gate_object(&gate.id.0),
        json!({"project_id": project, "gate_id": gate.id.0}),
    );
    let reply = answer(&ctx, &mut change, &gate.id.0).await?;
    let history = History::Several(vec![History::Each(before), approval, History::Each(vec![after])]);
    Ok(change.done(reply, history, Events::Send(vec![began, submitted])))
}

/// `_next_attempt`: the checks go over to the next attempt, stale when asked.
async fn next_attempt(change: &mut Change, gate: &Gate, carry_stale: bool) -> Result<i32, Stop> {
    let attempt = gate.attempt_no.checked_add(1).ok_or(Stop::Forward("a worn out gate"))?;
    let old: Vec<String> =
        sqlx::query_scalar("SELECT id FROM oe_governance_check WHERE gate_id = $1 AND attempt_no = $2")
            .bind(&gate.id.0)
            .bind(gate.attempt_no)
            .fetch_all(change.db())
            .await
            .map_err(failed)?;
    let mut update = Update::new("oe_governance_gate");
    update.put("attempt_no", attempt, "");
    update.put("approval_instance_id", None::<String>, "");
    save(change, gate, update).await?;
    for id in old {
        sqlx::query(
            "INSERT INTO oe_governance_check (id, created_at, updated_at, project_id, gate_id, attempt_no, area_id, \
             status, rag, note, confirmed_by, confirmed_at, confirmed_revisions, stale, na_rationale, criteria) \
             SELECT $1, t, t, project_id, gate_id, $2, area_id, status, rag, note, confirmed_by, confirmed_at, \
             confirmed_revisions, stale OR $3, na_rationale, criteria \
             FROM oe_governance_check, clock_timestamp() t WHERE id = $4",
        )
        .bind(new_id())
        .bind(attempt)
        .bind(carry_stale)
        .bind(id)
        .execute(change.db())
        .await
        .map_err(failed)?;
    }
    Ok(attempt)
}

/// `_Authority.over` of the latest decision of the gate: its decider, or whom the route entitles.
async fn authority(change: &mut Change, model: &Model, gate: &Gate, user: &str) -> Result<bool, Stop> {
    let decided_by: Option<String> = sqlx::query_scalar(
        "SELECT decided_by FROM oe_governance_decision WHERE project_id = $1 AND gate_id = $2 \
          ORDER BY decided_at DESC, attempt_no DESC LIMIT 1",
    )
    .bind(&model.project_id.0)
    .bind(&gate.id.0)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    Ok(decided_by.as_deref() == Some(user) || common::route_entitled(change.db(), model).await?)
}

pub async fn resume_gate(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let model = common::require_model(&ctx, change.db(), false).await?;
    let mut gate = common::gate(&ctx, change.db(), ctx.id("gate_id")?, true).await?;
    let refusal = if gate.historic {
        Some("gate_historic")
    } else if model.stopped {
        Some("project_stopped")
    } else {
        (gate.status != "on_hold").then_some("gate_not_on_hold")
    };
    if let Some(code) = refusal {
        return Err(common::conflict(&ctx, code));
    }
    if !authority(&mut change, &model, &gate, &user.id).await? {
        return Err(common::forbidden(&ctx, "decider_not_entitled"));
    }
    let row = moved(
        "governance_gate",
        &gate.id.0,
        ("on_hold", "in_preparation"),
        "hold resumed as a new attempt",
        &project,
        None,
        &[("resumed", true.into())],
    );
    move_to(&mut change, &mut gate, "in_preparation").await?;
    next_attempt(&mut change, &gate, false).await?;
    let reply = answer(&ctx, &mut change, &gate.id.0).await?;
    Ok(change.done(reply, History::Each(vec![row]), Events::Silent(NOT_PUBLISHED)))
}

pub struct Reopen {
    rationale: String,
}

impl Input for Reopen {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.get("rewind_phase", flag)?.optional();
        Ok(Self { rationale: fields.get("rationale", text(0, 8000))?.required()? })
    }
}

pub async fn reopen_gate(ctx: Ctx, user: Principal, sent: Reopen, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let model = common::require_model(&ctx, change.db(), true).await?;
    let mut gate = common::gate(&ctx, change.db(), ctx.id("gate_id")?, true).await?;
    let later = common::gates(change.db(), &project, false).await?.into_iter().any(|other| {
        other.id.0 != gate.id.0
            && other.sort_order > gate.sort_order
            && ["in_review", "on_hold", "decided"].contains(&other.status.as_str())
    });
    let blank = oe_core::text::py_strip(&sent.rationale).is_empty();
    let refusal = if gate.historic {
        Some("gate_historic")
    } else if gate.status != "decided" {
        Some("gate_not_decided")
    } else if blank {
        return Err(unfit(&ctx, "rationale_required"));
    } else {
        later.then_some("later_gate_active")
    };
    if let Some(code) = refusal {
        return Err(common::conflict(&ctx, code));
    }
    if !authority(&mut change, &model, &gate, &user.id).await? {
        return Err(common::forbidden(&ctx, "decider_not_entitled"));
    }
    let mut rows = Vec::new();
    let mut events = Vec::new();
    let mut update = Update::new("oe_governance_model");
    if gate.last_outcome == "stop" {
        update.set("stopped", &model.stopped, false);
        update.put("stopped_at", None::<String>, "::text::timestamptz");
        sqlx::query(
            "UPDATE oe_governance_document SET read_only = false, updated_at = clock_timestamp() \
              WHERE project_id = $1 AND read_only",
        )
        .bind(&project)
        .execute(change.db())
        .await
        .map_err(failed)?;
    }
    if ["go", "go_with_conditions"].contains(&gate.last_outcome.as_str()) {
        let catalogue = common::catalogue(&ctx, &model)?;
        update.set("current_phase", &model.current_phase, Some(gate.from_phase.clone()));
        let phase = catalogue.phases.iter().find(|phase| phase.code == gate.from_phase);
        let spine = phase.and_then(|phase| phase.spine_keys.first()).ok_or(Stop::Forward("a phase that is gone"))?;
        if let Some(row) = mirror(&mut change, &project, spine, &gate.from_phase).await? {
            rows.push(row);
        }
        events.push(event(
            "project_governance.phase.changed",
            format!("project:{project}"),
            json!({"project_id": project, "from_phase": model.current_phase, "to_phase": gate.from_phase}),
        ));
    }
    update.run(&model.id.0, change.db()).await?;
    rows.push(moved(
        "governance_gate",
        &gate.id.0,
        ("decided", "in_preparation"),
        "reopened as a new attempt",
        &project,
        Some(&sent.rationale),
        &[("reopened", true.into())],
    ));
    move_to(&mut change, &mut gate, "in_preparation").await?;
    let attempt = next_attempt(&mut change, &gate, true).await?;
    events.push(event(
        "project_governance.gate.reopened",
        gate_object(&gate.id.0),
        json!({"project_id": project, "gate_id": gate.id.0, "attempt_no": attempt}),
    ));
    let reply = answer(&ctx, &mut change, &gate.id.0).await?;
    Ok(done(change, reply, rows, events))
}

/// `_mirror_project_phase`
async fn mirror(change: &mut Change, project: &str, spine: &str, phase: &str) -> Result<Option<Entry>, Stop> {
    let found: Option<Option<String>> =
        sqlx::query_scalar("SELECT phase FROM oe_projects_project WHERE id = $1 FOR UPDATE")
            .bind(project)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let Some(before) = found else { return Ok(None) };
    if before.as_deref() == Some(spine) {
        return Ok(None);
    }
    let mut update = Update::new("oe_projects_project");
    update.put("phase", spine.to_owned(), "");
    update.run(project, change.db()).await?;
    let row = audit("project", project, "phase_mirrored", json!({"governance_phase": phase}));
    // Python writes nobody as the actor here.
    Ok(Some(Entry { from: before, to: Some(spine.to_owned()), actor: Some(String::new()), ..row }))
}

// ── attestations ──

#[derive(Serialize, FromRow)]
struct Check {
    id: Id,
    gate_id: Id,
    attempt_no: i32,
    area_id: Id,
    status: String,
    rag: String,
    note: String,
    confirmed_by: Option<Id>,
    confirmed_at: Option<String>,
    confirmed_revisions: Stored<Record>,
    stale: bool,
    na_rationale: String,
    criteria: Stored<Record>,
}

const CHECK: &str = concat!(
    "SELECT id, gate_id, attempt_no, area_id, status, rag, note, confirmed_by, ",
    oe_core::moment!("confirmed_at"),
    " AS confirmed_at, confirmed_revisions::text AS confirmed_revisions, stale, na_rationale, \
     criteria::text AS criteria FROM oe_governance_check WHERE id = $1"
);

async fn check(change: &mut Change, id: &str) -> Result<Check, Stop> {
    sqlx::query_as(CHECK).bind(id).fetch_one(change.db()).await.map_err(failed)
}

/// An undecided gate and the area of it that the caller answers for.
async fn owned(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(Gate, Area), Stop> {
    let gate = common::gate(ctx, change.db(), ctx.id("gate_id")?, true).await?;
    if !UNDECIDED.contains(&gate.status.as_str()) || gate.historic {
        return Err(common::conflict(ctx, "invalid_transition"));
    }
    let area = common::area(change.db(), ctx.project()?, ctx.id("area_id")?, false).await?;
    let area = area.ok_or_else(|| not_found(ctx, "area_not_found"))?;
    if area.owner_user_id.is_none() {
        return Err(common::conflict(ctx, "area_without_owner"));
    }
    if !area.held_by(&user.id) {
        return Err(common::forbidden(ctx, "not_area_owner"));
    }
    Ok((gate, area))
}

/// `_current_check`, locked.
async fn current(change: &mut Change, ctx: &Ctx, gate: &Gate, area: &Area) -> Result<Check, Stop> {
    let found: Option<String> = sqlx::query_scalar(
        "SELECT id FROM oe_governance_check WHERE gate_id = $1 AND attempt_no = $2 AND area_id = $3 FOR UPDATE",
    )
    .bind(&gate.id.0)
    .bind(gate.attempt_no)
    .bind(&area.id.0)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let id = match found {
        Some(id) => id,
        None => add_check(change, ctx.project()?, gate, &area.id.0).await?,
    };
    check(change, &id).await
}

async fn signed(change: &mut Change, update: &mut Update, user: &str) -> Result<(), Stop> {
    let now = change.now().await?;
    update.put("confirmed_by", user.to_owned(), "");
    update.put("confirmed_at", now, "::text::timestamptz");
    Ok(())
}

async fn reply_check(mut change: Change, id: &str, row: Entry) -> Result<Written, Stop> {
    let reply = Reply::json(&check(&mut change, id).await?)?;
    Ok(change.done(reply, History::Each(vec![row]), Events::Silent(NOT_PUBLISHED)))
}

pub struct Confirm {
    status: String,
    rag: String,
    note: String,
}

impl Input for Confirm {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let states = ["ready", "ready_with_risks", "not_ready", "not_assessed"];
        Ok(Self {
            status: fields.get("status", one_of(&states))?.required()?,
            rag: fields.get("rag", one_of(&["", "red", "amber", "green"]))?.or(String::new())?,
            note: fields.get("note", text(0, 4000))?.or(String::new())?,
        })
    }
}

pub async fn confirm_check(ctx: Ctx, user: Principal, sent: Confirm, mut change: Change) -> Result<Written, Stop> {
    common::require_model(&ctx, change.db(), false).await?;
    let (gate, area) = owned(&ctx, &user, &mut change).await?;
    let documents = common::documents(change.db(), ctx.project()?).await?;
    let mut confirmed = Map::new();
    for doc in documents.iter().filter(|doc| doc.area_id.0 == area.id.0) {
        let bound = doc.bound_revision_id.as_ref().filter(|_| FROZEN.contains(&doc.status.as_str()));
        let in_force = match bound {
            Some(bound) => Some(bound.0.clone()),
            None => common::current_revision(change.db(), doc.container_id.as_ref()).await?,
        };
        if let Some(revision) = in_force {
            confirmed.insert(doc.id.0.clone(), Value::String(revision));
        }
    }
    let old = current(&mut change, &ctx, &gate, &area).await?;
    let mut update = Update::new("oe_governance_check");
    update.set("status", &old.status, sent.status.clone());
    update.set("rag", &old.rag, sent.rag);
    update.set("note", &old.note, sent.note);
    signed(&mut change, &mut update, &user.id).await?;
    update.put("confirmed_revisions", dumps(&Value::Object(confirmed.clone())), "::text::json");
    update.set("stale", &old.stale, false);
    update.set("na_rationale", &old.na_rationale, String::new());
    update.run(&old.id.0, change.db()).await?;
    let metadata = json!({"gate": gate.code, "area": area.code, "revisions": confirmed});
    let row = between(audit("governance_check", &old.id.0, "confirmed", metadata), &old.status, &sent.status);
    reply_check(change, &old.id.0, row).await
}

pub struct Tick {
    met: bool,
    note: String,
}

impl Input for Tick {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            met: fields.get("met", flag)?.required()?,
            note: fields.get("note", stripped(0, 2000))?.or(String::new())?,
        })
    }
}

pub async fn tick_criterion(ctx: Ctx, user: Principal, sent: Tick, mut change: Change) -> Result<Written, Stop> {
    let model = common::require_model(&ctx, change.db(), false).await?;
    let (gate, area) = owned(&ctx, &user, &mut change).await?;
    let catalogue = common::catalogue(&ctx, &model)?;
    let code = ctx.word("code")?;
    let known = |item: &common::Criterion| item.gate == gate.code && item.area == area.code && item.code == code;
    if !catalogue.readiness_criteria.iter().any(known) {
        return Err(unfit(&ctx, "unknown_criterion"));
    }
    let old = current(&mut change, &ctx, &gate, &area).await?;
    // The time as `isoformat` writes it.
    let at: String = sqlx::query_scalar(
        "SELECT replace(to_char(clock_timestamp() AT TIME ZONE 'UTC', \
         'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), '.000000+', '+')",
    )
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let mut ticks = old.criteria.0.clone();
    ticks.insert(code.to_owned(), json!({"met": sent.met, "note": sent.note, "by": user.id, "at": at}));
    let mut update = Update::new("oe_governance_check");
    update.put("criteria", dumps(&Value::Object(ticks.clone())), "::text::json");
    update.run(&old.id.0, change.db()).await?;
    let action = if sent.met { "criterion_ticked" } else { "criterion_unticked" };
    let metadata = json!({"gate": gate.code, "area": area.code, "criterion": code});
    let row = audit("governance_check", &old.id.0, action, metadata);
    // Python answers with the ticks as it set them, not in the order the column keeps.
    let mut answer = check(&mut change, &old.id.0).await?;
    answer.criteria = Stored(ticks);
    let reply = Reply::json(&answer)?;
    Ok(change.done(reply, History::Each(vec![row]), Events::Silent(NOT_PUBLISHED)))
}

pub struct Rationale {
    rationale: String,
}

impl Input for Rationale {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { rationale: fields.get("rationale", text(0, 4000))?.required()? })
    }
}

pub async fn check_not_applicable(
    ctx: Ctx,
    user: Principal,
    sent: Rationale,
    mut change: Change,
) -> Result<Written, Stop> {
    let reason = oe_core::text::py_strip(&sent.rationale).to_owned();
    if reason.is_empty() {
        return Err(unfit(&ctx, "not_applicable_needs_rationale"));
    }
    let (gate, area) = owned(&ctx, &user, &mut change).await?;
    let old = current(&mut change, &ctx, &gate, &area).await?;
    let mut update = Update::new("oe_governance_check");
    update.set("status", &old.status, "not_applicable".to_owned());
    update.set("na_rationale", &old.na_rationale, reason);
    signed(&mut change, &mut update, &user.id).await?;
    update.set("stale", &old.stale, false);
    update.run(&old.id.0, change.db()).await?;
    let row = between(audit("governance_check", &old.id.0, "not_applicable", json!({})), &old.status, "not_applicable");
    reply_check(change, &old.id.0, Entry { reason: Some(sent.rationale), ..row }).await
}
