//! The rate map of a base currency and the split of a movement into scope and rate, `service.py`.
//! Whatever Python refuses is left to Python, which words the refusal.

use std::collections::BTreeMap;

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Outcome, Principal, Reply, Stop, Written, ask,
    bill::minor_units,
    body, moment,
    num::{Num, Plain},
    stored::Id,
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;

const REFUSED: Stop = Stop::Forward("Python words this refusal");

/// The rates shipped with Python, used when nothing is on file.
const SEED: &str = include_str!("../../../../backend/app/modules/fx/fx_seed.json");

fn code(text: &str) -> Result<String, Stop> {
    let code = py_strip(text).to_ascii_uppercase();
    if code.len() == 3 && code.bytes().all(|b| b.is_ascii_alphabetic()) { Ok(code) } else { Err(REFUSED) }
}

/// `_q_rate`: six decimals, or twelve digits of a rate below 1 that six would cut.
fn q_rate(rate: Num) -> Result<Num, Stop> {
    let coarse = rate.round(6)?;
    if rate.is_zero() || rate.abs().compare(Num::ONE)?.is_ge() {
        return Ok(coarse);
    }
    let text = Plain(rate.abs()).to_string();
    let decimals = text.split_once('.').map_or("", |(_, decimals)| decimals);
    let zeros = u32::try_from(decimals.len() - decimals.trim_start_matches('0').len()).map_err(|_| REFUSED)?;
    let fine = rate.round(12 + zeros)?;
    let coarse = fine.round(6)?;
    Ok(if coarse.compare(fine)?.is_eq() { coarse } else { fine })
}

/// A rate map with all there is to say about where it came from, `ResolvedRates`.
pub(crate) struct Resolved {
    pub(crate) base: String,
    pub(crate) rates: BTreeMap<String, Num>,
    pub(crate) provenance: Provenance,
    asked: Option<String>,
}

#[derive(Serialize, Clone)]
pub(crate) struct Provenance {
    pub(crate) as_of: Option<String>,
    pub(crate) source: String,
    origin: &'static str,
    source_ref: String,
    fetched_at: Option<String>,
    pub(crate) rate_set_id: Option<String>,
    pub(crate) is_locked: bool,
    covers_requested_date: bool,
}

impl Resolved {
    fn coverage_note(&self) -> String {
        match &self.asked {
            Some(asked) if !self.provenance.covers_requested_date => {
                let as_of = self.provenance.as_of.as_deref().unwrap_or("an unknown date");
                let source = &self.provenance.source;
                format!("No rate set is on file for {asked}; applied the {as_of} rates from {source} instead.")
            }
            _ => String::new(),
        }
    }
}

#[derive(sqlx::FromRow)]
struct Head {
    id: Id,
    base_currency: String,
    rate_date: String,
    source: String,
    source_ref: String,
    fetched_at: String,
    is_locked: bool,
}

#[derive(sqlx::FromRow)]
struct Cached {
    currency: String,
    rate: Num,
    rate_date: Option<String>,
    source: String,
}

macro_rules! head {
    ($rest:literal) => {
        concat!(
            "SELECT s.id, s.base_currency, to_char(s.rate_date, 'YYYY-MM-DD') AS rate_date, s.source, s.source_ref, ",
            moment!("s.fetched_at"),
            " AS fetched_at, s.is_locked FROM oe_fx_rate_set s WHERE ",
            $rest
        )
    };
}

/// `_rebase`
fn rebase(mut rates: BTreeMap<String, Num>, from: &str, to: &str) -> Result<BTreeMap<String, Num>, Stop> {
    rates.insert(from.to_uppercase(), Num::ONE);
    let divisor = rates.remove(to).ok_or(REFUSED)?;
    if divisor.is_zero() {
        return Err(Stop::Forward("a rate of zero to divide by"));
    }
    rates.into_iter().map(|(currency, value)| Ok((currency, value.over(divisor)?))).collect()
}

fn seed(base: &str, asked: Option<&str>) -> Result<Resolved, Stop> {
    const ODD: Stop = Stop::Forward("a seed file of another form");
    let file: Value = serde_json::from_str(SEED).map_err(|_| ODD)?;
    let text = |name: &str| file.get(name).and_then(Value::as_str).ok_or(ODD);
    let (seed_base, date) = (text("base")?.to_uppercase(), text("date")?.to_owned());
    let mut rates = BTreeMap::new();
    for (currency, value) in file.get("rates").and_then(Value::as_object).ok_or(ODD)? {
        let rate = body::amount(value).ok_or(ODD)?;
        if rate.is_positive() {
            rates.insert(currency.to_uppercase(), rate);
        }
    }
    if base != seed_base {
        rates = rebase(rates, &seed_base, base)?;
    }
    Ok(Resolved {
        base: base.to_owned(),
        rates,
        provenance: Provenance {
            covers_requested_date: asked.is_none_or(|asked| date.as_str() <= asked),
            as_of: Some(date),
            source: "seed".to_owned(),
            origin: "seed",
            source_ref: text("note")?.to_owned(),
            fetched_at: None,
            rate_set_id: None,
            is_locked: false,
        },
        asked: asked.map(str::to_owned),
    })
}

/// `resolve_rates`: the set asked for by name, else the newest set of the day, the old cache, the seed.
pub(crate) async fn resolve(ctx: &Ctx, base: &str, asked: Option<&str>, set: Option<&str>) -> Result<Resolved, Stop> {
    const NAMED: &str = head!("s.id = $1");
    const NEWEST: &str = head!(
        "s.base_currency = $1 AND ($2::text IS NULL OR s.rate_date <= $2::text::date) \
         ORDER BY s.rate_date DESC, s.fetched_at DESC LIMIT 1"
    );
    let head: Option<Head> = match set {
        Some(set) => Some(sqlx::query_as(NAMED).bind(set).fetch_optional(&ctx.pool).await?.ok_or(REFUSED)?),
        None => sqlx::query_as(NEWEST).bind(base).bind(asked).fetch_optional(&ctx.pool).await?,
    };
    if let Some(head) = head {
        let Id(id) = head.id;
        let quotes: Vec<(String, Num)> =
            sqlx::query_as("SELECT upper(currency), rate::text FROM oe_fx_rate_quote WHERE rate_set_id = $1")
                .bind(&id)
                .fetch_all(&ctx.pool)
                .await?;
        return Ok(Resolved {
            base: head.base_currency.to_uppercase(),
            rates: quotes.into_iter().collect(),
            provenance: Provenance {
                covers_requested_date: asked.is_none_or(|asked| head.rate_date.as_str() <= asked),
                as_of: Some(head.rate_date),
                source: head.source,
                origin: "rate_set",
                source_ref: head.source_ref,
                fetched_at: Some(head.fetched_at),
                rate_set_id: Some(id),
                is_locked: head.is_locked,
            },
            asked: asked.map(str::to_owned),
        });
    }
    let cached: Vec<Cached> = sqlx::query_as(
        "SELECT currency, rate::text AS rate, to_char(rate_date, 'YYYY-MM-DD') AS rate_date, source \
         FROM oe_fx_rate WHERE base_currency = $1",
    )
    .bind(base)
    .fetch_all(&ctx.pool)
    .await?;
    let rates: BTreeMap<String, Num> =
        cached.iter().filter(|row| row.rate.is_positive()).map(|row| (row.currency.to_uppercase(), row.rate)).collect();
    if rates.is_empty() {
        return seed(base, asked);
    }
    let as_of = cached.iter().filter_map(|row| row.rate_date.clone()).max();
    let source = if cached.iter().any(|row| row.source == "ecb") {
        "ecb".to_owned()
    } else {
        let first = &cached[0].source;
        if cached.iter().any(|row| row.source != *first) {
            return Err(Stop::Forward("the source of whichever row Python reads first"));
        }
        if first.is_empty() { "cache".to_owned() } else { first.clone() }
    };
    Ok(Resolved {
        base: base.to_owned(),
        rates,
        provenance: Provenance {
            covers_requested_date: asked.is_none_or(|asked| as_of.as_deref().is_none_or(|day| day <= asked)),
            as_of,
            source,
            origin: "legacy_cache",
            source_ref: String::new(),
            fetched_at: None,
            rate_set_id: None,
            is_locked: false,
        },
        asked: asked.map(str::to_owned),
    })
}

#[derive(Serialize)]
struct Rates {
    #[serde(flatten)]
    provenance: Provenance,
    base: String,
    count: usize,
    rates: BTreeMap<String, Num>,
    note: String,
}

pub(crate) async fn rates(ctx: Ctx, _: Principal) -> Outcome {
    let base = code(ask::text(&ctx, "base", 3, 3)?.unwrap_or("EUR"))?;
    let asked = ask::day(&ctx, "on_date")?.map(|day| day.to_string());
    let set = ask::id(&ctx, "rate_set_id")?;
    let resolved = resolve(&ctx, "EUR", asked.as_deref(), set).await?;
    let note = resolved.coverage_note();
    let rates = rebase(resolved.rates, &resolved.base, &base)?
        .into_iter()
        .map(|(currency, rate)| Ok((currency, q_rate(rate)?)))
        .collect::<Result<BTreeMap<_, _>, Stop>>()?;
    Reply::json(&Rates { provenance: resolved.provenance, base, count: rates.len(), rates, note })
}

struct Line {
    currency: String,
    baseline_amount: Num,
    current_amount: Num,
    reference: String,
    description: String,
}

/// `RevaluationRequest`
pub(crate) struct Revalue {
    reporting: String,
    lines: Vec<Line>,
    baseline_date: Option<String>,
    current_date: Option<String>,
    baseline_set: Option<String>,
    current_set: Option<String>,
    project: Option<String>,
}

impl Input for Revalue {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let day = |value: &Value| body::day(value).map(|day| day.to_string());
        let sent = fields.get("lines", Value::as_array)?.required()?;
        let mut lines = Vec::with_capacity(sent.len());
        for item in sent {
            let line = Fields::of(item).ok_or(REFUSED)?;
            lines.push(Line {
                currency: line.get("currency", body::text(3, 3))?.required()?,
                baseline_amount: line.get("baseline_amount", body::amount)?.required()?,
                current_amount: line.get("current_amount", body::amount)?.required()?,
                reference: line.get("ref", body::text(0, 100))?.or(String::new())?,
                description: line.get("description", body::text(0, 300))?.or(String::new())?,
            });
        }
        if lines.is_empty() {
            return Err(REFUSED);
        }
        Ok(Self {
            reporting: fields.get("reporting_currency", body::text(3, 3))?.required()?,
            lines,
            baseline_date: fields.get("baseline_date", day)?.optional(),
            current_date: fields.get("current_date", day)?.optional(),
            baseline_set: fields.get("baseline_rate_set_id", body::id)?.optional(),
            current_set: fields.get("current_rate_set_id", body::id)?.optional(),
            project: fields.get("project_id", body::id)?.optional(),
        })
    }
}

#[derive(Serialize)]
struct Side {
    as_of: Option<String>,
    source: String,
    origin: &'static str,
    source_ref: String,
    rate_set_id: Option<String>,
    is_locked: bool,
    covers_requested_date: bool,
}

impl From<Provenance> for Side {
    fn from(of: Provenance) -> Self {
        Self {
            as_of: of.as_of,
            source: of.source,
            origin: of.origin,
            source_ref: of.source_ref,
            rate_set_id: of.rate_set_id,
            is_locked: of.is_locked,
            covers_requested_date: of.covers_requested_date,
        }
    }
}

/// The six money figures of a line and of the whole.
#[derive(Serialize, Clone, Copy)]
struct Split {
    baseline_value: Num,
    current_value: Num,
    total_delta: Num,
    scope_delta: Num,
    rate_delta: Num,
    joint_delta: Num,
}

#[derive(Serialize)]
struct Revalued {
    #[serde(rename = "ref")]
    reference: String,
    description: String,
    currency: String,
    baseline_amount: Num,
    current_amount: Num,
    baseline_rate: Option<Num>,
    current_rate: Option<Num>,
    baseline_value: Option<Num>,
    current_value: Option<Num>,
    total_delta: Option<Num>,
    scope_delta: Option<Num>,
    rate_delta: Option<Num>,
    joint_delta: Option<Num>,
    available: bool,
    note: String,
}

#[derive(Serialize)]
struct Revaluation {
    reporting_currency: String,
    baseline: Side,
    current: Side,
    lines: Vec<Revalued>,
    priced_lines: usize,
    unpriced_lines: usize,
    #[serde(flatten)]
    totals: Split,
    note: String,
}

/// `cross_rate`, `None` where a currency is not quoted.
fn cross(from: &str, to: &str, of: &Resolved) -> Result<Result<Num, String>, Stop> {
    let base = code(&of.base)?;
    let rate = |currency: &str| {
        if currency == base {
            return Some(Num::ONE);
        }
        of.rates.get(currency).copied().filter(|rate| rate.is_positive())
    };
    // Python looks the target up first and names it when both are missing.
    let Some(high) = rate(to) else { return Ok(Err(to.to_owned())) };
    let Some(low) = rate(from) else { return Ok(Err(from.to_owned())) };
    Ok(Ok(high.over(low)?))
}

/// `decompose_movement`
fn split(before: Num, now: Num, old: Num, new: Num, places: u32) -> Result<Split, Stop> {
    let money = |value: Num| value.round(places);
    let baseline_value = money(before.times(old)?)?;
    let current_value = money(now.times(new)?)?;
    let total_delta = current_value.minus(baseline_value)?;
    let scope_delta = money(now.minus(before)?.times(old)?)?;
    let rate_delta = money(before.times(new.minus(old)?)?)?;
    let joint_delta = total_delta.minus(scope_delta)?.minus(rate_delta)?;
    Ok(Split { baseline_value, current_value, total_delta, scope_delta, rate_delta, joint_delta })
}

pub(crate) async fn revalue(ctx: Ctx, _: Principal, asked: Revalue, change: Change) -> Result<Written, Stop> {
    let target = code(&asked.reporting)?;
    let baseline = resolve(&ctx, "EUR", asked.baseline_date.as_deref(), asked.baseline_set.as_deref()).await?;
    let mut set = asked.current_set;
    if let (None, Some(project)) = (&set, &asked.project) {
        let policy: Option<(String, Option<String>)> =
            sqlx::query_as("SELECT rate_mode, pinned_rate_set_id::text FROM oe_fx_policy WHERE project_id = $1")
                .bind(project)
                .fetch_optional(&ctx.pool)
                .await?;
        if let Some((mode, pinned)) = policy
            && mode == "pinned"
        {
            set = Some(pinned.ok_or(REFUSED)?);
        }
    }
    let current = resolve(&ctx, "EUR", asked.current_date.as_deref(), set.as_deref()).await?;
    let places = minor_units(&target);
    let mut totals = Split {
        baseline_value: Num::ZERO,
        current_value: Num::ZERO,
        total_delta: Num::ZERO,
        scope_delta: Num::ZERO,
        rate_delta: Num::ZERO,
        joint_delta: Num::ZERO,
    };
    let (mut lines, mut unpriced) = (Vec::with_capacity(asked.lines.len()), 0usize);
    for line in asked.lines {
        let currency = code(&line.currency)?;
        let rates = match cross(&currency, &target, &baseline)? {
            Ok(old) => cross(&currency, &target, &current)?.map(|new| (old, new)),
            Err(missing) => Err(missing),
        };
        let mut row = Revalued {
            reference: line.reference,
            description: line.description,
            currency,
            baseline_amount: line.baseline_amount,
            current_amount: line.current_amount,
            baseline_rate: None,
            current_rate: None,
            baseline_value: None,
            current_value: None,
            total_delta: None,
            scope_delta: None,
            rate_delta: None,
            joint_delta: None,
            available: false,
            note: String::new(),
        };
        match rates {
            Err(missing) => {
                unpriced += 1;
                row.note =
                    format!("No rate is quoted for {missing} in both rate sets, so this line cannot be revalued.");
            }
            Ok((old, new)) => {
                let part = split(line.baseline_amount, line.current_amount, old, new, places)?;
                totals = Split {
                    baseline_value: totals.baseline_value.plus(part.baseline_value)?,
                    current_value: totals.current_value.plus(part.current_value)?,
                    total_delta: totals.total_delta.plus(part.total_delta)?,
                    scope_delta: totals.scope_delta.plus(part.scope_delta)?,
                    rate_delta: totals.rate_delta.plus(part.rate_delta)?,
                    joint_delta: totals.joint_delta.plus(part.joint_delta)?,
                };
                row.baseline_rate = Some(q_rate(old)?);
                row.current_rate = Some(q_rate(new)?);
                row.baseline_value = Some(part.baseline_value);
                row.current_value = Some(part.current_value);
                row.total_delta = Some(part.total_delta);
                row.scope_delta = Some(part.scope_delta);
                row.rate_delta = Some(part.rate_delta);
                row.joint_delta = Some(part.joint_delta);
                row.available = true;
            }
        }
        lines.push(row);
    }
    let notes: Vec<String> =
        [&baseline, &current].map(Resolved::coverage_note).into_iter().filter(|n| !n.is_empty()).collect();
    let priced = lines.len() - unpriced;
    let reply = Reply::json(&Revaluation {
        reporting_currency: target,
        baseline: baseline.provenance.into(),
        current: current.provenance.into(),
        lines,
        priced_lines: priced,
        unpriced_lines: unpriced,
        totals,
        note: notes.join(" "),
    })?;
    Ok(change.done(reply, History::Silent("a calculation keeps nothing"), Events::Silent("and publishes nothing")))
}
