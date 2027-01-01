//! A new application, the events that stop or extend its clock, and a register of conditions that is
//! complete again.
//!
//! Every refusal is forwarded: Python words it in the language of the reader.

use std::collections::HashSet;

use oe_core::{
    Activity, Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::{day, id, list, one_of, stripped, whole},
    json::dumps,
    new_id,
    stored::{Id, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};
use time::Date;

use crate::{
    applications::{DISCHARGE, described, held, status_changed},
    conditions, or_empty,
    types::{Extension, Types, types},
    write::told,
};

const REFUSED: Stop = Stop::Forward("an application or a decision that Python refuses");
const QUIET: Events = Events::Silent("Python publishes none");

const KINDS: [&str; 6] =
    ["new", "variation", "amendment_non_material", "extension_of_validity", DISCHARGE, "early_start"];
const EVENTS: [&str; 4] = ["stop", "resume", "extension_agreed", "extension_by_authority"];
const UNITS: [&str; 5] = ["calendar_days", "working_days", "weeks", "months", "years"];

fn noted(entity_type: &'static str, id: &str, action: &'static str, metadata: Value) -> Activity {
    let metadata = match metadata {
        Value::Object(fields) => fields,
        _ => Map::new(),
    };
    Activity { entity_type, entity_id: id.to_owned(), action, module: Some("permits"), metadata }
}

/// The permit type and the clock variant of a requirement, which stays locked.
async fn needed(db: &mut PgConnection, project: &str, requirement: &str) -> Result<(String, String), Stop> {
    sqlx::query_as(
        "SELECT permit_type_code, clock_variant FROM oe_permits_requirement \
          WHERE project_id = $1 AND id = $2 FOR UPDATE",
    )
    .bind(project)
    .bind(requirement)
    .fetch_optional(db)
    .await?
    .ok_or(REFUSED)
}

// ── a new application ──────────────────────────────────────────────────

pub(crate) struct New {
    requirement: String,
    kind: String,
    parent: Option<String>,
    authority_name: String,
    authority_reference: String,
    cycles: Vec<String>,
    submission: Option<String>,
    container: Option<String>,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "requirement_id",
            "kind",
            "parent_permit_id",
            "discharges_condition_ids",
            "authority_name",
            "authority_reference",
            "review_cycle_ids",
            "submission_id",
            "cde_container_id",
        ])?;
        let ids = |name| fields.get(name, list(0, usize::MAX, id))?.or(Vec::new());
        // Only a discharge looks at them.
        ids("discharges_condition_ids")?;
        Ok(Self {
            requirement: fields.get("requirement_id", id)?.required()?,
            kind: fields.get("kind", one_of(&KINDS))?.or("new".to_owned())?,
            parent: fields.get("parent_permit_id", id)?.optional(),
            authority_name: fields.get("authority_name", stripped(0, 255))?.or(String::new())?,
            authority_reference: fields.get("authority_reference", stripped(0, 120))?.or(String::new())?,
            cycles: ids("review_cycle_ids")?,
            submission: fields.get("submission_id", id)?.optional(),
            container: fields.get("cde_container_id", id)?.optional(),
        })
    }
}

/// Rule 14: what an extension of the validity is filed for.
async fn extends(db: &mut PgConnection, project: &str, new: &New) -> Result<(), Stop> {
    let parent: Option<(String, String)> = sqlx::query_as(
        "SELECT status, requirement_id::text FROM oe_permits_permit WHERE project_id = $1 AND id = $2 FOR UPDATE",
    )
    .bind(project)
    .bind(&new.parent)
    .fetch_optional(db)
    .await?;
    let fits = parent.is_some_and(|(status, requirement)| {
        matches!(status.as_str(), "in_force" | "suspended" | "lapsed") && requirement == new.requirement
    });
    if fits { Ok(()) } else { Err(REFUSED) }
}

/// `create_application`
pub(crate) async fn create(ctx: Ctx, user: Principal, mut new: New, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let types = types(&ctx).await?.ok_or(REFUSED)?;
    let (code, _) = needed(change.db(), project, &new.requirement).await?;
    let scope = &types.get(&code).ok_or(REFUSED)?.scope;
    match new.kind.as_str() {
        "new" => new.parent = None,
        "early_start" if scope == "early_start" => new.parent = None,
        "extension_of_validity" => extends(change.db(), project, &new).await?,
        "early_start" => return Err(REFUSED),
        _ => return Err(Stop::Forward("the delivery model says who files this, which only Python asks")),
    }
    let (attempt, open): (i32, bool) = sqlx::query_as(
        "SELECT coalesce(max(attempt), 0) + 1, coalesce(bool_or(status NOT IN ('decided', 'withdrawn')), false) \
           FROM oe_permits_application WHERE project_id = $1 AND requirement_id = $2 AND kind = $3",
    )
    .bind(project)
    .bind(&new.requirement)
    .bind(&new.kind)
    .fetch_one(change.db())
    .await?;
    if open && new.kind != "extension_of_validity" {
        return Err(REFUSED);
    }
    for cycle in &new.cycles {
        conditions::linked(change.db(), "review_cycle", cycle, project).await?;
    }
    for (kind, link) in [("submission", &new.submission), ("cde_container", &new.container)] {
        if let Some(link) = link {
            conditions::linked(change.db(), kind, link, project).await?;
        }
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_permits_application \
         (id, created_at, updated_at, project_id, requirement_id, attempt, kind, parent_permit_id, \
          discharges_condition_ids, applicant_role, applicant_source, authority_name, authority_reference, \
          review_cycle_ids, submission_id, cde_container_id, status, appeal_note, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, '[]'::json, '', '', $7, $8, $9::text::json, $10, $11, 'planned', '', $12 \
           FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(&new.requirement)
    .bind(attempt)
    .bind(&new.kind)
    .bind(&new.parent)
    .bind(&new.authority_name)
    .bind(&new.authority_reference)
    .bind(dumps(&json!(new.cycles)))
    .bind(&new.submission)
    .bind(&new.container)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&held(change.db(), project, &id).await?)?.created();
    let row = noted("permit_application", &id, "application_created", json!({"kind": new.kind}));
    Ok(change.done(reply, History::Rows(vec![row]), QUIET))
}

// ── the clock ──────────────────────────────────────────────────────────

pub(crate) struct Tick {
    kind: String,
    at: Date,
    period: Option<i64>,
    unit: Option<String>,
    reason: String,
}

impl Input for Tick {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["kind", "at", "period", "unit", "reason"])?;
        Ok(Self {
            kind: fields.get("kind", one_of(&EVENTS))?.required()?,
            at: fields.get("at", day)?.required()?,
            period: fields.get("period", whole(1, 3650))?.optional(),
            unit: fields.get("unit", one_of(&UNITS))?.optional(),
            reason: fields.get("reason", stripped(0, usize::MAX))?.or(String::new())?,
        })
    }
}

impl Tick {
    /// `check_stop` and `check_extension` against the kinds of the events so far, in order.
    fn fits(&self, before: &[String], allowed: &Extension) -> bool {
        let stopped = before.iter().rev().find(|kind| matches!(kind.as_str(), "stop" | "resume"));
        let stopped = stopped.is_some_and(|kind| kind == "stop");
        match (self.kind.as_str(), self.period, &self.unit) {
            ("stop", ..) => !stopped,
            ("resume", ..) => stopped,
            ("extension_agreed", Some(_), Some(_)) => allowed.mode == "by_agreement",
            ("extension_by_authority", Some(period), Some(unit)) => {
                allowed.mode == "by_authority_once"
                    && !before.contains(&self.kind)
                    && !(allowed.reason_required && self.reason.is_empty())
                    && allowed.unit.as_ref() == Some(unit)
                    && allowed.max.is_none_or(|most| period <= most)
            }
            _ => false,
        }
    }
}

#[derive(Serialize)]
struct Ticked {
    id: String,
    application_id: String,
    kind: String,
    at: String,
    period: Option<i64>,
    unit: Option<String>,
    reason: String,
}

/// `add_clock_event`
pub(crate) async fn tick(ctx: Ctx, user: Principal, new: Tick, mut change: Change) -> Result<Written, Stop> {
    let (project, application) = (ctx.project()?, ctx.id("application_id")?);
    told(Some(new.at))?;
    let types = types(&ctx).await?.ok_or(REFUSED)?;
    let row = held(change.db(), project, application).await?;
    let from = row.state.as_str();
    if !matches!(from, "submitted" | "validated" | "under_review" | "info_requested") {
        return Err(REFUSED);
    }
    let (code, variant) = needed(change.db(), project, &row.requirement_id.0).await?;
    let held = types.get(&code).ok_or(REFUSED)?;
    let none = Extension::default();
    // The period of a permit type is the period of the permit, not of a discharge filed under it.
    let allowed = if row.kind == DISCHARGE && held.category != "discharge" {
        &none
    } else if held.clock.has(&variant) {
        &held.clock.extension
    } else {
        return Err(REFUSED);
    };
    let before: Vec<String> = sqlx::query_scalar(
        "SELECT kind FROM oe_permits_clock_event WHERE project_id = $1 AND application_id = $2 \
          ORDER BY event_date, created_at",
    )
    .bind(project)
    .bind(application)
    .fetch_all(change.db())
    .await?;
    if !new.fits(&before, allowed) {
        return Err(REFUSED);
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_permits_clock_event \
         (id, created_at, updated_at, project_id, application_id, kind, event_date, period, unit, reason, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::bigint::integer, $7, $8, $9 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(application)
    .bind(&new.kind)
    .bind(new.at)
    .bind(new.period)
    .bind(&new.unit)
    .bind(&new.reason)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let step = match (new.kind.as_str(), from) {
        ("stop", "submitted" | "validated" | "under_review") => {
            let reason = if new.reason.is_empty() { "clock stopped" } else { new.reason.as_str() };
            Some(("info_requested", reason))
        }
        ("resume", "info_requested") => Some(("under_review", "clock resumed")),
        _ => None,
    };
    let mut history = Vec::new();
    if let Some((to, reason)) = step {
        sqlx::query("UPDATE oe_permits_application SET status = $1, updated_at = clock_timestamp() WHERE id = $2")
            .bind(to)
            .bind(application)
            .execute(change.db())
            .await?;
        let words = described(from, to).ok_or(REFUSED)?;
        history.push(status_changed("permit_application", project, application, (from, to), words, reason));
    }
    let action = match new.kind.as_str() {
        "stop" => "clock_stop",
        "resume" => "clock_resume",
        "extension_agreed" => "clock_extension_agreed",
        _ => "clock_extension_by_authority",
    };
    let at = new.at.to_string();
    let sent = json!({"kind": new.kind, "at": at, "period": new.period, "unit": new.unit, "reason": new.reason});
    history.push(History::Rows(vec![noted("permit_application", application, action, sent)]));
    let Tick { kind, period, unit, reason, .. } = new;
    let shown = Ticked { id, application_id: application.to_owned(), kind, at, period, unit, reason };
    Ok(change.done(Reply::json(&shown)?.created(), History::Several(history), QUIET))
}

// ── conditions to follow ───────────────────────────────────────────────

#[derive(Serialize, FromRow)]
struct Decision {
    id: Id,
    application_id: Id,
    revision: i32,
    supersedes_id: Option<Id>,
    outcome: String,
    decision_date: String,
    served_date: Option<String>,
    reference: String,
    scope_note: String,
    #[serde(serialize_with = "or_empty")]
    scope_activity_ids: Stored<Option<Vec<Value>>>,
    conditions_pending: bool,
    appeal_deadline: Option<String>,
    document_revision_id: Option<Id>,
    content_hash: String,
    deemed: bool,
    decided_by: Option<Id>,
    #[serde(skip)]
    newest: bool,
}

/// Rule 10: an early start carries an obligation to restore, and security where the type allows it.
fn restores(types: &Types, code: &str, scope: &str, rows: &[(String, String, String)]) -> bool {
    let held = types.get(code);
    if scope != "early_start" && held.is_none_or(|held| held.scope != "early_start") {
        return true;
    }
    let live = rows
        .iter()
        .filter(|(kind, _, status)| kind == "obligation" && !matches!(status.as_str(), "superseded" | "waived"));
    let purposes: HashSet<&str> = live.map(|(_, purpose, _)| purpose.as_str()).collect();
    purposes.contains("restoration")
        && (held.is_none_or(|held| !held.security_possible) || purposes.contains("security"))
}

/// `complete_register`
pub(crate) async fn complete(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let (project, id) = (ctx.project()?, ctx.id("decision_id")?);
    let mut row: Decision = sqlx::query_as(
        "SELECT id, application_id, revision, supersedes_id, outcome, decision_date::text AS decision_date, \
                served_date::text AS served_date, reference, scope_note, \
                scope_activity_ids::text AS scope_activity_ids, conditions_pending, \
                appeal_deadline::text AS appeal_deadline, document_revision_id, content_hash, deemed, decided_by, \
                NOT EXISTS (SELECT 1 FROM oe_permits_decision o WHERE o.project_id = d.project_id \
                               AND o.application_id = d.application_id AND o.revision > d.revision) AS newest \
           FROM oe_permits_decision d WHERE project_id = $1 AND id = $2 FOR UPDATE",
    )
    .bind(project)
    .bind(id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?
    .ok_or(REFUSED)?;
    if !row.newest || !row.conditions_pending {
        return Err(REFUSED);
    }
    let permit: Option<(String, String, String)> =
        sqlx::query_as("SELECT id::text, permit_type_code, scope FROM oe_permits_permit WHERE decision_id = $1")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    if let Some((permit, code, scope)) = permit {
        let rows: Vec<(String, String, String)> = sqlx::query_as(
            "SELECT kind, purpose, status FROM oe_permits_condition \
              WHERE project_id = $1 AND permit_id = $2 AND confirmed",
        )
        .bind(project)
        .bind(&permit)
        .fetch_all(change.db())
        .await?;
        let types = types(&ctx).await?.ok_or(REFUSED)?;
        let missing = row.outcome == "granted_with_conditions" && rows.is_empty();
        if missing || !restores(&types, &code, &scope, &rows) {
            return Err(REFUSED);
        }
    }
    sqlx::query(
        "UPDATE oe_permits_decision SET conditions_pending = false, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .execute(change.db())
    .await?;
    row.conditions_pending = false;
    let history = History::Rows(vec![noted("permit_decision", id, "register_completed", Value::Null)]);
    Ok(change.done(Reply::json(&row)?, history, Events::Send(vec![conditions::readiness(project)])))
}

#[cfg(test)]
mod tests {
    use oe_core::text::day;

    use super::*;

    #[test]
    fn a_clock_stops_once_and_is_extended_as_the_catalogue_says() {
        let fits = |kind: &str, period, before: &[&str], allowed: &Extension| {
            let before: Vec<String> = before.iter().map(|kind| (*kind).to_owned()).collect();
            let (kind, at) = (kind.to_owned(), day("2026-03-01").expect("a day"));
            Tick { kind, at, period, unit: period.map(|_| "months".to_owned()), reason: "x".to_owned() }
                .fits(&before, allowed)
        };
        let none = Extension::default();
        assert!(fits("stop", None, &[], &none));
        assert!(!fits("stop", None, &["stop", "extension_agreed"], &none));
        assert!(fits("resume", None, &["stop"], &none));
        assert!(!fits("resume", None, &["stop", "resume"], &none));
        assert!(!fits("extension_agreed", Some(1), &[], &none));
        let once = Extension {
            mode: "by_authority_once".to_owned(),
            max: Some(3),
            unit: Some("months".to_owned()),
            reason_required: true,
        };
        assert!(fits("extension_by_authority", Some(3), &[], &once));
        assert!(!fits("extension_by_authority", Some(4), &[], &once));
        assert!(!fits("extension_by_authority", None, &[], &once));
        assert!(!fits("extension_by_authority", Some(3), &["extension_by_authority"], &once));
    }
}
