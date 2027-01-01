//! The limit a country sets for a sensor, as `core/site_monitoring.py` finds it in
//! `country_data/site_monitoring.json`. A country or metric that is not listed has no limit.

use std::{collections::BTreeMap, sync::LazyLock};

use serde::{Deserialize, Serialize};

const FILE: &str = include_str!("../../../../backend/app/core/country_data/site_monitoring.json");

static DATA: LazyLock<Option<Data>> = LazyLock::new(|| serde_json::from_str(FILE).ok());

#[derive(Deserialize)]
struct Data {
    countries: BTreeMap<String, Country>,
}

#[derive(Deserialize, Default)]
struct Country {
    noise_dba_day: Option<Figure>,
    noise_dba_night: Option<Figure>,
    dust_pm10_ugm3_24h: Option<Figure>,
    vibration_ppv_mms: Option<Figure>,
    working_hours: Option<Figure>,
    noise_zone_default: Option<String>,
    noise_zones: Option<BTreeMap<String, Zone>>,
    vibration_by_frequency: Option<Table>,
}

#[derive(Deserialize)]
struct Figure {
    value: String,
    #[serde(default)]
    source: String,
    #[serde(default)]
    ordinance: bool,
}

#[derive(Deserialize)]
struct Zone {
    day: String,
    night: String,
    source: String,
}

#[derive(Deserialize)]
struct Table {
    source: String,
    default_line: String,
    lines: BTreeMap<String, Line>,
}

#[derive(Deserialize)]
struct Line {
    label: String,
    points: Vec<[f64; 2]>,
}

/// What a device says about where it stands.
#[derive(Default)]
pub struct Place<'a> {
    pub zone: &'a str,
    pub building: &'a str,
    pub band: &'a str,
    /// What a reading of a vibration was sent with.
    pub frequency: Option<f64>,
}

pub type Limit = (f64, String);

/// Whether the file is read; without it Python answers.
pub fn known() -> bool {
    DATA.is_some()
}

fn country(code: &str) -> Option<&'static Country> {
    DATA.as_ref()?.countries.get(&code.to_uppercase())
}

/// An empty value stands for a limit that is no figure.
fn limit(figure: Option<&Figure>) -> Option<Limit> {
    figure.and_then(|figure| Some((figure.value.parse().ok()?, figure.source.clone())))
}

/// Minutes since midnight of `HH:MM`.
fn minutes(text: &str) -> Option<u32> {
    let (hours, minutes) = text.split_once(':')?;
    Some(hours.parse::<u32>().ok()? * 60 + minutes.parse::<u32>().ok()?)
}

/// `at` is the minute of the day in UTC; none asks for the figure of the day.
fn night(row: &Country, at: Option<u32>) -> bool {
    let span = row.working_hours.as_ref().and_then(|hours| {
        let (start, end) = hours.value.split_once('-')?;
        Some(minutes(start)?..minutes(end)?)
    });
    at.zip(span).is_some_and(|(at, span)| !span.contains(&at))
}

fn zoned(row: &Country, zone: &str, night: bool) -> Option<Limit> {
    let zone = zone.to_lowercase();
    let key = if zone.is_empty() { row.noise_zone_default.as_deref().unwrap_or_default() } else { zone.as_str() };
    let found = row.noise_zones.as_ref()?.get(key)?;
    let (value, part) = if night { (&found.night, "night") } else { (&found.day, "day") };
    Some((value.parse().ok()?, format!("{}, {part}", found.source)))
}

fn interpolated(points: &[[f64; 2]], at: f64) -> Option<f64> {
    let (first, last) = (points.first()?, points.last()?);
    if at <= first[0] {
        return Some(first[1]);
    }
    let pair = points.windows(2).find(|pair| at <= pair[1][0]);
    Some(pair.map_or(last[1], |pair| {
        let ([x0, y0], [x1, y1]) = (pair[0], pair[1]);
        y0 + (y1 - y0) * (at - x0) / (x1 - x0)
    }))
}

/// Python's `f"{number:g}"`: six digits that count, without zeros at the end.
pub fn general(number: f64) -> String {
    let short = |text: &str| {
        if text.contains('.') { text.trim_end_matches('0').trim_end_matches('.').to_owned() } else { text.to_owned() }
    };
    let scaled = format!("{number:.5e}");
    let Some((digits, power)) = scaled.split_once('e') else { return scaled };
    let power: i32 = power.parse().unwrap_or_default();
    if (-4..6).contains(&power) {
        let places = usize::try_from(5 - power).unwrap_or_default();
        return short(&format!("{number:.places$}"));
    }
    format!("{}e{}{:02}", short(digits), if power < 0 { '-' } else { '+' }, power.abs())
}

fn graded(row: &Country, place: &Place) -> Option<Limit> {
    let table = row.vibration_by_frequency.as_ref()?;
    let key = if place.building.is_empty() { table.default_line.as_str() } else { place.building };
    let line = table.lines.get(key)?;
    // The lower edge of the band, for a device has no frequency of its own.
    let edge = match place.band {
        "10_50" => 10.0,
        "50_100" => 50.0,
        "gt100" => 100.0,
        _ => 1.0,
    };
    let at = place.frequency.filter(|sent| *sent > 0.0).unwrap_or(edge);
    let value = format!("{:.2}", interpolated(&line.points, at)?).parse().ok()?;
    Some((value, format!("{} line {key} ({}), {} Hz", table.source, line.label, general(at))))
}

pub fn sensor(code: &str, kind: &str, at: Option<u32>, place: &Place) -> Option<Limit> {
    let row = country(code)?;
    match kind {
        "noise" => {
            let night = night(row, at);
            zoned(row, place.zone, night)
                .or_else(|| night.then(|| limit(row.noise_dba_night.as_ref())).flatten())
                .or_else(|| limit(row.noise_dba_day.as_ref()))
        }
        "vibration" => graded(row, place).or_else(|| limit(row.vibration_ppv_mms.as_ref())),
        "dust_pm10" => limit(row.dust_pm10_ugm3_24h.as_ref()),
        _ => None,
    }
}

/// Where a local ordinance and no national figure sets the noise limit of the night.
pub fn by_ordinance(code: &str) -> bool {
    country(code).and_then(|row| row.noise_dba_night.as_ref()).is_some_and(|figure| figure.ordinance)
}

#[derive(Serialize)]
pub struct Grading {
    noise_zones: Vec<&'static str>,
    building_classes: Vec<&'static str>,
    noise_source: String,
    vibration_source: String,
}

pub fn grading(code: &str) -> Grading {
    let row = country(code);
    let source = |kind| sensor(code, kind, None, &Place::default()).map(|limit| limit.1).unwrap_or_default();
    let zones = row.and_then(|row| row.noise_zones.as_ref());
    let lines = row.and_then(|row| row.vibration_by_frequency.as_ref()).map(|table| &table.lines);
    Grading {
        noise_zones: zones.map(|zones| zones.keys().map(String::as_str).collect()).unwrap_or_default(),
        building_classes: lines.map(|lines| lines.keys().map(String::as_str).collect()).unwrap_or_default(),
        noise_source: source("noise"),
        vibration_source: source("vibration"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_file_is_read_and_its_points_are_in_order() {
        let data = DATA.as_ref().expect("the shipped file");
        for table in data.countries.values().filter_map(|row| row.vibration_by_frequency.as_ref()) {
            assert!(table.lines.values().all(|line| line.points.windows(2).all(|pair| pair[0][0] < pair[1][0])));
        }
    }

    #[test]
    fn noise_follows_zone_and_hour() {
        let at = |code, minute, zone| {
            sensor(code, "noise", minute, &Place { zone, ..Place::default() }).map(|limit| limit.0)
        };
        assert_eq!(at("de", Some(12 * 60), ""), Some(55.0));
        assert_eq!(at("DE", Some(20 * 60), ""), Some(40.0));
        assert_eq!(at("DE", Some(12 * 60), "A"), Some(70.0));
        // No national figure for the night: that of the day.
        assert_eq!(at("US", Some(60), ""), Some(90.0));
        assert_eq!(at("FR", None, ""), None);
        assert!(by_ordinance("US") && !by_ordinance("DE"));
    }

    #[test]
    fn numbers_are_short() {
        let shown = [81.5, 70.0, 0.0, 1_234_567.0, 0.000_012_5, 999_999.7, 12.345_678].map(general);
        assert_eq!(shown, ["81.5", "70", "0", "1.23457e+06", "1.25e-05", "1e+06", "12.3457"]);
    }

    #[test]
    fn a_reading_brings_its_own_frequency() {
        let place = Place { building: "1", band: "50_100", frequency: Some(10.0), ..Place::default() };
        let (at_ten, source) = sensor("DE", "vibration", None, &place).expect("a limit");
        assert!(at_ten < 40.0 && source.ends_with(", 10 Hz"));
    }

    #[test]
    fn vibration_follows_class_and_band() {
        let at = |building, band| sensor("DE", "vibration", None, &Place { building, band, ..Place::default() });
        assert_eq!(at("", "").map(|limit| limit.0), Some(5.0));
        assert_eq!(at("1", "50_100").map(|limit| limit.0), Some(40.0));
        // An unknown class leaves the ungraded figure.
        assert_eq!(at("9", "").map(|limit| limit.0), Some(5.0));
    }
}
