//! One scorecard: what it shows, the change of its ratings, the decision and the outcome.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Refusal, Reply, Rule, State, Stop,
    Texts, Update, Written,
    body::{flag, id, one_of, text, whole as integer},
    json, moment, new_id, projects,
    stored::{Id, Record, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::{FromRow, PgConnection};

use crate::{BEST, CRITERIA, score, whole};

type Object = Map<String, Value>;

const SILENT_EVENTS: Events = Events::Silent("Python publishes nothing about a scorecard");
const OWN_TRAIL: History = History::Silent("the trail of a scorecard is a table of its own");
const WORDED: Stop = Stop::Forward("a conflict or a broken rule that Python words");
const TEXTS: &str = "core/validation/messages";

pub fn declare(module: Module) -> Module {
    let read = Access::NoProject { permission: Some("bid_no_bid.read"), reason: "the project of the tender" };
    let write = Access::NoProject { permission: Some("bid_no_bid.write"), reason: "the project of the scorecard" };
    let decide = Access::NoProject { permission: Some("bid_no_bid.decide"), reason: "the project of the scorecard" };
    module
        .get("open_scorecard", "/api/v1/bid-no-bid/tenders/{tender_id}/scorecard", read, State::On, open)
        .write_body(
            "update_scorecard",
            Method::PATCH,
            "/api/v1/bid-no-bid/scorecards/{card_id}",
            write,
            State::On,
            update,
        )
        .write_body(
            "record_decision",
            Method::POST,
            "/api/v1/bid-no-bid/scorecards/{card_id}/decision",
            decide,
            State::On,
            decision,
        )
        .write_body(
            "record_outcome",
            Method::PUT,
            "/api/v1/bid-no-bid/scorecards/{card_id}/outcome",
            decide,
            State::On,
            outcome,
        )
}

#[derive(FromRow)]
struct Card {
    id: Id,
    project_id: Id,
    tender_id: Id,
    opportunity_id: Option<Id>,
    weights: Stored<Option<Record>>,
    scores: Stored<Option<Record>>,
    notes: Stored<Option<Record>>,
    threshold: i32,
    decision: String,
    decision_reason: String,
    decided_by: Option<String>,
    decided_at: Option<String>,
    version: i32,
}

macro_rules! card {
    ($rest:literal) => {
        concat!(
            "SELECT id, project_id, tender_id, opportunity_id, weights::text AS weights, scores::text AS scores, \
             notes::text AS notes, threshold, decision, decision_reason, decided_by, ",
            moment!("decided_at"),
            " AS decided_at, version FROM oe_bid_no_bid_scorecard WHERE ",
            $rest
        )
    };
}

#[derive(FromRow)]
struct Entry {
    id: Id,
    solicitation_id: Option<Id>,
    outcome: String,
    notes: String,
}

const ENTRY: &str = "SELECT id, solicitation_id, outcome, notes FROM oe_win_loss_entry WHERE tender_id = $1";

#[derive(FromRow, Serialize)]
struct Logged {
    id: Id,
    user_name: String,
    kind: String,
    message: String,
    params: Stored<Value>,
    created_at: String,
}

const LOG: &str = concat!(
    "SELECT id, user_name, kind, message, params::text AS params, ",
    moment!("created_at"),
    " AS created_at FROM oe_bid_no_bid_event WHERE scorecard_id = $1 ORDER BY created_at DESC LIMIT 100"
);

#[derive(Serialize)]
struct Finding {
    rule_id: &'static str,
    severity: &'static str,
    message: String,
    element_ref: Option<&'static str>,
    details: Map<String, Value>,
}

#[derive(Serialize)]
struct Shown {
    id: Id,
    project_id: Id,
    tender_id: Id,
    tender_name: String,
    opportunity_id: Option<Id>,
    weights: Map<String, Value>,
    scores: Map<String, Value>,
    notes: Map<String, Value>,
    threshold: i32,
    score: Option<String>,
    recommendation: &'static str,
    decision: String,
    decision_reason: String,
    decided_by_name: String,
    decided_at: Option<String>,
    outcome: String,
    outcome_note: String,
    version: i32,
    findings: Vec<Finding>,
    events: Vec<Logged>,
}

/// `clean_weights` and `clean_scores`: every criterion in its order.
fn cleaned(card: &Card) -> Result<(Object, Object), Stop> {
    let (mut weights, mut scores) = (Map::new(), Map::new());
    for (name, usual) in CRITERIA {
        let weight = whole(card.weights.0.as_ref().and_then(|map| map.get(name)))?.unwrap_or(usual);
        weights.insert(name.to_owned(), weight.into());
        let rating = whole(card.scores.0.as_ref().and_then(|map| map.get(name)))?;
        scores.insert(name.to_owned(), rating.map_or(Value::Null, Value::from));
    }
    Ok((weights, scores))
}

/// The score as it is written, and what it says to do.
fn computed(
    weights: &Map<String, Value>,
    scores: &Map<String, Value>,
    threshold: i32,
) -> Result<(Option<String>, &'static str), Stop> {
    let as_record = |map: &Map<String, Value>| map.iter().map(|(k, v)| (k.clone(), v.clone())).collect::<Record>();
    let Some(points) = score(&as_record(weights), &as_record(scores))? else {
        return Ok((None, ""));
    };
    let least = oe_core::num::Num::new(u64::from(threshold.unsigned_abs()).into(), 0);
    let bid = threshold <= 0 || points.compare(least)?.is_ge();
    Ok((Some(points.to_string()), if bid { "bid" } else { "no_bid" }))
}

fn note<'a>(notes: &'a Map<String, Value>, name: &str) -> Result<&'a str, Stop> {
    match notes.get(name) {
        None => Ok(""),
        Some(Value::String(text)) => Ok(text),
        Some(_) => Err(Stop::Forward("a note that is no text")),
    }
}

/// The rules of the set `bid_no_bid`, `validators.py` of the module, in the language of the answer.
struct Judged<'a> {
    weights: &'a Map<String, Value>,
    scores: &'a Map<String, Value>,
    notes: &'a Map<String, Value>,
    recommendation: &'a str,
    decision: &'a str,
    reason: &'a str,
}

fn worded(texts: &Texts, rule: &str, values: &[(&str, &str)]) -> Result<String, Stop> {
    texts.say(&format!("{rule}.fail"), values)
}

fn judged(ctx: &Ctx, card: &Judged) -> Result<Vec<Finding>, Stop> {
    ctx.state.runs_as_shipped("bid_no_bid")?;
    let texts = ctx.texts(TEXTS)?;
    let finding = |rule_id, severity, message, element_ref| Finding {
        rule_id,
        severity,
        message,
        element_ref,
        details: Map::new(),
    };
    let about = |rule: &str, criterion: &str| -> Result<String, Stop> {
        let name = texts.say(&format!("bid_no_bid.criteria.{criterion}"), &[])?;
        worded(&texts, rule, &[("criterion", &name)])
    };
    let mut found = Vec::new();

    let values: Vec<i64> = CRITERIA.iter().filter_map(|(name, _)| card.weights.get(*name)?.as_i64()).collect();
    let total: i128 = values.iter().map(|value| i128::from(*value)).sum();
    if !(values.len() == CRITERIA.len() && values.iter().all(|value| *value >= 0) && total == 100) {
        let message = worded(&texts, "bid_no_bid.weights_sum_100", &[("total", &total.to_string())])?;
        let mut broken = finding("bid_no_bid.weights_sum_100", "error", message, None);
        broken.details.insert("total".into(), i64::try_from(total).map_err(|_| WORDED)?.into());
        found.push(broken);
    }
    let rating = |name: &str| card.scores.get(name).and_then(Value::as_i64);
    for (name, _) in CRITERIA {
        if !rating(name).is_some_and(|value| value >= 1 && u128::from(value.unsigned_abs()) <= BEST) {
            let rule = "bid_no_bid.all_criteria_rated";
            found.push(finding(rule, "error", about(rule, name)?, Some(name)));
        }
    }
    let overrides =
        !card.decision.is_empty() && !card.recommendation.is_empty() && card.decision != card.recommendation;
    if overrides && py_strip(card.reason).is_empty() {
        let rule = "bid_no_bid.override_has_reason";
        found.push(finding(rule, "error", worded(&texts, rule, &[])?, None));
    }
    for (name, _) in CRITERIA {
        if rating(name) == Some(1) && py_strip(note(card.notes, name)?).is_empty() {
            let rule = "bid_no_bid.low_rating_has_note";
            found.push(finding(rule, "warning", about(rule, name)?, Some(name)));
        }
    }
    Ok(found)
}

/// `_user_name`
async fn user_name(db: &mut PgConnection, user: Option<&str>) -> Result<String, Stop> {
    let Some(user) = user.filter(|user| !user.is_empty()) else {
        return Ok(String::new());
    };
    let found: Option<(Option<String>, String)> =
        sqlx::query_as("SELECT full_name, email FROM oe_users_user WHERE id = $1")
            .bind(user)
            .fetch_optional(db)
            .await?;
    Ok(found.map_or_else(String::new, |(name, email)| name.filter(|name| !name.is_empty()).unwrap_or(email)))
}

async fn tender_name(db: &mut PgConnection, tender: &str) -> Result<(String, String), Stop> {
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, name FROM oe_tendering_package WHERE id = $1")
            .bind(tender)
            .fetch_optional(db)
            .await?;
    found.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Tender not found").into())
}

/// `view`. `added` is the event of this request: Python still holds it as written, its params in the
/// order they were given.
async fn view(ctx: &Ctx, db: &mut PgConnection, card: Card, added: Option<(String, Value)>) -> Result<Shown, Stop> {
    let (weights, scores) = cleaned(&card)?;
    let (points, recommendation) = computed(&weights, &scores, card.threshold)?;
    let (_, tender_name) = tender_name(db, &card.tender_id.0).await?;
    let stored = card.notes.0.clone().unwrap_or_default();
    let mut notes = Map::new();
    for (name, value) in &stored {
        if !value.is_string() {
            return Err(Stop::Forward("a note that is no text"));
        }
        notes.insert(name.clone(), value.clone());
    }
    let findings = judged(
        ctx,
        &Judged {
            weights: &weights,
            scores: &scores,
            notes: &notes,
            recommendation,
            decision: &card.decision,
            reason: &card.decision_reason,
        },
    )?;
    let mut events: Vec<Logged> = sqlx::query_as(LOG).bind(&card.id.0).fetch_all(&mut *db).await.map_err(failed)?;
    if let Some((added, params)) = added
        && let Some(event) = events.iter_mut().find(|event| event.id.0 == added)
    {
        event.params = Stored::sent(params)?;
    }
    let entry: Option<Entry> = sqlx::query_as(ENTRY).bind(&card.tender_id.0).fetch_optional(&mut *db).await?;
    let (outcome, outcome_note) = match entry {
        Some(entry) => {
            let ended = matches!(entry.outcome.as_str(), "won" | "lost" | "withdrawn");
            (if ended { entry.outcome } else { String::new() }, entry.notes)
        }
        None => (String::new(), String::new()),
    };
    let decided_by_name = user_name(db, card.decided_by.as_deref()).await?;
    Ok(Shown {
        id: card.id,
        project_id: card.project_id,
        tender_id: card.tender_id,
        tender_name,
        opportunity_id: card.opportunity_id,
        weights,
        scores,
        notes,
        threshold: card.threshold,
        score: points,
        recommendation,
        decision: card.decision,
        decision_reason: card.decision_reason,
        decided_by_name,
        decided_at: card.decided_at,
        outcome,
        outcome_note,
        version: card.version,
        findings,
        events,
    })
}

async fn open(ctx: Ctx, user: Principal) -> Outcome {
    let tender = ctx.id("tender_id")?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    let (project, _) = tender_name(&mut db, tender).await?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let card: Option<Card> =
        sqlx::query_as(card!("tender_id = $1")).bind(tender).fetch_optional(&mut *db).await.map_err(failed)?;
    let card = card.ok_or(Stop::Forward("the first opening makes the card"))?;
    Reply::json(&view(&ctx, &mut db, card, None).await?)
}

/// The card of the path, locked, for a user of its project.
async fn held(ctx: &Ctx, user: &Principal, change: &mut Change, version: Option<i64>) -> Result<Card, Stop> {
    let id = ctx.id("card_id")?;
    let found: Option<Card> = sqlx::query_as(card!("id = $1 FOR NO KEY UPDATE"))
        .bind(id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let card = found.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Scorecard not found"))?;
    projects::check(&ctx.pool, &card.project_id.0, user, Rule::Shared).await?;
    if version.is_some_and(|version| version != i64::from(card.version)) {
        return Err(WORDED);
    }
    Ok(card)
}

/// `_log`
async fn log(
    change: &mut Change,
    user: &Principal,
    card: &str,
    kind: &'static str,
    message: &str,
    params: Value,
) -> Result<(String, Value), Stop> {
    let id = new_id();
    let name = user_name(change.db(), Some(&user.id)).await?;
    sqlx::query(
        "INSERT INTO oe_bid_no_bid_event (id, created_at, updated_at, scorecard_id, user_id, user_name, kind, \
         message, params) SELECT $1, now, now, $2, $3, $4, $5, $6, $7::text::json FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(card)
    .bind(&user.id)
    .bind(name)
    .bind(kind)
    .bind(message)
    .bind(json::dumps(&params))
    .execute(change.db())
    .await?;
    Ok((id, params))
}

/// Write the card, read it again and answer with it.
async fn answer(
    ctx: &Ctx,
    mut change: Change,
    update: Option<Update>,
    id: &str,
    added: Option<(String, Value)>,
) -> Result<Written, Stop> {
    if let Some(update) = update {
        update.run(id, change.db()).await?;
    }
    let card: Card = sqlx::query_as(card!("id = $1")).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let shown = view(ctx, change.db(), card, added).await?;
    Ok(change.done(Reply::json(&shown)?, OWN_TRAIL, SILENT_EVENTS))
}

/// A map whose keys are criteria and whose values the schema takes. `None` when unsure.
fn of_criteria(fits: impl Fn(&Value) -> bool) -> impl Fn(&Value) -> Option<Map<String, Value>> {
    move |value| {
        let map = value.as_object()?;
        let known = |name: &String| CRITERIA.iter().any(|(criterion, _)| criterion == name);
        map.iter().all(|(name, value)| known(name) && fits(value)).then(|| map.clone())
    }
}

fn within(value: &Value, least: i64, most: i64) -> bool {
    value.as_i64().is_some_and(|number| (least..=most).contains(&number))
}

struct Ratings {
    weights: Option<Map<String, Value>>,
    scores: Option<Map<String, Value>>,
    notes: Option<Map<String, Value>>,
    threshold: Option<i64>,
    opportunity: Option<String>,
    clear_opportunity: bool,
    version: Option<i64>,
}

impl Input for Ratings {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let short = |value: &Value| value.as_str().is_some_and(|text| text.chars().count() <= 500);
        Ok(Self {
            weights: fields.get("weights", of_criteria(|v| within(v, 0, 100)))?.optional(),
            scores: fields.get("scores", of_criteria(|v| v.is_null() || within(v, 1, 5)))?.optional(),
            notes: fields.get("notes", of_criteria(short))?.optional(),
            threshold: fields.get("threshold", integer(1, 100))?.optional(),
            opportunity: fields.get("opportunity_id", id)?.optional(),
            clear_opportunity: fields.get("clear_opportunity", flag)?.or(false)?,
            version: fields.get("version", integer(i64::MIN, i64::MAX))?.optional(),
        })
    }
}

async fn update(ctx: Ctx, user: Principal, sent: Ratings, mut change: Change) -> Result<Written, Stop> {
    let card = held(&ctx, &user, &mut change, sent.version).await?;
    let id = card.id.0.clone();
    let (mut weights, mut scores) = cleaned(&card)?;
    let mut changes = Vec::new();
    let mut update = Update::new("oe_bid_no_bid_scorecard");
    if let Some(new) = sent.weights {
        weights.extend(new);
        update.put("weights", json::dumps(&Value::Object(weights.clone())), "::text::json");
        changes.push("weights");
    }
    if let Some(new) = sent.scores {
        scores.extend(new);
        update.put("scores", json::dumps(&Value::Object(scores.clone())), "::text::json");
        changes.push("ratings");
    }
    // Python shows the merged notes in the order it holds them: the stored ones, then the new keys.
    let mut held_notes = None;
    if let Some(new) = sent.notes {
        let mut notes: Map<String, Value> = card.notes.0.clone().unwrap_or_default().into_iter().collect();
        for (name, value) in new {
            notes.insert(name, py_strip(value.as_str().unwrap_or_default()).into());
        }
        update.put("notes", json::dumps(&Value::Object(notes.clone())), "::text::json");
        held_notes = Some(notes);
        changes.push("notes");
    }
    let mut threshold = card.threshold;
    if let Some(new) = sent.threshold.filter(|new| *new != i64::from(card.threshold)) {
        threshold = i32::try_from(new).map_err(|_| Stop::Forward("a threshold out of range"))?;
        update.put("threshold", threshold, "");
        changes.push("threshold");
    }
    let linked = card.opportunity_id.as_ref().map(|linked| linked.0.as_str());
    if sent.clear_opportunity && linked.is_some() {
        update.put("opportunity_id", None::<String>, "");
        changes.push("CRM link");
    } else if let Some(new) = sent.opportunity.filter(|new| Some(new.as_str()) != linked) {
        let project: Option<Option<String>> =
            sqlx::query_scalar("SELECT project_id FROM oe_crm_opportunity WHERE id = $1")
                .bind(&new)
                .fetch_optional(change.db())
                .await?;
        if !project.is_some_and(|project| project.is_none_or(|project| project == card.project_id.0)) {
            return Err(Refusal::new(StatusCode::NOT_FOUND, "Opportunity not found").into());
        }
        update.put("opportunity_id", new, "");
        changes.push("CRM link");
    }
    if changes.is_empty() {
        let shown = view(&ctx, change.db(), card, None).await?;
        return Ok(change.done(Reply::json(&shown)?, History::Silent("nothing changed"), SILENT_EVENTS));
    }
    update.put("version", card.version + 1, "");
    let (points, _) = computed(&weights, &scores, threshold)?;
    let message = format!("Changed {}; score {}", changes.join(", "), points.as_deref().unwrap_or("incomplete"));
    let mut params = Map::new();
    if let Some(points) = points {
        params.insert("score".into(), points.into());
    }
    params.insert("threshold".into(), threshold.into());
    let added = log(&mut change, &user, &id, "updated", &message, Value::Object(params)).await?;
    update.run(&id, change.db()).await?;
    let again: Card = sqlx::query_as(card!("id = $1")).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let mut shown = view(&ctx, change.db(), again, Some(added)).await?;
    if let Some(notes) = held_notes {
        shown.notes = notes;
    }
    Ok(change.done(Reply::json(&shown)?, OWN_TRAIL, SILENT_EVENTS))
}

struct Decided {
    decision: String,
    reason: String,
    version: Option<i64>,
}

impl Input for Decided {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            decision: fields.get("decision", one_of(&["bid", "no_bid"]))?.required()?,
            reason: fields.get("reason", text(0, 2000))?.or(String::new())?,
            version: fields.get("version", integer(i64::MIN, i64::MAX))?.optional(),
        })
    }
}

async fn decision(ctx: Ctx, user: Principal, sent: Decided, mut change: Change) -> Result<Written, Stop> {
    let card = held(&ctx, &user, &mut change, sent.version).await?;
    let id = card.id.0.clone();
    let reason = py_strip(&sent.reason).to_owned();
    let (weights, scores) = cleaned(&card)?;
    let (points, recommendation) = computed(&weights, &scores, card.threshold)?;
    let notes: Map<String, Value> = card.notes.0.clone().unwrap_or_default().into_iter().collect();
    let found = judged(
        &ctx,
        &Judged {
            weights: &weights,
            scores: &scores,
            notes: &notes,
            recommendation,
            decision: &sent.decision,
            reason: &reason,
        },
    )?;
    if found.iter().any(|finding| finding.severity == "error") {
        return Err(WORDED);
    }
    if sent.decision != "bid" {
        sqlx::query(
            "UPDATE oe_win_loss_entry SET outcome = 'pending', version = version + 1, updated_at = clock_timestamp() \
             WHERE tender_id = $1 AND outcome <> 'pending' AND solicitation_id IS NULL",
        )
        .bind(&card.tender_id.0)
        .execute(change.db())
        .await?;
    }
    let verb = if !card.decision.is_empty() && card.decision != sent.decision { "Changed decision" } else { "Decided" };
    let message =
        format!("{verb}: {} at score {}", sent.decision.replace('_', "-"), points.as_deref().unwrap_or("None"));
    let mut params = Map::new();
    params.insert("decision".into(), sent.decision.clone().into());
    params.insert("previous".into(), card.decision.clone().into());
    if let Some(points) = points {
        params.insert("score".into(), points.into());
    }
    params.insert("recommendation".into(), recommendation.into());
    params.insert("threshold".into(), card.threshold.into());
    params.insert("reason".into(), reason.clone().into());
    sqlx::query("UPDATE oe_bid_no_bid_scorecard SET decided_at = clock_timestamp() WHERE id = $1")
        .bind(&id)
        .execute(change.db())
        .await?;
    let mut update = Update::new("oe_bid_no_bid_scorecard");
    update.put("decision", sent.decision, "");
    update.put("decision_reason", reason, "");
    update.put("decided_by", user.id.clone(), "");
    update.put("version", card.version + 1, "");
    let added = log(&mut change, &user, &id, "decided", &message, Value::Object(params)).await?;
    answer(&ctx, change, Some(update), &id, Some(added)).await
}

struct Ended {
    outcome: String,
    note: String,
    version: Option<i64>,
}

impl Input for Ended {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            outcome: fields.get("outcome", one_of(&["", "won", "lost", "withdrawn"]))?.required()?,
            note: fields.get("note", text(0, 2000))?.or(String::new())?,
            version: fields.get("version", integer(i64::MIN, i64::MAX))?.optional(),
        })
    }
}

async fn outcome(ctx: Ctx, user: Principal, sent: Ended, mut change: Change) -> Result<Written, Stop> {
    let card = held(&ctx, &user, &mut change, sent.version).await?;
    let id = card.id.0.clone();
    if card.decision != "bid" {
        return Err(WORDED);
    }
    let ended = if sent.outcome.is_empty() { "pending" } else { sent.outcome.as_str() };
    let note = py_strip(&sent.note).to_owned();
    let entry: Option<Entry> = sqlx::query_as(
        "SELECT id, solicitation_id, outcome, notes FROM oe_win_loss_entry WHERE tender_id = $1 FOR UPDATE",
    )
    .bind(&card.tender_id.0)
    .fetch_optional(change.db())
    .await?;
    if let Some(entry) = entry {
        if entry.solicitation_id.is_some() && entry.outcome != ended {
            return Err(WORDED);
        }
        sqlx::query(
            "UPDATE oe_win_loss_entry SET outcome = $2, notes = CASE WHEN $3 = '' THEN notes ELSE $3 END, \
             version = version + 1, updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(&entry.id.0)
        .bind(ended)
        .bind(&note)
        .execute(change.db())
        .await?;
    } else {
        let (_, title) = tender_name(change.db(), &card.tender_id.0).await?;
        let made = sqlx::query(
            "INSERT INTO oe_win_loss_entry (id, created_at, updated_at, title, client_name, trade, project_id, \
             tender_id, outcome, currency, our_price, notes, version, created_by, metadata) \
             SELECT $1, now, now, $2, '', '', $3, $4, $5, '', 0, $6, 1, $7, '{}' FROM clock_timestamp() now \
             ON CONFLICT DO NOTHING",
        )
        .bind(new_id())
        .bind(title)
        .bind(&card.project_id.0)
        .bind(&card.tender_id.0)
        .bind(ended)
        .bind(&note)
        .bind(&user.id)
        .execute(change.db())
        .await?;
        if made.rows_affected() == 0 {
            return Err(Stop::Forward("an entry made at the same time"));
        }
    }
    let shown_as = if sent.outcome.is_empty() { "cleared" } else { sent.outcome.as_str() };
    let message = format!("Outcome: {shown_as}");
    let mut params = Map::new();
    params.insert("outcome".into(), sent.outcome.clone().into());
    params.insert("note".into(), note.into());
    let mut update = Update::new("oe_bid_no_bid_scorecard");
    update.put("version", card.version + 1, "");
    let added = log(&mut change, &user, &id, "outcome", &message, Value::Object(params)).await?;
    answer(&ctx, change, Some(update), &id, Some(added)).await
}
