//! The lines of a progress claim written by hand, and the retention of the claim worked out again after
//! them: `roll_claim_retention` of the contracts service.
//!
//! Every refusal is left to Python. So is a step-down of the rate that proposes or moves a release.

use std::{
    cmp::Ordering,
    collections::{HashMap, HashSet},
};

use oe_core::{
    Change, Ctx, Fields, Input, Principal, Reply, Stop, Update, Written,
    bill::minor_units,
    body::{amount, id},
    json, new_id,
    num::Num,
    retention::{self, Capped, Policy, Valued},
    stored::{Record, failed},
};
use serde_json::Value;
use sqlx::FromRow;

use crate::{
    CLAIM,
    closing::record,
    hakedis::{
        claim::application::{RELEASES, Release, certified, held_outside, released},
        claim::{BILLED, Billed, CLAIMS, Claim, counted},
    },
    records::{CLAIM_LINE, Claim as Answer, ClaimLine},
    retention::{basis, latest, percentage},
    write::{MISSING, done, may_change, money, percent, remove, stored},
};

const CLAIM_TABLE: &str = "oe_contracts_progress_claim";
const LINE_TABLE: &str = "oe_contracts_progress_claim_line";
const FLAT_TYPES: [&str; 2] = ["cost_plus", "tm"];
const FIXED_BASES: [&str; 2] = ["cost", "milestone"];
const NOT_EDITABLE: Stop = Stop::Forward("a claim that takes no change, which Python words");
const REFUSED: Stop = Stop::Forward("a claim line that Python refuses");
const TWICE: Stop = Stop::Forward("a claim that bills a line twice");
const STEP_DOWN: Stop = Stop::Forward("a release proposed by a step-down of the rate");

/// The claim that is written, and what of its contract decides the money.
#[derive(FromRow)]
struct Head {
    contract: String,
    status: String,
    currency: String,
    milestone: Option<String>,
    basis: Option<String>,
    metadata: Option<String>,
    kind: String,
    total: Num,
    percent: Num,
    terms: Option<String>,
    contract_metadata: Option<String>,
    contract_currency: String,
    country: Option<String>,
}

impl Head {
    fn currency(&self) -> &str {
        if self.currency.is_empty() { &self.contract_currency } else { &self.currency }
    }

    fn flat_type(&self) -> bool {
        FLAT_TYPES.contains(&self.kind.as_str())
    }

    fn instalment(&self) -> bool {
        self.basis.as_deref() == Some("milestone")
    }

    fn fixed(&self) -> bool {
        self.basis.as_deref().is_some_and(|basis| FIXED_BASES.contains(&basis))
    }
}

const HEAD: &str = "\
    SELECT c.contract_id AS contract, c.status, c.currency, c.milestone_id AS milestone, c.gross_basis AS basis, \
           c.metadata::text AS metadata, t.contract_type AS kind, t.total_value::text AS total, \
           t.retention_percent::text AS percent, t.terms::text AS terms, t.metadata::text AS contract_metadata, \
           t.currency AS contract_currency, p.country_code AS country \
      FROM oe_contracts_progress_claim c \
      JOIN oe_contracts_contract t ON t.id = c.contract_id \
      LEFT JOIN oe_projects_project p ON p.id = t.project_id \
     WHERE c.id = $1 FOR UPDATE OF c";

/// The claim, if the user may open it and it is still a draft.
async fn editable(ctx: &Ctx, user: &Principal, change: &mut Change, claim: &str) -> Result<Head, Stop> {
    let head: Option<Head> = sqlx::query_as(HEAD).bind(claim).fetch_optional(change.db()).await.map_err(failed)?;
    let head = head.ok_or(MISSING)?;
    may_change(ctx, user, change, &head.contract).await?;
    if head.status != "draft" {
        return Err(NOT_EDITABLE);
    }
    Ok(head)
}

/// The claims of the contract in billing order, and the place of this one.
async fn ordered(change: &mut Change, contract: &str, claim: &str) -> Result<(Vec<Claim>, usize), Stop> {
    let mut claims: Vec<Claim> = sqlx::query_as(CLAIMS).bind(contract).fetch_all(change.db()).await.map_err(failed)?;
    claims.sort_by(|a, b| a.order().cmp(&b.order()));
    let at = claims.iter().position(|row| row.id == claim).ok_or(MISSING)?;
    Ok((claims, at))
}

#[derive(FromRow)]
struct Sum {
    line: String,
    value: Num,
}

const PRIOR_SUMS: &str = "\
    SELECT contract_line_id AS line, COALESCE(sum(period_completed_value), 0)::text AS value \
      FROM oe_contracts_progress_claim_line WHERE progress_claim_id = ANY($1) GROUP BY contract_line_id";

/// `prior_period_value_by_line`: what the claims before this one billed on each line of the schedule.
async fn prior_by_line(change: &mut Change, contract: &str, claim: &str) -> Result<Vec<Sum>, Stop> {
    let (claims, at) = ordered(change, contract, claim).await?;
    let prior: Vec<&str> = counted(&claims, at)?.iter().map(|row| row.id.as_str()).collect();
    if prior.is_empty() {
        return Ok(Vec::new());
    }
    sqlx::query_as(PRIOR_SUMS).bind(prior).fetch_all(change.db()).await.map_err(failed)
}

async fn prior_of(change: &mut Change, contract: &str, claim: &str, line: &str) -> Result<Num, Stop> {
    let sums = prior_by_line(change, contract, claim).await?;
    Ok(sums.iter().find(|sum| sum.line == line).map_or(Num::ZERO, |sum| sum.value))
}

/// `claim_line_value_from_percent`: what the percent to date comes to, less what was billed before.
/// Nothing for a line of another contract.
async fn from_percent(
    change: &mut Change,
    contract: &str,
    claim: &str,
    line: &str,
    pct: Num,
) -> Result<Option<Num>, Stop> {
    let total: Option<String> = sqlx::query_scalar(
        "SELECT total_value::text FROM oe_contracts_contract_line WHERE id = $1 AND contract_id = $2",
    )
    .bind(line)
    .bind(contract)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let Some(total) = total else { return Ok(None) };
    let total = Num::read(&total)?.ok_or(REFUSED)?;
    let prior = prior_of(change, contract, claim, line).await?;
    let value = total.times(pct)?.over(Num::HUNDRED)?.round_even(4)?.minus(prior)?;
    // A credit line bills towards a negative total, so going backwards has the other sign there.
    let backwards = if total.is_negative() { value.is_positive() } else { value.is_negative() };
    Ok(Some(if backwards { Num::ZERO } else { value }))
}

/// The policy of `retention_policy`: the latest schedule that has tiers, else the flat rate.
async fn policy(change: &mut Change, head: &Head) -> Result<Policy, Stop> {
    let terms = record(head.terms.as_deref())?;
    let agreed = percentage(terms.get("payment_terms").and_then(|terms| terms.get("retention_cap_percent")))?;
    let Some((_, rule)) = latest(change.db(), &head.contract, false).await? else {
        let mut flat = retention::flat(head.percent);
        flat.cap_percent_of_contract_sum = agreed;
        return Ok(flat);
    };
    let uncapped = rule.get("cap").is_none_or(Value::is_null);
    let mut policy = retention::policy_from_rule(Some(&Value::Object(rule)), head.percent)?;
    if uncapped && agreed.is_some() {
        policy.cap_percent_of_contract_sum = agreed;
    }
    Ok(policy)
}

/// The VAT retention is measured with, where the country measures it on the gross.
async fn basis_vat(change: &mut Change, head: &Head) -> Result<Option<Num>, Stop> {
    let metadata = record(head.contract_metadata.as_deref())?;
    let rate = metadata.get("einvoice").and_then(|invoice| invoice.get("vat_rate"));
    if rate.is_none_or(|rate| rate.is_null() || rate.as_str() == Some("")) {
        return Ok(None);
    }
    let issued: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_contracts_progress_claim \
          WHERE contract_id = $1 AND status NOT IN ('draft', 'rejected'))",
    )
    .bind(&head.contract)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    Ok(basis(head.country.as_deref(), &metadata, issued)?.1)
}

const BONDED: &str = "\
    SELECT EXISTS (SELECT 1 FROM oe_guarantees_guarantee WHERE contract_id = $1 \
      AND guarantee_type = 'retention_bond' AND replaces_cash_retention IS TRUE \
      AND status IN ('issued', 'extended', 'reduced'))";

/// What the claims before this one held, drafts included and rejected ones not.
fn accrued_before(claims: &[Claim], at: usize) -> Result<Num, Stop> {
    claims[..at]
        .iter()
        .filter(|claim| claim.status != "rejected")
        .try_fold(Num::ZERO, |sum, claim| sum.plus(claim.retention))
}

/// `_outside_sov_claim_retention`, with `flat_claim_retention` for everything it does not cover.
async fn flat_retention(change: &mut Change, head: &Head, claim: &str, gross: Num) -> Result<Num, Stop> {
    let metadata = record(head.metadata.as_deref())?;
    let stamped = metadata
        .get("outside_sov_retention_version")
        .is_some_and(|version| version.as_f64() == Some(1.0) || version.as_bool() == Some(true));
    let mut on_ladder = stamped && !head.flat_type() && !head.instalment() && head.total.is_positive();
    if on_ladder {
        on_ladder =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_contracts_contract_line WHERE contract_id = $1)")
                .bind(&head.contract)
                .fetch_one(change.db())
                .await
                .map_err(failed)?;
    }
    let (rate, cap) = if on_ladder {
        let policy = policy(change, head).await?;
        let prior = prior_by_line(change, &head.contract, claim).await?;
        let work = prior.iter().try_fold(Num::ZERO, |sum, row| sum.plus(row.value))?;
        (policy.rate_at(retention::percent_complete(work, head.total)?)?, policy.cap_percent_of_contract_sum)
    } else {
        let bonded: bool =
            sqlx::query_scalar(BONDED).bind(&head.contract).fetch_one(change.db()).await.map_err(failed)?;
        if bonded {
            return Ok(Num::ZERO);
        }
        (head.percent, policy(change, head).await?.cap_percent_of_contract_sum)
    };
    let accrued = match cap {
        Some(_) => {
            let (claims, at) = ordered(change, &head.contract, claim).await?;
            accrued_before(&claims, at)?
        }
        None => Num::ZERO,
    };
    let basis_vat = basis_vat(change, head).await?;
    retention::flat_within_cap(Capped {
        gross,
        rate,
        cap_percent: cap,
        contract_sum: head.total,
        accrued_before: accrued,
        basis_vat,
        currency: head.currency(),
    })
}

/// A line of this claim as the engine reads it.
struct Own {
    id: String,
    line: String,
    value: Num,
    stored: Num,
    to_date: Num,
}

fn own_lines(billed: &[Billed], claim: &str) -> Result<Vec<Own>, Stop> {
    let mut seen = HashSet::new();
    let mut lines = Vec::new();
    for row in billed.iter().filter(|row| row.claim == claim) {
        if !seen.insert(row.line.as_str()) {
            return Err(TWICE);
        }
        let prior = match row.prior {
            Some(prior) => prior,
            None => {
                let before = row.cumulative.minus(row.value)?;
                if before.is_negative() { Num::ZERO } else { before }
            }
        };
        lines.push(Own {
            id: row.id.clone(),
            line: row.line.clone(),
            value: row.value,
            stored: row.stored.unwrap_or(Num::ZERO),
            to_date: prior.plus(row.value)?,
        });
    }
    Ok(lines)
}

fn figure(update: &mut Update, column: &'static str, value: Num) {
    update.put(column, value.to_string(), "::text::numeric");
}

/// `roll_claim_retention`
pub(crate) async fn roll(change: &mut Change, claim: &str, follows_lines: bool) -> Result<(), Stop> {
    // Read again: the lines and notes of the claim may just have been written.
    let head: Head = sqlx::query_as(HEAD).bind(claim).fetch_one(change.db()).await.map_err(failed)?;
    let (claims, at) = ordered(change, &head.contract, claim).await?;
    let now = &claims[at];
    let prior = counted(&claims, at)?;
    let billed: Vec<Billed> =
        sqlx::query_as(BILLED).bind(&head.contract).fetch_all(change.db()).await.map_err(failed)?;
    let releases: Vec<Release> =
        sqlx::query_as(RELEASES).bind(&head.contract).fetch_all(change.db()).await.map_err(failed)?;

    let mut totals: HashMap<&str, Num> = HashMap::new();
    for row in &billed {
        let total = totals.entry(row.claim.as_str()).or_insert(Num::ZERO);
        *total = total.plus(row.value)?;
    }
    let mut outside = Num::ZERO;
    for row in &prior {
        let rest = row.gross.minus(totals.get(row.id.as_str()).copied().unwrap_or(Num::ZERO))?;
        if rest.is_positive() {
            outside = outside.plus(rest)?;
        }
    }
    let (previous, _) = certified(&prior, outside, &billed, &releases)?;
    let lines = own_lines(&billed, claim)?;
    let sum = lines.iter().try_fold(Num::ZERO, |sum, line| sum.plus(line.value))?;

    let flat = head.flat_type() || head.instalment() || (lines.is_empty() && !now.gross.is_zero());
    if flat {
        let gross = if (!lines.is_empty() || follows_lines) && !head.fixed() { sum } else { now.gross };
        let mut deposit = false;
        if head.instalment()
            && let Some(milestone) = &head.milestone
        {
            deposit = sqlx::query_scalar(
                "SELECT EXISTS (SELECT 1 FROM oe_contracts_milestone WHERE id = $1 AND contract_id = $2 \
                  AND kind = 'deposit')",
            )
            .bind(milestone)
            .bind(&head.contract)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
        }
        let held = if deposit { Num::ZERO } else { flat_retention(change, &head, claim, gross).await? };
        let back = released(&releases, [claim].into_iter())?;
        let net = gross.minus(held)?.plus(back)?;
        let mut update = Update::new(CLAIM_TABLE);
        figure(&mut update, "gross_amount", gross);
        figure(&mut update, "retention_amount", held);
        figure(&mut update, "prior_claims_total", previous);
        figure(&mut update, "net_due", if net.is_negative() { Num::ZERO } else { net });
        update.run(claim, change.db()).await?;
        return Ok(());
    }

    let policy = policy(change, &head).await?;
    let before = prior_by_line(change, &head.contract, claim).await?;
    let mut keys: Vec<&str> = before.iter().map(|sum| sum.line.as_str()).collect();
    let mut valued: Vec<Valued> = before.iter().map(|sum| Valued { completed: sum.value, stored: Num::ZERO }).collect();
    for line in &lines {
        let row = Valued { completed: line.to_date, stored: line.stored };
        match keys.iter().position(|key| *key == line.line) {
            Some(place) => valued[place] = row,
            None => {
                keys.push(&line.line);
                valued.push(row);
            }
        }
    }
    let currency = head.currency();
    let places = minor_units(currency);
    let vat = basis_vat(change, &head).await?;
    let position = retention::compute(&valued, head.total, &policy, currency, vat)?;

    let accrued = prior.iter().try_fold(Num::ZERO, |sum, claim| sum.plus(claim.retention))?;
    let kept_outside = held_outside(claim, Num::ZERO, &prior, &billed, &releases, false, places)?;
    let on_schedule = accrued.minus(kept_outside)?;
    let claims_so_far = prior.iter().map(|claim| claim.id.as_str()).chain([claim]);
    let back = released(&releases, claims_so_far)?;
    let mut share = Num::ZERO;
    if back.is_positive() && kept_outside.is_positive() {
        let total = position.total()?;
        let mut pool = if on_schedule.compare(total)? == Ordering::Greater { on_schedule } else { total };
        if pool.is_negative() {
            pool = Num::ZERO;
        }
        share = back.times(kept_outside)?.over(pool.plus(kept_outside)?)?.round(places)?;
        if share.compare(kept_outside)? == Ordering::Greater {
            share = kept_outside;
        }
    }
    let figures = retention::claim(&position, &valued, on_schedule, back.minus(share)?)?;

    for line in &lines {
        let Some(held) = keys.iter().position(|key| *key == line.line).map(|place| figures.lines[place]) else {
            continue;
        };
        let mut update = Update::new(LINE_TABLE);
        figure(&mut update, "retention_to_date", held.work.plus(held.stored)?);
        figure(&mut update, "retention_stored_to_date", held.stored);
        figure(&mut update, "retention_rate", held.rate);
        update.run(&line.id, change.db()).await?;
    }
    let kept = held_outside(claim, figures.accrual, &prior, &billed, &releases, true, places)?;
    let earned = figures.completed_stored_to_date.plus(outside)?.minus(figures.held.plus(kept)?)?;
    let net = earned.minus(previous)?;
    let net = if net.is_negative() { Num::ZERO } else { net };
    let mut update = Update::new(CLAIM_TABLE);
    figure(&mut update, "gross_amount", sum);
    figure(&mut update, "retention_amount", figures.accrual);
    figure(&mut update, "prior_claims_total", previous);
    figure(&mut update, "net_due", net.round_even(4)?);
    figure(&mut update, "completed_stored_to_date", figures.completed_stored_to_date);
    figure(&mut update, "retention_held_to_date", figures.held);
    update.run(claim, change.db()).await?;

    if policy.recompute {
        let prior_work = before.iter().try_fold(Num::ZERO, |sum, row| sum.plus(row.value))?;
        let rate_before = policy.rate_at(retention::percent_complete(prior_work, head.total)?)?;
        let freed =
            retention::step_down(&policy, figures.held, position.total()?, rate_before, position.rate_now, currency)?;
        let proposed: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_contracts_retention_release \
              WHERE contract_id = $1 AND event = 'rate_step_down')",
        )
        .bind(&head.contract)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
        if freed.is_positive() || proposed {
            return Err(STEP_DOWN);
        }
    }
    Ok(())
}

/// The work a claim line states, as far as a body sends it.
#[derive(Clone, Copy, Default)]
struct Work {
    qty: Option<Num>,
    value: Option<Num>,
    pct: Option<Num>,
    cumulative: Option<Num>,
    stored: Option<Num>,
    assessed: Option<Num>,
    certified: Option<Num>,
}

/// `ge=0` on an amount of the schema.
fn unsigned(value: &Value) -> Option<Num> {
    amount(value).filter(|sent| !sent.is_negative()).and_then(|_| money(value))
}

fn work(fields: &Fields) -> Result<Work, Stop> {
    let read = |name: &str| fields.get(name, money).map(|sent| sent.sent().flatten());
    Ok(Work {
        qty: read("period_completed_qty")?,
        value: read("period_completed_value")?,
        pct: fields.get("period_completed_pct", percent(7, 4))?.sent().flatten(),
        cumulative: read("cumulative_completed_value")?,
        stored: fields.get("materials_stored_value", unsigned)?.sent().flatten(),
        assessed: read("assessed_qty")?,
        certified: read("certified_qty")?,
    })
}

pub struct NewLine {
    claim: String,
    line: String,
    work: Work,
}

impl Input for NewLine {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let claim = fields.get("progress_claim_id", id)?.required()?;
        let line = fields.get("contract_line_id", id)?.required()?;
        // A null is no default here: Python refuses it.
        for name in [
            "period_completed_qty",
            "period_completed_value",
            "period_completed_pct",
            "cumulative_completed_value",
            "materials_stored_value",
            "assessed_qty",
            "certified_qty",
        ] {
            if matches!(fields.get(name, money)?.sent(), Some(None)) {
                return Err(REFUSED);
            }
        }
        Ok(Self { claim, line, work: work(fields)? })
    }
}

pub struct LineChange(Work);

impl Input for LineChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(work(fields)?))
    }
}

fn stored_on_cost(head: &Head, value: Option<Num>) -> Result<(), Stop> {
    let billed = value.is_some_and(|value| !value.is_zero());
    if billed && (head.flat_type() || head.fixed()) { Err(REFUSED) } else { Ok(()) }
}

pub async fn create(ctx: Ctx, user: Principal, new: NewLine, mut change: Change) -> Result<Written, Stop> {
    let head = editable(&ctx, &user, &mut change, &new.claim).await?;
    if !head.instalment() {
        let by_plan: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_contracts_progress_claim WHERE contract_id = $1 AND id <> $2 \
              AND status <> 'rejected' AND gross_basis = 'milestone')",
        )
        .bind(&head.contract)
        .bind(&new.claim)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
        if by_plan {
            return Err(REFUSED);
        }
    }
    stored_on_cost(&head, new.work.stored)?;
    // A line that is not there ends in an error of the database in Python.
    let known: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_contracts_contract_line WHERE id = $1)")
        .bind(&new.line)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    if !known {
        return Err(REFUSED);
    }
    let sent = new.work;
    let pct = sent.pct.unwrap_or(Num::ZERO);
    let mut value = sent.value.unwrap_or(Num::ZERO);
    if pct.is_positive()
        && value.is_zero()
        && let Some(derived) = from_percent(&mut change, &head.contract, &new.claim, &new.line, pct).await?
    {
        value = derived;
    }
    let prior = prior_of(&mut change, &head.contract, &new.claim, &new.line).await?;
    let cumulative = prior.plus(value)?.round_even(4)?;
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_contracts_progress_claim_line (id, created_at, updated_at, progress_claim_id, \
           contract_line_id, period_completed_qty, period_completed_value, period_completed_pct, \
           cumulative_completed_value, prior_completed_value, materials_stored_value, assessed_qty, certified_qty, \
           assessed_recorded_at, certified_recorded_at) \
         SELECT $1, t, t, $2, $3, $4::text::numeric, $5::text::numeric, $6::text::numeric, $7::text::numeric, \
           $8::text::numeric, $9::text::numeric, $10::text::numeric, $11::text::numeric, \
           CASE WHEN $12 THEN t END, CASE WHEN $13 THEN t END FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(&new.claim)
    .bind(&new.line)
    .bind(sent.qty.unwrap_or(Num::ZERO).to_string())
    .bind(value.to_string())
    .bind(pct.to_string())
    .bind(cumulative.to_string())
    .bind(prior.to_string())
    .bind(sent.stored.unwrap_or(Num::ZERO).to_string())
    .bind(sent.assessed.unwrap_or(Num::ZERO).to_string())
    .bind(sent.certified.unwrap_or(Num::ZERO).to_string())
    .bind(sent.assessed.is_some())
    .bind(sent.certified.is_some())
    .execute(change.db())
    .await?;
    roll(&mut change, &new.claim, true).await?;
    let line: ClaimLine = stored(&mut change, CLAIM_LINE, &row).await?;
    let reply = Reply::json(&line)?.created();
    Ok(done(change, reply))
}

#[derive(FromRow)]
struct Stored {
    claim: String,
    line: String,
    qty: Num,
    value: Num,
    pct: Num,
}

const STORED: &str = "\
    SELECT progress_claim_id AS claim, contract_line_id AS line, period_completed_qty::text AS qty, \
           period_completed_value::text AS value, period_completed_pct::text AS pct \
      FROM oe_contracts_progress_claim_line WHERE id = $1 FOR UPDATE";

async fn found(change: &mut Change, id: &str) -> Result<Stored, Stop> {
    let row: Option<Stored> = sqlx::query_as(STORED).bind(id).fetch_optional(change.db()).await.map_err(failed)?;
    row.ok_or(MISSING)
}

fn differs(sent: Option<Num>, there: Num) -> Result<bool, Stop> {
    match sent {
        Some(sent) => Ok(sent.compare(there)? != Ordering::Equal),
        None => Ok(false),
    }
}

async fn write_notes(change: &mut Change, claim: &str, metadata: Record) -> Result<(), Stop> {
    let mut update = Update::new(CLAIM_TABLE);
    update.put("metadata", json::dumps(&Value::Object(metadata)), "::text::json");
    update.run(claim, change.db()).await?;
    Ok(())
}

/// `forget_line_sources`: the readings kept for a line explain what they gave and nothing else.
async fn forget_sources(change: &mut Change, claim: &str, metadata: &mut Record, line: &str) -> Result<(), Stop> {
    let Some(Value::Object(sources)) = metadata.get_mut("line_sources") else { return Ok(()) };
    if !sources.contains_key(line) {
        return Ok(());
    }
    sources.retain(|key, _| key != line);
    write_notes(change, claim, metadata.clone()).await
}

pub async fn update(ctx: Ctx, user: Principal, sent: LineChange, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("line_id")?.to_owned();
    let there = found(&mut change, &id).await?;
    let head = editable(&ctx, &user, &mut change, &there.claim).await?;
    let LineChange(new) = sent;
    stored_on_cost(&head, new.stored)?;
    let any = [new.qty, new.value, new.pct, new.cumulative, new.stored, new.assessed, new.certified]
        .iter()
        .any(Option::is_some);
    if any {
        let mut metadata = record(head.metadata.as_deref())?;
        if differs(new.qty, there.qty)? || differs(new.value, there.value)? || differs(new.pct, there.pct)? {
            forget_sources(&mut change, &there.claim, &mut metadata, &there.line).await?;
        }
        let mut value = new.value;
        if let Some(pct) = new.pct.filter(|pct| pct.is_positive()) {
            let typed = value.unwrap_or(there.value);
            if (typed.is_zero() || (differs(Some(pct), there.pct)? && !differs(Some(typed), there.value)?))
                && let Some(derived) = from_percent(&mut change, &head.contract, &there.claim, &there.line, pct).await?
            {
                value = Some(derived);
            }
        }
        let prior = prior_of(&mut change, &head.contract, &there.claim, &there.line).await?;
        let cumulative = prior.plus(value.unwrap_or(there.value))?.round_even(4)?;
        let now = change.now().await?;
        let mut update = Update::new(LINE_TABLE);
        for (column, number) in [
            ("period_completed_qty", new.qty),
            ("period_completed_value", value),
            ("period_completed_pct", new.pct),
            ("materials_stored_value", new.stored),
            ("assessed_qty", new.assessed),
            ("certified_qty", new.certified),
            ("prior_completed_value", Some(prior)),
            ("cumulative_completed_value", Some(cumulative)),
        ] {
            if let Some(number) = number {
                figure(&mut update, column, number);
            }
        }
        for (column, number) in [("assessed_recorded_at", new.assessed), ("certified_recorded_at", new.certified)] {
            if number.is_some() {
                update.put(column, now.clone(), "::text::timestamptz");
            }
        }
        update.run(&id, change.db()).await?;
        if value.is_some()
            && let Some(Value::Array(entries)) = metadata.get("percent_regressed")
        {
            let kept: Vec<Value> = entries
                .iter()
                .filter(|entry| entry.get("contract_line_id").and_then(Value::as_str) != Some(there.line.as_str()))
                .cloned()
                .collect();
            if kept.len() != entries.len() {
                if kept.is_empty() {
                    metadata.shift_remove("percent_regressed");
                } else {
                    metadata.insert("percent_regressed".to_owned(), Value::Array(kept));
                }
                write_notes(&mut change, &there.claim, metadata).await?;
            }
        }
        roll(&mut change, &there.claim, true).await?;
    }
    let row: ClaimLine = stored(&mut change, CLAIM_LINE, &id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("line_id")?.to_owned();
    let there = found(&mut change, &id).await?;
    let head = editable(&ctx, &user, &mut change, &there.claim).await?;
    let mut metadata = record(head.metadata.as_deref())?;
    forget_sources(&mut change, &there.claim, &mut metadata, &there.line).await?;
    remove(&mut change, LINE_TABLE, &id).await?;
    roll(&mut change, &there.claim, true).await?;
    Ok(done(change, Reply::nothing()))
}

pub async fn recalculate(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("claim_id")?.to_owned();
    editable(&ctx, &user, &mut change, &id).await?;
    roll(&mut change, &id, false).await?;
    let row: Answer = stored(&mut change, CLAIM, &id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}
