//! Progress claims, retention schedules, final accounts, decisions on extension claims, securities and
//! lien waivers. Whatever needs the retention engine or the guarantees register is left to Python, and
//! so is every refusal.

use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Reply, Stop, Update, Written,
    body::{id, record, stripped, text, whole},
    json, new_id,
    num::Num,
    stored::{Record, failed},
    text::py_strip,
};
use serde_json::{Map, Value, json};

use crate::{
    records::{Claim, EXTENSION, Extension, FINAL_ACCOUNT, FinalAccount, SCHEDULE, SECURITY, Schedule, Security},
    write::{
        MISSING, SECURITY_STATUSES, SECURITY_TYPES, amounted, changed, choice, created, dated, locked, may_change,
        meta, money, new_meta, next_number, owed, percent, put, remove, same_contract, stored, word,
    },
};

const CLAIMS: &str = "oe_contracts_progress_claim";
const SCHEDULES: &str = "oe_contracts_retention_schedule";
const ACCOUNTS: &str = "oe_contracts_final_account";
const EXTENSIONS: &str = "oe_contracts_eot_claim";

pub(crate) const ACCOUNT_STATUSES: [&str; 4] = ["draft", "agreed", "disputed", "closed"];
const DECISIONS: [&str; 3] = ["granted", "partially_granted", "rejected"];
const WAIVERS: [&str; 4] = ["conditional_partial", "unconditional_partial", "conditional_final", "unconditional_final"];
/// Securities the guarantees register writes.
const REGISTERED: [&str; 6] = [
    "performance_bond",
    "payment_bond",
    "advance_payment_bond",
    "retention_bond",
    "parent_company_guarantee",
    "bank_guarantee",
];

fn silent(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python logs no activity for these records");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

fn told(change: Change, reply: Reply, event: Event) -> Written {
    change.done(reply, History::Silent("Python logs no activity for these records"), Events::Send(vec![event]))
}

/// The status of a record that is locked for this change.
async fn status(change: &mut Change, table: &'static str, id: &str) -> Result<String, Stop> {
    let sql = format!("SELECT status FROM {table} WHERE id = $1");
    sqlx::query_scalar(sqlx::AssertSqlSafe(sql)).bind(id).fetch_one(change.db()).await.map_err(failed)
}

// Progress claims.

pub struct NewClaim {
    contract: String,
    number: String,
    start: Option<String>,
    end: Option<String>,
    claimed_on: Option<String>,
    currency: String,
    milestone: Option<String>,
    metadata: Record,
}

impl Input for NewClaim {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            contract: fields.get("contract_id", id)?.required()?,
            number: fields.get("claim_number", stripped(0, 40))?.optional().unwrap_or_default(),
            start: fields.get("period_start", dated)?.optional(),
            end: fields.get("period_end", dated)?.optional(),
            claimed_on: fields.get("claim_date", dated)?.optional(),
            currency: fields.get("currency", stripped(0, 3))?.or(String::new())?,
            milestone: fields.get("milestone_id", id)?.optional(),
            metadata: new_meta(fields)?,
        })
    }
}

/// The text as a day of the calendar, which `date.fromisoformat` asks for. It is shaped like one.
fn day(text: &str) -> Option<&str> {
    let part = |from: usize, to: usize| text.get(from..to).and_then(|part| part.parse::<u32>().ok());
    let (year, month, day) = (part(0, 4)?, part(5, 7)?, part(8, 10)?);
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    let last = match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 => 28 + u32::from(leap),
        _ => return None,
    };
    (year >= 1 && (1..=last).contains(&day)).then_some(text)
}

pub async fn create_progress_claim(
    ctx: Ctx,
    user: Principal,
    new: NewClaim,
    mut change: Change,
) -> Result<Written, Stop> {
    may_change(&ctx, &user, &mut change, &new.contract).await?;
    let (kind, currency): (String, String) =
        sqlx::query_as("SELECT contract_type, currency FROM oe_contracts_contract WHERE id = $1")
            .bind(&new.contract)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    if kind == "framework" {
        return Err(MISSING);
    }
    let numbers: Vec<String> =
        sqlx::query_scalar("SELECT claim_number FROM oe_contracts_progress_claim WHERE contract_id = $1")
            .bind(&new.contract)
            .fetch_all(change.db())
            .await?;
    let number = if new.number.is_empty() {
        next_number("PC-", &numbers)?
    } else {
        // Python folds the case of both, which `to_lowercase` only matches in ASCII.
        let wanted = new.number.to_lowercase();
        let taken = |other: &String| !other.is_ascii() || py_strip(other).to_lowercase() == wanted;
        if !new.number.is_ascii() || numbers.iter().any(taken) {
            return Err(MISSING);
        }
        new.number
    };
    let mut metadata = new.metadata;
    metadata.insert("outside_sov_retention_version".into(), Value::from(1));
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_contracts_progress_claim (id, created_at, updated_at, contract_id, claim_number, \
         period_start, period_end, claim_date, period_from, period_to, application_date, gross_amount, \
         retention_amount, prior_claims_total, net_due, status, currency, milestone_id, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::date, $8::text::date, $9::text::date, 0, 0, 0, 0, \
         'draft', $10, $11, $12::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.contract)
    .bind(&number)
    .bind(&new.start)
    .bind(&new.end)
    .bind(&new.claimed_on)
    .bind(new.start.as_deref().and_then(day))
    .bind(new.end.as_deref().and_then(day))
    .bind(new.claimed_on.as_deref().and_then(day))
    .bind(if new.currency.is_empty() { currency } else { new.currency })
    .bind(&new.milestone)
    .bind(json::dumps(&Value::Object(metadata.clone())))
    .execute(change.db())
    .await?;
    let mut row: Claim = stored(&mut change, crate::CLAIM, &id).await?;
    // The answer is made from the new object, whose zeroes have no places yet.
    row.metadata.0 = metadata;
    let zero = || amounted(Num::ZERO);
    row.gross_amount = zero()?;
    row.retention_amount = zero()?;
    row.prior_claims_total = zero()?;
    row.net_due = zero()?;
    created(change, &row)
}

pub async fn delete_progress_claim(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, CLAIMS, "claim_id").await?;
    if status(&mut change, CLAIMS, &id).await? != "draft" {
        return Err(MISSING);
    }
    remove(&mut change, CLAIMS, &id).await?;
    Ok(silent(change, Reply::nothing()))
}

// Retention schedules. An accrual rule is read and locked by the retention engine, which stays in Python.

/// Missing, or the empty rule, which needs neither.
fn no_rule(value: &Value) -> Option<Record> {
    record(value).filter(Map::is_empty)
}

pub struct NewSchedule {
    contract: String,
    release: Record,
    notes: Option<String>,
}

impl Input for NewSchedule {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.get("accrual_rule", no_rule)?.or(Record::new())?;
        Ok(Self {
            contract: fields.get("contract_id", id)?.required()?,
            release: fields.get("release_rule", record)?.or(Record::new())?,
            notes: fields.get("notes", text(0, 100_000))?.optional(),
        })
    }
}

pub async fn create_retention_schedule(
    ctx: Ctx,
    user: Principal,
    new: NewSchedule,
    mut change: Change,
) -> Result<Written, Stop> {
    may_change(&ctx, &user, &mut change, &new.contract).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_contracts_retention_schedule (id, created_at, updated_at, contract_id, accrual_rule, \
         release_rule, notes) SELECT $1, t, t, $2, '{}'::json, $3::text::json, $4 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.contract)
    .bind(json::dumps(&Value::Object(new.release.clone())))
    .bind(&new.notes)
    .execute(change.db())
    .await?;
    let mut row: Schedule = stored(&mut change, SCHEDULE, &id).await?;
    row.release_rule.0 = new.release;
    created(change, &row)
}

pub struct ScheduleChange {
    accrual: Option<Record>,
    release: Option<Record>,
    notes: Option<String>,
}

impl Input for ScheduleChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            accrual: fields.get("accrual_rule", no_rule)?.optional(),
            release: fields.get("release_rule", record)?.optional(),
            notes: fields.get("notes", text(0, 100_000))?.optional(),
        })
    }
}

pub async fn update_retention_schedule(
    ctx: Ctx,
    user: Principal,
    sent: ScheduleChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, SCHEDULES, "schedule_id").await?;
    let row: Schedule = stored(&mut change, SCHEDULE, &id).await?;
    if sent.accrual.is_some() && !row.accrual_rule.0.is_empty() {
        return Err(MISSING);
    }
    let mut update = Update::new(SCHEDULES);
    let dumped = |fields: Record| json::dumps(&Value::Object(fields));
    put(&mut update, "accrual_rule", sent.accrual.map(dumped), "::text::json");
    put(&mut update, "release_rule", sent.release.map(dumped), "::text::json");
    put(&mut update, "notes", sent.notes, "");
    changed::<Schedule>(change, update, SCHEDULE, &id).await
}

pub async fn delete_retention_schedule(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, SCHEDULES, "schedule_id").await?;
    let row: Schedule = stored(&mut change, SCHEDULE, &id).await?;
    if !row.accrual_rule.0.is_empty() {
        return Err(MISSING);
    }
    remove(&mut change, SCHEDULES, &id).await?;
    Ok(silent(change, Reply::nothing()))
}

// Final accounts.

/// A day in a schema that strips nothing.
pub(crate) fn exact_day(value: &Value) -> Option<String> {
    dated(value).filter(|day| value.as_str() == Some(day.as_str()))
}

pub struct AccountChange {
    /// The five amounts, in the order of the columns.
    amounts: [Option<Num>; 5],
    signed_on: Option<String>,
    signed_by: Option<String>,
    status: Option<String>,
    notes: Option<String>,
}

pub(crate) const AMOUNTS: [&str; 5] =
    ["final_contract_value", "total_paid", "retention_held", "retention_released", "final_balance"];

impl Input for AccountChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut amounts = [None; 5];
        for (slot, name) in amounts.iter_mut().zip(AMOUNTS) {
            *slot = fields.get(name, money)?.optional();
        }
        Ok(Self {
            amounts,
            signed_on: fields.get("sign_off_date", exact_day)?.optional(),
            signed_by: fields.get("sign_off_by", text(0, 36))?.optional(),
            status: fields.get("status", word(&ACCOUNT_STATUSES))?.optional(),
            notes: fields.get("notes", text(0, 100_000))?.optional(),
        })
    }
}

/// `_FINAL_ACCOUNT_TRANSITIONS`, and a move to where it already is.
pub(crate) fn may_move(from: &str, to: &str) -> bool {
    from == to
        || matches!(
            (from, to),
            ("draft", "agreed" | "disputed") | ("agreed", "closed" | "disputed") | ("disputed", "agreed" | "closed")
        )
}

/// Signed off by somebody, so the figures stand.
pub(crate) fn settled(status: &str) -> bool {
    matches!(status, "agreed" | "closed")
}

pub async fn update_final_account(
    ctx: Ctx,
    user: Principal,
    sent: AccountChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, ACCOUNTS, "account_id").await?;
    let current = status(&mut change, ACCOUNTS, &id).await?;
    if sent.status.as_deref().is_some_and(|to| !may_move(&current, to)) {
        return Err(MISSING);
    }
    let amounts = sent.amounts.map(|amount| amount.map(|number| number.to_string()));
    if settled(&current) {
        let mut same = sqlx::query_scalar::<_, bool>(
            "SELECT coalesce($2::text::numeric = final_contract_value, true) \
             AND coalesce($3::text::numeric = total_paid, true) \
             AND coalesce($4::text::numeric = retention_held, true) \
             AND coalesce($5::text::numeric = retention_released, true) \
             AND coalesce($6::text::numeric = final_balance, true) \
             FROM oe_contracts_final_account WHERE id = $1",
        )
        .bind(&id);
        for amount in &amounts {
            same = same.bind(amount);
        }
        if !same.fetch_one(change.db()).await.map_err(failed)? {
            return Err(MISSING);
        }
    }
    let mut update = Update::new(ACCOUNTS);
    for (column, amount) in AMOUNTS.into_iter().zip(amounts) {
        put(&mut update, column, amount, "::text::numeric");
    }
    put(&mut update, "sign_off_date", sent.signed_on, "");
    put(&mut update, "sign_off_by", sent.signed_by, "");
    put(&mut update, "status", sent.status, "");
    put(&mut update, "notes", sent.notes, "");
    changed::<FinalAccount>(change, update, FINAL_ACCOUNT, &id).await
}

pub async fn delete_final_account(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, ACCOUNTS, "account_id").await?;
    if settled(&status(&mut change, ACCOUNTS, &id).await?) {
        return Err(MISSING);
    }
    remove(&mut change, ACCOUNTS, &id).await?;
    Ok(silent(change, Reply::nothing()))
}

// Decisions on extension claims.

pub struct Decision {
    decision: String,
    days: i64,
    decided_on: Option<String>,
    completion: Option<String>,
}

impl Input for Decision {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            decision: fields.get("decision", choice(&DECISIONS))?.required()?,
            days: fields.get("days_granted", whole(0, i64::MAX))?.or(0)?,
            decided_on: fields.get("decision_date", dated)?.optional(),
            completion: fields.get("revised_completion_date", dated)?.optional(),
        })
    }
}

pub async fn decide_eot_claim(ctx: Ctx, user: Principal, sent: Decision, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, EXTENSIONS, "eot_id").await?;
    let row: Extension = stored(&mut change, EXTENSION, &id).await?;
    if !["submitted", "under_review"].contains(&row.status.as_str()) {
        return Err(MISSING);
    }
    // A decision never grants more time than was claimed, and a rejection grants none.
    let granted = if sent.decision == "rejected" {
        0
    } else {
        i32::try_from(sent.days.min(i64::from(row.days_claimed.max(0)))).unwrap_or(0)
    };
    let decided_on = match sent.decided_on {
        Some(day) => day,
        None => sqlx::query_scalar("SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD')")
            .fetch_one(change.db())
            .await
            .map_err(failed)?,
    };
    let mut update = Update::new(EXTENSIONS);
    put(&mut update, "status", Some(sent.decision), "");
    put(&mut update, "days_granted", Some(granted), "");
    put(&mut update, "decision_date", Some(decided_on), "");
    put(&mut update, "revised_completion_date", sent.completion, "");
    update.run(&id, change.db()).await?;
    let row: Extension = stored(&mut change, EXTENSION, &id).await?;
    let event = Event {
        name: "contracts.eot.decided",
        source_module: "contracts",
        object: format!("eot_claim:{id}"),
        data: json!({
            "eot_id": id,
            "contract_id": row.contract_id.0,
            "eot_number": row.eot_number,
            "status": row.status,
            "days_claimed": row.days_claimed,
            "days_granted": row.days_granted,
            "revised_completion_date": row.revised_completion_date,
            "actor": user.id,
        }),
    };
    let reply = Reply::json(&row)?;
    Ok(told(change, reply, event))
}

// A new security that the guarantees register has nothing to say about.

pub struct NewSecurity {
    contract: String,
    kind: String,
    reference: Option<String>,
    provider: String,
    amount: Num,
    currency: String,
    percent: Option<Num>,
    valid_from: Option<String>,
    valid_to: Option<String>,
    status: String,
    document: Option<String>,
    notes: Option<String>,
    metadata: Record,
}

impl Input for NewSecurity {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            contract: fields.get("contract_id", id)?.required()?,
            kind: fields.get("security_type", choice(&SECURITY_TYPES))?.or("other".into())?,
            reference: fields.get("reference", stripped(0, 120))?.optional(),
            provider: fields.get("provider_name", stripped(0, 255))?.or(String::new())?,
            amount: fields.get("amount", owed)?.or(Num::ZERO)?,
            currency: fields.get("currency", stripped(0, 3))?.or(String::new())?,
            percent: fields.get("percent_of_contract", percent(7, 4))?.optional(),
            valid_from: fields.get("valid_from", dated)?.optional(),
            valid_to: fields.get("valid_to", dated)?.optional(),
            status: fields.get("status", choice(&SECURITY_STATUSES))?.or("required".into())?,
            document: fields.get("document_id", id)?.optional(),
            notes: fields.get("notes", stripped(0, 100_000))?.optional(),
            metadata: new_meta(fields)?,
        })
    }
}

pub async fn create_contract_security(
    ctx: Ctx,
    user: Principal,
    new: NewSecurity,
    mut change: Change,
) -> Result<Written, Stop> {
    same_contract(&ctx, &new.contract)?;
    may_change(&ctx, &user, &mut change, &new.contract).await?;
    if REGISTERED.contains(&new.kind.as_str()) {
        return Err(Stop::Forward("a security the guarantees register writes"));
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_contracts_security (id, created_at, updated_at, contract_id, security_type, reference, \
         provider_name, amount, currency, percent_of_contract, valid_from, valid_to, status, document_id, notes, \
         metadata) SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric, $7, $8::text::numeric, $9, $10, $11, $12, \
         $13, $14::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.contract)
    .bind(&new.kind)
    .bind(&new.reference)
    .bind(&new.provider)
    .bind(new.amount.to_string())
    .bind(&new.currency)
    .bind(new.percent.map(|number| number.to_string()))
    .bind(&new.valid_from)
    .bind(&new.valid_to)
    .bind(&new.status)
    .bind(&new.document)
    .bind(&new.notes)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await?;
    let mut row: Security = stored(&mut change, SECURITY, &id).await?;
    row.metadata.0 = new.metadata;
    row.amount = amounted(new.amount)?;
    row.percent_of_contract = new.percent.map(amounted).transpose()?;
    created(change, &row)
}

// Lien waivers, kept in the metadata of their claim.

pub struct Waiver {
    kind: String,
    through: String,
    amount: String,
    signed_by: String,
    jurisdiction: String,
    url: String,
    notes: String,
}

/// `str(payload["amount"])` of an amount that is not negative.
fn written_amount(value: &Value) -> Option<String> {
    match value {
        Value::String(text) => {
            let plain = text.bytes().all(|b| b.is_ascii_digit() || b == b'.')
                && text.bytes().any(|b| b.is_ascii_digit())
                && text.matches('.').count() <= 1;
            plain.then(|| text.clone())
        }
        Value::Number(number) => match number.as_u64() {
            Some(whole) => Some(whole.to_string()),
            None => {
                // Python and Rust print a float alike as long as neither uses an exponent.
                let float = number.as_f64().filter(|float| number.is_f64() && *float >= 0.0001)?;
                Some(format!("{float:?}")).filter(|text| !text.contains('e'))
            }
        },
        _ => None,
    }
}

/// A text that has to say something.
fn said(value: &Value) -> Option<String> {
    value.as_str().filter(|text| !text.is_empty()).map(str::to_owned)
}

impl Input for Waiver {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let more =
            |name| -> Result<String, Stop> { Ok(fields.get(name, text(0, 100_000))?.optional().unwrap_or_default()) };
        Ok(Self {
            kind: fields.get("waiver_type", word(&WAIVERS))?.required()?,
            through: fields.get("through_date", said)?.required()?,
            amount: fields.get("amount", written_amount)?.required()?,
            signed_by: fields.get("signed_by", said)?.required()?,
            jurisdiction: more("jurisdiction")?,
            url: more("document_url")?,
            notes: more("notes")?,
        })
    }
}

pub async fn attach_lien_waiver(ctx: Ctx, user: Principal, new: Waiver, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, CLAIMS, "claim_id").await?;
    let claim: Claim = stored(&mut change, crate::CLAIM, &id).await?;
    if ["draft", "rejected"].contains(&claim.status.as_str()) {
        return Err(MISSING);
    }
    let attached: String = sqlx::query_scalar(
        "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')",
    )
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let waiver = json!({
        "waiver_type": new.kind,
        "through_date": new.through,
        "amount": new.amount,
        "signed_by": new.signed_by,
        "jurisdiction": new.jurisdiction,
        "document_url": new.url,
        "notes": new.notes,
        "attached_at": attached,
        "attached_by": user.id,
    });
    let mut metadata = claim.metadata.0;
    let mut waivers = match metadata.get("lien_waivers") {
        None | Some(Value::Null) => Vec::new(),
        Some(Value::Array(waivers)) => waivers.clone(),
        Some(_) => return Err(Stop::Forward("waivers that are not a list")),
    };
    // The same waiver sent again is answered with the one on file.
    for existing in &waivers {
        let mut same = true;
        for name in ["waiver_type", "through_date", "signed_by", "amount"] {
            let kept = existing.get(name).and_then(Value::as_str);
            let Some(kept) = kept else { return Err(Stop::Forward("a waiver in another shape")) };
            same &= Some(kept) == waiver[name].as_str();
        }
        if same {
            let reply = Reply::json(existing)?;
            return Ok(silent(change, reply));
        }
    }
    waivers.push(waiver.clone());
    metadata.insert("lien_waivers".into(), Value::Array(waivers));
    let mut update = Update::new(CLAIMS);
    put(&mut update, "metadata", Some(json::dumps(&Value::Object(metadata))), "::text::json");
    update.run(&id, change.db()).await?;
    let event = Event {
        name: "contracts.lien_waiver.attached",
        source_module: "contracts",
        object: format!("progress_claim:{id}"),
        data: json!({
            "claim_id": id,
            "contract_id": claim.contract_id.0,
            "waiver_type": waiver["waiver_type"],
            "amount": waiver["amount"],
            "through_date": waiver["through_date"],
            "actor": user.id,
        }),
    };
    let reply = Reply::json(&waiver)?;
    Ok(told(change, reply, event))
}

/// Claim metadata that certification writes and a patch leaves as it was.
const CERTIFIED: [&str; 7] = [
    "outside_sov_retention_version",
    "certified_at",
    "certified_by",
    "certified_amount",
    "certified_basis",
    "certified_reduction_reason",
    "line_sources",
];
const CLAIM_STATUSES: [&str; 6] = ["draft", "submitted", "approved", "certified", "paid", "rejected"];

pub struct ClaimChange {
    number: Option<Option<String>>,
    start: Option<Option<String>>,
    end: Option<Option<String>>,
    claimed_on: Option<Option<String>>,
    status: Option<Option<String>>,
    currency: Option<Option<String>>,
    milestone: Option<Option<String>>,
    metadata: Option<Option<Record>>,
}

impl Input for ClaimChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            number: fields.get("claim_number", stripped(0, 40))?.sent(),
            start: fields.get("period_start", dated)?.sent(),
            end: fields.get("period_end", dated)?.sent(),
            claimed_on: fields.get("claim_date", dated)?.sent(),
            status: fields.get("status", choice(&CLAIM_STATUSES))?.sent(),
            currency: fields.get("currency", stripped(0, 3))?.sent(),
            milestone: fields.get("milestone_id", id)?.sent(),
            metadata: fields.get("metadata", meta)?.sent(),
        })
    }
}

/// The stored metadata with the sent keys on top, save those a patch may not change.
fn claim_metadata(stored: &Record, sent: Record) -> Record {
    let mut merged = stored.clone();
    merged.extend(sent);
    for key in CERTIFIED {
        // Python takes the key out and puts it back at the end.
        merged.shift_remove(key);
        if let Some(value) = stored.get(key) {
            merged.insert(key.into(), value.clone());
        }
    }
    if let Some(prior) = stored.get("prior_claim_ids") {
        merged.insert("prior_claim_ids".into(), prior.clone());
    }
    merged
}

pub async fn update_progress_claim(
    ctx: Ctx,
    user: Principal,
    sent: ClaimChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, CLAIMS, "claim_id").await?;
    let claim: Claim = stored(&mut change, crate::CLAIM, &id).await?;
    if sent.status.as_ref().is_some_and(|status| status.as_ref() != Some(&claim.status)) {
        return Err(MISSING);
    }
    if claim.status != "draft" {
        let differs = |sent: &Option<Option<String>>, held: Option<&str>| {
            sent.as_ref().is_some_and(|sent| sent.as_deref().unwrap_or("") != held.unwrap_or(""))
        };
        if differs(&sent.start, claim.period_start.as_deref())
            || differs(&sent.end, claim.period_end.as_deref())
            || differs(&sent.number, Some(&claim.claim_number))
            || differs(&sent.currency, Some(&claim.currency))
            || differs(&sent.milestone, claim.milestone_id.as_ref().map(|id| id.0.as_str()))
        {
            return Err(MISSING);
        }
    }
    let number = sent.number.map(|number| number.ok_or(Stop::Forward("a claim number of null"))).transpose()?;
    if let Some(number) = number.as_ref().filter(|number| !number.is_empty())
        && number != py_strip(&claim.claim_number)
    {
        let others: Vec<String> = sqlx::query_scalar(
            "SELECT claim_number FROM oe_contracts_progress_claim WHERE contract_id = $1 AND id <> $2",
        )
        .bind(&claim.contract_id.0)
        .bind(&id)
        .fetch_all(change.db())
        .await?;
        // Python folds the case of both, which `to_lowercase` only matches in ASCII.
        let wanted = number.to_lowercase();
        let taken = |other: &String| !other.is_ascii() || py_strip(other).to_lowercase() == wanted;
        if !number.is_ascii() || others.iter().any(taken) {
            return Err(MISSING);
        }
    }
    let mut update = Update::new(CLAIMS);
    put(&mut update, "claim_number", number, "");
    for (column, dates, value) in [
        ("period_start", "period_from", sent.start),
        ("period_end", "period_to", sent.end),
        ("claim_date", "application_date", sent.claimed_on),
    ] {
        if let Some(value) = value {
            update.put(dates, value.as_deref().and_then(day).map(str::to_owned), "::text::date");
            update.put(column, value, "");
        }
    }
    if let Some(currency) = sent.currency {
        update.put("currency", currency.ok_or(Stop::Forward("a currency of null"))?, "");
    }
    put(&mut update, "milestone_id", sent.milestone, "");
    if let Some(patch) = sent.metadata {
        let patch = patch.ok_or(Stop::Forward("a metadata of null"))?;
        let merged = claim_metadata(&claim.metadata.0, patch);
        update.put("metadata", json::dumps(&Value::Object(merged)), "::text::json");
    }
    if !update.changes() {
        let reply = Reply::json(&claim)?;
        return Ok(silent(change, reply));
    }
    changed::<Claim>(change, update, crate::CLAIM, &id).await
}
