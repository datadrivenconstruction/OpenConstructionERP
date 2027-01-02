//! The payment application of a progress claim: its continuation sheet, the summary on its face and who
//! it is between, as `_build_payment_application` of the contracts service puts them together.

use std::collections::{BTreeMap, HashMap, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    bill::minor_units,
    num::Num,
    stored::failed,
    text::{is_id, py_strip},
};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sqlx::FromRow;
use time::Date;

use super::{
    Agreed, BILLED, Billed, CLAIMS, CONTRACT, Claim, Columns, GONE, Ledger, SCHEDULE, Scheduled, address, agreed,
    allocate, columns, counted, day, first, floored, own_company, record,
};
use crate::{COUNTERPARTY, Counterparty, PARTIES, all, claimed, closing::entries, contact_name, reads, resolve};

const WEEKS: &str = "tables/project_weeks.json";
const ODD_ID: Stop = Stop::Forward("an id written another way");

/// A row of the continuation sheet. Money that no line of the schedule carries has no scheduled value.
#[derive(Debug, Serialize)]
struct Row {
    line_number: usize,
    item_number: String,
    description: String,
    scheduled_value: Option<Num>,
    previous_value: Num,
    this_period_value: Num,
    materials_stored: Num,
    total_completed_stored: Num,
    percent_complete: Option<Num>,
    balance_to_finish: Option<Num>,
    retainage: Num,
    retainage_completed_work: Num,
    retainage_stored_materials: Num,
}

/// The columns of a row in units of the currency.
struct Cells {
    scheduled: Option<Num>,
    previous: Num,
    stored: Num,
    total: Num,
    held: Num,
    held_stored: Num,
}

impl Row {
    /// `_fill_row`
    fn of(number: usize, item: String, description: String, cells: &Cells, places: u32) -> Result<Self, Stop> {
        let Cells { previous, stored, total, held, held_stored, .. } = *cells;
        let scheduled = cells.scheduled.map(|value| value.round(places)).transpose()?;
        let percent = |scheduled: Num| {
            if scheduled.is_positive() { total.over(scheduled)?.times(Num::HUNDRED)?.round(2) } else { Ok(Num::ZERO) }
        };
        Ok(Self {
            line_number: number,
            item_number: item,
            description,
            scheduled_value: scheduled,
            previous_value: previous,
            this_period_value: total.minus(previous)?.minus(stored)?,
            materials_stored: stored,
            total_completed_stored: total,
            percent_complete: scheduled.map(percent).transpose()?,
            balance_to_finish: scheduled.map(|scheduled| scheduled.minus(total)).transpose()?,
            retainage: held,
            retainage_completed_work: held.minus(held_stored)?,
            retainage_stored_materials: held_stored,
        })
    }
}

/// `build_g703`: a row for each line listed, and one for what earlier claims billed outside of them.
fn sheet(
    listed: Vec<Scheduled>,
    ledger: &Ledger<'_>,
    rate: Num,
    places: u32,
    outside: Option<(String, Num)>,
) -> Result<Vec<Row>, Stop> {
    let part = |of: Num| rate.times(of)?.over(Num::HUNDRED);
    let (mut exact, mut held, mut held_stored): (Vec<Columns>, Vec<Num>, Vec<Num>) = (vec![], vec![], vec![]);
    for line in &listed {
        let row = columns(ledger.now.get(line.id.as_str()).copied(), Ledger::sum(&ledger.before, &line.id))?;
        held.push(part(row.total)?);
        held_stored.push(part(row.stored)?);
        exact.push(row);
    }
    if let Some((_, kept)) = &outside {
        exact.push(Columns { previous: ledger.outside, stored: Num::ZERO, total: ledger.outside });
        held.push(*kept);
        held_stored.push(Num::ZERO);
    }
    let scheduled = allocate(&listed.iter().map(|line| line.value).collect::<Vec<_>>(), places)?;
    let totals = allocate(&exact.iter().map(|row| row.total).collect::<Vec<_>>(), places)?;
    let (held, held_stored) = (allocate(&held, places)?, allocate(&held_stored, places)?);

    let item = |(at, line): (usize, Scheduled)| {
        let number = if line.code.is_empty() { (at + 1).to_string() } else { line.code };
        (number, line.description)
    };
    let mut captions: Vec<(String, String)> = listed.into_iter().enumerate().map(item).collect();
    captions.extend(outside.map(|(label, _)| (String::new(), label)));
    let row = |(at, (item, description)): (usize, (String, String))| {
        let cells = Cells {
            scheduled: scheduled.get(at).copied(),
            previous: exact[at].previous.round(places)?,
            stored: exact[at].stored.round(places)?,
            total: totals[at],
            held: held[at],
            held_stored: held_stored[at],
        };
        Row::of(at + 1, item, description, &cells, places)
    };
    captions.into_iter().enumerate().map(row).collect()
}

/// `apply_retention_snapshot`: what the retention engine holds on each line. What it holds beyond the
/// lines of this claim goes to the other lines by the work on them.
fn hold(rows: &mut [Row], billed: &[Option<&Billed>], held: Num, places: u32) -> Result<(), Stop> {
    let own = |line: &Option<&Billed>| line.and_then(|line| Some((line.retained?, line.retained_stored)));
    let (mut work, mut stored) = (vec![Num::ZERO; rows.len()], vec![Num::ZERO; rows.len()]);
    let known: Vec<(usize, Num, Num)> = billed
        .iter()
        .enumerate()
        .filter_map(|(at, line)| own(line).map(|(work, stored)| (at, work, stored.unwrap_or(Num::ZERO))))
        .collect();
    let column = known.iter().map(|row| row.1).chain(known.iter().map(|row| row.2)).collect::<Vec<_>>();
    let rounded = allocate(&column, places)?;
    let mut rest = held.round(places)?;
    for (&(at, ..), (&on_work, &on_stored)) in known.iter().zip(rounded.iter().zip(&rounded[known.len()..])) {
        (work[at], stored[at]) = (on_work, on_stored);
        rest = rest.minus(on_work)?.minus(on_stored)?;
    }
    if rest.is_positive() {
        let (mut open, mut weight) = (Vec::new(), Num::ZERO);
        for (at, row) in rows.iter().enumerate().filter(|(at, _)| own(&billed[*at]).is_none()) {
            let value = row.previous_value.plus(row.this_period_value)?;
            if value.is_positive() {
                weight = weight.plus(value)?;
                open.push((at, value));
            }
        }
        let share = |(_, value): &(usize, Num)| rest.times(*value)?.over(weight);
        let shares = allocate(&open.iter().map(share).collect::<Result<Vec<_>, _>>()?, places)?;
        for ((at, _), share) in open.into_iter().zip(shares) {
            work[at] = share;
        }
    }
    for (row, (work, stored)) in rows.iter_mut().zip(work.into_iter().zip(stored)) {
        row.retainage_completed_work = work.round(places)?;
        row.retainage_stored_materials = stored.round(places)?;
        row.retainage = work.plus(stored)?.round(places)?;
    }
    Ok(())
}

#[derive(Debug, Serialize)]
struct Summary {
    original_contract_sum: Num,
    change_orders_net: Num,
    contract_sum_to_date: Num,
    total_completed_stored: Num,
    retainage: Num,
    retainage_completed_work: Num,
    retainage_stored_materials: Num,
    total_earned_less_retainage: Num,
    previous_certificates_total: Num,
    previous_certificates_basis: &'static str,
    current_payment_due: Num,
    balance_to_finish: Num,
    schedule_of_values_total: Num,
    schedule_difference: Num,
}

fn total(rows: &[Row], column: impl Fn(&Row) -> Option<Num>) -> Result<Num, Stop> {
    rows.iter().filter_map(column).try_fold(Num::ZERO, Num::plus)
}

/// `build_g702_summary`
fn summary(
    rows: &[Row],
    original: Num,
    changes: Num,
    (certified, basis): (Num, &'static str),
    places: u32,
) -> Result<Summary, Stop> {
    let (original, changes, certified) = (original.round(places)?, changes.round(places)?, certified.round(places)?);
    let to_date = original.plus(changes)?;
    let completed = total(rows, |row| Some(row.total_completed_stored))?;
    let held = total(rows, |row| Some(row.retainage))?;
    let held_stored = total(rows, |row| Some(row.retainage_stored_materials))?;
    let earned = completed.minus(held)?;
    let scheduled = total(rows, |row| row.scheduled_value)?;
    Ok(Summary {
        original_contract_sum: original,
        change_orders_net: changes,
        contract_sum_to_date: to_date.round(places)?,
        total_completed_stored: completed.round(places)?,
        retainage: held.round(places)?,
        retainage_completed_work: held.minus(held_stored)?.round(places)?,
        retainage_stored_materials: held_stored.round(places)?,
        total_earned_less_retainage: earned.round(places)?,
        previous_certificates_total: certified,
        previous_certificates_basis: basis,
        current_payment_due: floored(earned.minus(certified)?).round(places)?,
        balance_to_finish: to_date.minus(earned)?.round(places)?,
        schedule_of_values_total: scheduled.round(places)?,
        schedule_difference: scheduled.minus(to_date)?.round(places)?,
    })
}

#[derive(FromRow)]
pub(crate) struct Release {
    claim: String,
    amount: Num,
}

pub(crate) const RELEASES: &str = "\
    SELECT r.progress_claim_id AS claim, r.amount::text AS amount FROM oe_contracts_retention_release r \
      JOIN oe_contracts_progress_claim c ON c.id = r.progress_claim_id \
     WHERE c.contract_id = $1 AND r.status = 'billed'";

pub(crate) fn released<'a>(releases: &[Release], claims: impl Iterator<Item = &'a str>) -> Result<Num, Stop> {
    let claims: HashSet<&str> = claims.collect();
    let billed = releases.iter().filter(|release| claims.contains(release.claim.as_str()));
    billed.map(|release| release.amount).try_fold(Num::ZERO, Num::plus)
}

/// `materials_stored_before`: what is on site as the last earlier claim with lines states it.
fn on_site(prior: &[&Claim], billed: &[Billed]) -> Result<Num, Stop> {
    for claim in prior.iter().rev().filter(|claim| !matches!(claim.basis.as_deref(), Some("cost" | "milestone"))) {
        let mut lines = billed.iter().filter(|line| line.claim == claim.id).peekable();
        if lines.peek().is_some() {
            return lines.map(|line| line.stored.unwrap_or(Num::ZERO)).try_fold(Num::ZERO, Num::plus);
        }
    }
    Ok(Num::ZERO)
}

/// `previous_certificates`: what the claims before certified, and where the figure is from.
pub(crate) fn certified(
    prior: &[&Claim],
    outside: Num,
    billed: &[Billed],
    releases: &[Release],
) -> Result<(Num, &'static str), Stop> {
    if let Some((completed, held)) = prior.last().and_then(|last| last.completed.zip(last.held))
        && !outside.is_positive()
    {
        return Ok((completed.minus(held)?.round_even(4)?, "snapshot"));
    }
    let mut total = Num::ZERO;
    for claim in prior {
        total = total.plus(claim.gross.minus(claim.retention)?)?;
    }
    let total = total.plus(released(releases, prior.iter().map(|claim| claim.id.as_str()))?)?;
    Ok((total.plus(on_site(prior, billed)?)?.round_even(4)?, "reconstructed"))
}

/// `outside_schedule_retention_held`: what earlier claims held on money that no line carries, less its
/// share of what was released.
pub(crate) fn held_outside(
    now: &str,
    accrual: Num,
    prior: &[&Claim],
    billed: &[Billed],
    releases: &[Release],
    with_releases: bool,
    places: u32,
) -> Result<Num, Stop> {
    let (mut outside, mut accrued) = (Num::ZERO, Num::ZERO);
    for claim in prior {
        accrued = accrued.plus(claim.retention)?;
        if !claim.gross.is_positive() {
            continue;
        }
        let mut lines = billed.iter().filter(|line| line.claim == claim.id).map(|line| line.value);
        let residual = floored(claim.gross.minus(lines.try_fold(Num::ZERO, Num::plus)?)?);
        outside = outside.plus(claim.retention.times(residual)?.over(claim.gross)?)?;
    }
    let outside = floored(outside).round(places)?;
    let claims = prior.iter().map(|claim| claim.id.as_str()).chain([now]);
    let released = released(releases, claims)?;
    if !with_releases || !outside.is_positive() || !released.is_positive() {
        return Ok(outside);
    }
    let on_schedule = accrued.minus(outside)?.round(places)?.plus(accrual)?;
    let share = released.times(outside)?.over(floored(on_schedule).plus(outside)?)?.round(places)?;
    Ok(floored(outside.minus(share)?))
}

#[derive(Debug, Default, Serialize)]
struct Bucket {
    additions: Num,
    deductions: Num,
}

impl Bucket {
    fn put(&mut self, amount: Num) -> Result<(), Stop> {
        let side = if amount.is_negative() { &mut self.deductions } else { &mut self.additions };
        *side = side.plus(amount.abs())?;
        Ok(())
    }
}

#[derive(Debug, Serialize)]
struct Changes {
    previous: Bucket,
    this_period: Bucket,
    later: Bucket,
    undated: Bucket,
    additions_total: Num,
    deductions_total: Num,
    net: Num,
}

/// `build_change_summary`
fn change_summary(
    changes: &[(Num, Option<Date>)],
    net: Num,
    (from, to): (Option<Date>, Option<Date>),
    places: u32,
) -> Result<Changes, Stop> {
    let [mut previous, mut this_period, mut later, mut undated] = [(); 4].map(|()| Bucket::default());
    let mut dated = Num::ZERO;
    for (amount, approved) in changes {
        let Some(approved) = approved.filter(|_| from.is_some() || to.is_some()) else { continue };
        let amount = amount.round(places)?;
        dated = dated.plus(amount)?;
        let bucket = if to.is_some_and(|to| approved > to) {
            &mut later
        } else if from.is_some_and(|from| approved < from) {
            &mut previous
        } else {
            &mut this_period
        };
        bucket.put(amount)?;
    }
    undated.put(net.round(places)?.minus(dated)?)?;
    let all = [&previous, &this_period, &later, &undated];
    let additions_total = all.iter().map(|bucket| bucket.additions).try_fold(Num::ZERO, Num::plus)?;
    let deductions_total = all.iter().map(|bucket| bucket.deductions).try_fold(Num::ZERO, Num::plus)?;
    let net = additions_total.minus(deductions_total)?;
    Ok(Changes { previous, this_period, later, undated, additions_total, deductions_total, net })
}

type Record = serde_json::Map<String, Value>;

/// A text Python takes when it is not empty.
fn text<'a>(fields: &'a Record, name: &str) -> Result<Option<&'a str>, Stop> {
    match fields.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.as_str()).filter(|text| !text.is_empty())),
        Some(_) => Err(Stop::Forward("a note that is no text")),
    }
}

#[derive(FromRow)]
struct Moved {
    id: String,
    metadata: Option<String>,
    amount: Num,
    approved: Option<String>,
}

const ORDERS: &str = "\
    SELECT id, metadata::text AS metadata, cost_impact::text AS amount, approved_at AS approved \
      FROM oe_changeorders_order WHERE id = ANY($1)";
const VARIATIONS: &str = "\
    SELECT id, NULL::text AS metadata, final_cost_impact::text AS amount, implementation_completed_at AS approved \
      FROM oe_variations_order WHERE id = ANY($1)";

/// The ids noted on a contract, without those whose money never moved.
fn moved(metadata: &Record, list: &str, one: &str) -> Result<Vec<String>, Stop> {
    let mut unpaid = HashSet::new();
    for entry in entries(metadata.get("skipped_currency_mismatch"))? {
        if let Value::Object(entry) = entry {
            unpaid.extend(text(entry, one)?);
        }
    }
    let mut ids = Vec::new();
    for id in entries(metadata.get(list))? {
        let id = id.as_str().filter(|id| is_id(id)).ok_or(ODD_ID)?;
        if !unpaid.contains(id) {
            ids.push(id.to_owned());
        }
    }
    Ok(ids)
}

/// `applied_changes`: every change that moved the sum of the contract, once. A change order that mirrors a
/// variation stands for it.
async fn applied(ctx: &Ctx, metadata: &Record) -> Result<Vec<(Num, Option<Date>)>, Stop> {
    let mut items: BTreeMap<(bool, String), (Num, Option<Date>)> = BTreeMap::new();
    for (sql, list, one) in
        [(ORDERS, "change_order_ids", "change_order_id"), (VARIATIONS, "variation_ids", "variation_id")]
    {
        let ids = moved(metadata, list, one)?;
        if ids.is_empty() {
            continue;
        }
        let rows: Vec<Moved> = sqlx::query_as(sql).bind(ids).fetch_all(&ctx.pool).await.map_err(failed)?;
        for row in rows {
            let item = (row.amount, day(row.approved.as_deref())?);
            if one == "variation_id" {
                items.entry((true, row.id)).or_insert(item);
                continue;
            }
            let mirrored = text(&record(row.metadata.as_deref())?, "variation_order_id")?.map(str::to_owned);
            let key = mirrored.map_or((false, row.id), |id| (true, id));
            if items.insert(key, item).is_some() {
                return Err(Stop::Forward("two change orders for one variation"));
            }
        }
    }
    Ok(items.into_values().filter(|(amount, _)| !amount.is_zero()).collect())
}

#[derive(Debug, Serialize)]
struct Certification {
    certified_at: Option<String>,
    certified_by: Option<String>,
    architect_certified_at: Option<String>,
    architect_certified_by: Option<String>,
    owner_certified_at: Option<String>,
    owner_certified_by: Option<String>,
    certified_amount: Option<Num>,
    submitted_amount: Option<Num>,
    reduction_reason: Option<String>,
}

/// An amount a note holds, `None` for an empty one.
fn noted(fields: &Record, name: &str) -> Result<Option<Num>, Stop> {
    const ODD: Stop = Stop::Forward("a certified amount in another form");
    let limit = Num::new(10u128.pow(22), 0);
    let amount = match fields.get(name) {
        None | Some(Value::Null) => return Ok(None),
        Some(Value::String(text)) if text.is_empty() => return Ok(None),
        Some(Value::String(text)) => Num::read(text)?.ok_or(ODD)?,
        Some(Value::Number(number)) if !number.is_f64() => Num::read(&number.to_string())?.ok_or(ODD)?,
        Some(_) => return Err(ODD),
    };
    if amount.abs().compare(limit)?.is_lt() { Ok(Some(amount)) } else { Err(ODD) }
}

/// A text as it is stored, an empty one too.
fn kept(fields: &Record, name: &str) -> Result<Option<String>, Stop> {
    match fields.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(Stop::Forward("a note that is no text")),
    }
}

/// `_payment_certification`
async fn certification(ctx: &Ctx, claim: &Claim, metadata: &Record) -> Result<Certification, Stop> {
    let none = Record::new();
    let named = match metadata.get("aia_certification") {
        None | Some(Value::Null) => &none,
        Some(Value::Object(named)) => named,
        Some(_) => return Err(Stop::Forward("a certification that is no record")),
    };
    let issued = claim.settled();
    let mut amount = noted(named, "certified_amount")?;
    if !issued && amount.is_none() && named.get("certified_amount").is_some_and(Value::is_string) {
        return Err(Stop::Forward("an empty certified amount, which Python refuses"));
    }
    if issued && amount.is_none() {
        if metadata.get("certified_amount").is_some_and(Value::is_number) {
            return Err(Stop::Forward("a certified amount that is no text"));
        }
        amount = noted(metadata, "certified_amount")?.or(Some(claim.net));
    }
    let certified_by = match text(metadata, "certified_by")?.filter(|_| issued) {
        Some(id) if is_id(id) => person(ctx, id).await?,
        Some(_) => return Err(ODD_ID),
        None => None,
    };
    let at = text(metadata, "certified_at")?.filter(|_| issued);
    Ok(Certification {
        certified_at: at.map(|at| at.chars().take(10).collect()),
        certified_by,
        architect_certified_at: kept(named, "architect_certified_at")?,
        architect_certified_by: kept(named, "architect_certified_by")?,
        owner_certified_at: kept(named, "owner_certified_at")?,
        owner_certified_by: kept(named, "owner_certified_by")?,
        certified_amount: amount,
        submitted_amount: claim.submitted.filter(|_| issued),
        reduction_reason: if issued { kept(metadata, "certified_reduction_reason")? } else { None },
    })
}

/// The name of a user, or the address where there is no name.
async fn person(ctx: &Ctx, id: &str) -> Result<Option<String>, Stop> {
    let name: Option<Option<String>> = sqlx::query_scalar(
        "SELECT COALESCE(NULLIF(full_name, ''), NULLIF(email, '')) FROM oe_users_user WHERE id = $1",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    Ok(name.flatten())
}

/// How a region names a country.
#[derive(Deserialize)]
struct Regions {
    countries: HashMap<String, String>,
    groups: Vec<String>,
}

impl Regions {
    /// `_region_country`: nothing for a region of more than one country.
    fn country(&self, region: &str) -> &str {
        let upper = region.to_uppercase();
        let words = upper.split(|c: char| !(c.is_ascii_uppercase() || c.is_ascii_digit()));
        let token = words.filter(|word| !word.is_empty()).collect::<Vec<_>>().join("_");
        if self.groups.contains(&token) {
            return "";
        }
        let head = || token.split_once('_').and_then(|(head, _)| self.countries.get(head));
        self.countries.get(&token).or_else(head).map_or("", String::as_str)
    }

    /// `document_country`: a German project may only carry the old default, so its region and its
    /// currency are heard first.
    fn of(&self, country: &str, region: &str, currency: &str) -> String {
        let stated = py_strip(country).to_uppercase();
        if !stated.is_empty() && stated != "DE" {
            return stated;
        }
        let named = self.country(region);
        let currency = py_strip(currency).to_uppercase();
        if stated.is_empty() || !named.is_empty() {
            named.to_owned()
        } else if currency.is_empty() || currency == "EUR" {
            stated
        } else {
            String::new()
        }
    }
}

#[derive(FromRow)]
struct Place {
    region: String,
    address: Option<String>,
    code: Option<String>,
    client: Option<String>,
    company: Option<String>,
    signed: Option<String>,
}

const PLACE: &str = "\
    SELECT p.region, p.address::text AS address, p.project_code AS code, p.client_id AS client, \
           p.legal_entity_id AS company, c.signed_at AS signed \
      FROM oe_contracts_contract c JOIN oe_projects_project p ON p.id = c.project_id WHERE c.id = $1";

#[derive(Debug, Serialize)]
struct Document {
    country_code: String,
    project_name: String,
    project_code: String,
    project_address: String,
    contract_code: String,
    contract_title: String,
    contract_date: String,
    owner: String,
    contractor: String,
    architect: String,
}

/// `_own_company_name`
async fn company(ctx: &Ctx, metadata: &Record, of_project: Option<&str>) -> Result<String, Stop> {
    if let Some(id) = text(metadata, "legal_entity_id")?.or(of_project) {
        if !is_id(id) {
            return Err(ODD_ID);
        }
        let named: Option<String> = sqlx::query_scalar(
            "SELECT COALESCE(NULLIF(legal_name, ''), name) FROM oe_legal_entities_entity WHERE id = $1",
        )
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
        if let Some(named) = named {
            return Ok(named);
        }
    }
    Ok(own_company(ctx)?.name)
}

const CLIENT: &str = "\
    SELECT 'contact' AS counterparty_type, c.id AS counterparty_id, c.company_name, c.first_name, c.last_name, \
           c.legal_name, NULL::text AS trade_name, NULL::text AS registered_name, NULL::text AS full_name, \
           NULL::text AS email \
      FROM oe_contacts_contact c WHERE c.id = $1";

/// `_payment_document`: names come from the parties of the contract first.
async fn document(ctx: &Ctx, id: &str, contract: &Agreed, metadata: &Record) -> Result<Document, Stop> {
    let places: Vec<Place> = all(ctx, PLACE, id).await?;
    let place = places.into_iter().next().ok_or(GONE)?;
    let parties: Vec<crate::Party> = all(ctx, PARTIES, id).await?;
    let mut roles: HashMap<String, String> = HashMap::new();
    for party in parties.into_iter().map(resolve) {
        let stored = py_strip(&party.display_name);
        let name =
            if stored.is_empty() { py_strip(party.resolved_name.as_deref().unwrap_or_default()) } else { stored };
        if !name.is_empty() {
            roles.entry(party.party_role).or_insert_with(|| name.to_owned());
        }
    }
    let role = |name: &str| roles.get(name).map_or("", String::as_str);

    let found: Vec<Counterparty> = all(ctx, COUNTERPARTY, id).await?;
    let other = found.first().and_then(Counterparty::name).unwrap_or_default();
    let paid = matches!(contract.counterparty_type.as_str(), "client" | "");
    let mut owner = first([role("employer"), if paid { other.as_str() } else { "" }]);
    if let Some(client) = place.client.as_deref().filter(|client| !client.is_empty() && owner.is_empty()) {
        if !is_id(client) {
            return Err(ODD_ID);
        }
        let found: Vec<Counterparty> = all(ctx, CLIENT, client).await?;
        owner = found.first().and_then(|found| contact_name(&found.directory)).unwrap_or_default();
    }
    let contractor = if !paid {
        first([role("subcontractor"), &other, role("contractor")])
    } else if role("contractor").is_empty() {
        company(ctx, metadata, place.company.as_deref()).await?
    } else {
        role("contractor").to_owned()
    };
    let regions = ctx.registry::<Regions>(WEEKS)?;
    Ok(Document {
        country_code: regions.of(
            contract.country.as_deref().unwrap_or_default(),
            &place.region,
            &first([&contract.currency, &contract.project_currency]),
        ),
        project_name: contract.project_name.clone(),
        project_code: place.code.unwrap_or_default(),
        project_address: address(place.address.as_deref())?,
        contract_code: contract.code.clone(),
        contract_title: contract.title.clone(),
        contract_date: day(place.signed.as_deref())?.map(|day| day.to_string()).unwrap_or_default(),
        owner,
        contractor,
        architect: first([role("architect"), role("engineer")]),
    })
}

#[derive(Serialize)]
struct Application<'a> {
    claim_id: &'a str,
    contract_id: &'a str,
    project_id: &'a str,
    application_number: &'a str,
    period_start: Option<&'a str>,
    period_end: Option<&'a str>,
    claim_date: Option<&'a str>,
    currency: String,
    claim_status: &'a str,
    retainage_percent: Num,
    summary: Summary,
    lines: Vec<Row>,
    certification: Certification,
    document: Document,
    change_order_summary: Changes,
}

/// What the sheet is read from.
struct Books<'a> {
    now: &'a Claim,
    prior: &'a [&'a Claim],
    ledger: &'a Ledger<'a>,
    billed: &'a [Billed],
    releases: &'a [Release],
    places: u32,
}

/// The rows of a claim that bills against a schedule of values.
async fn scheduled(ctx: &Ctx, id: &str, contract: &Agreed, books: &Books<'_>) -> Result<Vec<Row>, Stop> {
    let Books { now, prior, ledger, billed, releases, places } = *books;
    let outside = if ledger.outside.is_positive() {
        let flat = matches!(contract.contract_type.as_str(), "cost_plus" | "tm");
        let held = held_outside(&now.id, now.retention, prior, billed, releases, now.held.is_some() && !flat, places)?;
        let label = ctx.texts("modules/contracts/messages")?.say("aia.g703.billed_not_on_a_schedule_line", &[])?;
        Some((label, held))
    } else {
        None
    };
    let listed = ledger.listed(all(ctx, SCHEDULE, id).await?);
    let own: Vec<Option<&Billed>> = listed.iter().map(|line| ledger.now.get(line.id.as_str()).copied()).collect();
    let mut rows = sheet(listed, ledger, contract.retention, places, outside)?;
    if let Some(held) = now.held {
        hold(&mut rows[..own.len()], &own, held, places)?;
    }
    Ok(rows)
}

/// `build_cost_of_work_row`: the figures of the claims themselves, where nothing is scheduled.
fn at_cost(contract: &Agreed, sum: Num, books: &Books<'_>) -> Result<Row, Stop> {
    let places = books.places;
    let (mut before, mut accrued) = (Num::ZERO, books.now.retention);
    for claim in books.prior {
        before = before.plus(claim.gross)?;
        accrued = accrued.plus(claim.retention)?;
    }
    let previous = before.round(places)?;
    let cells = Cells {
        scheduled: Some(sum),
        previous,
        stored: Num::ZERO,
        total: previous.plus(books.now.gross.round(places)?)?,
        held: books.now.held.unwrap_or(accrued).round(places)?,
        held_stored: Num::ZERO,
    };
    Row::of(1, first([&contract.code, "1"]), contract.title.clone(), &cells, places)
}

async fn built(ctx: &Ctx, claim: &str, id: &str) -> Outcome {
    let contracts: Vec<Agreed> = all(ctx, CONTRACT, id).await?;
    let contract = contracts.into_iter().next().ok_or(GONE)?;
    let mut claims: Vec<Claim> = all(ctx, CLAIMS, id).await?;
    claims.sort_by(|a, b| a.order().cmp(&b.order()));
    let at = claims.iter().position(|other| other.id == claim).ok_or(GONE)?;
    let (now, prior) = (&claims[at], counted(&claims, at)?);
    let billed: Vec<Billed> = all(ctx, BILLED, id).await?;
    let releases: Vec<Release> = all(ctx, RELEASES, id).await?;
    let ledger = Ledger::of(&billed, claim, &prior)?;

    let currency = first([&now.currency, &contract.currency]);
    let places = minor_units(&currency);
    let metadata = record(contract.metadata.as_deref())?;
    let changes = agreed(&metadata, contract.terms.as_deref())?;
    let original = contract.original.map_or_else(|| contract.total.minus(changes), Ok)?;
    let certified = certified(&prior, ledger.outside, &billed, &releases)?;
    let books = Books { now, prior: &prior, ledger: &ledger, billed: &billed, releases: &releases, places };
    let lines = if ledger.now.is_empty() && !now.gross.is_zero() {
        vec![at_cost(&contract, original.plus(changes)?, &books)?]
    } else {
        scheduled(ctx, id, &contract, &books).await?
    };

    let ended = prior.iter().rev().find_map(|claim| claim.period_to).and_then(Date::next_day);
    let period = (now.period_from.or(ended), now.period_to);
    Reply::json(&Application {
        claim_id: claim,
        contract_id: id,
        project_id: &contract.project,
        application_number: &now.number,
        period_start: now.period_start.as_deref(),
        period_end: now.period_end.as_deref(),
        claim_date: now.dated.as_deref(),
        currency,
        claim_status: &now.status,
        retainage_percent: contract.retention.round_even(2)?,
        summary: summary(&lines, original, changes, certified, places)?,
        lines,
        certification: certification(ctx, now, &record(now.metadata.as_deref())?).await?,
        document: document(ctx, id, &contract, &metadata).await?,
        change_order_summary: change_summary(&applied(ctx, &metadata).await?, changes, period, places)?,
    })
}

pub(super) async fn shown(ctx: Ctx, user: Principal) -> Outcome {
    let (claim, contract) = claimed(&ctx, &user).await?;
    built(&ctx, claim, &contract.0).await
}

/// The same figures under the name of a form that the market of the project uses.
pub(super) async fn on_form(ctx: Ctx, user: Principal) -> Outcome {
    let slug = ctx.word("form_slug")?;
    let (claim, contract) = claimed(&ctx, &user).await?;
    if !reads::may_use(&ctx, &contract.0, slug).await? {
        return Err(Stop::Forward("another route, or a form this project does not use"));
    }
    built(&ctx, claim, &contract.0).await
}

#[cfg(test)]
mod tests {
    use super::*;

    fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    fn regions() -> Regions {
        let countries = [("US", "US"), ("DE", "DE"), ("DACH", "DE"), ("UK", "GB")];
        Regions {
            countries: countries.map(|(name, country)| (name.to_owned(), country.to_owned())).into(),
            groups: vec!["DACH".to_owned()],
        }
    }

    #[test]
    fn the_old_default_country_gives_way() {
        let of = |country, region, currency| regions().of(country, region, currency);
        assert_eq!(of("DE", "US", "USD"), "US");
        assert_eq!(of("DE", "DACH", "CHF"), "");
        assert_eq!(of("DE", "DACH", "EUR"), "DE");
        assert_eq!(of("DE", "DE_BERLIN", "USD"), "DE");
        assert_eq!(of(" tr", "US", "USD"), "TR");
        assert_eq!(of("", "uk-london", "EUR"), "GB");
        assert_eq!(of("", "", "EUR"), "");
    }

    #[test]
    fn changes_add_up_to_the_net_change() {
        let on = |day| Date::from_calendar_date(2026, time::Month::March, day).ok();
        let changes = [(num("10.005"), on(1)), (num("-4"), on(12)), (num("7"), on(31)), (num("1"), None)];
        let shown = change_summary(&changes, num("20"), (on(10), on(20)), 2).unwrap();
        assert_eq!(shown.previous.additions.to_string(), "10.01");
        assert_eq!(shown.this_period.deductions.to_string(), "4.00");
        assert_eq!(shown.later.additions.to_string(), "7.00");
        assert_eq!(shown.undated.additions.to_string(), "6.99");
        assert_eq!(shown.net.to_string(), "20.00");
    }

    #[test]
    fn a_row_without_a_scheduled_value_has_no_percent() {
        let cells = |scheduled| Cells {
            scheduled,
            previous: num("2.00"),
            stored: num("0.50"),
            total: num("5.00"),
            held: num("0.25"),
            held_stored: num("0.03"),
        };
        let row = Row::of(1, String::new(), String::new(), &cells(None), 2).unwrap();
        assert!(row.percent_complete.is_none() && row.balance_to_finish.is_none());
        assert_eq!(row.this_period_value.to_string(), "2.50");
        let row = Row::of(1, String::new(), String::new(), &cells(Some(num("15"))), 2).unwrap();
        assert_eq!(row.percent_complete.unwrap().to_string(), "33.33");
        assert_eq!(row.retainage_completed_work.to_string(), "0.22");
    }
}
