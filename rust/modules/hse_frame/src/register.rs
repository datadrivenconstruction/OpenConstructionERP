//! The writes of register entries and of responsibilities.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::{day, flag, id, list, one_of, text as plain},
    new_id,
    stored::Record,
};
use serde_json::{Value, json};

use crate::{
    ITEMS, ROLES,
    change::{Patch, catalogue, conflict, draft, ensure, has_code, missing, open, refuse, text, unfit},
    frame::audited,
    unlinked,
};

const AUDIENCES: [&str; 5] = ["owner", "designer", "contractor", "coordinator", "operator"];
const OBLIGATIONS: [&str; 2] = ["mandatory", "recommended"];
const ROLE_STATUSES: [&str; 3] = ["proposed", "appointed", "ended"];

fn code(value: &Value) -> Option<String> {
    let text = value.as_str().filter(|text| !text.is_empty() && text.len() <= 64)?;
    let plain = |b: u8| b.is_ascii_lowercase() || b.is_ascii_digit();
    (plain(text.bytes().next()?) && text.bytes().all(|b| plain(b) || b == b'_')).then(|| text.to_owned())
}

fn date(value: &Value) -> Option<String> {
    day(value).map(|day| day.to_string())
}

fn audiences(value: &Value) -> Option<Value> {
    list(0, usize::MAX, one_of(&AUDIENCES))(value).map(Value::from)
}

/// Whether the entry or role may name this user: its owner, a member or an administrator.
const MAY_OPEN: &str = "SELECT EXISTS (SELECT 1 FROM oe_projects_project p JOIN oe_users_user u ON u.id = $2 \
     WHERE p.id = $1 AND (p.owner_id = u.id OR u.role = 'admin' \
        OR EXISTS (SELECT 1 FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                    WHERE t.project_id = p.id AND m.user_id = u.id) \
        OR EXISTS (SELECT 1 FROM oe_legal_entities_member c WHERE c.user_id = u.id \
                    AND c.legal_entity_id = COALESCE(p.legal_entity_id, \
                        (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)))))";

async fn check_user(ctx: &Ctx, change: &mut Change, named: Option<&str>) -> Result<(), Stop> {
    let Some(named) = named else { return Ok(()) };
    let may: bool = sqlx::query_scalar(MAY_OPEN).bind(ctx.project()?).bind(named).fetch_one(change.db()).await?;
    if may { Ok(()) } else { Err(unfit(ctx, "user_not_in_project", None)) }
}

/// The entry as the routes answer it.
async fn entry(ctx: &Ctx, change: &mut Change, id: &str) -> Result<Value, Stop> {
    let row: (String, bool) = sqlx::query_as(sqlx::AssertSqlSafe(format!("{ITEMS}AND i.id = $3")))
        .bind(ctx.project()?)
        .bind(None::<&str>)
        .bind(id)
        .fetch_one(change.db())
        .await?;
    unlinked(row)
}

/// The entry of the path under a lock, of a frame that may be changed.
async fn entry_open(ctx: &Ctx, change: &mut Change) -> Result<Record, Stop> {
    open(ctx, change).await?;
    let row: Option<String> = sqlx::query_scalar(
        "SELECT json_build_object('id', id, 'status', status, 'obligation', obligation, 'source', source, \
         'created_by', created_by, 'version', version, 'title', title, 'description', description, \
         'audience', audience, 'legal_basis', legal_basis, 'responsible_user_id', responsible_user_id, \
         'responsible_party', responsible_party, 'due_date', due_date, 'met_on', met_on, \
         'target_text', target_text, 'evidence_note', evidence_note, 'waive_reason', waive_reason, \
         'waived_by', waived_by, 'in_tender_documents', in_tender_documents)::text \
         FROM oe_hsef_item WHERE project_id = $1 AND id = $2 FOR UPDATE",
    )
    .bind(ctx.project()?)
    .bind(ctx.id("item_id")?)
    .fetch_optional(change.db())
    .await?;
    let row = row.ok_or_else(|| missing(ctx, "item_not_found"))?;
    serde_json::from_str(&row).map_err(|_| Stop::Forward("an entry Rust cannot write"))
}

fn closed(ctx: &Ctx, row: &Record, states: &[&str]) -> Result<(), Stop> {
    let status = text(row, "status");
    if states.contains(&status) { Err(conflict(ctx, "item_closed", Some(status))) } else { Ok(()) }
}

/// Write the entry and answer it.
async fn saved(ctx: &Ctx, patch: Patch, mut change: Change, history: History) -> Result<Written, Stop> {
    let (row, _) = patch.write(true, &mut change).await?;
    let reply = Reply::json(&entry(ctx, &mut change, text(&row, "id")).await?)?;
    Ok(change.done(reply, history, Events::Silent("Python publishes none for an entry")))
}

fn unaudited() -> History {
    History::Silent("Python audits no such change")
}

/// `ItemCreate`
pub(crate) struct NewItem {
    topic: String,
    title: String,
    description: String,
    audience: Value,
    obligation: String,
    legal_basis: String,
    responsible_user: Option<String>,
    responsible_party: String,
    due: Option<String>,
    target: String,
    tender: bool,
}

impl Input for NewItem {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "topic",
            "title",
            "description",
            "audience",
            "obligation",
            "legal_basis",
            "responsible_user_id",
            "responsible_party",
            "due_date",
            "target_text",
            "in_tender_documents",
        ])?;
        Ok(Self {
            topic: fields.get("topic", code)?.required()?,
            title: fields.get("title", plain(1, 500))?.required()?,
            description: fields.get("description", plain(0, 10_000))?.or(String::new())?,
            audience: fields.get("audience", audiences)?.or(json!([]))?,
            obligation: fields.get("obligation", one_of(&OBLIGATIONS))?.or("mandatory".to_owned())?,
            legal_basis: fields.get("legal_basis", plain(0, 255))?.or(String::new())?,
            responsible_user: fields.get("responsible_user_id", id)?.optional(),
            responsible_party: fields.get("responsible_party", plain(0, 255))?.or(String::new())?,
            due: fields.get("due_date", date)?.optional(),
            target: fields.get("target_text", plain(0, 255))?.or(String::new())?,
            tender: fields.get("in_tender_documents", flag)?.or(false)?,
        })
    }
}

pub(crate) async fn create_item(ctx: Ctx, user: Principal, new: NewItem, mut change: Change) -> Result<Written, Stop> {
    let frame = ensure(&ctx, &user, &mut change).await?;
    draft(&ctx, &frame)?;
    let catalogue = catalogue(&ctx, Some(&frame)).await?;
    if !has_code(&catalogue, "topics", &new.topic) {
        return Err(unfit(&ctx, "unknown_topic", Some(&new.topic)));
    }
    check_user(&ctx, &mut change, new.responsible_user.as_deref()).await?;
    let item = new_id();
    sqlx::query(
        "INSERT INTO oe_hsef_item (id, created_at, updated_at, project_id, frame_id, topic, title, description, \
         audience, obligation, legal_basis, status, responsible_user_id, responsible_party, due_date, \
         target_text, evidence_note, waive_reason, in_tender_documents, source, created_by, version) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::json, $8, $9, 'open', $10, $11, $12::date, $13, '', '', \
         $14, 'manual', $15, 1 FROM clock_timestamp() t",
    )
    .bind(&item)
    .bind(ctx.project()?)
    .bind(text(&frame, "id"))
    .bind(&new.topic)
    .bind(&new.title)
    .bind(&new.description)
    .bind(new.audience.to_string())
    .bind(&new.obligation)
    .bind(&new.legal_basis)
    .bind(&new.responsible_user)
    .bind(&new.responsible_party)
    .bind(&new.due)
    .bind(&new.target)
    .bind(new.tender)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&entry(&ctx, &mut change, &item).await?)?.created();
    Ok(change.done(reply, unaudited(), Events::Silent("Python publishes none for an entry")))
}

/// A column that was sent, with its type and its value, null when it was sent as null.
type Sent = Vec<(&'static str, &'static str, Value)>;

fn take<'a>(
    sent: &mut Sent,
    fields: &Fields<'a>,
    name: &'static str,
    cast: &'static str,
    read: impl FnOnce(&'a Value) -> Option<Value>,
) -> Result<(), Stop> {
    if let Some(value) = fields.get(name, read)?.sent() {
        sent.push((name, cast, value.unwrap_or_default()));
    }
    Ok(())
}

fn words(least: usize, most: usize) -> impl Fn(&Value) -> Option<Value> {
    move |value| plain(least, most)(value).map(Value::from)
}

/// `ItemPatch`
pub(crate) struct ItemPatch(Sent);

impl Input for ItemPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "title",
            "description",
            "audience",
            "obligation",
            "legal_basis",
            "responsible_user_id",
            "responsible_party",
            "due_date",
            "target_text",
            "evidence_note",
            "in_tender_documents",
            "status",
        ])?;
        let mut sent = Sent::new();
        take(&mut sent, fields, "title", "", words(1, 500))?;
        take(&mut sent, fields, "description", "", words(0, 10_000))?;
        take(&mut sent, fields, "audience", "::text::json", audiences)?;
        take(&mut sent, fields, "obligation", "", |v| one_of(&OBLIGATIONS)(v).map(Value::from))?;
        take(&mut sent, fields, "legal_basis", "", words(0, 255))?;
        take(&mut sent, fields, "responsible_user_id", "", |v| id(v).map(Value::from))?;
        take(&mut sent, fields, "responsible_party", "", words(0, 255))?;
        take(&mut sent, fields, "due_date", "::date", |v| date(v).map(Value::from))?;
        take(&mut sent, fields, "target_text", "", words(0, 255))?;
        take(&mut sent, fields, "evidence_note", "", words(0, 10_000))?;
        take(&mut sent, fields, "in_tender_documents", "::boolean", |v| flag(v).map(Value::from))?;
        take(&mut sent, fields, "status", "", |v| one_of(&["open", "in_progress"])(v).map(Value::from))?;
        Ok(Self(sent))
    }
}

pub(crate) async fn patch_item(ctx: Ctx, _: Principal, new: ItemPatch, mut change: Change) -> Result<Written, Stop> {
    let row = entry_open(&ctx, &mut change).await?;
    if let Some((.., named)) = new.0.iter().find(|(name, ..)| *name == "responsible_user_id") {
        check_user(&ctx, &mut change, named.as_str()).await?;
    }
    if new.0.iter().any(|(name, ..)| *name == "status") {
        closed(&ctx, &row, &["met", "waived", "not_applicable"])?;
    }
    let mut patch = Patch::of("oe_hsef_item", row);
    for (name, cast, value) in new.0 {
        if !value.is_null() || matches!(name, "responsible_user_id" | "due_date") {
            patch.set(name, cast, value);
        }
    }
    saved(&ctx, patch, change, unaudited()).await
}

/// `ItemMeet`
pub(crate) struct Meet {
    on: Option<String>,
    note: String,
}

impl Input for Meet {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["met_on", "evidence_note"])?;
        Ok(Self {
            on: fields.get("met_on", date)?.optional(),
            note: fields.get("evidence_note", plain(0, 10_000))?.or(String::new())?,
        })
    }
}

pub(crate) async fn meet(ctx: Ctx, _: Principal, new: Meet, mut change: Change) -> Result<Written, Stop> {
    let row = entry_open(&ctx, &mut change).await?;
    closed(&ctx, &row, &["waived", "not_applicable"])?;
    let today: String =
        sqlx::query_scalar("SELECT ((now() AT TIME ZONE 'utc')::date)::text").fetch_one(change.db()).await?;
    let on = new.on.unwrap_or_else(|| today.clone());
    // Both are written as `YYYY-MM-DD`, which sorts as the days do.
    if on > today {
        return Err(unfit(&ctx, "date_in_future", None));
    }
    let mut patch = Patch::of("oe_hsef_item", row);
    patch.set("status", "", "met".into());
    patch.set("met_on", "::date", on.into());
    if !new.note.is_empty() {
        patch.set("evidence_note", "", new.note.into());
    }
    saved(&ctx, patch, change, unaudited()).await
}

/// `ItemWaive`
pub(crate) struct Waive {
    reason: String,
    not_applicable: bool,
}

impl Input for Waive {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["reason", "not_applicable"])?;
        Ok(Self {
            reason: fields.get("reason", plain(3, 10_000))?.required()?,
            not_applicable: fields.get("not_applicable", flag)?.or(false)?,
        })
    }
}

pub(crate) async fn waive(ctx: Ctx, user: Principal, new: Waive, mut change: Change) -> Result<Written, Stop> {
    let row = entry_open(&ctx, &mut change).await?;
    closed(&ctx, &row, &["met"])?;
    if text(&row, "created_by") == user.id
        && text(&row, "obligation") == "mandatory"
        && text(&row, "source") != "template"
    {
        return Err(refuse(&ctx, StatusCode::FORBIDDEN, "waiver_by_author", None, Vec::new()));
    }
    let status = if new.not_applicable { "not_applicable" } else { "waived" };
    let history = audited(&ctx, "hse_frame.item", text(&row, "id"), status, json!({"reason": new.reason}))?;
    let mut patch = Patch::of("oe_hsef_item", row);
    patch.set("status", "", status.into());
    patch.set("waive_reason", "", new.reason.into());
    patch.set("waived_by", "", user.id.into());
    saved(&ctx, patch, change, history).await
}

pub(crate) async fn reopen(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = entry_open(&ctx, &mut change).await?;
    let mut patch = Patch::of("oe_hsef_item", row);
    patch.set("status", "", "open".into());
    patch.set("met_on", "::date", Value::Null);
    patch.set("waive_reason", "", "".into());
    patch.set("waived_by", "", Value::Null);
    saved(&ctx, patch, change, unaudited()).await
}

/// A row is gone and nothing is said about it.
fn removed(change: Change) -> Written {
    change.done(Reply::nothing(), unaudited(), Events::Silent("Python publishes none for a removal"))
}

pub(crate) async fn delete_item(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = entry_open(&ctx, &mut change).await?;
    if text(&row, "source") == "template" {
        return Err(conflict(&ctx, "template_item_not_deletable", None));
    }
    sqlx::query("DELETE FROM oe_hsef_item WHERE id = $1").bind(text(&row, "id")).execute(change.db()).await?;
    Ok(removed(change))
}

fn check_dates(ctx: &Ctx, status: &str, appointed: Option<&str>, ends: Option<&str>, named: bool) -> Result<(), Stop> {
    if appointed.zip(ends).is_some_and(|(appointed, ends)| ends < appointed) {
        return Err(unfit(ctx, "role_dates_inverted", None));
    }
    if status == "appointed" && appointed.is_none() {
        return Err(unfit(ctx, "appointed_without_date", None));
    }
    if matches!(status, "appointed" | "ended") && !named {
        return Err(unfit(ctx, "role_without_person", None));
    }
    Ok(())
}

/// The responsibility as the routes answer it.
async fn role(ctx: &Ctx, change: &mut Change, id: &str) -> Result<Value, Stop> {
    let row: String = sqlx::query_scalar(sqlx::AssertSqlSafe(format!("{ROLES}AND r.id = $3")))
        .bind(ctx.project()?)
        .bind(None::<&str>)
        .bind(id)
        .fetch_one(change.db())
        .await?;
    serde_json::from_str(&row).map_err(|_| Stop::Forward("a role Rust cannot write"))
}

/// The responsibility of the path under a lock, of a frame that may be changed.
async fn role_open(ctx: &Ctx, change: &mut Change) -> Result<Record, Stop> {
    open(ctx, change).await?;
    let row: Option<String> =
        sqlx::query_scalar("SELECT to_jsonb(r)::text FROM oe_hsef_role r WHERE project_id = $1 AND id = $2 FOR UPDATE")
            .bind(ctx.project()?)
            .bind(ctx.id("role_id")?)
            .fetch_optional(change.db())
            .await?;
    let row = row.ok_or_else(|| missing(ctx, "role_not_found"))?;
    serde_json::from_str(&row).map_err(|_| Stop::Forward("a role Rust cannot write"))
}

/// `RoleCreate`
pub(crate) struct NewRole {
    code: String,
    user: Option<String>,
    contact: Option<String>,
    name: String,
    organisation: String,
    status: String,
    appointed: Option<String>,
    ends: Option<String>,
    qualification: String,
    valid_until: Option<String>,
    document: Option<String>,
    note: String,
}

const ROLE_FIELDS: [&str; 11] = [
    "person_user_id",
    "contact_id",
    "person_name",
    "organisation",
    "status",
    "appointed_on",
    "ends_on",
    "qualification",
    "qualification_valid_until",
    "appointment_document_id",
    "note",
];

impl Input for NewRole {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let names: Vec<&str> = ["role_code"].into_iter().chain(ROLE_FIELDS).collect();
        fields.only_known(&names)?;
        Ok(Self {
            code: fields.get("role_code", code)?.required()?,
            user: fields.get("person_user_id", id)?.optional(),
            contact: fields.get("contact_id", id)?.optional(),
            name: fields.get("person_name", plain(0, 255))?.or(String::new())?,
            organisation: fields.get("organisation", plain(0, 255))?.or(String::new())?,
            status: fields.get("status", one_of(&ROLE_STATUSES))?.or("proposed".to_owned())?,
            appointed: fields.get("appointed_on", date)?.optional(),
            ends: fields.get("ends_on", date)?.optional(),
            qualification: fields.get("qualification", plain(0, 255))?.or(String::new())?,
            valid_until: fields.get("qualification_valid_until", date)?.optional(),
            document: fields.get("appointment_document_id", id)?.optional(),
            note: fields.get("note", plain(0, 10_000))?.or(String::new())?,
        })
    }
}

pub(crate) async fn create_role(ctx: Ctx, user: Principal, new: NewRole, mut change: Change) -> Result<Written, Stop> {
    let frame = ensure(&ctx, &user, &mut change).await?;
    draft(&ctx, &frame)?;
    let catalogue = catalogue(&ctx, Some(&frame)).await?;
    if !has_code(&catalogue, "role_kinds", &new.code) {
        return Err(unfit(&ctx, "unknown_role", Some(&new.code)));
    }
    check_user(&ctx, &mut change, new.user.as_deref()).await?;
    let named = !new.name.trim().is_empty() || new.user.is_some();
    check_dates(&ctx, &new.status, new.appointed.as_deref(), new.ends.as_deref(), named)?;
    let ident = new_id();
    sqlx::query(
        "INSERT INTO oe_hsef_role (id, created_at, updated_at, project_id, frame_id, role_code, person_user_id, \
         contact_id, person_name, organisation, status, appointed_on, ends_on, qualification, \
         qualification_valid_until, appointment_document_id, note, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10::date, $11::date, $12, $13::date, $14, $15, $16 \
         FROM clock_timestamp() t",
    )
    .bind(&ident)
    .bind(ctx.project()?)
    .bind(text(&frame, "id"))
    .bind(&new.code)
    .bind(&new.user)
    .bind(&new.contact)
    .bind(&new.name)
    .bind(&new.organisation)
    .bind(&new.status)
    .bind(&new.appointed)
    .bind(&new.ends)
    .bind(&new.qualification)
    .bind(&new.valid_until)
    .bind(&new.document)
    .bind(&new.note)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&role(&ctx, &mut change, &ident).await?)?.created();
    Ok(change.done(reply, unaudited(), Events::Silent("Python publishes none for a role")))
}

/// `RolePatch`
pub(crate) struct RolePatch(Sent);

impl Input for RolePatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&ROLE_FIELDS)?;
        let mut sent = Sent::new();
        for name in ["person_user_id", "contact_id", "appointment_document_id"] {
            take(&mut sent, fields, name, "", |v| id(v).map(Value::from))?;
        }
        for name in ["appointed_on", "ends_on", "qualification_valid_until"] {
            take(&mut sent, fields, name, "::date", |v| date(v).map(Value::from))?;
        }
        for (name, most) in [("person_name", 255), ("organisation", 255), ("qualification", 255), ("note", 10_000)] {
            take(&mut sent, fields, name, "", words(0, most))?;
        }
        take(&mut sent, fields, "status", "", |v| one_of(&ROLE_STATUSES)(v).map(Value::from))?;
        Ok(Self(sent))
    }
}

pub(crate) async fn patch_role(ctx: Ctx, _: Principal, new: RolePatch, mut change: Change) -> Result<Written, Stop> {
    let row = role_open(&ctx, &mut change).await?;
    let mut merged = row.clone();
    for (name, _, value) in &new.0 {
        if *name == "person_user_id" {
            check_user(&ctx, &mut change, value.as_str()).await?;
        }
        merged.insert((*name).to_owned(), value.clone());
    }
    // A status sent as null is judged as one that is neither appointed nor ended.
    let named = !text(&merged, "person_name").trim().is_empty() || !text(&merged, "person_user_id").is_empty();
    let on = |name: &str| merged.get(name).and_then(Value::as_str);
    check_dates(&ctx, text(&merged, "status"), on("appointed_on"), on("ends_on"), named)?;
    let ident = text(&row, "id").to_owned();
    let mut patch = Patch::of("oe_hsef_role", row);
    for (name, cast, value) in new.0 {
        let kept = matches!(name, "person_name" | "organisation" | "status" | "qualification" | "note");
        if !value.is_null() || !kept {
            patch.set(name, cast, value);
        }
    }
    patch.write(false, &mut change).await?;
    let reply = Reply::json(&role(&ctx, &mut change, &ident).await?)?;
    Ok(change.done(reply, unaudited(), Events::Silent("Python publishes none for a role")))
}

pub(crate) async fn delete_role(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = role_open(&ctx, &mut change).await?;
    sqlx::query("DELETE FROM oe_hsef_role WHERE id = $1").bind(text(&row, "id")).execute(change.db()).await?;
    Ok(removed(change))
}
