//! Evidence preservation surveys.

use std::collections::{BTreeMap, BTreeSet};

use oe_core::ask;
use serde::Serializer;
use time::OffsetDateTime;

use super::*;

const SUBJECTS: &[&str] =
    &["neighbour_building", "own_existing_structure", "public_road", "utility", "heritage", "trees", "watercourse"];
const INFLUENCES: &[&str] = &["excavation", "piling", "dewatering", "vibration", "crane_oversail", "demolition"];
const METHODS: &[&str] = &["photo", "crack_mapping", "level_survey", "vibration_monitoring", "reality_capture"];
const PHASES: &[&str] = &["before", "during", "after", "on_complaint"];
const ACTIONS: &[&str] = &["invite", "record_survey", "refuse_access", "issue_report", "close"];
const TABLE: &str = "oe_qconcept_preservation";

pub(super) fn routes(m: Module, edit: Access) -> Module {
    let read = Access::Project { permission: Some("quality_concept.read"), rule: Rule::Shared };
    let m = m.get("list_surveys", "/api/v1/quality-concept/projects/{project_id}/preservation", read, State::On, list);
    let m = m.write_body(
        "create_survey",
        Method::POST,
        "/api/v1/quality-concept/projects/{project_id}/preservation",
        edit,
        State::On,
        create,
    );
    let m = m.write_body(
        "patch_survey",
        Method::PATCH,
        "/api/v1/quality-concept/projects/{project_id}/preservation/{row_id}",
        edit,
        State::On,
        patch,
    );
    let m = m.write_body(
        "survey_action",
        Method::POST,
        "/api/v1/quality-concept/projects/{project_id}/preservation/{row_id}/action",
        edit,
        State::On,
        act,
    );
    let m = m.write_body(
        "pair_survey",
        Method::POST,
        "/api/v1/quality-concept/projects/{project_id}/preservation/{row_id}/pair",
        edit,
        State::On,
        pair,
    );
    m.write(
        "delete_survey",
        Method::DELETE,
        "/api/v1/quality-concept/projects/{project_id}/preservation/{row_id}",
        edit,
        State::On,
        delete,
    )
}

/// `fsm.PRESERVATION`.
fn next(state: &str, action: &str) -> Option<&'static str> {
    match (state, action) {
        ("planned", "invite") => Some("invited"),
        ("planned" | "invited", "record_survey") => Some("surveyed"),
        ("planned" | "invited", "refuse_access") => Some("access_refused"),
        ("surveyed", "issue_report") => Some("report_issued"),
        ("report_issued" | "access_refused", "close") => Some("closed"),
        _ => None,
    }
}

/// A JSON column, whose text is what the answer holds.
fn stored<S: Serializer>(text: &str, serializer: S) -> Result<S::Ok, S::Error> {
    serde_json::from_str::<Value>(text).map_err(serde::ser::Error::custom)?.serialize(serializer)
}

#[derive(sqlx::FromRow, Serialize)]
struct Survey {
    project_id: String,
    subject_kind: String,
    subject_ref: String,
    address: String,
    parcel: String,
    owner_contact_id: Option<String>,
    #[serde(serialize_with = "stored")]
    influence_triggers: String,
    #[serde(serialize_with = "stored")]
    trigger_activities: String,
    phase: String,
    #[serde(serialize_with = "stored")]
    methods: String,
    surveyor_contact_id: Option<String>,
    planned_date: Option<String>,
    survey_date: Option<String>,
    invitation_sent_on: Option<String>,
    owner_acknowledged: Option<bool>,
    acknowledgment_cde_id: Option<String>,
    access_refused_on: Option<String>,
    access_refusal_note: String,
    state: String,
    paired_with_id: Option<String>,
    lat: Option<String>,
    lng: Option<String>,
    id: String,
    created_at: String,
    updated_at: String,
}

macro_rules! surveys {
    ($filter:literal) => {
        concat!(
            "SELECT project_id, subject_kind, subject_ref, address, parcel, owner_contact_id, \
             influence_triggers::text AS influence_triggers, trigger_activities::text AS trigger_activities, phase, \
             methods::text AS methods, surveyor_contact_id, planned_date, survey_date, invitation_sent_on, \
             owner_acknowledged, acknowledgment_cde_id, access_refused_on, access_refusal_note, state, \
             paired_with_id, lat::text AS lat, lng::text AS lng, id, ",
            iso!("created_at"),
            " AS created_at, ",
            iso!("updated_at"),
            " AS updated_at FROM oe_qconcept_preservation WHERE ",
            $filter
        )
    };
}

async fn read(ctx: &Ctx, db: &mut PgConnection, id: &str) -> Result<Survey, Stop> {
    let row: Option<Survey> = sqlx::query_as(surveys!("id = $1 AND project_id = $2 FOR UPDATE"))
        .bind(id)
        .bind(ctx.project()?)
        .fetch_optional(db)
        .await?;
    row.ok_or(Stop::Forward("Python translates this refusal"))
}

/// `_survey_out` of a caller who holds the edit permission. `sent` are the coordinates as they came.
async fn reply(ctx: &Ctx, change: &mut Change, id: &str, sent: [Option<Option<Num>>; 2]) -> Result<Reply, Stop> {
    let mut row = read(ctx, change.db(), id).await?;
    for (shown, sent) in [&mut row.lat, &mut row.lng].into_iter().zip(sent) {
        match sent {
            Some(sent) => *shown = sent.map(|number| number.to_string()),
            // Python writes a stored zero of this scale as `0E-7`.
            None if shown.as_deref() == Some("0.0000000") => return Err(Stop::Forward("a zero coordinate")),
            None => {}
        }
    }
    Reply::json(&flagged(row, true))
}

/// `caps.survey`.
fn flagged(row: Survey, edit: bool) -> Flagged<Survey> {
    let needs_edit = (!edit).then_some("edit_required");
    let refused = row.access_refused_on.as_deref().is_some_and(|on| !on.is_empty());
    let mut checks = vec![("edit", needs_edit), ("link_evidence", needs_edit)];
    for action in ACTIONS {
        let code = if *action == "refuse_access" && refused {
            Some("refusal_is_final")
        } else {
            next(&row.state, action).is_none().then_some("invalid_transition")
        };
        checks.push((*action, needs_edit.or(code)));
    }
    checks.push(("pair", needs_edit.or((row.phase != "after").then_some("only_after_surveys_pair"))));
    checks.push(("delete", needs_edit.or((row.state != "planned").then_some("survey_recorded"))));
    let flags = flags(&checks);
    Flagged { row, flags }
}

#[derive(Serialize)]
struct Listed {
    #[serde(flatten)]
    row: Flagged<Survey>,
    owner_contact_label: Option<String>,
    surveyor_contact_label: Option<String>,
}

/// What a subject is under: the triggers of all its surveys and when each activity starts.
#[derive(Default)]
struct Subject {
    triggers: BTreeSet<String>,
    starts: BTreeMap<String, Option<String>>,
}

const TRIGGERING: &[&str] = &["demolition", "dewatering", "excavation", "piling"];

/// `uuid.UUID` takes the text, so `references.labels` would look for a record of this id.
fn names_a_record(text: &str) -> bool {
    let hex: String = text.replace("urn:", "").replace("uuid:", "").chars().filter(|c| !"{}-".contains(*c)).collect();
    hex.len() == 32 && hex.bytes().all(|b| b.is_ascii_hexdigit())
}

fn subjects(rows: &[Survey]) -> Result<Vec<(&str, Subject)>, Stop> {
    let read = |text: &str| -> Result<Value, Stop> {
        serde_json::from_str(text).map_err(|_| Stop::Forward("activities of another form"))
    };
    let mut all: Vec<(&str, Subject)> = Vec::new();
    for row in rows {
        let at = all.iter().position(|(on, _)| *on == row.subject_ref).unwrap_or_else(|| {
            all.push((&row.subject_ref, Subject::default()));
            all.len() - 1
        });
        let subject = &mut all[at].1;
        match read(&row.influence_triggers)? {
            Value::Null => {}
            Value::Array(items) => {
                subject.triggers.extend(items.iter().filter_map(Value::as_str).map(str::to_owned));
            }
            _ => return Err(Stop::Forward("triggers of another form")),
        }
        let activities = match read(&row.trigger_activities)? {
            Value::Null => Map::new(),
            Value::Object(fields) => fields,
            _ => return Err(Stop::Forward("activities of another form")),
        };
        for (trigger, activity) in activities {
            let Some(activity) = activity.as_object() else { continue };
            let start = match activity.get("start") {
                None | Some(Value::Null) => None,
                Some(Value::String(day)) if day.is_empty() => None,
                Some(value) if body::day(value).is_some() && dashed(value) => value.as_str().map(str::to_owned),
                Some(_) => return Err(Stop::Forward("a date of another form")),
            };
            subject.starts.insert(trigger, start);
        }
    }
    Ok(all)
}

fn dashed(value: &Value) -> bool {
    value.as_str().is_some_and(|day| day.len() == 10 && day.as_bytes()[4] == b'-' && day.as_bytes()[7] == b'-')
}

/// `evaluator.preservation_findings`, each with the name of the survey it is about.
fn unmet(rows: &[Survey], today: &str) -> Result<Vec<Finding>, Stop> {
    let done = |state: &str| matches!(state, "surveyed" | "report_issued" | "closed");
    let mut out = Vec::new();
    for (on, subject) in subjects(rows)? {
        let hits: Vec<&str> = TRIGGERING.iter().copied().filter(|t| subject.triggers.contains(*t)).collect();
        let before = rows.iter().any(|s| s.subject_ref == on && s.phase == "before" && done(&s.state));
        if hits.is_empty() || before {
            continue;
        }
        if names_a_record(on) {
            return Err(Stop::Forward("Python names the record a subject refers to"));
        }
        let mut starts: Vec<&str> = hits.iter().filter_map(|t| subject.starts.get(*t)?.as_deref()).collect();
        starts.sort_unstable();
        let severity = if starts.iter().any(|day| *day <= today) { "error" } else { "warning" };
        out.push(Finding {
            code: "preservation_missing_before_start",
            severity,
            on: on.to_owned(),
            params: json!({"triggers": hits, "starts": starts}),
            label: None,
        });
    }
    for s in rows {
        let named: Vec<&str> =
            [s.subject_ref.as_str(), &s.address].into_iter().filter(|part| !part.is_empty()).collect();
        let label = if named.is_empty() { s.id.clone() } else { named.join(" ") };
        let about = |code| Finding {
            code,
            severity: "warning",
            on: s.id.clone(),
            params: json!({}),
            label: Some(label.clone()),
        };
        if !s.subject_ref.is_empty()
            && done(&s.state)
            && s.owner_acknowledged != Some(true)
            && s.access_refused_on.is_none()
        {
            out.push(about("preservation_acknowledged"));
        }
        if s.phase == "after" {
            let partner = rows.iter().find(|p| Some(&p.id) == s.paired_with_id.as_ref());
            if !partner.is_some_and(|p| p.phase == "before" && p.subject_ref == s.subject_ref) {
                out.push(about("preservation_after_unpaired"));
            }
        }
    }
    Ok(out)
}

async fn list(ctx: Ctx, user: Principal) -> Outcome {
    // Python reads who manages before anything else, and a phase model may decide that.
    manages(&ctx, &user).await?;
    let edit = ctx.holds(&user, "quality_concept.edit")?;
    let today = match ask::day(&ctx, "today")? {
        Some(day) => day.to_string(),
        None => OffsetDateTime::now_utc().date().to_string(),
    };
    let rows: Vec<Survey> = sqlx::query_as(surveys!("project_id = $1 ORDER BY oe_qconcept_preservation.created_at"))
        .bind(ctx.project()?)
        .fetch_all(&ctx.pool)
        .await?;
    if rows.iter().any(|s| [&s.lat, &s.lng].iter().any(|c| c.as_deref() == Some("0.0000000"))) {
        return Err(Stop::Forward("a zero coordinate"));
    }
    let findings = unmet(&rows, &today)?;
    let wanted = rows.iter().flat_map(|s| s.owner_contact_id.iter().chain(&s.surveyor_contact_id)).cloned().collect();
    let names = contact_names(&ctx.pool, wanted).await?;
    let label = |id: &Option<String>| id.as_ref().and_then(|id| names.get(id)).cloned();
    let items = rows
        .into_iter()
        .map(|row| Listed {
            owner_contact_label: label(&row.owner_contact_id),
            surveyor_contact_label: label(&row.surveyor_contact_id),
            row: flagged(row, edit),
        })
        .collect();
    Found::answer(items, findings)
}

fn coordinate(limit: u128) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        body::decimal(10, 7)(value)
            .filter(|number| number.abs().compare(Num::new(limit, 0)).is_ok_and(std::cmp::Ordering::is_le))
    }
}

/// `trigger_activities`. One that names an activity is for Python, which looks it up.
fn activities(value: &Value) -> Option<Map<String, Value>> {
    body::record(value).filter(|map| !map.values().any(Value::is_object))
}

fn listed(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<Value> {
    move |value| body::list(0, 10, word(allowed))(value).map(|items| json!(items))
}

/// `_check_pair`.
async fn before_of(db: &mut PgConnection, project: &str, subject: &str, before: &str) -> Result<(), Stop> {
    let fits: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_qconcept_preservation \
          WHERE id = $1 AND project_id = $2 AND phase = 'before' AND subject_ref = $3)",
    )
    .bind(before)
    .bind(project)
    .bind(subject)
    .fetch_one(db)
    .await?;
    if fits { Ok(()) } else { Err(Stop::Forward("Python refuses this pair")) }
}

const CHANGED: &[&str] = &[
    "address",
    "parcel",
    "owner_contact_id",
    "influence_triggers",
    "trigger_activities",
    "methods",
    "surveyor_contact_id",
    "planned_date",
    "lat",
    "lng",
];

struct New {
    kind: String,
    subject: String,
    address: String,
    parcel: String,
    owner: Option<String>,
    triggers: Value,
    activities: Map<String, Value>,
    phase: String,
    methods: Value,
    surveyor: Option<String>,
    planned: Option<Date>,
    paired: Option<String>,
    lat: Option<Num>,
    lng: Option<Num>,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut known = CHANGED.to_vec();
        known.extend(["subject_kind", "subject_ref", "phase", "paired_with_id"]);
        fields.only_known(&known)?;
        Ok(Self {
            kind: fields.get("subject_kind", word(SUBJECTS))?.required()?,
            subject: fields.get("subject_ref", body::stripped(1, 64))?.required()?,
            address: fields.get("address", body::stripped(0, 500))?.or(String::new())?,
            parcel: fields.get("parcel", body::stripped(0, 120))?.or(String::new())?,
            owner: fields.get("owner_contact_id", body::id)?.optional(),
            triggers: fields.get("influence_triggers", listed(INFLUENCES))?.or(json!([]))?,
            activities: fields.get("trigger_activities", activities)?.or(Map::new())?,
            phase: fields.get("phase", word(PHASES))?.or("before".to_owned())?,
            methods: fields.get("methods", listed(METHODS))?.or(json!([]))?,
            surveyor: fields.get("surveyor_contact_id", body::id)?.optional(),
            planned: fields.get("planned_date", body::day)?.optional(),
            paired: fields.get("paired_with_id", body::id)?.optional(),
            lat: fields.get("lat", coordinate(90))?.optional(),
            lng: fields.get("lng", coordinate(180))?.optional(),
        })
    }
}

async fn create(ctx: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    if let Some(before) = &new.paired {
        before_of(change.db(), project, &new.subject, before).await?;
    }
    contact(change.db(), &user, new.owner.as_deref()).await?;
    contact(change.db(), &user, new.surveyor.as_deref()).await?;
    let id = new_id();
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_qconcept_preservation (id, created_at, updated_at, project_id, subject_kind, subject_ref, \
         address, parcel, owner_contact_id, influence_triggers, trigger_activities, phase, methods, \
         surveyor_contact_id, planned_date, paired_with_id, lat, lng, access_refusal_note, state) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8, $9::text::json, \
         $10::text::json, $11, $12::text::json, $13, $14, $15, $16::text::numeric, $17::text::numeric, '', 'planned')",
    )
    .bind(&id)
    .bind(&now)
    .bind(project)
    .bind(new.kind)
    .bind(new.subject)
    .bind(new.address)
    .bind(new.parcel)
    .bind(new.owner)
    .bind(json::dumps(&new.triggers))
    .bind(json::dumps(&Value::Object(new.activities)))
    .bind(new.phase)
    .bind(json::dumps(&new.methods))
    .bind(new.surveyor)
    .bind(new.planned.map(|day| day.to_string()))
    .bind(new.paired)
    .bind(new.lat.map(|number| number.to_string()))
    .bind(new.lng.map(|number| number.to_string()))
    .execute(change.db())
    .await?;
    let reply = reply(&ctx, &mut change, &id, [Some(new.lat), Some(new.lng)]).await?.created();
    Ok(silent(change, reply))
}

struct Patch {
    sets: Sets,
    contacts: Vec<String>,
    sent: [Option<Option<Num>>; 2],
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(CHANGED)?;
        let mut sets = Sets::default();
        sets.text("address", fields.get("address", body::stripped(0, 500))?)?;
        sets.text("parcel", fields.get("parcel", body::stripped(0, 120))?)?;
        let owner = fields.get("owner_contact_id", body::id)?;
        let surveyor = fields.get("surveyor_contact_id", body::id)?;
        let contacts = [&owner, &surveyor].into_iter().filter_map(|field| field.clone().optional()).collect();
        sets.nullable("owner_contact_id", owner, "");
        sets.json("influence_triggers", fields.get("influence_triggers", listed(INFLUENCES))?)?;
        let activities = fields.get("trigger_activities", |value| activities(value).map(Value::Object))?;
        sets.json("trigger_activities", activities)?;
        sets.json("methods", fields.get("methods", listed(METHODS))?)?;
        sets.nullable("surveyor_contact_id", surveyor, "");
        let planned = fields.get("planned_date", |value| body::day(value).map(|day| day.to_string()))?;
        sets.nullable("planned_date", planned, "");
        let lat = fields.get("lat", coordinate(90))?.sent();
        let lng = fields.get("lng", coordinate(180))?.sent();
        for (column, sent) in [("lat", lat), ("lng", lng)] {
            if let Some(number) = sent {
                sets.0.push(Set { column, value: number.map(|n| n.to_string()), cast: "::numeric" });
            }
        }
        Ok(Self { sets, contacts, sent: [lat, lng] })
    }
}

async fn patch(ctx: Ctx, user: Principal, patch: Patch, mut change: Change) -> Result<Written, Stop> {
    for id in &patch.contacts {
        contact(change.db(), &user, Some(id)).await?;
    }
    let id = ctx.id("row_id")?;
    held(change.db(), TABLE, ctx.project()?, id).await?;
    patch.sets.apply(change.db(), TABLE, id).await?;
    let reply = reply(&ctx, &mut change, id, patch.sent).await?;
    Ok(silent(change, reply))
}

struct Action {
    action: &'static str,
    on: Option<Date>,
    acknowledged: Option<bool>,
    acknowledgment: Option<String>,
    note: String,
}

impl Input for Action {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["action", "on", "owner_acknowledged", "acknowledgment_cde_id", "note"])?;
        let action = fields.get("action", |value| ACTIONS.iter().copied().find(|a| value.as_str() == Some(*a)))?;
        Ok(Self {
            action: action.required()?,
            on: fields.get("on", body::day)?.optional(),
            acknowledged: fields.get("owner_acknowledged", body::flag)?.optional(),
            acknowledgment: fields.get("acknowledgment_cde_id", body::id)?.optional(),
            note: fields.get("note", body::stripped(0, 5000))?.or(String::new())?,
        })
    }
}

async fn act(ctx: Ctx, _: Principal, action: Action, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("row_id")?;
    let row = read(&ctx, change.db(), id).await?;
    let refused = row.access_refused_on.as_deref().is_some_and(|on| !on.is_empty());
    let state = next(&row.state, action.action)
        .filter(|_| !(action.action == "refuse_access" && (refused || action.note.is_empty())))
        .ok_or(Stop::Forward("Python refuses this step"))?;
    let today = today(change.db()).await?;
    let on = action.on.map(|day| day.to_string());
    if on.as_ref().is_some_and(|on| *on > today) {
        return Err(Stop::Forward("Python refuses a day to come"));
    }
    let on = on.unwrap_or(today);
    let mut sets = Sets::default();
    sets.text("state", Field::Is(state.to_owned()))?;
    match action.action {
        "invite" => sets.text("invitation_sent_on", Field::Is(on))?,
        "record_survey" => {
            if action.acknowledgment.is_some() {
                return Err(Stop::Forward("Python looks the document up"));
            }
            sets.text("survey_date", Field::Is(on))?;
            if let Some(acknowledged) = action.acknowledged {
                sets.0.push(Set {
                    column: "owner_acknowledged",
                    value: Some(acknowledged.to_string()),
                    cast: "::bool",
                });
            }
        }
        "refuse_access" => {
            sets.text("access_refused_on", Field::Is(on))?;
            sets.text("access_refusal_note", Field::Is(action.note))?;
        }
        _ => {}
    }
    sets.apply(change.db(), TABLE, id).await?;
    let reply = reply(&ctx, &mut change, id, [None, None]).await?;
    let history = History::Rows(vec![Activity {
        entity_type: "quality_concept.preservation",
        entity_id: id.to_owned(),
        action: action.action,
        module: None,
        metadata: Map::from_iter([("project_id".to_owned(), ctx.project()?.into())]),
    }]);
    Ok(change.done(reply, history, Events::Silent("Python publishes no event here")))
}

struct Before(String);

impl Input for Before {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["before_id"])?;
        Ok(Self(fields.get("before_id", body::id)?.required()?))
    }
}

async fn pair(ctx: Ctx, _: Principal, before: Before, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("row_id")?;
    let row = read(&ctx, change.db(), id).await?;
    if row.phase != "after" {
        return Err(Stop::Forward("Python refuses this pair"));
    }
    before_of(change.db(), ctx.project()?, &row.subject_ref, &before.0).await?;
    let mut sets = Sets::default();
    sets.text("paired_with_id", Field::Is(before.0))?;
    sets.apply(change.db(), TABLE, id).await?;
    let reply = reply(&ctx, &mut change, id, [None, None]).await?;
    Ok(silent(change, reply))
}

async fn delete(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("row_id")?;
    if read(&ctx, change.db(), id).await?.state != "planned" {
        return Err(Stop::Forward("Python keeps a survey that was acted on"));
    }
    drop_links(change.db(), "preservation", id).await?;
    remove(change.db(), TABLE, id).await?;
    Ok(silent(change, Reply::empty()))
}
