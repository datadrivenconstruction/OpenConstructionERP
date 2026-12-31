//! The rules of a view, read from the stored JSON the way Python's model reads them. A rule that
//! Python may refuse, or change beyond the blanks around a text, is Python's to answer.

use oe_core::{
    Stop,
    stored::{alike, plain},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};

const UNSURE: Stop = Stop::Forward("a rule that Python may refuse");
const OPERATORS: [&str; 9] = ["eq", "neq", "contains", "regex", "gt", "lt", "in", "exists", "between"];
const ACTIONS: [&str; 5] = ["show", "hide", "color", "transparent", "isolate"];

#[derive(Debug, Serialize)]
pub struct Rule {
    id: String,
    selector: Selector,
    action: String,
    action_args: Args,
    order: i64,
}

#[derive(Debug, Serialize)]
struct Selector {
    ifc_class: Option<String>,
    property: Option<String>,
    operator: Option<String>,
    value: Value,
}

#[derive(Debug, Default, Serialize)]
struct Args {
    color: Option<String>,
    opacity: Option<f64>,
    color_by_property: Option<String>,
}

fn sure(good: bool) -> Result<(), Stop> {
    if good { Ok(()) } else { Err(UNSURE) }
}

fn fields(value: Value, known: Option<&[&str]>) -> Result<Map<String, Value>, Stop> {
    let Value::Object(fields) = value else { return Err(UNSURE) };
    sure(known.is_none_or(|known| fields.keys().all(|key| known.contains(&key.as_str()))))?;
    Ok(fields)
}

fn text(fields: &Map<String, Value>, name: &str, longest: usize) -> Result<Option<String>, Stop> {
    match fields.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => {
            let text = py_strip(text);
            sure(text.chars().count() <= longest)?;
            Ok(Some(text.to_owned()))
        }
        Some(_) => Err(UNSURE),
    }
}

/// One of a few texts, which Python takes without blanks around them only.
fn one_of(fields: &Map<String, Value>, name: &str, allowed: &[&str]) -> Result<Option<String>, Stop> {
    match fields.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) if allowed.contains(&text.as_str()) => Ok(Some(text.clone())),
        Some(_) => Err(UNSURE),
    }
}

impl Selector {
    fn read(value: Value) -> Result<Self, Stop> {
        let mut fields = fields(value, Some(&["ifc_class", "property", "operator", "value"]))?;
        let ifc_class = text(&fields, "ifc_class", 100)?;
        let property = text(&fields, "property", 200)?;
        let operator = one_of(&fields, "operator", &OPERATORS)?;
        let value = fields.remove("value").unwrap_or_default();
        let filled = |text: &Option<String>| text.as_ref().is_some_and(|text| !text.is_empty());
        sure(filled(&ifc_class) || filled(&property))?;
        sure(alike(&value))?;
        sure(value.as_str().is_none_or(|text| text.chars().count() <= 4096))?;
        sure(value.as_array().is_none_or(|items| items.len() <= 1024))?;
        sure(match operator.as_deref() {
            None => true,
            Some("exists") => filled(&property),
            Some("gt" | "lt") => !value.is_null() && !value.is_array() && !value.is_object(),
            Some("between") => value.as_array().is_some_and(|items| items.len() == 2),
            Some("in") => value.is_array(),
            Some("regex") => value.as_str().is_some_and(|text| text.chars().count() <= 512),
            Some(_) => !value.is_null(),
        })?;
        Ok(Self { ifc_class, property, operator, value })
    }
}

impl Args {
    fn read(value: Value) -> Result<Self, Stop> {
        let fields = fields(value, None)?;
        let color = text(&fields, "color", 9)?;
        if let Some(color) = &color {
            let digits = color.strip_prefix('#').ok_or(UNSURE)?;
            sure([3, 6, 8].contains(&digits.len()) && digits.bytes().all(|b| b.is_ascii_hexdigit()))?;
        }
        let opacity = match fields.get("opacity") {
            None | Some(Value::Null) => None,
            Some(value) => {
                Some(value.as_f64().filter(|share| (0.0..=1.0).contains(share) && plain(*share)).ok_or(UNSURE)?)
            }
        };
        Ok(Self { color, opacity, color_by_property: text(&fields, "color_by_property", 200)? })
    }
}

impl Rule {
    /// `action_args.color_by_property`, where it names one.
    pub fn paints_by(&self) -> Option<&str> {
        self.action_args.color_by_property.as_deref().filter(|by| !by.is_empty())
    }

    pub fn read(value: Value) -> Result<Self, Stop> {
        let mut fields = fields(value, Some(&["id", "selector", "action", "action_args", "order"]))?;
        let id = text(&fields, "id", 64)?.filter(|id| !id.is_empty()).ok_or(UNSURE)?;
        let action = one_of(&fields, "action", &ACTIONS)?.ok_or(UNSURE)?;
        let order = fields.get("order").map_or(Some(0), Value::as_i64).ok_or(UNSURE)?;
        Ok(Self {
            id,
            selector: Selector::read(fields.remove("selector").ok_or(UNSURE)?)?,
            action,
            action_args: fields.remove("action_args").map_or_else(|| Ok(Args::default()), Args::read)?,
            order,
        })
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn rule(selector: Value, args: Value) -> Option<Value> {
        let rule = json!({"id": " a ", "selector": selector, "action": "color", "action_args": args});
        Rule::read(rule).ok().map(|rule| serde_json::to_value(rule).unwrap())
    }

    #[test]
    fn a_rule_is_filled_up() {
        let read = rule(json!({"ifc_class": " IfcWall "}), json!({"opacity": 1, "old": true})).unwrap();
        let selector = json!({"ifc_class": "IfcWall", "property": null, "operator": null, "value": null});
        assert_eq!((&read["id"], &read["selector"]), (&json!("a"), &selector));
        assert_eq!(read["action_args"], json!({"color": null, "opacity": 1.0, "color_by_property": null}));
        assert_eq!(read["order"], 0);
    }

    #[test]
    fn what_python_refuses_is_left_to_it() {
        for selector in [
            json!({}),
            json!({"ifc_class": " "}),
            json!({"property": "a", "extra": 1}),
            json!({"property": "a", "operator": "eq"}),
            json!({"property": "a", "operator": "between", "value": [1]}),
            json!({"ifc_class": "a", "operator": "exists"}),
            json!({"property": "a", "operator": "gt", "value": [1]}),
        ] {
            assert!(rule(selector.clone(), json!({})).is_none(), "{selector}");
        }
        for args in [json!({"color": "red"}), json!({"color": "#12"}), json!({"opacity": 1.5}), json!({"opacity": "1"})]
        {
            assert!(rule(json!({"property": "a"}), args.clone()).is_none(), "{args}");
        }
    }
}
