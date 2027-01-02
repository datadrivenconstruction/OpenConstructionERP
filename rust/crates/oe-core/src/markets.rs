//! The markets of the caller's company, as `app/core/active_markets.py` resolves them: the saved
//! market profile of the company, or one derived from what it already uses.

use std::sync::LazyLock;

use serde_json::{Map, Value};

use crate::{Ctx, Principal, Stop, stored::failed, text::py_strip};

/// The tag meaning "every market"; also the answer when a profile names none.
pub const ALL: &str = "*";

static SUPRANATIONAL: LazyLock<Value> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../../backend/app/core/country_data/supranational_markets.json"))
        .expect("supranational_markets.json is checked by a test")
});

static PACKAGES: LazyLock<Value> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../../backend/app/core/country_data/regional_solution_packages.json"))
        .expect("regional_solution_packages.json is checked by a test")
});

const UNSURE: Stop = Stop::Forward("a stored market setting of a form only Python reads");

/// An administrator, in the order the accounts were created.
struct Admin {
    id: String,
    email: String,
    active: bool,
    metadata: Value,
}

fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(number) => number.as_f64() != Some(0.0),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

fn code(value: Option<&Value>) -> String {
    value.and_then(Value::as_str).map(|text| py_strip(text).to_uppercase()).unwrap_or_default()
}

/// The list under a key that Python reads as `value or []`.
fn list(value: Option<&Value>) -> Result<&[Value], Stop> {
    match value {
        Some(Value::Array(items)) => Ok(items),
        Some(other) if truthy(other) => Err(UNSURE),
        _ => Ok(&[]),
    }
}

/// The map under a key that Python reads as `value or {}`.
fn map(value: Option<&Value>) -> Result<Option<&Map<String, Value>>, Stop> {
    match value {
        Some(Value::Object(map)) => Ok(Some(map)),
        Some(other) if truthy(other) => Err(UNSURE),
        _ => Ok(None),
    }
}

/// Country and subdivision of one market of a profile, when it names a country.
fn entry(value: &Value) -> Result<Option<(String, String)>, Stop> {
    let (country, subdivision) = match value {
        Value::String(_) => (code(Some(value)), None),
        Value::Object(map) => (code(map.get("country")), map.get("subdivision")),
        _ => return Ok(None),
    };
    if country.len() != 2 || !country.bytes().all(|byte| byte.is_ascii_alphabetic()) {
        return Ok(None);
    }
    if subdivision.is_some_and(|value| truthy(value) && !value.is_string()) {
        return Err(UNSURE);
    }
    Ok(Some((country, code(subdivision))))
}

/// The codes of a profile with this primary and these extra markets, primary first.
fn codes(primary: Option<&Value>, extra: &[Value]) -> Result<(bool, Vec<String>), Stop> {
    let primary = primary.map(entry).transpose()?.flatten();
    let mut kept: Vec<(String, String)> = Vec::new();
    for item in extra {
        if let Some(found) = entry(item)?
            && primary.as_ref().is_none_or(|first| first.0 != found.0)
            && !kept.contains(&found)
        {
            kept.push(found);
        }
    }
    let named = primary.is_some();
    let mut out: Vec<String> = primary.into_iter().chain(kept).map(|(country, _)| country).collect();
    if out.is_empty() {
        out.push(ALL.to_owned());
    }
    Ok((named, out))
}

/// The markets of the saved profile, or nothing when none with a primary market was saved.
fn saved(metadata: &Value) -> Result<Option<Vec<String>>, Stop> {
    let Some(Value::Object(raw)) = metadata.get("market_profile") else { return Ok(None) };
    // Python raises on a `keep_modules` it cannot walk.
    if raw.get("keep_modules").is_some_and(|value| truthy(value) && !value.is_array()) {
        return Err(UNSURE);
    }
    let (named, out) = codes(raw.get("primary"), list(raw.get("extra_markets"))?)?;
    Ok(named.then_some(out))
}

/// The markets that follow from the installed regional packages and the projects.
fn derived(metadata: &Value, project_countries: &[String]) -> Result<Vec<String>, Stop> {
    let mut candidates: Vec<String> = Vec::new();
    let installed = map(metadata.get("solution_packages"))?.and_then(|found| found.get("installed"));
    for package in list(installed)? {
        if package.is_array() || package.is_object() {
            return Err(UNSURE);
        }
        let profiles = package
            .as_str()
            .and_then(|id| PACKAGES["packages"].get(id))
            .and_then(|found| found["profiles"].as_object());
        candidates.extend(profiles.into_iter().flat_map(Map::keys).map(|key| py_strip(key).to_uppercase()));
    }
    let mut counted: Vec<(String, usize)> = Vec::new();
    for country in project_countries.iter().map(|text| py_strip(text).to_uppercase()) {
        if country.chars().count() != 2 {
            continue;
        }
        match counted.iter_mut().find(|(known, _)| *known == country) {
            Some((_, count)) => *count += 1,
            None => counted.push((country, 1)),
        }
    }
    // Stable, so that equal counts keep the order of the projects, as `Counter.most_common` does.
    counted.sort_by_key(|(_, count)| std::cmp::Reverse(*count));
    candidates.extend(counted.into_iter().map(|(country, _)| country));
    let mut ordered: Vec<Value> = Vec::new();
    for candidate in candidates.into_iter().filter(|text| !text.is_empty()) {
        let candidate = Value::String(candidate);
        if !ordered.contains(&candidate) {
            ordered.push(candidate);
        }
    }
    let (_, out) = codes(ordered.first(), ordered.get(1..).unwrap_or_default())?;
    // Python looks the module switches up for a profile with markets, and raises on anything but a map.
    if out != [ALL] {
        map(metadata.get("module_preferences"))?;
    }
    Ok(out)
}

/// A seeded login, for which no mailbox exists: `is_non_mailbox_login`.
fn seeded_login(email: &str) -> bool {
    const SEEDED: [&str; 5] = [
        "demo@openconstructionerp.com",
        "estimator@openconstructionerp.com",
        "manager@openconstructionerp.com",
        "admin@openestimate.io",
        "demo@openestimator.io",
    ];
    let address = py_strip(email).to_lowercase();
    if SEEDED.contains(&address.as_str()) {
        return true;
    }
    let Some((_, domain)) = address.rsplit_once('@') else { return false };
    match domain.trim_end_matches('.') {
        "openconstructionerp.com" => address.trim_end_matches('.') != "info@openconstructionerp.com",
        "openestimator.io" => true,
        _ => false,
    }
}

/// The administrator whose settings are those of the company, see `pick_holder`.
fn holder(admins: &[Admin]) -> Result<Option<&Admin>, Stop> {
    let mut newest: Option<(&Admin, &str)> = None;
    for admin in admins {
        if saved(&admin.metadata)?.is_none() {
            continue;
        }
        let at = match admin.metadata.get("market_profile_saved_at") {
            Some(Value::String(at)) => at.as_str(),
            Some(other) if truthy(other) => return Err(UNSURE),
            _ => "",
        };
        if newest.is_none_or(|(_, best)| at > best) {
            newest = Some((admin, at));
        }
    }
    Ok(newest
        .map(|(admin, _)| admin)
        .or_else(|| admins.iter().find(|admin| admin.active && !seeded_login(&admin.email)))
        .or_else(|| admins.iter().find(|admin| admin.active)))
}

/// The metadata of the account that carries the company's profile, and the profile if it has one.
fn company<'a>(user: &'a Principal, admins: &'a [Admin]) -> Result<(&'a Value, Option<Vec<String>>), Stop> {
    let Some(holder) = holder(admins)?.filter(|admin| admin.id != user.id) else {
        return Ok((&user.metadata, saved(&user.metadata)?));
    };
    if let Some(found) = saved(&holder.metadata)? {
        return Ok((&holder.metadata, Some(found)));
    }
    match saved(&user.metadata)? {
        // Python copies the caller's older profile to the holder while it reads.
        Some(_) if user.is_admin() => Err(Stop::Forward("Python moves the market profile to the company account")),
        found => Ok((&holder.metadata, found)),
    }
}

/// Market codes of the caller's company profile, primary first; `["*"]` when none is set.
pub async fn active(ctx: &Ctx, user: &Principal) -> Result<Vec<String>, Stop> {
    // A token with a tenant of its own is not answered here, so the company is this installation.
    let rows: Vec<(String, String, bool, Option<String>)> = sqlx::query_as(
        "SELECT id::text, email, is_active, metadata::text FROM oe_users_user WHERE role = 'admin' ORDER BY created_at",
    )
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut admins = Vec::with_capacity(rows.len());
    for (id, email, active, metadata) in rows {
        let metadata = match metadata {
            Some(text) => serde_json::from_str(&text).map_err(|_| UNSURE)?,
            None => Value::Null,
        };
        admins.push(Admin { id, email, active, metadata });
    }
    let (metadata, found) = company(user, &admins)?;
    if let Some(found) = found {
        return Ok(found);
    }
    if ctx.state.active_pack()?.is_some() {
        return Err(Stop::Forward("the active pack names a market of its own"));
    }
    let countries: Vec<String> =
        sqlx::query_scalar("SELECT country_code FROM oe_projects_project WHERE country_code <> '' ORDER BY created_at")
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    derived(metadata, &countries)
}

/// Whether a pack for `countries` is active in `markets`, see `pack_active`.
#[must_use]
pub fn pack_active(markets: &[String], countries: &[&str]) -> bool {
    let active = expanded(markets);
    !active.iter().any(|code| code == ALL) && countries.iter().any(|c| active.contains(&py_strip(c).to_uppercase()))
}

/// The markets and the supranational ones they belong to.
#[must_use]
pub fn expanded(markets: &[String]) -> Vec<String> {
    let mut out: Vec<String> = markets.iter().map(|m| py_strip(m).to_uppercase()).filter(|m| !m.is_empty()).collect();
    let more: Vec<String> = SUPRANATIONAL["markets"]
        .as_object()
        .into_iter()
        .flatten()
        .filter(|(_, members)| members.as_array().is_some_and(|all| all.iter().any(|m| out.contains(&code(Some(m))))))
        .map(|(market, _)| market.to_uppercase())
        .collect();
    out.extend(more);
    out
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn admin(id: &str, email: &str, active: bool, metadata: Value) -> Admin {
        Admin { id: id.to_owned(), email: email.to_owned(), active, metadata }
    }

    fn profile(country: &str, at: &str) -> Value {
        json!({"market_profile": {"primary": {"country": country}}, "market_profile_saved_at": at})
    }

    fn strings(values: &[&str]) -> Vec<String> {
        values.iter().map(|v| (*v).to_owned()).collect()
    }

    #[test]
    fn a_saved_profile_lists_the_primary_first_and_drops_repeats() {
        let metadata = json!({"market_profile": {
            "primary": " de ", "extra_markets": ["AT", {"country": "de"}, "at", "123", {"country": "CH"}],
        }});
        assert_eq!(saved(&metadata).unwrap(), Some(strings(&["DE", "AT", "CH"])));
        assert_eq!(saved(&json!({"market_profile": {"extra_markets": ["AT"]}})).unwrap(), None);
        assert_eq!(saved(&json!({})).unwrap(), None);
    }

    #[test]
    fn a_derived_profile_puts_packages_before_the_commonest_project_country() {
        assert_eq!(derived(&Value::Null, &[]).unwrap(), strings(&["*"]));
        let countries = strings(&["FR", "de", "DE", "Germany"]);
        assert_eq!(derived(&json!({}), &countries).unwrap(), strings(&["DE", "FR"]));
    }

    #[test]
    fn the_newest_saved_profile_then_the_oldest_real_admin_holds_the_company() {
        let admins = [
            admin("a", "demo@openconstructionerp.com", true, json!({})),
            admin("b", "boss@company.de", true, json!({})),
            admin("c", "second@company.de", true, profile("AT", "2027-01-01")),
            admin("d", "third@company.de", false, profile("CH", "2027-02-01")),
        ];
        assert_eq!(holder(&admins).unwrap().unwrap().id, "d");
        assert_eq!(holder(&admins[..2]).unwrap().unwrap().id, "b");
        assert_eq!(holder(&admins[..1]).unwrap().unwrap().id, "a");
        assert!(holder(&[]).unwrap().is_none());
    }

    #[test]
    fn a_supranational_market_comes_with_its_members() {
        assert!(expanded(&strings(&["de"])).contains(&"EU".to_owned()));
        assert!(pack_active(&strings(&["DE"]), &["EU"]));
        assert!(!pack_active(&strings(&["*"]), &["DE"]));
        assert!(PACKAGES["packages"].as_object().is_some_and(|all| !all.is_empty()));
    }
}
