//! The tax profile of a project: as stored, or a proposal from the day the project was created.

use std::sync::LazyLock;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop,
    stored::{Id, Record, Stored, failed},
    text::{day, py_strip},
};
use serde::Serialize;
use serde_json::Value;
use time::{Date, Month, util::days_in_month};

/// The file `item_codes.py` reads.
static STANDARDS: LazyLock<Value> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../../backend/app/core/country_data/item_code_patterns.json"))
        .expect("valid JSON")
});

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("project_tax.read"), rule: Rule::Shared };
    Module::new("project_tax").get(
        "profile",
        "/api/v1/project-tax/projects/{project_id}/profile/",
        of_project,
        State::On,
        profile,
    )
}

/// One edition of a bill standard.
#[derive(Debug, Serialize)]
struct Edition {
    key: &'static str,
    label: &'static str,
    in_force_from: Option<&'static str>,
}

#[derive(sqlx::FromRow, Serialize)]
struct Profile {
    tax_method: String,
    election_date: Option<String>,
    lock_months: Option<i32>,
    grandfathered: bool,
    simplified_basis: Option<String>,
    employer_supplied: bool,
    taxpayer_size: String,
    permit_start_date: Option<String>,
    contract_date: Option<String>,
    tender_date: Option<String>,
    standard_edition: Option<String>,
    site_subdivision: Option<String>,
    site_city: Option<String>,
    home_subdivision: Option<String>,
    home_city: Option<String>,
    notes: String,
    project_id: Id,
    stored: bool,
    #[sqlx(skip)]
    edition_source: &'static str,
    #[sqlx(skip)]
    cross_region: Option<bool>,
    #[sqlx(skip)]
    lock_ends_on: Option<String>,
    method_history: Stored<Vec<Record>>,
    #[sqlx(skip)]
    editions: Vec<Edition>,
    #[serde(skip)]
    classification_standard: Option<String>,
    #[serde(skip)]
    country_code: Option<String>,
    #[serde(skip)]
    created_on: Option<Date>,
}

const PROFILE: &str = "SELECT COALESCE(t.tax_method, 'general') AS tax_method, \
    t.election_date::text AS election_date, t.lock_months, COALESCE(t.grandfathered, false) AS grandfathered, \
    t.simplified_basis, COALESCE(t.employer_supplied, false) AS employer_supplied, \
    COALESCE(t.taxpayer_size, 'general') AS taxpayer_size, t.permit_start_date::text AS permit_start_date, \
    t.contract_date::text AS contract_date, t.tender_date::text AS tender_date, t.standard_edition, \
    t.site_subdivision, t.site_city, t.home_subdivision, t.home_city, COALESCE(t.notes, '') AS notes, \
    p.id AS project_id, t.id IS NOT NULL AS stored, \
    COALESCE(NULLIF(t.method_history::text, 'null'), '[]') AS method_history, \
    p.classification_standard, p.country_code, (p.created_at AT TIME ZONE 'UTC')::date AS created_on \
    FROM oe_projects_project p LEFT JOIN oe_project_tax_profile t ON t.project_id = p.id WHERE p.id = $1";

/// The editions that apply to a project, oldest first: those of its own standard, otherwise
/// those of the standard whose data names its country.
fn editions(standard: Option<&str>, country: Option<&str>) -> Vec<Edition> {
    let Some(standards) = STANDARDS["standards"].as_object() else { return Vec::new() };
    let of = |entry: &'static Value| entry["editions"].as_object().filter(|editions| !editions.is_empty());
    let own = standards.get(&py_strip(standard.unwrap_or_default()).to_lowercase()).and_then(of);
    let country = py_strip(country.unwrap_or_default()).to_uppercase();
    let national = || {
        let named = |entry: &&'static Value| entry["country"].as_str().unwrap_or_default().to_uppercase() == country;
        standards.values().find(named).filter(|_| !country.is_empty()).and_then(of)
    };
    let mut rows: Vec<Edition> = own
        .or_else(national)
        .into_iter()
        .flatten()
        .map(|(key, row)| Edition {
            key,
            label: row["label"].as_str().filter(|label| !label.is_empty()).unwrap_or(key),
            in_force_from: row["in_force_from"].as_str(),
        })
        .collect();
    rows.sort_by_key(|edition| edition.in_force_from.unwrap_or_default());
    rows
}

/// The newest edition in force on the day, otherwise the oldest one.
fn proposed(editions: &[Edition], created_on: Option<Date>) -> Option<&'static str> {
    let starts = |edition: &Edition| edition.in_force_from.and_then(day).unwrap_or(Date::MIN);
    let in_force = editions.iter().rev().find(|edition| created_on.is_some_and(|created| starts(edition) <= created));
    in_force.or(editions.first()).map(|edition| edition.key)
}

/// A day moved by whole months, at most to the last day of the month.
fn add_months(start: Date, months: i32) -> Option<Date> {
    let index = i32::from(u8::from(start.month())) - 1 + months;
    let year = start.year() + index.div_euclid(12);
    let month = Month::try_from(u8::try_from(index.rem_euclid(12)).ok()? + 1).ok()?;
    (year <= 9999).then_some(())?;
    Date::from_calendar_date(year, month, start.day().min(days_in_month(month, year))).ok()
}

fn cross_region(row: &Profile) -> Option<bool> {
    let city = |stored: &Option<String>| py_strip(stored.as_deref().unwrap_or_default()).to_lowercase();
    let subdivision = |stored: &Option<String>| py_strip(stored.as_deref().unwrap_or_default()).to_uppercase();
    let (site, home) = (city(&row.site_city), city(&row.home_city));
    if !site.is_empty() && !home.is_empty() {
        return Some(site != home);
    }
    let (site, home) = (subdivision(&row.site_subdivision), subdivision(&row.home_subdivision));
    (!site.is_empty() && !home.is_empty() && site != home).then_some(true)
}

/// Python refuses to answer with a stored value outside of these.
fn is_valid(row: &Profile) -> bool {
    ["general", "simplified", "exempt"].contains(&row.tax_method.as_str())
        && ["general", "small"].contains(&row.taxpayer_size.as_str())
        && row.lock_months.is_none_or(|months| (0..=240).contains(&months))
        && row.notes.chars().count() <= 4000
}

async fn profile(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<Profile> =
        sqlx::query_as(PROFILE).bind(ctx.project()?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let mut row = row.ok_or(Stop::Forward("no such project"))?;
    if !is_valid(&row) {
        return Err(Stop::Forward("a stored profile that Python may refuse"));
    }
    row.editions = editions(row.classification_standard.as_deref(), row.country_code.as_deref());
    if row.stored {
        row.cross_region = cross_region(&row);
        if let (Some(election), Some(months @ 1..)) = (&row.election_date, row.lock_months) {
            let ends = day(election).and_then(|election| add_months(election, months));
            row.lock_ends_on = Some(ends.ok_or(Stop::Forward("a lock beyond the calendar"))?.to_string());
        }
    } else {
        row.standard_edition = proposed(&row.editions, row.created_on).map(str::to_owned);
    }
    row.edition_source = match (row.standard_edition.as_deref(), row.stored) {
        (None | Some(""), _) => "none",
        (_, true) => "stored",
        (_, false) => "derived",
    };
    Reply::json(&row)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn on(text: &str) -> Date {
        day(text).unwrap()
    }

    #[test]
    fn months_end_on_their_last_day() {
        let moved = |from, months| add_months(on(from), months).map(|day| day.to_string());
        assert_eq!(moved("2024-01-31", 1).as_deref(), Some("2024-02-29"));
        assert_eq!(moved("2024-02-29", 12).as_deref(), Some("2025-02-28"));
        assert_eq!(moved("2024-11-30", 1).as_deref(), Some("2024-12-30"));
        assert_eq!(moved("2024-12-01", 36).as_deref(), Some("2027-12-01"));
        assert_eq!(moved("9999-12-01", 1), None);
    }

    #[test]
    fn the_edition_in_force_on_the_day() {
        let chinese = editions(Some("din276"), Some(" cn "));
        assert_eq!(chinese.len(), 2);
        assert_eq!(editions(Some(" GB50500 "), None).len(), 2);
        assert!(editions(Some("din276"), Some("DE")).is_empty() && editions(None, None).is_empty());
        let on = |day: Option<&str>| proposed(&chinese, day.map(on)).unwrap();
        assert_eq!(on(None), "gb50500@2013");
        assert_eq!(on(Some("2001-01-01")), "gb50500@2013");
        assert_eq!(on(Some("2025-08-31")), "gb50500@2013");
        assert_eq!(on(Some("2025-09-01")), "gb50500@2024");
        assert_eq!(proposed(&[], None), None);
    }
}
