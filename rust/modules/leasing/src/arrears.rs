//! Overdue rent as finance sees it: `LeasingService.arrears` with `open_balance` of `finance/ageing.py`.

use std::collections::HashMap;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    num::{Num, Plain},
    text,
};
use serde::{Serialize, Serializer};
use sqlx::FromRow;
use time::{Date, Duration, OffsetDateTime};

#[derive(FromRow)]
struct Held {
    id: String,
    code: String,
    unit_ref: String,
    unit_label: String,
    tenant_contact_id: String,
}

#[derive(FromRow)]
struct Billed {
    id: String,
    invoice_number: String,
    currency_code: String,
    invoice_date: String,
    due_date: Option<String>,
    amount_total: String,
    retention_amount: String,
    payment_terms_days: Option<String>,
}

#[derive(FromRow)]
struct Paid {
    invoice_id: String,
    amount: String,
    payment_date: Option<String>,
    withholding_amount: Option<String>,
    is_refund: Option<bool>,
}

const LEASES: &str = "SELECT id::text AS id, code, unit_ref, unit_label, tenant_contact_id FROM oe_leasing_lease \
     WHERE project_id = $1 ORDER BY code LIMIT 10000";
const LINES: &str = "SELECT lease_id::text, invoice_id::text FROM oe_leasing_schedule_line \
     WHERE lease_id = ANY($1) ORDER BY oe_leasing_schedule_line.period_start";
const INVOICES: &str = "SELECT i.id::text AS id, i.invoice_number, COALESCE(i.currency_code, '') AS currency_code, \
     i.invoice_date::text AS invoice_date, i.due_date::text AS due_date, i.amount_total::text AS amount_total, \
     i.retention_amount::text AS retention_amount, i.payment_terms_days::text AS payment_terms_days \
     FROM oe_finance_invoice i JOIN oe_projects_project j ON j.id = i.project_id \
     WHERE i.status IN ('pending', 'approved', 'sent') AND i.id::text = ANY($1) \
     AND i.invoice_direction = 'receivable' LIMIT 50000";
const PAYMENTS: &str = "SELECT invoice_id::text AS invoice_id, amount::text AS amount, \
     payment_date::text AS payment_date, withholding_amount::text AS withholding_amount, is_refund \
     FROM oe_finance_payment WHERE invoice_id::text = ANY($1)";
const NAMES: &str = "SELECT id::text, COALESCE(NULLIF(company_name, ''), NULLIF(legal_name, ''), \
     concat_ws(' ', NULLIF(first_name, ''), NULLIF(last_name, ''))) FROM oe_contacts_contact \
     WHERE id::text = ANY($1)";

fn number(stored: &str) -> Result<Num, Stop> {
    Num::read(stored)?.ok_or(Stop::Forward("a stored amount that is no number"))
}

/// `_iso`: nothing for an empty text. Another form is Python's to read.
fn day(stored: Option<&str>) -> Result<Option<Date>, Stop> {
    let Some(stored) = stored.filter(|stored| !stored.is_empty()) else { return Ok(None) };
    let head: String = stored.chars().take(10).collect();
    text::day(&head).map(Some).ok_or(Stop::Forward("a stored date Python reads another way"))
}

/// Pairs in the order they were first met, written as an object.
struct Kept<V>(Vec<(String, V)>);

impl<V> Kept<V> {
    fn entry(&mut self, key: &str, first: impl FnOnce() -> V) -> &mut V {
        let at = self.0.iter().position(|(held, _)| held == key).unwrap_or_else(|| {
            self.0.push((key.to_owned(), first()));
            self.0.len() - 1
        });
        &mut self.0[at].1
    }
}

impl<V: Serialize> Serialize for Kept<V> {
    fn serialize<S: Serializer>(&self, out: S) -> Result<S::Ok, S::Error> {
        out.collect_map(self.0.iter().map(|(key, value)| (key, value)))
    }
}

#[derive(Serialize)]
struct Row {
    lease_id: String,
    code: String,
    unit_label: String,
    tenant_contact_id: String,
    tenant_name: String,
    currency: String,
    invoice_id: String,
    invoice_number: String,
    due_date: Option<String>,
    days_past_due: i64,
    bucket: &'static str,
    total: String,
    paid: String,
    due: String,
}

#[derive(Serialize)]
struct Arrears {
    as_of: String,
    items: Vec<Row>,
    totals: Kept<Kept<String>>,
}

fn bucket(days: i64) -> &'static str {
    match days {
        ..=30 => "1_30",
        31..=60 => "31_60",
        61..=90 => "61_90",
        _ => "over_90",
    }
}

/// `int(str(terms).strip())`, zero where there are none.
fn terms(stored: Option<&str>) -> Result<i64, Stop> {
    let Some(stored) = stored.filter(|stored| !stored.is_empty()) else { return Ok(0) };
    let digits = text::py_strip(stored);
    if digits.is_empty() || digits.len() > 4 || !digits.bytes().all(|b| b.is_ascii_digit()) {
        return Err(Stop::Forward("payment terms Python reads another way"));
    }
    digits.parse().map_err(|_| Stop::Forward("payment terms out of range"))
}

pub(crate) async fn arrears(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let as_of = ask::day(&ctx, "as_of")?.unwrap_or_else(|| OffsetDateTime::now_utc().date());
    let leases: Vec<Held> = sqlx::query_as(LEASES).bind(project).fetch_all(&ctx.pool).await?;
    let ids: Vec<&str> = leases.iter().map(|lease| lease.id.as_str()).collect();
    let lines: Vec<(String, Option<String>)> = sqlx::query_as(LINES).bind(&ids).fetch_all(&ctx.pool).await?;
    let by_id: HashMap<&str, &Held> = leases.iter().map(|lease| (lease.id.as_str(), lease)).collect();
    let mut lease_of: HashMap<String, &Held> = HashMap::new();
    for (lease, invoice) in lines {
        if let (Some(invoice), Some(lease)) = (invoice, by_id.get(lease.as_str())) {
            lease_of.insert(invoice, lease);
        }
    }
    let mut items: Vec<Row> = Vec::new();
    let mut totals: Kept<Kept<Num>> = Kept(Vec::new());
    if !lease_of.is_empty() {
        let wanted: Vec<&str> = lease_of.keys().map(String::as_str).collect();
        let invoices: Vec<Billed> = sqlx::query_as(INVOICES).bind(&wanted).fetch_all(&ctx.pool).await?;
        let paid: Vec<Paid> = sqlx::query_as(PAYMENTS).bind(&wanted).fetch_all(&ctx.pool).await?;
        let tenants: Vec<&str> = leases.iter().map(|lease| lease.tenant_contact_id.as_str()).collect();
        let names: Vec<(String, Option<String>)> = sqlx::query_as(NAMES).bind(&tenants).fetch_all(&ctx.pool).await?;
        let names: HashMap<String, Option<String>> = names.into_iter().collect();
        for invoice in invoices {
            let Some(lease) = lease_of.get(&invoice.id) else { continue };
            let (mut cash, mut withheld) = (Num::ZERO, Num::ZERO);
            for payment in paid.iter().filter(|payment| payment.invoice_id == invoice.id) {
                if day(payment.payment_date.as_deref())?.is_some_and(|on| on > as_of) {
                    continue;
                }
                let amount = number(&payment.amount)?;
                if payment.is_refund.unwrap_or(false) {
                    cash = cash.minus(amount)?;
                    continue;
                }
                cash = cash.plus(amount)?;
                withheld = withheld.plus(number(payment.withholding_amount.as_deref().unwrap_or("0"))?)?;
            }
            let total = number(&invoice.amount_total)?;
            let mut retention = number(&invoice.retention_amount)?;
            if withheld.compare(retention)?.is_gt() {
                retention = withheld;
            }
            let remainder = total.minus(retention)?.minus(cash)?;
            let owed = if remainder.compare(Num::ZERO)?.is_gt() { remainder } else { Num::ZERO };
            let owed = owed.round(2)?;
            let due_on = match day(invoice.due_date.as_deref())? {
                Some(due) => Some(due),
                None => match day(Some(&invoice.invoice_date))? {
                    Some(issued) => issued
                        .checked_add(Duration::days(terms(invoice.payment_terms_days.as_deref())?))
                        .map(Some)
                        .ok_or(Stop::Forward("a due date out of range"))?,
                    None => None,
                },
            };
            let days = due_on.map_or(0, |due| (as_of - due).whole_days());
            if !owed.is_positive() || days <= 0 {
                continue;
            }
            let of_currency = totals.entry(&invoice.currency_code, || Kept(Vec::new()));
            for key in [bucket(days), "total"] {
                let sum = of_currency.entry(key, || Num::ZERO);
                *sum = sum.plus(owed)?;
            }
            let label = if lease.unit_label.is_empty() { &lease.unit_ref } else { &lease.unit_label };
            items.push(Row {
                lease_id: lease.id.clone(),
                code: lease.code.clone(),
                unit_label: label.clone(),
                tenant_contact_id: lease.tenant_contact_id.clone(),
                tenant_name: names.get(&lease.tenant_contact_id).cloned().flatten().unwrap_or_default(),
                currency: invoice.currency_code.clone(),
                invoice_id: invoice.id,
                invoice_number: invoice.invoice_number,
                due_date: due_on.map(|due| due.to_string()),
                days_past_due: days,
                bucket: bucket(days),
                total: Plain(total.round(2)?).to_string(),
                paid: Plain(cash.round(2)?).to_string(),
                due: Plain(owed).to_string(),
            });
        }
    }
    items.sort_by_key(|row| -row.days_past_due);
    let totals = totals
        .0
        .into_iter()
        .map(|(currency, sums)| {
            let sums = sums
                .0
                .into_iter()
                .map(|(key, sum)| Ok((key, Plain(sum.round(2)?).to_string())))
                .collect::<Result<Vec<_>, Stop>>()?;
            Ok((currency, Kept(sums)))
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&Arrears { as_of: as_of.to_string(), items, totals: Kept(totals) })
}
