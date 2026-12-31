//! What a sale rests on: reservations, sales contracts and their parties, payment schedules and
//! instalments.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{Moment, id, moment, stripped},
    new_id,
    num::Num,
    stored::Record,
};

use crate::{
    allowed,
    common::*,
    money::{CONTRACT, INSTALMENT, RESERVATION, SCHEDULE},
    of, record,
    records::*,
    write_people::iso_currency,
};

const PARTY_ROLES: [&str; 4] = ["primary", "co_owner", "guarantor", "power_of_attorney"];
const PARTY: &str =
    concat!("SELECT ", contract_party_response!(), "FROM oe_property_dev_contract_party t WHERE t.id = $1");

/// The contract of the party `$1`, locked, so that two shares are not raised at once.
const LOCK_CONTRACT_OF_PARTY: &str = "SELECT s.status FROM oe_property_dev_sales_contract s \
     JOIN oe_property_dev_contract_party p ON p.sales_contract_id = s.id WHERE p.id = $1 FOR UPDATE OF s";

/// Whether the shares of the contract stay within a hundred with `$2` for the party `$1`.
const SHARES_FIT: &str = "SELECT COALESCE(sum(o.ownership_pct), 0) + $2::text::numeric <= 100 \
     FROM oe_property_dev_contract_party p \
     LEFT JOIN oe_property_dev_contract_party o ON o.sales_contract_id = p.sales_contract_id AND o.id <> p.id \
     WHERE p.id = $1";

/// A contract with an instalment on which money was settled.
const SETTLED: &str = "SELECT EXISTS (SELECT 1 FROM oe_property_dev_instalment i \
     JOIN oe_property_dev_payment_schedule s ON s.id = i.schedule_id \
     WHERE s.sales_contract_id = $1 AND (i.amount_paid > 0 OR i.status IN ('paid', 'waived')))";

pub fn declare(module: Module) -> Module {
    let activate = "property_dev.payment_schedule.activate";
    module
        .write_body(
            "update_contract_party",
            Method::PATCH,
            "/api/v1/property-dev/contract-parties/{party_id}",
            record("property_dev.contract_party.update_ownership"),
            State::On,
            update_party,
        )
        .write_body(
            "update_reservation",
            Method::PATCH,
            "/api/v1/property-dev/reservations/{r_id}",
            record("property_dev.reservation.update"),
            State::On,
            update_reservation,
        )
        .write_body(
            "update_sales_contract",
            Method::PATCH,
            "/api/v1/property-dev/sales-contracts/{spa_id}",
            record("property_dev.spa.draft"),
            State::On,
            update_contract,
        )
        .write(
            "delete_sales_contract",
            Method::DELETE,
            "/api/v1/property-dev/sales-contracts/{spa_id}",
            record("property_dev.spa.cancel"),
            State::On,
            delete_contract,
        )
        .write_body(
            "create_payment_schedule",
            Method::POST,
            "/api/v1/property-dev/payment-schedules/",
            Access::Permission(activate),
            State::On,
            create_schedule,
        )
        .write_body(
            "update_payment_schedule",
            Method::PATCH,
            "/api/v1/property-dev/payment-schedules/{schedule_id}",
            record(activate),
            State::On,
            update_schedule,
        )
        .write(
            "suspend_payment_schedule",
            Method::POST,
            "/api/v1/property-dev/payment-schedules/{schedule_id}/suspend",
            record("property_dev.payment_schedule.suspend"),
            State::On,
            suspend_schedule,
        )
        .write_body(
            "create_instalment",
            Method::POST,
            "/api/v1/property-dev/instalments/",
            Access::Permission(activate),
            State::On,
            create_instalment,
        )
        .write_body(
            "update_instalment",
            Method::PATCH,
            "/api/v1/property-dev/instalments/{ins_id}",
            record(activate),
            State::On,
            update_instalment,
        )
}

// Contract parties.

struct PartyChange {
    share: Option<Num>,
    role: Option<String>,
    order: Option<i32>,
    signed: Option<Option<Moment>>,
    signature: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for PartyChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            share: filled(fields.get("ownership_pct", percent)?)?,
            role: filled(fields.get("party_role", choice(&PARTY_ROLES))?)?,
            order: filled(fields.get("signing_order", count(0, i32::MAX))?)?,
            signed: fields.get("signed_at", moment)?.sent(),
            signature: fields.get("signature_ref", words(255))?.sent(),
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

async fn update_party(ctx: Ctx, user: Principal, sent: PartyChange, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "party_id", of::CONTRACT_PARTY).await?;
    let status: Option<String> =
        sqlx::query_scalar(LOCK_CONTRACT_OF_PARTY).bind(id).fetch_optional(change.db()).await?;
    if let Some(share) = sent.share {
        if !matches!(status.as_deref(), Some("draft" | "sent_for_signature")) {
            return Err(REFUSED);
        }
        let fits: bool = sqlx::query_scalar(SHARES_FIT).bind(id).bind(share.to_string()).fetch_one(change.db()).await?;
        if !fits {
            return Err(REFUSED);
        }
    }
    let before: ContractPartyResponse = stored(&mut change, PARTY, id).await?;
    let mut update = Update::new("oe_property_dev_contract_party");
    put(&mut update, "ownership_pct", text_of(sent.share), "::text::numeric");
    put(&mut update, "party_role", sent.role, "");
    put(&mut update, "signing_order", sent.order, "");
    put(&mut update, "signed_at", sent.signed.map(|at| at.map(|at| at.stored())), "::text::timestamptz");
    put(&mut update, "signature_ref", sent.signature, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<ContractPartyResponse>(change, update, PARTY, id).await
}

// Reservations.

struct ReservationChange {
    expires: Option<Option<String>>,
    days: Option<i32>,
    metadata: Option<Record>,
}

impl Input for ReservationChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            expires: fields.get("expires_at", dated)?.sent(),
            days: filled(fields.get("cooling_off_days", count(0, 90))?)?,
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

async fn update_reservation(
    ctx: Ctx,
    user: Principal,
    sent: ReservationChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "r_id", of::RESERVATION).await?;
    hold(&mut change, lock!("oe_property_dev_reservation"), id).await?;
    let before: ReservationResponse = stored(&mut change, RESERVATION, id).await?;
    if before.status != "active" {
        return Err(REFUSED);
    }
    let mut update = Update::new("oe_property_dev_reservation");
    put(&mut update, "expires_at", sent.expires, "");
    put(&mut update, "cooling_off_days", sent.days, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<ReservationResponse>(change, update, RESERVATION, id).await
}

// Sales contracts.

struct ContractChange {
    signing: Option<Option<String>>,
    law: Option<String>,
    language: Option<String>,
    breakdown: Option<Record>,
    total: Option<Num>,
    currency: Option<String>,
    envelope: Option<Option<String>>,
    terms: Option<String>,
    metadata: Option<Record>,
}

impl Input for ContractChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let currency = filled(fields.get("currency", stripped(0, 3))?)?;
        let currency = match currency {
            Some(code) => Some(iso_currency(&code.into()).ok_or(REFUSED)?),
            None => None,
        };
        Ok(Self {
            signing: fields.get("signing_date", dated)?.sent(),
            law: filled(fields.get("governing_law", words(16))?)?,
            language: filled(fields.get("language", words(10))?)?,
            breakdown: filled(fields.get("total_price_breakdown", meta)?)?,
            total: filled(fields.get("total_value", price(15, 2))?)?,
            currency,
            envelope: fields.get("e_sign_envelope_id", words(255))?.sent(),
            terms: filled(fields.get("terms_version", words(80))?)?,
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

async fn update_contract(ctx: Ctx, user: Principal, sent: ContractChange, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "spa_id", of::CONTRACT).await?;
    hold(&mut change, lock!("oe_property_dev_sales_contract"), id).await?;
    let before: SalesContractResponse = stored(&mut change, CONTRACT, id).await?;
    if !matches!(before.status.as_str(), "draft" | "sent_for_signature") {
        return Err(REFUSED);
    }
    let mut update = Update::new("oe_property_dev_sales_contract");
    put(&mut update, "signing_date", sent.signing, "");
    put(&mut update, "governing_law", sent.law, "");
    put(&mut update, "language", sent.language, "");
    put(&mut update, "total_price_breakdown", sent.breakdown.map(dumped), "::text::json");
    put(&mut update, "total_value", text_of(sent.total), "::text::numeric");
    put(&mut update, "currency", sent.currency, "");
    put(&mut update, "e_sign_envelope_id", sent.envelope, "");
    put(&mut update, "terms_version", sent.terms, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<SalesContractResponse>(change, update, CONTRACT, id).await
}

async fn delete_contract(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "spa_id", of::CONTRACT).await?;
    hold(&mut change, lock!("oe_property_dev_sales_contract"), id).await?;
    let before: SalesContractResponse = stored(&mut change, CONTRACT, id).await?;
    if before.status != "draft" || says(&mut change, SETTLED, id).await? {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_property_dev_sales_contract WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

// Payment schedules.

struct NewSchedule {
    contract: String,
    currency: String,
    total: Num,
    late_fee: Num,
    grace: i32,
    metadata: Record,
}

impl Input for NewSchedule {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("tenant_id", id)?.optional().is_some() {
            return Err(Stop::Forward("a tenant that was named"));
        }
        let currency = fields.get("currency", stripped(3, 3))?.required()?;
        Ok(Self {
            contract: fields.get("sales_contract_id", id)?.required()?,
            currency: iso_currency(&currency.into()).ok_or(REFUSED)?,
            total: fields.get("total_amount", price(15, 2))?.required()?,
            late_fee: fields.get("late_fee_pct", percent)?.or(Num::ZERO)?,
            grace: fields.get("grace_period_days", count(0, 365))?.or(0)?,
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

async fn create_schedule(ctx: Ctx, user: Principal, new: NewSchedule, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::CONTRACT, &new.contract).await?;
    hold(&mut change, lock!("oe_property_dev_sales_contract"), &new.contract).await?;
    let taken = "SELECT EXISTS (SELECT 1 FROM oe_property_dev_payment_schedule WHERE sales_contract_id = $1)";
    if says(&mut change, taken, &new.contract).await? {
        return Err(REFUSED);
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_payment_schedule (id, created_at, updated_at, sales_contract_id, currency, \
         total_amount, late_fee_pct, grace_period_days, status, metadata) \
         SELECT $1, t, t, $2, $3, $4::text::numeric, $5::text::numeric, $6, 'active', $7::text::json \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.contract)
    .bind(&new.currency)
    .bind(new.total.to_string())
    .bind(new.late_fee.to_string())
    .bind(new.grace)
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let mut row: PaymentScheduleResponse = stored(&mut change, SCHEDULE, &id).await?;
    row.total_amount = amounted(new.total)?;
    row.late_fee_pct = amounted(new.late_fee)?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

struct ScheduleChange {
    late_fee: Option<Num>,
    grace: Option<i32>,
    metadata: Option<Record>,
}

impl Input for ScheduleChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            late_fee: filled(fields.get("late_fee_pct", percent)?)?,
            grace: filled(fields.get("grace_period_days", count(0, 365))?)?,
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

async fn update_schedule(ctx: Ctx, user: Principal, sent: ScheduleChange, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "schedule_id", of::SCHEDULE).await?;
    hold(&mut change, lock!("oe_property_dev_payment_schedule"), id).await?;
    let before: PaymentScheduleResponse = stored(&mut change, SCHEDULE, id).await?;
    let mut update = Update::new("oe_property_dev_payment_schedule");
    put(&mut update, "late_fee_pct", text_of(sent.late_fee), "::text::numeric");
    put(&mut update, "grace_period_days", sent.grace, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<PaymentScheduleResponse>(change, update, SCHEDULE, id).await
}

async fn suspend_schedule(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "schedule_id", of::SCHEDULE).await?;
    hold(&mut change, lock!("oe_property_dev_payment_schedule"), id).await?;
    let before: PaymentScheduleResponse = stored(&mut change, SCHEDULE, id).await?;
    if !matches!(before.status.as_str(), "active" | "suspended") {
        return Err(REFUSED);
    }
    let mut update = Update::new("oe_property_dev_payment_schedule");
    update.put("status", "suspended", "");
    changed::<PaymentScheduleResponse>(change, update, SCHEDULE, id).await
}

// Instalments.

struct NewInstalment {
    schedule: String,
    sequence: i32,
    label: String,
    event: String,
    due: Option<String>,
    amount: Num,
    invoice: Option<String>,
    metadata: Record,
}

impl Input for NewInstalment {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            schedule: fields.get("schedule_id", id)?.required()?,
            sequence: fields.get("sequence", count(1, i32::MAX))?.required()?,
            label: fields.get("milestone_label", words(255))?.or(String::new())?,
            event: fields.get("milestone_event", words(80))?.or(String::new())?,
            due: fields.get("due_date", dated)?.optional(),
            amount: fields.get("amount", price(15, 2))?.required()?,
            invoice: fields.get("invoice_ref", words(255))?.optional(),
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

async fn create_instalment(ctx: Ctx, user: Principal, new: NewInstalment, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::SCHEDULE, &new.schedule).await?;
    hold(&mut change, lock!("oe_property_dev_payment_schedule"), &new.schedule).await?;
    let schedule: PaymentScheduleResponse = stored(&mut change, SCHEDULE, &new.schedule).await?;
    if !matches!(schedule.status.as_str(), "active" | "suspended") {
        return Err(REFUSED);
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_instalment (id, created_at, updated_at, schedule_id, sequence, \
         milestone_label, milestone_event, due_date, amount, amount_paid, status, late_fee_accrued, invoice_ref, \
         metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::numeric, 0, 'pending', 0, $8, $9::text::json \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.schedule)
    .bind(new.sequence)
    .bind(&new.label)
    .bind(&new.event)
    .bind(&new.due)
    .bind(new.amount.to_string())
    .bind(&new.invoice)
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let mut row: InstalmentResponse = stored(&mut change, INSTALMENT, &id).await?;
    row.amount = amounted(new.amount)?;
    row.amount_paid = amounted(Num::ZERO)?;
    row.late_fee_accrued = amounted(Num::ZERO)?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

struct InstalmentChange {
    label: Option<String>,
    event: Option<String>,
    due: Option<Option<String>>,
    amount: Option<Num>,
    invoice: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for InstalmentChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            label: filled(fields.get("milestone_label", words(255))?)?,
            event: filled(fields.get("milestone_event", words(80))?)?,
            due: fields.get("due_date", dated)?.sent(),
            amount: filled(fields.get("amount", price(15, 2))?)?,
            invoice: fields.get("invoice_ref", words(255))?.sent(),
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

async fn update_instalment(
    ctx: Ctx,
    user: Principal,
    sent: InstalmentChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "ins_id", of::INSTALMENT).await?;
    hold(&mut change, lock!("oe_property_dev_instalment"), id).await?;
    let before: InstalmentResponse = stored(&mut change, INSTALMENT, id).await?;
    if matches!(before.status.as_str(), "paid" | "waived" | "cancelled") {
        return Err(REFUSED);
    }
    let mut update = Update::new("oe_property_dev_instalment");
    put(&mut update, "milestone_label", sent.label, "");
    put(&mut update, "milestone_event", sent.event, "");
    put(&mut update, "due_date", sent.due, "");
    put(&mut update, "amount", text_of(sent.amount), "::text::numeric");
    put(&mut update, "invoice_ref", sent.invoice, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<InstalmentResponse>(change, update, INSTALMENT, id).await
}
