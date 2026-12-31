//! The search for bill items, the change feed, and the queue of requirements nobody has settled
//! together with the decision on one of them.

use std::collections::BTreeMap;

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule,
    State, Stop, Written, ask,
    body::{self, list, one_of, text},
    stored::{Id, alike, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;

pub(crate) fn routes(module: Module) -> Module {
    let read = Access::Project { permission: Some("requirement_spec.read"), rule: Rule::Shared };
    let edit = Access::Project { permission: Some("requirement_spec.edit"), rule: Rule::Shared };
    module
        .get("search_boq_items", "/api/v1/requirement-spec/projects/{project_id}/boq-items", read, State::On, items)
        .get("requirement_changes", "/api/v1/requirement-spec/projects/{project_id}/changes", read, State::On, changes)
        .get("resolution_queue", "/api/v1/requirement-spec/projects/{project_id}/resolution", read, State::On, queue)
        .write_body(
            "resolve_requirement",
            Method::POST,
            "/api/v1/requirement-spec/projects/{project_id}/requirements/{requirement_id}/resolution",
            edit,
            State::On,
            resolve,
        )
}

/// `" ".join(text.split())`.
fn spaced(words: &str) -> String {
    words
        .split(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
        .filter(|part| !part.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

// ── Bill items ───────────────────────────────────────────────────────────────

/// `MAX_ITEMS`.
const MOST: usize = 50;

#[derive(FromRow, Serialize)]
struct Item {
    position_id: Id,
    ordinal: String,
    description: String,
    unit: String,
    boq_name: String,
}

async fn items(ctx: Ctx, _: Principal) -> Outcome {
    let wanted = ctx.query("q").unwrap_or_default();
    if wanted.chars().count() > 200 || wanted.contains('\0') {
        return Err(Stop::Forward("a search Python refuses"));
    }
    let mut found: Vec<Item> = sqlx::query_as(
        "SELECT p.id AS position_id, COALESCE(p.ordinal, '') AS ordinal, COALESCE(p.description, '') AS description, \
         COALESCE(p.unit, '') AS unit, COALESCE(b.name, '') AS boq_name \
         FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id \
         WHERE b.project_id::text = $1 AND lower(COALESCE(p.unit, '')) NOT IN ('', 'section') \
         AND ($2 = '' OR strpos(lower(p.ordinal), lower($2)) > 0 OR strpos(lower(p.description), lower($2)) > 0) \
         ORDER BY b.name, p.sort_order, p.ordinal LIMIT 51",
    )
    .bind(ctx.project()?)
    .bind(py_strip(wanted))
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let truncated = found.len() > MOST;
    found.truncate(MOST);
    for item in &mut found {
        item.description = spaced(&item.description);
    }
    #[derive(Serialize)]
    struct Found {
        items: Vec<Item>,
        truncated: bool,
    }
    Reply::json(&Found { items: found, truncated })
}

// ── Change feed ──────────────────────────────────────────────────────────────

/// `datetime.isoformat()` of a moment in UTC.
macro_rules! iso {
    ($column:literal) => {
        concat!(
            "replace(to_char(",
            $column,
            " AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US'), '.000000', '') || '+00:00'"
        )
    };
}

/// The cursor as this server and Python write it. Python also reads other spellings.
fn position(cursor: &str) -> Result<(&str, &str), Stop> {
    let unsure = Stop::Forward("a cursor written another way");
    let Some((moment, id)) = cursor.split_once('|') else { return Err(unsure) };
    let clock = moment.strip_suffix("+00:00").filter(|clock| matches!(clock.len(), 19 | 26));
    let real = clock.is_some() && body::moment(&Value::from(moment)).is_some();
    let lower = id.len() == 36 && body::id(&Value::from(id)).is_some() && !id.bytes().any(|b| b.is_ascii_uppercase());
    if real && lower { Ok((moment, id)) } else { Err(unsure) }
}

#[derive(Serialize, FromRow)]
struct Released {
    kind: &'static str,
    id: Id,
    at: String,
    article_id: Id,
    article_code: String,
    version_no: i32,
    status: String,
    snapshot_hash: String,
}

#[derive(Serialize, FromRow)]
struct Verified {
    kind: &'static str,
    id: Id,
    at: String,
    article_id: Id,
    article_code: String,
    requirement_id: Id,
    release_id: Option<Id>,
    outcome: String,
}

const RELEASES: &str = concat!(
    "SELECT 'release' AS kind, r.id, ",
    iso!("r.released_at"),
    " AS at, r.article_id, a.code AS article_code, r.version_no, r.status, r.snapshot_hash \
     FROM oe_reqspec_release r JOIN oe_reqspec_article a ON a.id = r.article_id WHERE r.project_id::text = $1 \
     AND ($2::text IS NULL OR (r.released_at, r.id::text) > ($2::timestamptz, $3::text)) \
     ORDER BY r.released_at, r.id LIMIT $4"
);

const VERIFIED: &str = concat!(
    "SELECT 'verification' AS kind, v.id, ",
    iso!("v.verified_at"),
    " AS at, v.article_id, a.code AS article_code, v.requirement_id, v.release_id, v.outcome \
     FROM oe_reqspec_verification v JOIN oe_reqspec_article a ON a.id = v.article_id WHERE v.project_id::text = $1 \
     AND ($2::text IS NULL OR (v.verified_at, v.id::text) > ($2::timestamptz, $3::text)) \
     ORDER BY v.verified_at, v.id LIMIT $4"
);

#[derive(Serialize)]
#[serde(untagged)]
enum Entry {
    Release(Released),
    Verification(Verified),
}

/// The moment without its offset, then the id: the order of the two kinds together.
fn key(entry: &Entry) -> (String, String, String) {
    let (at, id) = match entry {
        Entry::Release(row) => (&row.at, &row.id),
        Entry::Verification(row) => (&row.at, &row.id),
    };
    let clock = at.strip_suffix("+00:00").unwrap_or(at);
    let (second, fraction) = clock.split_once('.').unwrap_or((clock, "000000"));
    (format!("{second}.{fraction}"), id.0.clone(), at.clone())
}

async fn changes(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(100);
    let cursor = ctx.query("cursor");
    if cursor.is_some_and(|text| text.chars().count() > 100) {
        return Err(Stop::Forward("a cursor Python refuses"));
    }
    let after = cursor.filter(|text| !text.is_empty()).map(position).transpose()?;
    let (moment, id) = (after.map(|(moment, _)| moment), after.map(|(_, id)| id));
    let asked = ctx.queries("kind");
    let wants = |kind: &str| asked.is_empty() || asked.contains(&kind);
    let kept = usize::try_from(limit).map_err(|_| Stop::Forward("a limit Python refuses"))?;
    let mut entries = Vec::new();
    if wants("release") {
        let rows: Vec<Released> = sqlx::query_as(RELEASES)
            .bind(project)
            .bind(moment)
            .bind(id)
            .bind(limit + 1)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
        entries.extend(rows.into_iter().map(Entry::Release));
    }
    if wants("verification") {
        let rows: Vec<Verified> = sqlx::query_as(VERIFIED)
            .bind(project)
            .bind(moment)
            .bind(id)
            .bind(limit + 1)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
        entries.extend(rows.into_iter().map(Entry::Verification));
    }
    entries.sort_by_key(key);
    let has_more = entries.len() > kept;
    entries.truncate(kept);
    let next_cursor = entries
        .last()
        .map(|last| {
            let (_, id, at) = key(last);
            format!("{at}|{id}")
        })
        .or_else(|| cursor.map(str::to_owned));
    #[derive(Serialize)]
    struct Feed {
        items: Vec<Entry>,
        next_cursor: Option<String>,
        has_more: bool,
    }
    Reply::json(&Feed { items: entries, next_cursor, has_more })
}

// ── Resolution queue ─────────────────────────────────────────────────────────

/// `metadata_` under this key holds what a person decided.
const MARK: &str = "reqspec_resolution";

#[derive(FromRow, Serialize)]
struct Requirement {
    id: Id,
    entity: Option<String>,
    attribute: Option<String>,
    constraint_type: Option<String>,
    constraint_value: Option<String>,
    unit: Option<String>,
    category: Option<String>,
    priority: Option<String>,
    verification_method: Option<String>,
    source_ref: Option<String>,
}

#[derive(FromRow)]
struct Needed {
    #[sqlx(flatten)]
    requirement: Requirement,
    metadata: String,
}

#[derive(FromRow, Serialize)]
struct Candidate {
    #[serde(skip)]
    requirement_id: Id,
    #[serde(skip)]
    confirmed: bool,
    target_id: Id,
    article_id: Id,
    article_code: String,
    article_title: String,
    selector_kind: String,
    selector_ref: String,
    link_source: String,
    confidence: Option<f64>,
}

/// The requirements read from the sources and those a target names.
const NEEDED: &str = "SELECT r.id, r.entity, r.attribute, r.constraint_type, r.constraint_value, r.unit, r.category, \
     r.priority, r.verification_method, r.source_ref, r.metadata::text AS metadata FROM oe_requirements_item r \
     JOIN oe_requirements_set s ON s.id = r.requirement_set_id WHERE s.project_id::text = $1 AND (\
     r.requirement_set_id::text IN (SELECT requirement_set_id::text FROM oe_reqspec_source \
     WHERE project_id::text = $1 AND requirement_set_id IS NOT NULL) \
     OR r.id::text IN (SELECT requirement_id::text FROM oe_reqspec_target WHERE project_id::text = $1))";

const TARGETS: &str = "SELECT t.requirement_id, t.confirmed_by IS NOT NULL AS confirmed, t.id AS target_id, \
     t.article_id, COALESCE(a.code, '') AS article_code, COALESCE(a.title, '') AS article_title, t.selector_kind, \
     t.selector_ref, t.link_source, t.confidence::float8 AS confidence FROM oe_reqspec_target t \
     LEFT JOIN oe_reqspec_article a ON a.id = t.article_id AND a.project_id = t.project_id \
     WHERE t.project_id::text = $1 ORDER BY t.created_at, t.id";

/// `_resolution_state`.
fn state_of(marked_off: bool, confirmed: usize, pending: usize) -> &'static str {
    match (confirmed, marked_off, pending) {
        (1.., _, _) => "resolved",
        (0, true, _) => "not_applicable",
        (0, false, 2..) => "ambiguous",
        (0, false, 1) => "suggested",
        (0, false, 0) => "missing",
    }
}

fn marked_off(metadata: &Map<String, Value>) -> Option<&Map<String, Value>> {
    let mark = metadata.get(MARK)?.as_object()?;
    (mark.get("state").and_then(Value::as_str) == Some("not_applicable")).then_some(mark)
}

/// `str.casefold` where it is the small letters; other letters go to Python.
fn folded(words: &str) -> Result<String, Stop> {
    let plain = |c: char| {
        c.is_ascii() || ('\u{a0}'..='\u{24f}').contains(&c) && !matches!(c, 'µ' | 'ß' | 'İ' | 'ŉ' | 'ſ' | 'ǰ')
    };
    if words.chars().all(plain) {
        Ok(words.to_lowercase())
    } else {
        Err(Stop::Forward("letters Python folds by rules of its own"))
    }
}

async fn queue(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let needed: Vec<Needed> = sqlx::query_as(NEEDED).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let targets: Vec<Candidate> = sqlx::query_as(TARGETS).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut named: BTreeMap<String, Vec<Candidate>> = BTreeMap::new();
    for target in targets {
        named.entry(target.requirement_id.0.clone()).or_default().push(target);
    }
    #[derive(Serialize)]
    struct Item {
        requirement: Requirement,
        state: &'static str,
        candidates: Vec<Candidate>,
        note: String,
    }
    #[derive(Serialize, Default)]
    struct Counts {
        ambiguous: usize,
        suggested: usize,
        missing: usize,
        not_applicable: usize,
        resolved: usize,
    }
    let mut counts = Counts::default();
    let mut waiting = Vec::new();
    for row in needed {
        let metadata: Map<String, Value> =
            serde_json::from_str(&row.metadata).map_err(|_| Stop::Forward("notes Python reads its own way"))?;
        let mine = named.remove(&row.requirement.id.0).unwrap_or_default();
        let confirmed = mine.iter().filter(|target| target.confirmed).count();
        let mark = marked_off(&metadata);
        let state = state_of(mark.is_some(), confirmed, mine.len() - confirmed);
        let (order, count) = match state {
            "ambiguous" => (0, &mut counts.ambiguous),
            "suggested" => (1, &mut counts.suggested),
            "missing" => (2, &mut counts.missing),
            "not_applicable" => (3, &mut counts.not_applicable),
            _ => (4, &mut counts.resolved),
        };
        *count += 1;
        if state == "resolved" {
            continue;
        }
        let note = match mark.filter(|_| state == "not_applicable").and_then(|mark| mark.get("note")) {
            None => String::new(),
            Some(Value::String(note)) => note.clone(),
            Some(_) => return Err(Stop::Forward("a note that is no text")),
        };
        let mut candidates: Vec<Candidate> = mine.into_iter().filter(|target| !target.confirmed).collect();
        candidates.sort_by(|a, b| {
            b.confidence
                .unwrap_or(0.0)
                .total_cmp(&a.confidence.unwrap_or(0.0))
                .then_with(|| (&a.article_code, &a.selector_ref).cmp(&(&b.article_code, &b.selector_ref)))
        });
        let requirement = row.requirement;
        let entity = folded(requirement.entity.as_deref().unwrap_or_default())?;
        let attribute = folded(requirement.attribute.as_deref().unwrap_or_default())?;
        let sort = (order, entity, attribute, requirement.id.0.clone());
        waiting.push((sort, Item { requirement, state, candidates, note }));
    }
    waiting.sort_by(|a, b| a.0.cmp(&b.0));
    #[derive(Serialize)]
    struct Queue {
        items: Vec<Item>,
        counts: Counts,
    }
    Reply::json(&Queue { items: waiting.into_iter().map(|(_, item)| item).collect(), counts })
}

/// `ResolutionAction`.
struct Decision {
    action: String,
    targets: Vec<String>,
    note: String,
}

impl Input for Decision {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            action: fields.get("action", one_of(&["confirm", "not_applicable", "reopen"]))?.required()?,
            targets: fields.get("target_ids", list(0, 200, body::id))?.or(Vec::new())?,
            note: fields.get("note", text(0, 500))?.or(String::new())?,
        })
    }
}

#[derive(FromRow)]
struct Held {
    id: String,
    confirmed: bool,
}

const HELD: &str = "SELECT id::text AS id, confirmed_by IS NOT NULL AS confirmed FROM oe_reqspec_target \
     WHERE project_id::text = $1 AND requirement_id::text = $2";

async fn resolve(ctx: Ctx, user: Principal, new: Decision, mut change: Change) -> Result<Written, Stop> {
    let refused = Stop::Forward("Python words this refusal");
    let project = ctx.project()?.to_owned();
    let id = ctx.id("requirement_id")?.to_owned();
    let stored: Option<String> = sqlx::query_scalar(
        "SELECT r.metadata::text FROM oe_requirements_item r JOIN oe_requirements_set s \
         ON s.id = r.requirement_set_id WHERE r.id::text = $1 AND s.project_id::text = $2 FOR UPDATE OF r",
    )
    .bind(&id)
    .bind(&project)
    .fetch_optional(change.db())
    .await?;
    let Some(stored) = stored else { return Err(refused) };
    let before: Map<String, Value> =
        serde_json::from_str(&stored).map_err(|_| Stop::Forward("notes Python reads its own way"))?;
    let held: Vec<Held> = sqlx::query_as(HELD).bind(&project).bind(&id).fetch_all(change.db()).await.map_err(failed)?;
    let mut metadata = before.clone();
    match new.action.as_str() {
        "confirm" => {
            let chosen: Vec<String> = new.targets.iter().map(|target| target.to_ascii_lowercase()).collect();
            if chosen.is_empty() || !chosen.iter().all(|one| held.iter().any(|target| &target.id == one)) {
                return Err(refused);
            }
            for target in held.iter().filter(|target| !target.confirmed) {
                let sql = if chosen.contains(&target.id) {
                    "UPDATE oe_reqspec_target SET confirmed_by = $2, confirmed_at = clock_timestamp(), \
                     updated_at = clock_timestamp() WHERE id::text = $1"
                } else {
                    "DELETE FROM oe_reqspec_target WHERE id::text = $1 AND $2::text IS NOT NULL"
                };
                sqlx::query(sql).bind(&target.id).bind(&user.id).execute(change.db()).await?;
            }
            metadata.remove(MARK);
        }
        "not_applicable" => {
            if held.iter().any(|target| target.confirmed) {
                return Err(refused);
            }
            sqlx::query("DELETE FROM oe_reqspec_target WHERE project_id::text = $1 AND requirement_id::text = $2")
                .bind(&project)
                .bind(&id)
                .execute(change.db())
                .await?;
            let at: String =
                sqlx::query_scalar(concat!("SELECT ", iso!("clock_timestamp()"))).fetch_one(change.db()).await?;
            let mut mark = Map::new();
            mark.insert("state".to_owned(), Value::from("not_applicable"));
            mark.insert("note".to_owned(), Value::from(new.note.as_str()));
            mark.insert("by".to_owned(), Value::from(user.id.as_str()));
            mark.insert("at".to_owned(), Value::from(at));
            metadata.insert(MARK.to_owned(), Value::Object(mark));
        }
        _ => {
            metadata.remove(MARK);
        }
    }
    // Unchanged notes are not written again.
    if metadata != before {
        let written = Value::Object(metadata.clone());
        if !alike(&written) {
            return Err(Stop::Forward("a number Python writes another way"));
        }
        sqlx::query(
            "UPDATE oe_requirements_item SET metadata = $2::json, updated_at = clock_timestamp() WHERE id::text = $1",
        )
        .bind(&id)
        .bind(oe_core::json::dumps(&written))
        .execute(change.db())
        .await?;
    }
    let left: Vec<Held> = sqlx::query_as(HELD).bind(&project).bind(&id).fetch_all(change.db()).await.map_err(failed)?;
    let confirmed = left.iter().filter(|target| target.confirmed).count();
    let state = state_of(marked_off(&metadata).is_some(), confirmed, left.len() - confirmed);
    #[derive(Serialize)]
    struct Settled<'a> {
        requirement_id: &'a str,
        state: &'static str,
    }
    let reply = Reply::json(&Settled { requirement_id: &id, state })?;
    #[derive(Serialize)]
    struct Resolved<'a> {
        project_id: &'a str,
        requirement_id: &'a str,
        action: &'a str,
    }
    let data = serde_json::to_value(Resolved { project_id: &project, requirement_id: &id, action: &new.action })
        .map_err(|_| Stop::Forward("an event that has no JSON"))?;
    let event = Event {
        name: "requirement_spec.requirement.resolved",
        source_module: "requirement_spec",
        object: format!("requirement:{id}"),
        data,
    };
    let row = Activity {
        entity_type: "requirement_spec_resolution",
        entity_id: id.clone(),
        action: match new.action.as_str() {
            "confirm" => "confirm",
            "not_applicable" => "not_applicable",
            _ => "reopen",
        },
        module: Some("requirement_spec"),
        metadata: Map::new(),
    };
    Ok(change.done(reply, History::Rows(vec![row]), Events::Send(vec![event])))
}
