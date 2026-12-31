//! Writing who decides: bodies, their members, the holders of a role and the mandate matrix.
//! Refusals other than "not found" and a duplicate code are Python's to say.

use std::collections::{BTreeMap, BTreeSet, HashSet};

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, Input, Module, Principal, Reply, Rule, State, Stop, Written,
    body::{day, flag, id, list, one_of, stripped, whole},
    governance,
    stored::failed,
    write::{Update, new_id},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};
use time::Date;

use crate::{
    framework::{Context, Framework, context},
    mandates,
    organisation::{Matrix, RolesOut, bodies_out, matrix, organisation_in, roles_in, roles_out, today},
    parties::{assignable, of_project, require_member},
    write::{logged, refuse},
};

const UNSURE: Stop = Stop::Forward("a body that Python judges");
const REFUSED: Stop = Stop::Forward("an organisation that Python refuses");

/// A field that the client may leave out, send as `null`, or send.
type Sent<T> = Option<Option<T>>;

/// `^[a-z0-9][a-z0-9_]*$`
fn code_of(value: &Value) -> Option<String> {
    let text = stripped(0, 64)(value)?;
    let plain = |c: char| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_';
    (!text.is_empty() && !text.starts_with('_') && text.chars().all(plain)).then_some(text)
}

/// A key of a nested record that may be left out or `null`.
fn part<T>(of: &Map<String, Value>, key: &str, read: impl Fn(&Value) -> Option<T>) -> Option<Option<T>> {
    match of.get(key) {
        None | Some(Value::Null) => Some(None),
        Some(value) => read(value).map(Some),
    }
}

/// A nested record with no other keys than these.
fn only<'a>(value: &'a Value, keys: &[&str]) -> Option<&'a Map<String, Value>> {
    value.as_object().filter(|of| of.keys().all(|key| keys.contains(&key.as_str())))
}

/// A key with a default that may not be `null`.
fn given<T>(of: &Map<String, Value>, key: &str, other: T, read: impl Fn(&Value) -> Option<T>) -> Option<T> {
    of.get(key).map_or(Some(other), read)
}

#[derive(Default)]
struct Shaped {
    code: Option<String>,
    body_type: Sent<String>,
    name: Sent<String>,
    chair_role_code: Sent<String>,
    quorum_kind: Sent<String>,
    quorum_min: Sent<i64>,
    decision_level: Sent<i64>,
    meeting_series_ref: Sent<String>,
    terms_container_id: Sent<String>,
}

impl Input for Shaped {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "code",
            "body_type",
            "name",
            "chair_role_code",
            "quorum_kind",
            "quorum_min",
            "decision_level",
            "meeting_series_ref",
            "terms_container_id",
        ])?;
        Ok(Self {
            code: fields.get("code", code_of)?.optional(),
            body_type: fields.get("body_type", stripped(0, 64))?.sent(),
            name: fields.get("name", stripped(0, 255))?.sent(),
            chair_role_code: fields.get("chair_role_code", stripped(0, 64))?.sent(),
            quorum_kind: fields.get("quorum_kind", one_of(&["min_members", "majority", "unanimous"]))?.sent(),
            quorum_min: fields.get("quorum_min", whole(1, 100))?.sent(),
            decision_level: fields.get("decision_level", whole(1, 20))?.sent(),
            meeting_series_ref: fields.get("meeting_series_ref", stripped(0, 64))?.sent(),
            terms_container_id: fields.get("terms_container_id", id)?.sent(),
        })
    }
}

#[derive(FromRow, Clone)]
struct BodyRow {
    code: String,
    body_type: String,
    name: String,
    chair_role_code: Option<String>,
    quorum_kind: String,
    quorum_min: Option<i32>,
    decision_level: i32,
    meeting_series_ref: String,
    terms_container_id: Option<String>,
}

const BODY: &str = "SELECT code, body_type, name, chair_role_code, quorum_kind, quorum_min, decision_level, \
     meeting_series_ref, terms_container_id FROM oe_stakeholders_body WHERE id = $1 AND project_id = $2 FOR UPDATE";

async fn locked_body(ctx: &Ctx, db: &mut PgConnection, row: &str) -> Result<BodyRow, Stop> {
    let found: Option<BodyRow> =
        sqlx::query_as(BODY).bind(row).bind(ctx.project()?).fetch_optional(db).await.map_err(failed)?;
    match found {
        Some(found) => Ok(found),
        None => refuse(ctx, StatusCode::NOT_FOUND, "body_not_found"),
    }
}

fn knows_role(framework: &Framework, code: &str) -> bool {
    framework.roles.iter().any(|role| role.code == code)
}

fn small(value: i64) -> Result<i32, Stop> {
    i32::try_from(value).map_err(|_| UNSURE)
}

/// `_body_fields`: the row with what was sent, and what the history says was written.
async fn shaped(
    ctx: &Ctx,
    db: &mut PgConnection,
    framework: &Framework,
    sent: &Shaped,
    mut row: BodyRow,
) -> Result<(BodyRow, Map<String, Value>), Stop> {
    let mut out = Map::new();
    if let Some(Some(kind)) = &sent.body_type {
        if !framework.body_types.iter().any(|b| &b.code == kind) {
            return Err(REFUSED);
        }
        out.insert("body_type".to_owned(), json!(kind));
        row.body_type.clone_from(kind);
    }
    if let Some(chair) = &sent.chair_role_code {
        let chair = chair.clone().filter(|code| !code.is_empty());
        if chair.as_deref().is_some_and(|code| !knows_role(framework, code)) {
            return Err(REFUSED);
        }
        out.insert("chair_role_code".to_owned(), json!(chair));
        row.chair_role_code = chair;
    }
    if let Some(Some(kind)) = &sent.quorum_kind {
        out.insert("quorum_kind".to_owned(), json!(kind));
        row.quorum_kind.clone_from(kind);
    }
    if let Some(least) = &sent.quorum_min {
        out.insert("quorum_min".to_owned(), json!(least));
        row.quorum_min = (*least).map(small).transpose()?;
    }
    if let Some(container) = &sent.terms_container_id {
        if let Some(container) = container {
            of_project(ctx, db, "SELECT 1 FROM oe_cde_container WHERE id = $1 AND project_id = $2", container).await?;
        }
        out.insert("terms_container_id".to_owned(), json!(container));
        row.terms_container_id.clone_from(container);
    }
    if let Some(Some(name)) = &sent.name {
        out.insert("name".to_owned(), json!(name));
        row.name.clone_from(name);
    }
    if let Some(Some(series)) = &sent.meeting_series_ref {
        out.insert("meeting_series_ref".to_owned(), json!(series));
        row.meeting_series_ref.clone_from(series);
    }
    if let Some(Some(level)) = sent.decision_level {
        out.insert("decision_level".to_owned(), json!(level));
        row.decision_level = small(level)?;
    }
    Ok((row, out))
}

fn quorum_short(row: &BodyRow) -> bool {
    row.quorum_kind == "min_members" && row.quorum_min.unwrap_or(0) == 0
}

/// `_body_view`
async fn body_view(ctx: &Ctx, db: &mut PgConnection, id: &str) -> Result<Reply, Stop> {
    let views = bodies_out(db, ctx.project()?, today_utc()).await?;
    let view = views.into_iter().find(|view| view.id.0 == id).ok_or(UNSURE)?;
    Reply::json(&view)
}

fn today_utc() -> Date {
    time::OffsetDateTime::now_utc().date()
}

const ADD_BODY: &str = "INSERT INTO oe_stakeholders_body \
     (id, created_at, updated_at, project_id, code, body_type, name, chair_role_code, quorum_kind, quorum_min, \
      decision_level, meeting_series_ref, terms_container_id) \
     SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11 FROM clock_timestamp() t \
     ON CONFLICT (project_id, code) DO NOTHING";

async fn create_body(ctx: Ctx, _: Principal, sent: Shaped, mut change: Change) -> Result<Written, Stop> {
    let Context { framework, .. } = context(&ctx).await?;
    let kind = sent.body_type.clone().flatten().ok_or(REFUSED)?;
    let usual = framework.body_types.iter().find(|b| b.code == kind).ok_or(REFUSED)?.default_decision_level;
    let empty = BodyRow {
        code: sent.code.clone().unwrap_or_else(|| kind.clone()),
        body_type: kind,
        name: String::new(),
        chair_role_code: None,
        quorum_kind: "majority".to_owned(),
        quorum_min: None,
        decision_level: usual,
        meeting_series_ref: String::new(),
        terms_container_id: None,
    };
    let (mut row, _) = shaped(&ctx, change.db(), &framework, &sent, empty).await?;
    if row.name.is_empty() {
        row.name.clone_from(&row.code);
    }
    if quorum_short(&row) {
        return Err(REFUSED);
    }
    let made = new_id();
    let added = sqlx::query(ADD_BODY)
        .bind(&made)
        .bind(ctx.project()?)
        .bind(&row.code)
        .bind(&row.body_type)
        .bind(&row.name)
        .bind(&row.chair_role_code)
        .bind(&row.quorum_kind)
        .bind(row.quorum_min)
        .bind(row.decision_level)
        .bind(&row.meeting_series_ref)
        .bind(&row.terms_container_id)
        .execute(change.db())
        .await?;
    if added.rows_affected() == 0 {
        return refuse(&ctx, StatusCode::CONFLICT, "duplicate_code");
    }
    let reply = body_view(&ctx, change.db(), &made).await?.created();
    let mut metadata = Map::new();
    metadata.insert("code".to_owned(), Value::from(row.code));
    let history = logged("stakeholder_body", &made, "created", metadata);
    Ok(change.done(reply, history, Events::Silent("Python publishes nothing for a body")))
}

async fn update_body(ctx: Ctx, _: Principal, sent: Shaped, mut change: Change) -> Result<Written, Stop> {
    let Context { framework, .. } = context(&ctx).await?;
    let id = ctx.id("body_id")?;
    let old = locked_body(&ctx, change.db(), id).await?;
    let (row, out) = shaped(&ctx, change.db(), &framework, &sent, old.clone()).await?;
    if quorum_short(&row) {
        return Err(REFUSED);
    }
    let mut update = Update::new("oe_stakeholders_body");
    update.set("body_type", &old.body_type, row.body_type);
    update.set("name", &old.name, row.name);
    update.set("chair_role_code", &old.chair_role_code, row.chair_role_code);
    update.set("quorum_kind", &old.quorum_kind, row.quorum_kind);
    update.set("quorum_min", &old.quorum_min, row.quorum_min);
    update.set("decision_level", &old.decision_level, row.decision_level);
    update.set("meeting_series_ref", &old.meeting_series_ref, row.meeting_series_ref);
    update.set("terms_container_id", &old.terms_container_id, row.terms_container_id);
    update.run(id, change.db()).await?;
    let reply = body_view(&ctx, change.db(), id).await?;
    let history = logged("stakeholder_body", id, "updated", out);
    Ok(change.done(reply, history, Events::Silent("Python publishes nothing for a body")))
}

/// Serialises the writes that replace a whole list.
async fn pinned(ctx: &Ctx, db: &mut PgConnection) -> Result<(), Stop> {
    sqlx::query("SELECT id FROM oe_stakeholders_settings WHERE project_id = $1 FOR UPDATE")
        .bind(ctx.project()?)
        .fetch_optional(db)
        .await?
        .map(drop)
        .ok_or(UNSURE)
}

/// `_enforce_conflicts`: what Python would refuse is left to it.
async fn enforced(
    ctx: &Ctx,
    db: &mut PgConnection,
    framework: &Framework,
    day: Date,
) -> Result<Vec<mandates::Conflict>, Stop> {
    let all = organisation_in(db, ctx.project()?).await?;
    let found = mandates::conflicts(framework, &all.rows, &all.holders, &all.bodies, day);
    if found.iter().any(|c| c.severity == "error" || !c.acknowledged) {
        return Err(REFUSED);
    }
    Ok(found)
}

struct Member {
    role_code: Option<String>,
    user_id: Option<String>,
    contact_id: Option<String>,
    voting: bool,
    valid_from: Option<Date>,
    valid_to: Option<Date>,
}

fn member(value: &Value) -> Option<Member> {
    let of = only(value, &["role_code", "user_id", "contact_id", "voting", "valid_from", "valid_to"])?;
    Some(Member {
        role_code: part(of, "role_code", stripped(0, 64))?,
        user_id: part(of, "user_id", id)?,
        contact_id: part(of, "contact_id", id)?,
        voting: given(of, "voting", true, flag)?,
        valid_from: part(of, "valid_from", day)?,
        valid_to: part(of, "valid_to", day)?,
    })
}

#[derive(Default)]
struct Members {
    members: Vec<Member>,
}

impl Input for Members {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["members"])?;
        Ok(Self { members: fields.get("members", list(0, 1000, member))?.required()? })
    }
}

fn backwards(from: Option<Date>, to: Option<Date>) -> bool {
    matches!((from, to), (Some(from), Some(to)) if to < from)
}

const ADD_MEMBER: &str = "INSERT INTO oe_stakeholders_body_member \
     (id, created_at, updated_at, project_id, body_id, role_code, user_id, contact_id, voting, valid_from, valid_to) \
     SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9 FROM clock_timestamp() t";

async fn put_members(ctx: Ctx, user: Principal, sent: Members, mut change: Change) -> Result<Written, Stop> {
    let Context { framework, .. } = context(&ctx).await?;
    pinned(&ctx, change.db()).await?;
    let body = ctx.id("body_id")?;
    locked_body(&ctx, change.db(), body).await?;
    let project = ctx.project()?;
    let linked: Vec<String> = sqlx::query_scalar(
        "SELECT contact_id FROM oe_stakeholders_body_member WHERE body_id = $1 AND contact_id IS NOT NULL",
    )
    .bind(body)
    .fetch_all(change.db())
    .await?;
    let custom: HashSet<String> =
        sqlx::query_scalar("SELECT role_code FROM oe_stakeholders_role WHERE project_id = $1")
            .bind(project)
            .fetch_all(change.db())
            .await?
            .into_iter()
            .collect();
    for seat in &sent.members {
        let role = seat.role_code.clone().filter(|code| !code.is_empty());
        let (holder, contact) = (seat.user_id.clone(), seat.contact_id.clone());
        if usize::from(role.is_some()) + usize::from(holder.is_some()) + usize::from(contact.is_some()) != 1 {
            return Err(REFUSED);
        }
        if role.is_some_and(|code| !knows_role(&framework, &code) && !custom.contains(&code)) {
            return Err(REFUSED);
        }
        if let Some(holder) = holder {
            require_member(&ctx, change.db(), &holder).await?;
        }
        if let Some(contact) = contact {
            if !linked.contains(&contact) {
                assignable(&user, change.db(), &contact).await?;
            }
        }
        if backwards(seat.valid_from, seat.valid_to) {
            return Err(REFUSED);
        }
    }
    sqlx::query("DELETE FROM oe_stakeholders_body_member WHERE body_id = $1").bind(body).execute(change.db()).await?;
    for seat in &sent.members {
        sqlx::query(ADD_MEMBER)
            .bind(new_id())
            .bind(project)
            .bind(body)
            .bind(seat.role_code.clone().filter(|code| !code.is_empty()))
            .bind(seat.user_id.clone())
            .bind(seat.contact_id.clone())
            .bind(seat.voting)
            .bind(seat.valid_from)
            .bind(seat.valid_to)
            .execute(change.db())
            .await?;
    }
    enforced(&ctx, change.db(), &framework, today_utc()).await?;
    let reply = body_view(&ctx, change.db(), body).await?;
    let mut metadata = Map::new();
    metadata.insert("count".to_owned(), Value::from(sent.members.len()));
    let history = logged("stakeholder_body", body, "members_set", metadata);
    Ok(change.done(reply, history, Events::Silent("Python publishes nothing for a body")))
}

struct Held {
    roster_member_id: Option<String>,
    holder_contact_id: Option<String>,
    deputy_roster_member_id: Option<String>,
    valid_from: Option<Date>,
    valid_to: Option<Date>,
    conflict_rationale: String,
}

fn holder(value: &Value) -> Option<Held> {
    let of = only(
        value,
        &[
            "roster_member_id",
            "holder_contact_id",
            "deputy_roster_member_id",
            "valid_from",
            "valid_to",
            "conflict_rationale",
        ],
    )?;
    Some(Held {
        roster_member_id: part(of, "roster_member_id", id)?,
        holder_contact_id: part(of, "holder_contact_id", id)?,
        deputy_roster_member_id: part(of, "deputy_roster_member_id", id)?,
        valid_from: part(of, "valid_from", day)?,
        valid_to: part(of, "valid_to", day)?,
        conflict_rationale: given(of, "conflict_rationale", String::new(), stripped(0, 5000))?,
    })
}

#[derive(Default)]
struct Holders {
    holders: Vec<Held>,
    custom_label: String,
}

impl Input for Holders {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["holders", "custom_label"])?;
        let label = fields.get("custom_label", stripped(0, 255))?.sent();
        if label == Some(None) {
            return Err(UNSURE);
        }
        Ok(Self {
            holders: fields.get("holders", list(0, 1000, holder))?.required()?,
            custom_label: label.flatten().unwrap_or_default(),
        })
    }
}

/// `_overlapping`
fn overlapping(holders: &[Held]) -> bool {
    let mut spans: Vec<(Date, Date)> =
        holders.iter().map(|h| (h.valid_from.unwrap_or(Date::MIN), h.valid_to.unwrap_or(Date::MAX))).collect();
    spans.sort_unstable();
    spans.windows(2).any(|pair| pair[1].0 <= pair[0].1)
}

/// The users holding a role on a day, each once, sorted.
async fn holding(db: &mut PgConnection, project: &str, role: &str, day: Date) -> Result<BTreeSet<String>, Stop> {
    Ok(organisation_in(db, project)
        .await?
        .holders
        .into_iter()
        .filter(|h| h.role_code == role && h.holds(day))
        .filter_map(|h| h.user_id.filter(|user| !user.is_empty()))
        .collect())
}

const ADD_HOLDER: &str = "INSERT INTO oe_stakeholders_role \
     (id, created_at, updated_at, project_id, role_code, custom_label, roster_member_id, holder_contact_id, \
      deputy_roster_member_id, valid_from, valid_to, conflict_rationale, created_by) \
     SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11 FROM clock_timestamp() t";

/// Whether the export of this subject is a binding frame document already.
async fn binding(ctx: &Ctx, db: &mut PgConnection, subject: &str) -> Result<Vec<&'static str>, Stop> {
    const BINDING: &str = "SELECT EXISTS (SELECT 1 FROM oe_governance_document d \
         JOIN oe_governance_area a ON a.id = d.area_id WHERE d.project_id = $1 AND a.project_id = $1 \
         AND NOT a.retired AND d.doc_type = $2 AND a.code = $3 AND d.status = 'binding')";
    let model = governance::catalogue(ctx).await?;
    let Some(host) = model.as_ref().and_then(|model| model.host(subject)) else { return Ok(Vec::new()) };
    let found: bool =
        sqlx::query_scalar(BINDING).bind(ctx.project()?).bind(&host.code).bind(&host.area).fetch_one(db).await?;
    Ok(if found { vec!["frame_document_binding"] } else { Vec::new() })
}

#[derive(Serialize)]
struct RolesPut<'a> {
    #[serde(flatten)]
    view: RolesOut<'a>,
    conflicts: Vec<mandates::Conflict>,
    hints: [Value; 0],
    warnings: Vec<&'static str>,
}

/// `^[A-Za-z0-9][A-Za-z0-9_.-]*$`, at most 64.
fn role_path(code: &str) -> bool {
    code.len() <= 64
        && code.starts_with(|c: char| c.is_ascii_alphanumeric())
        && code.chars().all(|c| c.is_ascii_alphanumeric() || "_.-".contains(c))
}

async fn put_role_holders(ctx: Ctx, user: Principal, sent: Holders, mut change: Change) -> Result<Written, Stop> {
    let Context { framework, .. } = context(&ctx).await?;
    pinned(&ctx, change.db()).await?;
    let code = ctx.word("role_code")?;
    if !role_path(code) {
        return Err(UNSURE);
    }
    let project = ctx.project()?;
    let role = framework.roles.iter().find(|role| role.code == code);
    let current = roles_in(change.db(), project).await?;
    let current: Vec<_> = current.iter().filter(|row| row.role_code == code).collect();
    let linked: Vec<String> =
        current.iter().filter_map(|r| r.holder_contact_id.as_ref()).map(|i| i.0.clone()).collect();
    let kept = current.iter().find(|row| !row.custom_label.is_empty()).map(|row| row.custom_label.clone());
    if role.is_none() && sent.custom_label.is_empty() && kept.is_none() {
        return Err(REFUSED);
    }
    let label = if sent.custom_label.is_empty() { kept.unwrap_or_default() } else { sent.custom_label.clone() };
    let day = today_utc();
    let before = holding(change.db(), project, code, day).await?;
    for held in &sent.holders {
        if held.roster_member_id.is_some() == held.holder_contact_id.is_some()
            || backwards(held.valid_from, held.valid_to)
        {
            return Err(REFUSED);
        }
        const ROSTER: &str = "SELECT user_id FROM oe_teams_roster_member WHERE id = $1 AND project_id = $2";
        if let Some(member) = &held.roster_member_id {
            let found: Option<Option<String>> =
                sqlx::query_scalar(ROSTER).bind(member).bind(project).fetch_optional(change.db()).await?;
            if let Some(account) = found.ok_or(REFUSED)? {
                require_member(&ctx, change.db(), &account).await?;
            }
        } else if let Some(contact) = &held.holder_contact_id {
            if !linked.contains(contact) {
                assignable(&user, change.db(), contact).await?;
            }
        }
        if let Some(deputy) = &held.deputy_roster_member_id {
            let found: Option<Option<String>> =
                sqlx::query_scalar(ROSTER).bind(deputy).bind(project).fetch_optional(change.db()).await?;
            found.ok_or(REFUSED)?;
        }
    }
    if role.is_some_and(|role| !role.multi) && overlapping(&sent.holders) {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_stakeholders_role WHERE project_id = $1 AND role_code = $2")
        .bind(project)
        .bind(code)
        .execute(change.db())
        .await?;
    let custom = if role.is_none() { label.as_str() } else { "" };
    for held in &sent.holders {
        sqlx::query(ADD_HOLDER)
            .bind(new_id())
            .bind(project)
            .bind(code)
            .bind(custom)
            .bind(&held.roster_member_id)
            .bind(&held.holder_contact_id)
            .bind(&held.deputy_roster_member_id)
            .bind(held.valid_from)
            .bind(held.valid_to)
            .bind(&held.conflict_rationale)
            .bind(&user.id)
            .execute(change.db())
            .await?;
    }
    let conflicts = enforced(&ctx, change.db(), &framework, day).await?;
    let after = holding(change.db(), project, code, day).await?;
    let removed: Vec<&String> = before.difference(&after).collect();
    if !removed.is_empty() {
        let owns: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_governance_area WHERE project_id = $1 AND owner_user_id = ANY($2))",
        )
        .bind(project)
        .bind(&removed)
        .fetch_one(change.db())
        .await?;
        if owns {
            return Err(Stop::Forward("an area whose owner held the role"));
        }
    }
    let warnings = binding(&ctx, change.db(), "organisation").await?;
    let rows = roles_in(change.db(), project).await?;
    let view = roles_out(&ctx, &framework, rows, day).await?;
    let reply = Reply::json(&RolesPut { view, conflicts, hints: [], warnings })?;
    let mut metadata = Map::new();
    metadata.insert("role_code".to_owned(), json!(code));
    metadata.insert("before".to_owned(), json!(before));
    metadata.insert("after".to_owned(), json!(after));
    let history = logged("stakeholder_role", code, "holders_set", metadata);
    let told = Event {
        name: "stakeholders.role.changed",
        source_module: "stakeholders",
        object: format!("stakeholder_role:{project}:{code}"),
        data: json!({"project_id": project, "role_code": code, "previous_user_ids": before, "user_ids": after}),
    };
    Ok(change.done(reply, history, Events::Send(vec![told])))
}

struct Entry {
    decision_type: String,
    scope: String,
    holder_kind: String,
    holder_code: String,
    letter: String,
    scope_note: String,
}

fn entry(value: &Value) -> Option<Entry> {
    let of = only(value, &["decision_type", "scope", "holder_kind", "holder_code", "letter", "scope_note"])?;
    Some(Entry {
        decision_type: stripped(0, 64)(of.get("decision_type")?)?,
        scope: given(of, "scope", String::new(), stripped(0, 128))?,
        holder_kind: one_of(&["role", "body"])(of.get("holder_kind")?)?,
        holder_code: stripped(0, 64)(of.get("holder_code")?)?,
        letter: one_of(&["P", "D", "A", "C", "I"])(of.get("letter")?)?,
        scope_note: given(of, "scope_note", String::new(), stripped(0, 5000))?,
    })
}

#[derive(Default)]
struct Entries {
    rows: Vec<Entry>,
}

impl Input for Entries {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["rows"])?;
        Ok(Self { rows: fields.get("rows", list(0, 5000, entry))?.required()? })
    }
}

/// `_limit_ref`, with its keys in the order Python holds them.
fn limit_of(framework: &Framework, kind: &str) -> Option<Map<String, Value>> {
    let commitment = framework.decision(kind)?.commitment_type.as_deref().filter(|kind| !kind.is_empty())?;
    let mut out = Map::new();
    out.insert("authority_schedule".to_owned(), json!("pinned"));
    out.insert("commitment_type".to_owned(), json!(commitment));
    Some(out)
}

const ADD_MANDATE: &str = "INSERT INTO oe_stakeholders_mandate \
     (id, created_at, updated_at, project_id, decision_type, scope, holder_kind, holder_code, letter, scope_note, \
      limit_ref) \
     SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::json FROM clock_timestamp() t";

#[derive(Serialize)]
struct MatrixPut<'a> {
    #[serde(flatten)]
    view: Matrix<'a>,
    warnings: Vec<&'static str>,
}

async fn put_mandates(ctx: Ctx, _: Principal, sent: Entries, mut change: Change) -> Result<Written, Stop> {
    let found = context(&ctx).await?;
    let framework = &found.framework;
    pinned(&ctx, change.db()).await?;
    let project = ctx.project()?;
    let mut roles: HashSet<String> = framework.roles.iter().map(|role| role.code.clone()).collect();
    roles.extend(roles_in(change.db(), project).await?.into_iter().map(|row| row.role_code));
    let bodies: HashSet<String> = sqlx::query_scalar("SELECT code FROM oe_stakeholders_body WHERE project_id = $1")
        .bind(project)
        .fetch_all(change.db())
        .await?
        .into_iter()
        .collect();
    let mut seen = HashSet::new();
    let mut deciders: BTreeMap<(&str, &str), usize> = BTreeMap::new();
    for row in &sent.rows {
        let known = if row.holder_kind == "role" { &roles } else { &bodies };
        let key = (&row.decision_type, &row.scope, &row.holder_kind, &row.holder_code);
        if framework.decision(&row.decision_type).is_none() || !known.contains(&row.holder_code) || !seen.insert(key) {
            return Err(REFUSED);
        }
        if row.letter == "D" {
            *deciders.entry((&row.decision_type, &row.scope)).or_default() += 1;
        }
    }
    if deciders.values().any(|count| *count > 1) {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_stakeholders_mandate WHERE project_id = $1").bind(project).execute(change.db()).await?;
    for row in &sent.rows {
        let limit = limit_of(framework, &row.decision_type).map(|limit| Value::Object(limit).to_string());
        sqlx::query(ADD_MANDATE)
            .bind(new_id())
            .bind(project)
            .bind(&row.decision_type)
            .bind(&row.scope)
            .bind(&row.holder_kind)
            .bind(&row.holder_code)
            .bind(&row.letter)
            .bind(&row.scope_note)
            .bind(limit)
            .execute(change.db())
            .await?;
    }
    enforced(&ctx, change.db(), framework, today_utc()).await?;
    let mut view = matrix(change.db(), project, &found, today(&ctx)?).await?;
    for row in &mut view.rows {
        row.limit_ref = limit_of(framework, &row.decision_type);
    }
    let warnings = binding(&ctx, change.db(), "organisation").await?;
    let reply = Reply::json(&MatrixPut { view, warnings })?;
    let mut metadata = Map::new();
    metadata.insert("rows".to_owned(), Value::from(sent.rows.len()));
    let history = logged("stakeholder_mandate", project, "matrix_set", metadata);
    let told = Event {
        name: "stakeholders.mandate.changed",
        source_module: "stakeholders",
        object: format!("stakeholder_mandate:{project}"),
        data: json!({"project_id": project, "rows": sent.rows.len()}),
    };
    Ok(change.done(reply, history, Events::Send(vec![told])))
}

pub fn declare(module: Module) -> Module {
    let organise = Access::Project { permission: Some("organisation.manage"), rule: Rule::Shared };
    let bodies = "/api/v1/stakeholders/projects/{project_id}/organisation/bodies";
    let one = "/api/v1/stakeholders/projects/{project_id}/organisation/bodies/{body_id}";
    let members = "/api/v1/stakeholders/projects/{project_id}/organisation/bodies/{body_id}/members";
    let role = "/api/v1/stakeholders/projects/{project_id}/organisation/roles/{role_code}";
    let mandates = "/api/v1/stakeholders/projects/{project_id}/organisation/mandates";
    module
        .write_body("create_body", Method::POST, bodies, organise, State::On, create_body)
        .write_body("update_body", Method::PATCH, one, organise, State::On, update_body)
        .write_body("put_members", Method::PUT, members, organise, State::On, put_members)
        .write_body("put_role_holders", Method::PUT, role, organise, State::On, put_role_holders)
        .write_body("put_mandates", Method::PUT, mandates, organise, State::On, put_mandates)
}
