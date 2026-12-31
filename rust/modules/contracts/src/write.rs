//! The records that hang on a contract: written, changed and removed. Python keeps no history of
//! these changes and publishes no event.
//!
//! Every refusal is left to Python, which words it in the user's language.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Money, Principal, Reply, Rule, Stop, Update, Written,
    body::{amount, decimal, id, list, record, stripped, text, whole},
    json, new_id,
    num::Num,
    projects,
    stored::{Id, Record, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, Postgres, QueryBuilder, postgres::PgRow};

use crate::records::{
    DAMAGES, DOCUMENT, Damages, Document, EXTENSION, Extension, FEE, Fee, GAINSHARE, Gainshare, SECURITY, Security,
};

const FEES: &str = "oe_contracts_fee_structure";
const GAINSHARES: &str = "oe_contracts_gainshare_configuration";
const CLAUSES: &str = "oe_contracts_ld_clause";
const DOCUMENTS: &str = "oe_contracts_document";
const SECURITIES: &str = "oe_contracts_security";
const EXTENSIONS: &str = "oe_contracts_eot_claim";
const MILESTONES: &str = "oe_contracts_milestone";

pub(crate) const MISSING: Stop = Stop::Forward("Python translates this refusal");

const FEE_TYPES: [&str; 3] = ["percent_of_cost", "fixed", "sliding_scale"];
const OVERRUNS: [&str; 3] = ["contractor", "shared", "owner"];
const ENFORCEMENT: [&str; 2] = ["active", "waived"];
pub(crate) const SECURITY_TYPES: [&str; 10] = [
    "performance_bond",
    "payment_bond",
    "advance_payment_bond",
    "retention_bond",
    "parent_company_guarantee",
    "bank_guarantee",
    "insurance_pl",
    "insurance_car",
    "insurance_pi",
    "other",
];
pub(crate) const SECURITY_STATUSES: [&str; 6] = ["required", "received", "active", "expired", "released", "claimed"];
const DOC_ROLES: [&str; 15] = [
    "executed_agreement",
    "drawing",
    "specification",
    "bond",
    "insurance",
    "correspondence",
    "variation",
    "certificate_substantial_completion",
    "acceptance_protocol",
    "affidavit_payment_of_debts",
    "affidavit_release_of_liens",
    "consent_of_surety",
    "final_lien_waiver",
    "final_invoice",
    "other",
];

pub(crate) fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python logs no activity for these records");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

// What the fields of a body may hold. Each returns nothing when Python may refuse or read otherwise.

/// `Decimal18_4` between the two money limits.
pub(crate) fn money(value: &Value) -> Option<Num> {
    decimal(18, 4)(value)
}

/// A percentage from 0 to 100 as it was sent, then rounded to the column.
pub(crate) fn percent(digits: u32, places: u32) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        let sent = amount(value)?;
        let within = !sent.is_negative() && sent.compare(Num::HUNDRED).is_ok_and(std::cmp::Ordering::is_le);
        if within { decimal(digits, places)(value) } else { None }
    }
}

/// `str` with a pattern of words, in a schema that strips nothing.
pub(crate) fn word(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| value.as_str().filter(|text| allowed.contains(text)).map(str::to_owned)
}

/// The same in a schema with `str_strip_whitespace`.
pub(crate) fn choice(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| stripped(0, 64)(value).filter(|text| allowed.contains(&text.as_str()))
}

/// A text with the pattern of a day, which need not be a day of the calendar.
pub(crate) fn dated(value: &Value) -> Option<String> {
    let text = stripped(10, 10)(value)?;
    let shaped = text.bytes().enumerate().all(|(at, byte)| match at {
        4 | 7 => byte == b'-',
        _ => byte.is_ascii_digit(),
    });
    shaped.then_some(text)
}

/// `dict[str, Any]` of a schema with `str_strip_whitespace`, which strips the keys too.
pub(crate) fn meta(value: &Value) -> Option<Record> {
    record(value).filter(|fields| fields.keys().all(|key| key.trim() == key))
}

/// A `metadata` that is stored as sent: missing is empty, `null` is for Python.
pub(crate) fn new_meta(fields: &Fields) -> Result<Record, Stop> {
    fields.get("metadata", meta)?.or(Record::new())
}

/// A `metadata` of a change. Python answers a `null` in its own way.
fn sent_meta(fields: &Fields) -> Result<Option<Record>, Stop> {
    match fields.get("metadata", meta)?.sent() {
        Some(None) => Err(Stop::Forward("a metadata of null")),
        sent => Ok(sent.flatten()),
    }
}

fn days(value: &Value) -> Option<i32> {
    whole(0, i64::from(i32::MAX))(value).and_then(|days| i32::try_from(days).ok())
}

pub(crate) fn amounted(number: Num) -> Result<Money, Stop> {
    number.to_string().parse().map(Money).map_err(|_| Stop::Forward("an amount with more digits than are kept here"))
}

// The rows.

/// The entries of a list of records, which is what the list was made of.
fn records(list: Value) -> Vec<Record> {
    let Value::Array(items) = list else { return Vec::new() };
    items.into_iter().filter_map(|item| if let Value::Object(fields) = item { Some(fields) } else { None }).collect()
}

/// The project of the contract has to be open to the user.
pub(crate) async fn may_change(ctx: &Ctx, user: &Principal, change: &mut Change, contract: &str) -> Result<(), Stop> {
    let project: Option<Id> = sqlx::query_scalar("SELECT project_id FROM oe_contracts_contract WHERE id = $1")
        .bind(contract)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    projects::check(&ctx.pool, &project.ok_or(MISSING)?.0, user, Rule::Shared).await
}

/// The record in the path, locked until the change is done, if the user may open its project.
pub(crate) async fn locked(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    table: &'static str,
    param: &'static str,
) -> Result<String, Stop> {
    let id = ctx.id(param)?.to_owned();
    let mut query = QueryBuilder::<Postgres>::new("SELECT contract_id FROM ");
    query.push(table).push(" WHERE id = ").push_bind(&id).push(" FOR UPDATE");
    let contract: Option<Id> = query.build_query_scalar().fetch_optional(change.db()).await.map_err(failed)?;
    may_change(ctx, user, change, &contract.ok_or(MISSING)?.0).await?;
    Ok(id)
}

/// One record by the query its read route uses.
pub(crate) async fn stored<T>(change: &mut Change, sql: &'static str, id: &str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    sqlx::query_as(sql).bind(id).fetch_one(change.db()).await.map_err(failed)
}

pub(crate) async fn remove(change: &mut Change, table: &'static str, id: &str) -> Result<(), Stop> {
    let mut query = QueryBuilder::<Postgres>::new("DELETE FROM ");
    query.push(table).push(" WHERE id = ").push_bind(id);
    query.build().execute(change.db()).await?;
    Ok(())
}

pub(crate) fn created<T: Serialize>(change: Change, row: &T) -> Result<Written, Stop> {
    let reply = Reply::json(row)?.created();
    Ok(done(change, reply))
}

/// Run the update and answer with the row as it is stored now.
pub(crate) async fn changed<T>(mut change: Change, update: Update, sql: &'static str, id: &str) -> Result<Written, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Serialize + Send + Unpin,
{
    update.run(id, change.db()).await?;
    let row: T = stored(&mut change, sql, id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

/// Set a column when a value was sent. Python's bulk update writes it even when it is the same.
pub(crate) fn put<'t, T>(update: &mut Update, column: &'static str, value: Option<T>, cast: &'static str)
where
    T: sqlx::Encode<'t, Postgres> + sqlx::Type<Postgres>,
{
    if let Some(value) = value {
        update.put(column, value, cast);
    }
}

pub(crate) fn put_number(update: &mut Update, column: &'static str, value: Option<Num>) {
    put(update, column, value.map(|number| number.to_string()), "::text::numeric");
}

/// The stored metadata with the sent keys on top.
fn put_meta(update: &mut Update, stored: Record, sent: Option<Record>) {
    if let Some(sent) = sent {
        let mut merged = stored;
        merged.extend(sent);
        put(update, "metadata", Some(json::dumps(&Value::Object(merged))), "::text::json");
    }
}

/// Delete one record that nothing else has to be told about.
async fn delete(
    ctx: Ctx,
    user: Principal,
    mut change: Change,
    table: &'static str,
    param: &'static str,
) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, table, param).await?;
    remove(&mut change, table, &id).await?;
    Ok(done(change, Reply::nothing()))
}

// Fee structures.

pub struct NewFee {
    contract: String,
    kind: String,
    percent: Num,
    fixed: Option<Num>,
    scale: Vec<Record>,
    max: Option<Num>,
}

impl Input for NewFee {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            contract: fields.get("contract_id", id)?.required()?,
            kind: fields.get("fee_type", word(&FEE_TYPES))?.or("percent_of_cost".into())?,
            percent: fields.get("fee_percent", percent(8, 4))?.or(Num::ZERO)?,
            fixed: fields.get("fee_fixed_amount", money)?.optional(),
            scale: fields.get("sliding_scale", list(0, 1000, record))?.or(Vec::new())?,
            max: fields.get("max_fee", money)?.optional(),
        })
    }
}

pub async fn create_fee_structure(ctx: Ctx, user: Principal, new: NewFee, mut change: Change) -> Result<Written, Stop> {
    may_change(&ctx, &user, &mut change, &new.contract).await?;
    let id = new_id();
    let scale = Value::Array(new.scale.into_iter().map(Value::Object).collect());
    sqlx::query(
        "INSERT INTO oe_contracts_fee_structure (id, created_at, updated_at, contract_id, fee_type, fee_percent, \
         fee_fixed_amount, sliding_scale, max_fee) \
         SELECT $1, t, t, $2, $3, $4::text::numeric, $5::text::numeric, $6::text::json, $7::text::numeric \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.contract)
    .bind(&new.kind)
    .bind(new.percent.to_string())
    .bind(new.fixed.map(|number| number.to_string()))
    .bind(json::dumps(&scale))
    .bind(new.max.map(|number| number.to_string()))
    .execute(change.db())
    .await?;
    // The answer shows what was sent: numbers with their digits, keys in the order they came in.
    let mut row: Fee = stored(&mut change, FEE, &id).await?;
    row.sliding_scale.0 = records(scale);
    row.fee_percent = amounted(new.percent)?;
    row.fee_fixed_amount = new.fixed.map(amounted).transpose()?;
    row.max_fee = new.max.map(amounted).transpose()?;
    created(change, &row)
}

pub struct FeeChange {
    kind: Option<String>,
    percent: Option<Num>,
    fixed: Option<Num>,
    scale: Option<Vec<Record>>,
    max: Option<Num>,
}

impl Input for FeeChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            kind: fields.get("fee_type", word(&FEE_TYPES))?.optional(),
            percent: fields.get("fee_percent", percent(8, 4))?.optional(),
            fixed: fields.get("fee_fixed_amount", money)?.optional(),
            scale: fields.get("sliding_scale", list(0, 1000, record))?.optional(),
            max: fields.get("max_fee", money)?.optional(),
        })
    }
}

pub async fn update_fee_structure(
    ctx: Ctx,
    user: Principal,
    sent: FeeChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, FEES, "fee_id").await?;
    let mut update = Update::new(FEES);
    put(&mut update, "fee_type", sent.kind, "");
    put_number(&mut update, "fee_percent", sent.percent);
    put_number(&mut update, "fee_fixed_amount", sent.fixed);
    let scale = sent.scale.map(|scale| json::dumps(&Value::Array(scale.into_iter().map(Value::Object).collect())));
    put(&mut update, "sliding_scale", scale, "::text::json");
    put_number(&mut update, "max_fee", sent.max);
    changed::<Fee>(change, update, FEE, &id).await
}

pub async fn delete_fee_structure(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    delete(ctx, user, change, FEES, "fee_id").await
}

// Gainshare configurations.

pub struct NewGainshare {
    contract: String,
    target: Num,
    cap: Num,
    owner: Num,
    contractor: Num,
    overrun: String,
}

impl Input for NewGainshare {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let half = Num::new(50, 0);
        Ok(Self {
            contract: fields.get("contract_id", id)?.required()?,
            target: fields.get("target_cost", money)?.or(Num::ZERO)?,
            cap: fields.get("gmp_cap", money)?.or(Num::ZERO)?,
            owner: fields.get("savings_split_owner_pct", percent(5, 2))?.or(half)?,
            contractor: fields.get("savings_split_contractor_pct", percent(5, 2))?.or(half)?,
            overrun: fields.get("overrun_responsibility", word(&OVERRUNS))?.or("contractor".into())?,
        })
    }
}

pub async fn create_gainshare_config(
    ctx: Ctx,
    user: Principal,
    new: NewGainshare,
    mut change: Change,
) -> Result<Written, Stop> {
    may_change(&ctx, &user, &mut change, &new.contract).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_contracts_gainshare_configuration (id, created_at, updated_at, contract_id, target_cost, \
         gmp_cap, savings_split_owner_pct, savings_split_contractor_pct, overrun_responsibility) \
         SELECT $1, t, t, $2, $3::text::numeric, $4::text::numeric, $5::text::numeric, $6::text::numeric, $7 \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.contract)
    .bind(new.target.to_string())
    .bind(new.cap.to_string())
    .bind(new.owner.to_string())
    .bind(new.contractor.to_string())
    .bind(&new.overrun)
    .execute(change.db())
    .await?;
    let mut row: Gainshare = stored(&mut change, GAINSHARE, &id).await?;
    row.target_cost = amounted(new.target)?;
    row.gmp_cap = amounted(new.cap)?;
    row.savings_split_owner_pct = amounted(new.owner)?;
    row.savings_split_contractor_pct = amounted(new.contractor)?;
    created(change, &row)
}

pub struct GainshareChange {
    target: Option<Num>,
    cap: Option<Num>,
    owner: Option<Num>,
    contractor: Option<Num>,
    overrun: Option<String>,
}

impl Input for GainshareChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            target: fields.get("target_cost", money)?.optional(),
            cap: fields.get("gmp_cap", money)?.optional(),
            owner: fields.get("savings_split_owner_pct", percent(5, 2))?.optional(),
            contractor: fields.get("savings_split_contractor_pct", percent(5, 2))?.optional(),
            overrun: fields.get("overrun_responsibility", word(&OVERRUNS))?.optional(),
        })
    }
}

pub async fn update_gainshare_config(
    ctx: Ctx,
    user: Principal,
    sent: GainshareChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, GAINSHARES, "config_id").await?;
    let mut update = Update::new(GAINSHARES);
    put_number(&mut update, "target_cost", sent.target);
    put_number(&mut update, "gmp_cap", sent.cap);
    put_number(&mut update, "savings_split_owner_pct", sent.owner);
    put_number(&mut update, "savings_split_contractor_pct", sent.contractor);
    put(&mut update, "overrun_responsibility", sent.overrun, "");
    changed::<Gainshare>(change, update, GAINSHARE, &id).await
}

pub async fn delete_gainshare_config(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    delete(ctx, user, change, GAINSHARES, "config_id").await
}

// Liquidated damages clauses.

pub struct NewClause {
    contract: String,
    per_day: Num,
    currency: String,
    max: Option<Num>,
    milestone: Option<String>,
    enforcement: String,
}

impl Input for NewClause {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            contract: fields.get("contract_id", id)?.required()?,
            per_day: fields.get("per_day_amount", money)?.or(Num::ZERO)?,
            currency: fields.get("currency", text(0, 3))?.or(String::new())?,
            max: fields.get("max_amount", money)?.optional(),
            milestone: fields.get("milestone_id", id)?.optional(),
            enforcement: fields.get("enforcement_status", word(&ENFORCEMENT))?.or("active".into())?,
        })
    }
}

pub async fn create_ld_clause(ctx: Ctx, user: Principal, new: NewClause, mut change: Change) -> Result<Written, Stop> {
    may_change(&ctx, &user, &mut change, &new.contract).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_contracts_ld_clause (id, created_at, updated_at, contract_id, per_day_amount, currency, \
         max_amount, milestone_id, enforcement_status) \
         SELECT $1, t, t, $2, $3::text::numeric, $4, $5::text::numeric, $6, $7 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.contract)
    .bind(new.per_day.to_string())
    .bind(&new.currency)
    .bind(new.max.map(|number| number.to_string()))
    .bind(&new.milestone)
    .bind(&new.enforcement)
    .execute(change.db())
    .await?;
    let mut row: Damages = stored(&mut change, DAMAGES, &id).await?;
    row.per_day_amount = amounted(new.per_day)?;
    row.max_amount = new.max.map(amounted).transpose()?;
    created(change, &row)
}

pub struct ClauseChange {
    per_day: Option<Num>,
    currency: Option<String>,
    max: Option<Num>,
    milestone: Option<String>,
    enforcement: Option<String>,
}

impl Input for ClauseChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            per_day: fields.get("per_day_amount", money)?.optional(),
            currency: fields.get("currency", text(0, 3))?.optional(),
            max: fields.get("max_amount", money)?.optional(),
            milestone: fields.get("milestone_id", id)?.optional(),
            enforcement: fields.get("enforcement_status", word(&ENFORCEMENT))?.optional(),
        })
    }
}

pub async fn update_ld_clause(
    ctx: Ctx,
    user: Principal,
    sent: ClauseChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, CLAUSES, "ld_id").await?;
    let mut update = Update::new(CLAUSES);
    put_number(&mut update, "per_day_amount", sent.per_day);
    put(&mut update, "currency", sent.currency, "");
    put_number(&mut update, "max_amount", sent.max);
    put(&mut update, "milestone_id", sent.milestone, "");
    put(&mut update, "enforcement_status", sent.enforcement, "");
    changed::<Damages>(change, update, DAMAGES, &id).await
}

pub async fn delete_ld_clause(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    delete(ctx, user, change, CLAUSES, "ld_id").await
}

// Documents of a contract.

/// The contract of the path and of the body have to be one.
pub(crate) fn same_contract(ctx: &Ctx, sent: &str) -> Result<(), Stop> {
    if ctx.id("contract_id")? == sent { Ok(()) } else { Err(MISSING) }
}

pub struct NewDocument {
    contract: String,
    document: Option<String>,
    role: String,
    title: String,
    version: String,
    metadata: Record,
}

impl Input for NewDocument {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            contract: fields.get("contract_id", id)?.required()?,
            document: fields.get("document_id", id)?.optional(),
            role: fields.get("doc_role", choice(&DOC_ROLES))?.or("other".into())?,
            title: fields.get("title", stripped(0, 500))?.or(String::new())?,
            version: fields.get("version", stripped(0, 40))?.or(String::new())?,
            metadata: new_meta(fields)?,
        })
    }
}

pub async fn create_contract_document(
    ctx: Ctx,
    user: Principal,
    new: NewDocument,
    mut change: Change,
) -> Result<Written, Stop> {
    same_contract(&ctx, &new.contract)?;
    may_change(&ctx, &user, &mut change, &new.contract).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_contracts_document (id, created_at, updated_at, contract_id, document_id, doc_role, title, \
         version, metadata) SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.contract)
    .bind(&new.document)
    .bind(&new.role)
    .bind(&new.title)
    .bind(&new.version)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await?;
    let mut row: Document = stored(&mut change, DOCUMENT, &id).await?;
    // The stored order of the keys is the database's; the answer keeps the sent one.
    row.metadata.0 = new.metadata;
    created(change, &row)
}

pub struct DocumentChange {
    document: Option<String>,
    role: Option<String>,
    title: Option<String>,
    version: Option<String>,
    metadata: Option<Record>,
}

impl Input for DocumentChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            document: fields.get("document_id", id)?.optional(),
            role: fields.get("doc_role", choice(&DOC_ROLES))?.optional(),
            title: fields.get("title", stripped(0, 500))?.optional(),
            version: fields.get("version", stripped(0, 40))?.optional(),
            metadata: sent_meta(fields)?,
        })
    }
}

pub async fn update_contract_document(
    ctx: Ctx,
    user: Principal,
    sent: DocumentChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, DOCUMENTS, "document_id").await?;
    let row: Document = stored(&mut change, DOCUMENT, &id).await?;
    let mut update = Update::new(DOCUMENTS);
    put(&mut update, "document_id", sent.document, "");
    put(&mut update, "doc_role", sent.role, "");
    put(&mut update, "title", sent.title, "");
    put(&mut update, "version", sent.version, "");
    put_meta(&mut update, row.metadata.0, sent.metadata);
    changed::<Document>(change, update, DOCUMENT, &id).await
}

pub async fn delete_contract_document(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    delete(ctx, user, change, DOCUMENTS, "document_id").await
}

// Milestones.

pub async fn delete_contract_milestone(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    delete(ctx, user, change, MILESTONES, "milestone_id").await
}

// A contract. Only a draft nothing was billed on may go; the database takes what hangs on it.

pub async fn delete_contract(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("contract_id")?.to_owned();
    let status: Option<String> =
        sqlx::query_scalar("SELECT status FROM oe_contracts_contract WHERE id = $1 FOR UPDATE")
            .bind(&id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let status = status.ok_or(MISSING)?;
    may_change(&ctx, &user, &mut change, &id).await?;
    let billed: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_contracts_progress_claim_line l \
          JOIN oe_contracts_contract_line s ON s.id = l.contract_line_id WHERE s.contract_id = $1) \
          OR EXISTS (SELECT 1 FROM oe_contracts_progress_claim WHERE contract_id = $1 AND status <> 'draft')",
    )
    .bind(&id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    if status != "draft" || billed {
        return Err(MISSING);
    }
    remove(&mut change, "oe_contracts_contract", &id).await?;
    Ok(done(change, Reply::nothing()))
}

// Lines of the schedule of values. A line may go while its contract is a draft and no claim bills it.

pub async fn delete_contract_line(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, "oe_contracts_contract_line", "line_id").await?;
    let free: bool = sqlx::query_scalar(
        "SELECT c.status = 'draft' \
         AND NOT EXISTS (SELECT 1 FROM oe_contracts_progress_claim_line b WHERE b.contract_line_id = l.id) \
         FROM oe_contracts_contract_line l JOIN oe_contracts_contract c ON c.id = l.contract_id WHERE l.id = $1",
    )
    .bind(&id)
    .fetch_one(change.db())
    .await?;
    if !free {
        return Err(MISSING);
    }
    remove(&mut change, "oe_contracts_contract_line", &id).await?;
    Ok(done(change, Reply::nothing()))
}

// Securities. A row the guarantees register writes is left to Python where the register has a say.

pub struct SecurityChange {
    kind: Option<Option<String>>,
    reference: Option<Option<String>>,
    provider: Option<Option<String>>,
    amount: Option<Option<Num>>,
    currency: Option<Option<String>>,
    percent: Option<Option<Num>>,
    valid_from: Option<Option<String>>,
    valid_to: Option<Option<String>>,
    status: Option<Option<String>>,
    document: Option<String>,
    notes: Option<String>,
    metadata: Option<Record>,
}

/// An amount that may not be negative.
pub(crate) fn owed(value: &Value) -> Option<Num> {
    amount(value).filter(|number| !number.is_negative()).and_then(|_| money(value))
}

impl Input for SecurityChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            kind: fields.get("security_type", choice(&SECURITY_TYPES))?.sent(),
            reference: fields.get("reference", stripped(0, 120))?.sent(),
            provider: fields.get("provider_name", stripped(0, 255))?.sent(),
            amount: fields.get("amount", owed)?.sent(),
            currency: fields.get("currency", stripped(0, 3))?.sent(),
            percent: fields.get("percent_of_contract", percent(7, 4))?.sent(),
            valid_from: fields.get("valid_from", dated)?.sent(),
            valid_to: fields.get("valid_to", dated)?.sent(),
            status: fields.get("status", choice(&SECURITY_STATUSES))?.sent(),
            document: fields.get("document_id", id)?.optional(),
            notes: fields.get("notes", stripped(0, 100_000))?.optional(),
            metadata: sent_meta(fields)?,
        })
    }
}

impl SecurityChange {
    /// Whether a field the guarantees register writes was sent, if only as `null`.
    const fn touches_the_register(&self) -> bool {
        self.kind.is_some()
            || self.reference.is_some()
            || self.provider.is_some()
            || self.amount.is_some()
            || self.currency.is_some()
            || self.percent.is_some()
            || self.valid_from.is_some()
            || self.valid_to.is_some()
            || self.status.is_some()
    }
}

pub async fn update_contract_security(
    ctx: Ctx,
    user: Principal,
    sent: SecurityChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, SECURITIES, "security_id").await?;
    let row: Security = stored(&mut change, SECURITY, &id).await?;
    if row.guarantee_id.is_some() && sent.touches_the_register() {
        return Err(MISSING);
    }
    let mut update = Update::new(SECURITIES);
    put(&mut update, "security_type", sent.kind.flatten(), "");
    put(&mut update, "reference", sent.reference.flatten(), "");
    put(&mut update, "provider_name", sent.provider.flatten(), "");
    put_number(&mut update, "amount", sent.amount.flatten());
    put(&mut update, "currency", sent.currency.flatten(), "");
    put_number(&mut update, "percent_of_contract", sent.percent.flatten());
    put(&mut update, "valid_from", sent.valid_from.flatten(), "");
    put(&mut update, "valid_to", sent.valid_to.flatten(), "");
    put(&mut update, "status", sent.status.flatten(), "");
    put(&mut update, "document_id", sent.document, "");
    put(&mut update, "notes", sent.notes, "");
    put_meta(&mut update, row.metadata.0, sent.metadata);
    changed::<Security>(change, update, SECURITY, &id).await
}

pub async fn delete_contract_security(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, SECURITIES, "security_id").await?;
    let row: Security = stored(&mut change, SECURITY, &id).await?;
    if row.guarantee_id.is_some() {
        return Err(MISSING);
    }
    remove(&mut change, SECURITIES, &id).await?;
    Ok(done(change, Reply::nothing()))
}

// Extension-of-time claims.

pub struct NewExtension {
    contract: String,
    number: String,
    cause: String,
    description: String,
    days: i32,
    claimed_on: Option<String>,
    delay: Option<String>,
    metadata: Record,
}

impl Input for NewExtension {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            contract: fields.get("contract_id", id)?.required()?,
            number: fields.get("eot_number", stripped(0, 40))?.optional().unwrap_or_default(),
            cause: fields.get("cause_category", stripped(0, 80))?.or("other".into())?,
            description: fields.get("description", stripped(0, 4000))?.or(String::new())?,
            days: fields.get("days_claimed", days)?.or(0)?,
            claimed_on: fields.get("claim_date", dated)?.optional(),
            delay: fields.get("linked_delay_event_id", id)?.optional(),
            metadata: new_meta(fields)?,
        })
    }
}

/// `next_sequence_code(prefix, numbers, width=4, floor=len(numbers))`
pub(crate) fn next_number(prefix: &str, numbers: &[String]) -> Result<String, Stop> {
    let mut highest = u64::try_from(numbers.len()).map_err(|_| Stop::Forward("a very large claim number"))?;
    for code in numbers {
        // Python's `$` also matches before a last line break.
        let code = code.strip_suffix('\n').unwrap_or(code);
        let Some(digits) = code.strip_prefix(prefix) else { continue };
        if !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit()) {
            let number: u64 = digits.parse().map_err(|_| Stop::Forward("a very large claim number"))?;
            highest = highest.max(number);
        }
    }
    let next = highest.checked_add(1).ok_or(Stop::Forward("a very large claim number"))?;
    Ok(format!("{prefix}{next:04}"))
}

pub async fn create_eot_claim(
    ctx: Ctx,
    user: Principal,
    new: NewExtension,
    mut change: Change,
) -> Result<Written, Stop> {
    same_contract(&ctx, &new.contract)?;
    may_change(&ctx, &user, &mut change, &new.contract).await?;
    let number = if new.number.is_empty() {
        let numbers: Vec<String> =
            sqlx::query_scalar("SELECT eot_number FROM oe_contracts_eot_claim WHERE contract_id = $1")
                .bind(&new.contract)
                .fetch_all(change.db())
                .await?;
        next_number("EOT-", &numbers)?
    } else {
        new.number
    };
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_contracts_eot_claim (id, created_at, updated_at, contract_id, eot_number, cause_category, \
         description, days_claimed, days_granted, claim_date, status, linked_delay_event_id, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, 0, $7, 'draft', $8, $9::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.contract)
    .bind(&number)
    .bind(&new.cause)
    .bind(&new.description)
    .bind(new.days)
    .bind(&new.claimed_on)
    .bind(&new.delay)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await?;
    let mut row: Extension = stored(&mut change, EXTENSION, &id).await?;
    row.metadata.0 = new.metadata;
    created(change, &row)
}

pub struct ExtensionChange {
    number: Option<String>,
    cause: Option<String>,
    description: Option<String>,
    days: Option<i32>,
    claimed_on: Option<String>,
    delay: Option<String>,
    metadata: Option<Record>,
}

impl Input for ExtensionChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            number: fields.get("eot_number", stripped(0, 40))?.optional(),
            cause: fields.get("cause_category", stripped(0, 80))?.optional(),
            description: fields.get("description", stripped(0, 4000))?.optional(),
            days: fields.get("days_claimed", days)?.optional(),
            claimed_on: fields.get("claim_date", dated)?.optional(),
            delay: fields.get("linked_delay_event_id", id)?.optional(),
            metadata: sent_meta(fields)?,
        })
    }
}

pub async fn update_eot_claim(
    ctx: Ctx,
    user: Principal,
    sent: ExtensionChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, EXTENSIONS, "eot_id").await?;
    let row: Extension = stored(&mut change, EXTENSION, &id).await?;
    if ["granted", "partially_granted", "rejected", "withdrawn"].contains(&row.status.as_str()) {
        return Err(MISSING);
    }
    let mut update = Update::new(EXTENSIONS);
    put(&mut update, "eot_number", sent.number, "");
    put(&mut update, "cause_category", sent.cause, "");
    put(&mut update, "description", sent.description, "");
    put(&mut update, "days_claimed", sent.days, "");
    put(&mut update, "claim_date", sent.claimed_on, "");
    put(&mut update, "linked_delay_event_id", sent.delay, "");
    put_meta(&mut update, row.metadata.0, sent.metadata);
    changed::<Extension>(change, update, EXTENSION, &id).await
}

pub async fn delete_eot_claim(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, EXTENSIONS, "eot_id").await?;
    let row: Extension = stored(&mut change, EXTENSION, &id).await?;
    if row.status != "draft" {
        return Err(MISSING);
    }
    remove(&mut change, EXTENSIONS, &id).await?;
    Ok(done(change, Reply::nothing()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_next_claim_number() {
        let next =
            |numbers: &[&str]| next_number("EOT-", &numbers.iter().map(|n| (*n).to_owned()).collect::<Vec<_>>()).ok();
        assert_eq!(next(&[]).as_deref(), Some("EOT-0001"));
        assert_eq!(next(&["EOT-7", "EOT-x", "A-9"]).as_deref(), Some("EOT-0008"));
        assert_eq!(next(&["a", "b"]).as_deref(), Some("EOT-0003"));
    }
}
