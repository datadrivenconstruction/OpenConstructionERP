//! What changes the register of firms, their papers and the levy catalogue. None of these writes
//! history or publishes an event.
//!
//! Python words the refusals of the catalogue and of a firm that is not on file in the language of
//! the user, so those are left to it.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, State, Stop, Update,
    Written, ask,
    body::{amount, day, decimal, flag, id, one_of, record, stripped, text, whole},
    json::{dumps, truthy},
    new_id,
    num::Num,
    stored::{self, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};
use time::OffsetDateTime;

use crate::{
    generated::{PrequalificationResponse, prequalification_response},
    of_agreement, of_payment,
    records::{Certificate, certificate},
    reviewed, written,
};

const UPDATE: &str = "subcontractors.update";
const DELETE: &str = "subcontractors.delete";
const APPROVE: &str = "subcontractors.approve_prequalification";
const LEVIES: &str = "subcontractors.configure_levies";

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "a firm and the catalogue belong to no project, and the handler checks a subcontract",
    };
    let verify = "/api/v1/subcontractors/certificates/{certificate_id}/verify";
    let certificate = "/api/v1/subcontractors/certificates/{certificate_id}";
    let levy = "/api/v1/subcontractors/levy-catalogue/{item_id}";
    let favourites = "/api/v1/subcontractors/favourites";
    let module = crate::changes::routes(crate::office::routes(module));
    let module = crate::events::routes(crate::papers::routes(crate::valuation::routes(module)));
    module
        .write_body("update_certificate", Method::PATCH, certificate, of(UPDATE), State::On, update_certificate)
        .write("delete_certificate", Method::DELETE, certificate, of(DELETE), State::On, delete_certificate)
        .write("verify_certificate", Method::POST, verify, of(APPROVE), State::On, verify_certificate)
        .write("unverify_certificate", Method::DELETE, verify, of(APPROVE), State::On, unverify_certificate)
        .write(
            "delete_subcontractor_contact",
            Method::DELETE,
            "/api/v1/subcontractors/contacts/{contact_id}",
            of(UPDATE),
            State::On,
            delete_contact,
        )
        .write_body(
            "update_prequalification",
            Method::PATCH,
            "/api/v1/subcontractors/prequalifications/{prequal_id}",
            of(UPDATE),
            State::On,
            update_prequalification,
        )
        .write(
            "delete_work_package",
            Method::DELETE,
            "/api/v1/subcontractors/work-packages/{wp_id}",
            of(DELETE),
            State::On,
            delete_work_package,
        )
        .write(
            "delete_lien_waiver",
            Method::DELETE,
            "/api/v1/subcontractors/subcontractors/{sub_id}/lien-waivers/{waiver_id}",
            of(DELETE),
            State::On,
            delete_lien_waiver,
        )
        .write(
            "delete_agreement_document",
            Method::DELETE,
            "/api/v1/subcontractors/agreements/{agreement_id}/documents/{document_id}",
            of(DELETE),
            State::On,
            delete_agreement_document,
        )
        .write_body(
            "create_levy",
            Method::POST,
            "/api/v1/subcontractors/levy-catalogue",
            Access::Permission(LEVIES),
            State::On,
            create_levy,
        )
        .write_body("update_levy", Method::PUT, levy, of(LEVIES), State::On, update_levy)
        .write("delete_levy", Method::DELETE, levy, of(LEVIES), State::On, delete_levy)
        .write_body("add_favourite", Method::POST, favourites, Access::Permission(UPDATE), State::On, add_favourite)
        .write("remove_favourite", Method::DELETE, favourites, Access::Permission(UPDATE), State::On, remove_favourite)
}

pub(crate) fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("Python keeps no history of this change");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

pub(crate) fn missing(what: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, what).into()
}

/// Python deletes what it finds and answers the same when there is nothing.
pub(crate) async fn erased(mut change: Change, sql: &'static str, id: &str) -> Result<Written, Stop> {
    sqlx::query(sql).bind(id).execute(change.db()).await?;
    done(change, Reply::nothing())
}

async fn delete_certificate(ctx: Ctx, _: Principal, change: Change) -> Result<Written, Stop> {
    let sql = "DELETE FROM oe_subcontractors_certificate WHERE id = $1";
    erased(change, sql, ctx.id("certificate_id")?).await
}

async fn delete_contact(ctx: Ctx, _: Principal, change: Change) -> Result<Written, Stop> {
    let sql = "DELETE FROM oe_subcontractors_subcontractor_contact WHERE id = $1";
    erased(change, sql, ctx.id("contact_id")?).await
}

/// A stored JSON object, if Python reads it as we do.
pub(crate) fn object(text: &str) -> Result<Map<String, Value>, Stop> {
    serde_json::from_str::<Value>(text)
        .ok()
        .filter(stored::alike)
        .and_then(|value| value.as_object().cloned())
        .ok_or(Stop::Forward("a stored record that Python may read otherwise"))
}

/// A certificate as it is when it is locked: state of its dates and its metadata.
#[derive(sqlx::FromRow)]
struct Held {
    cert_type: String,
    valid_until: Option<String>,
    revoked: bool,
    document_url: Option<String>,
    metadata: String,
}

async fn held(change: &mut Change, id: &str) -> Result<Held, Stop> {
    let found: Option<Held> = sqlx::query_as(
        "SELECT cert_type, to_char(valid_until, 'YYYY-MM-DD') AS valid_until, revoked, document_url, \
         COALESCE(NULLIF(metadata::text, 'null'), '{}') AS metadata \
         FROM oe_subcontractors_certificate WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    found.ok_or_else(|| missing("Certificate not found"))
}

pub(crate) async fn answer_certificate(mut change: Change, id: &str) -> Result<Written, Stop> {
    let row: Certificate =
        sqlx::query_as(concat!("SELECT ", certificate!(), "FROM oe_subcontractors_certificate t WHERE t.id = $1"))
            .bind(id)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    let reply = Reply::json(&reviewed(row)?)?;
    done(change, reply)
}

/// Python judges expiry by the server's local day, at most a day either side of UTC's. An end date
/// that falls between those days is Python's to judge.
pub(crate) fn status_of(revoked: bool, valid_until: Option<&str>) -> Result<&'static str, Stop> {
    if revoked {
        return Ok("revoked");
    }
    let Some(until) = valid_until else { return Ok("valid") };
    let today = OffsetDateTime::now_utc().date();
    let yesterday = today.previous_day().map(written).ok_or(Stop::Forward("a day without one before it"))?;
    if until < yesterday.as_str() {
        Ok("expired")
    } else if until > written(today).as_str() {
        Ok("valid")
    } else {
        Err(Stop::Forward("an end date that depends on the server's time zone"))
    }
}

async fn verify_certificate(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("certificate_id")?;
    let held = held(&mut change, id).await?;
    if status_of(held.revoked, held.valid_until.as_deref())? != "valid" {
        let detail = "An expired or revoked certificate cannot be verified";
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let at: String = sqlx::query_scalar(
        "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')",
    )
    .fetch_one(change.db())
    .await?;
    let mut metadata = object(&held.metadata)?;
    let review = Map::from_iter([
        ("verified_at".to_owned(), Value::String(at)),
        ("verified_by".to_owned(), Value::String(user.id.clone())),
    ]);
    metadata.insert("review".to_owned(), Value::Object(review));
    let mut update = Update::new("oe_subcontractors_certificate");
    update.put("metadata", dumps(&Value::Object(metadata)), "::text::json");
    update.run(id, change.db()).await?;
    answer_certificate(change, id).await
}

async fn unverify_certificate(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("certificate_id")?;
    let mut metadata = object(&held(&mut change, id).await?.metadata)?;
    // Without a review the record is the same, and Python writes nothing.
    if metadata.shift_remove("review").is_some() {
        let mut update = Update::new("oe_subcontractors_certificate");
        update.put("metadata", dumps(&Value::Object(metadata)), "::text::json");
        update.run(id, change.db()).await?;
    }
    answer_certificate(change, id).await
}

pub(crate) const CERT_TYPES: [&str; 22] = [
    "insurance",
    "license",
    "iso",
    "safety",
    "bond",
    "wsl_clearance",
    "wsib_clearance",
    "wcb_clearance",
    "attestation_revenu_quebec",
    "construction_tax_exemption",
    "social_security_clearance",
    "employers_liability_clearance",
    "public_liability",
    "employers_liability",
    "professional_indemnity",
    "contractors_all_risk",
    "workers_compensation",
    "motor_vehicle",
    "product_liability",
    "plant_equipment",
    "environmental_liability",
    "cyber_liability",
];

/// Python's rule for where a document may point. What it refuses it words itself.
pub(crate) fn link(value: &Value) -> Option<String> {
    stripped(0, 1000)(value).filter(|url| {
        let lowered = url.to_lowercase();
        url.is_empty()
            || !url.chars().any(|c| matches!(c, '\r' | '\n' | '\0'))
                && !["file://", "http://", "ftp://", "javascript:", "/"].iter().any(|bad| lowered.starts_with(bad))
                && !lowered.contains("..")
                && !lowered.contains('\\')
    })
}

pub(crate) fn date(value: &Value) -> Option<String> {
    day(value).map(written)
}

/// Python takes no expiry after the year 2100.
pub(crate) fn expiry(value: &Value) -> Option<String> {
    day(value).filter(|date| (1..=2100).contains(&date.year())).map(written)
}

pub(crate) fn money(value: &Value) -> Option<Num> {
    decimal(18, 2)(value).filter(|amount| !amount.is_negative())
}

pub struct CertificateSets {
    cert_type: Option<String>,
    issued_by: Option<Option<String>>,
    issue_date: Option<Option<String>>,
    valid_until: Option<Option<String>>,
    document_url: Option<Option<String>>,
    revoked: Option<bool>,
    notes: Option<Option<String>>,
    mandatory: Option<bool>,
    policy: Option<Option<String>>,
    amount: Option<Option<Num>>,
    currency: Option<Option<String>>,
}

/// A field of a column that takes no null, which Python would fail on in its own way.
pub(crate) fn filled<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(Stop::Forward("a null for a column that takes none")),
        sent => Ok(sent.flatten()),
    }
}

impl Input for CertificateSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            cert_type: filled(fields.get("cert_type", one_of(&CERT_TYPES))?.sent())?,
            issued_by: fields.get("issued_by", stripped(0, 255))?.sent(),
            issue_date: fields.get("issue_date", date)?.sent(),
            valid_until: fields.get("valid_until", expiry)?.sent(),
            document_url: fields.get("document_url", link)?.sent(),
            revoked: filled(fields.get("revoked", flag)?.sent())?,
            notes: fields.get("notes", stripped(0, usize::MAX))?.sent(),
            mandatory: filled(fields.get("is_mandatory", flag)?.sent())?,
            policy: fields.get("policy_number", stripped(0, 120))?.sent(),
            amount: fields.get("coverage_amount", money)?.sent(),
            currency: fields.get("coverage_currency", stripped(3, 3))?.sent(),
        })
    }
}

async fn update_certificate(ctx: Ctx, _: Principal, new: CertificateSets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("certificate_id")?;
    let held = held(&mut change, id).await?;
    let changed = new.document_url.as_ref().is_some_and(|sent| *sent != held.document_url)
        || new.valid_until.as_ref().is_some_and(|sent| *sent != held.valid_until)
        || new.cert_type.as_ref().is_some_and(|sent| *sent != held.cert_type);
    let status = status_of(
        new.revoked.unwrap_or(held.revoked),
        new.valid_until.as_ref().unwrap_or(&held.valid_until).as_deref(),
    )?;
    let mut update = Update::new("oe_subcontractors_certificate");
    if let Some(value) = new.cert_type {
        update.put("cert_type", value, "");
    }
    if let Some(value) = new.issued_by {
        update.put("issued_by", value, "");
    }
    if let Some(value) = new.issue_date {
        update.put("issue_date", value, "::text::date");
    }
    if let Some(value) = new.valid_until {
        update.put("valid_until", value, "::text::date");
    }
    if let Some(value) = new.document_url {
        update.put("document_url", value, "");
    }
    if let Some(value) = new.revoked {
        update.put("revoked", value, "");
    }
    if let Some(value) = new.notes {
        update.put("notes", value, "");
    }
    if let Some(value) = new.mandatory {
        update.put("is_mandatory", value, "");
    }
    if let Some(value) = new.policy {
        update.put("policy_number", value, "");
    }
    if let Some(value) = new.amount {
        update.put("coverage_amount", value.map(|number| number.to_string()), "::text::numeric");
    }
    if let Some(value) = new.currency {
        update.put("coverage_currency", value, "");
    }
    // Nothing sent is nothing written, the status included.
    if update.changes() {
        update.put("status", status, "");
        let mut metadata = object(&held.metadata)?;
        if changed && metadata.get("review").is_some_and(truthy) {
            metadata.shift_remove("review");
            update.put("metadata", dumps(&Value::Object(metadata)), "::text::json");
        }
    }
    update.run(id, change.db()).await?;
    answer_certificate(change, id).await
}

pub struct PrequalificationSets {
    answers: Option<Map<String, Value>>,
    notes: Option<Option<String>>,
}

impl Input for PrequalificationSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The status is checked and then thrown away.
        let states = ["draft", "submitted", "under_review", "approved", "rejected"];
        fields.get("status", one_of(&states))?.sent();
        Ok(Self {
            answers: filled(fields.get("answers", record)?.sent())?,
            notes: fields.get("decision_notes", stripped(0, usize::MAX))?.sent(),
        })
    }
}

async fn update_prequalification(
    ctx: Ctx,
    _: Principal,
    new: PrequalificationSets,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("prequal_id")?;
    let stored: Option<String> =
        sqlx::query_scalar("SELECT answers::text FROM oe_subcontractors_prequalification WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let stored = stored.ok_or(Stop::Forward("Python translates this refusal"))?;
    let mut update = Update::new("oe_subcontractors_prequalification");
    if let Some(sent) = new.answers {
        let mut answers = object(&stored)?;
        answers.extend(sent);
        update.put("answers", dumps(&Value::Object(answers)), "::text::json");
    }
    if let Some(value) = new.notes {
        update.put("decision_notes", value, "");
    }
    update.run(id, change.db()).await?;
    let row: PrequalificationResponse = sqlx::query_as(concat!(
        "SELECT ",
        prequalification_response!(),
        "FROM oe_subcontractors_prequalification t WHERE t.id = $1"
    ))
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&row)?;
    done(change, reply)
}

async fn delete_work_package(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("wp_id")?;
    let agreement: Option<String> =
        sqlx::query_scalar("SELECT agreement_id FROM oe_subcontractors_work_package WHERE id = $1")
            .bind(id)
            .fetch_optional(&ctx.pool)
            .await?;
    if let Some(agreement) = agreement {
        of_agreement(&ctx, &user, &agreement).await?;
    }
    sqlx::query("SELECT id FROM oe_subcontractors_work_package WHERE id = $1 FOR UPDATE")
        .bind(id)
        .execute(change.db())
        .await?;
    let billed: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_subcontractors_payment_application_line WHERE work_package_id = $1",
    )
    .bind(id)
    .fetch_one(change.db())
    .await?;
    if billed > 0 {
        let detail = format!(
            "This work package is billed on {billed} payment application line(s) and cannot be deleted, \
             because those lines would go with it."
        );
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    erased(change, "DELETE FROM oe_subcontractors_work_package WHERE id = $1", id).await
}

async fn delete_lien_waiver(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (firm, id) = (ctx.id("sub_id")?, ctx.id("waiver_id")?);
    let found: Option<(String, Option<String>)> = sqlx::query_as(
        "SELECT subcontractor_id, payment_application_id FROM oe_subcontractors_lien_waiver WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let Some((_, payment)) = found.filter(|(of, _)| of.eq_ignore_ascii_case(firm)) else {
        return Err(missing("Lien waiver not found"));
    };
    if let Some(payment) = payment {
        of_payment(&ctx, &user, &payment).await?;
    }
    erased(change, "DELETE FROM oe_subcontractors_lien_waiver WHERE id = $1", id).await
}

async fn delete_agreement_document(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (agreement, id) = (ctx.id("agreement_id")?, ctx.id("document_id")?);
    of_agreement(&ctx, &user, agreement).await?;
    let of: Option<String> =
        sqlx::query_scalar("SELECT agreement_id FROM oe_subcontractors_agreement_document WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    if !of.is_some_and(|of| of.eq_ignore_ascii_case(agreement)) {
        return Err(missing("Document not found"));
    }
    erased(change, "DELETE FROM oe_subcontractors_agreement_document WHERE id = $1", id).await
}

/// `LevyCatalogueItemIn`: the whole entry, what is left out taking its default.
pub struct Levy {
    code: String,
    name: String,
    basis: String,
    percent: Option<Num>,
    amount: Option<Num>,
    applies_at: String,
    active: bool,
    order: i64,
    notes: Option<String>,
}

fn code(value: &Value) -> Option<String> {
    text(1, 60)(value)
        .filter(|code| code.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b"_.-".contains(&b)))
}

pub(crate) fn not_above(value: Option<Num>, most: u128) -> Result<Option<Num>, Stop> {
    match value {
        Some(number) if number.is_negative() || number.compare(Num::new(most, 0))?.is_gt() => {
            Err(Stop::Forward("a number out of range"))
        }
        value => Ok(value),
    }
}

/// A pydantic field with `decimal_places`, which refuses more of them where `decimal` would round.
pub(crate) fn exact_decimal(digits: u32, places: u32) -> impl Fn(&serde_json::Value) -> Option<Num> {
    move |value| amount(value).filter(|number| number.places() <= places).and_then(|_| decimal(digits, places)(value))
}

impl Input for Levy {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let percent = fields.get("default_percent", exact_decimal(7, 3))?.optional();
        let amount = fields.get("default_fixed_amount", exact_decimal(18, 2))?.optional();
        Ok(Self {
            code: fields.get("code", code)?.required()?,
            name: fields.get("name", text(1, 255))?.required()?,
            basis: fields.get("basis", one_of(&["percent", "fixed"]))?.or("percent".to_owned())?,
            percent: not_above(percent, 100)?,
            amount: not_above(amount, 1_000_000_000_000_000)?,
            applies_at: fields
                .get("applies_at", one_of(&["each_invoice", "final_account"]))?
                .or("each_invoice".to_owned())?,
            active: fields.get("is_active", flag)?.or(true)?,
            order: fields.get("sort_order", whole(0, 10_000))?.or(0)?,
            notes: fields.get("notes", text(0, 4000))?.optional(),
        })
    }
}

/// Python answers with what it was given, not with what the column made of it.
#[derive(Serialize)]
struct LevyEntry<'a> {
    code: &'a str,
    name: &'a str,
    basis: &'a str,
    default_percent: Option<String>,
    default_fixed_amount: Option<String>,
    applies_at: &'a str,
    is_active: bool,
    sort_order: i64,
    notes: Option<&'a str>,
    id: &'a str,
    source: &'a str,
}

impl Levy {
    fn entry<'a>(&'a self, id: &'a str, source: &'a str) -> LevyEntry<'a> {
        LevyEntry {
            code: &self.code,
            name: &self.name,
            basis: &self.basis,
            default_percent: self.percent.map(|number| number.to_string()),
            default_fixed_amount: self.amount.map(|number| number.to_string()),
            applies_at: &self.applies_at,
            is_active: self.active,
            sort_order: self.order,
            notes: self.notes.as_deref(),
            id,
            source,
        }
    }
}

async fn free_code(change: &mut Change, code: &str, but: Option<&str>) -> Result<(), Stop> {
    let taken: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_subcontractors_levy_catalogue \
         WHERE code = $1 AND ($2::text IS NULL OR id <> $2))",
    )
    .bind(code)
    .bind(but)
    .fetch_one(change.db())
    .await?;
    if taken { Err(Stop::Forward("Python translates this refusal")) } else { Ok(()) }
}

async fn create_levy(_: Ctx, _: Principal, new: Levy, mut change: Change) -> Result<Written, Stop> {
    free_code(&mut change, &new.code, None).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_subcontractors_levy_catalogue (id, created_at, updated_at, code, name, basis, \
         default_percent, default_fixed_amount, applies_at, is_active, sort_order, source, notes) \
         SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6::text::numeric, $7, $8, $9, 'company', $10 \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.code)
    .bind(&new.name)
    .bind(&new.basis)
    .bind(new.percent.map(|number| number.to_string()))
    .bind(new.amount.map(|number| number.to_string()))
    .bind(&new.applies_at)
    .bind(new.active)
    .bind(new.order)
    .bind(&new.notes)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&new.entry(&id, "company"))?.created();
    done(change, reply)
}

/// The entry as it is, its numbers compared by value in the database.
#[derive(sqlx::FromRow)]
struct Entry {
    source: String,
    same: bool,
}

async fn update_levy(ctx: Ctx, _: Principal, new: Levy, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("item_id")?;
    let percent = new.percent.map(|number| number.to_string());
    let amount = new.amount.map(|number| number.to_string());
    let found: Option<Entry> = sqlx::query_as(
        "SELECT source, (code, name, basis, default_percent, default_fixed_amount, applies_at, is_active, \
         sort_order, notes) IS NOT DISTINCT FROM ($2, $3, $4, $5::text::numeric, $6::text::numeric, $7, $8, \
         $9::int4, $10) AS same FROM oe_subcontractors_levy_catalogue WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .bind(&new.code)
    .bind(&new.name)
    .bind(&new.basis)
    .bind(&percent)
    .bind(&amount)
    .bind(&new.applies_at)
    .bind(new.active)
    .bind(new.order)
    .bind(&new.notes)
    .fetch_optional(change.db())
    .await?;
    let found = found.ok_or(Stop::Forward("Python translates this refusal"))?;
    free_code(&mut change, &new.code, Some(id)).await?;
    // Python writes only what differs, so an entry sent as it is stays untouched.
    if !found.same {
        let mut update = Update::new("oe_subcontractors_levy_catalogue");
        update.put("code", new.code.as_str(), "");
        update.put("name", new.name.as_str(), "");
        update.put("basis", new.basis.as_str(), "");
        update.put("default_percent", percent, "::text::numeric");
        update.put("default_fixed_amount", amount, "::text::numeric");
        update.put("applies_at", new.applies_at.as_str(), "");
        update.put("is_active", new.active, "");
        update.put("sort_order", new.order, "");
        update.put("notes", new.notes.as_deref(), "");
        update.run(id, change.db()).await?;
    }
    let reply = Reply::json(&new.entry(id, &found.source))?;
    done(change, reply)
}

async fn delete_levy(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("item_id")?;
    let gone =
        sqlx::query("DELETE FROM oe_subcontractors_levy_catalogue WHERE id = $1").bind(id).execute(change.db()).await?;
    if gone.rows_affected() == 0 {
        return Err(Stop::Forward("Python translates this refusal"));
    }
    done(change, Reply::nothing())
}

pub struct Favoured {
    firm: String,
    trade: String,
}

impl Input for Favoured {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            firm: fields.get("subcontractor_id", id)?.required()?,
            trade: fields.get("trade", text(1, 120))?.required()?,
        })
    }
}

async fn add_favourite(_: Ctx, user: Principal, new: Favoured, mut change: Change) -> Result<Written, Stop> {
    let firm: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_subcontractors_subcontractor WHERE id = $1 FOR UPDATE")
            .bind(&new.firm)
            .fetch_optional(change.db())
            .await?;
    let firm = firm.ok_or(Stop::Forward("Python translates this refusal"))?;
    sqlx::query(
        "INSERT INTO oe_subcontractors_favourite (id, created_at, updated_at, subcontractor_id, trade, created_by) \
         SELECT $1, t, t, $2, $3, $4 FROM clock_timestamp() t ON CONFLICT (subcontractor_id, trade) DO NOTHING",
    )
    .bind(new_id())
    .bind(&firm)
    .bind(py_strip(&new.trade))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    done(change, Reply::nothing())
}

async fn remove_favourite(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let firm = ask::required(ask::id(&ctx, "subcontractor_id")?)?;
    let trade = ask::required(ask::text(&ctx, "trade", 1, 120)?)?;
    sqlx::query("DELETE FROM oe_subcontractors_favourite WHERE subcontractor_id = $1 AND trade = $2")
        .bind(firm.to_ascii_lowercase())
        .bind(py_strip(trade))
        .execute(change.db())
        .await?;
    done(change, Reply::nothing())
}
