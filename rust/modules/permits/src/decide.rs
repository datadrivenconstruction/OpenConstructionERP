//! The decision of the authority on an application and all that follows from it: `record_decision`.
//!
//! Every refusal is forwarded: Python words it in the language of the reader.

use std::collections::HashSet;

use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::{day, flag, id, list, one_of, stripped},
    json::dumps,
    new_id,
    stored::failed,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::PgConnection;
use time::{Date, OffsetDateTime};

use crate::{
    Application,
    applications::{DISCHARGE, held, status_changed},
    conditions::{self, Answered, Entered, entered},
    drawer,
    filings::{self, decision, needed, noted, sorted},
    requirement::{self, Requirement},
    types::{Type, types},
    write::{PERMIT, Permit, told},
};

const REFUSED: Stop = Stop::Forward("a decision that Python refuses");

const OUTCOMES: [&str; 6] =
    ["granted", "granted_with_conditions", "partially_granted", "refused", "deemed_granted", "withdrawn"];

pub(crate) struct Decided {
    outcome: String,
    on: Date,
    served: Option<Date>,
    reference: String,
    scope_note: String,
    activities: Vec<String>,
    conditions: Vec<Entered>,
    pending: bool,
    appeal: Option<Date>,
    document: Option<String>,
    security: Option<String>,
    currency: String,
    discharged: Option<Vec<String>>,
    removed: Vec<String>,
}

/// `^\d{1,14}(\.\d{1,4})?$` as `str(Decimal(...))` writes it.
fn security(value: &Value) -> Option<String> {
    let text = value.as_str()?.trim();
    let digits = |part: &str, most| (1..=most).contains(&part.len()) && part.bytes().all(|b| b.is_ascii_digit());
    let (whole, part) = match text.split_once('.') {
        Some((whole, part)) => (whole, Some(part)),
        None => (text, None),
    };
    if !digits(whole, 14) || part.is_some_and(|part| !digits(part, 4)) {
        return None;
    }
    let bare = whole.trim_start_matches('0');
    let bare = if bare.is_empty() { "0" } else { bare };
    Some(part.map_or_else(|| bare.to_owned(), |part| format!("{bare}.{part}")))
}

/// `^([A-Za-z]{3})?$`
fn currency(value: &Value) -> Option<String> {
    let text = value.as_str()?.trim();
    let fits = text.is_empty() || (text.len() == 3 && text.bytes().all(|b| b.is_ascii_alphabetic()));
    fits.then(|| text.to_ascii_uppercase())
}

impl Input for Decided {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "outcome",
            "decision_date",
            "served_date",
            "reference",
            "scope_note",
            "scope_activity_ids",
            "conditions",
            "conditions_pending",
            "appeal_deadline",
            "document_revision_id",
            "security_amount",
            "security_currency",
            "discharged_condition_ids",
            "removed_condition_numbers",
        ])?;
        let long = usize::MAX;
        let condition = |value: &Value| Fields::of(value).and_then(|fields| entered(&fields, false).ok());
        let new = Self {
            outcome: fields.get("outcome", one_of(&OUTCOMES))?.required()?,
            on: fields.get("decision_date", day)?.required()?,
            served: fields.get("served_date", day)?.optional(),
            reference: fields.get("reference", stripped(0, 120))?.or(String::new())?,
            scope_note: fields.get("scope_note", stripped(0, long))?.or(String::new())?,
            activities: fields.get("scope_activity_ids", list(0, long, id))?.or(Vec::new())?,
            conditions: fields.get("conditions", list(0, long, condition))?.or(Vec::new())?,
            pending: fields.get("conditions_pending", flag)?.or(false)?,
            appeal: fields.get("appeal_deadline", day)?.optional(),
            document: fields.get("document_revision_id", id)?.optional(),
            security: fields.get("security_amount", security)?.optional(),
            currency: fields.get("security_currency", currency)?.or(String::new())?,
            discharged: fields.get("discharged_condition_ids", list(0, long, id))?.optional(),
            removed: fields.get("removed_condition_numbers", list(0, long, stripped(0, long)))?.or(Vec::new())?,
        };
        if new.security.is_some() == new.currency.is_empty() { Err(REFUSED) } else { Ok(new) }
    }
}

impl Decided {
    fn favourable(&self) -> bool {
        !matches!(self.outcome.as_str(), "refused" | "withdrawn")
    }

    /// What the decision itself lacks.
    fn sound(&self) -> bool {
        self.conditions.iter().all(Entered::sound)
            && match self.outcome.as_str() {
                "granted_with_conditions" => self.pending || !self.conditions.is_empty(),
                "partially_granted" => !self.scope_note.is_empty(),
                _ => true,
            }
    }

    /// Rule 10: an early start carries an obligation to restore, and security where the type allows it.
    fn restores(&self, kind: &Type) -> bool {
        let purposes: HashSet<&str> = self.conditions.iter().filter_map(Entered::obliges).collect();
        purposes.contains("restoration") && (!kind.security_possible || purposes.contains("security"))
    }
}

/// The permit that the application changes, locked.
struct Parent {
    id: String,
    status: String,
    until: Option<Date>,
}

/// Rule 14: it may have been revoked, lapsed or varied since the filing.
async fn parent(db: &mut PgConnection, project: &str, row: &Application) -> Result<Parent, Stop> {
    let id = row.parent_permit_id.as_ref().ok_or(REFUSED)?;
    let found: Option<(String, Option<Date>)> = sqlx::query_as(
        "SELECT status, valid_until FROM oe_permits_permit WHERE project_id = $1 AND id = $2 FOR UPDATE",
    )
    .bind(project)
    .bind(&id.0)
    .fetch_optional(db)
    .await?;
    let (status, until) = found.ok_or(REFUSED)?;
    let extended = row.kind == "extension_of_validity" && status == "lapsed";
    if !extended && !matches!(status.as_str(), "in_force" | "suspended") {
        return Err(REFUSED);
    }
    Ok(Parent { id: id.0.clone(), status, until })
}

#[derive(Serialize)]
struct Answer {
    decision: filings::Decision,
    permit: Option<Permit>,
    follow_up_requirement: Option<Requirement>,
    next: &'static [&'static str],
}

/// What a decision writes next to itself.
#[derive(Default)]
struct Trail {
    history: Vec<History>,
    events: Vec<Event>,
}

pub(crate) async fn decide(ctx: Ctx, user: Principal, new: Decided, mut change: Change) -> Result<Written, Stop> {
    let (project, id) = (ctx.project()?, ctx.id("application_id")?);
    told(Some(new.on))?;
    told(new.served)?;
    let types = types(&ctx).await?.ok_or(REFUSED)?;
    let row = held(change.db(), project, id).await?;
    if !matches!(row.state.as_str(), "submitted" | "validated" | "under_review" | "info_requested") || !new.sound() {
        return Err(REFUSED);
    }
    let (code, _) = needed(change.db(), project, &row.requirement_id.0).await?;
    let kind = types.get(&code).ok_or(REFUSED)?;
    if let Some(document) = &new.document {
        conditions::linked(change.db(), "cde_revision", document, project).await?;
    }
    for activity in &new.activities {
        conditions::linked(change.db(), "activity", activity, project).await?;
    }
    if new.outcome == "deemed_granted" {
        let clock = drawer::clock(&ctx, change.db(), &row, OffsetDateTime::now_utc().date()).await?;
        if clock.deemed_proposal.is_none() || (clock.deemed_requires_notice && new.document.is_none()) {
            return Err(REFUSED);
        }
    }
    let changes = matches!(row.kind.as_str(), "variation" | "amendment_non_material" | "extension_of_validity");
    let parent = if changes && new.favourable() { Some(parent(change.db(), project, &row).await?) } else { None };
    let early = row.kind == "early_start" || kind.scope == "early_start";
    if early && new.favourable() && !new.pending && !new.restores(kind) {
        return Err(REFUSED);
    }
    let made = record(change.db(), (project, id), &user, &new).await?;
    sqlx::query("UPDATE oe_permits_application SET status = 'decided', updated_at = clock_timestamp() WHERE id = $1")
        .bind(id)
        .execute(change.db())
        .await?;
    let reason = format!("decision {}", new.outcome);
    let step = (row.state.as_str(), "decided");
    let mut trail = Trail::default();
    trail.history.push(status_changed("permit_application", project, id, step, "decision recorded", &reason));
    let mut permit = None;
    match (row.kind.as_str(), &parent) {
        _ if !new.favourable() => {}
        ("extension_of_validity", Some(parent)) => {
            extend(change.db(), project, parent, kind, &mut trail).await?;
        }
        ("new" | "early_start" | "variation" | "amendment_non_material", _) => {
            permit =
                Some(grant(&ctx, &user, change.db(), (&row, &new, kind), &made, parent.as_ref(), &mut trail).await?);
        }
        _ => {}
    }
    if row.kind == DISCHARGE {
        discharge(&user, change.db(), project, (&row, &new), &mut trail).await?;
    }
    let partly = new.outcome == "partially_granted" && matches!(row.kind.as_str(), "new" | "early_start");
    let follow_up_requirement =
        if partly { Some(remaining(change.db(), project, &row.requirement_id.0).await?) } else { None };
    let data = json!({"outcome": new.outcome, "decision_id": made});
    trail.history.push(History::Rows(vec![noted("permit_application", id, "decision_recorded", data)]));
    trail.events.push(Event {
        name: "permits.decision.recorded",
        source_module: "permits",
        object: format!("application:{id}"),
        data: json!({"project_id": project, "application_id": id, "outcome": new.outcome}),
    });
    trail.events.push(conditions::readiness(project));
    let answer = Answer {
        decision: decision(change.db(), project, &made).await?,
        permit,
        follow_up_requirement,
        next: if new.outcome == "refused" { &["resubmit", "appeal_note"] } else { &[] },
    };
    let reply = Reply::json(&answer)?.created();
    Ok(change.done(reply, History::Several(trail.history), Events::Send(trail.events)))
}

/// The decision as it was received, with the hash of its words.
async fn record(
    db: &mut PgConnection,
    (project, application): (&str, &str),
    user: &Principal,
    new: &Decided,
) -> Result<String, Stop> {
    let conditions: Vec<Value> =
        new.conditions.iter().map(|held| json!({"number": held.number, "text": held.text()})).collect();
    let snapshot = json!({
        "outcome": new.outcome,
        "decision_date": new.on.to_string(),
        "reference": new.reference,
        "scope_note": new.scope_note,
        "conditions": conditions,
    });
    let id = new_id();
    let done = sqlx::query(
        "INSERT INTO oe_permits_decision \
         (id, created_at, updated_at, project_id, application_id, revision, outcome, decision_date, served_date, \
          reference, scope_note, scope_activity_ids, conditions_pending, appeal_deadline, document_revision_id, \
          content_hash, deemed, decided_by, snapshot) \
         SELECT $1, t, t, $2, $3, 1, $4, $5, $6, $7, $8, $9::text::json, $10, $11, $12, \
                encode(sha256(convert_to($13, 'UTF8')), 'hex'), $14, $15, $16::text::json \
           FROM clock_timestamp() t ON CONFLICT DO NOTHING",
    )
    .bind(&id)
    .bind(project)
    .bind(application)
    .bind(&new.outcome)
    .bind(new.on)
    .bind(new.served)
    .bind(&new.reference)
    .bind(&new.scope_note)
    .bind(dumps(&json!(new.activities)))
    .bind(new.pending)
    .bind(new.appeal)
    .bind(&new.document)
    .bind(dumps(&sorted(&snapshot)))
    .bind(new.outcome == "deemed_granted")
    .bind(&user.id)
    .bind(dumps(&snapshot))
    .execute(db)
    .await?;
    if done.rows_affected() == 0 { Err(REFUSED) } else { Ok(id) }
}

/// `_grant`, and `_vary` where the permit takes the place of another.
async fn grant(
    ctx: &Ctx,
    user: &Principal,
    db: &mut PgConnection,
    (row, new, kind): (&Application, &Decided, &Type),
    decision: &str,
    parent: Option<&Parent>,
    trail: &mut Trail,
) -> Result<Permit, Stop> {
    let project = ctx.project()?;
    let lapse = kind.validity.as_ref().and_then(|validity| validity.lapse_if_not_started.as_ref());
    let until = lapse.map(|lapse| lapse.after(new.served.unwrap_or(new.on))).transpose()?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_permits_permit \
         (id, created_at, updated_at, project_id, requirement_id, application_id, decision_id, permit_type_code, \
          scope, status, reference, revocable, security_amount, security_currency, valid_until) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, 'in_force', $8, $9, $10::text::numeric, $11, $12 \
           FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(&row.requirement_id.0)
    .bind(&row.id.0)
    .bind(decision)
    .bind(&kind.code)
    .bind(if new.outcome == "partially_granted" { "partial" } else { kind.scope.as_str() })
    .bind(&new.reference)
    .bind(kind.revocable)
    .bind(&new.security)
    .bind(&new.currency)
    .bind(until)
    .execute(&mut *db)
    .await?;
    let place = (id.clone(), Some(decision.to_owned()));
    if let Some(parent) = parent {
        let (history, events) =
            conditions::carry(ctx, user, db, (&parent.id, &place), &new.conditions, &new.removed).await?;
        trail.history.extend(history);
        trail.events.extend(events);
        supersede(db, parent, &id).await?;
        let words =
            if parent.status == "in_force" { "superseded by a variation or a new decision" } else { "superseded" };
        let step = (parent.status.as_str(), "superseded");
        trail.history.push(status_changed("authority_permit", project, &parent.id, step, words, "varied"));
    } else {
        for condition in &new.conditions {
            let made = conditions::insert(ctx, user, db, &place, condition).await?;
            trail.events.extend(conditions::announced(db, project, &id, &made, condition).await?);
        }
    }
    trail.events.push(Event {
        name: "permits.permit.state_changed",
        source_module: "permits",
        object: format!("permit:{id}"),
        data: json!({"project_id": project, "permit_id": id, "state": "in_force"}),
    });
    let mut permit: Permit = sqlx::query_as(PERMIT).bind(project).bind(&id).fetch_one(db).await.map_err(failed)?;
    // The row is not read again in Python: the amount shows as it was sent.
    permit.security_amount.clone_from(&new.security);
    Ok(permit)
}

/// The varied permit takes over the dates of the one before it.
async fn supersede(db: &mut PgConnection, parent: &Parent, by: &str) -> Result<(), Stop> {
    sqlx::query(
        "UPDATE oe_permits_permit n SET valid_until = o.valid_until, start_notified_at = o.start_notified_at, \
                paused_since = o.paused_since FROM oe_permits_permit o WHERE n.id = $1 AND o.id = $2",
    )
    .bind(by)
    .bind(&parent.id)
    .execute(&mut *db)
    .await?;
    sqlx::query(
        "UPDATE oe_permits_permit SET status = 'superseded', superseded_by_id = $1, updated_at = clock_timestamp() \
          WHERE id = $2",
    )
    .bind(by)
    .bind(&parent.id)
    .execute(db)
    .await?;
    Ok(())
}

/// `_extend`
async fn extend(
    db: &mut PgConnection,
    project: &str,
    parent: &Parent,
    kind: &Type,
    trail: &mut Trail,
) -> Result<(), Stop> {
    let Some(until) = parent.until else { return Ok(()) };
    let step = kind.validity.as_ref().and_then(|validity| validity.extension_per_request.as_ref()).ok_or(REFUSED)?;
    let until = step.after(until)?;
    sqlx::query(
        "UPDATE oe_permits_permit SET valid_until = $1, updated_at = clock_timestamp(), \
                status = CASE status WHEN 'lapsed' THEN 'in_force' ELSE status END WHERE id = $2",
    )
    .bind(until)
    .bind(&parent.id)
    .execute(db)
    .await?;
    if parent.status == "lapsed" {
        let (step, words) = (("lapsed", "in_force"), "validity extended");
        trail.history.push(status_changed("authority_permit", project, &parent.id, step, words, words));
    }
    let data = json!({"until": until.to_string()});
    trail.history.push(History::Rows(vec![noted("authority_permit", &parent.id, "validity_extended", data)]));
    Ok(())
}

/// `_apply_discharge_decision`. Nothing named is everything; an empty list is an answer too.
async fn discharge(
    user: &Principal,
    db: &mut PgConnection,
    project: &str,
    (row, new): (&Application, &Decided),
    trail: &mut Trail,
) -> Result<(), Stop> {
    let mut listed = Vec::new();
    for id in row.discharges_condition_ids.0.iter().flatten() {
        listed.push(id.as_str().ok_or(REFUSED)?.to_owned());
    }
    let chosen: &[String] = match &new.discharged {
        _ if !new.favourable() => &[],
        Some(named) => named,
        None => &listed,
    };
    if chosen.iter().any(|id| !listed.contains(id)) {
        return Err(REFUSED);
    }
    let by = Answered {
        application: &row.id.0,
        mode: if new.outcome == "deemed_granted" { "deemed_discharged" } else { "authority_discharged" },
        on: new.on,
        document: new.document.as_ref(),
    };
    for id in &listed {
        if let Some((history, event)) = conditions::answer((project, user), db, id, chosen.contains(id), &by).await? {
            trail.history.push(history);
            trail.events.extend(event);
        }
    }
    Ok(())
}

/// The requirement for what a partial permit leaves open.
async fn remaining(db: &mut PgConnection, project: &str, from: &str) -> Result<Requirement, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_permits_requirement (id, created_at, updated_at, project_id, permit_type_code, title, \
         applicable, applicability_rationale, applicant_role, applicant_source, applicant_rationale, \
         applicant_party, responsible_user_id, clock_variant, governance_area_code, conflict_accepted, \
         follow_up_of_id, proposed_from_route, sort_order) \
         SELECT $1, t, t, project_id, permit_type_code, \
                left(coalesce(nullif(title, ''), permit_type_code) || ' (remaining scope)', 255), true, '', \
                applicant_role, applicant_source, '', '', responsible_user_id, '', governance_area_code, false, id, \
                '', sort_order + 1 FROM oe_permits_requirement, clock_timestamp() t WHERE id = $2",
    )
    .bind(&id)
    .bind(from)
    .execute(&mut *db)
    .await?;
    requirement::held(db, project, &id).await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_security_is_a_plain_amount() {
        let read = |text: &str| security(&json!(text));
        assert_eq!(read("1000.50").as_deref(), Some("1000.50"));
        assert_eq!(read("007").as_deref(), Some("7"));
        assert_eq!(read("00.5").as_deref(), Some("0.5"));
        assert_eq!(read("0").as_deref(), Some("0"));
        for odd in ["", ".5", "5.", "-1", "1e3", "1.23456", "123456789012345"] {
            assert_eq!(read(odd), None, "{odd}");
        }
        assert_eq!(currency(&json!("eur")).as_deref(), Some("EUR"));
        assert_eq!(currency(&json!("EU")), None);
    }
}
