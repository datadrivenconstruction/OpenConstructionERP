//! What a contract holds back of its claims: the ledger of it, and the ladder it is held by.
//!
//! A ladder that Python refuses is left to Python, which says what is wrong with it.

use std::cmp::Ordering;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Reply, State, Stop, Update,
    Written,
    body::{amount, list, one_of, text},
    json, new_id,
    num::Num,
    stored::{Record, failed},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::PgConnection;

use crate::{
    canonical_event,
    closing::{entries, noted, read, record},
    may_open,
    records::{RELEASES_OF, Release},
    settle::exact_day,
    write::{MISSING, may_change},
};

const LADDER: Stop = Stop::Forward("a ladder of retention that Python has to judge");
const PERCENT: Stop = Stop::Forward("a percentage in another spelling");

pub(crate) fn add(module: Module) -> Module {
    let read = Access::NoProject {
        permission: Some("contracts.read"),
        reason: "the handler checks the project of the contract",
    };
    module
        .get("retention_summary", "/api/v1/contracts/contracts/{contract_id}/retention", read, State::On, summary)
        .get(
            "get_retention_policy",
            "/api/v1/contracts/contracts/{contract_id}/retention/policy",
            read,
            State::On,
            policy,
        )
        .write_body(
            "put_retention_policy",
            Method::PUT,
            "/api/v1/contracts/contracts/{contract_id}/retention/policy",
            Access::NoProject {
                permission: Some("contracts.update"),
                reason: "the handler checks the project of the contract",
            },
            State::On,
            put_policy,
        )
}

#[derive(sqlx::FromRow)]
pub(crate) struct Contract {
    pub(crate) currency: String,
    percent: Option<String>,
    terms: Option<String>,
    pub(crate) metadata: Option<String>,
    country: Option<String>,
    accrued: String,
    /// A claim has left the contractor and did not come back.
    issued: bool,
}

const CONTRACT: &str = "\
    SELECT t.currency, t.retention_percent::text AS percent, t.terms::text AS terms, t.metadata::text AS metadata, \
           p.country_code AS country, \
           (SELECT COALESCE(sum(c.retention_amount), 0)::text FROM oe_contracts_progress_claim c \
             WHERE c.contract_id = t.id AND c.status IN ('approved', 'certified', 'paid')) AS accrued, \
           EXISTS (SELECT 1 FROM oe_contracts_progress_claim c \
             WHERE c.contract_id = t.id AND c.status NOT IN ('draft', 'rejected')) AS issued \
      FROM oe_contracts_contract t LEFT JOIN oe_projects_project p ON p.id = t.project_id WHERE t.id = $1";

pub(crate) async fn contract(db: &mut PgConnection, id: &str) -> Result<Contract, Stop> {
    let row: Option<Contract> = sqlx::query_as(CONTRACT).bind(id).fetch_optional(db).await.map_err(failed)?;
    row.ok_or(MISSING)
}

fn blank(value: Option<&Value>) -> bool {
    value.is_none_or(|value| value.is_null() || value.as_str() == Some(""))
}

/// A percentage somebody noted. What is no number, or not between 0 and 100, counts as none.
pub(crate) fn percentage(value: Option<&Value>) -> Result<Option<Num>, Stop> {
    let number = match value {
        Some(number @ (Value::Number(_) | Value::String(_))) if !blank(value) => amount(number).ok_or(PERCENT)?,
        _ => return Ok(None),
    };
    let within = !number.is_negative() && number.compare(Num::new(100, 0))? != Ordering::Greater;
    Ok(within.then_some(number))
}

/// The basis, the VAT in it and the reason, `_retention_basis_and_reason`. Only Germany holds it on the gross.
pub(crate) fn basis(
    country: Option<&str>,
    metadata: &Record,
    issued: bool,
) -> Result<(&'static str, Option<Num>, &'static str), Stop> {
    if !country.is_some_and(|code| code.trim().eq_ignore_ascii_case("DE")) {
        return Ok(("net", None, "country_net"));
    }
    let recorded = metadata.get("retention_basis").and_then(Value::as_str);
    if recorded == Some("net") || (recorded != Some("gross") && issued) {
        return Ok(("net", None, "claims_issued_on_net"));
    }
    let rate = metadata.get("einvoice").and_then(|invoice| invoice.get("vat_rate"));
    Ok(match percentage(rate)? {
        Some(rate) => ("gross", Some(rate), "vat_stated"),
        None => ("net", None, "vat_not_stated"),
    })
}

#[derive(Serialize)]
struct Summary<'a> {
    contract_id: &'a str,
    currency: String,
    accrued: Num,
    released: Num,
    held: Num,
    pending_release: Num,
    available_for_release: Num,
    retention_basis: &'static str,
    retention_basis_vat_percent: Option<Num>,
    retention_basis_reason: &'static str,
    releases: Vec<Release>,
}

const PAID_BACK: &str = "\
    SELECT r.amount::text, r.status = 'billed' AND COALESCE(c.status IN ('approved', 'certified', 'paid'), false) \
      FROM oe_contracts_retention_release r \
      LEFT JOIN oe_contracts_progress_claim c ON c.id = r.progress_claim_id AND c.contract_id = r.contract_id \
     WHERE r.contract_id = $1 AND r.status <> 'void' ORDER BY r.created_at, r.id";

/// What the certified claims hold, what was paid back and what other releases have spoken for.
pub(crate) struct Balances {
    pub(crate) accrued: Num,
    pub(crate) released: Num,
    pub(crate) pending: Num,
}

pub(crate) async fn balances(
    db: &mut PgConnection,
    row: &Contract,
    metadata: &Record,
    id: &str,
) -> Result<Balances, Stop> {
    let accrued = read(Some(&row.accrued))?;
    let (mut released, mut pending) = (Num::ZERO, Num::ZERO);
    for entry in entries(metadata.get("retention_releases"))? {
        if let Value::Object(entry) = entry {
            released = released.plus(noted(entry.get("amount_released"))?)?;
        }
    }
    let amounts: Vec<(Option<String>, bool)> =
        sqlx::query_as(PAID_BACK).bind(id).fetch_all(db).await.map_err(failed)?;
    for (amount, paid) in amounts {
        let sum = if paid { &mut released } else { &mut pending };
        *sum = sum.plus(read(amount.as_deref())?)?;
    }
    Ok(Balances { accrued, released, pending })
}

/// `retention_summary`.
async fn summary(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("contract_id")?;
    may_open(&ctx, &user, id).await?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    let row = contract(&mut db, id).await?;
    let metadata = record(row.metadata.as_deref())?;
    let Balances { accrued, released, pending } = balances(&mut db, &row, &metadata, id).await?;
    let held = accrued.minus(released)?;
    let free = held.minus(pending)?;
    let (retention_basis, retention_basis_vat_percent, retention_basis_reason) =
        basis(row.country.as_deref(), &metadata, row.issued)?;
    let mut releases: Vec<Release> = sqlx::query_as(RELEASES_OF).bind(id).fetch_all(&mut *db).await.map_err(failed)?;
    releases.iter_mut().try_for_each(|release| canonical_event(&mut release.event))?;
    Reply::json(&Summary {
        contract_id: id,
        currency: row.currency,
        accrued,
        released,
        held,
        pending_release: pending,
        available_for_release: if free.is_negative() { Num::ZERO } else { free },
        retention_basis,
        retention_basis_vat_percent,
        retention_basis_reason,
        releases,
    })
}

#[derive(Serialize)]
struct Tier {
    from_percent_complete: Num,
    rate: Num,
}

#[derive(Serialize)]
struct Ladder {
    source: String,
    tiers: Vec<Tier>,
    tier_mode: String,
    stored_materials_rate: Option<Num>,
    cap_percent_of_contract_sum: Option<Num>,
    statute_reference: Option<String>,
    effective_date: Option<String>,
}

const FLAT: &str = "contract.retention_percent";
const PROSPECTIVE: &str = "prospective";

fn truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(value)) => *value,
        Some(Value::Number(number)) => number.as_f64() != Some(0.0),
        Some(Value::String(text)) => !text.is_empty(),
        Some(Value::Array(items)) => !items.is_empty(),
        Some(Value::Object(fields)) => !fields.is_empty(),
    }
}

fn words(value: Option<&Value>) -> Result<Option<String>, Stop> {
    match value {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(LADDER),
    }
}

fn figure(value: Option<&Value>) -> Result<Option<Num>, Stop> {
    if blank(value) { Ok(None) } else { value.and_then(amount).map(Some).ok_or(LADDER) }
}

/// `policy_from_rule` of a rule that has tiers.
fn ladder(rule: &Record, agreed_cap: Option<Num>) -> Result<Ladder, Stop> {
    let hundred = Num::new(100, 0);
    let mut tiers = Vec::new();
    for tier in rule.get("tiers").and_then(Value::as_array).ok_or(LADDER)? {
        let tier = tier.as_object().ok_or(LADDER)?;
        let from = tier.get("from_percent_complete").map_or(Some(Num::ZERO), amount).ok_or(LADDER)?;
        let rate = tier.get("rate").and_then(amount).ok_or(LADDER)?;
        for number in [from, rate] {
            if number.is_negative() || number.compare(hundred)? == Ordering::Greater {
                return Err(LADDER);
            }
        }
        let mut at = tiers.len();
        for (place, other) in tiers.iter().enumerate() {
            let other: &Tier = other;
            match from.compare(other.from_percent_complete)? {
                Ordering::Equal => return Err(LADDER),
                Ordering::Less => at = at.min(place),
                Ordering::Greater => {}
            }
        }
        tiers.insert(at, Tier { from_percent_complete: from, rate });
    }
    if !tiers.first().is_some_and(|tier| tier.from_percent_complete.is_zero()) {
        return Err(LADDER);
    }
    let tier_mode = match rule.get("tier_mode") {
        mode if !truthy(mode) => PROSPECTIVE.to_owned(),
        Some(Value::String(mode)) if matches!(mode.as_str(), PROSPECTIVE | "recompute") => mode.clone(),
        _ => return Err(LADDER),
    };
    let cap = match rule.get("cap") {
        None | Some(Value::Null) => agreed_cap,
        Some(cap) => figure(cap.get("percent_of_contract_sum"))?,
    };
    let source = if truthy(rule.get("source")) { words(rule.get("source"))? } else { None };
    Ok(Ladder {
        source: source.unwrap_or_else(|| FLAT.to_owned()),
        tiers,
        tier_mode,
        stored_materials_rate: figure(rule.get("stored_materials_rate"))?,
        cap_percent_of_contract_sum: cap,
        statute_reference: words(rule.get("statute_reference"))?,
        effective_date: words(rule.get("effective_date"))?,
    })
}

#[derive(Serialize, sqlx::FromRow)]
struct Lock {
    claim_id: String,
    claim_number: String,
    claim_status: String,
}

#[derive(Serialize)]
struct Policy<'a> {
    contract_id: &'a str,
    retention_schedule_id: Option<String>,
    #[serde(flatten)]
    ladder: Ladder,
    accrual_locked: bool,
    locked_by_claim: Option<Lock>,
    locked_fields: &'static [&'static str],
}

const ACCRUAL: [&str; 5] =
    ["tiers", "tier_mode", "stored_materials_rate", "cap_percent_of_contract_sum", "effective_date"];

const SCHEDULES: &str = "\
    SELECT id, accrual_rule::text AS rule, created_at::text AS created \
      FROM oe_contracts_retention_schedule WHERE contract_id = $1 ORDER BY created_at DESC";

#[derive(sqlx::FromRow)]
struct Scheduled {
    id: String,
    rule: Option<String>,
    created: String,
}

/// The latest schedule that has tiers, with its rule. With `any`, the latest of all where none has.
pub(crate) async fn latest(db: &mut PgConnection, contract: &str, any: bool) -> Result<Option<(String, Record)>, Stop> {
    let rows: Vec<Scheduled> = sqlx::query_as(SCHEDULES).bind(contract).fetch_all(db).await.map_err(failed)?;
    if rows.windows(2).any(|pair| pair[0].created == pair[1].created) {
        return Err(Stop::Forward("schedules of one moment"));
    }
    let mut first = None;
    for row in rows {
        let rule = match serde_json::from_str(row.rule.as_deref().unwrap_or("null")) {
            Ok(Value::Object(rule)) => rule,
            Ok(_) => Record::new(),
            Err(_) => return Err(LADDER),
        };
        if truthy(rule.get("tiers")) {
            return Ok(Some((row.id, rule)));
        }
        if any && first.is_none() {
            first = Some((row.id, rule));
        }
    }
    Ok(first)
}

/// The first claim in billing order that has left draft and was not taken back.
const LOCK: &str = "\
    SELECT id AS claim_id, claim_number, status AS claim_status FROM oe_contracts_progress_claim \
     WHERE contract_id = $1 AND status NOT IN ('draft', 'rejected') \
     ORDER BY COALESCE(period_to, (created_at AT TIME ZONE 'UTC')::date), created_at, claim_number COLLATE \"C\" LIMIT 1";

async fn lock(db: &mut PgConnection, contract: &str) -> Result<Option<Lock>, Stop> {
    sqlx::query_as(LOCK).bind(contract).fetch_optional(db).await.map_err(failed)
}

/// `retention_policy_view`: the latest schedule that has tiers, else the flat rate of the contract.
async fn view<'a>(db: &mut PgConnection, id: &'a str) -> Result<Policy<'a>, Stop> {
    let row = contract(&mut *db, id).await?;
    let terms = record(row.terms.as_deref())?;
    let agreed_cap = percentage(terms.get("payment_terms").and_then(|terms| terms.get("retention_cap_percent")))?;
    let (retention_schedule_id, ladder) = if let Some((schedule, rule)) = latest(&mut *db, id, false).await? {
        (Some(schedule), ladder(&rule, agreed_cap)?)
    } else {
        let rate = read(row.percent.as_deref())?;
        if rate.is_negative() || rate.compare(Num::new(100, 0))? == Ordering::Greater {
            return Err(LADDER);
        }
        let flat = Ladder {
            source: FLAT.to_owned(),
            tiers: vec![Tier { from_percent_complete: Num::ZERO, rate }],
            tier_mode: PROSPECTIVE.to_owned(),
            stored_materials_rate: None,
            cap_percent_of_contract_sum: agreed_cap,
            statute_reference: None,
            effective_date: None,
        };
        (None, flat)
    };
    let lock = lock(db, id).await?;
    Ok(Policy {
        contract_id: id,
        retention_schedule_id,
        ladder,
        accrual_locked: lock.is_some(),
        locked_fields: if lock.is_some() { &ACCRUAL } else { &[] },
        locked_by_claim: lock,
    })
}

async fn policy(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("contract_id")?;
    may_open(&ctx, &user, id).await?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    Reply::json(&view(&mut db, id).await?)
}

/// The sent fields as the rule keeps them, in the order Python writes them.
struct NewPolicy {
    rule: Record,
    /// A field that decides money was sent.
    accrual: bool,
    notes: Option<Option<String>>,
}

fn rate(value: &Value) -> Option<Num> {
    let within = |number: &Num| {
        !number.is_negative() && number.compare(Num::new(100, 0)).is_ok_and(|order| order != Ordering::Greater)
    };
    amount(value).filter(within)
}

fn step(value: &Value) -> Option<Value> {
    let of = |name| value.get(name).and_then(rate).map(|number| number.to_string());
    Some(json!({"from_percent_complete": of("from_percent_complete")?, "rate": of("rate")?}))
}

impl Input for NewPolicy {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut rule = Record::new();
        let worded = |number: Option<Num>| number.map_or(Value::Null, |number| json!(number.to_string()));
        if let Some(tiers) = fields.get("tiers", list(0, 1000, step))?.sent() {
            rule.insert("tiers".to_owned(), Value::Array(tiers.ok_or(LADDER)?));
        }
        if let Some(mode) = fields.get("tier_mode", one_of(&[PROSPECTIVE, "recompute"]))?.sent() {
            rule.insert("tier_mode".to_owned(), json!(mode));
        }
        if let Some(stored) = fields.get("stored_materials_rate", rate)?.sent() {
            rule.insert("stored_materials_rate".to_owned(), worded(stored));
        }
        let statute = fields.get("statute_reference", text(0, 200))?.sent();
        let words_only = rule.is_empty();
        if let Some(statute) = statute {
            rule.insert("statute_reference".to_owned(), json!(statute));
        }
        let cap = fields.get("cap_percent_of_contract_sum", rate)?.sent();
        let day = fields.get("effective_date", exact_day)?.sent();
        let accrual = !words_only || cap.is_some() || day.is_some();
        if let Some(cap) = cap {
            rule.insert("cap".to_owned(), json!({"percent_of_contract_sum": worded(cap)}));
        }
        if let Some(day) = day {
            rule.insert("effective_date".to_owned(), json!(day));
        }
        Ok(Self { rule, accrual, notes: fields.get("notes", text(0, 2000))?.sent() })
    }
}

/// `set_retention_policy`. Once a claim is out the ladder stands, and Python says by which claim.
async fn put_policy(ctx: Ctx, user: Principal, new: NewPolicy, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("contract_id")?;
    may_change(&ctx, &user, &mut change, id).await?;
    if new.accrual && lock(change.db(), id).await?.is_some() {
        return Err(Stop::Forward("a ladder that is history"));
    }
    let (target, mut rule) = match latest(change.db(), id, true).await? {
        Some((schedule, rule)) => (Some(schedule), rule),
        None => (None, Record::new()),
    };
    rule.extend(new.rule);
    if truthy(rule.get("tiers")) {
        ladder(&rule, None)?;
    }
    let rule = json::dumps(&Value::Object(rule));
    if let Some(schedule) = target {
        let mut update = Update::new("oe_contracts_retention_schedule");
        update.put("accrual_rule", rule, "::text::json");
        if let Some(notes) = new.notes {
            update.put("notes", notes, "");
        }
        update.run(&schedule, change.db()).await?;
    } else {
        sqlx::query(
            "INSERT INTO oe_contracts_retention_schedule (id, created_at, updated_at, contract_id, accrual_rule, \
             release_rule, notes) SELECT $1, t, t, $2, $3::text::json, '{}'::json, $4 FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(id)
        .bind(rule)
        .bind(new.notes.flatten())
        .execute(change.db())
        .await?;
    }
    let reply = Reply::json(&view(change.db(), id).await?)?;
    let history = History::Silent("Python logs no activity for these records");
    Ok(change.done(reply, history, Events::Silent("and publishes no event")))
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn read_rule(rule: &Value) -> Option<Ladder> {
        ladder(rule.as_object().expect("an object"), Some(Num::new(5, 0))).ok()
    }

    #[test]
    fn a_ladder_is_put_in_order_and_takes_the_agreed_ceiling_only_where_it_writes_none() {
        let tiers = json!([{"from_percent_complete": "50", "rate": 5.0}, {"rate": "10.00"}]);
        let read = read_rule(&json!({"tiers": tiers, "cap": null})).expect("a ladder");
        assert_eq!(read.tiers.iter().map(|tier| tier.rate.to_string()).collect::<Vec<_>>(), ["10.00", "5.0"]);
        assert_eq!(read.cap_percent_of_contract_sum.map(|cap| cap.to_string()), Some("5".to_owned()));
        assert_eq!(read.source, FLAT);
        let cleared = read_rule(&json!({"tiers": tiers, "cap": {"percent_of_contract_sum": null}}));
        assert!(cleared.expect("a ladder").cap_percent_of_contract_sum.is_none());
    }

    #[test]
    fn a_ladder_python_refuses_is_not_answered() {
        for tiers in [
            json!("10"),
            json!([{"from_percent_complete": 5, "rate": 5}]),
            json!([{"rate": 5}, {"from_percent_complete": "0.0", "rate": 6}]),
            json!([{"rate": 101}]),
            json!([{"rate": null}]),
        ] {
            assert!(read_rule(&json!({"tiers": tiers})).is_none());
        }
        assert!(read_rule(&json!({"tiers": [{"rate": 5}], "tier_mode": "stepped"})).is_none());
    }

    #[test]
    fn only_a_german_contract_that_states_its_vat_is_held_on_the_gross() {
        let stated = json!({"einvoice": {"vat_rate": "19"}});
        let of = |country, metadata: &Value, issued| {
            basis(Some(country), metadata.as_object().expect("an object"), issued).ok().map(|found| (found.0, found.2))
        };
        assert_eq!(of("FR", &stated, false), Some(("net", "country_net")));
        assert_eq!(of(" de", &stated, false), Some(("gross", "vat_stated")));
        assert_eq!(of("DE", &stated, true), Some(("net", "claims_issued_on_net")));
        assert_eq!(of("DE", &json!({"retention_basis": "gross"}), true), Some(("net", "vat_not_stated")));
    }
}
