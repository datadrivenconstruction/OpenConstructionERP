//! Leads. The email and phone of a lead are whole only for the person it is assigned to, a
//! manager or an administrator.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask, moment,
    stored::{Id, failed},
};
use serde::Serialize;
use sqlx::{FromRow, PgConnection};

#[derive(Serialize, FromRow)]
pub(crate) struct Lead {
    id: Id,
    account_id: Option<Id>,
    contact_name: String,
    contact_email: Option<String>,
    contact_phone: Option<String>,
    source: String,
    status: String,
    assigned_to: Option<Id>,
    qualification_notes: String,
    qualified_at: Option<String>,
    converted_at: Option<String>,
    converted_opportunity_id: Option<Id>,
    created_at: String,
    updated_at: String,
}

/// `SELECT` of leads from `t`, with what follows it.
macro_rules! leads {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, t.account_id, t.contact_name, t.contact_email, t.contact_phone, t.source, t.status, \
             t.assigned_to, t.qualification_notes, t.qualified_at, t.converted_at, t.converted_opportunity_id, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_crm_lead t ",
            $tail
        )
    };
}

fn masked_email(email: &str) -> Option<String> {
    let (local, domain) = email.split_once('@')?;
    let first: String = local.chars().take(1).collect();
    Some(format!("{first}***@{domain}"))
}

/// Another script's digits count as digits in Python in ways not repeated here.
fn masked_phone(phone: &str) -> Result<Option<String>, Stop> {
    if phone.chars().any(|c| !c.is_ascii() && c.is_numeric()) {
        return Err(Stop::Forward("a phone number in digits of another script"));
    }
    let digits: String = phone.chars().filter(char::is_ascii_digit).collect();
    if digits.len() <= 4 {
        return Ok(None);
    }
    let prefix: String = if phone.starts_with('+') { phone.chars().take(3).collect() } else { digits[..2].to_owned() };
    Ok(Some(format!("{prefix}…{}", &digits[digits.len() - 3..])))
}

fn redacted(mut lead: Lead, user: &Principal) -> Result<Lead, Stop> {
    let privileged = matches!(user.role.to_lowercase().as_str(), "admin" | "manager");
    if privileged || lead.assigned_to.as_ref().is_some_and(|owner| owner.0 == user.id) {
        return Ok(lead);
    }
    lead.contact_email = lead.contact_email.as_deref().and_then(masked_email);
    lead.contact_phone = match lead.contact_phone.as_deref() {
        Some(phone) => masked_phone(phone)?,
        None => None,
    };
    Ok(lead)
}

/// A filter as Python compares it: any text the database takes.
fn filter<'a>(ctx: &'a Ctx, name: &str) -> Result<Option<&'a str>, Stop> {
    match ctx.query(name) {
        Some(value) if value.contains('\0') => Err(Stop::Forward("a filter the database refuses")),
        value => Ok(value),
    }
}

/// The lead as the change leaves it, masked for whoever asked for it.
pub(crate) async fn answered(db: &mut PgConnection, id: &str, user: &Principal) -> Result<Reply, Stop> {
    let row: Lead = sqlx::query_as(leads!("WHERE t.id = $1")).bind(id).fetch_one(db).await.map_err(failed)?;
    Reply::json(&redacted(row, user)?)
}

pub(crate) async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let status = filter(&ctx, "status")?;
    let source = filter(&ctx, "source")?;
    let assigned = ask::id(&ctx, "assigned_to")?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 200)?.unwrap_or(50);
    let rows: Vec<Lead> = sqlx::query_as(leads!(
        "WHERE ($1::text IS NULL OR t.status = $1) AND ($2::text IS NULL OR t.assigned_to = $2) \
         AND ($3::text IS NULL OR t.source = $3) ORDER BY t.created_at DESC OFFSET $4 LIMIT $5"
    ))
    .bind(status)
    .bind(assigned)
    .bind(source)
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let rows: Vec<Lead> = rows.into_iter().map(|lead| redacted(lead, &user)).collect::<Result<_, _>>()?;
    Reply::json(&rows)
}

pub(crate) async fn one(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Lead> = sqlx::query_as(leads!("WHERE t.id = $1"))
        .bind(ctx.id("lead_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&redacted(row.ok_or(Stop::Forward("no such lead"))?, &user)?)
}
