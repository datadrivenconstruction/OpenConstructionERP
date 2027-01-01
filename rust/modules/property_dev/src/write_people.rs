//! Buyers and leads: added, changed and removed, with the contact that mirrors them.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Reply, State, Stop, Update, Written, ask,
    body::{id, stripped},
    json, new_id,
    num::Num,
    stored::{Id, Record, failed},
    text::py_strip,
};
use serde_json::Value;

use crate::{
    allowed,
    common::*,
    of, record,
    records::*,
    registers::{BUYER, LEAD},
};

const BUYER_STATUSES: [&str; 5] = ["lead", "reserved", "contracted", "completed", "cancelled"];
pub(crate) const LEAD_STATUSES: [&str; 9] = [
    "new",
    "qualified",
    "viewing_scheduled",
    "visited",
    "quotation_sent",
    "negotiating",
    "converted",
    "lost",
    "disqualified",
];
pub(crate) const LEAD_SOURCES: [&str; 6] = ["web_form", "walk_in", "broker", "referral", "portal", "other"];
const TAG: &str = "property_dev_buyer";

/// What keeps a buyer in the register: a party to a contract past draft, a locked selection or a
/// warranty claim.
const HELD_BUYER: &str = "SELECT EXISTS (SELECT 1 FROM oe_property_dev_contract_party p \
     JOIN oe_property_dev_sales_contract s ON s.id = p.sales_contract_id \
     WHERE p.buyer_id = $1 AND s.status <> 'draft') \
     OR EXISTS (SELECT 1 FROM oe_property_dev_buyer_selection WHERE buyer_id = $1 AND status = 'locked') \
     OR EXISTS (SELECT 1 FROM oe_property_dev_warranty_claim WHERE buyer_id = $1)";

pub fn declare(module: Module) -> Module {
    let owned = "property_dev.owner_scoped_delete";
    module
        .write_body(
            "create_buyer",
            Method::POST,
            "/api/v1/property-dev/buyers/",
            Access::Permission("property_dev.create"),
            State::On,
            create_buyer,
        )
        .write_body(
            "update_buyer",
            Method::PATCH,
            "/api/v1/property-dev/buyers/{b_id}",
            record("property_dev.update"),
            State::On,
            update_buyer,
        )
        .write(
            "delete_buyer",
            Method::DELETE,
            "/api/v1/property-dev/buyers/{b_id}",
            record(owned),
            State::On,
            delete_buyer,
        )
        .write_body(
            "update_lead",
            Method::PATCH,
            "/api/v1/property-dev/leads/{lead_id}",
            record("property_dev.lead.update"),
            State::On,
            update_lead,
        )
        .write(
            "delete_lead",
            Method::DELETE,
            "/api/v1/property-dev/leads/{lead_id}",
            record("property_dev.lead.delete"),
            State::On,
            delete_lead,
        )
}

// The contact of a person.

/// The address as contacts are matched by it. Beyond ASCII the database may fold it otherwise.
fn address(email: &str) -> Result<String, Stop> {
    let bare = py_strip(email);
    if bare.is_ascii() { Ok(bare.to_ascii_lowercase()) } else { Err(Stop::Forward("an address beyond ASCII")) }
}

/// `_split_full_name`
fn split_name(full: &str) -> (Option<String>, Option<String>) {
    let parts: Vec<&str> = full.split_whitespace().collect();
    match parts.split_last() {
        None => (None, None),
        Some((only, [])) => (Some((*only).to_owned()), None),
        Some((last, rest)) => (Some(rest.join(" ")), Some((*last).to_owned())),
    }
}

#[derive(sqlx::FromRow)]
struct Contact {
    primary_email: Option<String>,
    primary_phone: Option<String>,
    first_name: Option<String>,
    last_name: Option<String>,
    module_tags: String,
}

const CONTACT: &str = "SELECT primary_email, primary_phone, first_name, last_name, \
     module_tags::text AS module_tags FROM oe_contacts_contact WHERE id = $1 FOR UPDATE";

async fn contact_at(change: &mut Change, id: &str) -> Result<Option<Contact>, Stop> {
    sqlx::query_as(CONTACT).bind(id).fetch_optional(change.db()).await.map_err(failed)
}

fn blank(value: Option<&String>) -> bool {
    value.is_none_or(String::is_empty)
}

/// `ensure_contact_for_person`: the contact of this address among those of the caller, or a new one.
pub(crate) async fn contact_for(
    change: &mut Change,
    name: &str,
    email: &str,
    phone: Option<&str>,
    caller: &str,
    (kind, tag): (&'static str, &'static str),
) -> Result<String, Stop> {
    let email = address(email)?;
    let phone = phone.filter(|phone| !phone.is_empty());
    let found: Option<Id> = if email.is_empty() {
        None
    } else {
        sqlx::query_scalar(
            "SELECT id FROM oe_contacts_contact WHERE lower(primary_email) = $1 AND is_active \
             AND (tenant_id = $2 OR created_by = $2) ORDER BY created_at DESC LIMIT 1",
        )
        .bind(&email)
        .bind(caller)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
    };
    let (first, last) = split_name(name);
    let Some(found) = found else {
        let id = new_id();
        let tags = json::dumps(&Value::Array(vec![Value::String(tag.to_owned())]));
        sqlx::query(
            "INSERT INTO oe_contacts_contact (id, created_at, updated_at, contact_type, is_platform_user, \
             first_name, last_name, primary_email, primary_phone, certifications, insurance, is_active, \
             module_tags, custom_properties, tenant_id, created_by, metadata) \
             SELECT $1, t, t, $8, FALSE, $2, $3, $4, $5, '[]'::json, '[]'::json, TRUE, $6::text::json, \
             '{}'::json, $7, $7, '{}'::json FROM clock_timestamp() t",
        )
        .bind(&id)
        .bind(first)
        .bind(last)
        .bind((!email.is_empty()).then_some(email))
        .bind(phone)
        .bind(tags)
        .bind(caller)
        .bind(kind)
        .execute(change.db())
        .await?;
        return Ok(id);
    };
    let contact = contact_at(change, &found.0).await?.ok_or(REFUSED)?;
    let mut update = Update::new("oe_contacts_contact");
    let tags: Option<Vec<String>> =
        serde_json::from_str(&contact.module_tags).map_err(|_| Stop::Forward("tags that are no list of texts"))?;
    let mut tags = tags.unwrap_or_default();
    if !tags.iter().any(|known| known == tag) {
        tags.push(tag.to_owned());
        let tags = Value::Array(tags.into_iter().map(Value::String).collect());
        update.put("module_tags", json::dumps(&tags), "::text::json");
    }
    if blank(contact.first_name.as_ref()) && blank(contact.last_name.as_ref()) && !name.is_empty() {
        update.set("first_name", &contact.first_name, first);
        update.set("last_name", &contact.last_name, last);
    }
    if let Some(phone) = phone.filter(|_| blank(contact.primary_phone.as_ref())) {
        update.put("primary_phone", phone.to_owned(), "");
    }
    update.run(&found.0, change.db()).await?;
    Ok(found.0)
}

/// What a buyer or a lead says about a person.
struct Person<'a> {
    contact: &'a str,
    name: &'a str,
    email: &'a str,
    phone: Option<&'a str>,
}

/// `mirror_buyer_fields_to_contact` and its twin for leads.
async fn mirror(change: &mut Change, person: Person<'_>) -> Result<(), Stop> {
    let Some(contact) = contact_at(change, person.contact).await? else { return Ok(()) };
    let mut update = Update::new("oe_contacts_contact");
    let email = address(person.email)?;
    if !email.is_empty() && contact.primary_email.as_deref() != Some(email.as_str()) {
        let taken: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_contacts_contact WHERE primary_email = $1 AND is_active AND id <> $2)",
        )
        .bind(&email)
        .bind(person.contact)
        .fetch_one(change.db())
        .await?;
        if !taken {
            update.put("primary_email", email, "");
        }
    }
    if let Some(phone) = person.phone {
        let phone = (!phone.is_empty()).then(|| phone.to_owned());
        update.set("primary_phone", &contact.primary_phone, phone);
    }
    if !person.name.is_empty() {
        let (first, last) = (contact.first_name.as_deref(), contact.last_name.as_deref());
        let joined = [first.unwrap_or_default(), last.unwrap_or_default()]
            .into_iter()
            .filter(|part| !part.is_empty())
            .collect::<Vec<_>>()
            .join(" ");
        if py_strip(&joined) != py_strip(person.name) {
            let (first, last) = split_name(person.name);
            update.set("first_name", &contact.first_name, first);
            update.set("last_name", &contact.last_name, last);
        }
    }
    update.run(person.contact, change.db()).await?;
    Ok(())
}

// Buyers.

struct NewBuyer {
    development: String,
    plot: Option<String>,
    name: String,
    email: String,
    phone: Option<String>,
    language: String,
    status: String,
    value: Num,
    currency: String,
    metadata: Record,
}

impl Input for NewBuyer {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("portal_user_id", id)?.optional().is_some() {
            return Err(Stop::Forward("a portal sign-in is Python's to give"));
        }
        Ok(Self {
            development: fields.get("development_id", id)?.required()?,
            plot: fields.get("plot_id", id)?.optional(),
            name: fields.get("full_name", words(255))?.or(String::new())?,
            email: fields.get("email", words(255))?.or(String::new())?,
            phone: fields.get("phone", words(40))?.optional(),
            language: fields.get("language", words(10))?.or("en".into())?,
            status: fields.get("status", choice(&BUYER_STATUSES))?.or("lead".into())?,
            value: fields.get("contract_value", price(18, 2))?.or(Num::ZERO)?,
            currency: fields.get("currency", words(8))?.or(String::new())?,
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

async fn create_buyer(ctx: Ctx, user: Principal, new: NewBuyer, mut change: Change) -> Result<Written, Stop> {
    let sync = ask::flag(&ctx, "sync_to_contacts")?.unwrap_or(true);
    allowed(&ctx, &user, of::DEVELOPMENT, &new.development).await?;
    if let Some(plot) = &new.plot {
        allowed(&ctx, &user, of::PLOT, plot).await?;
    }
    let contact = if sync && !(new.email.is_empty() && new.name.is_empty()) {
        Some(contact_for(&mut change, &new.name, &new.email, new.phone.as_deref(), &user.id, ("customer", TAG)).await?)
    } else {
        None
    };
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_buyer (id, created_at, updated_at, development_id, plot_id, \
         full_name, email, phone, language, status, contract_value, currency, deposit_amount, deposit_forfeited, \
         deposit_refunded, jurisdiction, cancelled_reason, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::numeric, $10, 0, 0, 0, '', '', \
         $11::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.development)
    .bind(&new.plot)
    .bind(&new.name)
    .bind(&new.email)
    .bind(&new.phone)
    .bind(&new.language)
    .bind(&new.status)
    .bind(new.value.to_string())
    .bind(&new.currency)
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    if let Some(contact) = &contact {
        sqlx::query("UPDATE oe_property_dev_buyer SET contact_id = $2, updated_at = clock_timestamp() WHERE id = $1")
            .bind(&id)
            .bind(contact)
            .execute(change.db())
            .await?;
    }
    let mut row: BuyerResponse = stored(&mut change, BUYER, &id).await?;
    row.contract_value = amounted(new.value)?;
    row.deposit_amount = amounted(Num::ZERO)?;
    row.deposit_forfeited = amounted(Num::ZERO)?;
    row.deposit_refunded = amounted(Num::ZERO)?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

struct BuyerChange {
    plot: Option<Option<String>>,
    name: Option<String>,
    email: Option<String>,
    phone: Option<Option<String>>,
    language: Option<String>,
    status: Option<String>,
    value: Option<Num>,
    currency: Option<String>,
    signed: Option<Option<String>>,
    paid: Option<Option<String>>,
    freeze: Option<Option<String>>,
    deposit: Option<Num>,
    jurisdiction: Option<String>,
    metadata: Option<Record>,
}

impl Input for BuyerChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("portal_user_id", id)?.sent().is_some() {
            return Err(Stop::Forward("a portal sign-in is Python's to give"));
        }
        let currency = filled(fields.get("currency", words(8))?)?;
        if currency.as_ref().is_some_and(|code| !code.is_empty() && code.chars().count() != 3) {
            return Err(REFUSED);
        }
        Ok(Self {
            plot: fields.get("plot_id", id)?.sent(),
            name: filled(fields.get("full_name", words(255))?)?,
            email: filled(fields.get("email", words(255))?)?,
            phone: fields.get("phone", words(40))?.sent(),
            language: filled(fields.get("language", words(10))?)?,
            status: filled(fields.get("status", choice(&BUYER_STATUSES))?)?,
            value: filled(fields.get("contract_value", price(18, 2))?)?,
            currency,
            signed: fields.get("contract_signed_at", dated)?.sent(),
            paid: fields.get("deposit_paid_at", dated)?.sent(),
            freeze: fields.get("freeze_deadline", dated)?.sent(),
            deposit: filled(fields.get("deposit_amount", price(18, 2))?)?,
            jurisdiction: filled(fields.get("jurisdiction", capitals(0, 8))?)?,
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

/// `_BUYER_TRANSITIONS`.
fn buyer_may_become(current: &str, next: &str) -> bool {
    let allowed: &[&str] = match current {
        "lead" => &["reserved", "cancelled"],
        "reserved" => &["contracted", "cancelled", "lead"],
        "contracted" => &["completed", "cancelled"],
        _ => &[],
    };
    current == next || allowed.contains(&next)
}

async fn update_buyer(ctx: Ctx, user: Principal, sent: BuyerChange, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "b_id", of::BUYER).await?;
    hold(&mut change, lock!("oe_property_dev_buyer"), id).await?;
    let before: BuyerResponse = stored(&mut change, BUYER, id).await?;
    if sent.status.as_deref().is_some_and(|next| !buyer_may_become(&before.status, next)) {
        return Err(REFUSED);
    }
    if let Some(Some(plot)) = &sent.plot {
        let of_same: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_property_dev_plot WHERE id = $1 AND development_id = $2)",
        )
        .bind(plot)
        .bind(&before.development_id.0)
        .fetch_one(change.db())
        .await?;
        if !of_same {
            return Err(REFUSED);
        }
    }
    let person = sent.name.is_some() || sent.email.is_some() || sent.phone.is_some();
    let mut update = Update::new("oe_property_dev_buyer");
    put(&mut update, "plot_id", sent.plot, "");
    put(&mut update, "full_name", sent.name, "");
    put(&mut update, "email", sent.email, "");
    put(&mut update, "phone", sent.phone, "");
    put(&mut update, "language", sent.language, "");
    put(&mut update, "status", sent.status, "");
    put(&mut update, "contract_value", text_of(sent.value), "::text::numeric");
    put(&mut update, "currency", sent.currency, "");
    put(&mut update, "contract_signed_at", sent.signed, "");
    put(&mut update, "deposit_paid_at", sent.paid, "");
    put(&mut update, "freeze_deadline", sent.freeze, "");
    put(&mut update, "deposit_amount", text_of(sent.deposit), "::text::numeric");
    put(&mut update, "jurisdiction", sent.jurisdiction, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    update.run(id, change.db()).await?;
    let row: BuyerResponse = stored(&mut change, BUYER, id).await?;
    if let Some(contact) = row.contact_id.as_ref().filter(|_| person) {
        let person =
            Person { contact: &contact.0, name: &row.full_name, email: &row.email, phone: row.phone.as_deref() };
        mirror(&mut change, person).await?;
    }
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

async fn delete_buyer(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "b_id", of::BUYER).await?;
    hold(&mut change, lock!("oe_property_dev_buyer"), id).await?;
    if says(&mut change, HELD_BUYER, id).await? {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_property_dev_buyer WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

// Leads. One of no development is Python's: the check below does not find it.

/// `_strict_currency_validator`
pub(crate) fn iso_currency(value: &Value) -> Option<String> {
    let text = stripped(0, 8)(value)?;
    let code = text.len() == 3 && text.bytes().all(|byte| byte.is_ascii_alphabetic());
    (text.is_empty() || code).then(|| text.to_ascii_uppercase())
}

pub(crate) fn score(value: &Value) -> Option<Num> {
    price(5, 2)(value).filter(|_| around(100, 5, 2)(value).is_some())
}

struct LeadChange {
    development: Option<Option<String>>,
    source: Option<String>,
    score: Option<Num>,
    agent: Option<Option<String>>,
    status: Option<String>,
    stage: Option<Option<String>>,
    name: Option<String>,
    email: Option<String>,
    phone: Option<Option<String>>,
    language: Option<String>,
    least: Option<Option<Num>>,
    most: Option<Option<Num>>,
    currency: Option<String>,
    house_type: Option<Option<String>>,
    notes: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for LeadChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            development: fields.get("development_id", id)?.sent(),
            source: filled(fields.get("source", choice(&LEAD_SOURCES))?)?,
            score: filled(fields.get("lead_score", score)?)?,
            agent: fields.get("assigned_agent_user_id", id)?.sent(),
            status: filled(fields.get("status", choice(&LEAD_STATUSES))?)?,
            stage: fields.get("nurture_stage", words(usize::MAX))?.sent(),
            name: filled(fields.get("full_name", words(255))?)?,
            email: filled(fields.get("email", words(255))?)?,
            phone: fields.get("phone", words(40))?.sent(),
            language: filled(fields.get("language", words(10))?)?,
            least: fields.get("budget_min", price(15, 2))?.sent(),
            most: fields.get("budget_max", price(15, 2))?.sent(),
            currency: filled(fields.get("currency", iso_currency)?)?,
            house_type: fields.get("preferred_house_type_id", id)?.sent(),
            notes: fields.get("notes", words(usize::MAX))?.sent(),
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

/// `_LEAD_TRANSITIONS`.
fn lead_may_become(current: &str, next: &str) -> bool {
    let allowed: &[&str] = match current {
        "new" => &["qualified", "lost", "disqualified"],
        "qualified" => &["viewing_scheduled", "quotation_sent", "negotiating", "lost", "disqualified"],
        "viewing_scheduled" => &["visited", "lost", "disqualified"],
        "visited" => &["quotation_sent", "negotiating", "converted", "lost", "disqualified"],
        "quotation_sent" => &["negotiating", "converted", "lost"],
        "negotiating" => &["quotation_sent", "converted", "lost"],
        _ => &[],
    };
    current == next || allowed.contains(&next)
}

async fn update_lead(ctx: Ctx, user: Principal, sent: LeadChange, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "lead_id", of::LEAD).await?;
    // Python does not check the development a lead is moved to. One of others is left to it.
    if let Some(Some(development)) = &sent.development {
        allowed(&ctx, &user, of::DEVELOPMENT, development).await?;
    }
    hold(&mut change, lock!("oe_property_dev_lead"), id).await?;
    let before: LeadResponse = stored(&mut change, LEAD, id).await?;
    if sent.status.as_deref().is_some_and(|next| !lead_may_become(&before.status, next)) {
        return Err(REFUSED);
    }
    let person = sent.name.is_some() || sent.email.is_some() || sent.phone.is_some();
    let number = |value: Option<Option<Num>>| value.map(text_of);
    let mut update = Update::new("oe_property_dev_lead");
    put(&mut update, "development_id", sent.development, "");
    put(&mut update, "source", sent.source, "");
    put(&mut update, "lead_score", text_of(sent.score), "::text::numeric");
    put(&mut update, "assigned_agent_user_id", sent.agent, "");
    put(&mut update, "status", sent.status, "");
    put(&mut update, "nurture_stage", sent.stage, "");
    put(&mut update, "full_name", sent.name, "");
    put(&mut update, "email", sent.email, "");
    put(&mut update, "phone", sent.phone, "");
    put(&mut update, "language", sent.language, "");
    put(&mut update, "budget_min", number(sent.least), "::text::numeric");
    put(&mut update, "budget_max", number(sent.most), "::text::numeric");
    put(&mut update, "currency", sent.currency, "");
    put(&mut update, "preferred_house_type_id", sent.house_type, "");
    put(&mut update, "notes", sent.notes, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    update.run(id, change.db()).await?;
    let row: LeadResponse = stored(&mut change, LEAD, id).await?;
    if let Some(contact) = row.contact_id.as_ref().filter(|_| person) {
        let person =
            Person { contact: &contact.0, name: &row.full_name, email: &row.email, phone: row.phone.as_deref() };
        mirror(&mut change, person).await?;
    }
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

async fn delete_lead(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "lead_id", of::LEAD).await?;
    remove(change, lock!("oe_property_dev_lead"), "DELETE FROM oe_property_dev_lead WHERE id = $1", id).await
}
