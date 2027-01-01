//! A guarantee is registered, changed, moved along its life and drawn down by recoveries of the
//! advance, as in `service.py`. The record is kept as the answer spells it: Python answers with the
//! values it holds, so an amount it has just rounded is written to the minor unit of its currency.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Refusal, Reply, Stop, Written,
    body::{amount, day, decimal, flag, id, one_of, record, stripped, text, whole},
    json, new_id,
    num::Num,
    registry::Currencies,
    stored::failed,
};
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::{DIRECTIONS, Guarantee, ROWS, STATUSES, TYPES};

type Record = Map<String, Value>;

const DUPLICATE: &str = "Reference already exists";
const BEFORE_ISSUE: &str = "Expiry date is before the issue date";
const NOT_RECEIVED: &str = "A bond from a subcontractor has direction 'received'";
const ODD: Stop = Stop::Forward("a guarantee Rust cannot read");

/// How a column of the register is read, sent and compared.
#[derive(Clone, Copy, PartialEq)]
enum Kind {
    /// `str` up to so many characters that may not be null.
    Text(usize),
    /// `str | None`
    Maybe(usize),
    /// `Decimal18_4`, `ge=0`
    Money,
    /// `Decimal7_4`, from 0 to 100.
    Share,
    Day,
    Flag,
    Whole(i64, i64),
    Id,
}

/// The fields of `GuaranteeBase` that have a column, in the order of the schema.
const FIELDS: [(&str, Kind); 28] = [
    ("issuer_bank", Kind::Text(255)),
    ("bank_reference", Kind::Maybe(120)),
    ("beneficiary", Kind::Text(255)),
    ("applicant", Kind::Text(255)),
    ("amount", Kind::Money),
    ("currency", Kind::Text(3)),
    ("percent_of_contract", Kind::Share),
    ("contract_value", Kind::Money),
    ("issue_date", Kind::Day),
    ("expiry_date", Kind::Day),
    ("auto_extend", Kind::Flag),
    ("extension_months", Kind::Whole(1, 120)),
    ("claim_period_days", Kind::Whole(0, 3650)),
    ("defects_period_months", Kind::Whole(0, 240)),
    ("advance_amount", Kind::Money),
    ("advance_recovery_pct", Kind::Share),
    ("replaces_cash_retention", Kind::Flag),
    ("commission_rate_pct", Kind::Share),
    ("form_code", Kind::Maybe(60)),
    ("contract_id", Kind::Id),
    ("subcontractor_id", Kind::Id),
    ("tender_id", Kind::Id),
    ("bid_id", Kind::Id),
    ("facility_id", Kind::Id),
    ("notes", Kind::Maybe(usize::MAX)),
    ("reference", Kind::Maybe(60)),
    ("guarantee_type", Kind::Text(40)),
    ("direction", Kind::Text(20)),
];

fn sent(kind: Kind, value: &Value) -> Option<Value> {
    let positive = |number: &Num| !number.is_negative() || number.is_zero();
    Some(match kind {
        Kind::Text(most) | Kind::Maybe(most) => stripped(0, most)(value)?.into(),
        Kind::Money => decimal(18, 4)(value).filter(positive)?.to_string().into(),
        Kind::Share => {
            let number = decimal(7, 4)(value).filter(positive)?;
            let within = number.compare(Num::HUNDRED).is_ok_and(std::cmp::Ordering::is_le);
            within.then(|| number.to_string())?.into()
        }
        Kind::Day => day(value)?.to_string().into(),
        Kind::Flag => flag(value)?.into(),
        Kind::Whole(least, most) => whole(least, most)(value)?.into(),
        Kind::Id => id(value)?.into(),
    })
}

/// The fields of the body that have a column, `null` kept.
fn columns(fields: &Fields, names: &[(&'static str, Kind)]) -> Result<Vec<(&'static str, Kind, Value)>, Stop> {
    let mut found = Vec::new();
    for &(name, kind) in names {
        let field = fields.get(name, |value| sent(kind, value))?;
        if let Some(value) = field.sent() {
            found.push((name, kind, value.unwrap_or(Value::Null)));
        }
    }
    Ok(found)
}

pub(crate) fn text_of<'a>(row: &'a Record, name: &str) -> &'a str {
    row.get(name).and_then(Value::as_str).unwrap_or_default()
}

fn number_of(row: &Record, name: &str) -> Result<Option<Num>, Stop> {
    match row.get(name).and_then(Value::as_str) {
        None => Ok(None),
        Some(written) => Num::read(written)?.ok_or(ODD).map(Some),
    }
}

fn refuse(status: StatusCode, detail: impl Into<Value>) -> Stop {
    Refusal::new(status, detail).into()
}

fn unprocessable(detail: impl Into<Value>) -> Stop {
    refuse(StatusCode::UNPROCESSABLE_ENTITY, detail)
}

/// `_clean_currency`; another spelling than three letters is for Python to quote.
fn currency(given: &str) -> Result<String, Stop> {
    let code = given.trim().to_uppercase();
    let known = code.is_empty() || (code.len() == 3 && code.bytes().all(|b| b.is_ascii_uppercase()));
    known.then_some(code).ok_or(Stop::Forward("a currency Python refuses"))
}

/// `round_money` to the minor unit of the currency of the row.
fn minor(ctx: &Ctx, row: &Record, number: Num) -> Result<Num, Stop> {
    let currencies = ctx.registry::<Currencies>(Currencies::FILE)?;
    number.round(currencies.minor_units(text_of(row, "currency")))
}

/// `_round_row_money`
fn round_row(ctx: &Ctx, row: &mut Record) -> Result<(), Stop> {
    for name in ["amount", "advance_amount", "contract_value"] {
        if let Some(number) = number_of(row, name)? {
            let rounded = minor(ctx, row, number)?.to_string();
            row.insert(name.to_owned(), rounded.into());
        }
    }
    Ok(())
}

fn packed(row: &Record) -> String {
    json::dumps(&Value::Object(row.clone()))
}

/// The record as the database has it now, with the figures of today.
pub(crate) async fn read(db: &mut PgConnection, guarantee: &str) -> Result<Record, Stop> {
    let sql = format!("{ROWS}WHERE g.id = $2");
    let row: Guarantee = sqlx::query_as(sqlx::AssertSqlSafe(sql))
        .bind(None::<&str>)
        .bind(guarantee)
        .fetch_one(db)
        .await
        .map_err(failed)?;
    serde_json::from_str(&row.body).map_err(|_| ODD)
}

/// `require`, with the row held until the change is done.
async fn require(ctx: &Ctx, change: &mut Change) -> Result<(String, Record), Stop> {
    let guarantee = ctx.id("guarantee_id")?;
    let found: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_guarantees_guarantee WHERE id = $1 AND project_id = $2 FOR UPDATE")
            .bind(guarantee)
            .bind(ctx.project()?)
            .fetch_optional(change.db())
            .await?;
    found.ok_or_else(|| refuse(StatusCode::NOT_FOUND, "Guarantee not found"))?;
    Ok((guarantee.to_owned(), read(change.db(), guarantee).await?))
}

/// Write the columns of `names` from the record.
pub(crate) async fn store(db: &mut PgConnection, guarantee: &str, row: &Record, names: &[&str]) -> Result<(), Stop> {
    if names.is_empty() {
        return Ok(());
    }
    let list = names.join(", ");
    let sql = format!(
        "UPDATE oe_guarantees_guarantee g SET ({list}, updated_at) = \
         (SELECT {list}, clock_timestamp() FROM json_populate_record(g.*, $2::text::json)) WHERE g.id = $1"
    );
    sqlx::query(sqlx::AssertSqlSafe(sql)).bind(guarantee).bind(packed(row)).execute(db).await?;
    Ok(())
}

/// One line of the history of the register.
#[derive(Default)]
pub(crate) struct Entry<'a> {
    pub action: &'a str,
    pub from: Option<&'a str>,
    pub to: Option<&'a str>,
    pub before: Option<&'a str>,
    pub after: Option<&'a str>,
    pub changes: Record,
    pub source: Option<&'a str>,
    pub source_id: Option<&'a str>,
    pub note: Option<&'a str>,
}

pub(crate) async fn audit(
    db: &mut PgConnection,
    guarantee: &str,
    actor: Option<&str>,
    entry: Entry<'_>,
) -> Result<(), Stop> {
    sqlx::query(
        "INSERT INTO oe_guarantees_event (id, created_at, updated_at, guarantee_id, action, from_status, to_status, \
         amount_before, amount_after, changes, source, source_id, note, actor_id) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric, $7::text::numeric, $8::text::json, $9, $10, $11, $12 \
         FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(guarantee)
    .bind(entry.action)
    .bind(entry.from)
    .bind(entry.to)
    .bind(entry.before)
    .bind(entry.after)
    .bind(packed(&entry.changes))
    .bind(entry.source)
    .bind(entry.source_id)
    .bind(entry.note)
    .bind(actor)
    .execute(db)
    .await?;
    Ok(())
}

/// `_project_to_contract`: the security of the contract says what the register says.
pub(crate) async fn project_to_contract(db: &mut PgConnection, guarantee: &str, row: &mut Record) -> Result<(), Stop> {
    let Some(contract) = row.get("contract_id").and_then(Value::as_str).map(str::to_owned) else { return Ok(()) };
    if text_of(row, "direction") != "given" {
        return Ok(());
    }
    let kind = match text_of(row, "guarantee_type") {
        "performance_bond" => "performance_bond",
        "payment_bond" => "payment_bond",
        "advance_payment" => "advance_payment_bond",
        "retention_bond" => "retention_bond",
        "parent_company" => "parent_company_guarantee",
        _ => "bank_guarantee",
    };
    let state = match text_of(row, "status") {
        "issued" | "extended" | "reduced" => "active",
        "released" => "released",
        "called" => "claimed",
        "expired" => "expired",
        _ => "required",
    };
    let security = json!({
        "contract_id": contract,
        "guarantee_id": guarantee,
        "security_type": kind,
        "reference": row.get("reference"),
        "provider_name": text_of(row, "issuer_bank"),
        "amount": row.get("amount"),
        "currency": text_of(row, "currency"),
        "percent_of_contract": row.get("percent_of_contract"),
        "valid_from": row.get("issue_date"),
        "valid_to": row.get("expiry_date"),
        "status": state,
    });
    const COLUMNS: &str = "contract_id, guarantee_id, security_type, reference, provider_name, amount, currency, \
                           percent_of_contract, valid_from, valid_to, status";
    let held = row.get("contract_security_id").and_then(Value::as_str).map(str::to_owned);
    if let Some(held) = &held {
        let sql = format!(
            "UPDATE oe_contracts_security s SET ({COLUMNS}, updated_at) = \
             (SELECT {COLUMNS}, clock_timestamp() FROM json_populate_record(s.*, $2::text::json)) WHERE s.id = $1"
        );
        let done =
            sqlx::query(sqlx::AssertSqlSafe(sql)).bind(held).bind(json::dumps(&security)).execute(&mut *db).await?;
        if done.rows_affected() > 0 {
            return Ok(());
        }
    }
    let made = new_id();
    let sql = format!(
        "INSERT INTO oe_contracts_security (id, created_at, updated_at, metadata, {COLUMNS}) \
         SELECT $1, t, t, '{{}}', {COLUMNS} \
         FROM json_populate_record(NULL::oe_contracts_security, $2::text::json), clock_timestamp() t"
    );
    sqlx::query(sqlx::AssertSqlSafe(sql)).bind(&made).bind(json::dumps(&security)).execute(&mut *db).await?;
    row.insert("contract_security_id".to_owned(), made.into());
    store(db, guarantee, row, &["contract_security_id"]).await
}

/// `_publish`
pub(crate) fn published(name: &'static str, guarantee: &str, row: &Record, extra: (&str, Value)) -> Events {
    let mut data = Map::new();
    data.insert("guarantee_id".to_owned(), guarantee.into());
    for field in ["project_id", "contract_id", "guarantee_type", "status", "amount", "currency"] {
        data.insert(field.to_owned(), row.get(field).cloned().unwrap_or(Value::Null));
    }
    if !extra.0.is_empty() {
        data.insert(extra.0.to_owned(), extra.1);
    }
    Events::Send(vec![Event {
        name,
        source_module: "oe_guarantees",
        object: format!("guarantee:{guarantee}"),
        data: Value::Object(data),
    }])
}

/// What Python holds in memory, laid over the row as it was stored, with `derived` worked out again.
async fn answer(db: &mut PgConnection, guarantee: &str, held: &Record) -> Result<Reply, Stop> {
    Reply::json(&answered(db, guarantee, held).await?)
}

async fn answered(db: &mut PgConnection, guarantee: &str, held: &Record) -> Result<Record, Stop> {
    let mut row = read(db, guarantee).await?;
    for name in ["amount", "original_amount", "advance_amount", "advance_recovered", "contract_value"]
        .into_iter()
        .chain(["percent_of_contract", "advance_recovery_pct", "commission_rate_pct"])
    {
        if let Some(value) = held.get(name) {
            row.insert(name.to_owned(), value.clone());
        }
    }
    if let (Some(advance), "advance_payment") = (number_of(&row, "advance_amount")?, text_of(&row, "guarantee_type")) {
        let left = advance.minus(number_of(&row, "advance_recovered")?.unwrap_or(Num::ZERO))?;
        let left = if left.is_negative() && !left.is_zero() { Num::ZERO } else { left };
        row.insert("outstanding_advance".to_owned(), left.to_string().into());
    }
    Ok(row)
}

pub(crate) fn history() -> History {
    History::Silent("the register keeps its own history")
}

pub(crate) async fn today(db: &mut PgConnection) -> Result<String, Stop> {
    Ok(sqlx::query_scalar("SELECT (now() AT TIME ZONE 'utc')::date::text").fetch_one(db).await?)
}

async fn taken(db: &mut PgConnection, project: &str, reference: &str, but: &str) -> Result<bool, Stop> {
    Ok(sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_guarantees_guarantee WHERE project_id = $1 AND reference = $2 AND id <> $3)",
    )
    .bind(project)
    .bind(reference)
    .bind(but)
    .fetch_one(db)
    .await?)
}

/// `_fill_from_contract`
async fn from_contract(db: &mut PgConnection, project: &str, row: &mut Record) -> Result<(), Stop> {
    let Some(contract) = row.get("contract_id").and_then(Value::as_str) else { return Ok(()) };
    let found: Option<(String, String, Option<String>)> =
        sqlx::query_as("SELECT project_id, total_value::text, currency FROM oe_contracts_contract WHERE id = $1")
            .bind(contract)
            .fetch_optional(db)
            .await?;
    let Some((_, value, code)) = found.filter(|(owner, ..)| owner == project) else {
        return Err(refuse(StatusCode::NOT_FOUND, "Contract not found"));
    };
    if row.get("contract_value").is_none_or(Value::is_null) {
        row.insert("contract_value".to_owned(), value.into());
    }
    if text_of(row, "currency").is_empty() {
        let code: String = code.unwrap_or_default().chars().take(3).collect();
        row.insert("currency".to_owned(), code.into());
    }
    Ok(())
}

/// `_check_facility`
async fn check_facility(db: &mut PgConnection, row: &Record) -> Result<(), Stop> {
    let Some(facility) = row.get("facility_id").and_then(Value::as_str) else { return Ok(()) };
    let held: Option<String> = sqlx::query_scalar("SELECT currency FROM oe_guarantees_facility WHERE id = $1")
        .bind(facility)
        .fetch_optional(db)
        .await?;
    let held = held.ok_or_else(|| refuse(StatusCode::NOT_FOUND, "Credit line not found"))?;
    let own = text_of(row, "currency");
    if !own.is_empty() && held != own {
        return Err(unprocessable(format!("The credit line is in {held}, the guarantee in {own}")));
    }
    Ok(())
}

fn dated_before_issue(row: &Record) -> bool {
    let (issue, expiry) = (text_of(row, "issue_date"), text_of(row, "expiry_date"));
    !issue.is_empty() && !expiry.is_empty() && expiry < issue
}

pub(crate) struct New {
    values: Vec<(&'static str, Kind, Value)>,
    status: String,
    metadata: Record,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut values = columns(fields, &FIELDS)?;
        for (name, kind, value) in &values {
            // A field with a default refuses a null.
            let nullable = !matches!(kind, Kind::Text(_) | Kind::Flag) && *name != "amount";
            if value.is_null() && !nullable {
                return Err(Stop::Forward("a null Python refuses"));
            }
        }
        let kind = fields.get("guarantee_type", one_of(&TYPES))?.required()?;
        let direction = fields.get("direction", one_of(&DIRECTIONS))?.or("given".to_owned())?;
        values.retain(|(name, ..)| !matches!(*name, "guarantee_type" | "direction"));
        values.push(("guarantee_type", Kind::Text(40), kind.into()));
        values.push(("direction", Kind::Text(20), direction.into()));
        Ok(Self {
            values,
            status: fields.get("status", one_of(&STATUSES[..3]))?.or("draft".to_owned())?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

pub(crate) async fn create(ctx: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let mut row = Map::new();
    for (name, kind) in FIELDS {
        let default = match kind {
            Kind::Text(_) => json!(""),
            Kind::Flag => json!(false),
            _ if name == "amount" => json!("0"),
            _ => Value::Null,
        };
        row.insert(name.to_owned(), default);
    }
    for (name, _, value) in new.values {
        row.insert(name.to_owned(), value);
    }
    // Two at once would take the same number.
    sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended('guarantees:' || $1, 0))")
        .bind(project)
        .execute(change.db())
        .await?;
    let mut reference = text_of(&row, "reference").to_owned();
    if reference.is_empty() {
        let prefix = match text_of(&row, "guarantee_type") {
            "bid_bond" => "BB",
            "performance_bond" => "PB",
            "payment_bond" => "PYB",
            "advance_payment" => "APG",
            "retention_bond" => "RB",
            "warranty_bond" => "WB",
            _ => "PCG",
        };
        let count: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_guarantees_guarantee WHERE project_id = $1")
            .bind(project)
            .fetch_one(change.db())
            .await?;
        let mut number = count + 1;
        loop {
            reference = format!("{prefix}-{number:04}");
            if !taken(change.db(), project, &reference, "").await? {
                break;
            }
            number += 1;
        }
    }
    if taken(change.db(), project, &reference, "").await? {
        return Err(refuse(StatusCode::CONFLICT, format!("Reference {reference} already exists")));
    }
    if dated_before_issue(&row) {
        return Err(unprocessable(BEFORE_ISSUE));
    }
    let code = currency(text_of(&row, "currency"))?;
    row.insert("currency".to_owned(), code.into());
    if !row.get("subcontractor_id").is_none_or(Value::is_null) && text_of(&row, "direction") != "received" {
        return Err(unprocessable(NOT_RECEIVED));
    }
    let guarantee = new_id();
    for (name, value) in [
        ("id", json!(guarantee)),
        ("project_id", json!(project)),
        ("reference", json!(reference)),
        ("status", json!(new.status)),
        ("advance_recovered", json!("0")),
        ("contract_security_id", Value::Null),
        ("last_alert_band", Value::Null),
        ("created_by", json!(user.id)),
        ("metadata", Value::Object(new.metadata)),
    ] {
        row.insert(name.to_owned(), value);
    }
    from_contract(change.db(), project, &mut row).await?;
    let mut code = currency(text_of(&row, "currency"))?;
    if code.is_empty() {
        let own: Option<String> = sqlx::query_scalar("SELECT currency FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_optional(change.db())
            .await?
            .flatten();
        let own = own.unwrap_or_default().trim().to_uppercase();
        if !own.is_ascii() {
            return Err(Stop::Forward("a currency of a project in other letters"));
        }
        if own.len() == 3 && own.bytes().all(|b| b.is_ascii_uppercase()) {
            code = own;
        }
    }
    row.insert("currency".to_owned(), code.into());
    check_facility(change.db(), &row).await?;
    round_row(&ctx, &mut row)?;
    let original = row.get("amount").cloned().unwrap_or(Value::Null);
    row.insert("original_amount".to_owned(), original);
    if new.status == "issued" && text_of(&row, "issue_date").is_empty() {
        let day = today(change.db()).await?;
        row.insert("issue_date".to_owned(), day.into());
    }
    let list = row
        .keys()
        .map(String::as_str)
        .filter(|name| !matches!(*name, "id" | "created_at" | "updated_at"))
        .collect::<Vec<_>>()
        .join(", ");
    let sql = format!(
        "INSERT INTO oe_guarantees_guarantee (id, created_at, updated_at, {list}) \
         SELECT $1, t, t, {list} \
         FROM json_populate_record(NULL::oe_guarantees_guarantee, $2::text::json), clock_timestamp() t"
    );
    sqlx::query(sqlx::AssertSqlSafe(sql)).bind(&guarantee).bind(packed(&row)).execute(change.db()).await?;
    let entry =
        Entry { action: "created", to: Some(&new.status), after: Some(text_of(&row, "amount")), ..Entry::default() };
    audit(change.db(), &guarantee, Some(user.id.as_str()), entry).await?;
    project_to_contract(change.db(), &guarantee, &mut row).await?;
    let events = published("guarantees.guarantee.created", &guarantee, &row, ("", Value::Null));
    let reply = answer(change.db(), &guarantee, &row).await?.created();
    Ok(change.done(reply, history(), events))
}

pub(crate) struct Changes {
    values: Vec<(&'static str, Kind, Value)>,
    metadata: Option<Record>,
}

impl Input for Changes {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The type and the direction cannot be changed.
        Ok(Self { values: columns(fields, &FIELDS[..26])?, metadata: fields.get("metadata", record)?.optional() })
    }
}

/// Whether Python finds the two equal.
fn same(kind: Kind, held: &Value, given: &Value) -> Result<bool, Stop> {
    Ok(match (kind, held.as_str(), given.as_str()) {
        (Kind::Money | Kind::Share, Some(a), Some(b)) => {
            let (a, b) = (Num::read(a)?.ok_or(ODD)?, Num::read(b)?.ok_or(ODD)?);
            a.compare(b)?.is_eq()
        }
        _ => held == given,
    })
}

pub(crate) async fn update(ctx: Ctx, user: Principal, asked: Changes, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let (guarantee, mut row) = require(&ctx, &mut change).await?;
    let status = text_of(&row, "status").to_owned();
    if matches!(status.as_str(), "released" | "called" | "expired") {
        return Err(refuse(StatusCode::CONFLICT, format!("A {status} guarantee can no longer be edited")));
    }
    let required = ["issuer_bank", "beneficiary", "applicant", "amount", "auto_extend", "replaces_cash_retention"];
    let mut nulls = asked.values.iter().filter(|(name, _, value)| value.is_null() && required.contains(name));
    if let Some((name, ..)) = nulls.next() {
        // Python names one of them in the order of a set.
        if nulls.next().is_some() {
            return Err(Stop::Forward("more than one null"));
        }
        return Err(unprocessable(format!("{name} cannot be null")));
    }
    let renamed = asked.values.iter().find(|(name, ..)| *name == "reference").and_then(|(.., value)| value.as_str());
    if let Some(reference) = renamed.filter(|new| !new.is_empty() && *new != text_of(&row, "reference"))
        && taken(change.db(), project, reference, &guarantee).await?
    {
        return Err(refuse(StatusCode::CONFLICT, DUPLICATE));
    }
    let before = row.clone();
    let mut changes = Map::new();
    let mut written: Vec<&str> = Vec::new();
    for (name, kind, mut value) in asked.values {
        if name == "reference" && value.as_str().is_none_or(str::is_empty) {
            continue;
        }
        if name == "currency" {
            value = currency(value.as_str().unwrap_or_default())?.into();
        }
        let held = row.get(name).cloned().unwrap_or(Value::Null);
        if !same(kind, &held, &value)? {
            changes.insert(name.to_owned(), json!({"from": &held, "to": &value}));
            row.insert(name.to_owned(), value);
            written.push(name);
        }
    }
    if !row.get("subcontractor_id").is_none_or(Value::is_null) && text_of(&row, "direction") != "received" {
        return Err(unprocessable(NOT_RECEIVED));
    }
    round_row(&ctx, &mut row)?;
    for name in ["amount", "advance_amount", "contract_value"] {
        let moved = match (number_of(&before, name)?, number_of(&row, name)?) {
            (Some(a), Some(b)) => !a.compare(b)?.is_eq(),
            (a, b) => a.is_some() != b.is_some(),
        };
        if moved && !written.contains(&name) {
            written.push(name);
        }
    }
    if changes.contains_key("amount") && matches!(status.as_str(), "draft" | "requested") {
        let original = row.get("amount").cloned().unwrap_or(Value::Null);
        row.insert("original_amount".to_owned(), original);
        written.push("original_amount");
    }
    if let Some(metadata) = asked.metadata.map(Value::Object)
        && row.get("metadata") != Some(&metadata)
    {
        row.insert("metadata".to_owned(), metadata);
        written.push("metadata");
    }
    if dated_before_issue(&row) {
        return Err(unprocessable(BEFORE_ISSUE));
    }
    if changes.contains_key("contract_id") {
        if let Some(security) = row.get("contract_security_id").and_then(Value::as_str) {
            sqlx::query("DELETE FROM oe_contracts_security WHERE id = $1").bind(security).execute(change.db()).await?;
            row.insert("contract_security_id".to_owned(), Value::Null);
            written.push("contract_security_id");
        }
        let held = (row.get("contract_value").cloned(), row.get("currency").cloned());
        from_contract(change.db(), project, &mut row).await?;
        if held.0 != row.get("contract_value").cloned() {
            written.push("contract_value");
        }
        if held.1 != row.get("currency").cloned() {
            written.push("currency");
        }
    }
    if changes.contains_key("facility_id") || changes.contains_key("currency") {
        check_facility(change.db(), &row).await?;
    }
    written.sort_unstable();
    written.dedup();
    store(change.db(), &guarantee, &row, &written).await?;
    let mut events = Events::Silent("nothing tracked was changed");
    let untracked = changes.is_empty();
    if !untracked {
        let mut fields: Vec<String> = changes.keys().cloned().collect();
        fields.sort_unstable();
        let amounted = changes.contains_key("amount");
        let entry = Entry {
            action: "updated",
            before: before.get("amount").and_then(Value::as_str).filter(|_| amounted),
            after: row.get("amount").and_then(Value::as_str).filter(|_| amounted),
            changes,
            ..Entry::default()
        };
        audit(change.db(), &guarantee, Some(user.id.as_str()), entry).await?;
        project_to_contract(change.db(), &guarantee, &mut row).await?;
        events = published("guarantees.guarantee.updated", &guarantee, &row, ("fields", json!(fields)));
    }
    let mut body = answered(change.db(), &guarantee, &row).await?;
    if untracked && let Some(at) = before.get("updated_at") {
        // Python writes such a change only after it has read the answer.
        body.insert("updated_at".to_owned(), at.clone());
    }
    Ok(change.done(Reply::json(&body)?, history(), events))
}

pub(crate) struct Move {
    target: String,
    expiry: Option<String>,
    amount: Option<Num>,
    note: Option<String>,
}

impl Input for Move {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let positive = |value: &Value| amount(value).filter(|number| !number.is_negative() || number.is_zero());
        Ok(Self {
            target: fields.get("status", one_of(&STATUSES))?.required()?,
            expiry: fields.get("new_expiry_date", day)?.optional().map(|day| day.to_string()),
            amount: fields.get("new_amount", positive)?.optional(),
            note: fields.get("note", text(0, 2000))?.optional(),
        })
    }
}

fn moves(from: &str, to: &str) -> bool {
    match from {
        "draft" => matches!(to, "requested" | "issued"),
        "requested" => matches!(to, "draft" | "issued"),
        "issued" | "extended" | "reduced" => matches!(to, "extended" | "reduced" | "released" | "called" | "expired"),
        "expired" => to == "extended",
        _ => false,
    }
}

pub(crate) async fn transition(ctx: Ctx, user: Principal, asked: Move, mut change: Change) -> Result<Written, Stop> {
    let (guarantee, mut row) = require(&ctx, &mut change).await?;
    let from = text_of(&row, "status").to_owned();
    let target = asked.target.as_str();
    if !moves(&from, target) {
        return Err(refuse(StatusCode::CONFLICT, format!("A {from} guarantee cannot move to {target}")));
    }
    let before = text_of(&row, "amount").to_owned();
    let mut changes = Map::new();
    let mut written = vec!["status"];
    let mut held = Map::new();
    if target == "extended" {
        let old = text_of(&row, "expiry_date").to_owned();
        let Some(new) = asked.expiry.filter(|new| old.is_empty() || *new > old) else {
            return Err(unprocessable("An extension needs a later expiry date"));
        };
        let old = row.get("expiry_date").cloned().unwrap_or(Value::Null);
        changes.insert("expiry_date".to_owned(), json!({"from": old, "to": new}));
        row.insert("expiry_date".to_owned(), new.into());
        row.insert("last_alert_band".to_owned(), Value::Null);
        written.extend(["expiry_date", "last_alert_band"]);
    }
    if target == "reduced" {
        let lower = match (asked.amount, number_of(&row, "amount")?) {
            (Some(new), Some(old)) if new.compare(old)?.is_lt() => new,
            _ => return Err(unprocessable("A reduction needs a lower amount")),
        };
        let lower = Value::from(minor(&ctx, &row, lower)?.to_string());
        held.insert("amount".to_owned(), lower.clone());
        row.insert("amount".to_owned(), lower);
        written.push("amount");
    }
    if target == "issued" {
        if text_of(&row, "issue_date").is_empty() {
            let day = today(change.db()).await?;
            row.insert("issue_date".to_owned(), day.into());
            written.push("issue_date");
        }
        let original = row.get("amount").cloned().unwrap_or(Value::Null);
        held.insert("original_amount".to_owned(), original.clone());
        row.insert("original_amount".to_owned(), original);
        written.push("original_amount");
    }
    row.insert("status".to_owned(), target.into());
    store(change.db(), &guarantee, &row, &written).await?;
    let entry = Entry {
        action: if matches!(target, "extended" | "reduced" | "released" | "called") {
            target
        } else {
            "status_changed"
        },
        from: Some(&from),
        to: Some(target),
        before: Some(&before),
        after: Some(text_of(&row, "amount")),
        changes,
        note: asked.note.as_deref(),
        ..Entry::default()
    };
    audit(change.db(), &guarantee, Some(user.id.as_str()), entry).await?;
    project_to_contract(change.db(), &guarantee, &mut row).await?;
    if target == "issued" && text_of(&row, "guarantee_type") == "performance_bond" {
        // The bid bond of the winner goes back with this bond, which Python does.
        let frees: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_guarantees_guarantee b JOIN oe_contracts_contract c \
               ON b.bid_id = c.metadata ->> 'tender_bid_id' \
              WHERE c.id = $1 AND b.project_id = $2 AND b.guarantee_type = 'bid_bond' \
                AND b.status IN ('issued', 'extended', 'reduced'))",
        )
        .bind(row.get("contract_id").and_then(Value::as_str))
        .bind(ctx.project()?)
        .fetch_one(change.db())
        .await?;
        if frees {
            return Err(Stop::Forward("a bid bond goes back with this performance bond"));
        }
    }
    let events = published("guarantees.guarantee.status_changed", &guarantee, &row, ("from_status", json!(from)));
    let reply = answer(change.db(), &guarantee, &held).await?;
    Ok(change.done(reply, history(), events))
}

pub(crate) struct Recovery {
    amount: Num,
    source: Option<String>,
    source_id: Option<String>,
    note: Option<String>,
}

impl Input for Recovery {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let positive = |value: &Value| amount(value).filter(|number| number.is_positive());
        Ok(Self {
            amount: fields.get("recovered_amount", positive)?.required()?,
            source: fields.get("source", text(0, 60))?.optional(),
            source_id: fields.get("source_id", text(0, 36))?.optional(),
            note: fields.get("note", text(0, 2000))?.optional(),
        })
    }
}

pub(crate) async fn recover(ctx: Ctx, user: Principal, asked: Recovery, mut change: Change) -> Result<Written, Stop> {
    let (guarantee, mut row) = require(&ctx, &mut change).await?;
    if text_of(&row, "guarantee_type") != "advance_payment" {
        return Err(unprocessable("Not an advance payment guarantee"));
    }
    let Some(advance) = number_of(&row, "advance_amount")? else {
        return Err(unprocessable("The advance amount is not recorded"));
    };
    let done = number_of(&row, "advance_recovered")?.unwrap_or(Num::ZERO);
    let mut to_date = minor(&ctx, &row, done.plus(asked.amount)?)?;
    if to_date.compare(advance)?.is_gt() {
        to_date = advance;
    }
    if to_date.compare(done)?.is_le() {
        let reply = answer(change.db(), &guarantee, &Map::new()).await?;
        let events = Events::Silent("nothing was recovered");
        return Ok(change.done(reply, history(), events));
    }
    let from = text_of(&row, "status").to_owned();
    let before = text_of(&row, "amount").to_owned();
    let mut held = Map::new();
    held.insert("advance_recovered".to_owned(), to_date.to_string().into());
    row.insert("advance_recovered".to_owned(), to_date.to_string().into());
    let mut written = vec!["advance_recovered"];
    // `reduced_advance_amount`: never above what is still to be recovered, nor above the face value.
    let original = number_of(&row, "original_amount")?.ok_or(ODD)?;
    let reduced = if advance.is_positive() {
        let left = advance.minus(to_date)?;
        let left = if left.is_negative() && !left.is_zero() { Num::ZERO } else { left };
        if left.compare(original)?.is_lt() { left } else { original }
    } else {
        original
    };
    let live = matches!(from.as_str(), "issued" | "extended" | "reduced");
    if live && reduced.compare(number_of(&row, "amount")?.ok_or(ODD)?)?.is_lt() {
        let status = if reduced.is_zero() { "released" } else { "reduced" };
        held.insert("amount".to_owned(), reduced.to_string().into());
        row.insert("amount".to_owned(), reduced.to_string().into());
        row.insert("status".to_owned(), status.into());
        written.extend(["amount", "status"]);
    }
    store(change.db(), &guarantee, &row, &written).await?;
    let status = text_of(&row, "status").to_owned();
    let mut changes = Map::new();
    changes.insert("advance_recovered".to_owned(), to_date.to_string().into());
    let entry = Entry {
        action: if status == "released" && from != "released" { "released" } else { "reduced" },
        from: Some(&from),
        to: Some(&status),
        before: Some(&before),
        after: Some(text_of(&row, "amount")),
        changes,
        source: Some(asked.source.as_deref().filter(|source| !source.is_empty()).unwrap_or("manual")),
        source_id: asked.source_id.as_deref(),
        note: asked.note.as_deref(),
    };
    audit(change.db(), &guarantee, Some(user.id.as_str()), entry).await?;
    project_to_contract(change.db(), &guarantee, &mut row).await?;
    let extra = ("advance_recovered", json!(to_date.to_string()));
    let events = published("guarantees.guarantee.reduced", &guarantee, &row, extra);
    let reply = answer(change.db(), &guarantee, &held).await?;
    Ok(change.done(reply, history(), events))
}
