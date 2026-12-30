//! Users: the caller's own preferences and passkeys.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop,
    json::truthy,
    moment,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};

#[must_use]
pub fn module() -> Module {
    let own = Access::SignedIn;
    Module::new("users")
        .shipped("get_onboarding_presets", "/api/v1/users/onboarding-presets/", Access::SignedIn)
        .or_anonymous()
        .shipped("get_onboarding_core_modules", "/api/v1/users/onboarding-presets/core/", Access::SignedIn)
        .or_anonymous()
        .shipped("get_onboarding_size_presets", "/api/v1/users/onboarding-presets/sizes/", Access::SignedIn)
        .or_anonymous()
        .get("sidebar_preferences", "/api/v1/users/me/sidebar-preferences/", own, State::On, sidebar_preferences)
        .get("onboarding", "/api/v1/users/me/onboarding/", own, State::On, onboarding)
        .get("info_blocks", "/api/v1/users/me/info-blocks/", own, State::On, info_blocks)
        .get("view_mode", "/api/v1/users/me/view-mode/", own, State::On, view_mode)
        .get("preferences", "/api/v1/users/me/preferences/", own, State::On, preferences)
        .get("passkeys", "/api/v1/users/me/mfa/passkeys/", own, State::On, passkeys)
}

#[derive(Serialize, sqlx::FromRow)]
struct Passkey {
    id: Id,
    name: String,
    created_at: String,
    last_used_at: Option<String>,
}

#[derive(Serialize)]
struct Passkeys {
    items: Vec<Passkey>,
    total: usize,
}

/// The passkeys of the caller, the oldest first.
async fn passkeys(ctx: Ctx, user: Principal) -> Outcome {
    let items: Vec<Passkey> = sqlx::query_as(concat!(
        "SELECT c.id, c.name, ",
        moment!("c.created_at"),
        " AS created_at, ",
        moment!("c.last_used_at"),
        " AS last_used_at FROM oe_users_webauthn_credential c WHERE c.user_id = $1 ORDER BY c.created_at"
    ))
    .bind(&user.id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    if items.windows(2).any(|pair| pair[0].created_at == pair[1].created_at) {
        return Err(Stop::Forward("passkeys without an order of their own"));
    }
    Reply::json(&Passkeys { total: items.len(), items })
}

/// One entry of the user's metadata. Python reads any empty value as an empty record.
fn entry<'a>(metadata: &'a Value, name: &str) -> Result<Option<&'a Value>, Stop> {
    match metadata {
        Value::Object(fields) => Ok(fields.get(name)),
        other if !truthy(other) => Ok(None),
        _ => Err(Stop::Forward("user metadata that is not a record")),
    }
}

#[derive(Debug, Serialize)]
struct SidebarPreferences<'a> {
    hidden_modules: Vec<&'a str>,
}

impl<'a> SidebarPreferences<'a> {
    fn read(metadata: &'a Value) -> Result<Self, Stop> {
        let stored = entry(metadata, "sidebar_hidden_modules")?.and_then(Value::as_array);
        let names = stored.into_iter().flatten().filter_map(Value::as_str);
        Ok(Self { hidden_modules: names.filter(|name| !py_strip(name).is_empty()).collect() })
    }
}

async fn sidebar_preferences(_: Ctx, user: Principal) -> Outcome {
    Reply::json(&SidebarPreferences::read(&user.metadata)?)
}

#[derive(Debug, Default, Serialize)]
struct Onboarding<'a> {
    completed: bool,
    company_type: Option<&'a str>,
    company_size: Option<&'a str>,
    enabled_modules: Vec<&'a str>,
    interface_mode: Option<&'a str>,
}

impl<'a> Onboarding<'a> {
    fn read(metadata: &'a Value) -> Result<Self, Stop> {
        const ODD: Stop = Stop::Forward("an onboarding record of another shape");
        let stored = match entry(metadata, "onboarding")? {
            None => return Ok(Self::default()),
            Some(Value::Object(stored)) => stored,
            Some(_) => return Err(ODD),
        };
        let text = |name: &str| match stored.get(name) {
            None | Some(Value::Null) => Ok(None),
            Some(Value::String(text)) => Ok(Some(text.as_str())),
            Some(_) => Err(ODD),
        };
        Ok(Self {
            completed: match stored.get("completed") {
                None => false,
                Some(value) => value.as_bool().ok_or(ODD)?,
            },
            company_type: text("company_type")?,
            company_size: text("company_size")?,
            enabled_modules: match stored.get("enabled_modules") {
                None => Vec::new(),
                Some(Value::Array(names)) => {
                    names.iter().map(|name| name.as_str().ok_or(ODD)).collect::<Result<_, _>>()?
                }
                Some(_) => return Err(ODD),
            },
            interface_mode: text("interface_mode")?,
        })
    }
}

async fn onboarding(_: Ctx, user: Principal) -> Outcome {
    Reply::json(&Onboarding::read(&user.metadata)?)
}

const MAX_BLOCKS: usize = 500;
const MAX_BLOCK_KEY: usize = 128;

#[derive(Debug, Default, Serialize)]
struct InfoBlocks {
    blocks: Map<String, Value>,
}

impl InfoBlocks {
    fn read(metadata: &Value) -> Result<Self, Stop> {
        let mut blocks = Map::new();
        for (key, value) in entry(metadata, "info_blocks")?.and_then(Value::as_object).into_iter().flatten() {
            let key: String = py_strip(key).chars().take(MAX_BLOCK_KEY).collect();
            if key.is_empty() {
                continue;
            }
            blocks.insert(key, Value::Bool(truthy(value)));
            if blocks.len() >= MAX_BLOCKS {
                break;
            }
        }
        Ok(Self { blocks })
    }
}

async fn info_blocks(_: Ctx, user: Principal) -> Outcome {
    Reply::json(&InfoBlocks::read(&user.metadata)?)
}

#[derive(Debug, Serialize)]
struct ViewMode<'a> {
    mode: Option<&'a str>,
}

impl<'a> ViewMode<'a> {
    fn read(metadata: &'a Value) -> Result<Self, Stop> {
        let stored = entry(metadata, "view_mode")?.and_then(Value::as_str);
        Ok(Self { mode: stored.filter(|mode| ["simple", "advanced"].contains(mode)) })
    }
}

async fn view_mode(_: Ctx, user: Principal) -> Outcome {
    Reply::json(&ViewMode::read(&user.metadata)?)
}

#[derive(Debug, Serialize, sqlx::FromRow)]
struct Preferences {
    timezone: String,
    measurement_system: String,
    paper_size: String,
    number_format: String,
    date_format: String,
    currency_code: String,
    #[sqlx(skip)]
    digit_system: String,
    secondary_calendar: Option<String>,
}

const PREFERENCES: &str = "\
    SELECT timezone, measurement_system, paper_size, number_format, date_format, currency_code, secondary_calendar \
      FROM oe_users_user WHERE id = $1";

fn digit_system(metadata: &Value) -> Result<&str, Stop> {
    let stored = entry(metadata, "digit_system")?.and_then(Value::as_str);
    Ok(stored.filter(|digits| !digits.is_empty()).unwrap_or("auto"))
}

async fn preferences(ctx: Ctx, user: Principal) -> Outcome {
    let digits = digit_system(&user.metadata)?.to_owned();
    let row: Option<Preferences> = sqlx::query_as(PREFERENCES).bind(&user.id).fetch_optional(&ctx.pool).await?;
    let mut preferences = row.ok_or(Stop::Forward("the user is gone"))?;
    preferences.digit_system = digits;
    Reply::json(&preferences)
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    /// The JSON text of an answer, or `None` when Python has to give it.
    fn text<T: Serialize>(read: Result<T, Stop>) -> Option<String> {
        read.ok().map(|answer| serde_json::to_string(&answer).unwrap())
    }

    #[test]
    fn keeps_only_names() {
        let read = |stored: Value| text(SidebarPreferences::read(&stored)).unwrap();
        assert_eq!(
            read(json!({"sidebar_hidden_modules": ["boq", " ", 5, null, " x "]})),
            r#"{"hidden_modules":["boq"," x "]}"#
        );
        for nothing in
            [json!(null), json!({}), json!({"sidebar_hidden_modules": null}), json!({"sidebar_hidden_modules": "boq"})]
        {
            assert_eq!(read(nothing), r#"{"hidden_modules":[]}"#);
        }
    }

    #[test]
    fn metadata_that_is_no_record() {
        for empty in [json!(null), json!([]), json!(""), json!(0), json!(false)] {
            assert_eq!(text(ViewMode::read(&empty)).unwrap(), r#"{"mode":null}"#, "{empty}");
        }
        for odd in [json!([1]), json!("x"), json!(1), json!(true)] {
            assert!(SidebarPreferences::read(&odd).is_err(), "{odd}");
            assert!(Onboarding::read(&odd).is_err(), "{odd}");
            assert!(InfoBlocks::read(&odd).is_err(), "{odd}");
            assert!(ViewMode::read(&odd).is_err(), "{odd}");
            assert!(digit_system(&odd).is_err(), "{odd}");
        }
    }

    #[test]
    fn onboarding_records() {
        let read = |stored: Value| text(Onboarding::read(&json!({"onboarding": stored})));
        let nothing =
            r#"{"completed":false,"company_type":null,"company_size":null,"enabled_modules":[],"interface_mode":null}"#;
        assert_eq!(text(Onboarding::read(&json!({}))).unwrap(), nothing);
        assert_eq!(read(json!({"company_type": null, "unknown": 1})).unwrap(), nothing);
        assert_eq!(
            read(
                json!({"completed": true, "company_type": "Büro", "company_size": "1-10", "enabled_modules": ["b", "a"],
                        "interface_mode": "simple"})
            )
            .unwrap(),
            r#"{"completed":true,"company_type":"Büro","company_size":"1-10","enabled_modules":["b","a"],"interface_mode":"simple"}"#
        );
        for odd in [
            json!(null),
            json!("x"),
            json!([]),
            json!({"completed": null}),
            json!({"completed": "true"}),
            json!({"company_type": 5}),
            json!({"enabled_modules": null}),
            json!({"enabled_modules": ["boq", 5]}),
        ] {
            assert!(read(odd.clone()).is_none(), "{odd}");
        }
    }

    #[test]
    fn info_block_maps() {
        let read = |stored: &str| {
            let metadata = serde_json::from_str(&format!(r#"{{"info_blocks":{stored}}}"#)).unwrap();
            text(InfoBlocks::read(&metadata)).unwrap()
        };
        for nothing in ["null", "[]", "\"x\"", "{}", r#"{" ": true}"#] {
            assert_eq!(read(nothing), r#"{"blocks":{}}"#, "{nothing}");
        }
        assert_eq!(
            read(r#"{"z": true, " a ": "false", "b": 0, "c": 0.0, "d": [], "e": {"x": 1}, "a": null, "ü": "x"}"#),
            r#"{"blocks":{"z":true,"a":false,"b":false,"c":false,"d":false,"e":true,"ü":true}}"#
        );
    }

    #[test]
    fn info_block_limits() {
        let long = "é".repeat(MAX_BLOCK_KEY + 5);
        let blocks = InfoBlocks::read(&json!({"info_blocks": {long: true}})).unwrap().blocks;
        assert_eq!(blocks.keys().next().unwrap().chars().count(), MAX_BLOCK_KEY);
        let many: Map<String, Value> = (0..MAX_BLOCKS + 9).map(|i| (format!("block{i}"), json!(true))).collect();
        let blocks = InfoBlocks::read(&json!({"info_blocks": many})).unwrap().blocks;
        assert_eq!(
            (blocks.len(), blocks.contains_key("block499"), blocks.contains_key("block500")),
            (500, true, false)
        );
    }

    #[test]
    fn view_modes() {
        let read = |stored: Value| text(ViewMode::read(&json!({"view_mode": stored}))).unwrap();
        assert_eq!(read(json!("simple")), r#"{"mode":"simple"}"#);
        assert_eq!(read(json!("advanced")), r#"{"mode":"advanced"}"#);
        for other in [json!(null), json!("Simple"), json!(["simple"]), json!(1)] {
            assert_eq!(read(other), r#"{"mode":null}"#);
        }
    }

    #[test]
    fn digit_systems() {
        assert_eq!(digit_system(&json!({"digit_system": "arab"})).unwrap(), "arab");
        for other in [json!({}), json!({"digit_system": ""}), json!({"digit_system": 5})] {
            assert_eq!(digit_system(&other).unwrap(), "auto");
        }
    }
}
