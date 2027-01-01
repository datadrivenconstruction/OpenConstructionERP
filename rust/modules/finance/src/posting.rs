//! `POST /finance/invoices/posting-check/`: the `invoice_posting` rules of `commitment_rules.py` over
//! an invoice as it is typed. Nothing is saved; every refusal of the request is Python's.

use std::collections::HashMap;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Field, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Written,
    body::{id, stripped},
    num::Num,
    projects,
    rules::{Fail, Found, Row, RuleSet, Severity},
    stored::failed,
};
use serde_json::{Map, Value, json};

use crate::{
    MISSING,
    committed::{self, Commitment, dec, id_of, json_of},
};

pub(crate) fn routes(module: Module) -> Module {
    module.write_body(
        "check_invoice_posting",
        Method::POST,
        "/api/v1/finance/invoices/posting-check/",
        Access::ProjectInBody { permission: Some("finance.read"), rule: Rule::Shared },
        State::On,
        check,
    )
}

struct Sent {
    project: String,
    invoice: Option<String>,
    contact: Option<String>,
    direction: String,
    number: Option<String>,
    date: Option<String>,
    scheduled: Option<String>,
    currency: String,
    subtotal: String,
    retention: String,
    total: Option<String>,
    order: Option<String>,
    agreement: Option<String>,
    /// Order line and amount.
    lines: Vec<(Option<String>, String)>,
}

/// A non-negative number written with digits and at most one point.
fn plain(text: &str) -> bool {
    let (whole, part) = text.split_once('.').unwrap_or((text, ""));
    let digits = |part: &str| part.bytes().all(|b| b.is_ascii_digit());
    !whole.is_empty() && text.len() <= 30 && !text.ends_with('.') && digits(whole) && digits(part)
}

fn figure(value: &Value) -> Option<String> {
    value.as_str().map(str::trim).filter(|text| plain(text)).map(str::to_owned)
}

fn direction(value: &Value) -> Option<String> {
    let text = value.as_str()?.trim();
    matches!(text, "payable" | "receivable").then(|| text.to_owned())
}

fn lines(value: &Value) -> Option<Vec<(Option<String>, String)>> {
    let lines = value.as_array().filter(|lines| lines.len() <= 500)?;
    lines
        .iter()
        .map(|line| {
            let line = line.as_object()?;
            let order_line = match line.get("po_line_id") {
                None | Some(Value::Null) => None,
                Some(sent) => Some(id(sent)?),
            };
            // This model does not strip, so only an exact figure is taken.
            let amount = match line.get("amount") {
                None => "0".to_owned(),
                Some(sent) => sent.as_str().filter(|text| plain(text))?.to_owned(),
            };
            Some((order_line, amount))
        })
        .collect()
}

impl Input for Sent {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let day = |name| Ok::<_, Stop>(fields.get(name, stripped(0, 20))?.optional());
        // No rule looks at it, but a wrong one is refused.
        day("due_date")?;
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            invoice: fields.get("invoice_id", id)?.optional(),
            contact: fields.get("contact_id", stripped(0, 36))?.optional(),
            direction: fields.get("invoice_direction", direction)?.or("payable".to_owned())?,
            number: fields.get("invoice_number", stripped(0, 50))?.optional(),
            date: day("invoice_date")?,
            scheduled: day("scheduled_payment_date")?,
            currency: fields.get("currency_code", stripped(0, 10))?.or(String::new())?,
            subtotal: fields.get("amount_subtotal", figure)?.or("0".to_owned())?,
            retention: fields.get("retention_amount", figure)?.or("0".to_owned())?,
            total: fields.get("amount_total", figure)?.optional(),
            order: fields.get("purchase_order_id", id)?.optional(),
            agreement: fields.get("subcontract_agreement_id", id)?.optional(),
            lines: match fields.get("lines", |value| Some(value.clone()))? {
                Field::Absent => Vec::new(),
                _ => fields.get("lines", lines)?.required()?,
            },
        })
    }
}

/// The commitment as the rules read it.
struct Agreed {
    reference: String,
    currency: String,
    original: Num,
    changes: Num,
    invoiced: Num,
    tolerance: Num,
    retention_percent: Num,
    retain_on_receipt: bool,
    shared: i64,
}

struct OrderLine {
    id: String,
    description: String,
    scheduled: Num,
    before: Num,
    now: Num,
    total: Num,
}

/// `posting_payload`.
struct Payload {
    payable: bool,
    contact: bool,
    number: String,
    date: String,
    scheduled: String,
    currency: String,
    subtotal: Num,
    retention: Num,
    total: Num,
    credit_note: bool,
    commitment: Option<Agreed>,
    lines: Vec<OrderLine>,
    same_number: Vec<String>,
    elsewhere: usize,
    same_amount_date: Vec<String>,
}

impl Payload {
    fn reference(&self) -> &str {
        let number = self.number.trim();
        if number.is_empty() { "-" } else { number }
    }

    fn fail(&self, key: &'static str) -> Fail {
        Fail::new(key, self.reference())
    }

    /// The commitment of a payable.
    fn owed(&self) -> Option<&Agreed> {
        self.commitment.as_ref().filter(|_| self.payable)
    }

    fn same_currency(&self, agreed: &Agreed) -> bool {
        let invoice = self.currency.trim().to_uppercase();
        invoice.is_empty() || agreed.currency.is_empty() || invoice == agreed.currency
    }
}

fn cent() -> Num {
    Num::new(1, 2)
}

fn most(a: Num, b: Num) -> Result<Num, Stop> {
    Ok(if b.compare(a)?.is_gt() { b } else { a })
}

fn within_commitment(p: &Payload) -> Found {
    let Some(agreed) = p.owed().filter(|agreed| p.same_currency(agreed) && !p.credit_note) else {
        return Ok(Vec::new());
    };
    let remaining = agreed.original.plus(agreed.changes)?.minus(agreed.invoiced)?;
    let band = most(agreed.tolerance, cent())?;
    if !p.subtotal.compare(remaining.plus(band)?)?.is_gt() {
        return Ok(Vec::new());
    }
    let open = most(remaining, Num::ZERO)?;
    Ok(vec![
        p.fail("")
            .with("invoice", p.reference())
            .with("commitment", &agreed.reference)
            .with_amount("remaining", open, &agreed.currency)
            .with_amount("excess", p.subtotal.minus(open)?, &agreed.currency),
    ])
}

fn commitment_currency(p: &Payload) -> Found {
    let Some(agreed) = p.owed().filter(|agreed| !p.same_currency(agreed)) else { return Ok(Vec::new()) };
    Ok(vec![
        p.fail("")
            .with("invoice", p.reference())
            .with("commitment", &agreed.reference)
            .with("invoice_currency", p.currency.to_uppercase())
            .with("commitment_currency", &agreed.currency),
    ])
}

fn commitment_retention(p: &Payload) -> Found {
    let held_at_receipt = |agreed: &&Agreed| agreed.retain_on_receipt || !agreed.retention_percent.is_positive();
    let Some(agreed) = p.owed().filter(|agreed| !p.credit_note && !held_at_receipt(agreed)) else {
        return Ok(Vec::new());
    };
    let expected = p.subtotal.times(agreed.retention_percent)?.over(Num::HUNDRED)?.round_even(2)?;
    if !p.retention.plus(cent())?.compare(expected)?.is_lt() {
        return Ok(Vec::new());
    }
    let currency = if agreed.currency.is_empty() { &p.currency } else { &agreed.currency };
    let mut percent = agreed.retention_percent.to_string();
    if percent.contains('.') {
        percent = percent.trim_end_matches('0').trim_end_matches('.').to_owned();
    }
    Ok(vec![
        p.fail("")
            .with("invoice", p.reference())
            .with("commitment", &agreed.reference)
            .with_amount("retention", p.retention, currency)
            .with_amount("expected", expected, currency)
            .with("percent", percent),
    ])
}

/// How two invoice numbers are compared: case, spaces and separators ignored.
fn normalised(number: &str) -> Result<String, Stop> {
    // Lower case is `casefold` for Latin without its special letters, and for Cyrillic.
    if !number.chars().all(|c| c.is_ascii() || matches!(c, '\u{400}'..='\u{4ff}' | '№')) {
        return Err(Stop::Forward("an invoice number Python folds"));
    }
    let kept = number.chars().filter(|c| !c.is_whitespace() && !matches!(c, '-' | '_' | '/' | '.'));
    Ok(kept.collect::<String>().to_lowercase())
}

/// `^([A-Z0-9]+-)?INV-[PR]-\d+$`: a number of ours says nothing about the supplier's.
fn generated(number: &str) -> bool {
    let upper = number.trim().to_ascii_uppercase();
    let Some((head, digits)) = upper.rsplit_once('-') else { return false };
    let Some(prefix) = head.strip_suffix("INV-P").or_else(|| head.strip_suffix("INV-R")) else { return false };
    let ours = prefix.is_empty()
        || prefix.strip_suffix('-').is_some_and(|p| !p.is_empty() && p.bytes().all(|b| b.is_ascii_alphanumeric()));
    ours && !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit())
}

fn duplicate_number(p: &Payload) -> Found {
    if !p.payable || !p.contact || normalised(&p.number)?.is_empty() || generated(&p.number) {
        return Ok(Vec::new());
    }
    let mut found = Vec::new();
    if !p.same_number.is_empty() {
        found.push(p.fail("").with("invoice", p.reference()));
    }
    if p.elsewhere > 0 {
        found.push(p.fail("invoice_posting.duplicate_number.fail_other_project").with("invoice", p.reference()));
    }
    Ok(found)
}

fn possible_duplicate(p: &Payload) -> Found {
    if !p.payable || !p.contact || p.same_amount_date.is_empty() {
        return Ok(Vec::new());
    }
    let others: Vec<&str> = p.same_amount_date.iter().take(3).map(String::as_str).collect();
    Ok(vec![
        p.fail("")
            .with("invoice", p.reference())
            .with("other", others.join(", "))
            .with_amount("amount", p.total, &p.currency)
            .with("on", &p.date),
    ])
}

fn payment_date(p: &Payload) -> Found {
    let day = |text: &str| text.chars().take(10).collect::<String>();
    let (scheduled, dated) = (day(&p.scheduled), day(&p.date));
    if !p.payable || scheduled.is_empty() || dated.is_empty() || scheduled >= dated {
        return Ok(Vec::new());
    }
    Ok(vec![p.fail("").with("scheduled", scheduled).with("invoice_date", dated)])
}

fn unallocated_change_orders(p: &Payload) -> Found {
    let Some(agreed) = p.owed().filter(|agreed| agreed.shared > 0) else { return Ok(Vec::new()) };
    Ok(vec![p.fail("").with("commitment", &agreed.reference).with("count", agreed.shared)])
}

fn po_lines_within_balance(p: &Payload) -> Found {
    let Some(agreed) = p.owed().filter(|agreed| p.same_currency(agreed) && !p.credit_note) else {
        return Ok(Vec::new());
    };
    let mut overrun = Num::ZERO;
    for line in &p.lines {
        let excess = line.total.minus(line.scheduled)?;
        if excess.is_positive() {
            overrun = overrun.plus(excess)?;
        }
    }
    let cover = agreed.changes.plus(most(agreed.tolerance, cent())?)?;
    let mut found = Vec::new();
    if !overrun.compare(cover)?.is_gt() {
        return Ok(found);
    }
    for line in &p.lines {
        let excess = line.total.minus(line.scheduled)?;
        if excess.is_positive() && line.now.is_positive() {
            let name = if line.description.is_empty() { &line.id } else { &line.description };
            found.push(
                p.fail("")
                    .with("line", name)
                    .with("invoice", p.reference())
                    .with_amount("excess", excess, &agreed.currency)
                    .with_amount("balance", most(line.scheduled.minus(line.before)?, Num::ZERO)?, &agreed.currency),
            );
        }
    }
    Ok(found)
}

static RULES: RuleSet<Payload> = RuleSet {
    name: "invoice_posting",
    checks: &[
        ("invoice_posting.within_commitment", within_commitment),
        ("invoice_posting.commitment_currency", commitment_currency),
        ("invoice_posting.commitment_retention", commitment_retention),
        ("invoice_posting.duplicate_number", duplicate_number),
        ("invoice_posting.possible_duplicate", possible_duplicate),
        ("invoice_posting.payment_date_before_invoice", payment_date),
        ("invoice_posting.unallocated_change_order", unallocated_change_orders),
        ("invoice_posting.po_line_within_balance", po_lines_within_balance),
    ],
};

/// What the check needs of an order beside its commitment: supplier, state, tolerances, retention mode.
type Terms = (Text, Text, Option<bool>, Text, Text);

/// A column that may be empty.
type Text = Option<String>;

/// `_allowance`: the overrun an order lets its invoices carry.
fn allowance(percent: Option<&str>, amount: Option<&str>, revised: Num) -> Result<Num, Stop> {
    let read = |text: Option<&str>| -> Result<Option<Num>, Stop> {
        let Some(text) = text.map(str::trim).filter(|text| !text.is_empty()) else { return Ok(None) };
        if !plain(text) {
            return Err(Stop::Forward("a tolerance Python reads"));
        }
        Num::read(text)
    };
    let mut band: Option<Num> = None;
    if let Some(percent) = read(percent)? {
        band = Some(most(revised, Num::ZERO)?.times(percent)?.over(Num::HUNDRED)?);
    }
    if let Some(amount) = read(amount)? {
        band = Some(match band {
            Some(band) if !amount.compare(band)?.is_lt() => band,
            _ => amount,
        });
    }
    match band {
        Some(band) => most(band, cent())?.round_even(2),
        None => Ok(cent()),
    }
}

async fn check(ctx: Ctx, user: Principal, sent: Sent, change: Change) -> Result<Written, Stop> {
    projects::check(&ctx.pool, &sent.project, &user, Rule::Shared).await?;
    let mut metadata = Value::Object(Map::new());
    let mut typed = sent.lines.clone();
    if let Some(invoice) = &sent.invoice {
        let saved: Option<(String, Option<String>)> =
            sqlx::query_as("SELECT project_id, metadata::text FROM oe_finance_invoice WHERE id = $1")
                .bind(invoice)
                .fetch_optional(&ctx.pool)
                .await
                .map_err(failed)?;
        let (project, stored) = saved.ok_or(MISSING)?;
        if project != sent.project {
            return Err(Stop::Forward("the invoice is not on this project"));
        }
        if let stored @ Value::Object(_) = json_of(stored.as_deref())? {
            metadata = stored;
        }
        // A list row asks without its lines; the saved ones are weighed, as approval will.
        if typed.is_empty() {
            let saved: Vec<(Option<String>, Option<String>)> = sqlx::query_as(
                "SELECT po_line_id::text, amount::text FROM oe_finance_invoice_item WHERE invoice_id = $1",
            )
            .bind(invoice)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
            typed = saved.into_iter().map(|(line, amount)| (line, amount.unwrap_or_default())).collect();
        }
    }
    let Weighed { commitment, summary, po_lines, rows } = weigh(&ctx, &sent, &metadata, &typed).await?;
    let report = report(&rows)?;
    let errors: Vec<&str> = rows.iter().filter(|row| fails(row)).map(|row| row.rule_id.as_str()).collect();
    let overridable = ["invoice_posting.within_commitment", "invoice_posting.po_line_within_balance"];
    let reply = Reply::json(&json!({
        "commitment": commitment,
        "summary": summary,
        "po_lines": po_lines,
        "override_allowed": !errors.is_empty() && errors.iter().all(|rule| overridable.contains(rule)),
        "blocking": !errors.is_empty(),
        "report": report,
    }))?;
    Ok(change.done(reply, History::Silent("a check saves nothing"), Events::Silent("a check saves nothing")))
}

/// What the rules say of an invoice, and the commitment they weighed it against.
struct Weighed {
    commitment: Value,
    summary: Value,
    po_lines: Vec<Value>,
    rows: Vec<Row>,
}

fn fails(row: &Row) -> bool {
    !row.passed && row.severity == Severity::Error
}

/// A payable of a subcontract that is about to be approved.
pub struct Payable {
    pub project: String,
    pub invoice: String,
    pub contact: Option<String>,
    pub number: Option<String>,
    pub date: Option<String>,
    pub scheduled: Option<String>,
    pub currency: String,
    pub subtotal: String,
    pub retention: String,
    pub total: String,
    pub agreement: Option<String>,
    pub metadata: Value,
}

/// Leaves to Python an approval that the rules refuse: `_enforce_posting_rules` words the refusal.
/// The invoice itself may still be unsaved.
pub async fn allow(ctx: &Ctx, payable: Payable) -> Result<(), Stop> {
    let sent = Sent {
        project: payable.project,
        invoice: Some(payable.invoice),
        contact: payable.contact,
        direction: "payable".to_owned(),
        number: payable.number,
        date: payable.date,
        scheduled: payable.scheduled,
        currency: payable.currency,
        subtotal: payable.subtotal,
        retention: payable.retention,
        total: Some(payable.total),
        order: None,
        agreement: payable.agreement,
        lines: Vec::new(),
    };
    if weigh(ctx, &sent, &payable.metadata, &[]).await?.rows.iter().any(fails) {
        return Err(Stop::Forward("a payable the posting rules refuse"));
    }
    Ok(())
}

async fn weigh(ctx: &Ctx, sent: &Sent, metadata: &Value, typed: &[(Option<String>, String)]) -> Result<Weighed, Stop> {
    let order = match &sent.order {
        Some(order) => Some(order.clone()),
        None => id_of(metadata["po_id"].as_str())?,
    };
    let agreement = match (&order, &sent.agreement) {
        (Some(_), _) => None,
        (None, Some(agreement)) => Some(agreement.clone()),
        (None, None) => id_of(metadata["agreement_id"].as_str())?,
    };
    let contact = sent.contact.as_deref().filter(|contact| !contact.is_empty());

    // `_check_posting_links`: what it refuses is Python's to word.
    let changes = committed::changes(ctx, &sent.project).await?;
    let mut linked: Option<(Commitment, Option<Terms>)> = None;
    if let Some(order) = &order {
        let terms: Option<(String, Text, Text, Option<bool>, Text, Text)> = sqlx::query_as(
            "SELECT project_id, vendor_contact_id::text, status, retain_on_receipt, invoice_tolerance_pct::text, \
                 invoice_tolerance_abs::text FROM oe_procurement_po WHERE id = $1",
        )
        .bind(order)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
        let (project, vendor, status, retain, percent, amount) = terms.ok_or(MISSING)?;
        if project != sent.project || matches!(status.as_deref(), Some("draft" | "cancelled")) {
            return Err(Stop::Forward("an order this invoice cannot be linked to"));
        }
        let found = committed::orders(ctx, &sent.project, None, Some(order), &changes).await?.pop();
        linked = Some((found.ok_or(MISSING)?, Some((vendor, status, retain, percent, amount))));
    } else if let Some(agreement) = &agreement {
        let vendor: Option<Option<String>> = sqlx::query_scalar(
            "SELECT s.contact_id::text FROM oe_subcontractors_agreement a \
             LEFT JOIN oe_subcontractors_subcontractor s ON s.id = a.subcontractor_id WHERE a.id = $1",
        )
        .bind(agreement)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
        // The list leaves out drafts and other projects, which cannot be invoiced either.
        let found = committed::agreements(ctx, &sent.project, None, &changes).await?;
        let found = found.into_iter().find(|found| found.id == *agreement).ok_or(MISSING)?;
        linked = Some((found, Some((vendor.flatten(), None, None, None, None))));
    }
    if linked.is_some() {
        let vendor = linked.as_ref().and_then(|(_, terms)| terms.as_ref()?.0.as_deref());
        if sent.direction != "payable" {
            return Err(Stop::Forward("only a supplier invoice is linked"));
        }
        if contact.zip(vendor).is_some_and(|(contact, vendor)| !vendor.is_empty() && contact != vendor) {
            return Err(Stop::Forward("another supplier than the commitment's"));
        }
        let mut billed = committed::payables(ctx, &sent.project).await?;
        billed.retain(|invoice| Some(&invoice.id) != sent.invoice.as_ref());
        if let Some((commitment, _)) = linked.as_mut() {
            commitment.bill(&billed)?;
        }
    }

    let subtotal = dec(Some(&sent.subtotal))?;
    let total = match sent.total.as_deref() {
        Some(total) => dec(Some(total))?,
        None => subtotal.plus(Num::ZERO)?,
    };
    let number = sent.number.clone().unwrap_or_default();
    let date = sent.date.clone().unwrap_or_default();
    let mut payload = Payload {
        payable: sent.direction == "payable",
        contact: contact.is_some(),
        number,
        date,
        scheduled: sent.scheduled.clone().unwrap_or_default(),
        currency: sent.currency.clone(),
        subtotal,
        retention: dec(Some(&sent.retention))?,
        total,
        credit_note: committed::is_credit_note(metadata)?,
        commitment: None,
        lines: Vec::new(),
        same_number: Vec::new(),
        elsewhere: 0,
        same_amount_date: Vec::new(),
    };
    let (mut answer, mut summary, mut po_lines) = (Value::Null, Value::Null, Vec::new());
    if let Some((commitment, terms)) = &linked {
        let order_terms = terms.as_ref().filter(|_| commitment.kind == "purchase_order");
        let retain = order_terms.is_some_and(|terms| terms.2 == Some(true));
        let revised = commitment.original.plus(commitment.changes)?;
        payload.commitment = Some(Agreed {
            reference: commitment.reference.clone(),
            currency: commitment.currency.clone(),
            original: commitment.original,
            changes: commitment.changes,
            invoiced: commitment.invoiced,
            tolerance: match order_terms {
                Some(terms) => allowance(terms.3.as_deref(), terms.4.as_deref(), revised)?,
                None => cent(),
            },
            retention_percent: commitment.retention_percent,
            retain_on_receipt: retain,
            shared: commitment.shared,
        });
        if commitment.kind == "purchase_order" {
            let mut current: HashMap<String, Num> = HashMap::new();
            for (line, amount) in typed {
                if let Some(line) = line {
                    let sum = current.entry(line.clone()).or_insert(Num::ZERO);
                    *sum = sum.plus(dec(Some(amount))?)?;
                }
            }
            po_lines = committed::statement(ctx, commitment, &current).await?;
            for line in &po_lines {
                let text = |key: &str| line[key].as_str().unwrap_or_default().to_owned();
                let figure = |key: &str| dec(line[key].as_str());
                payload.lines.push(OrderLine {
                    id: text("po_line_id"),
                    description: text("description"),
                    scheduled: figure("scheduled")?,
                    before: figure("previously_invoiced")?,
                    now: figure("this_invoice")?,
                    total: figure("total")?,
                });
            }
        }
        answer = commitment.answer()?;
        // `pay_summary`
        let completed = commitment.invoiced.plus(subtotal)?;
        let held = if commitment.retention_percent.is_positive() && !retain {
            completed.times(commitment.retention_percent)?.over(Num::HUNDRED)?.round_even(2)?
        } else {
            commitment.retained.plus(payload.retention)?
        };
        let previous = commitment.invoiced.minus(commitment.retained)?;
        let earned = completed.minus(held)?;
        summary = json!({
            "completed_to_date": completed.to_string(),
            "retention": held.to_string(),
            "earned_less_retention": earned.to_string(),
            "previously_certified": previous.to_string(),
            "current_due": earned.minus(previous)?.to_string(),
            "balance_to_finish": revised.minus(completed)?.to_string(),
        });
    }

    // The same supplier's other invoices, on every project.
    if let Some(contact) = contact.filter(|_| payload.payable) {
        type Other = (String, Option<String>, Option<String>, Option<String>, Option<String>, String);
        let others: Vec<Other> = sqlx::query_as(
            "SELECT id, invoice_number, amount_total::text, invoice_date::text, metadata::text, project_id \
             FROM oe_finance_invoice WHERE contact_id = $1 AND invoice_direction = 'payable' \
             AND status NOT IN ('cancelled', 'credit_note_issued')",
        )
        .bind(contact)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
        // One received document split over projects is one invoice each with the same number.
        let capture = &metadata["captured_invoice_id"];
        let captured = capture.as_str().is_some_and(|capture| !capture.is_empty());
        if !captured && !matches!(capture, Value::Null) && capture.as_str() != Some("") {
            return Err(Stop::Forward("a captured invoice named another way"));
        }
        let wanted = normalised(&payload.number)?;
        let day: String = payload.date.chars().take(10).collect();
        for (other, number, total, date, stored, project) in others {
            if Some(&other) == sent.invoice.as_ref() {
                continue;
            }
            if captured && json_of(stored.as_deref())?["captured_invoice_id"] == *capture {
                continue;
            }
            let here = project == sent.project;
            let number = number.unwrap_or_default();
            if !wanted.is_empty() && normalised(&number)? == wanted {
                if here {
                    payload.same_number.push(other);
                } else {
                    payload.elsewhere += 1;
                }
            } else if here
                && !day.is_empty()
                && date.unwrap_or_default().chars().take(10).eq(day.chars())
                && dec(total.as_deref())?.compare(payload.total)?.is_eq()
            {
                payload.same_amount_date.push(number);
            }
        }
    }

    let rows = RULES.rows(ctx, &payload, payload.reference())?;
    Ok(Weighed { commitment: answer, summary, po_lines, rows })
}

/// `ValidationReport.summary` with its results.
fn report(rows: &[Row]) -> Result<Value, Stop> {
    let mut report = verdict(rows.iter().map(|row| (row.passed, row.severity)))?;
    report["results"] = json!(rows);
    Ok(report)
}

/// `status`, `score` and `counts` of a report, by what passed and how much it weighs.
pub fn verdict(rows: impl Iterator<Item = (bool, Severity)>) -> Result<Value, Stop> {
    let rows: Vec<(bool, Severity)> = rows.collect();
    let failed = |severity| rows.iter().filter(|(passed, weighs)| !passed && *weighs == severity).count();
    let (errors, warnings, infos) = (failed(Severity::Error), failed(Severity::Warning), failed(Severity::Info));
    let weight = |severity: Severity| match severity {
        Severity::Error => 3.0,
        Severity::Warning => 1.5,
        Severity::Info => 0.4,
    };
    let total: f64 = rows.iter().map(|(_, severity)| weight(*severity)).sum();
    let passed: f64 = rows.iter().filter(|(passed, _)| *passed).map(|(_, severity)| weight(*severity)).sum();
    let mut ratio = if total > 0.0 { passed / total } else { 1.0 };
    if errors > 0 {
        ratio = ratio.min(0.5 / (1.0 + errors as f64));
    }
    let score: f64 = format!("{ratio:.4}").parse().map_err(|_| Stop::Forward("a score"))?;
    let status = match () {
        () if rows.is_empty() => "skipped",
        () if errors > 0 => "errors",
        () if warnings > 0 => "warnings",
        () if infos > 0 => "info",
        () => "passed",
    };
    Ok(json!({
        "status": status,
        "score": (!rows.is_empty()).then_some(score),
        "counts": {
            "total": rows.len(),
            "passed": rows.iter().filter(|(passed, _)| *passed).count(),
            "errors": errors,
            "warnings": warnings,
            "infos": infos,
            "engine_errors": 0,
        },
    }))
}
