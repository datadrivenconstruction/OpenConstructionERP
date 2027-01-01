//! A risk is changed: it is scored anew, judged by the rules and escalated when it got severe.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{amount, id, one_of, record, stripped, whole},
    json::{dumps, truthy},
    num::{Num, float_of},
    projects,
    rules::Finding,
    stored::{self, Record, failed, plain},
    write::{Event, Update},
};
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{
    ONE, Risk, escalation,
    figures::cents,
    number::{python_float, rank},
    rules::{RULES, Subject, stated},
    scored,
    write::STATUSES,
};

const CATEGORIES: [&str; 7] =
    ["technical", "financial", "schedule", "regulatory", "environmental", "safety", "procurement"];
const SEVERITIES: [&str; 10] =
    ["very_low", "low", "medium", "high", "critical", "negligible", "minor", "moderate", "major", "catastrophic"];
const HELD: &str = "\
    SELECT r.project_id, r.code, r.title, r.probability, r.impact_cost, r.impact_severity, r.status, \
           r.mitigation_strategy, r.mitigation_actions::text AS actions, r.owner_name, r.owner_user_id, \
           r.response_cost, r.metadata::text AS metadata \
      FROM oe_risk_register r WHERE r.id = $1 FOR UPDATE";
/// The column of a probability holds so many characters.
const PROBABILITY_WIDTH: usize = 10;

pub struct Edit {
    title: Option<String>,
    description: Option<String>,
    category: Option<String>,
    probability: Option<f64>,
    impact_cost: Option<Num>,
    impact_schedule_days: Option<i64>,
    impact_severity: Option<String>,
    status: Option<String>,
    mitigation_strategy: Option<String>,
    contingency_plan: Option<String>,
    owner_name: Option<String>,
    owner_user_id: Option<Option<String>>,
    response_cost: Option<Num>,
    currency: Option<String>,
    escalation_threshold: Option<Option<i64>>,
    metadata: Option<Map<String, Value>>,
}

/// An amount below `_MONEY_MAX`.
pub fn money(value: &Value) -> Option<Num> {
    let limit = Num::new(10u128.pow(15), 0);
    amount(value).filter(|sum| !sum.is_negative() && sum.compare(limit).is_ok_and(std::cmp::Ordering::is_lt))
}

fn chance(value: &Value) -> Option<f64> {
    let chance = value.as_f64().filter(|chance| (0.0..=1.0).contains(chance) && plain(*chance))?;
    (python_float(chance).len() <= PROBABILITY_WIDTH).then_some(chance)
}

impl Input for Edit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // A `null` in a column that holds none fails in Python, in its own way.
        fn given<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
            match sent {
                Some(None) => Err(Stop::Forward("a null where the column holds none")),
                other => Ok(other.flatten()),
            }
        }
        Ok(Self {
            title: given(fields.get("title", stripped(1, 255))?.sent())?,
            description: given(fields.get("description", stripped(0, 5000))?.sent())?,
            category: given(fields.get("category", one_of(&CATEGORIES))?.sent())?,
            probability: given(fields.get("probability", chance)?.sent())?,
            impact_cost: given(fields.get("impact_cost", money)?.sent())?,
            impact_schedule_days: given(fields.get("impact_schedule_days", whole(0, 36_500))?.sent())?,
            impact_severity: given(fields.get("impact_severity", one_of(&SEVERITIES))?.sent())?,
            status: given(fields.get("status", one_of(&STATUSES))?.sent())?,
            mitigation_strategy: given(fields.get("mitigation_strategy", stripped(0, 5000))?.sent())?,
            contingency_plan: given(fields.get("contingency_plan", stripped(0, 5000))?.sent())?,
            owner_name: given(fields.get("owner_name", stripped(0, 255))?.sent())?,
            owner_user_id: fields.get("owner_user_id", id)?.sent(),
            response_cost: given(fields.get("response_cost", money)?.sent())?,
            currency: given(fields.get("currency", stripped(0, 10))?.sent())?,
            escalation_threshold: fields.get("escalation_threshold", whole(1, 25))?.sent(),
            metadata: given(fields.get("metadata", record)?.sent())?,
        })
    }
}

impl Edit {
    /// The sent fields in the order of the Python schema, the metadata last.
    fn names(&self) -> Vec<&'static str> {
        [
            ("title", self.title.is_some()),
            ("description", self.description.is_some()),
            ("category", self.category.is_some()),
            ("probability", self.probability.is_some()),
            ("impact_cost", self.impact_cost.is_some()),
            ("impact_schedule_days", self.impact_schedule_days.is_some()),
            ("impact_severity", self.impact_severity.is_some()),
            ("status", self.status.is_some()),
            ("mitigation_strategy", self.mitigation_strategy.is_some()),
            ("contingency_plan", self.contingency_plan.is_some()),
            ("owner_name", self.owner_name.is_some()),
            ("owner_user_id", self.owner_user_id.is_some()),
            ("response_cost", self.response_cost.is_some()),
            ("currency", self.currency.is_some()),
            ("escalation_threshold", self.escalation_threshold.is_some()),
            ("metadata_", self.metadata.is_some()),
        ]
        .into_iter()
        .filter_map(|(name, sent)| sent.then_some(name))
        .collect()
    }
}

#[derive(FromRow)]
struct Held {
    project_id: String,
    code: String,
    title: String,
    probability: String,
    impact_cost: String,
    impact_severity: String,
    status: String,
    mitigation_strategy: String,
    actions: Option<String>,
    owner_name: String,
    owner_user_id: Option<String>,
    response_cost: String,
    metadata: Option<String>,
}

impl Held {
    fn subject(&self, risk_id: &str) -> Result<Subject, Stop> {
        let actions: Option<Value> = self
            .actions
            .as_deref()
            .map(serde_json::from_str)
            .transpose()
            .map_err(|_| Stop::Forward("actions of another shape"))?;
        Ok(Subject {
            id: risk_id.to_owned(),
            previous: self.status.clone(),
            status: self.status.clone(),
            severity: self.impact_severity.clone(),
            impact: stated(&self.impact_cost)?,
            response: stated(&self.response_cost)?,
            mitigation: self.mitigation_strategy.clone(),
            has_actions: actions.as_ref().is_some_and(truthy),
            owner_name: self.owner_name.clone(),
            owner: self.owner_user_id.clone(),
            touches_mitigation: false,
        })
    }
}

/// The score, the two marks from 1 to 5, and the tier they make.
fn marks(chance: f64, severity: &str) -> Result<(f64, i32, i32, &'static str), Stop> {
    let impact = match rank(severity) {
        1.0 => 1,
        3.0 => 3,
        4.0 => 4,
        5.0 => 5,
        _ => 2,
    };
    let likely =
        [0.2, 0.4, 0.6, 0.8].into_iter().zip(1..).find(|(most, _)| chance <= *most).map_or(5, |(_, mark)| mark);
    let tier = match likely * impact {
        16.. => "critical",
        10..=15 => "high",
        5..=9 => "medium",
        _ => "low",
    };
    Ok((cents(chance * rank(severity))?, likely, impact, tier))
}

async fn answer(change: &mut Change, risk_id: &str, warnings: Vec<Finding>) -> Result<Reply, Stop> {
    let row: Risk = sqlx::query_as(ONE).bind(risk_id).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&Risk { validation_warnings: warnings, ..scored(row)? })
}

pub async fn update(ctx: Ctx, user: Principal, new: Edit, mut change: Change) -> Result<Written, Stop> {
    let risk_id = ctx.id("risk_id")?.to_owned();
    let held: Option<Held> = sqlx::query_as(HELD).bind(&risk_id).fetch_optional(change.db()).await.map_err(failed)?;
    let held = held.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Risk item not found"))?;
    projects::check(&ctx.pool, &held.project_id, &user, Rule::Shared).await?;

    let history = History::Silent("Python writes none for this");
    let mut changes = new.names();
    if changes.is_empty() {
        let reply = answer(&mut change, &risk_id, Vec::new()).await?;
        return Ok(change.done(reply, history, Events::Silent("nothing was sent")));
    }
    if let Some(Some(owner)) = &new.owner_user_id {
        let query = "SELECT EXISTS (SELECT 1 FROM oe_users_user WHERE id = $1)";
        let known: bool = sqlx::query_scalar(query).bind(owner).fetch_one(change.db()).await?;
        if !known {
            return Err(Stop::Forward("an owner nobody knows"));
        }
    }

    let scoring = if new.probability.is_some() || new.impact_severity.is_some() {
        changes.extend(["risk_score", "probability_score", "impact_score_cost", "impact_score_time", "risk_tier"]);
        let chance = match new.probability {
            Some(chance) => chance,
            None => float_of(&held.probability)?.unwrap_or(0.5),
        };
        Some(marks(chance, new.impact_severity.as_deref().unwrap_or(&held.impact_severity))?)
    } else {
        None
    };

    let before = held.subject(&risk_id)?;
    let mut after = before.clone();
    after.touches_mitigation = new.status.is_some() || new.mitigation_strategy.is_some();
    after.status = new.status.clone().unwrap_or(after.status);
    after.severity = new.impact_severity.clone().unwrap_or(after.severity);
    after.impact = new.impact_cost.or(after.impact);
    after.response = new.response_cost.or(after.response);
    after.mitigation = new.mitigation_strategy.clone().unwrap_or(after.mitigation);
    after.owner_name = new.owner_name.clone().unwrap_or(after.owner_name);
    after.owner = new.owner_user_id.clone().unwrap_or(after.owner);
    let warnings = RULES.gate(&ctx, &after, Some(&before))?;

    let assigned = new.owner_user_id.clone().flatten().filter(|owner| held.owner_user_id.as_ref() != Some(owner));
    write(&mut change, &risk_id, new, scoring, held.metadata.as_deref()).await?;

    let object = format!("risk:{risk_id}");
    let mut events: Vec<Event> = escalation::after_change(&mut change, &risk_id).await?.into_iter().collect();
    events.push(Event {
        name: "risk.risk.updated",
        source_module: "oe_risk",
        object: object.clone(),
        data: json!({"risk_id": risk_id, "project_id": held.project_id, "changes": changes}),
    });
    if let Some(owner) = assigned {
        let data = json!({
            "risk_id": risk_id,
            "project_id": held.project_id,
            "code": held.code,
            "title": held.title,
            "owner_user_id": owner,
            "assigned_by": user.id,
        });
        events.push(Event { name: "risk.assigned", source_module: "oe_risk", object, data });
    }
    let reply = answer(&mut change, &risk_id, warnings).await?;
    Ok(change.done(reply, history, Events::Send(events)))
}

async fn write(
    change: &mut Change,
    risk_id: &str,
    new: Edit,
    scoring: Option<(f64, i32, i32, &'static str)>,
    metadata: Option<&str>,
) -> Result<(), Stop> {
    let mut update = Update::new("oe_risk_register");
    for (column, text) in [
        ("title", new.title),
        ("description", new.description),
        ("category", new.category),
        ("probability", new.probability.map(python_float)),
        ("impact_cost", new.impact_cost.map(|sum| sum.to_string())),
        ("impact_severity", new.impact_severity),
        ("status", new.status),
        ("mitigation_strategy", new.mitigation_strategy),
        ("contingency_plan", new.contingency_plan),
        ("owner_name", new.owner_name),
        ("response_cost", new.response_cost.map(|sum| sum.to_string())),
        ("currency", new.currency),
    ] {
        if let Some(text) = text {
            update.put(column, text, "");
        }
    }
    let whole = |number: i64| i32::try_from(number).map_err(|_| Stop::Forward("a number the column does not hold"));
    if let Some(days) = new.impact_schedule_days {
        update.put("impact_schedule_days", whole(days)?, "");
    }
    if let Some(owner) = new.owner_user_id {
        update.put("owner_user_id", owner, "");
    }
    if let Some(threshold) = new.escalation_threshold {
        update.put("escalation_threshold", threshold.map(whole).transpose()?, "");
    }
    if let Some(sent) = new.metadata {
        let mut merged: Record = match metadata {
            None | Some("null") => Map::new(),
            Some(text) => stored::read(text).ok_or(Stop::Forward("metadata of another shape"))?,
        };
        merged.extend(sent);
        update.put("metadata", dumps(&Value::Object(merged)), "::text::json");
    }
    if let Some((score, likely, impact, tier)) = scoring {
        update.put("risk_score", python_float(score), "");
        update.put("probability_score", likely, "");
        update.put("impact_score_cost", impact, "");
        update.put("impact_score_time", impact, "");
        update.put("risk_tier", tier, "");
    }
    update.run(risk_id, change.db()).await?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn marks_of_the_matrix() {
        assert_eq!(marks(0.2, "very_low").unwrap(), (0.2, 1, 1, "low"));
        assert_eq!(marks(0.21, "major").unwrap(), (0.84, 2, 4, "medium"));
        assert_eq!(marks(0.8, "critical").unwrap(), (4.0, 4, 5, "critical"));
        assert_eq!(marks(0.9, "low").unwrap(), (1.8, 5, 2, "high"));
        assert_eq!(marks(0.9, "nothing").unwrap().2, 2);
    }

    #[test]
    fn chances() {
        assert_eq!(chance(&json!(1)), Some(1.0));
        assert_eq!(python_float(1.0), "1.0");
        for other in [json!(1.1), json!(-0.1), json!("0.5"), json!(0.123_456_789_1), json!(0.000_01)] {
            assert_eq!(chance(&other), None, "{other}");
        }
    }
}
