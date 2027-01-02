//! Drawing numbers from a scheme: compose, parse, validate (`numbering.py` and `core/naming_scheme.py`).
//!
//! Only ASCII text is judged and only the simple patterns the shipped schemes use; everything else
//! is left to Python.

use oe_core::Stop;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

const ODD: Stop = Stop::Forward("a numbering that Python judges");

#[derive(Deserialize)]
pub(crate) struct Entry {
    code: String,
}

#[derive(Deserialize)]
#[serde(untagged)]
pub(crate) enum Codes {
    List(Vec<Entry>),
    #[allow(dead_code)]
    Free(String),
}

fn yes() -> bool {
    true
}

fn dash() -> String {
    "-".to_owned()
}

fn upper() -> String {
    "upper".to_owned()
}

fn sixty() -> usize {
    60
}

fn plain_chars() -> String {
    "^[A-Z0-9-]+$".to_owned()
}

#[derive(Deserialize)]
pub(crate) struct Part {
    pub code: String,
    #[serde(default = "yes")]
    pub required: bool,
    #[serde(default)]
    pattern: Option<String>,
    #[serde(default)]
    length_min: Option<usize>,
    #[serde(default)]
    length_max: Option<usize>,
    #[serde(default)]
    code_list: Option<Codes>,
    #[serde(default)]
    pad: Option<usize>,
    #[serde(default)]
    pub source_field: Option<String>,
    #[serde(default)]
    joiner: Option<String>,
}

impl Part {
    fn codes(&self) -> Option<Vec<&str>> {
        match &self.code_list {
            Some(Codes::List(list)) => Some(list.iter().map(|entry| entry.code.as_str()).collect()),
            _ => None,
        }
    }
}

#[derive(Deserialize)]
pub(crate) struct Scheme {
    pub id: String,
    pub version: i32,
    pub fields: Vec<Part>,
    #[serde(default = "dash")]
    separator: String,
    #[serde(default = "upper")]
    case: String,
    #[serde(default = "sixty")]
    max_length: usize,
    #[serde(default = "plain_chars")]
    allowed_chars: String,
    #[serde(default)]
    number_scope: Vec<String>,
}

#[derive(Serialize, Debug, PartialEq)]
pub(crate) struct Issue {
    pub code: &'static str,
    pub field: Option<String>,
    pub value: Option<String>,
}

#[derive(Serialize)]
pub(crate) struct Validation {
    pub valid: bool,
    pub issues: Vec<Issue>,
    pub parts: Option<Map<String, Value>>,
}

/// The columns of a CDE container that hold a field of a number (rule 7).
pub(crate) const CONTAINER_PART: [(&str, &str); 6] = [
    ("originator", "originator_code"),
    ("functional", "functional_breakdown"),
    ("spatial", "spatial_breakdown"),
    ("form", "form_code"),
    ("discipline", "discipline_code"),
    ("number", "sequence_number"),
];

const METADATA: [&str; 13] = ["S0", "S1", "S2", "S3", "S4", "S6", "S7", "A1", "A2", "A3", "A4", "A5", "AR"];

/// Text whose case and blanks both sides treat alike.
pub(crate) fn readable(text: &str) -> Result<&str, Stop> {
    if text.bytes().all(|byte| byte == b' ' || byte.is_ascii_graphic()) { Ok(text) } else { Err(ODD) }
}

/// A status or revision code, which is metadata and no part of a number (rule 10).
fn is_metadata(value: &str) -> bool {
    let value = value.to_ascii_uppercase();
    if METADATA.contains(&value.as_str()) {
        return true;
    }
    let Some(rest) = value.strip_prefix(['P', 'C']) else { return false };
    let digits = |text: &str, most: usize| {
        !text.is_empty() && text.len() <= most && text.bytes().all(|byte| byte.is_ascii_digit())
    };
    match rest.strip_prefix('.') {
        Some(tail) => {
            let mut pieces = tail.split('.');
            let first = pieces.next().is_some_and(|piece| digits(piece, 3));
            let second = pieces.next().is_none_or(|piece| digits(piece, 3));
            first && second && pieces.next().is_none()
        }
        None => rest.len() == 2 && digits(rest, 2),
    }
}

/// `re.fullmatch` of `^[class]{least,most}$` or `^[class]+$`.
fn class_match(pattern: &str, value: &str) -> Result<bool, Stop> {
    let body = pattern.strip_prefix("^[").and_then(|rest| rest.strip_suffix('$')).ok_or(ODD)?;
    let (class, count) = body.split_once(']').ok_or(ODD)?;
    if class.starts_with('^') || class.contains(['\\', '[']) {
        return Err(ODD);
    }
    let (least, most) = match count {
        "+" => (1, usize::MAX),
        _ => {
            let inner = count.strip_prefix('{').and_then(|rest| rest.strip_suffix('}')).ok_or(ODD)?;
            let (low, high) = inner.split_once(',').unwrap_or((inner, inner));
            (low.parse().map_err(|_| ODD)?, high.parse().map_err(|_| ODD)?)
        }
    };
    let class: Vec<char> = class.chars().collect();
    let holds = |wanted: char| {
        let mut at = 0;
        while at < class.len() {
            if at + 2 < class.len() && class[at + 1] == '-' {
                if (class[at]..=class[at + 2]).contains(&wanted) {
                    return true;
                }
                at += 3;
            } else {
                if class[at] == wanted {
                    return true;
                }
                at += 1;
            }
        }
        false
    };
    let length = value.chars().count();
    Ok(length >= least && length <= most && value.chars().all(holds))
}

impl Scheme {
    /// A scheme this code can judge as Python does.
    pub fn read(body: &Map<String, Value>) -> Result<Self, Stop> {
        let scheme: Self = serde_json::from_value(Value::Object(body.clone())).map_err(|_| ODD)?;
        if scheme.case == "any" { Err(ODD) } else { Ok(scheme) }
    }

    pub fn field(&self, code: &str) -> Option<&Part> {
        self.fields.iter().find(|part| part.code == code)
    }

    /// The text written before the field at `index`.
    fn joiner<'a>(&'a self, part: &'a Part, index: usize) -> &'a str {
        if index == 0 { "" } else { part.joiner.as_deref().unwrap_or(&self.separator) }
    }

    /// The case of the scheme on a field value or a whole number.
    pub fn normalise(&self, value: &str) -> Result<String, Stop> {
        let value = readable(value)?.trim();
        Ok(match self.case.as_str() {
            "upper" => value.to_ascii_uppercase(),
            "lower" => value.to_ascii_lowercase(),
            _ => value.to_owned(),
        })
    }

    /// The counter key: the scheme and the values of the fields that share one sequence.
    pub fn scope_key(&self, values: &Map<String, Value>) -> Result<String, Stop> {
        let scope: Vec<&str> = if self.number_scope.is_empty() {
            self.fields.iter().map(|part| part.code.as_str()).filter(|code| *code != "number").collect()
        } else {
            self.number_scope.iter().map(String::as_str).collect()
        };
        let mut parts = Vec::new();
        for code in scope {
            parts.push(format!("{code}={}", self.normalise(text_of(values, code))?));
        }
        Ok(format!("{}|{}", self.id, parts.join("|")))
    }

    pub fn format_number(&self, number: i64) -> String {
        let pad = self.field("number").and_then(|part| part.pad).filter(|pad| *pad > 0).unwrap_or(1);
        format!("{number:0pad$}")
    }

    /// The field values in the order of the scheme; an empty optional one goes with its joiner.
    pub fn compose(&self, values: &Map<String, Value>, number: i64) -> Result<String, Stop> {
        let mut out = String::new();
        for (index, part) in self.fields.iter().enumerate() {
            let value = if part.code == "number" {
                self.format_number(number)
            } else {
                self.normalise(text_of(values, &part.code))?
            };
            if value.is_empty() && !part.required {
                continue;
            }
            out.push_str(self.joiner(part, index));
            out.push_str(&value);
        }
        Ok(out)
    }

    /// Required fields, the number aside, that have no value yet.
    pub fn missing(&self, values: &Map<String, Value>) -> Vec<&str> {
        self.fields
            .iter()
            .filter(|part| part.code != "number" && part.required && text_of(values, &part.code).trim().is_empty())
            .map(|part| part.code.as_str())
            .collect()
    }

    /// The ends the field at `index` may have when it starts at `rest`, the greediest first.
    fn lengths(&self, index: usize, rest: &str) -> Vec<usize> {
        let part = &self.fields[index];
        let next = self.fields.get(index + 1);
        let glued = next.is_some_and(|next| next.joiner.as_deref() == Some(""));
        let widths = part.length_min.zip(part.length_max).filter(|(least, most)| *least > 0 && *most > 0);
        let exact = |(least, most): (usize, usize)| -> Vec<usize> { (least..=most.min(rest.len())).rev().collect() };
        let run = |wanted: &dyn Fn(char) -> bool| -> Vec<usize> {
            let count = rest.chars().take_while(|c| wanted(*c)).count();
            (1..=count).rev().collect()
        };
        if glued && let Some(widths) = widths {
            return exact(widths);
        }
        if glued && part.code == "number" {
            return run(&|c| c.is_ascii_digit());
        }
        if glued && let Some(mut codes) = part.codes() {
            codes.sort_by_key(|code| std::cmp::Reverse(code.len()));
            return codes.into_iter().filter(|code| rest.starts_with(code)).map(str::len).collect();
        }
        if part.joiner.as_deref() == Some("")
            && let Some(widths) = widths
        {
            return exact(widths);
        }
        let stop = format!("{}{}", self.separator, next.and_then(|next| next.joiner.as_deref()).unwrap_or(""));
        run(&|c| !stop.contains(c))
    }

    fn split<'a>(&self, index: usize, rest: &'a str, found: &mut Vec<(usize, &'a str)>) -> bool {
        let Some(part) = self.fields.get(index) else { return rest.is_empty() };
        if let Some(after) = rest.strip_prefix(self.joiner(part, index)) {
            for length in self.lengths(index, after) {
                found.push((index, &after[..length]));
                if self.split(index + 1, &after[length..], found) {
                    return true;
                }
                found.pop();
            }
        }
        !part.required && self.split(index + 1, rest, found)
    }

    fn field_issue(&self, part: &Part, value: &str) -> Result<Option<&'static str>, Stop> {
        const INVALID: &str = "numbering_field_invalid";
        let length = value.chars().count();
        if part.length_min.is_some_and(|least| length < least)
            || part.length_max.is_some_and(|most| most > 0 && length > most)
        {
            return Ok(Some(INVALID));
        }
        if let Some(pattern) = part.pattern.as_deref().filter(|pattern| !pattern.is_empty())
            && !class_match(pattern, value)?
        {
            return Ok(Some(INVALID));
        }
        if part.codes().is_some_and(|codes| !codes.contains(&value)) {
            return Ok(Some("numbering_code_not_in_list"));
        }
        if part.code == "number"
            && (value.is_empty()
                || !value.bytes().all(|byte| byte.is_ascii_digit())
                || part.pad.is_some_and(|pad| length < pad))
        {
            return Ok(Some(INVALID));
        }
        Ok(None)
    }

    /// Check a number against the scheme; every issue names its field where one is known.
    pub fn validate(&self, code: &str) -> Result<Validation, Stop> {
        let issue = |code, field: Option<&str>, value: Option<&str>| Issue {
            code,
            field: field.map(str::to_owned),
            value: value.map(str::to_owned),
        };
        let value = readable(code)?;
        if value.trim().is_empty() {
            return Ok(Validation { valid: false, issues: vec![issue("numbering_empty", None, None)], parts: None });
        }
        let mut issues = Vec::new();
        if value.len() > self.max_length {
            issues.push(issue("numbering_too_long", None, Some(value)));
        }
        if !class_match(&self.allowed_chars, value)? {
            let shouted = value.to_ascii_uppercase();
            let cased = self.case == "upper" && class_match(&self.allowed_chars, &shouted)?;
            let kind = if cased { "numbering_case_invalid" } else { "numbering_chars_invalid" };
            issues.push(issue(kind, None, Some(value)));
        }
        let mut found = Vec::new();
        if !self.split(0, value, &mut found) {
            issues.push(issue("numbering_structure_invalid", None, Some(value)));
            for segment in value.split(self.separator.as_str()) {
                if is_metadata(segment) {
                    issues.push(issue("numbering_metadata_in_number", None, Some(segment)));
                }
            }
            return Ok(Validation { valid: false, issues, parts: None });
        }
        let mut parts = Map::new();
        for (index, text) in &found {
            parts.insert(self.fields[*index].code.clone(), Value::from(*text));
        }
        for part in &self.fields {
            let Some(found) = parts.get(&part.code).and_then(Value::as_str) else {
                if part.required {
                    issues.push(issue("numbering_field_missing", Some(&part.code), None));
                }
                continue;
            };
            if let Some(problem) = self.field_issue(part, found)? {
                issues.push(issue(problem, Some(&part.code), Some(found)));
            }
            if part.codes().is_none() && part.code != "number" && is_metadata(found) {
                issues.push(issue("numbering_metadata_in_number", Some(&part.code), Some(found)));
            }
        }
        let valid = issues.is_empty();
        Ok(Validation { valid, issues, parts: valid.then_some(parts) })
    }

    /// The columns that disagree with what the code parses into (rule 7). `stored` reads a column.
    pub fn mismatch<'a>(
        &self,
        code: &str,
        stored: impl Fn(&str) -> Option<&'a str>,
    ) -> Result<Vec<&'static str>, Stop> {
        let Some(parts) = self.validate(code)?.parts else { return Ok(vec!["number"]) };
        let text = |value: Option<&str>| value.filter(|value| !value.is_empty()).map(str::to_owned);
        Ok(CONTAINER_PART
            .iter()
            .filter(|(field, _)| self.field(field).is_some())
            .filter(|(field, column)| text(parts.get(*field).and_then(Value::as_str)) != text(stored(column)))
            .map(|(field, _)| *field)
            .collect())
    }

    /// The sequence of a valid number (rule 8: a typed number moves the counter past it).
    pub fn sequence_of(&self, code: &str) -> Result<Option<i64>, Stop> {
        let parts = self.validate(code)?.parts;
        let Some(number) = parts.as_ref().and_then(|parts| parts.get("number")).and_then(Value::as_str) else {
            return Ok(None);
        };
        number.parse().map(Some).map_err(|_| ODD)
    }
}

fn text_of<'a>(values: &'a Map<String, Value>, code: &str) -> &'a str {
    values.get(code).and_then(Value::as_str).unwrap_or_default()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    macro_rules! shipped {
        ($name:literal) => {
            include_str!(concat!(
                "../../../../backend/app/modules/design_management/catalogues/drawing_numbering/",
                $name,
                ".json"
            ))
        };
    }

    fn scheme(text: &str) -> Scheme {
        let body: Map<String, Value> = serde_json::from_str(text).unwrap();
        Scheme::read(&body).unwrap_or_else(|_| panic!("a shipped scheme"))
    }

    fn values(value: Value) -> Map<String, Value> {
        value.as_object().unwrap().clone()
    }

    fn check(scheme: &Scheme, code: &str) -> Validation {
        scheme.validate(code).unwrap_or_else(|_| panic!("judged"))
    }

    fn named(result: &Validation) -> Vec<(&str, Option<&str>)> {
        result.issues.iter().map(|issue| (issue.code, issue.field.as_deref())).collect()
    }

    #[test]
    fn every_shipped_scheme_composes_validates_and_parses_back() {
        let iso = json!({"project": "PRJ1", "originator": "ABC", "functional": "ZZ", "spatial": "01",
                         "form": "DR", "discipline": "A"});
        let german = json!({"project": "P123", "discipline": "AR", "phase": "lph5", "form": "GR", "spatial": "EG"});
        let cases = [
            (shipped!("iso19650_generic"), iso, 1, "PRJ1-ABC-ZZ-01-DR-A-0001"),
            (shipped!("us_ncs_sheet"), json!({"discipline": "A", "custom_sheet_type": "1"}), 1, "A-101"),
            (shipped!("de_planschluessel"), german, 12, "P123-AR-LPH5-GR-EG-0012"),
            (shipped!("simple_sequential"), json!({"discipline": "A"}), 12, "A-012"),
        ];
        for (text, fields, number, expected) in cases {
            let scheme = scheme(text);
            let fields = values(fields);
            let code = scheme.compose(&fields, number).unwrap_or_else(|_| panic!("composed"));
            assert_eq!(code, expected);
            let result = check(&scheme, &code);
            assert!(result.valid, "{code}: {:?}", result.issues);
            let parts = result.parts.unwrap();
            assert_eq!(parts["number"], Value::from(scheme.format_number(number)));
            for (field, value) in &fields {
                assert_eq!(parts[field].as_str().unwrap(), value.as_str().unwrap().to_uppercase());
            }
            assert_eq!(scheme.sequence_of(&code).ok(), Some(Some(number)));
        }
    }

    #[test]
    fn issues_name_what_is_wrong() {
        let iso = scheme(shipped!("iso19650_generic"));
        let has = |code: &str, kind: &str| check(&iso, code).issues.iter().any(|issue| issue.code == kind);
        assert!(has(&format!("PRJ1-ABC-ZZ-01-DR-A-{}", "1".repeat(60)), "numbering_too_long"));
        assert!(has("PRJ1-ABC-ZZ-01-DR-A-00_1", "numbering_chars_invalid"));
        assert!(has("prj1-abc-zz-01-dr-a-0001", "numbering_case_invalid"));
        assert!(has("PRJ1-ABC-0001", "numbering_structure_invalid"));
        assert!(has("", "numbering_empty"));
        let short = check(&iso, "PRJ1-ABC-ZZ-01-DR-A-01");
        assert!(named(&short).contains(&("numbering_field_invalid", Some("number"))));
        for segment in ["S2", "A1", "P01", "C02", "P.01.01"] {
            assert!(has(&format!("PRJ1-ABC-ZZ-01-DR-A-0001-{segment}"), "numbering_metadata_in_number"));
        }
        let inside = check(&iso, "PRJ1-ABC-ZZ-S2-DR-A-0001");
        assert!(named(&inside).contains(&("numbering_metadata_in_number", Some("spatial"))));
        let british = scheme(shipped!("iso19650_uk_na"));
        let listed = check(&british, "PRJ1-ABC-ZZ-01-XX-S-0012");
        assert_eq!(named(&listed), [("numbering_code_not_in_list", Some("form"))]);
    }

    #[test]
    fn parts_scope_and_missing_values() {
        let iso = scheme(shipped!("iso19650_generic"));
        let stored = |discipline: &'static str| {
            move |column: &str| {
                Some(match column {
                    "originator_code" => "ABC",
                    "functional_breakdown" => "ZZ",
                    "spatial_breakdown" => "01",
                    "form_code" => "DR",
                    "discipline_code" => discipline,
                    _ => "0001",
                })
            }
        };
        let code = "PRJ1-ABC-ZZ-01-DR-A-0001";
        assert_eq!(iso.mismatch(code, stored("A")).ok(), Some(vec![]));
        assert_eq!(iso.mismatch(code, stored("S")).ok(), Some(vec!["discipline"]));
        assert_eq!(iso.mismatch("garbage", stored("A")).ok(), Some(vec!["number"]));
        let key = |scheme: &Scheme, fields: Value| scheme.scope_key(&values(fields)).ok();
        assert_eq!(key(&iso, json!({"discipline": "a"})), key(&iso, json!({"discipline": "A"})));
        let german = scheme(shipped!("de_planschluessel"));
        assert_eq!(
            key(&german, json!({"discipline": "AR", "form": "GR", "spatial": "EG"})),
            key(&german, json!({"discipline": "AR", "form": "GR", "spatial": "OG1"}))
        );
        assert_eq!(
            iso.missing(&values(json!({"project": "PRJ1"}))),
            ["originator", "functional", "spatial", "form", "discipline"]
        );
    }
}
