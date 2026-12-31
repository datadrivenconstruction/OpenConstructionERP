//! New records and changes of state that the subscribers hear about. Python sends these events
//! detached; only those with no subscriber that reads rows are here. Every refusal is Python's.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update,
    Written,
    body::{amount, flag, id, list, record, stripped, text, whole},
    json, new_id,
    num::{Num, Plain},
    stored::{Stored, failed},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::{FromRow, postgres::PgRow};

use crate::{
    _DAYWORK_ONE, _DISRUPTION_ONE, _EXTENSION_ONE, ACCOUNT, CHECKED, Daywork, Disruption, Extension, FinalAccount,
    MEASUREMENT, Measurement, NOTICE, Notice,
    write::{MISSING, choice, finite, locked},
};

const NOTICE_STATUSES: [&str; 4] = ["issued", "acknowledged", "responded", "closed"];
const RECIPIENTS: [&str; 5] = ["owner", "contractor", "architect", "engineer", "consultant"];
const SOURCE_TYPES: [&str; 5] = ["daily_diary", "daily_diary_entry", "field_report", "rfi", "site_instruction"];
const SHEET_STATUSES: [&str; 4] = ["draft", "signed", "disputed", "billed"];
const DISRUPTION_STATUSES: [&str; 5] = ["draft", "submitted", "under_review", "agreed", "rejected"];
const EXTENSION_STATUSES: [&str; 5] = ["draft", "submitted", "under_review", "granted", "rejected"];
const CAUSES: [&str; 4] = ["employer_caused", "neutral", "contractor_caused", "concurrent"];

const NOTICE_MOVES: &[(&str, &[&str])] =
    &[("issued", &["acknowledged", "closed"]), ("acknowledged", &["responded", "closed"]), ("responded", &["closed"])];
const DAYWORK_MOVES: &[(&str, &[&str])] =
    &[("draft", &["signed", "disputed"]), ("signed", &["billed", "disputed"]), ("disputed", &["draft", "signed"])];
const DISRUPTION_MOVES: &[(&str, &[&str])] = &[
    ("draft", &["submitted"]),
    ("submitted", &["under_review", "agreed", "rejected"]),
    ("under_review", &["agreed", "rejected"]),
    ("rejected", &["draft"]),
];
const EXTENSION_MOVES: &[(&str, &[&str])] = &[
    ("draft", &["submitted"]),
    ("submitted", &["under_review", "granted", "rejected"]),
    ("under_review", &["granted", "rejected"]),
    ("rejected", &["draft"]),
];
const ACCOUNT_MOVES: &[(&str, &[&str])] =
    &[("draft", &["agreed", "disputed"]), ("agreed", &["closed", "disputed"]), ("disputed", &["draft", "agreed"])];

const NOTICE_HELD: &str = "SELECT project_id, status::text FROM oe_variations_notice WHERE id = $1 FOR UPDATE";
const SHEET_HELD: &str = "SELECT project_id, status::text FROM oe_variations_daywork_sheet WHERE id = $1 FOR UPDATE";
const CLAIM_HELD: &str = "SELECT project_id, status::text FROM oe_variations_disruption_claim WHERE id = $1 FOR UPDATE";
const EOT_HELD: &str = "SELECT project_id, status::text FROM oe_variations_eot_claim WHERE id = $1 FOR UPDATE";
const ACCOUNT_HELD: &str = "SELECT project_id, status::text FROM oe_variations_final_account WHERE id = $1 FOR UPDATE";
const MEASUREMENT_HELD: &str =
    "SELECT project_id, NULL::text FROM oe_variations_site_measurement WHERE id = $1 FOR UPDATE";

pub(crate) fn routes(module: Module) -> Module {
    let new = Access::ProjectInBody { permission: Some("variations.create"), rule: Rule::Shared };
    let by = |permission| Access::NoProject { permission: Some(permission), reason: CHECKED };
    let update = by("variations.update");
    let decide = by("variations.decide_claim");
    module
        .write_body("create_notice", Method::POST, "/api/v1/variations/notices/", new, State::On, create_notice)
        .write(
            "acknowledge_notice",
            Method::POST,
            "/api/v1/variations/notices/{notice_id}/acknowledge",
            update,
            State::On,
            acknowledge_notice,
        )
        .write_body(
            "respond_notice",
            Method::POST,
            "/api/v1/variations/notices/{notice_id}/respond",
            update,
            State::On,
            respond_notice,
        )
        .write(
            "close_notice",
            Method::POST,
            "/api/v1/variations/notices/{notice_id}/close",
            update,
            State::On,
            close_notice,
        )
        .write_body(
            "create_site_measurement",
            Method::POST,
            "/api/v1/variations/site-measurements/",
            new,
            State::On,
            create_site_measurement,
        )
        .write(
            "agree_site_measurement",
            Method::POST,
            "/api/v1/variations/site-measurements/{sm_id}/agree",
            update,
            State::On,
            agree_site_measurement,
        )
        .write_body(
            "create_daywork_sheet",
            Method::POST,
            "/api/v1/variations/daywork-sheets/",
            new,
            State::On,
            create_daywork_sheet,
        )
        .write(
            "sign_daywork_sheet",
            Method::POST,
            "/api/v1/variations/daywork-sheets/{sheet_id}/sign",
            by("variations.sign_daywork"),
            State::On,
            sign_daywork_sheet,
        )
        .write(
            "dispute_daywork_sheet",
            Method::POST,
            "/api/v1/variations/daywork-sheets/{sheet_id}/dispute",
            update,
            State::On,
            dispute_daywork_sheet,
        )
        .write(
            "bill_daywork_sheet",
            Method::POST,
            "/api/v1/variations/daywork-sheets/{sheet_id}/bill",
            update,
            State::On,
            bill_daywork_sheet,
        )
        .write_body(
            "create_disruption_claim",
            Method::POST,
            "/api/v1/variations/disruption-claims/",
            new,
            State::On,
            create_disruption_claim,
        )
        .write(
            "submit_disruption_claim",
            Method::POST,
            "/api/v1/variations/disruption-claims/{claim_id}/submit",
            by("variations.submit_request"),
            State::On,
            submit_disruption_claim,
        )
        .write(
            "review_disruption_claim",
            Method::POST,
            "/api/v1/variations/disruption-claims/{claim_id}/review",
            decide,
            State::On,
            review_disruption_claim,
        )
        .write_body(
            "decide_disruption_claim",
            Method::POST,
            "/api/v1/variations/disruption-claims/{claim_id}/decide",
            decide,
            State::On,
            decide_disruption_claim,
        )
        .write_body(
            "create_eot_claim",
            Method::POST,
            "/api/v1/variations/eot-claims/",
            new,
            State::On,
            create_eot_claim,
        )
        .write(
            "submit_eot_claim",
            Method::POST,
            "/api/v1/variations/eot-claims/{claim_id}/submit",
            by("variations.submit_request"),
            State::On,
            submit_eot_claim,
        )
        .write(
            "review_eot_claim",
            Method::POST,
            "/api/v1/variations/eot-claims/{claim_id}/review",
            decide,
            State::On,
            review_eot_claim,
        )
        .write_body(
            "grant_eot_claim",
            Method::POST,
            "/api/v1/variations/eot-claims/{claim_id}/grant",
            decide,
            State::On,
            grant_eot_claim,
        )
        .write_body(
            "reject_eot_claim",
            Method::POST,
            "/api/v1/variations/eot-claims/{claim_id}/reject",
            decide,
            State::On,
            reject_eot_claim,
        )
        .write_body(
            "record_eot_tia",
            Method::POST,
            "/api/v1/variations/eot-claims/{claim_id}/tia",
            update,
            State::On,
            record_eot_tia,
        )
        .write(
            "close_final_account",
            Method::POST,
            "/api/v1/variations/final-accounts/{fa_id}/close",
            by("variations.close_final_account"),
            State::On,
            close_final_account,
        )
}

fn told(change: Change, reply: Reply, name: &'static str, object: String, data: Value) -> Written {
    let event = Event { name, source_module: "variations", object, data };
    change.done(reply, History::Silent("Python logs no activity for these"), Events::Send(vec![event]))
}

async fn row<T>(change: &mut Change, sql: &'static str, id: &str) -> Result<T, Stop>
where
    T: Send + Unpin + for<'r> FromRow<'r, PgRow>,
{
    sqlx::query_as(sql).bind(id).fetch_one(change.db()).await.map_err(failed)
}

fn created<T: Serialize>(row: &T) -> Result<Reply, Stop> {
    Ok(Reply::json(row)?.created())
}

/// A stripped text of at most `most` characters.
fn words(most: usize) -> impl Fn(&Value) -> Option<String> {
    stripped(0, most)
}

fn words_list(value: &Value) -> Option<Vec<String>> {
    list(0, usize::MAX, stripped(0, usize::MAX))(value)
}

fn span(least: i64, most: i64) -> impl Fn(&Value) -> Option<i32> {
    move |value| whole(least, most)(value).and_then(|number| i32::try_from(number).ok())
}

/// A `FiniteDecimal` from zero to below ten to the `power`.
fn counted(power: u32) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        let limit = Num::new(10_u128.pow(power), 0);
        finite(value)
            .filter(|number| !number.is_negative())
            .filter(|number| number.compare(limit).is_ok_and(std::cmp::Ordering::is_lt))
    }
}

/// `value or default` of a text.
fn or_else(value: Option<String>, default: impl Into<String>) -> String {
    value.filter(|value| !value.is_empty()).unwrap_or_else(|| default.into())
}

/// `next_sequence_code(prefix, codes, width=4, floor=len(codes))`
fn next_code(prefix: &str, codes: &[String]) -> Result<String, Stop> {
    let mut highest = codes.len() as u64;
    for code in codes {
        let code = code.strip_suffix('\n').unwrap_or(code);
        let Some(digits) = code.strip_prefix(prefix) else { continue };
        if !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit()) {
            highest = highest.max(digits.parse().map_err(|_| Stop::Forward("a very large number"))?);
        }
    }
    Ok(format!("{prefix}{:04}", highest.saturating_add(1)))
}

/// One past the highest number any sheet of the project ends with.
fn next_sheet(numbers: &[String]) -> Result<String, Stop> {
    let mut highest = 0_u64;
    for number in numbers {
        let number = number.trim_end();
        let digits = &number[number.trim_end_matches(|c: char| c.is_ascii_digit()).len()..];
        if !digits.is_empty() {
            highest = highest.max(digits.parse().map_err(|_| Stop::Forward("a very large number"))?);
        }
    }
    Ok(format!("DW-{:04}", highest.saturating_add(1)))
}

// ── Notices ──────────────────────────────────────────────────────────────────

pub(crate) struct NewNotice {
    project_id: String,
    title: String,
    description: String,
    raised_at: Option<String>,
    raised_by: Option<String>,
    recipient_type: String,
    recipient_name: String,
    target: Option<String>,
    summary: String,
    status: String,
    order: Option<String>,
    source_type: Option<String>,
    source_id: Option<String>,
    source_ref: String,
    metadata: serde_json::Map<String, Value>,
}

impl Input for NewNotice {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project_id: fields.get("project_id", id)?.required()?,
            title: fields.get("title", words(500))?.or(String::new())?,
            description: fields.get("description", words(10_000))?.or(String::new())?,
            raised_at: fields.get("raised_at", words(40))?.optional(),
            raised_by: fields.get("raised_by", words(36))?.optional(),
            recipient_type: fields.get("recipient_type", choice(&RECIPIENTS))?.or("owner".into())?,
            recipient_name: fields.get("recipient_name", words(255))?.or(String::new())?,
            target: fields.get("target_response_date", words(20))?.optional(),
            summary: fields.get("response_summary", words(10_000))?.or(String::new())?,
            status: fields.get("status", choice(&NOTICE_STATUSES))?.or("issued".into())?,
            order: fields.get("reference_change_order_id", id)?.optional(),
            source_type: fields.get("source_type", choice(&SOURCE_TYPES))?.optional(),
            source_id: fields.get("source_id", id)?.optional(),
            source_ref: fields.get("source_ref", words(120))?.or(String::new())?,
            metadata: fields.get("metadata", record)?.or(serde_json::Map::new())?,
        })
    }
}

async fn create_notice(_: Ctx, user: Principal, new: NewNotice, mut change: Change) -> Result<Written, Stop> {
    let codes: Vec<String> = sqlx::query_scalar("SELECT code FROM oe_variations_notice WHERE project_id = $1")
        .bind(&new.project_id)
        .fetch_all(change.db())
        .await?;
    let code = next_code("NOT-", &codes)?;
    let now = change.now().await?;
    let notice = new_id();
    let metadata = Value::Object(new.metadata);
    sqlx::query(
        "INSERT INTO oe_variations_notice (id, project_id, code, title, description, raised_at, raised_by, \
         recipient_type, recipient_name, target_response_date, response_summary, status, reference_change_order_id, \
         source_type, source_id, source_ref, metadata, created_at, updated_at) SELECT $1, $2, $3, $4, $5, $6, $7, \
         $8, $9, $10, $11, $12, $13, $14, $15, $16, $17::text::json, t, t FROM clock_timestamp() t",
    )
    .bind(&notice)
    .bind(&new.project_id)
    .bind(&code)
    .bind(&new.title)
    .bind(&new.description)
    .bind(or_else(new.raised_at, now))
    .bind(or_else(new.raised_by, user.id.clone()))
    .bind(&new.recipient_type)
    .bind(&new.recipient_name)
    .bind(&new.target)
    .bind(&new.summary)
    .bind(&new.status)
    .bind(&new.order)
    .bind(&new.source_type)
    .bind(&new.source_id)
    .bind(&new.source_ref)
    .bind(json::dumps(&metadata))
    .execute(change.db())
    .await?;
    let mut made: Notice = row(&mut change, NOTICE, &notice).await?;
    made.metadata = Stored::sent(metadata)?;
    let data = json!({
        "project_id": new.project_id,
        "notice_id": notice,
        "code": code,
        "recipient_type": new.recipient_type,
    });
    let reply = created(&made)?;
    Ok(told(change, reply, "variations.notice.issued", format!("variation_notice:{notice}"), data))
}

/// The record of the path, held, when the table of moves lets it go to `to`.
async fn may_move(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    sql: &'static str,
    param: &'static str,
    moves: &[(&str, &[&str])],
    to: &str,
) -> Result<String, Stop> {
    let (id, status) = locked(ctx, user, change, sql, param).await?;
    let status = status.unwrap_or_default();
    if moves.iter().any(|(from, open)| *from == status && open.contains(&to)) { Ok(id) } else { Err(MISSING) }
}

async fn move_notice(
    ctx: Ctx,
    user: Principal,
    mut change: Change,
    to: &'static str,
    name: &'static str,
    summary: Option<String>,
) -> Result<Written, Stop> {
    let id = may_move(&ctx, &user, &mut change, NOTICE_HELD, "notice_id", NOTICE_MOVES, to).await?;
    let mut update = Update::new("oe_variations_notice");
    update.put("status", to, "");
    if to == "responded" {
        let now = change.now().await?;
        update.put("response_received_at", now, "");
        if let Some(summary) = summary.filter(|summary| !summary.is_empty()) {
            update.put("response_summary", summary, "");
        }
    }
    update.run(&id, change.db()).await?;
    let held: Notice = row(&mut change, NOTICE, &id).await?;
    let data = json!({"project_id": held.project_id.0, "notice_id": id});
    let reply = Reply::json(&held)?;
    Ok(told(change, reply, name, format!("variation_notice:{id}"), data))
}

async fn acknowledge_notice(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    move_notice(ctx, user, change, "acknowledged", "variations.notice.acknowledged", None).await
}

async fn close_notice(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    move_notice(ctx, user, change, "closed", "variations.notice.closed", None).await
}

pub(crate) struct Response {
    summary: Option<String>,
}

impl Input for Response {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { summary: fields.get("response_summary", text(0, usize::MAX))?.optional() })
    }
}

async fn respond_notice(ctx: Ctx, user: Principal, new: Response, change: Change) -> Result<Written, Stop> {
    move_notice(ctx, user, change, "responded", "variations.notice.responded", new.summary).await
}

// ── Site measurements ────────────────────────────────────────────────────────

pub(crate) struct NewMeasurement {
    project_id: String,
    recorded_at: Option<String>,
    recorded_by: Option<String>,
    location: String,
    item: String,
    unit: String,
    quantity: Num,
    agreed: Option<String>,
    signature: String,
    photos: Vec<String>,
    notes: String,
    line: Option<String>,
    order: Option<String>,
}

impl Input for NewMeasurement {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project_id: fields.get("project_id", id)?.required()?,
            recorded_at: fields.get("recorded_at", words(40))?.optional(),
            recorded_by: fields.get("recorded_by", words(36))?.optional(),
            location: fields.get("location", words(500))?.or(String::new())?,
            item: fields.get("item_description", words(5000))?.or(String::new())?,
            unit: fields.get("unit", words(20))?.or(String::new())?,
            quantity: fields.get("measured_quantity", finite)?.or(Num::ZERO)?,
            agreed: fields.get("agreed_with_owner_at", words(40))?.optional(),
            signature: fields.get("owner_signature_ref", words(255))?.or(String::new())?,
            photos: fields.get("photos", words_list)?.or(Vec::new())?,
            notes: fields.get("notes", words(10_000))?.or(String::new())?,
            line: fields.get("contract_line_id", id)?.optional(),
            order: fields.get("variation_order_id", id)?.optional(),
        })
    }
}

async fn create_site_measurement(
    _: Ctx,
    user: Principal,
    new: NewMeasurement,
    mut change: Change,
) -> Result<Written, Stop> {
    let now = change.now().await?;
    let measurement = new_id();
    let photos = json!(new.photos);
    sqlx::query(
        "INSERT INTO oe_variations_site_measurement (id, project_id, recorded_at, recorded_by, location, \
         item_description, unit, measured_quantity, agreed_with_owner_at, owner_signature_ref, photos, notes, \
         contract_line_id, variation_order_id, created_at, updated_at) SELECT $1, $2, $3, $4, $5, $6, $7, \
         $8::text::numeric, $9, $10, $11::text::json, $12, $13, $14, t, t FROM clock_timestamp() t",
    )
    .bind(&measurement)
    .bind(&new.project_id)
    .bind(or_else(new.recorded_at, now))
    .bind(or_else(new.recorded_by, user.id.clone()))
    .bind(&new.location)
    .bind(&new.item)
    .bind(&new.unit)
    .bind(new.quantity.to_string())
    .bind(&new.agreed)
    .bind(&new.signature)
    .bind(json::dumps(&photos))
    .bind(&new.notes)
    .bind(&new.line)
    .bind(&new.order)
    .execute(change.db())
    .await?;
    let mut made: Measurement = row(&mut change, MEASUREMENT, &measurement).await?;
    made.measured_quantity = Plain(new.quantity).to_string();
    made.photos = Stored::sent(photos)?;
    let data = json!({
        "project_id": new.project_id,
        "measurement_id": measurement,
        "variation_order_id": new.order,
        "quantity": new.quantity.to_string(),
        "unit": new.unit,
    });
    let reply = created(&made)?;
    let object = format!("site_measurement:{measurement}");
    Ok(told(change, reply, "variations.measurement.recorded", object, data))
}

async fn agree_site_measurement(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, _) = locked(&ctx, &user, &mut change, MEASUREMENT_HELD, "sm_id").await?;
    let now = change.now().await?;
    let mut update = Update::new("oe_variations_site_measurement");
    update.put("agreed_with_owner_at", now, "");
    update.run(&id, change.db()).await?;
    let held: Measurement = row(&mut change, MEASUREMENT, &id).await?;
    let data = json!({"project_id": held.project_id.0, "measurement_id": id});
    let reply = Reply::json(&held)?;
    Ok(told(change, reply, "variations.measurement.agreed", format!("site_measurement:{id}"), data))
}

// ── Daywork sheets ───────────────────────────────────────────────────────────

pub(crate) struct NewSheet {
    project_id: String,
    work_date: Option<String>,
    description: String,
    currency: String,
    status: String,
    signature: String,
    contract: Option<String>,
    markup: Num,
}

impl Input for NewSheet {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let percent = |value: &Value| {
            counted(3)(value).filter(|number| number.compare(Num::HUNDRED).is_ok_and(std::cmp::Ordering::is_le))
        };
        Ok(Self {
            project_id: fields.get("project_id", id)?.required()?,
            work_date: fields.get("work_date", words(20))?.optional(),
            description: fields.get("description", words(10_000))?.or(String::new())?,
            currency: fields.get("currency", words(10))?.or(String::new())?,
            status: fields.get("status", choice(&SHEET_STATUSES))?.or("draft".into())?,
            signature: fields.get("owner_signature_ref", words(255))?.or(String::new())?,
            contract: fields.get("supplied_via_contract_id", id)?.optional(),
            markup: fields.get("markup_percent", percent)?.or(Num::ZERO)?,
        })
    }
}

async fn create_daywork_sheet(_: Ctx, _: Principal, new: NewSheet, mut change: Change) -> Result<Written, Stop> {
    let numbers: Vec<String> =
        sqlx::query_scalar("SELECT sheet_number FROM oe_variations_daywork_sheet WHERE project_id = $1")
            .bind(&new.project_id)
            .fetch_all(change.db())
            .await?;
    let number = next_sheet(&numbers)?;
    let sheet = new_id();
    sqlx::query(
        "INSERT INTO oe_variations_daywork_sheet (id, project_id, sheet_number, work_date, description, \
         subtotal_amount, markup_percent, total_amount, currency, status, owner_signature_ref, \
         supplied_via_contract_id, created_at, updated_at) SELECT $1, $2, $3, $4, $5, 0, $6::text::numeric, 0, $7, \
         $8, $9, $10, t, t FROM clock_timestamp() t",
    )
    .bind(&sheet)
    .bind(&new.project_id)
    .bind(&number)
    .bind(&new.work_date)
    .bind(&new.description)
    .bind(new.markup.to_string())
    .bind(&new.currency)
    .bind(&new.status)
    .bind(&new.signature)
    .bind(&new.contract)
    .execute(change.db())
    .await?;
    let mut made: Daywork = row(&mut change, _DAYWORK_ONE, &sheet).await?;
    made.subtotal_amount = "0".into();
    made.total_amount = "0".into();
    made.markup_percent = Plain(new.markup).to_string();
    let data = json!({"project_id": new.project_id, "sheet_id": sheet, "sheet_number": number});
    let reply = created(&made)?;
    Ok(told(change, reply, "variations.daywork.created", format!("daywork_sheet:{sheet}"), data))
}

async fn sign_daywork_sheet(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = may_move(&ctx, &user, &mut change, SHEET_HELD, "sheet_id", DAYWORK_MOVES, "signed").await?;
    let held: Daywork = row(&mut change, _DAYWORK_ONE, &id).await?;
    let sum: Option<String> =
        sqlx::query_scalar("SELECT sum(total)::text FROM oe_variations_daywork_line WHERE sheet_id = $1")
            .bind(&id)
            .fetch_one(change.db())
            .await?;
    let read = |text: &str| Num::read(text)?.ok_or(Stop::Forward("a stored number of another form"));
    let subtotal = match sum {
        Some(sum) => read(&sum)?,
        None => Num::ZERO,
    };
    let markup = read(&held.markup_percent)?;
    let total = if markup.is_zero() {
        subtotal.round_even(2)?
    } else {
        subtotal.times(Num::HUNDRED.plus(markup)?)?.times(Num::new(1, 2))?.round_even(2)?
    };
    let now = change.now().await?;
    let mut update = Update::new("oe_variations_daywork_sheet");
    update.put("status", "signed", "");
    update.put("signed_by", user.id.clone(), "");
    update.put("signed_at", now, "");
    update.put("subtotal_amount", subtotal.to_string(), "::text::numeric");
    update.put("total_amount", total.to_string(), "::text::numeric");
    update.run(&id, change.db()).await?;
    let made: Daywork = row(&mut change, _DAYWORK_ONE, &id).await?;
    let data = json!({
        "project_id": made.project_id.0,
        "sheet_id": id,
        "sheet_number": made.sheet_number,
        "subtotal": subtotal.to_string(),
        "markup_percent": markup.to_string(),
        "total": total.to_string(),
        "currency": made.currency,
    });
    let reply = Reply::json(&made)?;
    Ok(told(change, reply, "variations.daywork.signed", format!("daywork_sheet:{id}"), data))
}

async fn move_sheet(
    ctx: Ctx,
    user: Principal,
    mut change: Change,
    to: &'static str,
    name: &'static str,
) -> Result<Written, Stop> {
    let id = may_move(&ctx, &user, &mut change, SHEET_HELD, "sheet_id", DAYWORK_MOVES, to).await?;
    let mut update = Update::new("oe_variations_daywork_sheet");
    update.put("status", to, "");
    update.run(&id, change.db()).await?;
    let held: Daywork = row(&mut change, _DAYWORK_ONE, &id).await?;
    let data = json!({"project_id": held.project_id.0, "sheet_id": id});
    let reply = Reply::json(&held)?;
    Ok(told(change, reply, name, format!("daywork_sheet:{id}"), data))
}

async fn dispute_daywork_sheet(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    move_sheet(ctx, user, change, "disputed", "variations.daywork.disputed").await
}

async fn bill_daywork_sheet(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    move_sheet(ctx, user, change, "billed", "variations.daywork.billed").await
}

// ── Disruption claims ────────────────────────────────────────────────────────

pub(crate) struct NewDisruption {
    project_id: String,
    raised_at: Option<String>,
    raised_by: Option<String>,
    start: Option<String>,
    end: Option<String>,
    description: String,
    cause: String,
    cost: Num,
    days: i32,
    currency: String,
    evidence: Vec<String>,
    status: String,
    notes: String,
    baseline: Option<Num>,
    impacted: Option<Num>,
    unit: String,
    measured: Option<Num>,
    hours: Option<Num>,
}

impl Input for NewDisruption {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let money = |value: &Value| {
            let limit = Num::new(10_u128.pow(15), 0);
            finite(value).filter(|number| number.abs().compare(limit).is_ok_and(std::cmp::Ordering::is_lt))
        };
        Ok(Self {
            project_id: fields.get("project_id", id)?.required()?,
            raised_at: fields.get("raised_at", words(40))?.optional(),
            raised_by: fields.get("raised_by", words(36))?.optional(),
            start: fields.get("claim_period_start", words(20))?.optional(),
            end: fields.get("claim_period_end", words(20))?.optional(),
            description: fields.get("description", words(20_000))?.or(String::new())?,
            cause: fields.get("root_cause", words(10_000))?.or(String::new())?,
            cost: fields.get("cost_amount", money)?.or(Num::ZERO)?,
            days: fields.get("schedule_days", span(0, 3650))?.or(0)?,
            currency: fields.get("currency", words(10))?.or(String::new())?,
            evidence: fields.get("evidence_refs", words_list)?.or(Vec::new())?,
            status: fields.get("status", choice(&DISRUPTION_STATUSES))?.or("draft".into())?,
            notes: fields.get("notes", words(10_000))?.or(String::new())?,
            baseline: fields.get("baseline_productivity", counted(11))?.optional(),
            impacted: fields.get("impacted_productivity", counted(11))?.optional(),
            unit: fields.get("unit_of_measure", words(30))?.or(String::new())?,
            measured: fields.get("measured_quantity", counted(11))?.optional(),
            hours: fields.get("labour_hours_lost", counted(15))?.optional(),
        })
    }
}

/// `compute_disruption_lost_hours`: the measured mile.
fn lost_hours(baseline: Num, impacted: Num, quantity: Num) -> Result<Num, Stop> {
    let none = |number: Num| number.is_zero() || number.is_negative();
    if none(baseline) || none(impacted) || none(quantity) || impacted.compare(baseline)?.is_ge() {
        return Ok(Num::ZERO);
    }
    quantity.times(Num::ONE.over(impacted)?.minus(Num::ONE.over(baseline)?)?)?.round_even(2)
}

async fn create_disruption_claim(
    _: Ctx,
    user: Principal,
    new: NewDisruption,
    mut change: Change,
) -> Result<Written, Stop> {
    let hours = match (new.hours, new.baseline, new.impacted) {
        (None, Some(baseline), Some(impacted)) => {
            Some(lost_hours(baseline, impacted, new.measured.unwrap_or(Num::ZERO))?)
        }
        (sent, _, _) => sent,
    };
    let now = change.now().await?;
    let claim = new_id();
    let evidence = json!(new.evidence);
    sqlx::query(
        "INSERT INTO oe_variations_disruption_claim (id, project_id, raised_at, raised_by, claim_period_start, \
         claim_period_end, description, root_cause, cost_amount, schedule_days, currency, evidence_refs, status, \
         notes, baseline_productivity, impacted_productivity, unit_of_measure, labour_hours_lost, created_at, \
         updated_at) SELECT $1, $2, $3, $4, $5, $6, $7, $8, $9::text::numeric, $10, $11, $12::text::json, $13, $14, \
         $15::text::numeric, $16::text::numeric, $17, $18::text::numeric, t, t FROM clock_timestamp() t",
    )
    .bind(&claim)
    .bind(&new.project_id)
    .bind(or_else(new.raised_at, now))
    .bind(or_else(new.raised_by, user.id.clone()))
    .bind(&new.start)
    .bind(&new.end)
    .bind(&new.description)
    .bind(&new.cause)
    .bind(new.cost.to_string())
    .bind(new.days)
    .bind(&new.currency)
    .bind(json::dumps(&evidence))
    .bind(&new.status)
    .bind(&new.notes)
    .bind(new.baseline.map(|number| number.to_string()))
    .bind(new.impacted.map(|number| number.to_string()))
    .bind(&new.unit)
    .bind(hours.map(|number| number.to_string()))
    .execute(change.db())
    .await?;
    let mut made: Disruption = row(&mut change, _DISRUPTION_ONE, &claim).await?;
    let plain = |number: Num| Plain(number).to_string();
    made.cost_amount = plain(new.cost);
    made.baseline_productivity = new.baseline.map(plain);
    made.impacted_productivity = new.impacted.map(plain);
    made.labour_hours_lost = hours.map(plain);
    made.evidence_refs = Stored::sent(evidence)?;
    let name =
        if new.status == "submitted" { "variations.disruption.submitted" } else { "variations.disruption.created" };
    let data = json!({
        "project_id": new.project_id,
        "claim_id": claim,
        "cost_amount": new.cost.to_string(),
        "currency": new.currency,
    });
    let reply = created(&made)?;
    Ok(told(change, reply, name, format!("disruption_claim:{claim}"), data))
}

async fn move_disruption(
    ctx: Ctx,
    user: Principal,
    mut change: Change,
    to: &'static str,
    name: &'static str,
    decided: Option<Num>,
) -> Result<Written, Stop> {
    let id = may_move(&ctx, &user, &mut change, CLAIM_HELD, "claim_id", DISRUPTION_MOVES, to).await?;
    let mut update = Update::new("oe_variations_disruption_claim");
    update.put("status", to, "");
    if matches!(to, "agreed" | "rejected") {
        let now = change.now().await?;
        update.put("decision_at", now, "");
        if let Some(decided) = decided {
            update.put("decided_amount", decided.to_string(), "::text::numeric");
        }
    }
    update.run(&id, change.db()).await?;
    let held: Disruption = row(&mut change, _DISRUPTION_ONE, &id).await?;
    let data = json!({"project_id": held.project_id.0, "claim_id": id});
    let reply = Reply::json(&held)?;
    Ok(told(change, reply, name, format!("disruption_claim:{id}"), data))
}

async fn submit_disruption_claim(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    move_disruption(ctx, user, change, "submitted", "variations.disruption.submitted", None).await
}

async fn review_disruption_claim(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    move_disruption(ctx, user, change, "under_review", "variations.disruption.under_review", None).await
}

/// `_DecisionBody`, shared by the decisions on both claims.
pub(crate) struct Decision {
    notes: Option<String>,
    amount: Option<Num>,
    days: Option<i32>,
}

impl Input for Decision {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Not used by these routes, but a value of another type is refused.
        fields.get("agreed_variance_note", text(0, usize::MAX))?.optional();
        Ok(Self {
            notes: fields.get("decision_notes", text(0, usize::MAX))?.optional(),
            amount: fields.get("decided_amount", amount)?.optional(),
            days: fields.get("granted_days", span(0, 3650))?.optional(),
        })
    }
}

async fn decide_disruption_claim(ctx: Ctx, user: Principal, new: Decision, change: Change) -> Result<Written, Stop> {
    let (to, name) = match ctx.query("decision").unwrap_or("agreed") {
        "agreed" => ("agreed", "variations.disruption.agreed"),
        "rejected" => ("rejected", "variations.disruption.rejected"),
        _ => return Err(MISSING),
    };
    move_disruption(ctx, user, change, to, name, new.amount).await
}

// ── Extension of time ────────────────────────────────────────────────────────

pub(crate) struct NewExtension {
    project_id: String,
    raised_at: Option<String>,
    raised_by: Option<String>,
    start: Option<String>,
    end: Option<String>,
    description: String,
    cause: String,
    days: i32,
    critical: bool,
    status: String,
    activity: String,
}

impl Input for NewExtension {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project_id: fields.get("project_id", id)?.required()?,
            raised_at: fields.get("raised_at", words(40))?.optional(),
            raised_by: fields.get("raised_by", words(36))?.optional(),
            start: fields.get("claim_period_start", words(20))?.optional(),
            end: fields.get("claim_period_end", words(20))?.optional(),
            description: fields.get("description", words(20_000))?.or(String::new())?,
            cause: fields.get("root_cause_category", choice(&CAUSES))?.or("neutral".into())?,
            days: fields.get("requested_days", span(0, 3650))?.or(0)?,
            critical: fields.get("critical_path_impact", flag)?.or(false)?,
            status: fields.get("status", choice(&EXTENSION_STATUSES))?.or("draft".into())?,
            activity: fields.get("affected_activity_ref", words(255))?.or(String::new())?,
        })
    }
}

async fn create_eot_claim(_: Ctx, user: Principal, new: NewExtension, mut change: Change) -> Result<Written, Stop> {
    let now = change.now().await?;
    let claim = new_id();
    sqlx::query(
        "INSERT INTO oe_variations_eot_claim (id, project_id, raised_at, raised_by, claim_period_start, \
         claim_period_end, description, root_cause_category, requested_days, critical_path_impact, status, \
         decision_notes, affected_activity_ref, created_at, updated_at) SELECT $1, $2, $3, $4, $5, $6, $7, $8, $9, \
         $10, $11, '', $12, t, t FROM clock_timestamp() t",
    )
    .bind(&claim)
    .bind(&new.project_id)
    .bind(or_else(new.raised_at, now))
    .bind(or_else(new.raised_by, user.id.clone()))
    .bind(&new.start)
    .bind(&new.end)
    .bind(&new.description)
    .bind(&new.cause)
    .bind(new.days)
    .bind(new.critical)
    .bind(&new.status)
    .bind(&new.activity)
    .execute(change.db())
    .await?;
    let made: Extension = row(&mut change, _EXTENSION_ONE, &claim).await?;
    let name = if new.status == "submitted" { "variations.eot.submitted" } else { "variations.eot.created" };
    let data = json!({
        "project_id": new.project_id,
        "claim_id": claim,
        "requested_days": new.days,
        "critical_path_impact": new.critical,
    });
    let reply = created(&made)?;
    Ok(told(change, reply, name, format!("eot_claim:{claim}"), data))
}

async fn move_eot(
    ctx: Ctx,
    user: Principal,
    mut change: Change,
    to: &'static str,
    name: &'static str,
    notes: Option<String>,
    days: Option<i32>,
) -> Result<Written, Stop> {
    let id = may_move(&ctx, &user, &mut change, EOT_HELD, "claim_id", EXTENSION_MOVES, to).await?;
    let mut update = Update::new("oe_variations_eot_claim");
    update.put("status", to, "");
    if matches!(to, "granted" | "rejected") {
        let now = change.now().await?;
        update.put("decision_at", now, "");
        if let Some(notes) = notes {
            update.put("decision_notes", notes, "");
        }
    }
    if let Some(days) = days.filter(|_| to == "granted") {
        update.put("granted_days", days, "");
    }
    update.run(&id, change.db()).await?;
    let held: Extension = row(&mut change, _EXTENSION_ONE, &id).await?;
    let data = json!({"project_id": held.project_id.0, "claim_id": id});
    let reply = Reply::json(&held)?;
    Ok(told(change, reply, name, format!("eot_claim:{id}"), data))
}

async fn submit_eot_claim(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    move_eot(ctx, user, change, "submitted", "variations.eot.submitted", None, None).await
}

async fn review_eot_claim(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    move_eot(ctx, user, change, "under_review", "variations.eot.under_review", None, None).await
}

async fn grant_eot_claim(ctx: Ctx, user: Principal, new: Decision, change: Change) -> Result<Written, Stop> {
    move_eot(ctx, user, change, "granted", "variations.eot.granted", new.notes, new.days).await
}

async fn reject_eot_claim(ctx: Ctx, user: Principal, new: Decision, change: Change) -> Result<Written, Stop> {
    move_eot(ctx, user, change, "rejected", "variations.eot.rejected", new.notes, None).await
}

pub(crate) struct Analysis {
    days: i32,
    critical: Option<bool>,
}

impl Input for Analysis {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            days: fields.get("tia_delta_days", span(0, 3650))?.required()?,
            critical: fields.get("critical_path_impact", flag)?.optional(),
        })
    }
}

async fn record_eot_tia(ctx: Ctx, user: Principal, new: Analysis, mut change: Change) -> Result<Written, Stop> {
    let (id, _) = locked(&ctx, &user, &mut change, EOT_HELD, "claim_id").await?;
    let critical = new.critical.unwrap_or(new.days > 0);
    let now = change.now().await?;
    let mut update = Update::new("oe_variations_eot_claim");
    update.put("tia_delta_days", new.days, "");
    update.put("tia_computed_at", now, "");
    update.put("critical_path_impact", critical, "");
    update.run(&id, change.db()).await?;
    let held: Extension = row(&mut change, _EXTENSION_ONE, &id).await?;
    let data = json!({
        "project_id": held.project_id.0,
        "claim_id": id,
        "tia_delta_days": new.days,
        "critical_path_impact": critical,
    });
    let reply = Reply::json(&held)?;
    Ok(told(change, reply, "variations.eot.tia_recorded", format!("eot_claim:{id}"), data))
}

// ── Final account ────────────────────────────────────────────────────────────

async fn close_final_account(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = may_move(&ctx, &user, &mut change, ACCOUNT_HELD, "fa_id", ACCOUNT_MOVES, "closed").await?;
    let now = change.now().await?;
    let mut update = Update::new("oe_variations_final_account");
    update.put("status", "closed", "");
    update.put("closed_at", now, "");
    update.run(&id, change.db()).await?;
    let held: FinalAccount = row(&mut change, ACCOUNT, &id).await?;
    let data = json!({
        "project_id": held.project_id.0,
        "final_account_id": id,
        "final_value": held.final_value,
        "retention_held": held.retention_held,
        "amount_due": held.amount_due,
        "currency": held.currency,
        "signer_id": user.id,
    });
    let reply = Reply::json(&held)?;
    Ok(told(change, reply, "variations.final_account.closed", format!("final_account:{id}"), data))
}
