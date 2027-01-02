//! The arithmetic of a payment certificate: `hakedis.py`.
//!
//! Money is rounded half up to the currency. A line that lacks a figure is held, and so is every line
//! built on it; nothing is ever guessed.

use oe_core::{
    Stop,
    num::{Num, Plain},
};
use serde::{Serialize, Serializer};
use time::Date;

use super::layout::{LineDef, TAX_KINDS, check, evaluation_order};

/// Names and texts in the order they were noted in.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Notes(pub Vec<(String, String)>);

impl Notes {
    #[must_use]
    pub fn get(&self, name: &str) -> &str {
        self.0.iter().find(|(known, _)| known == name).map_or("", |(_, value)| value)
    }

    #[must_use]
    pub fn has(&self, name: &str) -> bool {
        self.0.iter().any(|(known, _)| known == name)
    }

    pub fn set(&mut self, name: &str, value: impl Into<String>) {
        match self.0.iter_mut().find(|(known, _)| known == name) {
            Some((_, old)) => *old = value.into(),
            None => self.0.push((name.to_owned(), value.into())),
        }
    }

    #[must_use]
    pub fn of(pairs: &[(&str, &str)]) -> Self {
        Self(pairs.iter().map(|(name, value)| ((*name).to_owned(), (*value).to_owned())).collect())
    }

    /// What is noted under `<prefix><name>`, by name.
    #[must_use]
    pub fn under(&self, prefix: &str) -> Self {
        let bare = |(name, value): &(String, String)| Some((name.strip_prefix(prefix)?.to_owned(), value.clone()));
        Self(self.0.iter().filter_map(bare).collect())
    }

    #[must_use]
    pub fn pairs(&self) -> Vec<(&str, &str)> {
        self.0.iter().map(|(name, value)| (name.as_str(), value.as_str())).collect()
    }
}

impl Serialize for Notes {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.collect_map(self.0.iter().map(|(name, value)| (name, value)))
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Status {
    Value,
    NotApplicable,
    Held,
}

impl Status {
    #[must_use]
    pub fn read(text: &str) -> Option<Self> {
        match text {
            "value" => Some(Self::Value),
            "not_applicable" => Some(Self::NotApplicable),
            "held" => Some(Self::Held),
            _ => None,
        }
    }

    #[must_use]
    pub const fn word(self) -> &'static str {
        match self {
            Self::Value => "value",
            Self::NotApplicable => "not_applicable",
            Self::Held => "held",
        }
    }
}

/// A party named in the header.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
pub struct Party {
    pub name: String,
    pub tax_number: String,
    pub tax_office: String,
    pub address: String,
}

/// One row of the works list before any arithmetic.
#[derive(Debug, Clone, Default)]
pub struct WorkLine {
    pub code: String,
    pub description: String,
    pub unit: String,
    pub section: String,
    pub contract_quantity: Option<Num>,
    pub previous_quantity: Option<Num>,
    pub period_quantity: Option<Num>,
    pub unit_price: Option<Num>,
    pub contract_amount: Option<Num>,
    pub weight_pct: Option<Num>,
    pub previous_pct: Option<Num>,
    pub period_pct: Option<Num>,
    /// What the document itself says was billed before this certificate, and on it.
    pub stated_previous_amount: Option<Num>,
    pub stated_period_amount: Option<Num>,
}

/// What a person entered for one line.
#[derive(Debug, Clone)]
pub struct Manual {
    pub status: Status,
    pub amount: Option<Num>,
    pub pct: Option<Num>,
    pub note: String,
}

/// One statutory figure as the shared calculation answers it, `Figure` in Python.
#[derive(Debug, Clone)]
pub struct Figure {
    pub kind: &'static str,
    pub status: Status,
    pub amount: Option<Num>,
    pub base: Option<Num>,
    pub rate_pct: Option<Num>,
    pub numerator: Option<i64>,
    pub denominator: Option<i64>,
    pub code: String,
    pub legal_reference: String,
    pub effective_from: Option<Date>,
    pub review_status: String,
    pub overridden: bool,
    pub reason: String,
    pub params: Notes,
}

impl Figure {
    /// A figure that is held for a reason.
    #[must_use]
    pub fn held(kind: &'static str, reason: &str, params: &[(&str, &str)]) -> Self {
        Self {
            kind,
            status: Status::Held,
            amount: None,
            base: None,
            rate_pct: None,
            numerator: None,
            denominator: None,
            code: String::new(),
            legal_reference: String::new(),
            effective_from: None,
            review_status: String::new(),
            overridden: false,
            reason: reason.to_owned(),
            params: Notes::of(params),
        }
    }
}

/// The five figures of one document, in printed order.
#[derive(Debug, Clone)]
pub struct Figures(pub Vec<Figure>);

impl Figures {
    /// All five held for one reason.
    #[must_use]
    pub fn held(reason: &str, params: &[(&str, &str)]) -> Self {
        Self(TAX_KINDS.into_iter().map(|kind| Figure::held(kind, reason, params)).collect())
    }

    #[must_use]
    pub fn get(&self, kind: &str) -> Option<&Figure> {
        self.0.iter().find(|figure| figure.kind == kind)
    }
}

/// Everything one certificate is computed and printed from.
#[derive(Debug, Clone)]
pub struct Input {
    pub flavour: String,
    pub number: i64,
    pub is_final: bool,
    pub period_start: Date,
    pub period_end: Date,
    pub currency: String,
    /// The decimals of the currency.
    pub places: u32,
    pub country: String,
    pub project_name: String,
    pub contract_number: String,
    pub contract_title: String,
    pub employer: Party,
    pub contractor: Party,
    pub lines: Vec<WorkLine>,
    pub previous_total: Option<Num>,
    pub previous_reason: String,
    pub previous_params: Notes,
    pub manual: Vec<(String, Manual)>,
    pub retention_pct: Option<Num>,
    pub taxes: Option<Figures>,
    pub layout: Vec<LineDef>,
    pub signature_roles: Vec<String>,
    /// The condition a rate is subject to, by line key.
    pub conditions: Vec<(String, String)>,
    pub tax_status: String,
}

/// One works list row with its previous, period and cumulative figures.
#[derive(Debug, Clone, Default)]
pub struct WorkRow {
    pub line: WorkLine,
    pub index: i64,
    pub held: bool,
    pub previous_quantity: Option<Num>,
    pub period_quantity: Option<Num>,
    pub cumulative_quantity: Option<Num>,
    pub previous_pct: Option<Num>,
    pub period_pct: Option<Num>,
    pub cumulative_pct: Option<Num>,
    pub contract_amount: Option<Num>,
    pub previous_amount: Option<Num>,
    pub period_amount: Option<Num>,
    pub cumulative_amount: Option<Num>,
    pub over_measured: bool,
    /// What quantity or percent would have given, where the document states the money.
    pub computed_cumulative_amount: Option<Num>,
}

#[derive(Debug, Clone, Copy)]
pub struct Totals {
    pub previous_amount: Num,
    pub period_amount: Num,
    pub cumulative_amount: Num,
    pub contract_amount: Option<Num>,
}

/// One computed line of the summary.
#[derive(Debug, Clone)]
pub struct SummaryLine {
    pub key: String,
    pub letter: String,
    pub status: Status,
    pub amount: Option<Num>,
    pub basis: Notes,
    pub section: String,
}

impl SummaryLine {
    /// The amount, when there is one.
    #[must_use]
    pub fn value(&self) -> Option<Num> {
        self.amount.filter(|_| self.status == Status::Value)
    }

    /// Why the line is held, with what its sentence names.
    #[must_use]
    pub fn reason(&self) -> (&str, Notes) {
        (if self.status == Status::Held { self.basis.get("reason") } else { "" }, self.basis.under("reason."))
    }
}

/// Why the document is a draft: one numbered note of its footnotes.
#[derive(Debug, Clone)]
pub struct Footnote {
    pub number: usize,
    pub line_key: String,
    pub letter: String,
    pub reason: String,
    pub params: Notes,
}

#[derive(Debug, Clone)]
pub struct Certificate {
    pub input: Input,
    pub rows: Vec<WorkRow>,
    pub summary: Vec<SummaryLine>,
}

impl Certificate {
    #[must_use]
    pub fn line(&self, key: &str) -> Option<&SummaryLine> {
        self.summary.iter().find(|line| line.key == key)
    }

    /// Every reason this certificate is not final, in printed order.
    #[must_use]
    pub fn notes(&self) -> Vec<Footnote> {
        let signed = self.input.tax_status == "confirmed";
        let mut unsigned = self.input.tax_status == "draft";
        let mut notes: Vec<Footnote> = Vec::new();
        for line in &self.summary {
            let taxed = self.input.layout.iter().any(|defn| defn.op == "tax" && defn.key == line.key);
            let mut add = |reason: &str, params: Notes| {
                notes.push(Footnote {
                    number: notes.len() + 1,
                    line_key: line.key.clone(),
                    letter: line.letter.clone(),
                    reason: reason.to_owned(),
                    params,
                });
            };
            if taxed && line.status != Status::Held && unsigned {
                // Said once, on the first tax line it applies to.
                add("taxes_not_confirmed", Notes::default());
                unsigned = false;
            }
            if line.status == Status::Held {
                let (reason, params) = line.reason();
                // These only pass on the hold of another line.
                if !matches!(reason, "operand_held" | "base_held") {
                    add(reason, params);
                }
            } else if line.status == Status::Value && !(signed && taxed) {
                if line.basis.get("review_status") == "unconfirmed" {
                    add("unconfirmed_rate", Notes::default());
                }
                if line.basis.get("overridden") == "true" {
                    add("overridden", Notes::default());
                }
            }
        }
        notes
    }
}

fn plain(value: Num) -> String {
    Plain(value).to_string()
}

fn same(a: Num, b: Num) -> Result<bool, Stop> {
    Ok(a.compare(b)?.is_eq())
}

/// A percent of a row's contract amount; the whole amount at one hundred.
fn share(amount: Num, pct: Num, places: u32) -> Result<Num, Stop> {
    if same(pct, Num::HUNDRED)? {
        return amount.round(places);
    }
    amount.times(pct)?.over(Num::HUNDRED)?.round(places)
}

/// The row whose money the document states, or none when it states none.
fn stated_row(line: &WorkLine, places: u32, by_price: bool) -> Result<Option<WorkRow>, Stop> {
    let (Some(previous), Some(period)) = (line.stated_previous_amount, line.stated_period_amount) else {
        return Ok(None);
    };
    let previous_amount = previous.round(places)?;
    let cumulative_amount = previous.plus(period)?.round(places)?;
    let mut contract_amount = line.contract_amount;
    let mut row = WorkRow {
        previous_amount: Some(previous_amount),
        period_amount: Some(cumulative_amount.minus(previous_amount)?),
        cumulative_amount: Some(cumulative_amount),
        ..WorkRow::default()
    };
    if by_price {
        row.previous_quantity = line.previous_quantity;
        row.period_quantity = line.period_quantity;
        if let (Some(before), Some(now)) = (line.previous_quantity, line.period_quantity) {
            let quantity = before.plus(now)?;
            row.cumulative_quantity = Some(quantity);
            if let Some(price) = line.unit_price {
                row.computed_cumulative_amount = Some(quantity.times(price)?.round(places)?);
            }
            if let Some(agreed) = line.contract_quantity {
                row.over_measured = quantity.compare(agreed)?.is_gt();
            }
        }
        if let (None, Some(quantity), Some(price)) = (contract_amount, line.contract_quantity, line.unit_price) {
            contract_amount = Some(quantity.times(price)?);
        }
    } else {
        row.previous_pct = line.previous_pct;
        row.period_pct = line.period_pct;
        if let (Some(before), Some(now)) = (line.previous_pct, line.period_pct) {
            let pct = before.plus(now)?;
            row.cumulative_pct = Some(pct);
            if let Some(amount) = line.contract_amount {
                row.computed_cumulative_amount = Some(share(amount, pct, places)?);
            }
            row.over_measured = pct.compare(Num::HUNDRED)?.is_gt();
        }
    }
    row.contract_amount = contract_amount.map(|amount| amount.round(places)).transpose()?;
    Ok(Some(row))
}

/// The row as it is without the figures it cannot be computed without.
fn held_row(line: &WorkLine) -> WorkRow {
    WorkRow {
        held: true,
        previous_quantity: line.previous_quantity,
        period_quantity: line.period_quantity,
        previous_pct: line.previous_pct,
        period_pct: line.period_pct,
        contract_amount: line.contract_amount,
        ..WorkRow::default()
    }
}

fn row(line: &WorkLine, index: i64, places: u32, by_price: bool) -> Result<WorkRow, Stop> {
    let computed = if let Some(stated) = stated_row(line, places, by_price)? {
        stated
    } else if by_price {
        match (line.previous_quantity, line.period_quantity, line.unit_price) {
            (Some(before), Some(now), Some(price)) => {
                let quantity = before.plus(now)?;
                let previous = before.times(price)?.round(places)?;
                let cumulative = quantity.times(price)?.round(places)?;
                let contract = match (line.contract_amount, line.contract_quantity) {
                    (None, Some(agreed)) => Some(agreed.times(price)?),
                    (amount, _) => amount,
                };
                WorkRow {
                    previous_quantity: Some(before),
                    period_quantity: Some(now),
                    cumulative_quantity: Some(quantity),
                    contract_amount: contract.map(|amount| amount.round(places)).transpose()?,
                    previous_amount: Some(previous),
                    period_amount: Some(cumulative.minus(previous)?),
                    cumulative_amount: Some(cumulative),
                    over_measured: match line.contract_quantity {
                        Some(agreed) => quantity.compare(agreed)?.is_gt(),
                        None => false,
                    },
                    ..WorkRow::default()
                }
            }
            _ => held_row(line),
        }
    } else {
        match (line.contract_amount, line.previous_pct, line.period_pct) {
            (Some(amount), Some(before), Some(now)) => {
                let pct = before.plus(now)?;
                let previous = share(amount, before, places)?;
                let cumulative = share(amount, pct, places)?;
                WorkRow {
                    previous_pct: Some(before),
                    period_pct: Some(now),
                    cumulative_pct: Some(pct),
                    contract_amount: Some(amount.round(places)?),
                    previous_amount: Some(previous),
                    period_amount: Some(cumulative.minus(previous)?),
                    cumulative_amount: Some(cumulative),
                    over_measured: pct.compare(Num::HUNDRED)?.is_gt(),
                    ..WorkRow::default()
                }
            }
            _ => held_row(line),
        }
    };
    Ok(WorkRow { line: line.clone(), index, ..computed })
}

/// Column totals of the rows that have amounts.
pub fn totals<'a>(rows: impl IntoIterator<Item = &'a WorkRow>) -> Result<Totals, Stop> {
    // Python adds a bare zero for an amount of zero, whatever its decimals.
    let add = |sum: Num, amount: Option<Num>| sum.plus(amount.filter(|amount| !amount.is_zero()).unwrap_or(Num::ZERO));
    let mut all = Totals {
        previous_amount: Num::ZERO,
        period_amount: Num::ZERO,
        cumulative_amount: Num::ZERO,
        contract_amount: None,
    };
    let (mut contract, mut any, mut complete) = (Num::ZERO, false, true);
    for row in rows.into_iter().filter(|row| !row.held) {
        any = true;
        all.previous_amount = add(all.previous_amount, row.previous_amount)?;
        all.period_amount = add(all.period_amount, row.period_amount)?;
        all.cumulative_amount = add(all.cumulative_amount, row.cumulative_amount)?;
        match row.contract_amount {
            Some(amount) => contract = contract.plus(amount)?,
            None => complete = false,
        }
    }
    all.contract_amount = (any && complete).then_some(contract);
    Ok(all)
}

/// The lines computed so far, by key.
struct Done<'a>(Vec<(&'a str, SummaryLine)>);

impl Done<'_> {
    fn get(&self, key: &str) -> Result<&SummaryLine, Stop> {
        let found = self.0.iter().find(|(known, _)| *known == key);
        found.map(|(_, line)| line).ok_or(Stop::Forward("a line that is computed from a later one"))
    }

    /// Which of the operands are held, as Python joins them.
    fn held(&self, operands: &[String]) -> Result<Option<String>, Stop> {
        let mut held = Vec::new();
        for key in operands {
            if self.get(key)?.status == Status::Held {
                held.push(key.as_str());
            }
        }
        Ok((!held.is_empty()).then(|| held.join(", ")))
    }

    /// The first operand with the others taken off, or added when `adds`. What does not apply counts
    /// for nothing.
    fn join(&self, operands: &[String], adds: bool) -> Result<Num, Stop> {
        let mut amount = Num::ZERO;
        for (at, key) in operands.iter().enumerate() {
            if let Some(value) = self.get(key)?.value() {
                amount = if adds || at == 0 { amount.plus(value)? } else { amount.minus(value)? };
            }
        }
        Ok(amount)
    }

    /// The base of a tax or a percent, or the operands it waits for.
    fn base(&self, operands: &[String]) -> Result<Result<Num, String>, Stop> {
        Ok(match self.held(operands)? {
            Some(held) => Err(held),
            None => Ok(self.join(operands, false)?),
        })
    }
}

fn line(defn: &LineDef, status: Status, amount: Option<Num>, basis: Notes) -> SummaryLine {
    SummaryLine {
        key: defn.key.clone(),
        letter: defn.letter.clone(),
        status,
        amount,
        basis,
        section: defn.section.clone(),
    }
}

fn held(defn: &LineDef, reason: &str, mut basis: Notes, params: &[(&str, &str)]) -> SummaryLine {
    basis.set("reason", reason);
    for (name, value) in params {
        basis.set(&format!("reason.{name}"), *value);
    }
    line(defn, Status::Held, None, basis)
}

fn value(defn: &LineDef, amount: Num, basis: Notes) -> SummaryLine {
    line(defn, Status::Value, Some(amount), basis)
}

fn figure_basis(figure: &Figure) -> Notes {
    let mut basis = Notes::of(&[
        ("review_status", &figure.review_status),
        ("overridden", if figure.overridden { "true" } else { "false" }),
    ]);
    if let Some(base) = figure.base {
        basis.set("base", plain(base));
    }
    if let Some(rate) = figure.rate_pct {
        basis.set("rate_pct", plain(rate));
    }
    if let (Some(numerator), Some(denominator)) = (figure.numerator, figure.denominator) {
        basis.set("numerator", numerator.to_string());
        basis.set("denominator", denominator.to_string());
    }
    if !figure.code.is_empty() {
        basis.set("code", figure.code.as_str());
    }
    if !figure.legal_reference.is_empty() {
        basis.set("legal_reference", figure.legal_reference.as_str());
    }
    if let Some(from) = figure.effective_from {
        basis.set("effective_from", from.to_string());
    }
    if figure.status != Status::Held && !figure.reason.is_empty() {
        basis.set("remark", figure.reason.as_str());
        for (name, value) in &figure.params.0 {
            basis.set(&format!("remark.{name}"), value.as_str());
        }
    }
    basis
}

fn tax_line(defn: &LineDef, input: &Input, done: &Done<'_>) -> Result<SummaryLine, Stop> {
    let Some(taxes) = &input.taxes else { return Ok(held(defn, "module_absent", Notes::default(), &[])) };
    let Some(figure) = taxes.get(&defn.tax_kind) else {
        return Ok(held(defn, "missing_figure", Notes::default(), &[("kind", &defn.tax_kind)]));
    };
    let mut basis = figure_basis(figure);
    if let Some((_, condition)) = input.conditions.iter().find(|(key, text)| *key == defn.key && !text.is_empty()) {
        basis.set("conditions", condition.as_str());
    }
    if figure.status == Status::NotApplicable {
        if !figure.reason.is_empty() {
            basis.set("reason", figure.reason.as_str());
        }
        return Ok(line(defn, Status::NotApplicable, None, basis));
    }
    let mut expected = None;
    if !defn.operands.is_empty() {
        match done.base(&defn.operands)? {
            Err(operands) => return Ok(held(defn, "base_held", basis, &[("operands", &operands)])),
            Ok(base) => {
                basis.set("expected_base", plain(base));
                expected = Some(base);
            }
        }
    }
    if figure.status == Status::Held {
        let reason = if figure.reason.is_empty() { "missing_figure" } else { &figure.reason };
        return Ok(held(defn, reason, basis, &figure.params.pairs()));
    }
    let Some(amount) = figure.amount else {
        return Ok(held(defn, "missing_figure", basis, &[("kind", &defn.tax_kind)]));
    };
    // A tax worked out on another amount cannot be checked against the lines above it.
    if let (Some(expected), Some(base)) = (expected, figure.base)
        && !same(base.round(input.places)?, expected)?
    {
        let (base, expected) = (plain(base), plain(expected));
        return Ok(held(defn, "tax_base_mismatch", basis, &[("base", &base), ("expected", &expected)]));
    }
    Ok(value(defn, amount, basis))
}

fn percent_of_base(
    defn: &LineDef,
    pct: Num,
    input: &Input,
    done: &Done<'_>,
    mut basis: Notes,
) -> Result<SummaryLine, Stop> {
    if defn.operands.is_empty() {
        return Ok(held(defn, "base_held", basis, &[("operands", "")]));
    }
    let base = match done.base(&defn.operands)? {
        Err(operands) => return Ok(held(defn, "base_held", basis, &[("operands", &operands)])),
        Ok(base) => base,
    };
    basis.set("base", plain(base));
    basis.set("rate_pct", plain(pct));
    Ok(value(defn, base.times(pct)?.over(Num::HUNDRED)?.round(input.places)?, basis))
}

fn manual_line(defn: &LineDef, input: &Input, done: &Done<'_>) -> Result<SummaryLine, Stop> {
    let Some((_, entry)) = input.manual.iter().find(|(key, _)| *key == defn.key) else {
        return Ok(held(defn, "not_entered", Notes::default(), &[]));
    };
    let mut basis = Notes::default();
    if !entry.note.is_empty() {
        basis.set("note", entry.note.as_str());
    }
    match (entry.status, entry.amount, entry.pct) {
        (Status::NotApplicable, ..) => Ok(line(defn, Status::NotApplicable, None, basis)),
        (Status::Held, ..) => Ok(held(defn, "manual_held", basis, &[])),
        (Status::Value, Some(amount), _) => Ok(value(defn, amount.round(input.places)?, basis)),
        (Status::Value, None, Some(pct)) => percent_of_base(defn, pct, input, done, basis),
        (Status::Value, None, None) => Ok(held(defn, "not_entered", basis, &[])),
    }
}

fn evaluate(defn: &LineDef, input: &Input, rows: &[WorkRow], done: &Done<'_>) -> Result<SummaryLine, Stop> {
    match defn.op.as_str() {
        "input" => {
            let source = defn.operands[0].as_str();
            let basis = Notes::of(&[("source", source)]);
            if source == "work_cumulative" {
                let codes: Vec<String> = rows
                    .iter()
                    .filter(|row| row.held)
                    .map(|row| if row.line.code.is_empty() { row.index.to_string() } else { row.line.code.clone() })
                    .collect();
                if !codes.is_empty() {
                    return Ok(held(defn, "work_line_incomplete", basis, &[("lines", &codes.join(", "))]));
                }
                let mut basis = basis;
                basis.set("lines", rows.len().to_string());
                return Ok(value(defn, totals(rows)?.cumulative_amount, basis));
            }
            match input.previous_total {
                None => Ok(held(defn, &input.previous_reason, basis, &input.previous_params.pairs())),
                Some(total) => Ok(value(defn, total.round(input.places)?, basis)),
            }
        }
        "tax" => tax_line(defn, input, done),
        "manual" => manual_line(defn, input, done),
        "retention" => match input.retention_pct {
            None => Ok(held(defn, "retention_unknown", Notes::default(), &[])),
            Some(pct) => percent_of_base(defn, pct, input, done, Notes::default()),
        },
        op => {
            if let Some(operands) = done.held(&defn.operands)? {
                let basis = Notes::of(&[("held_operands", &operands)]);
                return Ok(held(defn, "operand_held", basis, &[("operands", &operands)]));
            }
            let amount = done.join(&defn.operands, op == "sum")?;
            Ok(value(defn, amount, Notes::of(&[("operands", &defn.operands.join(", "))])))
        }
    }
}

fn run(input: &Input) -> Result<(Vec<WorkRow>, Vec<SummaryLine>), Stop> {
    let by_price = match input.flavour.as_str() {
        "unit_price" => true,
        "lump_sum" => false,
        _ => return Err(Stop::Forward("a certificate of an unknown flavour")),
    };
    check(&input.layout)?;
    let mut rows = Vec::with_capacity(input.lines.len());
    for (line, index) in input.lines.iter().zip(1..) {
        rows.push(row(line, index, input.places, by_price)?);
    }
    let mut done = Done(Vec::with_capacity(input.layout.len()));
    for at in evaluation_order(&input.layout)? {
        let defn = &input.layout[at];
        let computed = evaluate(defn, input, &rows, &done)?;
        done.0.push((&defn.key, computed));
    }
    let summary = input.layout.iter().map(|defn| done.get(&defn.key).cloned()).collect::<Result<_, _>>()?;
    Ok((rows, summary))
}

/// Compute one certificate: every work row and every summary line.
pub fn compute(input: Input) -> Result<Certificate, Stop> {
    let (rows, summary) = run(&input)?;
    Ok(Certificate { input, rows, summary })
}

/// The base each tax line expects, by the figure it prints. None where it is held or has none.
pub fn expected_bases(input: &Input) -> Result<Vec<(String, Option<Num>)>, Stop> {
    let (_, summary) = run(&Input { taxes: None, ..input.clone() })?;
    let done = Done(summary.iter().map(|line| (line.key.as_str(), line.clone())).collect());
    let mut bases: Vec<(String, Option<Num>)> = Vec::new();
    for defn in input.layout.iter().filter(|defn| defn.op == "tax") {
        let base = if defn.operands.is_empty() { None } else { done.base(&defn.operands)?.ok() };
        // Of two lines with one figure the later counts.
        bases.retain(|(kind, _)| *kind != defn.tax_kind);
        bases.push((defn.tax_kind.clone(), base));
    }
    Ok(bases)
}

#[cfg(test)]
pub(crate) mod tests {
    use oe_core::text::day;
    use serde_json::{Value, json};

    use super::{super::layout::tests::settings, *};

    pub fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    fn work(code: &str, previous: &str, period: &str, price: Option<&str>) -> WorkLine {
        WorkLine {
            code: code.into(),
            previous_quantity: Some(num(previous)),
            period_quantity: Some(num(period)),
            unit_price: price.map(num),
            contract_quantity: Some(num("10")),
            ..WorkLine::default()
        }
    }

    pub fn input(terms: &Value) -> Input {
        let settings = settings(terms).unwrap();
        Input {
            flavour: "unit_price".into(),
            number: 3,
            is_final: false,
            period_start: day("2026-03-01").unwrap(),
            period_end: day("2026-03-31").unwrap(),
            currency: "TRY".into(),
            places: 2,
            country: "TR".into(),
            project_name: "Bridge".into(),
            contract_number: "C-1".into(),
            contract_title: String::new(),
            employer: Party { name: "Owner".into(), ..Party::default() },
            contractor: Party::default(),
            lines: vec![work("1", "4", "6.5", Some("10.005")), work("2", "0", "1", Some("100"))],
            previous_total: Some(num("40.02")),
            previous_reason: "previous_unknown".into(),
            previous_params: Notes::default(),
            manual: vec![],
            retention_pct: Some(num("5.0000")),
            taxes: None,
            layout: settings.layout,
            signature_roles: settings.signature_roles,
            conditions: vec![],
            tax_status: String::new(),
        }
    }

    fn amount(certificate: &Certificate, key: &str) -> Option<String> {
        certificate.line(key).unwrap().value().map(|amount| amount.to_string())
    }

    #[test]
    fn a_line_waits_for_what_it_is_built_on() {
        let open = compute(input(&Value::Null)).unwrap();
        // 4 x 10.005 is 40.02, 10.5 x 10.005 is 105.0525 and rounds to 105.05.
        assert_eq!(amount(&open, "work_done").as_deref(), Some("205.05"));
        assert_eq!(amount(&open, "this").as_deref(), Some("165.03"));
        assert_eq!(amount(&open, "retention").as_deref(), Some("8.25"));
        assert!(open.rows[0].over_measured && !open.rows[1].over_measured);
        let total = open.line("deductions_total").unwrap();
        assert_eq!(total.reason(), ("operand_held", Notes::of(&[("operands", "advance_recovery")])));
        let notes: Vec<_> = open.notes().iter().map(|note| format!("{} {}", note.line_key, note.reason)).collect();
        assert_eq!(notes, ["vat module_absent", "advance_recovery not_entered"]);
    }

    #[test]
    fn a_percent_is_taken_of_the_base() {
        let mut given = input(&Value::Null);
        let pct = Manual { status: Status::Value, amount: None, pct: Some(num("10")), note: "pro rata".into() };
        given.manual.push(("advance_recovery".into(), pct));
        let paid = compute(given).unwrap();
        assert_eq!(amount(&paid, "advance_recovery").as_deref(), Some("16.50"));
        assert_eq!(amount(&paid, "payable").as_deref(), Some("140.28"));
        let basis = serde_json::to_string(&paid.line("advance_recovery").unwrap().basis).unwrap();
        assert_eq!(basis, r#"{"note":"pro rata","base":"165.03","rate_pct":"10"}"#);
    }

    #[test]
    fn a_tax_on_another_base_is_held() {
        let mut given = input(&json!({"retention": {"source": "none"}}));
        let mut taxes = Figures::held("taxes_not_stored", &[]);
        taxes.0[0] = Figure {
            status: Status::Value,
            amount: Some(num("33.00")),
            base: Some(num("165.00")),
            rate_pct: Some(num("20")),
            ..Figure::held("vat_computed", "", &[])
        };
        given.taxes = Some(taxes);
        assert_eq!(expected_bases(&given).unwrap()[0].1.unwrap().to_string(), "165.03");
        let held = compute(given.clone()).unwrap();
        let (reason, params) = held.line("vat").unwrap().reason();
        assert_eq!((reason, params), ("tax_base_mismatch", Notes::of(&[("base", "165.00"), ("expected", "165.03")])));
        given.taxes.as_mut().unwrap().0[0].base = Some(num("165.0300"));
        given.tax_status = "draft".into();
        let signed = compute(given).unwrap();
        assert_eq!(amount(&signed, "vat").as_deref(), Some("33.00"));
        assert_eq!(signed.notes()[0].reason, "taxes_not_confirmed");
    }

    #[test]
    fn a_row_without_a_price_holds_the_work() {
        let mut given = input(&Value::Null);
        given.lines[1].unit_price = None;
        let held = compute(given).unwrap();
        assert_eq!(held.line("work_done").unwrap().reason(), ("work_line_incomplete", Notes::of(&[("lines", "2")])));
        assert_eq!(totals(&held.rows).unwrap().cumulative_amount.to_string(), "105.05");
        // A row can say itself what was billed on it.
        let stated = WorkLine {
            stated_previous_amount: Some(num("10.0000")),
            stated_period_amount: Some(num("2.5050")),
            ..WorkLine::default()
        };
        let row = row(&stated, 1, 2, false).unwrap();
        assert_eq!(row.period_amount.unwrap().to_string(), "2.51");
    }
}
