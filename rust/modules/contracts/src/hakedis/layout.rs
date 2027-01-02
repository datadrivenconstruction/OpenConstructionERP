//! The lines, columns and words of a payment certificate: `hakedis_layout.py`.
//!
//! What a contract configures is resolved over the standard of its country. A configuration Python
//! would refuse, or one written in an unusual shape, is left to Python, which names the key at fault.

use std::collections::{HashMap, HashSet};

use oe_core::{Stop, json::truthy, num::Num, text::py_strip};
use serde::Deserialize;
use serde_json::{Map, Value};

pub const ODD: Stop = Stop::Forward("a certificate configuration that Python has to judge");
const ODD_LABEL: Stop = Stop::Forward("a label with other marks than {name}");

/// The languages a certificate is printed in, in the order Python keeps them.
pub const LANGUAGES: [&str; 2] = ["tr", "en"];
/// The taxes a person decides on.
pub const CHOICES: [&str; 3] = ["vat_withholding", "income_withholding", "stamp_duty"];
/// The figures a tax line may print.
pub const TAX_KINDS: [&str; 5] = ["vat_computed", "vat_withheld", "vat_payable", "income_withheld", "stamp_duty"];
const OPERATIONS: [&str; 6] = ["input", "sum", "difference", "tax", "manual", "retention"];
const SOURCES: [&str; 2] = ["work_cumulative", "previous_certified_total"];

/// One line of the summary and how its amount is obtained.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
pub struct LineDef {
    pub key: String,
    pub letter: String,
    pub op: String,
    pub operands: Vec<String>,
    pub sign: i64,
    pub tax_kind: String,
    pub section: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Column {
    pub key: String,
    pub letter: String,
    pub kind: String,
}

/// Labels by language and key.
pub type Labels = HashMap<String, HashMap<String, String>>;

/// What the platform ships: layouts, columns, roles and words.
#[derive(Debug, Deserialize)]
pub struct Table {
    pub layouts: HashMap<String, Vec<LineDef>>,
    pub presets: HashMap<String, Vec<LineDef>>,
    pub signature_roles: HashMap<String, Vec<String>>,
    pub columns: HashMap<String, Vec<Column>>,
    pub default_columns: HashMap<String, Vec<String>>,
    pub labels: Labels,
    pub locales: Vec<String>,
}

impl Table {
    pub const FILE: &'static str = "tables/progress_certificate.json";
}

/// The languages of a document locale, in order: `tr-en` is both.
#[must_use]
pub fn languages(locale: &str) -> Vec<&str> {
    locale.split('-').collect()
}

/// The built-in words with those of the contract over them.
#[derive(Clone, Copy)]
pub struct Words<'a> {
    pub table: &'a Table,
    pub own: &'a Labels,
}

impl<'a> Words<'a> {
    fn find(&self, key: &str, language: &str) -> Option<&'a str> {
        let of = |labels: &'a Labels| labels.get(language).and_then(|words| words.get(key)).map(String::as_str);
        of(self.own).or_else(|| of(&self.table.labels))
    }

    #[must_use]
    pub fn has(&self, key: &str, language: &str) -> bool {
        self.find(key, language).is_some()
    }

    /// The label as it is stored. One that is missing prints as its key.
    #[must_use]
    pub fn label(&self, key: &str, language: &str) -> String {
        self.find(key, language).unwrap_or(key).to_owned()
    }

    /// The label in every language of the document.
    #[must_use]
    pub fn parts(&self, key: &str, languages: &[&str]) -> Vec<String> {
        languages.iter().map(|language| self.label(key, language)).collect()
    }

    /// The label with its `{name}` marks filled. What nobody supplied prints as dots.
    pub fn filled(&self, key: &str, language: &str, values: &[(&str, &str)]) -> Result<String, Stop> {
        let text = self.label(key, language);
        let mut filled = String::with_capacity(text.len() + 32);
        let mut rest = text.as_str();
        while let Some(at) = rest.find(['{', '}']) {
            filled.push_str(&rest[..at]);
            rest = &rest[at..];
            if let Some(after) = rest.strip_prefix("{{").or_else(|| rest.strip_prefix("}}")) {
                filled.push_str(&rest[..1]);
                rest = after;
                continue;
            }
            let (name, after) = rest.strip_prefix('{').and_then(|mark| mark.split_once('}')).ok_or(ODD_LABEL)?;
            let starts = name.bytes().next().is_some_and(|b| b.is_ascii_alphabetic() || b == b'_');
            if !starts || !name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_') {
                return Err(ODD_LABEL);
            }
            filled.push_str(values.iter().find(|(known, _)| *known == name).map_or("...", |(_, value)| *value));
            rest = after;
        }
        filled.push_str(rest);
        Ok(filled)
    }
}

/// What a person, or the contract, decided for one tax.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Choice {
    pub state: String,
    pub code: String,
    pub reason: String,
}

impl Choice {
    #[must_use]
    pub fn unset() -> Self {
        Self { state: "unset".into(), code: String::new(), reason: String::new() }
    }
}

/// The certificate configuration of a contract, resolved and checked.
#[derive(Debug, Clone)]
pub struct Settings {
    pub layout: Vec<LineDef>,
    pub retention_source: String,
    pub retention_pct: Option<Num>,
    pub advance_recovery_pct: Option<Num>,
    pub advance_amount: Option<Num>,
    pub tax_choices: HashMap<String, Choice>,
    /// In the order they are configured in.
    pub not_applicable: Vec<(String, String)>,
    pub signature_roles: Vec<String>,
    pub columns: HashMap<String, Vec<String>>,
    pub labels: Labels,
}

impl Settings {
    /// The choice the contract makes for a tax, `unset` when it makes none.
    #[must_use]
    pub fn tax_choice(&self, tax: &str) -> Choice {
        self.tax_choices.get(tax).cloned().unwrap_or_else(Choice::unset)
    }
}

fn country(code: &str) -> String {
    py_strip(code).to_uppercase()
}

/// `terms["hakedis"]` when it is there.
fn configured(terms: &Map<String, Value>) -> Option<&Value> {
    terms.get("hakedis").filter(|value| !value.is_null())
}

/// Whether the certificate exists for this country and contract.
#[must_use]
pub fn has_layout(table: &Table, code: &str, terms: &Map<String, Value>) -> bool {
    let named = |own: &Map<String, Value>| ["preset", "lines"].iter().any(|key| own.get(*key).is_some_and(truthy));
    table.layouts.contains_key(&country(code)) || configured(terms).and_then(Value::as_object).is_some_and(named)
}

/// `str(value or "")` of a text.
fn word(value: Option<&Value>) -> Result<String, Stop> {
    match value {
        None | Some(Value::Null) => Ok(String::new()),
        Some(Value::String(text)) => Ok(text.clone()),
        Some(_) => Err(ODD),
    }
}

/// A list of texts.
fn words(value: &Value) -> Result<Vec<String>, Stop> {
    let items = value.as_array().ok_or(ODD)?;
    items.iter().map(|item| item.as_str().map(str::to_owned).ok_or(ODD)).collect()
}

/// `raw.get(key) or {}`
fn object<'a>(raw: &'a Map<String, Value>, key: &str) -> Result<Vec<(&'a String, &'a Value)>, Stop> {
    match raw.get(key) {
        Some(value) if truthy(value) => Ok(value.as_object().ok_or(ODD)?.iter().collect()),
        _ => Ok(Vec::new()),
    }
}

/// `raw.get(key) or ()`
fn array<'a>(raw: &'a Map<String, Value>, key: &str) -> Result<&'a [Value], Stop> {
    match raw.get(key) {
        Some(value) if truthy(value) => Ok(value.as_array().ok_or(ODD)?),
        _ => Ok(&[]),
    }
}

/// `Decimal(str(value))` of what is not null.
fn number(value: Option<&Value>) -> Result<Option<Num>, Stop> {
    let read = match value {
        None | Some(Value::Null) => return Ok(None),
        Some(Value::String(text)) => Num::read(text)?,
        Some(Value::Number(number)) if !number.is_f64() => Num::read(&number.to_string())?,
        Some(Value::Number(number)) => Some(Num::of_float(number.as_f64().ok_or(ODD)?)?),
        Some(_) => None,
    };
    read.filter(|number| !number.is_negative()).map(Some).ok_or(ODD)
}

fn percent(value: Option<&Value>) -> Result<Option<Num>, Stop> {
    let read = number(value)?;
    if let Some(pct) = read
        && pct.compare(Num::HUNDRED)?.is_gt()
    {
        return Err(ODD);
    }
    Ok(read)
}

fn line(raw: &Value) -> Result<LineDef, Stop> {
    const KNOWN: [&str; 10] =
        ["key", "letter", "op", "operands", "sign", "tax_kind", "section", "after", "before", "total"];
    let raw = raw.as_object().ok_or(ODD)?;
    let key = word(raw.get("key"))?;
    if key.is_empty() || raw.keys().any(|name| !KNOWN.contains(&name.as_str())) {
        return Err(ODD);
    }
    let or = |text: String, other: &str| if text.is_empty() { other.to_owned() } else { text };
    let section = or(word(raw.get("section"))?, "deductions");
    let sign = match raw.get("sign") {
        None if section == "deductions" => -1,
        None => 1,
        Some(sign) => sign.as_i64().filter(|sign| matches!(sign, -1 | 1)).ok_or(ODD)?,
    };
    Ok(LineDef {
        key,
        letter: word(raw.get("letter"))?,
        op: or(word(raw.get("op"))?, "manual"),
        operands: array(raw, "operands")?
            .iter()
            .map(|item| item.as_str().map(str::to_owned).ok_or(ODD))
            .collect::<Result<_, _>>()?,
        sign,
        tax_kind: word(raw.get("tax_kind"))?,
        section,
    })
}

/// Drop a line. Totals stop adding it, and a base stops subtracting it.
fn remove(lines: Vec<LineDef>, key: &str) -> Result<Vec<LineDef>, Stop> {
    if !lines.iter().any(|line| line.key == key) {
        return Err(ODD);
    }
    let mut kept = Vec::with_capacity(lines.len());
    for mut line in lines {
        if line.key == key {
            continue;
        }
        let based = matches!(line.op.as_str(), "tax" | "manual" | "retention")
            && line.operands.iter().skip(1).any(|operand| operand == key);
        if line.op == "sum" || based {
            line.operands.retain(|operand| operand != key);
        }
        kept.push(line);
    }
    Ok(kept)
}

fn place(lines: &[LineDef], key: &str) -> Result<usize, Stop> {
    lines.iter().position(|line| line.key == key).ok_or(ODD)
}

fn insert(lines: &mut Vec<LineDef>, raw: &Value) -> Result<(), Stop> {
    let new = line(raw)?;
    let (after, before, total) = (word(raw.get("after"))?, word(raw.get("before"))?, word(raw.get("total"))?);
    let at = if !after.is_empty() {
        place(lines, &after)? + 1
    } else if !before.is_empty() {
        place(lines, &before)?
    } else {
        // Without an anchor a new line joins the end of its own section.
        lines.iter().rposition(|line| line.section == new.section).map_or(lines.len(), |last| last + 1)
    };
    let (key, section) = (new.key.clone(), new.section.clone());
    lines.insert(at, new);
    let total = if total.is_empty() && section == "deductions" { "deductions_total".to_owned() } else { total };
    if !total.is_empty() {
        let at = place(lines, &total)?;
        if lines[at].op != "sum" {
            return Err(ODD);
        }
        if !lines[at].operands.contains(&key) {
            lines[at].operands.push(key);
        }
    }
    Ok(())
}

fn arrange(base: &[LineDef], raw: &Map<String, Value>) -> Result<Vec<LineDef>, Stop> {
    let mut lines = match raw.get("lines") {
        None | Some(Value::Null) => base.to_vec(),
        Some(given) => given.as_array().ok_or(ODD)?.iter().map(line).collect::<Result<_, _>>()?,
    };
    for key in array(raw, "remove")? {
        lines = remove(lines, key.as_str().ok_or(ODD)?)?;
    }
    for new in array(raw, "add")? {
        insert(&mut lines, new)?;
    }
    for (key, operands) in object(raw, "operands")? {
        place(&lines, key)?;
        let operands = words(operands)?;
        lines.iter_mut().filter(|line| line.key == *key).for_each(|line| line.operands.clone_from(&operands));
    }
    // A total adds its lines in the order they are printed. Of two equal keys the later counts.
    let order: HashMap<String, usize> = lines.iter().enumerate().map(|(at, line)| (line.key.clone(), at)).collect();
    let last = lines.len();
    for line in lines.iter_mut().filter(|line| line.op == "sum") {
        line.operands.sort_by_key(|key| order.get(key).copied().unwrap_or(last));
    }
    if raw.get("reletter").is_some_and(truthy) {
        let mut letters = 'a'..='z';
        for line in lines.iter_mut().filter(|line| line.section == "deductions") {
            line.letter = letters.next().ok_or(ODD)?.to_string();
        }
    }
    for (key, letter) in object(raw, "letters")? {
        place(&lines, key)?;
        let letter = word(Some(letter))?;
        lines.iter_mut().filter(|line| line.key == *key).for_each(|line| line.letter.clone_from(&letter));
    }
    Ok(lines)
}

/// The line keys in an order where every line follows what it depends on.
pub fn evaluation_order(layout: &[LineDef]) -> Result<Vec<usize>, Stop> {
    fn visit(
        at: usize,
        layout: &[LineDef],
        places: &HashMap<&str, usize>,
        state: &mut [u8],
        done: &mut Vec<usize>,
    ) -> Result<(), Stop> {
        match state[at] {
            2 => return Ok(()),
            1 => return Err(ODD),
            _ => state[at] = 1,
        }
        if layout[at].op != "input" {
            for operand in &layout[at].operands {
                if let Some(next) = places.get(operand.as_str()) {
                    visit(*next, layout, places, state, done)?;
                }
            }
        }
        state[at] = 2;
        done.push(at);
        Ok(())
    }
    let places: HashMap<&str, usize> = layout.iter().enumerate().map(|(at, line)| (line.key.as_str(), at)).collect();
    let mut state = vec![0; layout.len()];
    let mut done = Vec::with_capacity(layout.len());
    for at in 0..layout.len() {
        visit(at, layout, &places, &mut state, &mut done)?;
    }
    Ok(done)
}

/// Refuse a layout that cannot be evaluated or printed.
pub fn check(layout: &[LineDef]) -> Result<(), Stop> {
    let mut keys = HashSet::new();
    let mut letters = HashSet::new();
    let fine = layout.iter().all(|line| {
        !line.key.is_empty()
            && keys.insert(line.key.as_str())
            && (line.letter.is_empty() || letters.insert(line.letter.as_str()))
            && OPERATIONS.contains(&line.op.as_str())
            && matches!(line.sign, -1 | 1)
    });
    let joined = layout.iter().all(|line| match line.op.as_str() {
        "input" => matches!(line.operands.as_slice(), [only] if SOURCES.contains(&only.as_str())),
        op => {
            !(matches!(op, "sum" | "difference") && line.operands.is_empty())
                && (op != "tax" || TAX_KINDS.contains(&line.tax_kind.as_str()))
                && line.operands.iter().all(|operand| keys.contains(operand.as_str()))
        }
    });
    if !fine || !joined || !keys.contains("payable") {
        return Err(ODD);
    }
    evaluation_order(layout).map(drop)
}

fn choices(raw: Option<&Value>) -> Result<HashMap<String, Choice>, Stop> {
    let mut found = HashMap::new();
    let Some(raw) = raw.filter(|value| !value.is_null()) else { return Ok(found) };
    for (kind, value) in raw.as_object().ok_or(ODD)? {
        let value = value.as_object().ok_or(ODD)?;
        let choice = Choice {
            state: word(value.get("state"))?,
            code: word(value.get("code"))?,
            reason: word(value.get("reason"))?,
        };
        let complete = match choice.state.as_str() {
            "selected" => !choice.code.is_empty(),
            "not_applicable" => !choice.reason.is_empty(),
            "unset" => true,
            _ => false,
        };
        if !complete || !CHOICES.contains(&kind.as_str()) {
            return Err(ODD);
        }
        found.insert(kind.clone(), choice);
    }
    Ok(found)
}

/// The configuration of a contract over the standard of its country.
#[allow(clippy::too_many_lines)]
pub fn resolve(table: &Table, code: &str, terms: &Map<String, Value>) -> Result<Settings, Stop> {
    const KNOWN: [&str; 15] = [
        "preset",
        "lines",
        "remove",
        "add",
        "letters",
        "operands",
        "reletter",
        "retention",
        "advance_recovery_pct",
        "advance_amount",
        "taxes",
        "not_applicable",
        "signature_roles",
        "columns",
        "labels",
    ];
    let country = country(code);
    let none = Map::new();
    let raw = match configured(terms) {
        None => &none,
        Some(raw) => raw.as_object().ok_or(ODD)?,
    };
    if raw.keys().any(|name| !KNOWN.contains(&name.as_str())) {
        return Err(ODD);
    }
    let base: &[LineDef] = match raw.get("preset").filter(|preset| !preset.is_null()) {
        Some(preset) => preset.as_str().and_then(|name| table.presets.get(name)).ok_or(ODD)?,
        None => match table.layouts.get(&country) {
            Some(layout) => layout,
            None if raw.get("lines").is_some_and(|lines| !lines.is_null()) => &[],
            None => return Err(ODD),
        },
    };
    let mut layout = arrange(base, raw)?;

    let held = match raw.get("retention") {
        Some(value) if truthy(value) => value.as_object().ok_or(ODD)?,
        _ => &none,
    };
    if held.keys().any(|name| !["source", "pct", "base"].contains(&name.as_str())) {
        return Err(ODD);
    }
    let retention_pct = percent(held.get("pct"))?;
    let mut retention_source = word(held.get("source"))?;
    if retention_source.is_empty() {
        retention_source.push_str(if retention_pct.is_some() { "fixed" } else { "contract" });
    }
    match retention_source.as_str() {
        "fixed" if retention_pct.is_none() => return Err(ODD),
        "none" => {
            let keys: Vec<String> =
                layout.iter().filter(|line| line.op == "retention").map(|line| line.key.clone()).collect();
            for key in keys {
                layout = remove(layout, &key)?;
            }
        }
        "fixed" | "contract" => {
            if let Some(base) = held.get("base").filter(|base| !base.is_null()) {
                let base = words(base)?;
                layout
                    .iter_mut()
                    .filter(|line| line.op == "retention")
                    .for_each(|line| line.operands.clone_from(&base));
            }
        }
        _ => return Err(ODD),
    }
    check(&layout)?;

    let advance_recovery_pct = percent(raw.get("advance_recovery_pct"))?;
    let based = |line: &LineDef| line.key == "advance_recovery" && line.op == "manual" && !line.operands.is_empty();
    if advance_recovery_pct.is_some() && !layout.iter().any(based) {
        return Err(ODD);
    }
    let mut not_applicable = Vec::new();
    for (key, reason) in object(raw, "not_applicable")? {
        let reason = word(Some(reason))?;
        if py_strip(&reason).is_empty() || !layout.iter().any(|line| line.key == *key && line.op == "manual") {
            return Err(ODD);
        }
        not_applicable.push((key.clone(), reason));
    }
    let mut labels = Labels::new();
    for (language, words) in object(raw, "labels")? {
        let mut texts = HashMap::new();
        for (key, text) in words.as_object().ok_or(ODD)? {
            texts.insert(key.clone(), text.as_str().ok_or(ODD)?.to_owned());
        }
        if !LANGUAGES.contains(&language.as_str()) {
            return Err(ODD);
        }
        labels.insert(language.clone(), texts);
    }
    let said = Words { table, own: &labels };
    let worded = |key: &str| LANGUAGES.iter().all(|language| said.has(key, language));
    if !layout.iter().all(|line| worded(&format!("line.{}", line.key))) {
        return Err(ODD);
    }
    let signature_roles = match raw.get("signature_roles").filter(|roles| !roles.is_null()) {
        None => table.signature_roles.get(&country).or_else(|| table.signature_roles.get("TR")).ok_or(ODD)?.clone(),
        Some(roles) => {
            let roles = words(roles)?;
            if roles.is_empty() || !roles.iter().all(|role| worded(&format!("role.{role}"))) {
                return Err(ODD);
            }
            roles
        }
    };
    let mut columns = table.default_columns.clone();
    for (flavour, keys) in object(raw, "columns")? {
        let known = table.columns.get(flavour).ok_or(ODD)?;
        let keys = words(keys)?;
        if keys.is_empty() || !keys.iter().all(|key| known.iter().any(|column| column.key == *key)) {
            return Err(ODD);
        }
        columns.insert(flavour.clone(), keys);
    }
    Ok(Settings {
        layout,
        retention_pct: retention_pct.filter(|_| retention_source == "fixed"),
        retention_source,
        advance_recovery_pct,
        advance_amount: number(raw.get("advance_amount"))?,
        tax_choices: choices(raw.get("taxes"))?,
        not_applicable,
        signature_roles,
        columns,
        labels,
    })
}

#[cfg(test)]
pub(crate) mod tests {
    use serde_json::json;

    use super::*;

    /// A short certificate with one line of every kind.
    pub fn table() -> Table {
        let line = |key: &str, letter: &str, op: &str, operands: &[&str], section: &str| {
            let tax = if op == "tax" { "vat_computed" } else { "" };
            json!({"key": key, "letter": letter, "op": op, "operands": operands, "tax_kind": tax,
                   "sign": if section == "deductions" { -1 } else { 1 }, "section": section})
        };
        let layout = json!([
            line("work_done", "A", "input", &["work_cumulative"], "work"),
            line("previous", "B", "input", &["previous_certified_total"], "certificate"),
            line("this", "C", "difference", &["work_done", "previous"], "certificate"),
            line("vat", "D", "tax", &["this"], "certificate"),
            line("advance_recovery", "a", "manual", &["this"], "deductions"),
            line("retention", "b", "retention", &["this"], "deductions"),
            line("deductions_total", "E", "sum", &["advance_recovery", "retention"], "result"),
            line("payable", "", "difference", &["this", "deductions_total"], "result"),
        ]);
        let words = json!({
            "line.work_done": "Work", "line.previous": "Previous", "line.this": "This", "line.vat": "VAT",
            "line.advance_recovery": "Advance", "line.retention": "Retention", "line.deductions_total": "Deductions",
            "line.payable": "Payable", "role.contractor": "Contractor", "works.total": "TOTAL", "works.subtotal": "Sum",
            "status.held": "held", "reason.other": "Held: {reason}.", "reason.operand_held": "Waits for {operands}.",
            "reason.not_entered": "Nothing was entered.", "basis.note": "Note"
        });
        let columns = json!([
            {"key": "seq", "letter": "", "kind": "seq"}, {"key": "code", "letter": "", "kind": "text"},
            {"key": "cumulative_quantity", "letter": "B", "kind": "quantity"},
            {"key": "cumulative_amount", "letter": "E", "kind": "money"}
        ]);
        serde_json::from_value(json!({
            "layouts": {"TR": layout}, "presets": {"TR": layout}, "signature_roles": {"TR": ["contractor"]},
            "columns": {"unit_price": columns, "lump_sum": columns},
            "default_columns": {"unit_price": ["seq", "code", "cumulative_quantity", "cumulative_amount"],
                                "lump_sum": ["seq", "code", "cumulative_amount"]},
            "labels": {"tr": words, "en": words}, "locales": ["tr", "en", "tr-en"]
        }))
        .unwrap()
    }

    pub fn settings(terms: &Value) -> Result<Settings, Stop> {
        let mut all = Map::new();
        all.insert("hakedis".into(), terms.clone());
        resolve(&table(), " tr ", &all)
    }

    #[test]
    fn a_contract_changes_the_standard_of_its_country() {
        let plain = settings(&Value::Null).unwrap();
        assert_eq!((plain.layout.len(), plain.retention_source.as_str()), (8, "contract"));
        let fixed = settings(&json!({"retention": {"pct": "5.50"}, "advance_recovery_pct": 10})).unwrap();
        assert_eq!(fixed.retention_source, "fixed");
        assert_eq!(fixed.retention_pct.unwrap().to_string(), "5.50");
        let without = settings(&json!({"retention": {"source": "none"}})).unwrap();
        assert_eq!(without.layout[6 - 1].operands, ["advance_recovery"]);
        let own = json!({"add": [{"key": "fine", "letter": "c"}], "labels": {"tr": {"line.fine": "F"}, "en": {"line.fine": "F"}}});
        let own = settings(&own).unwrap();
        assert_eq!(own.layout[6].key, "fine");
        assert_eq!(own.layout[7].operands, ["advance_recovery", "retention", "fine"]);
    }

    #[test]
    fn what_python_refuses_is_left_to_it() {
        for terms in [
            json!([]),
            json!({"unknown": 1}),
            json!({"preset": "XX"}),
            json!({"remove": ["this"]}),
            json!({"retention": {"source": "fixed"}}),
            json!({"retention": {"pct": 101}}),
            json!({"letters": {"this": "A"}}),
            json!({"operands": {"this": ["payable"]}}),
            json!({"taxes": {"stamp_duty": {"state": "selected"}}}),
            json!({"add": [{"key": "fine"}]}),
        ] {
            assert!(settings(&terms).is_err(), "{terms}");
        }
        assert!(!has_layout(&table(), "DE", &Map::new()));
        assert!(has_layout(&table(), "TR", &Map::new()));
    }

    #[test]
    fn a_mark_without_a_value_prints_as_dots() {
        let (table, own) = (table(), Labels::new());
        let words = Words { table: &table, own: &own };
        assert_eq!(words.filled("reason.other", "en", &[]).unwrap(), "Held: ....");
        assert_eq!(words.filled("reason.other", "en", &[("reason", "x")]).unwrap(), "Held: x.");
        assert_eq!(words.label("role.nobody", "tr"), "role.nobody");
    }
}
