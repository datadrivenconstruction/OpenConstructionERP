//! A stored report as SARIF 2.1.0, `sarif_exporter.py` in Python.

use http::{HeaderValue, header};
use oe_core::{Ctx, Outcome, Principal, Reply, Rule, Stop, json::truthy, projects, stored::Record};
use serde_json::{Map, Value, json};

use crate::one;

const ODD: Stop = Stop::Forward("a stored result of another shape");

fn level(severity: &str) -> &'static str {
    match severity.to_lowercase().as_str() {
        "error" => "error",
        "warning" => "warning",
        "info" => "note",
        _ => "none",
    }
}

/// A text of a stored result, empty when there is none.
fn word<'a>(stored: &'a Record, name: &str) -> Result<&'a str, Stop> {
    match stored.get(name) {
        None | Some(Value::Null) => Ok(""),
        Some(Value::String(text)) => Ok(text),
        Some(_) => Err(ODD),
    }
}

/// The value of a stored result as it is, if it says anything.
fn told(stored: &Record, name: &str) -> Option<Value> {
    stored.get(name).filter(|value| truthy(value)).cloned()
}

struct Item<'a> {
    rule: &'a str,
    name: &'a str,
    severity: &'a str,
    passed: bool,
    stored: &'a Record,
}

impl<'a> Item<'a> {
    fn read(stored: &'a Record) -> Result<Self, Stop> {
        let status = word(stored, "status")?;
        let rule = word(stored, "rule_id")?;
        // A null instead of an id is written as null.
        if stored.get("rule_id").is_some_and(Value::is_null) {
            return Err(ODD);
        }
        let severity = match (word(stored, "severity")?, status) {
            ("", "error" | "warning") => status,
            ("", _) => "info",
            (severity, _) => severity,
        };
        let passed = match stored.get("passed") {
            None => status == "pass",
            Some(Value::Bool(passed)) => *passed,
            Some(_) => return Err(ODD),
        };
        let name = Some(word(stored, "rule_name")?).filter(|name| !name.is_empty()).unwrap_or(rule);
        Ok(Self { rule, name, severity, passed, stored })
    }

    fn descriptor(&self) -> Value {
        json!({
            "id": self.rule,
            "name": self.name,
            "shortDescription": {"text": self.name},
            "fullDescription": {"text": self.name},
            "defaultConfiguration": {"level": level(self.severity)},
        })
    }

    fn result(&self, kind: &str, target: &str) -> Result<Value, Stop> {
        let message = Some(word(self.stored, "message")?).filter(|text| !text.is_empty());
        let element = word(self.stored, "element_ref")?;
        let uri = format!(
            "{}:{}",
            if kind.is_empty() { "target" } else { kind },
            if target.is_empty() { "unknown" } else { target }
        );
        let mut location = json!({"physicalLocation": {"artifactLocation": {"uri": uri, "uriBaseId": "%SRCROOT%"}}});
        if !element.is_empty() {
            location["logicalLocations"] = json!([{
                "name": element,
                "kind": "element",
                "fullyQualifiedName": format!("{kind}/{target}/{element}"),
            }]);
        }
        let mut properties = Map::new();
        let category = self.stored.get("category").cloned().unwrap_or_else(|| "compliance".into());
        properties.insert("category".to_owned(), category);
        properties.insert("passed".to_owned(), self.passed.into());
        if let Some(suggestion) = told(self.stored, "suggestion") {
            properties.insert("suggestion".to_owned(), suggestion);
        }
        if let Some(details) = told(self.stored, "details") {
            if !details.is_object() {
                return Err(ODD);
            }
            properties.insert("details".to_owned(), details);
        }
        Ok(json!({
            "ruleId": self.rule,
            "level": level(self.severity),
            "message": {"text": message.unwrap_or("(no message)")},
            "locations": [location],
            "kind": "fail",
            "properties": properties,
        }))
    }
}

/// The part that comes from the results: every rule once, and what did not pass.
fn told_of(results: &[Record], kind: &str, target: &str) -> Result<(Vec<Value>, Vec<Value>, usize), Stop> {
    let (mut rules, mut failed, mut passed) = (Map::new(), Vec::new(), 0);
    for stored in results {
        let item = Item::read(stored)?;
        if !item.rule.is_empty() && !rules.contains_key(item.rule) {
            rules.insert(item.rule.to_owned(), item.descriptor());
        }
        if item.passed {
            passed += 1;
        } else {
            failed.push(item.result(kind, target)?);
        }
    }
    Ok((rules.into_iter().map(|(_, rule)| rule).collect(), failed, passed))
}

pub async fn export_report_sarif(ctx: Ctx, user: Principal) -> Outcome {
    let row = one(&ctx).await?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    let version = ctx.state.app_version.as_str();
    if version.is_empty() {
        return Err(Stop::Forward("Python has not told its version"));
    }
    let (kind, target) = (row.target_type.as_str(), row.target_id.as_str());
    let (rules, results, passing) = told_of(&row.results.0, kind, target)?;
    let sets: Vec<&str> = row.rule_set.split('+').filter(|set| !set.is_empty()).collect();
    let mut reply = Reply::json(&json!({
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {
                "name": "OpenConstructionERP",
                "organization": "DataDrivenConstruction",
                "version": version,
                "informationUri": "https://datadrivenconstruction.io/openconstructionerp",
                "rules": rules,
            }},
            "results": results,
            "invocations": [{
                "executionSuccessful": true,
                "endTimeUtc": row.created_at,
                "properties": {
                    "passingChecks": passing,
                    "totalChecks": row.results.0.len(),
                    "ruleSets": sets,
                    "engineSignature": "DDC-CWICR-OE-2026",
                    "engineUri": "https://datadrivenconstruction.io",
                },
            }],
            "originalUriBaseIds": {"%SRCROOT%": {
                "uri": format!("openconstructionerp://{kind}/{target}/"),
                "description": {"text": format!("OpenConstructionERP {kind} {target}")},
            }},
            "properties": {"reportId": row.id.0, "targetType": kind, "targetId": target},
        }],
    }))?;
    reply.typed = false;
    reply.headers.push((header::CONTENT_TYPE, HeaderValue::from_static("application/sarif+json")));
    Ok(reply)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn records(results: Value) -> Vec<Record> {
        results.as_array().unwrap().iter().map(|one| one.as_object().unwrap().clone()).collect()
    }

    #[test]
    fn each_rule_once_and_what_failed() {
        let results = records(json!([
            {"rule_id": "a", "status": "pass"},
            {"rule_id": "a", "status": "error", "message": "", "element_ref": "p1", "details": {"n": 1}},
            {"rule_id": "b", "rule_name": "B", "severity": "Warning", "passed": false, "category": null},
            {"rule_id": "", "status": "skipped"},
        ]));
        let (rules, failed, passed) = told_of(&results, "boq", "7").unwrap();
        assert_eq!((rules.len(), failed.len(), passed), (2, 3, 1));
        assert_eq!(rules[0]["defaultConfiguration"]["level"], "note");
        assert_eq!(failed[0]["message"]["text"], "(no message)");
        assert_eq!(failed[0]["locations"][0]["logicalLocations"][0]["fullyQualifiedName"], "boq/7/p1");
        assert_eq!(failed[1]["level"], "warning");
        assert_eq!(failed[1]["properties"], json!({"category": null, "passed": false}));
        assert!(told_of(&records(json!([{"rule_id": 1}])), "boq", "7").is_err());
        assert!(told_of(&records(json!([{"rule_id": "a", "passed": null}])), "boq", "7").is_err());
    }
}
