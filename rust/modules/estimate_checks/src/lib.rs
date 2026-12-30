//! Estimate checks: the settings of the workspace and how a user wants the findings shown.

use std::sync::LazyLock;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop,
    stored::{Record, Stored, failed, plain},
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

#[must_use]
pub fn module() -> Module {
    let read = Access::Permission("estimate_checks.read");
    Module::new("estimate_checks")
        .get("get_preference", "/api/v1/estimate-checks/preference", read, State::On, get_preference)
        .get("get_settings", "/api/v1/estimate-checks/settings", read, State::On, get_settings)
        .write_body(
            "put_preference",
            Method::PUT,
            "/api/v1/estimate-checks/preference",
            Access::NoProject { permission: Some("estimate_checks.read"), reason: "a preference of the user alone" },
            State::On,
            write::put_preference,
        )
}

#[derive(Serialize)]
struct Preference {
    display_mode: String,
}

async fn get_preference(ctx: Ctx, user: Principal) -> Outcome {
    let mode: Option<String> = sqlx::query_scalar("SELECT display_mode FROM oe_estchk_user_pref WHERE user_id = $1")
        .bind(&user.id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let display_mode = mode.unwrap_or_else(|| "badge".to_owned());
    if !["all", "issues", "badge", "off"].contains(&display_mode.as_str()) {
        return Err(Stop::Forward("a mode that Python refuses"));
    }
    Reply::json(&Preference { display_mode })
}

/// The answer of Python while nobody has stored settings. The comparison holds it equal.
static DEFAULTS: LazyLock<Record> =
    LazyLock::new(|| serde_json::from_str(include_str!("settings.json")).expect("settings.json is checked by a test"));

/// What the workspace has stored. An empty value leaves the default, except for the bounds of a figure.
#[derive(Deserialize)]
struct Settings {
    comparables: Option<String>,
    min_comparables: Option<i64>,
    warning_margin: Option<f64>,
    database_rate_tolerance_pct: Option<f64>,
    count_warning_share_pct: Option<f64>,
    kpis: Option<Record>,
}

/// The defaults with the stored settings laid over them, or nothing for a value Python may refuse.
fn overlaid(stored: Record) -> Option<Record> {
    let stored: Settings = serde_json::from_value(Value::Object(stored)).ok()?;
    let mut all = DEFAULTS.clone();
    if let Some(value) = stored.comparables {
        *all.get_mut("comparables")? = ["auto", "currency", "all"].contains(&value.as_str()).then(|| json!(value))?;
    }
    if let Some(value) = stored.min_comparables {
        *all.get_mut("min_comparables")? = (2..=200).contains(&value).then(|| json!(value))?;
    }
    for (name, value, least, most) in [
        ("warning_margin", stored.warning_margin, 0.0, 10.0),
        ("database_rate_tolerance_pct", stored.database_rate_tolerance_pct, 0.0001, 1000.0),
        ("count_warning_share_pct", stored.count_warning_share_pct, 0.0001, 100.0),
    ] {
        if let Some(value) = value {
            *all.get_mut(name)? = (plain(value) && (least..=most).contains(&value)).then(|| json!(value))?;
        }
    }
    let kpis = all.get_mut("kpis")?.as_object_mut()?;
    for (name, changes) in stored.kpis.unwrap_or_default() {
        let (Some(kpi), Value::Object(changes)) = (kpis.get_mut(&name), changes) else { continue };
        for (key, value) in changes {
            let shown = match (key.as_str(), &value) {
                ("enabled", Value::Bool(_)) | ("low" | "high", Value::Null) => value,
                ("low" | "high", Value::Number(number)) => json!(number.as_f64().filter(|value| plain(*value))?),
                ("enabled" | "low" | "high", _) => return None,
                _ => continue,
            };
            *kpi.get_mut(&key)? = shown;
        }
    }
    Some(all)
}

async fn get_settings(ctx: Ctx, _: Principal) -> Outcome {
    let stored: Option<Stored<Option<Record>>> =
        sqlx::query_scalar("SELECT t.settings::text FROM oe_estchk_settings t WHERE t.tenant_key = ''")
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    match stored.and_then(|stored| stored.0) {
        Some(stored) => Reply::json(&overlaid(stored).ok_or(Stop::Forward("settings Python may refuse"))?),
        None => Reply::json(&*DEFAULTS),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn with(text: &str) -> Option<Record> {
        overlaid(serde_json::from_str(text).unwrap())
    }

    #[test]
    fn stored_settings_over_the_defaults() {
        let all = with(
            r#"{"min_comparables": 7, "warning_margin": 1, "comparables": null, "other": 1,
                "kpis": {"labour_share": {"enabled": false, "low": 12, "x": 1}, "unknown": {}, "duplicates": 5}}"#,
        )
        .unwrap();
        assert_eq!(all["comparables"], "auto");
        assert_eq!(all["min_comparables"], 7);
        assert_eq!(all["warning_margin"].to_string(), "1.0");
        assert_eq!(all["kpis"]["labour_share"].to_string(), r#"{"enabled":false,"low":12.0,"high":null}"#);
        assert_eq!(with("{}").unwrap(), *DEFAULTS);
    }

    #[test]
    fn values_python_may_refuse() {
        for text in [
            r#"{"min_comparables": 1}"#,
            r#"{"warning_margin": "1"}"#,
            r#"{"comparables": "none"}"#,
            r#"{"kpis": {"labour_share": {"enabled": null}}}"#,
        ] {
            assert!(with(text).is_none(), "{text}");
        }
    }
}

// Last, so that the macros above are in scope.
mod write;
