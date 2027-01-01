//! The instalments of a payment plan and their link to the schedule. Every refusal is left to Python.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Update, Written,
    body::{flag, id, stripped, whole},
    json, new_id,
    num::Num,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;

use crate::{
    records::Milestone,
    write::{
        MISSING, amounted, choice, dated, locked, may_change, money, new_meta, percent, put, same_contract, stored,
    },
};

const TABLE: &str = "oe_contracts_milestone";
const TRIGGERS: [&str; 3] = ["date", "completion", "approval"];
const STATUSES: [&str; 4] = ["pending", "reached", "invoiced", "paid"];
const KINDS: [&str; 3] = ["deposit", "progress", "final"];
/// `_utc_now_iso` of the service.
const NOW: &str = "to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')";

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python logs no activity for an instalment");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

fn lag(value: &Value) -> Option<i32> {
    whole(0, 365)(value).and_then(|days| i32::try_from(days).ok())
}

pub struct NewInstalment {
    contract: String,
    code: String,
    name: String,
    planned: Option<String>,
    value: Option<Num>,
    share: Option<Num>,
    trigger: String,
    status: String,
    kind: String,
    lag_days: i32,
    terms_days: Option<i32>,
    visible: bool,
    metadata: Record,
}

impl Input for NewInstalment {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let word = |name, allowed: &'static [&'static str], or: &str| fields.get(name, choice(allowed))?.or(or.into());
        Ok(Self {
            contract: fields.get("contract_id", id)?.required()?,
            code: fields.get("code", stripped(0, 80))?.or(String::new())?,
            name: fields.get("name", stripped(0, 500))?.or(String::new())?,
            planned: fields.get("planned_date", dated)?.optional(),
            value: fields.get("value", money)?.optional(),
            share: fields.get("percent_of_contract", percent(7, 4))?.optional(),
            trigger: word("trigger", &TRIGGERS, "date")?,
            status: word("status", &STATUSES, "pending")?,
            kind: word("kind", &KINDS, "progress")?,
            lag_days: fields.get("lag_days", lag)?.or(0)?,
            terms_days: fields.get("payment_terms_days", lag)?.optional(),
            visible: fields.get("client_visible", flag)?.or(false)?,
            metadata: new_meta(fields)?,
        })
    }
}

/// Write when the instalment is expected to become claimable and to be paid, from what is stored.
async fn forecast(change: &mut Change, id: &str) -> Result<(), Stop> {
    type Held = (Option<String>, Option<String>, Option<String>, String, i32, Option<i32>, bool);
    let (planned, reached, finish, trigger, lag_days, own_terms, shaped): Held = sqlx::query_as(
        "SELECT m.planned_date, m.reached_at, a.end_date, m.trigger, m.lag_days, m.payment_terms_days, \
         m.activity_id IS NOT NULL \
         FROM oe_contracts_milestone m LEFT JOIN (oe_schedule_activity a \
         JOIN oe_schedule_schedule s ON s.id = a.schedule_id) ON a.id = m.activity_id WHERE m.id = $1",
    )
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let driven = shaped && trigger != "date";
    let base = match day_of(reached.as_deref())? {
        Some(day) => Some(day),
        None => {
            let linked = if driven { day_of(finish.as_deref())? } else { None };
            match linked {
                Some(day) => Some(day),
                None => day_of(planned.as_deref())?,
            }
        }
    };
    let terms = match own_terms {
        Some(days) => i64::from(days),
        None => contract_terms(change, id).await?,
    };
    let (reached, due): (Option<String>, Option<String>) = sqlx::query_as(
        "SELECT to_char($1::text::date + $2::bigint::int, 'YYYY-MM-DD'), \
         to_char($1::text::date + $2::bigint::int + $3::bigint::int, 'YYYY-MM-DD')",
    )
    .bind(base)
    .bind(i64::from(lag_days.max(0)))
    .bind(terms.max(0))
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let sql = format!(
        "UPDATE oe_contracts_milestone SET forecast_reached_date = $2, forecast_due_date = $3, \
         forecast_at = {NOW}, updated_at = clock_timestamp() WHERE id = $1"
    );
    sqlx::query(sqlx::AssertSqlSafe(sql)).bind(id).bind(reached).bind(due).execute(change.db()).await?;
    Ok(())
}

/// `_day_or_none`. What is not the plain form of a day is left to Python, which reads more of them.
fn day_of(text: Option<&str>) -> Result<Option<String>, Stop> {
    let Some(text) = text.filter(|text| !text.is_empty()) else { return Ok(None) };
    let head = text.get(..10).ok_or(Stop::Forward("a day written another way"))?;
    dated(&Value::from(head)).filter(|head| is_day(head)).map(Some).ok_or(Stop::Forward("a day written another way"))
}

fn is_day(text: &str) -> bool {
    let part = |from: usize, to: usize| text.get(from..to).and_then(|part| part.parse::<u32>().ok());
    let (Some(year), Some(month), Some(day)) = (part(0, 4), part(5, 7), part(8, 10)) else { return false };
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    let last = match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 => 28 + u32::from(leap),
        _ => return false,
    };
    (1..9000).contains(&year) && (1..=last).contains(&day)
}

/// `payment_period_days` of the payment terms of the contract.
async fn contract_terms(change: &mut Change, milestone: &str) -> Result<i64, Stop> {
    let terms: Option<String> = sqlx::query_scalar(
        "SELECT c.terms::text FROM oe_contracts_contract c JOIN oe_contracts_milestone m ON m.contract_id = c.id \
         WHERE m.id = $1",
    )
    .bind(milestone)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let terms: Value = terms.and_then(|text| serde_json::from_str(&text).ok()).unwrap_or_default();
    match terms.get("payment_terms").and_then(|block| block.get("payment_period_days")) {
        None | Some(Value::Null) => Ok(0),
        Some(Value::String(text)) if text.is_empty() => Ok(0),
        Some(Value::String(text)) if crate::plan::digits(text) => {
            text.parse().map_err(|_| Stop::Forward("payment days that are no plain number"))
        }
        Some(days) => days
            .as_i64()
            .filter(|days| days.abs() <= 100_000)
            .ok_or(Stop::Forward("payment days that are no plain number")),
    }
}

async fn instalment(change: &mut Change, id: &str) -> Result<Milestone, Stop> {
    stored(change, crate::MILESTONE, id).await
}

pub async fn create_contract_milestone(
    ctx: Ctx,
    user: Principal,
    new: NewInstalment,
    mut change: Change,
) -> Result<Written, Stop> {
    same_contract(&ctx, &new.contract)?;
    may_change(&ctx, &user, &mut change, &new.contract).await?;
    let id = new_id();
    let sql = format!(
        "INSERT INTO oe_contracts_milestone (id, created_at, updated_at, contract_id, code, name, planned_date, \
         value, percent_of_contract, trigger, status, kind, lag_days, payment_terms_days, client_visible, metadata, \
         reached_at) SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric, $7::text::numeric, $8, $9, $10, $11, $12, \
         $13, $14::text::json, CASE WHEN $15 THEN {NOW} END FROM clock_timestamp() t"
    );
    sqlx::query(sqlx::AssertSqlSafe(sql))
        .bind(&id)
        .bind(&new.contract)
        .bind(&new.code)
        .bind(&new.name)
        .bind(&new.planned)
        .bind(new.value.map(|number| number.to_string()))
        .bind(new.share.map(|number| number.to_string()))
        .bind(&new.trigger)
        .bind(&new.status)
        .bind(&new.kind)
        .bind(new.lag_days)
        .bind(new.terms_days)
        .bind(new.visible)
        .bind(json::dumps(&Value::Object(new.metadata.clone())))
        .bind(new.status == "reached")
        .execute(change.db())
        .await?;
    forecast(&mut change, &id).await?;
    let mut row = instalment(&mut change, &id).await?;
    // The answer is made from the new object, whose numbers have the places that were sent.
    row.value = new.value.map(amounted).transpose()?;
    row.percent_of_contract = new.share.map(amounted).transpose()?;
    row.metadata = Stored(new.metadata);
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

/// The fields of a change. A null is dropped, save for the four that it clears.
pub struct InstalmentChange {
    code: Option<String>,
    name: Option<String>,
    planned: Option<Option<String>>,
    value: Option<Option<Num>>,
    share: Option<Option<Num>>,
    trigger: Option<String>,
    status: Option<String>,
    kind: Option<String>,
    lag_days: Option<i32>,
    terms_days: Option<Option<i32>>,
    visible: Option<bool>,
    metadata: Option<Record>,
}

impl Input for InstalmentChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let metadata = match fields.get("metadata", crate::write::meta)?.sent() {
            Some(None) => return Err(Stop::Forward("a metadata of null")),
            sent => sent.flatten(),
        };
        let word =
            |name, allowed: &'static [&'static str]| Ok::<_, Stop>(fields.get(name, choice(allowed))?.optional());
        Ok(Self {
            code: fields.get("code", stripped(0, 80))?.optional(),
            name: fields.get("name", stripped(0, 500))?.optional(),
            planned: fields.get("planned_date", dated)?.sent(),
            value: fields.get("value", money)?.sent(),
            share: fields.get("percent_of_contract", percent(7, 4))?.sent(),
            trigger: word("trigger", &TRIGGERS)?,
            status: word("status", &STATUSES)?,
            kind: word("kind", &KINDS)?,
            lag_days: fields.get("lag_days", lag)?.optional(),
            terms_days: fields.get("payment_terms_days", lag)?.sent(),
            visible: fields.get("client_visible", flag)?.optional(),
            metadata,
        })
    }
}

pub async fn update_contract_milestone(
    ctx: Ctx,
    user: Principal,
    sent: InstalmentChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, TABLE, "milestone_id").await?;
    let held = instalment(&mut change, &id).await?;
    let mut update = Update::new(TABLE);
    put(&mut update, "code", sent.code, "");
    put(&mut update, "name", sent.name, "");
    put(&mut update, "planned_date", sent.planned, "");
    if let Some(value) = sent.value {
        update.put("value", value.map(|number| number.to_string()), "::text::numeric");
    }
    if let Some(share) = sent.share {
        update.put("percent_of_contract", share.map(|number| number.to_string()), "::text::numeric");
    }
    put(&mut update, "trigger", sent.trigger, "");
    let status = sent.status.clone().unwrap_or_else(|| held.status.clone());
    put(&mut update, "status", sent.status, "");
    put(&mut update, "kind", sent.kind, "");
    put(&mut update, "lag_days", sent.lag_days, "");
    put(&mut update, "payment_terms_days", sent.terms_days, "");
    put(&mut update, "client_visible", sent.visible, "");
    if let Some(patch) = sent.metadata {
        let mut merged = held.metadata.0.clone();
        merged.extend(patch);
        update.put("metadata", json::dumps(&Value::Object(merged)), "::text::json");
    }
    if update.changes() {
        update.run(&id, change.db()).await?;
    }
    // A person who marks it reached dates it, and moving it back forgets the day.
    let dated = held.reached_at.as_deref().is_some_and(|at| !at.is_empty());
    let stamp = if status == "reached" && held.status == "pending" && !dated {
        Some(format!("reached_at = {NOW}"))
    } else if status == "pending" && held.status != "pending" {
        Some("reached_at = NULL, reached_by = NULL".to_owned())
    } else {
        None
    };
    if let Some(set) = stamp {
        let sql = format!("UPDATE oe_contracts_milestone SET {set}, updated_at = clock_timestamp() WHERE id = $1");
        sqlx::query(sqlx::AssertSqlSafe(sql)).bind(&id).execute(change.db()).await?;
    }
    forecast(&mut change, &id).await?;
    let row = instalment(&mut change, &id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

pub struct Link {
    activity: Option<String>,
}

impl Input for Link {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let activity = fields.get("activity_id", id)?.sent();
        Ok(Self { activity: activity.ok_or(Stop::Forward("Python asks for the activity"))? })
    }
}

#[derive(Serialize)]
struct Linked {
    #[serde(flatten)]
    milestone: Milestone,
    warnings: Vec<&'static str>,
}

/// What the schedule says of an activity of this project.
#[derive(sqlx::FromRow)]
struct Activity {
    schedule_id: String,
    end_date: Option<String>,
    activity_type: Option<String>,
    status: Option<String>,
    progress_pct: Option<String>,
    metadata: Option<String>,
}

impl Activity {
    fn done(&self) -> Result<bool, Stop> {
        if self.status.as_deref() == Some("completed") {
            return Ok(true);
        }
        let Some(progress) = self.progress_pct.as_deref() else { return Ok(false) };
        // Python's `float` reads underscores and other digits too.
        if !progress.is_ascii() || progress.contains('_') {
            return Err(Stop::Forward("a progress written another way"));
        }
        Ok(progress.trim().parse::<f64>().is_ok_and(|progress| progress >= 100.0))
    }

    /// The day it was announced, else its finish.
    fn finished_on(&self) -> Result<Option<String>, Stop> {
        let metadata: Value =
            self.metadata.as_deref().and_then(|text| serde_json::from_str(text).ok()).unwrap_or_default();
        match metadata.get("milestone_reached_at") {
            None | Some(Value::Null) => Ok(self.end_date.clone()),
            Some(Value::String(day)) if day.is_empty() => Ok(self.end_date.clone()),
            Some(Value::String(day)) => Ok(Some(day.clone())),
            Some(_) => Err(Stop::Forward("an announced day that is no text")),
        }
    }
}

/// The milestone of the schedule is complete: the instalment is reached on the day it was.
async fn reach(change: &mut Change, id: &str, row: &Activity) -> Result<(), Stop> {
    let finished = row.finished_on()?;
    let stamp = if day_of(finished.as_deref())?.is_some() { finished } else { None };
    let sql = format!(
        "UPDATE oe_contracts_milestone SET status = 'reached', reached_at = COALESCE($2, {NOW}), \
         reached_by = 'schedule', updated_at = clock_timestamp() WHERE id = $1"
    );
    sqlx::query(sqlx::AssertSqlSafe(sql)).bind(id).bind(stamp).execute(change.db()).await?;
    Ok(())
}

pub async fn link_contract_milestone_activity(
    ctx: Ctx,
    user: Principal,
    link: Link,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, TABLE, "milestone_id").await?;
    let held = instalment(&mut change, &id).await?;
    let (project, contract_status): (String, String) =
        sqlx::query_as("SELECT project_id, status FROM oe_contracts_contract WHERE id = $1")
            .bind(&held.contract_id.0)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    let mut warnings = Vec::new();
    let mut found = None;
    if let Some(activity) = &link.activity {
        let row: Activity = sqlx::query_as(
            "SELECT a.schedule_id, a.end_date, a.activity_type, a.status, a.progress_pct::text AS progress_pct, \
             a.metadata::text AS metadata FROM oe_schedule_activity a JOIN oe_schedule_schedule s \
             ON s.id = a.schedule_id WHERE a.id = $1 AND s.project_id = $2",
        )
        .bind(activity)
        .bind(&project)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or(MISSING)?;
        let milestones = ["milestone", "start_milestone", "finish_milestone"];
        if !milestones.contains(&row.activity_type.as_deref().unwrap_or("")) {
            return Err(MISSING);
        }
        if held.trigger == "date" {
            warnings.push("date_trigger_ignores_schedule");
        }
        found = Some(row);
    }
    sqlx::query(
        "UPDATE oe_contracts_milestone SET activity_id = $2, schedule_id = $3, updated_at = clock_timestamp() \
         WHERE id = $1",
    )
    .bind(&id)
    .bind(&link.activity)
    .bind(found.as_ref().map(|row| row.schedule_id.clone()))
    .execute(change.db())
    .await?;
    // A contract in force, an instalment due on completion and a milestone already complete: reached now.
    if let Some(row) = &found
        && held.trigger == "completion"
        && held.status == "pending"
        && contract_status == "active"
        && row.done()?
    {
        reach(&mut change, &id, row).await?;
    }
    forecast(&mut change, &id).await?;
    let reply = Reply::json(&Linked { milestone: instalment(&mut change, &id).await?, warnings })?;
    Ok(done(change, reply))
}

/// `catch_up_reached_milestones`: what the schedule announced before the contract came into force.
pub(crate) async fn catch_up(change: &mut Change, contract: &str) -> Result<(), Stop> {
    let pending: Vec<Id> = sqlx::query_scalar(
        "SELECT m.id FROM oe_contracts_milestone m JOIN oe_schedule_activity a ON a.id = m.activity_id \
         JOIN oe_schedule_schedule s ON s.id = a.schedule_id \
         WHERE m.contract_id = $1 AND m.trigger = 'completion' AND m.status = 'pending' ORDER BY m.id FOR UPDATE OF m",
    )
    .bind(contract)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    for Id(milestone) in pending {
        let row: Activity = sqlx::query_as(
            "SELECT a.schedule_id, a.end_date, a.activity_type, a.status, a.progress_pct::text AS progress_pct, \
             a.metadata::text AS metadata FROM oe_schedule_activity a \
             JOIN oe_contracts_milestone m ON m.activity_id = a.id WHERE m.id = $1",
        )
        .bind(&milestone)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
        if row.done()? {
            reach(change, &milestone, &row).await?;
            forecast(change, &milestone).await?;
        }
    }
    Ok(())
}
