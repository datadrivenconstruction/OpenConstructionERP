//! The payment plan of a contract: each instalment with its forecast, `ContractsService.payment_plan`
//! (service.py:9403), and the findings of `plan_rules`.

use std::cmp::Ordering;

use oe_core::{Ctx, Money, Outcome, Principal, Reply, Stop, num::Num, stored::failed};
use rust_decimal::{Decimal, RoundingStrategy};
use serde_json::{Map, Value, json};
use time::{Date, Duration, Month};

use crate::{
    MILESTONES, MISSING, all, may_open,
    plan_rules::{self, Instalment, Plan},
    records::Milestone,
    schedule,
};

const BEYOND: Stop = Stop::Forward("an amount beyond what can be kept exactly");
const SPELLING: Stop = Stop::Forward("a day or a number written another way");

/// `_day_or_none`: the day a text starts with. Other ISO shapes are left to Python.
pub(crate) fn day(text: Option<&str>) -> Result<Option<Date>, Stop> {
    let Some(text) = text.filter(|text| !text.is_empty()) else { return Ok(None) };
    let start: String = text.chars().take(10).collect();
    let shaped = start.len() == 10
        && start.bytes().enumerate().all(|(at, byte)| match at {
            4 | 7 => byte == b'-',
            _ => byte.is_ascii_digit(),
        });
    if !shaped {
        return Err(SPELLING);
    }
    let number = |from: usize, to: usize| start[from..to].parse::<u16>().map_err(|_| SPELLING);
    let (year, month, day) = (number(0, 4)?, number(5, 7)?, number(8, 10)?);
    if year == 0 {
        return Ok(None);
    }
    let month = u8::try_from(month).ok().and_then(|month| Month::try_from(month).ok());
    let day = u8::try_from(day).ok();
    Ok(month.zip(day).and_then(|(month, day)| Date::from_calendar_date(i32::from(year), month, day).ok()))
}

fn written(day: Date) -> String {
    format!("{:04}-{:02}-{:02}", day.year(), u8::from(day.month()), day.day())
}

fn later(day: Date, days: i32) -> Result<Date, Stop> {
    day.checked_add(Duration::days(i64::from(days.max(0))))
        .filter(|day| day.year() <= 9999)
        .ok_or(Stop::Forward("a day beyond the calendar"))
}

/// `forecast_dates` (payment_plan.py:76): when an instalment may be claimed and when it is due.
fn forecast(
    trigger: &str,
    planned: Option<Date>,
    finish: Option<Date>,
    reached: Option<Date>,
    (lag, terms): (i32, i32),
) -> Result<(Option<Date>, Option<Date>), Stop> {
    let driven = matches!(trigger, "completion" | "approval");
    let base = reached.or_else(|| finish.filter(|_| driven).or(planned));
    let Some(base) = base else { return Ok((None, None)) };
    let claimable = later(base, lag)?;
    Ok((Some(claimable), Some(later(claimable, terms)?)))
}

/// `client_status` (payment_plan.py:118) with the softening of `_client_due` (service.py:9526).
fn state(status: &str, due: Option<Date>, today: Date, invoiced: bool) -> &'static str {
    match status {
        "paid" => "paid",
        "reached" | "invoiced" if invoiced && due.is_some_and(|due| due < today) => "overdue",
        "invoiced" => "invoiced",
        "reached" => "due",
        _ => "upcoming",
    }
}

/// A short text of digits, which `int()` reads as the number it shows.
pub(crate) fn digits(text: &str) -> bool {
    (1..=5).contains(&text.len()) && text.bytes().all(|byte| byte.is_ascii_digit())
}

/// `int(value)` of the days a contract gives to pay. Anything but a whole number is Python's to read.
fn days(value: Option<&Value>) -> Result<Option<i32>, Stop> {
    match value {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) if text.is_empty() => Ok(None),
        Some(Value::String(text)) if digits(text) => text.parse().map(Some).map_err(|_| SPELLING),
        Some(Value::Number(number)) => {
            number.as_i64().and_then(|number| i32::try_from(number).ok()).map(Some).ok_or(SPELLING)
        }
        _ => Err(SPELLING),
    }
}

pub(crate) fn number(value: Decimal) -> Result<Num, Stop> {
    Num::read(&value.to_string())?.ok_or(BEYOND)
}

#[derive(sqlx::FromRow)]
struct Head {
    total_value: Money,
    currency: String,
    status: String,
    project_id: String,
    terms: Option<String>,
}

#[derive(sqlx::FromRow)]
struct Activity {
    name: String,
    end_date: Option<String>,
    status: Option<String>,
    progress_pct: Option<String>,
}

impl Activity {
    /// `is_completed` of the schedule module.
    fn done(&self) -> bool {
        self.status.as_deref() == Some("completed")
            || self.progress_pct.as_deref().and_then(|text| text.trim().parse::<f64>().ok()).is_some_and(|p| p >= 100.0)
    }
}

const ACTIVITY: &str = "\
    SELECT a.name, a.end_date, a.status, a.progress_pct::text AS progress_pct \
      FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON s.id = a.schedule_id WHERE a.id = $1";

/// `open_claims_for_milestones`: the earliest claim billing the instalment, on its own contract.
const CLAIM_OF: &str = "\
    SELECT id, status FROM oe_contracts_progress_claim \
     WHERE milestone_id = $1 AND contract_id = $2 AND status != 'rejected' ORDER BY created_at LIMIT 1";

pub(crate) async fn answer(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("contract_id")?;
    may_open(&ctx, &user, id).await?;
    let head: Head = sqlx::query_as(
        "SELECT total_value, currency, status, project_id, terms::text AS terms FROM oe_contracts_contract \
         WHERE id = $1",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?
    .ok_or(MISSING)?;
    let terms: Value = head.terms.as_deref().and_then(|text| serde_json::from_str(text).ok()).unwrap_or(Value::Null);
    let contract_days = days(terms.get("payment_terms").and_then(|block| block.get("payment_period_days")))?;
    let total = if head.total_value.0.is_zero() { Decimal::ZERO } else { head.total_value.0 };
    let today: String = sqlx::query_scalar("SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD')")
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let today = day(Some(&today))?.ok_or(SPELLING)?;

    let rows: Vec<Milestone> = all(&ctx, MILESTONES, id).await?;
    let mut scheduled = Decimal::ZERO;
    let mut lines = Vec::with_capacity(rows.len());
    let mut instalments = Vec::with_capacity(rows.len());
    for row in &rows {
        let amount = schedule::value(row.value.map(|m| m.0), row.percent_of_contract.map(|m| m.0), total);
        let amount = amount.ok_or(BEYOND)?;
        scheduled = schedule::add(scheduled, amount).ok_or(BEYOND)?;
        let activity: Option<Activity> = match row.activity_id.as_ref() {
            Some(linked) => {
                let found = sqlx::query_as(ACTIVITY).bind(&linked.0).fetch_optional(&ctx.pool).await;
                found.map_err(failed)?
            }
            None => None,
        };
        let finish = day(activity.as_ref().and_then(|found| found.end_date.as_deref()))?;
        let span = (row.lag_days, row.payment_terms_days.or(contract_days).unwrap_or(0));
        let planned = day(row.planned_date.as_deref())?;
        let reached = day(row.reached_at.as_deref())?;
        let (claimable, forecast_due) = forecast(&row.trigger, planned, finish, reached, span)?;
        let (as_planned, planned_due) = forecast("date", planned, None, None, span)?;
        let moved = claimable.zip(as_planned).map(|(now, before)| (now - before).whole_days());
        let claim: Option<(String, String)> =
            sqlx::query_as(CLAIM_OF).bind(row.id()).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
        // The invoice raised from the claim has the due date the client reads.
        let invoice: Option<(Option<String>,)> = match &claim {
            Some((claim, _)) => sqlx::query_as(
                "SELECT due_date FROM oe_finance_invoice WHERE source_claim_id = $1 AND status != 'cancelled' \
                 ORDER BY created_at DESC LIMIT 1",
            )
            .bind(claim)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?,
            None => None,
        };
        let (due, client) = match invoice {
            Some((due,)) => {
                let due = day(due.as_deref())?;
                (due, state(&row.status, due, today, true))
            }
            None => (forecast_due, state(&row.status, forecast_due, today, false)),
        };
        let forecast_at: Option<String> =
            sqlx::query_scalar("SELECT forecast_at FROM oe_contracts_milestone WHERE id = $1")
                .bind(row.id())
                .fetch_one(&ctx.pool)
                .await
                .map_err(failed)?;
        let Ok(Value::Object(mut line)) = serde_json::to_value(row) else { return Err(MISSING) };
        let more: [(&str, Value); 11] = [
            ("forecast_at", json!(forecast_at)),
            ("forecast_reached_date", json!(claimable.map(written))),
            ("forecast_due_date", json!(due.map(written))),
            ("planned_due_date", json!(planned_due.map(written))),
            ("amount", json!(Money(amount).to_string())),
            ("activity_name", json!(activity.as_ref().map(|found| &found.name))),
            ("activity_missing", json!(row.activity_id.is_some() && activity.is_none())),
            ("client_status", json!(client)),
            ("days_moved", json!(moved)),
            ("claim_id", json!(claim.as_ref().map(|found| &found.0))),
            ("claim_status", json!(claim.as_ref().map(|found| &found.1))),
        ];
        line.extend(more.map(|(name, value)| (name.to_owned(), value)));
        lines.push(Value::Object(line));
        instalments.push(Instalment {
            id: row.id().to_owned(),
            label: [&row.code, &row.name, &row.id().to_owned()]
                .into_iter()
                .find(|text| !text.is_empty())
                .cloned()
                .unwrap_or_default(),
            kind: row.kind.clone(),
            trigger: row.trigger.clone(),
            status: row.status.clone(),
            amount: number(amount)?,
            activity: row.activity_id.as_ref().map(|linked| {
                let name = activity.as_ref().map(|found| found.name.clone()).filter(|name| !name.is_empty());
                name.unwrap_or_else(|| linked.0.clone())
            }),
            completed: activity.as_ref().is_some_and(Activity::done),
            client_visible: row.client_visible,
        });
    }
    let subdivision: Option<Option<String>> =
        sqlx::query_scalar("SELECT subdivision_code FROM oe_projects_project WHERE id = $1")
            .bind(&head.project_id)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let contract_total = number(total)?;
    let scheduled_total = number(scheduled)?;
    let findings = plan_rules::findings(
        &ctx,
        &Plan {
            id: id.to_owned(),
            status: head.status,
            currency: head.currency.clone(),
            total: contract_total,
            scheduled: scheduled_total,
            subdivision: subdivision.flatten(),
            instalments,
        },
    )?;
    let percent = if contract_total.compare(Num::ZERO)? == Ordering::Equal {
        None
    } else {
        let share = scheduled.checked_mul(Decimal::ONE_HUNDRED).and_then(|top| top.checked_div(total));
        let mut share = share.ok_or(BEYOND)?.round_dp_with_strategy(2, RoundingStrategy::MidpointAwayFromZero);
        share.rescale(2);
        Some(share.to_string())
    };
    let mut body = Map::new();
    body.insert("contract_id".to_owned(), json!(id));
    body.insert("currency".to_owned(), json!(head.currency));
    body.insert("contract_total".to_owned(), json!(Money(total).to_string()));
    body.insert("scheduled_total".to_owned(), json!(Money(scheduled).to_string()));
    body.insert("percent_scheduled".to_owned(), json!(percent));
    body.insert("default_payment_terms_days".to_owned(), json!(contract_days));
    body.insert("lines".to_owned(), Value::Array(lines));
    body.insert("findings".to_owned(), Value::Array(findings));
    Reply::json(&Value::Object(body))
}
