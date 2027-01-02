//! The statutory taxes of a payment document: `core/payment_taxes` and what
//! `tax_withholding/service.py` stores of them for a certificate.

use std::{cmp::Ordering, collections::HashMap};

use http::StatusCode;
use oe_core::{
    Refusal, Stop,
    num::{Num, Plain},
    stored::{Id, Record, Stored, failed},
    text::{day, py_strip},
    write::new_id,
};
use serde::{Deserialize, Deserializer, de::Error};
use serde_json::{Value, json};
use sqlx::{FromRow, PgConnection};
use time::Date;

use super::{
    calc::{Figure, Figures, Notes, Status},
    layout::{Choice, TAX_KINDS},
};

const UNREADABLE: Stop = Stop::Forward("stored taxes that cannot be read back");

/// One statutory rate with the conditions it applies under.
#[derive(Debug, Clone, Deserialize)]
pub struct RateRow {
    pub kind: String,
    pub code: String,
    pub base: String,
    pub numerator: Option<i64>,
    pub denominator: Option<i64>,
    pub threshold_currency: String,
    pub threshold_scope: String,
    pub threshold_measure: String,
    pub threshold_applies: String,
    pub legal_reference: String,
    pub source_url: String,
    pub review_status: String,
    pub buyer_scope: String,
    pub labels: HashMap<String, String>,
    pub conditions: HashMap<String, String>,
    pub payee_exemption_codes: Vec<String>,
    #[serde(deserialize_with = "number")]
    pub rate_pct: Option<Num>,
    #[serde(deserialize_with = "number")]
    pub threshold_amount: Option<Num>,
    #[serde(deserialize_with = "number")]
    pub cap_amount: Option<Num>,
    #[serde(deserialize_with = "number")]
    pub work_value_threshold: Option<Num>,
    #[serde(deserialize_with = "first_day")]
    pub effective_from: Date,
    #[serde(deserialize_with = "last_day")]
    pub effective_to: Option<Date>,
}

fn number<'de, D: Deserializer<'de>>(from: D) -> Result<Option<Num>, D::Error> {
    let Some(text) = Option::<String>::deserialize(from)? else { return Ok(None) };
    Num::read(&text).ok().flatten().map(Some).ok_or_else(|| D::Error::custom("no number"))
}

fn last_day<'de, D: Deserializer<'de>>(from: D) -> Result<Option<Date>, D::Error> {
    let Some(text) = Option::<String>::deserialize(from)? else { return Ok(None) };
    day(&text).map(Some).ok_or_else(|| D::Error::custom("no day"))
}

fn first_day<'de, D: Deserializer<'de>>(from: D) -> Result<Date, D::Error> {
    last_day(from)?.ok_or_else(|| D::Error::custom("no first day"))
}

impl RateRow {
    /// Both ends count.
    #[must_use]
    pub fn in_force(&self, on: Date) -> bool {
        self.effective_from <= on && self.effective_to.is_none_or(|last| on <= last)
    }

    /// Whether an amount can be computed without guessing a missing part.
    fn computable(&self) -> bool {
        let based = ["vat", "net", "net_plus_vat"].contains(&self.base.as_str())
            && ["", "any", "designated_only", "designated_or_work_value"].contains(&self.buyer_scope.as_str());
        let rated = if self.kind == "vat_withholding" {
            let share = self.numerator.zip(self.denominator);
            self.base == "vat" && share.is_some_and(|(part, whole)| whole > 0 && (0..=whole).contains(&part))
        } else {
            self.rate_pct.is_some_and(|rate| !rate.is_negative())
        };
        let limited = self.threshold_amount.is_none()
            || (["per_document", "per_payee_year"].contains(&self.threshold_scope.as_str())
                && ["net", "net_plus_vat"].contains(&self.threshold_measure.as_str()));
        based
            && rated
            && limited
            && !(self.buyer_scope == "designated_or_work_value" && self.work_value_threshold.is_none())
    }
}

/// The shipped rates by country.
#[derive(Debug, Deserialize)]
#[serde(transparent)]
pub struct Rates(HashMap<String, Vec<RateRow>>);

impl Rates {
    pub const FILE: &'static str = "tables/payment_tax_rows.json";

    #[must_use]
    pub fn of(&self, country: &str) -> &[RateRow] {
        self.0.get(&upper(country)).map_or(&[], Vec::as_slice)
    }
}

fn upper(code: &str) -> String {
    py_strip(code).to_uppercase()
}

/// The rates of one tax in force on a day, by code. Two for one code are left to Python.
pub fn categories<'a>(rows: &'a [RateRow], kind: &str, on: Date) -> Result<Vec<&'a RateRow>, Stop> {
    let mut found: Vec<&RateRow> = rows.iter().filter(|row| row.kind == kind && row.in_force(on)).collect();
    found.sort_by(|a, b| a.code.cmp(&b.code));
    if found.windows(2).any(|pair| pair[0].code == pair[1].code) {
        return Err(Stop::Forward("two rates of one category on one day"));
    }
    Ok(found)
}

/// An amount a person entered in place of the computed one.
#[derive(Debug, Clone)]
pub struct Override {
    pub amount: Num,
    pub reason: String,
    pub by: String,
}

/// Everything one calculation needs.
#[derive(Debug, Clone)]
pub struct TaxInput {
    pub currency: String,
    /// The decimals of the currency.
    pub places: u32,
    pub on: Date,
    pub net: Num,
    pub vat_rate: Option<Num>,
    pub vat_withholding: Choice,
    pub income_withholding: Choice,
    pub stamp_duty: Choice,
    /// By the figure they replace.
    pub overrides: HashMap<&'static str, Override>,
    pub designated: Option<bool>,
    pub work_value: Option<Num>,
    pub exemption: String,
}

type Outcome = Option<(Status, &'static str, Notes)>;

/// A product that Python rounds once, at the very end.
fn exact(a: Num, b: Num) -> Result<Num, Stop> {
    let product = a.times(b)?;
    if product.places() == a.places() + b.places() {
        Ok(product)
    } else {
        Err(Stop::Forward("a tax with more digits than are kept here"))
    }
}

fn percent(base: Num, rate: Num, places: u32) -> Result<Num, Stop> {
    rounded(exact(exact(base, rate)?, Num::new(1, 2))?, places)
}

fn fraction(base: Num, numerator: i64, denominator: i64, places: u32) -> Result<Num, Stop> {
    let whole = |part: i64| u128::try_from(part).map(|part| Num::new(part, 0)).map_err(|_| UNREADABLE);
    let (product, denominator) = (exact(base, whole(numerator)?)?, whole(denominator)?);
    let share = product.over(denominator)?;
    if share.times(denominator)?.compare(product)?.is_ne() {
        return Err(Stop::Forward("a share of the tax that does not come out even"));
    }
    rounded(share, places)
}

/// Half up. A zero has no sign.
fn rounded(value: Num, places: u32) -> Result<Num, Stop> {
    let value = value.round(places)?;
    Ok(if value.is_zero() { value.abs() } else { value })
}

/// What a figure takes from the rate behind it.
fn figure(kind: &'static str, status: Status, row: Option<&RateRow>, code: &str) -> Figure {
    let mut figure = Figure::held(kind, "", &[]);
    figure.status = status;
    code.clone_into(&mut figure.code);
    if let Some(row) = row {
        figure.rate_pct = row.rate_pct;
        figure.numerator = row.numerator;
        figure.denominator = row.denominator;
        figure.code.clone_from(&row.code);
        figure.legal_reference.clone_from(&row.legal_reference);
        figure.effective_from = Some(row.effective_from);
        figure.review_status.clone_from(&row.review_status);
    }
    figure
}

impl TaxInput {
    /// Put the amount of a person into the figure, or hold it.
    fn entered(&self, mut figure: Figure, by: &Override, computed: Option<Num>, waived: &str) -> Result<Figure, Stop> {
        figure.status = Status::Held;
        let reason = py_strip(&by.reason);
        if reason.is_empty() {
            figure.reason = "override_reason_missing".to_owned();
            return Ok(figure);
        }
        if by.amount.round(self.places)?.compare(by.amount)?.is_ne() {
            figure.reason = "override_precision".to_owned();
            figure.params = Notes::of(&[("amount", &by.amount.to_string()), ("currency", &upper(&self.currency))]);
            return Ok(figure);
        }
        figure.status = Status::Value;
        figure.overridden = true;
        figure.amount = Some(rounded(by.amount, self.places)?);
        figure.params = Notes::of(&[("reason", reason), ("by", &by.by)]);
        if let Some(computed) = computed {
            figure.params.set("computed", computed.to_string());
        }
        if !waived.is_empty() {
            figure.params.set("waived", waived);
        }
        Ok(figure)
    }

    fn vat(&self) -> Result<Figure, Stop> {
        if self.vat_rate.is_some_and(Num::is_negative) {
            return Err(Stop::Forward("a negative tax rate"));
        }
        let computed = self.vat_rate.map(|rate| percent(self.net, rate, self.places)).transpose()?;
        let mut vat = figure("vat_computed", Status::Value, None, "");
        vat.base = Some(self.net);
        vat.rate_pct = self.vat_rate;
        if let Some(by) = self.overrides.get("vat_computed") {
            return self.entered(vat, by, computed, "");
        }
        vat.amount = computed;
        if computed.is_none() {
            vat.status = Status::Held;
            vat.reason = "vat_rate_unknown".to_owned();
        }
        Ok(vat)
    }

    fn foreign(&self, row: &RateRow) -> Option<Notes> {
        let (theirs, ours) = (upper(&row.threshold_currency), upper(&self.currency));
        (theirs != ours).then(|| Notes::of(&[("threshold_currency", &theirs), ("document_currency", &ours)]))
    }

    fn buyer(&self, row: &RateRow) -> Result<Outcome, Stop> {
        let held = |reason| Ok(Some((Status::Held, reason, Notes::default())));
        if row.buyer_scope == "designated_only" {
            return match self.designated {
                None => held("buyer_class_unknown"),
                Some(true) => Ok(None),
                Some(false) => Ok(Some((Status::NotApplicable, "buyer_not_designated", Notes::default()))),
            };
        }
        if row.buyer_scope != "designated_or_work_value" || self.designated == Some(true) {
            return Ok(None);
        }
        let limit = row.work_value_threshold.ok_or(UNREADABLE)?;
        let Some(work) = self.work_value else {
            return held(if self.designated.is_none() { "buyer_class_unknown" } else { "work_value_unknown" });
        };
        if let Some(currencies) = self.foreign(row) {
            return Ok(Some((Status::Held, "threshold_currency_mismatch", currencies)));
        }
        if work.compare(limit)?.is_ge() {
            return Ok(None);
        }
        if self.designated.is_none() {
            return held("buyer_class_unknown");
        }
        let params = Notes::of(&[
            ("threshold", &limit.to_string()),
            ("currency", &upper(&row.threshold_currency)),
            ("work_value", &work.to_string()),
        ]);
        Ok(Some((Status::NotApplicable, "below_work_value", params)))
    }

    fn threshold(&self, row: &RateRow, vat: &Figure) -> Result<Outcome, Stop> {
        let Some(limit) = row.threshold_amount else { return Ok(None) };
        if row.threshold_scope == "per_document" && self.net.is_negative() {
            return Ok(None);
        }
        if let Some(currencies) = self.foreign(row) {
            return Ok(Some((Status::Held, "threshold_currency_mismatch", currencies)));
        }
        let currency = upper(&row.threshold_currency);
        if row.threshold_scope == "per_payee_year" {
            let params = Notes::of(&[("threshold", &limit.to_string()), ("currency", &currency)]);
            return Ok(Some((Status::Held, "threshold_needs_year_total", params)));
        }
        let mut measured = self.net;
        if row.threshold_measure == "net_plus_vat" {
            let Some(vat) = vat.amount else {
                return Ok(Some((Status::Held, "withholding_needs_vat", Notes::default())));
            };
            measured = measured.plus(vat)?;
        }
        let params = || {
            Notes::of(&[
                ("threshold", &limit.to_string()),
                ("currency", &currency),
                ("measure", &row.threshold_measure),
                ("measured", &measured.to_string()),
            ])
        };
        Ok(match (row.threshold_applies.as_str(), measured.compare(limit)?) {
            ("above", Ordering::Less | Ordering::Equal) => {
                Some((Status::NotApplicable, "not_above_threshold", params()))
            }
            ("above", Ordering::Greater) => None,
            (_, Ordering::Less) => Some((Status::NotApplicable, "below_threshold", params())),
            _ => None,
        })
    }

    /// Whether the tax arises for this payee, this buyer and this document.
    fn conditions(&self, row: &RateRow, vat: &Figure) -> Result<Outcome, Stop> {
        let exemption = py_strip(&self.exemption);
        if !exemption.is_empty() && row.payee_exemption_codes.iter().any(|code| code == exemption) {
            let params = Notes::of(&[("exemption", exemption)]);
            return Ok(Some((Status::NotApplicable, "payee_exempt", params)));
        }
        match self.buyer(row)? {
            None => self.threshold(row, vat),
            outcome => Ok(outcome),
        }
    }

    /// One figure that comes from a rate.
    fn of_row(&self, kind: &'static str, choice: &Choice, rows: &[RateRow], vat: &Figure) -> Result<Figure, Stop> {
        let row_kind = match kind {
            "vat_withheld" => "vat_withholding",
            "income_withheld" => "income_withholding",
            other => other,
        };
        let code = py_strip(&choice.code);
        let held = |reason: &str, params: Notes| {
            let mut figure = figure(kind, Status::Held, None, code);
            reason.clone_into(&mut figure.reason);
            figure.params = params;
            Ok(figure)
        };
        match choice.state.as_str() {
            "selected" if !code.is_empty() => {}
            "selected" | "unset" => return held("not_chosen", Notes::default()),
            "not_applicable" => {
                let reason = py_strip(&choice.reason);
                if reason.is_empty() {
                    return held("not_applicable_reason_missing", Notes::default());
                }
                let mut figure = held("not_applicable_by_user", Notes::of(&[("reason", reason)]))?;
                figure.status = Status::NotApplicable;
                return Ok(figure);
            }
            _ => return Err(UNREADABLE),
        }

        let by = self.overrides.get(kind);
        let mut found = rows.iter().filter(|row| row.kind == row_kind && row.code == code && row.in_force(self.on));
        let (row, problem) = match (found.next(), found.next()) {
            (None, _) => (None, "no_rate_on_date"),
            (Some(_), Some(_)) => (None, "rate_ambiguous"),
            (Some(row), None) if !row.computable() => (None, "rate_row_invalid"),
            (row, None) => (row, ""),
        };
        let Some(row) = row else {
            return match by {
                Some(by) => self.entered(figure(kind, Status::Held, None, code), by, None, ""),
                None => held(problem, Notes::of(&[("code", code), ("on", &self.on.to_string())])),
            };
        };

        let base = match (row.base.as_str(), vat.amount) {
            ("vat", vat) => vat,
            ("net_plus_vat", vat) => vat.map(|vat| self.net.plus(vat)).transpose()?,
            _ => Some(self.net),
        };
        let computed = match (base, row.numerator, row.denominator) {
            (None, ..) => None,
            (Some(base), Some(part), Some(whole)) if row_kind == "vat_withholding" => {
                Some(fraction(base, part, whole, self.places)?)
            }
            (Some(base), ..) => Some(percent(base, row.rate_pct.unwrap_or(Num::ZERO), self.places)?),
        };
        let mut answer = figure(kind, Status::Held, Some(row), "");
        answer.base = base;
        if let Some(by) = by {
            let waived = match self.conditions(row, vat)? {
                Some((Status::NotApplicable, reason, _)) if !self.net.is_zero() => reason,
                _ => "",
            };
            return self.entered(answer, by, computed, waived);
        }
        let Some(computed) = computed else {
            let unknown = kind == "vat_withheld" && vat.reason == "vat_rate_unknown";
            answer.reason = if unknown { "vat_rate_unknown" } else { "withholding_needs_vat" }.to_owned();
            return Ok(answer);
        };
        if !self.net.is_zero() {
            if let Some((status, reason, params)) = self.conditions(row, vat)? {
                answer.status = status;
                reason.clone_into(&mut answer.reason);
                answer.params = params;
                return Ok(answer);
            }
            if let Some(cap) = row.cap_amount {
                let (theirs, ours) = (upper(&row.threshold_currency), upper(&self.currency));
                if theirs != ours {
                    answer.reason = "cap_currency_mismatch".to_owned();
                    answer.params = Notes::of(&[("cap_currency", &theirs), ("document_currency", &ours)]);
                    return Ok(answer);
                }
                let cap = rounded(cap, self.places)?;
                if computed.abs().compare(cap)?.is_gt() {
                    answer.status = Status::Value;
                    answer.amount = Some(if computed.is_positive() { cap } else { Num::ZERO.minus(cap)? });
                    answer.reason = "capped".to_owned();
                    answer.params = Notes::of(&[
                        ("cap", &cap.to_string()),
                        ("currency", &theirs),
                        ("computed", &computed.to_string()),
                    ]);
                    return Ok(answer);
                }
            }
        }
        answer.status = Status::Value;
        answer.amount = Some(computed);
        Ok(answer)
    }
}

/// What is left of the VAT after the share the buyer withholds.
fn payable(vat: &Figure, withheld: &Figure) -> Result<Figure, Stop> {
    let mut left = Figure::held("vat_payable", "", &[]);
    left.base = vat.amount;
    left.code.clone_from(&withheld.code);
    left.legal_reference.clone_from(&withheld.legal_reference);
    left.effective_from = withheld.effective_from;
    left.review_status.clone_from(&withheld.review_status);
    let waits_for = match vat.amount {
        None => Some(vat),
        Some(_) if withheld.status == Status::Held => Some(withheld),
        Some(amount) => {
            left.status = Status::Value;
            left.amount = Some(withheld.amount.map_or(Ok(amount), |share| amount.minus(share))?);
            None
        }
    };
    if let Some(other) = waits_for {
        left.reason.clone_from(&other.reason);
        left.params = other.params.clone();
    }
    Ok(left)
}

/// The five figures of one document: `compute_payment_taxes`.
pub fn compute(input: &TaxInput, rows: &[RateRow]) -> Result<Figures, Stop> {
    let vat = input.vat()?;
    let withheld = input.of_row("vat_withheld", &input.vat_withholding, rows, &vat)?;
    let left = payable(&vat, &withheld)?;
    let income = input.of_row("income_withheld", &input.income_withholding, rows, &vat)?;
    let stamp = input.of_row("stamp_duty", &input.stamp_duty, rows, &vat)?;
    Ok(Figures(vec![vat, withheld, left, income, stamp]))
}

/// The amount as the form shows it, without padding zeros.
fn bare(value: Num) -> Result<Num, Stop> {
    let text = Plain(value).to_string();
    let text = if text.contains('.') { text.trim_end_matches('0').trim_end_matches('.') } else { &text };
    Num::read(text)?.ok_or(UNREADABLE)
}

/// The currencies Python knows with their decimals. It does not guess at another one here.
#[derive(Debug, Deserialize)]
#[serde(transparent)]
pub struct Decimals(HashMap<String, Known>);

#[derive(Debug, Deserialize)]
struct Known {
    decimals: u32,
}

impl Decimals {
    pub const FILE: &'static str = "tables/currencies.json";

    fn of(&self, currency: &str) -> Option<u32> {
        self.0.get(&upper(currency)).map(|known| known.decimals)
    }

    /// Two where the currency is not known.
    #[must_use]
    pub fn or_two(&self, currency: &str) -> u32 {
        self.of(currency).unwrap_or(2)
    }

    /// `money_as_stored`: an amount of the table at the decimals of its currency.
    fn amount(&self, value: Option<Num>, currency: &str) -> Result<Option<Num>, Stop> {
        let Some(value) = value else { return Ok(None) };
        let Some(places) = self.of(currency) else { return bare(value).map(Some) };
        let kept = value.round(places)?;
        if kept.compare(value)?.is_eq() { Ok(Some(kept)) } else { Err(UNREADABLE) }
    }
}

/// The stored taxes of one document with what they were computed from.
#[derive(Debug, Clone)]
pub struct State {
    pub figures: Figures,
    pub status: String,
    pub net: Num,
    pub stamp_base: Option<Num>,
    pub stamp_same: bool,
    pub vat_rate: Option<Num>,
    pub date: Date,
    pub choices: Vec<(&'static str, Choice)>,
    pub designated: Option<bool>,
    pub work_value: Option<Num>,
    pub work_note: String,
}

#[derive(FromRow)]
struct Calc {
    id: Id,
    currency: String,
    date: Date,
    net: Num,
    vat_rate: Option<Num>,
    designated: Option<bool>,
    work_value: Option<Num>,
    work_note: String,
    stamp_base: Option<Num>,
    stamp_same: bool,
    status: String,
}

#[derive(FromRow)]
struct Line {
    kind: String,
    calc_status: String,
    amount: Option<Num>,
    base: Option<Num>,
    rate: Option<Num>,
    numerator: Option<i32>,
    denominator: Option<i32>,
    code: String,
    currency: String,
    legal_reference: String,
    effective_from: Option<Date>,
    review_status: String,
    overridden: bool,
    reason: String,
    params: Stored<Record>,
    choice_state: String,
    choice_code: String,
    choice_reason: String,
    override_amount: Option<Num>,
}

const CALC: &str = "\
    SELECT id, currency_code AS currency, document_date AS date, net_amount::text AS net, \
           vat_rate_pct::text AS vat_rate, buyer_is_designated AS designated, \
           work_value_incl_vat::text AS work_value, work_value_note AS work_note, \
           stamp_duty_base::text AS stamp_base, stamp_duty_base_same_as_net AS stamp_same, status \
      FROM oe_tax_withholding_statutory_calc WHERE source_kind = $1 AND source_id = $2";

const LINES: &str = "\
    SELECT kind, calc_status, tax_amount::text AS amount, base_amount::text AS base, rate_pct::text AS rate, \
           numerator, denominator, code, currency_code AS currency, legal_reference, \
           rate_effective_from AS effective_from, review_status, overridden, reason_key AS reason, \
           reason_params::text AS params, choice_state, choice_code, choice_reason, \
           override_amount::text AS override_amount \
      FROM oe_tax_withholding_statutory_line WHERE calc_id = $1";

fn stored_figure(kind: &'static str, line: &Line, decimals: &Decimals) -> Result<Figure, Stop> {
    let status = Status::read(&line.calc_status).ok_or(UNREADABLE)?;
    let amount = decimals.amount(line.amount, &line.currency)?;
    if (status == Status::Value) != amount.is_some() {
        return Err(UNREADABLE);
    }
    // An amount entered by hand is read with the line, so one that is too fine fails it too.
    decimals.amount(line.override_amount, &line.currency)?;
    let mut params = Notes::default();
    for (name, value) in &line.params.0 {
        params.set(name, value.as_str().ok_or(UNREADABLE)?);
    }
    Ok(Figure {
        kind,
        status,
        amount,
        base: decimals.amount(line.base, &line.currency)?,
        rate_pct: line.rate.map(bare).transpose()?,
        numerator: line.numerator.map(i64::from),
        denominator: line.denominator.map(i64::from),
        code: line.code.clone(),
        legal_reference: line.legal_reference.clone(),
        effective_from: line.effective_from,
        review_status: line.review_status.clone(),
        overridden: line.overridden,
        reason: line.reason.clone(),
        params,
    })
}

/// What is stored for a document. Nothing, or a void set, is none.
pub async fn stored(db: &mut PgConnection, decimals: &Decimals, kind: &str, id: &str) -> Result<Option<State>, Stop> {
    let calc: Option<Calc> = sqlx::query_as(CALC).bind(kind).bind(id).fetch_optional(&mut *db).await.map_err(failed)?;
    let Some(calc) = calc.filter(|calc| calc.status != "void") else { return Ok(None) };
    let lines: Vec<Line> = sqlx::query_as(LINES).bind(&calc.id.0).fetch_all(db).await.map_err(failed)?;
    if lines.len() != TAX_KINDS.len() {
        return Err(UNREADABLE);
    }
    let line = |kind: &str| lines.iter().find(|line| line.kind == kind).ok_or(UNREADABLE);
    let figures = TAX_KINDS
        .into_iter()
        .map(|kind| stored_figure(kind, line(kind)?, decimals))
        .collect::<Result<Vec<_>, Stop>>()?;
    let mut choices = Vec::with_capacity(3);
    for (name, kind) in
        [("vat_withholding", "vat_withheld"), ("income_withholding", "income_withheld"), ("stamp_duty", "stamp_duty")]
    {
        let line = line(kind)?;
        if !["selected", "not_applicable", "unset"].contains(&line.choice_state.as_str()) {
            return Err(UNREADABLE);
        }
        let choice = Choice {
            state: line.choice_state.clone(),
            code: line.choice_code.clone(),
            reason: line.choice_reason.clone(),
        };
        choices.push((name, choice));
    }
    Ok(Some(State {
        figures: Figures(figures),
        net: decimals.amount(Some(calc.net), &calc.currency)?.ok_or(UNREADABLE)?,
        stamp_base: decimals.amount(calc.stamp_base, &calc.currency)?,
        stamp_same: calc.stamp_same,
        vat_rate: calc.vat_rate.map(bare).transpose()?,
        date: calc.date,
        choices,
        designated: calc.designated,
        work_value: decimals.amount(calc.work_value, &calc.currency)?,
        work_note: calc.work_note,
        status: calc.status,
    }))
}

/// The taxes of a document to compute and keep as a draft.
pub struct Draft<'a> {
    pub project: &'a str,
    pub kind: &'a str,
    pub id: &'a str,
    pub reference: &'a str,
    pub direction: &'a str,
    pub country: &'a str,
    /// Without what a person entered before and the exemption on file, which are read with the row.
    pub input: TaxInput,
    /// What the stamp duty is charged on, when the certificate can say.
    pub stamp_base: Option<Num>,
    pub work_note: &'a str,
}

fn refusal(status: StatusCode, error: &str, message: impl Into<String>, details: &Value) -> Stop {
    Refusal::new(status, json!({"error": error, "message": message.into(), "details": details})).into()
}

fn fits(value: Num, scale: u32, whole: u32) -> Result<bool, Stop> {
    Ok(value.abs().compare(Num::new(10u128.pow(whole), 0))?.is_lt() && value.round(scale)?.compare(value)?.is_eq())
}

/// Refuse an amount that the table would not give back as it went in.
fn storable(value: Option<Num>, name: &str, currency: &str, decimals: &Decimals) -> Result<(), Stop> {
    let Some(value) = value else { return Ok(()) };
    if !fits(value, 4, 14)? {
        return Err(inexact("amount_not_storable", name, value));
    }
    let Some(places) = decimals.of(currency) else { return Ok(()) };
    if value.round(places)?.compare(value)?.is_eq() {
        return Ok(());
    }
    let message =
        format!("{name} of {value} is finer than {currency} can express. Enter the amount as the document shows it.");
    let details = json!({"field": name, "value": value.to_string(), "currency_code": currency});
    Err(refusal(StatusCode::UNPROCESSABLE_ENTITY, "amount_finer_than_currency", message, &details))
}

fn inexact(error: &str, name: &str, value: Num) -> Stop {
    let message = format!("{name} of {value} cannot be stored exactly.");
    refusal(StatusCode::UNPROCESSABLE_ENTITY, error, message, &json!({"field": name, "value": value.to_string()}))
}

fn storable_rate(value: Option<Num>, name: &str) -> Result<(), Stop> {
    match value {
        Some(value) if !fits(value, 6, 6)? => Err(inexact("rate_not_storable", name, value)),
        _ => Ok(()),
    }
}

/// The five figures, the stamp duty on a base of its own: `compute_statutory`.
fn on_their_bases(draft: &Draft<'_>, input: &TaxInput, same: bool, rows: &[RateRow]) -> Result<Figures, Stop> {
    if input.stamp_duty.state != "selected" || same {
        return compute(input, rows);
    }
    let mut others = input.clone();
    let entered = others.overrides.remove("stamp_duty");
    let mut figures = compute(&others, rows)?;
    let stamp = match draft.stamp_base {
        None => {
            let mut waiting = Figure::held("stamp_duty", "stamp_duty_base_unknown", &[]);
            py_strip(&input.stamp_duty.code).clone_into(&mut waiting.code);
            waiting
        }
        Some(base) => {
            let alone = TaxInput {
                net: base,
                vat_withholding: Choice::unset(),
                income_withholding: Choice::unset(),
                overrides: entered.into_iter().map(|entry| ("stamp_duty", entry)).collect(),
                ..others
            };
            compute(&alone, rows)?.0.into_iter().find(|figure| figure.kind == "stamp_duty").ok_or(UNREADABLE)?
        }
    };
    for figure in &mut figures.0 {
        if figure.kind == "stamp_duty" {
            *figure = stamp.clone();
        }
    }
    Ok(figures)
}

/// The rate a figure was computed from.
fn row_behind<'a>(figure: &Figure, on: Date, rows: &'a [RateRow]) -> Option<&'a RateRow> {
    let kind = match figure.kind {
        "vat_withheld" | "vat_payable" => "vat_withholding",
        "income_withheld" => "income_withholding",
        "stamp_duty" => "stamp_duty",
        _ => return None,
    };
    let mut found = rows.iter().filter(|row| row.kind == kind && row.code == figure.code && row.in_force(on));
    match (found.next(), found.next()) {
        (Some(row), None) if Some(row.effective_from) == figure.effective_from => Some(row),
        _ => None,
    }
}

#[derive(FromRow)]
struct Kept {
    id: Id,
    project: String,
    status: String,
    currency: String,
    exemption: String,
}

#[derive(FromRow)]
struct Typed {
    kind: String,
    currency: String,
    amount: Num,
    reason: String,
    by: Option<String>,
}

const KEPT: &str = "\
    SELECT id, project_id AS project, status, currency_code AS currency, payee_exemption_code AS exemption \
      FROM oe_tax_withholding_statutory_calc WHERE source_kind = $1 AND source_id = $2";

const TYPED: &str = "\
    SELECT kind, currency_code AS currency, override_amount::text AS amount, override_reason AS reason, \
           overridden_by AS by \
      FROM oe_tax_withholding_statutory_line WHERE calc_id = $1 AND override_amount IS NOT NULL";

const CHANGE_CALC: &str = "\
    UPDATE oe_tax_withholding_statutory_calc \
       SET source_reference = $2, direction = $3, country_code = $4, currency_code = $5, document_date = $6, \
           net_amount = $7::text::numeric, vat_rate_pct = $8::text::numeric, buyer_is_designated = $9, \
           work_value_incl_vat = $10::text::numeric, work_value_note = $11, stamp_duty_base = $12::text::numeric, \
           stamp_duty_base_same_as_net = $13, payee_exemption_code = $14, updated_at = clock_timestamp() \
     WHERE id = $1 \
       AND (source_reference, direction, country_code, currency_code, document_date, net_amount, vat_rate_pct, \
            buyer_is_designated, work_value_incl_vat, work_value_note, stamp_duty_base, \
            stamp_duty_base_same_as_net, payee_exemption_code) \
           IS DISTINCT FROM ($2::text, $3::text, $4::text, $5::text, $6::date, $7::text::numeric, \
            $8::text::numeric, $9::boolean, $10::text::numeric, $11::text, $12::text::numeric, $13::boolean, \
            $14::text)";

/// Python adds the row with what it must hold and then sets the rest, which is a change of its own.
const NEW_CALC: &str = "\
    INSERT INTO oe_tax_withholding_statutory_calc (id, created_at, updated_at, project_id, source_kind, source_id, \
           direction, country_code, currency_code, document_date, net_amount, source_reference, work_value_note, \
           stamp_duty_base_same_as_net, payee_exemption_code, status, reopen_reason, void_reason) \
    SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::numeric, '', '', false, '', 'draft', '', '' \
      FROM clock_timestamp() AS t";

const CHANGE_LINE: &str = "\
    UPDATE oe_tax_withholding_statutory_line \
       SET calc_status = $3, tax_amount = $4::text::numeric, base_amount = $5::text::numeric, \
           rate_pct = $6::text::numeric, numerator = $7, denominator = $8, code = $9, currency_code = $10, \
           legal_reference = $11, source_url = $12, rate_effective_from = $13, rate_effective_to = $14, \
           review_status = $15, overridden = $16, reason_key = $17, reason_params = $18::text::json, \
           choice_state = $19, choice_code = $20, choice_reason = $21, updated_at = clock_timestamp() \
     WHERE calc_id = $1 AND kind = $2 \
       AND ((calc_status, tax_amount, base_amount, rate_pct, numerator, denominator, code, currency_code, \
             legal_reference, source_url, rate_effective_from, rate_effective_to, review_status, overridden, \
             reason_key, choice_state, choice_code, choice_reason) \
            IS DISTINCT FROM ($3::text, $4::text::numeric, $5::text::numeric, $6::text::numeric, $7::integer, \
             $8::integer, $9::text, $10::text, $11::text, $12::text, $13::date, $14::date, $15::text, \
             $16::boolean, $17::text, $19::text, $20::text, $21::text) \
            OR reason_params::text::jsonb IS DISTINCT FROM $18::text::jsonb)";

const NEW_LINE: &str = "\
    INSERT INTO oe_tax_withholding_statutory_line (id, created_at, updated_at, calc_id, kind, calc_status, \
           tax_amount, base_amount, rate_pct, numerator, denominator, code, currency_code, legal_reference, \
           source_url, rate_effective_from, rate_effective_to, review_status, overridden, reason_key, \
           reason_params, choice_state, choice_code, choice_reason, project_id, source_kind, source_id, \
           override_reason) \
    SELECT $22, t, t, $1, $2, $3, $4::text::numeric, $5::text::numeric, $6::text::numeric, $7, $8, $9, $10, $11, \
           $12, $13, $14, $15, $16, $17, $18::text::json, $19, $20, $21, $23, $24, $25, '' \
      FROM clock_timestamp() AS t";

fn said(value: Option<Num>) -> Option<String> {
    value.map(|value| value.to_string())
}

/// Compute the taxes of a certificate on the amounts it states and keep them as a draft:
/// `certificate_tax_writer` without a restatement.
#[allow(clippy::too_many_lines)]
pub async fn save(db: &mut PgConnection, decimals: &Decimals, draft: &Draft<'_>, rows: &[RateRow]) -> Result<(), Stop> {
    let mut input = draft.input.clone();
    let currency = input.currency.clone();
    let same = match draft.stamp_base {
        Some(base) => base.compare(input.net)?.is_eq(),
        None => false,
    };
    let stamp_base = draft.stamp_base.filter(|_| !same);
    storable(Some(input.net), "net_amount", &currency, decimals)?;
    storable(input.work_value, "work_value_incl_vat", &currency, decimals)?;
    storable(stamp_base, "stamp_duty_base", &currency, decimals)?;
    storable_rate(input.vat_rate, "vat_rate_pct")?;

    let kept: Option<Kept> =
        sqlx::query_as(KEPT).bind(draft.kind).bind(draft.id).fetch_optional(&mut *db).await.map_err(failed)?;
    if let Some(kept) = &kept {
        if kept.project != draft.project {
            let message = "Statutory tax lines not found";
            return Err(refusal(StatusCode::NOT_FOUND, "statutory_not_found", message, &json!({})));
        }
        let (error, message) = match kept.status.as_str() {
            "draft" => ("", ""),
            "confirmed" => (
                "statutory_confirmed",
                "These figures are confirmed and are not recalculated. Reopen them with a reason first.",
            ),
            _ => ("statutory_void", "These figures are void. Reopen them with a reason before changing them."),
        };
        if !error.is_empty() {
            return Err(refusal(StatusCode::CONFLICT, error, message, &json!({"status": kept.status})));
        }
        input.exemption.clone_from(&kept.exemption);
        let typed: Vec<Typed> = sqlx::query_as(TYPED).bind(&kept.id.0).fetch_all(&mut *db).await.map_err(failed)?;
        for entry in typed {
            let kind = TAX_KINDS.into_iter().find(|kind| *kind == entry.kind).ok_or(UNREADABLE)?;
            let amount = decimals.amount(Some(entry.amount), &entry.currency)?.ok_or(UNREADABLE)?;
            let by = entry.by.unwrap_or_default();
            input.overrides.insert(kind, Override { amount, reason: entry.reason, by });
        }
        if kept.currency != currency && !input.overrides.is_empty() {
            return Err(Stop::Forward("an amount entered by hand in another currency"));
        }
    }

    let figures = on_their_bases(draft, &input, same, rows)?;
    for kind in TAX_KINDS.into_iter().filter(|kind| input.overrides.contains_key(kind)) {
        let figure = figures.get(kind).ok_or(UNREADABLE)?;
        if !figure.overridden {
            let status = figure.status.word();
            let why = if figure.reason.is_empty() { status } else { &figure.reason };
            let message = format!(
                "The amount entered for {kind} cannot be applied to these figures ({why}). \
                 Remove the override or change the choice it depends on."
            );
            let details = json!({"kind": kind, "reason_key": figure.reason, "calc_status": status});
            return Err(refusal(StatusCode::CONFLICT, "override_not_applied", message, &details));
        }
    }
    for figure in &figures.0 {
        storable(figure.amount, &format!("{} amount", figure.kind), &currency, decimals)?;
        storable(figure.base, &format!("{} base", figure.kind), &currency, decimals)?;
        storable_rate(figure.rate_pct, &format!("{} rate", figure.kind))?;
    }
    let choices = [&input.vat_withholding, &input.income_withholding, &input.stamp_duty];
    let long = |text: &str, most: usize| text.chars().count() > most;
    if long(draft.country, 2)
        || long(&currency, 3)
        || long(draft.reference, 128)
        || choices.iter().any(|choice| long(&choice.code, 32))
    {
        return Err(Stop::Forward("taxes that do not fit into their columns"));
    }

    let calc = kept.as_ref().map_or_else(new_id, |kept| kept.id.0.clone());
    if kept.is_none() {
        sqlx::query(NEW_CALC)
            .bind(&calc)
            .bind(draft.project)
            .bind(draft.kind)
            .bind(draft.id)
            .bind(draft.direction)
            .bind(draft.country)
            .bind(&currency)
            .bind(input.on)
            .bind(input.net.to_string())
            .execute(&mut *db)
            .await
            .map_err(failed)?;
    }
    sqlx::query(CHANGE_CALC)
        .bind(&calc)
        .bind(draft.reference)
        .bind(draft.direction)
        .bind(draft.country)
        .bind(&currency)
        .bind(input.on)
        .bind(input.net.to_string())
        .bind(said(input.vat_rate))
        .bind(input.designated)
        .bind(said(input.work_value))
        .bind(py_strip(draft.work_note))
        .bind(said(stamp_base))
        .bind(same)
        .bind(py_strip(&input.exemption))
        .execute(&mut *db)
        .await
        .map_err(failed)?;

    for figure in &figures.0 {
        let row = row_behind(figure, input.on, rows);
        let choice = match figure.kind {
            "vat_withheld" => Some(&input.vat_withholding),
            "income_withheld" => Some(&input.income_withholding),
            "stamp_duty" => Some(&input.stamp_duty),
            _ => None,
        };
        let part = |number: Option<i64>| number.map(i32::try_from).transpose().map_err(|_| UNREADABLE);
        let params: Record =
            figure.params.0.iter().map(|(name, value)| (name.clone(), Value::from(value.as_str()))).collect();
        let query = sqlx::query(if kept.is_some() { CHANGE_LINE } else { NEW_LINE })
            .bind(&calc)
            .bind(figure.kind)
            .bind(figure.status.word())
            .bind(said(figure.amount))
            .bind(said(figure.base))
            .bind(said(figure.rate_pct))
            .bind(part(figure.numerator)?)
            .bind(part(figure.denominator)?)
            .bind(&figure.code)
            .bind(&currency)
            .bind(&figure.legal_reference)
            .bind(row.map_or("", |row| row.source_url.as_str()))
            .bind(figure.effective_from)
            .bind(row.and_then(|row| row.effective_to))
            .bind(&figure.review_status)
            .bind(figure.overridden)
            .bind(&figure.reason)
            .bind(Value::Object(params).to_string())
            .bind(choice.map_or("", |choice| choice.state.as_str()))
            .bind(choice.map_or("", |choice| py_strip(&choice.code)))
            .bind(choice.map_or("", |choice| py_strip(&choice.reason)));
        let query = if kept.is_some() {
            query
        } else {
            query.bind(new_id()).bind(draft.project).bind(draft.kind).bind(draft.id)
        };
        query.execute(&mut *db).await.map_err(failed)?;
    }
    Ok(())
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

    fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    /// Three rates as Python ships them for one country.
    pub fn rates() -> Rates {
        let row = |kind: &str, code: &str, more: serde_json::Value| {
            let mut row = json!({
                "country_code": "TR", "kind": kind, "code": code, "base": "net", "numerator": null, "denominator": null,
                "threshold_currency": "TRY", "threshold_scope": "", "threshold_measure": "",
                "threshold_applies": "at_or_above", "legal_reference": "Art. 1", "source_url": "https://example.org",
                "review_status": "confirmed", "buyer_scope": "", "labels": {"en": code}, "conditions": {},
                "payee_exemption_codes": [], "rate_pct": null, "threshold_amount": null, "cap_amount": null,
                "work_value_threshold": null, "effective_from": "2021-03-01", "effective_to": null
            });
            row.as_object_mut().unwrap().extend(more.as_object().unwrap().clone());
            row
        };
        serde_json::from_value(json!({"TR": [
            row("vat_withholding", "601", json!({"base": "vat", "numerator": 4, "denominator": 10,
                "buyer_scope": "designated_or_work_value", "work_value_threshold": "5000000"})),
            row("income_withholding", "G1", json!({"rate_pct": "5"})),
            row("stamp_duty", "D1", json!({"rate_pct": "0.948", "cap_amount": "1000.5",
                "buyer_scope": "designated_only"})),
        ]}))
        .unwrap()
    }

    fn chosen(code: &str) -> Choice {
        Choice { state: "selected".into(), code: code.into(), reason: String::new() }
    }

    fn input(net: &str) -> TaxInput {
        TaxInput {
            currency: "TRY".into(),
            places: 2,
            on: day("2026-03-31").unwrap(),
            net: num(net),
            vat_rate: Some(num("20")),
            vat_withholding: chosen("601"),
            income_withholding: chosen("G1"),
            stamp_duty: chosen("D1"),
            overrides: HashMap::new(),
            designated: Some(true),
            work_value: None,
            exemption: String::new(),
        }
    }

    fn said(input: &TaxInput) -> Vec<String> {
        let say = |figure: &Figure| figure.amount.map_or_else(|| figure.reason.clone(), |amount| amount.to_string());
        compute(input, rates().of(" tr ")).unwrap().0.iter().map(say).collect()
    }

    #[test]
    fn each_figure_is_rounded_once() {
        assert_eq!(said(&input("1000.03")), ["200.01", "80.00", "120.01", "50.00", "9.48"]);
        assert_eq!(said(&input("-1000000")), ["-200000.00", "-80000.00", "-120000.00", "-50000.00", "-1000.50"]);
        assert_eq!(said(&input("0")), ["0.00", "0.00", "0.00", "0.00", "0.00"]);
    }

    #[test]
    fn what_is_not_known_holds_the_figure() {
        let mut of = input("1000.00");
        of.designated = None;
        assert_eq!(said(&of)[1..3], ["buyer_class_unknown", "buyer_class_unknown"]);
        of.designated = Some(false);
        assert_eq!(said(&of)[1], "work_value_unknown");
        of.work_value = Some(num("4999999.99"));
        assert_eq!(said(&of)[1..], ["below_work_value", "200.00", "50.00", "buyer_not_designated"]);
        of.vat_rate = None;
        assert_eq!(said(&of)[..3], ["vat_rate_unknown"; 3]);
        of.stamp_duty = chosen("D9");
        of.income_withholding = Choice::unset();
        assert_eq!(said(&of)[3..], ["not_chosen", "no_rate_on_date"]);
    }

    #[test]
    fn an_amount_of_a_person_keeps_what_it_replaced() {
        let mut of = input("1000.00");
        let by = |amount, reason: &str| Override { amount: num(amount), reason: reason.into(), by: "u".into() };
        of.overrides.insert("income_withheld", by("12", " agreed "));
        of.overrides.insert("stamp_duty", by("1.005", "x"));
        let figures = compute(&of, rates().of("TR")).unwrap();
        let income = figures.get("income_withheld").unwrap();
        assert_eq!(income.amount.unwrap().to_string(), "12.00");
        assert_eq!(income.params, Notes::of(&[("reason", "agreed"), ("by", "u"), ("computed", "50.00")]));
        assert_eq!(figures.get("stamp_duty").unwrap().reason, "override_precision");
    }

    #[test]
    fn stored_amounts_keep_the_decimals_of_their_currency() {
        let decimals: Decimals =
            serde_json::from_value(json!({"TRY": {"decimals": 2}, "JPY": {"decimals": 0}})).unwrap();
        let read = |text, currency| decimals.amount(Some(num(text)), currency).map(|read| read.unwrap().to_string());
        assert_eq!(read("8000.0000", "try").unwrap(), "8000.00");
        assert_eq!(read("8000.0000", "JPY").unwrap(), "8000");
        assert_eq!(read("80.5000", "XXX").unwrap(), "80.5");
        assert!(read("0.5000", "JPY").is_err());
    }
}
