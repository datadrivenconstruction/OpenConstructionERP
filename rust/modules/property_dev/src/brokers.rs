//! Brokers, their licences and what they are promised: written, changed and removed. Python keeps
//! no history of these changes and publishes no event.
//!
//! Every refusal is left to Python, which words it in the user's language.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Money, Principal, Reply, State, Stop, Update, Written,
    body::{Field, amount, day, decimal, flag, id, list, record as fields_of, stripped},
    json, new_id,
    num::Num,
    stored::{Id, Record, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, Postgres, postgres::PgRow};

use crate::{money::AGREEMENT, money::BROKER, record, records::*, registers::all};

const BROKERS: &str = "oe_property_dev_broker";
const LICENCES: &str = "oe_property_dev_broker_licence";
const AGREEMENTS: &str = "oe_property_dev_commission_agreement";
const LICENCE: &str = all!(broker_licence_response, "oe_property_dev_broker_licence", "WHERE t.id = $1");

pub(crate) const REFUSED: Stop = Stop::Forward("Python translates this refusal");

const KYC: [&str; 4] = ["pending", "verified", "expired", "rejected"];
const LICENCE_STATUSES: [&str; 4] = ["active", "suspended", "revoked", "expired"];
const STRUCTURES: [&str; 3] = ["flat", "percent", "ladder"];
const TRIGGERS: [&str; 4] = ["lead_qualified", "reservation_paid", "spa_signed", "handover_complete"];
const TERMS: [&str; 4] = ["immediate", "net30", "net60", "per_milestone"];
const STATUSES: [&str; 4] = ["draft", "active", "expired", "cancelled"];

pub fn declare(module: Module) -> Module {
    let (create, update) = ("property_dev.create", "property_dev.update");
    let remove = "property_dev.delete";
    module
        .write_body(
            "create_broker",
            Method::POST,
            "/api/v1/property-dev/brokers/",
            Access::Permission(create),
            State::On,
            create_broker,
        )
        .write_body(
            "update_broker",
            Method::PATCH,
            "/api/v1/property-dev/brokers/{broker_id}",
            record(update),
            State::On,
            update_broker,
        )
        .write(
            "delete_broker",
            Method::DELETE,
            "/api/v1/property-dev/brokers/{broker_id}",
            record(remove),
            State::On,
            delete_broker,
        )
        .write(
            "verify_broker_kyc",
            Method::POST,
            "/api/v1/property-dev/brokers/{broker_id}/verify-kyc",
            record("property_dev.broker.kyc_verify"),
            State::On,
            verify_broker_kyc,
        )
        .write_body(
            "create_broker_licence",
            Method::POST,
            "/api/v1/property-dev/brokers/{broker_id}/licences/",
            record(update),
            State::On,
            create_broker_licence,
        )
        .write_body(
            "update_broker_licence",
            Method::PATCH,
            "/api/v1/property-dev/brokers/{broker_id}/licences/{licence_id}",
            record(update),
            State::On,
            update_broker_licence,
        )
        .write(
            "delete_broker_licence",
            Method::DELETE,
            "/api/v1/property-dev/brokers/{broker_id}/licences/{licence_id}",
            record(update),
            State::On,
            delete_broker_licence,
        )
        .write_body(
            "create_commission_agreement",
            Method::POST,
            "/api/v1/property-dev/commission-agreements/",
            Access::Permission(create),
            State::On,
            create_commission_agreement,
        )
        .write_body(
            "update_commission_agreement",
            Method::PATCH,
            "/api/v1/property-dev/commission-agreements/{agreement_id}",
            record(update),
            State::On,
            update_commission_agreement,
        )
        .write(
            "delete_commission_agreement",
            Method::DELETE,
            "/api/v1/property-dev/commission-agreements/{agreement_id}",
            record(remove),
            State::On,
            delete_commission_agreement,
        )
}

pub(crate) fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python logs no activity for these records");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

// What the fields of a body may hold. Each returns nothing when Python may refuse or read otherwise.

/// A percentage from 0 to 100 as it was sent, then rounded to the column.
pub(crate) fn percent(value: &Value) -> Option<Num> {
    if up_to_a_hundred(value) { decimal(5, 2)(value) } else { None }
}

fn up_to_a_hundred(value: &Value) -> bool {
    amount(value)
        .is_some_and(|sent| !sent.is_negative() && sent.compare(Num::HUNDRED).is_ok_and(std::cmp::Ordering::is_le))
}

/// `str` with a pattern of words.
pub(crate) fn choice(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| stripped(0, 64)(value).filter(|text| allowed.contains(&text.as_str()))
}

/// A code that Python writes in capitals. Beyond ASCII these may take more room.
pub(crate) fn capitals(least: usize, most: usize) -> impl Fn(&Value) -> Option<String> {
    move |value| stripped(least, most)(value).filter(|text| text.is_ascii()).map(|text| text.to_ascii_uppercase())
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

/// `date`, as the text the database reads.
pub(crate) fn date(value: &Value) -> Option<String> {
    day(value).and_then(|_| value.as_str()).map(str::to_owned)
}

/// `dict[str, Any]` of a schema with `str_strip_whitespace`, which strips the keys too.
pub(crate) fn meta(value: &Value) -> Option<Record> {
    fields_of(value).filter(|fields| fields.keys().all(|key| key.trim() == key))
}

/// A field of a column that takes no `null`, which Python then fails on in its own way.
pub(crate) fn filled<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Null => Err(Stop::Forward("a null for a column without one")),
        field => Ok(field.optional()),
    }
}

/// The checks of `CommissionAgreementCreate`.
fn sound(kind: &str, structure: &Record) -> bool {
    let positive = |value: &Value| amount(value).is_some_and(|number| !number.is_negative());
    match kind {
        "flat" => {
            let currency = structure.get("currency").and_then(Value::as_str);
            structure.get("amount").is_some_and(positive) && currency.is_some_and(|code| code.chars().count() == 3)
        }
        "percent" => structure.get("pct").is_some_and(up_to_a_hundred),
        _ => structure.get("tiers").and_then(Value::as_array).is_some_and(|tiers| {
            !tiers.is_empty()
                && tiers.iter().all(|tier| {
                    tier.as_object().is_some_and(|tier| {
                        tier.get("threshold").is_none_or(positive) && tier.get("pct").is_none_or(up_to_a_hundred)
                    })
                })
        }),
    }
}

pub(crate) fn amounted(number: Num) -> Result<Money, Stop> {
    number.to_string().parse().map(Money).map_err(|_| Stop::Forward("an amount with more digits than are kept here"))
}

pub(crate) fn dumped(fields: Record) -> String {
    json::dumps(&Value::Object(fields))
}

/// The plots as Python stores them. A missing list is the JSON value null.
fn plots(ids: Option<Vec<String>>) -> String {
    json::dumps(&ids.map_or(Value::Null, |ids| ids.into_iter().map(Value::String).collect()))
}

// The rows.

/// The broker, if it has no tenant. Python checks the others, and says that there is none.
async fn open_broker(change: &mut Change, broker: &str) -> Result<(), Stop> {
    let open: Option<bool> = sqlx::query_scalar("SELECT tenant_id IS NULL FROM oe_property_dev_broker WHERE id = $1")
        .bind(broker)
        .fetch_optional(change.db())
        .await?;
    if open == Some(true) { Ok(()) } else { Err(REFUSED) }
}

/// The broker in the path, locked until the change is done.
async fn locked_broker(ctx: &Ctx, change: &mut Change) -> Result<String, Stop> {
    let id = ctx.id("broker_id")?.to_owned();
    let open: Option<bool> =
        sqlx::query_scalar("SELECT tenant_id IS NULL FROM oe_property_dev_broker WHERE id = $1 FOR UPDATE")
            .bind(&id)
            .fetch_optional(change.db())
            .await?;
    if open == Some(true) { Ok(id) } else { Err(REFUSED) }
}

/// The licence in the path, locked, of the broker in the path.
async fn locked_licence(ctx: &Ctx, change: &mut Change) -> Result<String, Stop> {
    let (broker, id) = (ctx.id("broker_id")?, ctx.id("licence_id")?);
    open_broker(change, broker).await?;
    let found: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_property_dev_broker_licence WHERE id = $1 AND broker_id = $2 FOR UPDATE")
            .bind(id)
            .bind(broker)
            .fetch_optional(change.db())
            .await?;
    found.map(|_| id.to_owned()).ok_or(REFUSED)
}

/// The agreement in the path, locked.
async fn locked_agreement(ctx: &Ctx, change: &mut Change) -> Result<String, Stop> {
    let id = ctx.id("agreement_id")?.to_owned();
    let broker: Option<Id> =
        sqlx::query_scalar("SELECT broker_id FROM oe_property_dev_commission_agreement WHERE id = $1 FOR UPDATE")
            .bind(&id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    open_broker(change, &broker.ok_or(REFUSED)?.0).await?;
    Ok(id)
}

/// One record by the query its read route uses.
pub(crate) async fn stored<T>(change: &mut Change, sql: &'static str, id: &str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    sqlx::query_as(sql).bind(id).fetch_one(change.db()).await.map_err(failed)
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

/// The stored metadata with the sent keys on top.
pub(crate) fn put_meta(update: &mut Update, mut stored: Record, sent: Option<Record>) {
    if let Some(sent) = sent {
        stored.extend(sent);
        update.put("metadata", dumped(stored), "::text::json");
    }
}

// Brokers.

struct NewBroker {
    name: String,
    license: String,
    jurisdiction: String,
    email: String,
    phone: Option<String>,
    commission: Num,
    kyc: String,
    active: bool,
    metadata: Record,
}

impl Input for NewBroker {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("tenant_id", id)?.optional().is_some() {
            return Err(Stop::Forward("Python files this broker under a tenant"));
        }
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            license: fields.get("license_number", stripped(1, 120))?.required()?,
            jurisdiction: fields.get("jurisdiction", capitals(0, 16))?.or(String::new())?,
            email: fields.get("contact_email", stripped(0, 255))?.or(String::new())?,
            phone: fields.get("contact_phone", stripped(0, 40))?.optional(),
            commission: fields.get("default_commission_pct", percent)?.or(Num::ZERO)?,
            kyc: fields.get("kyc_status", choice(&KYC))?.or("pending".into())?,
            active: fields.get("active", flag)?.or(true)?,
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

async fn create_broker(_: Ctx, _: Principal, new: NewBroker, mut change: Change) -> Result<Written, Stop> {
    let taken: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_property_dev_broker WHERE license_number = $1 AND tenant_id IS NULL)",
    )
    .bind(&new.license)
    .fetch_one(change.db())
    .await?;
    if taken {
        return Err(REFUSED);
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_broker (id, created_at, updated_at, tenant_id, name, license_number, \
         jurisdiction, contact_email, contact_phone, default_commission_pct, kyc_status, kyc_verified_at, active, \
         metadata) \
         SELECT $1, t, t, NULL, $2, $3, $4, $5, $6, $7::text::numeric, $8, NULL, $9, $10::text::json \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.name)
    .bind(&new.license)
    .bind(&new.jurisdiction)
    .bind(&new.email)
    .bind(&new.phone)
    .bind(new.commission.to_string())
    .bind(&new.kyc)
    .bind(new.active)
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let mut row: BrokerResponse = stored(&mut change, BROKER, &id).await?;
    // The answer shows the digits that were sent.
    row.default_commission_pct = amounted(new.commission)?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

struct BrokerChange {
    name: Option<String>,
    license: Option<String>,
    jurisdiction: Option<String>,
    email: Option<String>,
    phone: Option<Option<String>>,
    commission: Option<Num>,
    kyc: Option<String>,
    active: Option<bool>,
    metadata: Option<Record>,
}

impl Input for BrokerChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", stripped(1, 255))?)?,
            license: filled(fields.get("license_number", stripped(1, 120))?)?,
            jurisdiction: filled(fields.get("jurisdiction", capitals(0, 16))?)?,
            email: filled(fields.get("contact_email", stripped(0, 255))?)?,
            phone: fields.get("contact_phone", stripped(0, 40))?.sent(),
            commission: filled(fields.get("default_commission_pct", percent)?)?,
            kyc: filled(fields.get("kyc_status", choice(&KYC))?)?,
            active: filled(fields.get("active", flag)?)?,
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

async fn update_broker(ctx: Ctx, _: Principal, sent: BrokerChange, mut change: Change) -> Result<Written, Stop> {
    let id = locked_broker(&ctx, &mut change).await?;
    let before: BrokerResponse = stored(&mut change, BROKER, &id).await?;
    let mut update = Update::new(BROKERS);
    put(&mut update, "name", sent.name, "");
    put(&mut update, "license_number", sent.license, "");
    put(&mut update, "jurisdiction", sent.jurisdiction, "");
    put(&mut update, "contact_email", sent.email, "");
    put(&mut update, "contact_phone", sent.phone, "");
    put(&mut update, "default_commission_pct", sent.commission.map(|number| number.to_string()), "::text::numeric");
    put(&mut update, "kyc_status", sent.kyc, "");
    put(&mut update, "active", sent.active, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<BrokerResponse>(change, update, BROKER, &id).await
}

/// The licences, agreements and commissions of the broker go with it, by their foreign keys.
async fn delete_broker(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked_broker(&ctx, &mut change).await?;
    sqlx::query("DELETE FROM oe_property_dev_broker WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

async fn verify_broker_kyc(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked_broker(&ctx, &mut change).await?;
    sqlx::query(
        "UPDATE oe_property_dev_broker SET kyc_status = 'verified', kyc_verified_at = t, updated_at = t \
         FROM clock_timestamp() t WHERE id = $1 AND kyc_status <> 'verified'",
    )
    .bind(&id)
    .execute(change.db())
    .await?;
    let row: BrokerResponse = stored(&mut change, BROKER, &id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

// Licences.

/// Days are written alike, so their texts are in the order of the days.
fn ordered(from: Option<&String>, to: Option<&String>) -> Result<(), Stop> {
    match (from, to) {
        (Some(from), Some(to)) if to < from => Err(REFUSED),
        _ => Ok(()),
    }
}

struct NewLicence {
    authority: String,
    number: String,
    from: Option<String>,
    to: Option<String>,
    status: String,
    metadata: Record,
}

impl Input for NewLicence {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let new = Self {
            authority: fields.get("authority_code", capitals(1, 40))?.required()?,
            number: fields.get("licence_number", stripped(1, 120))?.required()?,
            from: fields.get("valid_from", date)?.optional(),
            to: fields.get("valid_to", date)?.optional(),
            status: fields.get("status", choice(&LICENCE_STATUSES))?.or("active".into())?,
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        };
        ordered(new.from.as_ref(), new.to.as_ref())?;
        Ok(new)
    }
}

/// A second licence with the same number stops at the unique key, and Python refuses it.
async fn create_broker_licence(ctx: Ctx, _: Principal, new: NewLicence, mut change: Change) -> Result<Written, Stop> {
    let broker = ctx.id("broker_id")?;
    open_broker(&mut change, broker).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_broker_licence (id, created_at, updated_at, broker_id, authority_code, \
         licence_number, valid_from, valid_to, status, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5::text::date, $6::text::date, $7, $8::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(broker)
    .bind(&new.authority)
    .bind(&new.number)
    .bind(&new.from)
    .bind(&new.to)
    .bind(&new.status)
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let row: BrokerLicenceResponse = stored(&mut change, LICENCE, &id).await?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

struct LicenceChange {
    authority: Option<String>,
    number: Option<String>,
    from: Option<Option<String>>,
    to: Option<Option<String>>,
    status: Option<String>,
    metadata: Option<Record>,
}

impl Input for LicenceChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            authority: filled(fields.get("authority_code", capitals(1, 40))?)?,
            number: filled(fields.get("licence_number", stripped(1, 120))?)?,
            from: fields.get("valid_from", date)?.sent(),
            to: fields.get("valid_to", date)?.sent(),
            status: filled(fields.get("status", choice(&LICENCE_STATUSES))?)?,
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

async fn update_broker_licence(
    ctx: Ctx,
    _: Principal,
    sent: LicenceChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = locked_licence(&ctx, &mut change).await?;
    let before: BrokerLicenceResponse = stored(&mut change, LICENCE, &id).await?;
    let from = sent.from.as_ref().unwrap_or(&before.valid_from);
    ordered(from.as_ref(), sent.to.as_ref().unwrap_or(&before.valid_to).as_ref())?;
    let mut update = Update::new(LICENCES);
    put(&mut update, "authority_code", sent.authority, "");
    put(&mut update, "licence_number", sent.number, "");
    put(&mut update, "valid_from", sent.from, "::text::date");
    put(&mut update, "valid_to", sent.to, "::text::date");
    put(&mut update, "status", sent.status, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<BrokerLicenceResponse>(change, update, LICENCE, &id).await
}

async fn delete_broker_licence(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked_licence(&ctx, &mut change).await?;
    sqlx::query("DELETE FROM oe_property_dev_broker_licence WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

// Commission agreements.

struct NewAgreement {
    broker: String,
    development: Option<String>,
    plots: Option<Vec<String>>,
    kind: String,
    structure: Record,
    trigger: String,
    terms: String,
    withheld: Num,
    currency: String,
    from: String,
    to: Option<String>,
    status: String,
    metadata: Record,
}

impl Input for NewAgreement {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let new = Self {
            broker: fields.get("broker_id", id)?.required()?,
            development: fields.get("development_id", id)?.optional(),
            plots: fields.get("specific_plot_ids", list(0, 10_000, id))?.optional(),
            kind: fields.get("structure_type", choice(&STRUCTURES))?.required()?,
            structure: fields.get("structure", meta)?.or(Record::new())?,
            trigger: fields.get("accrual_trigger", choice(&TRIGGERS))?.or("spa_signed".into())?,
            terms: fields.get("payout_terms", choice(&TERMS))?.or("net30".into())?,
            withheld: fields.get("withholding_tax_pct", percent)?.or(Num::ZERO)?,
            currency: fields.get("currency", capitals(3, 8))?.required()?,
            from: fields.get("effective_from", dated)?.required()?,
            to: fields.get("effective_to", dated)?.optional(),
            status: fields.get("status", choice(&STATUSES))?.or("draft".into())?,
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        };
        if !sound(&new.kind, &new.structure) {
            return Err(REFUSED);
        }
        ordered(Some(&new.from), new.to.as_ref())?;
        Ok(new)
    }
}

async fn create_commission_agreement(
    _: Ctx,
    _: Principal,
    new: NewAgreement,
    mut change: Change,
) -> Result<Written, Stop> {
    open_broker(&mut change, &new.broker).await?;
    // A development that is not on file stops at the foreign key, and Python says so.
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_commission_agreement (id, created_at, updated_at, broker_id, development_id, \
         specific_plot_ids, structure_type, structure, accrual_trigger, payout_terms, withholding_tax_pct, currency, \
         effective_from, effective_to, status, metadata) \
         SELECT $1, t, t, $2, $3, $4::text::json, $5, $6::text::json, $7, $8, $9::text::numeric, $10, $11, $12, $13, \
         $14::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.broker)
    .bind(&new.development)
    .bind(plots(new.plots.filter(|ids| !ids.is_empty())))
    .bind(&new.kind)
    .bind(dumped(new.structure.clone()))
    .bind(&new.trigger)
    .bind(&new.terms)
    .bind(new.withheld.to_string())
    .bind(&new.currency)
    .bind(&new.from)
    .bind(&new.to)
    .bind(&new.status)
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let mut row: CommissionAgreementResponse = stored(&mut change, AGREEMENT, &id).await?;
    row.withholding_tax_pct = amounted(new.withheld)?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.ordered_as(&new.structure)?.created();
    Ok(done(change, reply))
}

struct AgreementChange {
    development: Option<Option<String>>,
    plots: Option<Option<Vec<String>>>,
    kind: Option<String>,
    structure: Option<Record>,
    trigger: Option<String>,
    terms: Option<String>,
    withheld: Option<Num>,
    currency: Option<String>,
    from: Option<String>,
    to: Option<Option<String>>,
    status: Option<String>,
    metadata: Option<Record>,
}

impl Input for AgreementChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            development: fields.get("development_id", id)?.sent(),
            plots: fields.get("specific_plot_ids", list(0, 10_000, id))?.sent(),
            kind: filled(fields.get("structure_type", choice(&STRUCTURES))?)?,
            structure: filled(fields.get("structure", meta)?)?,
            trigger: filled(fields.get("accrual_trigger", choice(&TRIGGERS))?)?,
            terms: filled(fields.get("payout_terms", choice(&TERMS))?)?,
            withheld: filled(fields.get("withholding_tax_pct", percent)?)?,
            currency: filled(fields.get("currency", capitals(3, 8))?)?,
            from: filled(fields.get("effective_from", dated)?)?,
            to: fields.get("effective_to", dated)?.sent(),
            status: filled(fields.get("status", choice(&STATUSES))?)?,
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

/// Python checks neither the shape of a new structure nor the order of the days here.
async fn update_commission_agreement(
    ctx: Ctx,
    _: Principal,
    sent: AgreementChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = locked_agreement(&ctx, &mut change).await?;
    let before: CommissionAgreementResponse = stored(&mut change, AGREEMENT, &id).await?;
    let mut update = Update::new(AGREEMENTS);
    put(&mut update, "development_id", sent.development, "");
    put(&mut update, "specific_plot_ids", sent.plots.map(plots), "::text::json");
    put(&mut update, "structure_type", sent.kind, "");
    put(&mut update, "structure", sent.structure.map(dumped), "::text::json");
    put(&mut update, "accrual_trigger", sent.trigger, "");
    put(&mut update, "payout_terms", sent.terms, "");
    put(&mut update, "withholding_tax_pct", sent.withheld.map(|number| number.to_string()), "::text::numeric");
    put(&mut update, "currency", sent.currency, "");
    put(&mut update, "effective_from", sent.from, "");
    put(&mut update, "effective_to", sent.to, "");
    put(&mut update, "status", sent.status, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<CommissionAgreementResponse>(change, update, AGREEMENT, &id).await
}

/// The commissions of the agreement go with it, by their foreign key.
async fn delete_commission_agreement(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked_agreement(&ctx, &mut change).await?;
    sqlx::query("DELETE FROM oe_property_dev_commission_agreement WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn a_structure_is_checked_by_its_type() {
        let sound = |kind, structure: Value| sound(kind, structure.as_object().unwrap());
        assert!(sound("flat", json!({"amount": "5000", "currency": "EUR"})));
        assert!(!sound("flat", json!({"amount": -1, "currency": "EUR"})));
        assert!(!sound("flat", json!({"amount": 1, "currency": "EURO"})));
        assert!(sound("percent", json!({"pct": 100})) && !sound("percent", json!({"pct": "100.01"})));
        assert!(sound("ladder", json!({"tiers": [{"threshold": 0, "pct": 2.5}, {}]})));
        assert!(!sound("ladder", json!({"tiers": []})) && !sound("ladder", json!({"tiers": [1]})));
    }

    #[test]
    fn a_window_ends_after_it_starts() {
        let ordered = |from: &str, to: &str| ordered(Some(&from.to_owned()), Some(&to.to_owned())).is_ok();
        assert!(ordered("2026-01-31", "2026-01-31") && !ordered("2026-02-01", "2026-01-31"));
    }

    #[test]
    fn a_list_of_plots_is_kept_or_null() {
        assert_eq!(plots(None), "null");
        assert_eq!(plots(Some(vec!["a".into(), "b".into()])), r#"["a", "b"]"#);
    }
}
