//! The steps of a sale: reservations, sales contracts and their parties, instalments, selections and
//! warranty claims. Python publishes these events detached; here they go through the outbox.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Written,
    bill::minor_units,
    body::{Moment, amount, id, moment, stripped},
    new_id,
    num::Num,
    stored::{Record, Stored},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::{AssertSqlSafe, SqlSafeStr};

use crate::{
    allowed,
    common::*,
    money::{CONTRACT, INSTALMENT, RESERVATION, SCHEDULE},
    of, record,
    records::*,
    registers::{BUYER, CLAIM, HANDOVER, SELECTION, in_warranty},
    write_people::iso_currency,
};

const PARTY_ROLES: [&str; 4] = ["primary", "co_owner", "guarantor", "power_of_attorney"];
const PARTY: &str =
    concat!("SELECT ", contract_party_response!(), "FROM oe_property_dev_contract_party t WHERE t.id = $1");
const UTC_TODAY: &str = "to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD')";

pub fn declare(module: Module) -> Module {
    module
        .write(
            "cancel_reservation",
            Method::POST,
            "/api/v1/property-dev/reservations/{r_id}/cancel",
            record("property_dev.reservation.cancel"),
            State::On,
            cancel_reservation,
        )
        .write(
            "expire_reservation",
            Method::POST,
            "/api/v1/property-dev/reservations/{r_id}/expire",
            record("property_dev.owner_scoped_reservation_expire"),
            State::On,
            expire_reservation,
        )
        .write_body(
            "create_reservation",
            Method::POST,
            "/api/v1/property-dev/reservations/",
            Access::Permission("property_dev.reservation.create"),
            State::On,
            create_reservation,
        )
        .write_body(
            "create_sales_contract",
            Method::POST,
            "/api/v1/property-dev/sales-contracts/",
            Access::Permission("property_dev.spa.draft"),
            State::On,
            create_contract,
        )
        .write_body(
            "send_spa_for_signature",
            Method::POST,
            "/api/v1/property-dev/sales-contracts/{spa_id}/send-for-signature",
            record("property_dev.spa.send"),
            State::On,
            send_contract,
        )
        .write_body(
            "sign_sales_contract",
            Method::POST,
            "/api/v1/property-dev/sales-contracts/{spa_id}/sign",
            record("property_dev.spa.sign"),
            State::On,
            sign_contract,
        )
        .write(
            "cancel_sales_contract",
            Method::POST,
            "/api/v1/property-dev/sales-contracts/{spa_id}/cancel",
            record("property_dev.spa.cancel"),
            State::On,
            cancel_contract,
        )
        .write_body(
            "add_contract_party",
            Method::POST,
            "/api/v1/property-dev/contract-parties/",
            Access::Permission("property_dev.contract_party.add"),
            State::On,
            add_party,
        )
        .write(
            "remove_contract_party",
            Method::DELETE,
            "/api/v1/property-dev/contract-parties/{party_id}",
            record("property_dev.contract_party.remove"),
            State::On,
            remove_party,
        )
        .write(
            "activate_payment_schedule",
            Method::POST,
            "/api/v1/property-dev/payment-schedules/{schedule_id}/activate",
            record("property_dev.payment_schedule.activate"),
            State::On,
            activate_schedule,
        )
        .write_body(
            "mark_instalment_paid",
            Method::POST,
            "/api/v1/property-dev/instalments/{ins_id}/mark-paid",
            record("property_dev.instalment.mark_paid"),
            State::On,
            mark_paid,
        )
        .write(
            "issue_instalment_demand",
            Method::POST,
            "/api/v1/property-dev/instalments/{ins_id}/issue-demand",
            record("property_dev.instalment.issue_demand"),
            State::On,
            issue_demand,
        )
        .write_body(
            "waive_instalment",
            Method::POST,
            "/api/v1/property-dev/instalments/{ins_id}/waive",
            record("property_dev.owner_scoped_instalment_waive"),
            State::On,
            waive,
        )
        .write_body(
            "cancel_buyer",
            Method::POST,
            "/api/v1/property-dev/buyers/{b_id}/cancel",
            record("property_dev.update"),
            State::On,
            cancel_buyer,
        )
        .write_body(
            "contract_buyer",
            Method::POST,
            "/api/v1/property-dev/buyers/{b_id}/contract",
            record("property_dev.contract_buyer"),
            State::On,
            contract_buyer,
        )
        .write_body(
            "complete_handover",
            Method::POST,
            "/api/v1/property-dev/handovers/{h_id}/complete",
            record("property_dev.handover"),
            State::On,
            complete_handover,
        )
        .write(
            "lock_selection",
            Method::POST,
            "/api/v1/property-dev/selections/{s_id}/lock",
            record("property_dev.lock_selection"),
            State::On,
            lock_selection,
        )
        .write(
            "selection_submit_for_production",
            Method::POST,
            "/api/v1/property-dev/selections/{s_id}/submit-for-production",
            record("property_dev.lock_selection"),
            State::On,
            submit_for_production,
        )
        .write_body(
            "assign_warranty_claim",
            Method::POST,
            "/api/v1/property-dev/warranty-claims/{w_id}/assign",
            record("property_dev.process_warranty"),
            State::On,
            assign_warranty,
        )
}

/// Python publishes these and logs no activity.
pub(crate) fn told(change: Change, reply: Reply, events: Vec<Event>) -> Written {
    let history = History::Silent("Python logs no activity for these records");
    change.done(reply, history, Events::Send(events))
}

pub(crate) fn event(name: &'static str, object: String, data: Value) -> Event {
    Event { name, source_module: "property_dev", object, data }
}

/// Run one statement about the record `$1`.
async fn run(change: &mut Change, sql: impl SqlSafeStr + Send, id: &str) -> Result<(), Stop> {
    sqlx::query(sql).bind(id).execute(change.db()).await?;
    Ok(())
}

/// One text the record `$1` leads to.
async fn word(change: &mut Change, sql: &'static str, id: &str) -> Result<Option<String>, Stop> {
    let found: Option<Option<String>> = sqlx::query_scalar(sql).bind(id).fetch_optional(change.db()).await?;
    Ok(found.flatten())
}

// Reservations.

const FREE_HELD_PLOT: &str =
    "UPDATE oe_property_dev_plot SET status = 'planned', updated_at = now() WHERE id = $1 AND status = 'reserved'";

/// Cancel or expire: only an active reservation may become either.
async fn close_reservation(
    ctx: Ctx,
    user: Principal,
    mut change: Change,
    to: &'static str,
    name: &'static str,
) -> Result<Written, Stop> {
    let key = mine_at(&ctx, &user, "r_id", of::RESERVATION).await?;
    hold(&mut change, lock!("oe_property_dev_reservation"), key).await?;
    let before: ReservationResponse = stored(&mut change, RESERVATION, key).await?;
    if before.status != "active" {
        return Err(REFUSED);
    }
    sqlx::query("UPDATE oe_property_dev_reservation SET status = $2, updated_at = now() WHERE id = $1")
        .bind(key)
        .bind(to)
        .execute(change.db())
        .await?;
    let row: ReservationResponse = stored(&mut change, RESERVATION, key).await?;
    run(&mut change, FREE_HELD_PLOT, &row.plot_id.0).await?;
    let data = json!({"reservation_id": key, "plot_id": row.plot_id.0});
    let reply = Reply::json(&row)?;
    Ok(told(change, reply, vec![event(name, format!("reservation:{key}"), data)]))
}

async fn cancel_reservation(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    close_reservation(ctx, user, change, "cancelled", "property_dev.reservation.cancelled").await
}

async fn expire_reservation(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    close_reservation(ctx, user, change, "expired", "property_dev.reservation.expired").await
}

/// A number of a reservation or a contract as `_RESERVATION_NUMBER_PATTERN` takes it.
pub(crate) fn numbered(prefix: &'static str) -> impl Fn(&Value) -> Option<String> {
    move |value| {
        let text = stripped(0, 64)(value)?;
        let rest = text.strip_prefix(prefix)?;
        let (code, sequence) = rest.rsplit_once('-')?;
        let sound = (1..=40).contains(&code.len())
            && code.bytes().all(|b| b.is_ascii_uppercase() || b.is_ascii_digit() || b == b'-')
            && sequence.len() == 5
            && sequence.bytes().all(|b| b.is_ascii_digit());
        sound.then_some(text)
    }
}

/// The next number of a plot; the plot is locked by the caller, so that two are not counted at once.
pub(crate) async fn next_number(
    change: &mut Change,
    sql: &'static str,
    prefix: &str,
    plot: &str,
) -> Result<String, Stop> {
    let code: String = sqlx::query_scalar(
        "SELECT upper(d.code) FROM oe_property_dev_plot l \
         JOIN oe_property_dev_development d ON d.id = l.development_id WHERE l.id = $1",
    )
    .bind(plot)
    .fetch_one(change.db())
    .await?;
    let taken: i64 = sqlx::query_scalar(sql).bind(plot).fetch_one(change.db()).await?;
    Ok(format!("{prefix}{code}-{:05}", taken + 1))
}

pub(crate) struct NewReservation {
    pub plot: String,
    pub lead: Option<String>,
    pub buyer: Option<String>,
    pub tenant: Option<String>,
    pub number: Option<String>,
    pub deposit: Num,
    pub currency: String,
    pub days: i32,
    pub expires: Option<String>,
    pub metadata: Record,
}

impl Input for NewReservation {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("tenant_id", id)?.optional().is_some() {
            return Err(Stop::Forward("a tenant that was named"));
        }
        let currency = fields.get("currency", stripped(3, 3))?.required()?;
        Ok(Self {
            plot: fields.get("plot_id", id)?.required()?,
            lead: fields.get("lead_id", id)?.optional(),
            buyer: fields.get("buyer_id", id)?.optional(),
            tenant: None,
            number: fields.get("reservation_number", numbered("RES-"))?.optional(),
            deposit: fields.get("deposit_amount", price(18, 2))?.required()?,
            currency: iso_currency(&currency.into()).ok_or(REFUSED)?,
            days: fields.get("cooling_off_days", count(0, 90))?.or(7)?,
            expires: fields.get("expires_at", dated)?.optional(),
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

async fn create_reservation(
    ctx: Ctx,
    user: Principal,
    new: NewReservation,
    mut change: Change,
) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::PLOT, &new.plot).await?;
    free_plot(&mut change, &new.plot).await?;
    if let Some(lead) = &new.lead
        && !says(&mut change, "SELECT EXISTS (SELECT 1 FROM oe_property_dev_lead WHERE id = $1)", lead).await?
    {
        return Err(REFUSED);
    }
    if let Some(buyer) = &new.buyer
        && !says(&mut change, "SELECT EXISTS (SELECT 1 FROM oe_property_dev_buyer WHERE id = $1)", buyer).await?
    {
        return Err(REFUSED);
    }
    let (row, said) = reserve(&mut change, &new).await?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(told(change, reply, vec![said]))
}

/// Lock the plot and go on only while it may still be reserved.
pub(crate) async fn free_plot(change: &mut Change, plot: &str) -> Result<(), Stop> {
    hold(change, lock!("oe_property_dev_plot"), plot).await?;
    let free = "SELECT EXISTS (SELECT 1 FROM oe_property_dev_plot \
                WHERE id = $1 AND status NOT IN ('reserved', 'sold', 'handed_over'))";
    if says(change, free, plot).await? { Ok(()) } else { Err(REFUSED) }
}

/// `_create_reservation_internal`: the reservation as answered, and the event about it.
pub(crate) async fn reserve(change: &mut Change, new: &NewReservation) -> Result<(ReservationResponse, Event), Stop> {
    // A price list in force is quoted by the price rules, which Python runs.
    let listed = "SELECT EXISTS (SELECT 1 FROM oe_property_dev_price_list p \
                  JOIN oe_property_dev_plot l ON l.development_id = p.development_id \
                  WHERE l.id = $1 AND p.status = 'active')";
    if says(change, listed, &new.plot).await? {
        return Err(Stop::Forward("a price list in force, which Python quotes from"));
    }
    let base: String = sqlx::query_scalar(
        "SELECT CASE WHEN COALESCE(price_base, 0) = 0 THEN '0' ELSE price_base::text END \
         FROM oe_property_dev_plot WHERE id = $1",
    )
    .bind(&new.plot)
    .fetch_one(change.db())
    .await?;
    let number = match &new.number {
        Some(number) => number.clone(),
        None => {
            let taken = "SELECT count(*) FROM oe_property_dev_reservation WHERE plot_id = $1";
            next_number(change, taken, "RES-", &new.plot).await?
        }
    };
    let snapshot = json!({
        "base_price": base,
        "lines": [],
        "total": base,
        "currency": new.currency,
        "price_list_id": null,
    });
    let Value::Object(kept) = snapshot.clone() else { return Err(REFUSED) };
    let key = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_reservation (id, created_at, updated_at, plot_id, lead_id, buyer_id, \
         reservation_number, deposit_amount, currency, deposit_paid_at, cooling_off_days, cooling_off_until, \
         expires_at, status, price_breakdown_snapshot, metadata, tenant_id) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric, $7, t, $8, \
         to_char((t AT TIME ZONE 'UTC')::date + $8, 'YYYY-MM-DD'), $9, 'active', $10::text::json, $11::text::json, $12 \
         FROM clock_timestamp() t",
    )
    .bind(&key)
    .bind(&new.plot)
    .bind(&new.lead)
    .bind(&new.buyer)
    .bind(&number)
    .bind(new.deposit.to_string())
    .bind(&new.currency)
    .bind(new.days)
    .bind(&new.expires)
    .bind(dumped(kept))
    .bind(dumped(new.metadata.clone()))
    .bind(&new.tenant)
    .execute(change.db())
    .await?;
    let mut row: ReservationResponse = stored(change, RESERVATION, &key).await?;
    row.deposit_amount = amounted(new.deposit)?;
    row.price_breakdown_snapshot = Stored::sent(snapshot)?;
    let data = json!({
        "reservation_id": key,
        "plot_id": new.plot,
        "lead_id": new.lead,
        "buyer_id": new.buyer,
        "deposit_amount": new.deposit.to_string(),
        "currency": new.currency,
    });
    Ok((row, event("property_dev.reservation.created", format!("reservation:{key}"), data)))
}

// Sales contracts.

struct NewContract {
    number: Option<String>,
    plot: String,
    reservation: Option<String>,
    signing: Option<String>,
    law: String,
    language: String,
    breakdown: Record,
    total: Num,
    currency: String,
    envelope: Option<String>,
    parent: Option<String>,
    revision: i32,
    terms: String,
    metadata: Record,
}

impl Input for NewContract {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("tenant_id", id)?.optional().is_some() {
            return Err(Stop::Forward("a tenant that was named"));
        }
        let currency = fields.get("currency", stripped(0, 3))?.or(String::new())?;
        let currency = if currency.is_empty() { currency } else { iso_currency(&currency.into()).ok_or(REFUSED)? };
        Ok(Self {
            number: fields.get("contract_number", numbered("SPA-"))?.optional(),
            plot: fields.get("plot_id", id)?.required()?,
            reservation: fields.get("reservation_id", id)?.optional(),
            signing: fields.get("signing_date", dated)?.optional(),
            law: fields.get("governing_law", words(16))?.or(String::new())?,
            language: fields.get("language", words(10))?.or("en".to_owned())?,
            breakdown: fields.get("total_price_breakdown", meta)?.or(Record::new())?,
            total: fields.get("total_value", price(15, 2))?.or(Num::ZERO)?,
            currency,
            envelope: fields.get("e_sign_envelope_id", words(255))?.optional(),
            parent: fields.get("parent_contract_id", id)?.optional(),
            revision: fields.get("revision_number", count(1, i32::MAX))?.or(1)?,
            terms: fields.get("terms_version", words(80))?.or(String::new())?,
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

async fn create_contract(ctx: Ctx, user: Principal, new: NewContract, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::PLOT, &new.plot).await?;
    hold(&mut change, lock!("oe_property_dev_plot"), &new.plot).await?;
    let number = match &new.number {
        Some(number) => number.clone(),
        None => {
            let taken = "SELECT count(*) FROM oe_property_dev_sales_contract WHERE plot_id = $1";
            next_number(&mut change, taken, "SPA-", &new.plot).await?
        }
    };
    let key = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_sales_contract (id, created_at, updated_at, contract_number, plot_id, \
         reservation_id, signing_date, governing_law, language, total_price_breakdown, total_value, currency, \
         e_sign_envelope_id, status, parent_contract_id, revision_number, terms_version, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8::text::json, $9::text::numeric, $10, $11, 'draft', $12, \
         $13, $14, $15::text::json FROM clock_timestamp() t",
    )
    .bind(&key)
    .bind(&number)
    .bind(&new.plot)
    .bind(&new.reservation)
    .bind(&new.signing)
    .bind(&new.law)
    .bind(&new.language)
    .bind(dumped(new.breakdown.clone()))
    .bind(new.total.to_string())
    .bind(&new.currency)
    .bind(&new.envelope)
    .bind(&new.parent)
    .bind(new.revision)
    .bind(&new.terms)
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let mut row: SalesContractResponse = stored(&mut change, CONTRACT, &key).await?;
    row.total_value = amounted(new.total)?;
    row.total_price_breakdown = Stored::sent(Value::Object(new.breakdown))?;
    let data = json!({
        "spa_id": key,
        "plot_id": new.plot,
        "total_value": new.total.to_string(),
        "currency": new.currency,
    });
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    let said = event("property_dev.spa.draft_created", format!("spa:{key}"), data);
    Ok(told(change, reply, vec![said]))
}

/// The contract in the path, locked.
async fn own_contract<'a>(
    ctx: &'a Ctx,
    user: &Principal,
    change: &mut Change,
) -> Result<(&'a str, SalesContractResponse), Stop> {
    let key = mine_at(ctx, user, "spa_id", of::CONTRACT).await?;
    hold(change, lock!("oe_property_dev_sales_contract"), key).await?;
    Ok((key, stored(change, CONTRACT, key).await?))
}

struct Envelope(Option<String>);

impl Input for Envelope {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.get("metadata", meta)?.or(Record::new())?;
        Ok(Self(fields.get("e_sign_envelope_id", words(255))?.optional()))
    }
}

async fn send_contract(
    ctx: Ctx,
    user: Principal,
    Envelope(envelope): Envelope,
    mut change: Change,
) -> Result<Written, Stop> {
    let (key, before) = own_contract(&ctx, &user, &mut change).await?;
    if !matches!(before.status.as_str(), "draft" | "sent_for_signature") {
        return Err(REFUSED);
    }
    let (parties, primary): (i64, i64) = sqlx::query_as(
        "SELECT count(*), count(*) FILTER (WHERE party_role = 'primary') \
         FROM oe_property_dev_contract_party WHERE sales_contract_id = $1",
    )
    .bind(key)
    .fetch_one(change.db())
    .await?;
    if primary == 0 {
        return Err(REFUSED);
    }
    sqlx::query(
        "UPDATE oe_property_dev_sales_contract SET status = 'sent_for_signature', \
         e_sign_envelope_id = COALESCE($2, e_sign_envelope_id), updated_at = now() WHERE id = $1",
    )
    .bind(key)
    .bind(&envelope)
    .execute(change.db())
    .await?;
    let row: SalesContractResponse = stored(&mut change, CONTRACT, key).await?;
    let data = json!({"spa_id": key, "envelope_id": row.e_sign_envelope_id, "party_count": parties});
    let reply = Reply::json(&row)?;
    let said = event("property_dev.spa.sent_for_signature", format!("spa:{key}"), data);
    Ok(told(change, reply, vec![said]))
}

struct Signed(Option<String>);

impl Input for Signed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("signing_date", dated)?.optional()))
    }
}

async fn sign_contract(ctx: Ctx, user: Principal, Signed(day): Signed, mut change: Change) -> Result<Written, Stop> {
    let (key, before) = own_contract(&ctx, &user, &mut change).await?;
    let target = match before.status.as_str() {
        "signed" => "countersigned",
        "sent_for_signature" | "partially_signed" => "signed",
        _ => return Err(REFUSED),
    };
    sqlx::query(
        "UPDATE oe_property_dev_sales_contract SET status = $2, \
         signing_date = COALESCE(NULLIF(signing_date, ''), $3, signing_date), updated_at = now() WHERE id = $1",
    )
    .bind(key)
    .bind(target)
    .bind(&day)
    .execute(change.db())
    .await?;
    let row: SalesContractResponse = stored(&mut change, CONTRACT, key).await?;
    if target == "countersigned" {
        let sold = "UPDATE oe_property_dev_plot SET status = 'sold', updated_at = now() \
                    WHERE id = $1 AND status = 'reserved'";
        run(&mut change, sold, &row.plot_id.0).await?;
        let due = "UPDATE oe_property_dev_instalment i SET status = 'due', updated_at = now() \
                   FROM oe_property_dev_payment_schedule s WHERE s.id = i.schedule_id AND s.sales_contract_id = $1 \
                   AND s.status = 'active' AND i.milestone_event = 'spa_signed' AND i.status = 'pending'";
        run(&mut change, due, key).await?;
    }
    let data = json!({
        "spa_id": key,
        "plot_id": row.plot_id.0,
        "status": row.status,
        "signing_date": row.signing_date,
    });
    let reply = Reply::json(&row)?;
    Ok(told(change, reply, vec![event("property_dev.spa.signed", format!("spa:{key}"), data)]))
}

async fn cancel_contract(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (key, before) = own_contract(&ctx, &user, &mut change).await?;
    if !matches!(
        before.status.as_str(),
        "draft" | "sent_for_signature" | "partially_signed" | "signed" | "countersigned"
    ) {
        return Err(REFUSED);
    }
    run(
        &mut change,
        "UPDATE oe_property_dev_sales_contract SET status = 'cancelled', updated_at = now() WHERE id = $1",
        key,
    )
    .await?;
    let stop = "UPDATE oe_property_dev_payment_schedule SET status = 'cancelled', updated_at = now() \
                WHERE sales_contract_id = $1 AND status = 'active'";
    run(&mut change, stop, key).await?;
    run(&mut change, FREE_HELD_PLOT, &before.plot_id.0).await?;
    let row: SalesContractResponse = stored(&mut change, CONTRACT, key).await?;
    let reply = Reply::json(&row)?;
    let said = event("property_dev.spa.cancelled", format!("spa:{key}"), json!({"spa_id": key}));
    Ok(told(change, reply, vec![said]))
}

// Contract parties.

struct NewParty {
    contract: String,
    buyer: String,
    share: Num,
    role: String,
    order: i32,
    signature: Option<String>,
    metadata: Record,
}

impl Input for NewParty {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The schema refuses a third place, where the column would round it.
        let share = |value: &Value| amount(value).filter(|sent| sent.places() <= 2).and_then(|_| percent(value));
        Ok(Self {
            contract: fields.get("sales_contract_id", id)?.required()?,
            buyer: fields.get("buyer_id", id)?.required()?,
            share: fields.get("ownership_pct", share)?.required()?,
            role: fields.get("party_role", choice(&PARTY_ROLES))?.or("primary".to_owned())?,
            order: fields.get("signing_order", count(0, i32::MAX))?.or(0)?,
            signature: fields.get("signature_ref", words(255))?.optional(),
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

async fn add_party(ctx: Ctx, user: Principal, new: NewParty, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::CONTRACT, &new.contract).await?;
    hold(&mut change, lock!("oe_property_dev_sales_contract"), &new.contract).await?;
    let open = "SELECT EXISTS (SELECT 1 FROM oe_property_dev_sales_contract \
                WHERE id = $1 AND status IN ('draft', 'sent_for_signature'))";
    if !says(&mut change, open, &new.contract).await?
        || !says(&mut change, "SELECT EXISTS (SELECT 1 FROM oe_property_dev_buyer WHERE id = $1)", &new.buyer).await?
    {
        return Err(REFUSED);
    }
    let (there, total, over): (bool, String, bool) = sqlx::query_as(
        "SELECT COALESCE(bool_or(buyer_id = $3), false), \
         (COALESCE(sum(NULLIF(ownership_pct, 0)), 0) + $2::text::numeric)::text, \
         COALESCE(sum(ownership_pct), 0) + $2::text::numeric > 100 \
         FROM oe_property_dev_contract_party WHERE sales_contract_id = $1",
    )
    .bind(&new.contract)
    .bind(new.share.to_string())
    .bind(&new.buyer)
    .fetch_one(change.db())
    .await?;
    if there || over {
        return Err(REFUSED);
    }
    let key = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_contract_party (id, created_at, updated_at, sales_contract_id, buyer_id, \
         ownership_pct, party_role, signing_order, signature_ref, metadata) \
         SELECT $1, t, t, $2, $3, $4::text::numeric, $5, $6, $7, $8::text::json FROM clock_timestamp() t",
    )
    .bind(&key)
    .bind(&new.contract)
    .bind(&new.buyer)
    .bind(new.share.to_string())
    .bind(&new.role)
    .bind(new.order)
    .bind(&new.signature)
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let mut row: ContractPartyResponse = stored(&mut change, PARTY, &key).await?;
    row.ownership_pct = amounted(new.share)?;
    let data = json!({
        "spa_id": new.contract,
        "buyer_id": new.buyer,
        "party_id": key,
        "ownership_pct": new.share.to_string(),
        "party_role": new.role,
        "ownership_total": total,
    });
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    let said = event("property_dev.contract_party.added", format!("contract_party:{key}"), data);
    Ok(told(change, reply, vec![said]))
}

async fn remove_party(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let key = mine_at(&ctx, &user, "party_id", of::CONTRACT_PARTY).await?;
    let found: Option<(String, String, String)> = sqlx::query_as(
        "SELECT s.id::text, p.buyer_id::text, s.status FROM oe_property_dev_contract_party p \
         JOIN oe_property_dev_sales_contract s ON s.id = p.sales_contract_id WHERE p.id = $1 FOR UPDATE OF s, p",
    )
    .bind(key)
    .fetch_optional(change.db())
    .await?;
    let Some((contract, buyer, status)) = found else { return Err(REFUSED) };
    if !matches!(status.as_str(), "draft" | "sent_for_signature") {
        return Err(REFUSED);
    }
    run(&mut change, "DELETE FROM oe_property_dev_contract_party WHERE id = $1", key).await?;
    let data = json!({"spa_id": contract, "buyer_id": buyer, "party_id": key});
    let said = event("property_dev.contract_party.removed", format!("contract_party:{key}"), data);
    Ok(told(change, Reply::nothing(), vec![said]))
}

// Payment schedules and instalments.

const FIRST_PENDING_DUE: &str = "UPDATE oe_property_dev_instalment SET status = 'due', updated_at = now() \
     WHERE id = (SELECT id FROM oe_property_dev_instalment WHERE schedule_id = $1 AND status = 'pending' \
     ORDER BY sequence LIMIT 1)";

async fn activate_schedule(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let key = mine_at(&ctx, &user, "schedule_id", of::SCHEDULE).await?;
    hold(&mut change, lock!("oe_property_dev_payment_schedule"), key).await?;
    let before: PaymentScheduleResponse = stored(&mut change, SCHEDULE, key).await?;
    match before.status.as_str() {
        "active" => {
            run(&mut change, FIRST_PENDING_DUE, key).await?;
            let reply = Reply::json(&before)?;
            return Ok(done(change, reply));
        }
        "suspended" => {}
        _ => return Err(REFUSED),
    }
    let active = "UPDATE oe_property_dev_payment_schedule SET status = 'active', updated_at = now() WHERE id = $1";
    run(&mut change, active, key).await?;
    run(&mut change, FIRST_PENDING_DUE, key).await?;
    let row: PaymentScheduleResponse = stored(&mut change, SCHEDULE, key).await?;
    let data = json!({"schedule_id": key, "sales_contract_id": row.sales_contract_id.0});
    let reply = Reply::json(&row)?;
    let said = event("property_dev.payment_schedule.activated", format!("payment_schedule:{key}"), data);
    Ok(told(change, reply, vec![said]))
}

/// `_maybe_complete_schedule`: the schedule is done when nothing on it is left to collect.
async fn completed(change: &mut Change, schedule: &str) -> Result<Option<Event>, Stop> {
    let settled = "SELECT count(*) > 0 AND bool_and(status IN ('paid', 'waived', 'cancelled')) \
                   FROM oe_property_dev_instalment WHERE schedule_id = $1";
    let all: Option<bool> = sqlx::query_scalar(settled).bind(schedule).fetch_one(change.db()).await?;
    if all != Some(true) {
        return Ok(None);
    }
    let close = "UPDATE oe_property_dev_payment_schedule SET status = 'completed', updated_at = now() WHERE id = $1";
    run(change, close, schedule).await?;
    let data = json!({"schedule_id": schedule});
    Ok(Some(event("property_dev.payment_schedule.completed", format!("payment_schedule:{schedule}"), data)))
}

/// The instalment in the path, locked.
async fn own_instalment<'a>(
    ctx: &'a Ctx,
    user: &Principal,
    change: &mut Change,
) -> Result<(&'a str, InstalmentResponse), Stop> {
    let key = mine_at(ctx, user, "ins_id", of::INSTALMENT).await?;
    hold(change, lock!("oe_property_dev_instalment"), key).await?;
    Ok((key, stored(change, INSTALMENT, key).await?))
}

struct Payment {
    amount: Num,
    paid: Option<Moment>,
    invoice: Option<String>,
}

impl Input for Payment {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let above_zero = |value: &Value| {
            amount(value)
                .filter(|sent| sent.is_positive())
                .and_then(|_| price(15, 2)(value))
                .filter(|n| n.is_positive())
        };
        Ok(Self {
            amount: fields.get("amount", above_zero)?.required()?,
            paid: fields.get("paid_at", moment)?.optional(),
            invoice: fields.get("invoice_ref", words(255))?.optional(),
        })
    }
}

async fn mark_paid(ctx: Ctx, user: Principal, sent: Payment, mut change: Change) -> Result<Written, Stop> {
    let (key, before) = own_instalment(&ctx, &user, &mut change).await?;
    if matches!(before.status.as_str(), "paid" | "waived" | "cancelled") {
        return Err(REFUSED);
    }
    let schedule: PaymentScheduleResponse = stored(&mut change, SCHEDULE, &before.schedule_id.0).await?;
    if schedule.status == "cancelled" {
        return Err(REFUSED);
    }
    // One minor unit of the currency either way counts as paid in full.
    let places = i32::try_from(minor_units(&schedule.currency)).map_err(|_| REFUSED)?;
    let (total, over, full): (String, bool, bool) = sqlx::query_as(
        "SELECT (COALESCE(NULLIF(amount_paid, 0), 0) + $2::text::numeric)::text, \
         COALESCE(amount_paid, 0) + $2::text::numeric > COALESCE(amount, 0) + power(10::numeric, -$3), \
         COALESCE(amount_paid, 0) + $2::text::numeric >= COALESCE(amount, 0) - power(10::numeric, -$3) \
         FROM oe_property_dev_instalment WHERE id = $1",
    )
    .bind(key)
    .bind(sent.amount.to_string())
    .bind(places)
    .fetch_one(change.db())
    .await?;
    if over {
        return Err(REFUSED);
    }
    let invoice = sent.invoice.filter(|text| !text.is_empty());
    sqlx::query(
        "UPDATE oe_property_dev_instalment SET amount_paid = round($2::text::numeric, 2), \
         status = CASE WHEN $3 THEN 'paid' ELSE status END, \
         paid_at = CASE WHEN $3 THEN COALESCE($4::text::timestamptz, clock_timestamp()) ELSE paid_at END, \
         invoice_ref = COALESCE($5, invoice_ref), updated_at = now() WHERE id = $1",
    )
    .bind(key)
    .bind(&total)
    .bind(full)
    .bind(sent.paid.map(|at| at.stored()))
    .bind(&invoice)
    .execute(change.db())
    .await?;
    let row: InstalmentResponse = stored(&mut change, INSTALMENT, key).await?;
    let mut events = Vec::new();
    if full {
        events.extend(completed(&mut change, &row.schedule_id.0).await?);
    }
    let data = json!({
        "instalment_id": key,
        "schedule_id": row.schedule_id.0,
        "amount_paid": sent.amount.to_string(),
        "amount_total_paid": total,
        "status": row.status,
    });
    events.push(event("property_dev.instalment.paid", format!("instalment:{key}"), data));
    let data = json!({
        "source_module": "property_dev",
        "source_id": key,
        "schedule_id": row.schedule_id.0,
        "amount": sent.amount.to_string(),
    });
    events.push(event("finance.cashflow.actual_received", format!("instalment:{key}"), data));
    let reply = Reply::json(&row)?;
    Ok(told(change, reply, events))
}

async fn issue_demand(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (key, before) = own_instalment(&ctx, &user, &mut change).await?;
    if matches!(before.status.as_str(), "paid" | "waived" | "cancelled") {
        return Err(REFUSED);
    }
    let schedule: PaymentScheduleResponse = stored(&mut change, SCHEDULE, &before.schedule_id.0).await?;
    if matches!(schedule.status.as_str(), "suspended" | "cancelled") {
        return Err(REFUSED);
    }
    let outstanding: String = sqlx::query_scalar(
        "SELECT CASE WHEN amount = 0 AND amount_paid = 0 THEN '0' ELSE (amount - amount_paid)::text END \
         FROM oe_property_dev_instalment WHERE id = $1",
    )
    .bind(key)
    .fetch_one(change.db())
    .await?;
    let late = format!(
        "UPDATE oe_property_dev_instalment SET status = 'overdue', updated_at = now() \
         WHERE id = $1 AND status = 'due' AND due_date <> '' AND due_date < {UTC_TODAY}"
    );
    run(&mut change, AssertSqlSafe(late), key).await?;
    let data = json!({
        "template": "INSTALMENT_DEMAND",
        "instalment_id": key,
        "schedule_id": before.schedule_id.0,
        "amount_outstanding": outstanding,
        "due_date": before.due_date,
        "milestone_label": before.milestone_label,
    });
    let row: InstalmentResponse = stored(&mut change, INSTALMENT, key).await?;
    let reply = Reply::json(&row)?;
    let said = event("correspondence.outbound.requested", format!("instalment:{key}"), data);
    Ok(told(change, reply, vec![said]))
}

struct Waiver(String);

impl Input for Waiver {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("reason", stripped(1, 500))?.required()?))
    }
}

async fn waive(ctx: Ctx, user: Principal, Waiver(reason): Waiver, mut change: Change) -> Result<Written, Stop> {
    let (key, before) = own_instalment(&ctx, &user, &mut change).await?;
    if !matches!(before.status.as_str(), "pending" | "due" | "overdue") {
        return Err(REFUSED);
    }
    let at: String = sqlx::query_scalar(
        "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')",
    )
    .fetch_one(change.db())
    .await?;
    let mut kept = before.metadata.0;
    kept.insert("waiver_reason".to_owned(), Value::String(reason.clone()));
    kept.insert("waived_at".to_owned(), Value::String(at));
    sqlx::query(
        "UPDATE oe_property_dev_instalment SET status = 'waived', metadata = $2::text::json, updated_at = now() \
         WHERE id = $1",
    )
    .bind(key)
    .bind(dumped(kept))
    .execute(change.db())
    .await?;
    let mut events = Vec::new();
    events.extend(completed(&mut change, &before.schedule_id.0).await?);
    let data = json!({"instalment_id": key, "schedule_id": before.schedule_id.0, "reason": reason});
    events.push(event("property_dev.instalment.waived", format!("instalment:{key}"), data));
    let row: InstalmentResponse = stored(&mut change, INSTALMENT, key).await?;
    let reply = Reply::json(&row)?;
    Ok(told(change, reply, events))
}

// Buyers.

/// `_DEPOSIT_FORFEITURE_RULES`: the fraction kept, the law it rests on and its summary.
fn forfeiture_rule(code: &str) -> (&'static str, &'static str, &'static str) {
    match code {
        "GB" => (
            "1.00",
            "PRA CP21/22 + UK SRA Property Standards",
            "Buyer forfeits full deposit after exchange of contracts; before exchange - full refund (cooling-off period applies).",
        ),
        "IE" => (
            "1.00",
            "Law Society of Ireland - Standard Conditions of Sale 2023",
            "Buyer forfeits 10% deposit on rescission after binding contract.",
        ),
        "ES" => (
            "1.00",
            "Código Civil Art. 1454 - Arras Penitenciales",
            "Buyer loses full deposit on retraction; seller-default is 2x deposit but is handled in seller-cancellation flow.",
        ),
        "PT" => (
            "1.00",
            "Código Civil Português Art. 442 - Sinal",
            "Buyer forfeits sinal (deposit) on contract rescission.",
        ),
        "AE" => (
            "1.00",
            "RERA Dubai Law No. (8) of 2007 - Article 11",
            "RERA escrow holds deposit; buyer forfeits full deposit on default after 30-day notice period if developer is not at fault.",
        ),
        "SA" => (
            "1.00",
            "Saudi Real Estate General Authority - Escrow Account Regs",
            "Buyer forfeits full deposit on default; seller delivers refund only when default is attributable to developer.",
        ),
        "US" => (
            "1.00",
            "Uniform Land Transactions Act (state-by-state)",
            "Earnest money typically forfeited on buyer default; state-specific overrides may reduce amount.",
        ),
        "DE" => (
            "0.00",
            "BGB §§ 311b, 313 - notarized purchase contract",
            "No standard deposit forfeiture under German civil code; developer may claim damages but no automatic deposit penalty.",
        ),
        "FR" => (
            "1.00",
            "Code civil Art. 1590 - arrhes",
            "Buyer forfeits arrhes on rescission; seller delivers 2x arrhes if seller withdraws.",
        ),
        "AU" => (
            "1.00",
            "Conveyancing Act (state-by-state) - typically 10% deposit",
            "Buyer forfeits deposit on default after cooling-off (typically 5 business days).",
        ),
        _ => (
            "1.00",
            "Generic common-law forfeiture",
            "No jurisdiction-specific rule loaded; full deposit forfeited on buyer-initiated cancellation (generic default).",
        ),
    }
}

struct Cancellation {
    day: String,
    reason: String,
    jurisdiction: Option<String>,
}

impl Input for Cancellation {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Beyond ASCII Python's capitals may differ.
        let code = |value: &Value| words(8)(value).filter(|text| text.is_ascii());
        Ok(Self {
            day: fields.get("cancelled_at", dated)?.required()?,
            reason: fields.get("reason", words(500))?.or(String::new())?,
            jurisdiction: fields.get("jurisdiction_override", code)?.optional(),
        })
    }
}

#[derive(Serialize)]
struct Forfeiture<'a> {
    buyer_id: &'a str,
    jurisdiction: String,
    deposit_amount: String,
    forfeited_amount: String,
    refundable_amount: String,
    rule_citation: &'static str,
    rule_summary: &'static str,
}

async fn cancel_buyer(ctx: Ctx, user: Principal, sent: Cancellation, mut change: Change) -> Result<Written, Stop> {
    let key = mine_at(&ctx, &user, "b_id", of::BUYER).await?;
    hold(&mut change, lock!("oe_property_dev_buyer"), key).await?;
    let before: BuyerResponse = stored(&mut change, BUYER, key).await?;
    if matches!(before.status.as_str(), "cancelled" | "completed") {
        return Err(REFUSED);
    }
    let pre_contract = matches!(before.status.as_str(), "lead" | "reserved");
    let code = match sent.jurisdiction.as_deref().filter(|code| !code.is_empty()) {
        Some(code) => code.to_ascii_uppercase(),
        None => word(&mut change, "SELECT jurisdiction FROM oe_property_dev_buyer WHERE id = $1", key)
            .await?
            .unwrap_or_default(),
    };
    if !code.is_ascii() {
        return Err(Stop::Forward("a jurisdiction Python writes in capitals its own way"));
    }
    let code = code.trim().to_ascii_uppercase();
    let (fraction, citation, summary) = if pre_contract {
        (
            "0",
            "Pre-contract / cooling-off period",
            "Cancellation before contract exchange - full refund regardless of jurisdiction.",
        )
    } else {
        forfeiture_rule(&code)
    };
    let currency = word(&mut change, "SELECT currency FROM oe_property_dev_buyer WHERE id = $1", key).await?;
    // Never finer than the two places the money columns hold.
    let places = i32::try_from(minor_units(currency.as_deref().unwrap_or_default()).min(2)).map_err(|_| REFUSED)?;
    let (deposit, forfeited, refundable): (String, String, String) = sqlx::query_as(
        "SELECT CASE WHEN a = 0 THEN '0' ELSE a::text END, \
         CASE WHEN $4 THEN '0' ELSE round(a * $2::text::numeric, $3)::text END, \
         CASE WHEN $4 THEN (CASE WHEN a = 0 THEN '0' ELSE a::text END) \
         ELSE round(a - round(a * $2::text::numeric, $3), $3)::text END \
         FROM (SELECT COALESCE(deposit_amount, 0) AS a FROM oe_property_dev_buyer WHERE id = $1) x",
    )
    .bind(key)
    .bind(fraction)
    .bind(places)
    .bind(pre_contract)
    .fetch_one(change.db())
    .await?;
    sqlx::query(
        "UPDATE oe_property_dev_buyer SET status = 'cancelled', cancelled_at = $2, cancelled_reason = $3, \
         deposit_forfeited = $4::text::numeric, deposit_refunded = $5::text::numeric, updated_at = now() \
         WHERE id = $1",
    )
    .bind(key)
    .bind(&sent.day)
    .bind(&sent.reason)
    .bind(&forfeited)
    .bind(&refundable)
    .execute(change.db())
    .await?;
    let row: BuyerResponse = stored(&mut change, BUYER, key).await?;
    let plot = row.plot_id.as_ref().map(|plot| plot.0.clone());
    if let Some(plot) = &plot {
        let held = "UPDATE oe_property_dev_plot SET status = 'planned', reservation_deadline = NULL, \
                    updated_at = now() WHERE id = $1 AND status = 'reserved'";
        let was: Option<String> =
            word(&mut change, "SELECT status FROM oe_property_dev_plot WHERE id = $1", plot).await?;
        match was.as_deref() {
            Some("reserved") => run(&mut change, held, plot).await?,
            Some("sold") => {
                let ready = "UPDATE oe_property_dev_plot SET status = 'ready', updated_at = now() WHERE id = $1";
                run(&mut change, ready, plot).await?;
            }
            _ => {}
        }
    }
    let data = json!({
        "buyer_id": key,
        "development_id": row.development_id.0,
        "plot_id": plot,
        "deposit_forfeited": forfeited,
        "deposit_refunded": refundable,
        "rule_citation": citation,
    });
    let reply = Reply::json(&Forfeiture {
        buyer_id: key,
        jurisdiction: if code.is_empty() { "-".to_owned() } else { code },
        deposit_amount: deposit,
        forfeited_amount: forfeited,
        refundable_amount: refundable,
        rule_citation: citation,
        rule_summary: summary,
    })?;
    Ok(told(change, reply, vec![event("property_dev.buyer.cancelled", format!("buyer:{key}"), data)]))
}

struct Contracted {
    value: Num,
    currency: String,
    signed: String,
    paid: Option<String>,
    freeze: Option<String>,
    deposit: Option<Num>,
    jurisdiction: Option<String>,
}

impl Input for Contracted {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let code = |value: &Value| words(8)(value).filter(|text| text.is_ascii());
        fields.get("metadata", meta)?.or(Record::new())?;
        Ok(Self {
            value: fields.get("contract_value", price(18, 2))?.required()?,
            currency: fields.get("currency", stripped(1, 8))?.required()?,
            signed: fields.get("contract_signed_at", dated)?.required()?,
            paid: fields.get("deposit_paid_at", dated)?.optional(),
            freeze: fields.get("freeze_deadline", dated)?.optional(),
            deposit: fields.get("deposit_amount", price(18, 2))?.optional(),
            jurisdiction: fields.get("jurisdiction", code)?.optional(),
        })
    }
}

async fn contract_buyer(ctx: Ctx, user: Principal, sent: Contracted, mut change: Change) -> Result<Written, Stop> {
    let key = mine_at(&ctx, &user, "b_id", of::BUYER).await?;
    hold(&mut change, lock!("oe_property_dev_buyer"), key).await?;
    let before: BuyerResponse = stored(&mut change, BUYER, key).await?;
    if !matches!(before.status.as_str(), "lead" | "reserved" | "contracted") {
        return Err(REFUSED);
    }
    let jurisdiction = sent.jurisdiction.filter(|code| !code.is_empty()).map(|code| code.to_ascii_uppercase());
    sqlx::query(
        "UPDATE oe_property_dev_buyer SET status = 'contracted', contract_value = $2::text::numeric, currency = $3, \
         contract_signed_at = $4, deposit_paid_at = $5, freeze_deadline = $6, \
         deposit_amount = COALESCE($7::text::numeric, deposit_amount), jurisdiction = COALESCE($8, jurisdiction), \
         updated_at = now() WHERE id = $1",
    )
    .bind(key)
    .bind(sent.value.to_string())
    .bind(&sent.currency)
    .bind(&sent.signed)
    .bind(&sent.paid)
    .bind(&sent.freeze)
    .bind(text_of(sent.deposit))
    .bind(&jurisdiction)
    .execute(change.db())
    .await?;
    let row: BuyerResponse = stored(&mut change, BUYER, key).await?;
    let (value, deposit, law): (String, String, String) = sqlx::query_as(
        "SELECT contract_value::text, CASE WHEN COALESCE(deposit_amount, 0) = 0 THEN '0' \
         ELSE deposit_amount::text END, COALESCE(jurisdiction, '') FROM oe_property_dev_buyer WHERE id = $1",
    )
    .bind(key)
    .fetch_one(change.db())
    .await?;
    let data = json!({
        "buyer_id": key,
        "development_id": row.development_id.0,
        "plot_id": row.plot_id.as_ref().map(|plot| plot.0.clone()),
        "contract_value": value,
        "currency": sent.currency,
        "contract_signed_at": sent.signed,
        "deposit_amount": deposit,
        "jurisdiction": law,
    });
    let reply = Reply::json(&row)?;
    Ok(told(change, reply, vec![event("property_dev.buyer.contracted", format!("buyer:{key}"), data)]))
}

// Handovers, selections and warranty claims.

struct Completion {
    day: String,
    signature: String,
    keys: Option<String>,
    passed: bool,
    snags: i32,
    notes: Option<String>,
}

impl Input for Completion {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            day: fields.get("completed_at", dated)?.required()?,
            signature: fields.get("customer_signature_ref", stripped(1, 255))?.required()?,
            keys: fields.get("keys_handed_over_at", dated)?.optional(),
            passed: fields.get("final_check_passed", Value::as_bool)?.or(true)?,
            snags: fields.get("snag_count_at_handover", count(0, i32::MAX))?.or(0)?,
            notes: fields.get("notes", stripped(0, usize::MAX))?.optional(),
        })
    }
}

async fn complete_handover(ctx: Ctx, user: Principal, sent: Completion, mut change: Change) -> Result<Written, Stop> {
    let key = mine_at(&ctx, &user, "h_id", of::HANDOVER).await?;
    hold(&mut change, lock!("oe_property_dev_handover"), key).await?;
    let before: HandoverResponse = stored(&mut change, HANDOVER, key).await?;
    if before.completed_at.as_deref().is_some_and(|day| !day.is_empty()) {
        let reply = Reply::json(&before)?;
        return Ok(done(change, reply));
    }
    let missing = "SELECT EXISTS (SELECT 1 FROM oe_property_dev_handover_doc \
                   WHERE handover_id = $1 AND is_required AND NOT is_delivered)";
    if says(&mut change, missing, key).await? {
        return Err(REFUSED);
    }
    sqlx::query(
        "UPDATE oe_property_dev_handover SET completed_at = $2, customer_signature_ref = $3, \
         keys_handed_over_at = $4, final_check_passed = $5, snag_count_at_handover = $6, \
         notes = COALESCE($7, notes), updated_at = now() WHERE id = $1",
    )
    .bind(key)
    .bind(&sent.day)
    .bind(&sent.signature)
    .bind(sent.keys.as_ref().unwrap_or(&sent.day))
    .bind(sent.passed)
    .bind(sent.snags)
    .bind(&sent.notes)
    .execute(change.db())
    .await?;
    let plot = before.plot_id.0.clone();
    let over = "UPDATE oe_property_dev_plot SET status = 'handed_over', updated_at = now() WHERE id = $1";
    run(&mut change, over, &plot).await?;
    let buyers: Vec<(String, String)> =
        sqlx::query_as("SELECT id::text, status FROM oe_property_dev_buyer WHERE plot_id = $1 FOR UPDATE")
            .bind(&plot)
            .fetch_all(change.db())
            .await?;
    if buyers.len() > 1 {
        return Err(Stop::Forward("two buyers of one plot, which Python fails on"));
    }
    let buyer = buyers.into_iter().next();
    let advances = buyer.as_ref().is_some_and(|(_, status)| status == "contracted");
    if let Some((buyer, _)) = buyer.as_ref().filter(|_| advances) {
        let finished = "UPDATE oe_property_dev_buyer SET status = 'completed', updated_at = now() WHERE id = $1";
        run(&mut change, finished, buyer).await?;
    }
    let row: HandoverResponse = stored(&mut change, HANDOVER, key).await?;
    let data = json!({
        "handover_id": key,
        "plot_id": plot,
        "completed_at": sent.day,
        "snag_count": sent.snags,
        "final_check_passed": sent.passed,
        "buyer_id": buyer.map(|(buyer, _)| buyer),
        "buyer_completed": advances,
    });
    let reply = Reply::json(&row)?;
    let said = event("property_dev.handover.completed", format!("handover:{key}"), data);
    Ok(told(change, reply, vec![said]))
}

async fn lock_selection(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let key = mine_at(&ctx, &user, "s_id", of::SELECTION).await?;
    hold(&mut change, lock!("oe_property_dev_buyer_selection"), key).await?;
    let before: BuyerSelectionResponse = stored(&mut change, SELECTION, key).await?;
    match before.status.as_str() {
        "locked" => {
            let reply = Reply::json(&before)?;
            return Ok(done(change, reply));
        }
        "draft" | "submitted" => {}
        _ => return Err(REFUSED),
    }
    let close = format!(
        "UPDATE oe_property_dev_buyer_selection SET status = 'locked', locked_at = {UTC_TODAY}, \
         updated_at = now() WHERE id = $1"
    );
    run(&mut change, AssertSqlSafe(close), key).await?;
    let row: BuyerSelectionResponse = stored(&mut change, SELECTION, key).await?;
    let value =
        word(&mut change, "SELECT total_options_value::text FROM oe_property_dev_buyer_selection WHERE id = $1", key)
            .await?;
    let data = json!({
        "selection_id": key,
        "buyer_id": row.buyer_id.0,
        "total_options_value": value,
        "locked_at": row.locked_at,
    });
    let reply = Reply::json(&row)?;
    Ok(told(change, reply, vec![event("property_dev.selection.locked", format!("selection:{key}"), data)]))
}

async fn submit_for_production(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let named = mine_at(&ctx, &user, "s_id", of::SELECTION).await?;
    // Python takes the buyer's newest selection, which need not be the one named.
    let (key, buyer, development, plot, value): (String, String, String, Option<String>, String) = sqlx::query_as(
        "SELECT s.id::text, b.id::text, b.development_id::text, b.plot_id::text, s.total_options_value::text \
         FROM oe_property_dev_buyer_selection n JOIN oe_property_dev_buyer b ON b.id = n.buyer_id \
         JOIN oe_property_dev_buyer_selection s ON s.buyer_id = b.id WHERE n.id = $1 \
         ORDER BY s.created_at DESC LIMIT 1 FOR UPDATE OF s",
    )
    .bind(named)
    .fetch_one(change.db())
    .await?;
    let row: BuyerSelectionResponse = stored(&mut change, SELECTION, &key).await?;
    if row.status != "locked" {
        return Err(REFUSED);
    }
    let flagged = sqlx::query(
        "UPDATE oe_property_dev_buyer_selection_item SET included_in_production = true, updated_at = now() \
         WHERE selection_id = $1",
    )
    .bind(&key)
    .execute(change.db())
    .await?
    .rows_affected();
    let data = json!({
        "selection_id": key,
        "buyer_id": buyer,
        "development_id": development,
        "plot_id": plot,
        "total_options_value": value,
        "item_count": flagged,
    });
    let reply = Reply::json(&row)?;
    let said = event("property_dev.selection.submitted_for_production", format!("selection:{key}"), data);
    Ok(told(change, reply, vec![said]))
}

struct Assignee(Option<String>);

impl Input for Assignee {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("assigned_to_user_id", id)?.optional()))
    }
}

async fn assign_warranty(
    ctx: Ctx,
    user: Principal,
    Assignee(who): Assignee,
    mut change: Change,
) -> Result<Written, Stop> {
    let key = mine_at(&ctx, &user, "w_id", of::WARRANTY).await?;
    hold(&mut change, lock!("oe_property_dev_warranty_claim"), key).await?;
    sqlx::query("UPDATE oe_property_dev_warranty_claim SET assigned_to_user_id = $2, updated_at = now() WHERE id = $1")
        .bind(key)
        .bind(&who)
        .execute(change.db())
        .await?;
    let mut row: WarrantyClaimResponse = stored(&mut change, CLAIM, key).await?;
    row.is_in_warranty = in_warranty(&row)?;
    let data = json!({"claim_id": key, "assigned_to_user_id": who});
    let reply = Reply::json(&row)?;
    Ok(told(change, reply, vec![event("property_dev.warranty.assigned", format!("warranty:{key}"), data)]))
}
