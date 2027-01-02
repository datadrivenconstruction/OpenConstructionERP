//! Changing a pursuit, what its proponents offered, the award of a lot and the terms of a bid bond.
//! Whatever reaches the bid outcome ledger or a surety limit is Python's.

use std::collections::BTreeMap;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{day, flag, id, one_of, text, whole},
    json, new_id,
    num::{Num, Plain},
    stored::{Id, failed},
    text::py_strip,
};
use serde_json::{Map, Value};
use sqlx::FromRow;

use crate::write::{money, places};
use crate::write_more::{
    Event, MISSING, STATUSES, country, currency, done, locked, log, outside_the_ledger, percentage, pursuit, sources,
    user_name,
};
use crate::{BOND, BY_BOND, BY_OFFER, BY_SOLICITATION, Bond, Solicitation};

const LONG: usize = usize::MAX;
const OFFER_STATUSES: &[&str] = &["submitted", "withdrawn", "disqualified", "rejected"];
const RESPONSIVENESS: &[&str] = &["responsive", "non_responsive", "unknown"];
const AMOUNT_STATES: &[&str] = &["published", "not_published", "unknown"];
const VERIFICATIONS: &[&str] = &["unverified", "verified", "disputed"];

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission, param, project| Access::Filed { permission, param, project };
    let pursuit = |permission| of(permission, "solicitation_id", BY_SOLICITATION);
    module
        .write_body(
            "update_solicitation",
            Method::PATCH,
            "/api/v1/solicitations/{solicitation_id}/",
            pursuit("solicitations.update"),
            State::On,
            update_solicitation,
        )
        .write_body(
            "set_our_result",
            Method::PUT,
            "/api/v1/solicitations/{solicitation_id}/our-result/",
            pursuit("solicitations.update"),
            State::On,
            set_our_result,
        )
        .write_body(
            "add_offer",
            Method::POST,
            "/api/v1/solicitations/{solicitation_id}/offers/",
            pursuit("solicitations.create"),
            State::On,
            add_offer,
        )
        .write_body(
            "update_offer",
            Method::PATCH,
            "/api/v1/solicitations/offers/{offer_id}/",
            of("solicitations.update", "offer_id", BY_OFFER),
            State::On,
            update_offer,
        )
        .write_rows(
            "add_lines",
            Method::POST,
            "/api/v1/solicitations/offers/{offer_id}/lines/",
            of("solicitations.create", "offer_id", BY_OFFER),
            State::On,
            add_lines,
        )
        .write_body(
            "set_award",
            Method::PUT,
            "/api/v1/solicitations/{solicitation_id}/awards/",
            pursuit("solicitations.award"),
            State::On,
            set_award,
        )
        .write_body(
            "update_bond",
            Method::PATCH,
            "/api/v1/solicitations/bonds/{bond_id}/",
            of("solicitations.update", "bond_id", BY_BOND),
            State::On,
            update_bond,
        )
}

fn date(value: &Value) -> Option<String> {
    day(value).map(|day| day.to_string())
}

/// Whether two stored or sent numbers are the same one, as Python compares `Decimal`.
fn same(held: Option<&str>, new: Option<Num>) -> Result<bool, Stop> {
    Ok(match (held, new) {
        (None, None) => true,
        (Some(held), Some(new)) => {
            Num::read(held)?.ok_or(Stop::Forward("a stored number of another shape"))?.compare(new)?.is_eq()
        }
        _ => false,
    })
}

fn plain(number: Option<Num>) -> Option<String> {
    number.map(|number| Plain(number).to_string())
}

// ── The pursuit ────────────────────────────────────────────────────────────

/// `SolicitationUpdate`: a `null` empties what may be empty and counts as not sent for the rest.
struct PursuitChange {
    texts: Vec<(&'static str, String)>,
    due: Option<Option<String>>,
    validity: Option<Option<String>>,
    percent: Option<Option<String>>,
    notice: Option<Option<i64>>,
    opportunity: Option<Option<String>>,
    tender: Option<Option<String>>,
    assigned: Option<Option<String>>,
    sources: Option<Value>,
}

impl Input for PursuitChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut texts = Vec::new();
        for (column, value) in [
            ("title", fields.get("title", text(1, 255))?.optional()),
            ("reference", fields.get("reference", text(0, 120))?.optional()),
            ("owner_name", fields.get("owner_name", text(0, 255))?.optional()),
            ("country", fields.get("country", country)?.optional()),
            ("currency", fields.get("currency", currency)?.optional()),
            ("status", fields.get("status", one_of(STATUSES))?.optional()),
            ("notes", fields.get("notes", text(0, LONG))?.optional()),
        ] {
            if let Some(value) = value {
                texts.push((column, value));
            }
        }
        Ok(Self {
            texts,
            due: fields.get("bid_due_date", date)?.sent(),
            validity: fields.get("bid_validity_until", date)?.sent(),
            percent: fields.get("bond_required_pct", percentage)?.sent(),
            notice: fields.get("bond_notice_days", whole(1, 365))?.sent(),
            opportunity: fields.get("opportunity_id", id)?.sent(),
            tender: fields.get("tender_id", id)?.sent(),
            assigned: fields.get("assigned_to", text(0, 36))?.sent(),
            sources: fields.get("sources", sources)?.optional(),
        })
    }
}

/// `_sync_outcome(create=True)` can open or continue a ledger entry only when we hold a price of
/// our own there or the pursuit names a tender.
async fn could_enter_the_ledger(change: &mut Change, solicitation_id: &str) -> Result<bool, Stop> {
    Ok(sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_solicitation WHERE id = $1 AND tender_id IS NOT NULL) \
         OR EXISTS (SELECT 1 FROM oe_solicitation_offer WHERE solicitation_id = $1 AND is_ours)",
    )
    .bind(solicitation_id)
    .fetch_one(change.db())
    .await?)
}

async fn update_solicitation(
    ctx: Ctx,
    user: Principal,
    sent: PursuitChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let solicitation_id = ctx.id("solicitation_id")?.to_owned();
    let row = locked(&mut change, &solicitation_id).await?;
    outside_the_ledger(&mut change, &solicitation_id).await?;
    if sent.due.is_some() || sent.validity.is_some() {
        // Both are written as YYYY-MM-DD, which orders as text.
        let due = sent.due.as_ref().unwrap_or(&row.bid_due_date);
        let until = sent.validity.as_ref().unwrap_or(&row.bid_validity_until);
        if matches!((due, until), (Some(due), Some(until)) if until < due) {
            return Err(MISSING);
        }
    }
    let mut update = Update::new("oe_solicitation");
    for (column, new) in &sent.texts {
        let held = match *column {
            "title" => &row.title,
            "reference" => &row.reference,
            "owner_name" => &row.owner_name,
            "country" => &row.country,
            "currency" => &row.currency,
            "status" => &row.status,
            _ => &row.notes,
        };
        if held == new {
            continue;
        }
        if *column == "status" {
            if new == "cancelled" && could_enter_the_ledger(&mut change, &solicitation_id).await? {
                return Err(Stop::Forward("a cancelled pursuit may open an entry of the bid ledger"));
            }
            let event = Event { kind: "status", from_value: held, to_value: new, ..Event::default() };
            log(&mut change, &solicitation_id, &user.id, event).await?;
        }
        update.put(column, new.clone(), "");
    }
    for (column, held, new) in [
        ("bid_due_date", &row.bid_due_date, &sent.due),
        ("bid_validity_until", &row.bid_validity_until, &sent.validity),
    ] {
        if let Some(new) = new
            && held != new
        {
            update.put(column, new.clone(), "::text::date");
        }
    }
    if let Some(new) = &sent.percent
        && !same(row.bond_required_pct.as_deref(), new.as_deref().map(Num::read).transpose()?.flatten())?
    {
        update.put("bond_required_pct", new.clone(), "::text::numeric");
    }
    if let Some(new) = sent.notice
        && row.bond_notice_days.map(i64::from) != new
    {
        update.put("bond_notice_days", new, "::int8::int4");
    }
    for (column, held, new) in [
        ("opportunity_id", row.opportunity_id.as_ref().map(|id| id.0.as_str()), &sent.opportunity),
        ("tender_id", row.tender_id.as_ref().map(|id| id.0.as_str()), &sent.tender),
        ("assigned_to", row.assigned_to.as_deref(), &sent.assigned),
    ] {
        if let Some(new) = new
            && held != new.as_deref()
        {
            update.put(column, new.clone(), "");
        }
    }
    if let Some(new) = &sent.sources {
        let held = Value::Array(row.sources.0.iter().cloned().map(Value::Object).collect());
        if held != *new {
            update.put("sources", json::dumps(new), "::text::json");
        }
    }
    update.run(&solicitation_id, change.db()).await?;
    let mut row = pursuit(&mut change, &solicitation_id).await?;
    if let Some(percent) = sent.percent {
        row.bond_required_pct = percent;
    }
    let mut reply = Reply::json(&row)?;
    if let Some(sources) = &sent.sources {
        reply = reply.ordered_as(sources)?;
    }
    Ok(done(change, reply))
}

// ── Our result ─────────────────────────────────────────────────────────────

struct OurResult {
    result: String,
    reason: String,
}

impl Input for OurResult {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            result: fields.get("our_result", one_of(&["pending", "won", "lost", "not_submitted"]))?.required()?,
            reason: fields.get("our_result_reason", text(0, 2000))?.or(String::new())?,
        })
    }
}

async fn set_our_result(ctx: Ctx, user: Principal, new: OurResult, mut change: Change) -> Result<Written, Stop> {
    let solicitation_id = ctx.id("solicitation_id")?.to_owned();
    let row = locked(&mut change, &solicitation_id).await?;
    outside_the_ledger(&mut change, &solicitation_id).await?;
    let decided = new.result != row.our_result && new.result != "pending";
    if decided && new.result != "not_submitted" && could_enter_the_ledger(&mut change, &solicitation_id).await? {
        return Err(Stop::Forward("a decided result may open an entry of the bid ledger"));
    }
    if new.result != row.our_result || new.reason != row.our_result_reason {
        // A result older than the history is written down before it is overwritten.
        if row.our_result != "pending" {
            let name = user_name(&mut change, None).await?;
            sqlx::query(
                "INSERT INTO oe_solicitation_event (id, solicitation_id, kind, subject, from_value, to_value, \
                 reason, user_id, user_name, before_history, decided_on, created_at, updated_at) \
                 SELECT $1, $2, 'our_result', '', '', $3, $4, NULL, $5, true, NULL, t, t \
                 FROM clock_timestamp() t WHERE NOT EXISTS (SELECT 1 FROM oe_solicitation_event \
                 WHERE solicitation_id = $2 AND kind = 'our_result')",
            )
            .bind(new_id())
            .bind(&solicitation_id)
            .bind(&row.our_result)
            .bind(&row.our_result_reason)
            .bind(name)
            .execute(change.db())
            .await?;
        }
        let event = Event {
            kind: "our_result",
            from_value: &row.our_result,
            to_value: &new.result,
            reason: &new.reason,
            ..Event::default()
        };
        log(&mut change, &solicitation_id, &user.id, event).await?;
        sqlx::query(
            "UPDATE oe_solicitation SET our_result = $2, our_result_reason = $3, updated_at = clock_timestamp() \
             WHERE id = $1",
        )
        .bind(&solicitation_id)
        .bind(&new.result)
        .bind(&new.reason)
        .execute(change.db())
        .await?;
    }
    let row = pursuit(&mut change, &solicitation_id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

// ── Offers ─────────────────────────────────────────────────────────────────

const OFFER: &str = "SELECT id, solicitation_id, parent_offer_id, proponent_name, is_ours, revision_label, \
     currency, amount::text AS amount, amount_status, published_rank, status, responsiveness, status_reason, \
     source_record_id, source_page, verification, notes FROM oe_solicitation_offer WHERE id = $1 FOR UPDATE";

async fn offer_row(change: &mut Change, offer_id: &str) -> Result<crate::Offer, Stop> {
    let row: Option<crate::Offer> =
        sqlx::query_as(OFFER).bind(offer_id).fetch_optional(change.db()).await.map_err(failed)?;
    row.ok_or(MISSING)
}

/// `_amount_state`: a stated amount is a published one.
fn amount_state(amount: bool, state: Option<&str>) -> Result<String, Stop> {
    if amount {
        if state.is_some_and(|state| state != "published") {
            return Err(MISSING);
        }
        return Ok("published".to_owned());
    }
    Ok(state.filter(|state| *state == "not_published").unwrap_or("unknown").to_owned())
}

struct NewOffer {
    proponent: String,
    ours: bool,
    parent: Option<String>,
    revision: String,
    currency: String,
    amount: Option<Num>,
    state: Option<String>,
    rank: Option<i64>,
    status: String,
    responsiveness: String,
    reason: String,
    record: Option<String>,
    page: Option<i64>,
    verification: String,
    notes: String,
}

impl Input for NewOffer {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let from_one = || whole(1, i64::from(i32::MAX));
        Ok(Self {
            proponent: fields.get("proponent_name", text(1, 255))?.required()?,
            ours: fields.get("is_ours", flag)?.or(false)?,
            parent: fields.get("parent_offer_id", id)?.optional(),
            revision: fields.get("revision_label", text(0, 60))?.or(String::new())?,
            currency: fields.get("currency", currency)?.or(String::new())?,
            amount: fields.get("amount", money)?.optional(),
            state: fields.get("amount_status", one_of(AMOUNT_STATES))?.optional(),
            rank: fields.get("published_rank", from_one())?.optional(),
            status: fields.get("status", one_of(OFFER_STATUSES))?.or("submitted".to_owned())?,
            responsiveness: fields.get("responsiveness", one_of(RESPONSIVENESS))?.or("unknown".to_owned())?,
            reason: fields.get("status_reason", text(0, LONG))?.or(String::new())?,
            record: fields.get("source_record_id", id)?.optional(),
            page: fields.get("source_page", from_one())?.optional(),
            verification: fields.get("verification", one_of(VERIFICATIONS))?.or("unverified".to_owned())?,
            notes: fields.get("notes", text(0, LONG))?.or(String::new())?,
        })
    }
}

async fn add_offer(ctx: Ctx, _: Principal, new: NewOffer, mut change: Change) -> Result<Written, Stop> {
    let solicitation_id = ctx.id("solicitation_id")?.to_owned();
    let row = locked(&mut change, &solicitation_id).await?;
    outside_the_ledger(&mut change, &solicitation_id).await?;
    if let Some(parent) = &new.parent
        && offer_row(&mut change, parent).await?.solicitation_id.0 != solicitation_id
    {
        return Err(MISSING);
    }
    let state = amount_state(new.amount.is_some(), new.state.as_deref())?;
    let code = if new.currency.is_empty() { row.currency } else { new.currency };
    let offer_id = new_id();
    sqlx::query(
        "INSERT INTO oe_solicitation_offer (id, created_at, updated_at, solicitation_id, parent_offer_id, \
         proponent_name, is_ours, revision_label, currency, amount, amount_status, published_rank, status, \
         responsiveness, status_reason, source_record_id, source_page, verification, notes) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8::text::numeric, $9, $10::int8::int4, $11, $12, $13, $14, \
         $15::int8::int4, $16, $17 FROM clock_timestamp() t",
    )
    .bind(&offer_id)
    .bind(&solicitation_id)
    .bind(&new.parent)
    .bind(&new.proponent)
    .bind(new.ours)
    .bind(&new.revision)
    .bind(&code)
    .bind(plain(new.amount))
    .bind(&state)
    .bind(new.rank)
    .bind(&new.status)
    .bind(&new.responsiveness)
    .bind(&new.reason)
    .bind(&new.record)
    .bind(new.page)
    .bind(&new.verification)
    .bind(&new.notes)
    .execute(change.db())
    .await?;
    let mut row = offer_row(&mut change, &offer_id).await?;
    // Python answers with the number as sent, not as the column holds it.
    row.amount = new.amount.map(|number| number.to_string());
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

struct OfferChange {
    texts: BTreeMap<&'static str, String>,
    amount: Option<Option<Num>>,
    rank: Option<Option<i64>>,
    record: Option<Option<String>>,
    page: Option<Option<i64>>,
}

impl Input for OfferChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let from_one = || whole(1, i64::from(i32::MAX));
        let mut texts = BTreeMap::new();
        for (column, value) in [
            ("proponent_name", fields.get("proponent_name", text(1, 255))?.optional()),
            ("revision_label", fields.get("revision_label", text(0, 60))?.optional()),
            ("currency", fields.get("currency", currency)?.optional()),
            ("amount_status", fields.get("amount_status", one_of(AMOUNT_STATES))?.optional()),
            ("status", fields.get("status", one_of(OFFER_STATUSES))?.optional()),
            ("responsiveness", fields.get("responsiveness", one_of(RESPONSIVENESS))?.optional()),
            ("status_reason", fields.get("status_reason", text(0, LONG))?.optional()),
            ("verification", fields.get("verification", one_of(VERIFICATIONS))?.optional()),
            ("notes", fields.get("notes", text(0, LONG))?.optional()),
        ] {
            if let Some(value) = value {
                texts.insert(column, value);
            }
        }
        Ok(Self {
            texts,
            amount: fields.get("amount", money)?.sent(),
            rank: fields.get("published_rank", from_one())?.sent(),
            record: fields.get("source_record_id", id)?.sent(),
            page: fields.get("source_page", from_one())?.sent(),
        })
    }
}

async fn update_offer(ctx: Ctx, _: Principal, mut sent: OfferChange, mut change: Change) -> Result<Written, Stop> {
    let offer_id = ctx.id("offer_id")?.to_owned();
    let row = offer_row(&mut change, &offer_id).await?;
    locked(&mut change, &row.solicitation_id.0).await?;
    outside_the_ledger(&mut change, &row.solicitation_id.0).await?;
    if sent.amount.is_some() || sent.texts.contains_key("amount_status") {
        let stated = sent.amount.map_or(row.amount.is_some(), |amount| amount.is_some());
        let state = sent.texts.get("amount_status").cloned().or_else(|| (!stated).then(|| row.amount_status.clone()));
        sent.texts.insert("amount_status", amount_state(stated, state.as_deref())?);
    }
    let mut update = Update::new("oe_solicitation_offer");
    for (column, new) in &sent.texts {
        let held = match *column {
            "proponent_name" => &row.proponent_name,
            "revision_label" => &row.revision_label,
            "currency" => &row.currency,
            "amount_status" => &row.amount_status,
            "status" => &row.status,
            "responsiveness" => &row.responsiveness,
            "status_reason" => &row.status_reason,
            "verification" => &row.verification,
            _ => &row.notes,
        };
        if held != new {
            update.put(column, new.clone(), "");
        }
    }
    if let Some(new) = sent.amount
        && !same(row.amount.as_deref(), new)?
    {
        update.put("amount", plain(new), "::text::numeric");
    }
    for (column, held, new) in
        [("published_rank", row.published_rank, sent.rank), ("source_page", row.source_page, sent.page)]
    {
        if let Some(new) = new
            && held.map(i64::from) != new
        {
            update.put(column, new, "::int8::int4");
        }
    }
    if let Some(new) = &sent.record
        && row.source_record_id.as_ref().map(|id| id.0.as_str()) != new.as_deref()
    {
        update.put("source_record_id", new.clone(), "");
    }
    update.run(&offer_id, change.db()).await?;
    let mut row = offer_row(&mut change, &offer_id).await?;
    if let Some(amount) = sent.amount {
        row.amount = amount.map(|number| number.to_string());
    }
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

// ── Lines of an offer ──────────────────────────────────────────────────────

struct NewLine {
    lot: String,
    item: String,
    description: String,
    unit: String,
    quantity: Option<Num>,
    price: Option<Num>,
    amount: Option<Num>,
    currency: String,
    kind: String,
    record: Option<String>,
    page: Option<i64>,
    verification: String,
}

impl Input for NewLine {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            lot: fields.get("lot_code", text(0, 60))?.or(String::new())?,
            item: fields.get("item_code", text(0, 60))?.or(String::new())?,
            description: fields.get("description", text(0, LONG))?.or(String::new())?,
            unit: fields.get("unit", text(0, 20))?.or(String::new())?,
            quantity: fields.get("quantity", money)?.optional(),
            price: fields.get("unit_price", money)?.optional(),
            amount: fields.get("amount", money)?.optional(),
            currency: fields.get("currency", currency)?.or(String::new())?,
            kind: fields.get("price_kind", one_of(&["submitted", "awarded"]))?.or("submitted".to_owned())?,
            record: fields.get("source_record_id", id)?.optional(),
            page: fields.get("source_page", whole(1, i64::from(i32::MAX)))?.optional(),
            verification: fields.get("verification", one_of(VERIFICATIONS))?.or("unverified".to_owned())?,
        })
    }
}

async fn add_lines(ctx: Ctx, _: Principal, sent: Vec<NewLine>, mut change: Change) -> Result<Written, Stop> {
    let offer_id = ctx.id("offer_id")?.to_owned();
    let offer = offer_row(&mut change, &offer_id).await?;
    if sent.len() > 500 {
        return Err(Stop::Forward("a long list of lines is Python's to take"));
    }
    let mut rows = Vec::with_capacity(sent.len());
    for line in sent {
        let row = crate::Line {
            currency: if line.currency.is_empty() { offer.currency.clone() } else { line.currency },
            lot_code: line.lot,
            item_code: line.item,
            description: line.description,
            unit: line.unit,
            quantity: line.quantity.map(|number| number.to_string()),
            unit_price: line.price.map(|number| number.to_string()),
            amount: line.amount.map(|number| number.to_string()),
            price_kind: line.kind,
            source_record_id: line.record.map(Id),
            source_page: line.page.and_then(|page| i32::try_from(page).ok()),
            verification: line.verification,
            id: Id(new_id()),
            offer_id: Id(offer_id.clone()),
        };
        sqlx::query(
            "INSERT INTO oe_solicitation_offer_line (id, created_at, updated_at, offer_id, lot_code, item_code, \
             description, unit, quantity, unit_price, amount, currency, price_kind, source_record_id, source_page, \
             verification) SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::numeric, $8::text::numeric, \
             $9::text::numeric, $10, $11, $12, $13, $14 FROM clock_timestamp() t",
        )
        .bind(&row.id.0)
        .bind(&offer_id)
        .bind(&row.lot_code)
        .bind(&row.item_code)
        .bind(&row.description)
        .bind(&row.unit)
        .bind(plain(line.quantity))
        .bind(plain(line.price))
        .bind(plain(line.amount))
        .bind(&row.currency)
        .bind(&row.price_kind)
        .bind(row.source_record_id.as_ref().map(|id| id.0.as_str()))
        .bind(row.source_page)
        .bind(&row.verification)
        .execute(change.db())
        .await?;
        rows.push(row);
    }
    let reply = Reply::json(&rows)?.created();
    Ok(done(change, reply))
}

// ── The award of a lot ─────────────────────────────────────────────────────

/// `logic.normalize_lot`.
fn lot(value: &Value) -> Option<String> {
    let code = value.as_str()?.split_whitespace().collect::<Vec<_>>().join(" ").to_uppercase();
    (code.chars().count() <= 60).then_some(code)
}

struct Awarding {
    lot: String,
    offer: Option<Option<String>>,
    name: Option<String>,
    amount: Option<Option<Num>>,
    currency: Option<String>,
    on: Option<Option<String>>,
    notes: Option<String>,
}

impl Input for Awarding {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // A `null` for a field that cannot be null is Python's to refuse.
        fn kept(sent: Option<Option<String>>) -> Result<Option<String>, Stop> {
            match sent {
                Some(None) => Err(MISSING),
                sent => Ok(sent.flatten()),
            }
        }
        Ok(Self {
            lot: fields.get("lot_code", lot)?.or(String::new())?,
            offer: fields.get("offer_id", id)?.sent(),
            name: kept(fields.get("awardee_name", text(0, 255))?.sent())?,
            amount: fields.get("amount", money)?.sent(),
            currency: kept(fields.get("currency", currency)?.sent())?,
            on: fields.get("awarded_on", date)?.sent(),
            notes: kept(fields.get("notes", text(0, LONG))?.sent())?,
        })
    }
}

#[derive(FromRow)]
struct Held {
    id: String,
    lot_code: String,
    offer_id: Option<String>,
    awardee_name: String,
    amount: Option<String>,
    currency: String,
    awarded_on: Option<String>,
    notes: String,
}

const HELD: &str = "SELECT id, lot_code, offer_id, awardee_name, amount::text AS amount, currency, \
     awarded_on::text AS awarded_on, notes FROM oe_solicitation_award WHERE solicitation_id = $1 FOR UPDATE";

const AWARD: &str = "SELECT lot_code, offer_id, awardee_name, amount::text AS amount, currency, \
     awarded_on::text AS awarded_on, notes, id, solicitation_id FROM oe_solicitation_award WHERE id = $1";

async fn set_award(ctx: Ctx, _: Principal, mut sent: Awarding, mut change: Change) -> Result<Written, Stop> {
    let solicitation_id = ctx.id("solicitation_id")?.to_owned();
    let solicitation: Solicitation = locked(&mut change, &solicitation_id).await?;
    outside_the_ledger(&mut change, &solicitation_id).await?;
    let existing: Vec<Held> =
        sqlx::query_as(HELD).bind(&solicitation_id).fetch_all(change.db()).await.map_err(failed)?;
    let normal = |code: &str| code.split_whitespace().collect::<Vec<_>>().join(" ").to_uppercase();
    let of_lot = existing.iter().filter(|held| normal(&held.lot_code) == sent.lot).count();
    if of_lot > 1
        || of_lot == 0 && existing.iter().any(|held| py_strip(&held.lot_code).is_empty() != sent.lot.is_empty())
    {
        return Err(MISSING);
    }
    let row = existing.into_iter().find(|held| normal(&held.lot_code) == sent.lot);
    let old_offer = row.as_ref().and_then(|row| row.offer_id.clone());
    let offer_id = sent.offer.clone().unwrap_or_else(|| old_offer.clone());
    let offer = match &offer_id {
        Some(offer_id) => {
            let offer = offer_row(&mut change, offer_id).await?;
            if offer.solicitation_id.0 != solicitation_id {
                return Err(MISSING);
            }
            Some(offer)
        }
        None => None,
    };
    let new_offer = offer.is_some() && offer_id != old_offer;
    if new_offer && old_offer.is_some() && sent.amount.is_none() {
        sent.amount = Some(None);
    }
    if row.is_none() || sent.offer.is_some() || sent.name.is_some() {
        let usual = row.as_ref().filter(|_| !new_offer).map_or("", |row| row.awardee_name.as_str());
        let name = sent.name.clone().unwrap_or_else(|| usual.to_owned());
        let name = py_strip(&name);
        match &offer {
            None if name.is_empty() => return Err(MISSING),
            // Names Python folds alike and these do not are Python's to accept.
            Some(offer)
                if !name.is_empty() && name.to_lowercase() != py_strip(&offer.proponent_name).to_lowercase() =>
            {
                return Err(MISSING);
            }
            _ => {}
        }
        sent.name = Some(match &offer {
            Some(offer) if name.is_empty() => offer.proponent_name.clone(),
            _ => name.to_owned(),
        });
    }
    let stated = sent.currency.clone().filter(|code| !code.is_empty());
    match &offer {
        Some(offer) if !offer.currency.is_empty() => {
            if stated.is_some_and(|code| code != offer.currency) {
                return Err(MISSING);
            }
            if new_offer {
                sent.currency = Some(offer.currency.clone());
            }
        }
        _ => {
            if row.is_none() && stated.is_none() {
                sent.currency = Some(solicitation.currency);
            }
        }
    }
    let award_id = if let Some(row) = row {
        let mut update = Update::new("oe_solicitation_award");
        if row.lot_code != sent.lot {
            update.put("lot_code", sent.lot, "");
        }
        if let Some(new) = &sent.offer
            && row.offer_id != *new
        {
            update.put("offer_id", new.clone(), "");
        }
        for (column, held, new) in [
            ("awardee_name", &row.awardee_name, &sent.name),
            ("currency", &row.currency, &sent.currency),
            ("notes", &row.notes, &sent.notes),
        ] {
            if let Some(new) = new
                && held != new
            {
                update.put(column, new.clone(), "");
            }
        }
        if let Some(new) = sent.amount
            && !same(row.amount.as_deref(), new)?
        {
            update.put("amount", plain(new), "::text::numeric");
        }
        if let Some(new) = &sent.on
            && row.awarded_on != *new
        {
            update.put("awarded_on", new.clone(), "::text::date");
        }
        update.run(&row.id, change.db()).await?;
        row.id
    } else {
        let award_id = new_id();
        sqlx::query(
            "INSERT INTO oe_solicitation_award (id, created_at, updated_at, solicitation_id, lot_code, offer_id, \
             awardee_name, amount, currency, awarded_on, notes) SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric, \
             $7, $8::text::date, $9 FROM clock_timestamp() t",
        )
        .bind(&award_id)
        .bind(&solicitation_id)
        .bind(&sent.lot)
        .bind(&offer_id)
        .bind(sent.name.unwrap_or_default())
        .bind(plain(sent.amount.flatten()))
        .bind(sent.currency.unwrap_or_default())
        .bind(sent.on.flatten())
        .bind(sent.notes.unwrap_or_default())
        .execute(change.db())
        .await?;
        award_id
    };
    let mut row: crate::Award = sqlx::query_as(AWARD).bind(&award_id).fetch_one(change.db()).await.map_err(failed)?;
    if let Some(amount) = sent.amount {
        row.amount = amount.map(|number| number.to_string());
    }
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

// ── The terms of a bid bond ────────────────────────────────────────────────

struct BondChange {
    program: Option<Option<String>>,
    issuer: Option<String>,
    obligee: Option<String>,
    covers: Option<bool>,
    outcome: Option<String>,
    notes: Option<String>,
    amounts: [(&'static str, Option<Option<Num>>); 4],
    days: [(&'static str, Option<Option<String>>); 4],
}

impl Input for BondChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.get("confirm_over_limit", flag)?.or(false)?;
        let mut amounts = [("bid_amount", None), ("face_amount", None), ("premium", None), ("reserved_amount", None)];
        for (column, sent) in &mut amounts {
            *sent = fields.get(column, money)?.sent();
        }
        let mut days = [
            ("bid_validity_until", None),
            ("expiry_date", None),
            ("last_owner_followup", None),
            ("next_followup_date", None),
        ];
        for (column, sent) in &mut days {
            *sent = fields.get(column, date)?.sent();
        }
        Ok(Self {
            program: fields.get("program_id", id)?.sent(),
            issuer: fields.get("issuer", text(0, 255))?.optional(),
            obligee: fields.get("obligee", text(0, 255))?.optional(),
            covers: fields.get("premium_covers_payment_performance", flag)?.optional(),
            outcome: fields
                .get("outcome", one_of(&["pending", "awarded_us", "lost", "no_award", "cancelled"]))?
                .optional(),
            notes: fields.get("notes", text(0, LONG))?.optional(),
            amounts,
            days,
        })
    }
}

/// The face the share of `bid` gives, and whether the face held is the one `held` gave.
const DERIVED: &str = "SELECT round($1::text::numeric * s.bond_required_pct * 0.01, $4)::text, \
     $3::text::numeric IS NOT DISTINCT FROM round($2::text::numeric * s.bond_required_pct * 0.01, $4) \
     FROM oe_solicitation s WHERE s.id = $5";

async fn update_bond(ctx: Ctx, _: Principal, sent: BondChange, mut change: Change) -> Result<Written, Stop> {
    let bond_id = ctx.id("bond_id")?.to_owned();
    let found: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_pursuit_bond WHERE id = $1 FOR UPDATE")
        .bind(&bond_id)
        .fetch_optional(change.db())
        .await?;
    found.ok_or(MISSING)?;
    let row: Bond = sqlx::query_as(BOND).bind(&bond_id).fetch_one(change.db()).await.map_err(failed)?;
    let released = row.release_status == "released_confirmed";
    let mut update = Update::new("oe_pursuit_bond");
    // What the answer spells as sent: a number only when it changed.
    let mut spelled: Map<String, Value> = Map::new();
    let mut terms = false;
    let mut moved = false;
    let mut program = row.program_id.as_ref().map(|id| id.0.clone());
    if let Some(new) = &sent.program
        && program != *new
    {
        program.clone_from(new);
        update.put("program_id", new.clone(), "");
        (terms, moved) = (true, true);
    }
    for (column, new) in sent.amounts {
        let Some(new) = new else { continue };
        let held = match column {
            "bid_amount" => &row.bid_amount,
            "face_amount" => &row.face_amount,
            "premium" => &row.premium,
            _ => &row.reserved_amount,
        };
        if same(held.as_deref(), new)? {
            continue;
        }
        update.put(column, plain(new), "::text::numeric");
        spelled.insert(column.to_owned(), new.map_or(Value::Null, |number| Value::String(number.to_string())));
        terms = true;
        moved |= column != "premium";
    }
    if spelled.contains_key("bid_amount") && sent.amounts[1].1.is_none() {
        let bid = plain(sent.amounts[0].1.flatten());
        let derived: (Option<String>, bool) = sqlx::query_as(DERIVED)
            .bind(bid)
            .bind(&row.bid_amount)
            .bind(&row.face_amount)
            .bind(places(&row.currency)?)
            .bind(&row.solicitation_id.0)
            .fetch_one(change.db())
            .await?;
        if let (Some(face), true) = derived {
            if !same(row.face_amount.as_deref(), Num::read(&face)?)? {
                update.put("face_amount", face.clone(), "::text::numeric");
            }
            spelled.insert("face_amount".to_owned(), Value::String(face));
        }
    }
    for (column, new) in &sent.days {
        let Some(new) = new else { continue };
        let held = match *column {
            "bid_validity_until" => &row.bid_validity_until,
            "expiry_date" => &row.expiry_date,
            "last_owner_followup" => &row.last_owner_followup,
            _ => &row.next_followup_date,
        };
        if held == new {
            continue;
        }
        if *column == "expiry_date" {
            return Err(MISSING);
        }
        terms |= *column == "bid_validity_until";
        update.put(column, new.clone(), "::text::date");
    }
    if let Some(new) = sent.covers
        && row.premium_covers_payment_performance != new
    {
        update.put("premium_covers_payment_performance", new, "");
        terms = true;
    }
    for (column, held, new) in [
        ("issuer", &row.issuer, &sent.issuer),
        ("obligee", &row.obligee, &sent.obligee),
        ("outcome", &row.outcome, &sent.outcome),
        ("notes", &row.notes, &sent.notes),
    ] {
        if let Some(new) = new
            && held != new
        {
            update.put(column, new.clone(), "");
        }
    }
    if released && terms {
        return Err(MISSING);
    }
    if moved && program.is_some() {
        return Err(Stop::Forward("the limits of a surety programme are Python's to check"));
    }
    if update.changes() {
        sqlx::query("UPDATE oe_pursuit_bond SET version = version + 1 WHERE id = $1")
            .bind(&bond_id)
            .execute(change.db())
            .await?;
    }
    update.run(&bond_id, change.db()).await?;
    let row: Bond = sqlx::query_as(BOND).bind(&bond_id).fetch_one(change.db()).await.map_err(failed)?;
    let mut answer = serde_json::to_value(&row).map_err(|_| Stop::Forward("a bond that cannot be written"))?;
    if let Some(fields) = answer.as_object_mut() {
        fields.extend(spelled);
    }
    let reply = Reply::json(&answer)?;
    Ok(done(change, reply))
}
