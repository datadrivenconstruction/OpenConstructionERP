//! The payment certificate of a progress claim: what `hakedis_source` reads from the claim, the schedule
//! of values and the claims before it, and the routes.

use std::{
    cmp::Ordering,
    collections::{HashMap, HashSet},
};

use http::Method;
use oe_core::{
    Access, Change, Ctx, Module, Outcome, Principal, Reply, State, Stop, Written, bill::minor_units, num::Num,
    stored::failed, text::py_strip,
};
use serde_json::{Map, Value};
use sqlx::{FromRow, PgConnection};
use time::{Date, OffsetDateTime, UtcOffset};

use super::{
    calc::{Party, WorkLine},
    document::{
        Kit, Prior, Source, address_line, not_available, own_company, save_line, save_options, save_taxes, view,
    },
    entry::{NewLine, NewOptions, NewTaxes, answer, asked, locale},
    layout::{has_layout, languages},
};
use crate::{
    claimed,
    closing::{agreed, bare, record},
    plan::day,
};

pub(crate) mod application;

const PATH: &str = "/api/v1/contracts/progress-claims/{claim_id}/hakedis";
const LINE: &str = "/api/v1/contracts/progress-claims/{claim_id}/hakedis/lines/{line_key}";
const OPTIONS: &str = "/api/v1/contracts/progress-claims/{claim_id}/hakedis/options";
const TAXES: &str = "/api/v1/contracts/progress-claims/{claim_id}/hakedis/taxes";
const APPLICATION: &str = "/api/v1/contracts/progress-claims/{claim_id}/payment-application";
const FORM: &str = "/api/v1/contracts/progress-claims/{claim_id}/{form_slug}";
const GONE: Stop = Stop::Forward("a claim that is no longer there");
const TWICE: Stop = Stop::Forward("a claim that bills a line twice");

pub(crate) fn add(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the contract",
    };
    let update = || of("contracts.update");
    module
        .get("get_payment_application", APPLICATION, of("contracts.read"), State::On, application::shown)
        .get("get_form_application", FORM, of("contracts.read"), State::On, application::on_form)
        .get("get_claim_hakedis", PATH, of("contracts.read"), State::On, shown)
        .reading(asked)
        .write_body("put_claim_hakedis_line", Method::PUT, LINE, update(), State::On, put_line)
        .reading(asked)
        .write_body("put_claim_hakedis_options", Method::PUT, OPTIONS, update(), State::On, put_options)
        .reading(asked)
        .write_body("put_claim_hakedis_taxes", Method::PUT, TAXES, update(), State::On, put_taxes)
        .reading(asked)
}

#[derive(FromRow)]
struct Agreed {
    project: String,
    code: String,
    title: String,
    contract_type: String,
    counterparty_type: String,
    counterparty: Option<String>,
    start: Option<String>,
    end: Option<String>,
    total: Num,
    original: Option<Num>,
    currency: String,
    retention: Num,
    terms: Option<String>,
    metadata: Option<String>,
    project_name: String,
    project_currency: String,
    country: Option<String>,
    subdivision: Option<String>,
}

const CONTRACT: &str = "\
    SELECT c.project_id AS project, c.code, c.title, c.contract_type, c.counterparty_type, \
           c.counterparty_id AS counterparty, c.start_date AS start, c.end_date AS \"end\", \
           c.total_value::text AS total, c.original_contract_value::text AS original, c.currency, \
           c.retention_percent::text AS retention, c.terms::text AS terms, c.metadata::text AS metadata, \
           p.name AS project_name, p.currency AS project_currency, p.country_code AS country, \
           p.subdivision_code AS subdivision \
      FROM oe_contracts_contract c JOIN oe_projects_project p ON p.id = c.project_id WHERE c.id = $1";

#[derive(FromRow)]
pub(crate) struct Claim {
    pub(crate) id: String,
    number: String,
    pub(crate) status: String,
    currency: String,
    pub(crate) gross: Num,
    pub(crate) retention: Num,
    period_from: Option<Date>,
    period_to: Option<Date>,
    period_start: Option<String>,
    period_end: Option<String>,
    applied: Option<Date>,
    dated: Option<String>,
    created: OffsetDateTime,
    metadata: Option<String>,
    net: Num,
    submitted: Option<Num>,
    /// What the retention engine froze: completed and stored to date, and held of it.
    completed: Option<Num>,
    held: Option<Num>,
    /// What the gross was taken from.
    basis: Option<String>,
}

impl Claim {
    fn settled(&self) -> bool {
        matches!(self.status.as_str(), "certified" | "paid")
    }

    /// `claim_order_key`: without an end of its period it stands on the day it was raised.
    pub(crate) fn order(&self) -> (Date, OffsetDateTime, &str) {
        let raised = self.created.to_offset(UtcOffset::UTC);
        (self.period_to.unwrap_or(raised.date()), raised, &self.number)
    }
}

pub(crate) const CLAIMS: &str = "\
    SELECT id, claim_number AS number, status, currency, gross_amount::text AS gross, \
           retention_amount::text AS retention, period_from, period_to, period_start, period_end, \
           application_date AS applied, claim_date AS dated, created_at AS created, metadata::text AS metadata, \
           net_due::text AS net, submitted_net_due::text AS submitted, \
           completed_stored_to_date::text AS completed, retention_held_to_date::text AS held, gross_basis AS basis \
      FROM oe_contracts_progress_claim WHERE contract_id = $1";

/// `prior_claims`: the claims before this one in billing order that count as certified. A claim that has
/// left draft keeps to the ones it counted then.
pub(crate) fn counted(claims: &[Claim], at: usize) -> Result<Vec<&Claim>, Stop> {
    let earlier = claims[..at].iter().filter(|claim| claim.status != "rejected");
    if claims[at].status == "draft" {
        return Ok(earlier.filter(|claim| claim.status != "draft").collect());
    }
    let metadata = record(claims[at].metadata.as_deref())?;
    Ok(match metadata.get("prior_claim_ids") {
        Some(Value::Array(ids)) => {
            let ids: HashSet<&str> = ids.iter().filter_map(Value::as_str).collect();
            earlier.filter(|claim| ids.contains(claim.id.as_str())).collect()
        }
        _ => earlier.collect(),
    })
}

#[derive(FromRow)]
struct Scheduled {
    id: String,
    parent: Option<String>,
    code: String,
    description: String,
    section: Option<String>,
    unit: Option<String>,
    quantity: Num,
    rate: Num,
    value: Num,
}

const SCHEDULE: &str = "\
    SELECT id, parent_line_id AS parent, code, description, scope_section AS section, unit, \
           quantity::text AS quantity, unit_rate::text AS rate, total_value::text AS value \
      FROM oe_contracts_contract_line WHERE contract_id = $1 ORDER BY order_index, code";

#[derive(FromRow)]
pub(crate) struct Billed {
    pub(crate) id: String,
    pub(crate) claim: String,
    pub(crate) line: String,
    quantity: Num,
    pub(crate) value: Num,
    percent: Num,
    pub(crate) cumulative: Num,
    pub(crate) prior: Option<Num>,
    pub(crate) stored: Option<Num>,
    retained: Option<Num>,
    retained_stored: Option<Num>,
}

pub(crate) const BILLED: &str = "\
    SELECT l.id, l.progress_claim_id AS claim, l.contract_line_id AS line, l.period_completed_qty::text AS quantity, \
           l.period_completed_value::text AS value, l.period_completed_pct::text AS percent, \
           l.cumulative_completed_value::text AS cumulative, l.prior_completed_value::text AS prior, \
           l.materials_stored_value::text AS stored, l.retention_to_date::text AS retained, \
           l.retention_stored_to_date::text AS retained_stored \
      FROM oe_contracts_progress_claim_line l \
      JOIN oe_contracts_progress_claim c ON c.id = l.progress_claim_id WHERE c.contract_id = $1";

fn floored(value: Num) -> Num {
    if value.is_negative() { Num::ZERO } else { value }
}

/// The columns D, F and G of a row of the continuation sheet, unrounded.
#[derive(Clone, Copy)]
struct Columns {
    previous: Num,
    stored: Num,
    total: Num,
}

/// `_exact_columns`, without what is held back.
fn columns(line: Option<&Billed>, unbilled: Num) -> Result<Columns, Stop> {
    let Some(line) = line else { return Ok(Columns { previous: unbilled, stored: Num::ZERO, total: unbilled }) };
    let previous = match line.prior {
        Some(prior) => prior,
        None => floored(line.cumulative.minus(line.value)?),
    };
    let stored = line.stored.unwrap_or(Num::ZERO);
    Ok(Columns { previous, stored, total: previous.plus(line.value)?.plus(stored)? })
}

/// `_allocate_to_cents`: each row goes down to its unit, and what the column is then short of goes to
/// the rows that lost the most.
fn allocate(exact: &[Num], places: u32) -> Result<Vec<Num>, Stop> {
    let unit = Num::new(1, places);
    let (mut sum, mut given) = (Num::ZERO, Num::ZERO);
    let (mut kept, mut lost) = (Vec::with_capacity(exact.len()), Vec::with_capacity(exact.len()));
    for (at, &value) in exact.iter().enumerate() {
        let mut floor = value.round_down(places)?;
        if floor.compare(value)?.is_gt() {
            floor = floor.minus(unit)?;
        }
        sum = sum.plus(value)?;
        given = given.plus(floor)?;
        lost.push((value.minus(floor)?, at));
        kept.push(floor);
    }
    // The losses are all below one unit, so they always compare. The sort keeps the order of the rows.
    lost.sort_by(|a, b| b.0.compare(a.0).unwrap_or(Ordering::Equal));
    let mut short = sum.round(places)?.minus(given)?;
    for (_, at) in lost {
        if !short.is_positive() {
            break;
        }
        kept[at] = kept[at].plus(unit)?;
        short = short.minus(unit)?;
    }
    Ok(kept)
}

/// What the sheet prints as billed before and as billed in this period, for each row.
fn printed(exact: &[Columns], places: u32) -> Result<Vec<(Num, Num)>, Stop> {
    let totals = allocate(&exact.iter().map(|row| row.total).collect::<Vec<_>>(), places)?;
    exact
        .iter()
        .zip(totals)
        .map(|(row, total)| {
            let previous = row.previous.round(places)?;
            Ok((bare(Some(previous)), bare(Some(total.minus(previous)?.minus(row.stored.round(places)?)?))))
        })
        .collect()
}

fn share(part: Num, whole: Num) -> Result<Option<Num>, Stop> {
    if whole.is_positive() { Ok(Some(part.over(whole)?.times(Num::HUNDRED)?)) } else { Ok(None) }
}

fn first<const N: usize>(texts: [&str; N]) -> String {
    texts.into_iter().find(|text| !text.is_empty()).unwrap_or_default().to_owned()
}

/// What the claims of a contract billed, by line.
struct Ledger<'a> {
    now: HashMap<&'a str, &'a Billed>,
    before: HashMap<&'a str, Num>,
    quantity: HashMap<&'a str, Num>,
    percent: HashMap<&'a str, Num>,
    /// Gross of the claims before that no line of theirs carries.
    outside: Num,
}

impl<'a> Ledger<'a> {
    fn of(billed: &'a [Billed], claim: &str, prior: &[&Claim]) -> Result<Self, Stop> {
        let mut ledger = Self {
            now: HashMap::new(),
            before: HashMap::new(),
            quantity: HashMap::new(),
            percent: HashMap::new(),
            outside: Num::ZERO,
        };
        for line in billed.iter().filter(|line| line.claim == claim) {
            if ledger.now.insert(&line.line, line).is_some() {
                return Err(TWICE);
            }
        }
        for claim in prior {
            let (mut sum, mut seen) = (Num::ZERO, HashSet::new());
            for line in billed.iter().filter(|line| line.claim == claim.id) {
                if !seen.insert(line.line.as_str()) {
                    return Err(TWICE);
                }
                sum = sum.plus(line.value)?;
                let value = ledger.before.entry(&line.line).or_insert(Num::ZERO);
                *value = value.plus(line.value)?;
                let quantity = ledger.quantity.entry(&line.line).or_insert(Num::ZERO);
                *quantity = quantity.plus(bare(Some(line.quantity)))?;
                // A percent is to date, so the latest claim counts.
                if !line.percent.is_zero() {
                    ledger.percent.insert(&line.line, line.percent);
                }
            }
            ledger.outside = ledger.outside.plus(floored(bare(Some(claim.gross)).minus(sum)?))?;
        }
        Ok(ledger)
    }

    /// `sheet_sov_lines`: a line that sums up others is left out unless it was billed itself.
    fn listed(&self, schedule: Vec<Scheduled>) -> Vec<Scheduled> {
        let parents: HashSet<String> = schedule.iter().filter_map(|line| line.parent.clone()).collect();
        let billed = |id: &str| self.now.contains_key(id) || !Self::sum(&self.before, id).is_zero();
        schedule.into_iter().filter(|line| !parents.contains(&line.id) || billed(&line.id)).collect()
    }

    fn sum(of: &HashMap<&str, Num>, line: &str) -> Num {
        of.get(line).copied().unwrap_or(Num::ZERO)
    }
}

/// A row for each line of the schedule, and one for what earlier claims billed outside of it.
fn rows(
    schedule: Vec<Scheduled>,
    ledger: &Ledger<'_>,
    measured: bool,
    places: u32,
    outside: impl FnOnce() -> Result<String, Stop>,
) -> Result<Vec<WorkLine>, Stop> {
    let listed = ledger.listed(schedule);

    let mut exact = Vec::with_capacity(listed.len() + 1);
    let mut scheduled_total = Num::ZERO;
    for line in &listed {
        let now = ledger.now.get(line.id.as_str()).copied();
        exact.push(columns(now, Ledger::sum(&ledger.before, &line.id))?);
        scheduled_total = scheduled_total.plus(bare(Some(line.value)))?;
    }
    if ledger.outside.is_positive() {
        exact.push(Columns { previous: ledger.outside, stored: Num::ZERO, total: ledger.outside });
    }
    let mut printed = printed(&exact, places)?.into_iter();

    let mut lines = Vec::with_capacity(exact.len());
    for (line, (previous, period)) in listed.into_iter().zip(printed.by_ref()) {
        let (now, value) = (ledger.now.get(line.id.as_str()), bare(Some(line.value)));
        let mut row = WorkLine {
            code: line.code,
            description: line.description,
            unit: line.unit.unwrap_or_default(),
            section: line.section.unwrap_or_default(),
            contract_amount: Some(value),
            stated_previous_amount: Some(previous),
            stated_period_amount: Some(period),
            ..WorkLine::default()
        };
        if measured {
            row.contract_quantity = Some(bare(Some(line.quantity)));
            row.previous_quantity = Some(Ledger::sum(&ledger.quantity, &line.id));
            row.period_quantity = Some(now.map_or(Num::ZERO, |now| bare(Some(now.quantity))));
            row.unit_price = Some(bare(Some(line.rate)));
        } else {
            let before = match ledger.percent.get(line.id.as_str()) {
                Some(&percent) => Some(percent),
                None => share(previous, value)?,
            };
            let to_date = match now {
                None => before,
                Some(now) if !now.percent.is_zero() => Some(now.percent),
                Some(_) => share(previous.plus(period)?, value)?,
            };
            row.weight_pct = share(value, scheduled_total)?;
            row.previous_pct = before;
            row.period_pct = to_date.zip(before).map(|(to_date, before)| to_date.minus(before)).transpose()?;
        }
        lines.push(row);
    }
    if let Some((previous, period)) = printed.next() {
        lines.push(WorkLine {
            description: outside()?,
            stated_previous_amount: Some(previous),
            stated_period_amount: Some(period),
            ..WorkLine::default()
        });
    }
    Ok(lines)
}

#[derive(FromRow)]
struct Firm {
    contact: bool,
    company_name: Option<String>,
    first_name: Option<String>,
    last_name: Option<String>,
    contact_legal: Option<String>,
    vat_number: Option<String>,
    tax_office: Option<String>,
    contact_address: Option<String>,
    subcontractor: bool,
    legal_name: Option<String>,
    trade_name: Option<String>,
    tax_id: Option<String>,
    address: Option<String>,
}

const FIRM: &str = "\
    SELECT c.id IS NOT NULL AS contact, c.company_name, c.first_name, c.last_name, c.legal_name AS contact_legal, \
           c.vat_number, c.tax_office, c.address::text AS contact_address, \
           s.id IS NOT NULL AS subcontractor, s.legal_name, s.trade_name, s.tax_id, s.address::text AS address \
      FROM (SELECT $1::text AS id) k \
      LEFT JOIN oe_contacts_contact c ON c.id = k.id \
      LEFT JOIN oe_subcontractors_subcontractor s ON s.id = k.id";

fn address(stored: Option<&str>) -> Result<String, Stop> {
    let Some(stored) = stored else { return Ok(String::new()) };
    address_line(&serde_json::from_str(stored).map_err(|_| Stop::Forward("an address that is no JSON"))?)
}

/// `_hakedis_party`: the register the contract names is asked first.
async fn counterparty(db: &mut PgConnection, contract: &Agreed) -> Result<Party, Stop> {
    let Some(id) = &contract.counterparty else { return Ok(Party::default()) };
    let firm: Firm = sqlx::query_as(FIRM).bind(id).fetch_one(db).await.map_err(failed)?;
    let text = |value: Option<&String>| value.cloned().unwrap_or_default();
    let (company, legal) = (text(firm.company_name.as_ref()), text(firm.contact_legal.as_ref()));
    let person = format!("{} {}", text(firm.first_name.as_ref()), text(firm.last_name.as_ref()));
    let contact_name = first([&company, py_strip(&person), &legal]);
    let trade_name = first([&text(firm.trade_name.as_ref()), &text(firm.legal_name.as_ref())]);
    let by_trade = contract.counterparty_type == "subcontractor";
    let fallback = if by_trade { first([&trade_name, &contact_name]) } else { first([&contact_name, &trade_name]) };
    Ok(if firm.subcontractor && (by_trade || !firm.contact) {
        Party {
            name: first([&text(firm.legal_name.as_ref()), &text(firm.trade_name.as_ref()), &fallback]),
            tax_number: text(firm.tax_id.as_ref()),
            tax_office: String::new(),
            address: address(firm.address.as_deref())?,
        }
    } else if firm.contact {
        Party {
            name: first([&legal, &company, &fallback]),
            tax_number: text(firm.vat_number.as_ref()),
            tax_office: text(firm.tax_office.as_ref()),
            address: address(firm.contact_address.as_deref())?,
        }
    } else {
        Party::default()
    })
}

/// A progress claim as the certificate reads it. The money of a row is the money of the continuation
/// sheet of the payment application.
#[allow(clippy::too_many_lines)]
async fn source(
    ctx: &Ctx,
    kit: &Kit,
    db: &mut PgConnection,
    claim: &str,
    contract_id: &str,
    language: &str,
) -> Result<Source, Stop> {
    let contract: Option<Agreed> =
        sqlx::query_as(CONTRACT).bind(contract_id).fetch_optional(&mut *db).await.map_err(failed)?;
    let contract = contract.ok_or(GONE)?;
    let mut country = py_strip(contract.country.as_deref().unwrap_or_default()).to_uppercase();
    if country == "UK" {
        "GB".clone_into(&mut country);
    }
    let terms: Map<String, Value> = record(contract.terms.as_deref())?;
    if !has_layout(&kit.table, &country, &terms) {
        return Err(not_available());
    }

    let mut claims: Vec<Claim> = sqlx::query_as(CLAIMS).bind(contract_id).fetch_all(&mut *db).await.map_err(failed)?;
    claims.sort_by(|a, b| a.order().cmp(&b.order()));
    let at = claims.iter().position(|other| other.id == claim).ok_or(GONE)?;
    let (now, prior) = (&claims[at], counted(&claims, at)?);
    let billed: Vec<Billed> = sqlx::query_as(BILLED).bind(contract_id).fetch_all(&mut *db).await.map_err(failed)?;
    let ledger = Ledger::of(&billed, claim, &prior)?;

    let places = minor_units(&first([&now.currency, &contract.currency]));
    let changes = agreed(&record(contract.metadata.as_deref())?, contract.terms.as_deref())?;
    let measured = matches!(contract.contract_type.as_str(), "unit_price" | "remeasurement" | "call_off");
    let lines = if ledger.now.is_empty() && !now.gross.is_zero() {
        // Cost of work without a schedule: one row with the figures of the claims themselves.
        let scheduled = match contract.original {
            Some(original) => original.plus(changes)?,
            None => bare(Some(contract.total)).minus(changes)?.plus(changes)?,
        };
        let mut before = Num::ZERO;
        for claim in &prior {
            before = before.plus(claim.gross)?;
        }
        vec![WorkLine {
            code: first([&contract.code, "1"]),
            description: contract.title.clone(),
            contract_amount: Some(bare(Some(scheduled.round(places)?))),
            stated_previous_amount: Some(bare(Some(before.round(places)?))),
            stated_period_amount: Some(bare(Some(now.gross.round(places)?))),
            ..WorkLine::default()
        }]
    } else {
        let schedule: Vec<Scheduled> =
            sqlx::query_as(SCHEDULE).bind(contract_id).fetch_all(&mut *db).await.map_err(failed)?;
        rows(schedule, &ledger, measured, places, || {
            ctx.texts_in("modules/contracts/messages", language)?.say("aia.g703.billed_not_on_a_schedule_line", &[])
        })?
    };

    let (ours, theirs) = (own_company(ctx)?, counterparty(db, &contract).await?);
    // Under a contract with a client we are paid, so the taxes are borne by us. Anybody else we pay.
    let paid = contract.counterparty_type == "client";
    let (employer, contractor) = if paid { (theirs, ours) } else { (ours, theirs) };
    let or_day = |day_of: Option<Date>, text: Option<&String>| match day_of {
        Some(day_of) => Ok(Some(day_of)),
        None => day(text.map(String::as_str)),
    };
    let period_end = or_day(now.period_to, now.period_end.as_ref())?;
    Ok(Source {
        kind: "progress_claim",
        id: now.id.clone(),
        reference: now.number.clone(),
        status: now.status.clone(),
        editable: matches!(now.status.as_str(), "draft" | "submitted" | "approved"),
        country,
        subdivision: contract.subdivision.filter(|place| !place.is_empty()),
        currency: first([&now.currency, &contract.currency, &contract.project_currency]),
        flavour: if measured { "unit_price" } else { "lump_sum" }.to_owned(),
        position: i64::try_from(prior.len() + 1).map_err(|_| Stop::Forward("more claims than a number holds"))?,
        period_start: or_day(now.period_from, now.period_start.as_ref())?,
        period_end,
        tax_date: or_day(now.applied, now.dated.as_ref())?.or(period_end),
        project_name: contract.project_name,
        contract_number: contract.code,
        contract_title: contract.title,
        employer,
        contractor,
        lines,
        retention_percent: Some(bare(Some(contract.retention))),
        terms,
        direction: if paid { "borne_by_us" } else { "withheld_by_us" },
        prior: prior
            .iter()
            .map(|prior| Prior { id: prior.id.clone(), reference: prior.number.clone(), settled: prior.settled() })
            .collect(),
        contract_value: Some(contract.total).filter(|total| total.is_positive()),
        contract_start: day(contract.start.as_deref())?,
        contract_end: day(contract.end.as_deref())?,
        stored_retention: Some(bare(Some(now.retention))),
        project: contract.project,
    })
}

async fn shown(ctx: Ctx, user: Principal) -> Outcome {
    let (claim, contract) = claimed(&ctx, &user).await?;
    let (locale, kit) = (locale(&ctx)?, Kit::of(&ctx)?);
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    let source = source(&ctx, &kit, &mut db, claim, &contract.0, languages(locale)[0]).await?;
    Reply::json(&view(&ctx, &kit, &mut db, &source, locale).await?)
}

async fn put_line(ctx: Ctx, user: Principal, new: NewLine, mut change: Change) -> Result<Written, Stop> {
    let (claim, contract) = claimed(&ctx, &user).await?;
    let kit = Kit::of(&ctx)?;
    let source = source(&ctx, &kit, change.db(), claim, &contract.0, languages(locale(&ctx)?)[0]).await?;
    save_line(&kit, change.db(), &source, ctx.word("line_key")?, &new.0, &user.id).await?;
    answer(&ctx, &kit, change, &source).await
}

async fn put_options(ctx: Ctx, user: Principal, new: NewOptions, mut change: Change) -> Result<Written, Stop> {
    let (claim, contract) = claimed(&ctx, &user).await?;
    let kit = Kit::of(&ctx)?;
    let source = source(&ctx, &kit, change.db(), claim, &contract.0, languages(locale(&ctx)?)[0]).await?;
    save_options(&kit, change.db(), &source, new.0, &user.id).await?;
    answer(&ctx, &kit, change, &source).await
}

async fn put_taxes(ctx: Ctx, user: Principal, new: NewTaxes, mut change: Change) -> Result<Written, Stop> {
    let (claim, contract) = claimed(&ctx, &user).await?;
    let kit = Kit::of(&ctx)?;
    let source = source(&ctx, &kit, change.db(), claim, &contract.0, languages(locale(&ctx)?)[0]).await?;
    save_taxes(&kit, change.db(), &source, &new.0).await?;
    answer(&ctx, &kit, change, &source).await
}

#[cfg(test)]
mod tests {
    use super::*;

    fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    fn texts(values: &[Num]) -> Vec<String> {
        values.iter().map(ToString::to_string).collect()
    }

    #[test]
    fn a_column_adds_up_to_its_rounded_total() {
        let shared = allocate(&[num("10.005"), num("10.004"), num("-3.333")], 2).unwrap();
        assert_eq!(texts(&shared), ["10.01", "10.00", "-3.33"]);
        assert_eq!(texts(&allocate(&[num("0.5"), num("0.5")], 0).unwrap()), ["1", "0"]);
        assert!(allocate(&[], 2).unwrap().is_empty());
    }

    #[test]
    fn a_row_keeps_its_sum() {
        let row = Columns { previous: num("1.005"), stored: num("0.005"), total: num("3.02") };
        let shown = printed(&[row], 2).unwrap();
        assert_eq!((shown[0].0.to_string(), shown[0].1.to_string()), ("1.01".to_owned(), "2.00".to_owned()));
    }
}
