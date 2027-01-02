//! Closing a contract out: its figures at a glance, what still stands against a final account, opening
//! one, billing and voiding a release of retention, and the signing sessions of a contract that has none.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Reply, State, Stop, Update,
    Written,
    body::{amount, id, stripped},
    json, new_id,
    num::Num,
    stored::{Record, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgPool};

use crate::{
    lines, may_open,
    reads::{SPLIT, Split},
    records::{FINAL_ACCOUNT, FinalAccount, RELEASE, Release},
    settle::{ACCOUNT_STATUSES, exact_day, may_move},
    write::{MISSING, amounted, choice, locked, may_change, money, stored},
};

const RELEASES: &str = "oe_contracts_retention_release";

pub(crate) fn add(module: Module) -> Module {
    let read = Access::NoProject {
        permission: Some("contracts.read"),
        reason: "the handler checks the project of the contract",
    };
    let may = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the contract",
    };
    module
        .get("contract_dashboard", "/api/v1/contracts/contracts/{contract_id}/dashboard", read, State::On, dashboard)
        .get(
            "contract_final_account_checklist",
            "/api/v1/contracts/contracts/{contract_id}/final-account-checklist",
            read,
            State::On,
            checklist,
        )
        .get(
            "list_contract_signing_sessions",
            "/api/v1/contracts/contracts/{contract_id}/signing-sessions",
            read,
            State::On,
            signing_sessions,
        )
        .write_body(
            "create_final_account",
            Method::POST,
            "/api/v1/contracts/final-accounts/",
            may("contracts.close"),
            State::On,
            create_account,
        )
        .write(
            "void_retention_release",
            Method::POST,
            "/api/v1/contracts/retention-releases/{release_id}/void",
            may("contracts.update"),
            State::On,
            void,
        )
        .write_body(
            "bill_retention_release",
            Method::POST,
            "/api/v1/contracts/retention-releases/{release_id}/bill",
            may("contracts.update"),
            State::On,
            bill,
        )
}

/// `Decimal(str(value or 0))`: a zero of any scale turns into a bare one.
pub(crate) fn bare(value: Option<Num>) -> Num {
    value.filter(|value| !value.is_zero()).unwrap_or(Num::ZERO)
}

pub(crate) fn read(text: Option<&str>) -> Result<Num, Stop> {
    let number = text.map(|text| Num::read(text)?.ok_or(Stop::Forward("a stored amount that is no number")));
    Ok(bare(number.transpose()?))
}

/// A number or a text of the metadata or the terms, as `Decimal(str(value or 0))` reads it.
pub(crate) fn noted(value: Option<&Value>) -> Result<Num, Stop> {
    match value {
        None | Some(Value::Null | Value::Bool(false)) => Ok(Num::ZERO),
        Some(Value::String(text)) if text.is_empty() => Ok(Num::ZERO),
        Some(value) => {
            amount(value).map(|number| bare(Some(number))).ok_or(Stop::Forward("a noted amount that is no number"))
        }
    }
}

pub(crate) fn entries(value: Option<&Value>) -> Result<&[Value], Stop> {
    match value {
        None | Some(Value::Null) => Ok(&[]),
        Some(Value::Array(items)) => Ok(items),
        Some(_) => Err(Stop::Forward("a list that is no list")),
    }
}

pub(crate) fn record(text: Option<&str>) -> Result<Record, Stop> {
    match text.map(serde_json::from_str::<Value>) {
        Some(Ok(Value::Object(fields))) => Ok(fields),
        None | Some(Ok(Value::Null)) => Ok(Record::new()),
        _ => Err(Stop::Forward("a column that is no record")),
    }
}

#[derive(sqlx::FromRow)]
struct Figures {
    status: String,
    contract_type: String,
    project: String,
    total_value: Option<String>,
    original: Option<String>,
    metadata: Option<String>,
    terms: Option<String>,
    paid: String,
    accrued: String,
    claims: i64,
}

const FIGURES: &str = "\
    SELECT t.status, t.contract_type, t.project_id::text AS project, t.total_value::text AS total_value, \
           t.original_contract_value::text AS original, t.metadata::text AS metadata, t.terms::text AS terms, \
           (SELECT COALESCE(sum(c.net_due), 0)::text FROM oe_contracts_progress_claim c \
             WHERE c.contract_id = t.id AND c.status = 'paid') AS paid, \
           (SELECT COALESCE(sum(c.retention_amount), 0)::text FROM oe_contracts_progress_claim c \
             WHERE c.contract_id = t.id AND c.status IN ('approved', 'certified', 'paid')) AS accrued, \
           (SELECT count(*) FROM oe_contracts_progress_claim c WHERE c.contract_id = t.id) AS claims \
      FROM oe_contracts_contract t WHERE t.id = $1";

async fn figures(pool: &PgPool, contract: &str) -> Result<Figures, Stop> {
    let row: Option<Figures> = sqlx::query_as(FIGURES).bind(contract).fetch_optional(pool).await.map_err(failed)?;
    row.ok_or(MISSING)
}

/// What was released of the retention: the entries noted on the contract and the releases billed on a
/// claim that is certified.
async fn released(pool: &PgPool, contract: &str, metadata: &Record) -> Result<Num, Stop> {
    let mut released = Num::ZERO;
    for entry in entries(metadata.get("retention_releases"))? {
        if let Value::Object(entry) = entry {
            released = released.plus(noted(entry.get("amount_released"))?)?;
        }
    }
    let billed: Vec<Option<String>> = sqlx::query_scalar(
        "SELECT r.amount::text FROM oe_contracts_retention_release r \
         JOIN oe_contracts_progress_claim c ON c.id = r.progress_claim_id AND c.contract_id = r.contract_id \
         WHERE r.contract_id = $1 AND r.status = 'billed' AND c.status IN ('approved', 'certified', 'paid')",
    )
    .bind(contract)
    .fetch_all(pool)
    .await
    .map_err(failed)?;
    for amount in billed {
        released = released.plus(read(amount.as_deref())?)?;
    }
    Ok(released)
}

/// `_payment_change_orders_net`: the changes noted on the contract, else the figure of its terms.
pub(crate) fn agreed(metadata: &Record, terms: Option<&str>) -> Result<Num, Stop> {
    if metadata.contains_key("change_order_total") || metadata.contains_key("variation_total") {
        noted(metadata.get("change_order_total"))?.plus(noted(metadata.get("variation_total"))?)
    } else {
        noted(record(terms)?.get("change_orders_net"))
    }
}

// The dashboard.

#[derive(Serialize)]
struct Dashboard<'a> {
    contract_id: &'a str,
    total_value: Num,
    original_contract_value: Num,
    agreed_variations: Num,
    current_contract_value: Num,
    pending_variations: Num,
    forecast_contract_value: Num,
    paid_to_date: Num,
    retention_held: Num,
    outstanding: Num,
    claims_count: i64,
    change_orders_count: usize,
    gainshare_estimate: Option<Num>,
    status: String,
}

/// `contract_dashboard`.
async fn dashboard(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("contract_id")?;
    may_open(&ctx, &user, id).await?;
    let row = figures(&ctx.pool, id).await?;
    let metadata = record(row.metadata.as_deref())?;
    let (paid, total) = (read(Some(&row.paid))?, read(row.total_value.as_deref())?);
    let retention = read(Some(&row.accrued))?.minus(released(&ctx.pool, id, &metadata).await?)?;
    let mut gainshare_estimate = None;
    if row.contract_type == "gmp" && paid.is_positive() {
        let mut splits: Vec<Split> = sqlx::query_as(SPLIT).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
        if splits.len() > 1 {
            return Err(Stop::Forward("Python picks one of several gainshare configurations"));
        }
        if let Some(split) = splits.pop() {
            let shares = split.terms.share(paid)?;
            gainshare_estimate = Some(shares.savings.minus(shares.overrun)?);
        }
    }
    let count = entries(metadata.get("change_order_ids"))?.len() + entries(metadata.get("variation_ids"))?.len();
    let agreed = agreed(&metadata, row.terms.as_deref())?;
    let original = match row.original.as_deref() {
        Some(text) => Num::read(text)?.ok_or(Stop::Forward("a stored amount that is no number"))?,
        None => total.minus(agreed)?,
    };
    let pending: String = sqlx::query_scalar(
        "SELECT COALESCE(sum(estimated_cost_impact), 0)::text FROM oe_variations_request \
         WHERE project_id = $1 AND status IN ('submitted', 'under_review')",
    )
    .bind(&row.project)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    let pending = read(Some(&pending))?;
    let outstanding = total.minus(paid)?;
    Reply::json(&Dashboard {
        contract_id: id,
        total_value: total,
        original_contract_value: original,
        agreed_variations: agreed,
        current_contract_value: total,
        pending_variations: pending,
        forecast_contract_value: total.plus(pending)?,
        paid_to_date: paid,
        retention_held: retention,
        outstanding: if outstanding.is_positive() { outstanding } else { Num::ZERO },
        claims_count: row.claims,
        change_orders_count: count,
        gainshare_estimate,
        status: row.status,
    })
}

// The checklist of the final account, `final_account.py`.

#[derive(Serialize)]
struct Item {
    key: &'static str,
    status: &'static str,
    reason: String,
    based_on: Map<String, Value>,
}

fn item(key: &'static str, status: &'static str, reason: impl Into<String>, based_on: Value) -> Item {
    let Value::Object(based_on) = based_on else { unreachable!("every check names what it is based on") };
    Item { key, status, reason: reason.into(), based_on }
}

const PASS: &str = "pass";
const FAIL: &str = "fail";
const NA: &str = "not_applicable";

#[derive(sqlx::FromRow)]
struct Counts {
    claims: i64,
    open_claims: i64,
    extensions: i64,
    pending_extensions: i64,
    securities: i64,
    open_securities: i64,
}

const COUNTS: &str = "\
    SELECT (SELECT count(*) FROM oe_contracts_progress_claim WHERE contract_id = $1) AS claims, \
           (SELECT count(*) FROM oe_contracts_progress_claim WHERE contract_id = $1 \
              AND status NOT IN ('paid', 'rejected')) AS open_claims, \
           (SELECT count(*) FROM oe_contracts_eot_claim WHERE contract_id = $1) AS extensions, \
           (SELECT count(*) FROM oe_contracts_eot_claim WHERE contract_id = $1 \
              AND status IN ('draft', 'submitted', 'under_review')) AS pending_extensions, \
           (SELECT count(*) FROM oe_contracts_security WHERE contract_id = $1) AS securities, \
           (SELECT count(*) FROM oe_contracts_security WHERE contract_id = $1 \
              AND status IN ('required', 'received', 'active')) AS open_securities";

#[derive(sqlx::FromRow)]
struct Accounted {
    status: String,
    value: Option<String>,
    held: Option<String>,
    released: Option<String>,
    signed: bool,
}

#[derive(Serialize)]
struct Checklist<'a> {
    contract_id: &'a str,
    ready: bool,
    completion_percent: Num,
    passed_count: usize,
    applicable_count: usize,
    total_count: usize,
    items: Vec<Item>,
}

fn claims_check(counts: &Counts) -> Item {
    let (open, total) = (counts.open_claims, counts.claims);
    let based_on = json!({"open_claim_count": open.to_string(), "total_claim_count": total.to_string()});
    let key = "progress_claims_settled";
    if open > 0 {
        return item(key, FAIL, format!("{open} of {total} progress claims are still open."), based_on);
    }
    let reason = if total > 0 {
        "All progress claims are settled (paid or rejected)."
    } else {
        "No progress claims were raised on this contract."
    };
    item(key, PASS, reason, based_on)
}

fn extensions_check(counts: &Counts) -> Item {
    let (pending, total) = (counts.pending_extensions, counts.extensions);
    let based_on = json!({"pending_eot_count": pending.to_string(), "total_eot_count": total.to_string()});
    let key = "eot_claims_decided";
    if total == 0 {
        item(key, NA, "No extension-of-time claims were raised on this contract.", based_on)
    } else if pending == 0 {
        item(key, PASS, format!("All {total} extension-of-time claims have been decided."), based_on)
    } else {
        let reason = format!("{pending} of {total} extension-of-time claims are still awaiting a decision.");
        item(key, FAIL, reason, based_on)
    }
}

fn securities_check(counts: &Counts) -> Item {
    let (open, total) = (counts.open_securities, counts.securities);
    let based_on = json!({"outstanding_security_count": open.to_string(), "total_security_count": total.to_string()});
    let key = "securities_released";
    if total == 0 {
        item(key, NA, "No bonds, guarantees or insurance are registered on this contract.", based_on)
    } else if open == 0 {
        item(key, PASS, format!("All {total} financial securities have been released or expired."), based_on)
    } else {
        item(key, FAIL, format!("{open} of {total} financial securities are still outstanding."), based_on)
    }
}

fn retention_check(held: Num, released: Num) -> Result<Item, Stop> {
    let outstanding = held.minus(released)?;
    let shown = if outstanding.is_positive() { outstanding } else { Num::ZERO };
    let based_on = json!({
        "retention_held": held.to_string(),
        "retention_released": released.to_string(),
        "retention_outstanding": shown.to_string(),
    });
    let key = "retention_released";
    Ok(if !held.is_positive() {
        item(key, NA, "No retention was withheld on this contract.", based_on)
    } else if !outstanding.is_positive() {
        item(key, PASS, "Retention has been fully released.", based_on)
    } else {
        item(key, FAIL, format!("{shown} of {held} retention is still held."), based_on)
    })
}

fn certificate_check(account: Option<&Accounted>) -> Item {
    let present = account.is_some();
    let agreed = account.is_some_and(|account| matches!(account.status.as_str(), "agreed" | "closed"));
    let signed = account.is_some_and(|account| account.signed);
    let based_on = json!({
        "final_account_present": present.to_string(),
        "final_account_agreed": agreed.to_string(),
        "final_account_signed_off": signed.to_string(),
    });
    let key = "final_certificate_issued";
    if present && agreed && signed {
        return item(key, PASS, "The final account has been agreed and signed off.", based_on);
    }
    let reason = if !present {
        "No final account has been prepared yet."
    } else if !agreed {
        "The final account is not yet agreed."
    } else {
        "The final account has not been signed off."
    };
    item(key, FAIL, reason, based_on)
}

fn value_check(contract: Num, account: Option<&Accounted>) -> Result<Item, Stop> {
    let key = "final_value_reconciled";
    let Some(account) = account else {
        let based_on =
            json!({"final_account_value": "", "contract_total_value": contract.to_string(), "difference": ""});
        return Ok(item(key, NA, "No final account value has been agreed to reconcile yet.", based_on));
    };
    let agreed = read(account.value.as_deref())?;
    let difference = agreed.minus(contract)?;
    let based_on = json!({
        "final_account_value": agreed.to_string(),
        "contract_total_value": contract.to_string(),
        "difference": difference.to_string(),
    });
    Ok(if difference.is_zero() {
        item(key, PASS, "The agreed final value reconciles with the contract sum to date.", based_on)
    } else {
        item(key, FAIL, "The agreed final value does not match the contract sum to date.", based_on)
    })
}

/// `final_account_checklist`.
async fn checklist(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("contract_id")?;
    may_open(&ctx, &user, id).await?;
    let row = figures(&ctx.pool, id).await?;
    let counts: Counts = sqlx::query_as(COUNTS).bind(id).fetch_one(&ctx.pool).await.map_err(failed)?;
    let account: Option<Accounted> = sqlx::query_as(
        "SELECT status, final_contract_value::text AS value, retention_held::text AS held, \
         retention_released::text AS released, COALESCE(sign_off_date, '') <> '' AS signed \
         FROM oe_contracts_final_account WHERE contract_id = $1 LIMIT 1",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let (held, given_back) = match &account {
        Some(account) => (read(account.held.as_deref())?, read(account.released.as_deref())?),
        None => {
            let metadata = record(row.metadata.as_deref())?;
            (read(Some(&row.accrued))?, released(&ctx.pool, id, &metadata).await?)
        }
    };
    let items = vec![
        claims_check(&counts),
        extensions_check(&counts),
        securities_check(&counts),
        retention_check(held, given_back)?,
        certificate_check(account.as_ref()),
        value_check(read(row.total_value.as_deref())?, account.as_ref())?,
    ];
    let passed = items.iter().filter(|item| item.status == PASS).count();
    let failing = items.iter().filter(|item| item.status == FAIL).count();
    let applicable = passed + failing;
    let completion_percent = if applicable == 0 {
        Num::ZERO
    } else {
        Num::new(passed as u128 * 100, 0).over(Num::new(applicable as u128, 0))?.round_even(2)?
    };
    Reply::json(&Checklist {
        contract_id: id,
        ready: applicable > 0 && failing == 0,
        completion_percent,
        passed_count: passed,
        applicable_count: applicable,
        total_count: items.len(),
        items,
    })
}

/// The signing sessions of a contract that has none. A session is Python's to describe: it hashes the
/// contract as it stands now.
async fn signing_sessions(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("contract_id")?;
    may_open(&ctx, &user, id).await?;
    let signing: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_signing_session WHERE document_ref = 'contract:' || $1)")
            .bind(id)
            .fetch_one(&ctx.pool)
            .await
            .map_err(failed)?;
    if signing {
        return Err(Stop::Forward("a contract with signing sessions"));
    }
    Reply::json(&Vec::<Value>::new())
}

// A final account opened by hand.

pub struct NewAccount {
    contract: String,
    /// The five amounts, in the order of the columns.
    amounts: [Option<Num>; 5],
    signed_on: Option<String>,
    signed_by: Option<String>,
    status: String,
    notes: Option<String>,
}

impl Input for NewAccount {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut amounts = [None; 5];
        for (slot, name) in amounts.iter_mut().zip(crate::settle::AMOUNTS) {
            *slot = fields.get(name, money)?.optional();
        }
        Ok(Self {
            contract: fields.get("contract_id", id)?.required()?,
            amounts,
            signed_on: fields.get("sign_off_date", exact_day)?.optional(),
            signed_by: fields.get("sign_off_by", stripped(0, 36))?.optional(),
            status: fields.get("status", choice(&ACCOUNT_STATUSES))?.or("draft".into())?,
            notes: fields.get("notes", stripped(0, 100_000))?.optional(),
        })
    }
}

/// `create_final_account`: a figure the request leaves out comes from the claims.
async fn create_account(ctx: Ctx, user: Principal, new: NewAccount, mut change: Change) -> Result<Written, Stop> {
    may_change(&ctx, &user, &mut change, &new.contract).await?;
    if !may_move("draft", &new.status) {
        return Err(MISSING);
    }
    let row = figures(&ctx.pool, &new.contract).await?;
    let [value, paid, held, given_back, balance] = new.amounts;
    let value = match value {
        Some(value) => value,
        None => read(row.total_value.as_deref())?,
    };
    let paid = match paid {
        Some(paid) => paid,
        None => read(Some(&row.paid))?,
    };
    let held = match held {
        Some(held) => held,
        None => read(Some(&row.accrued))?,
    };
    let given_back = match given_back {
        Some(given_back) => given_back,
        None => released(&ctx.pool, &new.contract, &record(row.metadata.as_deref())?).await?,
    };
    let balance = match balance {
        Some(balance) => balance,
        None => value.minus(paid)?,
    };
    let amounts = [value, paid, held, given_back, balance];
    let id = new_id();
    let mut insert = sqlx::query(
        "INSERT INTO oe_contracts_final_account (id, created_at, updated_at, contract_id, sign_off_date, sign_off_by, \
         status, notes, final_contract_value, total_paid, retention_held, retention_released, final_balance) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::numeric, $8::text::numeric, $9::text::numeric, \
         $10::text::numeric, $11::text::numeric FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.contract)
    .bind(new.signed_on)
    .bind(new.signed_by)
    .bind(new.status)
    .bind(new.notes);
    for figure in amounts {
        insert = insert.bind(figure.to_string());
    }
    insert.execute(change.db()).await?;
    let mut account: FinalAccount = stored(&mut change, FINAL_ACCOUNT, &id).await?;
    // Python answers with the new object, whose amounts keep the places they were given.
    account.final_contract_value = amounted(value)?;
    account.total_paid = amounted(paid)?;
    account.retention_held = amounted(held)?;
    account.retention_released = amounted(given_back)?;
    account.final_balance = amounted(balance)?;
    let reply = Reply::json(&account)?.created();
    let history = History::Silent("Python logs no activity for these records");
    Ok(change.done(reply, history, Events::Silent("and publishes no event")))
}

pub(crate) const NOW: &str =
    "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')";

#[derive(FromRow)]
struct Billing {
    status: String,
    contract: String,
    claim: Option<String>,
    metadata: Option<String>,
}

const BILLING: &str = "SELECT status, contract_id AS contract, progress_claim_id AS claim, metadata::text AS metadata \
                         FROM oe_contracts_retention_release WHERE id = $1";

/// The contract and status of a claim, locked; none when the claim is gone.
async fn claimed(change: &mut Change, claim: &str) -> Result<Option<(String, String)>, Stop> {
    sqlx::query_as("SELECT contract_id, status FROM oe_contracts_progress_claim WHERE id = $1 FOR UPDATE")
        .bind(claim)
        .fetch_optional(change.db())
        .await
        .map_err(failed)
}

pub struct Bill(String);

impl Input for Bill {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("progress_claim_id", id)?.required()?))
    }
}

/// `bill_retention_release`: an approved release goes on a draft claim of its contract.
async fn bill(ctx: Ctx, user: Principal, Bill(claim): Bill, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, RELEASES, "release_id").await?;
    let (contract, claim_status) = claimed(&mut change, &claim).await?.ok_or(MISSING)?;
    may_change(&ctx, &user, &mut change, &contract).await?;
    let release: Billing = sqlx::query_as(BILLING).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    if release.status != "approved" || release.contract != contract || claim_status != "draft" {
        return Err(MISSING);
    }
    let mut metadata = record(release.metadata.as_deref())?;
    metadata.insert("billed_by".to_owned(), json!(user.id));
    let day: Option<String> = sqlx::query_scalar(
        "SELECT to_char(COALESCE(r.released_on, c.period_to), 'YYYY-MM-DD') FROM oe_contracts_retention_release r, \
         oe_contracts_progress_claim c WHERE r.id = $1 AND c.id = $2",
    )
    .bind(&id)
    .bind(&claim)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let mut update = Update::new(RELEASES);
    update.put("released_on", day, "::text::date");
    update.put("status", "billed", "");
    update.put("progress_claim_id", claim.clone(), "");
    update.put("metadata", json::dumps(&Value::Object(metadata)), "::text::json");
    update.run(&id, change.db()).await?;
    lines::roll(&mut change, &claim, false).await?;
    answered(change, &id).await
}

/// `void_retention_release`: one billed on a claim that still takes changes comes off that claim.
async fn void(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, RELEASES, "release_id").await?;
    let release: Billing = sqlx::query_as(BILLING).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    if release.status == "void" {
        return Err(MISSING);
    }
    let claim = release.claim.filter(|_| release.status == "billed");
    let mut there = false;
    if let Some(claim) = &claim {
        if let Some((_, status)) = claimed(&mut change, claim).await? {
            if status != "draft" {
                return Err(MISSING);
            }
            there = true;
        }
    }
    let now: String = sqlx::query_scalar(NOW).fetch_one(change.db()).await.map_err(failed)?;
    let mut metadata = record(release.metadata.as_deref())?;
    metadata.insert("voided_by".to_owned(), json!(user.id));
    metadata.insert("voided_at".to_owned(), json!(now));
    if let Some(claim) = &claim {
        metadata.insert("billed_on_claim_id".to_owned(), json!(claim));
    }
    let mut update = Update::new(RELEASES);
    update.put("status", "void", "");
    update.put("progress_claim_id", None::<String>, "");
    update.put("metadata", json::dumps(&Value::Object(metadata)), "::text::json");
    update.run(&id, change.db()).await?;
    if let Some(claim) = claim.filter(|_| there) {
        lines::roll(&mut change, &claim, false).await?;
    }
    answered(change, &id).await
}

async fn answered(mut change: Change, id: &str) -> Result<Written, Stop> {
    let row: Release = stored(&mut change, RELEASE, id).await?;
    let reply = Reply::json(&row)?;
    let history = History::Silent("Python logs no activity for these records");
    Ok(change.done(reply, history, Events::Silent("and publishes no event")))
}
