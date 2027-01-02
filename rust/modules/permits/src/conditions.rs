//! The life of a condition: register, proposals, evidence, discharge and the ongoing state.
//!
//! Every refusal is forwarded: Python words it in the language of the reader.

use oe_core::{
    Access, Activity, Change, Ctx, Entry, Event, Events, Fields, History, Input, Principal, Reply, Rule, Stop, Written,
    body::{day, flag, id, list, one_of, stripped},
    notice::{self, Notice},
    projects,
    stored::{Stored, failed},
    text::is_id,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};
use time::{Date, Duration, OffsetDateTime};

use crate::{Condition, Discharge, condition_row};

const REFUSED: Stop = Stop::Forward("a condition or a change of it that Python refuses");

const KINDS: [&str; 6] =
    ["suspensive", "obligation", "time_limit", "revocation_reserve", "reserved_obligation", "information"];
const TRIGGERS: [&str; 9] = [
    "",
    "before_application_x",
    "before_start",
    "before_stage",
    "before_occupation",
    "ongoing",
    "by_date",
    "on_event",
    "after_completion",
];
const TOPICS: [&str; 12] = [
    "hse",
    "environment",
    "noise",
    "traffic",
    "heritage",
    "structural",
    "fire",
    "drainage",
    "ecology",
    "design",
    "admin",
    "other",
];
const PURPOSES: [&str; 3] = ["", "restoration", "security"];
const EVIDENCE: [&str; 7] =
    ["cde_revision", "inspection", "commissioning_item", "report", "photo", "external_url", "discharge_decision"];
const LINKED: [&str; 4] = ["cde_revision", "inspection", "commissioning_item", "discharge_decision"];
const MODES: [&str; 5] =
    ["self_certified", "not_triggered", "waived_by_authority", "authority_discharged", "deemed_discharged"];
/// A discharge or a waiver is on record: its evidence stays.
const ON_RECORD: [&str; 4] = ["discharged", "not_triggered", "waived", "superseded"];

pub(crate) const PROJECT_EDIT: Access = Access::Project { permission: Some("permits.edit"), rule: Rule::Shared };
pub(crate) const PROJECT_MANAGE: Access = Access::Project { permission: Some("permits.manage"), rule: Rule::Shared };
pub(crate) const PROJECT_VERIFY: Access = Access::Project { permission: Some("permits.verify"), rule: Rule::Shared };

/// The fields of a condition that a caller may write.
#[derive(Debug, Clone, PartialEq, FromRow)]
struct Draft {
    text: String,
    kind: String,
    trigger: String,
    stage_ref: String,
    event_text: String,
    due_date: Option<Date>,
    topic: String,
    purpose: String,
    owner_user_id: Option<String>,
    responsible_party: String,
    requires_authority_approval: bool,
    evidence_required: String,
    hse_override: Option<bool>,
    gate_condition_id: Option<String>,
}

impl Draft {
    /// `_validate_condition_input`, without the number.
    fn sound(&self) -> bool {
        let told = |text: &str| !text.trim().is_empty();
        told(&self.text)
            && match self.trigger.as_str() {
                "before_stage" => told(&self.stage_ref),
                "by_date" => self.due_date.is_some(),
                "on_event" => told(&self.event_text),
                _ => true,
            }
    }
}

/// `condition_out` of the row as it now stands.
async fn shown(db: &mut PgConnection, project: &str, id: &str) -> Result<Condition, Stop> {
    condition_row(db, project, id).await?.ok_or(Stop::Forward("a condition that is gone"))
}

/// What the checks read of a stored condition.
#[derive(FromRow)]
struct Held {
    #[sqlx(flatten)]
    draft: Draft,
    number: String,
    national_kind: String,
    status: String,
    confirmed: bool,
    requirement_id: Option<String>,
    evidence_submitted_by: Option<String>,
    text_hash: String,
}

async fn held(db: &mut PgConnection, project: &str, id: &str) -> Result<Held, Stop> {
    sqlx::query_as(
        "SELECT text, kind, trigger, stage_ref, event_text, due_date, topic, purpose, owner_user_id, \
                responsible_party, requires_authority_approval, evidence_required, hse_override, gate_condition_id, \
                number, national_kind, status, confirmed, requirement_id, evidence_submitted_by, text_hash \
           FROM oe_permits_condition WHERE project_id = $1 AND id = $2 FOR UPDATE",
    )
    .bind(project)
    .bind(id)
    .fetch_optional(db)
    .await
    .map_err(failed)?
    .ok_or(REFUSED)
}

/// The owner of the condition, or a holder of `permits.manage` in the owner's place.
fn owned(ctx: &Ctx, user: &Principal, row: &Held) -> Result<(), Stop> {
    let mine = row.draft.owner_user_id.as_ref().is_none_or(|owner| *owner == user.id);
    if mine || ctx.holds(user, "permits.manage")? { Ok(()) } else { Err(REFUSED) }
}

/// Whoever is named as owner has access to the project.
pub(crate) async fn member(ctx: &Ctx, project: &str, person: &str) -> Result<(), Stop> {
    let role: Option<String> = sqlx::query_scalar("SELECT role FROM oe_users_user WHERE id = $1")
        .bind(person)
        .fetch_optional(&ctx.pool)
        .await?;
    let person = Principal { id: person.to_owned(), role: role.ok_or(REFUSED)?, metadata: Value::Null };
    projects::check(&ctx.pool, project, &person, Rule::Shared).await.map_err(|_| REFUSED)
}

/// The record a soft link names belongs to this project.
pub(crate) async fn linked(db: &mut PgConnection, kind: &str, id: &str, project: &str) -> Result<(), Stop> {
    let sql = match kind {
        "cde_revision" => {
            "SELECT c.project_id::text FROM oe_cde_revision r JOIN oe_cde_container c ON c.id = r.container_id \
              WHERE r.id = $1"
        }
        "activity" => {
            "SELECT s.project_id::text FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON s.id = a.schedule_id \
              WHERE a.id = $1"
        }
        "cde_container" => "SELECT project_id::text FROM oe_cde_container WHERE id = $1",
        "review_cycle" => "SELECT project_id::text FROM oe_review_authority_cycle WHERE id = $1",
        "submission" => "SELECT project_id::text FROM oe_authority_submission_submission WHERE id = $1",
        "inspection" => "SELECT project_id::text FROM oe_inspections_inspection WHERE id = $1",
        "safety_observation" => "SELECT project_id::text FROM oe_safety_observation WHERE id = $1",
        "commissioning_item" => {
            "SELECT s.project_id::text FROM oe_commissioning_checklist_item i \
               JOIN oe_commissioning_checklist l ON l.id = i.checklist_id \
               JOIN oe_commissioning_system s ON s.id = l.system_id WHERE i.id = $1"
        }
        _ => return Err(REFUSED),
    };
    let owner: Option<String> = sqlx::query_scalar(sql).bind(id).fetch_optional(db).await.map_err(failed)?;
    if owner.as_deref() == Some(project) { Ok(()) } else { Err(REFUSED) }
}

pub(crate) fn event(name: &'static str, id: &str, data: Value) -> Event {
    Event { name, source_module: "permits", object: format!("condition:{id}"), data }
}

pub(crate) fn readiness(project: &str) -> Event {
    let object = format!("readiness:{project}");
    Event { name: "permits.readiness.changed", source_module: "permits", object, data: json!({"project_id": project}) }
}

/// The message to the owner. Python sends it in a savepoint: without the user nothing is written.
pub(crate) async fn notify(
    db: &mut PgConnection,
    user: Option<&str>,
    kind: &str,
    about: &str,
    words: Map<String, Value>,
) -> Result<Option<Event>, Stop> {
    let Some(user) = user else { return Ok(None) };
    let known: Option<String> = sqlx::query_scalar("SELECT id::text FROM oe_users_user WHERE id = $1")
        .bind(user)
        .fetch_optional(&mut *db)
        .await
        .map_err(failed)?;
    if known.is_none() {
        return Ok(None);
    }
    let project = words.get("project_id").and_then(Value::as_str).unwrap_or_default().to_owned();
    let title = format!("notifications.permits.{kind}.title");
    let body = format!("notifications.permits.{kind}.body");
    let notice = Notice {
        kind: &format!("permits_{kind}"),
        about: ("permit_condition", about),
        title: &title,
        body: &body,
        words: words.clone(),
        link: Some(format!("/projects/{project}/permits")),
    };
    Ok(Some(notice::tell_with(db, user, notice, words).await?))
}

fn row(entity_type: &'static str, id: &str, action: &'static str, metadata: Value) -> Activity {
    let metadata = match metadata {
        Value::Object(fields) => fields,
        _ => Map::new(),
    };
    Activity { entity_type, entity_id: id.to_owned(), action, module: Some("permits"), metadata }
}

pub(crate) fn noted(id: &str, action: &'static str, metadata: Value) -> History {
    History::Rows(vec![row("permit_condition", id, action, metadata)])
}

/// The history row of `CONDITION_FSM.apply`.
pub(crate) fn moved(project: &str, id: &str, from: &str, to: &str, description: &str, reason: &str) -> History {
    let mut metadata = Map::new();
    metadata.insert("transition_description".to_owned(), Value::from(description));
    metadata.insert("project_id".to_owned(), Value::from(project));
    let row = Activity {
        entity_type: "permit_condition",
        entity_id: id.to_owned(),
        action: "status_changed",
        module: None,
        metadata,
    };
    History::Moved { row, from: from.to_owned(), to: to.to_owned() }.because(reason)
}

pub(crate) async fn set_status(db: &mut PgConnection, id: &str, status: &str) -> Result<(), Stop> {
    sqlx::query("UPDATE oe_permits_condition SET status = $1, updated_at = clock_timestamp() WHERE id = $2")
        .bind(status)
        .bind(id)
        .execute(db)
        .await?;
    Ok(())
}

// ── entering conditions ────────────────────────────────────────────────

pub(crate) struct Entered {
    pub number: String,
    national_kind: String,
    draft: Draft,
    /// `confidence` and `text_span` of a proposal.
    proposed: Option<(String, String)>,
}

const FIELDS: [&str; 16] = [
    "number",
    "text",
    "kind",
    "national_kind",
    "trigger",
    "stage_ref",
    "event_text",
    "due_date",
    "topic",
    "purpose",
    "owner_user_id",
    "responsible_party",
    "requires_authority_approval",
    "evidence_required",
    "hse_relevant",
    "gate_condition_id",
];

/// `^(0(\.\d{1,4})?|1(\.0{1,4})?)$`
fn confidence(value: &Value) -> Option<String> {
    let text = value.as_str()?.trim();
    let mut parts = text.splitn(2, '.');
    let whole = parts.next()?;
    let digits = |part: &str| (1..=4).contains(&part.len()) && part.bytes().all(|b| b.is_ascii_digit());
    let fine = match (whole, parts.next()) {
        ("0" | "1", None) => true,
        ("0", Some(part)) => digits(part),
        ("1", Some(part)) => digits(part) && part.bytes().all(|b| b == b'0'),
        _ => false,
    };
    fine.then(|| text.to_owned())
}

impl Entered {
    pub(crate) fn sound(&self) -> bool {
        self.draft.sound()
    }

    pub(crate) fn text(&self) -> &str {
        &self.draft.text
    }

    /// The purpose of an obligation.
    pub(crate) fn obliges(&self) -> Option<&str> {
        Some(self.draft.purpose.as_str()).filter(|_| self.draft.kind == "obligation")
    }
}

pub(crate) fn entered(fields: &Fields, proposal: bool) -> Result<Entered, Stop> {
    let extra: &[&str] = if proposal { &["confidence", "text_span", "passage"] } else { &[] };
    fields.only_known(&[&FIELDS[..], extra].concat())?;
    let long = usize::MAX;
    let text = |name: &str, most: usize| fields.get(name, stripped(0, most))?.or(String::new());
    let proposed = if proposal {
        // The sentence of the notice is only checked here: a request never stores it.
        fields.get("passage", stripped(0, 2000))?.or(String::new())?;
        Some((fields.get("confidence", confidence)?.required()?, text("text_span", 40)?))
    } else {
        None
    };
    let draft = Draft {
        text: fields.get("text", stripped(1, long))?.required()?,
        kind: fields.get("kind", one_of(&KINDS))?.required()?,
        trigger: fields.get("trigger", one_of(&TRIGGERS))?.or(String::new())?,
        stage_ref: text("stage_ref", 120)?,
        event_text: text("event_text", long)?,
        due_date: fields.get("due_date", day)?.optional(),
        topic: fields.get("topic", one_of(&TOPICS))?.or("other".to_owned())?,
        purpose: fields.get("purpose", one_of(&PURPOSES))?.or(String::new())?,
        owner_user_id: fields.get("owner_user_id", id)?.optional(),
        responsible_party: text("responsible_party", 255)?,
        requires_authority_approval: fields.get("requires_authority_approval", flag)?.or(false)?,
        evidence_required: text("evidence_required", long)?,
        hse_override: fields.get("hse_relevant", flag)?.optional(),
        gate_condition_id: fields.get("gate_condition_id", id)?.optional(),
    };
    Ok(Entered {
        number: fields.get("number", stripped(1, 40))?.required()?,
        national_kind: text("national_kind", 64)?,
        draft,
        proposed,
    })
}

impl Input for Entered {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        entered(fields, false)
    }
}

/// The permit a new condition hangs on, with its decision.
async fn permit(db: &mut PgConnection, ctx: &Ctx) -> Result<(String, Option<String>), Stop> {
    let permit = ctx.id("permit_id")?;
    let decision: Option<Option<String>> =
        sqlx::query_scalar("SELECT decision_id::text FROM oe_permits_permit WHERE project_id = $1 AND id = $2")
            .bind(ctx.project()?)
            .bind(permit)
            .fetch_optional(db)
            .await
            .map_err(failed)?;
    Ok((permit.to_owned(), decision.ok_or(REFUSED)?))
}

/// `text_hash` is taken of the words with one space between them.
fn collapsed(text: &str) -> String {
    let words = text.split(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c));
    words.filter(|word| !word.is_empty()).collect::<Vec<_>>().join(" ")
}

/// `_add_condition` up to the row: the checks and the insert.
pub(crate) async fn insert(
    ctx: &Ctx,
    user: &Principal,
    db: &mut PgConnection,
    permit: &(String, Option<String>),
    new: &Entered,
) -> Result<String, Stop> {
    if let Some(owner) = &new.draft.owner_user_id {
        member(ctx, ctx.project()?, owner).await?;
    }
    store(ctx, user, db, permit, new, None).await
}

/// The insert. `original` is the condition of a varied permit that this one carries on.
async fn store(
    ctx: &Ctx,
    user: &Principal,
    db: &mut PgConnection,
    permit: &(String, Option<String>),
    new: &Entered,
    original: Option<&str>,
) -> Result<String, Stop> {
    let draft = &new.draft;
    // A gate condition is looked up in project governance.
    if !draft.sound() || draft.gate_condition_id.is_some() {
        return Err(REFUSED);
    }
    let made = oe_core::new_id();
    let (rating, span) = new.proposed.as_ref().map_or((None, ""), |(rating, span)| (Some(rating), span.as_str()));
    let source = if rating.is_some() { "ai_extracted" } else { "manual" };
    let done = sqlx::query(
        "INSERT INTO oe_permits_condition (id, created_at, updated_at, project_id, permit_id, number, text, \
         text_hash, kind, national_kind, trigger, stage_ref, event_text, due_date, topic, purpose, owner_user_id, \
         responsible_party, requires_authority_approval, evidence_required, hse_override, status, source, \
         confidence, text_span, source_passage, confirmed, decision_id, breach_ref_kind, breach_note, created_by, \
         original_id) \
         SELECT $1, t, t, $2, $3, $4, $5, encode(sha256(convert_to($6, 'UTF8')), 'hex'), $7, $8, $9, $10, $11, \
         $12, $13, $14, $15, $16, $17, $18, $19, 'open', $20, $21::text::numeric, $22, '', $23, $24, '', '', $25, $26 \
         FROM clock_timestamp() t ON CONFLICT DO NOTHING",
    )
    .bind(&made)
    .bind(ctx.project()?)
    .bind(&permit.0)
    .bind(&new.number)
    .bind(&draft.text)
    .bind(collapsed(&draft.text))
    .bind(&draft.kind)
    .bind(&new.national_kind)
    .bind(&draft.trigger)
    .bind(&draft.stage_ref)
    .bind(&draft.event_text)
    .bind(draft.due_date)
    .bind(&draft.topic)
    .bind(&draft.purpose)
    .bind(&draft.owner_user_id)
    .bind(&draft.responsible_party)
    .bind(draft.requires_authority_approval)
    .bind(&draft.evidence_required)
    .bind(draft.hse_override)
    .bind(source)
    .bind(rating)
    .bind(span)
    .bind(new.proposed.is_none())
    .bind(&permit.1)
    .bind(&user.id)
    .bind(original)
    .execute(db)
    .await?;
    // The number is taken.
    if done.rows_affected() == 0 { Err(REFUSED) } else { Ok(made) }
}

/// What a new condition that counts sets off: its event and the message to its owner.
pub(crate) async fn announced(
    db: &mut PgConnection,
    project: &str,
    permit: &str,
    id: &str,
    new: &Entered,
) -> Result<Vec<Event>, Stop> {
    let data = json!({"project_id": project, "condition_id": id, "permit_id": permit});
    let mut events = vec![event("permits.condition.created", id, data)];
    let mut words = Map::new();
    words.insert("project_id".to_owned(), Value::from(project));
    words.insert("number".to_owned(), Value::from(new.number.clone()));
    events.extend(notify(db, new.draft.owner_user_id.as_deref(), "condition_assigned", id, words).await?);
    Ok(events)
}

pub(crate) async fn create(ctx: Ctx, user: Principal, new: Entered, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let permit = permit(change.db(), &ctx).await?;
    let made = insert(&ctx, &user, change.db(), &permit, &new).await?;
    let mut events = announced(change.db(), project, &permit.0, &made, &new).await?;
    events.push(readiness(project));
    let answer = shown(change.db(), project, &made).await?;
    let history = noted(&made, "condition_created", json!({}));
    Ok(change.done(Reply::json(&answer)?.created(), history, Events::Send(events)))
}

pub(crate) struct Proposals(Vec<Entered>);

impl Input for Proposals {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["proposals"])?;
        let one = |value| Fields::of(value).and_then(|fields| entered(&fields, true).ok());
        Ok(Self(fields.get("proposals", list(1, usize::MAX, one))?.required()?))
    }
}

#[derive(Serialize)]
struct Page {
    items: Vec<Condition>,
    total: usize,
    offset: usize,
    limit: usize,
}

impl Page {
    fn all(items: Vec<Condition>) -> Self {
        Self { total: items.len(), offset: 0, limit: items.len(), items }
    }
}

pub(crate) async fn propose(
    ctx: Ctx,
    user: Principal,
    Proposals(proposals): Proposals,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let permit = permit(change.db(), &ctx).await?;
    let mut items = Vec::with_capacity(proposals.len());
    for new in &proposals {
        let made = insert(&ctx, &user, change.db(), &permit, new).await?;
        let mut answer = shown(change.db(), project, &made).await?;
        // The row is not read again in Python: the number shows as it was sent.
        if let (Some(money), Some((rating, _))) = (answer.confidence.as_mut(), &new.proposed) {
            money.0 = rating.parse().map_err(|_| REFUSED)?;
        }
        items.push(answer);
    }
    let history =
        History::Rows(vec![row("authority_permit", &permit.0, "conditions_proposed", json!({"count": items.len()}))]);
    let reply = Reply::json(&Page::all(items))?.created();
    Ok(change.done(reply, history, Events::Silent("a proposal counts nowhere until it is confirmed")))
}

pub(crate) struct Confirm(bool);

impl Input for Confirm {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["accept"])?;
        Ok(Self(fields.get("accept", flag)?.required()?))
    }
}

#[derive(Serialize)]
struct Confirmed {
    condition: Option<Condition>,
    accepted: bool,
}

pub(crate) async fn confirm(
    ctx: Ctx,
    _: Principal,
    Confirm(accept): Confirm,
    mut change: Change,
) -> Result<Written, Stop> {
    let (project, id) = (ctx.project()?, ctx.id("condition_id")?);
    if held(change.db(), project, id).await?.confirmed {
        return Err(REFUSED);
    }
    if !accept {
        sqlx::query("DELETE FROM oe_permits_condition WHERE id = $1").bind(id).execute(change.db()).await?;
        let reply = Reply::json(&Confirmed { condition: None, accepted: false })?;
        let events = Events::Silent("a rejected proposal never counted");
        return Ok(change.done(reply, noted(id, "proposal_rejected", json!({})), events));
    }
    sqlx::query("UPDATE oe_permits_condition SET confirmed = true, updated_at = clock_timestamp() WHERE id = $1")
        .bind(id)
        .execute(change.db())
        .await?;
    let data = json!({"project_id": project, "condition_id": id});
    let events = vec![event("permits.condition.created", id, data), readiness(project)];
    let reply = Reply::json(&Confirmed { condition: Some(shown(change.db(), project, id).await?), accepted: true })?;
    Ok(change.done(reply, noted(id, "proposal_confirmed", json!({})), Events::Send(events)))
}

// ── changing a condition ───────────────────────────────────────────────

/// The fields that were sent, `None` where not.
#[derive(Default, Serialize)]
pub(crate) struct Patch {
    #[serde(skip_serializing_if = "Option::is_none")]
    text: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    kind: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    trigger: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    stage_ref: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    event_text: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    due_date: Option<Option<String>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    topic: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    purpose: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    owner_user_id: Option<Option<String>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    responsible_party: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    requires_authority_approval: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    evidence_required: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    hse_relevant: Option<Option<bool>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    gate_condition_id: Option<Option<String>>,
    #[serde(skip)]
    day: Option<Date>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(
            &FIELDS.iter().copied().filter(|f| !["number", "national_kind"].contains(f)).collect::<Vec<_>>(),
        )?;
        let long = usize::MAX;
        // A column that cannot be empty refuses a `null`.
        macro_rules! kept {
            ($name:literal, $read:expr) => {
                match fields.get($name, $read)?.sent() {
                    None => None,
                    Some(value) => Some(value.ok_or(REFUSED)?),
                }
            };
        }
        let due = fields.get("due_date", day)?.sent();
        Ok(Self {
            text: kept!("text", stripped(0, long)),
            kind: kept!("kind", one_of(&KINDS)),
            trigger: kept!("trigger", one_of(&TRIGGERS)),
            stage_ref: kept!("stage_ref", stripped(0, 120)),
            event_text: kept!("event_text", stripped(0, long)),
            day: due.flatten(),
            due_date: due.map(|day| day.map(|day| day.to_string())),
            topic: kept!("topic", one_of(&TOPICS)),
            purpose: kept!("purpose", one_of(&PURPOSES)),
            owner_user_id: fields.get("owner_user_id", id)?.sent(),
            responsible_party: kept!("responsible_party", stripped(0, 255)),
            requires_authority_approval: kept!("requires_authority_approval", flag),
            evidence_required: kept!("evidence_required", stripped(0, long)),
            hse_relevant: fields.get("hse_relevant", flag)?.sent(),
            gate_condition_id: fields.get("gate_condition_id", id)?.sent(),
        })
    }
}

impl Patch {
    fn over(&self, old: &Draft) -> Draft {
        let mut new = old.clone();
        macro_rules! take {
            ($($field:ident),*) => {$( if let Some(value) = &self.$field { new.$field.clone_from(value); } )*};
        }
        take!(text, kind, trigger, stage_ref, event_text, topic, purpose, owner_user_id);
        take!(responsible_party, requires_authority_approval, evidence_required, gate_condition_id);
        if self.due_date.is_some() {
            new.due_date = self.day;
        }
        if let Some(hse) = self.hse_relevant {
            new.hse_override = hse;
        }
        new
    }
}

/// `_condition_payload` as `_jsonable` writes it.
fn payload(row: &Held) -> Value {
    let draft = &row.draft;
    json!({
        "number": row.number,
        "text": draft.text,
        "kind": draft.kind,
        "national_kind": row.national_kind,
        "trigger": draft.trigger,
        "stage_ref": draft.stage_ref,
        "event_text": draft.event_text,
        "due_date": draft.due_date.map(|day| day.to_string()),
        "topic": draft.topic,
        "purpose": draft.purpose,
        "owner_user_id": draft.owner_user_id,
        "responsible_party": draft.responsible_party,
        "requires_authority_approval": draft.requires_authority_approval,
        "evidence_required": draft.evidence_required,
    })
}

/// `update_condition`: the change, its history row, the message and whether a gate reads it.
async fn apply(
    ctx: &Ctx,
    user: &Principal,
    db: &mut PgConnection,
    id: &str,
    patch: &Patch,
    events: &mut Vec<Event>,
) -> Result<(Entry, bool), Stop> {
    let project = ctx.project()?;
    let row = held(db, project, id).await?;
    owned(ctx, user, &row)?;
    let old = &row.draft;
    if ["discharged", "not_triggered", "waived", "superseded"].contains(&row.status.as_str())
        || (patch.text.is_some() && row.status != "open")
    {
        return Err(REFUSED);
    }
    let new = patch.over(old);
    let guarded = new.kind != old.kind
        || new.trigger != old.trigger
        || new.requires_authority_approval != old.requires_authority_approval
        || new.gate_condition_id != old.gate_condition_id
        || new.purpose != old.purpose;
    let renamed = new.owner_user_id != old.owner_user_id;
    if (guarded && !ctx.holds(user, "permits.manage")?) || ((guarded || renamed) && row.status != "open") {
        return Err(REFUSED);
    }
    if patch.gate_condition_id.as_ref().is_some_and(Option::is_some) {
        return Err(REFUSED);
    }
    if renamed && let Some(owner) = &new.owner_user_id {
        member(ctx, project, owner).await?;
    }
    if !new.sound() || !KINDS.contains(&new.kind.as_str()) || !TOPICS.contains(&new.topic.as_str()) {
        return Err(REFUSED);
    }
    let collapsed: Vec<&str> =
        new.text.split(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)).collect();
    let collapsed = collapsed.into_iter().filter(|word| !word.is_empty()).collect::<Vec<_>>().join(" ");
    let hash: String = sqlx::query_scalar("SELECT encode(sha256(convert_to($1, 'UTF8')), 'hex')")
        .bind(collapsed)
        .fetch_one(&mut *db)
        .await
        .map_err(failed)?;
    let hash = if patch.text.is_some() { hash } else { row.text_hash.clone() };
    if new != *old || hash != row.text_hash {
        sqlx::query(
            "UPDATE oe_permits_condition SET text = $1, kind = $2, trigger = $3, stage_ref = $4, event_text = $5, \
             due_date = $6, topic = $7, purpose = $8, owner_user_id = $9, responsible_party = $10, \
             requires_authority_approval = $11, evidence_required = $12, hse_override = $13, \
             gate_condition_id = $14, text_hash = $15, updated_at = clock_timestamp() WHERE id = $16",
        )
        .bind(&new.text)
        .bind(&new.kind)
        .bind(&new.trigger)
        .bind(&new.stage_ref)
        .bind(&new.event_text)
        .bind(new.due_date)
        .bind(&new.topic)
        .bind(&new.purpose)
        .bind(&new.owner_user_id)
        .bind(&new.responsible_party)
        .bind(new.requires_authority_approval)
        .bind(&new.evidence_required)
        .bind(new.hse_override)
        .bind(&new.gate_condition_id)
        .bind(&hash)
        .bind(id)
        .execute(&mut *db)
        .await?;
    }
    if patch.owner_user_id.as_ref().is_some_and(Option::is_some) {
        let mut words = Map::new();
        words.insert("project_id".to_owned(), Value::from(project));
        words.insert("number".to_owned(), Value::from(row.number.clone()));
        events.extend(notify(db, new.owner_user_id.as_deref(), "condition_assigned", id, words).await?);
    }
    let metadata = serde_json::to_value(patch).map_err(|_| REFUSED)?;
    let mut entry = Entry::of(self::row("permit_condition", id, "condition_updated", metadata));
    entry.before = Some(payload(&row));
    Ok((entry, guarded))
}

pub(crate) async fn update(ctx: Ctx, user: Principal, patch: Patch, mut change: Change) -> Result<Written, Stop> {
    let (project, id) = (ctx.project()?, ctx.id("condition_id")?);
    let mut events = Vec::new();
    let (entry, guarded) = apply(&ctx, &user, change.db(), id, &patch, &mut events).await?;
    if guarded {
        events.push(readiness(project));
    }
    let answer = shown(change.db(), project, id).await?;
    let events =
        if events.is_empty() { Events::Silent("nothing a gate or a person waits for") } else { Events::Send(events) };
    Ok(change.done(Reply::json(&answer)?, History::Full(Box::new(entry)), events))
}

pub(crate) struct Assign {
    conditions: Vec<String>,
    owner: String,
}

impl Input for Assign {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["condition_ids", "owner_user_id"])?;
        let conditions = fields.get("condition_ids", list(1, usize::MAX, id))?.required()?;
        Ok(Self { conditions, owner: fields.get("owner_user_id", id)?.required()? })
    }
}

pub(crate) async fn assign(ctx: Ctx, user: Principal, asked: Assign, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let patch = Patch { owner_user_id: Some(Some(asked.owner)), ..Patch::default() };
    let (mut entries, mut events, mut items) = (Vec::new(), Vec::new(), Vec::new());
    for id in &asked.conditions {
        entries.push(apply(&ctx, &user, change.db(), id, &patch, &mut events).await?.0);
        items.push(shown(change.db(), project, id).await?);
    }
    let reply = Reply::json(&Page::all(items))?;
    Ok(change.done(reply, History::Each(entries), Events::Send(events)))
}

// ── evidence and discharge ─────────────────────────────────────────────

pub(crate) struct Piece {
    kind: String,
    reference: String,
    note: String,
}

impl Input for Piece {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["kind", "ref_id", "note"])?;
        Ok(Self {
            kind: fields.get("kind", one_of(&EVIDENCE))?.required()?,
            reference: fields.get("ref_id", stripped(0, 500))?.or(String::new())?,
            note: fields.get("note", stripped(0, usize::MAX))?.or(String::new())?,
        })
    }
}

#[derive(FromRow, Serialize)]
struct Added {
    id: String,
    condition_id: String,
    kind: String,
    ref_id: String,
    content_hash: String,
    note: String,
    added_by: Option<String>,
    added_at: String,
}

pub(crate) async fn add_evidence(ctx: Ctx, user: Principal, piece: Piece, mut change: Change) -> Result<Written, Stop> {
    let (project, id) = (ctx.project()?, ctx.id("condition_id")?);
    let row = held(change.db(), project, id).await?;
    owned(&ctx, &user, &row)?;
    if ["waived", "not_triggered", "superseded"].contains(&row.status.as_str()) {
        return Err(REFUSED);
    }
    let reference = piece.reference.as_str();
    let mut content_hash = String::new();
    if LINKED.contains(&piece.kind.as_str()) {
        // An empty reference is refused; another spelling of an id is Python's to read.
        if !is_id(reference) {
            return Err(REFUSED);
        }
        if piece.kind == "discharge_decision" {
            let found: Option<String> = sqlx::query_scalar(
                "SELECT content_hash::text FROM oe_permits_decision WHERE project_id = $1 AND id = $2",
            )
            .bind(project)
            .bind(reference)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
            content_hash = found.ok_or(REFUSED)?;
        } else {
            linked(change.db(), &piece.kind, reference, project).await?;
            if piece.kind == "cde_revision" {
                content_hash =
                    sqlx::query_scalar("SELECT coalesce(content_hash, '')::text FROM oe_cde_revision WHERE id = $1")
                        .bind(reference)
                        .fetch_one(change.db())
                        .await
                        .map_err(failed)?;
            }
        }
    } else if reference.is_empty() && piece.note.trim().is_empty() {
        return Err(REFUSED);
    }
    let added: Added = sqlx::query_as(
        "INSERT INTO oe_permits_condition_evidence (id, created_at, updated_at, project_id, condition_id, kind, \
         ref_id, content_hash, note, added_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8 FROM clock_timestamp() t \
         RETURNING id::text, condition_id::text, kind::text, ref_id::text, content_hash::text, note::text, \
         added_by::text, replace(to_char(created_at AT TIME ZONE 'UTC', \
         'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), '.000000+', '+') AS added_at",
    )
    .bind(oe_core::new_id())
    .bind(project)
    .bind(id)
    .bind(&piece.kind)
    .bind(reference)
    .bind(content_hash)
    .bind(&piece.note)
    .bind(&user.id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let history = noted(id, "evidence_added", json!({"kind": piece.kind, "ref": reference}));
    let reply = Reply::json(&added)?.created();
    Ok(change.done(reply, history, Events::Silent("evidence alone changes no state")))
}

async fn pieces(db: &mut PgConnection, project: &str, id: &str) -> Result<i64, Stop> {
    sqlx::query_scalar("SELECT count(*) FROM oe_permits_condition_evidence WHERE project_id = $1 AND condition_id = $2")
        .bind(project)
        .bind(id)
        .fetch_one(db)
        .await
        .map_err(failed)
}

pub(crate) async fn remove_evidence(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (project, id, piece) = (ctx.project()?, ctx.id("condition_id")?, ctx.id("evidence_id")?);
    let row = held(change.db(), project, id).await?;
    owned(&ctx, &user, &row)?;
    if ON_RECORD.contains(&row.status.as_str()) {
        return Err(REFUSED);
    }
    let gone = sqlx::query(
        "DELETE FROM oe_permits_condition_evidence WHERE project_id = $1 AND id = $2 AND condition_id = $3",
    )
    .bind(project)
    .bind(piece)
    .bind(id)
    .execute(change.db())
    .await?;
    if gone.rows_affected() == 0 {
        return Err(REFUSED);
    }
    let mut history = Vec::new();
    if row.status == "evidence_submitted" && pieces(change.db(), project, id).await? == 0 {
        sqlx::query(
            "UPDATE oe_permits_condition SET status = 'open', evidence_submitted_by = NULL, \
             updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(id)
        .execute(change.db())
        .await?;
        history.push(moved(project, id, &row.status, "open", "evidence withdrawn", "evidence withdrawn"));
    }
    history.push(noted(id, "evidence_removed", json!({"evidence_id": piece})));
    let events = Events::Silent("Python publishes none");
    Ok(change.done(Reply::empty(), History::Several(history), events))
}

pub(crate) async fn submit_evidence(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (project, id) = (ctx.project()?, ctx.id("condition_id")?);
    let row = held(change.db(), project, id).await?;
    owned(&ctx, &user, &row)?;
    if !row.confirmed || row.status != "open" || pieces(change.db(), project, id).await? == 0 {
        return Err(REFUSED);
    }
    sqlx::query(
        "UPDATE oe_permits_condition SET status = 'evidence_submitted', evidence_submitted_by = $1, \
         updated_at = clock_timestamp() WHERE id = $2",
    )
    .bind(&user.id)
    .bind(id)
    .execute(change.db())
    .await?;
    let answer = shown(change.db(), project, id).await?;
    let history = moved(project, id, "open", "evidence_submitted", "evidence submitted", "evidence submitted");
    Ok(change.done(Reply::json(&answer)?, history, Events::Silent("Python publishes none")))
}

pub(crate) struct Released {
    mode: String,
    on_date: Option<Date>,
    document: Option<String>,
    note: String,
}

impl Input for Released {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["mode", "on_date", "document_revision_id", "note"])?;
        Ok(Self {
            mode: fields.get("mode", one_of(&MODES))?.required()?,
            on_date: fields.get("on_date", day)?.optional(),
            document: fields.get("document_revision_id", id)?.optional(),
            note: fields.get("note", stripped(0, usize::MAX))?.or(String::new())?,
        })
    }
}

/// `condition_discharge`: the state a manual discharge leads to, with the description of the step.
fn release(row: &Held, mode: &str, has_document: bool) -> Option<(&'static str, &'static str)> {
    let status = row.status.as_str();
    if mode == "self_certified" {
        let ready = !row.draft.requires_authority_approval
            && row.draft.owner_user_id.is_some()
            && status == "evidence_submitted";
        return ready.then_some(("discharged", "discharged (self certified)"));
    }
    match mode {
        "not_triggered" => {
            // Releasing what only a document or the authority can release takes a document.
            let strict = row.draft.kind == "suspensive" || row.draft.requires_authority_approval;
            (status == "open" && (has_document || !strict)).then_some(("not_triggered", "trigger did not occur"))
        }
        "waived_by_authority" => (matches!(status, "open" | "evidence_submitted") && has_document)
            .then_some(("waived", "waived by the authority")),
        _ => None,
    }
}

#[derive(FromRow, Serialize)]
struct Proof {
    id: String,
    kind: String,
    ref_id: String,
    content_hash: String,
}

/// `_evidence_snapshot`
async fn proofs(db: &mut PgConnection, project: &str, id: &str) -> Result<Value, Stop> {
    let proofs: Vec<Proof> = sqlx::query_as(
        "SELECT id::text, kind::text, ref_id::text, content_hash::text FROM oe_permits_condition_evidence \
          WHERE project_id = $1 AND condition_id = $2 ORDER BY created_at",
    )
    .bind(project)
    .bind(id)
    .fetch_all(db)
    .await
    .map_err(failed)?;
    serde_json::to_value(&proofs).map_err(|_| REFUSED)
}

pub(crate) async fn discharge(ctx: Ctx, user: Principal, asked: Released, mut change: Change) -> Result<Written, Stop> {
    let (project, id) = (ctx.project()?, ctx.id("condition_id")?);
    let today = OffsetDateTime::now_utc().date();
    if asked.on_date.is_some_and(|day| day - today > Duration::days(1)) {
        return Err(REFUSED);
    }
    let row = held(change.db(), project, id).await?;
    if !row.confirmed {
        return Err(REFUSED);
    }
    let (target, description) = release(&row, &asked.mode, asked.document.is_some()).ok_or(REFUSED)?;
    // The second pair of eyes: not the owner, the submitter or anyone who added evidence.
    let added: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_permits_condition_evidence \
          WHERE project_id = $1 AND condition_id = $2 AND added_by = $3)",
    )
    .bind(project)
    .bind(id)
    .bind(&user.id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let me = Some(&user.id);
    if added || row.draft.owner_user_id.as_ref() == me || row.evidence_submitted_by.as_ref() == me {
        return Err(REFUSED);
    }
    if let Some(document) = &asked.document {
        linked(change.db(), "cde_revision", document, project).await?;
    }
    set_status(change.db(), id, target).await?;
    let snapshot = proofs(change.db(), project, id).await?;
    let decided_by =
        if asked.mode == "self_certified" { row.evidence_submitted_by.clone() } else { Some(user.id.clone()) };
    let made = oe_core::new_id();
    sqlx::query(
        "INSERT INTO oe_permits_condition_discharge (id, created_at, updated_at, project_id, condition_id, mode, \
         decided_by, verifier_user_id, discharged_on, document_revision_id, note, evidence_snapshot) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10::text::json FROM clock_timestamp() t",
    )
    .bind(&made)
    .bind(project)
    .bind(id)
    .bind(&asked.mode)
    .bind(&decided_by)
    .bind(&user.id)
    .bind(asked.on_date.unwrap_or(today))
    .bind(&asked.document)
    .bind(&asked.note)
    .bind(oe_core::json::dumps(&snapshot))
    .execute(change.db())
    .await?;
    let mut answer: Discharge = sqlx::query_as(
        "SELECT id, condition_id, mode, decided_by, discharge_application_id, verifier_user_id, \
                discharged_on::text AS date, document_revision_id, note, evidence_snapshot::text AS evidence_snapshot, \
                carried_from_id \
           FROM oe_permits_condition_discharge WHERE id = $1",
    )
    .bind(&made)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    // Python does not read the row again: the snapshot keeps its own order of fields.
    answer.evidence_snapshot = Stored(snapshot);
    let history = History::Several(vec![
        moved(project, id, &row.status, target, description, &asked.mode),
        noted(id, "condition_discharged", json!({"mode": asked.mode})),
    ]);
    let data = json!({"project_id": project, "condition_id": id, "mode": asked.mode});
    let events = vec![event("permits.condition.discharged", id, data), readiness(project)];
    Ok(change.done(Reply::json(&answer)?, history, Events::Send(events)))
}

/// What the authority has decided on a condition that a discharge was filed for.
pub(crate) struct Answered<'a> {
    pub application: &'a str,
    pub mode: &'static str,
    pub on: Date,
    pub document: Option<&'a String>,
}

/// `_apply_discharge_decision` for one condition; `granted` tells whether it is among the discharged.
pub(crate) async fn answer(
    (project, user): (&str, &Principal),
    db: &mut PgConnection,
    id: &str,
    granted: bool,
    by: &Answered<'_>,
) -> Result<Option<(History, Option<Event>)>, Stop> {
    let status: Option<String> =
        sqlx::query_scalar("SELECT status FROM oe_permits_condition WHERE project_id = $1 AND id = $2 FOR UPDATE")
            .bind(project)
            .bind(id)
            .fetch_optional(&mut *db)
            .await?;
    if status.as_deref() != Some("discharge_applied") {
        return Ok(None);
    }
    if !granted {
        set_status(db, id, "open").await?;
        let words = "discharge refused or withdrawn";
        return Ok(Some((moved(project, id, "discharge_applied", "open", words, "discharge refused"), None)));
    }
    set_status(db, id, "discharged").await?;
    let snapshot = proofs(db, project, id).await?;
    sqlx::query(
        "INSERT INTO oe_permits_condition_discharge (id, created_at, updated_at, project_id, condition_id, mode, \
         decided_by, discharge_application_id, discharged_on, document_revision_id, note, evidence_snapshot) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, '', $9::text::json FROM clock_timestamp() t",
    )
    .bind(oe_core::new_id())
    .bind(project)
    .bind(id)
    .bind(by.mode)
    .bind(&user.id)
    .bind(by.application)
    .bind(by.on)
    .bind(by.document)
    .bind(oe_core::json::dumps(&snapshot))
    .execute(db)
    .await?;
    let words = "discharged by the authority";
    let history = moved(project, id, "discharge_applied", "discharged", words, by.mode);
    let data = json!({"project_id": project, "condition_id": id, "mode": by.mode});
    Ok(Some((history, Some(event("permits.condition.discharged", id, data)))))
}

// ── a varied permit ────────────────────────────────────────────────────

/// Carried whatever the new text says, and only as long as it says the same.
const KEPT: [&str; 2] = ["breach", "discharge_applied"];
const KEPT_IF_SAME: [&str; 5] = ["discharged", "in_compliance", "not_triggered", "waived", "evidence_submitted"];

/// `carry_forward` and what `_vary` writes of it: the conditions of the old permit go on under the new
/// one, `stated` in the variation or as they were, without those it has `removed`.
pub(crate) async fn carry(
    ctx: &Ctx,
    user: &Principal,
    db: &mut PgConnection,
    (old, permit): (&str, &(String, Option<String>)),
    stated: &[Entered],
    removed: &[String],
) -> Result<(Vec<History>, Vec<Event>), Stop> {
    let project = ctx.project()?;
    let ids: Vec<String> = sqlx::query_scalar(
        "SELECT id::text FROM oe_permits_condition WHERE project_id = $1 AND permit_id = $2 ORDER BY number",
    )
    .bind(project)
    .bind(old)
    .fetch_all(&mut *db)
    .await?;
    let (mut history, mut events) = (Vec::new(), Vec::new());
    let mut moves: Vec<(String, String)> = Vec::new();
    // The last of several with one number counts, at the place of the first.
    let mut fresh: Vec<&Entered> = Vec::new();
    for new in stated {
        match fresh.iter_mut().find(|held| held.number == new.number) {
            Some(held) => *held = new,
            None => fresh.push(new),
        }
    }
    for id in &ids {
        let row = held(db, project, id).await?;
        if row.status == "superseded" {
            continue;
        }
        if row.status != "waived" {
            history.push(moved(project, id, &row.status, "superseded", "permit varied", "permit varied"));
        }
        if removed.contains(&row.number) {
            continue;
        }
        let new = fresh.iter().position(|new| new.number == row.number).map(|at| fresh.remove(at));
        let same = new.is_none_or(|new| collapsed(&new.draft.text) == collapsed(&row.draft.text));
        let keeps = KEPT.contains(&row.status.as_str()) || (same && KEPT_IF_SAME.contains(&row.status.as_str()));
        let confirmed = new.is_some() || row.confirmed;
        let copy = Entered {
            number: row.number,
            national_kind: row.national_kind,
            draft: Draft { hse_override: None, gate_condition_id: None, ..row.draft },
            proposed: None,
        };
        let next = new.unwrap_or(&copy);
        let made = store(ctx, user, db, permit, next, Some(id)).await?;
        if confirmed {
            events.extend(announced(db, project, &permit.0, &made, next).await?);
        }
        if new.is_none() {
            // A copy stays what it was, a proposal nobody confirmed too.
            sqlx::query(
                "UPDATE oe_permits_condition n SET source = o.source, confidence = o.confidence, \
                        text_span = o.text_span, source_passage = o.source_passage, confirmed = o.confirmed \
                   FROM oe_permits_condition o WHERE n.id = $1 AND o.id = $2",
            )
            .bind(&made)
            .bind(id)
            .execute(&mut *db)
            .await?;
        }
        follow(db, id, &made, keeps).await?;
        moves.push((id.clone(), made));
    }
    for new in fresh {
        let made = store(ctx, user, db, permit, new, None).await?;
        events.extend(announced(db, project, &permit.0, &made, new).await?);
    }
    refile(db, project, &permit.0, &moves).await?;
    sqlx::query(
        "UPDATE oe_permits_condition SET status = 'superseded', updated_at = clock_timestamp() \
          WHERE project_id = $1 AND permit_id = $2 AND status NOT IN ('superseded', 'waived')",
    )
    .bind(project)
    .bind(old)
    .execute(db)
    .await?;
    Ok((history, events))
}

/// The evidence goes along, and with a state that is kept how it came about.
async fn follow(db: &mut PgConnection, old: &str, new: &str, keeps: bool) -> Result<(), Stop> {
    sqlx::query(
        "INSERT INTO oe_permits_condition_evidence \
         (id, created_at, updated_at, project_id, condition_id, kind, ref_id, content_hash, note, added_by) \
         SELECT gen_random_uuid()::text, clock_timestamp(), clock_timestamp(), project_id, $1, kind, ref_id, \
                content_hash, note, added_by \
           FROM (SELECT * FROM oe_permits_condition_evidence WHERE condition_id = $2 ORDER BY created_at) e",
    )
    .bind(new)
    .bind(old)
    .execute(&mut *db)
    .await?;
    if !keeps {
        return Ok(());
    }
    sqlx::query(
        "UPDATE oe_permits_condition n SET status = o.status, evidence_submitted_by = o.evidence_submitted_by, \
                breach_ref_kind = o.breach_ref_kind, breach_ref_id = o.breach_ref_id, breach_note = o.breach_note \
           FROM oe_permits_condition o WHERE n.id = $1 AND o.id = $2",
    )
    .bind(new)
    .bind(old)
    .execute(&mut *db)
    .await?;
    sqlx::query(
        "INSERT INTO oe_permits_condition_discharge \
         (id, created_at, updated_at, project_id, condition_id, mode, decided_by, discharge_application_id, \
          verifier_user_id, discharged_on, document_revision_id, note, evidence_snapshot, carried_from_id) \
         SELECT gen_random_uuid()::text, clock_timestamp(), clock_timestamp(), project_id, $1, mode, decided_by, \
                discharge_application_id, verifier_user_id, discharged_on, document_revision_id, note, \
                evidence_snapshot, coalesce(carried_from_id, id) \
           FROM (SELECT * FROM oe_permits_condition_discharge WHERE condition_id = $2 ORDER BY created_at) d",
    )
    .bind(new)
    .bind(old)
    .execute(db)
    .await?;
    Ok(())
}

/// A discharge that is still with the authority names the conditions as they go on.
async fn refile(db: &mut PgConnection, project: &str, permit: &str, moves: &[(String, String)]) -> Result<(), Stop> {
    let filed: Vec<(String, Stored<Option<Vec<String>>>)> = sqlx::query_as(
        "SELECT id::text, coalesce(discharges_condition_ids::text, 'null') FROM oe_permits_application \
          WHERE project_id = $1 AND kind = 'discharge_of_conditions' AND status NOT IN ('decided', 'withdrawn')",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    for (application, Stored(named)) in filed {
        let mut named = named.unwrap_or_default();
        let mut touched = false;
        for id in &mut named {
            if let Some((_, new)) = moves.iter().find(|(old, _)| old == id) {
                id.clone_from(new);
                touched = true;
            }
        }
        if touched {
            sqlx::query(
                "UPDATE oe_permits_application SET discharges_condition_ids = $1::text::json, parent_permit_id = $2, \
                        updated_at = clock_timestamp() WHERE id = $3",
            )
            .bind(oe_core::json::dumps(&json!(named)))
            .bind(permit)
            .bind(application)
            .execute(&mut *db)
            .await?;
        }
    }
    Ok(())
}

// ── ongoing conditions ─────────────────────────────────────────────────

pub(crate) struct Breach {
    ref_kind: String,
    ref_id: Option<String>,
    note: String,
}

impl Input for Breach {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["ref_kind", "ref_id", "note"])?;
        Ok(Self {
            ref_kind: fields
                .get("ref_kind", one_of(&["safety_observation", "inspection", "manual"]))?
                .or("manual".to_owned())?,
            ref_id: fields.get("ref_id", id)?.optional(),
            note: fields.get("note", stripped(0, usize::MAX))?.or(String::new())?,
        })
    }
}

pub(crate) struct Note(String);

impl Input for Note {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["note"])?;
        Ok(Self(fields.get("note", stripped(0, usize::MAX))?.or(String::new())?))
    }
}

pub(crate) async fn breach(ctx: Ctx, _: Principal, asked: Breach, mut change: Change) -> Result<Written, Stop> {
    let (project, id) = (ctx.project()?, ctx.id("condition_id")?);
    let row = held(change.db(), project, id).await?;
    if row.draft.trigger != "ongoing" || !matches!(row.status.as_str(), "open" | "in_compliance") {
        return Err(REFUSED);
    }
    if asked.ref_kind != "manual" {
        let record = asked.ref_id.as_deref().ok_or(REFUSED)?;
        linked(change.db(), &asked.ref_kind, record, project).await?;
    }
    sqlx::query(
        "UPDATE oe_permits_condition SET status = 'breach', breach_ref_kind = $1, breach_ref_id = $2, \
         breach_note = $3, updated_at = clock_timestamp() WHERE id = $4",
    )
    .bind(&asked.ref_kind)
    .bind(&asked.ref_id)
    .bind(&asked.note)
    .bind(id)
    .execute(change.db())
    .await?;
    let data = json!({"project_id": project, "condition_id": id});
    let mut events = vec![readiness(project), event("permits.condition.breach", id, data)];
    let mut words = Map::new();
    words.insert("project_id".to_owned(), Value::from(project));
    let owner = row.draft.owner_user_id.as_deref();
    events.extend(notify(change.db(), owner, "condition_breach", id, words).await?);
    let metadata = json!({"ref_kind": asked.ref_kind, "ref_id": asked.ref_id, "note": asked.note});
    let history = History::Several(vec![
        moved(project, id, &row.status, "breach", "breach raised", &asked.note),
        noted(id, "condition_breach", metadata),
    ]);
    let answer = shown(change.db(), project, id).await?;
    Ok(change.done(Reply::json(&answer)?, history, Events::Send(events)))
}

pub(crate) async fn in_compliance(
    ctx: Ctx,
    user: Principal,
    Note(note): Note,
    mut change: Change,
) -> Result<Written, Stop> {
    let (project, id) = (ctx.project()?, ctx.id("condition_id")?);
    let row = held(change.db(), project, id).await?;
    owned(&ctx, &user, &row)?;
    let description = match row.status.as_str() {
        "open" => "ongoing condition complied with",
        "breach" => "breach remedied",
        _ => return Err(REFUSED),
    };
    if row.draft.trigger != "ongoing" {
        return Err(REFUSED);
    }
    set_status(change.db(), id, "in_compliance").await?;
    let history = History::Several(vec![
        moved(project, id, &row.status, "in_compliance", description, &note),
        noted(id, "condition_in_compliance", json!({"note": note})),
    ]);
    let answer = shown(change.db(), project, id).await?;
    Ok(change.done(Reply::json(&answer)?, history, Events::Send(vec![readiness(project)])))
}
