//! Whether a stored `permit_type` body passes the schema and the rules of `catalogue.py` without an
//! error. A body that does not, and one in a form pydantic would convert first, is left to Python,
//! which words every error.

use std::collections::HashSet;

use oe_core::text;
use serde_json::{Map, Value};

type Fields = Map<String, Value>;
type Test = fn(&Value) -> bool;

const UNITS: &[&str] = &["calendar_days", "working_days", "weeks", "months", "years"];
const REVIEW: &[&str] = &["verified", "unconfirmed"];
const CATEGORIES: &[&str] = &[
    "planning_zoning",
    "building",
    "environmental",
    "water",
    "immission",
    "heritage",
    "traffic_road",
    "utility",
    "occupancy",
    "discharge",
    "early_start",
    "other",
];
const AUTHORITIES: &[&str] = &[
    "state_expertise",
    "building_control",
    "ahj",
    "technical_review",
    "other",
    "planning_authority",
    "environmental_agency",
    "utility_operator",
];
const ROUTES: &[&str] =
    &["full_permit", "notification", "permitted_development", "exempt", "expertise_required", "undetermined"];
const TRIGGERS: &[&str] = &[
    "before_application_x",
    "before_start",
    "before_stage",
    "before_occupation",
    "ongoing",
    "by_date",
    "on_event",
    "after_completion",
];
const SOURCED: [(&str, Test); 5] = [
    ("source_url", optional_text),
    ("review_status", |v| v.is_null() || one(v, REVIEW)),
    ("as_of", optional_day),
    ("effective_from", optional_day),
    ("effective_to", optional_day),
];

/// An object with every name of `needed` and no name that neither list of tests knows.
fn object(value: &Value, needed: &[&str], tests: &[(&str, Test)], shared: &[(&str, Test)]) -> bool {
    value.as_object().is_some_and(|fields| {
        needed.iter().all(|name| fields.contains_key(*name))
            && fields.iter().all(|(name, value)| {
                tests.iter().chain(shared).find(|(known, _)| known == name).is_some_and(|(_, test)| test(value))
            })
    })
}

fn string(value: &Value) -> bool {
    value.is_string()
}

fn optional_text(value: &Value) -> bool {
    value.is_null() || value.is_string()
}

fn flag(value: &Value) -> bool {
    value.is_boolean()
}

fn optional_day(value: &Value) -> bool {
    value.is_null() || value.as_str().is_some_and(|day| text::day(day).is_some())
}

fn one(value: &Value, allowed: &[&str]) -> bool {
    value.as_str().is_some_and(|text| allowed.contains(&text))
}

fn between(value: &Value, least: i64, most: i64) -> bool {
    value.as_i64().is_some_and(|number| (least..=most).contains(&number))
}

fn code_of(value: &Value, most: usize) -> bool {
    let first = |b: u8| b.is_ascii_lowercase() || b.is_ascii_digit();
    value.as_str().is_some_and(|code| {
        code.len() <= most && code.bytes().next().is_some_and(first) && code.bytes().all(|b| first(b) || b == b'_')
    })
}

fn labels(value: &Value) -> bool {
    value.is_null() || value.as_object().is_some_and(|labels| labels.values().all(Value::is_string))
}

fn list(value: &Value, test: Test) -> bool {
    value.as_array().is_some_and(|items| items.iter().all(test))
}

fn texts(value: &Value) -> bool {
    list(value, string)
}

fn period(value: &Value) -> bool {
    value.is_null()
        || object(value, &["period", "unit"], &[("period", |v| between(v, 1, 3650)), ("unit", |v| one(v, UNITS))], &[])
}

fn extension(value: &Value) -> bool {
    let tests: [(&str, Test); 4] = [
        ("mode", |v| one(v, &["none", "by_authority_once", "by_agreement"])),
        ("max", |v| v.is_null() || between(v, 1, 3650)),
        ("unit", |v| v.is_null() || one(v, UNITS)),
        ("reason_required", flag),
    ];
    object(value, &[], &tests, &[])
}

fn variant(value: &Value) -> bool {
    let tests: [(&str, Test); 5] = [
        ("code", |v| code_of(v, 40)),
        ("name_key", string),
        ("labels", labels),
        ("period", |v| between(v, 1, 3650)),
        ("unit", |v| one(v, UNITS)),
    ];
    object(value, &["code", "period", "unit"], &tests, &SOURCED)
}

fn clock(value: &Value) -> bool {
    let tests: [(&str, Test); 10] = [
        ("period", |v| v.is_null() || between(v, 1, 3650)),
        ("unit", |v| v.is_null() || one(v, UNITS)),
        ("start_event", |v| one(v, &["receipt", "day_after_receipt", "complete"])),
        ("stop_on_rfi", flag),
        ("extension", extension),
        ("deemed_outcome", |v| one(v, &["none", "granted", "discharged"])),
        ("deemed_requires_notice", flag),
        ("deemed_source_url", optional_text),
        ("deemed_review_status", |v| v.is_null() || one(v, REVIEW)),
        ("variants", |v| list(v, variant)),
    ];
    object(value, &[], &tests, &SOURCED)
}

fn validity(value: &Value) -> bool {
    let tests: [(&str, Test); 3] =
        [("lapse_if_not_started", period), ("lapse_if_paused", period), ("extension_per_request", period)];
    value.is_null() || object(value, &[], &tests, &SOURCED)
}

fn requirement(value: &Value) -> bool {
    let tests: [(&str, Test); 2] = [("code", |v| code_of(v, 64)), ("on", |v| one(v, &["granted", "submitted"]))];
    object(value, &["code"], &tests, &[])
}

fn permit_type(value: &Value) -> bool {
    let tests: [(&str, Test); 19] = [
        ("code", |v| code_of(v, 64)),
        ("name_key", string),
        ("labels", labels),
        ("category", |v| one(v, CATEGORIES)),
        ("authority_kind", |v| one(v, AUTHORITIES)),
        ("default_applicant_role", |v| one(v, &["owner", "designer", "contractor", "operator"])),
        ("allocation_category", string),
        ("typical_documents", texts),
        ("scope", |v| one(v, &["full", "partial", "preliminary", "early_start"])),
        ("requires", |v| list(v, requirement)),
        ("enables", |v| list(v, |v| one(v, &["site_start", "construction", "occupation", "operation"]))),
        ("triggered_by_route", |v| list(v, |v| one(v, ROUTES))),
        ("revocable", flag),
        ("security_possible", flag),
        ("clock", clock),
        ("validity", validity),
        ("legal_basis", string),
        ("legal_basis_url", optional_text),
        ("legal_basis_review_status", |v| v.is_null() || one(v, REVIEW)),
    ];
    object(value, &["code", "category"], &tests, &[])
}

fn condition_kind(value: &Value) -> bool {
    let tests: [(&str, Test); 5] = [
        ("code", |v| code_of(v, 64)),
        ("name_key", string),
        ("labels", labels),
        ("maps_to", |v| {
            let kinds =
                ["suspensive", "obligation", "time_limit", "revocation_reserve", "reserved_obligation", "information"];
            one(v, &kinds)
        }),
        ("default_trigger", |v| v.is_null() || one(v, TRIGGERS)),
    ];
    object(value, &["code", "maps_to"], &tests, &SOURCED)
}

fn shape(value: &Value) -> bool {
    let tests: [(&str, Test); 13] = [
        ("id", |v| code_of(v, 64)),
        ("version", |v| between(v, 1, i64::MAX)),
        ("name_key", string),
        ("labels", labels),
        ("description_key", string),
        ("review_status", |v| one(v, REVIEW)),
        ("jurisdiction_countries", texts),
        ("jurisdiction", optional_text),
        ("extends", |v| v.is_null() || code_of(v, 64)),
        ("source_url", optional_text),
        ("permit_types", |v| list(v, permit_type)),
        ("condition_kinds", |v| list(v, condition_kind)),
        // Present in no body the module writes.
        ("areas_from", |_| false),
    ];
    object(value, &["id", "version"], &tests, &[])
}

/// Python's truth of a text or of the labels.
fn told(fields: &Fields, name: &str) -> bool {
    match fields.get(name) {
        Some(Value::String(text)) => !text.is_empty(),
        Some(Value::Object(labels)) => !labels.is_empty(),
        _ => false,
    }
}

fn present(fields: &Fields, name: &str) -> bool {
    fields.get(name).is_some_and(|value| !value.is_null())
}

fn labelled(fields: &Fields) -> bool {
    told(fields, "name_key") || told(fields, "labels")
}

fn sourced(fields: &Fields) -> bool {
    told(fields, "source_url") && present(fields, "review_status")
}

fn objects<'a>(fields: &'a Fields, name: &str) -> impl Iterator<Item = &'a Fields> {
    fields.get(name).and_then(Value::as_array).into_iter().flatten().filter_map(Value::as_object)
}

/// `validate_permit_type_catalogue` for a body of a company finds nothing. The routes and the
/// triggers it names are already held to their lists by the shape.
fn rules(body: &Fields) -> bool {
    let text = |fields: &Fields, name: &str| fields.get(name).and_then(Value::as_str).unwrap_or_default().to_owned();
    let codes: Vec<String> = objects(body, "permit_types").map(|kind| text(kind, "code")).collect();
    let known: HashSet<&String> = codes.iter().collect();
    let extends = present(body, "extends");
    labelled(body)
        && known.len() == codes.len()
        && body.get("extends") != body.get("id")
        && objects(body, "permit_types").all(|kind| {
            let code = text(kind, "code");
            let needs = objects(kind, "requires").all(|need| {
                let need = text(need, "code");
                need != code && (extends || codes.contains(&need))
            });
            let empty = Fields::new();
            let clock = kind.get("clock").and_then(Value::as_object).unwrap_or(&empty);
            let extension = clock.get("extension").and_then(Value::as_object).unwrap_or(&empty);
            let limited = present(clock, "period");
            let by_authority = text(extension, "mode") == "by_authority_once";
            let deemed = !matches!(text(clock, "deemed_outcome").as_str(), "" | "none");
            let validity = kind.get("validity").and_then(Value::as_object);
            let lapses = validity.is_some_and(|validity| {
                ["lapse_if_not_started", "lapse_if_paused", "extension_per_request"]
                    .iter()
                    .any(|name| present(validity, name))
            });
            labelled(kind)
                && needs
                && limited == present(clock, "unit")
                && (!limited || sourced(clock))
                && (!by_authority || (present(extension, "max") && present(extension, "unit")))
                && (!deemed || (limited && told(clock, "deemed_source_url") && present(clock, "deemed_review_status")))
                && objects(clock, "variants").all(|variant| sourced(variant) && labelled(variant))
                && (!lapses || validity.is_some_and(sourced))
                && (text(kind, "category") != "early_start" || text(kind, "scope") == "early_start")
                && (!told(kind, "legal_basis_url") || present(kind, "legal_basis_review_status"))
        })
        && objects(body, "condition_kinds")
            .all(|kind| labelled(kind) && (!told(kind, "source_url") || present(kind, "review_status")))
}

/// The body has no validation error.
pub fn sound(body: &Value) -> bool {
    shape(body) && body.as_object().is_some_and(rules)
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn a_new_draft_is_sound() {
        assert!(sound(&json!({"id": "own", "version": 1, "labels": {"en": "Own"}})));
        assert!(!sound(&json!({"id": "own", "version": 1, "labels": {}})));
        assert!(!sound(&json!({"id": "own", "version": "1", "labels": {"en": "Own"}})));
        assert!(!sound(&json!({"id": "own", "version": 1, "labels": {"en": "Own"}, "extra": 1})));
    }

    #[test]
    fn a_period_needs_its_unit_and_its_source() {
        let with = |clock: Value| {
            json!({"id": "own", "version": 1, "name_key": "n",
                   "permit_types": [{"code": "a", "category": "other", "name_key": "n", "clock": clock}]})
        };
        assert!(sound(&with(json!({}))));
        assert!(!sound(&with(json!({"period": 10, "unit": "weeks"}))));
        assert!(sound(&with(json!({"period": 10, "unit": "weeks", "source_url": "u", "review_status": "verified"}))));
    }
}
