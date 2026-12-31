//! The rent roll: what each held lease charges now and in a year, `leasing/service.py`.

use std::collections::HashMap;

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, ask, num::Num, num::Plain, text};
use serde::{Serialize, Serializer};
use sqlx::FromRow;
use time::{Date, Month, OffsetDateTime};

#[derive(FromRow)]
struct Held {
    id: String,
    code: String,
    unit_kind: String,
    unit_ref: String,
    unit_label: String,
    tenant_contact_id: String,
    status: String,
    start_date: String,
    end_date: String,
    currency: String,
    frequency: String,
    rent_amount: String,
    deposit: String,
    break_date: Option<String>,
}

const LEASES: &str = "SELECT id, code, unit_kind, unit_ref, unit_label, tenant_contact_id, status, \
     start_date::text AS start_date, end_date::text AS end_date, currency, frequency, \
     rent_amount::text AS rent_amount, deposit::text AS deposit, break_date::text AS break_date \
     FROM (SELECT * FROM oe_leasing_lease WHERE project_id = $1 ORDER BY code LIMIT 10000) s \
     WHERE status IN ('active', 'notice') ORDER BY code";

#[derive(FromRow)]
struct Due {
    lease_id: String,
    seq: i32,
    period_start: String,
    period_end: String,
    due_date: String,
    amount: String,
}

const LINES: &str = "SELECT lease_id, seq, period_start::text AS period_start, period_end::text AS period_end, \
     due_date::text AS due_date, amount::text AS amount FROM oe_leasing_schedule_line \
     WHERE lease_id = ANY($1) ORDER BY oe_leasing_schedule_line.period_start";

const NAMES: &str = "SELECT id, COALESCE(NULLIF(company_name, ''), NULLIF(legal_name, ''), \
     concat_ws(' ', NULLIF(first_name, ''), NULLIF(last_name, ''))) FROM oe_contacts_contact WHERE id = ANY($1)";

#[derive(Serialize)]
struct Row {
    lease_id: String,
    code: String,
    unit_kind: String,
    unit_ref: String,
    unit_label: String,
    tenant_contact_id: String,
    tenant_name: String,
    status: String,
    start_date: String,
    end_date: String,
    currency: String,
    frequency: String,
    current_rent: String,
    annual_rent: String,
    deposit: String,
    next_due_date: Option<String>,
    break_date: Option<String>,
}

/// Currencies in the order their first lease comes.
struct Totals(Vec<(String, Num)>);

impl Serialize for Totals {
    fn serialize<S: Serializer>(&self, out: S) -> Result<S::Ok, S::Error> {
        out.collect_map(self.0.iter().map(|(currency, total)| (currency, Plain(*total).to_string())))
    }
}

#[derive(Serialize)]
struct Roll {
    as_of: String,
    items: Vec<Row>,
    totals: Totals,
}

pub(crate) fn date(stored: &str) -> Result<Date, Stop> {
    text::day(stored).ok_or(Stop::Forward("a stored date that cannot be read"))
}

pub(crate) fn number(stored: &str) -> Result<Num, Stop> {
    Num::read(stored)?.ok_or(Stop::Forward("a stored amount that is no number"))
}

/// `add_months`: the last day of a month stays the last day.
pub(crate) fn add_months(anchor: Date, months: i32) -> Result<Date, Stop> {
    const OUT: Stop = Stop::Forward("a date out of range");
    let total = i32::from(u8::from(anchor.month())) - 1 + months;
    let year = anchor.year() + total.div_euclid(12);
    let month = u8::try_from(total.rem_euclid(12) + 1).ok().and_then(|month| Month::try_from(month).ok()).ok_or(OUT)?;
    let last = month.length(year);
    let day = if anchor.day() == anchor.month().length(anchor.year()) { last } else { anchor.day().min(last) };
    Date::from_calendar_date(year, month, day).map_err(|_| OUT)
}

pub(crate) async fn rent_roll(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let as_of = ask::day(&ctx, "as_of")?.unwrap_or_else(|| OffsetDateTime::now_utc().date());
    let leases: Vec<Held> = sqlx::query_as(LEASES).bind(project).fetch_all(&ctx.pool).await?;
    let ids: Vec<String> = leases.iter().map(|lease| lease.id.clone()).collect();
    let due: Vec<Due> = sqlx::query_as(LINES).bind(&ids).fetch_all(&ctx.pool).await?;
    let mut by_lease: HashMap<&str, Vec<&Due>> = HashMap::new();
    for line in &due {
        by_lease.entry(line.lease_id.as_str()).or_default().push(line);
    }
    let tenants: Vec<String> = leases.iter().map(|lease| lease.tenant_contact_id.clone()).collect();
    let names: Vec<(String, Option<String>)> = sqlx::query_as(NAMES).bind(&tenants).fetch_all(&ctx.pool).await?;
    let names: HashMap<String, Option<String>> = names.into_iter().collect();

    let mut items = Vec::with_capacity(leases.len());
    let mut totals: Vec<(String, Num)> = Vec::new();
    for lease in leases {
        let own = by_lease.get(lease.id.as_str()).map_or(&[][..], Vec::as_slice);
        let step = match lease.frequency.as_str() {
            "quarterly" => 3,
            "semiannual" => 6,
            "annual" => 12,
            _ => 1,
        };
        let start = date(&lease.start_date)?;
        // A prorated last period would understate the rent, so the latest full period stands for it.
        let (mut next, mut current, mut reference) = (None, None, None);
        for line in own {
            let (from, to) = (date(&line.period_start)?, date(&line.period_end)?);
            if next.is_none() && date(&line.due_date)? > as_of {
                next = Some(line.due_date.clone());
            }
            let whole = add_months(start, line.seq * step)?.previous_day().is_some_and(|end| to >= end);
            if current.is_none() && from <= as_of && as_of <= to {
                current = Some((*line, whole));
            }
            if whole && from <= as_of {
                reference = Some(*line);
            }
        }
        if let Some((line, true)) = current {
            reference = Some(line);
        }
        let rent = number(reference.map_or(&lease.rent_amount, |line| &line.amount))?;
        let annual = rent.times(Num::new(12, 0))?.over(Num::new(step.unsigned_abs().into(), 0))?.round(2)?;
        match totals.iter_mut().find(|(currency, _)| *currency == lease.currency) {
            Some((_, total)) => *total = total.plus(annual)?,
            None => totals.push((lease.currency.clone(), annual)),
        }
        items.push(Row {
            tenant_name: names.get(&lease.tenant_contact_id).cloned().flatten().unwrap_or_default(),
            current_rent: Plain(rent.round(2)?).to_string(),
            annual_rent: Plain(annual).to_string(),
            deposit: Plain(number(&lease.deposit)?.round(2)?).to_string(),
            next_due_date: next,
            lease_id: lease.id,
            code: lease.code,
            unit_kind: lease.unit_kind,
            unit_ref: lease.unit_ref,
            unit_label: lease.unit_label,
            tenant_contact_id: lease.tenant_contact_id,
            status: lease.status,
            start_date: lease.start_date,
            end_date: lease.end_date,
            currency: lease.currency,
            frequency: lease.frequency,
            break_date: lease.break_date,
        });
    }
    Reply::json(&Roll { as_of: as_of.to_string(), items, totals: Totals(totals) })
}
