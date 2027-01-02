//! What the office keeps about firms and subcontracts: removal, contacts, coordinates, deduction
//! terms and the list of required documents.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Money, Principal, Refusal, Reply, State, Stop, Update, Written,
    body::{amount, flag, id, list, one_of, stripped, text, whole},
    contact_book::contact_for,
    json::dumps,
    new_id,
    num::Num,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Value, json};

use crate::{
    Agreement, agreements, certified,
    generated::{SubcontractorContactResponse, subcontractor_contact_response},
    of_agreement,
    write::{done, exact_decimal, filled, missing, not_above, object},
};

const UPDATE: &str = "subcontractors.update";
const DELETE: &str = "subcontractors.delete";
const DOCUMENTS: &str = "subcontractors.configure_documents";
const DISMISSED: &str = "unlinked_twin_dismissed";

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "a firm belongs to no project, and the handler checks a subcontract",
    };
    module
        .write(
            "delete_agreement",
            Method::DELETE,
            "/api/v1/subcontractors/agreements/{agreement_id}",
            of(DELETE),
            State::On,
            delete_agreement,
        )
        .write(
            "delete_subcontractor",
            Method::DELETE,
            "/api/v1/subcontractors/subcontractors/{sub_id}",
            of(DELETE),
            State::On,
            delete_subcontractor,
        )
        .write_body(
            "dismiss_unlinked_twin",
            Method::POST,
            "/api/v1/subcontractors/agreements/{agreement_id}/dismiss-twin/",
            of(UPDATE),
            State::On,
            dismiss_twin,
        )
        .write_body(
            "create_subcontractor_contact",
            Method::POST,
            "/api/v1/subcontractors/contacts/",
            of(UPDATE),
            State::On,
            create_contact,
        )
        .write_body(
            "update_subcontractor_contact",
            Method::PATCH,
            "/api/v1/subcontractors/contacts/{contact_id}",
            of(UPDATE),
            State::On,
            update_contact,
        )
        .write_body(
            "put_firm_location",
            Method::PUT,
            "/api/v1/subcontractors/subcontractors/{sub_id}/location",
            of(UPDATE),
            State::On,
            put_location,
        )
        .write_body(
            "put_agreement_terms",
            Method::PUT,
            "/api/v1/subcontractors/agreements/{agreement_id}/terms",
            of(UPDATE),
            State::On,
            put_terms,
        )
        .write_body(
            "put_document_policy",
            Method::PUT,
            "/api/v1/subcontractors/document-policy",
            Access::Permission(DOCUMENTS),
            State::On,
            put_policy,
        )
}

async fn delete_agreement(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("agreement_id")?;
    of_agreement(&ctx, &user, id).await?;
    sqlx::query("SELECT id FROM oe_subcontractors_agreement WHERE id = $1 FOR UPDATE")
        .bind(id)
        .execute(change.db())
        .await?;
    let (payments, ledger): (i64, i64) = sqlx::query_as(
        "SELECT (SELECT count(*) FROM oe_subcontractors_payment_application WHERE agreement_id = $1), \
         (SELECT count(*) FROM oe_subcontractors_retention_ledger WHERE agreement_id = $1)",
    )
    .bind(id)
    .fetch_one(change.db())
    .await?;
    if payments > 0 || ledger > 0 {
        let detail = format!(
            "This agreement holds {payments} payment application(s) and {ledger} retention entry(ies) and \
             cannot be deleted, because they would go with it. Close it through its status (completed or \
             terminated) instead."
        );
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    sqlx::query("DELETE FROM oe_subcontractors_agreement WHERE id = $1").bind(id).execute(change.db()).await?;
    done(change, Reply::nothing())
}

/// Lock the firm. Python words the refusal of one that is not on file.
async fn lock_firm(change: &mut Change, id: &str) -> Result<(), Stop> {
    let found = sqlx::query("SELECT id FROM oe_subcontractors_subcontractor WHERE id = $1 FOR UPDATE")
        .bind(id)
        .fetch_optional(change.db())
        .await?;
    if found.is_some() { Ok(()) } else { Err(Stop::Forward("Python translates this refusal")) }
}

async fn delete_subcontractor(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("sub_id")?;
    lock_firm(&mut change, id).await?;
    let held: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_subcontractors_agreement WHERE subcontractor_id = $1")
        .bind(id)
        .fetch_one(change.db())
        .await?;
    if held > 0 {
        let detail = format!(
            "This subcontractor holds {held} agreement(s) and cannot be deleted, because the payment \
             applications, retention and ratings behind them would go too. Update the prequalification status \
             instead."
        );
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    sqlx::query("DELETE FROM oe_subcontractors_subcontractor WHERE id = $1").bind(id).execute(change.db()).await?;
    done(change, Reply::nothing())
}

pub struct Twin {
    contract: String,
}

impl Input for Twin {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { contract: fields.get("contract_id", id)?.required()? })
    }
}

async fn dismiss_twin(ctx: Ctx, user: Principal, new: Twin, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("agreement_id")?;
    of_agreement(&ctx, &user, id).await?;
    let stored: Option<String> = sqlx::query_scalar(
        "SELECT COALESCE(NULLIF(metadata::text, 'null'), '{}') FROM oe_subcontractors_agreement \
         WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let stored = stored.ok_or(Stop::Forward("Python translates this refusal"))?;
    let mut metadata = object(&stored)?;
    let mut dismissed = match metadata.get(DISMISSED) {
        None | Some(Value::Null) => Vec::new(),
        Some(Value::Array(items)) if items.iter().all(Value::is_string) => items.clone(),
        Some(_) => return Err(Stop::Forward("a list of another shape")),
    };
    if !dismissed.iter().any(|item| item.as_str() == Some(new.contract.as_str())) {
        dismissed.push(Value::String(new.contract));
        metadata.insert(DISMISSED.to_owned(), Value::Array(dismissed));
        let mut update = Update::new("oe_subcontractors_agreement");
        update.put("metadata", dumps(&Value::Object(metadata)), "::text::json");
        update.run(id, change.db()).await?;
    }
    let mut row: Agreement = sqlx::query_as(agreements!("WHERE a.id = $1 AND $2::text IS NULL"))
        .bind(id)
        .bind(None::<String>)
        .bind(None::<String>)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    row.hakedis_available = certified(&row)?;
    let reply = Reply::json(&row)?;
    done(change, reply)
}

pub struct ContactSets {
    name: Option<String>,
    role: Option<Option<String>>,
    email: Option<Option<String>>,
    phone: Option<Option<String>>,
    primary: Option<bool>,
}

impl Input for ContactSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", stripped(1, 255))?.sent())?,
            role: fields.get("role", stripped(0, 120))?.sent(),
            email: fields.get("email", stripped(0, 255))?.sent(),
            phone: fields.get("phone", stripped(0, 64))?.sent(),
            primary: filled(fields.get("primary", flag)?.sent())?,
        })
    }
}

/// A person as the register of firms keeps them.
#[derive(sqlx::FromRow)]
struct Held {
    name: String,
    email: Option<String>,
    phone: Option<String>,
    contact_id: Option<String>,
}

/// `_link_contact_person`: who stands in the contact book of the caller under this address.
async fn in_book(change: &mut Change, user: &Principal, person: &Held) -> Result<Option<String>, Stop> {
    let Some(email) = person.email.as_deref().filter(|email| !py_strip(email).is_empty()) else { return Ok(None) };
    if person.phone.as_ref().is_some_and(|phone| phone.chars().count() > 50) {
        return Err(Stop::Forward("a number too long for the contact book, which Python then leaves alone"));
    }
    let kind = ("subcontractor", "subcontractor", Some("natural_person"));
    Ok(Some(contact_for(change, &person.name, email, person.phone.as_deref(), &user.id, kind).await?))
}

async fn contact(change: &mut Change, id: &str) -> Result<SubcontractorContactResponse, Stop> {
    sqlx::query_as(concat!(
        "SELECT ",
        subcontractor_contact_response!(),
        "FROM oe_subcontractors_subcontractor_contact t WHERE t.id = $1"
    ))
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)
}

pub struct NewContact {
    firm: String,
    role: Option<String>,
    primary: bool,
    person: Held,
}

impl Input for NewContact {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            firm: fields.get("subcontractor_id", id)?.required()?,
            role: fields.get("role", stripped(0, 120))?.optional(),
            primary: fields.get("primary", flag)?.or(false)?,
            person: Held {
                name: fields.get("name", stripped(1, 255))?.required()?,
                email: fields.get("email", stripped(0, 255))?.optional(),
                phone: fields.get("phone", stripped(0, 64))?.optional(),
                contact_id: None,
            },
        })
    }
}

async fn create_contact(_: Ctx, user: Principal, new: NewContact, mut change: Change) -> Result<Written, Stop> {
    lock_firm(&mut change, &new.firm).await?;
    let (id, linked) = (new_id(), in_book(&mut change, &user, &new.person).await?);
    sqlx::query(
        "INSERT INTO oe_subcontractors_subcontractor_contact (id, created_at, updated_at, subcontractor_id, \
         contact_id, name, role, email, phone, \"primary\") \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.firm)
    .bind(None::<String>)
    .bind(&new.person.name)
    .bind(&new.role)
    .bind(&new.person.email)
    .bind(&new.person.phone)
    .bind(new.primary)
    .execute(change.db())
    .await?;
    // Python saves the person first and links the book entry in a write of its own.
    let mut link = Update::new("oe_subcontractors_subcontractor_contact");
    // The second write happens for a person without an address as well.
    link.put("contact_id", linked, "");
    link.run(&id, change.db()).await?;
    let reply = Reply::json(&contact(&mut change, &id).await?)?.created();
    done(change, reply)
}

async fn update_contact(ctx: Ctx, user: Principal, new: ContactSets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("contact_id")?;
    let held: Option<Held> = sqlx::query_as(
        "SELECT name, email, phone, contact_id::text AS contact_id FROM oe_subcontractors_subcontractor_contact \
          WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let Some(mut person) = held else { return Err(missing("Contact not found")) };
    let addressed = new.email.is_some();
    let mut update = Update::new("oe_subcontractors_subcontractor_contact");
    if let Some(value) = new.name {
        person.name.clone_from(&value);
        update.put("name", value, "");
    }
    if let Some(value) = new.role {
        update.put("role", value, "");
    }
    if let Some(value) = new.email {
        person.email.clone_from(&value);
        update.put("email", value, "");
    }
    if let Some(value) = new.phone {
        person.phone.clone_from(&value);
        update.put("phone", value, "");
    }
    if let Some(value) = new.primary {
        update.put("\"primary\"", value, "");
    }
    // A new address, or a person not yet in the contact book, is looked up there.
    let relink = update.changes() && (addressed || person.contact_id.is_none());
    update.run(id, change.db()).await?;
    if relink {
        let linked = in_book(&mut change, &user, &person).await?;
        let mut link = Update::new("oe_subcontractors_subcontractor_contact");
        link.set("contact_id", &person.contact_id, linked);
        link.run(id, change.db()).await?;
    }
    let reply = Reply::json(&contact(&mut change, id).await?)?;
    done(change, reply)
}

pub struct Point {
    lat: Num,
    lon: Num,
}

/// A bare `Decimal` between two bounds.
fn degrees(most: u128) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        amount(value).filter(|number| number.abs().compare(Num::new(most, 0)).is_ok_and(std::cmp::Ordering::is_le))
    }
}

impl Input for Point {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { lat: fields.get("lat", degrees(90))?.required()?, lon: fields.get("lon", degrees(180))?.required()? })
    }
}

#[derive(Serialize)]
struct Located<'a> {
    subcontractor_id: &'a str,
    has_coordinates: bool,
    lat: String,
    lon: String,
    source: &'a str,
    precision: Option<&'a str>,
    located_at: String,
    reason: Option<&'a str>,
}

async fn put_location(ctx: Ctx, _: Principal, new: Point, mut change: Change) -> Result<Written, Stop> {
    let firm = ctx.id("sub_id")?;
    lock_firm(&mut change, firm).await?;
    let (lat, lon) = (new.lat.to_string(), new.lon.to_string());
    let updated: Option<String> = sqlx::query_scalar(concat!(
        "UPDATE oe_subcontractors_firm_location SET lat = $2::text::numeric, lon = $3::text::numeric, \
         source = 'manual', precision = NULL, address_text = NULL, located_at = clock_timestamp(), \
         updated_at = clock_timestamp() WHERE subcontractor_id = $1 RETURNING ",
        oe_core::moment!("located_at")
    ))
    .bind(firm)
    .bind(&lat)
    .bind(&lon)
    .fetch_optional(change.db())
    .await?;
    let located_at = match updated {
        Some(at) => at,
        None => {
            sqlx::query_scalar(concat!(
                "INSERT INTO oe_subcontractors_firm_location (id, created_at, updated_at, subcontractor_id, lat, \
                 lon, source, located_at) SELECT $4, t, t, $1, $2::text::numeric, $3::text::numeric, 'manual', t \
                 FROM clock_timestamp() t RETURNING ",
                oe_core::moment!("located_at")
            ))
            .bind(firm)
            .bind(&lat)
            .bind(&lon)
            .bind(new_id())
            .fetch_one(change.db())
            .await?
        }
    };
    let reply = Reply::json(&Located {
        subcontractor_id: firm,
        has_coordinates: true,
        lat,
        lon,
        source: "manual",
        precision: None,
        located_at,
        reason: None,
    })?;
    done(change, reply)
}

struct Levy {
    catalogue: Option<String>,
    code: String,
    name: String,
    basis: String,
    percent: Option<Num>,
    fixed: Option<Num>,
    applies_at: String,
    base: String,
}

/// `_PCT` and `_AMT` of the terms. `None` for what Python is to judge.
fn bounded(digits: u32, places: u32, most: u128) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        let number = exact_decimal(digits, places)(value)?;
        not_above(Some(number), most).ok().flatten()
    }
}

fn percent(value: &Value) -> Option<Num> {
    bounded(7, 3, 100)(value)
}

fn levy(value: &Value) -> Option<Levy> {
    let fields = Fields::of(value)?;
    Some(Levy {
        catalogue: fields.get("catalogue_id", id).ok()?.optional(),
        code: fields.get("code", text(1, 60)).ok()?.required().ok()?,
        name: fields.get("name", text(1, 255)).ok()?.required().ok()?,
        basis: fields.get("basis", one_of(&["percent", "fixed"])).ok()?.or("percent".to_owned()).ok()?,
        percent: fields.get("rate_percent", percent).ok()?.optional(),
        fixed: fields.get("fixed_amount", bounded(18, 2, 1_000_000_000_000_000)).ok()?.optional(),
        applies_at: fields
            .get("applies_at", one_of(&["each_invoice", "final_account"]))
            .ok()?
            .or("each_invoice".to_owned())
            .ok()?,
        base: fields.get("levy_base", one_of(&["gross", "net_after_retention"])).ok()?.or("gross".to_owned()).ok()?,
    })
}

pub struct Terms {
    cap: Option<Num>,
    discount: Option<Num>,
    days: Option<i64>,
    agreed: bool,
    levies: Vec<Levy>,
}

impl Input for Terms {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            cap: fields.get("retention_cap_percent", percent)?.optional(),
            discount: fields.get("payment_discount_percent", percent)?.optional(),
            days: fields.get("payment_discount_days", whole(0, 365))?.optional(),
            agreed: fields.get("payment_discount_agreed", flag)?.or(false)?,
            levies: fields.get("levies", list(0, 50, levy))?.or(Vec::new())?,
        })
    }
}

#[derive(Serialize, sqlx::FromRow)]
struct StoredLevy {
    catalogue_id: Option<Id>,
    code: String,
    name: String,
    basis: String,
    rate_percent: Option<Money>,
    fixed_amount: Option<Money>,
    applies_at: String,
    levy_base: String,
    id: Id,
    sort_order: i32,
}

#[derive(Serialize)]
struct StoredTerms {
    id: String,
    agreement_id: String,
    contract_id: Option<String>,
    retention_cap_percent: Option<String>,
    payment_discount_percent: Option<String>,
    payment_discount_days: Option<i64>,
    payment_discount_agreed: bool,
    source: &'static str,
    levies: Vec<StoredLevy>,
    is_default: bool,
}

async fn put_terms(ctx: Ctx, user: Principal, new: Terms, mut change: Change) -> Result<Written, Stop> {
    let agreement = ctx.id("agreement_id")?;
    of_agreement(&ctx, &user, agreement).await?;
    let held: Option<Option<String>> =
        sqlx::query_scalar("SELECT contract_id FROM oe_subcontractors_agreement WHERE id = $1 FOR UPDATE")
            .bind(agreement)
            .fetch_optional(change.db())
            .await?;
    let contract = held.ok_or(Stop::Forward("Python translates this refusal"))?;
    // The terms of the agreement, else those the award stored for its contract.
    let found: Option<(String, Option<String>)> = sqlx::query_as(
        "SELECT id, contract_id FROM oe_subcontractors_subcontract_terms \
         WHERE agreement_id = $1 OR contract_id = $2 \
         ORDER BY (agreement_id = $1) DESC NULLS LAST LIMIT 1 FOR UPDATE",
    )
    .bind(agreement)
    .bind(&contract)
    .fetch_optional(change.db())
    .await?;
    let cap = new.cap.map(|number| number.to_string());
    let discount = new.discount.map(|number| number.to_string());
    let (id, contract) = match found {
        Some((id, stored)) => {
            let contract = contract.or(stored);
            sqlx::query(
                "UPDATE oe_subcontractors_subcontract_terms SET agreement_id = $2, contract_id = $3, \
                 retention_cap_percent = $4::text::numeric, payment_discount_percent = $5::text::numeric, \
                 payment_discount_days = $6, payment_discount_agreed = $7, source = 'manual', \
                 updated_at = clock_timestamp() WHERE id = $1 AND (agreement_id, contract_id, \
                 retention_cap_percent, payment_discount_percent, payment_discount_days, payment_discount_agreed, \
                 source) IS DISTINCT FROM ($2, $3, $4::text::numeric, $5::text::numeric, $6, $7, 'manual')",
            )
            .bind(&id)
            .bind(agreement)
            .bind(&contract)
            .bind(&cap)
            .bind(&discount)
            .bind(new.days)
            .bind(new.agreed)
            .execute(change.db())
            .await?;
            sqlx::query("DELETE FROM oe_subcontractors_subcontract_levy WHERE terms_id = $1")
                .bind(&id)
                .execute(change.db())
                .await?;
            (id, contract)
        }
        None => {
            let id = new_id();
            sqlx::query(
                "INSERT INTO oe_subcontractors_subcontract_terms (id, created_at, updated_at, agreement_id, \
                 contract_id, retention_cap_percent, payment_discount_percent, payment_discount_days, \
                 payment_discount_agreed, source, created_by) SELECT $1, t, t, $2, $3, $4::text::numeric, \
                 $5::text::numeric, $6, $7, 'manual', $8 FROM clock_timestamp() t",
            )
            .bind(&id)
            .bind(agreement)
            .bind(&contract)
            .bind(&cap)
            .bind(&discount)
            .bind(new.days)
            .bind(new.agreed)
            .bind(&user.id)
            .execute(change.db())
            .await?;
            (id, contract)
        }
    };
    for (order, levy) in (0_i64..).zip(&new.levies) {
        let percent = levy.percent.filter(|_| levy.basis == "percent").map(|number| number.to_string());
        let fixed = levy.fixed.filter(|_| levy.basis == "fixed").map(|number| number.to_string());
        sqlx::query(
            "INSERT INTO oe_subcontractors_subcontract_levy (id, created_at, updated_at, terms_id, catalogue_id, \
             code, name, basis, rate_percent, fixed_amount, applies_at, levy_base, sort_order) \
             SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::numeric, $8::text::numeric, $9, $10, $11 \
             FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(&id)
        .bind(&levy.catalogue)
        .bind(&levy.code)
        .bind(&levy.name)
        .bind(&levy.basis)
        .bind(percent)
        .bind(fixed)
        .bind(&levy.applies_at)
        .bind(&levy.base)
        .bind(order)
        .execute(change.db())
        .await?;
    }
    let levies: Vec<StoredLevy> = sqlx::query_as(
        "SELECT catalogue_id, code, name, basis, rate_percent, fixed_amount, applies_at, levy_base, id, sort_order \
         FROM oe_subcontractors_subcontract_levy WHERE terms_id = $1 ORDER BY sort_order",
    )
    .bind(&id)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&StoredTerms {
        id,
        agreement_id: agreement.to_owned(),
        contract_id: contract,
        retention_cap_percent: cap,
        payment_discount_percent: discount,
        payment_discount_days: new.days,
        payment_discount_agreed: new.agreed,
        source: "manual",
        levies,
        is_default: false,
    })?;
    done(change, reply)
}

#[derive(Serialize)]
struct Required {
    role: String,
    signed: bool,
}

fn role(value: &Value) -> Option<String> {
    stripped(1, 40)(value).filter(|role| {
        !role.starts_with('_') && role.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
    })
}

fn required(value: &Value) -> Option<Required> {
    let fields = Fields::of(value)?;
    Some(Required {
        role: fields.get("role", role).ok()?.required().ok()?,
        signed: fields.get("signed", flag).ok()?.or(false).ok()?,
    })
}

#[derive(Serialize)]
pub struct Policy {
    required: Vec<Required>,
    enforcement: String,
}

impl Input for Policy {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            required: fields.get("required", list(0, usize::MAX, required))?.or(Vec::new())?,
            enforcement: fields.get("enforcement", one_of(&["warn", "block"]))?.or("warn".to_owned())?,
        })
    }
}

async fn put_policy(_: Ctx, user: Principal, new: Policy, mut change: Change) -> Result<Written, Stop> {
    let twice = new.required.iter().enumerate().any(|(at, one)| new.required[..at].iter().any(|o| o.role == one.role));
    if twice {
        let detail = json!({"code": "duplicate_required_role"});
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    }
    let list = serde_json::to_value(&new.required).map_err(|_| Stop::Forward("a list that does not serialize"))?;
    let list = dumps(&list);
    let written = sqlx::query(
        "UPDATE oe_subcontractors_document_policy SET required = $1::text::json, enforcement = $2, \
         updated_by = $3, updated_at = clock_timestamp() WHERE scope = 'installation'",
    )
    .bind(&list)
    .bind(&new.enforcement)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    if written.rows_affected() == 0 {
        sqlx::query(
            "INSERT INTO oe_subcontractors_document_policy (id, created_at, updated_at, scope, required, \
             enforcement, updated_by) SELECT $1, t, t, 'installation', $2::text::json, $3, $4 \
             FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(&list)
        .bind(&new.enforcement)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    }
    let reply = Reply::json(&new)?;
    done(change, reply)
}
