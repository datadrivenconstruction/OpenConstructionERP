//! Permit packages and new deliverables.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, History, Input, Module, Outcome, Principal, Reply, Rule, State, Stop, Update, Written,
    body::{day, flag, id, list, one_of, stripped, whole},
    catalogues,
    json::dumps,
    new_id,
    stored::{Id, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use super::{
    A_ROLE, Caller, Machine, Move, REFUSED, Reports, audit, caller, code, event, exists, kept, moved, next_code,
    no_phase_model, page, path, quiet, short, silent, targets, texts, unique, usable,
};
use crate::{NAMED, isoformat};

const PERMIT: Machine = &[
    ("assembling", "ready", "every required item present"),
    ("ready", "assembling", "reopened"),
    ("ready", "submitted", "submitted, revisions pinned"),
    ("submitted", "under_review", "authority review (from the cycle)"),
    ("under_review", "remarks", "remarks issued (from the cycle)"),
    ("remarks", "under_review", "resubmitted (from the cycle)"),
    ("under_review", "approved", "approved (from the cycle)"),
    ("under_review", "partially_approved", "partial approval"),
    ("partially_approved", "approved", "remaining part approved"),
    ("under_review", "refused", "refused (from the cycle)"),
    ("assembling", "withdrawn", "withdrawn"),
    ("ready", "withdrawn", "withdrawn"),
    ("submitted", "withdrawn", "withdrawn"),
    ("under_review", "withdrawn", "withdrawn"),
    ("remarks", "withdrawn", "withdrawn"),
];
const DECISIONS: [&str; 5] = ["under_review", "remarks", "approved", "partially_approved", "refused"];
const KINDS: [&str; 3] = ["drawing", "report", "form"];
const SUITABILITY: [&str; 12] = ["S0", "S1", "S2", "S3", "S4", "S6", "S7", "A1", "A2", "A3", "A4", "A5"];
const FROM_CYCLE: &str = "permit_state_read_from_cycle";

pub fn routes(module: Module) -> Module {
    let of_project = |permission| Access::Project { permission: Some(permission), rule: Rule::Shared };
    let read = of_project("design.read");
    let edit = of_project("design.edit");
    macro_rules! path {
        ($tail:literal) => {
            concat!("/api/v1/design-management/projects/{project_id}/", $tail)
        };
    }
    module
        .get("permit_list", path!("permits"), read, State::On, permit_list)
        .write_body("permit_create", Method::POST, path!("permits"), edit, State::On, permit_create)
        .get("permit_get", path!("permits/{pid}"), read, State::On, permit_get)
        .write_body("permit_patch", Method::PATCH, path!("permits/{pid}"), edit, State::On, permit_patch)
        .write_body("permit_item_add", Method::POST, path!("permits/{pid}/items"), edit, State::On, item_add)
        .write_body("permit_transition", Method::POST, path!("permits/{pid}/transition"), edit, State::On, transition)
        .write("permit_sync", Method::POST, path!("permits/{pid}/sync"), edit, State::On, sync)
        .write_body("permit_conditions", Method::POST, path!("permits/{pid}/conditions"), edit, State::On, conditions)
        .write_body("dl_create", Method::POST, path!("deliverables"), edit, State::On, dl_create)
}

#[derive(Serialize, FromRow)]
struct Permit {
    project_id: Id,
    code: String,
    title: String,
    profile_code: String,
    authority_submission_id: Option<Id>,
    review_cycle_id: Option<Id>,
    permit_application_id: Option<Id>,
    target_submission_date: Option<String>,
    schedule_activity_id: Option<Id>,
    status: String,
    submitted_by: Option<Id>,
    submitted_at: Option<String>,
    superseded_content: bool,
    conditions: Stored<Value>,
    id: Id,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    state: String,
    #[sqlx(skip)]
    can: Value,
    #[sqlx(skip)]
    items: Vec<Item>,
    #[sqlx(skip)]
    missing: Vec<Id>,
}

/// One item with what its container says, as `permit_check` reads it.
#[derive(Serialize, FromRow)]
struct Item {
    project_id: Id,
    permit_id: Id,
    kind: String,
    title: String,
    container_id: Option<Id>,
    report_id: Option<Id>,
    required: bool,
    included_revision_id: Option<Id>,
    id: Id,
    created_at: String,
    updated_at: String,
    present: bool,
    state_ok: bool,
    current_revision_id: Option<Id>,
}

macro_rules! permits {
    ($tail:literal) => {
        select!(
            concat!(
                "t.code, t.title, t.profile_code, t.authority_submission_id, t.review_cycle_id, \
                 t.permit_application_id, t.target_submission_date, t.schedule_activity_id, t.status, \
                 t.submitted_by, ",
                isoformat!("t.submitted_at"),
                " AS submitted_at, t.superseded_content, t.conditions::text AS conditions"
            ),
            "oe_design_permit",
            $tail
        )
    };
}

const ITEMS: &str = concat!(
    "SELECT t.project_id, t.permit_id, t.kind, t.title, t.container_id, t.report_id, t.required, \
     t.included_revision_id, t.id, ",
    isoformat!("t.created_at"),
    " AS created_at, ",
    isoformat!("t.updated_at"),
    " AS updated_at, c.current_revision_id IS NOT NULL AS present, \
     c.current_revision_id IS NOT NULL AND coalesce(c.cde_state IN ('shared', 'published'), false) \
     AND (t.kind <> 'report' OR t.report_id IS NULL \
          OR coalesce(r.status IN ('submitted', 'under_check', 'accepted'), false)) AS state_ok, \
     c.current_revision_id \
     FROM oe_design_permit_item t \
     LEFT JOIN oe_cde_container c ON c.id = t.container_id \
     LEFT JOIN oe_design_report r ON r.id = t.report_id \
     WHERE t.project_id = $1 AND t.permit_id = $2 ORDER BY t.created_at"
);

async fn items(db: &mut PgConnection, project: &str, permit: &str) -> Result<Vec<Item>, Stop> {
    sqlx::query_as(ITEMS).bind(project).bind(permit).fetch_all(db).await.map_err(failed)
}

/// Why a move is refused, as `permit_transition_refusal` names it.
fn refusal(permit: &Permit, items: &[Item], to: &str, may_manage: bool) -> Option<&'static str> {
    let cycle = permit.review_cycle_id.is_some();
    let partial = to == "partially_approved" || permit.status == "partially_approved";
    let decision = DECISIONS.contains(&to);
    if decision && cycle && !partial {
        return Some(FROM_CYCLE);
    }
    let via_ready = permit.status == "assembling" && to == "submitted";
    if !via_ready && !targets(PERMIT, &permit.status).any(|next| next == to) {
        return Some("invalid_transition");
    }
    if to == "ready" || to == "submitted" {
        if items.is_empty() {
            return Some("permit_empty");
        }
        if items.iter().any(|item| item.required && !item.state_ok) {
            return Some("permit_incomplete");
        }
    } else if decision && !may_manage {
        return Some("manage_required");
    }
    None
}

/// `_permit_out`
async fn shown(db: &mut PgConnection, mut permit: Permit, who: Caller) -> Result<Permit, Stop> {
    let held = items(db, &permit.project_id.0, &permit.id.0).await?;
    let mut moves: Vec<&str> = targets(PERMIT, &permit.status).collect();
    if permit.status == "assembling" {
        moves.push("submitted");
    }
    let mut transitions = Map::new();
    for to in moves {
        let refused = refusal(&permit, &held, to, who.manage);
        transitions.insert(to.to_owned(), who.edit(refused, refused != Some(FROM_CYCLE)));
    }
    permit.state.clone_from(&permit.status);
    permit.can = json!({"transitions": transitions});
    permit.missing =
        held.iter().filter(|item| item.required && !item.state_ok).map(|item| Id(item.id.0.clone())).collect();
    permit.items = held;
    Ok(permit)
}

async fn permit(db: &mut PgConnection, project: &str, id: &str) -> Result<Permit, Stop> {
    let row: Option<Permit> =
        sqlx::query_as(permits!("AND t.id = $2")).bind(project).bind(id).fetch_optional(db).await.map_err(failed)?;
    row.ok_or(REFUSED)
}

async fn locked(db: &mut PgConnection, project: &str, id: &str) -> Result<Permit, Stop> {
    let row: Option<Permit> = sqlx::query_as(permits!("AND t.id = $2 FOR UPDATE"))
        .bind(project)
        .bind(id)
        .fetch_optional(db)
        .await
        .map_err(failed)?;
    row.ok_or(REFUSED)
}

async fn reply(ctx: &Ctx, user: &Principal, db: &mut PgConnection, id: &str) -> Result<Reply, Stop> {
    let row = permit(db, ctx.project()?, id).await?;
    let row = shown(db, row, caller(ctx, user)?).await?;
    Reply::json(&row)
}

async fn permit_list(ctx: Ctx, user: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    let rows: Vec<Permit> =
        sqlx::query_as(permits!("ORDER BY t.code")).bind(ctx.project()?).fetch_all(&mut *db).await.map_err(failed)?;
    let who = caller(&ctx, &user)?;
    let mut out = Vec::with_capacity(rows.len());
    for row in rows {
        out.push(shown(&mut db, row, who).await?);
    }
    page(out)
}

async fn permit_get(ctx: Ctx, user: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    reply(&ctx, &user, &mut db, ctx.id("pid")?).await
}

struct PermitBody {
    code: Option<String>,
    title: Option<String>,
    profile: Option<String>,
    submission: Option<Option<String>>,
    cycle: Option<Option<String>>,
    application: Option<Option<String>>,
    due: Option<Option<String>>,
    activity: Option<Option<String>>,
}

/// `date`, stored as it is written.
fn date(value: &Value) -> Option<String> {
    day(value).and_then(|_| value.as_str()).map(str::to_owned)
}

impl Input for PermitBody {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "code",
            "title",
            "profile_code",
            "authority_submission_id",
            "review_cycle_id",
            "permit_application_id",
            "target_submission_date",
            "schedule_activity_id",
        ])?;
        Ok(Self {
            code: kept(fields.get("code", code)?.sent())?,
            title: kept(fields.get("title", short(255))?.sent())?,
            profile: kept(fields.get("profile_code", short(40))?.sent())?,
            submission: fields.get("authority_submission_id", id)?.sent(),
            cycle: fields.get("review_cycle_id", id)?.sent(),
            application: fields.get("permit_application_id", id)?.sent(),
            due: fields.get("target_submission_date", date)?.sent(),
            activity: fields.get("schedule_activity_id", id)?.sent(),
        })
    }
}

const A_CYCLE: &str = "SELECT EXISTS (SELECT 1 FROM oe_review_authority_cycle WHERE id = $1 AND project_id = $2)";
const A_SUBMISSION: &str =
    "SELECT EXISTS (SELECT 1 FROM oe_authority_submission_submission WHERE id = $1 AND project_id = $2)";

/// A record another module holds, of this project.
async fn linked(db: &mut PgConnection, sql: &'static str, id: Option<&str>, project: &str) -> Result<(), Stop> {
    match id {
        Some(id) => exists(db, sql, id, project).await,
        None => Ok(()),
    }
}

async fn permit_create(ctx: Ctx, user: Principal, new: PermitBody, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let profile = new.profile.filter(|profile| !profile.is_empty()).ok_or(REFUSED)?;
    let setup: Option<Reports> = sqlx::query_as(
        "SELECT reports_source AS catalogue_source, reports_id AS catalogue_id, reports_version AS catalogue_version \
         FROM oe_design_setup WHERE project_id = $1",
    )
    .bind(project)
    .fetch_optional(change.db())
    .await?;
    let setup = setup.ok_or(REFUSED)?;
    let body = catalogues::pinned(&ctx, "design_reports", &setup.pin, NAMED)?;
    body.get("permit_steps")
        .and_then(Value::as_array)
        .and_then(|steps| steps.iter().find(|step| step.get("code").and_then(Value::as_str) == Some(&profile)))
        .ok_or(REFUSED)?;
    let code = match new.code {
        Some(code) => code,
        None => next_code(change.db(), "oe_design_permit", project, "PP").await?,
    };
    unique(change.db(), "oe_design_permit", project, &code, "").await?;
    let cycle = new.cycle.flatten();
    linked(change.db(), A_CYCLE, cycle.as_deref(), project).await?;
    let submission = new.submission.flatten();
    linked(change.db(), A_SUBMISSION, submission.as_deref(), project).await?;
    let id = new_id();
    let title = new.title.filter(|title| !title.is_empty()).unwrap_or_else(|| code.clone());
    sqlx::query(
        "INSERT INTO oe_design_permit (id, created_at, updated_at, project_id, code, title, profile_code, \
         review_cycle_id, authority_submission_id, permit_application_id, target_submission_date, \
         schedule_activity_id, status, superseded_content, conditions) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, 'assembling', false, '[]'::json \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(&code)
    .bind(title)
    .bind(profile)
    .bind(cycle)
    .bind(submission)
    .bind(new.application.flatten())
    .bind(new.due.flatten())
    .bind(new.activity.flatten())
    .execute(change.db())
    .await?;
    let reply = reply(&ctx, &user, change.db(), &id).await?.created();
    let history = audit("design_permit", &id, "created", json!({"code": code}));
    Ok(change.done(reply, history, quiet()))
}

async fn permit_patch(ctx: Ctx, user: Principal, new: PermitBody, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("pid")?;
    let held = locked(change.db(), project, id).await?;
    let who = caller(&ctx, &user)?;
    let submitted = held.status != "assembling" && held.status != "ready";
    let text = |value: &Option<Id>| value.as_ref().map(|id| id.0.clone());
    let cycle_held = text(&held.review_cycle_id);
    let submission_held = text(&held.authority_submission_id);
    // After submission a link is filled in once, never swapped.
    for (sent, stored) in [(&new.cycle, &cycle_held), (&new.submission, &submission_held)] {
        let Some(sent) = sent else { continue };
        if sent != stored && submitted && (stored.is_some() || !who.manage) {
            return Err(REFUSED);
        }
    }
    let mut update = Update::new("oe_design_permit");
    if let Some(cycle) = new.cycle {
        linked(change.db(), A_CYCLE, cycle.as_deref(), project).await?;
        update.set("review_cycle_id", &cycle_held, cycle);
    }
    if let Some(submission) = new.submission {
        linked(change.db(), A_SUBMISSION, submission.as_deref(), project).await?;
        update.set("authority_submission_id", &submission_held, submission);
    }
    if let Some(application) = new.application {
        update.set("permit_application_id", &text(&held.permit_application_id), application);
    }
    if let Some(activity) = new.activity {
        update.set("schedule_activity_id", &text(&held.schedule_activity_id), activity);
    }
    if let Some(title) = new.title {
        update.set("title", &held.title, title);
    }
    if let Some(due) = new.due {
        update.set("target_submission_date", &held.target_submission_date, due);
    }
    update.run(id, change.db()).await?;
    let reply = reply(&ctx, &user, change.db(), id).await?;
    Ok(change.done(reply, silent(), quiet()))
}

struct ItemBody {
    kind: String,
    title: String,
    container: Option<String>,
    report: Option<String>,
    required: bool,
}

impl Input for ItemBody {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["kind", "title", "container_id", "report_id", "required"])?;
        Ok(Self {
            kind: fields.get("kind", one_of(&KINDS))?.required()?,
            title: fields.get("title", short(255))?.or(String::new())?,
            container: fields.get("container_id", id)?.optional(),
            report: fields.get("report_id", id)?.optional(),
            required: fields.get("required", flag)?.or(true)?,
        })
    }
}

/// The row of one move of a permit, with the project `_fsm` adds and the reason where it gives one.
fn stepped(project: &str, id: &str, from: &str, to: &str, reason: Option<&str>) -> Result<History, Stop> {
    let description = super::edge(PERMIT, from, to)?;
    let row = moved("design_permit_package", id, project, from, to, description);
    Ok(match reason {
        Some(reason) => row.because(reason),
        None => row,
    })
}

#[derive(Serialize)]
struct Added {
    #[serde(flatten)]
    item: Plain,
    can: Value,
}

#[derive(Serialize, FromRow)]
struct Plain {
    project_id: Id,
    permit_id: Id,
    kind: String,
    title: String,
    container_id: Option<Id>,
    report_id: Option<Id>,
    required: bool,
    included_revision_id: Option<Id>,
    id: Id,
    created_at: String,
    updated_at: String,
}

async fn item_add(ctx: Ctx, _: Principal, new: ItemBody, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let permit_id = ctx.id("pid")?;
    let held = locked(change.db(), project, permit_id).await?;
    if held.status != "assembling" && held.status != "ready" {
        return Err(REFUSED);
    }
    let mut container = new.container;
    if let Some(container) = &container {
        exists(
            change.db(),
            "SELECT EXISTS (SELECT 1 FROM oe_cde_container WHERE id = $1 AND project_id = $2)",
            container,
            project,
        )
        .await?;
    }
    let mut report = None;
    if new.kind == "report" {
        let named = new.report.ok_or(REFUSED)?;
        let found: Option<Option<String>> =
            sqlx::query_scalar("SELECT container_id::text FROM oe_design_report WHERE id = $1 AND project_id = $2")
                .bind(&named)
                .bind(project)
                .fetch_optional(change.db())
                .await?;
        container = found.ok_or(REFUSED)?;
        report = Some(named);
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_design_permit_item (id, created_at, updated_at, project_id, permit_id, kind, title, \
         container_id, report_id, required) SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(permit_id)
    .bind(&new.kind)
    .bind(&new.title)
    .bind(container)
    .bind(report)
    .bind(new.required)
    .execute(change.db())
    .await?;
    let mut history = silent();
    if held.status == "ready" {
        history = stepped(project, permit_id, "ready", "assembling", Some("item added"))?;
        sqlx::query("UPDATE oe_design_permit SET status = 'assembling', updated_at = clock_timestamp() WHERE id = $1")
            .bind(permit_id)
            .execute(change.db())
            .await?;
    }
    let item: Plain = sqlx::query_as(concat!(
        "SELECT t.project_id, t.permit_id, t.kind, t.title, t.container_id, t.report_id, t.required, \
         t.included_revision_id, t.id, ",
        isoformat!("t.created_at"),
        " AS created_at, ",
        isoformat!("t.updated_at"),
        " AS updated_at FROM oe_design_permit_item t WHERE t.id = $1"
    ))
    .bind(&id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&Added { item, can: json!({}) })?.created();
    Ok(change.done(reply, history, quiet()))
}

async fn transition(ctx: Ctx, user: Principal, new: Move, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("pid")?;
    let held = locked(change.db(), project, id).await?;
    let found = items(change.db(), project, id).await?;
    if refusal(&held, &found, &new.target, caller(&ctx, &user)?.manage).is_some() {
        return Err(REFUSED);
    }
    let mut history = Vec::new();
    let mut from = held.status.clone();
    if new.target == "submitted" {
        if from == "assembling" {
            history.push(stepped(project, id, "assembling", "ready", None)?);
            "ready".clone_into(&mut from);
        }
        sqlx::query(
            "UPDATE oe_design_permit_item i SET included_revision_id = c.current_revision_id, \
                    updated_at = clock_timestamp() \
               FROM oe_design_permit_item t LEFT JOIN oe_cde_container c ON c.id = t.container_id \
              WHERE i.id = t.id AND t.project_id = $1 AND t.permit_id = $2 \
                AND i.included_revision_id IS DISTINCT FROM c.current_revision_id",
        )
        .bind(project)
        .bind(id)
        .execute(change.db())
        .await?;
        sqlx::query("UPDATE oe_design_permit SET submitted_by = $2, submitted_at = clock_timestamp() WHERE id = $1")
            .bind(id)
            .bind(&user.id)
            .execute(change.db())
            .await?;
    }
    history.push(stepped(project, id, &from, &new.target, None)?);
    sqlx::query("UPDATE oe_design_permit SET status = $2, updated_at = clock_timestamp() WHERE id = $1")
        .bind(id)
        .bind(&new.target)
        .execute(change.db())
        .await?;
    let reply = reply(&ctx, &user, change.db(), id).await?;
    let events = event(
        "design_management.permit.state_changed",
        format!("design_permit_package:{id}"),
        json!({"project_id": project, "permit_id": id, "state": new.target}),
    );
    Ok(change.done(reply, History::Several(history), events))
}

/// `CYCLE_TO_PERMIT`
fn of_cycle(state: &str) -> Option<&'static str> {
    Some(match state {
        "submitted" => "submitted",
        "under_review" | "resubmitted" => "under_review",
        "remarks_issued" | "responding" => "remarks",
        "approved" => "approved",
        "rejected" => "refused",
        "withdrawn" => "withdrawn",
        _ => return None,
    })
}

async fn sync(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("pid")?;
    let held = locked(change.db(), project, id).await?;
    let state: Option<String> = sqlx::query_scalar(
        "SELECT status::text FROM oe_review_authority_cycle \
         WHERE id = (SELECT review_cycle_id FROM oe_design_permit WHERE id = $1)",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let target = state.as_deref().and_then(of_cycle);
    let mut history = Vec::new();
    let mut from = held.status.clone();
    if let Some(target) = target
        && from != "assembling"
        && from != "ready"
        && target != from
    {
        for step in path(PERMIT, &held.status, target) {
            history.push(stepped(project, id, &from, step, Some("review cycle"))?);
            step.clone_into(&mut from);
        }
    }
    let mut update = Update::new("oe_design_permit");
    if from != held.status {
        update.put("status", from, "");
    }
    if held.submitted_at.is_some() {
        // For a container named twice the item made last decides, as the Python dictionary does.
        let superseded: bool = sqlx::query_scalar(
            "SELECT coalesce(bool_or(p.included_revision_id IS NOT NULL AND c.current_revision_id IS NOT NULL \
                                     AND c.current_revision_id <> p.included_revision_id), false) \
               FROM (SELECT DISTINCT ON (container_id) container_id, included_revision_id \
                       FROM oe_design_permit_item \
                      WHERE project_id = $1 AND permit_id = $2 AND container_id IS NOT NULL \
                      ORDER BY container_id, created_at DESC) p \
               LEFT JOIN oe_cde_container c ON c.id = p.container_id",
        )
        .bind(project)
        .bind(id)
        .fetch_one(change.db())
        .await?;
        update.set("superseded_content", &held.superseded_content, superseded);
    }
    update.run(id, change.db()).await?;
    let reply = reply(&ctx, &user, change.db(), id).await?;
    let history = if history.is_empty() { silent() } else { History::Several(history) };
    Ok(change.done(reply, history, quiet()))
}

struct Proposals(Vec<(String, Option<String>)>);

impl Input for Proposals {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["conditions"])?;
        // A named owner has to be a member of the project, which Python checks.
        let proposal = |value: &Value| {
            let object = value.as_object()?;
            let known = object.keys().all(|key| matches!(key.as_str(), "text" | "owner_user_id" | "due_date"));
            if !known || !object.get("owner_user_id").is_none_or(Value::is_null) {
                return None;
            }
            let text = stripped(1, 4000)(object.get("text")?)?;
            let due = match object.get("due_date") {
                None | Some(Value::Null) => None,
                Some(value) => Some(date(value)?),
            };
            Some((text, due))
        };
        Ok(Self(fields.get("conditions", list(1, usize::MAX, proposal))?.required()?))
    }
}

async fn conditions(ctx: Ctx, user: Principal, new: Proposals, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("pid")?;
    let held = locked(change.db(), project, id).await?;
    if held.status != "approved" && held.status != "partially_approved" {
        return Err(REFUSED);
    }
    let mut all = serde_json::to_value(&held.conditions)
        .ok()
        .and_then(|value| value.as_array().cloned())
        .ok_or(Stop::Forward("conditions that are no list"))?;
    all.extend(new.0.into_iter().map(|(text, due)| {
        json!({"id": new_id(), "text": text, "owner_user_id": null, "due_date": due, "state": "proposed",
               "task_id": null})
    }));
    let all = Value::from(all);
    sqlx::query(
        "UPDATE oe_design_permit SET conditions = $2::text::json, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .bind(dumps(&all))
    .execute(change.db())
    .await?;
    let mut row = permit(change.db(), project, id).await?;
    // Python answers the list it holds, not the one the column sorted.
    row.conditions = Stored::sent(all)?;
    let row = shown(change.db(), row, caller(&ctx, &user)?).await?;
    Ok(change.done(Reply::json(&row)?, silent(), quiet()))
}

// Deliverables.

struct DeliverableBody {
    code: Option<String>,
    title: Option<String>,
    phase: Option<String>,
    role: Option<String>,
    discipline: Option<String>,
    form: Option<String>,
    node: Option<String>,
    planned: Option<i64>,
    activity: Option<String>,
    required: Option<bool>,
    required_for: Vec<String>,
    suitability: Option<String>,
}

impl Input for DeliverableBody {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "code",
            "title",
            "phase_code",
            "role_id",
            "discipline_code",
            "form_code",
            "wbs_node_id",
            "planned_count",
            "planned_count_rationale",
            "schedule_activity_id",
            "required",
            "required_for",
            "target_suitability",
            "waived",
            "waived_rationale",
        ])?;
        // Read and not used by a new deliverable.
        kept(fields.get("planned_count_rationale", short(4000))?.sent())?;
        kept(fields.get("waived", flag)?.sent())?;
        kept(fields.get("waived_rationale", short(4000))?.sent())?;
        Ok(Self {
            code: kept(fields.get("code", code)?.sent())?,
            title: kept(fields.get("title", short(255))?.sent())?,
            phase: fields.get("phase_code", stripped(1, 64))?.optional(),
            role: fields.get("role_id", id)?.optional(),
            discipline: fields.get("discipline_code", short(20))?.optional(),
            form: fields.get("form_code", short(20))?.optional(),
            node: fields.get("wbs_node_id", id)?.optional(),
            planned: kept(fields.get("planned_count", whole(0, 10_000))?.sent())?,
            activity: fields.get("schedule_activity_id", id)?.optional(),
            required: kept(fields.get("required", flag)?.sent())?,
            required_for: kept(fields.get("required_for", list(0, usize::MAX, id))?.sent())?.unwrap_or_default(),
            suitability: fields.get("target_suitability", one_of(&SUITABILITY))?.optional(),
        })
    }
}

#[derive(Serialize, FromRow)]
struct Deliverable {
    project_id: Id,
    code: String,
    title: String,
    phase_code: Option<String>,
    role_id: Option<Id>,
    discipline_code: Option<String>,
    form_code: Option<String>,
    wbs_node_id: Option<Id>,
    planned_count: i32,
    planned_count_rationale: String,
    schedule_activity_id: Option<Id>,
    required: bool,
    required_for: Stored<Vec<String>>,
    target_suitability: Option<String>,
    waived: bool,
    waived_rationale: String,
    status: String,
    completeness_state: String,
    completeness: Stored<Value>,
    id: Id,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    state: String,
    #[sqlx(skip)]
    can: Value,
}

async fn dl_create(ctx: Ctx, user: Principal, new: DeliverableBody, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    no_phase_model(change.db(), project).await?;
    if let Some(role) = &new.role {
        exists(change.db(), A_ROLE, role, project).await?;
    }
    let code = match new.code {
        Some(code) => code,
        None => next_code(change.db(), "oe_design_deliverable", project, "DL").await?,
    };
    unique(change.db(), "oe_design_deliverable", project, &code, "").await?;
    if let Some(node) = &new.node {
        usable(change.db(), project, std::slice::from_ref(node)).await?;
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_design_deliverable (id, created_at, updated_at, project_id, code, title, phase_code, \
         role_id, discipline_code, form_code, wbs_node_id, planned_count, planned_count_rationale, \
         schedule_activity_id, required, required_for, target_suitability, waived, waived_rationale, status, \
         completeness_state, completeness) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10::int, '', $11, $12, $13::text::json, $14, false, '', \
         'not_started', 'no_plan', '{}'::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(&code)
    .bind(new.title.unwrap_or_default())
    .bind(new.phase)
    .bind(new.role)
    .bind(new.discipline)
    .bind(new.form)
    .bind(new.node)
    .bind(new.planned.filter(|count| *count != 0).unwrap_or(1))
    .bind(new.activity)
    .bind(new.required.unwrap_or(true))
    .bind(texts(new.required_for))
    .bind(new.suitability)
    .execute(change.db())
    .await?;
    let mut row: Deliverable = sqlx::query_as(select!(
        "t.code, t.title, t.phase_code, t.role_id, t.discipline_code, t.form_code, t.wbs_node_id, t.planned_count, \
         t.planned_count_rationale, t.schedule_activity_id, t.required, t.required_for::text AS required_for, \
         t.target_suitability, t.waived, t.waived_rationale, t.status, t.completeness_state, \
         t.completeness::text AS completeness",
        "oe_design_deliverable",
        "AND t.id = $2"
    ))
    .bind(project)
    .bind(&id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let who = caller(&ctx, &user)?;
    row.state.clone_from(&row.status);
    row.can = json!({"transitions": {}, "waive": who.edit(None, !row.waived),
                     "unwaive": who.edit(None, row.waived)});
    let history = audit("design_deliverable", &id, "created", json!({"code": code}));
    Ok(change.done(Reply::json(&row)?.created(), history, quiet()))
}
