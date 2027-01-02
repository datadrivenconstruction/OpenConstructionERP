//! A pay period on its way in: built from the approved timesheets of the project, and built again while it is open.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, Input, Principal, Refusal, Stop, Update, Written,
    body::{day, text},
    json::dumps,
    new_id,
    stored::{Id, Stored, failed},
};
use serde_json::{Value, json};
use sqlx::PgConnection;

use crate::{
    Period,
    closing::{NO_HISTORY, Settled, figure, held, note, rebuilt},
    pay::profile_for,
    period::{changed, made},
};

const NO_EVENTS: Events = Events::Silent("a period that is built is only written down in its own history");

/// The figures of a period in its row.
async fn keep(db: &mut PgConnection, period: &Period, settled: &Settled) -> Result<(), Stop> {
    let mut update = Update::new("oe_payroll_period");
    for (column, old, new) in [
        ("total_hours", &period.total_hours, settled.hours),
        ("total_gross", &period.total_gross, settled.gross),
        ("total_burden", &period.total_burden, settled.burden),
    ] {
        if figure(old)?.compare(new)?.is_ne() {
            update.put(column, new.to_string(), "::text::numeric");
        }
    }
    let metadata = Value::Object(settled.metadata.clone());
    if period.metadata.0 != metadata {
        update.put("metadata", dumps(&metadata), "::text::json");
    }
    update.run(&period.id.0, db).await?;
    Ok(())
}

pub struct Span {
    first: String,
    last: String,
    label: String,
    profile: String,
}

impl Input for Span {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            first: fields.get("period_start", day)?.required()?.to_string(),
            last: fields.get("period_end", day)?.required()?.to_string(),
            label: fields.get("label", text(0, 120))?.or(String::new())?,
            profile: fields.get("rule_profile", text(0, 60))?.optional().unwrap_or_default(),
        })
    }
}

pub async fn create_period(ctx: Ctx, user: Principal, input: Span, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    if input.last < input.first {
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, "The period ends before it starts.").into());
    }
    let (country, currency): (Option<String>, String) =
        sqlx::query_as("SELECT country_code, currency FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    let country: String = country.unwrap_or_default().to_uppercase().chars().take(2).collect();
    let profile = profile_for(&ctx, &input.profile, &country)?;
    let label = if input.label.is_empty() { format!("{} to {}", input.first, input.last) } else { input.label.clone() };
    let mut period = Period {
        id: Id(new_id()),
        project_id: Id(project.to_owned()),
        label,
        period_start: input.first,
        period_end: input.last,
        country,
        rule_profile: profile.profile,
        status: "open".to_owned(),
        currency,
        total_hours: "0".to_owned(),
        total_gross: "0".to_owned(),
        total_burden: "0".to_owned(),
        metadata: Stored(json!({})),
        locked_at: None,
        exported_at: None,
        posted_ref: None,
    };
    sqlx::query(
        "INSERT INTO oe_payroll_period (id, created_at, updated_at, project_id, label, period_start, period_end, \
         country, rule_profile, status, currency, total_hours, total_gross, total_burden, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4::text::date, $5::text::date, $6, $7, 'open', $8, 0, 0, 0, $9, '{}'::json \
           FROM clock_timestamp() t",
    )
    .bind(&period.id.0)
    .bind(project)
    .bind(&period.label)
    .bind(&period.period_start)
    .bind(&period.period_end)
    .bind(&period.country)
    .bind(&period.rule_profile)
    .bind(&period.currency)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let settled = rebuilt(&ctx, change.db(), &period).await?;
    keep(change.db(), &period, &settled).await?;
    note(change.db(), &period.id.0, "built", "", &user.id, json!({})).await?;
    period.total_hours = settled.hours.to_string();
    period.total_gross = settled.gross.to_string();
    period.total_burden = settled.burden.to_string();
    period.metadata = Stored(Value::Object(settled.metadata));
    let reply = made(&ctx, change.db(), period).await?.created();
    Ok(change.done(reply, NO_HISTORY, NO_EVENTS))
}

pub async fn rebuild_period(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let period = held(&ctx, &user, &mut change).await?;
    if period.status != "open" {
        let detail = "Only an open period can be rebuilt. Reopen it first.";
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let settled = rebuilt(&ctx, change.db(), &period).await?;
    keep(change.db(), &period, &settled).await?;
    note(change.db(), &period.id.0, "rebuilt", "", &user.id, json!({})).await?;
    let reply = changed(&ctx, change.db(), &period.id.0).await?;
    Ok(change.done(reply, NO_HISTORY, NO_EVENTS))
}
