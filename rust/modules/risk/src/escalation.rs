//! A risk is escalated once, when it is severe enough or its review is overdue (`risk/escalation.py`).

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::{moment, whole},
    json,
    stored::{Record, failed},
    text::{day, py_strip},
    write::{Event, Update},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

/// Where a risk becomes critical, on the scale from 1 to 25.
pub const THRESHOLD: i32 = 16;
const SEVERITY: &str = "severity";
const REVIEW: &str = "review_lapsed";

macro_rules! judged {
    ($rest:literal) => {
        concat!(
            "SELECT r.id, r.project_id, r.code, r.title, r.probability_score, r.impact_score_cost, r.escalated, ",
            "r.escalation_threshold, r.owner_user_id, r.metadata::text AS metadata, ",
            "r.mitigation_actions::text AS actions FROM oe_risk_register r WHERE ",
            $rest,
            " FOR UPDATE"
        )
    };
}

const ONE: &str = judged!("r.id = $1");
const WAITING: &str = judged!("r.project_id = $1 AND r.escalated IS NOT TRUE");

#[derive(FromRow)]
struct Judged {
    id: String,
    project_id: String,
    code: String,
    title: String,
    probability_score: Option<i32>,
    impact_score_cost: Option<i32>,
    escalated: Option<bool>,
    escalation_threshold: Option<i32>,
    owner_user_id: Option<String>,
    metadata: Option<String>,
    actions: Option<String>,
}

/// The date of the next review, for a column. What Python may read another way is left to it.
fn review(metadata: Option<&str>) -> Result<Option<String>, Stop> {
    let fields: Record = match metadata.map(serde_json::from_str).transpose() {
        Ok(Some(Value::Object(fields))) => fields,
        Ok(_) => return Ok(None),
        Err(_) => return Err(Stop::Forward("metadata of another shape")),
    };
    for key in ["next_review_at", "next_review_date", "review_due_date"] {
        let Some(Value::String(text)) = fields.get(key) else { continue };
        let text = py_strip(text);
        if text.is_empty() {
            continue;
        }
        if day(text).is_some() {
            return Ok(Some(format!("{text}T00:00:00Z")));
        }
        let at = moment(&Value::String(text.to_owned())).ok_or(Stop::Forward("a review date in another form"))?;
        return Ok(Some(at.stored()));
    }
    Ok(None)
}

fn product(chance: Option<i32>, impact: Option<i32>) -> i32 {
    chance.unwrap_or(0).max(0).saturating_mul(impact.unwrap_or(0).max(0))
}

fn action(trigger: &str, product: i32, threshold: i32, now: &str, owner: Option<&str>) -> Value {
    let description = if trigger == REVIEW {
        "Auto-escalated: scheduled review date lapsed. Reassess this risk and update its mitigation plan.".to_owned()
    } else {
        format!(
            "Auto-escalated: severity score {product} reached the escalation threshold ({threshold}). Define and \
             execute a mitigation action for this risk."
        )
    };
    json!({
        "description": description,
        "responsible_id": owner,
        "due_date": null,
        "status": "open",
        "auto_escalation": true,
        "trigger": trigger,
        "created_at": format!("{}+00:00", now.trim_end_matches('Z')),
    })
}

/// The actions with the new one, or nothing when an earlier escalation has left one.
fn extended(stored: Option<&str>, new: Value) -> Result<Option<String>, Stop> {
    let mut actions = match stored.map(serde_json::from_str).transpose() {
        Ok(Some(Value::Array(actions))) => actions,
        Ok(_) => Vec::new(),
        Err(_) => return Err(Stop::Forward("actions of another shape")),
    };
    if actions.iter().any(|action| action.get("auto_escalation") == Some(&Value::Bool(true))) {
        return Ok(None);
    }
    actions.push(new);
    let actions = Value::Array(actions);
    if !oe_core::stored::alike(&actions) {
        return Err(Stop::Forward("actions of another shape"));
    }
    Ok(Some(json::dumps(&actions)))
}

/// Escalate the risk, or take the flag back. Returns the trigger and the event of an escalation.
async fn judge(change: &mut Change, risk: Judged, usual: i32) -> Result<Option<(&'static str, Event)>, Stop> {
    let threshold = risk.escalation_threshold.unwrap_or(usual);
    let product = product(risk.probability_score, risk.impact_score_cost);
    let trigger = if product >= threshold {
        Some(SEVERITY)
    } else if let Some(at) = review(risk.metadata.as_deref())? {
        overdue(change.db(), &at).await?.then_some(REVIEW)
    } else {
        None
    };
    let mut update = Update::new("oe_risk_register");
    let Some(trigger) = trigger.filter(|_| risk.escalated != Some(true)) else {
        if trigger.is_none() && risk.escalated == Some(true) {
            update.put("escalated", false, "");
            update.put("escalation_trigger", None::<String>, "");
            update.run(&risk.id, change.db()).await?;
        }
        return Ok(None);
    };
    let now = change.now().await?;
    let new = action(trigger, product, threshold, &now, risk.owner_user_id.as_deref());
    if let Some(actions) = extended(risk.actions.as_deref(), new)? {
        update.put("mitigation_actions", actions, "::text::json");
    }
    update.put("escalated", true, "");
    update.put("escalated_at", now, "::text::timestamptz");
    update.put("escalation_trigger", trigger, "");
    update.run(&risk.id, change.db()).await?;
    let data = json!({
        "risk_id": risk.id,
        "project_id": risk.project_id,
        "code": risk.code,
        "title": risk.title,
        "trigger": trigger,
        "severity_product": product,
        "threshold": threshold,
    });
    let object = format!("risk:{}", risk.id);
    Ok(Some((trigger, Event { name: "risk.escalated", source_module: "oe_risk", object, data })))
}

async fn overdue(db: &mut PgConnection, at: &str) -> Result<bool, Stop> {
    let query = "SELECT $1::text::timestamptz <= clock_timestamp()";
    Ok(sqlx::query_scalar(query).bind(at).fetch_one(db).await?)
}

/// What every change of a risk ends with.
pub async fn after_change(change: &mut Change, risk_id: &str) -> Result<Option<Event>, Stop> {
    let risk: Judged = sqlx::query_as(ONE).bind(risk_id).fetch_one(change.db()).await.map_err(failed)?;
    Ok(judge(change, risk, THRESHOLD).await?.map(|(_, event)| event))
}

pub struct Sweep(i32);

impl Input for Sweep {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let threshold = fields.get("threshold", whole(1, 25))?.optional();
        Ok(Self(threshold.and_then(|threshold| i32::try_from(threshold).ok()).unwrap_or(THRESHOLD)))
    }
}

#[derive(Serialize)]
struct Swept {
    scanned: usize,
    escalated: usize,
    triggers: Map<String, Value>,
}

pub async fn sweep(ctx: Ctx, _: Principal, asked: Sweep, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let risks: Vec<Judged> = sqlx::query_as(WAITING).bind(&project).fetch_all(change.db()).await.map_err(failed)?;
    let mut swept = Swept { scanned: risks.len(), escalated: 0, triggers: Map::new() };
    let mut events = Vec::new();
    for risk in risks {
        if let Some((trigger, event)) = judge(&mut change, risk, asked.0).await? {
            swept.escalated += 1;
            let before = swept.triggers.get(trigger).and_then(Value::as_u64).unwrap_or(0);
            swept.triggers.insert(trigger.to_owned(), (before + 1).into());
            events.push(event);
        }
    }
    let reply = Reply::json(&swept)?;
    let events = if events.is_empty() { Events::Silent("no risk was escalated") } else { Events::Send(events) };
    Ok(change.done(reply, History::Silent("Python writes none for this"), events))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn review_dates() {
        let of = |metadata: &str| review(Some(metadata));
        assert_eq!(of(r#"{"next_review_date": "2026-01-02"}"#).unwrap().unwrap(), "2026-01-02T00:00:00Z");
        assert!(of(r#"{"next_review_at": "", "other": "2026-01-02"}"#).unwrap().is_none());
        assert!(of(r#"{"next_review_at": null, "review_due_date": "2026-01-02"}"#).unwrap().is_some());
        assert!(of("[]").unwrap().is_none() && review(None).unwrap().is_none());
        assert!(of(r#"{"next_review_at": "soon"}"#).is_err());
    }

    #[test]
    fn one_action_for_all_escalations() {
        let new = || action(SEVERITY, 20, 16, "2026-01-02T03:04:05.000006Z", None);
        let first = extended(None, new()).unwrap().unwrap();
        assert!(first.contains(r#""created_at": "2026-01-02T03:04:05.000006+00:00""#), "{first}");
        assert!(first.contains("severity score 20 reached the escalation threshold (16). Define and execute"));
        assert!(extended(Some(&first), new()).unwrap().is_none());
        assert!(extended(Some("null"), new()).unwrap().is_some());
        assert_eq!((product(Some(4), Some(5)), product(None, Some(5)), product(Some(-1), Some(5))), (20, 0, 0));
    }
}
