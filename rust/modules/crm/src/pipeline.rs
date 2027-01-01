//! A deal on its way: made from a lead, changed, moved to another stage, scored and lost.
//!
//! Python publishes these events beside the transaction. Here they go out with the commit.

use std::collections::HashMap;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{id, one_of, record, stripped, text, whole},
    new_id,
    num::Num,
    stored::failed,
};
use serde_json::{Map, Value, json};
use sqlx::FromRow;
use time::OffsetDateTime;

use crate::{
    OPPORTUNITY,
    deals::day,
    generated::OpportunityResponse,
    write::{
        DEAL_STATUSES, bad, close_date, currency, filled, iso_now, missing, money, percent, put, source, texts_json,
        words,
    },
};

const TRANSLATED: Stop = Stop::Forward("Python translates this refusal");

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the records of a customer belong to no project, and the project of a deal is stored as sent",
    };
    let deal = "/api/v1/crm/opportunities/{opportunity_id}";
    module
        .write_body(
            "convert_lead",
            Method::POST,
            "/api/v1/crm/leads/{lead_id}/convert",
            of("crm.convert_lead"),
            State::On,
            convert_lead,
        )
        .write_body("update_opportunity", Method::PATCH, deal, of("crm.update"), State::On, update_opportunity)
        .write_body(
            "move_stage",
            Method::POST,
            "/api/v1/crm/opportunities/{opportunity_id}/move-stage",
            of("crm.move_stage"),
            State::On,
            move_stage,
        )
        .write_body(
            "lose_opportunity",
            Method::POST,
            "/api/v1/crm/opportunities/{opportunity_id}/lose",
            of("crm.lose_opportunity"),
            State::On,
            lose_opportunity,
        )
        .write_body(
            "score_opportunity",
            Method::POST,
            "/api/v1/crm/opportunities/{opportunity_id}/score",
            of("crm.update"),
            State::On,
            score_opportunity,
        )
}

fn told(change: Change, reply: Reply, events: Vec<Event>) -> Written {
    let history = History::Silent("Python keeps no history of this change");
    let events = if events.is_empty() { Events::Silent("nor does it publish an event") } else { Events::Send(events) };
    change.done(reply, history, events)
}

fn event(name: &'static str, object: String, data: Value) -> Event {
    Event { name, source_module: "crm", object, data }
}

/// `compute_weighted_value`
fn weighted(value: Num, percent: i64) -> Result<Num, Stop> {
    let percent = Num::new(percent.clamp(0, 100).unsigned_abs().into(), 0);
    value.times(percent)?.over(Num::HUNDRED)?.round(2)
}

/// A deal as it is when it is locked.
#[derive(FromRow)]
struct Held {
    status: String,
    stage: String,
    account: String,
    value: String,
    percent: i32,
}

impl Held {
    fn worth(&self) -> Result<Num, Stop> {
        Num::read(&self.value)?.ok_or(Stop::Forward("a value that is no number"))
    }
}

async fn held(change: &mut Change, id: &str) -> Result<Held, Stop> {
    let found: Option<Held> = sqlx::query_as(
        "SELECT status::text AS status, stage_id::text AS stage, account_id::text AS account, \
         estimated_value::text AS value, probability_percent AS percent \
         FROM oe_crm_opportunity WHERE id = $1 FOR NO KEY UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    found.ok_or_else(|| missing("Opportunity not found"))
}

async fn deal_row(change: &mut Change, id: &str) -> Result<OpportunityResponse, Stop> {
    sqlx::query_as(OPPORTUNITY).bind(id).fetch_one(change.db()).await.map_err(failed)
}

/// Whether the stage closes a deal, and its default probability. None: no such stage.
async fn stage(change: &mut Change, id: &str) -> Result<Option<(bool, i32)>, Stop> {
    Ok(sqlx::query_as(
        "SELECT is_final AND (is_won OR is_lost), default_probability_percent \
         FROM oe_crm_pipeline_stage WHERE id = $1 FOR SHARE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?)
}

/// `_record_stage_change`: the time in the stage before counts from the last row of the history.
async fn moved(change: &mut Change, user: &Principal, deal: &str, from: &str, to: &str) -> Result<Event, Stop> {
    let now = iso_now(change).await?;
    sqlx::query(
        "INSERT INTO oe_crm_opportunity_stage_history (id, created_at, updated_at, opportunity_id, from_stage_id, \
         to_stage_id, changed_at, changed_by, duration_in_previous_seconds) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, (floor(extract(epoch FROM t)) - (SELECT \
         floor(extract(epoch FROM h.created_at)) FROM oe_crm_opportunity_stage_history h \
         WHERE h.opportunity_id = $2 ORDER BY h.created_at DESC LIMIT 1))::integer FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(deal)
    .bind(from)
    .bind(to)
    .bind(now)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let data = json!({
        "opportunity_id": deal,
        "from_stage_id": from,
        "to_stage_id": to,
        "changed_by": user.id,
    });
    Ok(event("crm.opportunity.stage_changed", format!("opportunity:{deal}"), data))
}

pub(crate) struct Conversion {
    account: Option<String>,
    title: String,
    value: Num,
    currency: String,
    close: Option<String>,
    stage: Option<String>,
    probability: i64,
    description: String,
}

impl Input for Conversion {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            account: fields.get("account_id", id)?.optional(),
            title: fields.get("title", stripped(1, 500))?.required()?,
            value: fields.get("estimated_value", money)?.or(Num::ZERO)?,
            currency: fields.get("currency", currency)?.or(String::new())?,
            close: fields.get("expected_close_date", close_date)?.optional(),
            stage: fields.get("stage_id", id)?.optional(),
            probability: fields.get("probability_percent", percent)?.or(0)?,
            description: fields.get("description", stripped(0, 10_000))?.or(String::new())?,
        })
    }
}

#[derive(FromRow)]
struct Lead {
    status: String,
    account: Option<String>,
    source: String,
    assigned: Option<String>,
}

async fn convert_lead(ctx: Ctx, user: Principal, new: Conversion, mut change: Change) -> Result<Written, Stop> {
    let lead_id = ctx.id("lead_id")?;
    let lead: Option<Lead> = sqlx::query_as(
        "SELECT status::text AS status, account_id::text AS account, source::text AS source, \
         assigned_to::text AS assigned FROM oe_crm_lead WHERE id = $1 FOR NO KEY UPDATE",
    )
    .bind(lead_id)
    .fetch_optional(change.db())
    .await?;
    let lead = lead.ok_or_else(|| missing("Lead not found"))?;
    if lead.status != "qualified" {
        return Err(bad("Only qualified leads can be converted"));
    }
    let account = new
        .account
        .or(lead.account)
        .ok_or_else(|| bad("crm.convert_needs_account: pick an account to convert this lead into a deal"))?;
    let stage_id = match new.stage {
        Some(stage) => Some(stage),
        None => {
            sqlx::query_scalar(
                "SELECT id::text FROM oe_crm_pipeline_stage WHERE NOT is_final ORDER BY display_order LIMIT 1",
            )
            .fetch_optional(change.db())
            .await?
        }
    };
    let stage_id = stage_id.ok_or_else(|| bad("Invalid stage_id for new opportunity"))?;
    let (closing, _) =
        stage(&mut change, &stage_id).await?.ok_or_else(|| bad("Invalid stage_id for new opportunity"))?;
    if closing {
        return Err(TRANSLATED);
    }
    let known: Option<String> = sqlx::query_scalar("SELECT id::text FROM oe_crm_account WHERE id = $1 FOR SHARE")
        .bind(&account)
        .fetch_optional(change.db())
        .await?;
    if known.is_none() {
        return Err(bad("Invalid account_id for new opportunity"));
    }
    let weighted = weighted(new.value, new.probability)?;
    let deal = new_id();
    sqlx::query(
        "INSERT INTO oe_crm_opportunity (id, created_at, updated_at, account_id, title, description, \
         estimated_value, currency, expected_close_date, probability_percent, stage_id, weighted_value, source, \
         owner_user_id, status, notes, competitor_names) \
         SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6, $7, $8, $9, $10::text::numeric, $11, $12, 'open', '', \
         '[]'::json FROM clock_timestamp() t",
    )
    .bind(&deal)
    .bind(&account)
    .bind(new.title)
    .bind(new.description)
    .bind(new.value.to_string())
    .bind(new.currency)
    .bind(new.close)
    .bind(new.probability)
    .bind(&stage_id)
    .bind(weighted.to_string())
    .bind(lead.source)
    .bind(lead.assigned)
    .execute(change.db())
    .await?;
    let now = iso_now(&mut change).await?;
    sqlx::query(
        "UPDATE oe_crm_lead SET status = 'converted', converted_at = $2, converted_opportunity_id = $3, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(lead_id)
    .bind(&now)
    .bind(&deal)
    .execute(change.db())
    .await?;
    sqlx::query(
        "INSERT INTO oe_crm_opportunity_stage_history (id, created_at, updated_at, opportunity_id, to_stage_id, \
         changed_at, changed_by) SELECT $1, t, t, $2, $3, $4, $5 FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(&deal)
    .bind(&stage_id)
    .bind(&now)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&deal_row(&mut change, &deal).await?)?.created();
    let data = json!({
        "lead_id": lead_id,
        "opportunity_id": deal,
        "account_id": account,
        "converted_by": user.id,
    });
    let events = vec![event("crm.lead.converted", format!("lead:{lead_id}"), data)];
    Ok(told(change, reply, events))
}

pub(crate) struct DealSets {
    title: Option<String>,
    description: Option<String>,
    value: Option<Num>,
    currency: Option<String>,
    close: Option<Option<String>>,
    percent: Option<i64>,
    stage: Option<String>,
    source: Option<String>,
    owner: Option<Option<String>>,
    status: Option<String>,
    notes: Option<String>,
    contact: Option<Option<String>>,
    project: Option<Option<String>>,
    competitors: Option<Vec<String>>,
}

impl Input for DealSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            title: filled(fields.get("title", stripped(0, 500))?.sent())?,
            description: filled(fields.get("description", stripped(0, 10_000))?.sent())?,
            value: filled(fields.get("estimated_value", money)?.sent())?,
            currency: filled(fields.get("currency", currency)?.sent())?,
            close: fields.get("expected_close_date", close_date)?.sent(),
            percent: filled(fields.get("probability_percent", percent)?.sent())?,
            stage: filled(fields.get("stage_id", id)?.sent())?,
            source: filled(fields.get("source", source)?.sent())?,
            owner: fields.get("owner_user_id", id)?.sent(),
            status: filled(fields.get("status", one_of(&DEAL_STATUSES))?.sent())?,
            notes: filled(fields.get("notes", stripped(0, 20_000))?.sent())?,
            contact: fields.get("primary_contact_id", id)?.sent(),
            project: fields.get("project_id", id)?.sent(),
            competitors: filled(fields.get("competitor_names", words)?.sent())?,
        })
    }
}

impl DealSets {
    const fn touches_money(&self) -> bool {
        self.value.is_some() || self.percent.is_some() || self.stage.is_some() || self.currency.is_some()
    }
}

async fn update_opportunity(ctx: Ctx, user: Principal, new: DealSets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("opportunity_id")?;
    let deal = held(&mut change, id).await?;
    let current = deal.status.as_str();
    if matches!(current, "won" | "lost" | "abandoned") && new.touches_money() {
        return Err(bad(format!(
            "Cannot edit financial fields of a closed opportunity (status={current}); \
             reopen it or use the dedicated win/lose endpoints"
        )));
    }
    if let Some(target) = new.status.as_deref().filter(|target| *target != current) {
        if current != "open" {
            return Err(bad(format!("Invalid opportunity status transition: {current} → {target}")));
        }
        if matches!(target, "won" | "lost") {
            return Err(bad(format!(
                "Cannot set status '{target}' via update - use the dedicated win/lose endpoint instead"
            )));
        }
    }
    let to = new.stage.clone().filter(|stage| *stage != deal.stage);
    if let Some(to) = &to {
        // Both refusals are translated: no such stage, and a stage that closes the deal.
        if stage(&mut change, to).await?.is_none_or(|(closing, _)| closing) {
            return Err(TRANSLATED);
        }
    }
    let mut update = Update::new("oe_crm_opportunity");
    if new.value.is_some() || new.percent.is_some() {
        let value = match new.value {
            Some(value) => value,
            None => deal.worth()?,
        };
        let share = weighted(value, new.percent.unwrap_or_else(|| deal.percent.into()))?;
        update.put("weighted_value", share.to_string(), "::text::numeric");
    }
    if let Some(value) = new.value {
        update.put("estimated_value", value.to_string(), "::text::numeric");
    }
    if let Some(competitors) = &new.competitors {
        update.put("competitor_names", texts_json(competitors), "::text::json");
    }
    put(&mut update, "title", new.title);
    put(&mut update, "description", new.description);
    put(&mut update, "currency", new.currency);
    put(&mut update, "expected_close_date", new.close);
    put(&mut update, "probability_percent", new.percent);
    put(&mut update, "stage_id", new.stage);
    put(&mut update, "source", new.source);
    put(&mut update, "owner_user_id", new.owner);
    put(&mut update, "status", new.status);
    put(&mut update, "notes", new.notes);
    put(&mut update, "primary_contact_id", new.contact);
    put(&mut update, "project_id", new.project);
    update.run(id, change.db()).await?;
    let mut events = Vec::new();
    if let Some(to) = &to {
        events.push(moved(&mut change, &user, id, &deal.stage, to).await?);
    }
    let reply = Reply::json(&deal_row(&mut change, id).await?)?;
    Ok(told(change, reply, events))
}

pub(crate) struct Move {
    to: String,
    percent: Option<i64>,
}

impl Input for Move {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            to: fields.get("to_stage_id", id)?.required()?,
            percent: fields.get("override_probability_percent", percent)?.optional(),
        })
    }
}

async fn move_stage(ctx: Ctx, user: Principal, new: Move, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("opportunity_id")?;
    let deal = held(&mut change, id).await?;
    if deal.status != "open" {
        return Err(bad(format!("Cannot move stage on a non-open opportunity (status={})", deal.status)));
    }
    if deal.stage == new.to {
        let reply = Reply::json(&deal_row(&mut change, id).await?)?;
        return Ok(told(change, reply, Vec::new()));
    }
    let (closing, default) = stage(&mut change, &new.to).await?.ok_or_else(|| bad("Invalid to_stage_id"))?;
    if closing {
        return Err(bad(
            "Cannot move directly to a final won/lost stage - use the dedicated win/lose endpoint instead",
        ));
    }
    let percent = new.percent.unwrap_or_else(|| default.into());
    let share = weighted(deal.worth()?, percent)?;
    let mut update = Update::new("oe_crm_opportunity");
    update.put("stage_id", new.to.clone(), "");
    update.put("probability_percent", percent, "");
    update.put("weighted_value", share.to_string(), "::text::numeric");
    update.run(id, change.db()).await?;
    let event = moved(&mut change, &user, id, &deal.stage, &new.to).await?;
    let reply = Reply::json(&deal_row(&mut change, id).await?)?;
    Ok(told(change, reply, vec![event]))
}

pub(crate) struct Loss {
    reason: String,
    lost_at: Option<String>,
}

impl Input for Loss {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            reason: fields.get("lost_reason_code", text(1, 64))?.required()?,
            lost_at: fields.get("lost_at", day)?.optional(),
        })
    }
}

async fn lose_opportunity(ctx: Ctx, user: Principal, new: Loss, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("opportunity_id")?;
    let deal = held(&mut change, id).await?;
    if deal.status != "open" {
        return Err(bad(format!("Cannot lose an opportunity with status '{}'", deal.status)));
    }
    let code = &new.reason;
    let loses: Option<bool> = sqlx::query_scalar("SELECT is_loss_reason FROM oe_crm_win_loss_reason WHERE code = $1")
        .bind(code)
        .fetch_optional(change.db())
        .await?;
    match loses {
        None => return Err(bad(format!("Unknown lost_reason_code '{code}'"))),
        Some(false) => return Err(bad(format!("Reason '{code}' is not a loss reason"))),
        Some(true) => {}
    }
    let lost_at = new.lost_at.unwrap_or_else(|| OffsetDateTime::now_utc().date().to_string());
    sqlx::query(
        "UPDATE oe_crm_opportunity SET status = 'lost', lost_at = $2, lost_reason_code = $3, \
         probability_percent = 0, weighted_value = 0, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .bind(&lost_at)
    .bind(code)
    .execute(change.db())
    .await?;
    let data = json!({
        "opportunity_id": id,
        "account_id": deal.account,
        "lost_at": lost_at,
        "lost_reason_code": code,
        "lost_by": user.id,
    });
    let events = vec![event("crm.opportunity.lost", format!("opportunity:{id}"), data)];
    let reply = Reply::json(&deal_row(&mut change, id).await?)?;
    Ok(told(change, reply, events))
}

/// Budget, authority, need and timeline, in this order everywhere.
const PARTS: [&str; 4] = ["budget", "authority", "need", "timeline"];
const WEIGHTS: [i64; 4] = [30, 25, 25, 20];

pub(crate) struct Bant {
    parts: [i64; 4],
    weights: Option<HashMap<&'static str, i64>>,
}

/// A whole number. What else `int()` takes, or refuses in its own words, is Python's.
fn points(value: &Value) -> Option<i64> {
    whole(i64::MIN, i64::MAX)(value).filter(|_| value.is_i64())
}

impl Input for Bant {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut parts = [0; 4];
        for (part, name) in parts.iter_mut().zip(PARTS) {
            *part = fields.get(name, points)?.or(0)?;
        }
        let sent: Option<Map<String, Value>> = fields.get("weights", record)?.optional();
        let weights = match sent {
            None => None,
            Some(sent) => {
                let mut weights = HashMap::new();
                for name in PARTS {
                    if let Some(value) = sent.get(name) {
                        weights.insert(name, points(value).ok_or(Stop::Forward("a weight that is no whole number"))?);
                    }
                }
                Some(weights)
            }
        };
        Ok(Self { parts, weights })
    }
}

impl Bant {
    /// The weights in use: those sent, made to add up to about 100, or the usual ones.
    fn shares(&self) -> [i64; 4] {
        let Some(sent) = &self.weights else { return WEIGHTS };
        let clean = PARTS.map(|name| sent.get(name).map_or(0, |weight| (*weight).clamp(0, 100)));
        let all: i64 = clean.iter().sum();
        if all == 0 {
            return WEIGHTS;
        }
        // `round(x * 100 / all)` goes to the even number from the middle.
        clean.map(|weight| {
            let (whole, rest) = (weight * 100 / all, weight * 100 % all);
            whole + i64::from(rest * 2 > all || (rest * 2 == all && whole % 2 == 1))
        })
    }

    /// The parts within 0 and 100, and a hundred times the total.
    fn total(&self, shares: [i64; 4]) -> ([i64; 4], i64) {
        let parts = self.parts.map(|part| part.clamp(0, 100));
        (parts, parts.iter().zip(shares).map(|(part, share)| part * share).sum())
    }
}

fn band(hundredths: i64) -> &'static str {
    match hundredths {
        9000.. => "hot",
        7000.. => "warm",
        5000.. => "lukewarm",
        _ => "cold",
    }
}

async fn score_opportunity(ctx: Ctx, user: Principal, new: Bant, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("opportunity_id")?;
    let deal = held(&mut change, id).await?;
    let shares = new.shares();
    let (parts, hundredths) = new.total(shares);
    let band = band(hundredths);
    #[allow(clippy::cast_precision_loss)]
    let total = hundredths as f64 / 100.0;
    // As `round(total)`: to the even number from the middle.
    let (whole, rest) = (hundredths / 100, hundredths % 100);
    let percent = (whole + i64::from(rest > 50 || (rest == 50 && whole % 2 == 1))).min(100);
    let share = weighted(deal.worth()?, percent)?;
    let mut update = Update::new("oe_crm_opportunity");
    update.put("probability_percent", percent, "");
    update.put("weighted_value", share.to_string(), "::text::numeric");
    update.run(id, change.db()).await?;
    let [budget, authority, need, timeline] = parts;
    sqlx::query(
        "INSERT INTO oe_crm_activity (id, created_at, updated_at, owner_user_id, account_id, opportunity_id, kind, \
         subject, body) SELECT $1, t, t, $2, $3, $4, 'score', $5, $6 FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(&user.id)
    .bind(&deal.account)
    .bind(id)
    .bind(format!("BANT score: {total:?} ({band})"))
    .bind(format!(
        "Budget={budget} / Authority={authority} / Need={need} / Timeline={timeline} → \
         weighted total {total:?}/100 ({band})."
    ))
    .execute(change.db())
    .await?;
    let mut score = json!({
        "budget": budget,
        "authority": authority,
        "need": need,
        "timeline": timeline,
        "weights": {"budget": shares[0], "authority": shares[1], "need": shares[2], "timeline": shares[3]},
        "total": total,
        "band": band,
    });
    let data = json!({"opportunity_id": id, "score": score, "scored_by": user.id});
    let events = vec![event("crm.opportunity.scored", format!("opportunity:{id}"), data)];
    score["opportunity_id"] = id.into();
    let reply = Reply::json(&score)?;
    Ok(told(change, reply, events))
}

#[cfg(test)]
mod tests {
    use super::{Bant, HashMap, WEIGHTS, band};

    fn bant(parts: [i64; 4], weights: &[(&'static str, i64)]) -> Bant {
        Bant { parts, weights: Some(HashMap::from_iter(weights.iter().copied())) }
    }

    #[test]
    fn shares_as_python() {
        assert_eq!(bant([0; 4], &[]).shares(), WEIGHTS);
        assert_eq!(bant([0; 4], &[("budget", 1), ("need", 1), ("timeline", 1)]).shares(), [33, 0, 33, 33]);
        // 12.5 goes to 12 and 37.5 to 38.
        assert_eq!(bant([0; 4], &[("budget", 1), ("authority", 3), ("need", 4)]).shares(), [12, 38, 50, 0]);
        assert_eq!(bant([0; 4], &[("budget", 500), ("need", -5)]).shares(), [100, 0, 0, 0]);
    }

    #[test]
    fn total_and_band() {
        let score = bant([90, 80, 120, -3], &[]);
        assert_eq!(score.total(WEIGHTS), ([90, 80, 100, 0], 7200));
        assert_eq!([band(8999), band(9000), band(4999), band(5000)], ["warm", "hot", "cold", "lukewarm"]);
    }
}
