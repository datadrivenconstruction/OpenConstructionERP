//! The setup of a project: the presets of the wizard, the stored profile and its modules.

use std::sync::LazyLock;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    stored::{Id, Record, Shape, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;

/// The answer of `profile_service.list_presets()`. The comparison holds it equal to Python's.
static PRESETS: LazyLock<Value> =
    LazyLock::new(|| serde_json::from_str(include_str!("presets.json")).expect("presets.json is checked by a test"));

pub async fn presets(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&*PRESETS)
}

/// A list of names. Older profiles hold a single name, or nothing.
#[derive(Serialize)]
struct Names(Vec<String>);

impl Shape for Names {
    fn read(value: Value) -> Option<Self> {
        let names = match value {
            Value::Null => Vec::new(),
            Value::String(name) => vec![name],
            Value::Array(items) => {
                items.into_iter().filter(|item| !item.is_null()).map(String::read).collect::<Option<_>>()?
            }
            _ => return None,
        };
        Some(Self(names.into_iter().filter(|name| !name.is_empty()).collect()))
    }
}

/// A record, or an empty one in place of anything else.
#[derive(Serialize)]
struct Completion(Record);

impl Shape for Completion {
    fn read(value: Value) -> Option<Self> {
        Some(Self(Record::read(value).unwrap_or_default()))
    }
}

#[derive(Serialize, sqlx::FromRow)]
struct Profile {
    project_id: Id,
    preset: String,
    activity: Stored<Names>,
    phases: Stored<Names>,
    role: Option<String>,
    size: Option<String>,
    region: Option<String>,
    language: Option<String>,
    extensions_enabled: Stored<Names>,
    focus_mode_enabled: bool,
    setup_completion: Stored<Completion>,
}

#[derive(Serialize, sqlx::FromRow)]
struct Assignment {
    module_name: String,
    enabled: bool,
    tier: String,
    score: i32,
    phase: String,
    source: String,
    ordinal: Option<i32>,
    why: Option<String>,
}

#[derive(Serialize)]
struct Setup {
    profile: Profile,
    modules: Vec<Assignment>,
    enabled_count: usize,
    must_count: usize,
}

const PROFILE: &str = "\
    SELECT project_id, preset, activity::text AS activity, phases::text AS phases, role, size, region, language, \
           extensions_enabled::text AS extensions_enabled, focus_mode_enabled, \
           setup_completion::text AS setup_completion \
      FROM oe_project_profile WHERE project_id = $1";

const MODULES: &str = "\
    SELECT module_name, enabled, tier, score, phase, source, ordinal, why \
      FROM oe_project_module WHERE project_id = $1 ORDER BY ordinal IS NULL, ordinal";

async fn read(ctx: &Ctx) -> Result<Setup, Stop> {
    let project = ctx.project()?;
    let profile: Option<Profile> =
        sqlx::query_as(PROFILE).bind(project).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let profile = profile.ok_or(Stop::Forward("the first read stores a default profile"))?;
    let modules: Vec<Assignment> = sqlx::query_as(MODULES).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    Ok(Setup {
        profile,
        enabled_count: modules.iter().filter(|module| module.enabled).count(),
        must_count: modules.iter().filter(|module| module.tier == "must").count(),
        modules,
    })
}

pub async fn profile(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&read(&ctx).await?)
}

pub async fn modules(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&read(&ctx).await?.modules)
}

#[cfg(test)]
mod tests {
    use oe_core::stored;

    use super::*;

    #[test]
    fn presets_are_counted_right() {
        let presets = PRESETS.as_array().unwrap();
        assert!(!presets.is_empty());
        for preset in presets {
            assert_eq!(preset["module_count"], preset["modules"].as_array().unwrap().len(), "{}", preset["id"]);
        }
    }

    #[test]
    fn names_of_older_profiles() {
        let read = |text| stored::read::<Names>(text).map(|names| names.0);
        assert_eq!(read(r#"["a", null, "", "b"]"#).unwrap(), ["a", "b"]);
        assert_eq!(read(r#""construction""#).unwrap(), ["construction"]);
        for nothing in ["null", "[]", r#""""#] {
            assert!(read(nothing).unwrap().is_empty(), "{nothing}");
        }
        for other in ["5", "{}", "[1]", "true"] {
            assert!(read(other).is_none(), "{other}");
        }
    }

    #[test]
    fn completion_that_is_no_record() {
        for other in ["1", "null", "[]", r#""x""#, "{}"] {
            assert!(stored::read::<Completion>(other).unwrap().0.is_empty(), "{other}");
        }
        assert_eq!(stored::read::<Completion>(r#"{"a": 1}"#).unwrap().0.len(), 1);
    }
}
