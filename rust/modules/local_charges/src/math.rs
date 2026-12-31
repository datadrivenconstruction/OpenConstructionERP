//! `charge_math.py` and `validators.py` as far as the register and the saved calculations need them.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Stop,
    num::Num,
    registry::Currencies,
    stored::{Record, Stored},
    text::py_strip,
};
use serde_json::Value;

/// Every column the arithmetic reads and the answer of one version, without `state`, `issues` and
/// the two names.
pub(crate) const RULES: &str = concat!(
    "SELECT id::text AS id, chain_id::text AS chain, version, country, region, municipality, charge_code AS code, \
            charge_name AS name, base, currency, method, valid_from::text AS valid_from, \
            valid_until::text AS valid_until, \
            CASE WHEN valid_until < DATE '9999-12-31' THEN (valid_until + 1)::text END AS after, \
            rate_pct::text AS rate, fixed_amount::text AS fixed, brackets::text AS brackets, \
            exempt_amount::text AS exempt, minimum::text AS minimum, maximum::text AS maximum, \
            exemptions::text AS exemptions, source_title, reviewed_at IS NOT NULL AS reviewed, \
            withdrawn_at IS NOT NULL AS withdrawn, entered_by, reviewed_by, \
            json_build_object('id', id, 'chain_id', chain_id, 'version', version, 'supersedes_id', supersedes_id, \
            'country', country, 'region', region, 'municipality', municipality, 'charge_code', charge_code, \
            'charge_name', charge_name, 'base', base, 'currency', currency, 'method', method, \
            'rate_pct', rate_pct::text, 'fixed_amount', fixed_amount::text, 'brackets', brackets, \
            'exempt_amount', exempt_amount::text, 'minimum', minimum::text, 'maximum', maximum::text, \
            'exemptions', exemptions, 'valid_from', valid_from, 'valid_until', valid_until, \
            'source_title', source_title, 'source_article', source_article, 'source_url', source_url, \
            'notes', notes, 'created_at', ",
    oe_core::moment!("created_at"),
    ", 'entered_by', entered_by, 'reviewed_by', reviewed_by, 'reviewed_at', ",
    oe_core::moment!("reviewed_at"),
    ", 'withdrawn_at', ",
    oe_core::moment!("withdrawn_at"),
    ", 'withdrawn_reason', withdrawn_reason)::text AS body FROM oe_local_charges_rule"
);

#[derive(sqlx::FromRow)]
pub(crate) struct Row {
    id: String,
    chain: String,
    version: i32,
    country: String,
    region: String,
    municipality: String,
    code: String,
    name: String,
    base: String,
    currency: String,
    method: Option<String>,
    valid_from: String,
    valid_until: Option<String>,
    after: Option<String>,
    rate: Option<String>,
    fixed: Option<String>,
    brackets: Stored<Option<Vec<Record>>>,
    exempt: Option<String>,
    minimum: Option<String>,
    maximum: Option<String>,
    exemptions: Stored<Option<Vec<String>>>,
    source_title: String,
    reviewed: bool,
    withdrawn: bool,
    entered_by: Option<String>,
    reviewed_by: Option<String>,
    body: String,
}

#[derive(Clone, Copy)]
pub(crate) struct Bracket {
    up_to: Option<Num>,
    rate: Option<Num>,
}

pub(crate) struct Rule {
    pub id: String,
    pub chain: String,
    pub version: i32,
    pub country: String,
    pub region: String,
    pub municipality: String,
    pub code: String,
    pub name: String,
    pub base: String,
    pub currency: String,
    pub method: Option<String>,
    pub valid_from: String,
    pub valid_until: Option<String>,
    /// The day after `valid_until`, where there is one.
    after: Option<String>,
    rate: Option<Num>,
    fixed: Option<Num>,
    brackets: Vec<Bracket>,
    exempt: Option<Num>,
    minimum: Option<Num>,
    maximum: Option<Num>,
    exemptions: Vec<String>,
    source_title: String,
    pub reviewed: bool,
    pub withdrawn: bool,
    pub entered_by: Option<String>,
    pub reviewed_by: Option<String>,
    pub body: String,
}

pub(crate) fn read(written: Option<&str>) -> Result<Option<Num>, Stop> {
    const ODD: Stop = Stop::Forward("a figure of a charge Rust does not read");
    written.map(|text| Num::read(text)?.ok_or(ODD)).transpose()
}

/// A limit or a rate of a bracket, which `_columns` stores as text.
fn figure(value: Option<&Value>) -> Result<Option<Num>, Stop> {
    match value {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => read(Some(text)),
        Some(_) => Err(Stop::Forward("a bracket that is no text")),
    }
}

impl TryFrom<Row> for Rule {
    type Error = Stop;

    fn try_from(row: Row) -> Result<Self, Stop> {
        let brackets = row.brackets.0.unwrap_or_default();
        let brackets = brackets
            .iter()
            .map(|b| Ok(Bracket { up_to: figure(b.get("up_to"))?, rate: figure(b.get("rate_pct"))? }))
            .collect::<Result<_, Stop>>()?;
        Ok(Self {
            rate: read(row.rate.as_deref())?,
            fixed: read(row.fixed.as_deref())?,
            exempt: read(row.exempt.as_deref())?,
            minimum: read(row.minimum.as_deref())?,
            maximum: read(row.maximum.as_deref())?,
            brackets,
            exemptions: row.exemptions.0.unwrap_or_default(),
            id: row.id,
            chain: row.chain,
            version: row.version,
            country: row.country,
            region: row.region,
            municipality: row.municipality,
            code: row.code,
            name: row.name,
            base: row.base,
            currency: row.currency,
            method: row.method,
            valid_from: row.valid_from,
            valid_until: row.valid_until,
            after: row.after,
            source_title: row.source_title,
            reviewed: row.reviewed,
            withdrawn: row.withdrawn,
            entered_by: row.entered_by,
            reviewed_by: row.reviewed_by,
            body: row.body,
        })
    }
}

/// `normalise` for ASCII and Latin-1. Python folds and decomposes the other scripts its own way.
pub(crate) fn normalise(text: &str, separator: &str) -> Result<String, Stop> {
    let mut out = String::with_capacity(text.len());
    for c in text.chars() {
        match c {
            'a'..='z' | '0'..='9' => out.push(c),
            'A'..='Z' => out.push(c.to_ascii_lowercase()),
            'ß' => out.push_str("ss"),
            'À'..='Å' | 'à'..='å' => out.push('a'),
            'Æ' | 'æ' => out.push('æ'),
            'Ç' | 'ç' => out.push('c'),
            'È'..='Ë' | 'è'..='ë' => out.push('e'),
            'Ì'..='Ï' | 'ì'..='ï' => out.push('i'),
            'Ð' | 'ð' => out.push('ð'),
            'Ñ' | 'ñ' => out.push('n'),
            'Ò'..='Ö' | 'ò'..='ö' => out.push('o'),
            'Ø' | 'ø' => out.push('ø'),
            'Ù'..='Ü' | 'ù'..='ü' => out.push('u'),
            'Ý' | 'ý' | 'ÿ' => out.push('y'),
            'Þ' | 'þ' => out.push('þ'),
            // NFKD turns these into digits and letters.
            'ª' | 'º' | '²' | '³' | '¹' | '¼' | '½' | '¾' | 'µ' => {
                return Err(Stop::Forward("a sign Python decomposes"));
            }
            _ if c.is_ascii() || ('\u{80}'..='\u{bf}').contains(&c) || c == '×' || c == '÷' => out.push(' '),
            _ => return Err(Stop::Forward("a text Python folds its own way")),
        }
    }
    Ok(out.split_whitespace().collect::<Vec<_>>().join(separator))
}

/// A place as `Place.key` compares it.
pub(crate) struct Key(pub String, String, String);

impl Key {
    pub fn of(country: &str, region: &str, municipality: &str) -> Result<Self, Stop> {
        Ok(Self(py_strip(country).to_uppercase(), normalise(region, "-")?, normalise(municipality, "-")?))
    }

    pub fn sorting(&self) -> (&str, &str, &str) {
        (&self.0, &self.1, &self.2)
    }

    fn covers(&self, other: &Self) -> bool {
        self.0 == other.0 && (self.1.is_empty() || self.1 == other.1) && (self.2.is_empty() || self.2 == other.2)
    }

    fn meets(&self, other: &Self) -> bool {
        let near = |a: &str, b: &str| a.is_empty() || b.is_empty() || a == b;
        self.0 == other.0 && near(&self.1, &other.1) && near(&self.2, &other.2)
    }
}

impl Rule {
    pub fn key(&self) -> Result<Key, Stop> {
        Key::of(&self.country, &self.region, &self.municipality)
    }

    pub fn label(&self) -> String {
        [&self.municipality, &self.region, &self.country]
            .into_iter()
            .filter(|part| !part.is_empty())
            .map(String::as_str)
            .collect::<Vec<_>>()
            .join(", ")
    }

    fn is_computable(&self) -> Result<bool, Stop> {
        Ok(match self.method.as_deref() {
            Some("flat") => self.rate.is_some(),
            Some("fixed") => self.fixed.is_some(),
            Some("whole_base" | "marginal") => bracket_problems(&self.brackets)?.is_empty(),
            _ => false,
        })
    }

    /// `compute_amount` of a rule that is computable, without the steps.
    fn amount(&self, base: Num, places: u32) -> Result<Num, Stop> {
        if self.method.as_deref() == Some("fixed") {
            return self.fixed.unwrap_or(Num::ZERO).round(places);
        }
        let over = base.minus(self.exempt.unwrap_or(Num::ZERO))?;
        let chargeable = if over.is_positive() { over } else { Num::ZERO };
        let share = |on: Num, rate: Option<Num>| on.times(rate.unwrap_or(Num::ZERO))?.over(Num::HUNDRED);
        let mut raw = Num::ZERO;
        match self.method.as_deref() {
            Some("flat") => raw = share(chargeable, self.rate)?,
            Some("whole_base") => {
                for bracket in &self.brackets {
                    if bracket.up_to.map_or(Ok::<_, Stop>(true), |top| Ok(chargeable.compare(top)?.is_le()))? {
                        raw = share(chargeable, bracket.rate)?;
                        break;
                    }
                }
            }
            _ => {
                let mut below = Num::ZERO;
                for bracket in &self.brackets {
                    let top = match bracket.up_to {
                        Some(top) if top.compare(chargeable)?.is_lt() => top,
                        _ => chargeable,
                    };
                    if top.compare(below)?.is_le() {
                        break;
                    }
                    raw = raw.plus(share(top.minus(below)?, bracket.rate)?)?;
                    below = top;
                }
            }
        }
        if chargeable.is_positive() {
            if let Some(least) = self.minimum
                && raw.compare(least)?.is_lt()
            {
                raw = least;
            }
            if let Some(most) = self.maximum
                && raw.compare(most)?.is_gt()
            {
                raw = most;
            }
        }
        raw.round(places)
    }
}

fn bracket_problems(brackets: &[Bracket]) -> Result<Vec<&'static str>, Stop> {
    let Some(last) = brackets.last() else { return Ok(vec!["empty"]) };
    let mut problems = Vec::new();
    if brackets.iter().any(|b| b.rate.is_none()) {
        problems.push("rate");
    }
    if last.up_to.is_some() {
        problems.push("open_top");
    }
    let bounded = if last.up_to.is_some() { brackets.len() } else { brackets.len() - 1 };
    let mut reached = Num::ZERO;
    for bracket in &brackets[..bounded] {
        match bracket.up_to {
            Some(limit) if limit.compare(reached)?.is_gt() => reached = limit,
            _ => {
                problems.push("order");
                break;
            }
        }
    }
    Ok(problems)
}

/// The rules of one chain, in version order.
pub(crate) type Chain<'a> = Vec<&'a Rule>;

/// The chains of rules that are in `(chain, version)` order.
pub(crate) fn chains(rules: &[Rule]) -> Vec<Chain<'_>> {
    rules.chunk_by(|a, b| a.chain == b.chain).map(|chain| chain.iter().collect()).collect()
}

pub(crate) fn in_force<'a>(chain: &[&'a Rule], on: &str) -> (Option<&'a Rule>, Option<&'a Rule>) {
    let started = || chain.iter().copied().filter(|r| !r.withdrawn && r.valid_from.as_str() <= on);
    let reviewed = started().filter(|r| r.reviewed).max_by_key(|r| r.version);
    let floor = reviewed.map_or(0, |r| r.version);
    let draft = started().filter(|r| !r.reviewed && r.version > floor).max_by_key(|r| r.version);
    let live = |r: &&Rule| r.valid_until.as_deref().is_none_or(|until| on <= until);
    match (reviewed.filter(live), draft.filter(live)) {
        (Some(reviewed), draft) => (Some(reviewed), draft),
        (None, draft) => (draft, None),
    }
}

pub(crate) fn open_versions<'a>(chain: &[&'a Rule]) -> Vec<&'a Rule> {
    let live: Vec<&Rule> = chain.iter().copied().filter(|r| !r.withdrawn).collect();
    let replaced = |r: &Rule| {
        live.iter().any(|n| n.version > r.version && n.valid_from <= r.valid_from && (n.reviewed || !r.reviewed))
    };
    live.iter().copied().filter(|r| !replaced(r)).collect()
}

/// The pairs of rules of one charge that apply to one site on one day.
fn overlaps(rules: &[Rule]) -> Result<Vec<(&Rule, &Rule)>, Stop> {
    let mut by_charge: HashMap<(String, &str), Vec<(Key, Chain<'_>)>> = HashMap::new();
    for chain in chains(rules) {
        let chain: Chain<'_> = chain.into_iter().filter(|r| !r.withdrawn).collect();
        let Some(first) = chain.first().copied() else { continue };
        let key = first.key()?;
        by_charge.entry((key.0.clone(), first.code.as_str())).or_default().push((key, chain));
    }
    let mut found = Vec::new();
    for held in by_charge.values() {
        for (at, (mine, left)) in held.iter().enumerate() {
            for (theirs, right) in &held[at + 1..] {
                if !mine.meets(theirs) {
                    continue;
                }
                let both = || left.iter().chain(right);
                let mut days: Vec<&str> = both().map(|r| r.valid_from.as_str()).collect();
                days.extend(both().filter_map(|r| r.after.as_deref()));
                days.sort_unstable();
                days.dedup();
                for day in days {
                    if let (Some(a), Some(b)) = (in_force(left, day).0, in_force(right, day).0) {
                        found.push((a, b));
                        break;
                    }
                }
            }
        }
    }
    Ok(found)
}

/// The findings that fail, as `(rule, element)`, in the order the engine runs the rules.
pub(crate) fn findings<'a>(rules: &'a [Rule], today: &str) -> Result<Vec<(&'static str, &'a str)>, Stop> {
    let chains = chains(rules);
    let open: Vec<&Rule> = chains.iter().flat_map(|chain| open_versions(chain)).collect();
    let mut found: Vec<(&'static str, &str)> = Vec::new();
    let mut add = |rule: &'static str, r: &'a Rule| found.push((rule, r.id.as_str()));
    for r in open.iter().copied().filter(|r| py_strip(&r.source_title).is_empty()) {
        add("local_charges.source_required", r);
    }
    for r in open.iter().copied() {
        let missing = match r.method.as_deref() {
            None => true,
            Some("flat") => r.rate.is_none(),
            Some("fixed") => r.fixed.is_none(),
            _ => false,
        };
        if missing {
            add("local_charges.method_required", r);
        }
    }
    for r in open.iter().copied() {
        if matches!(r.method.as_deref(), Some("whole_base" | "marginal")) && !bracket_problems(&r.brackets)?.is_empty()
        {
            add("local_charges.brackets_gap", r);
        }
    }
    for (a, b) in overlaps(rules)? {
        add("local_charges.overlap", a);
        add("local_charges.overlap", b);
    }
    for r in open.iter().copied().filter(|r| !r.reviewed) {
        add("local_charges.not_reviewed", r);
    }
    for chain in &chains {
        let still = open_versions(chain);
        let ended = |r: &&Rule| r.valid_until.as_deref().is_some_and(|until| until < today);
        if !still.is_empty()
            && still.iter().all(ended)
            && let Some(last) = still.iter().copied().max_by_key(|r| r.version)
        {
            add("local_charges.expired", last);
        }
    }
    for r in open.iter().copied() {
        if r.reviewed && r.reviewed_by.is_some() && r.reviewed_by == r.entered_by {
            add("local_charges.self_reviewed", r);
        }
    }
    Ok(found)
}

/// One line of a calculation as far as it tells whether a saved one is out of date.
#[derive(PartialEq, Eq, Hash)]
pub(crate) struct Line {
    pub code: String,
    pub status: String,
    pub rule: Option<String>,
    pub amount: Option<String>,
}

fn line(code: &str, status: &str, rule: Option<&Rule>, amount: Option<Num>) -> Line {
    Line {
        code: code.to_owned(),
        status: status.to_owned(),
        rule: rule.map(|r| r.id.clone()),
        amount: amount.map(|a| a.to_string()),
    }
}

pub(crate) struct Site<'a> {
    pub place: Key,
    pub on: &'a str,
    pub bases: HashMap<String, Num>,
    pub currency: &'a str,
    pub exemptions: &'a [String],
}

/// `calculate_place`, the lines only. `expected` are the codes the country packs name.
pub(crate) fn calculate(
    rules: &[Rule],
    site: &Site<'_>,
    expected: &[&str],
    currencies: &Currencies,
) -> Result<HashSet<Line>, Stop> {
    #[derive(Default)]
    struct Found<'a> {
        here: Vec<&'a Rule>,
        elsewhere: Vec<&'a Rule>,
        ended: Vec<&'a Rule>,
    }
    let mut charges: HashMap<&str, Found<'_>> = expected.iter().map(|code| (*code, Found::default())).collect();
    for chain in chains(rules) {
        let Some(first) = chain.first() else { continue };
        if !first.key()?.meets(&site.place) {
            continue;
        }
        match in_force(&chain, site.on).0 {
            None => {
                let started = chain.iter().filter(|r| !r.withdrawn && r.valid_from.as_str() <= site.on);
                if let Some(last) = started.max_by_key(|r| (r.reviewed, r.version)) {
                    charges.entry(&last.code).or_default().ended.push(last);
                }
            }
            Some(current) if current.key()?.covers(&site.place) => {
                charges.entry(&current.code).or_default().here.push(current);
            }
            Some(current) => charges.entry(&current.code).or_default().elsewhere.push(current),
        }
    }
    let mut declared = HashSet::new();
    for claimed in site.exemptions {
        declared.insert(normalise(claimed, "-")?);
    }
    declared.remove("");
    let places = currencies.minor_units(site.currency);
    let mut lines = HashSet::new();
    for (code, found) in charges {
        let mut applying: Vec<&Rule> = found.here.iter().copied().filter(|r| r.reviewed).collect();
        if applying.is_empty() {
            applying.clone_from(&found.here);
        }
        if applying.len() > 1 {
            lines.insert(line(code, "conflict", None, None));
            continue;
        }
        let reviewed = applying.first().is_some_and(|r| r.reviewed);
        if found.elsewhere.iter().any(|r| r.reviewed || !reviewed) {
            lines.insert(line(code, "place_incomplete", None, None));
            continue;
        }
        let Some(rule) = applying.first().copied() else {
            let status = if found.ended.is_empty() { "missing" } else { "expired" };
            lines.insert(line(code, status, None, None));
            continue;
        };
        let mut exempted = false;
        if rule.reviewed {
            for exemption in &rule.exemptions {
                exempted |= declared.contains(&normalise(exemption, "-")?);
            }
        }
        let base = site.bases.get(&rule.base).copied();
        let (status, amount) = if !rule.is_computable()? {
            ("incomplete", None)
        } else if rule.currency.to_uppercase() != site.currency.to_uppercase() {
            ("currency", None)
        } else if exempted {
            ("exempt", Some(Num::ZERO.round(places)?))
        } else if base.is_none() && rule.method.as_deref() != Some("fixed") {
            ("base_missing", None)
        } else {
            let status = if rule.reviewed { "reviewed" } else { "provisional" };
            (status, Some(rule.amount(base.unwrap_or(Num::ZERO), places)?))
        };
        lines.insert(line(&rule.code, status, Some(rule), amount));
    }
    Ok(lines)
}
