//! The sales to consumers of a month that one consolidated e-invoice would carry, and why not the rest.

use std::collections::BTreeSet;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::id,
    num::Num,
    projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;
use time::{Date, Duration};

use super::{Consolidation, ODD, bound, mandate, read_day, worded};

pub struct Wanted {
    project: String,
    profile: String,
    period: String,
}

fn month(value: &Value) -> Option<String> {
    let text = value.as_str().filter(|text| text.len() == 7)?;
    let fits = text.bytes().enumerate().all(|(at, byte)| if at == 4 { byte == b'-' } else { byte.is_ascii_digit() });
    (fits && ("01"..="12").contains(&&text[5..])).then(|| text.to_owned())
}

impl Input for Wanted {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            profile: fields.get("profile_id", id)?.required()?,
            period: fields.get("period", month)?.required()?,
        })
    }
}

/// Invoices a live document carries are left out. Python looks at the newest 1000 documents only.
const INVOICES: &str = "\
    SELECT i.id, i.contact_id IS NOT NULL AS addressed, i.invoice_number, i.invoice_date, i.currency_code, \
           i.amount_subtotal::text AS net, i.tax_amount::text AS tax, i.metadata::text AS metadata \
      FROM oe_finance_invoice i \
     WHERE i.project_id = $1 AND i.invoice_direction = 'receivable' \
       AND NOT EXISTS ( \
           SELECT 1 FROM (SELECT invoice_id, status FROM oe_einvoice_clearance_document WHERE project_id = $1 \
                           ORDER BY created_at DESC LIMIT 1000) d \
            WHERE d.invoice_id = i.id AND d.status <> 'cancelled')";

#[derive(FromRow)]
struct Invoice {
    id: Id,
    addressed: bool,
    invoice_number: String,
    invoice_date: String,
    currency_code: String,
    net: Num,
    tax: Num,
    metadata: Option<Stored<Option<Record>>>,
}

#[derive(FromRow)]
struct Registration {
    country: String,
    settings: Stored<Record>,
}

#[derive(Serialize)]
struct Receipt {
    number: String,
    date: String,
    net: Num,
    tax: Num,
    gross: Num,
    source_id: Id,
    reason: Option<&'static str>,
}

#[derive(Serialize)]
struct Preview {
    period: String,
    due_date: String,
    count: usize,
    net: Num,
    tax: Num,
    total: Num,
    currency_code: String,
    included: Vec<Receipt>,
    excluded: Vec<Receipt>,
}

/// `date.fromisoformat(text[:10])`, `None` for what is no date. The forms without hyphens and those
/// with a week are left to Python.
fn day_of(text: &str) -> Result<Option<Date>, Stop> {
    let short: String = text.chars().take(10).collect();
    match read_day(&short) {
        Some(day) => Ok(Some(day)),
        None if !short.is_empty()
            && (short.contains('W') || short.bytes().filter(u8::is_ascii_digit).count() == short.len()) =>
        {
            Err(ODD)
        }
        None => Ok(None),
    }
}

/// The amount above which a sale of that day needs an invoice of its own.
fn cap(rule: &Consolidation, settings: &Record, day: Date) -> Result<Option<Num>, Stop> {
    let date = |text: &str| read_day(text).ok_or(ODD);
    if day < date(&rule.cap_effective_from)? {
        return Ok(None);
    }
    let relief = &rule.cap_relief;
    if relief.holds(settings)? && relief.until.as_deref().map(date).transpose()?.is_none_or(|last| day <= last) {
        return Ok(None);
    }
    bound(&rule.single_transaction_cap).map(Some)
}

fn planned(rule: &Consolidation, settings: &Record, invoices: Vec<Invoice>, period: String) -> Result<Preview, Stop> {
    let start = read_day(&format!("{period}-01")).ok_or(ODD)?;
    let end = start.replace_day(start.month().length(start.year())).map_err(|_| ODD)?;
    let due = end.checked_add(Duration::days(rule.due_days_after_period)).ok_or(ODD)?;
    let kept_out: BTreeSet<&str> = rule.excluded_activities.iter().map(String::as_str).collect();
    // Every receipt here is a sale to a consumer.
    let consumers =
        rule.allowed_buyer_types.is_empty() || rule.allowed_buyer_types.iter().any(|kind| kind == "consumer");
    let (mut currency, mut included, mut excluded) = (String::new(), Vec::new(), Vec::new());
    let (mut net, mut tax) = (Num::ZERO, Num::ZERO);
    for invoice in invoices {
        let meta = invoice.metadata.and_then(|meta| meta.0).unwrap_or_default();
        if invoice.addressed && meta.get("buyer_type").and_then(Value::as_str) != Some("consumer") {
            continue;
        }
        let Some(day) = day_of(&invoice.invoice_date)?.filter(|day| (start..=end).contains(day)) else { continue };
        if currency.is_empty() {
            currency = invoice.currency_code;
        }
        let activity = worded(meta.get("activity"), "")?;
        let mut receipt = Receipt {
            number: invoice.invoice_number,
            date: day.to_string(),
            net: invoice.net,
            tax: invoice.tax,
            gross: invoice.net.plus(invoice.tax)?,
            source_id: invoice.id,
            reason: None,
        };
        receipt.reason = if !consumers {
            Some("buyer_type")
        } else if kept_out.contains(activity.as_str()) {
            Some("activity")
        } else if let Some(most) = cap(rule, settings, day)?
            && receipt.gross.compare(most)?.is_gt()
        {
            Some("over_cap")
        } else {
            None
        };
        if receipt.reason.is_some() {
            excluded.push(receipt);
        } else {
            net = net.plus(receipt.net)?;
            tax = tax.plus(receipt.tax)?;
            included.push(receipt);
        }
    }
    let (net, tax) = (net.round(2)?, tax.round(2)?);
    Ok(Preview {
        period,
        due_date: due.to_string(),
        count: included.len(),
        net,
        tax,
        total: net.plus(tax)?,
        currency_code: currency,
        included,
        excluded,
    })
}

pub async fn preview(ctx: Ctx, user: Principal, wanted: Wanted, change: Change) -> Result<Written, Stop> {
    projects::check(&ctx.pool, &wanted.project, &user, Rule::Shared).await?;
    let registration: Option<Registration> =
        sqlx::query_as("SELECT country, settings::text AS settings FROM oe_einvoice_clearance_profile WHERE id = $1")
            .bind(&wanted.profile)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let registration = registration.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Registration not found"))?;
    let mandate = mandate(&registration.country).ok_or(Stop::Forward("Python words this refusal"))?;
    let Some(rule) = &mandate.lifecycle.consolidation else {
        let message = format!("{} has no consolidated e-invoice.", mandate.label);
        return Err(Refusal::new(StatusCode::CONFLICT, json!({ "message": message })).into());
    };
    let invoices: Vec<Invoice> =
        sqlx::query_as(INVOICES).bind(&wanted.project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let reply = Reply::json(&planned(rule, &registration.settings.0, invoices, wanted.period)?)?;
    Ok(change.done(reply, History::Silent("nothing is changed"), Events::Silent("nothing is changed")))
}
