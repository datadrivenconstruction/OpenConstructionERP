//! Menu Studio: the published company menu and what the caller sees of it.

use std::collections::HashSet;

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Role, State, Stop};
use serde::Serialize;
use serde_json::{Map, Value};

#[must_use]
pub fn module() -> Module {
    Module::new("menu_studio").get(
        "company",
        "/api/v1/menu-studio/company/",
        Access::Permission { key: "menu_studio.read", role: Role::Viewer },
        State::On,
        company,
    )
}

/// The tenant of a token without a tenant claim. Tokens that carry one never get here.
const WORKSPACE: &str = "workspace";
/// Rows no job role can lose: the way back.
const CORE_ROUTES: [&str; 2] = ["/", "/projects"];
const ODD_MENU: Stop = Stop::Forward("a stored menu of another shape");

#[derive(Debug, Default, Serialize, PartialEq, Eq)]
struct Personal<'a> {
    density: Option<&'a str>,
    role: Option<&'a str>,
    seen_version: Option<u64>,
}

impl<'a> Personal<'a> {
    /// Settings that Python's schema refuses count as none at all.
    fn read(metadata: &'a Value) -> Result<Self, Stop> {
        let stored = match metadata {
            Value::Null => return Ok(Self::default()),
            Value::Object(fields) => fields.get("menu_studio"),
            _ => return Err(Stop::Forward("user metadata that is not a record")),
        };
        match stored {
            Some(Value::Object(fields)) => Ok(Self::fields(fields)?.unwrap_or_default()),
            _ => Ok(Self::default()),
        }
    }

    /// `None` when the schema refuses the settings.
    fn fields(fields: &'a Map<String, Value>) -> Result<Option<Self>, Stop> {
        let mut read = Self::default();
        for (name, value) in fields {
            match (name.as_str(), value) {
                ("density" | "role" | "seen_version", Value::Null) => {}
                ("density", Value::String(text)) if ["compact", "normal", "descriptions"].contains(&text.as_str()) => {
                    read.density = Some(text);
                }
                ("role", Value::String(text)) if text.chars().count() <= 40 => read.role = Some(text),
                ("seen_version", Value::Number(number)) if number.is_u64() => read.seen_version = number.as_u64(),
                ("seen_version", Value::Bool(_) | Value::String(_)) => {
                    return Err(Stop::Forward("a menu version that may still be a number to Python"));
                }
                ("seen_version", Value::Number(number)) if number.is_f64() => {
                    return Err(Stop::Forward("a menu version that may still be a number to Python"));
                }
                _ => return Ok(None),
            }
        }
        Ok(Some(read))
    }
}

/// Whether Python certainly writes the value the way it is written here. It may not for
/// fractions and for whole numbers beyond 64 bits, which are read as fractions.
fn exact(value: &Value) -> bool {
    match value {
        Value::Number(number) => !number.is_f64(),
        Value::Array(items) => items.iter().all(exact),
        Value::Object(fields) => fields.values().all(exact),
        _ => true,
    }
}

/// `value or {}` / `value or []` for a value that is a container, empty or missing.
fn present(value: Option<&Value>) -> Option<&Value> {
    value.filter(|value| !value.is_null())
}

/// The menu as one job role sees it: its removals applied, never its additions.
fn effective(menu: &Map<String, Value>, role: Option<&str>) -> Result<Option<Map<String, Value>>, Stop> {
    if menu.is_empty() {
        return Ok(None);
    }
    let role = match present(menu.get("roles")) {
        None => None,
        Some(roles) => present(roles.as_object().ok_or(ODD_MENU)?.get(role.unwrap_or_default())),
    };
    let removed = match role {
        None => None,
        Some(role) => present(role.as_object().ok_or(ODD_MENU)?.get("remove")),
    };
    let mut routes = HashSet::new();
    if let Some(removed) = removed {
        for route in removed.as_array().ok_or(ODD_MENU)? {
            routes.insert(route.as_str().ok_or(ODD_MENU)?);
        }
    }
    routes.retain(|route| !CORE_ROUTES.contains(route));
    let mut seen = menu.clone();
    if routes.is_empty() {
        return Ok(Some(seen));
    }
    let mut items = Vec::new();
    if let Some(stored) = present(menu.get("items")) {
        for item in stored.as_array().ok_or(ODD_MENU)? {
            let route = match item.as_object().ok_or(ODD_MENU)?.get("route") {
                None => None,
                Some(route) => Some(route.as_str().ok_or(ODD_MENU)?),
            };
            if route.is_none_or(|route| !routes.contains(route)) {
                items.push(item.clone());
            }
        }
    }
    seen.insert("items".to_owned(), Value::Array(items));
    Ok(Some(seen))
}

#[derive(sqlx::FromRow)]
struct Live {
    version: i32,
    published_at: String,
    payload: String,
}

const LIVE: &str = r#"
    SELECT version, payload::text AS payload,
           replace(to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'), '.000000Z', 'Z')
             AS published_at
      FROM oe_menu_studio_version WHERE tenant_id = $1 ORDER BY version DESC LIMIT 1"#;

#[derive(Serialize)]
struct Company<'a> {
    version: Option<i32>,
    published_at: Option<String>,
    payload: Option<Map<String, Value>>,
    effective: Option<Map<String, Value>>,
    personal: Personal<'a>,
    can_publish: bool,
}

fn menu(payload: &str) -> Result<Map<String, Value>, Stop> {
    match serde_json::from_str(payload) {
        Ok(menu) if exact(&menu) => match menu {
            Value::Object(menu) => Ok(menu),
            _ => Err(ODD_MENU),
        },
        _ => Err(ODD_MENU),
    }
}

async fn company(ctx: Ctx, user: Principal) -> Outcome {
    let personal = Personal::read(&user.metadata)?;
    let can_publish = match ctx.settings.matrix.check(&user.role, "menu_studio.publish", Role::Admin, false) {
        Ok(()) => true,
        Err(Stop::Refuse(_)) => false,
        Err(unknown) => return Err(unknown),
    };
    let live: Option<Live> = sqlx::query_as(LIVE).bind(WORKSPACE).fetch_optional(&ctx.pool).await?;
    let (version, published_at, payload) = match live {
        None => (None, None, None),
        Some(live) => (Some(live.version), Some(live.published_at), Some(menu(&live.payload)?)),
    };
    let effective = match &payload {
        None => None,
        Some(menu) => effective(menu, personal.role)?,
    };
    Reply::json(&Company { version, published_at, payload, effective, personal, can_publish })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn personal_settings() {
        let full = json!({"menu_studio": {"density": "compact", "role": "Büro", "seen_version": 3}});
        let read = Personal::read(&full).unwrap();
        assert_eq!(read, Personal { density: Some("compact"), role: Some("Büro"), seen_version: Some(3) });
        for none in [
            json!(null),
            json!({}),
            json!({"menu_studio": null}),
            json!({"menu_studio": "x"}),
            json!({"menu_studio": {"role": "site", "pins": []}}),
            json!({"menu_studio": {"role": "site", "density": "huge"}}),
            json!({"menu_studio": {"role": "site", "seen_version": -1}}),
            json!({"menu_studio": {"role": "site", "seen_version": []}}),
            json!({"menu_studio": {"role": "r".repeat(41)}}),
        ] {
            assert_eq!(Personal::read(&none).unwrap(), Personal::default(), "{none}");
        }
        for unsure in [json!("5"), json!(5.0), json!(true)] {
            assert!(Personal::read(&json!({"menu_studio": {"seen_version": unsure}})).is_err(), "{unsure}");
        }
        assert!(Personal::read(&json!([1])).is_err());
    }

    fn seen(stored: &str, role: Option<&str>) -> Option<String> {
        let seen = effective(&menu(stored).ok()?, role).ok()?;
        Some(serde_json::to_string(&seen).unwrap())
    }

    #[test]
    fn a_role_only_loses_rows() {
        let stored = r#"{"schema": "oe.menu/1", "roles": {"site": {"add": ["/x"], "remove": ["/", "/boq"]}, "finance": {"remove": ["/projects"]}}, "items": [{"route": "/"}, {"route": "/boq"}, {"order": 1}], "density": "normal"}"#;
        let whole = serde_json::to_string(&menu(stored).unwrap()).unwrap();
        for unchanged in [None, Some("finance"), Some("nobody")] {
            assert_eq!(seen(stored, unchanged).unwrap(), whole);
        }
        assert_eq!(seen(stored, Some("site")).unwrap(), whole.replace(r#"{"route":"/boq"},"#, ""));
    }

    #[test]
    fn odd_menus() {
        assert_eq!(seen("{}", Some("site")).unwrap(), "null");
        assert_eq!(seen(r#"{"roles": null, "items": null}"#, None).unwrap(), r#"{"roles":null,"items":null}"#);
        assert_eq!(
            seen(r#"{"roles": {"site": {"remove": ["/a"]}}}"#, Some("site")).unwrap(),
            r#"{"roles":{"site":{"remove":["/a"]}},"items":[]}"#
        );
        for forwarded in [
            "[]",
            "5",
            r#"{"order": 1.5}"#,
            r#"{"roles": []}"#,
            r#"{"roles": {"site": {"remove": [5]}}}"#,
            r#"{"roles": {"site": {"remove": ["/a"]}}, "items": ["/a"]}"#,
            r#"{"roles": {"site": {"remove": ["/a"]}}, "items": [{"route": 5}]}"#,
        ] {
            assert!(seen(forwarded, Some("site")).is_none(), "{forwarded}");
        }
    }
}
