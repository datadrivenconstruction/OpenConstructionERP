//! Menu Studio: the published company menu, what the caller sees of it, its versions and templates
//! and the personal settings. What an active pack adds stays with Python.

mod write;

use http::Method;
use std::collections::HashSet;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask,
    json::record,
    moment,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};

#[must_use]
pub fn module() -> Module {
    let read = Access::Permission("menu_studio.read");
    let removal = Access::NoProject {
        permission: Some("menu_studio.publish"),
        reason: "templates belong to the company, not to a project",
    };
    Module::new("menu_studio")
        .get("company", "/api/v1/menu-studio/company/", read, State::On, company)
        .get("list_versions", "/api/v1/menu-studio/company/versions/", read, State::On, versions)
        .get("list_templates", "/api/v1/menu-studio/company/templates/", read, State::On, templates)
        .get("get_pack_menu_data", "/api/v1/menu-studio/pack/", read, State::On, pack)
        .get("preview_role", "/api/v1/menu-studio/company/preview/", read, State::On, preview)
        .get("get_personal", "/api/v1/menu-studio/me/", Access::Permission("menu_studio.personal"), State::On, personal)
        .write(
            "delete_template",
            Method::DELETE,
            "/api/v1/menu-studio/company/templates/{template_id}",
            removal,
            State::On,
            write::delete,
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

const LIVE: &str = concat!(
    "SELECT version, payload::text AS payload, ",
    moment!("created_at"),
    " AS published_at FROM oe_menu_studio_version WHERE tenant_id = $1 ORDER BY version DESC LIMIT 1"
);

#[derive(Serialize)]
struct Company<'a> {
    version: Option<i32>,
    published_at: Option<String>,
    payload: Option<Map<String, Value>>,
    effective: Option<Map<String, Value>>,
    personal: Personal<'a>,
    can_publish: bool,
}

async fn company(ctx: Ctx, user: Principal) -> Outcome {
    let personal = Personal::read(&user.metadata)?;
    let can_publish = ctx.holds(&user, "menu_studio.publish")?;
    let live: Option<Live> = sqlx::query_as(LIVE).bind(WORKSPACE).fetch_optional(&ctx.pool).await?;
    let (version, published_at, payload) = match live {
        None => (None, None, None),
        Some(live) => (Some(live.version), Some(live.published_at), Some(record(&live.payload)?)),
    };
    let effective = match &payload {
        None => None,
        Some(menu) => effective(menu, personal.role)?,
    };
    Reply::json(&Company { version, published_at, payload, effective, personal, can_publish })
}

const MENU_ROLES: [&str; 5] = ["estimator", "project_manager", "site", "procurement", "finance"];

#[derive(Serialize)]
struct Preview {
    version: Option<i32>,
    menu: Option<Map<String, Value>>,
}

/// The live menu as one job role sees it.
async fn preview(ctx: Ctx, _: Principal) -> Outcome {
    let role = ask::one_of(&ctx, "role", &MENU_ROLES)?;
    let live: Option<Live> = sqlx::query_as(LIVE).bind(WORKSPACE).fetch_optional(&ctx.pool).await?;
    let (version, menu) = match live {
        None => (None, None),
        Some(live) => (Some(live.version), effective(&record(&live.payload)?, role)?),
    };
    Reply::json(&Preview { version, menu })
}

fn without_a_pack(ctx: &Ctx) -> Result<(), Stop> {
    match ctx.state.active_pack()? {
        Some(_) => Err(Stop::Forward("the active pack brings menus of its own")),
        None => Ok(()),
    }
}

/// What a pack recommends for the menu.
async fn pack(ctx: Ctx, _: Principal) -> Outcome {
    if ctx.query("slug").is_some() {
        return Err(Stop::Forward("a pack by its name"));
    }
    without_a_pack(&ctx)?;
    let nothing: [Value; 0] = [];
    Reply::json(&json!({
        "slug": null,
        "country": null,
        "menu_recommendations": nothing,
        "menu_templates": nothing,
        "menu_labels": {},
    }))
}

#[derive(sqlx::FromRow)]
struct Template {
    id: Id,
    name: String,
    payload: Stored<Option<Record>>,
}

/// The menus the company has saved as templates.
async fn templates(ctx: Ctx, _: Principal) -> Outcome {
    without_a_pack(&ctx)?;
    let rows: Vec<Template> = sqlx::query_as(
        "SELECT id, name, payload::text AS payload FROM oe_menu_studio_template WHERE tenant_id = $1 ORDER BY name",
    )
    .bind(WORKSPACE)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let items: Vec<Value> = rows
        .into_iter()
        .map(|row| {
            json!({
                "id": row.id,
                "name": row.name,
                "name_key": null,
                "source": "own",
                "pack_slug": null,
                "for_presets": [],
                "payload": row.payload,
                "modules": [],
            })
        })
        .collect();
    let total = items.len();
    Reply::json(&json!({"items": items, "total": total, "offset": 0, "limit": total.max(1)}))
}

async fn personal(_: Ctx, user: Principal) -> Outcome {
    Reply::json(&Personal::read(&user.metadata)?)
}

#[derive(sqlx::FromRow)]
struct Published {
    id: Id,
    version: i32,
    note: Option<String>,
    restored_from: Option<i32>,
    created_by: Option<Id>,
    created_at: String,
    payload: String,
}

#[derive(Serialize)]
struct Version {
    id: Id,
    version: i32,
    note: String,
    restored_from: Option<i32>,
    created_by: Option<Id>,
    created_at: String,
    added: usize,
    removed: usize,
}

#[derive(Serialize)]
struct Versions {
    items: Vec<Version>,
    total: usize,
    offset: u8,
    limit: usize,
}

const VERSIONS: &str = concat!(
    "SELECT id, version, note, restored_from, created_by, payload::text AS payload, ",
    moment!("created_at"),
    " AS created_at FROM oe_menu_studio_version WHERE tenant_id = $1 ORDER BY version DESC LIMIT 50"
);

/// The rows of a list in a menu, each an object with a text under `key` and a whole `order`.
fn rows<'a>(menu: &'a Map<String, Value>, list: &str, key: &str) -> Result<Vec<&'a str>, Stop> {
    let Some(stored) = present(menu.get(list)) else { return Ok(Vec::new()) };
    let named = |row: &'a Value| {
        let row = row.as_object()?;
        let whole = row.get("order").is_none_or(Value::is_i64);
        let grouped = row.get("group").is_none_or(|group| group.is_string() || group.is_null());
        row.get(key)?.as_str().filter(|_| whole && grouped)
    };
    stored.as_array().ok_or(ODD_MENU)?.iter().map(|row| named(row).ok_or(ODD_MENU)).collect()
}

/// The routes of a menu. What Python would stumble over while it compares two menus is refused.
fn routes(payload: &str) -> Result<HashSet<String>, Stop> {
    let menu = match serde_json::from_str(payload) {
        Ok(Value::Object(menu)) => menu,
        _ => return Err(ODD_MENU),
    };
    rows(&menu, "groups", "id")?;
    let labels = present(menu.get("labels"));
    if !labels.is_none_or(|labels| labels.is_object() || labels.as_array().is_some_and(Vec::is_empty)) {
        return Err(ODD_MENU);
    }
    Ok(rows(&menu, "items", "route")?.into_iter().map(str::to_owned).collect())
}

/// Newest first, each with the rows it added and removed against the version before it.
async fn versions(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Published> = sqlx::query_as(VERSIONS).bind(WORKSPACE).fetch_all(&ctx.pool).await.map_err(failed)?;
    let menus = rows.iter().map(|row| routes(&row.payload)).collect::<Result<Vec<_>, _>>()?;
    let first = HashSet::new();
    let items: Vec<Version> = rows
        .into_iter()
        .enumerate()
        .map(|(at, row)| {
            let (now, before) = (&menus[at], menus.get(at + 1).unwrap_or(&first));
            Version {
                id: row.id,
                version: row.version,
                note: row.note.unwrap_or_default(),
                restored_from: row.restored_from,
                created_by: row.created_by,
                created_at: row.created_at,
                added: now.difference(before).count(),
                removed: before.difference(now).count(),
            }
        })
        .collect();
    let total = items.len();
    Reply::json(&Versions { items, total, offset: 0, limit: total.max(1) })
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
        let seen = effective(&record(stored).ok()?, role).ok()?;
        Some(serde_json::to_string(&seen).unwrap())
    }

    #[test]
    fn a_role_only_loses_rows() {
        let stored = r#"{"schema": "oe.menu/1", "roles": {"site": {"add": ["/x"], "remove": ["/", "/boq"]}, "finance": {"remove": ["/projects"]}}, "items": [{"route": "/"}, {"route": "/boq"}, {"order": 1}], "density": "normal"}"#;
        let whole = serde_json::to_string(&record(stored).unwrap()).unwrap();
        for unchanged in [None, Some("finance"), Some("nobody")] {
            assert_eq!(seen(stored, unchanged).unwrap(), whole);
        }
        assert_eq!(seen(stored, Some("site")).unwrap(), whole.replace(r#"{"route":"/boq"},"#, ""));
    }

    #[test]
    fn routes_of_a_menu() {
        let two = r#"{"items": [{"route": "/", "order": 0}, {"route": "/boq"}, {"route": "/"}], "labels": []}"#;
        assert_eq!(routes(two).unwrap().len(), 2);
        assert!(routes("{}").unwrap().is_empty());
        for odd in [
            "[]",
            r#"{"items": [{"order": 1}]}"#,
            r#"{"items": [{"route": "/", "order": "1"}]}"#,
            r#"{"groups": [{"order": 1}]}"#,
            r#"{"labels": "x"}"#,
        ] {
            assert!(routes(odd).is_err(), "{odd}");
        }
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
