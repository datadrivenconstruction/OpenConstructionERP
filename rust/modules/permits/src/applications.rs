//! The life of an application as far as the applicant moves it, and the sweep of what is overdue.
//!
//! Every refusal is forwarded: Python words it in the language of the reader.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Activity, Change, Ctx, Event, Events, Fields, History, Input, Principal, Reply, Stop, Update, Written, approval,
    body::{day, id, list, one_of, stripped},
    governance,
    json::dumps,
    stored::failed,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};
use time::{Date, Duration, OffsetDateTime};

use crate::{
    Application, conditions, guards,
    write::{step, told},
};

const REFUSED: Stop = Stop::Forward("an application or a change of it that Python refuses");
pub(crate) const DISCHARGE: &str = "discharge_of_conditions";

macro_rules! application {
    ($rest:literal) => {
        concat!(
            "SELECT id, requirement_id, attempt, kind, parent_permit_id, \
                    discharges_condition_ids::text AS discharges_condition_ids, \
                    nullif(applicant_role, '') AS applicant_role, nullif(applicant_source, '') AS applicant_source, \
                    authority_name, authority_reference, submitted_at::text AS submitted_at, \
                    received_at::text AS received_at, validated_at::text AS validated_at, \
                    review_cycle_ids::text AS review_cycle_ids, submission_id, cde_container_id, \
                    approval_instance_id, status AS state, appeal_note, NULL::boolean AS internal_review \
               FROM oe_permits_application WHERE project_id = $1 AND id = $2",
            $rest
        )
    };
}

/// The application as Python answers with it, locked for the change.
pub(crate) async fn held(db: &mut PgConnection, project: &str, id: &str) -> Result<Application, Stop> {
    let sql = application!(" FOR UPDATE");
    sqlx::query_as(sql).bind(project).bind(id).fetch_optional(db).await.map_err(failed)?.ok_or(REFUSED)
}

pub(crate) async fn found(db: &mut PgConnection, project: &str, id: &str) -> Result<Option<Application>, Stop> {
    sqlx::query_as(application!("")).bind(project).bind(id).fetch_optional(db).await.map_err(failed)
}

// ── the record of a filing ─────────────────────────────────────────────

pub(crate) struct Patch {
    authority_name: Option<String>,
    authority_reference: Option<String>,
    days: [(&'static str, Option<Option<Date>>); 3],
    review_cycle_ids: Option<Vec<String>>,
    submission_id: Option<Option<String>>,
    cde_container_id: Option<Option<String>>,
    appeal_note: Option<String>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "authority_name",
            "authority_reference",
            "submitted_at",
            "received_at",
            "validated_at",
            "review_cycle_ids",
            "submission_id",
            "cde_container_id",
            "appeal_note",
        ])?;
        let words =
            |name, most| fields.get(name, stripped(0, most))?.sent().map(|text| text.ok_or(REFUSED)).transpose();
        let date = |name| Ok::<_, Stop>((name, fields.get(name, day)?.sent()));
        let cycles = fields.get("review_cycle_ids", list(0, usize::MAX, id))?.sent();
        Ok(Self {
            authority_name: words("authority_name", 255)?,
            authority_reference: words("authority_reference", 120)?,
            days: [date("submitted_at")?, date("received_at")?, date("validated_at")?],
            review_cycle_ids: cycles.map(|ids| ids.ok_or(REFUSED)).transpose()?,
            submission_id: fields.get("submission_id", id)?.sent(),
            cde_container_id: fields.get("cde_container_id", id)?.sent(),
            appeal_note: words("appeal_note", usize::MAX)?,
        })
    }
}

impl Patch {
    fn only_an_appeal(&self) -> bool {
        self.authority_name.is_none()
            && self.authority_reference.is_none()
            && self.days.iter().all(|(_, day)| day.is_none())
            && self.review_cycle_ids.is_none()
            && self.submission_id.is_none()
            && self.cde_container_id.is_none()
    }

    /// What was sent, in the order of the schema, for the history.
    fn sent(&self) -> Map<String, Value> {
        let mut sent = Map::new();
        let mut put = |name: &str, value: Option<Value>| {
            if let Some(value) = value {
                sent.insert(name.to_owned(), value);
            }
        };
        put("authority_name", self.authority_name.as_ref().map(|text| json!(text)));
        put("authority_reference", self.authority_reference.as_ref().map(|text| json!(text)));
        for (name, day) in self.days {
            put(name, day.map(|day| json!(day.map(|day| day.to_string()))));
        }
        put("review_cycle_ids", self.review_cycle_ids.as_ref().map(|ids| json!(ids)));
        put("submission_id", self.submission_id.as_ref().map(|id| json!(id)));
        put("cde_container_id", self.cde_container_id.as_ref().map(|id| json!(id)));
        put("appeal_note", self.appeal_note.as_ref().map(|text| json!(text)));
        sent
    }
}

/// `update_application`
pub(crate) async fn patch(ctx: Ctx, _: Principal, patch: Patch, mut change: Change) -> Result<Written, Stop> {
    let (project, id) = (ctx.project()?, ctx.id("application_id")?);
    let row = held(change.db(), project, id).await?;
    if !patch.only_an_appeal() && matches!(row.state.as_str(), "decided" | "withdrawn") {
        return Err(REFUSED);
    }
    for (_, day) in patch.days {
        told(day.flatten())?;
    }
    for cycle in patch.review_cycle_ids.iter().flatten() {
        conditions::linked(change.db(), "review_cycle", cycle, project).await?;
    }
    for (kind, link) in [("submission", &patch.submission_id), ("cde_container", &patch.cde_container_id)] {
        if let Some(link) = link.as_ref().and_then(Option::as_ref) {
            conditions::linked(change.db(), kind, link, project).await?;
        }
    }
    let metadata = patch.sent();
    let mut update = Update::new("oe_permits_application");
    if let Some(name) = patch.authority_name {
        update.set("authority_name", &row.authority_name, name);
    }
    if let Some(reference) = patch.authority_reference {
        update.set("authority_reference", &row.authority_reference, reference);
    }
    for ((name, day), old) in patch.days.into_iter().zip([&row.submitted_at, &row.received_at, &row.validated_at]) {
        if let Some(day) = day.filter(|day| day.map(|day| day.to_string()) != *old) {
            update.put(name, day, "");
        }
    }
    if let Some(ids) = patch.review_cycle_ids {
        let ids: Vec<Value> = ids.into_iter().map(Value::from).collect();
        if row.review_cycle_ids.0.as_ref() != Some(&ids) {
            update.put("review_cycle_ids", dumps(&Value::Array(ids)), "::text::json");
        }
    }
    let links = [
        ("submission_id", patch.submission_id, &row.submission_id),
        ("cde_container_id", patch.cde_container_id, &row.cde_container_id),
    ];
    for (name, link, old) in links {
        if let Some(link) = link {
            update.set(name, &old.as_ref().map(|id| id.0.clone()), link);
        }
    }
    if let Some(note) = patch.appeal_note {
        update.set("appeal_note", &row.appeal_note, note);
    }
    update.run(id, change.db()).await?;
    let reply = Reply::json(&held(change.db(), project, id).await?)?;
    let row = Activity {
        entity_type: "permit_application",
        entity_id: id.to_owned(),
        action: "application_updated",
        module: Some("permits"),
        metadata,
    };
    Ok(change.done(reply, History::Rows(vec![row]), Events::Silent("Python publishes none")))
}

// ── the steps of a filing ──────────────────────────────────────────────

/// The words of `APPLICATION_FSM` for a step that [`guards::may_move`] allows.
pub(crate) fn described(from: &str, to: &str) -> Option<&'static str> {
    Some(match (from, to) {
        ("planned", "preparing") => "preparation started",
        ("internal_review", "preparing") => "returned by internal review",
        (_, "internal_review") => "sent for internal release",
        ("internal_review", "submitted") => "released and filed",
        (_, "submitted") => "filed with the authority",
        (_, "validated") => "authority confirmed completeness",
        ("info_requested", "under_review") => "information supplied",
        (_, "under_review") => "authority review started",
        (_, "info_requested") => "authority asked for information",
        (_, "withdrawn") => "withdrawn",
        _ => return None,
    })
}

pub(crate) struct Step {
    target: String,
    on_date: Option<Date>,
    reason: String,
}

impl Input for Step {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["target", "on_date", "reason"])?;
        Ok(Self {
            target: fields.get("target", one_of(&guards::TARGETS))?.required()?,
            on_date: fields.get("on_date", day)?.optional(),
            reason: fields.get("reason", stripped(0, usize::MAX))?.or(String::new())?,
        })
    }
}

/// A requirement with its newest attempt, as `state_snapshot` reads them.
#[derive(FromRow)]
pub(crate) struct Needed {
    pub id: String,
    pub applicable: bool,
    pub status: Option<String>,
    pub outcome: Option<String>,
    /// A permit has to be in force before a favourable decision counts.
    live: bool,
}

impl Needed {
    fn submitted(&self) -> bool {
        matches!(
            self.status.as_deref(),
            Some("submitted" | "validated" | "under_review" | "info_requested" | "decided")
        )
    }

    /// `derive_state`, given whether everything it waits for is there.
    pub(crate) fn state(&self, met: bool) -> &'static str {
        let idle = if met { "not_started" } else { "blocked" };
        if !self.applicable {
            return "not_applicable";
        }
        match (self.status.as_deref(), self.outcome.as_deref()) {
            (Some("decided"), Some("granted" | "granted_with_conditions" | "deemed_granted" | "partially_granted"))
                if !self.live =>
            {
                "not_in_force"
            }
            (Some("decided"), Some("granted" | "granted_with_conditions" | "deemed_granted")) => "granted",
            (Some("decided"), Some("partially_granted")) => "partially_granted",
            (Some("decided"), Some("refused")) => "refused",
            (Some("decided"), Some("withdrawn")) | (Some("withdrawn"), _) => idle,
            _ if self.submitted() => "in_progress",
            (Some("preparing" | "internal_review"), _) if met => "in_progress",
            _ => idle,
        }
    }

    /// Whether another requirement that waits for this one, on a grant or a filing, may go on.
    pub(crate) fn satisfies(&self, on: &str) -> bool {
        matches!(self.state(true), "granted" | "not_applicable") || (on != "granted" && self.submitted())
    }
}

#[derive(FromRow)]
pub(crate) struct Edge {
    pub requirement: String,
    pub other: String,
    pub on: String,
}

pub(crate) async fn edges(db: &mut PgConnection, project: &str) -> Result<Vec<Edge>, Stop> {
    sqlx::query_as(
        "SELECT requirement_id::text AS requirement, depends_on_id::text AS other, dep_type AS on \
           FROM oe_permits_requirement_dependency WHERE project_id = $1 ORDER BY created_at",
    )
    .bind(project)
    .fetch_all(db)
    .await
    .map_err(failed)
}

/// The requirements of the project by id.
pub(crate) async fn needs(db: &mut PgConnection, project: &str) -> Result<HashMap<String, Needed>, Stop> {
    let rows: Vec<Needed> = sqlx::query_as(
        "SELECT r.id, r.applicable, a.status, \
                (SELECT d.outcome FROM oe_permits_decision d \
                  WHERE d.project_id = r.project_id AND d.application_id = a.id \
                  ORDER BY d.revision DESC, d.created_at LIMIT 1) AS outcome, \
                a.kind IS NOT DISTINCT FROM 'discharge_of_conditions' OR EXISTS ( \
                    SELECT 1 FROM oe_permits_permit p WHERE p.project_id = r.project_id \
                       AND p.requirement_id = r.id AND p.status = 'in_force') AS live \
           FROM oe_permits_requirement r LEFT JOIN LATERAL ( \
                SELECT t.id, t.kind, t.status FROM oe_permits_application t \
                 WHERE t.project_id = r.project_id AND t.requirement_id = r.id \
                   AND t.kind IN ('new', 'early_start', 'discharge_of_conditions') \
                 ORDER BY t.kind = 'discharge_of_conditions', t.attempt DESC, t.created_at LIMIT 1) a ON true \
          WHERE r.project_id = $1",
    )
    .bind(project)
    .fetch_all(db)
    .await
    .map_err(failed)?;
    Ok(rows.into_iter().map(|row| (row.id.clone(), row)).collect())
}

/// Rule 3: whatever the requirement waits for is granted, or filed where that is enough.
async fn nothing_to_wait_for(db: &mut PgConnection, project: &str, requirement: &str) -> Result<bool, Stop> {
    let mut edges = edges(db, project).await?;
    edges.retain(|edge| edge.requirement == requirement);
    if edges.is_empty() {
        return Ok(true);
    }
    let needs = needs(db, project).await?;
    Ok(edges.iter().all(|edge| needs.get(&edge.other).is_some_and(|need| need.satisfies(&edge.on))))
}

/// `_admit_submit`: what only a query tells against filing.
pub(crate) async fn not_yet(
    ctx: &Ctx,
    user: &Principal,
    db: &mut PgConnection,
    row: &Application,
) -> Result<Option<&'static str>, Stop> {
    let waits = matches!(row.kind.as_str(), "new" | "early_start");
    if waits && !nothing_to_wait_for(db, ctx.project()?, &row.requirement_id.0).await? {
        return Ok(Some("dependency_not_met"));
    }
    if row.state != "internal_review" || released(ctx, user, db, row).await? {
        return Ok(None);
    }
    Ok(Some(if row.approval_instance_id.is_some() { "internal_release_pending" } else { "release_needs_manager" }))
}

/// The internal release: an approval that has to be through, or the word of a manager.
async fn released(ctx: &Ctx, user: &Principal, db: &mut PgConnection, row: &Application) -> Result<bool, Stop> {
    let Some(instance) = &row.approval_instance_id else { return ctx.holds(user, "permits.manage") };
    let status: Option<String> = sqlx::query_scalar("SELECT status FROM oe_approval_routes_instance WHERE id = $1")
        .bind(&instance.0)
        .fetch_optional(db)
        .await?;
    Ok(status.as_deref() == Some("approved"))
}

/// The conditions a discharge application speaks for go with it.
async fn discharges(
    db: &mut PgConnection,
    project: &str,
    row: &Application,
    target: &str,
    history: &mut Vec<History>,
) -> Result<(), Stop> {
    for named in row.discharges_condition_ids.0.iter().flatten() {
        if *named == json!("") {
            continue;
        }
        let condition = id(named).ok_or(REFUSED)?;
        let status: Option<String> =
            sqlx::query_scalar("SELECT status FROM oe_permits_condition WHERE project_id = $1 AND id = $2 FOR UPDATE")
                .bind(project)
                .bind(&condition)
                .fetch_optional(&mut *db)
                .await?;
        let (Some(from), condition) = (status, condition.as_str()) else { continue };
        let (to, description, reason) = match (target, from.as_str()) {
            ("submitted", "open" | "evidence_submitted") => {
                ("discharge_applied", "discharge applied for", "discharge applied for")
            }
            ("withdrawn", "discharge_applied") => {
                ("open", "discharge refused or withdrawn", "discharge application withdrawn")
            }
            _ => continue,
        };
        conditions::set_status(db, condition, to).await?;
        history.push(conditions::moved(project, condition, &from, to, description, reason));
    }
    Ok(())
}

pub(crate) fn status_changed(
    entity_type: &'static str,
    project: &str,
    id: &str,
    (from, to): (&str, &str),
    description: &str,
    reason: &str,
) -> History {
    let mut metadata = Map::new();
    metadata.insert("transition_description".to_owned(), description.into());
    metadata.insert("project_id".to_owned(), project.into());
    let row = Activity { entity_type, entity_id: id.to_owned(), action: "status_changed", module: None, metadata };
    let history = History::Moved { row, from: from.to_owned(), to: to.to_owned() };
    if reason.is_empty() { history } else { history.because(reason) }
}

/// `transition_application`
pub(crate) async fn transition(ctx: Ctx, user: Principal, asked: Step, mut change: Change) -> Result<Written, Stop> {
    let (project, id) = (ctx.project()?, ctx.id("application_id")?);
    told(asked.on_date)?;
    let (internal_review, route): (bool, Option<String>) =
        sqlx::query_as("SELECT internal_review, approval_route_id::text FROM oe_permits_roadmap WHERE project_id = $1")
            .bind(project)
            .fetch_optional(change.db())
            .await?
            .ok_or(REFUSED)?;
    let row = held(change.db(), project, id).await?;
    let target = asked.target.as_str();
    if !guards::may_move(&row.state, target, internal_review) {
        return Err(REFUSED);
    }
    let description = described(&row.state, target).ok_or(REFUSED)?;
    let when = asked.on_date.unwrap_or_else(|| OffsetDateTime::now_utc().date());
    let (mut history, mut events) = (Vec::new(), Vec::new());
    let mut update = Update::new("oe_permits_application");
    update.put("status", target, "");
    if target == "submitted" {
        if not_yet(&ctx, &user, change.db(), &row).await?.is_some() {
            return Err(REFUSED);
        }
        for (name, old) in [("submitted_at", &row.submitted_at), ("received_at", &row.received_at)] {
            if old.is_none() {
                update.put(name, when, "");
            }
        }
    }
    if target == "validated" {
        update.put("validated_at", when, "");
    }
    if let Some(route) = route.filter(|_| target == "internal_review") {
        let ours: Option<bool> = sqlx::query_scalar(
            "SELECT coalesce(project_id::text = $2, false) FROM oe_approval_routes_route WHERE id = $1",
        )
        .bind(&route)
        .bind(project)
        .fetch_optional(change.db())
        .await?;
        if ours != Some(true) {
            return Err(REFUSED);
        }
        let (started, began, event) = approval::start(&mut change, &user, &route, "permit_application", id).await?;
        update.put("approval_instance_id", started.id, "");
        history.push(began);
        events.push(event);
    }
    update.run(id, change.db()).await?;
    let steps = (row.state.as_str(), target);
    history.push(status_changed("permit_application", project, id, steps, description, &asked.reason));
    if row.kind == DISCHARGE {
        discharges(change.db(), project, &row, target, &mut history).await?;
    }
    if target == "submitted" {
        let data = json!({"project_id": project, "application_id": id, "requirement_id": row.requirement_id.0});
        let object = format!("application:{id}");
        events.push(Event { name: "permits.application.submitted", source_module: "permits", object, data });
    }
    let reply = Reply::json(&held(change.db(), project, id).await?)?;
    let events = if events.is_empty() { Events::Silent("Python publishes none") } else { Events::Send(events) };
    Ok(change.done(reply, History::Several(history), events))
}

// ── what is overdue ────────────────────────────────────────────────────

#[derive(FromRow)]
struct Overdue {
    id: String,
    number: String,
    due_date: Date,
    owner_user_id: Option<String>,
    hse: bool,
    told: bool,
    escalated: bool,
}

#[derive(FromRow)]
struct Sweep {
    escalation_days: i32,
    roadmap_area_code: String,
    conditions_area_code: String,
}

/// Who owns the area that hosts the roadmap or, for safety and environment, the conditions.
async fn area_owner(ctx: &Ctx, sweep: &Sweep, hse: bool) -> Result<Option<String>, Stop> {
    let Some(model) = governance::catalogue(ctx).await? else { return Ok(None) };
    let own = Some(&sweep.conditions_area_code).filter(|code| hse && !code.is_empty());
    let own = own.or_else(|| Some(&sweep.roadmap_area_code).filter(|code| !code.is_empty()));
    let Some(code) = own.or_else(|| model.host("permits").map(|host| &host.area)) else { return Ok(None) };
    let owner: Option<Option<String>> = sqlx::query_scalar(
        "SELECT owner_user_id::text FROM oe_governance_area \
          WHERE project_id = $1 AND code = $2 AND NOT retired ORDER BY sort_order LIMIT 1",
    )
    .bind(ctx.project()?)
    .bind(code)
    .fetch_optional(&ctx.pool)
    .await?;
    Ok(owner.flatten())
}

#[derive(Default, Serialize)]
struct Swept {
    notified: Vec<String>,
    escalated: Vec<String>,
    unescalated: Vec<String>,
    lapsed: Vec<String>,
}

/// `escalate`: the hourly sweep of one project, now.
pub(crate) async fn escalate(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let today = OffsetDateTime::now_utc().date();
    let sweep: Sweep = sqlx::query_as(
        "SELECT escalation_days, roadmap_area_code, conditions_area_code FROM oe_permits_roadmap WHERE project_id = $1",
    )
    .bind(project)
    .fetch_optional(change.db())
    .await?
    .ok_or(REFUSED)?;
    let lead: Option<String> = sqlx::query_scalar("SELECT owner_id::text FROM oe_projects_project WHERE id = $1")
        .bind(project)
        .fetch_optional(change.db())
        .await?
        .flatten();
    let rows: Vec<Overdue> = sqlx::query_as(
        "SELECT id, number, due_date, owner_user_id, overdue_notified_at IS NOT NULL AS told, \
                escalated_at IS NOT NULL AS escalated, coalesce(hse_override, topic IN \
                ('hse', 'environment', 'noise', 'traffic', 'ecology', 'fire')) AS hse \
           FROM oe_permits_condition \
          WHERE project_id = $1 AND confirmed AND due_date < $2 \
            AND status IN ('open', 'evidence_submitted', 'discharge_applied', 'breach') \
            AND (overdue_notified_at IS NULL OR escalated_at IS NULL) \
          ORDER BY permit_id, number, created_at FOR UPDATE",
    )
    .bind(project)
    .bind(today)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let (mut swept, mut events, mut history) = (Swept::default(), Vec::new(), Vec::new());
    for row in rows {
        let Overdue { id, number, due_date, owner_user_id, .. } = row;
        let words = Map::from_iter([
            ("project_id".to_owned(), Value::from(project)),
            ("number".to_owned(), Value::from(number)),
            ("due_date".to_owned(), Value::from(due_date.to_string())),
        ]);
        if !row.told {
            sqlx::query(
                "UPDATE oe_permits_condition SET overdue_notified_at = clock_timestamp(), \
                 updated_at = clock_timestamp() WHERE id = $1",
            )
            .bind(&id)
            .execute(change.db())
            .await?;
            let people: HashSet<String> = owner_user_id.into_iter().chain(lead.clone()).collect();
            for person in people {
                let person = Some(person.as_str());
                events.extend(conditions::notify(change.db(), person, "condition_overdue", &id, words.clone()).await?);
            }
            let data = json!({"project_id": project, "condition_id": id});
            events.push(conditions::event("permits.condition.overdue", &id, data));
            swept.notified.push(id.clone());
        }
        if row.escalated || today <= due_date + Duration::days(sweep.escalation_days.into()) {
            continue;
        }
        let Some(owner) = area_owner(&ctx, &sweep, row.hse).await? else {
            swept.unescalated.push(id);
            continue;
        };
        events.extend(conditions::notify(change.db(), Some(&owner), "condition_escalated", &id, words).await?);
        sqlx::query(
            "UPDATE oe_permits_condition SET escalated_at = clock_timestamp(), updated_at = clock_timestamp() \
              WHERE id = $1",
        )
        .bind(&id)
        .execute(change.db())
        .await?;
        swept.escalated.push(id);
    }
    let permits: Vec<(String, bool)> = sqlx::query_as(
        "SELECT id, start_notified_at IS NULL FROM oe_permits_permit \
          WHERE project_id = $1 AND status = 'in_force' AND valid_until < $2 \
            AND (start_notified_at IS NULL OR paused_since IS NOT NULL) ORDER BY created_at FOR UPDATE",
    )
    .bind(project)
    .bind(today)
    .fetch_all(change.db())
    .await?;
    for (permit, unused) in permits {
        sqlx::query("UPDATE oe_permits_permit SET status = 'lapsed', updated_at = clock_timestamp() WHERE id = $1")
            .bind(&permit)
            .execute(change.db())
            .await?;
        let reason = if unused { "not started within validity" } else { "work interrupted beyond the allowed period" };
        let steps = ("in_force", "lapsed");
        let description = step(steps.0, steps.1).ok_or(REFUSED)?;
        history.push(status_changed("authority_permit", project, &permit, steps, description, reason));
        let data = json!({"project_id": project, "permit_id": permit, "state": "lapsed"});
        let object = format!("permit:{permit}");
        events.push(Event { name: "permits.permit.state_changed", source_module: "permits", object, data });
        events.push(conditions::readiness(project));
        swept.lapsed.push(permit);
    }
    let history = if history.is_empty() { History::Silent("Python notes none") } else { History::Several(history) };
    let events = if events.is_empty() { Events::Silent("nothing is overdue") } else { Events::Send(events) };
    Ok(change.done(Reply::json(&swept)?, history, events))
}
