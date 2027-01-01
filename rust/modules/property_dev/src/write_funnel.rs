//! How a person moves down the sales funnel: a lead taken in, a lead or a reservation turned into the
//! next record, a snag raised to a warranty claim.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Reply, State, Stop, Written, ask,
    body::{id, stripped},
    contact_book::contact_for,
    new_id,
    num::Num,
    stored::{Record, Stored},
};
use serde_json::{Value, json};

use crate::{
    allowed,
    common::*,
    money::{CONTRACT, RESERVATION},
    of, record,
    records::*,
    registers::{CLAIM, LEAD, in_warranty},
    write_people::{LEAD_SOURCES, LEAD_STATUSES, iso_currency, score},
    write_sales::{NewReservation, event, free_plot, next_number, numbered, reserve, told},
};

pub fn declare(module: Module) -> Module {
    module
        .write_body(
            "create_lead",
            Method::POST,
            "/api/v1/property-dev/leads/",
            Access::Permission("property_dev.lead.create"),
            State::On,
            create_lead,
        )
        .write_body(
            "convert_lead_to_reservation",
            Method::POST,
            "/api/v1/property-dev/leads/{lead_id}/convert-to-reservation",
            record("property_dev.lead.convert"),
            State::On,
            convert_lead,
        )
        .write_body(
            "convert_reservation_to_spa",
            Method::POST,
            "/api/v1/property-dev/reservations/{r_id}/convert-to-spa",
            record("property_dev.spa.draft"),
            State::On,
            convert_reservation,
        )
        .write(
            "create_warranty_claim_from_snag",
            Method::POST,
            "/api/v1/property-dev/warranty-claims/from-snag/{snag_id}",
            record("property_dev.process_warranty"),
            State::On,
            claim_from_snag,
        )
}

// Leads.

struct NewLead {
    development: Option<String>,
    source: String,
    score: Num,
    agent: Option<String>,
    status: String,
    nurture: Option<String>,
    name: String,
    email: String,
    phone: Option<String>,
    language: String,
    least: Option<Num>,
    most: Option<Num>,
    currency: String,
    house_type: Option<String>,
    notes: Option<String>,
    metadata: Record,
}

impl Input for NewLead {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("tenant_id", id)?.optional().is_some() {
            return Err(Stop::Forward("a tenant that was named"));
        }
        let currency = fields.get("currency", stripped(0, 8))?.or(String::new())?;
        let currency = if currency.is_empty() { currency } else { iso_currency(&currency.into()).ok_or(REFUSED)? };
        Ok(Self {
            development: fields.get("development_id", id)?.optional(),
            source: fields.get("source", choice(&LEAD_SOURCES))?.or("other".to_owned())?,
            score: fields.get("lead_score", score)?.or(Num::ZERO)?,
            agent: fields.get("assigned_agent_user_id", id)?.optional(),
            status: fields.get("status", choice(&LEAD_STATUSES))?.or("new".to_owned())?,
            nurture: fields.get("nurture_stage", stripped(0, usize::MAX))?.optional(),
            name: fields.get("full_name", words(255))?.or(String::new())?,
            email: fields.get("email", words(255))?.or(String::new())?,
            phone: fields.get("phone", words(40))?.optional(),
            language: fields.get("language", words(10))?.or("en".to_owned())?,
            least: fields.get("budget_min", price(15, 2))?.optional(),
            most: fields.get("budget_max", price(15, 2))?.optional(),
            currency,
            house_type: fields.get("preferred_house_type_id", id)?.optional(),
            notes: fields.get("notes", stripped(0, usize::MAX))?.optional(),
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

async fn create_lead(ctx: Ctx, user: Principal, new: NewLead, mut change: Change) -> Result<Written, Stop> {
    let sync = ask::flag(&ctx, "sync_to_contacts")?.unwrap_or(true);
    if let Some(development) = &new.development {
        allowed(&ctx, &user, of::DEVELOPMENT, development).await?;
    }
    let typed = "SELECT EXISTS (SELECT 1 FROM oe_property_dev_house_type WHERE id = $1)";
    if let Some(house_type) = &new.house_type
        && !says(&mut change, typed, house_type).await?
    {
        return Err(REFUSED);
    }
    let contact = if sync && !(new.email.is_empty() && new.name.is_empty()) {
        let kind = ("lead", "property_dev_lead", None);
        Some(contact_for(&mut change, &new.name, &new.email, new.phone.as_deref(), &user.id, kind).await?)
    } else {
        None
    };
    let key = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_lead (id, created_at, updated_at, development_id, source, lead_score, \
         assigned_agent_user_id, status, nurture_stage, full_name, email, phone, language, budget_min, budget_max, \
         currency, preferred_house_type_id, notes, metadata) \
         SELECT $1, t, t, $2, $3, $4::text::numeric, $5, $6, $7, $8, $9, $10, $11, $12::text::numeric, \
         $13::text::numeric, $14, $15, $16, $17::text::json FROM clock_timestamp() t",
    )
    .bind(&key)
    .bind(&new.development)
    .bind(&new.source)
    .bind(new.score.to_string())
    .bind(&new.agent)
    .bind(&new.status)
    .bind(&new.nurture)
    .bind(&new.name)
    .bind(&new.email)
    .bind(&new.phone)
    .bind(&new.language)
    .bind(text_of(new.least))
    .bind(text_of(new.most))
    .bind(&new.currency)
    .bind(&new.house_type)
    .bind(&new.notes)
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    if let Some(contact) = &contact {
        sqlx::query("UPDATE oe_property_dev_lead SET contact_id = $2, updated_at = clock_timestamp() WHERE id = $1")
            .bind(&key)
            .bind(contact)
            .execute(change.db())
            .await?;
    }
    let mut row: LeadResponse = stored(&mut change, LEAD, &key).await?;
    row.lead_score = amounted(new.score)?;
    row.budget_min = shown(new.least)?;
    row.budget_max = shown(new.most)?;
    let data = json!({
        "lead_id": key,
        "development_id": new.development,
        "source": new.source,
        "status": new.status,
        "email": new.email,
    });
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(told(change, reply, vec![event("property_dev.lead.created", format!("lead:{key}"), data)]))
}

struct Conversion {
    plot: String,
    deposit: Num,
    currency: String,
    days: i32,
    expires: Option<String>,
    buyer: bool,
}

impl Input for Conversion {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let currency = fields.get("currency", stripped(3, 3))?.required()?;
        Ok(Self {
            plot: fields.get("plot_id", id)?.required()?,
            deposit: fields.get("deposit_amount", price(18, 2))?.required()?,
            currency: iso_currency(&currency.into()).ok_or(REFUSED)?,
            days: fields.get("cooling_off_days", count(0, 90))?.or(7)?,
            expires: fields.get("expires_at", dated)?.optional(),
            buyer: fields.get("create_buyer", Value::as_bool)?.or(true)?,
        })
    }
}

async fn convert_lead(ctx: Ctx, user: Principal, sent: Conversion, mut change: Change) -> Result<Written, Stop> {
    let lead = mine_at(&ctx, &user, "lead_id", of::LEAD).await?;
    allowed(&ctx, &user, of::PLOT, &sent.plot).await?;
    hold(&mut change, lock!("oe_property_dev_lead"), lead).await?;
    let (status, tenant): (String, Option<String>) =
        sqlx::query_as("SELECT status, tenant_id::text FROM oe_property_dev_lead WHERE id = $1")
            .bind(lead)
            .fetch_one(change.db())
            .await?;
    if matches!(status.as_str(), "converted" | "lost" | "disqualified") {
        return Err(REFUSED);
    }
    free_plot(&mut change, &sent.plot).await?;
    let buyer = if sent.buyer { Some(new_id()) } else { None };
    if let Some(buyer) = &buyer {
        sqlx::query(
            "INSERT INTO oe_property_dev_buyer (id, created_at, updated_at, development_id, plot_id, full_name, \
             email, phone, language, status, contract_value, currency, deposit_amount, deposit_paid_at, \
             deposit_forfeited, deposit_refunded, jurisdiction, cancelled_reason, metadata) \
             SELECT $1, t, t, COALESCE(x.development_id, p.development_id), p.id, x.full_name, x.email, x.phone, \
             COALESCE(NULLIF(x.language, ''), 'en'), 'reserved', 0, $4, $5::text::numeric, \
             to_char(t AT TIME ZONE 'UTC', 'YYYY-MM-DD'), 0, 0, '', '', x.metadata \
             FROM clock_timestamp() t, oe_property_dev_lead x, oe_property_dev_plot p WHERE x.id = $2 AND p.id = $3",
        )
        .bind(buyer)
        .bind(lead)
        .bind(&sent.plot)
        .bind(&sent.currency)
        .bind(sent.deposit.to_string())
        .execute(change.db())
        .await?;
    }
    let mut metadata = Record::new();
    metadata.insert("converted_from_lead".to_owned(), Value::String(lead.to_owned()));
    let new = NewReservation {
        plot: sent.plot.clone(),
        lead: Some(lead.to_owned()),
        buyer: buyer.clone(),
        tenant,
        number: None,
        deposit: sent.deposit,
        currency: sent.currency.clone(),
        days: sent.days,
        expires: sent.expires,
        metadata,
    };
    let (row, made) = reserve(&mut change, &new).await?;
    sqlx::query(
        "UPDATE oe_property_dev_lead SET status = 'converted', converted_to_buyer_id = $2, updated_at = now() \
         WHERE id = $1",
    )
    .bind(lead)
    .bind(&buyer)
    .execute(change.db())
    .await?;
    sqlx::query(
        "UPDATE oe_property_dev_plot SET status = 'reserved', updated_at = now() \
         WHERE id = $1 AND status IN ('planned', 'under_construction', 'ready')",
    )
    .bind(&sent.plot)
    .execute(change.db())
    .await?;
    let data = json!({
        "lead_id": lead,
        "reservation_id": row.id.0,
        "buyer_id": buyer,
        "plot_id": sent.plot,
        "deposit_amount": sent.deposit.to_string(),
        "currency": sent.currency,
    });
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    let converted = event("property_dev.lead.converted", format!("lead:{lead}"), data);
    Ok(told(change, reply, vec![made, converted]))
}

// Reservation to contract.

struct Drafted {
    number: Option<String>,
    signing: String,
    law: String,
    language: String,
    total: Num,
    currency: String,
    breakdown: Record,
    terms: String,
    metadata: Record,
}

impl Input for Drafted {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let currency = fields.get("currency", stripped(3, 3))?.required()?;
        Ok(Self {
            number: fields.get("contract_number", numbered("SPA-"))?.optional(),
            signing: fields.get("signing_date", dated)?.required()?,
            law: fields.get("governing_law", words(16))?.or(String::new())?,
            language: fields.get("language", words(10))?.or("en".to_owned())?,
            total: fields.get("total_value", price(15, 2))?.required()?,
            currency: iso_currency(&currency.into()).ok_or(REFUSED)?,
            breakdown: fields.get("total_price_breakdown", meta)?.or(Record::new())?,
            terms: fields.get("terms_version", words(80))?.or(String::new())?,
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

async fn convert_reservation(ctx: Ctx, user: Principal, new: Drafted, mut change: Change) -> Result<Written, Stop> {
    let reservation = mine_at(&ctx, &user, "r_id", of::RESERVATION).await?;
    hold(&mut change, lock!("oe_property_dev_reservation"), reservation).await?;
    let before: ReservationResponse = stored(&mut change, RESERVATION, reservation).await?;
    if before.status != "active" {
        return Err(REFUSED);
    }
    let plot = before.plot_id.0.clone();
    let buyer = before.buyer_id.as_ref().map(|buyer| buyer.0.clone());
    hold(&mut change, lock!("oe_property_dev_plot"), &plot).await?;
    let number = match &new.number {
        Some(number) => number.clone(),
        None => {
            let taken = "SELECT count(*) FROM oe_property_dev_sales_contract WHERE plot_id = $1";
            next_number(&mut change, taken, "SPA-", &plot).await?
        }
    };
    let key = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_sales_contract (id, created_at, updated_at, contract_number, plot_id, \
         reservation_id, tenant_id, signing_date, governing_law, language, total_price_breakdown, total_value, \
         currency, status, revision_number, terms_version, metadata) \
         SELECT $1, t, t, $2, $3, $4, (SELECT tenant_id FROM oe_property_dev_reservation WHERE id = $4), $5, $6, \
         $7, $8::text::json, $9::text::numeric, $10, 'draft', 1, $11, $12::text::json FROM clock_timestamp() t",
    )
    .bind(&key)
    .bind(&number)
    .bind(&plot)
    .bind(reservation)
    .bind(&new.signing)
    .bind(&new.law)
    .bind(&new.language)
    .bind(dumped(new.breakdown.clone()))
    .bind(new.total.to_string())
    .bind(&new.currency)
    .bind(&new.terms)
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    sqlx::query("UPDATE oe_property_dev_reservation SET status = 'converted', updated_at = now() WHERE id = $1")
        .bind(reservation)
        .execute(change.db())
        .await?;
    if let Some(buyer) = &buyer {
        sqlx::query(
            "UPDATE oe_property_dev_buyer SET status = 'contracted', contract_value = $2::text::numeric, \
             currency = $3, contract_signed_at = $4, updated_at = now() WHERE id = $1 AND status = 'reserved'",
        )
        .bind(buyer)
        .bind(new.total.to_string())
        .bind(&new.currency)
        .bind(&new.signing)
        .execute(change.db())
        .await?;
        sqlx::query(
            "INSERT INTO oe_property_dev_contract_party (id, created_at, updated_at, sales_contract_id, buyer_id, \
             ownership_pct, party_role, signing_order, metadata) \
             SELECT $1, t, t, $2, $3, 100, 'primary', 0, '{}'::json FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(&key)
        .bind(buyer)
        .execute(change.db())
        .await?;
    }
    let schedule = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_payment_schedule (id, created_at, updated_at, sales_contract_id, tenant_id, \
         currency, total_amount, late_fee_pct, grace_period_days, status, metadata) \
         SELECT $1, t, t, s.id, s.tenant_id, s.currency, s.total_value, 0, 0, 'active', \
         '{\"auto_created\": true}'::json \
         FROM clock_timestamp() t, oe_property_dev_sales_contract s WHERE s.id = $2",
    )
    .bind(&schedule)
    .bind(&key)
    .execute(change.db())
    .await?;
    sqlx::query(
        "INSERT INTO oe_property_dev_instalment (id, created_at, updated_at, schedule_id, sequence, \
         milestone_label, milestone_event, due_date, amount, amount_paid, status, late_fee_accrued, metadata) \
         SELECT $1, t, t, $2, 1, 'Full balance @ SPA signature', 'spa_signed', $3, $4::text::numeric, 0, \
         'pending', 0, '{}'::json FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(&schedule)
    .bind(&new.signing)
    .bind(new.total.to_string())
    .execute(change.db())
    .await?;
    let mut row: SalesContractResponse = stored(&mut change, CONTRACT, &key).await?;
    row.total_value = amounted(new.total)?;
    row.total_price_breakdown = Stored::sent(Value::Object(new.breakdown))?;
    let data = json!({
        "spa_id": key,
        "plot_id": plot,
        "reservation_id": reservation,
        "total_value": new.total.to_string(),
        "currency": new.currency,
    });
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(told(change, reply, vec![event("property_dev.spa.created", format!("spa:{key}"), data)]))
}

// Warranty.

async fn claim_from_snag(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let snag = mine_at(&ctx, &user, "snag_id", of::SNAG).await?;
    hold(&mut change, lock!("oe_property_dev_snag"), snag).await?;
    let raised: Vec<String> =
        sqlx::query_scalar("SELECT id::text FROM oe_property_dev_warranty_claim WHERE source_snag_id = $1")
            .bind(snag)
            .fetch_all(change.db())
            .await?;
    match raised.as_slice() {
        [] => {}
        [claim] => {
            let mut row: WarrantyClaimResponse = stored(&mut change, CLAIM, claim).await?;
            row.is_in_warranty = in_warranty(&row)?;
            let reply = Reply::json(&row)?.created();
            return Ok(done(change, reply));
        }
        _ => return Err(Stop::Forward("two claims of one snag, which Python fails on")),
    }
    let (handover, plot, buyer, severity, description): (String, String, Option<String>, String, String) =
        sqlx::query_as(
            "SELECT h.id::text, h.plot_id::text, s.buyer_id::text, s.severity, COALESCE(s.description, '') \
             FROM oe_property_dev_snag s JOIN oe_property_dev_handover h ON h.id = s.handover_id WHERE s.id = $1",
        )
        .bind(snag)
        .fetch_one(change.db())
        .await?;
    let buyer = match buyer {
        Some(buyer) => buyer,
        None => {
            let on_plot: Vec<String> =
                sqlx::query_scalar("SELECT id::text FROM oe_property_dev_buyer WHERE plot_id = $1 LIMIT 2")
                    .bind(&plot)
                    .fetch_all(change.db())
                    .await?;
            match <[String; 1]>::try_from(on_plot) {
                Ok([only]) => only,
                Err(_) => return Err(Stop::Forward("no buyer or more than one, which Python chooses from")),
            }
        }
    };
    let severity = if matches!(severity.as_str(), "minor" | "major" | "critical") { severity } else { "minor".into() };
    let description = match oe_core::text::py_strip(&description) {
        "" if description.is_empty() => "(promoted from snag)".to_owned(),
        "" => return Err(REFUSED),
        kept => kept.to_owned(),
    };
    let key = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_warranty_claim (id, created_at, updated_at, plot_id, buyer_id, handover_id, \
         source_snag_id, raised_at, category, severity, description, photos, status, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, to_char(t AT TIME ZONE 'UTC', 'YYYY-MM-DD'), 'defect', $6, $7, \
         COALESCE((SELECT photos::text FROM oe_property_dev_snag WHERE id = $5), '[]')::json, 'raised', '{}'::json \
         FROM clock_timestamp() t",
    )
    .bind(&key)
    .bind(&plot)
    .bind(&buyer)
    .bind(&handover)
    .bind(snag)
    .bind(&severity)
    .bind(&description)
    .execute(change.db())
    .await?;
    let mut row: WarrantyClaimResponse = stored(&mut change, CLAIM, &key).await?;
    row.is_in_warranty = in_warranty(&row)?;
    let data = json!({
        "claim_id": key,
        "plot_id": plot,
        "buyer_id": buyer,
        "handover_id": handover,
        "source_snag_id": snag,
        "category": "defect",
        "severity": severity,
        "description": description.chars().take(200).collect::<String>(),
    });
    let reply = Reply::json(&row)?.created();
    Ok(told(change, reply, vec![event("property_dev.warranty.raised", format!("warranty:{key}"), data)]))
}
