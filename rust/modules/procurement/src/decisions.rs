//! Submitting, withdrawing, cancelling, approving and rejecting a requisition, and what another
//! purchasing system reports of its orders.

use std::collections::{BTreeSet, HashMap};

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Entry, Event, Events, Fail, Fields, Found, History, Input, Module, Principal,
    Refusal, Rule, RuleSet, State, Stop, Update, Written,
    body::{self, id, stripped},
    json::dumps,
    new_id,
    num::{Num, Plain},
    projects,
    text::{day, py_strip},
};
use serde_json::{Map, Value, json};
use sqlx::PgConnection;
use time::Date;

use crate::requests::{
    BASE_CHAIN, BY_VALUE, Line, Loaded, ROUND, Request, Vendors, answer, day_of, load, quantity, role, role_of,
    unit_key, unknown, vendors,
};

type Meta = Map<String, Value>;

const ODD_BANDS: Stop = Stop::Forward("value bands Python may refuse");

/// The requisition of the path, locked, for who may open its project.
async fn opened(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Loaded, Stop> {
    let id = ctx.id("requisition_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_procurement_requisition WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    projects::check(&ctx.pool, &project.ok_or_else(|| unknown(id))?, user, Rule::Shared).await?;
    load(change.db(), id).await
}

pub(crate) fn conflict(detail: impl Into<Value>) -> Stop {
    Refusal::new(StatusCode::CONFLICT, detail).into()
}

/// The request changes nothing, and the requisition is answered as it is.
async fn unchanged(mut change: Change, loaded: &Loaded, user: &Principal) -> Result<Written, Stop> {
    let reply = answer(change.db(), loaded, user).await?;
    let silent = "Python answers a repeated decision without a trace";
    Ok(change.done(reply, History::Silent(silent), Events::Silent(silent)))
}

/// The moment as `datetime.isoformat` writes it in UTC.
pub(crate) async fn moment(db: &mut PgConnection) -> Result<String, Stop> {
    const NOW: &str = "SELECT replace(to_char(clock_timestamp() AT TIME ZONE 'UTC', \
                       'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), '.000000+', '+')";
    Ok(sqlx::query_scalar(NOW).fetch_one(db).await?)
}

/// `note_change`: one more entry in the history, one more version, one row in the feed of changes.
/// `extras` holds what is not null. Every other column that changes is in `update` already.
pub(crate) async fn note(
    db: &mut PgConnection,
    request: &Request,
    mut meta: Meta,
    mut update: Update,
    (action, status, actor): (&str, &str, Option<&str>),
    extras: Meta,
) -> Result<(), Stop> {
    let mut history = match meta.get("history") {
        None | Some(Value::Null) => Vec::new(),
        Some(Value::Array(entries)) => entries.clone(),
        Some(_) => return Err(Stop::Forward("a history of another shape")),
    };
    let mut entry = Meta::new();
    entry.insert("at".into(), moment(db).await?.into());
    entry.insert("action".into(), action.into());
    entry.insert("actor".into(), actor.into());
    entry.extend(extras.clone());
    history.push(Value::Object(entry));
    meta.insert("history".into(), Value::Array(history));
    let version = request.row_version.unwrap_or(0) + 1;
    update.put("metadata", dumps(&Value::Object(meta)), "::text::json");
    update.put("row_version", version, "");
    update.run(&request.id.0, db).await?;
    sqlx::query(
        "INSERT INTO oe_procurement_req_change (id, created_at, updated_at, project_id, requisition_id, req_number, \
         event, status, row_version, actor_id, payload) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::json FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(&request.project_id.0)
    .bind(&request.id.0)
    .bind(&request.req_number)
    .bind(action)
    .bind(status)
    .bind(version)
    .bind(actor)
    .bind(dumps(&Value::Object(extras)))
    .execute(db)
    .await?;
    Ok(())
}

pub(crate) fn event(name: &'static str, request: &Request, data: Value) -> Event {
    Event { name, source_module: "oe_procurement", object: format!("requisition:{}", request.id.0), data }
}

/// The requisition after the change.
async fn answered(
    mut change: Change,
    id: &str,
    user: &Principal,
    history: History,
    sent: Event,
) -> Result<Written, Stop> {
    let loaded = load(change.db(), id).await?;
    let reply = answer(change.db(), &loaded, user).await?;
    Ok(change.done(reply, history, Events::Send(vec![sent])))
}

struct Step {
    to: &'static str,
    action: &'static str,
    event: &'static str,
    reason: Option<String>,
}

fn allowed(from: &str) -> &'static [&'static str] {
    match from {
        "draft" => &["cancelled", "submitted"],
        "submitted" => &["approved", "cancelled", "draft", "rejected"],
        "approved" => &["cancelled", "ordered"],
        "ordered" => &["approved", "cancelled", "received"],
        "received" => &["consumed"],
        "rejected" => &["draft"],
        _ => &[],
    }
}

/// `_mr_assert_transition` for a change to another status.
fn assert_may(from: &str, to: &str) -> Result<(), Stop> {
    let next = allowed(from);
    if next.contains(&to) {
        return Ok(());
    }
    let words = if next.is_empty() {
        "none (terminal state)".to_owned()
    } else {
        format!("[{}]", next.iter().map(|name| format!("'{name}'")).collect::<Vec<_>>().join(", "))
    };
    Err(conflict(format!("Invalid requisition transition: '{from}' \u{2192} '{to}'. Allowed: {words}.")))
}

/// `_transition` to another status, with what the caller changes in the same step.
async fn transition(
    mut change: Change,
    user: &Principal,
    (request, meta, mut update): (&Request, Meta, Update),
    step: Step,
    history: History,
) -> Result<Written, Stop> {
    assert_may(&request.status, step.to)?;
    update.put("status", step.to, "");
    let mut extras = Meta::new();
    extras.insert("previous".into(), request.status.as_str().into());
    extras.insert("status".into(), step.to.into());
    extras.extend(step.reason.map(|reason| ("reason".to_owned(), reason.into())));
    note(change.db(), request, meta, update, (step.action, step.to, Some(&user.id)), extras).await?;
    let data = json!({
        "requisition_id": request.id.0,
        "req_number": request.req_number,
        "project_id": request.project_id.0,
        "status": step.to,
        "previous_status": request.status,
        "actor_id": user.id,
    });
    answered(change, &request.id.0, user, history, event(step.event, request, data)).await
}

pub(crate) fn fresh() -> Update {
    Update::new("oe_procurement_requisition")
}

/// `log_activity` for a decision. The other steps are in the history of the requisition only.
fn decided(request: &Request, to: &str, reason: Option<&str>, more: Value) -> History {
    let mut metadata = Meta::from_iter([("req_number".to_owned(), json!(request.req_number))]);
    if let Value::Object(more) = more {
        metadata.extend(more);
    }
    let row = Activity {
        entity_type: "material_requisition",
        entity_id: request.id.0.clone(),
        action: "status_changed",
        module: None,
        metadata,
    };
    History::Full(Box::new(Entry {
        from: Some("submitted".to_owned()),
        to: Some(to.to_owned()),
        reason: reason.map(str::to_owned),
        ..Entry::of(row)
    }))
}

/// One threshold of the approval by value.
struct Band {
    start: Num,
    approvers: Vec<String>,
}

struct Bands {
    currency: String,
    bands: Vec<Band>,
}

/// The value bands of the project. What `parse_bands` refuses is left to Python.
fn read_bands(stored: &Value) -> Result<Option<Bands>, Stop> {
    let Some(stored) = stored.as_object() else { return Ok(None) };
    let list = match stored.get("bands") {
        None | Some(Value::Null) => return Ok(None),
        Some(Value::Array(list)) if list.is_empty() => return Ok(None),
        Some(Value::Array(list)) if list.len() <= 6 => list,
        Some(_) => return Err(ODD_BANDS),
    };
    let texts = |value: Option<&Value>| match value {
        None | Some(Value::Null) => Ok(Vec::new()),
        Some(Value::Array(items)) => {
            items.iter().map(|item| item.as_str().map(str::to_owned)).collect::<Option<Vec<_>>>().ok_or(ODD_BANDS)
        }
        Some(_) => Err(ODD_BANDS),
    };
    let mut bands: Vec<Band> = Vec::with_capacity(list.len());
    let mut seen = BTreeSet::new();
    for entry in list {
        let start = match entry.get("from_amount") {
            Some(Value::String(text)) => Num::read(text)?,
            Some(Value::Number(number)) if number.is_i64() => Num::read(&number.to_string())?,
            _ => None,
        };
        let start = start.filter(|start| start.is_positive()).ok_or(ODD_BANDS)?;
        let mut approvers = texts(entry.get("approvers"))?;
        for name in texts(entry.get("roles"))? {
            let name = py_strip(&name).to_lowercase();
            if name.is_empty() {
                return Err(ODD_BANDS);
            }
            approvers.push(format!("role:{name}"));
        }
        let rises = bands.last().map_or(Ok(true), |last| start.compare(last.start).map(std::cmp::Ordering::is_gt))?;
        if !(1..=5).contains(&approvers.len()) || !rises || !approvers.iter().all(|name| seen.insert(name.clone())) {
            return Err(ODD_BANDS);
        }
        bands.push(Band { start, approvers });
    }
    let currency = match stored.get("currency") {
        None | Some(Value::Null) => String::new(),
        Some(Value::String(code)) => code.to_uppercase(),
        Some(_) => return Err(ODD_BANDS),
    };
    Ok(Some(Bands { currency, bands }))
}

/// `banded_chain`: the approvers with those the value brings, and what the metadata keep of it.
fn routed(base: &[String], bands: &Bands, value: Num, excluded: &[&str]) -> Result<(Vec<String>, Value), Stop> {
    let mut chain = base.to_vec();
    let (mut added, mut applied) = (Meta::new(), Vec::new());
    for band in &bands.bands {
        if value.compare(band.start)?.is_lt() {
            continue;
        }
        let start = Plain(band.start).to_string();
        applied.push(start.clone());
        let mut eligible = band
            .approvers
            .iter()
            .filter(|name| role_of(name).is_some() || !excluded.contains(&name.as_str()))
            .peekable();
        if eligible.peek().is_none() {
            return Err(Stop::Forward("a value band without an approver, which Python words"));
        }
        for approver in eligible {
            if !chain.contains(approver) {
                chain.push(approver.clone());
                added.insert(approver.clone(), start.clone().into());
            }
        }
    }
    let kept = json!({
        "value": Plain(value).to_string(), "currency": bands.currency, "bands_applied": applied, "added": added,
    });
    Ok((chain, kept))
}

/// What the rules look at when a requisition is submitted or approved.
struct Checked {
    loaded: Loaded,
    vendors: Vendors,
    bands: Option<Bands>,
    today: Date,
}

/// Only whether a rule fails counts: Python words the findings.
pub(crate) fn unless(passes: bool) -> Found {
    Ok(if passes { Vec::new() } else { vec![Fail::new("fail", "")] })
}

fn all(lines: &Checked, passes: impl Fn(&Line) -> Result<bool, Stop>) -> Found {
    for line in &lines.loaded.lines {
        if !passes(line)? {
            return unless(false);
        }
    }
    unless(true)
}

fn not_past(date: Option<&str>, today: Date) -> bool {
    date.filter(|date| !date.is_empty()).is_none_or(|date| day(day_of(date)).is_some_and(|date| date >= today))
}

fn currency(line: &Line) -> String {
    py_strip(&line.item.currency_code).to_uppercase()
}

fn one_currency(checked: &Checked) -> Found {
    let mut currencies: BTreeSet<String> = checked.loaded.lines.iter().map(currency).collect();
    currencies.remove("");
    unless(currencies.len() <= 1)
}

fn band_currency(checked: &Checked) -> Found {
    let Some(bands) = &checked.bands else { return unless(true) };
    let wanted = py_strip(&bands.currency);
    all(checked, |line| {
        let own = currency(line);
        Ok(own.is_empty() || wanted.is_empty() || own == wanted || line.item.extended_cost.0.is_zero())
    })
}

fn units_agree(checked: &Checked) -> Found {
    all(checked, |line| {
        let own = unit_key(line.item.unit.as_deref());
        Ok(line.sources.iter().all(|source| unit_key(source.unit.as_deref()) == own))
    })
}

fn sources_add_up(checked: &Checked) -> Found {
    all(checked, |line| {
        let mut sum = Num::ZERO;
        for source in &line.sources {
            sum = sum.plus(quantity(&source.quantity)?)?;
        }
        Ok(line.sources.is_empty() || sum.compare(line.requested)?.is_eq())
    })
}

fn supplier_known(checked: &Checked) -> Found {
    unless(checked.loaded.request.vendor_id.as_ref().is_none_or(|id| checked.vendors.contains_key(&id.0)))
}

fn supplier_active(checked: &Checked) -> Found {
    let vendor = checked.loaded.request.vendor_id.as_ref().and_then(|id| checked.vendors.get(&id.0));
    unless(vendor.is_none_or(|(_, status)| py_strip(status).to_lowercase() == "active"))
}

fn suggestions_known(checked: &Checked) -> Found {
    all(checked, |line| Ok(line.item.suggested_vendor_id.as_ref().is_none_or(|id| checked.vendors.contains_key(&id.0))))
}

fn not_own_approver(checked: &Checked) -> Found {
    let requester = checked.loaded.request.requester_id.as_deref().filter(|person| !person.is_empty());
    let chain = checked.loaded.request.chain()?;
    unless(requester.is_none_or(|person| !chain.iter().any(|name| name == person)))
}

/// The rules that refuse. Those that only warn are not asked on this way.
static RULES: RuleSet<Checked> = RuleSet {
    name: "procurement_requisition",
    checks: &[
        ("procurement.requisition_quantity_positive", |checked| all(checked, |line| Ok(line.requested.is_positive()))),
        ("procurement.requisition_source_unit", units_agree),
        ("procurement.requisition_needed_by_not_past", |checked| {
            unless(not_past(checked.loaded.request.required_date.as_deref(), checked.today))
        }),
        ("procurement.requisition_vendor_in_directory", supplier_known),
        ("procurement.requisition_vendor_active", supplier_active),
        // Speaks at the conversion into an order only.
        ("procurement.requisition_vendor_chosen", |_| unless(true)),
        ("procurement.requisition_single_currency", one_currency),
        ("procurement.requisition_value_band_currency", band_currency),
        ("procurement.requisition_suggested_vendor_in_directory", suggestions_known),
        ("procurement.requisition_line_needed_by_not_past", |checked| {
            all(checked, |line| Ok(not_past(line.item.required_date.as_deref(), checked.today)))
        }),
        ("procurement.requisition_approver_not_requester", not_own_approver),
        ("procurement.requisition_sources_reconcile", sources_add_up),
    ],
};

async fn passed(ctx: &Ctx, change: &mut Change, loaded: Loaded) -> Result<Checked, Stop> {
    let suggested = loaded.lines.iter().filter_map(|line| line.item.suggested_vendor_id.as_ref());
    let ids = loaded.request.vendor_id.iter().chain(suggested).map(|id| id.0.as_str()).collect();
    let vendors = vendors(change.db(), ids).await?;
    let stored: Option<Option<String>> =
        sqlx::query_scalar("SELECT approval_bands::text FROM oe_procurement_project_settings WHERE project_id = $1")
            .bind(&loaded.request.project_id.0)
            .fetch_optional(change.db())
            .await?;
    let bands = match stored.flatten() {
        Some(text) => read_bands(&serde_json::from_str(&text).map_err(|_| ODD_BANDS)?)?,
        None => None,
    };
    let now = change.now().await?;
    let today = day(day_of(&now)).ok_or(Stop::Forward("a clock Python does not read"))?;
    let checked = Checked { loaded, vendors, bands, today };
    RULES.passes(ctx, &checked)?;
    Ok(checked)
}

/// Python stores an empty chain as the JSON value null, and nothing at all when the chain stays as it is.
fn redirect(update: &mut Update, request: &Request, chain: &[String]) {
    let chain = dumps(&if chain.is_empty() { Value::Null } else { json!(chain) });
    if request.approval_chain.as_deref().unwrap_or("null") != chain {
        update.put("approval_chain", chain, "::text::json");
    }
}

async fn submit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let loaded = opened(&ctx, &user, &mut change).await?;
    if loaded.request.status == "submitted" {
        return unchanged(change, &loaded, &user).await;
    }
    assert_may(&loaded.request.status, "submitted")?;
    if loaded.lines.is_empty() {
        let detail = "A requisition needs at least one line before it can be submitted.";
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    }
    let Checked { loaded, bands, .. } = passed(&ctx, &mut change, loaded).await?;
    let request = &loaded.request;
    let chain = request.chain()?;
    if chain.contains(&user.id) {
        let detail = "You are one of the designated approvers of this requisition, so you cannot submit it yourself \
                      (four-eyes principle). Remove yourself from the approval chain or ask a colleague to submit it.";
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    }
    let mut meta = request.meta()?;
    meta.insert(ROUND.into(), json!([]));
    meta.shift_remove(BASE_CHAIN);
    meta.shift_remove(BY_VALUE);
    let mut update = fresh();
    if let Some(bands) = bands {
        let mut value = Num::ZERO;
        for line in &loaded.lines {
            value = value.plus(Num::read(&line.item.extended_cost.to_string())?.unwrap_or(Num::ZERO))?;
        }
        let requester = request.requester_id.as_deref().unwrap_or_default();
        let (routed, kept) = routed(&chain, &bands, value, &[user.id.as_str(), requester])?;
        meta.insert(BASE_CHAIN.into(), json!(chain));
        meta.insert(BY_VALUE.into(), kept);
        redirect(&mut update, request, &routed);
    }
    update.put("submitted_by", user.id.clone(), "");
    for column in ["approver_id", "decided_at", "decision_comment"] {
        update.put(column, None::<String>, "");
    }
    update.put("approval_step", 0, "");
    let step = Step { to: "submitted", action: "submitted", event: "procurement.requisition.submitted", reason: None };
    let history = History::Silent("a submission is kept in the history of the requisition");
    transition(change, &user, (request, meta, update), step, history).await
}

async fn withdraw(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let loaded = opened(&ctx, &user, &mut change).await?;
    let request = &loaded.request;
    let mut meta = request.meta()?;
    let base = meta.shift_remove(BASE_CHAIN);
    match request.status.as_str() {
        "draft" if base.is_some() => return Err(Stop::Forward("a draft that still has the approvers of its value")),
        "draft" => return unchanged(change, &loaded, &user).await,
        "submitted" | "rejected" => {}
        other => {
            let detail = format!("Only a submitted or rejected requisition can be withdrawn; this one is '{other}'.");
            return Err(conflict(detail));
        }
    }
    let mut update = fresh();
    if let Some(base) = base {
        let base = match base {
            Value::Null => Vec::new(),
            Value::Array(_) => oe_core::json::texts(&dumps(&base))?,
            _ => return Err(Stop::Forward("a chain of another shape")),
        };
        redirect(&mut update, request, &base);
        meta.shift_remove(BY_VALUE);
    }
    let step = Step { to: "draft", action: "withdrawn", event: "procurement.requisition.withdrawn", reason: None };
    let history = History::Silent("a withdrawal is kept in the history of the requisition");
    transition(change, &user, (request, meta, update), step, history).await
}

struct Reason(Option<String>);

impl Input for Reason {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("reason", stripped(0, 2000))?.optional()))
    }
}

async fn cancel(ctx: Ctx, user: Principal, Reason(reason): Reason, mut change: Change) -> Result<Written, Stop> {
    let loaded = opened(&ctx, &user, &mut change).await?;
    if loaded.request.status == "cancelled" {
        return unchanged(change, &loaded, &user).await;
    }
    let step = Step { to: "cancelled", action: "cancelled", event: "procurement.requisition.cancelled", reason };
    let history = History::Silent("a cancellation is kept in the history of the requisition");
    let meta = loaded.request.meta()?;
    transition(change, &user, (&loaded.request, meta, fresh()), step, history).await
}

/// Neither one's own submission nor the turn of somebody else.
async fn may_decide(db: &mut PgConnection, request: &Request, user: &Principal, action: &str) -> Result<(), Stop> {
    let forbidden = |detail: String| Err(Refusal::new(StatusCode::FORBIDDEN, detail).into());
    if request.block(&user.id, role(db, &user.id).await?.as_deref())?.is_none() {
        return Ok(());
    }
    if request.submitter() == user.id {
        return forbidden(format!("You cannot {action} a requisition you submitted yourself (four-eyes principle)."));
    }
    let chain = request.chain()?;
    forbidden(match chain.get(request.step()?).and_then(|step| role_of(step)) {
        Some(role) => format!(
            "The next step of this requisition is for the role '{role}'. Only a project member with that role who is \
             not its requester and has not decided an earlier step may {action} it now."
        ),
        None => {
            format!("This requisition has designated approvers. Only the next one in the chain may {action} it now.")
        }
    })
}

struct Approval(Option<String>);

impl Input for Approval {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("comment", stripped(0, 2000))?.optional()))
    }
}

async fn approve(ctx: Ctx, user: Principal, Approval(comment): Approval, mut change: Change) -> Result<Written, Stop> {
    let loaded = opened(&ctx, &user, &mut change).await?;
    match loaded.request.status.as_str() {
        "approved" => return unchanged(change, &loaded, &user).await,
        "submitted" => {}
        other => {
            let detail = format!("Only a submitted requisition can be approved; this one is '{other}'.");
            return Err(conflict(detail));
        }
    }
    let (chain, at) = (loaded.request.chain()?, loaded.request.step()?);
    let before = chain.iter().take(at).any(|approver| *approver == user.id)
        || loaded.request.round()?.iter().any(|decision| decision.user.as_deref() == Some(user.id.as_str()));
    if !chain.is_empty() && before && loaded.request.submitter() != user.id {
        return unchanged(change, &loaded, &user).await;
    }
    may_decide(change.db(), &loaded.request, &user, "approve").await?;
    let Checked { loaded, .. } = passed(&ctx, &mut change, loaded).await?;
    let request = &loaded.request;
    let now = moment(change.db()).await?;
    let said = comment.clone().filter(|comment| !comment.is_empty());
    let mut meta = request.meta()?;
    let mut round = match meta.get(ROUND) {
        Some(Value::Array(entries)) => entries.clone(),
        _ => Vec::new(),
    };
    round.push(json!({"user_id": user.id, "at": now, "comment": said, "step": at + 1}));
    meta.insert(ROUND.into(), Value::Array(round));
    let mut update = fresh();
    if let Some(next) = chain.get(at + 1) {
        return next_step(change, &user, (request, meta, update), (at + 1, chain.len(), next), comment).await;
    }
    update.put("approval_step", i32::try_from(chain.len()).unwrap_or(i32::MAX), "");
    update.put("approver_id", user.id.clone(), "");
    update.put("decided_at", now, "");
    update.put("decision_comment", said, "");
    let more = if chain.is_empty() { Value::Null } else { json!({"approval_steps": chain.len(), "final": true}) };
    let history = decided(request, "approved", comment.as_deref(), more);
    let step = Step { to: "approved", action: "approved", event: "procurement.requisition.approved", reason: comment };
    transition(change, &user, (request, meta, update), step, history).await
}

/// One approval of several: the requisition waits for the next approver.
async fn next_step(
    mut change: Change,
    user: &Principal,
    (request, meta, mut update): (&Request, Meta, Update),
    (step, of, next): (usize, usize, &str),
    comment: Option<String>,
) -> Result<Written, Stop> {
    update.put("approval_step", i32::try_from(step).unwrap_or(i32::MAX), "");
    let history = decided(
        request,
        "submitted",
        comment.as_deref(),
        json!({"approval_step": step, "approval_steps": of, "final": false}),
    );
    let mut extras = Meta::new();
    extras.insert("step".into(), step.into());
    extras.insert("of".into(), of.into());
    extras.insert("next_approver_id".into(), next.into());
    extras.extend(comment.map(|comment| ("reason".to_owned(), comment.into())));
    note(change.db(), request, meta, update, ("approval_step", "submitted", Some(&user.id)), extras).await?;
    let data = json!({
        "requisition_id": request.id.0,
        "req_number": request.req_number,
        "project_id": request.project_id.0,
        "status": "submitted",
        "actor_id": user.id,
        "step": step,
        "of": of,
        "final": false,
        "next_approver_id": if role_of(next).is_some() { None } else { Some(next) },
        "next_approver_role": role_of(next),
    });
    let sent = event("procurement.requisition.approval_step", request, data);
    answered(change, &request.id.0, user, history, sent).await
}

struct Refused(String);

impl Input for Refused {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("comment", stripped(1, 2000))?.required()?))
    }
}

async fn reject(ctx: Ctx, user: Principal, Refused(comment): Refused, mut change: Change) -> Result<Written, Stop> {
    let loaded = opened(&ctx, &user, &mut change).await?;
    let request = &loaded.request;
    match request.status.as_str() {
        "rejected" => return unchanged(change, &loaded, &user).await,
        "submitted" => {}
        other => {
            let detail = format!("Only a submitted requisition can be rejected; this one is '{other}'.");
            return Err(conflict(detail));
        }
    }
    may_decide(change.db(), request, &user, "reject").await?;
    let mut update = fresh();
    update.put("approver_id", user.id.clone(), "");
    update.put("decided_at", moment(change.db()).await?, "");
    update.put("decision_comment", comment.clone(), "");
    let history = decided(request, "rejected", Some(&comment), Value::Null);
    let step =
        Step { to: "rejected", action: "rejected", event: "procurement.requisition.rejected", reason: Some(comment) };
    let meta = request.meta()?;
    transition(change, &user, (request, meta, update), step, history).await
}

struct Reported {
    item: String,
    reference: String,
    status: String,
    ordered: Num,
    received: Num,
    unit: Option<String>,
    expected: Option<String>,
    confirmed: Option<String>,
}

struct Report {
    system: String,
    number: String,
    lines: Vec<Reported>,
}

/// A quantity as `_validate_non_negative_decimal` lets it pass.
pub(crate) fn not_negative(value: &Value) -> Option<Num> {
    let text = stripped(0, 50)(value)?;
    Num::read(&text).ok().flatten().filter(|_| !text.starts_with('-'))
}

fn reported(value: &Value) -> Option<Reported> {
    const STATUSES: &[&str] = &["open", "confirmed", "partially_received", "received", "cancelled"];
    let fields = Fields::of(value)?;
    let date = |name: &str| Some(fields.get(name, body::day).ok()?.optional().map(|day| day.to_string()));
    Some(Reported {
        item: fields.get("requisition_item_id", id).ok()?.required().ok()?,
        reference: fields.get("external_line_ref", stripped(0, 100)).ok()?.or(String::new()).ok()?,
        status: fields.get("status", body::one_of(STATUSES)).ok()?.or("open".to_owned()).ok()?,
        ordered: fields.get("quantity_ordered", not_negative).ok()?.required().ok()?,
        received: fields.get("quantity_received", not_negative).ok()?.or(Num::ZERO).ok()?,
        unit: fields.get("unit", stripped(0, 20)).ok()?.optional().filter(|unit| !unit.is_empty()),
        expected: date("expected_delivery_date")?,
        confirmed: date("confirmed_delivery_date")?,
    })
}

impl Input for Report {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            system: fields.get("external_system", stripped(1, 100))?.required()?,
            number: fields.get("external_order_number", stripped(1, 100))?.required()?,
            lines: fields.get("lines", body::list(1, 1000, reported))?.required()?,
        })
    }
}

/// The columns of an external order line, in the order Python compares them.
type Columns = (String, String, String, Option<String>, Option<String>, Option<String>);

const COLUMNS: [&str; 6] =
    ["status", "quantity_ordered", "quantity_received", "unit", "expected_delivery_date", "confirmed_delivery_date"];

fn values((status, ordered, received, unit, expected, confirmed): Columns) -> [Option<String>; 6] {
    [Some(status), Some(ordered), Some(received), unit, expected, confirmed]
}

/// Bring the columns that repeat the orders in step: `refresh_requisitions`. `loaded` is read after the
/// change of the orders. Returns the new status, where it is another one.
pub(crate) async fn refresh(
    db: &mut PgConnection,
    loaded: &Loaded,
    update: &mut Update,
) -> Result<Option<&'static str>, Stop> {
    for line in &loaded.lines {
        let (ordered, received) = (Plain(line.ordered).to_string(), Plain(line.received).to_string());
        let (was_ordered, was_received) = line.cached();
        let mut item = Update::new("oe_procurement_req_item");
        item.set("quantity_ordered", &was_ordered.to_owned(), ordered);
        item.set("quantity_received", &was_received.to_owned(), received);
        item.run(&line.item.id.0, db).await?;
    }
    let request = &loaded.request;
    let newest = loaded.newest_order().map(str::to_owned);
    if newest.is_none() {
        update.set("estimated_delivery_date", &request.estimated_delivery_date, None);
    }
    update.set("po_id", &request.po_id.as_ref().map(|id| id.0.clone()), newest);
    if !matches!(request.status.as_str(), "approved" | "ordered") {
        return Ok(None);
    }
    let target = if loaded.progress()? == "full" { "ordered" } else { "approved" };
    if target == request.status {
        return Ok(None);
    }
    update.put("status", target, "");
    Ok(Some(target))
}

fn accepts(loaded: &Loaded, sent: &Report) -> Result<(), Stop> {
    let request = &loaded.request;
    let named = request.req_number.as_deref().filter(|number| !number.is_empty()).unwrap_or(&request.id.0);
    if !request.external() {
        let message = format!(
            "Requisition {named} is ordered in OpenConstructionERP. Convert it into a purchase order here instead of \
             recording an external order."
        );
        return Err(conflict(json!({"code": "requisition_orders_in_ocerp", "message": message})));
    }
    if !matches!(request.status.as_str(), "approved" | "ordered" | "received") {
        return Err(conflict(format!(
            "Requisition {named} is '{}'. An external order can only be recorded against an approved requisition.",
            request.status
        )));
    }
    let known: BTreeSet<&str> = loaded.lines.iter().map(|line| line.item.id.0.as_str()).collect();
    let unknown: BTreeSet<&str> =
        sent.lines.iter().map(|line| line.item.as_str()).filter(|id| !known.contains(id)).collect();
    if !unknown.is_empty() {
        let unknown = unknown.into_iter().collect::<Vec<_>>().join(", ");
        let detail = format!("These lines are not lines of requisition {named}: {unknown}.");
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    }
    let keys: BTreeSet<(&str, &str)> =
        sent.lines.iter().map(|line| (line.item.as_str(), line.reference.as_str())).collect();
    if keys.len() != sent.lines.len() {
        let detail = "Each external line may appear only once in a report.";
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    }
    Ok(())
}

/// Write one reported line and say what it changes.
async fn record(
    db: &mut PgConnection,
    request: &Request,
    sent: (&Report, &Reported, Option<String>),
    stored: Option<&(String, Columns)>,
    user: &str,
) -> Result<Option<Value>, Stop> {
    let (report, line, unit) = sent;
    let (ordered, received) = (Plain(line.ordered).to_string(), Plain(line.received).to_string());
    let new = values((line.status.clone(), ordered, received, unit, line.expected.clone(), line.confirmed.clone()));
    let Some((id, old)) = stored else {
        sqlx::query(
            "INSERT INTO oe_procurement_req_ext_line (id, created_at, updated_at, requisition_id, \
             requisition_item_id, project_id, external_system, external_order_number, external_line_ref, updated_by, \
             status, quantity_ordered, quantity_received, unit, expected_delivery_date, confirmed_delivery_date) \
             SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14 FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(&request.id.0)
        .bind(&line.item)
        .bind(&request.project_id.0)
        .bind(&report.system)
        .bind(&report.number)
        .bind(&line.reference)
        .bind(user)
        .bind(&new[0])
        .bind(&new[1])
        .bind(&new[2])
        .bind(&new[3])
        .bind(&new[4])
        .bind(&new[5])
        .execute(db)
        .await?;
        let mut added = Meta::new();
        added.insert("requisition_item_id".into(), line.item.as_str().into());
        added.insert("change".into(), "added".into());
        added.extend(COLUMNS.iter().zip(new).map(|(name, value)| ((*name).to_owned(), json!(value))));
        return Ok(Some(Value::Object(added)));
    };
    let (mut before, mut after) = (Meta::new(), Meta::new());
    let mut update = Update::new("oe_procurement_req_ext_line");
    for ((name, old), new) in COLUMNS.into_iter().zip(values(old.clone())).zip(new) {
        if old != new {
            before.insert(name.to_owned(), json!(old));
            after.insert(name.to_owned(), json!(new));
            update.put(name, new, "");
        }
    }
    if after.is_empty() {
        return Ok(None);
    }
    update.put("updated_by", user.to_owned(), "");
    update.run(id, db).await?;
    Ok(Some(json!({
        "requisition_item_id": line.item,
        "external_line_ref": line.reference,
        "change": "updated",
        "before": before,
        "after": after,
    })))
}

/// A line of the external order as it is stored.
#[derive(sqlx::FromRow)]
struct Stored {
    id: String,
    item: String,
    reference: String,
    status: String,
    quantity_ordered: String,
    quantity_received: String,
    unit: Option<String>,
    expected_delivery_date: Option<String>,
    confirmed_delivery_date: Option<String>,
}

async fn external_orders(ctx: Ctx, user: Principal, sent: Report, mut change: Change) -> Result<Written, Stop> {
    let loaded = opened(&ctx, &user, &mut change).await?;
    accepts(&loaded, &sent)?;
    let request = &loaded.request;
    let units: HashMap<&str, &Option<String>> =
        loaded.lines.iter().map(|line| (line.item.id.0.as_str(), &line.item.unit)).collect();
    let rows: Vec<Stored> = sqlx::query_as(
        "SELECT id, requisition_item_id AS item, external_line_ref AS reference, status, quantity_ordered, \
                quantity_received, unit, expected_delivery_date, confirmed_delivery_date \
           FROM oe_procurement_req_ext_line \
          WHERE requisition_id = $1 AND external_system = $2 AND external_order_number = $3",
    )
    .bind(&request.id.0)
    .bind(&sent.system)
    .bind(&sent.number)
    .fetch_all(change.db())
    .await?;
    let stored: HashMap<(String, String), (String, Columns)> = rows
        .into_iter()
        .map(|row| {
            let columns = (
                row.status,
                row.quantity_ordered,
                row.quantity_received,
                row.unit,
                row.expected_delivery_date,
                row.confirmed_delivery_date,
            );
            ((row.item, row.reference), (row.id, columns))
        })
        .collect();
    let mut changes = Vec::new();
    for line in &sent.lines {
        let own = units[line.item.as_str()];
        if line.unit.as_deref().is_some_and(|unit| unit_key(Some(unit)) != unit_key(own.as_deref())) {
            return Err(Stop::Forward("an order in another unit than the requisition"));
        }
        let unit = line.unit.clone().or_else(|| own.clone());
        let before = stored.get(&(line.item.clone(), line.reference.clone()));
        changes.extend(record(change.db(), request, (&sent, line, unit), before, &user.id).await?);
    }
    if changes.is_empty() {
        return unchanged(change, &loaded, &user).await;
    }
    let now = load(change.db(), &request.id.0).await?;
    let mut update = fresh();
    let moved = refresh(change.db(), &now, &mut update).await?;
    let target = moved.unwrap_or(&request.status);
    let mut extras = Meta::new();
    if moved.is_some() {
        extras.insert("previous".into(), request.status.as_str().into());
    }
    extras.insert("status".into(), target.into());
    extras.insert("external_system".into(), sent.system.as_str().into());
    extras.insert("external_order_number".into(), sent.number.as_str().into());
    extras.insert("lines".into(), Value::Array(changes));
    let entry = ("external_order_reported", target, Some(user.id.as_str()));
    note(change.db(), request, request.meta()?, update, entry, extras).await?;
    let data = json!({
        "requisition_id": request.id.0,
        "req_number": request.req_number,
        "project_id": request.project_id.0,
        "status": target,
        "previous_status": request.status,
        "actor_id": user.id,
        "external_system": sent.system,
        "external_order_number": sent.number,
    });
    let sent = event("procurement.requisition.external_order_reported", request, data);
    let history = History::Silent("the order is kept in the history of the requisition");
    answered(change, &request.id.0, &user, history, sent).await
}

pub(crate) fn declare(module: Module) -> Module {
    let holding = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the requisition",
    };
    let decide = holding("procurement.approve_requisition");
    module
        .write(
            "submit_requisition",
            Method::POST,
            "/api/v1/procurement/requisitions/{requisition_id}/submit",
            holding("procurement.create"),
            State::On,
            submit,
        )
        .write(
            "withdraw_requisition",
            Method::POST,
            "/api/v1/procurement/requisitions/{requisition_id}/withdraw",
            holding("procurement.update"),
            State::On,
            withdraw,
        )
        .write_body(
            "cancel_requisition",
            Method::POST,
            "/api/v1/procurement/requisitions/{requisition_id}/cancel",
            holding("procurement.update"),
            State::On,
            cancel,
        )
        .write_body(
            "approve_requisition",
            Method::POST,
            "/api/v1/procurement/requisitions/{requisition_id}/approve",
            decide,
            State::On,
            approve,
        )
        .write_body(
            "reject_requisition",
            Method::POST,
            "/api/v1/procurement/requisitions/{requisition_id}/reject",
            decide,
            State::On,
            reject,
        )
        .write_body(
            "report_external_order",
            Method::POST,
            "/api/v1/procurement/requisitions/{requisition_id}/external-orders",
            holding("procurement.update"),
            State::On,
            external_orders,
        )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn of(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    #[test]
    fn the_steps_of_a_requisition() {
        assert!(assert_may("draft", "submitted").is_ok());
        let Err(Stop::Refuse(refusal)) = assert_may("rejected", "cancelled") else { panic!("it may") };
        assert_eq!(
            refusal.detail,
            "Invalid requisition transition: 'rejected' \u{2192} 'cancelled'. Allowed: ['draft']."
        );
        let Err(Stop::Refuse(refusal)) = assert_may("consumed", "cancelled") else { panic!("it may") };
        assert!(refusal.detail.to_string().contains("Allowed: none (terminal state)."));
    }

    #[test]
    fn a_value_brings_its_approvers() {
        let stored = json!({"currency": "eur", "bands": [
            {"from_amount": "1000.00", "approvers": ["ann", "ben"]},
            {"from_amount": 5000, "approvers": [], "roles": [" Manager"]},
        ]});
        let bands = read_bands(&stored).unwrap().unwrap();
        let base = ["cem".to_owned()];
        let (chain, kept) = routed(&base, &bands, of("4999.99"), &["ann"]).unwrap();
        assert_eq!(chain, ["cem", "ben"]);
        assert_eq!(kept["added"], json!({"ben": "1000.00"}));
        assert_eq!(kept["currency"], "EUR");
        let (chain, kept) = routed(&base, &bands, of("5000"), &["ann"]).unwrap();
        assert_eq!(chain, ["cem", "ben", "role:manager"]);
        assert_eq!(kept["bands_applied"], json!(["1000.00", "5000"]));
        assert!(routed(&base, &bands, of("2000"), &["ann", "ben"]).is_err());
    }

    #[test]
    fn bands_that_route_nowhere_are_left_to_python() {
        assert!(read_bands(&json!({"bands": []})).unwrap().is_none());
        for bands in [
            json!([{"from_amount": "0", "approvers": ["a"]}]),
            json!([{"from_amount": "5", "approvers": []}]),
            json!([{"from_amount": "5", "approvers": ["a"]}, {"from_amount": "5", "approvers": ["b"]}]),
            json!([{"from_amount": "5", "approvers": ["a"]}, {"from_amount": "6", "approvers": ["a"]}]),
        ] {
            assert!(read_bands(&json!({ "bands": bands })).is_err());
        }
    }

    #[test]
    fn a_day_that_has_passed() {
        let today = day("2026-03-02").unwrap();
        for date in [None, Some(""), Some("2026-03-02"), Some("2026-03-02T10:00:00Z")] {
            assert!(not_past(date, today));
        }
        assert!(!not_past(Some("2026-03-01"), today) && !not_past(Some("soon"), today));
    }
}
