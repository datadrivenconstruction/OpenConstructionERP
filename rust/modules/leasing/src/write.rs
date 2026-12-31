//! A lease is drafted, edited, activated and renewed; a draft can be removed.
//! Every refusal of the rules is left to Python, which words it.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Entry, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule,
    State, Stop, Update, Written,
    body::{amount, day, decimal, id, one_of, record, stripped, whole},
    new_id,
    num::Num,
    projects,
    stored::{Record, Stored, failed},
};
use serde_json::{Value, json};
use time::{Date, OffsetDateTime};

use crate::{
    LEASE, Lease, check,
    rent::{add_months, date, number},
};

const TABLE: &str = "oe_leasing_lease";
const KINDS: [&str; 3] = ["plot", "asset", "unit"];
const FREQUENCIES: [&str; 4] = ["monthly", "quarterly", "semiannual", "annual"];
const ESCALATIONS: [&str; 3] = ["none", "fixed", "index"];
const SILENT: Events = Events::Silent("leasing publishes no event");

pub fn declare(module: Module) -> Module {
    let checked = "the handler checks the project of the lease";
    let by_id = |permission| Access::NoProject { permission: Some(permission), reason: checked };
    let create_in = Access::ProjectInBody { permission: Some("leasing.create"), rule: Rule::Shared };
    let one = "/api/v1/leasing/{lease_id}";
    module
        .write_body("create_lease", Method::POST, "/api/v1/leasing/", create_in, State::On, create)
        .write_body("update_lease", Method::PATCH, one, by_id("leasing.update"), State::On, update)
        .write("delete_lease", Method::DELETE, one, by_id("leasing.delete"), State::On, delete_lease)
        .write_body(
            "activate_lease",
            Method::POST,
            "/api/v1/leasing/{lease_id}/activate",
            by_id("leasing.manage"),
            State::On,
            activate,
        )
        .write_body(
            "renew_lease",
            Method::POST,
            "/api/v1/leasing/{lease_id}/renew",
            by_id("leasing.manage"),
            State::On,
            renew,
        )
}

fn refused(status: StatusCode, detail: &str) -> Stop {
    Refusal::new(status, detail).into()
}

fn dated(value: &Value) -> Option<String> {
    day(value).and(value.as_str()).map(str::to_owned)
}

/// A plain `Field(max_digits, decimal_places)` refuses extra places.
fn money(digits: u32, places: u32) -> impl Fn(&Value) -> Option<Num> {
    move |value| amount(value).filter(|sent| sent.places() <= places).and_then(|_| decimal(digits, places)(value))
}

fn unsigned(digits: u32, places: u32) -> impl Fn(&Value) -> Option<Num> {
    move |value| money(digits, places)(value).filter(|sent| !sent.is_negative())
}

fn within(digits: u32, places: u32, least: &'static str, most: &'static str) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        let (least, most) = (Num::read(least).ok()??, Num::read(most).ok()??);
        money(digits, places)(value).filter(|sent| {
            sent.compare(least).is_ok_and(|order| order.is_ge()) && sent.compare(most).is_ok_and(|order| order.is_le())
        })
    }
}

/// The fields a user writes. The outer `Option` says whether a field was sent, the inner one is its `null`.
pub struct Terms {
    code: Option<Option<String>>,
    unit_kind: Option<Option<String>>,
    unit_ref: Option<Option<String>>,
    unit_label: Option<Option<String>>,
    tenant_contact_id: Option<Option<String>>,
    landlord_legal_entity_id: Option<Option<String>>,
    start_date: Option<Option<String>>,
    end_date: Option<Option<String>>,
    rent_amount: Option<Option<Num>>,
    currency: Option<Option<String>>,
    frequency: Option<Option<String>>,
    deposit: Option<Option<Num>>,
    escalation_kind: Option<Option<String>>,
    escalation_rate: Option<Option<Num>>,
    escalation_index: Option<Option<String>>,
    escalation_every_months: Option<Option<i64>>,
    tax_code: Option<Option<String>>,
    tax_rate: Option<Option<Num>>,
    payment_terms_days: Option<Option<i64>>,
    break_date: Option<Option<String>>,
    ext_refs: Option<Option<Record>>,
    notes: Option<Option<String>>,
}

fn currency(value: &Value) -> Option<String> {
    stripped(3, 3)(value).filter(|code| code.bytes().all(|b| b.is_ascii_uppercase()))
}

impl Input for Terms {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", stripped(1, 50))?.sent(),
            unit_kind: fields.get("unit_kind", one_of(&KINDS))?.sent(),
            unit_ref: fields.get("unit_ref", stripped(1, 64))?.sent(),
            unit_label: fields.get("unit_label", stripped(0, 255))?.sent(),
            tenant_contact_id: fields.get("tenant_contact_id", stripped(1, 36))?.sent(),
            landlord_legal_entity_id: fields.get("landlord_legal_entity_id", id)?.sent(),
            start_date: fields.get("start_date", dated)?.sent(),
            end_date: fields.get("end_date", dated)?.sent(),
            rent_amount: fields.get("rent_amount", unsigned(18, 2))?.sent(),
            currency: fields.get("currency", currency)?.sent(),
            frequency: fields.get("frequency", one_of(&FREQUENCIES))?.sent(),
            deposit: fields.get("deposit", money(18, 2))?.sent(),
            escalation_kind: fields.get("escalation_kind", one_of(&ESCALATIONS))?.sent(),
            escalation_rate: fields.get("escalation_rate", within(9, 4, "-100", "100"))?.sent(),
            escalation_index: fields.get("escalation_index", stripped(0, 100))?.sent(),
            escalation_every_months: fields.get("escalation_every_months", whole(1, 120))?.sent(),
            tax_code: fields.get("tax_code", stripped(0, 30))?.sent(),
            tax_rate: fields.get("tax_rate", within(7, 4, "0", "100"))?.sent(),
            payment_terms_days: fields.get("payment_terms_days", whole(0, 365))?.sent(),
            break_date: fields.get("break_date", dated)?.sent(),
            ext_refs: fields.get("ext_refs", record)?.sent(),
            notes: fields.get("notes", stripped(0, 5000))?.sent(),
        })
    }
}

pub struct New {
    project: String,
    terms: Terms,
}

impl Input for New {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { project: fields.get("project_id", id)?.required()?, terms: Terms::read(ctx, fields)? })
    }
}

/// A field with a default refuses a `null`.
fn or<T>(sent: Option<Option<T>>, default: T) -> Result<T, Stop> {
    match sent {
        None => Ok(default),
        Some(value) => value.ok_or(Stop::Forward("a null where Python wants a value")),
    }
}

fn need<T>(sent: Option<Option<T>>) -> Result<T, Stop> {
    sent.flatten().ok_or(Stop::Forward("a required field is missing"))
}

fn today() -> String {
    OffsetDateTime::now_utc().date().to_string()
}

/// `term_months`: whole months from the start to the day after the end.
fn term_months(start: Date, end: Date) -> Result<i32, Stop> {
    let after = end.next_day().ok_or(Stop::Forward("a date out of range"))?;
    let mut months =
        (after.year() - start.year()) * 12 + i32::from(u8::from(after.month())) - i32::from(u8::from(start.month()));
    if add_months(start, months)? > after {
        months -= 1;
    }
    Ok(months.max(0))
}

async fn code_taken(change: &mut Change, project: &str, code: &str, except: &str) -> Result<bool, Stop> {
    let found: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_leasing_lease WHERE project_id = $1 AND code = $2 AND id <> $3 LIMIT 1")
            .bind(project)
            .bind(code)
            .bind(except)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    Ok(found.is_some())
}

async fn row(change: &mut Change, lease: &str) -> Result<Lease, Stop> {
    sqlx::query_as(LEASE).bind(lease).fetch_one(change.db()).await.map_err(failed)
}

/// `_refuse_on_errors`; the refusal carries translated findings, so Python gives it.
async fn hold(change: &mut Change, lease: &Lease) -> Result<(), Stop> {
    if check::judge(change.db(), lease).await?.passed() {
        Ok(())
    } else {
        Err(Stop::Forward("the lease rules refuse this"))
    }
}

/// `_event`: the event row of the lease and the history row that goes with it.
async fn event(
    change: &mut Change,
    user: &Principal,
    lease: &Lease,
    kind: &'static str,
    on: &str,
    payload: Value,
) -> Result<History, Stop> {
    sqlx::query(
        "INSERT INTO oe_leasing_event (id, created_at, updated_at, lease_id, project_id, kind, event_date, payload, \
         actor_id) SELECT $1, t, t, $2, $3, $4, $5::text::date, $6::text::json, $7 FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(&lease.id.0)
    .bind(&lease.project_id.0)
    .bind(kind)
    .bind(on)
    .bind(oe_core::json::dumps(&payload))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let mut metadata = Record::new();
    metadata.insert("code".into(), lease.code.clone().into());
    if let Value::Object(payload) = payload {
        metadata.extend(payload);
    }
    let row = Activity {
        entity_type: "lease",
        entity_id: lease.id.0.clone(),
        action: kind,
        module: Some("leasing"),
        metadata,
    };
    Ok(History::Full(Box::new(Entry {
        row,
        from: None,
        to: Some(lease.status.clone()),
        reason: None,
        parent: Some(("project", lease.project_id.0.clone())),
        before: None,
        after: None,
        actor: None,
    })))
}

/// What a new row holds, each value as the answer shows it.
struct Draft {
    project: String,
    code: String,
    unit_kind: String,
    unit_ref: String,
    unit_label: String,
    tenant: String,
    landlord: Option<String>,
    start: String,
    end: String,
    rent: String,
    currency: String,
    frequency: String,
    deposit: String,
    escalation_kind: String,
    escalation_rate: Option<String>,
    escalation_index: Option<String>,
    every: i64,
    tax_code: Option<String>,
    tax_rate: String,
    terms_days: i64,
    break_date: Option<String>,
    ext_refs: Record,
    notes: Option<String>,
    renewed_from: Option<String>,
}

/// Insert a draft, hold it against the rules and note it; the answer keeps the digits as sent.
async fn add(change: &mut Change, user: &Principal, draft: Draft) -> Result<(Lease, History), Stop> {
    let id = new_id();
    if code_taken(change, &draft.project, &draft.code, &id).await? {
        return Err(refused(StatusCode::CONFLICT, "Lease code already used in this project"));
    }
    let (start, end) = (date(&draft.start)?, date(&draft.end)?);
    let months = if end >= start { term_months(start, end)? } else { 0 };
    sqlx::query(
        "INSERT INTO oe_leasing_lease (id, created_at, updated_at, project_id, code, unit_kind, unit_ref, \
         unit_label, tenant_contact_id, landlord_legal_entity_id, start_date, end_date, term_months, rent_amount, \
         currency, frequency, deposit, escalation_kind, escalation_rate, escalation_index, escalation_every_months, \
         tax_code, tax_rate, payment_terms_days, status, break_date, ext_refs, notes, renewed_from_id, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::date, $10::text::date, $11, $12::text::numeric, $13, \
         $14, $15::text::numeric, $16, $17::text::numeric, $18, $19, $20, $21::text::numeric, $22, 'draft', \
         $23::text::date, $24::text::json, $25, $26, $27 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&draft.project)
    .bind(&draft.code)
    .bind(&draft.unit_kind)
    .bind(&draft.unit_ref)
    .bind(&draft.unit_label)
    .bind(&draft.tenant)
    .bind(&draft.landlord)
    .bind(&draft.start)
    .bind(&draft.end)
    .bind(months)
    .bind(&draft.rent)
    .bind(&draft.currency)
    .bind(&draft.frequency)
    .bind(&draft.deposit)
    .bind(&draft.escalation_kind)
    .bind(&draft.escalation_rate)
    .bind(&draft.escalation_index)
    .bind(i32::try_from(draft.every).map_err(|_| Stop::Forward("a number out of range"))?)
    .bind(&draft.tax_code)
    .bind(&draft.tax_rate)
    .bind(i32::try_from(draft.terms_days).map_err(|_| Stop::Forward("a number out of range"))?)
    .bind(&draft.break_date)
    .bind(oe_core::json::dumps(&Value::Object(draft.ext_refs.clone())))
    .bind(&draft.notes)
    .bind(&draft.renewed_from)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let mut made = row(change, &id).await?;
    made.rent_amount = draft.rent;
    made.deposit = draft.deposit;
    made.escalation_rate = draft.escalation_rate;
    made.tax_rate = draft.tax_rate;
    made.ext_refs = Stored::sent(Value::Object(draft.ext_refs))?;
    hold(change, &made).await?;
    let history = event(change, user, &made, "created", &today(), json!({})).await?;
    Ok((made, history))
}

async fn create(_: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let terms = new.terms;
    let draft = Draft {
        project: new.project,
        code: need(terms.code)?,
        unit_kind: or(terms.unit_kind, "plot".into())?,
        unit_ref: need(terms.unit_ref)?,
        unit_label: or(terms.unit_label, String::new())?,
        tenant: need(terms.tenant_contact_id)?,
        landlord: terms.landlord_legal_entity_id.flatten(),
        start: need(terms.start_date)?,
        end: need(terms.end_date)?,
        rent: need(terms.rent_amount)?.to_string(),
        currency: need(terms.currency)?,
        frequency: or(terms.frequency, "monthly".into())?,
        deposit: or(terms.deposit, Num::ZERO)?.to_string(),
        escalation_kind: or(terms.escalation_kind, "none".into())?,
        escalation_rate: terms.escalation_rate.flatten().map(|rate| rate.to_string()),
        escalation_index: terms.escalation_index.flatten(),
        every: or(terms.escalation_every_months, 12)?,
        tax_code: terms.tax_code.flatten(),
        tax_rate: or(terms.tax_rate, Num::ZERO)?.to_string(),
        terms_days: or(terms.payment_terms_days, 0)?,
        break_date: terms.break_date.flatten(),
        ext_refs: or(terms.ext_refs, Record::new())?,
        notes: terms.notes.flatten(),
        renewed_from: None,
    };
    let (made, history) = add(&mut change, &user, draft).await?;
    let reply = Reply::json(&made)?.created();
    Ok(change.done(reply, history, SILENT))
}

/// The lease of the path, locked, after its project is checked.
async fn locked(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Lease, Stop> {
    let lease = ctx.id("lease_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_leasing_lease WHERE id = $1 FOR UPDATE")
            .bind(lease)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let project = project.ok_or(Stop::Forward("Python words this refusal"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    row(change, lease).await
}

/// A text column that takes no `null`.
fn put_text(
    update: &mut Update,
    column: &'static str,
    old: &mut String,
    sent: Option<Option<String>>,
) -> Result<(), Stop> {
    if let Some(value) = sent {
        let value = value.ok_or(Stop::Forward("a null where the column wants a value"))?;
        if *old != value {
            update.put(column, value.clone(), "");
        }
        *old = value;
    }
    Ok(())
}

fn put_optional(
    update: &mut Update,
    column: &'static str,
    old: &mut Option<String>,
    sent: Option<Option<String>>,
    cast: &'static str,
) {
    if let Some(value) = sent {
        if *old != value {
            update.put(column, value.clone(), cast);
        }
        *old = value;
    }
}

/// Python compares decimals by value and answers with the digits sent.
fn put_number(
    update: &mut Update,
    column: &'static str,
    old: &mut Option<String>,
    sent: Option<Option<Num>>,
) -> Result<(), Stop> {
    let Some(value) = sent else { return Ok(()) };
    let same = match (&*old, value) {
        (Some(old), Some(new)) => number(old)?.compare(new)?.is_eq(),
        (old, new) => old.is_none() && new.is_none(),
    };
    let value = value.map(|value| value.to_string());
    if !same {
        update.put(column, value.clone(), "::text::numeric");
    }
    *old = value;
    Ok(())
}

fn put_amount(
    update: &mut Update,
    column: &'static str,
    old: &mut String,
    sent: Option<Option<Num>>,
) -> Result<(), Stop> {
    if matches!(sent, Some(None)) {
        return Err(Stop::Forward("a null where the column wants a value"));
    }
    let mut kept = Some(std::mem::take(old));
    put_number(update, column, &mut kept, sent)?;
    *old = kept.unwrap_or_default();
    Ok(())
}

/// The names of the fields that were sent, for the event of an edit.
fn sent_names(terms: &Terms) -> Vec<&'static str> {
    let mut names: Vec<&'static str> = [
        ("code", terms.code.is_some()),
        ("unit_kind", terms.unit_kind.is_some()),
        ("unit_ref", terms.unit_ref.is_some()),
        ("unit_label", terms.unit_label.is_some()),
        ("tenant_contact_id", terms.tenant_contact_id.is_some()),
        ("landlord_legal_entity_id", terms.landlord_legal_entity_id.is_some()),
        ("start_date", terms.start_date.is_some()),
        ("end_date", terms.end_date.is_some()),
        ("rent_amount", terms.rent_amount.is_some()),
        ("currency", terms.currency.is_some()),
        ("frequency", terms.frequency.is_some()),
        ("deposit", terms.deposit.is_some()),
        ("escalation_kind", terms.escalation_kind.is_some()),
        ("escalation_rate", terms.escalation_rate.is_some()),
        ("escalation_index", terms.escalation_index.is_some()),
        ("escalation_every_months", terms.escalation_every_months.is_some()),
        ("tax_code", terms.tax_code.is_some()),
        ("tax_rate", terms.tax_rate.is_some()),
        ("payment_terms_days", terms.payment_terms_days.is_some()),
        ("break_date", terms.break_date.is_some()),
        ("ext_refs", terms.ext_refs.is_some()),
        ("notes", terms.notes.is_some()),
    ]
    .into_iter()
    .filter_map(|(name, sent)| sent.then_some(name))
    .collect();
    names.sort_unstable();
    names
}

/// Terms that shape money or dates; they change only while the lease is a draft.
const FROZEN: [&str; 12] = [
    "unit_kind",
    "unit_ref",
    "tenant_contact_id",
    "landlord_legal_entity_id",
    "start_date",
    "end_date",
    "rent_amount",
    "currency",
    "frequency",
    "deposit",
    "escalation_kind",
    "tax_rate",
];

async fn update(ctx: Ctx, user: Principal, terms: Terms, mut change: Change) -> Result<Written, Stop> {
    let mut lease = locked(&ctx, &user, &mut change).await?;
    let names = sent_names(&terms);
    let frozen = |name: &&str| FROZEN.contains(name) || ["escalation_rate", "escalation_every_months"].contains(name);
    if lease.status != "draft" && names.iter().any(frozen) {
        let detail = "Terms of a live lease change by renewal or review, not by editing";
        return Err(refused(StatusCode::CONFLICT, detail));
    }
    if let Some(code) = &terms.code {
        let code = code.as_ref().ok_or(Stop::Forward("a lease without a code"))?;
        if code_taken(&mut change, &lease.project_id.0, code, &lease.id.0).await? {
            return Err(refused(StatusCode::CONFLICT, "Lease code already used in this project"));
        }
    }
    let mut update = Update::new(TABLE);
    put_text(&mut update, "code", &mut lease.code, terms.code)?;
    put_text(&mut update, "unit_kind", &mut lease.unit_kind, terms.unit_kind)?;
    put_text(&mut update, "unit_ref", &mut lease.unit_ref, terms.unit_ref)?;
    put_text(&mut update, "unit_label", &mut lease.unit_label, terms.unit_label)?;
    put_text(&mut update, "tenant_contact_id", &mut lease.tenant_contact_id, terms.tenant_contact_id)?;
    if let Some(landlord) = terms.landlord_legal_entity_id {
        if lease.landlord_legal_entity_id.as_ref().map(|id| &id.0) != landlord.as_ref() {
            update.put("landlord_legal_entity_id", landlord.clone(), "");
        }
        lease.landlord_legal_entity_id = landlord.map(oe_core::stored::Id);
    }
    for (column, old, sent) in
        [("start_date", &mut lease.start_date, terms.start_date), ("end_date", &mut lease.end_date, terms.end_date)]
    {
        if let Some(value) = sent {
            let value = value.ok_or(Stop::Forward("a lease without a date"))?;
            if *old != value {
                update.put(column, value.clone(), "::text::date");
            }
            *old = value;
        }
    }
    put_amount(&mut update, "rent_amount", &mut lease.rent_amount, terms.rent_amount)?;
    put_text(&mut update, "currency", &mut lease.currency, terms.currency)?;
    put_text(&mut update, "frequency", &mut lease.frequency, terms.frequency)?;
    put_amount(&mut update, "deposit", &mut lease.deposit, terms.deposit)?;
    put_text(&mut update, "escalation_kind", &mut lease.escalation_kind, terms.escalation_kind)?;
    put_number(&mut update, "escalation_rate", &mut lease.escalation_rate, terms.escalation_rate)?;
    put_optional(&mut update, "escalation_index", &mut lease.escalation_index, terms.escalation_index, "");
    if let Some(every) = terms.escalation_every_months {
        let every = every.and_then(|n| i32::try_from(n).ok()).ok_or(Stop::Forward("a lease without a review step"))?;
        update.set("escalation_every_months", &lease.escalation_every_months, every);
        lease.escalation_every_months = every;
    }
    put_optional(&mut update, "tax_code", &mut lease.tax_code, terms.tax_code, "");
    put_amount(&mut update, "tax_rate", &mut lease.tax_rate, terms.tax_rate)?;
    if let Some(days) = terms.payment_terms_days {
        let days = days.and_then(|n| i32::try_from(n).ok()).ok_or(Stop::Forward("a lease without payment terms"))?;
        update.set("payment_terms_days", &lease.payment_terms_days, days);
        lease.payment_terms_days = days;
    }
    put_optional(&mut update, "break_date", &mut lease.break_date, terms.break_date, "::text::date");
    if let Some(refs) = terms.ext_refs {
        let refs = Value::Object(refs.ok_or(Stop::Forward("a lease without its references"))?);
        if serde_json::to_value(&lease.ext_refs).ok().as_ref() != Some(&refs) {
            update.put("ext_refs", oe_core::json::dumps(&refs), "::text::json");
            lease.ext_refs = Stored::sent(refs)?;
        }
    }
    put_optional(&mut update, "notes", &mut lease.notes, terms.notes, "");
    let (start, end) = (date(&lease.start_date)?, date(&lease.end_date)?);
    if end >= start {
        let months = term_months(start, end)?;
        update.set("term_months", &lease.term_months, months);
        lease.term_months = months;
    }
    if let Some(at) = update.run(&lease.id.0, change.db()).await? {
        lease.updated_at = at;
    }
    hold(&mut change, &lease).await?;
    let history = event(&mut change, &user, &lease, "updated", &today(), json!({"fields": names})).await?;
    let reply = Reply::json(&lease)?;
    Ok(change.done(reply, history, SILENT))
}

async fn delete_lease(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let lease = locked(&ctx, &user, &mut change).await?;
    if lease.status != "draft" {
        return Err(refused(StatusCode::CONFLICT, "Only a draft lease can be deleted"));
    }
    sqlx::query("DELETE FROM oe_leasing_lease WHERE id = $1").bind(&lease.id.0).execute(change.db()).await?;
    let history = History::Silent("a removed draft has no history");
    Ok(change.done(Reply::empty(), history, Events::Silent("and publishes no event")))
}

pub struct Activation {
    on: Option<String>,
}

impl Input for Activation {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { on: fields.get("on", dated)?.optional() })
    }
}

/// One period of `build_schedule`.
struct Period {
    seq: i32,
    start: Date,
    end: Date,
    amount: Num,
    tax: Num,
    review: i32,
}

/// `build_schedule` of a draft, which has no recorded review rates.
fn schedule(lease: &Lease) -> Result<Vec<Period>, Stop> {
    let (start, end) = (date(&lease.start_date)?, date(&lease.end_date)?);
    let step = match lease.frequency.as_str() {
        "monthly" => 1,
        "quarterly" => 3,
        "semiannual" => 6,
        "annual" => 12,
        _ => return Err(Stop::Forward("an unknown frequency")),
    };
    if !ESCALATIONS.contains(&lease.escalation_kind.as_str()) || end < start {
        return Err(Stop::Forward("a lease no schedule can be built for"));
    }
    let every = if lease.escalation_every_months == 0 { 12 } else { lease.escalation_every_months.max(1) };
    let rent = number(&lease.rent_amount)?;
    let tax = number(&lease.tax_rate)?;
    let hundred = Num::new(100, 0);
    let rate = lease.escalation_rate.as_deref().map(number).transpose()?;
    let mut periods = Vec::new();
    for i in 0..1200 {
        let from = add_months(start, i * step)?;
        if from > end {
            return Ok(periods);
        }
        let full = add_months(start, (i + 1) * step)?.previous_day().ok_or(Stop::Forward("a date out of range"))?;
        let to = full.min(end);
        let review = i * step / every;
        let mut factor = Num::ONE;
        if lease.escalation_kind == "fixed" {
            let by = Num::ONE.plus(rate.unwrap_or(Num::ZERO).over(hundred)?)?;
            for _ in 0..review {
                factor = factor.times(by)?;
            }
        }
        let mut base = rent.times(factor)?;
        if to < full {
            let days = |last: Date| Num::new(u128::from((last - from).whole_days().unsigned_abs() + 1), 0);
            base = base.times(days(to))?.over(days(full))?;
        }
        let amount = base.round(2)?;
        let tax = amount.times(tax)?.over(hundred)?.round(2)?;
        periods.push(Period { seq: i + 1, start: from, end: to, amount, tax, review });
    }
    Err(Stop::Forward("a very long schedule"))
}

const BUILT_ON: &str = "SELECT EXISTS (SELECT 1 FROM oe_leasing_schedule_line WHERE lease_id = $1) OR EXISTS \
     (SELECT 1 FROM oe_leasing_event WHERE lease_id = $1 AND kind = 'review')";

async fn activate(ctx: Ctx, user: Principal, sent: Activation, mut change: Change) -> Result<Written, Stop> {
    ctx.state.runs_as_shipped("leasing")?;
    let mut lease = locked(&ctx, &user, &mut change).await?;
    if lease.status != "draft" {
        return Err(refused(StatusCode::CONFLICT, "Only a draft lease can be activated"));
    }
    let built: bool = sqlx::query_scalar(BUILT_ON).bind(&lease.id.0).fetch_one(change.db()).await?;
    if built {
        return Err(Stop::Forward("a draft that already has lines or review rates"));
    }
    let mut update = Update::new(TABLE);
    update.put("status", "active".to_owned(), "");
    if let Some(at) = update.run(&lease.id.0, change.db()).await? {
        lease.updated_at = at;
    }
    lease.status = "active".into();
    hold(&mut change, &lease).await?;
    for period in schedule(&lease)? {
        sqlx::query(
            "INSERT INTO oe_leasing_schedule_line (id, created_at, updated_at, lease_id, project_id, seq, \
             period_start, period_end, due_date, amount, tax_code, tax_amount, review_number) \
             SELECT $1, t, t, $2, $3, $4, $5::text::date, $6::text::date, $5::text::date, $7::text::numeric, $8, \
             $9::text::numeric, $10 FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(&lease.id.0)
        .bind(&lease.project_id.0)
        .bind(period.seq)
        .bind(period.start.to_string())
        .bind(period.end.to_string())
        .bind(period.amount.to_string())
        .bind(&lease.tax_code)
        .bind(period.tax.to_string())
        .bind(period.review)
        .execute(change.db())
        .await?;
    }
    let on = sent.on.unwrap_or_else(today);
    let history = event(&mut change, &user, &lease, "activated", &on, json!({})).await?;
    let reply = Reply::json(&lease)?;
    Ok(change.done(reply, history, SILENT))
}

pub struct Renewal {
    end: String,
    rent: Option<Num>,
    code: Option<String>,
}

/// A code the new lease would strip is Python's.
fn bare(value: &Value) -> Option<String> {
    stripped(0, 50)(value).filter(|code| value.as_str() == Some(code.as_str()))
}

impl Input for Renewal {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            end: fields.get("end_date", dated)?.required()?,
            rent: fields.get("rent_amount", unsigned(18, 2))?.optional(),
            code: fields.get("code", bare)?.optional(),
        })
    }
}

async fn renew(ctx: Ctx, user: Principal, sent: Renewal, mut change: Change) -> Result<Written, Stop> {
    ctx.state.runs_as_shipped("leasing")?;
    let old = locked(&ctx, &user, &mut change).await?;
    if !["active", "notice", "ended"].contains(&old.status.as_str()) {
        return Err(refused(StatusCode::CONFLICT, "Only an active or ended lease can be renewed"));
    }
    let start = date(&old.end_date)?.next_day().ok_or(Stop::Forward("a date out of range"))?;
    if date(&sent.end)? <= start {
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "The renewal must end after it starts"));
    }
    let mut code = sent.code.filter(|code| !code.is_empty()).unwrap_or_else(|| format!("{}-R", old.code));
    let mut n = 1;
    while code_taken(&mut change, &old.project_id.0, &code, "").await? {
        n += 1;
        if n > 100 {
            return Err(Stop::Forward("very many renewals of one code"));
        }
        code = format!("{}-R{n}", old.code);
    }
    if code.chars().count() > 50 {
        return Err(Stop::Forward("a code too long for a new lease"));
    }
    let draft = Draft {
        project: old.project_id.0.clone(),
        code,
        unit_kind: old.unit_kind.clone(),
        unit_ref: old.unit_ref.clone(),
        unit_label: old.unit_label.clone(),
        tenant: old.tenant_contact_id.clone(),
        landlord: old.landlord_legal_entity_id.as_ref().map(|id| id.0.clone()),
        start: start.to_string(),
        end: sent.end,
        rent: sent.rent.map_or_else(|| old.rent_amount.clone(), |rent| rent.to_string()),
        currency: old.currency.clone(),
        frequency: old.frequency.clone(),
        deposit: old.deposit.clone(),
        escalation_kind: old.escalation_kind.clone(),
        escalation_rate: old.escalation_rate.clone(),
        escalation_index: old.escalation_index.clone(),
        every: old.escalation_every_months.into(),
        tax_code: old.tax_code.clone(),
        tax_rate: old.tax_rate.clone(),
        terms_days: old.payment_terms_days.into(),
        break_date: None,
        ext_refs: serde_json::to_value(&old.ext_refs).ok().and_then(|v| v.as_object().cloned()).unwrap_or_default(),
        notes: None,
        renewed_from: Some(old.id.0.clone()),
    };
    let (mut new, created) = add(&mut change, &user, draft).await?;
    new.renewed_from_id = Some(oe_core::stored::Id(old.id.0.clone()));
    let payload = json!({"renewal_id": new.id.0, "renewal_code": new.code});
    let renewal = event(&mut change, &user, &old, "renewal", &today(), payload).await?;
    let reply = Reply::json(&new)?.created();
    Ok(change.done(reply, History::Several(vec![created, renewal]), SILENT))
}
