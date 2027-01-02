//! The total tax rate of one jurisdiction on one day, as `tax_rules.resolve` gives it.
//! Rates that contradict each other are refused by Python.

use oe_core::{
    Stop,
    num::{Num, Plain},
    text::py_strip,
};
use serde::Serialize;

const CANADA: [(&str, &str); 13] = [
    ("CA-AB", "Alberta"),
    ("CA-BC", "British Columbia"),
    ("CA-MB", "Manitoba"),
    ("CA-NB", "New Brunswick"),
    ("CA-NL", "Newfoundland and Labrador"),
    ("CA-NS", "Nova Scotia"),
    ("CA-NT", "Northwest Territories"),
    ("CA-NU", "Nunavut"),
    ("CA-ON", "Ontario"),
    ("CA-PE", "Prince Edward Island"),
    ("CA-QC", "Quebec"),
    ("CA-SK", "Saskatchewan"),
    ("CA-YT", "Yukon"),
];

/// The subdivisions the platform enumerates for a country, sorted by code.
pub fn subdivisions(country: &str) -> &'static [(&'static str, &'static str)] {
    if country == "CA" { &CANADA } else { &[] }
}

/// Trimmed and in capitals; a blank one is none.
fn normal(code: Option<&str>) -> Option<String> {
    code.map(|code| py_strip(code).to_uppercase()).filter(|code| !code.is_empty())
}

pub struct Row {
    pub country: String,
    pub code: Option<String>,
    pub name: String,
    pub rate: String,
    pub combination: String,
    pub subdivision: Option<String>,
    pub from: Option<String>,
    pub to: Option<String>,
    pub standard: bool,
    pub unconfirmed: bool,
}

impl Row {
    fn rate(&self) -> Result<Num, Stop> {
        Num::read(&self.rate)?.ok_or(Stop::Forward("a tax rate that is no number"))
    }

    /// `row.tax_code or row.tax_name`
    fn label(&self) -> &str {
        self.code.as_deref().filter(|code| !code.is_empty()).unwrap_or(&self.name)
    }

    fn in_force(&self, day: &str) -> bool {
        self.from.as_deref().is_none_or(|from| from <= day) && self.to.as_deref().is_none_or(|to| to >= day)
    }

    fn part(&self, base: &'static str, effective: Num) -> Result<Component, Stop> {
        Ok(Component {
            tax_code: self.code.clone(),
            tax_name: self.name.clone(),
            rate_pct: spelled(self.rate()?),
            combination: self.combination.clone(),
            base,
            effective_rate_pct: spelled(effective),
        })
    }

    fn alone(&self) -> Result<Component, Stop> {
        self.part(PLAIN, self.rate()?)
    }
}

const PLAIN: &str = "consideration";

#[derive(Debug, Serialize)]
pub struct Component {
    tax_code: Option<String>,
    tax_name: String,
    rate_pct: String,
    combination: String,
    base: &'static str,
    effective_rate_pct: String,
}

#[derive(Debug, Serialize)]
pub struct Resolution {
    country_code: String,
    subdivision_code: Option<String>,
    subdivision_name: Option<&'static str>,
    status: &'static str,
    resolved: bool,
    pub combined_rate_pct: Option<String>,
    federal_rate_pct: Option<String>,
    as_of: String,
    components: Vec<Component>,
    reason: Option<String>,
}

/// `format_rate`: no exponent and no trailing zeros.
fn spelled(rate: Num) -> String {
    let text = Plain(rate).to_string();
    if text.contains('.') { text.trim_end_matches('0').trim_end_matches('.').to_owned() } else { text }
}

/// `windows` in the reason: which standard rates are on file, and from when to when.
fn windows(rows: &[&Row]) -> String {
    let set = |day: &Option<String>| day.clone().filter(|day| !day.is_empty());
    let window = |row: &&Row| {
        let from = set(&row.from).unwrap_or_else(|| "any date".to_owned());
        let to = set(&row.to).map(|to| format!(" to {to}")).unwrap_or_default();
        format!("{} from {from}{to}", row.label())
    };
    rows.iter().map(window).collect::<Vec<_>>().join(", ")
}

/// Whether the only rate in force is an earlier period of the standard rate.
fn earlier_period(in_force: &[&Row], dormant: &[&Row]) -> bool {
    let [only] = in_force else { return false };
    let first = dormant.iter().filter_map(|row| row.from.as_deref()).min();
    matches!((only.to.as_deref(), first), (Some(end), Some(start)) if end < start)
}

pub fn resolve(rows: &[Row], country: &str, subdivision: Option<&str>, day: &str) -> Result<Resolution, Stop> {
    let country = py_strip(country).to_uppercase();
    let place = normal(subdivision);
    let registry = subdivisions(&country);
    let known = place.as_deref().and_then(|place| registry.iter().find(|(code, _)| *code == place));
    let name = known.map(|(_, name)| *name);
    let no_rate = |status: &'static str, federal: Option<String>, reason: String| Resolution {
        country_code: country.clone(),
        subdivision_code: place.clone(),
        subdivision_name: name,
        status,
        resolved: false,
        combined_rate_pct: None,
        federal_rate_pct: federal,
        as_of: day.to_owned(),
        components: Vec::new(),
        reason: Some(reason),
    };
    // Without a place in the answer: the country is taxed as a whole, or the place is missing.
    let nowhere = |answer: Resolution| Resolution { subdivision_code: None, subdivision_name: None, ..answer };

    let of_country = |row: &&Row| py_strip(&row.country).to_uppercase() == country;
    let active: Vec<&Row> = rows.iter().filter(of_country).filter(|row| row.in_force(day)).collect();
    if active.is_empty() {
        let reason = format!("No tax rate is on file for country {country} on {day}.");
        return Ok(no_rate("no_configuration", None, reason));
    }
    let takes_part =
        |row: &Row| place.is_none() || row.subdivision.is_none() || normal(row.subdivision.as_deref()) == place;
    if active.iter().any(|&row| row.unconfirmed && takes_part(row)) {
        let reason = format!(
            "A rate in force for {} on {day} is waiting for confirmation by a local specialist and is not used \
             until it is confirmed.",
            place.as_deref().unwrap_or(&country)
        );
        return Ok(no_rate("awaiting_confirmation", None, reason));
    }

    let of = |kinds: &[&str]| -> Vec<&Row> {
        active.iter().copied().filter(|row| kinds.contains(&row.combination.as_str())).collect()
    };
    let federal = of(&["federal"]);
    let local = of(&["replaces_federal", "stacks_on_federal", "compounds_on_federal"]);
    let federal_text = || federal.first().map(|row| row.rate().map(spelled)).transpose();

    if registry.is_empty() && local.is_empty() {
        let mut wide = of(&["national"]);
        wide.extend(&federal);
        let flagged: Vec<&Row> = wide.iter().copied().filter(|row| row.standard).collect();
        if flagged.is_empty() {
            let dormant: Vec<&Row> = rows
                .iter()
                .filter(of_country)
                .filter(|row| row.standard && ["national", "federal"].contains(&row.combination.as_str()))
                .collect();
            if !dormant.is_empty() && !earlier_period(&wide, &dormant) {
                let reason = format!(
                    "Country {country} has a standard rate on file ({}) and it was not in force on {day}. The {} \
                     country-wide rate(s) that were in force are other tiers, so no standard rate is given for \
                     this date.",
                    windows(&dormant),
                    wide.len()
                );
                return Ok(nowhere(no_rate("default_rate_not_in_force", federal_text()?, reason)));
            }
        }
        let standard = match (flagged.as_slice(), wide.as_slice()) {
            ([one], _) | ([], [one]) => *one,
            _ => {
                let why = if flagged.is_empty() {
                    "none of them is flagged as the default".to_owned()
                } else {
                    format!("{} of them are flagged as the default", flagged.len())
                };
                let reason = format!(
                    "Country {country} has {} country-wide rates in force on {day} and {why}, so which one is the \
                     standard rate cannot be read from the data. Flag exactly one of them is_default.",
                    wide.len()
                );
                return Ok(nowhere(no_rate("default_rate_ambiguous", federal_text()?, reason)));
            }
        };
        return Ok(Resolution {
            country_code: country,
            subdivision_code: None,
            subdivision_name: None,
            status: "national",
            resolved: true,
            combined_rate_pct: Some(spelled(standard.rate()?)),
            federal_rate_pct: federal_text()?,
            as_of: day.to_owned(),
            components: vec![standard.alone()?],
            reason: None,
        });
    }

    let Some(asked) = place.clone() else {
        let reason = format!(
            "Country {country} charges tax by subdivision, so a rate cannot be given without one. Supply an ISO \
             3166-2 code such as CA-ON."
        );
        return Ok(no_rate("subdivision_unknown", federal_text()?, reason));
    };
    let mut federal_rate = Num::ZERO;
    for row in &federal {
        federal_rate = federal_rate.plus(row.rate()?)?;
    }
    let federal_text = federal_text()?;
    let unlabelled = local.iter().filter(|row| normal(row.subdivision.as_deref()).is_none()).count();
    let here: Vec<&Row> =
        local.into_iter().filter(|row| normal(row.subdivision.as_deref()).as_ref() == Some(&asked)).collect();
    let found = |status, total: Num, components| Resolution {
        country_code: country.clone(),
        subdivision_code: place.clone(),
        subdivision_name: name,
        status,
        resolved: true,
        combined_rate_pct: Some(spelled(total)),
        federal_rate_pct: federal_text.clone(),
        as_of: day.to_owned(),
        components,
        reason: None,
    };

    let replacing: Vec<&Row> = here.iter().copied().filter(|row| row.combination == "replaces_federal").collect();
    match replacing.as_slice() {
        [] => {}
        [one] => return Ok(found("harmonised", one.rate()?, vec![one.alone()?])),
        _ => return Err(Stop::Forward("several rates that each replace the federal one")),
    }
    if here.is_empty() && known.is_none() {
        let reason = format!(
            "Subdivision {asked} is not one this platform carries rates for, so whether it levies a tax of its own \
             is unknown."
        );
        return Ok(no_rate("subdivision_unknown", federal_text, reason));
    }
    if here.is_empty() && unlabelled > 0 {
        let reason = format!(
            "Country {country} has {unlabelled} sub-national rates on file that do not say which subdivision they \
             apply in, so whether {asked} levies one of its own cannot be read from the data. Run the \
             tax_subdivision_backfill repair."
        );
        return Ok(no_rate("subdivision_unknown", federal_text, reason));
    }

    let mut components = federal.iter().map(|row| row.alone()).collect::<Result<Vec<_>, _>>()?;
    if here.is_empty() {
        return Ok(found("federal_only", federal_rate, components));
    }
    // A compounding rate is charged on the amount with the federal tax.
    let gross_up = Num::ONE.plus(federal_rate.over(Num::HUNDRED)?)?;
    let mut total = federal_rate;
    let mut status = "stacked";
    for row in here {
        let (base, effective) = if row.combination == "compounds_on_federal" {
            status = "compounded";
            ("consideration_plus_federal", row.rate()?.times(gross_up)?)
        } else {
            (PLAIN, row.rate()?)
        };
        total = total.plus(effective)?;
        components.push(row.part(base, effective)?);
    }
    Ok(found(status, total, components))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn row(name: &str, rate: &str, combination: &str, place: Option<&str>, standard: bool) -> Row {
        Row {
            country: if place.is_some() || combination == "federal" { "CA" } else { "DE" }.to_owned(),
            code: None,
            name: name.to_owned(),
            rate: rate.to_owned(),
            combination: combination.to_owned(),
            subdivision: place.map(str::to_owned),
            from: Some("2007-01-01".to_owned()),
            to: None,
            standard,
            unconfirmed: false,
        }
    }

    fn total(rows: &[Row], country: &str, place: Option<&str>, day: &str) -> (&'static str, Option<String>) {
        let answer = resolve(rows, country, place, day).unwrap();
        assert_eq!(answer.resolved, answer.combined_rate_pct.is_some());
        (answer.status, answer.combined_rate_pct)
    }

    #[test]
    fn canada_combines_in_three_ways() {
        let rows = [
            row("GST", "5.0", "federal", None, true),
            row("HST", "13.0", "replaces_federal", Some("CA-ON"), false),
            row("PST", "7", "stacks_on_federal", Some("CA-BC"), false),
            row("QST", "9.5", "compounds_on_federal", Some("CA-QC"), false),
        ];
        let on = |place| total(&rows, "ca", place, "2010-01-01");
        assert_eq!(on(Some("ca-on ")), ("harmonised", Some("13".into())));
        assert_eq!(on(Some("CA-BC")), ("stacked", Some("12".into())));
        assert_eq!(on(Some("CA-QC")), ("compounded", Some("14.975".into())));
        assert_eq!(on(Some("CA-AB")), ("federal_only", Some("5".into())));
        assert_eq!(on(Some("CA-XX")), ("subdivision_unknown", None));
        assert_eq!(on(None), ("subdivision_unknown", None));
        assert_eq!(on(Some(" ")), ("subdivision_unknown", None));
    }

    #[test]
    fn a_reduced_tier_is_not_the_standard_rate() {
        let rows = [row("MwSt", "19.0", "national", None, true), row("Reduced", "7.0", "national", None, false)];
        assert_eq!(total(&rows, "DE", None, "2026-01-01"), ("national", Some("19".into())));
        assert_eq!(total(&rows, "DE", None, "1990-01-01"), ("no_configuration", None));
        let mut open = rows;
        open[1].from = None;
        assert_eq!(total(&open, "DE", None, "1990-01-01"), ("default_rate_not_in_force", None));
        open[1].to = Some("2006-12-31".to_owned());
        assert_eq!(total(&open, "DE", None, "1990-01-01"), ("national", Some("7".into())));
        open[0].standard = false;
        open[1].to = None;
        assert_eq!(total(&open, "DE", None, "2026-01-01"), ("default_rate_ambiguous", None));
    }

    #[test]
    fn spells_rates_as_python_does() {
        for (rate, text) in [("19.0", "19"), ("12.350", "12.35"), ("10", "10"), ("0.00", "0"), ("100", "100")] {
            assert_eq!(spelled(Num::read(rate).unwrap().unwrap()), text);
        }
    }
}
