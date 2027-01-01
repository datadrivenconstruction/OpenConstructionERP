//! The notice register: every contractual clock that runs on an open change, a variation or a claim
//! for more time, with what the form of contract allows, and whether the notice is on file.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    json::truthy,
    stored::{Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;
use time::{Date, Duration, OffsetDateTime, Time};

use crate::{
    SOURCES,
    owed::{days, micros},
    reports::instant,
};

const DAY: i128 = 86_400_000_000;

#[derive(Clone, Copy, PartialEq, Eq)]
enum Duty {
    Claim,
    MoreTime,
    Quotation,
    Response,
}

impl Duty {
    fn name(self) -> &'static str {
        match self {
            Self::Claim => "claim_notice",
            Self::MoreTime => "eot_notice",
            Self::Quotation => "quotation",
            Self::Response => "response",
        }
    }
}

/// A form of contract: what names it in a text, then days and clause for claim, more time,
/// quotation and response.
struct Form {
    name: &'static str,
    hint: &'static str,
    days: [i64; 4],
    clauses: [&'static str; 4],
}

/// In the order in which a text is searched for them.
static FORMS: [Form; 6] = [
    Form { name: "FIDIC", hint: "fidic", days: [28, 28, 42, 28], clauses: ["20.1", "20.1", "20.1", "3.5"] },
    Form { name: "NEC", hint: "nec", days: [56, 56, 21, 14], clauses: ["61.3", "61.3", "62.3", "13.3"] },
    Form { name: "JCT", hint: "jct", days: [14, 14, 21, 14], clauses: ["2.27", "2.27", "5.3", "2.28"] },
    Form { name: "AIA", hint: "aia", days: [21, 21, 21, 14], clauses: ["15.1.3", "15.1.6", "7.3", "15.2"] },
    Form { name: "CONSENSUSDOCS", hint: "consensus", days: [14, 21, 21, 14], clauses: ["6.3", "6.3", "6", "6"] },
    Form { name: CCDC, hint: "ccdc", days: [10, 10, 14, 15], clauses: ["GC 6.6", "GC 6.5", "GC 6.1", "GC 6.3"] },
];
const CCDC: &str = "CCDC";
/// Where nothing is known of the contract.
static ANY: Form = Form { name: "UNKNOWN", hint: "", days: [28, 28, 28, 14], clauses: [""; 4] };

fn form_of(text: &str) -> Option<&'static Form> {
    let text = text.to_lowercase();
    FORMS.iter().find(|form| text.contains(form.hint))
}

/// The keys of a contract's terms that may name its form.
const TERMS: [&str; 7] = [
    "contract_standard",
    "standard",
    "standard_form",
    "form_of_contract",
    "clause_template",
    "template_code",
    "family",
];

fn form_in(terms: &Value) -> Result<Option<&'static Form>, Stop> {
    let terms = match terms {
        Value::Object(terms) => terms,
        other if !truthy(other) => return Ok(None),
        _ => return Err(Stop::Forward("terms that are no object")),
    };
    for key in TERMS {
        match terms.get(key) {
            Some(Value::String(text)) => {
                if let Some(form) = form_of(text) {
                    return Ok(Some(form));
                }
            }
            Some(Value::Array(held)) if !held.is_empty() => return Err(Stop::Forward("a form of contract in a list")),
            Some(Value::Object(held)) if !held.is_empty() => return Err(Stop::Forward("a form of contract in parts")),
            _ => {}
        }
    }
    Ok(None)
}

/// The form of the first contract in force that names one, else of the first that does.
async fn form_of_project(ctx: &Ctx, project: &str) -> Result<&'static Form, Stop> {
    let rows: Vec<(Stored<Value>, String)> = sqlx::query_as(
        "SELECT COALESCE(terms::text, 'null'), COALESCE(status, '') FROM oe_contracts_contract WHERE project_id = $1",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut other = None;
    for (terms, status) in &rows {
        let Some(form) = form_in(&terms.0)? else { continue };
        let status = py_strip(status).to_lowercase();
        if ["active", "signed", "executed", "in_progress", "current"].contains(&status.as_str()) {
            return Ok(form);
        }
        other = other.or(Some(form));
    }
    Ok(other.unwrap_or(&ANY))
}

#[derive(FromRow)]
struct Letter {
    subject: String,
    reference: String,
    notes: String,
    kind: String,
    documents: Option<Stored<Value>>,
    rfi: Option<String>,
    metadata: Option<Stored<Value>>,
}

impl Letter {
    /// Whether an id stands in its links or in its metadata.
    fn links(&self, id: &str) -> Result<bool, Stop> {
        let empty = Map::new();
        let documents = match self.documents.as_ref().map(|held| &held.0) {
            Some(Value::Array(held)) => held.as_slice(),
            Some(other) if truthy(other) => return Err(Stop::Forward("linked documents that are no list")),
            _ => &[],
        };
        let metadata = match self.metadata.as_ref().map(|held| &held.0) {
            Some(Value::Object(held)) => held,
            Some(other) if truthy(other) => return Err(Stop::Forward("metadata that is no object")),
            _ => &empty,
        };
        let named = |value: &Value| value.as_str() == Some(id);
        Ok(documents.iter().any(named) || self.rfi.as_deref() == Some(id) || metadata.values().any(named))
    }

    fn is_notice(&self) -> bool {
        const SIGNS: [&str; 8] =
            ["notice", "claim", "early_warning", "early warning", "eot", "variation", "instruction", "letter"];
        let (kind, subject) = (self.kind.to_lowercase(), self.subject.to_lowercase());
        SIGNS.iter().any(|sign| kind.contains(sign) || subject.contains(sign))
    }
}

/// The letters Python's `re.IGNORECASE` takes for an ASCII one, as that one.
fn folded(text: &str) -> String {
    text.chars()
        .map(|c| match c {
            'ſ' => 's',
            '\u{212a}' => 'k',
            'İ' | 'ı' => 'i',
            c => c.to_ascii_lowercase(),
        })
        .collect()
}

/// Whether the code stands in the text with no letter or digit next to it: `CO-1` is not in `CO-10`.
fn mentions(text: &str, code: &str) -> Result<bool, Stop> {
    if text.is_empty() || code.is_empty() {
        return Ok(false);
    }
    if !code.is_ascii() {
        return Err(Stop::Forward("a code with other than ASCII letters"));
    }
    let (text, code) = (folded(text), folded(code));
    let bytes = text.as_bytes();
    let free = |at: Option<&u8>| at.is_none_or(|byte| !byte.is_ascii_alphanumeric());
    Ok(bytes.windows(code.len()).enumerate().any(|(at, held)| {
        held == code.as_bytes()
            && free(at.checked_sub(1).and_then(|at| bytes.get(at)))
            && free(bytes.get(at + code.len()))
    }))
}

fn on_file(letters: &[Letter], id: &str, code: &str) -> Result<bool, Stop> {
    for letter in letters {
        if letter.links(id)? {
            return Ok(true);
        }
        if letter.is_notice()
            && (mentions(&letter.subject, code)?
                || mentions(&letter.reference, code)?
                || mentions(&letter.notes, code)?)
        {
            return Ok(true);
        }
    }
    Ok(false)
}

/// The instant a stored text names, none when nothing in it can be a date.
fn at(text: Option<&str>) -> Result<Option<i128>, Stop> {
    match text.filter(|text| text.chars().any(char::is_numeric)) {
        Some(text) => instant(text).map(Some),
        None => Ok(None),
    }
}

fn moment(micros: i128) -> Result<(Date, Time), Stop> {
    const FAR: Stop = Stop::Forward("a date out of range");
    let date = i32::try_from(micros.div_euclid(DAY)).ok().and_then(|day| Date::from_julian_day(day).ok()).ok_or(FAR)?;
    let rest = i64::try_from(micros.rem_euclid(DAY)).map_err(|_| FAR)?;
    Ok((date, Time::MIDNIGHT + Duration::microseconds(rest)))
}

fn iso(micros: i128) -> Result<String, Stop> {
    let (date, time) = moment(micros)?;
    Ok(crate::written(date.with_time(time).assume_utc()).replace('Z', "+00:00"))
}

/// So many days later, on working days alone when the form counts those.
fn later(from: i128, count: i64, working: bool) -> Result<i128, Stop> {
    if !working {
        return Ok(from + i128::from(count) * DAY);
    }
    let (mut date, _) = moment(from)?;
    let mut left = count;
    let mut passed = 0;
    while left > 0 {
        date = date.next_day().ok_or(Stop::Forward("a date out of range"))?;
        passed += 1;
        left -= i64::from(date.weekday().number_from_monday() <= 5);
    }
    Ok(from + passed * DAY)
}

#[derive(Serialize)]
struct Clock {
    source_kind: &'static str,
    source_id: String,
    source_ref: String,
    title: String,
    standard: &'static str,
    notice_type: &'static str,
    clause_ref: String,
    trigger_date: Option<String>,
    period_days: i64,
    day_basis: &'static str,
    deadline: Option<String>,
    days_remaining: Option<f64>,
    status: &'static str,
    requires_notice: bool,
    proof_on_file: bool,
    satisfied_at: Option<String>,
    served_late: bool,
    entitlement_at_risk: bool,
    is_open: bool,
}

const STATUSES: [&str; 5] = ["overdue", "due_soon", "upcoming", "unknown", "met"];

impl Clock {
    fn urgency(&self) -> usize {
        STATUSES.iter().position(|status| *status == self.status).unwrap_or(STATUSES.len())
    }
}

/// One record with what its clocks are counted from.
#[derive(FromRow)]
struct Record {
    id: String,
    code: String,
    title: String,
    status: Option<String>,
    /// The first of two that starts the clock.
    start: Option<String>,
    other_start: Option<String>,
    due: Option<String>,
    met: Option<String>,
    other_met: Option<String>,
    /// Of a variation request alone: the form and clause it names, and the end of the quotation.
    standard: String,
    clause: String,
    decided: Option<String>,
    description: String,
}

macro_rules! records_of {
    ($table:literal, $code:literal, $title:literal, $start:literal, $other:literal, $due:literal, $met:literal,
     $other_met:literal, $more:literal) => {
        concat!(
            "SELECT id::text AS id, ",
            $code,
            " AS code, ",
            $title,
            " AS title, status, ",
            $start,
            " AS start, ",
            $other,
            " AS other_start, ",
            $due,
            " AS due, ",
            $met,
            " AS met, ",
            $other_met,
            " AS other_met, ",
            $more,
            " FROM ",
            $table,
            " WHERE project_id = $1"
        )
    };
}

const ORDERS: &str = records_of!(
    "oe_changeorders_order",
    "COALESCE(code, '')",
    "COALESCE(title, '')",
    "submitted_at",
    "contractor_submission_date",
    "response_due_date",
    "approved_at",
    "rejected_at",
    "'' AS standard, '' AS clause, NULL::text AS decided, COALESCE(description, '') AS description"
);
const NOTICES: &str = records_of!(
    "oe_variations_notice",
    "COALESCE(code, '')",
    "COALESCE(title, '')",
    "raised_at",
    "NULL::text",
    "target_response_date",
    "response_received_at",
    "NULL::text",
    "'' AS standard, '' AS clause, NULL::text AS decided, COALESCE(description, '') AS description"
);
const REQUESTS: &str = records_of!(
    "oe_variations_request",
    "COALESCE(code, '')",
    "COALESCE(title, '')",
    "requested_at",
    "NULL::text",
    "quotation_due_at",
    "submitted_at",
    "NULL::text",
    "COALESCE(contract_standard, '') AS standard, COALESCE(contract_clause_ref, '') AS clause, decision_at AS decided, \
     COALESCE(description, '') AS description"
);
const CLAIMS: &str = records_of!(
    "oe_variations_eot_claim",
    "''",
    "''",
    "claim_period_start",
    "raised_at",
    "NULL::text",
    "raised_at",
    "NULL::text",
    "'' AS standard, '' AS clause, NULL::text AS decided, COALESCE(description, '') AS description"
);

/// What one clock is counted from.
struct Count {
    duty: Duty,
    start: Option<i128>,
    due: Option<i128>,
    met: Option<i128>,
    /// Whether the notice is on file, for a duty that needs one.
    proof: Option<bool>,
}

struct Register<'a> {
    now: i128,
    window: i64,
    project: &'static Form,
    letters: &'a [Letter],
    clocks: Vec<Clock>,
}

impl Register<'_> {
    fn add(
        &mut self,
        kind: &'static str,
        record: &Record,
        form: &'static Form,
        is_open: bool,
        count: &Count,
    ) -> Result<(), Stop> {
        let duty = count.duty;
        let period_days = form.days[duty as usize];
        let working = form.name == CCDC && matches!(duty, Duty::Claim | Duty::MoreTime);
        let deadline = match (count.due, count.start) {
            (Some(due), _) => Some(due),
            (None, Some(start)) => Some(later(start, period_days, working)?),
            (None, None) => None,
        };
        let (status, served_late) = match (deadline, count.met) {
            (None, _) => ("unknown", false),
            (Some(deadline), Some(met)) if met > deadline => ("overdue", true),
            (Some(_), Some(_)) => ("met", false),
            (Some(deadline), None) if self.now > deadline => ("overdue", false),
            (Some(deadline), None) if deadline - self.now <= i128::from(self.window) * DAY => ("due_soon", false),
            (Some(_), None) => ("upcoming", false),
        };
        let lapsed = status == "overdue" && count.met.is_none();
        let at_risk = count.proof.is_some_and(|proof| served_late || lapsed || !proof);
        // The record of a closed matter stays only when its notice was late or is missing.
        if !(is_open || status == "overdue" || at_risk) {
            return Ok(());
        }
        let own = match duty {
            Duty::Claim => py_strip(&record.clause),
            _ => "",
        };
        let clause = form.clauses[duty as usize];
        let code = py_strip(&record.code);
        let title = match (py_strip(&record.title), py_strip(&record.description)) {
            ("", "") if kind == "eot_claim" => "Extension of time claim".to_owned(),
            ("", text) => text.chars().take(80).collect(),
            (title, _) => title.to_owned(),
        };
        self.clocks.push(Clock {
            source_kind: kind,
            source_id: record.id.clone(),
            source_ref: if code.is_empty() {
                format!("{kind}:{}", record.id.chars().take(8).collect::<String>())
            } else {
                code.to_owned()
            },
            title,
            standard: form.name,
            notice_type: duty.name(),
            clause_ref: match (own, clause) {
                ("", "") => String::new(),
                ("", clause) => format!("{} {clause}", form.name),
                (own, _) => own.to_owned(),
            },
            trigger_date: count.start.map(iso).transpose()?,
            period_days,
            day_basis: if working { "business" } else { "calendar" },
            deadline: deadline.map(iso).transpose()?,
            days_remaining: deadline.filter(|_| count.met.is_none()).map(|deadline| days(deadline - self.now)),
            status,
            requires_notice: count.proof.is_some(),
            proof_on_file: count.proof.unwrap_or(false),
            satisfied_at: count.met.map(iso).transpose()?,
            served_late,
            entitlement_at_risk: at_risk,
            is_open,
        });
        Ok(())
    }

    /// The clocks of one record.
    fn of(&mut self, kind: &'static str, record: &Record) -> Result<(), Stop> {
        let status = record.status.as_deref().map(|status| py_strip(status).to_lowercase());
        let closed = match kind {
            "eot_claim" => {
                &["granted", "approved", "rejected", "settled", "closed", "withdrawn", "cancelled", "void"][..]
            }
            _ => SOURCES.iter().find(|(name, ..)| *name == kind).map_or(&[][..], |(_, _, closed)| *closed),
        };
        let is_open = status.is_none_or(|status| !closed.contains(&status.as_str()));
        let start = match at(record.start.as_deref())? {
            Some(start) => Some(start),
            None => at(record.other_start.as_deref())?,
        };
        let met = match at(record.met.as_deref())? {
            Some(met) => Some(met),
            None => at(record.other_met.as_deref())?,
        };
        let due = at(record.due.as_deref())?;
        match kind {
            "variation_request" => {
                let form = form_of(&record.standard).unwrap_or(self.project);
                if start.is_none() {
                    return Err(Stop::Forward("a variation request without the day it was asked for"));
                }
                let proof = Some(on_file(self.letters, &record.id, &record.code)?);
                self.add(kind, record, form, is_open, &Count { duty: Duty::Claim, start, due: None, met, proof })?;
                if due.is_some() || met.is_some() {
                    let decided = at(record.decided.as_deref())?;
                    let quotation = Count { duty: Duty::Quotation, start: met, due, met: decided, proof: None };
                    self.add(kind, record, form, is_open, &quotation)?;
                }
                Ok(())
            }
            "eot_claim" => {
                let proof = Some(on_file(self.letters, &record.id, "")?);
                self.add(kind, record, self.project, is_open, &Count { duty: Duty::MoreTime, start, due, met, proof })
            }
            _ => {
                let response = Count { duty: Duty::Response, start, due, met, proof: None };
                self.add(kind, record, self.project, is_open, &response)
            }
        }
    }
}

#[derive(Serialize)]
struct Counts {
    overdue: usize,
    due_soon: usize,
    upcoming: usize,
    unknown: usize,
    met: usize,
}

#[derive(Serialize)]
struct Summary {
    total: usize,
    open_total: usize,
    counts_by_status: Counts,
    at_risk: usize,
    proof_missing: usize,
    overdue: usize,
    due_soon: usize,
}

#[derive(Serialize)]
struct Answer<'a> {
    project_id: &'a str,
    contract_standard: &'static str,
    generated_at: String,
    due_soon_days: i64,
    clocks: Vec<Clock>,
    summary: Summary,
}

pub(crate) async fn register(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let window = ask::whole(&ctx, "due_soon_days", 0, 1_000_000)?.unwrap_or(7).clamp(1, 90);
    let form = match ctx.query("standard") {
        Some(named) if !named.is_empty() => form_of(named).unwrap_or(&ANY),
        _ => form_of_project(&ctx, project).await?,
    };
    let letters: Vec<Letter> = sqlx::query_as(
        "SELECT COALESCE(subject, '') AS subject, COALESCE(reference_number, '') AS reference, \
                COALESCE(notes, '') AS notes, COALESCE(correspondence_type, '') AS kind, \
                linked_document_ids::text AS documents, linked_rfi_id::text AS rfi, metadata::text AS metadata \
           FROM oe_correspondence_correspondence WHERE project_id = $1",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let now: OffsetDateTime = sqlx::query_scalar("SELECT now()").fetch_one(&ctx.pool).await?;
    let mut register = Register { now: micros(now), window, project: form, letters: &letters, clocks: Vec::new() };
    for (kind, sql) in [
        ("change_order", ORDERS),
        ("variation_notice", NOTICES),
        ("variation_request", REQUESTS),
        ("eot_claim", CLAIMS),
    ] {
        let rows: Vec<Record> = sqlx::query_as(sql).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
        for record in &rows {
            register.of(kind, record)?;
        }
    }
    let mut clocks = register.clocks;
    clocks.sort_by(|a, b| {
        let left = |clock: &Clock| clock.days_remaining.unwrap_or(f64::INFINITY);
        (a.urgency(), !a.entitlement_at_risk)
            .cmp(&(b.urgency(), !b.entitlement_at_risk))
            .then(left(a).total_cmp(&left(b)))
            .then_with(|| (&a.source_ref, &a.source_id).cmp(&(&b.source_ref, &b.source_id)))
    });
    let of = |status: &str| clocks.iter().filter(|clock| clock.status == status).count();
    let summary = Summary {
        total: clocks.len(),
        open_total: clocks.iter().filter(|clock| clock.is_open).count(),
        counts_by_status: Counts {
            overdue: of("overdue"),
            due_soon: of("due_soon"),
            upcoming: of("upcoming"),
            unknown: of("unknown"),
            met: of("met"),
        },
        at_risk: clocks.iter().filter(|clock| clock.entitlement_at_risk).count(),
        proof_missing: clocks.iter().filter(|clock| clock.requires_notice && !clock.proof_on_file).count(),
        overdue: of("overdue"),
        due_soon: of("due_soon"),
    };
    Reply::json(&Answer {
        project_id: project,
        contract_standard: form.name,
        generated_at: crate::written(now).replace('Z', "+00:00"),
        due_soon_days: window,
        clocks,
        summary,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_code_is_found_as_a_word() {
        for (text, found) in
            [("Notice CO-1", true), ("co-1: late", true), ("CO-10", false), ("XCO-1", false), ("", false)]
        {
            assert_eq!(mentions(text, "CO-1").ok(), Some(found), "{text}");
        }
    }

    #[test]
    fn working_days_leave_out_the_weekend() {
        // 2026-05-01 is a Friday.
        let friday = instant("2026-05-01T16:00:00Z").ok().unwrap_or_default();
        let shown = |count, working| later(friday, count, working).and_then(iso).ok();
        assert_eq!(shown(10, true).as_deref(), Some("2026-05-15T16:00:00+00:00"));
        assert_eq!(shown(10, false).as_deref(), Some("2026-05-11T16:00:00+00:00"));
    }

    #[test]
    fn the_first_form_named_counts() {
        assert_eq!(form_of("NEC4 ECC Option A").map(|form| form.name), Some("NEC"));
        assert_eq!(form_of("own form").map(|form| form.name), None);
    }
}
