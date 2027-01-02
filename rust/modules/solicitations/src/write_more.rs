//! The bid decision, the approval to estimate, a new pursuit, the submission checklist and the
//! extension of a bid bond. Every refusal is worded by Python.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    body::{day, flag, id, list, one_of, stripped, text, whole},
    json, new_id, projects,
    stored::{Stored, alike, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{BOND, BY_BOND, BY_SOLICITATION, Bond, PURSUIT, Solicitation};

const BY_REQUIREMENT: &str = concat!(
    project_of!("oe_solicitation_requirement r JOIN oe_solicitation s ON s.id = r.solicitation_id"),
    "r.id = $1"
);
pub(crate) const STATUSES: &[&str] =
    &["screening", "estimating", "submitted", "awarded", "lost", "no_bid", "cancelled"];
const KINDS: &[&str] = &["form", "certificate", "signature", "bid_security", "site_visit", "addendum_receipt", "other"];
const ITEM_STATUSES: &[&str] = &["open", "ready", "checked", "not_applicable"];
pub(crate) const MISSING: Stop = Stop::Forward("Python words this refusal");

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission, param, project| Access::Filed { permission, param, project };
    let pursuit = |permission| of(permission, "solicitation_id", BY_SOLICITATION);
    let new = Access::NoProject {
        permission: Some("solicitations.create"),
        reason: "a new pursuit is filed under no project",
    };
    module
        .write_body("create_solicitation", Method::POST, "/api/v1/solicitations/", new, State::On, create_solicitation)
        .write(
            "approve_estimating",
            Method::POST,
            "/api/v1/solicitations/{solicitation_id}/approve-estimating/",
            pursuit("solicitations.update"),
            State::On,
            approve_estimating,
        )
        .write_body(
            "set_bid_decision",
            Method::PUT,
            "/api/v1/solicitations/{solicitation_id}/bid-decision/",
            pursuit("solicitations.update"),
            State::On,
            set_bid_decision,
        )
        .write_body(
            "add_requirement",
            Method::POST,
            "/api/v1/solicitations/{solicitation_id}/requirements/",
            pursuit("solicitations.create"),
            State::On,
            add_requirement,
        )
        .write_body(
            "update_requirement",
            Method::PATCH,
            "/api/v1/solicitations/requirements/{requirement_id}/",
            of("solicitations.update", "requirement_id", BY_REQUIREMENT),
            State::On,
            update_requirement,
        )
        .write_body(
            "extend_bond",
            Method::POST,
            "/api/v1/solicitations/bonds/{bond_id}/extend/",
            of("solicitations.update", "bond_id", BY_BOND),
            State::On,
            extend_bond,
        )
        .write_body(
            "link_award",
            Method::POST,
            "/api/v1/solicitations/bonds/{bond_id}/link-award/",
            of("solicitations.update", "bond_id", BY_BOND),
            State::On,
            link_award,
        )
        .write(
            "delete_award",
            Method::DELETE,
            "/api/v1/solicitations/{solicitation_id}/awards/{award_id}/",
            of("solicitations.award", "solicitation_id", BY_SOLICITATION),
            State::On,
            delete_award,
        )
}

pub(crate) fn done(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("Python keeps its own history of a pursuit"),
        Events::Silent("and publishes no event"),
    )
}

/// The name a user is shown by.
pub(crate) async fn user_name(change: &mut Change, user_id: Option<&str>) -> Result<String, Stop> {
    let name: Option<String> =
        sqlx::query_scalar("SELECT COALESCE(NULLIF(full_name, ''), email) FROM oe_users_user WHERE id = $1")
            .bind(user_id)
            .fetch_optional(change.db())
            .await?;
    Ok(name.unwrap_or_default())
}

/// One line of the history of a pursuit.
#[derive(Default)]
pub(crate) struct Event<'a> {
    pub(crate) kind: &'a str,
    pub(crate) subject: &'a str,
    pub(crate) from_value: &'a str,
    pub(crate) to_value: &'a str,
    pub(crate) reason: &'a str,
}

pub(crate) async fn log(
    change: &mut Change,
    solicitation_id: &str,
    user_id: &str,
    event: Event<'_>,
) -> Result<(), Stop> {
    let name = user_name(change, Some(user_id)).await?;
    sqlx::query(
        "INSERT INTO oe_solicitation_event (id, solicitation_id, kind, subject, from_value, to_value, reason, \
         user_id, user_name, before_history, created_at, updated_at) \
         SELECT $1, $2, $3, $4, $5, $6, $7, $8, $9, false, t, t FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(solicitation_id)
    .bind(event.kind)
    .bind(event.subject)
    .bind(event.from_value)
    .bind(event.to_value)
    .bind(event.reason)
    .bind(user_id)
    .bind(name)
    .execute(change.db())
    .await?;
    Ok(())
}

pub(crate) async fn pursuit(change: &mut Change, solicitation_id: &str) -> Result<Solicitation, Stop> {
    let row: Option<Solicitation> =
        sqlx::query_as(PURSUIT).bind(solicitation_id).fetch_optional(change.db()).await.map_err(failed)?;
    row.ok_or(MISSING)
}

/// The same, held until the change is over.
pub(crate) async fn locked(change: &mut Change, solicitation_id: &str) -> Result<Solicitation, Stop> {
    let found: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_solicitation WHERE id = $1 FOR UPDATE")
        .bind(solicitation_id)
        .fetch_optional(change.db())
        .await?;
    found.ok_or(MISSING)?;
    pursuit(change, solicitation_id).await
}

/// A currency as `_currency` keeps it: three letters in capitals, or nothing.
pub(crate) fn currency(value: &Value) -> Option<String> {
    let sent = text(0, 3)(value)?;
    let code = py_strip(&sent).to_ascii_uppercase();
    (sent.is_ascii() && (code.is_empty() || code.len() == 3 && code.bytes().all(|b| b.is_ascii_uppercase())))
        .then_some(code)
}

pub(crate) fn country(value: &Value) -> Option<String> {
    text(0, 2)(value).filter(|sent| sent.is_ascii()).map(|sent| sent.to_ascii_uppercase())
}

/// A percentage up to 100 with at most four places, in a spelling that Python answers as sent.
pub(crate) fn percentage(value: &Value) -> Option<String> {
    let sent = match value {
        Value::String(sent) => sent.clone(),
        Value::Number(number) => number.as_u64()?.to_string(),
        _ => return None,
    };
    let (whole, part) = sent.split_once('.').unwrap_or((&sent, "0"));
    let digits = |text: &str| !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit());
    let plain = digits(whole) && digits(part) && part.len() <= 4 && (whole == "0" || !whole.starts_with('0'));
    let within = whole.parse::<u32>().is_ok_and(|w| w < 100 || w == 100 && part.bytes().all(|b| b == b'0'));
    (plain && within).then_some(sent)
}

pub(crate) fn sources(value: &Value) -> Option<Value> {
    let listed = value.as_array()?;
    listed.iter().all(|item| item.is_object() && alike(item)).then(|| value.clone())
}

/// `SolicitationCreate`.
pub(crate) struct NewPursuit {
    title: String,
    reference: String,
    owner_name: String,
    country: String,
    currency: String,
    status: String,
    bid_due_date: Option<String>,
    bid_validity_until: Option<String>,
    bond_required_pct: Option<String>,
    bond_notice_days: Option<i64>,
    opportunity_id: Option<String>,
    tender_id: Option<String>,
    sources: Value,
    notes: String,
}

impl Input for NewPursuit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let date = |value: &Value| day(value).map(|day| day.to_string());
        Ok(Self {
            title: fields.get("title", text(1, 255))?.required()?,
            reference: fields.get("reference", text(0, 120))?.or(String::new())?,
            owner_name: fields.get("owner_name", text(0, 255))?.or(String::new())?,
            country: fields.get("country", country)?.or(String::new())?,
            currency: fields.get("currency", currency)?.or(String::new())?,
            status: fields.get("status", one_of(STATUSES))?.or("screening".to_owned())?,
            bid_due_date: fields.get("bid_due_date", date)?.optional(),
            bid_validity_until: fields.get("bid_validity_until", date)?.optional(),
            bond_required_pct: fields.get("bond_required_pct", percentage)?.optional(),
            bond_notice_days: fields.get("bond_notice_days", whole(1, 365))?.optional(),
            opportunity_id: fields.get("opportunity_id", id)?.optional(),
            tender_id: fields.get("tender_id", id)?.optional(),
            sources: fields.get("sources", sources)?.or(json!([]))?,
            notes: fields.get("notes", text(0, usize::MAX))?.or(String::new())?,
        })
    }
}

async fn create_solicitation(_: Ctx, user: Principal, new: NewPursuit, mut change: Change) -> Result<Written, Stop> {
    // Both are written as YYYY-MM-DD, which orders as text.
    if matches!((&new.bid_due_date, &new.bid_validity_until), (Some(due), Some(until)) if until < due) {
        return Err(MISSING);
    }
    let solicitation_id = new_id();
    sqlx::query(
        "INSERT INTO oe_solicitation (id, title, reference, owner_name, country, currency, status, bid_due_date, \
         bid_validity_until, bond_required_pct, bond_notice_days, opportunity_id, tender_id, sources, notes, \
         bid_decision, bid_decision_reason, our_result, our_result_reason, created_by, created_at, updated_at) \
         SELECT $1, $2, $3, $4, $5, $6, $7, $8::text::date, $9::text::date, $10::text::numeric, $11::int8::int4, \
         $12, $13, $14::text::json, $15, 'pending', '', 'pending', '', $16, t, t FROM clock_timestamp() t",
    )
    .bind(&solicitation_id)
    .bind(&new.title)
    .bind(&new.reference)
    .bind(&new.owner_name)
    .bind(&new.country)
    .bind(&new.currency)
    .bind(&new.status)
    .bind(&new.bid_due_date)
    .bind(&new.bid_validity_until)
    .bind(&new.bond_required_pct)
    .bind(new.bond_notice_days)
    .bind(&new.opportunity_id)
    .bind(&new.tender_id)
    .bind(json::dumps(&new.sources))
    .bind(&new.notes)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let mut row = pursuit(&mut change, &solicitation_id).await?;
    // Python answers with the number as sent, not as the column holds it.
    row.bond_required_pct = new.bond_required_pct;
    let reply = Reply::json(&row)?.ordered_as(&new.sources)?.created();
    Ok(done(change, reply))
}

async fn approve_estimating(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let solicitation_id = ctx.id("solicitation_id")?.to_owned();
    let row = locked(&mut change, &solicitation_id).await?;
    let first = row.estimating_approved_at.is_none();
    if first {
        let event = Event { kind: "estimating_approved", ..Event::default() };
        log(&mut change, &solicitation_id, &user.id, event).await?;
    }
    sqlx::query(
        "UPDATE oe_solicitation SET \
         estimating_approved_at = CASE WHEN $2 THEN (now() AT TIME ZONE 'UTC')::date ELSE estimating_approved_at END, \
         estimating_approved_by = CASE WHEN $2 THEN $3 ELSE estimating_approved_by END, \
         status = CASE WHEN status = 'screening' THEN 'estimating' ELSE status END, \
         updated_at = clock_timestamp() WHERE id = $1 AND ($2 OR status = 'screening')",
    )
    .bind(&solicitation_id)
    .bind(first)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let row = pursuit(&mut change, &solicitation_id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

/// `BidDecisionSet`.
pub(crate) struct Decision {
    decision: String,
    reason: String,
}

impl Input for Decision {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            decision: fields.get("decision", one_of(&["pending", "bid", "no_bid"]))?.required()?,
            reason: fields.get("reason", text(0, 2000))?.or(String::new())?,
        })
    }
}

async fn set_bid_decision(ctx: Ctx, user: Principal, new: Decision, mut change: Change) -> Result<Written, Stop> {
    let solicitation_id = ctx.id("solicitation_id")?.to_owned();
    let row = locked(&mut change, &solicitation_id).await?;
    let silent = py_strip(&new.reason).is_empty();
    if matches!(row.status.as_str(), "awarded" | "lost" | "cancelled")
        || silent && (new.decision == "no_bid" || row.bid_decision != "pending" && row.bid_decision != new.decision)
    {
        return Err(MISSING);
    }
    if new.decision == row.bid_decision && new.reason == row.bid_decision_reason {
        let reply = Reply::json(&row)?;
        return Ok(done(change, reply));
    }
    // A decision older than the history is written down before it is overwritten.
    let known: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_solicitation_event WHERE solicitation_id = $1 AND kind = 'bid_decision')",
    )
    .bind(&solicitation_id)
    .fetch_one(change.db())
    .await?;
    if !known && row.bid_decision != "pending" {
        let (decided_by, decided_on): (Option<String>, Option<String>) =
            sqlx::query_as("SELECT bid_decided_by, bid_decided_at::text FROM oe_solicitation WHERE id = $1")
                .bind(&solicitation_id)
                .fetch_one(change.db())
                .await?;
        let name = user_name(&mut change, decided_by.as_deref()).await?;
        sqlx::query(
            "INSERT INTO oe_solicitation_event (id, solicitation_id, kind, subject, from_value, to_value, reason, \
             user_id, user_name, before_history, decided_on, created_at, updated_at) \
             SELECT $1, $2, 'bid_decision', '', '', $3, $4, $5, $6, true, $7::text::date, t, t \
             FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(&solicitation_id)
        .bind(&row.bid_decision)
        .bind(&row.bid_decision_reason)
        .bind(decided_by)
        .bind(name)
        .bind(decided_on)
        .execute(change.db())
        .await?;
    }
    let event = Event {
        kind: "bid_decision",
        from_value: &row.bid_decision,
        to_value: &new.decision,
        reason: &new.reason,
        ..Event::default()
    };
    log(&mut change, &solicitation_id, &user.id, event).await?;
    sqlx::query(
        "UPDATE oe_solicitation SET bid_decision = $2, bid_decision_reason = $3, \
         bid_decided_at = CASE WHEN $2 <> 'pending' THEN (now() AT TIME ZONE 'UTC')::date END, \
         bid_decided_by = CASE WHEN $2 <> 'pending' THEN $4 END, \
         status = CASE WHEN $2 = 'no_bid' THEN 'no_bid' \
         WHEN $2 = 'bid' AND status IN ('screening', 'no_bid') THEN 'estimating' ELSE status END, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&solicitation_id)
    .bind(&new.decision)
    .bind(&new.reason)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let row = pursuit(&mut change, &solicitation_id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

/// `RequirementOut`.
#[derive(Serialize, FromRow)]
pub(crate) struct Item {
    title: String,
    kind: String,
    pub(crate) mandatory: bool,
    due_at: Option<String>,
    due_timezone: String,
    responsible: String,
    file_ref: String,
    id: String,
    solicitation_id: String,
    pub(crate) status: String,
    reason: String,
    prepared_by_name: String,
    checked_by_name: String,
    pub(crate) overdue: bool,
    self_checked: bool,
}

/// Overdue as `logic.item_is_overdue`, while the checklist is live. A bid due date has no zone, so
/// it has passed at noon UTC of the day after.
macro_rules! item_rows {
    ($tail:literal) => {
        concat!(
    "SELECT r.title, r.kind, r.mandatory, ",
    oe_core::moment!("r.due_at"),
    " AS due_at, r.due_timezone, r.responsible, r.file_ref, r.id::text AS id, ",
    "r.solicitation_id::text AS solicitation_id, r.status, r.reason, ",
    "COALESCE(NULLIF(p.full_name, ''), p.email, '') AS prepared_by_name, ",
    "COALESCE(NULLIF(c.full_name, ''), c.email, '') AS checked_by_name, ",
    "COALESCE(r.status IN ('open', 'ready') AND CASE WHEN r.due_at IS NOT NULL THEN r.due_at < now() ",
    "ELSE now() >= ((s.bid_due_date + 1) + time '12:00') AT TIME ZONE 'UTC' END ",
    "AND s.status NOT IN ('no_bid', 'awarded', 'lost', 'cancelled') AND s.our_result = 'pending', false) AS overdue, ",
    "COALESCE(r.status = 'checked' AND r.checked_by <> '' AND r.checked_by = r.prepared_by, false) AS self_checked ",
    "FROM oe_solicitation_requirement r JOIN oe_solicitation s ON s.id = r.solicitation_id ",
    "LEFT JOIN oe_users_user p ON p.id::text = r.prepared_by ",
    "LEFT JOIN oe_users_user c ON c.id::text = r.checked_by", $tail)
    };
}
pub(crate) use item_rows;
const ITEM: &str = item_rows!(" WHERE r.id = $1");

async fn item(change: &mut Change, requirement_id: &str) -> Result<Item, Stop> {
    let row: Option<Item> =
        sqlx::query_as(ITEM).bind(requirement_id).fetch_optional(change.db()).await.map_err(failed)?;
    row.ok_or(MISSING)
}

/// An `AwareDatetime` written in UTC. Other offsets are left to Python.
fn utc(value: &Value) -> Option<String> {
    let sent = value.as_str()?;
    let local = sent.strip_suffix('Z').or_else(|| sent.strip_suffix("+00:00"))?;
    let (date, time) = local.split_once('T')?;
    day(&Value::from(date))?;
    let (time, fraction) = time.split_once('.').unwrap_or((time, "0"));
    let digits = |text: &str, most: usize| (1..=most).contains(&text.len()) && text.bytes().all(|b| b.is_ascii_digit());
    let mut parts = time.split(':');
    let mut two = |below: u8| {
        parts.next().filter(|p| p.len() == 2 && digits(p, 2)).and_then(|p| p.parse::<u8>().ok()).filter(|n| *n < below)
    };
    two(24)?;
    two(60)?;
    two(60)?;
    (parts.next().is_none() && digits(fraction, 6)).then(|| sent.to_owned())
}

fn utc_zone(value: &Value) -> Option<String> {
    text(1, 64)(value).filter(|zone| zone == "UTC")
}

/// `RequirementCreate`.
pub(crate) struct NewItem {
    title: String,
    kind: String,
    mandatory: bool,
    due_at: Option<String>,
    due_timezone: String,
    responsible: String,
    file_ref: String,
}

impl Input for NewItem {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            title: fields.get("title", stripped(1, 255))?.required()?,
            kind: fields.get("kind", one_of(KINDS))?.or("other".to_owned())?,
            mandatory: fields.get("mandatory", flag)?.or(true)?,
            due_at: fields.get("due_at", utc)?.optional(),
            due_timezone: fields.get("due_timezone", utc_zone)?.or("UTC".to_owned())?,
            responsible: fields.get("responsible", text(0, 255))?.or(String::new())?,
            file_ref: fields.get("file_ref", text(0, 500))?.or(String::new())?,
        })
    }
}

async fn add_requirement(ctx: Ctx, user: Principal, new: NewItem, mut change: Change) -> Result<Written, Stop> {
    let solicitation_id = ctx.id("solicitation_id")?.to_owned();
    pursuit(&mut change, &solicitation_id).await?;
    let requirement_id = new_id();
    log(
        &mut change,
        &solicitation_id,
        &user.id,
        Event { kind: "requirement_added", subject: &new.title, ..Event::default() },
    )
    .await?;
    sqlx::query(
        "INSERT INTO oe_solicitation_requirement (id, solicitation_id, title, kind, mandatory, due_at, \
         due_timezone, responsible, status, reason, file_ref, created_by, created_at, updated_at) \
         SELECT $1, $2, $3, $4, $5, $6::text::timestamptz, $7, $8, 'open', '', $9, $10, t, t \
         FROM clock_timestamp() t",
    )
    .bind(&requirement_id)
    .bind(&solicitation_id)
    .bind(&new.title)
    .bind(&new.kind)
    .bind(new.mandatory)
    .bind(&new.due_at)
    .bind(&new.due_timezone)
    .bind(&new.responsible)
    .bind(&new.file_ref)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&item(&mut change, &requirement_id).await?)?.created();
    Ok(done(change, reply))
}

/// `RequirementUpdate`. A null for a column that takes none counts as not sent.
pub(crate) struct ItemChange {
    title: Option<String>,
    kind: Option<String>,
    mandatory: Option<bool>,
    due_at: Option<Option<String>>,
    due_timezone: Option<String>,
    responsible: Option<String>,
    status: Option<String>,
    reason: Option<String>,
    file_ref: Option<String>,
}

impl Input for ItemChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            title: fields.get("title", stripped(1, 255))?.optional(),
            kind: fields.get("kind", one_of(KINDS))?.optional(),
            mandatory: fields.get("mandatory", flag)?.optional(),
            due_at: fields.get("due_at", utc)?.sent(),
            due_timezone: fields.get("due_timezone", utc_zone)?.optional(),
            responsible: fields.get("responsible", text(0, 255))?.optional(),
            status: fields.get("status", one_of(ITEM_STATUSES))?.optional(),
            reason: fields.get("reason", text(0, 2000))?.optional(),
            file_ref: fields.get("file_ref", text(0, 500))?.optional(),
        })
    }
}

#[derive(FromRow)]
struct Held {
    solicitation_id: String,
    title: String,
    mandatory: bool,
    status: String,
    reason: String,
    file_ref: String,
    prepared_by: Option<String>,
    checked_by: Option<String>,
    /// `_plain` of the stored time.
    due: String,
    due_moves: bool,
}

/// Python's `astimezone(UTC).isoformat()`.
macro_rules! iso {
    ($value:literal) => {
        concat!(
            "COALESCE(replace(to_char(",
            $value,
            " AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US'), '.000000', '') || '+00:00', '')"
        )
    };
}

async fn update_requirement(ctx: Ctx, user: Principal, new: ItemChange, mut change: Change) -> Result<Written, Stop> {
    let requirement_id = ctx.id("requirement_id")?.to_owned();
    let (due_sent, due_new) = match &new.due_at {
        Some(due) => (true, due.as_deref()),
        None => (false, None),
    };
    let held: Option<Held> = sqlx::query_as(concat!(
        "SELECT solicitation_id::text AS solicitation_id, title, mandatory, status, reason, file_ref, prepared_by, \
         checked_by, ",
        iso!("due_at"),
        " AS due, ($2 AND due_at IS DISTINCT FROM $3::text::timestamptz) AS due_moves \
         FROM oe_solicitation_requirement WHERE id = $1 FOR UPDATE"
    ))
    .bind(&requirement_id)
    .bind(due_sent)
    .bind(due_new)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let held = held.ok_or(MISSING)?;
    // Only what differs from the record counts.
    let file_moves = new.file_ref.as_ref().is_some_and(|sent| *sent != held.file_ref);
    let status = new
        .status
        .clone()
        .filter(|sent| *sent != held.status)
        .or_else(|| (file_moves && held.status == "checked").then(|| "ready".to_owned()));
    let moved = status.is_some();
    let reason = if moved {
        Some(py_strip(new.reason.as_deref().unwrap_or("")).to_owned())
    } else {
        new.reason.clone().filter(|sent| *sent != held.reason)
    };
    let now_status = status.clone().unwrap_or_else(|| held.status.clone());
    if now_status == "not_applicable" && py_strip(reason.as_deref().unwrap_or(&held.reason)).is_empty() {
        return Err(MISSING);
    }
    let (mut prepared_by, mut checked_by) = (held.prepared_by.clone(), held.checked_by.clone());
    if moved {
        let event = Event {
            kind: "requirement_status",
            subject: &held.title,
            from_value: &held.status,
            to_value: &now_status,
            reason: reason.as_deref().unwrap_or(""),
        };
        log(&mut change, &held.solicitation_id, &user.id, event).await?;
        if now_status == "ready" && (held.status != "checked" || prepared_by.is_none()) {
            prepared_by = Some(user.id.clone());
        }
        if now_status == "checked" {
            prepared_by = prepared_by.filter(|by| !by.is_empty()).or_else(|| Some(user.id.clone()));
            checked_by = Some(user.id.clone());
        } else {
            checked_by = None;
        }
        if now_status == "open" || now_status == "not_applicable" {
            prepared_by = None;
        }
    }
    if let Some(mandatory) = new.mandatory.filter(|sent| *sent != held.mandatory) {
        let words = |flag: bool| if flag { "yes" } else { "no" };
        let event = Event {
            kind: "requirement_mandatory",
            subject: &held.title,
            from_value: words(held.mandatory),
            to_value: words(mandatory),
            ..Event::default()
        };
        log(&mut change, &held.solicitation_id, &user.id, event).await?;
    }
    if held.due_moves {
        let to: String = sqlx::query_scalar(concat!("SELECT ", iso!("$1::text::timestamptz")))
            .bind(due_new)
            .fetch_one(change.db())
            .await?;
        let event = Event {
            kind: "requirement_due_at",
            subject: &held.title,
            from_value: &held.due,
            to_value: &to,
            ..Event::default()
        };
        log(&mut change, &held.solicitation_id, &user.id, event).await?;
    }
    sqlx::query(
        "UPDATE oe_solicitation_requirement SET title = COALESCE($2, title), kind = COALESCE($3, kind), \
         mandatory = COALESCE($4, mandatory), due_at = CASE WHEN $5 THEN $6::text::timestamptz ELSE due_at END, \
         due_timezone = COALESCE($7, due_timezone), responsible = COALESCE($8, responsible), status = $9, \
         reason = COALESCE($10, reason), file_ref = COALESCE($11, file_ref), prepared_by = $12, checked_by = $13, \
         updated_at = clock_timestamp() WHERE id = $1 AND (title, kind, mandatory, due_at, due_timezone, \
         responsible, status, reason, file_ref, prepared_by, checked_by) IS DISTINCT FROM (COALESCE($2, title), \
         COALESCE($3, kind), COALESCE($4, mandatory), CASE WHEN $5 THEN $6::text::timestamptz ELSE due_at END, \
         COALESCE($7, due_timezone), COALESCE($8, responsible), $9, COALESCE($10, reason), \
         COALESCE($11, file_ref), $12, $13)",
    )
    .bind(&requirement_id)
    .bind(&new.title)
    .bind(&new.kind)
    .bind(new.mandatory)
    .bind(due_sent)
    .bind(due_new)
    .bind(&new.due_timezone)
    .bind(&new.responsible)
    .bind(&now_status)
    .bind(&reason)
    .bind(&new.file_ref)
    .bind(prepared_by)
    .bind(checked_by)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&item(&mut change, &requirement_id).await?)?;
    Ok(done(change, reply))
}

/// `ExtendBond`.
pub(crate) struct Extension {
    expiry_date: String,
    bid_validity_until: Option<String>,
    note: String,
}

impl Input for Extension {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let date = |value: &Value| day(value).map(|day| day.to_string());
        Ok(Self {
            expiry_date: fields.get("expiry_date", date)?.required()?,
            bid_validity_until: fields.get("bid_validity_until", date)?.optional(),
            note: fields.get("note", text(0, 500))?.or(String::new())?,
        })
    }
}

/// A column that may be empty.
type Text = Option<String>;

async fn extend_bond(ctx: Ctx, user: Principal, new: Extension, mut change: Change) -> Result<Written, Stop> {
    let bond_id = ctx.id("bond_id")?.to_owned();
    let held: Option<(String, Text, Text, String, String)> = sqlx::query_as(
        "SELECT release_status, expiry_date::text, bid_validity_until::text, extensions::text, \
         (now() AT TIME ZONE 'UTC')::date::text FROM oe_pursuit_bond WHERE id = $1 FOR UPDATE",
    )
    .bind(&bond_id)
    .fetch_optional(change.db())
    .await?;
    let (release_status, expiry, validity, extensions, today) = held.ok_or(MISSING)?;
    if release_status == "released_confirmed" || expiry.as_ref().is_some_and(|expiry| new.expiry_date <= *expiry) {
        return Err(MISSING);
    }
    let mut listed = match serde_json::from_str::<Value>(&extensions) {
        Ok(Value::Array(listed)) if listed.iter().all(alike) => listed,
        _ => return Err(Stop::Forward("stored extensions of another shape")),
    };
    let mut entry = Map::new();
    entry.insert("from_expiry".to_owned(), json!(expiry));
    entry.insert("to_expiry".to_owned(), json!(new.expiry_date));
    entry.insert("note".to_owned(), json!(new.note));
    entry.insert("recorded_on".to_owned(), json!(today));
    entry.insert("recorded_by".to_owned(), json!(user_name(&mut change, Some(&user.id)).await?));
    if new.bid_validity_until.is_some() && new.bid_validity_until != validity {
        entry.insert("from_validity".to_owned(), json!(validity));
        entry.insert("to_validity".to_owned(), json!(new.bid_validity_until));
    }
    listed.push(Value::Object(entry));
    let listed = Value::Array(listed);
    sqlx::query(
        "UPDATE oe_pursuit_bond SET extensions = $2::text::json, expiry_date = $3::text::date, \
         bid_validity_until = COALESCE($4::text::date, bid_validity_until), version = version + 1, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&bond_id)
    .bind(json::dumps(&listed))
    .bind(&new.expiry_date)
    .bind(&new.bid_validity_until)
    .execute(change.db())
    .await?;
    let row: Option<Bond> = sqlx::query_as(BOND).bind(&bond_id).fetch_optional(change.db()).await.map_err(failed)?;
    let mut row = row.ok_or(MISSING)?;
    // Python does not read the column again, so the new entry keeps the order it was made in.
    row.extensions = Stored::sent(listed)?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

pub(crate) struct Awarded(Vec<String>);

impl Input for Awarded {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("guarantee_ids", list(1, 20, id))?.required()?))
    }
}

#[derive(FromRow)]
struct Guarantee {
    id: String,
    direction: String,
    project_id: Option<String>,
}

const GUARANTEES: &str = "SELECT id, direction, project_id FROM oe_guarantees_guarantee WHERE id = ANY($1)";

/// A pursuit with an entry in the bid outcome ledger has that entry rewritten, which Python does.
pub(crate) async fn outside_the_ledger(change: &mut Change, solicitation_id: &str) -> Result<(), Stop> {
    let entry: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_win_loss_entry WHERE solicitation_id = $1 FOR UPDATE")
            .bind(solicitation_id)
            .fetch_optional(change.db())
            .await?;
    if entry.is_some() { Err(Stop::Forward("an entry of the bid ledger follows the pursuit")) } else { Ok(()) }
}

async fn link_award(ctx: Ctx, user: Principal, sent: Awarded, mut change: Change) -> Result<Written, Stop> {
    let bond_id = ctx.id("bond_id")?;
    let mut wanted = sent.0;
    wanted.sort();
    wanted.dedup();
    let guarantees: Vec<Guarantee> = sqlx::query_as(GUARANTEES).bind(&wanted).fetch_all(change.db()).await?;
    let mut held: Vec<&str> = guarantees.iter().filter_map(|g| g.project_id.as_deref()).collect();
    held.sort_unstable();
    held.dedup();
    for project in &held {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let bond: Option<(String, String, String)> = sqlx::query_as(
        "SELECT solicitation_id, awarded_guarantee_ids::text, outcome FROM oe_pursuit_bond WHERE id = $1 FOR UPDATE",
    )
    .bind(bond_id)
    .fetch_optional(change.db())
    .await?;
    let (solicitation_id, linked, outcome) = bond.ok_or(MISSING)?;
    if guarantees.len() != wanted.len() {
        return Err(MISSING);
    }
    if guarantees.iter().any(|g| g.direction != "given") {
        return Err(MISSING);
    }
    let solicitation: Option<(Option<String>, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_solicitation WHERE id = $1 FOR UPDATE")
            .bind(&solicitation_id)
            .fetch_optional(change.db())
            .await?;
    let (project, status) = solicitation.ok_or(MISSING)?;
    let current: Option<String> = sqlx::query_scalar("SELECT p.id FROM oe_projects_project p WHERE p.id = $1")
        .bind(&project)
        .fetch_optional(change.db())
        .await?;
    if let Some(current) = &current
        && held.iter().any(|other| other != current)
    {
        return Err(MISSING);
    }
    outside_the_ledger(&mut change, &solicitation_id).await?;
    let linked: Vec<String> =
        serde_json::from_str(&linked).map_err(|_| Stop::Forward("a stored value of another shape"))?;
    let mut all = linked.clone();
    all.extend(guarantees.iter().map(|g| g.id.clone()));
    all.sort();
    all.dedup();
    let mut bond = Update::new("oe_pursuit_bond");
    if all != linked {
        bond.put("awarded_guarantee_ids", json::dumps(&json!(all)), "::text::json");
    }
    bond.set("outcome", &outcome.as_str(), "awarded_us");
    bond.run(bond_id, change.db()).await?;
    let mut pursuit = Update::new("oe_solicitation");
    if let [only] = held[..]
        && project.as_deref() != Some(only)
    {
        pursuit.put("project_id", only.to_owned(), "");
    }
    pursuit.set("status", &status.as_str(), "awarded");
    pursuit.run(&solicitation_id, change.db()).await?;
    let row: Bond = sqlx::query_as(BOND).bind(bond_id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

async fn delete_award(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let solicitation_id = ctx.id("solicitation_id")?;
    let award = ctx.id("award_id")?;
    let filed: Option<String> =
        sqlx::query_scalar("SELECT solicitation_id FROM oe_solicitation_award WHERE id = $1 FOR UPDATE")
            .bind(award)
            .fetch_optional(change.db())
            .await?;
    if filed.as_deref() != Some(solicitation_id) {
        return Err(MISSING);
    }
    outside_the_ledger(&mut change, solicitation_id).await?;
    sqlx::query("DELETE FROM oe_solicitation_award WHERE id = $1").bind(award).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}
