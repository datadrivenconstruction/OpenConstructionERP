//! A release of retention previewed and proposed, where the contract's own schedule says what the event
//! pays and no lien period runs before it. A rule of a national pack or of the contract's split, a lien
//! period, open punch items and every refusal are Python's.

use std::cmp::Ordering;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Update, Written,
    bill::minor_units,
    body::{amount, id, list},
    json, new_id,
    num::Num,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::{
    closing::{NOW, record},
    records::{RELEASE, Release},
    retention::{Balances, balances, contract},
    settle::exact_day,
    write::{MISSING, amounted, locked, may_change, money, stored},
};

/// The events no lien period runs before.
const EVENTS: [&str; 3] = ["defects_period_end", "rate_step_down", "security_substituted"];
const NO_RULE: Stop = Stop::Forward("a release rule that is not the contract's schedule");
const REFUSED: Stop = Stop::Forward("a release that Python refuses");

pub(crate) fn add(module: Module) -> Module {
    let may = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the contract",
    };
    module
        .write_body(
            "preview_retention_release",
            Method::POST,
            "/api/v1/contracts/contracts/{contract_id}/retention/releases/preview",
            may("contracts.read"),
            State::On,
            preview,
        )
        .write_body(
            "create_retention_release",
            Method::POST,
            "/api/v1/contracts/contracts/{contract_id}/retention/releases",
            may("contracts.update"),
            State::On,
            create,
        )
        .write_body(
            "release_retention",
            Method::POST,
            "/api/v1/contracts/contracts/{contract_id}/retention/release",
            may("contracts.update"),
            State::On,
            propose_by_event,
        )
        .write_body(
            "approve_retention_release",
            Method::POST,
            "/api/v1/contracts/retention-releases/{release_id}/approve",
            may("contracts.approve_retention_release"),
            State::On,
            approve,
        )
}

fn event(value: &Value) -> Option<String> {
    value.as_str().filter(|sent| EVENTS.contains(sent)).map(str::to_owned)
}

/// A figure of the request, from nothing up to the limit of the schema.
fn figure(value: &Value) -> Option<Num> {
    amount(value).filter(|sent| !sent.is_negative()).and_then(|_| money(value))
}

fn note(value: &Value) -> Option<String> {
    value.as_str().filter(|text| text.chars().count() <= 2000).map(str::to_owned)
}

pub struct Asked {
    event: String,
    amount: Option<Num>,
    open_items: Option<Num>,
}

fn asked(fields: &Fields) -> Result<Asked, Stop> {
    Ok(Asked {
        event: fields.get("event", event)?.required()?,
        amount: fields.get("amount", figure)?.sent().flatten(),
        open_items: fields.get("open_items_value", figure)?.sent().flatten(),
    })
}

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        asked(fields)
    }
}

pub struct Proposed {
    asked: Asked,
    released_on: Option<String>,
    notes: Option<String>,
}

impl Input for Proposed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // A day the lien period runs from means nothing to these events, but has to be a day.
        fields.get("period_started_on", exact_day)?.optional();
        let documents = fields.get("document_ids", |value: &Value| value.as_array().map(Vec::len))?.sent();
        if documents.is_some_and(|sent| sent != Some(0)) {
            return Err(Stop::Forward("a release that names documents"));
        }
        Ok(Self {
            asked: asked(fields)?,
            released_on: fields.get("released_on", exact_day)?.optional(),
            notes: fields.get("notes", note)?.optional(),
        })
    }
}

#[derive(Serialize)]
struct Preview {
    contract_id: String,
    event: String,
    currency: String,
    held: Num,
    percent_of_held: Option<Num>,
    open_items_value: Num,
    open_items_count: u32,
    open_items_without_cost: u32,
    open_items_source: &'static str,
    withheld_for_open_items: Num,
    amount: Num,
    remaining: Num,
    rule_source: &'static str,
    statute_reference: Option<String>,
    required_documents: Vec<String>,
    /// Kept with a proposal; the answer of a preview has no such field.
    #[serde(skip)]
    required_documents_when_bonded: Vec<String>,
    release_period_days: Option<i64>,
    release_period_reference: Option<String>,
    bonded: bool,
    already_released: bool,
}

const BONDED: &str = "SELECT EXISTS (SELECT 1 FROM oe_contracts_security WHERE contract_id = $1 \
                      AND status = 'active' AND security_type IN ('performance_bond', 'payment_bond'))";
const RULES: &str = "SELECT release_rule::text FROM oe_contracts_retention_schedule WHERE contract_id = $1 \
                     ORDER BY created_at DESC NULLS LAST, id";

/// The entry of the schedule for the event; `None` where the rule has none for it.
async fn entry(change: &mut Change, contract: &str, event: &str) -> Result<Option<Map<String, Value>>, Stop> {
    let rules: Vec<Option<String>> =
        sqlx::query_scalar(RULES).bind(contract).fetch_all(change.db()).await.map_err(failed)?;
    for rule in rules {
        let rule = record(rule.as_deref())?;
        let Some(Value::Array(events)) = rule.get("events") else { continue };
        if events.is_empty() {
            continue;
        }
        for spec in events {
            let Value::Object(spec) = spec else { return Err(NO_RULE) };
            let named = spec.get("event").and_then(Value::as_str).ok_or(NO_RULE)?;
            if !named.bytes().all(|b| b.is_ascii_lowercase() || b == b'_') {
                return Err(NO_RULE);
            }
            let named = match named {
                "performance_certificate" | "defects_liability_end" => "defects_period_end",
                named => named,
            };
            if named == event {
                return Ok(Some(spec.clone()));
            }
        }
        return Ok(None);
    }
    Err(NO_RULE)
}

/// A number of a rule, where one is written.
fn written(value: Option<&Value>) -> Result<Option<Num>, Stop> {
    match value {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) if text.is_empty() => Ok(None),
        Some(value) => amount(value).map(Some).ok_or(NO_RULE),
    }
}

fn names(value: Option<&Value>) -> Result<Vec<String>, Stop> {
    match value {
        None | Some(Value::Null) => Ok(Vec::new()),
        Some(Value::Array(items)) => items.iter().map(|item| item.as_str().map(str::to_owned).ok_or(NO_RULE)).collect(),
        Some(_) => Err(NO_RULE),
    }
}

/// `preview_retention_release`
async fn figures(ctx: &Ctx, user: &Principal, change: &mut Change, asked: &Asked) -> Result<Preview, Stop> {
    let id = ctx.id("contract_id")?.to_owned();
    may_change(ctx, user, change, &id).await?;
    let spec = entry(change, &id, &asked.event).await?.unwrap_or_default();
    let row = contract(change.db(), &id).await?;
    let metadata = record(row.metadata.as_deref())?;
    let Balances { accrued, released, pending } = balances(change.db(), &row, &metadata, &id).await?;
    let mut free = accrued.minus(released)?.minus(pending)?;
    if !free.is_positive() {
        free = Num::ZERO;
    }
    let places = minor_units(&row.currency);
    let held = free.round(places)?;

    let (open_items, source) = match asked.open_items {
        Some(value) => (value, "request"),
        None => {
            let open: bool = sqlx::query_scalar(
                "SELECT EXISTS (SELECT 1 FROM oe_punchlist_item i JOIN oe_contracts_contract t \
                  ON t.id = i.contract_id AND t.project_id = i.project_id \
                  WHERE t.id = $1 AND i.status NOT IN ('verified', 'closed'))",
            )
            .bind(&id)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
            if open {
                return Err(Stop::Forward("open punch items, which Python prices"));
            }
            (Num::ZERO, "punch_list")
        }
    };

    let mut percent = None;
    let mut withheld = Num::ZERO;
    let gross = match asked.amount {
        Some(amount) => amount,
        None => {
            let mut rate = written(spec.get("release_percent_of_held"))?.ok_or(REFUSED)?;
            if rate.is_negative() {
                rate = Num::ZERO;
            } else if rate.compare(Num::HUNDRED)? == Ordering::Greater {
                rate = Num::HUNDRED;
            }
            percent = Some(rate);
            let multiplier = match spec.get("open_items_withholding") {
                Some(Value::Object(nested)) => written(nested.get("multiplier"))?,
                _ => written(spec.get("withhold_open_items_multiplier"))?,
            };
            withheld = open_items.times(multiplier.unwrap_or(Num::ONE))?.round(places)?;
            free.times(rate)?.over(Num::HUNDRED)?
        }
    };
    let mut paid = gross.round(places)?.minus(withheld)?;
    if paid.compare(held)? == Ordering::Greater {
        paid = held;
    }
    // Python writes a clamp to nothing in a form of its own.
    if !paid.is_positive() {
        return Err(REFUSED);
    }
    let bonded: bool = sqlx::query_scalar(BONDED).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let when_bonded = names(spec.get("required_documents_when_bonded"))?;
    let mut required: Vec<String> = Vec::new();
    let more = if bonded { when_bonded.as_slice() } else { &[] };
    for name in names(spec.get("required_documents"))?.into_iter().chain(more.iter().cloned()) {
        if !required.contains(&name) {
            required.push(name);
        }
    }
    let statute_reference = match spec.get("statute_reference") {
        None | Some(Value::Null) => None,
        Some(Value::String(text)) => Some(text.clone()),
        Some(_) => return Err(NO_RULE),
    };
    // Only the completion events and the defects period are released once.
    let already_released = asked.event == "defects_period_end" && {
        let noted = metadata.get("retention_releases").is_some_and(|entries| !entries.is_null());
        if noted {
            return Err(Stop::Forward("releases noted on the contract"));
        }
        sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_contracts_retention_release WHERE contract_id = $1 AND status <> 'void' \
              AND event IN ('defects_period_end', 'performance_certificate', 'defects_liability_end'))",
        )
        .bind(&id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?
    };
    Ok(Preview {
        remaining: held.minus(paid)?,
        contract_id: id,
        event: asked.event.clone(),
        currency: row.currency,
        held,
        percent_of_held: percent,
        open_items_value: open_items,
        open_items_count: 0,
        open_items_without_cost: 0,
        open_items_source: source,
        withheld_for_open_items: withheld,
        amount: paid,
        rule_source: "retention_schedule",
        statute_reference,
        required_documents: required,
        required_documents_when_bonded: when_bonded,
        release_period_days: None,
        release_period_reference: None,
        bonded,
        already_released,
    })
}

async fn preview(ctx: Ctx, user: Principal, asked: Asked, mut change: Change) -> Result<Written, Stop> {
    let figures = figures(&ctx, &user, &mut change, &asked).await?;
    let reply = Reply::json(&figures)?;
    let history = History::Silent("a preview writes nothing");
    Ok(change.done(reply, history, Events::Silent("and publishes no event")))
}

/// The older request: an event, by any of its names. A schedule of its own is Python's.
pub struct ByEvent(Proposed);

impl Input for ByEvent {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let named = |value: &Value| {
            let sent = value.as_str()?;
            let sent = match sent {
                "performance_certificate" | "defects_liability_end" => "defects_period_end",
                sent => sent,
            };
            EVENTS.contains(&sent).then(|| sent.to_owned())
        };
        let event = fields.get("event", named)?.required()?;
        if fields.get("custom_schedule", |_: &Value| Some(()))?.sent().flatten().is_some() {
            return Err(Stop::Forward("a release with a schedule of its own"));
        }
        let asked = Asked { event, amount: None, open_items: None };
        Ok(Self(Proposed { asked, released_on: None, notes: None }))
    }
}

#[derive(Serialize)]
struct Told {
    contract_id: String,
    release_id: String,
    status: &'static str,
    event: String,
    amount_released: String,
    percent_released: String,
    remaining: String,
    total_held_before: String,
}

struct Made {
    id: String,
    figures: Preview,
    metadata: Map<String, Value>,
    events: Events,
}

const UNLOGGED: History = History::Silent("Python logs no activity for these records");

/// `create_retention_release`
async fn create(ctx: Ctx, user: Principal, new: Proposed, mut change: Change) -> Result<Written, Stop> {
    let Made { id, figures, metadata, events } = propose(&ctx, &user, &mut change, &new).await?;
    let mut row: Release = stored(&mut change, RELEASE, &id).await?;
    // Python answers with the new object, whose amounts keep the places they were worked out with.
    row.amount = amounted(figures.amount)?;
    row.withheld_for_open_items = amounted(figures.withheld_for_open_items)?;
    row.metadata.0 = metadata;
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, UNLOGGED, events))
}

/// `release_retention`, which proposes the same release and tells it in its older words.
async fn propose_by_event(
    ctx: Ctx,
    user: Principal,
    ByEvent(new): ByEvent,
    mut change: Change,
) -> Result<Written, Stop> {
    let Made { id, figures, events, .. } = propose(&ctx, &user, &mut change, &new).await?;
    let reply = Reply::json(&Told {
        release_id: id,
        status: "proposed",
        amount_released: figures.amount.to_string(),
        percent_released: figures.percent_of_held.map(|percent| percent.to_string()).unwrap_or_default(),
        remaining: figures.held.minus(figures.amount)?.to_string(),
        total_held_before: figures.held.to_string(),
        contract_id: figures.contract_id,
        event: figures.event,
    })?;
    Ok(change.done(reply, UNLOGGED, events))
}

async fn propose(ctx: &Ctx, user: &Principal, change: &mut Change, new: &Proposed) -> Result<Made, Stop> {
    let contract_id = ctx.id("contract_id")?.to_owned();
    may_change(ctx, user, change, &contract_id).await?;
    let status: Option<String> =
        sqlx::query_scalar("SELECT status FROM oe_contracts_contract WHERE id = $1 FOR UPDATE")
            .bind(&contract_id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    if !matches!(status.ok_or(MISSING)?.as_str(), "active" | "suspended" | "completed") {
        return Err(REFUSED);
    }
    let figures = figures(ctx, user, change, &new.asked).await?;
    if figures.already_released {
        return Err(REFUSED);
    }
    let proposal: Vec<&String> = figures
        .required_documents
        .iter()
        .filter(|name| !figures.required_documents_when_bonded.contains(name))
        .collect();
    let Value::Object(metadata) = json!({
        "held_at_proposal": figures.held.to_string(),
        "percent_of_held": figures.percent_of_held.map(|percent| percent.to_string()),
        "open_items_value": figures.open_items_value.to_string(),
        "open_items_source": figures.open_items_source,
        "rule_source": figures.rule_source,
        "statute_reference": figures.statute_reference,
        "required_documents": proposal,
        "required_documents_when_bonded": figures.required_documents_when_bonded,
        "notes": new.notes,
    }) else {
        return Err(REFUSED);
    };
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_contracts_retention_release (id, created_at, updated_at, contract_id, event, status, amount, \
         withheld_for_open_items, released_on, document_ids, created_by, metadata) \
         SELECT $1, t, t, $2, $3, 'proposed', $4::text::numeric, $5::text::numeric, $6::text::date, '[]'::json, $7, \
         $8::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&contract_id)
    .bind(&figures.event)
    .bind(figures.amount.to_string())
    .bind(figures.withheld_for_open_items.to_string())
    .bind(&new.released_on)
    .bind(&user.id)
    .bind(json::dumps(&Value::Object(metadata.clone())))
    .execute(change.db())
    .await?;
    let events = Events::Send(vec![Event {
        name: "contracts.retention.release_proposed",
        source_module: "contracts",
        object: format!("retention_release:{id}"),
        data: json!({
            "contract_id": contract_id,
            "release_id": id,
            "event": figures.event,
            "amount": figures.amount.to_string(),
            "actor": user.id,
        }),
    }]);
    Ok(Made { id, figures, metadata, events })
}

/// `RetentionReleaseApprove`
pub struct Approval {
    documents: Vec<String>,
}

impl Input for Approval {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("period_started_on", exact_day)?.sent().flatten().is_some() {
            return Err(Stop::Forward("a lien period recorded with the approval"));
        }
        Ok(Self { documents: fields.get("document_ids", list(0, 2000, id))?.or(Vec::new())? })
    }
}

/// `approve_retention_release` for an event no lien period runs before. The amount of a proposed release
/// is part of what it is measured against, so only a missing document can block it, which Python tells.
async fn approve(ctx: Ctx, user: Principal, sent: Approval, mut change: Change) -> Result<Written, Stop> {
    let release = locked(&ctx, &user, &mut change, "oe_contracts_retention_release", "release_id").await?;
    let row: Release = stored(&mut change, RELEASE, &release).await?;
    if row.status != "proposed" || !EVENTS.contains(&row.event.as_str()) {
        return Err(REFUSED);
    }
    let contract_id = row.contract_id.0.clone();
    let mut documents: Vec<String> = Vec::new();
    for document in row.document_ids.0.iter().chain(&sent.documents) {
        if !documents.contains(document) {
            documents.push(document.clone());
        }
    }
    let registered: Vec<(Id, String)> =
        sqlx::query_as("SELECT id, doc_role FROM oe_contracts_document WHERE contract_id = $1")
            .bind(&contract_id)
            .fetch_all(change.db())
            .await
            .map_err(failed)?;
    let mut attached = Vec::with_capacity(documents.len());
    for document in &documents {
        let (_, role) = registered.iter().find(|(id, _)| id.0 == *document).ok_or(REFUSED)?;
        attached.push(role.as_str());
    }
    let mut metadata = row.metadata.0.clone();
    let mut required = names(metadata.get("required_documents"))?;
    let bonded: bool = sqlx::query_scalar(BONDED).bind(&contract_id).fetch_one(change.db()).await.map_err(failed)?;
    if bonded {
        required.extend(names(metadata.get("required_documents_when_bonded"))?);
    }
    if required.iter().any(|role| !attached.contains(&role.as_str())) {
        return Err(REFUSED);
    }
    let now: String = sqlx::query_scalar(NOW).fetch_one(change.db()).await.map_err(failed)?;
    metadata.insert("approved_by".to_owned(), json!(user.id));
    metadata.insert("approved_at".to_owned(), json!(now));
    let listed = Value::Array(documents.into_iter().map(Value::String).collect());
    let mut update = Update::new("oe_contracts_retention_release");
    update.put("status", "approved", "");
    update.put("document_ids", json::dumps(&listed), "::text::json");
    update.put("metadata", json::dumps(&Value::Object(metadata)), "::text::json");
    update.run(&release, change.db()).await?;
    let row: Release = stored(&mut change, RELEASE, &release).await?;
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, UNLOGGED, Events::Silent("and publishes no event")))
}
