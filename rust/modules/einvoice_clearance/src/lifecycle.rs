//! What the law of a country asks of a filed document: its deadlines, what may be done with it
//! next and what stands in the way. The mandates come from `mandates.json`, a copy of the country
//! files of the Python server; a test there holds the two equal.

pub mod preview;

use std::{
    collections::{BTreeMap, HashSet},
    sync::LazyLock,
};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    num::Num,
    stored::{Id, Record, Stored, failed},
    text::py_strip,
};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use sqlx::FromRow;
use time::{Date, Duration, OffsetDateTime, PrimitiveDateTime, Time, UtcOffset};

use crate::Document;

static MANDATES: LazyLock<BTreeMap<String, Mandate>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../mandates.json")).expect("mandates.json is checked by a test of the server")
});

const ODD: Stop = Stop::Forward("a stored field read only by Python");

#[derive(Deserialize)]
struct Mandate {
    platform: String,
    label: String,
    identifier_label: String,
    profile_fields: Vec<String>,
    cancellation_window_days: Option<i64>,
    lifecycle: Lifecycle,
}

#[derive(Default, Deserialize)]
#[serde(default)]
struct Lifecycle {
    deadlines: Vec<Limit>,
    cancel: Option<Cancel>,
    hash_chain: Option<Chain>,
    identifier_required: Option<Identifier>,
    network: Option<Value>,
    consolidation: Option<Consolidation>,
}

#[derive(Deserialize)]
struct Limit {
    id: String,
    #[serde(default)]
    applies_to: Vec<String>,
    from: String,
    timezone: Option<String>,
    within_hours: Option<i64>,
    within_days: Option<i64>,
    effective_from: Option<String>,
    condition: Option<Condition>,
    #[serde(default)]
    rule_id: String,
    #[serde(default)]
    message: String,
    warn: bool,
}

/// A setting of the registration held against a bound.
#[derive(Deserialize)]
struct Condition {
    setting: String,
    gte: Option<String>,
    lte: Option<String>,
    until: Option<String>,
}

#[derive(Deserialize)]
struct Cancel {
    allowed: Option<bool>,
    within_hours: Option<i64>,
}

#[derive(Deserialize)]
struct Chain {
    rule_id: String,
    applies_to: Vec<String>,
}

#[derive(Deserialize)]
struct Identifier {
    rule_id: String,
    severity: String,
    after: Vec<String>,
}

#[derive(Deserialize)]
struct Consolidation {
    due_days_after_period: i64,
    due_rule_id: String,
    single_transaction_cap: String,
    cap_rule_id: String,
    cap_effective_from: String,
    cap_relief: Condition,
    #[serde(default)]
    allowed_buyer_types: Vec<String>,
    #[serde(default)]
    excluded_activities: Vec<String>,
}

fn read_day(text: &str) -> Option<Date> {
    oe_core::text::day(text)
}

/// The forms in which the application writes a moment. Python reads a few more.
fn moment(text: &str) -> Option<OffsetDateTime> {
    let day = read_day(text.get(..10)?)?;
    let rest = &text[10..];
    if rest.is_empty() {
        return Some(PrimitiveDateTime::new(day, Time::MIDNIGHT).assume_utc());
    }
    let rest = rest.strip_prefix('T')?;
    let split = rest.find(['Z', '+', '-']).unwrap_or(rest.len());
    let (clock, zone) = rest.split_at(split);
    let pair = |text: &str| -> Option<u8> {
        (text.len() == 2 && text.bytes().all(|byte| byte.is_ascii_digit())).then(|| text.parse().ok()).flatten()
    };
    let (clock, fraction) = clock.split_once('.').unwrap_or((clock, "000000"));
    if fraction.len() != 6 || !fraction.bytes().all(|byte| byte.is_ascii_digit()) {
        return None;
    }
    let mut parts = clock.split(':');
    let (hour, minute) = (pair(parts.next()?)?, pair(parts.next()?)?);
    let second = parts.next().map_or(Some(0), pair)?;
    if parts.next().is_some() {
        return None;
    }
    let time = Time::from_hms_micro(hour, minute, second, fraction.parse().ok()?).ok()?;
    let offset = match zone {
        "" | "Z" => UtcOffset::UTC,
        _ => {
            let sign = if zone.starts_with('-') { -1 } else { 1 };
            let (hours, minutes) = zone[1..].split_once(':')?;
            let (hours, minutes) = (i32::from(pair(hours)?), i32::from(pair(minutes)?));
            if minutes > 59 {
                return None;
            }
            UtcOffset::from_whole_seconds(sign * (hours * 60 + minutes) * 60).ok()?
        }
    };
    Some(PrimitiveDateTime::new(day, time).assume_offset(offset))
}

/// A stored moment, or `None` where there is none.
fn stamp(value: Option<&Value>) -> Result<Option<OffsetDateTime>, Stop> {
    match value {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) if text.is_empty() => Ok(None),
        Some(Value::String(text)) => moment(py_strip(text)).map(Some).ok_or(ODD),
        Some(_) => Err(ODD),
    }
}

/// The text of `datetime.isoformat()`.
fn iso(at: OffsetDateTime) -> String {
    let (hour, minute, second, micro) = at.to_hms_micro();
    let fraction = if micro == 0 { String::new() } else { format!(".{micro:06}") };
    let zone = at.offset().whole_minutes();
    let sign = if zone < 0 { '-' } else { '+' };
    let zone = zone.unsigned_abs();
    format!(
        "{:04}-{:02}-{:02}T{hour:02}:{minute:02}:{second:02}{fraction}{sign}{:02}:{:02}",
        at.year(),
        u8::from(at.month()),
        at.day(),
        zone / 60,
        zone % 60
    )
}

/// A number out of a JSON field, `None` for what Python takes for no number.
fn figure(value: Option<&Value>) -> Result<Option<Num>, Stop> {
    match value {
        Some(Value::String(text)) => Num::read(text),
        Some(Value::Number(number)) if !number.is_f64() => Num::read(&number.to_string()),
        Some(Value::Number(number)) => number.as_f64().map(Num::of_float).transpose(),
        _ => Ok(None),
    }
}

fn bound(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a bound that is no number"))
}

impl Condition {
    fn holds(&self, settings: &Record) -> Result<bool, Stop> {
        let Some(value) = figure(settings.get(&self.setting))? else { return Ok(false) };
        if let Some(least) = &self.gte
            && value.compare(bound(least)?)?.is_lt()
        {
            return Ok(false);
        }
        Ok(match &self.lte {
            Some(most) => value.compare(bound(most)?)?.is_le(),
            None => true,
        })
    }
}

struct Deadline<'a> {
    id: &'a str,
    action: &'static str,
    starts_at: OffsetDateTime,
    due_at: OffsetDateTime,
    rule_id: &'a str,
    message: &'a str,
    warn: bool,
}

#[derive(Serialize)]
struct Shown {
    id: String,
    action: &'static str,
    starts_at: String,
    due_at: String,
    state: &'static str,
    seconds_left: i64,
}

impl Deadline<'_> {
    /// Late, in its last quarter, or neither.
    fn state(&self, now: OffsetDateTime) -> &'static str {
        if now > self.due_at {
            return "overdue";
        }
        let (total, left) = (self.due_at - self.starts_at, self.due_at - now);
        if total > Duration::ZERO && left * 4 <= total { "warning" } else { "ok" }
    }

    fn shown(&self, now: OffsetDateTime) -> Shown {
        Shown {
            id: self.id.to_owned(),
            action: self.action,
            starts_at: iso(self.starts_at),
            due_at: iso(self.due_at),
            state: self.state(now),
            seconds_left: (self.due_at - now).whole_seconds(),
        }
    }
}

/// An empty list stands for every kind.
fn applies(kinds: &[String], kind: &str) -> bool {
    kinds.is_empty() || kinds.iter().any(|known| known == kind)
}

/// The facts of a document that the rules look at.
struct Facts<'a> {
    status: &'a str,
    kind: &'a str,
    number: &'a str,
    invoice_date: &'a str,
    fields: &'a Record,
    settings: &'a Record,
    mode: &'a str,
    previous_hash: &'a str,
    authority_identifier: &'a str,
    period: &'a str,
    submitted_at: Option<OffsetDateTime>,
    cleared_at: Option<OffsetDateTime>,
}

#[derive(Serialize)]
struct Finding {
    rule_id: String,
    severity: String,
    message: String,
    params: Map<String, Value>,
}

fn finding(rule_id: &str, severity: &str, message: String, params: Value) -> Finding {
    let params = if let Value::Object(params) = params { params } else { Map::new() };
    Finding { rule_id: rule_id.to_owned(), severity: severity.to_owned(), message, params }
}

fn is_open(status: &str) -> bool {
    matches!(status, "draft" | "validated" | "queued" | "rejected")
}

fn is_done(status: &str) -> bool {
    matches!(status, "cleared" | "reported" | "delivered")
}

/// The deadlines to send the document, the earliest first.
fn deadlines<'a>(rules: &'a [Limit], facts: &Facts<'_>) -> Result<Vec<Deadline<'a>>, Stop> {
    let mut found = Vec::new();
    for rule in rules {
        if !applies(&rule.applies_to, facts.kind) {
            continue;
        }
        if let Some(condition) = &rule.condition
            && !condition.holds(facts.settings)?
        {
            continue;
        }
        let issued = match stamp(facts.fields.get("issued_at"))? {
            Some(issued) => Some(issued),
            None => stamp(Some(&Value::from(facts.invoice_date)))?,
        };
        let Some(mut start) = issued else { continue };
        let by_day = rule.from == "invoice_date";
        if by_day {
            let zone = match rule.timezone.as_deref() {
                None => start.offset(),
                Some("Asia/Kolkata") => UtcOffset::from_hms(5, 30, 0).map_err(|_| ODD)?,
                Some(_) => return Err(Stop::Forward("a time zone not known here")),
            };
            start = PrimitiveDateTime::new(start.date(), Time::MIDNIGHT).assume_offset(zone);
        }
        if let Some(from) = &rule.effective_from
            && start < moment(from).ok_or(ODD)?
        {
            continue;
        }
        let span = match (rule.within_hours, rule.within_days) {
            (Some(hours), _) => Duration::hours(hours),
            // A term counted from a date ends with its last day.
            (None, Some(days)) => Duration::days(days + i64::from(by_day)),
            (None, None) => continue,
        };
        found.push(Deadline {
            id: &rule.id,
            action: "submit",
            starts_at: start,
            due_at: start.checked_add(span).ok_or(ODD)?,
            rule_id: &rule.rule_id,
            message: &rule.message,
            warn: rule.warn,
        });
    }
    found.sort_by_key(|deadline| deadline.due_at);
    Ok(found)
}

fn cancel_deadline(rule: Option<&Cancel>, facts: &Facts<'_>) -> Option<Deadline<'static>> {
    let rule = rule.filter(|rule| rule.allowed != Some(false))?;
    let hours = rule.within_hours?;
    let start = facts.cleared_at.or(facts.submitted_at)?;
    Some(Deadline {
        id: "cancel",
        action: "cancel",
        starts_at: start,
        due_at: start.checked_add(Duration::hours(hours))?,
        rule_id: "",
        message: "",
        warn: true,
    })
}

/// Hours with one decimal, without a zero at the end.
fn hours(left: Duration) -> Result<String, Stop> {
    let tenths = Num::of_float(left.as_seconds_f64() / 3600.0)?.round_even(1)?.to_string();
    Ok(tenths.trim_end_matches('0').trim_end_matches('.').to_owned())
}

fn late_or_soon(deadline: &Deadline<'_>, number: &str, now: OffsetDateTime) -> Result<Option<Finding>, Stop> {
    let due = iso(deadline.due_at);
    match deadline.state(now) {
        "overdue" => {
            let rule = if deadline.rule_id.is_empty() { "EINV-CORE-004" } else { deadline.rule_id };
            let message = if deadline.message.is_empty() {
                format!("Submission deadline passed on {}; issue a correction instead.", &due[..10])
            } else {
                deadline.message.to_owned()
            };
            Ok(Some(finding(rule, "error", message, json!({ "date": due, "no": number, "deadline": deadline.id }))))
        }
        "warning" if deadline.warn => {
            let left = hours(deadline.due_at - now)?;
            let message = format!("Submission deadline in {left} h for invoice {number}.");
            Ok(Some(finding("EINV-CORE-003", "warning", message, json!({ "n": left, "no": number, "date": due }))))
        }
        _ => Ok(None),
    }
}

struct Receipt {
    number: String,
    date: Date,
    gross: Num,
}

/// `str(value or usual)` of a field that is a text or a whole number.
fn worded(value: Option<&Value>, usual: &str) -> Result<String, Stop> {
    match value {
        None | Some(Value::Null) => Ok(usual.to_owned()),
        Some(Value::String(text)) if text.is_empty() => Ok(usual.to_owned()),
        Some(Value::String(text)) => Ok(text.clone()),
        Some(Value::Number(number)) if number.as_i64() == Some(0) => Ok(usual.to_owned()),
        Some(Value::Number(number)) if !number.is_f64() => Ok(number.to_string()),
        Some(_) => Err(ODD),
    }
}

fn receipts(fields: &Record) -> Result<Vec<Receipt>, Stop> {
    let listed = match fields.get("receipts") {
        None | Some(Value::Null) => return Ok(Vec::new()),
        Some(Value::Array(listed)) => listed,
        Some(_) => return Err(ODD),
    };
    let read = |raw: &Value| {
        let raw = raw.as_object().ok_or(ODD)?;
        let date = raw.get("date").and_then(Value::as_str).and_then(|text| text.get(..10)).and_then(read_day);
        let amount = |name| Num::read(&worded(raw.get(name), "0")?)?.ok_or(ODD);
        Ok(Receipt {
            number: worded(raw.get("number"), "")?,
            date: date.ok_or(ODD)?,
            gross: amount("net")?.plus(amount("tax")?)?,
        })
    };
    listed.iter().map(read).collect()
}

/// The receipts of a document that stands for a whole month, and whether it is on time.
fn consolidated(rule: &Consolidation, facts: &Facts<'_>, today: Date) -> Result<Vec<Finding>, Stop> {
    let period = facts.period;
    let start = Some(period).filter(|period| period.len() == 7).and_then(|period| read_day(&format!("{period}-01")));
    let start = start.ok_or(ODD)?;
    let end = start.replace_day(start.month().length(start.year())).map_err(|_| ODD)?;
    let day = |text: &str| read_day(text).ok_or(ODD);
    let (cap_from, relieved_to) =
        (day(&rule.cap_effective_from)?, rule.cap_relief.until.as_deref().map(day).transpose()?);
    let relieved = rule.cap_relief.holds(facts.settings)?;
    let cap = bound(&rule.single_transaction_cap)?;
    let mut found = Vec::new();
    for receipt in receipts(facts.fields)? {
        let Receipt { number, date, gross } = receipt;
        let capped = date >= cap_from && !(relieved && relieved_to.is_none_or(|last| date <= last));
        if date < start || date > end {
            let message = format!("Consolidated document includes receipt {number} outside period {period}.");
            found.push(finding("EINV-CORE-007", "error", message, json!({ "p": period, "no": number })));
        } else if capped && gross.compare(cap)?.is_gt() {
            let limit = &rule.single_transaction_cap;
            let message = format!("Receipt {number} is {gross} (over {limit}); issue an individual e-invoice.");
            let params = json!({ "no": number, "amt": gross, "cap": limit });
            found.push(finding(&rule.cap_rule_id, "error", message, params));
        }
    }
    let due = end + Duration::days(rule.due_days_after_period);
    if is_open(facts.status) && today > due {
        let message = format!("Consolidated e-invoice for {period} was due by {due}.");
        found.push(finding(&rule.due_rule_id, "error", message, json!({ "month": period, "date": due.to_string() })));
    }
    Ok(found)
}

fn allowed_actions(mandate: &Mandate, facts: &Facts<'_>) -> Vec<&'static str> {
    let mut actions = Vec::new();
    match facts.status {
        "draft" | "rejected" => actions.push("validate"),
        "validated" | "queued" if facts.mode != "export" => actions.push("send"),
        "submitted" => actions.push("check_status"),
        status if is_done(status) => {
            let cancel = mandate.lifecycle.cancel.as_ref();
            let possible = match cancel {
                Some(rule) => rule.allowed != Some(false),
                None => mandate.cancellation_window_days.is_some(),
            };
            actions.push(if possible { "cancel" } else { "correct" });
        }
        _ => {}
    }
    actions.push("download");
    actions
}

/// The deadlines and the findings of a document at this moment.
fn standing(mandate: &Mandate, facts: &Facts<'_>, now: OffsetDateTime) -> Result<(Vec<Shown>, Vec<Finding>), Stop> {
    let rules = &mandate.lifecycle;
    let (mut shown, mut found) = (Vec::new(), Vec::new());
    if is_open(facts.status) {
        for deadline in deadlines(&rules.deadlines, facts)? {
            shown.push(deadline.shown(now));
            found.extend(late_or_soon(&deadline, facts.number, now)?);
        }
    }
    if is_done(facts.status)
        && let Some(deadline) = cancel_deadline(rules.cancel.as_ref(), facts)
    {
        shown.push(deadline.shown(now));
    }
    if let Some(chain) = &rules.hash_chain
        && applies(&chain.applies_to, facts.kind)
        && py_strip(facts.previous_hash).is_empty()
    {
        let message = "Previous invoice hash missing; the hash chain is broken.".to_owned();
        found.push(finding(&chain.rule_id, "error", message, json!({ "no": facts.number })));
    }
    if let Some(rule) = &rules.identifier_required
        && rule.after.iter().any(|status| status == facts.status)
        && facts.authority_identifier.is_empty()
    {
        let message = format!("{} missing; invoice not legally issued.", mandate.identifier_label);
        found.push(finding(&rule.rule_id, &rule.severity, message, json!({ "no": facts.number })));
    }
    if facts.mode == "export" {
        let platform = &mandate.platform;
        let message = format!("Adapter mode is export: file ready, not sent to {platform}.");
        found.push(finding("EINV-CORE-006", "info", message, json!({ "platform": platform })));
    }
    if let Some(rule) = &rules.consolidation
        && facts.kind == "consolidated"
        && !facts.period.is_empty()
    {
        found.extend(consolidated(rule, facts, now.date())?);
    }
    Ok((shown, found))
}

fn mandate(country: &str) -> Option<&'static Mandate> {
    MANDATES.get(&py_strip(country).to_uppercase())
}

/// `status or usual`.
fn or<'a>(text: &'a str, usual: &'a str) -> &'a str {
    if text.is_empty() { usual } else { text }
}

#[derive(FromRow)]
struct Registration {
    country: String,
    mode: String,
    settings: Stored<Record>,
    submitted_at: Option<OffsetDateTime>,
    cleared_at: Option<OffsetDateTime>,
}

#[derive(Serialize)]
struct View<'a> {
    document_id: &'a Id,
    country: &'a str,
    platform: &'a str,
    status: &'a str,
    mode: &'a str,
    document_kind: &'a str,
    identifier_label: &'a str,
    authority_identifier: &'a str,
    deadlines: Vec<Shown>,
    allowed_actions: Vec<&'static str>,
    findings: Vec<Finding>,
    has_consolidation: bool,
}

pub(crate) async fn lifecycle(ctx: Ctx, user: Principal) -> Outcome {
    let document: Document = crate::opened(&ctx, &user).await?;
    ctx.state.runs_as_shipped("einvoice_clearance")?;
    let filed: Registration = sqlx::query_as(
        "SELECT p.country, p.mode, p.settings::text AS settings, d.submitted_at, d.cleared_at \
         FROM oe_einvoice_clearance_document d JOIN oe_einvoice_clearance_profile p ON p.id = d.profile_id \
         WHERE d.id = $1",
    )
    .bind(&document.id.0)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    let mandate = mandate(&filed.country).ok_or(Stop::Forward("Python words this refusal"))?;
    let facts = Facts {
        status: or(&document.status, "draft"),
        kind: or(&document.document_kind, "standard"),
        number: &document.invoice_number,
        invoice_date: &document.invoice_date,
        fields: &document.country_fields.0,
        settings: &filed.settings.0,
        mode: &filed.mode,
        previous_hash: &document.previous_hash,
        authority_identifier: &document.authority_identifier,
        period: &document.period,
        submitted_at: filed.submitted_at,
        cleared_at: filed.cleared_at,
    };
    let (deadlines, findings) = standing(mandate, &facts, OffsetDateTime::now_utc())?;
    Reply::json(&View {
        document_id: &document.id,
        country: &document.country,
        platform: &mandate.platform,
        status: &document.status,
        mode: &filed.mode,
        document_kind: facts.kind,
        identifier_label: &mandate.identifier_label,
        authority_identifier: &document.authority_identifier,
        deadlines,
        allowed_actions: allowed_actions(mandate, &facts),
        findings,
        has_consolidation: mandate.lifecycle.consolidation.is_some(),
    })
}

const OVERVIEW: &str = "SELECT d.id, d.invoice_id, d.invoice_number, d.invoice_date, d.currency_code, \
     d.total_amount::text AS total_amount, d.country, d.status, d.authority_identifier, d.document_kind, \
     d.previous_hash, d.period, d.country_fields::text AS fields, d.submitted_at, d.cleared_at, \
     p.country AS registered, p.mode, p.settings::text AS settings \
     FROM (SELECT * FROM oe_einvoice_clearance_document WHERE project_id = $1 ORDER BY created_at DESC LIMIT 1000) d \
     JOIN oe_einvoice_clearance_profile p ON p.id = d.profile_id ORDER BY d.created_at DESC";

#[derive(FromRow)]
struct Filed {
    id: Id,
    invoice_id: Option<Id>,
    invoice_number: String,
    invoice_date: String,
    currency_code: String,
    total_amount: String,
    country: String,
    status: String,
    authority_identifier: String,
    document_kind: String,
    previous_hash: String,
    period: String,
    fields: Stored<Record>,
    submitted_at: Option<OffsetDateTime>,
    cleared_at: Option<OffsetDateTime>,
    registered: String,
    mode: String,
    settings: Stored<Record>,
}

#[derive(Serialize)]
struct Row {
    id: Id,
    invoice_id: Option<Id>,
    invoice_number: String,
    invoice_date: String,
    buyer_name: String,
    currency_code: String,
    total_amount: String,
    country: String,
    status: String,
    document_kind: String,
    deadline: Option<Shown>,
    blocking: usize,
}

/// The documents of a project, those with the nearest deadline first.
pub(crate) async fn overview(ctx: Ctx, _: Principal) -> Outcome {
    let filed: Vec<Filed> = sqlx::query_as(OVERVIEW).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    let now = OffsetDateTime::now_utc();
    let mut rows = Vec::with_capacity(filed.len());
    for of in filed {
        let Some(mandate) = mandate(&of.registered) else { continue };
        let facts = Facts {
            status: or(&of.status, "draft"),
            kind: or(&of.document_kind, "standard"),
            number: &of.invoice_number,
            invoice_date: &of.invoice_date,
            fields: &of.fields.0,
            settings: &of.settings.0,
            mode: &of.mode,
            previous_hash: &of.previous_hash,
            authority_identifier: &of.authority_identifier,
            period: &of.period,
            submitted_at: of.submitted_at,
            cleared_at: of.cleared_at,
        };
        let (deadlines, findings) = standing(mandate, &facts, now)?;
        let buyer_name = match facts.fields.get("buyer_name") {
            None | Some(Value::Null) => String::new(),
            Some(Value::String(name)) => name.clone(),
            Some(_) => return Err(ODD),
        };
        rows.push(Row {
            buyer_name,
            document_kind: facts.kind.to_owned(),
            deadline: deadlines.into_iter().min_by(|a, b| a.due_at.cmp(&b.due_at)),
            blocking: findings.iter().filter(|finding| finding.severity == "error").count(),
            id: of.id,
            invoice_id: of.invoice_id,
            invoice_number: of.invoice_number,
            invoice_date: of.invoice_date,
            currency_code: of.currency_code,
            total_amount: of.total_amount,
            country: of.country,
            status: of.status,
        });
    }
    let due = |row: &Row| row.deadline.as_ref().map_or("9999", |deadline| &deadline.due_at).to_owned();
    rows.sort_by_cached_key(|row| (due(row), row.invoice_number.clone()));
    Reply::json(&rows)
}

#[derive(FromRow)]
struct Registered {
    id: Id,
    country: String,
    mode: String,
    tax_registration_id: String,
    network_participant_id: String,
    certificate_reference: String,
}

#[derive(Serialize)]
struct Setup {
    country: String,
    platform: &'static str,
    label: &'static str,
    profile_id: Id,
    mode: String,
    ready: bool,
    missing: Vec<&'static str>,
    has_consolidation: bool,
}

/// The first active registration of each country and what it still lacks.
pub(crate) async fn setup(ctx: Ctx, _: Principal) -> Outcome {
    let registered: Vec<Registered> = sqlx::query_as(
        "SELECT p.id, p.country, p.mode, p.tax_registration_id, p.network_participant_id, p.certificate_reference \
         FROM oe_einvoice_clearance_profile p WHERE p.is_active ORDER BY p.country, p.company_key",
    )
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut seen = HashSet::new();
    let mut rows = Vec::new();
    for profile in registered {
        let Some(mandate) = mandate(&profile.country) else { continue };
        if !seen.insert(profile.country.clone()) {
            continue;
        }
        let mut missing = Vec::new();
        for name in &mandate.profile_fields {
            let value = match name.as_str() {
                "tax_registration_id" => &profile.tax_registration_id,
                "network_participant_id" => &profile.network_participant_id,
                "certificate_reference" => &profile.certificate_reference,
                _ => return Err(Stop::Forward("a field of a registration not known here")),
            };
            if py_strip(value).is_empty() {
                missing.push(name.as_str());
            }
        }
        if mandate.lifecycle.network.is_some() && profile.network_participant_id.is_empty() {
            missing.push("network_participant_id");
        }
        rows.push(Setup {
            country: profile.country,
            platform: &mandate.platform,
            label: &mandate.label,
            profile_id: profile.id,
            mode: profile.mode,
            ready: missing.is_empty(),
            missing,
            has_consolidation: mandate.lifecycle.consolidation.is_some(),
        });
    }
    Reply::json(&rows)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_mandate_is_read() {
        assert!(MANDATES.len() >= 28);
        for (country, mandate) in MANDATES.iter() {
            for rule in &mandate.lifecycle.deadlines {
                assert!(matches!(rule.from.as_str(), "issued" | "invoice_date"), "{country}");
            }
        }
    }

    #[test]
    fn a_moment_is_written_as_it_was_read() {
        for text in ["2026-06-01T10:00:00+05:30", "2026-06-01T10:00:00.000120-03:00", "2026-12-31T00:00:00+00:00"] {
            assert_eq!(moment(text).map(iso).as_deref(), Some(text));
        }
        assert_eq!(moment("2026-06-01T10:00Z").map(iso).as_deref(), Some("2026-06-01T10:00:00+00:00"));
        assert_eq!(moment("2026-06-01").map(iso).as_deref(), Some("2026-06-01T00:00:00+00:00"));
        for text in ["", "20260601", "2026-06-01 10:00", "2026-06-01T10", "2026-06-01T10:00:00.12", "2026-02-30"] {
            assert_eq!(moment(text), None, "{text}");
        }
    }

    #[test]
    fn hours_lose_the_zero_at_the_end() {
        let left = |minutes| hours(Duration::minutes(minutes)).unwrap();
        assert_eq!((left(90), left(120), left(1200), left(1)), ("1.5".into(), "2".into(), "20".into(), "0".into()));
    }
}
