//! What the open risks may still cost against the contingency the budget holds, and the money an
//! occurred risk draws from it once a person confirmed it (`risk/contingency.py`).

use std::{
    cmp::Ordering,
    collections::{BTreeMap, BTreeSet, HashMap, HashSet},
};

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Outcome, Principal, Refusal, Reply, Stop, Written,
    bill::{amount_of, minor_units, text_of},
    body::{id, stripped},
    commitment,
    json::dumps,
    num::{Num, Plain},
    stored::{self, Record, failed},
    text::{is_id, py_strip},
    write::{Event, Update},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::{FromRow, PgConnection};

use crate::change::money;

const RISKS: &str = "\
    SELECT r.id, r.code, r.title, r.status, r.probability, r.impact_cost, r.currency \
      FROM oe_risk_register r WHERE r.project_id = $1 ORDER BY r.created_at, r.id";

macro_rules! lines {
    ($lock:literal) => {
        concat!(
            "SELECT b.id, b.wbs_id, coalesce(b.currency_code, '') AS currency_code, b.revised_budget::text AS allocated, b.metadata::text AS metadata ",
            "FROM oe_finance_budget b WHERE b.project_id = $1 AND lower(coalesce(b.category, '')) = 'contingency' ",
            "ORDER BY b.created_at, b.wbs_id, b.id",
            $lock
        )
    };
}

const LINES: &str = lines!("");
const LINES_LOCKED: &str = lines!(" FOR UPDATE");
const PROJECT: &str = "SELECT currency, fx_rates::text FROM oe_projects_project WHERE id = $1";
const PREFIX: &str = "contingency_drawdown:";
/// With more outcomes than this Python takes the normal distribution.
const MOST_OUTCOMES: usize = 32_768;
/// The eightieth percentile of the standard normal distribution.
const Z80: Num = Num::new(8_416_212_335_729_143, 16);
const ODD: Stop = Stop::Forward("a drawdown of another shape");
const TOO_LONG: Stop = Stop::Forward("amounts with more digits than are kept here");

fn code(text: &str) -> String {
    py_strip(text).to_uppercase()
}

fn quantized(amount: Num, currency: &str) -> Result<Plain, Stop> {
    amount.round(minor_units(currency)).map(Plain)
}

#[derive(FromRow)]
struct Row {
    id: String,
    code: String,
    title: String,
    status: String,
    probability: String,
    impact_cost: String,
    currency: String,
}

struct Risk {
    id: String,
    code: String,
    title: String,
    status: String,
    chance: Num,
    impact: Num,
    currency: String,
}

impl Risk {
    fn read(row: Row) -> Result<Self, Stop> {
        let chance = Num::read(&row.probability)?.unwrap_or(Num::ZERO);
        let chance = if chance.is_negative() {
            Num::ZERO
        } else if chance.compare(Num::ONE)?.is_gt() {
            Num::ONE
        } else {
            chance
        };
        Ok(Self {
            id: row.id,
            code: row.code,
            title: row.title,
            status: py_strip(&row.status).to_lowercase(),
            chance,
            impact: Num::read(&row.impact_cost)?.unwrap_or(Num::ZERO),
            currency: code(&row.currency),
        })
    }

    fn loss(&self) -> Num {
        if self.impact.is_negative() { Num::ZERO } else { self.impact }
    }
}

#[derive(FromRow)]
struct LineRow {
    id: String,
    wbs_id: Option<String>,
    currency_code: String,
    allocated: Num,
    metadata: Option<String>,
}

struct Line {
    id: String,
    wbs_id: Option<String>,
    currency: String,
    allocated: Num,
    metadata: Record,
    drawdowns: Vec<Drawdown>,
}

impl Line {
    fn read(row: LineRow, project_currency: &str) -> Result<Self, Stop> {
        let metadata: Record = match row.metadata.as_deref() {
            None | Some("null") => Record::new(),
            Some(text) => stored::read(text).ok_or(ODD)?,
        };
        let currency = code(&row.currency_code);
        let fallback = if currency.is_empty() { project_currency } else { &currency };
        let mut drawdowns = Vec::new();
        for (key, raw) in &metadata {
            if let Some(source) = key.strip_prefix(PREFIX) {
                drawdowns.extend(Drawdown::read(source, raw, fallback)?);
            }
        }
        Ok(Self { id: row.id, wbs_id: row.wbs_id, currency, allocated: row.allocated, metadata, drawdowns })
    }
}

struct Drawdown {
    source: String,
    risk_id: String,
    amount: Num,
    currency: String,
    code: String,
    title: String,
    by: String,
    at: String,
    note: String,
}

impl Drawdown {
    /// `None` for what is no usable record.
    fn read(source: &str, raw: &Value, line_currency: &str) -> Result<Option<Self>, Stop> {
        let of_source = source.strip_prefix("risk:").unwrap_or("").to_owned();
        let empty = Record::new();
        let (fields, amount) = match raw {
            Value::Object(fields) => (fields, fields.get("amount")),
            Value::Array(_) => return Err(ODD),
            other => (&empty, Some(other)),
        };
        let amount = amount_of(amount)?;
        if !amount.is_positive() {
            return Ok(None);
        }
        let text = |name: &str| match fields.get(name) {
            None | Some(Value::Null) => Ok(String::new()),
            Some(Value::String(text)) => Ok(text.clone()),
            Some(_) => Err(ODD),
        };
        let (named, currency) = (text("risk_id")?, code(&text("currency")?));
        let risk_id = if named.is_empty() { of_source } else { named };
        if !risk_id.is_empty() && !is_id(&risk_id) {
            return Err(ODD);
        }
        Ok(Some(Self {
            source: source.to_owned(),
            risk_id,
            amount,
            currency: if currency.is_empty() { code(line_currency) } else { currency },
            code: text("risk_code")?,
            title: text("risk_title")?,
            by: text("confirmed_by")?,
            at: text("confirmed_at")?,
            note: text("note")?,
        }))
    }
}

/// The currency of the card and the rates into it.
struct Rates {
    base: String,
    rates: HashMap<String, Num>,
}

impl Rates {
    fn of(&self, currency: &str) -> Option<Option<Num>> {
        if currency.is_empty() || currency == self.base {
            Some(None)
        } else {
            self.rates.get(currency).copied().map(Some)
        }
    }

    fn to_base(&self, amount: Num, currency: &str) -> Result<Option<Num>, Stop> {
        self.of(currency).map(|rate| rate.map_or(Ok(amount), |rate| amount.times(rate))).transpose()
    }

    fn out_of_base(&self, amount: Num, currency: &str) -> Result<Option<Num>, Stop> {
        self.of(currency).map(|rate| rate.map_or(Ok(amount), |rate| amount.over(rate))).transpose()
    }

    /// An amount of one currency in another, by way of the base.
    fn between(&self, amount: Num, from: &str, to: &str) -> Result<Option<Num>, Stop> {
        match self.to_base(amount, from)? {
            Some(amount) => self.out_of_base(amount, to),
            None => Ok(None),
        }
    }
}

fn rates(text: Option<&str>) -> Result<HashMap<String, Num>, Stop> {
    let shape = Stop::Forward("exchange rates of another shape");
    let listed: Value = text.map(serde_json::from_str).transpose().map_err(|_| shape)?.unwrap_or(Value::Null);
    let mut rates = HashMap::new();
    for entry in listed.as_array().into_iter().flatten().filter_map(Value::as_object) {
        let (code, rate) = (code(&text_of(entry, "code")?), amount_of(entry.get("rate"))?);
        if !code.is_empty() && rate.is_positive() {
            rates.insert(code, rate);
        }
    }
    Ok(rates)
}

struct Inputs {
    risks: Vec<Risk>,
    lines: Vec<Line>,
    project_currency: String,
    rates: HashMap<String, Num>,
}

impl Inputs {
    async fn read(db: &mut PgConnection, project: &str, lines: &'static str) -> Result<Self, Stop> {
        let found: Option<(Option<String>, Option<String>)> =
            sqlx::query_as(PROJECT).bind(project).fetch_optional(&mut *db).await?;
        let (currency, listed) = found.ok_or(Stop::Forward("no such project"))?;
        let project_currency = code(currency.as_deref().unwrap_or(""));
        let risks: Vec<Row> = sqlx::query_as(RISKS).bind(project).fetch_all(&mut *db).await.map_err(failed)?;
        let lines: Vec<LineRow> = sqlx::query_as(lines).bind(project).fetch_all(db).await.map_err(failed)?;
        Ok(Self {
            risks: risks.into_iter().map(Risk::read).collect::<Result<_, _>>()?,
            lines: lines.into_iter().map(|line| Line::read(line, &project_currency)).collect::<Result<_, _>>()?,
            rates: rates(listed.as_deref())?,
            project_currency,
        })
    }

    /// A project without a currency takes the one all its amounts share.
    fn base(&self, with_drawdowns: bool) -> String {
        if !self.project_currency.is_empty() {
            return self.project_currency.clone();
        }
        let drawn = self.lines.iter().flat_map(|line| &line.drawdowns).filter(|_| with_drawdowns);
        let codes: BTreeSet<&str> = (self.risks.iter().map(|risk| risk.currency.as_str()))
            .chain(self.lines.iter().map(|line| line.currency.as_str()))
            .chain(drawn.map(|drawdown| drawdown.currency.as_str()))
            .filter(|code| !code.is_empty())
            .collect();
        if codes.len() == 1 { codes.into_iter().next().unwrap_or("").to_owned() } else { String::new() }
    }

    /// The line a drawdown lands on when nobody picks one.
    fn default_line(&self, base: &str) -> Option<&Line> {
        if let [only] = self.lines.as_slice() {
            return Some(only);
        }
        let mut fitting = self.lines.iter().filter(|line| line.currency.is_empty() || line.currency == base);
        fitting.next().filter(|_| fitting.next().is_none())
    }
}

/// The square root with at least eighteen digits. Python keeps 28, and the result is rounded to money.
fn root(value: Num) -> Result<Num, Stop> {
    let mut digits = Plain(value).to_string().replace('.', "").trim_start_matches('0').to_owned();
    let mut places = value.places();
    while digits.len() < 37 || places % 2 == 1 {
        digits.push('0');
        places += 1;
    }
    let square: u128 = digits.parse().map_err(|_| TOO_LONG)?;
    Ok(Num::new(square.isqrt(), places / 2))
}

/// The median and the eightieth percentile of what risks that happen or not cost together.
fn percentiles(outcomes: &[(Num, Num)]) -> Result<(Num, Num, &'static str), Stop> {
    let live: Vec<(Num, Num)> =
        outcomes.iter().filter(|(chance, loss)| chance.is_positive() && loss.is_positive()).copied().collect();
    if live.is_empty() {
        return Ok((Num::ZERO, Num::ZERO, "exact"));
    }
    // All losses as whole numbers of the smallest unit, so that equal totals are found.
    let places = live.iter().map(|(_, loss)| loss.places()).max().unwrap_or(0);
    let mut spread: Vec<(u128, f64)> = vec![(0, 1.0)];
    let mut is_exact = true;
    for (chance, loss) in &live {
        let chance = chance.float()?;
        let digits: u128 = Plain(loss.round(places)?).to_string().replace('.', "").parse().map_err(|_| TOO_LONG)?;
        spread = happened(&spread, chance, digits)?;
        if spread.len() > MOST_OUTCOMES {
            is_exact = false;
            break;
        }
    }
    if is_exact {
        let at = |share: f64| {
            let mut running = 0.0;
            let found = spread.iter().find(|(_, weight)| {
                running += weight;
                running >= share - 1e-12
            });
            found.or(spread.last()).map_or(Num::ZERO, |(total, _)| Num::new(*total, places))
        };
        return Ok((at(0.5), at(0.8), "exact"));
    }

    let (mut mean, mut variance, mut ceiling) = (Num::ZERO, Num::ZERO, Num::ZERO);
    for (chance, loss) in &live {
        mean = mean.plus(chance.times(*loss)?)?;
        variance = variance.plus(chance.times(Num::ONE.minus(*chance)?)?.times(*loss)?.times(*loss)?)?;
        ceiling = ceiling.plus(*loss)?;
    }
    let high = mean.plus(Z80.times(root(variance)?)?)?;
    let least = |value: Num| Ok::<_, Stop>(if value.compare(ceiling)?.is_gt() { ceiling } else { value });
    Ok((least(mean)?, least(high)?, "normal_approximation"))
}

/// The outcomes with one more risk, in order of the total.
fn happened(spread: &[(u128, f64)], chance: f64, loss: u128) -> Result<Vec<(u128, f64)>, Stop> {
    let mut hits = Vec::with_capacity(spread.len());
    for (total, weight) in spread {
        let total = total.checked_add(loss).filter(|total| *total < 10u128.pow(28)).ok_or(TOO_LONG)?;
        hits.push((total, weight * chance));
    }
    if chance >= 1.0 {
        return Ok(hits);
    }
    let mut misses = spread.iter().map(|(total, weight)| (*total, weight * (1.0 - chance))).peekable();
    let mut hits = hits.into_iter().peekable();
    let mut joined = Vec::with_capacity(spread.len() * 2);
    loop {
        let order = match (misses.peek(), hits.peek()) {
            (Some(miss), Some(hit)) => miss.0.cmp(&hit.0),
            (Some(_), None) => Ordering::Less,
            (None, Some(_)) => Ordering::Greater,
            (None, None) => return Ok(joined),
        };
        let miss = if order.is_le() { misses.next() } else { None };
        let hit = if order.is_ge() { hits.next() } else { None };
        match (miss, hit) {
            (Some((total, a)), Some((_, b))) => joined.push((total, a + b)),
            (Some(one), None) | (None, Some(one)) => joined.push(one),
            (None, None) => return Ok(joined),
        }
    }
}

#[derive(Serialize)]
struct LineShown {
    budget_id: String,
    wbs_id: Option<String>,
    currency: String,
    allocated: Plain,
    drawn: Plain,
    remaining: Plain,
    converted: bool,
}

#[derive(Serialize)]
struct DrawdownShown {
    risk_id: Option<String>,
    risk_code: String,
    risk_title: String,
    budget_id: String,
    amount: Plain,
    currency: String,
    confirmed_by: Option<String>,
    confirmed_at: Option<String>,
    note: String,
}

#[derive(Serialize)]
struct Pending {
    risk_id: String,
    risk_code: String,
    risk_title: String,
    impact_cost: Plain,
    currency: String,
    proposed_amount: Option<Plain>,
    proposed_currency: String,
    proposed_budget_id: Option<String>,
}

#[derive(Serialize)]
struct Position {
    currency: String,
    emv: Plain,
    p50: Plain,
    p80: Plain,
    percentile_method: &'static str,
    emv_by_currency: BTreeMap<String, Plain>,
    allocated: Plain,
    drawn: Plain,
    remaining: Plain,
    coverage_gap: Plain,
    state: &'static str,
    active_risk_count: usize,
    excluded_closed_count: usize,
    excluded_drawn_count: usize,
    unconverted_emv: BTreeMap<String, Plain>,
    missing_fx_rates: BTreeSet<String>,
    lines: Vec<LineShown>,
    drawdowns: Vec<DrawdownShown>,
    pending: Vec<Pending>,
}

fn add(sums: &mut BTreeMap<String, Num>, code: &str, amount: Num) -> Result<(), Stop> {
    let sum = sums.entry(code.to_owned()).or_insert(Num::ZERO);
    *sum = sum.plus(amount)?;
    Ok(())
}

fn or_base<'a>(currency: &'a str, base: &'a str) -> &'a str {
    if currency.is_empty() { base } else { currency }
}

fn filled(text: &str) -> Option<String> {
    (!text.is_empty()).then(|| text.to_owned())
}

/// The open risks: what they may cost, and what is still to be confirmed.
#[derive(Default)]
struct Exposure {
    total: Option<Num>,
    by_currency: BTreeMap<String, Num>,
    unconverted: BTreeMap<String, Num>,
    missing: BTreeSet<String>,
    outcomes: Vec<(Num, Num)>,
    active: usize,
    closed: usize,
    drawn: usize,
    pending: Vec<Pending>,
}

fn exposure(inputs: &Inputs, fx: &Rates) -> Result<Exposure, Stop> {
    let drawn: HashSet<&str> = (inputs.lines.iter().flat_map(|line| &line.drawdowns))
        .map(|drawdown| drawdown.risk_id.as_str())
        .filter(|risk| !risk.is_empty())
        .collect();
    let mut found = Exposure::default();
    let mut total = Num::ZERO;
    for risk in &inputs.risks {
        if drawn.contains(risk.id.as_str()) {
            found.drawn += 1;
            continue;
        }
        let weight = match risk.status.as_str() {
            "closed" => {
                found.closed += 1;
                continue;
            }
            "occurred" => {
                found.pending.push(pending(risk, inputs, fx)?);
                Num::ONE
            }
            _ => {
                found.active += 1;
                risk.chance
            }
        };
        let expected = weight.times(risk.loss())?;
        add(&mut found.by_currency, or_base(&risk.currency, &fx.base), expected)?;
        match fx.to_base(risk.loss(), &risk.currency)? {
            Some(loss) => {
                total = total.plus(weight.times(loss)?)?;
                found.outcomes.push((weight, loss));
            }
            None => {
                found.missing.insert(risk.currency.clone());
                add(&mut found.unconverted, &risk.currency, expected)?;
            }
        }
    }
    found.total = Some(total);
    Ok(found)
}

/// An occurred risk with the amount the dialog starts from.
fn pending(risk: &Risk, inputs: &Inputs, fx: &Rates) -> Result<Pending, Stop> {
    let target = inputs.default_line(&fx.base);
    let wanted = target.map_or("", |line| line.currency.as_str());
    let proposed = match target {
        None => None,
        Some(_) if wanted.is_empty() || risk.currency.is_empty() || risk.currency == wanted => Some(risk.loss()),
        Some(_) => fx.between(risk.loss(), &risk.currency, wanted)?,
    };
    let currency = or_base(wanted, &fx.base);
    Ok(Pending {
        risk_id: risk.id.clone(),
        risk_code: risk.code.clone(),
        risk_title: risk.title.clone(),
        impact_cost: quantized(risk.loss(), or_base(&risk.currency, &fx.base))?,
        currency: or_base(&risk.currency, &fx.base).to_owned(),
        proposed_amount: proposed.map(|amount| quantized(amount, currency)).transpose()?,
        proposed_currency: currency.to_owned(),
        proposed_budget_id: target.map(|line| line.id.clone()),
    })
}

fn position(mut inputs: Inputs) -> Result<Position, Stop> {
    let fx = Rates { base: inputs.base(true), rates: std::mem::take(&mut inputs.rates) };
    let base = fx.base.clone();
    let mut risks = exposure(&inputs, &fx)?;
    let expected = risks.total.unwrap_or(Num::ZERO);
    let (p50, p80, method) = percentiles(&risks.outcomes)?;

    let (mut allocated, mut drawn) = (Num::ZERO, Num::ZERO);
    let (mut lines, mut drawdowns) = (Vec::new(), Vec::new());
    for line in &inputs.lines {
        let mut from_line = Num::ZERO;
        for taken in &line.drawdowns {
            let moved = !taken.currency.is_empty() && !line.currency.is_empty() && taken.currency != line.currency;
            let amount =
                if moved { fx.between(taken.amount, &taken.currency, &line.currency)? } else { Some(taken.amount) };
            match amount {
                Some(amount) => from_line = from_line.plus(amount)?,
                None => {
                    risks.missing.insert(taken.currency.clone());
                }
            }
            drawdowns.push(DrawdownShown {
                risk_id: filled(&taken.risk_id),
                risk_code: taken.code.clone(),
                risk_title: taken.title.clone(),
                budget_id: line.id.clone(),
                amount: quantized(taken.amount, &taken.currency)?,
                currency: taken.currency.clone(),
                confirmed_by: filled(&taken.by),
                confirmed_at: filled(&taken.at),
                note: taken.note.clone(),
            });
        }
        let in_base = (fx.to_base(line.allocated, &line.currency)?, fx.to_base(from_line, &line.currency)?);
        let converted = if let (Some(held), Some(taken)) = in_base {
            allocated = allocated.plus(held)?;
            drawn = drawn.plus(taken)?;
            true
        } else {
            risks.missing.insert(line.currency.clone());
            false
        };
        let currency = or_base(&line.currency, &base);
        lines.push(LineShown {
            budget_id: line.id.clone(),
            wbs_id: line.wbs_id.clone(),
            currency: currency.to_owned(),
            allocated: quantized(line.allocated, currency)?,
            drawn: quantized(from_line, currency)?,
            remaining: quantized(line.allocated.minus(from_line)?, currency)?,
            converted,
        });
    }
    drawdowns.sort_by(|a, b| (&a.confirmed_at, &a.risk_code).cmp(&(&b.confirmed_at, &b.risk_code)));

    let remaining = allocated.minus(drawn)?;
    let (emv, left) = (quantized(expected, &base)?, quantized(remaining, &base)?);
    let state = if inputs.lines.is_empty() {
        "no_allocation"
    } else if left.0.is_negative() {
        "overdrawn"
    } else if left.0.compare(emv.0)?.is_lt() {
        "shortfall"
    } else {
        "covered"
    };
    let shown = |sums: BTreeMap<String, Num>| -> Result<BTreeMap<String, Plain>, Stop> {
        sums.into_iter().map(|(code, sum)| Ok((code.clone(), quantized(sum, &code)?))).collect()
    };
    risks.unconverted.retain(|_, sum| !sum.is_zero());
    risks.missing.retain(|code| !code.is_empty());
    Ok(Position {
        emv,
        p50: quantized(p50, &base)?,
        p80: quantized(p80, &base)?,
        percentile_method: method,
        emv_by_currency: shown(risks.by_currency)?,
        allocated: quantized(allocated, &base)?,
        drawn: quantized(drawn, &base)?,
        remaining: left,
        coverage_gap: quantized(remaining.minus(expected)?, &base)?,
        state,
        active_risk_count: risks.active,
        excluded_closed_count: risks.closed,
        excluded_drawn_count: risks.drawn,
        unconverted_emv: shown(risks.unconverted)?,
        missing_fx_rates: risks.missing,
        lines,
        drawdowns,
        pending: risks.pending,
        currency: base,
    })
}

pub async fn shown(ctx: Ctx, _: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&position(Inputs::read(&mut db, ctx.project()?, LINES).await?)?)
}

pub struct Asked {
    amount: Num,
    budget_id: Option<String>,
    note: String,
}

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let amount = |value: &Value| money(value).filter(|sum| sum.is_positive());
        Ok(Self {
            amount: fields.get("amount", amount)?.required()?,
            budget_id: fields.get("budget_id", id)?.optional(),
            note: fields.get("note", stripped(0, 1000))?.or(String::new())?,
        })
    }
}

fn refused(status: StatusCode, text: &'static str) -> Stop {
    Refusal::new(status, text).into()
}

/// Write the metadata of a line.
async fn keep(change: &mut Change, line: &str, metadata: Record) -> Result<(), Stop> {
    let mut update = Update::new("oe_finance_budget");
    update.put("metadata", dumps(&Value::Object(metadata)), "::text::json");
    update.run(line, change.db()).await?;
    Ok(())
}

async fn now_held(change: &mut Change, project: &str) -> Result<Reply, Stop> {
    Reply::json(&position(Inputs::read(change.db(), project, LINES).await?)?)
}

fn event(name: &'static str, risk_id: &str, data: Value) -> Events {
    Events::Send(vec![Event { name, source_module: "oe_risk", object: format!("risk:{risk_id}"), data }])
}

pub async fn confirm(ctx: Ctx, user: Principal, asked: Asked, mut change: Change) -> Result<Written, Stop> {
    let (project, risk_id) = (ctx.project()?.to_owned(), ctx.id("risk_id")?.to_owned());
    let history = History::Silent("Python writes none for this");
    let risk: Option<(String, String, String)> =
        sqlx::query_as("SELECT status, code, title FROM oe_risk_register WHERE id = $1 AND project_id = $2")
            .bind(&risk_id)
            .bind(&project)
            .fetch_optional(change.db())
            .await?;
    let (status, risk_code, title) = risk.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Risk item not found"))?;
    if py_strip(&status).to_lowercase() != "occurred" {
        let text = "Only a risk that has occurred can draw on contingency. Set its status to Occurred first.";
        return Err(refused(StatusCode::CONFLICT, text));
    }
    let inputs = Inputs::read(change.db(), &project, LINES_LOCKED).await?;
    if inputs.lines.is_empty() {
        let text = "This project has no contingency line in its finance budget. \
                    Add a budget line with the category Contingency first.";
        return Err(refused(StatusCode::CONFLICT, text));
    }
    let base = inputs.base(false);
    let target = match &asked.budget_id {
        Some(wanted) => inputs
            .lines
            .iter()
            .find(|line| line.id == *wanted)
            .ok_or_else(|| refused(StatusCode::NOT_FOUND, "Contingency budget line not found for this project"))?,
        None => inputs.default_line(&base).ok_or_else(|| {
            let text = "This project has several contingency lines. Choose the one to draw from.";
            refused(StatusCode::UNPROCESSABLE_ENTITY, text)
        })?,
    };
    let (target_id, currency) = (target.id.clone(), or_base(&target.currency, &base).to_owned());
    let amount = quantized(asked.amount, &currency)?;
    let source = format!("risk:{risk_id}");
    let is_known = match target.drawdowns.iter().find(|drawdown| drawdown.source == source) {
        Some(known) => known.amount.compare(amount.0)?.is_eq() && known.note == asked.note,
        None => false,
    };
    if is_known {
        let reply = Reply::json(&position(inputs)?)?;
        return Ok(change.done(reply, history, Events::Silent("the same drawdown is recorded already")));
    }
    commitment::enforce(change.db(), &project).await?;

    let now = change.now().await?;
    let record = json!({
        "amount": amount,
        "currency": currency,
        "risk_id": risk_id,
        "risk_code": risk_code,
        "risk_title": title,
        "confirmed_by": user.id,
        "confirmed_at": format!("{}+00:00", now.trim_end_matches('Z')),
        "note": asked.note,
    });
    let key = format!("{PREFIX}{source}");
    for line in inputs.lines {
        let mut metadata = line.metadata;
        if line.id == target_id {
            metadata.insert(key.clone(), record.clone());
        } else if metadata.shift_remove(&key).is_none() {
            continue;
        }
        keep(&mut change, &line.id, metadata).await?;
    }
    let data = json!({
        "project_id": project,
        "risk_id": risk_id,
        "budget_id": target_id,
        "amount": amount,
        "currency": currency,
        "confirmed_by": user.id,
    });
    let reply = now_held(&mut change, &project).await?;
    Ok(change.done(reply, history, event("risk.contingency.drawdown_confirmed", &risk_id, data)))
}

pub async fn reverse(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (project, risk_id) = (ctx.project()?.to_owned(), ctx.id("risk_id")?.to_owned());
    let inputs = Inputs::read(change.db(), &project, LINES_LOCKED).await?;
    let source = format!("risk:{risk_id}");
    let holds = |line: &&Line| line.drawdowns.iter().any(|drawdown| drawdown.source == source);
    let holder = inputs.lines.iter().find(holds).map(|line| line.id.clone());
    let text = "No contingency drawdown is recorded for this risk";
    let holder = holder.ok_or_else(|| refused(StatusCode::NOT_FOUND, text))?;
    let released: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_commitment_item WHERE project_id = $1 AND risk_id = $2 \
         AND commitment_type = 'contingency_drawdown' AND status IN ('released', 'committed', 'closed'))",
    )
    .bind(&project)
    .bind(&risk_id)
    .fetch_one(change.db())
    .await?;
    if released {
        return Err(Stop::Forward("a released commitment, which Python names"));
    }
    let key = format!("{PREFIX}{source}");
    for line in inputs.lines {
        let mut metadata = line.metadata;
        if metadata.shift_remove(&key).is_some() {
            keep(&mut change, &line.id, metadata).await?;
        }
    }
    let data = json!({"project_id": project, "risk_id": risk_id, "budget_id": holder, "reversed_by": user.id});
    let reply = now_held(&mut change, &project).await?;
    let history = History::Silent("Python writes none for this");
    Ok(change.done(reply, history, event("risk.contingency.drawdown_reversed", &risk_id, data)))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    fn risk(id: u8, status: &str, chance: &str, impact: &str, currency: &str) -> Risk {
        Risk {
            id: format!("7c2e0000-0000-4000-8004-00000000000{id}"),
            code: format!("R-{id}"),
            title: String::new(),
            status: status.to_owned(),
            chance: num(chance),
            impact: num(impact),
            currency: currency.to_owned(),
        }
    }

    fn line(metadata: &str) -> Line {
        let row = LineRow {
            id: "line".to_owned(),
            wbs_id: None,
            currency_code: " eur ".to_owned(),
            allocated: num("1000.00"),
            metadata: Some(metadata.to_owned()),
        };
        Line::read(row, "").unwrap()
    }

    #[test]
    fn roots() {
        for (square, wanted) in [("4", "2.000000000000"), ("2", "1.414213562373"), ("12345.678", "111.111106555555")] {
            assert_eq!(Plain(root(num(square)).unwrap().round(12).unwrap()).to_string(), wanted);
        }
        assert!(root(Num::ZERO).unwrap().is_zero());
    }

    #[test]
    fn two_risks_have_four_outcomes() {
        let found = percentiles(&[(num("0.5"), num("100")), (num("0.2"), num("50.5"))]).unwrap();
        assert_eq!(
            (found.0.to_string(), found.1.to_string(), found.2),
            ("50.5".to_owned(), "100.0".to_owned(), "exact")
        );
        let certain = percentiles(&[(Num::ONE, num("7"))]).unwrap();
        assert_eq!((certain.0.to_string(), certain.1.to_string()), ("7".to_owned(), "7".to_owned()));
        let many: Vec<(Num, Num)> = (0..20).map(|at| (num("0.5"), Num::new(1 << at, 0))).collect();
        let (p50, p80, method) = percentiles(&many).unwrap();
        assert_eq!((Plain(p50).to_string(), method), ("524287.5".to_owned(), "normal_approximation"));
        assert!(p80.compare(p50).unwrap().is_gt());
    }

    #[test]
    fn a_position() {
        let drawn = r#"{"contingency_drawdown:risk:7c2e0000-0000-4000-8004-000000000003": {"amount": "200"},
            "contingency_drawdown:x": {"amount": "0"}, "other": 1}"#;
        let inputs = Inputs {
            risks: vec![
                risk(1, "open", "0.5", "300", "EUR"),
                risk(2, "occurred", "0.1", "10", "CHF"),
                risk(3, "occurred", "0.1", "400", "EUR"),
                risk(4, "closed", "1", "400", "EUR"),
                risk(5, "open", "0.5", "8", "USD"),
            ],
            lines: vec![line(drawn)],
            project_currency: "EUR".to_owned(),
            rates: HashMap::from([("CHF".to_owned(), num("1.1"))]),
        };
        let found = serde_json::to_value(position(inputs).unwrap()).unwrap();
        assert_eq!((&found["emv"], &found["p50"]), (&json!("161.00"), &json!("11.00")));
        assert_eq!((&found["remaining"], &found["coverage_gap"]), (&json!("800.00"), &json!("639.00")));
        assert_eq!((&found["state"], &found["missing_fx_rates"]), (&json!("covered"), &json!(["USD"])));
        assert_eq!(found["unconverted_emv"], json!({"USD": "4.00"}));
        assert_eq!(found["pending"][0]["proposed_amount"], json!("11.00"));
        assert_eq!((&found["excluded_drawn_count"], &found["excluded_closed_count"]), (&json!(1), &json!(1)));
    }
}
