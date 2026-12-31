//! Opening, changing and moving review cycles, and raising and answering their remarks. Python keeps
//! no history of these and publishes no event.

use std::collections::HashSet;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{id, one_of, record, stripped, whole},
    json, new_id, projects,
    stored::{Id, Record, failed},
    text::day,
};
use serde_json::Value;

use crate::{CYCLE, Cycle, REMARK, Remark};

const KINDS: [&str; 5] = ["state_expertise", "building_control", "ahj", "technical_review", "other"];
const CLASSIFICATIONS: [&str; 4] = ["has_norm_ref", "no_norm_ref_contestable", "clarification", "defect"];
const SEVERITIES: [&str; 4] = ["blocking", "major", "minor", "info"];
const DECISIONS: [&str; 3] = ["accepted", "contested", "withdrawn"];
const STOPWORDS: [&str; 27] = [
    "the", "a", "an", "of", "to", "in", "on", "and", "or", "is", "are", "be", "for", "with", "as", "at", "by", "shall",
    "must", "should", "this", "that", "it", "not", "no", "per", "from",
];

const CYCLE_HELD: &str = "SELECT project_id FROM oe_review_authority_cycle WHERE id = $1 FOR UPDATE";
const REMARK_HELD: &str = "SELECT project_id FROM oe_review_authority_remark WHERE id = $1 FOR UPDATE";

/// The moment as `datetime.isoformat` writes it in UTC.
const NOW_ISO: &str = "SELECT concat(replace(to_char(clock_timestamp() AT TIME ZONE 'UTC', \
     'YYYY-MM-DD\"T\"HH24:MI:SS.US'), '.000000', ''), '+00:00')";

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("review cycles keep no history"), Events::Silent("and publish no event"))
}

// The fields.

/// `YYYY-MM-DDTHH:MM:SS[.ffffff]` in UTC. Python keeps the offset it was sent with in the answer of
/// a new record, and reads many more forms, so any other is left to it.
fn utc_moment(value: &Value) -> Option<String> {
    let text = value.as_str()?;
    let bare = text.strip_suffix('Z').or_else(|| text.strip_suffix("+00:00"))?;
    day(bare.get(..10)?)?;
    let clock = bare.get(10..)?.strip_prefix('T')?.as_bytes();
    let shape = |(at, b): (usize, &u8)| match at {
        2 | 5 => *b == b':',
        8 => *b == b'.',
        _ => b.is_ascii_digit(),
    };
    let long = clock.len() == 8 || clock.len() == 15;
    let ranges = long && &clock[0..2] < b"24".as_slice() && clock[3] < b'6' && clock[6] < b'6';
    (ranges && clock.iter().enumerate().all(shape)).then(|| text.to_owned())
}

/// `dict[str, Any]` of a schema with `str_strip_whitespace`, which strips the keys too.
fn stripped_record(value: &Value) -> Option<Record> {
    record(value).filter(|fields| fields.keys().all(|key| key.trim() == key))
}

/// A change of a column that cannot be empty. Python lets a `null` through to the database.
fn filled<T>(field: oe_core::Field<T>) -> Result<Option<T>, Stop> {
    match field.sent() {
        Some(None) => Err(Stop::Forward("a null the column does not take")),
        sent => Ok(sent.flatten()),
    }
}

// The rows.

/// The record in the path, locked, if the user may open its project.
async fn held(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    param: &'static str,
    sql: &'static str,
    missing: &'static str,
) -> Result<String, Stop> {
    let id = ctx.id(param)?.to_owned();
    let project: Option<Id> = sqlx::query_scalar(sql).bind(&id).fetch_optional(change.db()).await.map_err(failed)?;
    let project = project.ok_or_else(|| Stop::from(Refusal::new(StatusCode::NOT_FOUND, missing)))?;
    projects::check(&ctx.pool, &project.0, user, Rule::Shared).await?;
    Ok(id)
}

async fn held_cycle(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Cycle, Stop> {
    let id = held(ctx, user, change, "cycle_id", CYCLE_HELD, "Review cycle not found.").await?;
    cycle_row(change, &id).await
}

async fn held_remark(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Remark, Stop> {
    let id = held(ctx, user, change, "remark_id", REMARK_HELD, "Remark not found.").await?;
    remark_row(change, &id).await
}

async fn cycle_row(change: &mut Change, id: &str) -> Result<Cycle, Stop> {
    sqlx::query_as(CYCLE).bind(id).fetch_one(change.db()).await.map_err(failed)
}

async fn remark_row(change: &mut Change, id: &str) -> Result<Remark, Stop> {
    sqlx::query_as(REMARK).bind(id).fetch_one(change.db()).await.map_err(failed)
}

async fn answer_cycle(mut change: Change, id: &str) -> Result<Written, Stop> {
    let row = cycle_row(&mut change, id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

async fn now_iso(change: &mut Change) -> Result<Value, Stop> {
    let now: String = sqlx::query_scalar(NOW_ISO).fetch_one(change.db()).await?;
    Ok(Value::String(now))
}

fn dumped(fields: &Record) -> String {
    json::dumps(&Value::Object(fields.clone()))
}

/// The refusal of an illegal move. The text quotes both states as `repr` does, which is only copied
/// for plain words.
fn illegal(what: &str, current: &str, target: &str) -> Stop {
    let plain = |state: &str| state.bytes().all(|b| b.is_ascii_alphanumeric() || b" _-.".contains(&b));
    if !plain(current) || !plain(target) {
        return Stop::Forward("a state Python quotes in its own way");
    }
    let detail = format!("Illegal {what} transition '{current}' -> '{target}'.");
    Refusal::new(StatusCode::BAD_REQUEST, detail).into()
}

fn cycle_may(current: &str, target: &str) -> Result<(), Stop> {
    let allowed: &[&str] = match current {
        "draft" => &["submitted", "withdrawn"],
        "submitted" => &["under_review", "withdrawn"],
        "under_review" => &["remarks_issued", "approved", "rejected", "withdrawn"],
        "remarks_issued" => &["responding", "withdrawn"],
        "responding" => &["resubmitted", "withdrawn"],
        "resubmitted" => &["under_review", "approved", "rejected", "withdrawn"],
        _ => &[],
    };
    if allowed.contains(&target) { Ok(()) } else { Err(illegal("cycle", current, target)) }
}

fn remark_may(current: &str, target: &str) -> Result<(), Stop> {
    let allowed: &[&str] = match current {
        "open" => &["responded", "withdrawn"],
        "responded" => &["accepted", "contested", "withdrawn"],
        _ => &[],
    };
    if allowed.contains(&target) { Ok(()) } else { Err(illegal("remark", current, target)) }
}

// The repeat radar.

fn tokens(text: &str) -> HashSet<String> {
    let lower = text.to_lowercase();
    lower
        .split(|c: char| !(c.is_ascii_alphanumeric() || matches!(c, 'а'..='я' | 'ё' | 'А'..='Я' | 'Ё')))
        .filter(|token| !token.is_empty() && !STOPWORDS.contains(token))
        .map(str::to_owned)
        .collect()
}

/// The first of the prior remarks that is closest to the text, if it is close enough.
fn repeated(text: &str, prior: &[(String, String)]) -> Option<String> {
    let new = tokens(text);
    if new.is_empty() {
        return None;
    }
    let mut best: Option<(f64, &str)> = None;
    for (id, other) in prior {
        let other = tokens(other);
        if other.is_empty() {
            continue;
        }
        let ratio = new.intersection(&other).count() as f64 / new.union(&other).count() as f64;
        if ratio >= 0.6 && best.is_none_or(|(top, _)| ratio > top) {
            best = Some((ratio, id));
        }
    }
    best.map(|(_, id)| id.to_owned())
}

// Cycles.

pub struct NewCycle {
    project: String,
    name: String,
    kind: String,
    submission: Option<String>,
    version: String,
    sla: i64,
    due: Option<String>,
    jurisdiction: Option<String>,
    notes: String,
    metadata: Record,
}

impl Input for NewCycle {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("authority_name", stripped(1, 255))?.required()?,
            kind: fields.get("authority_kind", one_of(&KINDS))?.or("other".into())?,
            submission: fields.get("submission_ref", stripped(0, 120))?.optional(),
            version: fields.get("current_document_version", stripped(0, 64))?.or(String::new())?,
            sla: fields.get("sla_days", whole(1, 3650))?.or(42)?,
            due: fields.get("due_at", utc_moment)?.optional(),
            jurisdiction: fields.get("jurisdiction", stripped(0, 64))?.optional(),
            notes: fields.get("notes", stripped(0, 10_000))?.or(String::new())?,
            metadata: fields.get("metadata", stripped_record)?.or(Record::new())?,
        })
    }
}

pub async fn create_cycle(_: Ctx, user: Principal, new: NewCycle, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_review_authority_cycle (id, created_at, updated_at, project_id, authority_name, \
         authority_kind, submission_ref, current_document_version, status, sla_days, due_at, jurisdiction, notes, \
         metadata, created_by) SELECT $1, t, t, $2, $3, $4, $5, $6, 'draft', $7, $8::text::timestamptz, $9, $10, \
         $11::text::json, $12 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.name)
    .bind(&new.kind)
    .bind(&new.submission)
    .bind(&new.version)
    .bind(new.sla)
    .bind(&new.due)
    .bind(&new.jurisdiction)
    .bind(&new.notes)
    .bind(dumped(&new.metadata))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let row = cycle_row(&mut change, &id).await?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

pub struct CycleChange {
    name: Option<String>,
    kind: Option<String>,
    submission: Option<Option<String>>,
    version: Option<String>,
    sla: Option<i64>,
    due: Option<Option<String>>,
    jurisdiction: Option<Option<String>>,
    notes: Option<String>,
    metadata: Option<Record>,
}

impl Input for CycleChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("authority_name", stripped(1, 255))?)?,
            kind: filled(fields.get("authority_kind", one_of(&KINDS))?)?,
            submission: fields.get("submission_ref", stripped(0, 120))?.sent(),
            version: filled(fields.get("current_document_version", stripped(0, 64))?)?,
            sla: filled(fields.get("sla_days", whole(1, 3650))?)?,
            due: fields.get("due_at", utc_moment)?.sent(),
            jurisdiction: fields.get("jurisdiction", stripped(0, 64))?.sent(),
            notes: filled(fields.get("notes", stripped(0, 10_000))?)?,
            // A `null` here adds nothing, as no metadata does.
            metadata: fields.get("metadata", stripped_record)?.optional(),
        })
    }
}

pub async fn update_cycle(ctx: Ctx, user: Principal, sent: CycleChange, mut change: Change) -> Result<Written, Stop> {
    let row = held_cycle(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_review_authority_cycle");
    if let Some(value) = sent.name {
        update.put("authority_name", value, "");
    }
    if let Some(value) = sent.kind {
        update.put("authority_kind", value, "");
    }
    if let Some(value) = sent.submission {
        update.put("submission_ref", value, "");
    }
    if let Some(value) = sent.version {
        update.put("current_document_version", value, "");
    }
    if let Some(value) = sent.sla {
        update.put("sla_days", value, "");
    }
    if let Some(value) = sent.due {
        update.put("due_at", value, "::text::timestamptz");
    }
    if let Some(value) = sent.jurisdiction {
        update.put("jurisdiction", value, "");
    }
    if let Some(value) = sent.notes {
        update.put("notes", value, "");
    }
    // Who changed it last is noted with every change, also one that sends nothing.
    let mut metadata = row.metadata.0;
    metadata.extend(sent.metadata.unwrap_or_default());
    metadata.insert("updated_by".into(), Value::String(user.id.clone()));
    metadata.insert("updated_at".into(), now_iso(&mut change).await?);
    update.put("metadata", dumped(&metadata), "::text::json");
    update.run(&row.id.0, change.db()).await?;
    answer_cycle(change, &row.id.0).await
}

pub async fn delete_cycle(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = held(&ctx, &user, &mut change, "cycle_id", CYCLE_HELD, "Review cycle not found.").await?;
    // The remarks go with it by the key of their table.
    sqlx::query("DELETE FROM oe_review_authority_cycle WHERE id = $1").bind(&id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

pub struct Submission {
    version: Option<String>,
    submission: Option<String>,
}

impl Input for Submission {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            version: fields.get("document_version", stripped(0, 64))?.optional(),
            submission: fields.get("submission_ref", stripped(0, 120))?.optional(),
        })
    }
}

pub async fn submit_cycle(ctx: Ctx, user: Principal, sent: Submission, mut change: Change) -> Result<Written, Stop> {
    let row = held_cycle(&ctx, &user, &mut change).await?;
    cycle_may(&row.status, "submitted")?;
    let pinned = sent.version.filter(|version| !version.is_empty()).unwrap_or(row.current_document_version);
    if pinned.is_empty() {
        let detail = "A document version must be set before submitting (nothing to pin).";
        return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
    }
    let mut metadata = row.metadata.0;
    metadata.insert("submitted_by".into(), Value::String(user.id.clone()));
    metadata.insert("submitted_at".into(), now_iso(&mut change).await?);
    // The clock starts at the first opening, and a due date that is set stays.
    sqlx::query(
        "UPDATE oe_review_authority_cycle SET pinned_document_version = $2, current_document_version = $2, \
         submission_ref = COALESCE($3, submission_ref), status = 'submitted', \
         opened_at = COALESCE(opened_at, t), due_at = COALESCE(due_at, ((COALESCE(opened_at, t) AT TIME ZONE 'UTC') \
         + make_interval(days => GREATEST(1, sla_days))) AT TIME ZONE 'UTC'), metadata = $4::text::json, \
         updated_at = t FROM clock_timestamp() t WHERE id = $1",
    )
    .bind(&row.id.0)
    .bind(&pinned)
    .bind(&sent.submission)
    .bind(dumped(&metadata))
    .execute(change.db())
    .await?;
    answer_cycle(change, &row.id.0).await
}

pub struct Move {
    target: String,
}

impl Input for Move {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { target: fields.get("target_status", stripped(1, 32))?.required()? })
    }
}

pub async fn transition_cycle(ctx: Ctx, user: Principal, sent: Move, mut change: Change) -> Result<Written, Stop> {
    let row = held_cycle(&ctx, &user, &mut change).await?;
    cycle_may(&row.status, &sent.target)?;
    let mut update = Update::new("oe_review_authority_cycle");
    update.put("status", sent.target, "");
    update.run(&row.id.0, change.db()).await?;
    answer_cycle(change, &row.id.0).await
}

// Remarks.

pub struct NewRemark {
    text: String,
    section: Option<String>,
    norm: Option<String>,
    classification: Option<String>,
    severity: String,
    metadata: Record,
}

impl Input for NewRemark {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            text: fields.get("text", stripped(1, 10_000))?.required()?,
            section: fields.get("section", stripped(0, 120))?.optional(),
            norm: fields.get("norm_reference", stripped(0, 255))?.optional(),
            classification: fields.get("classification", one_of(&CLASSIFICATIONS))?.optional(),
            severity: fields.get("severity", one_of(&SEVERITIES))?.or("major".into())?,
            metadata: fields.get("metadata", stripped_record)?.or(Record::new())?,
        })
    }
}

pub async fn add_remark(ctx: Ctx, user: Principal, new: NewRemark, mut change: Change) -> Result<Written, Stop> {
    // The lock on the cycle keeps two remarks from getting one number.
    let cycle = held_cycle(&ctx, &user, &mut change).await?;
    let classification = new.classification.unwrap_or_else(|| {
        let cited = new.norm.as_deref().is_some_and(|norm| !norm.is_empty());
        if cited { "has_norm_ref" } else { "no_norm_ref_contestable" }.to_owned()
    });
    let ordinal: i32 =
        sqlx::query_scalar("SELECT COALESCE(max(ordinal), 0) + 1 FROM oe_review_authority_remark WHERE cycle_id = $1")
            .bind(&cycle.id.0)
            .fetch_one(change.db())
            .await?;
    let accepted: Vec<(String, String)> = sqlx::query_as(
        "SELECT id::text, text FROM oe_review_authority_remark WHERE cycle_id = $1 AND status = 'accepted' \
         ORDER BY ordinal",
    )
    .bind(&cycle.id.0)
    .fetch_all(change.db())
    .await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_review_authority_remark (id, created_at, updated_at, cycle_id, project_id, ordinal, section, \
         text, norm_reference, classification, severity, status, repeat_of_id, metadata, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, 'open', $10, $11::text::json, $12 \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&cycle.id.0)
    .bind(&cycle.project_id.0)
    .bind(ordinal)
    .bind(&new.section)
    .bind(&new.text)
    .bind(&new.norm)
    .bind(&classification)
    .bind(&new.severity)
    .bind(repeated(&new.text, &accepted))
    .bind(dumped(&new.metadata))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let mut row = remark_row(&mut change, &id).await?;
    row.is_stale = cycle.moved();
    // A first remark on a live review moves the cycle on.
    if cycle.status == "submitted" || cycle.status == "under_review" {
        let mut update = Update::new("oe_review_authority_cycle");
        update.put("status", "remarks_issued", "");
        update.run(&cycle.id.0, change.db()).await?;
    }
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

/// The remark as it now stands, with whether its document has moved on.
async fn answer_remark(mut change: Change, id: &str) -> Result<Written, Stop> {
    let mut row = remark_row(&mut change, id).await?;
    row.is_stale = cycle_row(&mut change, &row.cycle_id.0).await?.moved();
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

pub struct Response {
    text: String,
}

impl Input for Response {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { text: fields.get("response_text", stripped(1, 10_000))?.required()? })
    }
}

pub async fn respond_remark(ctx: Ctx, user: Principal, sent: Response, mut change: Change) -> Result<Written, Stop> {
    let row = held_remark(&ctx, &user, &mut change).await?;
    remark_may(&row.status, "responded")?;
    let mut metadata = row.metadata.0;
    metadata.insert("responded_by".into(), Value::String(user.id.clone()));
    let at = change.now().await?;
    let mut update = Update::new("oe_review_authority_remark");
    update.put("response_text", sent.text, "");
    update.put("responded_at", at, "::text::timestamptz");
    update.put("status", "responded", "");
    update.put("metadata", dumped(&metadata), "::text::json");
    update.run(&row.id.0, change.db()).await?;
    answer_remark(change, &row.id.0).await
}

pub struct Decision {
    decision: String,
    note: Option<String>,
}

impl Input for Decision {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            decision: fields.get("decision", one_of(&DECISIONS))?.required()?,
            note: fields.get("note", stripped(0, 10_000))?.optional(),
        })
    }
}

pub async fn decide_remark(ctx: Ctx, user: Principal, sent: Decision, mut change: Change) -> Result<Written, Stop> {
    let row = held_remark(&ctx, &user, &mut change).await?;
    remark_may(&row.status, &sent.decision)?;
    let mut metadata = row.metadata.0;
    if let Some(note) = sent.note {
        metadata.insert("decision_note".into(), Value::String(note));
    }
    metadata.insert("decided_by".into(), Value::String(user.id.clone()));
    metadata.insert("decided_at".into(), now_iso(&mut change).await?);
    let mut update = Update::new("oe_review_authority_remark");
    update.put("status", sent.decision, "");
    update.put("metadata", dumped(&metadata), "::text::json");
    update.run(&row.id.0, change.db()).await?;
    answer_remark(change, &row.id.0).await
}
