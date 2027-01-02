//! What hangs on one item and is written by hand: lead-time quotes, slot reservations and decision
//! papers. Submitting and withdrawing a paper run through the approval routes and stay in Python.

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop,
    Written,
    body::{day, flag, id, list, one_of, record, stripped, whole},
    json::dumps,
    new_id,
    num::Num,
    stored::{Record, failed},
    text::py_strip,
};
use serde_json::{Map, Value, json};

use crate::{
    Paper, Quote, Slot, catalogue_of,
    items::blocked,
    views, weighted,
    write::{conflict, editor, invalid, lists, missing, refuse},
};

/// A day as it was sent, once it is known to be one.
fn on_day(value: &Value) -> Option<String> {
    day(value).and_then(|_| value.as_str().map(str::to_owned))
}

/// A decimal written the way Python writes it back: no sign in front, no leading zero, no exponent.
fn plain(value: &Value) -> Option<String> {
    let text = match value {
        Value::String(text) => text.trim().to_owned(),
        Value::Number(number) if !number.is_f64() => number.to_string(),
        _ => return None,
    };
    let digits = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
    let bare = text.strip_prefix('-').unwrap_or(&text);
    let (whole, part) = bare.split_once('.').map_or((bare, None), |(whole, part)| (whole, Some(part)));
    let leading = whole.len() > 1 && whole.starts_with('0');
    let fits = digits(whole) && !leading && whole.len() <= 12 && part.is_none_or(|p| digits(p) && p.len() <= 6);
    fits.then_some(text)
}

/// `Decimal` with 18 digits, two of them behind the point, not below zero.
fn money(value: &Value) -> Option<String> {
    let text = plain(value)?;
    let places = text.split_once('.').map_or(0, |(_, part)| part.len());
    (!text.starts_with('-') && places <= 2).then_some(text)
}

fn currency(value: &Value) -> Option<String> {
    let text = value.as_str()?.trim();
    (text.len() == 3 && text.bytes().all(|b| b.is_ascii_uppercase())).then(|| text.to_owned())
}

fn keep(out: &mut Record, name: &str, value: Option<Value>) {
    if let Some(value) = value {
        out.insert(name.to_owned(), value);
    }
}

/// A field that may be left out, and that some schemas let be cleared.
fn taken<T: Into<Value>>(field: Option<Option<T>>, clearable: bool) -> Result<Option<Value>, Stop> {
    match field {
        Some(None) if !clearable => Err(Stop::Forward("a null the schema refuses")),
        field => Ok(field.map(|value| value.map_or(Value::Null, Into::into))),
    }
}

fn text<'a>(row: &'a Record, name: &str) -> Option<&'a str> {
    row.get(name).and_then(Value::as_str)
}

fn note(entity_type: &'static str, entity_id: &str, action: &'static str, metadata: Value) -> Activity {
    let metadata = if let Value::Object(metadata) = metadata { metadata } else { Map::new() };
    let module = Some("plant_register");
    Activity { entity_type, entity_id: entity_id.to_owned(), action, module, metadata }
}

const SILENT: &str = "the register publishes nothing for these changes";

/// The status of the item of the path, which is locked until the change is in.
async fn locked(ctx: &Ctx, change: &mut Change) -> Result<String, Stop> {
    let status: Option<String> =
        sqlx::query_scalar("SELECT status FROM oe_plant_item WHERE id = $1 AND project_id = $2 FOR UPDATE")
            .bind(ctx.id("item_id")?)
            .bind(ctx.project()?)
            .fetch_optional(change.db())
            .await?;
    match status {
        Some(status) => Ok(status),
        None => missing(ctx, "item_not_found"),
    }
}

/// A link that has to lead to a row.
async fn linked(ctx: &Ctx, change: &mut Change, sql: &'static str, target: &str, info: &str) -> Result<(), Stop> {
    let found: Option<i32> = sqlx::query_scalar(sql).bind(target).fetch_optional(change.db()).await?;
    match found {
        Some(_) => Ok(()),
        None => refuse(ctx, http::StatusCode::NOT_FOUND, "link_not_found", Some(info)),
    }
}

const VENDOR: &str = "SELECT 1 FROM oe_supplier_catalogs_vendor WHERE id = $1";
const ENTRY: &str = "SELECT 1 FROM oe_supplier_catalogs_catalog_entry WHERE id = $1";

// Quotes

struct NewQuote(Record);

impl Input for NewQuote {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&[
            "source",
            "vendor_id",
            "source_name",
            "enquiry_date",
            "response_date",
            "lead_weeks_min",
            "lead_weeks_max",
            "lead_basis",
            "valid_until",
            "document_ref",
            "catalogue_entry_id",
            "note",
            "set_basis",
        ])?;
        let mut out = Record::new();
        out.insert("source".to_owned(), body.get("source", stripped(1, 40))?.required()?.into());
        for name in ["lead_weeks_min", "lead_weeks_max"] {
            out.insert(name.to_owned(), body.get(name, whole(0, 520))?.required()?.into());
        }
        for (name, most) in [("source_name", 255), ("document_ref", 255), ("note", 4000)] {
            out.insert(name.to_owned(), body.get(name, stripped(0, most))?.or(String::new())?.into());
        }
        let bases = one_of(&["from_order", "from_approved_drawings", "from_down_payment"]);
        let basis = body.get("lead_basis", bases)?.or("from_order".to_owned())?;
        out.insert("lead_basis".to_owned(), basis.into());
        for name in ["enquiry_date", "response_date", "valid_until"] {
            keep(&mut out, name, body.get(name, on_day)?.optional().map(Value::from));
        }
        for name in ["vendor_id", "catalogue_entry_id"] {
            keep(&mut out, name, body.get(name, id)?.optional().map(Value::from));
        }
        out.insert("set_basis".to_owned(), body.get("set_basis", flag)?.or(false)?.into());
        Ok(Self(out))
    }
}

/// The quote that stands for the item from now on; the ones that stood are superseded by it.
async fn make_basis(ctx: &Ctx, change: &mut Change, quote: &str) -> Result<Event, Stop> {
    let item = ctx.id("item_id")?;
    sqlx::query(
        "UPDATE oe_plant_lead_time_quote SET is_basis = false, superseded_by = $1, updated_at = clock_timestamp() \
          WHERE plant_item_id = $2 AND is_basis AND id <> $1",
    )
    .bind(quote)
    .bind(item)
    .execute(change.db())
    .await?;
    sqlx::query(
        "UPDATE oe_plant_lead_time_quote SET is_basis = true, superseded_by = NULL, updated_at = clock_timestamp() \
          WHERE id = $1 AND (NOT is_basis OR superseded_by IS NOT NULL)",
    )
    .bind(quote)
    .execute(change.db())
    .await?;
    let data = json!({"project_id": ctx.project()?, "item_id": item, "basis_quote_id": quote});
    let object = format!("plant_item:{item}");
    Ok(Event { name: "plant.item.updated", source_module: "plant_register", object, data })
}

async fn quote_row(change: &mut Change, quote: &str) -> Result<Quote, Stop> {
    let sql = concat!("SELECT ", crate::quote_columns!(), " FROM oe_plant_lead_time_quote s WHERE s.id = $1");
    sqlx::query_as(sql).bind(quote).fetch_one(change.db()).await.map_err(failed)
}

async fn add_quote(ctx: Ctx, user: Principal, sent: NewQuote, mut change: Change) -> Result<Written, Stop> {
    let mut sent = sent.0;
    editor(&ctx, &user).await?;
    let status = locked(&ctx, &mut change).await?;
    if views::closed(&status) {
        return conflict(&ctx, "item_closed");
    }
    let source = text(&sent, "source").unwrap_or_default().to_owned();
    if !lists(catalogue_of(&ctx).await?.as_ref(), "lead_time_sources", &source) {
        return invalid(&ctx, "unknown_lead_time_source");
    }
    let least = sent.get("lead_weeks_min").and_then(Value::as_i64).unwrap_or(0);
    let most = sent.get("lead_weeks_max").and_then(Value::as_i64).unwrap_or(0);
    let mut errors = Vec::new();
    match text(&sent, "enquiry_date") {
        None => errors.push("lead_time_without_enquiry_date".to_owned()),
        Some(enquiry) => {
            // Days written as `YYYY-MM-DD` compare as texts.
            if enquiry > views::today_now().to_string().as_str() {
                errors.push("enquiry_date_in_future".to_owned());
            }
            if text(&sent, "response_date").is_some_and(|response| response < enquiry) {
                errors.push("response_before_enquiry".to_owned());
            }
            if most < least {
                errors.push("lead_weeks_range_invalid".to_owned());
            }
        }
    }
    if !errors.is_empty() {
        return blocked(&ctx, &errors);
    }
    let entry = text(&sent, "catalogue_entry_id").map(str::to_owned);
    if let Some(entry) = &entry {
        linked(&ctx, &mut change, ENTRY, entry, "catalogue_entry_id").await?;
    }
    if let Some(vendor) = text(&sent, "vendor_id").map(str::to_owned) {
        linked(&ctx, &mut change, VENDOR, &vendor, "vendor_id").await?;
    }
    if source == "supplier_catalogue" {
        let Some(entry) = &entry else { return invalid(&ctx, "catalogue_entry_required") };
        let sql = "SELECT lead_time_days::int8 FROM oe_supplier_catalogs_catalog_entry WHERE id = $1";
        let days: Option<i64> =
            sqlx::query_scalar::<_, Option<i64>>(sql).bind(entry).fetch_optional(change.db()).await?.flatten();
        let Some(days) = days else {
            let info = Some("catalogue_entry_id");
            return refuse(&ctx, http::StatusCode::NOT_FOUND, "link_not_found", info);
        };
        let weeks = (days + 6).div_euclid(7);
        if weeks < least || weeks > most {
            let told = format!("{days} days");
            return refuse(&ctx, http::StatusCode::UNPROCESSABLE_ENTITY, "catalogue_lead_mismatch", Some(&told));
        }
    }
    let quote = new_id();
    let item = ctx.id("item_id")?.to_owned();
    let stands: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_plant_lead_time_quote WHERE plant_item_id = $1 AND is_basis)",
    )
    .bind(&item)
    .fetch_one(change.db())
    .await?;
    let basis = sent.remove("set_basis") == Some(Value::Bool(true)) || !stands;
    for (name, value) in [("id", quote.as_str()), ("plant_item_id", &item), ("project_id", ctx.project()?)] {
        sent.insert(name.to_owned(), value.into());
    }
    sent.insert("created_by".to_owned(), user.id.clone().into());
    sqlx::query(
        "INSERT INTO oe_plant_lead_time_quote (id, created_at, updated_at, project_id, plant_item_id, source, \
           vendor_id, source_name, enquiry_date, response_date, lead_weeks_min, lead_weeks_max, lead_basis, \
           valid_until, document_ref, catalogue_entry_id, is_basis, note, created_by) \
         SELECT id, clock_timestamp(), clock_timestamp(), project_id, plant_item_id, source, vendor_id, \
           source_name, enquiry_date, response_date, lead_weeks_min, lead_weeks_max, lead_basis, valid_until, \
           document_ref, catalogue_entry_id, false, note, created_by \
           FROM json_populate_record(NULL::oe_plant_lead_time_quote, $1::text::json)",
    )
    .bind(dumps(&Value::Object(sent)))
    .execute(change.db())
    .await?;
    let events = if basis {
        Events::Send(vec![make_basis(&ctx, &mut change, &quote).await?])
    } else {
        Events::Silent("a quote that is not the basis changes nothing about the item")
    };
    let reply = Reply::json(&quote_row(&mut change, &quote).await?)?.created();
    let row = note("plant_lead_time_quote", &quote, "created", json!({"item": item}));
    Ok(change.done(reply, History::Rows(vec![row]), events))
}

async fn set_basis(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    editor(&ctx, &user).await?;
    let status = locked(&ctx, &mut change).await?;
    if views::closed(&status) {
        return conflict(&ctx, "item_closed");
    }
    let item = ctx.id("item_id")?.to_owned();
    let quote: Option<String> = sqlx::query_scalar(
        "SELECT id FROM oe_plant_lead_time_quote WHERE id = $1 AND project_id = $2 AND plant_item_id = $3",
    )
    .bind(ctx.id("quote_id")?)
    .bind(ctx.project()?)
    .bind(&item)
    .fetch_optional(change.db())
    .await?;
    let Some(quote) = quote else { return missing(&ctx, "quote_not_found") };
    let event = make_basis(&ctx, &mut change, &quote).await?;
    let reply = Reply::json(&quote_row(&mut change, &quote).await?)?;
    let row = note("plant_lead_time_quote", &quote, "basis_set", json!({"item": item}));
    Ok(change.done(reply, History::Rows(vec![row]), Events::Send(vec![event])))
}

// Slot reservations

const SLOT_TEXTS: [(&str, usize); 3] = [("vendor_name", 255), ("terms", 10_000), ("document_ref", 255)];
const SLOT_COLUMNS: &str = "vendor_id, vendor_name, slot_from, slot_to, reservation_fee, currency, fee_refundable, \
     fee_credited_to_order, convert_by_date, terms, commitment_item_id, document_ref";

struct SlotBody(Record);

impl Input for SlotBody {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        let names: Vec<&str> = SLOT_COLUMNS.split(", ").collect();
        body.only_known(&names)?;
        let mut out = Record::new();
        for (name, most) in SLOT_TEXTS {
            keep(&mut out, name, taken(body.get(name, stripped(0, most))?.sent(), false)?);
        }
        for name in ["vendor_id", "commitment_item_id"] {
            keep(&mut out, name, taken(body.get(name, id)?.sent(), true)?);
        }
        for name in ["slot_from", "slot_to", "convert_by_date"] {
            keep(&mut out, name, taken(body.get(name, on_day)?.sent(), true)?);
        }
        keep(&mut out, "reservation_fee", taken(body.get("reservation_fee", money)?.sent(), true)?);
        keep(&mut out, "currency", taken(body.get("currency", currency)?.sent(), false)?);
        let refundable = one_of(&["none", "partial", "full"]);
        keep(&mut out, "fee_refundable", taken(body.get("fee_refundable", refundable)?.sent(), false)?);
        let credited = body.get("fee_credited_to_order", flag)?.sent();
        keep(&mut out, "fee_credited_to_order", taken(credited, false)?);
        Ok(Self(out))
    }
}

/// Rule 13 of a slot that is or becomes held. Nothing releases commitments, so a fee cannot be bound.
fn held_blockers(
    fee: Option<&str>,
    currency: &str,
    refundable: &str,
    convert: bool,
    committed: bool,
) -> Result<Vec<String>, Stop> {
    let mut out = Vec::new();
    if fee.is_none() || refundable.is_empty() || !convert {
        out.push("slot_terms_incomplete".to_owned());
    }
    let Some(fee) = fee else { return Ok(out) };
    if !Num::read(fee)?.is_some_and(Num::is_positive) {
        return Ok(out);
    }
    if currency.is_empty() {
        out.push("slot_terms_incomplete:currency".to_owned());
    }
    let why = if committed { "commitment_release_unavailable" } else { "slot_fee_needs_commitment" };
    out.push(why.to_owned());
    Ok(out)
}

pub(crate) fn hold_blockers(slot: &Slot) -> Result<Vec<String>, Stop> {
    held_blockers(
        slot.reservation_fee.as_deref(),
        &slot.currency,
        &slot.fee_refundable,
        slot.convert_by_date.is_some(),
        slot.commitment_item_id.is_some(),
    )
}

/// What a slot has to satisfy after a change, and what its links have to lead to.
async fn check_slot(ctx: &Ctx, change: &mut Change, row: &Record, sent: &Record) -> Result<(), Stop> {
    if text(row, "reservation_fee").is_some() && text(row, "currency").unwrap_or_default().is_empty() {
        return invalid(ctx, "fee_needs_currency");
    }
    if let (Some(from), Some(to)) = (text(row, "slot_from"), text(row, "slot_to"))
        && to < from
    {
        return invalid(ctx, "slot_range_invalid");
    }
    if let Some(vendor) = text(sent, "vendor_id") {
        linked(ctx, change, VENDOR, vendor, "vendor_id").await?;
    }
    if text(sent, "commitment_item_id").is_some() {
        return invalid(ctx, "commitment_release_unavailable");
    }
    Ok(())
}

async fn slot_row(change: &mut Change, slot: &str) -> Result<Slot, Stop> {
    let sql = concat!("SELECT ", crate::slot_columns!(), " FROM oe_plant_slot_reservation s WHERE s.id = $1");
    sqlx::query_as(sql).bind(slot).fetch_one(change.db()).await.map_err(failed)
}

/// A fee that was just written reads as it was sent.
fn told(mut slot: Slot, sent: &Record) -> Slot {
    if let Some(fee) = text(sent, "reservation_fee") {
        slot.reservation_fee = Some(fee.to_owned());
    }
    slot
}

async fn create_slot(ctx: Ctx, user: Principal, sent: SlotBody, mut change: Change) -> Result<Written, Stop> {
    let sent = sent.0;
    editor(&ctx, &user).await?;
    let status = locked(&ctx, &mut change).await?;
    if views::is_ordered(&status) || status == "cancelled" {
        return conflict(&ctx, "item_already_ordered");
    }
    let item = ctx.id("item_id")?.to_owned();
    let live: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_plant_slot_reservation \
          WHERE plant_item_id = $1 AND status IN ('requested', 'held'))",
    )
    .bind(&item)
    .fetch_one(change.db())
    .await?;
    if live {
        return conflict(&ctx, "slot_exists");
    }
    let mut row = json!({
        "vendor_name": "", "currency": "", "fee_refundable": "", "fee_credited_to_order": false, "terms": "",
        "document_ref": "", "status": "requested",
    });
    let Value::Object(row) = &mut row else { return Err(Stop::Forward("a row that is not a record")) };
    row.extend(sent.clone());
    check_slot(&ctx, &mut change, row, &sent).await?;
    let slot = new_id();
    for (name, value) in [("id", slot.as_str()), ("plant_item_id", &item), ("project_id", ctx.project()?)] {
        row.insert(name.to_owned(), value.into());
    }
    row.insert("created_by".to_owned(), user.id.clone().into());
    sqlx::query(sqlx::AssertSqlSafe(format!(
        "INSERT INTO oe_plant_slot_reservation (id, created_at, updated_at, project_id, plant_item_id, status, \
           created_by, {SLOT_COLUMNS}) \
         SELECT id, clock_timestamp(), clock_timestamp(), project_id, plant_item_id, status, created_by, \
           {SLOT_COLUMNS} FROM json_populate_record(NULL::oe_plant_slot_reservation, $1::text::json)"
    )))
    .bind(dumps(&Value::Object(row.clone())))
    .execute(change.db())
    .await?;
    let reply = Reply::json(&told(slot_row(&mut change, &slot).await?, &sent))?.created();
    let history = History::Rows(vec![note("plant_slot_reservation", &slot, "created", json!({"item": item}))]);
    Ok(change.done(reply, history, Events::Silent(SILENT)))
}

/// The slot of the path, locked, when it hangs on the item of the path.
async fn locked_slot(ctx: &Ctx, change: &mut Change) -> Result<Slot, Stop> {
    let sql = concat!(
        "SELECT ",
        crate::slot_columns!(),
        " FROM oe_plant_slot_reservation s WHERE s.id = $1 AND s.project_id = $2 AND s.plant_item_id = $3 \
          FOR UPDATE"
    );
    let slot: Option<Slot> = sqlx::query_as(sql)
        .bind(ctx.id("slot_id")?)
        .bind(ctx.project()?)
        .bind(ctx.id("item_id")?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    match slot {
        Some(slot) => Ok(slot),
        None => missing(ctx, "slot_not_found"),
    }
}

async fn update_slot(ctx: Ctx, user: Principal, sent: SlotBody, mut change: Change) -> Result<Written, Stop> {
    let sent = sent.0;
    editor(&ctx, &user).await?;
    let stored = locked_slot(&ctx, &mut change).await?;
    if stored.status != "requested" && stored.status != "held" {
        return conflict(&ctx, "slot_closed");
    }
    let Value::Object(mut row) = serde_json::to_value(&stored).map_err(|_| Stop::Forward("a row that is not JSON"))?
    else {
        return Err(Stop::Forward("a row that is not a record"));
    };
    row.extend(sent.clone());
    check_slot(&ctx, &mut change, &row, &sent).await?;
    if stored.status == "held" {
        let rules = held_blockers(
            text(&row, "reservation_fee"),
            text(&row, "currency").unwrap_or_default(),
            text(&row, "fee_refundable").unwrap_or_default(),
            text(&row, "convert_by_date").is_some(),
            text(&row, "commitment_item_id").is_some(),
        )?;
        if !rules.is_empty() {
            return blocked(&ctx, &rules);
        }
    }
    let slot = stored.id.0.clone();
    if !sent.is_empty() {
        sqlx::query(sqlx::AssertSqlSafe(format!(
            "UPDATE oe_plant_slot_reservation t SET ({SLOT_COLUMNS}) = \
             (SELECT {SLOT_COLUMNS} FROM json_populate_record(t, $1::text::json)), updated_at = clock_timestamp() \
             WHERE t.id = $2"
        )))
        .bind(dumps(&Value::Object(sent.clone())))
        .bind(&slot)
        .execute(change.db())
        .await?;
    }
    let mut fields: Vec<&str> = sent.keys().map(String::as_str).collect();
    fields.sort_unstable();
    let history = History::Rows(vec![note("plant_slot_reservation", &slot, "updated", json!({"fields": fields}))]);
    let reply = Reply::json(&told(slot_row(&mut change, &slot).await?, &sent))?;
    Ok(change.done(reply, history, Events::Silent(SILENT)))
}

struct Target(String);

impl Input for Target {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["target"])?;
        Ok(Self(body.get("target", stripped(1, 30))?.required()?))
    }
}

async fn transition_slot(ctx: Ctx, user: Principal, sent: Target, mut change: Change) -> Result<Written, Stop> {
    editor(&ctx, &user).await?;
    let target = sent.0;
    if target == "expired" {
        return conflict(&ctx, "state_read_from_source");
    }
    let stored = locked_slot(&ctx, &mut change).await?;
    let edge = matches!(
        (stored.status.as_str(), target.as_str()),
        ("requested", "held" | "released") | ("held", "converted_to_order" | "released")
    );
    if !edge {
        return conflict(&ctx, "invalid_transition");
    }
    if target == "held" {
        let rules = hold_blockers(&stored)?;
        if !rules.is_empty() {
            return blocked(&ctx, &rules);
        }
    }
    let slot = stored.id.0;
    sqlx::query("UPDATE oe_plant_slot_reservation SET status = $1, updated_at = clock_timestamp() WHERE id = $2")
        .bind(&target)
        .bind(&slot)
        .execute(change.db())
        .await?;
    let metadata = json!({"transition_description": "", "project_id": ctx.project()?});
    let history = History::Moved {
        row: Activity { module: None, ..note("plant_slot_reservation", &slot, "status_changed", metadata) },
        from: stored.status,
        to: target,
    };
    let reply = Reply::json(&slot_row(&mut change, &slot).await?)?;
    Ok(change.done(reply, history, Events::Silent("the register publishes none for this step")))
}

// Decision papers

/// One option, with only what was sent and in the order of the schema.
fn option(value: &Value) -> Option<Value> {
    let row = Fields::of(value)?;
    let names = ["code", "title", "vendor_id", "quote_id", "lead_weeks", "cost", "currency", "risk_ref", "scores"];
    row.only_known(&names).ok()?;
    let mut out = Record::new();
    out.insert("code".to_owned(), row.get("code", stripped(1, 64)).ok()?.required().ok()?.into());
    let sent = |value: Option<Option<Value>>| value.map(|value| value.unwrap_or(Value::Null));
    let texts = |name: &str| -> Option<Option<Value>> {
        let field = row.get(name, stripped(0, 255)).ok()?.sent();
        // `title` is a text that may be left out, but not a null.
        match (name, field) {
            ("title", Some(None)) => None,
            (_, field) => Some(sent(field.map(|value| value.map(Value::from)))),
        }
    };
    let title = texts("title")?;
    keep(&mut out, "title", title);
    for name in ["vendor_id", "quote_id"] {
        keep(&mut out, name, sent(row.get(name, id).ok()?.sent().map(|value| value.map(Value::from))));
    }
    keep(&mut out, "lead_weeks", sent(row.get("lead_weeks", whole(0, 520)).ok()?.sent().map(|v| v.map(Value::from))));
    keep(&mut out, "cost", sent(row.get("cost", money).ok()?.sent().map(|v| v.map(Value::from))));
    keep(&mut out, "currency", sent(row.get("currency", currency).ok()?.sent().map(|v| v.map(Value::from))));
    keep(&mut out, "risk_ref", texts("risk_ref")?);
    let scores = |value: &Value| -> Option<Record> {
        let told = record(value)?;
        told.iter().map(|(code, score)| Some((code.clone(), Value::from(plain(score)?)))).collect::<Option<Record>>()
    };
    if let Some(told) = row.get("scores", scores).ok()?.sent() {
        out.insert("scores".to_owned(), Value::Object(told?));
    }
    Some(Value::Object(out))
}

fn criterion(value: &Value) -> Option<Value> {
    let row = Fields::of(value)?;
    row.only_known(&["code", "title", "weight"]).ok()?;
    let mut out = Record::new();
    out.insert("code".to_owned(), row.get("code", stripped(1, 64)).ok()?.required().ok()?.into());
    if let Some(title) = row.get("title", stripped(0, 255)).ok()?.sent() {
        keep(&mut out, "title", Some(title?.into()));
    }
    if let Some(weight) = row.get("weight", plain).ok()?.sent() {
        out.insert("weight".to_owned(), weight?.into());
    }
    Some(Value::Object(out))
}

const PAPER_COLUMNS: &str = "question, options, criteria, recommendation, rationale";

struct PaperBody(Record);

impl Input for PaperBody {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        let names: Vec<&str> = PAPER_COLUMNS.split(", ").collect();
        body.only_known(&names)?;
        let mut out = Record::new();
        for (name, most) in [("question", 4000), ("recommendation", 64), ("rationale", 10_000)] {
            keep(&mut out, name, taken(body.get(name, stripped(0, most))?.sent(), false)?);
        }
        let options = body.get("options", list(0, 20, option))?.sent();
        keep(&mut out, "options", taken(options, false)?);
        let criteria = body.get("criteria", list(0, 30, criterion))?.sent();
        keep(&mut out, "criteria", taken(criteria, false)?);
        Ok(Self(out))
    }
}

fn records(row: &Record, name: &str) -> Vec<Record> {
    let list = row.get(name).and_then(Value::as_array);
    list.into_iter().flatten().filter_map(|value| value.as_object().cloned()).collect()
}

/// `_check_paper_body` and `_check_paper_links`.
async fn check_paper(ctx: &Ctx, change: &mut Change, row: &Record) -> Result<(), Stop> {
    let options = records(row, "options");
    let codes: Vec<&str> = options.iter().map(|option| text(option, "code").unwrap_or_default()).collect();
    let mut unique = codes.clone();
    unique.sort_unstable();
    unique.dedup();
    if codes.iter().any(|code| code.is_empty()) || unique.len() != codes.len() {
        return invalid(ctx, "paper_option_codes_invalid");
    }
    let recommendation = text(row, "recommendation").unwrap_or_default();
    if !recommendation.is_empty() && !codes.contains(&recommendation) {
        return invalid(ctx, "paper_recommendation_unknown");
    }
    weighted(&options, &records(row, "criteria"))?;
    let bare = |option: &Record| {
        option.get("cost").is_some_and(|cost| !cost.is_null())
            && py_strip(text(option, "currency").unwrap_or_default()).is_empty()
    };
    if options.iter().any(bare) {
        return invalid(ctx, "cost_needs_currency");
    }
    let quotes: Vec<String> = sqlx::query_scalar("SELECT id FROM oe_plant_lead_time_quote WHERE plant_item_id = $1")
        .bind(ctx.id("item_id")?)
        .fetch_all(change.db())
        .await?;
    for option in &options {
        if let Some(quote) = text(option, "quote_id")
            && !quotes.iter().any(|known| known == quote)
        {
            return refuse(ctx, http::StatusCode::NOT_FOUND, "link_not_found", Some("options.quote_id"));
        }
        if let Some(vendor) = text(option, "vendor_id") {
            linked(ctx, change, VENDOR, vendor, "options.vendor_id").await?;
        }
    }
    Ok(())
}

async fn paper_row(change: &mut Change, paper: &str) -> Result<Paper, Stop> {
    let sql = concat!("SELECT ", crate::paper_columns!(), " FROM oe_plant_decision_paper s WHERE s.id = $1");
    let mut row: Paper = sqlx::query_as(sql).bind(paper).fetch_one(change.db()).await.map_err(failed)?;
    row.scores = weighted(&row.options.0, &row.criteria.0)?;
    Ok(row)
}

async fn create_paper(ctx: Ctx, user: Principal, sent: PaperBody, mut change: Change) -> Result<Written, Stop> {
    editor(&ctx, &user).await?;
    let status = locked(&ctx, &mut change).await?;
    if views::closed(&status) {
        return conflict(&ctx, "item_closed");
    }
    let item = ctx.id("item_id")?.to_owned();
    let papers: Vec<(String, String)> = sqlx::query_as(
        "SELECT id, status FROM oe_plant_decision_paper WHERE plant_item_id = $1 AND project_id = $2 \
          ORDER BY created_at",
    )
    .bind(&item)
    .bind(ctx.project()?)
    .fetch_all(change.db())
    .await?;
    if papers.iter().any(|(_, status)| status == "draft" || status == "submitted") {
        return conflict(&ctx, "paper_open");
    }
    let mut row = json!({"question": "", "options": [], "criteria": [], "recommendation": "", "rationale": ""});
    let Value::Object(row) = &mut row else { return Err(Stop::Forward("a row that is not a record")) };
    row.extend(sent.0);
    check_paper(&ctx, &mut change, row).await?;
    let paper = new_id();
    for (name, value) in [("id", paper.as_str()), ("plant_item_id", &item), ("project_id", ctx.project()?)] {
        row.insert(name.to_owned(), value.into());
    }
    row.insert("created_by".to_owned(), user.id.clone().into());
    row.insert("supersedes_id".to_owned(), json!(papers.last().map(|(id, _)| id)));
    sqlx::query(
        "INSERT INTO oe_plant_decision_paper (id, created_at, updated_at, project_id, plant_item_id, question, \
           options, criteria, recommendation, rationale, status, supersedes_id, created_by) \
         SELECT id, clock_timestamp(), clock_timestamp(), project_id, plant_item_id, question, options, criteria, \
           recommendation, rationale, 'draft', supersedes_id, created_by \
           FROM json_populate_record(NULL::oe_plant_decision_paper, $1::text::json)",
    )
    .bind(dumps(&Value::Object(row.clone())))
    .execute(change.db())
    .await?;
    let reply = Reply::json(&paper_row(&mut change, &paper).await?)?
        .ordered_as(&row.get("options"))?
        .ordered_as(&row.get("criteria"))?
        .created();
    let history = History::Rows(vec![note("plant_decision_paper", &paper, "created", json!({"item": item}))]);
    Ok(change.done(reply, history, Events::Silent(SILENT)))
}

async fn update_paper(ctx: Ctx, user: Principal, sent: PaperBody, mut change: Change) -> Result<Written, Stop> {
    let sent = sent.0;
    editor(&ctx, &user).await?;
    let sql = concat!(
        "SELECT ",
        crate::paper_columns!(),
        " FROM oe_plant_decision_paper s WHERE s.id = $1 AND s.project_id = $2 AND s.plant_item_id = $3 FOR UPDATE"
    );
    let stored: Option<Paper> = sqlx::query_as(sql)
        .bind(ctx.id("paper_id")?)
        .bind(ctx.project()?)
        .bind(ctx.id("item_id")?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let Some(stored) = stored else { return missing(&ctx, "paper_not_found") };
    if stored.status != "draft" {
        return conflict(&ctx, "paper_not_draft");
    }
    let Value::Object(mut row) = serde_json::to_value(&stored).map_err(|_| Stop::Forward("a row that is not JSON"))?
    else {
        return Err(Stop::Forward("a row that is not a record"));
    };
    row.extend(sent.clone());
    check_paper(&ctx, &mut change, &row).await?;
    let paper = stored.id.0;
    if !sent.is_empty() {
        sqlx::query(sqlx::AssertSqlSafe(format!(
            "UPDATE oe_plant_decision_paper t SET ({PAPER_COLUMNS}) = \
             (SELECT {PAPER_COLUMNS} FROM json_populate_record(t, $1::text::json)), updated_at = clock_timestamp() \
             WHERE t.id = $2"
        )))
        .bind(dumps(&Value::Object(sent.clone())))
        .bind(&paper)
        .execute(change.db())
        .await?;
    }
    let mut fields: Vec<&str> = sent.keys().map(String::as_str).collect();
    fields.sort_unstable();
    let history = History::Rows(vec![note("plant_decision_paper", &paper, "updated", json!({"fields": fields}))]);
    let reply = Reply::json(&paper_row(&mut change, &paper).await?)?
        .ordered_as(&sent.get("options"))?
        .ordered_as(&sent.get("criteria"))?;
    Ok(change.done(reply, history, Events::Silent(SILENT)))
}

macro_rules! at {
    ($path:literal) => {
        concat!("/api/v1/plant-register/projects/{project_id}/items/{item_id}/", $path)
    };
}

pub fn declare(module: Module) -> Module {
    let edit = Access::Project { permission: Some("plant.edit"), rule: Rule::Shared };
    module
        .write_body("add_quote", Method::POST, at!("quotes"), edit, State::On, add_quote)
        .write("set_basis", Method::POST, at!("quotes/{quote_id}/basis"), edit, State::On, set_basis)
        .write_body("create_slot", Method::POST, at!("slot"), edit, State::On, create_slot)
        .write_body("update_slot", Method::PATCH, at!("slot/{slot_id}"), edit, State::On, update_slot)
        .write_body("transition_slot", Method::POST, at!("slot/{slot_id}/transition"), edit, State::On, transition_slot)
        .write_body("create_paper", Method::POST, at!("decision-paper"), edit, State::On, create_paper)
        .write_body("update_paper", Method::PATCH, at!("decision-paper/{paper_id}"), edit, State::On, update_paper)
}
