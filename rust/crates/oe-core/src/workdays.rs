//! The working days of a project: the week of its region and the holidays of its country, as
//! `app/modules/schedule/service.py` finds them. Weeks and holidays come from the files of the export.

use std::{collections::HashMap, sync::Arc};

use serde::Deserialize;
use sqlx::FromRow;
use time::Date;

use crate::{Ctx, Stop, text::py_strip};

const WEEKS: &str = "tables/project_weeks.json";
const HOLIDAYS: &str = "tables/working_days.json";
const DEFAULT: &str = "DEFAULT";

/// How a region is read.
#[derive(Deserialize)]
struct Weeks {
    /// The weekdays of a calendar, Monday as 0.
    weeks: HashMap<String, Vec<u8>>,
    /// The beginning of a written name and its calendar. The first that fits answers.
    labels: Vec<(String, String)>,
    heads: HashMap<String, String>,
    /// The country that a region names.
    countries: HashMap<String, String>,
    /// Regions of more than one country.
    groups: Vec<String>,
    /// Countries that only have the holidays of a neighbour, which no project takes.
    borrowed: Vec<String>,
}

/// `_canonical_token`
fn token(region: &str) -> String {
    let upper = region.to_uppercase();
    let words = upper.split(|c: char| !(c.is_ascii_uppercase() || c.is_ascii_digit()));
    words.filter(|word| !word.is_empty()).collect::<Vec<_>>().join("_")
}

impl Weeks {
    /// `_get_work_week`, the name of the calendar.
    fn week(&self, region: &str) -> &str {
        let region = py_strip(region).to_uppercase();
        if let Some((own, _)) = self.weeks.get_key_value(&region) {
            return own;
        }
        let label = self.labels.iter().find(|(label, _)| region.starts_with(label.as_str()));
        let named = label.map(|(_, name)| name).or_else(|| {
            let head = region.split('_').next().unwrap_or_default();
            self.heads.get(head.split_whitespace().next().unwrap_or_default())
        });
        named.filter(|name| !region.is_empty() && self.weeks.contains_key(*name)).map_or(DEFAULT, String::as_str)
    }

    /// `normalise_region`
    fn country(&self, region: &str) -> Option<&str> {
        let token = token(region);
        let found = self.countries.get(&token).or_else(|| self.countries.get(token.split_once('_')?.0));
        found.map(String::as_str)
    }

    fn group(&self, region: &str) -> bool {
        self.groups.contains(&token(region))
    }

    /// `calendar_region_for`: the region, or the country where the region names none.
    fn region(&self, region: &str, country: &str) -> String {
        let country = py_strip(country).to_uppercase();
        if country.chars().count() != 2 || !country.chars().all(char::is_alphabetic) {
            return region.to_owned();
        }
        if self.group(region) {
            return country;
        }
        let own = self.week(region);
        match self.country(region) {
            _ if own != DEFAULT => region.to_owned(),
            Some(named) if self.week(named) == own => region.to_owned(),
            Some(named) => named.to_owned(),
            None => country,
        }
    }
}

#[derive(Deserialize)]
struct Holidays {
    /// The year of the first list.
    from: i32,
    /// The days of every year as `MMDD` in order, or nothing for a year that could not be computed.
    holidays: HashMap<String, Vec<Option<Vec<String>>>>,
}

#[derive(Default, FromRow)]
struct Place {
    region: Option<String>,
    country_code: Option<String>,
    subdivision_code: Option<String>,
}

/// On which days a project works.
pub struct Workdays {
    week: Vec<u8>,
    holidays: Arc<Holidays>,
    country: Option<String>,
    /// A part of the country with holidays of its own.
    part: Option<String>,
}

impl Workdays {
    /// A week, Monday as 0, in a country without holidays.
    #[must_use]
    pub fn week(days: &[u8]) -> Self {
        let holidays = Holidays { from: 0, holidays: HashMap::new() };
        Self { week: days.to_vec(), holidays: Arc::new(holidays), country: None, part: None }
    }

    /// The project of the path.
    pub async fn of_project(ctx: &Ctx) -> Result<Self, Stop> {
        let sql = "SELECT region, country_code, subdivision_code FROM oe_projects_project WHERE id = $1";
        let place: Option<Place> = sqlx::query_as(sql).bind(ctx.project()?).fetch_optional(&ctx.pool).await?;
        let weeks: Arc<Weeks> = ctx.registry(WEEKS)?;
        Self::at(&place.unwrap_or_default(), &weeks, ctx.registry(HOLIDAYS)?)
    }

    /// `get_work_calendar`
    fn at(place: &Place, weeks: &Weeks, holidays: Arc<Holidays>) -> Result<Self, Stop> {
        let read = |text: &Option<String>| text.clone().unwrap_or_default();
        let region = weeks.region(&read(&place.region), &read(&place.country_code));
        let week = weeks.weeks.get(weeks.week(&region)).filter(|days| !days.is_empty());
        let week = week.ok_or(Stop::Forward("a calendar without a working day"))?.clone();
        let country = if weeks.group(&region) { None } else { weeks.country(&region).map(str::to_owned) };
        let part = py_strip(&read(&place.subdivision_code).to_uppercase()).to_owned();
        let ours = country.as_ref().is_some_and(|country| part.starts_with(&format!("{country}-")));
        let part = Some(part).filter(|part| ours && holidays.holidays.contains_key(part));
        let country = country.filter(|country| !weeks.borrowed.contains(country));
        Ok(Self { week, holidays, country, part })
    }

    /// The same week with the holidays that hold in the whole country.
    #[must_use]
    pub fn of_country(mut self) -> Self {
        self.part = None;
        self
    }

    pub fn works(&self, day: Date) -> Result<bool, Stop> {
        if !self.week.contains(&day.weekday().number_days_from_monday()) {
            return Ok(false);
        }
        let Some(years) =
            self.part.as_ref().or(self.country.as_ref()).and_then(|code| self.holidays.holidays.get(code))
        else {
            return Ok(true);
        };
        let year = usize::try_from(day.year() - self.holidays.from).ok().and_then(|at| years.get(at));
        let holidays = year.and_then(Option::as_ref).ok_or(Stop::Forward("holidays of a year that is not exported"))?;
        let shown = format!("{:02}{:02}", u8::from(day.month()), day.day());
        Ok(holidays.binary_search(&shown).is_err())
    }

    /// The day on which so many working days after `start` are over.
    pub fn after(&self, start: Date, days: u32) -> Result<Date, Stop> {
        let (mut day, mut left) = (start, days);
        while left > 0 {
            day = day.next_day().ok_or(Stop::Forward("a day after the last year"))?;
            left -= u32::from(self.works(day)?);
        }
        Ok(day)
    }

    /// `compute_duration`: the working days from one day to another, both counted.
    pub fn between(&self, first: Date, last: Date) -> Result<i32, Stop> {
        let (mut day, mut count) = (first, 0);
        while day <= last {
            count += i32::from(self.works(day)?);
            day = day.next_day().ok_or(Stop::Forward("a day after the last year"))?;
        }
        Ok(count)
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;
    use crate::text::day;

    fn weeks() -> Weeks {
        serde_json::from_value(json!({
            "weeks": {"DEFAULT": [0, 1, 2, 3, 4], "GULF": [6, 0, 1, 2, 3], "DACH": [0, 1, 2, 3, 4], "INDIA": [0, 1, 2, 3, 4, 5]},
            "labels": [["SAUDI ARABIA", "GULF"], ["GERMANY", "DACH"]],
            "heads": {"SA": "GULF", "DE": "DACH", "GULFSTATES": "GULF", "XX": "NOWHERE"},
            "countries": {"SA": "SA", "SAUDI_ARABIA": "SA", "DE": "DE", "GERMANY": "DE", "INDIEN": "IN", "PL": "PL",
                          "CA": "CA", "MO": "MO"},
            "groups": ["GULFSTATES", "MIDDLE_EAST"],
            "borrowed": ["MO"],
        }))
        .unwrap()
    }

    fn workdays(region: &str, country: &str, part: &str) -> Workdays {
        let holidays = json!({
            "from": 2026,
            "holidays": {"DE": [["0101", "0501"], null], "CA": [["0701"]], "CA-ON": [["0216"]], "MO": [["0701"]]},
        });
        let text = |text: &str| Some(text.to_owned());
        let place = Place { region: text(region), country_code: text(country), subdivision_code: text(part) };
        Workdays::at(&place, &weeks(), Arc::new(serde_json::from_value(holidays).unwrap())).ok().unwrap()
    }

    fn works(days: &Workdays, text: &str) -> Option<bool> {
        days.works(day(text).unwrap()).ok()
    }

    #[test]
    fn the_region_or_the_country_gives_the_week() {
        let weeks = weeks();
        let week = |region: &str, country: &str| weeks.week(&weeks.region(region, country)).to_owned();
        assert_eq!(week("Riyadh", "SA"), "GULF");
        assert_eq!(week("", " sa "), "GULF");
        assert_eq!(week("PL_WARSAW", "SA"), "DEFAULT");
        assert_eq!(week("de_berlin", "SA"), "DACH");
        assert_eq!(week("Saudi Arabia - west", ""), "GULF");
        assert_eq!(week("Saudi_Arabia", "DE"), "GULF");
        assert_eq!(week("GulfStates", "DE"), "DACH");
        assert_eq!(week("GulfStates", "DEU"), "GULF");
        assert_eq!(week("XX", ""), "DEFAULT");
        assert_eq!(week(" ", ""), "DEFAULT");
    }

    #[test]
    fn holidays_of_the_country_or_its_part() {
        let germany = workdays("DE_BERLIN", "", "");
        assert_eq!(works(&germany, "2026-05-01"), Some(false));
        assert_eq!(works(&germany, "2026-05-02"), Some(false));
        assert_eq!(works(&germany, "2026-05-04"), Some(true));
        // A year that failed, one that is not exported.
        assert_eq!(works(&germany, "2027-05-04"), None);
        assert_eq!(works(&germany, "2028-05-04"), None);
        let ontario = workdays("", "CA", "ca-on");
        assert_eq!(works(&ontario, "2026-02-16"), Some(false));
        assert_eq!(works(&ontario, "2026-07-01"), Some(true));
        assert_eq!(works(&ontario.of_country(), "2026-07-01"), Some(false));
        assert_eq!(works(&workdays("", "CA", "CA-NS"), "2026-07-01"), Some(false));
        assert_eq!(works(&workdays("", "CA", "DE-BE"), "2026-07-01"), Some(false));
        // No holidays of a neighbour and none of an unknown country.
        assert_eq!(works(&workdays("", "MO", ""), "2026-07-01"), Some(true));
        assert_eq!(works(&workdays("Middle East", "", ""), "2026-05-01"), Some(true));
    }

    #[test]
    fn counting() {
        let germany = workdays("DE", "", "");
        let on = |text: &str| day(text).unwrap();
        assert_eq!(germany.after(on("2026-04-30"), 1).ok(), day("2026-05-04"));
        assert_eq!(germany.after(on("2026-04-30"), 0).ok(), day("2026-04-30"));
        assert_eq!(germany.between(on("2026-04-30"), on("2026-05-05")).ok(), Some(3));
        assert_eq!(germany.between(on("2026-05-05"), on("2026-05-04")).ok(), Some(0));
    }
}
