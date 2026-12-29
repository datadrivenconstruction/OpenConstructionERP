//! An approval that was given outside the program and recorded here afterwards. It lies in the extra
//! fields of the order. Only the form the program writes is read; any other is Python's to answer.

use oe_core::{
    Stop,
    stored::{Record, Shape},
};
use serde::Serialize;
use serde_json::Value;

#[derive(Debug, Serialize)]
pub struct Outside {
    approved_on: String,
    effective_on: Option<String>,
    reference: String,
    party: String,
    documents: Vec<Record>,
    no_evidence_reason: String,
    pub recorded_by: Option<String>,
    pub recorded_by_name: Option<String>,
    recorded_at: Option<String>,
    confirmed_closed_periods: Vec<Record>,
}

pub fn read(metadata: &Record) -> Result<Option<Outside>, Stop> {
    match metadata.get("external_approval") {
        Some(Value::Object(fields)) => outside(fields).map(Some).ok_or(Stop::Forward("an approval in another form")),
        _ => Ok(None),
    }
}

fn outside(fields: &Record) -> Option<Outside> {
    let optional = |name: &str| Option::<String>::read(fields.get(name).cloned().unwrap_or_default());
    let text = |name: &str| fields.get(name).map_or(Some(String::new()), |value| value.as_str().map(str::to_owned));
    let records = |name: &str| {
        let rows = Vec::<Record>::read(fields.get(name).cloned().unwrap_or_else(|| Value::Array(Vec::new())))?;
        rows.iter().flat_map(|row| row.values()).all(Value::is_string).then_some(rows)
    };
    let day = |name: &str| match optional(name)? {
        Some(day) if !is_day(&day) => None,
        day => Some(day),
    };
    if fields.contains_key("recorded_by_name") {
        return None;
    }
    Some(Outside {
        approved_on: day("approved_on")??,
        effective_on: day("effective_on")?,
        reference: text("reference")?,
        party: text("party")?,
        documents: records("documents")?,
        no_evidence_reason: text("no_evidence_reason")?,
        recorded_by: optional("recorded_by")?,
        recorded_by_name: None,
        recorded_at: match optional("recorded_at")? {
            Some(moment) => Some(utc(&moment)?),
            None => None,
        },
        confirmed_closed_periods: records("confirmed_closed_periods")?,
    })
}

/// Digits where the pattern has a zero, the same sign everywhere else.
fn shaped(text: &str, pattern: &str) -> bool {
    text.len() == pattern.len()
        && text.bytes().zip(pattern.bytes()).all(|(b, p)| if p == b'0' { b.is_ascii_digit() } else { b == p })
}

/// A day that every calendar has: the 29th and later are left to Python outside long months.
fn is_day(text: &str) -> bool {
    if !shaped(text, "0000-00-00") || text.starts_with("0000") {
        return false;
    }
    let longest = match &text[5..7] {
        "01" | "03" | "05" | "07" | "08" | "10" | "12" => "31",
        "04" | "06" | "09" | "11" => "30",
        "02" => "28",
        _ => return false,
    };
    ("01"..=longest).contains(&&text[8..])
}

/// A moment to the second in UTC, which Python shows with a `Z`.
fn utc(text: &str) -> Option<String> {
    let (moment, zone) = text.split_at_checked(19)?;
    let fits = is_day(moment.get(..10)?)
        && shaped(&moment[10..], "T00:00:00")
        && &moment[11..13] < "24"
        && &moment[14..16] < "60"
        && &moment[17..] < "60";
    (fits && zone == "+00:00").then(|| format!("{moment}Z"))
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn of(value: Value) -> Option<String> {
        outside(value.as_object().unwrap()).map(|outside| serde_json::to_string(&outside).unwrap())
    }

    #[test]
    fn reads_what_the_program_writes() {
        let full = json!({
            "approved_on": "2026-03-31", "effective_on": null, "reference": "A-1", "party": "Client",
            "documents": [{"id": "d", "name": "n"}], "no_evidence_reason": "", "recorded_by": "u",
            "recorded_at": "2026-04-01T08:00:00+00:00", "confirmed_closed_periods": [],
        });
        let text = of(full).unwrap();
        assert!(text.contains(r#""recorded_by":"u","recorded_by_name":null,"recorded_at":"2026-04-01T08:00:00Z""#));
        assert!(of(json!({"approved_on": "2026-03-31"})).unwrap().contains(r#""documents":[]"#));
        for other in [
            json!({}),
            json!({"approved_on": "2026-02-29"}),
            json!({"approved_on": "2026-03-31T00:00:00"}),
            json!({"approved_on": "2026-03-31", "party": null}),
            json!({"approved_on": "2026-03-31", "documents": [{"id": 5}]}),
            json!({"approved_on": "2026-03-31", "recorded_at": "2026-04-01T08:00:00"}),
            json!({"approved_on": "2026-03-31", "recorded_at": "2026-04-01T24:00:00+00:00"}),
        ] {
            assert!(of(other.clone()).is_none(), "{other}");
        }
    }
}
