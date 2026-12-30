//! Schemes and party standings are written, and records removed. Python keeps no history of this and
//! publishes no event.

use std::str::FromStr;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{amount, day, flag, id, list, one_of, stripped, whole},
    json, moment, new_id,
    num::Num,
    projects,
    stored::{Id, failed},
};
use rust_decimal::Decimal;
use serde_json::{Value, json};
use time::Date;

use crate::{Band, Money, PartyStatus, Regime, StoredRegime, UNSURE, today};

const SILENT: (History, Events) =
    (History::Silent("withholding keeps no history"), Events::Silent("and publishes no event"));

fn refused(status: StatusCode, detail: impl Into<Value>) -> Stop {
    Refusal::new(status, detail.into()).into()
}

fn no_scheme() -> Stop {
    refused(StatusCode::NOT_FOUND, "Withholding scheme not found")
}

/// An amount that is not negative, with the text `format(value, "f")` gives.
fn plain(value: &Value) -> Option<(Num, String, Decimal)> {
    let number = amount(value).filter(|number| !number.is_negative())?;
    let text = number.to_string();
    let decimal = Decimal::from_str(&text).ok()?;
    Some((number, text, decimal))
}

struct NewBand {
    code: String,
    label: String,
    rate: (String, Decimal),
    requires_verification: bool,
}

fn band(value: &Value) -> Option<NewBand> {
    let fields = Fields::of(value)?;
    let (_, text, rate) = fields.get("rate_pct", plain).ok()?.required().ok()?;
    Some(NewBand {
        code: fields.get("code", stripped(1, 32)).ok()?.required().ok()?,
        label: fields.get("label", stripped(0, 160)).ok()?.or(String::new()).ok()?,
        rate: (text, rate),
        requires_verification: fields.get("requires_verification", flag).ok()?.or(false).ok()?,
    })
    .filter(|band| band.rate.0.len() <= 12 && band.rate.1 <= Decimal::ONE_HUNDRED)
}

pub struct Scheme {
    country_code: String,
    scheme_code: String,
    scheme_name: String,
    legal_reference: String,
    authority: String,
    currency_code: String,
    bands: Vec<NewBand>,
    default_band_code: String,
    materials_excluded: bool,
    vat_excluded: bool,
    validity: i32,
    threshold: Option<(Num, String, Decimal)>,
    notes: String,
    is_active: bool,
}

impl Input for Scheme {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let code = |name, length| -> Result<String, Stop> {
            let code = fields.get(name, stripped(length, length))?.required()?;
            if code.is_ascii() { Ok(code.to_uppercase()) } else { Err(Stop::Forward("a code in other letters")) }
        };
        let validity = fields.get("verification_validity_months", whole(0, 600))?.or(0)?;
        Ok(Self {
            country_code: code("country_code", 2)?,
            scheme_code: fields.get("scheme_code", stripped(1, 48))?.required()?,
            scheme_name: fields.get("scheme_name", stripped(1, 160))?.required()?,
            legal_reference: fields.get("legal_reference", stripped(0, 200))?.or(String::new())?,
            authority: fields.get("authority", stripped(0, 160))?.or(String::new())?,
            currency_code: code("currency_code", 3)?,
            bands: fields.get("bands", list(0, 12, band))?.or(Vec::new())?,
            default_band_code: fields.get("default_band_code", stripped(0, 32))?.or(String::new())?,
            materials_excluded: fields.get("materials_excluded", flag)?.or(true)?,
            vat_excluded: fields.get("vat_excluded", flag)?.or(true)?,
            validity: i32::try_from(validity).map_err(|_| Stop::Forward("a long life"))?,
            threshold: fields.get("threshold_amount", plain)?.optional(),
            notes: fields.get("notes", stripped(0, 2000))?.or(String::new())?,
            is_active: fields.get("is_active", flag)?.or(true)?,
        })
    }
}

impl Scheme {
    /// The bands as Python stores them.
    fn stored_bands(&self) -> Value {
        let band = |band: &NewBand| {
            json!({
                "code": band.code,
                "label": band.label,
                "rate_pct": band.rate.0,
                "requires_verification": band.requires_verification,
            })
        };
        Value::Array(self.bands.iter().map(band).collect())
    }

    /// The answer shows what was sent, also where the column rounds it.
    fn answer(self, id: Id, created_at: String, updated_at: String) -> Regime {
        let bands = self.bands.into_iter().map(|band| Band {
            code: band.code,
            label: band.label,
            rate_pct: Money(band.rate.1),
            requires_verification: band.requires_verification,
        });
        Regime {
            id,
            country_code: self.country_code,
            scheme_code: self.scheme_code,
            scheme_name: self.scheme_name,
            legal_reference: self.legal_reference,
            authority: self.authority,
            currency_code: self.currency_code,
            bands: bands.collect(),
            default_band_code: self.default_band_code,
            materials_excluded: self.materials_excluded,
            vat_excluded: self.vat_excluded,
            verification_validity_months: self.validity,
            threshold_amount: self.threshold.map(|threshold| Money(threshold.2)),
            notes: self.notes,
            is_active: self.is_active,
            created_at,
            updated_at,
        }
    }
}

pub async fn create_regime(_: Ctx, _: Principal, new: Scheme, mut change: Change) -> Result<Written, Stop> {
    let taken: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_tax_withholding_regime WHERE country_code = $1 AND scheme_code = $2")
            .bind(&new.country_code)
            .bind(&new.scheme_code)
            .fetch_optional(change.db())
            .await?;
    if taken.is_some() {
        let detail = format!("Scheme {} already exists for {}.", new.scheme_code, new.country_code);
        return Err(refused(StatusCode::CONFLICT, detail));
    }
    let id = new_id();
    let times: (String, String) = sqlx::query_as(concat!(
        "INSERT INTO oe_tax_withholding_regime AS t (id, created_at, updated_at, country_code, scheme_code, \
         scheme_name, legal_reference, authority, currency_code, bands, default_band_code, materials_excluded, \
         vat_excluded, verification_validity_months, threshold_amount, notes, is_active) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7, $8::text::json, $9, $10, $11, $12, $13::text::numeric, $14, $15 \
         FROM clock_timestamp() now RETURNING ",
        moment!("t.created_at"),
        ", ",
        moment!("t.updated_at"),
    ))
    .bind(&id)
    .bind(&new.country_code)
    .bind(&new.scheme_code)
    .bind(&new.scheme_name)
    .bind(&new.legal_reference)
    .bind(&new.authority)
    .bind(&new.currency_code)
    .bind(json::dumps(&new.stored_bands()))
    .bind(&new.default_band_code)
    .bind(new.materials_excluded)
    .bind(new.vat_excluded)
    .bind(new.validity)
    .bind(new.threshold.as_ref().map(|threshold| threshold.1.clone()))
    .bind(&new.notes)
    .bind(new.is_active)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&new.answer(Id(id), times.0, times.1))?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

/// The scheme with this id, locked, with its bands as they are stored.
async fn locked_scheme(change: &mut Change, id: &str) -> Result<(StoredRegime, Value), Stop> {
    let bands: String =
        sqlx::query_scalar("SELECT bands::text FROM oe_tax_withholding_regime WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?
            .ok_or_else(no_scheme)?;
    let row: StoredRegime =
        sqlx::query_as(concat!(regimes!(), "WHERE t.id = $1")).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    Ok((row, serde_json::from_str(&bands).map_err(|_| UNSURE)?))
}

pub async fn replace_regime(ctx: Ctx, _: Principal, new: Scheme, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("regime_id")?.to_owned();
    let (old, stored) = locked_scheme(&mut change, &id).await?;
    let mut update = Update::new("oe_tax_withholding_regime");
    update.set("country_code", &old.country_code, new.country_code.clone());
    update.set("scheme_code", &old.scheme_code, new.scheme_code.clone());
    update.set("scheme_name", &old.scheme_name, new.scheme_name.clone());
    update.set("legal_reference", &old.legal_reference, new.legal_reference.clone());
    update.set("authority", &old.authority, new.authority.clone());
    update.set("currency_code", &old.currency_code, new.currency_code.clone());
    let bands = new.stored_bands();
    if bands != stored {
        update.put("bands", json::dumps(&bands), "::text::json");
    }
    update.set("default_band_code", &old.default_band_code, new.default_band_code.clone());
    update.set("materials_excluded", &old.materials_excluded, new.materials_excluded);
    update.set("vat_excluded", &old.vat_excluded, new.vat_excluded);
    update.set("verification_validity_months", &old.verification_validity_months, new.validity);
    let threshold = new.threshold.as_ref().map(|threshold| threshold.2);
    if threshold != old.threshold_amount.map(|amount| amount.0) {
        update.put("threshold_amount", new.threshold.as_ref().map(|threshold| threshold.1.clone()), "::text::numeric");
    }
    update.set("notes", &old.notes, new.notes.clone());
    update.set("is_active", &old.is_active, new.is_active);
    let updated = update.run(&id, change.db()).await?.unwrap_or(old.updated);
    let reply = Reply::json(&new.answer(old.id, old.created, updated))?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn remove_regime(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("regime_id")?;
    locked_scheme(&mut change, id).await?;
    // A deduction under the scheme holds it: the database refuses, and Python says so.
    sqlx::query("DELETE FROM oe_tax_withholding_regime WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

pub struct Standing {
    party_id: String,
    party_type: String,
    party_name: String,
    regime_id: String,
    band_code: String,
    verification_reference: String,
    verified_on: Option<(String, Date)>,
    valid_from: (String, Date),
    valid_to: Option<(String, Date)>,
    evidence_document_id: Option<String>,
    evidence_reference: String,
    status: String,
    notes: String,
}

fn date(value: &Value) -> Option<(String, Date)> {
    Some((value.as_str()?.to_owned(), day(value)?))
}

impl Input for Standing {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let kinds = one_of(&["subcontractor", "vendor", "contact", "employee_of_record"]);
        let states = one_of(&["pending", "active", "expired", "revoked"]);
        Ok(Self {
            party_id: fields.get("party_id", id)?.required()?,
            party_type: fields.get("party_type", kinds)?.or("subcontractor".into())?,
            party_name: fields.get("party_name", stripped(0, 200))?.or(String::new())?,
            regime_id: fields.get("regime_id", id)?.required()?,
            band_code: fields.get("band_code", stripped(1, 32))?.required()?,
            verification_reference: fields.get("verification_reference", stripped(0, 64))?.or(String::new())?,
            verified_on: fields.get("verified_on", date)?.optional(),
            valid_from: fields.get("valid_from", date)?.required()?,
            valid_to: fields.get("valid_to", date)?.optional(),
            evidence_document_id: fields.get("evidence_document_id", id)?.optional(),
            evidence_reference: fields.get("evidence_reference", stripped(0, 255))?.or(String::new())?,
            status: fields.get("status", states)?.or("pending".into())?,
            notes: fields.get("notes", stripped(0, 2000))?.or(String::new())?,
        })
    }
}

impl Standing {
    /// What the scheme has to say, in the order of Python.
    async fn checked(&self, change: &mut Change) -> Result<(), Stop> {
        let (scheme, stored) = locked_scheme(change, &self.regime_id).await?;
        if self.valid_to.as_ref().is_some_and(|to| to.1 < self.valid_from.1) {
            let detail = "A verification cannot end before it starts.";
            return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, detail));
        }
        let bands = stored.as_array().ok_or(UNSURE)?;
        for band in bands {
            let code = band.get("code").and_then(Value::as_str).ok_or(UNSURE)?;
            if code == self.band_code {
                return Ok(());
            }
        }
        let detail = format!("Scheme {} defines no band '{}'.", scheme.scheme_code, self.band_code);
        Err(refused(StatusCode::UNPROCESSABLE_ENTITY, detail))
    }

    fn answer(self, id: Id, created_at: String, updated_at: String) -> PartyStatus {
        PartyStatus {
            id,
            party_id: Id(self.party_id),
            party_type: self.party_type,
            party_name: self.party_name,
            regime_id: Id(self.regime_id),
            band_code: self.band_code,
            verification_reference: self.verification_reference,
            verified_on: self.verified_on.map(|day| day.0),
            valid_from: self.valid_from.0,
            last_day: self.valid_to.as_ref().map(|day| day.1),
            valid_to: self.valid_to.map(|day| day.0),
            evidence_document_id: self.evidence_document_id.map(Id),
            evidence_reference: self.evidence_reference,
            status: self.status,
            notes: self.notes,
            created_at,
            updated_at,
            is_expired: false,
            days_to_expiry: None,
        }
        .seen_on(today())
    }
}

pub async fn create_standing(_: Ctx, _: Principal, new: Standing, mut change: Change) -> Result<Written, Stop> {
    new.checked(&mut change).await?;
    let id = new_id();
    let times: (String, String) = sqlx::query_as(concat!(
        "INSERT INTO oe_tax_withholding_party AS t (id, created_at, updated_at, party_id, party_type, party_name, \
         regime_id, band_code, verification_reference, verified_on, valid_from, valid_to, evidence_document_id, \
         evidence_reference, status, notes) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7, $8::text::date, $9::text::date, $10::text::date, $11, $12, $13, \
         $14 FROM clock_timestamp() now RETURNING ",
        moment!("t.created_at"),
        ", ",
        moment!("t.updated_at"),
    ))
    .bind(&id)
    .bind(&new.party_id)
    .bind(&new.party_type)
    .bind(&new.party_name)
    .bind(&new.regime_id)
    .bind(&new.band_code)
    .bind(&new.verification_reference)
    .bind(new.verified_on.as_ref().map(|day| day.0.clone()))
    .bind(&new.valid_from.0)
    .bind(new.valid_to.as_ref().map(|day| day.0.clone()))
    .bind(&new.evidence_document_id)
    .bind(&new.evidence_reference)
    .bind(&new.status)
    .bind(&new.notes)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&new.answer(Id(id), times.0, times.1))?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

async fn locked_standing(change: &mut Change, id: &str) -> Result<PartyStatus, Stop> {
    sqlx::query_as(concat!(statuses!(), "WHERE t.id = $1 FOR UPDATE"))
        .bind(id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(|| refused(StatusCode::NOT_FOUND, "Party tax status not found"))
}

pub async fn replace_standing(ctx: Ctx, _: Principal, new: Standing, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("status_id")?.to_owned();
    let old = locked_standing(&mut change, &id).await?;
    new.checked(&mut change).await?;
    let mut update = Update::new("oe_tax_withholding_party");
    update.set("party_id", &old.party_id.0, new.party_id.clone());
    update.set("party_type", &old.party_type, new.party_type.clone());
    update.set("party_name", &old.party_name, new.party_name.clone());
    update.set("regime_id", &old.regime_id.0, new.regime_id.clone());
    update.set("band_code", &old.band_code, new.band_code.clone());
    update.set("verification_reference", &old.verification_reference, new.verification_reference.clone());
    let days = [
        ("verified_on", old.verified_on, new.verified_on.as_ref().map(|day| day.0.clone())),
        ("valid_from", Some(old.valid_from), Some(new.valid_from.0.clone())),
        ("valid_to", old.valid_to, new.valid_to.as_ref().map(|day| day.0.clone())),
    ];
    for (column, was, is) in days {
        if was != is {
            update.put(column, is, "::text::date");
        }
    }
    let document = old.evidence_document_id.map(|id| id.0);
    update.set("evidence_document_id", &document, new.evidence_document_id.clone());
    update.set("evidence_reference", &old.evidence_reference, new.evidence_reference.clone());
    update.set("status", &old.status, new.status.clone());
    update.set("notes", &old.notes, new.notes.clone());
    let updated = update.run(&id, change.db()).await?.unwrap_or(old.updated_at);
    let reply = Reply::json(&new.answer(old.id, old.created_at, updated))?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn remove_standing(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("status_id")?;
    locked_standing(&mut change, id).await?;
    sqlx::query("DELETE FROM oe_tax_withholding_party WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

/// Remove a record of a project: found, its project open to the caller, gone.
async fn remove(
    ctx: &Ctx,
    user: &Principal,
    mut change: Change,
    id: &str,
    [find, delete]: [&'static str; 2],
    missing: &'static str,
) -> Result<Written, Stop> {
    let project: String = sqlx::query_scalar(find)
        .bind(id)
        .fetch_optional(change.db())
        .await?
        .ok_or_else(|| refused(StatusCode::NOT_FOUND, missing))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    sqlx::query(delete).bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

pub async fn remove_deduction(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let sql = [
        "SELECT project_id FROM oe_tax_withholding_deduction WHERE id = $1 FOR UPDATE",
        "DELETE FROM oe_tax_withholding_deduction WHERE id = $1",
    ];
    remove(&ctx, &user, change, ctx.id("deduction_id")?, sql, "Deduction not found").await
}

pub async fn remove_determination(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let sql = [
        "SELECT project_id FROM oe_tax_withholding_reverse_charge WHERE id = $1 FOR UPDATE",
        "DELETE FROM oe_tax_withholding_reverse_charge WHERE id = $1",
    ];
    remove(&ctx, &user, change, ctx.id("determination_id")?, sql, "Determination not found").await
}
