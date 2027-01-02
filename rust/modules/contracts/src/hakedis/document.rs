//! The certificate of one stored document: `hakedis_document.py`.
//!
//! A certified certificate is read back from its frozen row. Any other is computed from the document,
//! what was entered for it and its stored taxes.

use std::{collections::HashMap, io::ErrorKind, path::Path, sync::Arc};

use http::StatusCode;
use oe_core::{
    Ctx, Refusal, Stop, files,
    json::truthy,
    num::{Num, Plain},
    stored::failed,
    text::{day, py_strip},
    write::new_id,
};
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};
use time::Date;

use super::{
    calc::{
        Certificate, Figures, Input, Manual, Notes, Party, Status, SummaryLine, WorkLine, WorkRow, compute,
        expected_bases, totals,
    },
    layout::{CHOICES, Choice, LineDef, Settings, Table, Words, has_layout, languages, resolve},
    print::{Formats, Printer},
    rules,
    taxes::{self, Decimals, RateRow, Rates, State},
};

const DOCUMENT: &str = "@document";
const SNAPSHOT: Stop = Stop::Forward("a frozen certificate in a shape this server does not read");

/// A document counted before this one.
#[derive(Debug, Clone)]
pub struct Prior {
    pub id: String,
    pub reference: String,
    /// It can no longer change in its own workflow.
    pub settled: bool,
}

/// What a stored document tells its certificate. Nothing here is computed from other fields.
#[derive(Debug, Clone)]
pub struct Source {
    pub kind: &'static str,
    pub id: String,
    pub project: String,
    pub reference: String,
    pub status: String,
    pub editable: bool,
    /// In capitals.
    pub country: String,
    pub subdivision: Option<String>,
    pub currency: String,
    pub flavour: String,
    /// Its place in billing order, from 1.
    pub position: i64,
    pub period_start: Option<Date>,
    pub period_end: Option<Date>,
    pub tax_date: Option<Date>,
    pub project_name: String,
    pub contract_number: String,
    pub contract_title: String,
    pub employer: Party,
    pub contractor: Party,
    pub lines: Vec<WorkLine>,
    pub retention_percent: Option<Num>,
    pub terms: Map<String, Value>,
    pub direction: &'static str,
    /// Oldest first.
    pub prior: Vec<Prior>,
    pub contract_value: Option<Num>,
    pub contract_start: Option<Date>,
    pub contract_end: Option<Date>,
    pub stored_retention: Option<Num>,
}

/// The tables Python exports for the certificate.
pub struct Kit {
    pub table: Arc<Table>,
    pub formats: Arc<Formats>,
    pub rates: Arc<Rates>,
    pub decimals: Arc<Decimals>,
}

impl Kit {
    pub fn of(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self {
            table: ctx.registry(Table::FILE)?,
            formats: ctx.registry(Formats::FILE)?,
            rates: ctx.registry(Rates::FILE)?,
            decimals: ctx.registry(Decimals::FILE)?,
        })
    }
}

/// What the screen is told about the taxes.
#[derive(Debug, Clone)]
pub struct TaxView {
    pub stored: bool,
    pub status: String,
    pub stale: bool,
    pub net: Option<Num>,
    pub stamp_base: Option<Num>,
    pub vat_rate: Option<Num>,
    pub date: Option<Date>,
    pub direction: String,
    pub choices: Vec<(String, Choice)>,
    pub designated: Option<bool>,
    pub work_value: Option<Num>,
    pub work_note: String,
}

/// What the frozen certificate before this one says.
#[derive(Debug, Clone, Default)]
pub struct Before {
    pub total: Option<Num>,
    pub work: Option<Num>,
}

pub struct Document {
    pub certificate: Certificate,
    pub settings: Settings,
    pub frozen: bool,
    pub frozen_at: String,
    pub taxes: TaxView,
    pub issued: Option<Date>,
    pub carried: Option<Num>,
    pub before: Option<Before>,
    pub entered: Vec<(String, Manual)>,
}

pub(super) fn refuse(status: StatusCode, error: &str, message: impl Into<String>) -> Stop {
    Refusal::new(status, json!({"error": error, "message": message.into()})).into()
}

/// The answer for a contract that has no certificate.
#[must_use]
pub fn not_available() -> Stop {
    let message = "The payment certificate is not available for this contract.";
    refuse(StatusCode::NOT_FOUND, "hakedis_not_available", message)
}

fn plain(value: Option<Num>) -> Option<Plain> {
    value.map(Plain)
}

fn iso(value: Option<Date>) -> Option<String> {
    value.map(|day| day.to_string())
}

/// `" ".join(text.split())`
fn one_line(text: &str) -> String {
    let space = |c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c);
    text.split(space).filter(|word| !word.is_empty()).collect::<Vec<_>>().join(" ")
}

/// An address stored as text or as an object, on one line.
pub fn address_line(value: &Value) -> Result<String, Stop> {
    const KNOWN: [&str; 10] =
        ["line1", "street", "address", "line2", "district", "postal_code", "zip", "city", "state", "country"];
    let fields = match value {
        Value::String(text) => return Ok(one_line(text)),
        Value::Object(fields) => fields,
        _ => return Ok(String::new()),
    };
    let mut parts = Vec::new();
    for name in KNOWN {
        match fields.get(name) {
            None | Some(Value::Null) => {}
            Some(Value::String(text)) if text.is_empty() => {}
            Some(Value::String(text)) => parts.push(py_strip(text).to_owned()),
            Some(Value::Number(number)) if !number.is_f64() => parts.push(number.to_string()),
            Some(_) => return Err(Stop::Forward("an address of other values than texts")),
        }
    }
    if parts.is_empty() {
        parts.extend(fields.values().filter_map(Value::as_str).map(|text| py_strip(text).to_owned()));
    }
    parts.retain(|part| !part.is_empty());
    Ok(parts.join(", "))
}

/// The first characters of a text without blanks at its end.
fn capped(text: &str, most: usize) -> String {
    text.chars().take(most).collect::<String>().trim_end().to_owned()
}

fn profile_line(text: &str) -> String {
    let blank = |c: char| if c.is_control() || matches!(c, '\u{2028}' | '\u{2029}') { ' ' } else { c };
    one_line(&text.chars().map(blank).collect::<String>())
}

/// The company that runs this installation, from its stored profile.
pub fn own_company(ctx: &Ctx) -> Result<Party, Stop> {
    let path = Path::new(&files::storage(ctx)?.data_dir).join("company_profile.json");
    let stored = match std::fs::read_to_string(path) {
        Ok(stored) => stored,
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(Party::default()),
        Err(_) => return Err(Stop::Forward("a company profile that cannot be read")),
    };
    let profile: Map<String, Value> =
        serde_json::from_str(&stored).map_err(|_| Stop::Forward("a company profile in another form"))?;
    Ok(company(&profile))
}

fn company(profile: &Map<String, Value>) -> Party {
    let text = |name: &str| profile.get(name).and_then(Value::as_str).unwrap_or_default();
    let ends = ['\n', '\r', '\u{b}', '\u{c}', '\u{1c}', '\u{1d}', '\u{1e}', '\u{85}', '\u{2028}', '\u{2029}'];
    let address: Vec<String> =
        text("address").split(ends).map(profile_line).filter(|line| !line.is_empty()).take(3).collect();
    Party {
        name: capped(&profile_line(text("legal_name")), 120),
        tax_number: capped(&profile_line(text("registration_line")), 160),
        tax_office: String::new(),
        address: one_line(&capped(&address.join("\n"), 240)),
    }
}

/// The configuration of the contract, or the 404 of one without a certificate.
pub fn settings_for(kit: &Kit, source: &Source) -> Result<Settings, Stop> {
    if !has_layout(&kit.table, &source.country, &source.terms) {
        return Err(not_available());
    }
    resolve(&kit.table, &source.country, &source.terms)
}

/// The line that prints the total of the certificate before this one.
pub(super) fn previous_line(layout: &[LineDef]) -> Option<&LineDef> {
    layout.iter().find(|line| {
        line.op == "input" && line.operands.first().is_some_and(|operand| operand == "previous_certified_total")
    })
}

/// The amount the next certificate starts from: what the previous total is taken off.
fn carried(certificate: &Certificate) -> Option<Num> {
    let layout = &certificate.input.layout;
    let previous = previous_line(layout)?;
    let line = layout
        .iter()
        .find(|line| line.op == "difference" && line.operands.iter().skip(1).any(|key| *key == previous.key))?;
    certificate.line(&line.operands[0])?.value()
}

/// The condition each computed tax is subject to, in one language.
fn conditions(
    rows: &[RateRow],
    figures: &Figures,
    layout: &[LineDef],
    on: Option<Date>,
    language: &str,
) -> Vec<(String, String)> {
    let mut found = Vec::new();
    for line in layout.iter().filter(|line| line.op == "tax") {
        let Some(figure) = figures.get(&line.tax_kind) else { continue };
        if figure.code.is_empty() || figure.status != Status::Value {
            continue;
        }
        let row = rows.iter().find(|row| row.code == figure.code && on.is_none_or(|on| row.in_force(on)));
        if let Some(text) = row.and_then(|row| row.conditions.get(language)).filter(|text| !text.is_empty()) {
            found.push((line.key.clone(), text.clone()));
        }
    }
    found
}

#[derive(FromRow)]
struct Entry {
    key: String,
    status: String,
    amount: Option<Num>,
    pct: Option<Num>,
    note: String,
    basis: String,
}

const ENTRIES: &str = "\
    SELECT line_key AS key, calc_status AS status, amount::text AS amount, pct::text AS pct, note, \
           basis::text AS basis \
      FROM oe_contracts_certificate_line WHERE source_kind = $1 AND source_id = $2 AND NOT frozen";

/// What was entered for a document and not frozen yet.
async fn entries(db: &mut PgConnection, source: &Source) -> Result<Vec<Entry>, Stop> {
    sqlx::query_as(ENTRIES).bind(source.kind).bind(&source.id).fetch_all(db).await.map_err(failed)
}

/// An amount and the fields next to it.
type Snapshot = (Option<Num>, Map<String, Value>);

/// The frozen row of a whole document: the amount it hands on and everything it is printed from.
async fn snapshot(db: &mut PgConnection, kind: &str, id: &str) -> Result<Option<Snapshot>, Stop> {
    let row: Option<(Option<Num>, String)> = sqlx::query_as(
        "SELECT amount::text, basis::text FROM oe_contracts_certificate_line \
          WHERE source_kind = $1 AND source_id = $2 AND line_key = $3 AND frozen",
    )
    .bind(kind)
    .bind(id)
    .bind(DOCUMENT)
    .fetch_optional(db)
    .await
    .map_err(failed)?;
    row.map(|(amount, basis)| Ok((amount, serde_json::from_str(&basis).map_err(|_| SNAPSHOT)?))).transpose()
}

/// Whether the certificate of a document is certified and frozen.
pub(super) async fn is_frozen(db: &mut PgConnection, kind: &str, id: &str) -> Result<bool, Stop> {
    Ok(snapshot(db, kind, id).await?.is_some())
}

/// The total before this certificate, or why it is not known.
struct Opening {
    total: Option<Num>,
    reason: &'static str,
    params: Notes,
    before: Option<Before>,
}

async fn opening(db: &mut PgConnection, source: &Source, stated: Option<Num>) -> Result<Opening, Stop> {
    let known =
        |total| Opening { total: Some(total), reason: "previous_unknown", params: Notes::default(), before: None };
    let held = |reason, params| Opening { total: None, reason, params, before: None };
    let Some(last) = source.prior.last() else { return Ok(known(stated.unwrap_or(Num::ZERO))) };
    if let Some((total, frozen)) = snapshot(db, source.kind, &last.id).await? {
        let before = Before { total, work: number(frozen.get("work_cumulative"))? };
        return Ok(Opening { total, before: Some(before), ..held("previous_unknown", Notes::default()) });
    }
    Ok(match stated {
        Some(stated) if last.settled => known(stated),
        _ if last.settled => held("previous_unknown", Notes::default()),
        _ => held("previous_not_certified", Notes::of(&[("number", &last.reference)])),
    })
}

/// Why stored taxes no longer belong to the document.
fn outdated(
    state: &State,
    net: Option<Num>,
    stamp_base: Option<Num>,
    date: Option<Date>,
    vat_rate: Option<Num>,
) -> Result<Option<Figures>, Stop> {
    let stale = |stored: Num, expected: Num| {
        let (stored, expected) = (Plain(stored).to_string(), Plain(expected).to_string());
        Ok(Some(Figures::held("taxes_stale", &[("stored", &stored), ("expected", &expected)])))
    };
    let old = || Ok(Some(Figures::held("taxes_outdated", &[])));
    if let Some(net) = net
        && state.net.compare(net)?.is_ne()
    {
        return stale(state.net, net);
    }
    let stamped = state.choices.iter().any(|(kind, choice)| *kind == "stamp_duty" && choice.state == "selected");
    if let Some(expected) = stamp_base.filter(|_| stamped) {
        let Some(stored) = state.stamp_base.or_else(|| state.stamp_same.then_some(state.net)) else { return old() };
        if stored.compare(expected)?.is_ne() {
            return stale(stored, expected);
        }
    }
    if state.status == "draft" {
        let same_rate = match (state.vat_rate, vat_rate) {
            (Some(stored), Some(now)) => stored.compare(now)?.is_eq(),
            (stored, now) => stored.is_none() && now.is_none(),
        };
        if date.is_some_and(|date| date != state.date) || !same_rate {
            return old();
        }
    }
    Ok(None)
}

/// A reference that is a number is the number of the certificate.
fn certificate_number(source: &Source) -> Result<i64, Stop> {
    let reference = py_strip(&source.reference);
    if reference.is_empty() || !reference.chars().all(char::is_numeric) {
        return Ok(source.position);
    }
    reference.parse().map_err(|_| Stop::Forward("a certificate number in other digits"))
}

/// Everything of the input that the taxes do not change.
fn input(
    kit: &Kit,
    source: &Source,
    settings: &Settings,
    entered: &[(String, Manual)],
    opening: &Opening,
    is_final: bool,
) -> Result<Input, Stop> {
    let period_end = source.period_end.ok_or_else(|| {
        let message =
            "The document does not say when its period ends. State the period before opening the certificate.";
        refuse(StatusCode::CONFLICT, "hakedis_period_missing", message)
    })?;
    let unless = |note: &str, pct: Option<Num>| {
        let status = if pct.is_none() { Status::NotApplicable } else { Status::Value };
        Manual { status, amount: None, pct, note: note.to_owned() }
    };
    let mut manual: Vec<(String, Manual)> =
        settings.not_applicable.iter().map(|(key, reason)| (key.clone(), unless(reason, None))).collect();
    let recovery = settings.advance_recovery_pct.map(|pct| ("advance_recovery".to_owned(), unless("", Some(pct))));
    let by_hand = |key: &str| settings.layout.iter().any(|line| line.op == "manual" && line.key == key);
    for (key, entry) in recovery.into_iter().chain(entered.iter().filter(|(key, _)| by_hand(key)).cloned()) {
        match manual.iter_mut().find(|(known, _)| *known == key) {
            Some((_, old)) => *old = entry,
            None => manual.push((key, entry)),
        }
    }
    Ok(Input {
        flavour: source.flavour.clone(),
        number: certificate_number(source)?,
        is_final,
        period_start: source.period_start.unwrap_or(period_end),
        period_end,
        currency: source.currency.clone(),
        places: kit.decimals.or_two(&source.currency),
        country: source.country.clone(),
        project_name: source.project_name.clone(),
        contract_number: source.contract_number.clone(),
        contract_title: source.contract_title.clone(),
        employer: source.employer.clone(),
        contractor: source.contractor.clone(),
        lines: source.lines.clone(),
        previous_total: opening.total,
        previous_reason: opening.reason.to_owned(),
        previous_params: opening.params.clone(),
        manual,
        retention_pct: match settings.retention_source.as_str() {
            "fixed" => settings.retention_pct,
            "none" => None,
            _ => source.retention_percent,
        },
        taxes: None,
        layout: settings.layout.clone(),
        signature_roles: settings.signature_roles.clone(),
        conditions: Vec::new(),
        tax_status: String::new(),
    })
}

/// The certificate of one stored document. `language` is the one a condition of a tax is printed in.
pub async fn build(kit: &Kit, db: &mut PgConnection, source: &Source, language: &str) -> Result<Document, Stop> {
    if let Some((amount, frozen)) = snapshot(db, source.kind, &source.id).await? {
        return thaw(kit, source, &frozen, amount, language);
    }
    let settings = settings_for(kit, source)?;
    let (mut entered, mut is_final) = (Vec::new(), false);
    for entry in entries(db, source).await? {
        if entry.key == "@options" {
            let options: Map<String, Value> = serde_json::from_str(&entry.basis).map_err(|_| SNAPSHOT)?;
            is_final = options.get("is_final").is_some_and(truthy);
        } else if !entry.key.starts_with('@') {
            let status = Status::read(&entry.status).unwrap_or(Status::Held);
            entered.push((entry.key, Manual { status, amount: entry.amount, pct: entry.pct, note: entry.note }));
        }
    }
    let previous = previous_line(&settings.layout);
    let stated = entered.iter().find(|(key, _)| previous.is_some_and(|line| line.key == *key));
    let stated = stated.filter(|(_, entry)| entry.status == Status::Value).and_then(|(_, entry)| entry.amount);
    let opening = opening(db, source, stated).await?;
    let mut input = input(kit, source, &settings, &entered, &opening, is_final)?;

    let bases = expected_bases(&input)?;
    let base = |kind: &str| bases.iter().find(|(known, _)| known == kind).map(|(_, base)| *base);
    let net = base("vat_computed").or_else(|| base("income_withheld")).flatten();
    let stamp_base = base("stamp_duty").flatten();
    let state = taxes::stored(db, &kit.decimals, source.kind, &source.id).await?;
    let vat_rate = match source.tax_date {
        Some(on) => {
            let place = source.subdivision.as_deref();
            let rate = oe_mod_i18n_foundation::combined_rate(db, &source.country, place, &on.to_string()).await?;
            rate.map(|rate| Num::read(&rate)).transpose()?.flatten()
        }
        None => None,
    };

    let mut stale = false;
    let (figures, status) = match &state {
        None => (Figures::held("taxes_not_stored", &[]), String::new()),
        Some(state) => {
            let held = outdated(state, net, stamp_base, source.tax_date, vat_rate)?;
            stale = held.is_some();
            let status =
                if ["draft", "confirmed"].contains(&state.status.as_str()) { state.status.as_str() } else { "" };
            (held.unwrap_or_else(|| state.figures.clone()), status.to_owned())
        }
    };
    if !stale {
        input.conditions =
            conditions(kit.rates.of(&source.country), &figures, &settings.layout, source.tax_date, language);
    }
    input.taxes = Some(figures);
    input.tax_status.clone_from(&status);
    let certificate = compute(input)?;

    let choice = |kind: &str| {
        let stored = state.as_ref().and_then(|state| state.choices.iter().find(|(known, _)| *known == kind));
        (kind.to_owned(), stored.map_or_else(|| settings.tax_choice(kind), |(_, choice)| choice.clone()))
    };
    let view = TaxView {
        stored: state.is_some(),
        status,
        stale,
        net,
        stamp_base,
        vat_rate,
        date: source.tax_date,
        direction: source.direction.to_owned(),
        choices: CHOICES.into_iter().map(choice).collect(),
        designated: state.as_ref().and_then(|state| state.designated),
        work_value: state.as_ref().and_then(|state| state.work_value),
        work_note: state.map(|state| state.work_note).unwrap_or_default(),
    };
    Ok(Document {
        carried: carried(&certificate),
        certificate,
        settings,
        frozen: false,
        frozen_at: String::new(),
        taxes: view,
        issued: source.tax_date,
        before: opening.before,
        entered,
    })
}

// What a frozen row holds was written by Python in one shape; any other is left to it.

/// `str(value or "")`
fn text(value: Option<&Value>) -> Result<String, Stop> {
    match value {
        None | Some(Value::Null) => Ok(String::new()),
        Some(Value::String(text)) => Ok(text.clone()),
        Some(_) => Err(SNAPSHOT),
    }
}

fn number(value: Option<&Value>) -> Result<Option<Num>, Stop> {
    let text = text(value)?;
    if text.is_empty() { Ok(None) } else { Num::read(&text)?.map(Some).ok_or(SNAPSHOT) }
}

fn date(value: Option<&Value>) -> Result<Option<Date>, Stop> {
    let text = text(value)?;
    if text.is_empty() { Ok(None) } else { day(&text).map(Some).ok_or(SNAPSHOT) }
}

fn flag(value: Option<&Value>) -> bool {
    value.is_some_and(truthy)
}

/// `dict(value or {})`
fn fields(value: Option<&Value>) -> Result<Vec<(&String, &Value)>, Stop> {
    match value {
        None | Some(Value::Null) => Ok(Vec::new()),
        Some(Value::Object(fields)) => Ok(fields.iter().collect()),
        Some(_) => Err(SNAPSHOT),
    }
}

fn items(value: Option<&Value>) -> Result<&[Value], Stop> {
    match value {
        None | Some(Value::Null) => Ok(&[]),
        Some(value) => value.as_array().map(Vec::as_slice).ok_or(SNAPSHOT),
    }
}

fn texts(value: Option<&Value>) -> Result<Vec<String>, Stop> {
    items(value)?.iter().map(|item| text(Some(item))).collect()
}

fn whole(value: Option<&Value>, other: i64) -> Result<i64, Stop> {
    match value {
        None | Some(Value::Null) => Ok(other),
        Some(value) => value.as_i64().map(|number| if number == 0 { other } else { number }).ok_or(SNAPSHOT),
    }
}

fn status(value: Option<&Value>, other: Status) -> Result<Status, Stop> {
    let text = text(value)?;
    if text.is_empty() { Ok(other) } else { Status::read(&text).ok_or(SNAPSHOT) }
}

fn party(value: Option<&Value>) -> Result<Party, Stop> {
    let value = value.ok_or(SNAPSHOT)?;
    Ok(Party {
        name: text(value.get("name"))?,
        tax_number: text(value.get("tax_number"))?,
        tax_office: text(value.get("tax_office"))?,
        address: text(value.get("address"))?,
    })
}

fn frozen_row(item: &Value, at: i64) -> Result<WorkRow, Stop> {
    let given = |name: &str| number(item.get("input").and_then(|given| given.get(name)));
    let result = |name: &str| number(item.get("result").and_then(|result| result.get(name)));
    Ok(WorkRow {
        line: WorkLine {
            code: text(item.get("code"))?,
            description: text(item.get("description"))?,
            unit: text(item.get("unit"))?,
            section: text(item.get("section"))?,
            contract_quantity: given("contract_quantity")?,
            previous_quantity: given("previous_quantity")?,
            period_quantity: given("period_quantity")?,
            unit_price: given("unit_price")?,
            contract_amount: given("contract_amount")?,
            weight_pct: given("weight_pct")?,
            previous_pct: given("previous_pct")?,
            period_pct: given("period_pct")?,
            stated_previous_amount: given("stated_previous_amount")?,
            stated_period_amount: given("stated_period_amount")?,
        },
        index: whole(item.get("index"), at)?,
        held: match status(item.get("status"), Status::Value)? {
            Status::Value => false,
            Status::Held => true,
            Status::NotApplicable => return Err(SNAPSHOT),
        },
        previous_quantity: result("previous_quantity")?,
        period_quantity: result("period_quantity")?,
        cumulative_quantity: result("cumulative_quantity")?,
        previous_pct: result("previous_pct")?,
        period_pct: result("period_pct")?,
        cumulative_pct: result("cumulative_pct")?,
        contract_amount: result("contract_amount")?,
        previous_amount: result("previous_amount")?,
        period_amount: result("period_amount")?,
        cumulative_amount: result("cumulative_amount")?,
        over_measured: flag(item.get("over_measured")),
        computed_cumulative_amount: result("computed_cumulative_amount")?,
    })
}

/// A certified document, rebuilt from its frozen row without computing anything.
#[allow(clippy::too_many_lines)]
fn thaw(
    kit: &Kit,
    source: &Source,
    frozen: &Map<String, Value>,
    amount: Option<Num>,
    language: &str,
) -> Result<Document, Stop> {
    let or = |text: String, other: &str| if text.is_empty() { other.to_owned() } else { text };
    let raw = frozen.get("input").ok_or(SNAPSHOT)?;
    let mut layout = Vec::new();
    for item in items(raw.get("layout"))? {
        layout.push(LineDef {
            key: text(item.get("key"))?,
            letter: text(item.get("letter"))?,
            op: text(item.get("op"))?,
            operands: texts(item.get("operands"))?,
            sign: whole(item.get("sign"), 1)?,
            tax_kind: text(item.get("tax_kind"))?,
            section: text(item.get("section"))?,
        });
    }
    let chosen = fields(frozen.get("conditions").and_then(|conditions| conditions.get(language)))?;
    let chosen =
        chosen.into_iter().map(|(key, said)| Ok((key.clone(), text(Some(said))?))).collect::<Result<Vec<_>, Stop>>()?;
    let mut rows = Vec::new();
    for (item, at) in items(frozen.get("work_lines"))?.iter().zip(1..) {
        rows.push(frozen_row(item, at)?);
    }
    let mut summary = Vec::new();
    for item in items(frozen.get("summary"))? {
        let key = text(item.get("key"))?;
        let mut basis = Notes::default();
        for (name, value) in fields(item.get("basis"))? {
            basis.set(name, value.as_str().ok_or(SNAPSHOT)?);
        }
        if let Some((_, condition)) = chosen.iter().find(|(known, _)| *known == key) {
            basis.set("conditions", condition.as_str());
        }
        if !layout.iter().any(|line| line.key == key) {
            return Err(SNAPSHOT);
        }
        summary.push(SummaryLine {
            key,
            letter: text(item.get("letter"))?,
            status: status(item.get("status"), Status::Held)?,
            amount: number(item.get("amount"))?,
            basis,
            section: text(item.get("section"))?,
        });
    }
    if !summary.iter().any(|line| line.key == "payable") {
        return Err(SNAPSHOT);
    }
    let mut manual = Vec::new();
    for (key, entry) in fields(raw.get("manual_lines"))? {
        let entry = Manual {
            status: status(entry.get("status"), Status::Held)?,
            amount: number(entry.get("amount"))?,
            pct: number(entry.get("pct"))?,
            note: text(entry.get("note"))?,
        };
        manual.push((key.clone(), entry));
    }
    let period_end = date(raw.get("period_end"))?.or(source.period_end).ok_or(SNAPSHOT)?;
    let currency = or(text(raw.get("currency"))?, &source.currency);
    let signature_roles = texts(raw.get("signature_roles"))?;
    let input = Input {
        flavour: or(text(raw.get("flavour"))?, &source.flavour),
        number: whole(raw.get("certificate_number"), source.position)?,
        is_final: flag(raw.get("is_final")),
        period_start: date(raw.get("period_start"))?.unwrap_or(period_end),
        period_end,
        places: kit.decimals.or_two(&currency),
        currency,
        country: or(text(raw.get("country_code"))?, &source.country),
        project_name: text(raw.get("project_name"))?,
        contract_number: text(raw.get("contract_number"))?,
        contract_title: text(raw.get("contract_title"))?,
        employer: party(raw.get("employer"))?,
        contractor: party(raw.get("contractor"))?,
        lines: Vec::new(),
        previous_total: number(raw.get("previous_certified_total"))?,
        previous_reason: "previous_unknown".to_owned(),
        previous_params: Notes::default(),
        manual: manual.clone(),
        retention_pct: number(raw.get("retention_pct"))?,
        taxes: None,
        layout: layout.clone(),
        signature_roles: signature_roles.clone(),
        conditions: chosen,
        tax_status: text(raw.get("tax_status"))?,
    };

    let stored = frozen.get("settings").ok_or(SNAPSHOT)?;
    let mut settings = Settings {
        layout,
        retention_source: or(text(stored.get("retention_source"))?, "contract"),
        retention_pct: number(stored.get("retention_pct"))?,
        advance_recovery_pct: number(stored.get("advance_recovery_pct"))?,
        advance_amount: number(stored.get("advance_amount"))?,
        tax_choices: HashMap::new(),
        not_applicable: Vec::new(),
        signature_roles,
        columns: HashMap::new(),
        labels: HashMap::new(),
    };
    for (flavour, keys) in fields(stored.get("columns"))? {
        settings.columns.insert(flavour.clone(), texts(Some(keys))?);
    }
    for (language, words) in fields(stored.get("labels"))? {
        let mut labels = HashMap::new();
        for (key, word) in fields(Some(words))? {
            labels.insert(key.clone(), text(Some(word))?);
        }
        settings.labels.insert(language.clone(), labels);
    }

    let taxes = frozen.get("taxes").ok_or(SNAPSHOT)?;
    let mut choices = Vec::new();
    for (kind, choice) in fields(taxes.get("choices"))? {
        let choice = Choice {
            state: or(text(choice.get("state"))?, "unset"),
            code: text(choice.get("code"))?,
            reason: text(choice.get("reason"))?,
        };
        choices.push((kind.clone(), choice));
    }
    let view = TaxView {
        stored: true,
        status: text(taxes.get("status"))?,
        stale: false,
        net: number(taxes.get("expected_net_amount"))?,
        stamp_base: number(taxes.get("expected_stamp_duty_base"))?,
        vat_rate: number(taxes.get("vat_rate_pct"))?,
        date: date(taxes.get("document_date"))?,
        direction: or(text(taxes.get("direction"))?, source.direction),
        choices,
        designated: match taxes.get("buyer_is_designated") {
            None | Some(Value::Null) => None,
            Some(said) => Some(said.as_bool().ok_or(SNAPSHOT)?),
        },
        work_value: number(taxes.get("work_value_incl_vat"))?,
        work_note: text(taxes.get("work_value_note"))?,
    };
    Ok(Document {
        certificate: Certificate { input, rows, summary },
        settings,
        frozen: true,
        frozen_at: text(frozen.get("frozen_at"))?,
        taxes: view,
        issued: date(frozen.get("issue_date"))?,
        carried: amount,
        before: None,
        entered: manual,
    })
}

/// An object with its fields in this order.
fn object<const N: usize>(pairs: [(&str, Value); N]) -> Value {
    Value::Object(pairs.into_iter().map(|(name, value)| (name.to_owned(), value)).collect())
}

fn category(row: &RateRow, language: &str) -> Value {
    let said = |words: &HashMap<String, String>| {
        [language, "en"].iter().find_map(|language| words.get(*language).filter(|word| !word.is_empty())).cloned()
    };
    object([
        ("code", json!(row.code)),
        ("label", json!(said(&row.labels).unwrap_or_else(|| row.code.clone()))),
        ("rate_pct", json!(plain(row.rate_pct))),
        ("numerator", json!(row.numerator)),
        ("denominator", json!(row.denominator)),
        ("legal_reference", json!(row.legal_reference)),
        ("review_status", json!(row.review_status)),
        ("conditions", json!(said(&row.conditions).unwrap_or_default())),
        ("buyer_scope", json!(row.buyer_scope)),
    ])
}

fn taxes_shown(kit: &Kit, document: &Document, language: &str) -> Result<Value, Stop> {
    let view = &document.taxes;
    let mut offered = Map::new();
    for kind in CHOICES {
        let found = match view.date.filter(|_| !document.frozen) {
            Some(on) => taxes::categories(kit.rates.of(&document.certificate.input.country), kind, on)?,
            None => Vec::new(),
        };
        offered.insert(kind.to_owned(), found.into_iter().map(|row| category(row, language)).collect());
    }
    let choices: Map<String, Value> = view
        .choices
        .iter()
        .map(|(kind, choice)| {
            let Choice { state, code, reason } = choice;
            (kind.clone(), object([("state", json!(state)), ("code", json!(code)), ("reason", json!(reason))]))
        })
        .collect();
    Ok(object([
        ("available", json!(true)),
        ("stored", json!(view.stored)),
        ("status", json!(view.status)),
        ("stale", json!(view.stale)),
        ("expected_net_amount", json!(plain(view.net))),
        ("expected_stamp_duty_base", json!(plain(view.stamp_base))),
        ("vat_rate_pct", json!(plain(view.vat_rate))),
        ("document_date", json!(iso(view.date))),
        ("direction", json!(view.direction)),
        ("choices", Value::Object(choices)),
        ("buyer_is_designated", json!(view.designated)),
        ("work_value_incl_vat", json!(plain(view.work_value))),
        ("work_value_note", json!(view.work_note)),
        ("categories", Value::Object(offered)),
    ]))
}

fn summary_shown(
    printer: &Printer<'_>,
    document: &Document,
    source: &Source,
    languages: &[&str],
) -> Result<Vec<Value>, Stop> {
    let layout = &printer.certificate.input.layout;
    let editable = source.editable && !document.frozen;
    // The total before this certificate may be typed where no certified one exists or is coming.
    let opens = source.prior.last().is_none_or(|last| last.settled && document.before.is_none());
    let previous = previous_line(layout).filter(|_| opens).map(|line| line.key.as_str());
    let mut shown = Vec::with_capacity(layout.len());
    for (printed, line) in printer.summary(languages)?.into_iter().zip(&printer.certificate.summary) {
        let defn = layout.iter().find(|defn| defn.key == line.key).ok_or(SNAPSHOT)?;
        let (reason, params) = line.reason();
        let (mut sentences, mut named) = (Vec::new(), Notes::default());
        if !reason.is_empty() {
            for language in languages {
                sentences.push(printer.reason(reason, &params, language)?);
            }
            named = params;
        }
        let by_hand = defn.op == "manual";
        let entered = document.entered.iter().find(|(key, _)| *key == line.key).map(|(_, entry)| {
            object([
                ("state", json!(entry.status)),
                ("amount", json!(plain(entry.amount))),
                ("pct", json!(plain(entry.pct))),
                ("note", json!(entry.note)),
            ])
        });
        shown.push(object([
            ("key", json!(line.key)),
            ("letter", json!(line.letter)),
            ("section", json!(line.section)),
            ("op", json!(defn.op)),
            ("sign", json!(defn.sign)),
            ("tax_kind", json!(defn.tax_kind)),
            ("status", json!(line.status)),
            ("amount", json!(plain(line.value()))),
            ("text", json!(printed.text)),
            ("labels", json!(printed.labels)),
            ("formulas", json!(printed.formulas)),
            ("details", json!(printed.details)),
            ("basis", json!(line.basis)),
            ("reason_key", json!(reason)),
            ("reason_params", json!(named)),
            ("reason_text", json!(sentences)),
            ("notes", json!(printed.notes)),
            ("emphasis", json!(printed.emphasis)),
            ("enterable", json!(editable && (by_hand || previous == Some(defn.key.as_str())))),
            ("accepts_percent", json!(by_hand && !defn.operands.is_empty())),
            ("entered", json!(entered)),
        ]));
    }
    Ok(shown)
}

fn header_shown(printer: &Printer<'_>, document: &Document, languages: &[&str]) -> Value {
    let input = &printer.certificate.input;
    let (general, parties) = printer.header(languages, document.issued);
    object([
        ("certificate_number", json!(input.number)),
        ("is_final", json!(input.is_final)),
        ("period_start", json!(input.period_start.to_string())),
        ("period_end", json!(input.period_end.to_string())),
        ("issue_date", json!(iso(document.issued))),
        ("project_name", json!(input.project_name)),
        ("contract_number", json!(input.contract_number)),
        ("contract_title", json!(input.contract_title)),
        ("employer", json!(input.employer)),
        ("contractor", json!(input.contractor)),
        ("rows", json!(general)),
        ("party_rows", json!(parties)),
    ])
}

fn works_shown(printer: &Printer<'_>, languages: &[&str]) -> Result<Value, Stop> {
    let columns = printer.columns()?;
    let all = totals(&printer.certificate.rows)?;
    let flavour = &printer.certificate.input.flavour;
    let heads: Vec<Value> = columns
        .iter()
        .map(|column| {
            object([
                ("key", json!(column.key)),
                ("letter", json!(column.letter)),
                ("kind", json!(column.kind)),
                ("labels", json!(printer.words.parts(&format!("col.{flavour}.{}", column.key), languages))),
            ])
        })
        .collect();
    Ok(object([
        ("columns", json!(heads)),
        ("rows", json!(printer.works(languages, &columns)?)),
        (
            "totals",
            object([
                ("previous_amount", json!(Plain(all.previous_amount))),
                ("period_amount", json!(Plain(all.period_amount))),
                ("cumulative_amount", json!(Plain(all.cumulative_amount))),
                ("contract_amount", json!(plain(all.contract_amount))),
            ]),
        ),
    ]))
}

/// The certificate as the screen reads it, with what the rules find: `hakedis_view`. `locale` is that
/// of the document: `tr`, `en` or both.
pub async fn view(ctx: &Ctx, kit: &Kit, db: &mut PgConnection, source: &Source, locale: &str) -> Result<Value, Stop> {
    if ctx.query("digits").is_some_and(|digits| !digits.is_empty()) {
        return Err(Stop::Forward("a document in other digits"));
    }
    let languages = languages(locale);
    let document = build(kit, db, source, languages[0]).await?;
    let certificate = &document.certificate;
    let input = &certificate.input;
    let printer = Printer {
        certificate,
        settings: &document.settings,
        words: Words { table: &kit.table, own: &document.settings.labels },
        format: kit.formats.of(&input.country, &input.currency, input.places)?,
    };
    let findings =
        if document.frozen { Vec::new() } else { rules::findings(ctx, db, source, &document, &printer).await? };
    let ready = !document.frozen && !findings.iter().any(rules::Finding::blocks);
    let mut notes = Vec::new();
    for note in certificate.notes() {
        let said = languages.iter().map(|language| printer.reason(&note.reason, &note.params, language));
        notes.push(object([
            ("number", json!(note.number)),
            ("line_key", json!(note.line_key)),
            ("letter", json!(note.letter)),
            ("reason_key", json!(note.reason)),
            ("reason_params", json!(note.params)),
            ("text", json!(said.collect::<Result<Vec<_>, _>>()?)),
        ]));
    }
    let role = |role: &String| {
        object([("key", json!(role)), ("labels", json!(printer.words.parts(&format!("role.{role}"), &languages)))])
    };
    Ok(object([
        ("source_kind", json!(source.kind)),
        ("source_id", json!(source.id)),
        ("project_id", json!(source.project)),
        ("reference", json!(source.reference)),
        ("status", json!(source.status)),
        ("locale", json!(locale)),
        ("locales", json!(kit.table.locales)),
        ("layout_available", json!(true)),
        ("editable", json!(source.editable && !document.frozen)),
        ("frozen", json!(document.frozen)),
        ("frozen_at", json!(Some(&document.frozen_at).filter(|at| !at.is_empty()))),
        ("is_draft", json!(!notes.is_empty())),
        ("currency", json!(input.currency)),
        ("country_code", json!(input.country)),
        ("flavour", json!(input.flavour)),
        ("header", header_shown(&printer, &document, &languages)),
        ("works", works_shown(&printer, &languages)?),
        ("summary", json!(summary_shown(&printer, &document, source, &languages)?)),
        ("notes", json!(notes)),
        ("taxes", taxes_shown(kit, &document, languages[0])?),
        ("options", json!({"is_final": input.is_final})),
        ("signature_roles", input.signature_roles.iter().map(role).collect()),
        ("carried_total", json!(plain(document.carried))),
        ("findings", json!(findings)),
        ("can_certify", json!(ready)),
    ]))
}

/// What a person enters for one line.
#[derive(Debug, Clone)]
pub struct Entered {
    /// `value`, `not_applicable` or `unset`.
    pub state: String,
    pub amount: Option<Num>,
    pub pct: Option<Num>,
    pub note: String,
}

/// `repr(text)` of a text without marks of its own.
fn quoted(text: &str) -> Result<String, Stop> {
    if text.bytes().all(|b| (b' '..=b'~').contains(&b) && !matches!(b, b'\'' | b'\\')) {
        Ok(format!("'{text}'"))
    } else {
        Err(Stop::Forward("a name that Python quotes in its own way"))
    }
}

pub(super) fn require_editable(source: &Source) -> Result<(), Stop> {
    if source.editable {
        return Ok(());
    }
    let status = &source.status;
    let message = format!("The document is {}; its certificate can no longer change.", quoted(status)?);
    let detail = json!({"error": "hakedis_not_editable", "message": message, "document_status": status});
    Err(Refusal::new(StatusCode::CONFLICT, detail).into())
}

fn incomplete(message: impl Into<String>) -> Stop {
    refuse(StatusCode::UNPROCESSABLE_ENTITY, "hakedis_line_entry_invalid", message)
}

pub(super) fn already_frozen() -> Stop {
    refuse(StatusCode::CONFLICT, "hakedis_not_editable", "The certificate is certified and frozen.")
}

/// The total before this certificate may be stated only where no certified one exists or is coming.
async fn require_opening(db: &mut PgConnection, source: &Source) -> Result<(), Stop> {
    let Some(last) = source.prior.last() else { return Ok(()) };
    let reference = &last.reference;
    let refused = |error, message| Err(refuse(StatusCode::CONFLICT, error, message));
    if is_frozen(db, source.kind, &last.id).await? {
        let message = format!("The previous certificate ({reference}) is certified; its total is taken from it.");
        return refused("hakedis_previous_is_certified", message);
    }
    if !last.settled {
        let message = format!("The previous certificate ({reference}) is not certified yet; certify it first.");
        return refused("hakedis_previous_not_certified", message);
    }
    Ok(())
}

/// Refuse what cannot stand in this line: `save_line` up to where it writes.
fn check_entry(line: &LineDef, entry: &Entered) -> Result<(), Stop> {
    match (entry.state.as_str(), entry.amount, entry.pct) {
        ("unset", ..) => Ok(()),
        ("not_applicable", ..) if py_strip(&entry.note).is_empty() => {
            Err(incomplete("Say why the line does not apply."))
        }
        ("not_applicable", ..) => Ok(()),
        (_, None, None) => Err(incomplete("Enter an amount, or a percent of the line's base.")),
        (_, Some(_), Some(_)) => Err(incomplete("Enter an amount or a percent, not both.")),
        (_, None, Some(_)) if line.operands.is_empty() => {
            Err(incomplete(format!("Line {} has no base a percent could be taken of.", quoted(&line.key)?)))
        }
        (_, Some(amount), None) if amount.is_negative() && line.sign < 0 => {
            Err(incomplete("A deduction is entered as a positive amount."))
        }
        _ => Ok(()),
    }
}

/// Store, or clear, what a person entered for one line.
pub async fn save_line(
    kit: &Kit,
    db: &mut PgConnection,
    source: &Source,
    key: &str,
    entry: &Entered,
    user: &str,
) -> Result<(), Stop> {
    require_editable(source)?;
    let settings = settings_for(kit, source)?;
    if is_frozen(db, source.kind, &source.id).await? {
        return Err(already_frozen());
    }
    let Some(line) = settings.layout.iter().find(|line| line.key == key) else {
        let message = format!("The certificate has no line {}.", quoted(key)?);
        return Err(refuse(StatusCode::NOT_FOUND, "hakedis_line_unknown", message));
    };
    if previous_line(&settings.layout).is_some_and(|previous| previous.key == key) {
        require_opening(db, source).await?;
        if entry.state == "not_applicable" || entry.pct.is_some() {
            return Err(incomplete("The previous certificates' total is an amount."));
        }
    } else if line.op != "manual" {
        let message = format!("Line {} is computed and cannot be entered.", quoted(key)?);
        return Err(refuse(StatusCode::CONFLICT, "hakedis_line_not_manual", message));
    }
    check_entry(line, entry)?;
    let (amount, pct) = if entry.state == "value" { (entry.amount, entry.pct) } else { (None, None) };
    if entry.state == "unset" {
        sqlx::query(
            "DELETE FROM oe_contracts_certificate_line \
              WHERE source_kind = $1 AND source_id = $2 AND line_key = $3 AND NOT frozen",
        )
        .bind(source.kind)
        .bind(&source.id)
        .bind(key)
        .execute(db)
        .await
        .map_err(failed)?;
        return Ok(());
    }
    let (amount, pct) = (amount.map(|amount| amount.to_string()), pct.map(|pct| pct.to_string()));
    store(db, source, key, &entry.state, (amount, pct), &entry.note, None, user).await
}

/// Store whether this is the final certificate.
pub async fn save_options(
    kit: &Kit,
    db: &mut PgConnection,
    source: &Source,
    is_final: bool,
    user: &str,
) -> Result<(), Stop> {
    require_editable(source)?;
    settings_for(kit, source)?;
    let found = entries(db, source).await?.into_iter().find(|entry| entry.key == "@options");
    let mut basis = match found {
        Some(entry) => serde_json::from_str(&entry.basis).map_err(|_| SNAPSHOT)?,
        None => Map::new(),
    };
    basis.insert("is_final".to_owned(), is_final.into());
    store(db, source, "@options", "value", (None, None), "", Some(&Value::Object(basis)), user).await
}

/// The choices and the facts about the buyer that were sent. What was not keeps its stored value.
#[derive(Debug, Clone, Default)]
pub struct TaxEntry {
    /// In the order of `CHOICES`.
    pub choices: [Option<Choice>; 3],
    pub designated: Option<Option<bool>>,
    pub work_value: Option<Option<Num>>,
    pub work_note: Option<Option<String>>,
}

/// Compute the taxes on what the document states and keep them as a draft.
pub async fn save_taxes(kit: &Kit, db: &mut PgConnection, source: &Source, entry: &TaxEntry) -> Result<(), Stop> {
    require_editable(source)?;
    let document = build(kit, db, source, "tr").await?;
    if document.frozen {
        return Err(already_frozen());
    }
    let view = &document.taxes;
    let Some(on) = source.tax_date else {
        let message = "The document has no date its taxes could be looked up for. State its date first.";
        return Err(refuse(StatusCode::CONFLICT, "hakedis_date_missing", message));
    };
    let Some(net) = view.net else {
        let message = "The amount of this certificate is not known yet, so its taxes cannot be computed. \
                       Complete the lines above the taxes first.";
        return Err(refuse(StatusCode::CONFLICT, "hakedis_base_held", message));
    };
    let [vat_withholding, income_withholding, stamp_duty] = std::array::from_fn(|at| {
        let known = || view.choices.iter().find(|(kind, _)| kind == CHOICES[at]).map(|(_, choice)| choice.clone());
        entry.choices[at].clone().or_else(known).unwrap_or_else(Choice::unset)
    });
    let note = entry.work_note.clone().unwrap_or_else(|| Some(view.work_note.clone())).unwrap_or_default();
    let draft = taxes::Draft {
        project: &source.project,
        kind: source.kind,
        id: &source.id,
        reference: &source.reference,
        direction: source.direction,
        country: &source.country,
        input: taxes::TaxInput {
            currency: source.currency.clone(),
            places: kit.decimals.or_two(&source.currency),
            on,
            net,
            vat_rate: view.vat_rate,
            vat_withholding,
            income_withholding,
            stamp_duty,
            overrides: HashMap::new(),
            designated: entry.designated.unwrap_or(view.designated),
            work_value: entry.work_value.unwrap_or(view.work_value),
            exemption: String::new(),
        },
        stamp_base: view.stamp_base,
        work_note: &note,
    };
    taxes::save(db, &kit.decimals, &draft, kit.rates.of(&source.country)).await
}

/// Write the row of one key. Python leaves a row alone that stays as it is.
#[allow(clippy::too_many_arguments)]
async fn store(
    db: &mut PgConnection,
    source: &Source,
    key: &str,
    status: &str,
    (amount, pct): (Option<String>, Option<String>),
    note: &str,
    basis: Option<&Value>,
    user: &str,
) -> Result<(), Stop> {
    let basis = basis.map(Value::to_string);
    let known: Option<bool> = sqlx::query_scalar(
        "SELECT (calc_status, amount, pct, note, entered_by) IS NOT DISTINCT FROM \
                ($4::text, $5::text::numeric, $6::text::numeric, $7::text, $8::text) \
                AND ($9::text IS NULL OR basis::text::jsonb = $9::text::jsonb) \
           FROM oe_contracts_certificate_line \
          WHERE source_kind = $1 AND source_id = $2 AND line_key = $3 AND NOT frozen",
    )
    .bind(source.kind)
    .bind(&source.id)
    .bind(key)
    .bind(status)
    .bind(&amount)
    .bind(&pct)
    .bind(note)
    .bind(user)
    .bind(&basis)
    .fetch_optional(&mut *db)
    .await
    .map_err(failed)?;
    let sql = match known {
        Some(true) => return Ok(()),
        Some(false) => {
            "UPDATE oe_contracts_certificate_line \
                SET calc_status = $4, amount = $5::text::numeric, pct = $6::text::numeric, note = $7, \
                    entered_by = $8, basis = COALESCE($9::text::json, basis::text::json), \
                    updated_at = clock_timestamp() \
              WHERE source_kind = $1 AND source_id = $2 AND line_key = $3 AND NOT frozen AND $10::text <> ''"
        }
        None => {
            "INSERT INTO oe_contracts_certificate_line (id, created_at, updated_at, source_kind, source_id, \
                    line_key, calc_status, amount, pct, note, entered_by, basis, frozen) \
             SELECT $10, t, t, $1, $2, $3, $4, $5::text::numeric, $6::text::numeric, $7, $8, \
                    COALESCE($9::text, '{}')::json, false \
               FROM clock_timestamp() AS t"
        }
    };
    sqlx::query(sql)
        .bind(source.kind)
        .bind(&source.id)
        .bind(key)
        .bind(status)
        .bind(&amount)
        .bind(&pct)
        .bind(note)
        .bind(user)
        .bind(&basis)
        .bind(new_id())
        .execute(db)
        .await
        .map_err(failed)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_address_is_put_on_one_line() {
        let line = |value: Value| address_line(&value).unwrap();
        assert_eq!(line(json!(" Main  St 1\n Town ")), "Main St 1 Town");
        assert_eq!(
            line(json!({"city": "Town", "street": " Main St 1 ", "zip": 6100, "country": ""})),
            "Main St 1, 6100, Town"
        );
        assert_eq!(line(json!({"note": " by the river ", "floor": 2})), "by the river");
        assert_eq!(line(Value::Null), "");
        assert!(address_line(&json!({"city": ["a"]})).is_err());
    }

    #[test]
    fn the_company_is_named_as_its_documents_name_it() {
        let profile =
            json!({"legal_name": " Own\tBuilders  Ltd ", "registration_line": 7, "address": "A 1\n\n B 2\nC\nD"});
        let own = company(profile.as_object().unwrap());
        assert_eq!(
            (own.name.as_str(), own.tax_number.as_str(), own.address.as_str()),
            ("Own Builders Ltd", "", "A 1 B 2 C")
        );
    }
}
